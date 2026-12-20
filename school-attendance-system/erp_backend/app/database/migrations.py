"""Migration and seed manager reusing validated SQL files from erp_database/."""

from __future__ import annotations

import hashlib
import logging
import re
import time
from pathlib import Path
from typing import Any

import psycopg2

from app.database.pool import DatabaseManager, sanitize_db_error
from app.utils.exceptions import MigrationChecksumMismatchError, MigrationError

logger = logging.getLogger("erp_backend.database.migrations")

# Unique 64-bit advisory lock ID reserved for erp_db schema migrations
MIGRATION_ADVISORY_LOCK_ID = 749201836452109

_MIGRATION_FILE_RE = re.compile(r"^(\d{3})_[a-zA-Z0-9_]+\.sql$")

_HISTORY_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS erp_schema_migrations (
    version          VARCHAR(20) PRIMARY KEY,
    filename         VARCHAR(120) NOT NULL UNIQUE,
    checksum_sha256  VARCHAR(64)  NOT NULL,
    execution_ms     INTEGER      NOT NULL DEFAULT 0 CHECK (execution_ms >= 0),
    applied_at       TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def default_erp_database_dir() -> Path:
    """Resolve the shared erp_database/ directory at the repository root."""
    return Path(__file__).resolve().parent.parent.parent.parent / "erp_database"


def compute_sha256(file_path: Path) -> str:
    return hashlib.sha256(file_path.read_bytes()).hexdigest()


class MigrationManager:
    """Explicit, checksum-verified, advisory-locked migration runner for erp_database/."""

    def __init__(self, db: DatabaseManager, erp_database_dir: Path | None = None) -> None:
        self._db = db
        self._erp_db_dir = (erp_database_dir or default_erp_database_dir()).resolve()
        self._migrations_dir = self._erp_db_dir / "migrations"
        self._seed_file = self._erp_db_dir / "seed.sql"

    def _discover_migrations(self) -> list[dict[str, Any]]:
        if not self._migrations_dir.is_dir():
            raise MigrationError(f"Migrations directory not found: {self._migrations_dir}")
        discovered: list[dict[str, Any]] = []
        for fpath in sorted(self._migrations_dir.glob("*.sql")):
            m = _MIGRATION_FILE_RE.match(fpath.name)
            if not m:
                continue
            discovered.append(
                {
                    "version": m.group(1),
                    "filename": fpath.name,
                    "path": fpath,
                    "checksum": compute_sha256(fpath),
                }
            )
        if not discovered:
            raise MigrationError(f"No migration files discovered in: {self._migrations_dir}")
        return discovered

    def _acquire_advisory_lock(self, cur) -> None:
        cur.execute("SELECT pg_advisory_lock(%s);", (MIGRATION_ADVISORY_LOCK_ID,))

    def _release_advisory_lock(self, cur) -> None:
        cur.execute("SELECT pg_advisory_unlock(%s);", (MIGRATION_ADVISORY_LOCK_ID,))

    def _ensure_history_table(self, conn) -> None:
        with conn.cursor() as cur:
            cur.execute(_HISTORY_TABLE_SQL)
        conn.commit()

    def _get_applied_map(self, conn) -> dict[str, dict[str, Any]]:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT EXISTS (
                    SELECT 1 FROM information_schema.tables
                    WHERE table_schema = 'public' AND table_name = 'erp_schema_migrations'
                );
                """
            )
            exists = cur.fetchone()[0]
            if not exists:
                return {}
            cur.execute(
                """
                SELECT version, filename, checksum_sha256, execution_ms, applied_at
                FROM erp_schema_migrations
                ORDER BY version;
                """
            )
            rows = cur.fetchall()
        return {
            r[0]: {
                "version": r[0],
                "filename": r[1],
                "checksum_sha256": r[2],
                "execution_ms": r[3],
                "applied_at": r[4].isoformat() if r[4] else None,
            }
            for r in rows
        }

    def status(self) -> list[dict[str, Any]]:
        """Return migration status for all discovered SQL files."""
        discovered = self._discover_migrations()
        with self._db.connection() as conn:
            applied = self._get_applied_map(conn)

        items: list[dict[str, Any]] = []
        for item in discovered:
            rec = applied.get(item["version"])
            if rec is None:
                state = "PENDING"
            elif rec["checksum_sha256"] != item["checksum"]:
                state = "CHECKSUM_MISMATCH"
            else:
                state = "APPLIED"
            items.append(
                {
                    "version": item["version"],
                    "filename": item["filename"],
                    "checksum_sha256": item["checksum"],
                    "state": state,
                    "applied_at": rec["applied_at"] if rec else None,
                }
            )
        return items

    def verify(self) -> dict[str, Any]:
        """Verify all discovered migrations are applied and match expected SHA-256 checksums."""
        rows = self.status()
        mismatches = [r for r in rows if r["state"] == "CHECKSUM_MISMATCH"]
        pending = [r for r in rows if r["state"] == "PENDING"]
        if mismatches:
            raise MigrationChecksumMismatchError(
                f"Checksum mismatch for applied migration(s): {[m['filename'] for m in mismatches]}"
            )
        return {
            "verified": len(pending) == 0 and len(mismatches) == 0,
            "applied_count": sum(1 for r in rows if r["state"] == "APPLIED"),
            "pending_count": len(pending),
            "pending_files": [p["filename"] for p in pending],
        }

    def check_readiness(self) -> dict[str, Any]:
        """Verify migration history, core ERP tables, and Migration 021 schema readiness."""
        verify_info = self.verify()
        if not verify_info["verified"]:
            return {
                "ready": False,
                "reason": "PENDING_MIGRATIONS",
                "applied_count": verify_info["applied_count"],
                "pending_count": verify_info["pending_count"],
            }

        required_tables = (
            "school_registry",
            "staff_registry",
            "erp_users",
            "platform_super_admins",
            "erp_revoked_tokens",
            "id_entity_types",
            "id_counters",
            "modules",
            "features",
            "school_modules",
            "school_features",
            "school_subscriptions",
            "classes",
            "sections",
            "class_teacher_assignments",
            "admission_applications",
            "students",
            "guardians",
            "student_guardians",
            "student_enrollments",
            "student_import_batches",
            "student_medical_profiles",
            "school_billing_policies",
            "billing_periods",
            "fee_structure_sets",
            "student_fee_assignments",
            "late_fee_rules",
            "invoice_late_fee_applications",
            "invoice_generation_batches",
            "school_branding_settings",
            "payment_preview_batches",
            "student_advance_credits",
            "advance_credit_applications",
            "cashier_daily_closings",
            "mobile_attendance_devices",
            "mobile_auth_nonces",
            "files",
        )
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT tablename
                    FROM pg_tables
                    WHERE schemaname = 'public' AND tablename = ANY(%s);
                    """,
                    (list(required_tables),),
                )
                present = {r[0] for r in cur.fetchall()}
                missing = [t for t in required_tables if t not in present]
                if missing:
                    return {
                        "ready": False,
                        "reason": "MISSING_CORE_TABLES",
                        "missing_tables": missing,
                    }
                cur.execute(
                    """
                    SELECT EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_schema = 'public'
                          AND table_name = 'school_subscriptions'
                          AND column_name = 'subscription_scope'
                    );
                    """
                )
                if not cur.fetchone()[0]:
                    return {
                        "ready": False,
                        "reason": "MISSING_SUBSCRIPTION_SCOPE_COLUMN",
                    }
                cur.execute(
                    """
                    SELECT EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_schema = 'public'
                          AND table_name = 'erp_users'
                          AND column_name = 'token_version'
                    );
                    """
                )
                if not cur.fetchone()[0]:
                    return {
                        "ready": False,
                        "reason": "MISSING_TOKEN_VERSION_COLUMN",
                    }
                cur.execute(
                    """
                    SELECT COUNT(*) FROM information_schema.columns
                    WHERE table_schema = 'public'
                      AND table_name = 'classes'
                      AND column_name IN ('next_class_id', 'is_terminal');
                    """
                )
                if int(cur.fetchone()[0]) < 2:
                    return {
                        "ready": False,
                        "reason": "MISSING_CLASS_PROGRESSION_COLUMNS",
                    }
                cur.execute(
                    """
                    SELECT COUNT(*) FROM information_schema.columns
                    WHERE table_schema = 'public'
                      AND (
                          (table_name = 'students' AND column_name = 'admission_no')
                          OR (table_name = 'student_guardians' AND column_name = 'is_active')
                          OR (table_name = 'student_enrollments' AND column_name = 'promotion_decision')
                          OR (table_name = 'student_import_batches' AND column_name = 'preview_hash')
                      );
                    """
                )
                if int(cur.fetchone()[0]) < 4:
                    return {
                        "ready": False,
                        "reason": "MISSING_STEP7_STUDENT_COLUMNS",
                    }
                cur.execute(
                    """
                    SELECT COUNT(*) FROM information_schema.columns
                    WHERE table_schema = 'public'
                      AND (
                          (table_name = 'students' AND column_name = 'permanent_address_line1')
                          OR (table_name = 'students' AND column_name = 'pen_number')
                          OR (table_name = 'admission_applications' AND column_name = 'admission_type')
                          OR (table_name = 'guardians' AND column_name = 'photo_file_id')
                      );
                    """
                )
                if int(cur.fetchone()[0]) < 4:
                    return {
                        "ready": False,
                        "reason": "MISSING_STEP7I_PROFILE_COLUMNS",
                    }
                cur.execute(
                    """
                    SELECT COUNT(*) FROM information_schema.columns
                    WHERE table_schema = 'public'
                      AND (
                          (table_name = 'fee_structures' AND column_name = 'structure_set_id')
                          OR (table_name = 'student_fee_discounts' AND column_name = 'concession_category')
                          OR (table_name = 'fee_invoices' AND column_name = 'idempotency_key')
                          OR (table_name = 'fee_invoice_items' AND column_name = 'billing_obligation_key')
                      );
                    """
                )
                if int(cur.fetchone()[0]) < 4:
                    return {
                        "ready": False,
                        "reason": "MISSING_STEP8_BILLING_COLUMNS",
                    }
                cur.execute(
                    """
                    SELECT COUNT(*) FROM information_schema.columns
                    WHERE table_schema = 'public'
                      AND (
                          (table_name = 'school_registry' AND column_name = 'udise_code')
                          OR (table_name = 'school_registry' AND column_name = 'erp_overridden_fields')
                          OR (table_name = 'files' AND column_name = 'image_width')
                          OR (table_name = 'fee_invoices' AND column_name = 'branding_snapshot')
                      );
                    """
                )
                if int(cur.fetchone()[0]) < 4:
                    return {
                        "ready": False,
                        "reason": "MISSING_STEP8I_BRANDING_COLUMNS",
                    }
                cur.execute(
                    """
                    SELECT COUNT(*) FROM information_schema.columns
                    WHERE table_schema = 'public'
                      AND (
                          (table_name = 'payments' AND column_name = 'refunded_amount')
                          OR (table_name = 'payments' AND column_name = 'bounce_idempotency_key')
                          OR (table_name = 'receipts' AND column_name = 'payment_snapshot')
                          OR (table_name = 'refunds' AND column_name = 'idempotency_key')
                      );
                    """
                )
                if int(cur.fetchone()[0]) < 4:
                    return {
                        "ready": False,
                        "reason": "MISSING_STEP9B_PAYMENT_COLUMNS",
                    }
                cur.execute(
                    """
                    SELECT EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_schema = 'public'
                          AND table_name = 'school_branding_settings'
                          AND column_name = 'show_website'
                    );
                    """
                )
                if not cur.fetchone()[0]:
                    return {
                        "ready": False,
                        "reason": "MISSING_MIGRATION_020_COLUMNS",
                    }
                cur.execute(
                    """
                    SELECT COUNT(*) FROM information_schema.columns
                    WHERE table_schema = 'public'
                      AND table_name = 'student_transport_assignments'
                      AND column_name IN ('fee_head_id', 'synced_fee_assignment_id');
                    """
                )
                if int(cur.fetchone()[0]) < 2:
                    return {
                        "ready": False,
                        "reason": "MISSING_MIGRATION_021_COLUMNS",
                    }
                cur.execute("SELECT COUNT(*) FROM id_entity_types WHERE is_active = TRUE;")
                active_entity_types = int(cur.fetchone()[0])

        return {
            "ready": active_entity_types >= 13,
            "reason": "OK" if active_entity_types >= 13 else "SEED_REQUIRED",
            "applied_migrations": verify_info["applied_count"],
            "active_id_entity_types": active_entity_types,
        }

    def apply_all(self) -> dict[str, Any]:
        """Apply pending migrations sequentially inside an advisory-locked session."""
        discovered = self._discover_migrations()
        applied_now: list[dict[str, Any]] = []
        skipped: list[str] = []

        with self._db.connection() as conn:
            with conn.cursor() as lock_cur:
                self._acquire_advisory_lock(lock_cur)
            try:
                self._ensure_history_table(conn)
                applied = self._get_applied_map(conn)

                for item in discovered:
                    existing = applied.get(item["version"])
                    if existing is not None:
                        if existing["checksum_sha256"] != item["checksum"]:
                            raise MigrationChecksumMismatchError(
                                f"Migration '{item['filename']}' was modified after being applied."
                            )
                        skipped.append(item["filename"])
                        continue

                    sql_text = item["path"].read_text(encoding="utf-8")
                    t0 = time.perf_counter()
                    try:
                        with conn.cursor() as cur:
                            cur.execute(sql_text)
                            elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
                            cur.execute(
                                """
                                INSERT INTO erp_schema_migrations (version, filename, checksum_sha256, execution_ms)
                                VALUES (%s, %s, %s, %s);
                                """,
                                (item["version"], item["filename"], item["checksum"], elapsed_ms),
                            )
                        conn.commit()
                    except psycopg2.Error as exc:
                        conn.rollback()
                        raise sanitize_db_error(exc) from exc
                    except Exception:
                        conn.rollback()
                        raise

                    applied_now.append(
                        {
                            "version": item["version"],
                            "filename": item["filename"],
                            "execution_ms": elapsed_ms,
                        }
                    )
                    logger.info(
                        "Applied migration",
                        extra={"version": item["version"], "migration_file": item["filename"], "execution_ms": elapsed_ms},
                    )
            finally:
                try:
                    with conn.cursor() as unlock_cur:
                        self._release_advisory_lock(unlock_cur)
                    conn.commit()
                except psycopg2.Error:
                    conn.rollback()

        return {
            "applied": applied_now,
            "skipped": skipped,
        }

    def run_seed(self) -> dict[str, Any]:
        """Explicitly execute erp_database/seed.sql (idempotent)."""
        if not self._seed_file.is_file():
            raise MigrationError(f"Seed file not found: {self._seed_file}")

        sql_text = self._seed_file.read_text(encoding="utf-8")
        with self._db.connection() as conn:
            with conn.cursor() as lock_cur:
                self._acquire_advisory_lock(lock_cur)
            try:
                t0 = time.perf_counter()
                try:
                    with conn.cursor() as cur:
                        cur.execute(sql_text)
                    conn.commit()
                except psycopg2.Error as exc:
                    conn.rollback()
                    raise sanitize_db_error(exc) from exc
                elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
                with conn.cursor() as cur:
                    cur.execute("SELECT COUNT(*) FROM id_entity_types;")
                    id_types = cur.fetchone()[0]
                    cur.execute("SELECT COUNT(*) FROM modules;")
                    modules = cur.fetchone()[0]
                    cur.execute("SELECT COUNT(*) FROM features;")
                    features = cur.fetchone()[0]
                conn.commit()
            finally:
                try:
                    with conn.cursor() as unlock_cur:
                        self._release_advisory_lock(unlock_cur)
                    conn.commit()
                except psycopg2.Error:
                    conn.rollback()

        return {
            "seed_file": self._seed_file.name,
            "execution_ms": elapsed_ms,
            "counts": {
                "id_entity_types": id_types,
                "modules": modules,
                "features": features,
            },
        }
