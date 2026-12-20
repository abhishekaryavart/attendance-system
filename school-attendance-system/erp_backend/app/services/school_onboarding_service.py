"""On-demand, transactional, staging-safe legacy->ERP school onboarding service (Step 14.4)."""

from __future__ import annotations

import logging
import threading
import uuid
from typing import Any

from app.database.pool import DatabaseManager
from app.legacy.connection import LegacyDatabaseManager
from app.legacy.school_repository import LegacySchoolRecord, LegacySchoolRepository
from app.legacy.staff_repository import LegacyStaffRepository
from app.repositories.audit_repository import AuditRepository
from app.repositories.school_registry_repository import ERPSchoolRow, SchoolRegistryRepository
from app.repositories.staff_registry_repository import StaffRegistryRepository
from app.services.school_sync_service import SchoolSyncService
from app.services.staff_sync_service import StaffSyncService
from app.utils.exceptions import ConflictError, ForbiddenError, NotFoundError, SyncError, ValidationError
from app.utils.validators import parse_uuid

logger = logging.getLogger("erp_backend.onboarding")


def _serialize_school_row(row: ERPSchoolRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "school_code": row.school_code,
        "school_name": row.school_name,
        "status": row.status,
        "approval_status": row.approval_status,
        "official_email": row.official_email,
        "official_phone": row.official_phone,
        "city": row.city,
        "state": row.state,
        "is_test": row.is_test,
    }


class SchoolOnboardingService:
    """Safely resolves and onboards eligible legacy schools into erp_db on Super Admin demand."""

    def __init__(
        self,
        db: DatabaseManager,
        *,
        legacy_db_url: str | None = None,
        legacy_db: LegacyDatabaseManager | None = None,
        legacy_db_minconn: int = 1,
        legacy_db_maxconn: int = 2,
        legacy_db_connect_timeout: int = 5,
        legacy_db_statement_timeout_ms: int = 5000,
        legacy_school_repo: LegacySchoolRepository | None = None,
        legacy_staff_repo: LegacyStaffRepository | None = None,
        school_repo: SchoolRegistryRepository | None = None,
        staff_repo: StaffRegistryRepository | None = None,
        audit_repo: AuditRepository | None = None,
        confirmed_test_codes: tuple[str, ...] | frozenset[str] = (),
        allowed_school_codes: tuple[str, ...] | frozenset[str] | set[str] | None = None,
    ) -> None:
        self._db = db
        self._legacy_db_url = legacy_db_url.strip() if legacy_db_url and legacy_db_url.strip() else None
        self._legacy_db = legacy_db
        self._legacy_db_cfg = (legacy_db_minconn, legacy_db_maxconn, legacy_db_connect_timeout, legacy_db_statement_timeout_ms)
        self._legacy_lock = threading.Lock()
        self._legacy_school_repo = legacy_school_repo
        self._legacy_staff_repo = legacy_staff_repo
        self._school_repo = school_repo or SchoolRegistryRepository()
        self._staff_repo = staff_repo or StaffRegistryRepository()
        self._audit_repo = audit_repo or AuditRepository()
        self._confirmed_test_codes = frozenset(c.strip().upper() for c in confirmed_test_codes if c and str(c).strip())
        self._allowed_school_codes: frozenset[str] | None = (
            frozenset(c.strip().upper() for c in allowed_school_codes if c and str(c).strip())
            if allowed_school_codes is not None
            else None
        )
        self._school_sync = SchoolSyncService(
            repo=self._school_repo,
            confirmed_test_codes=tuple(sorted(self._confirmed_test_codes)),
        )
        self._staff_sync = StaffSyncService(
            staff_repo=self._staff_repo,
            school_repo=self._school_repo,
        )

    def _get_legacy_repos(self) -> tuple[LegacySchoolRepository, LegacyStaffRepository] | tuple[None, None]:
        if self._legacy_school_repo is not None and self._legacy_staff_repo is not None:
            return self._legacy_school_repo, self._legacy_staff_repo
        if self._legacy_db is None:
            if not self._legacy_db_url:
                return None, None
            with self._legacy_lock:
                if self._legacy_db is None:
                    self._legacy_db = LegacyDatabaseManager(
                        dsn=self._legacy_db_url,
                        minconn=self._legacy_db_cfg[0],
                        maxconn=self._legacy_db_cfg[1],
                        connect_timeout=self._legacy_db_cfg[2],
                        statement_timeout_ms=self._legacy_db_cfg[3],
                    )
        if self._legacy_school_repo is None:
            self._legacy_school_repo = LegacySchoolRepository(self._legacy_db)
        if self._legacy_staff_repo is None:
            self._legacy_staff_repo = LegacyStaffRepository(self._legacy_db)
        return self._legacy_school_repo, self._legacy_staff_repo

    def close(self) -> None:
        if self._legacy_db is not None:
            self._legacy_db.close_all()

    def _enforce_allowlist(self, school_code: str) -> None:
        if self._allowed_school_codes is not None and school_code.strip().upper() not in self._allowed_school_codes:
            raise ForbiddenError(
                "This school account is not authorized for staging access.",
                error_code="STAGING_REAL_SCHOOL_BLOCKED",
            )

    def assert_school_present_readonly(self, *, school_id: str) -> str:
        """Strictly read-only check for GET endpoints: never writes to erp_db or logs."""
        norm_id = parse_uuid(school_id, "school_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                existing = self._school_repo.get_by_id(cur, norm_id)
        if existing is not None:
            self._enforce_allowlist(existing.school_code)
            return existing.id

        legacy_school_repo, _ = self._get_legacy_repos()
        if legacy_school_repo is None:
            raise NotFoundError("School not found in school_registry.", error_code="SCHOOL_NOT_FOUND")
        try:
            legacy_rec = legacy_school_repo.fetch_school_by_id(norm_id)
        except Exception:
            raise NotFoundError("School not found in school_registry.", error_code="SCHOOL_NOT_FOUND")

        if legacy_rec is None:
            raise NotFoundError("School not found in school_registry.", error_code="SCHOOL_NOT_FOUND")

        legacy_code = (legacy_rec.school_code or "").strip().upper()
        if legacy_code:
            self._enforce_allowlist(legacy_code)
        raise NotFoundError(
            f"School '{legacy_code or norm_id}' is not yet onboarded into the ERP registry. Trigger onboarding or provision an ERP subscription first.",
            error_code="SCHOOL_NOT_ONBOARDED",
        )

    def ensure_school_onboarded(
        self,
        *,
        school_id: str | None = None,
        school_code: str | None = None,
        actor_id: str,
        actor_role: str = "SUPER_ADMIN",
        force_resync: bool = False,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Resolve and transactionally synchronize an eligible school on Super Admin demand.

        - Never creates or activates subscriptions automatically.
        - Enforces staging allowlist before writing to erp_db.
        - Preserves attendance_db as authoritative and prevents duplicate school codes.
        """
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_id = parse_uuid(school_id, "school_id") if school_id else None
        norm_code = str(school_code or "").strip().upper() or None
        if not norm_id and not norm_code:
            raise ValidationError("Either school_id or school_code is required.")

        # Fast-path read check when school is already present in erp_db and resync wasn't explicitly forced
        if not force_resync:
            with self._db.connection() as conn:
                with conn.cursor() as cur:
                    existing = (
                        self._school_repo.get_by_id(cur, norm_id)
                        if norm_id
                        else self._school_repo.get_by_code(cur, norm_code)  # type: ignore[arg-type]
                    )
            if existing is not None:
                self._enforce_allowlist(existing.school_code)
                return {
                    "onboarded": True,
                    "already_onboarded": True,
                    "sync_status": "ALREADY_SYNCHRONIZED",
                    "legacy_school_id": existing.id,
                    "erp_school_id": existing.id,
                    "school": _serialize_school_row(existing),
                    "school_sync": None,
                    "staff_sync": None,
                }

        # On-demand read-only lookup from authoritative attendance_db
        legacy_school_repo, legacy_staff_repo = self._get_legacy_repos()
        if legacy_school_repo is None or legacy_staff_repo is None:
            raise NotFoundError(
                "School not found in school_registry (and legacy registry synchronization is not configured).",
                error_code="SCHOOL_NOT_FOUND",
            )

        try:
            legacy_rec: LegacySchoolRecord | None = (
                legacy_school_repo.fetch_school_by_id(norm_id)
                if norm_id
                else legacy_school_repo.fetch_school_by_code(norm_code)  # type: ignore[arg-type]
            )
        except Exception as exc:
            logger.exception("Legacy school lookup failed during ERP onboarding")
            raise SyncError(
                "Unable to query authoritative school registration database. Please retry shortly.",
                error_code="LEGACY_REGISTRY_UNREACHABLE",
            ) from exc

        if legacy_rec is None:
            raise NotFoundError(
                "School not found in school_registry or authoritative attendance registry.",
                error_code="SCHOOL_NOT_FOUND",
            )

        try:
            legacy_uuid = str(uuid.UUID((legacy_rec.id or "").strip()))
        except (ValueError, AttributeError) as exc:
            raise ValidationError("Authoritative school record has an invalid UUID.") from exc

        legacy_code = (legacy_rec.school_code or "").strip().upper()
        if not legacy_code:
            raise ValidationError("Authoritative school record is missing school_code.")

        # 1. Enforce staging test-school allowlist BEFORE any write or staff sync
        self._enforce_allowlist(legacy_code)

        # 2. Check existing school_registry state & eligibility before onboarding
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                pre_existing_id = self._school_repo.get_by_id(cur, legacy_uuid)
                pre_existing_code = self._school_repo.get_by_code(cur, legacy_code)

        if pre_existing_code is not None and pre_existing_code.id != legacy_uuid:
            raise ConflictError(
                f"School code '{legacy_code}' is already registered under a different ERP UUID ({pre_existing_code.id}). Duplicate school onboarding blocked.",
                error_code="SCHOOL_CODE_UUID_CONFLICT",
            )

        leg_status = (legacy_rec.status or "INACTIVE").strip().upper()
        leg_approval = (legacy_rec.approval_status or "PENDING").strip().upper()
        if pre_existing_id is None and (leg_status != "ACTIVE" or leg_approval != "APPROVED"):
            raise ConflictError(
                f"School '{legacy_code}' is not eligible for ERP onboarding (status: {leg_status}, approval: {leg_approval}). Approve and activate the school first.",
                error_code="SCHOOL_NOT_ELIGIBLE_FOR_ERP",
            )

        # 3. Fetch ONLY this school's staff/admin identities from read-only legacy DB before opening ERP write tx
        try:
            school_staff = legacy_staff_repo.fetch_staff_for_school(legacy_uuid)
        except Exception as exc:
            logger.exception("Legacy staff lookup failed during ERP onboarding")
            raise SyncError(
                "Unable to synchronize school staff identities from authoritative attendance database.",
                error_code="LEGACY_STAFF_SYNC_FAILED",
            ) from exc

        # 4. Atomic, advisory-locked ERP registry transaction (prevents concurrent double-onboarding)
        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s));", (f"erp_onboard:{legacy_uuid}",))

                existing_locked = self._school_repo.get_by_id(cur, legacy_uuid, for_update=True)
                existing_by_code = self._school_repo.get_by_code(cur, legacy_code)
                if existing_by_code is not None and existing_by_code.id != legacy_uuid:
                    raise ConflictError(
                        f"School code '{legacy_code}' is already registered under ERP UUID {existing_by_code.id}.",
                        error_code="SCHOOL_CODE_UUID_CONFLICT",
                    )

                if existing_locked is not None and not force_resync:
                    return {
                        "onboarded": True,
                        "already_onboarded": True,
                        "sync_status": "ALREADY_SYNCHRONIZED",
                        "legacy_school_id": existing_locked.id,
                        "erp_school_id": existing_locked.id,
                        "school": _serialize_school_row(existing_locked),
                        "school_sync": None,
                        "staff_sync": None,
                    }

                school_summary = self._school_sync.sync_records(
                    cur,
                    [legacy_rec],
                    dry_run=False,
                    scope_school_id=legacy_uuid,
                )
                if school_summary.conflicts > 0 or school_summary.rejected > 0:
                    raise ConflictError(
                        f"School registry synchronization failed for '{legacy_code}'.",
                        error_code="SCHOOL_REGISTRY_SYNC_FAILED",
                    )

                staff_summary = self._staff_sync.sync_records(
                    cur,
                    school_staff,
                    dry_run=False,
                    scope_school_id=legacy_uuid,
                )

                synced_row = self._school_repo.get_by_id(cur, legacy_uuid)
                if synced_row is None:
                    raise SyncError("School synchronization completed without producing a registry record.")

                action_name = "SCHOOL_RESYNCED" if existing_locked is not None else "SCHOOL_ONBOARDED"
                self._audit_repo.insert_platform_audit(
                    cur,
                    actor_user_id=norm_actor,
                    actor_role=actor_role,
                    action=action_name,
                    category="REGISTRY_SYNC",
                    result="SUCCESS",
                    severity="INFO",
                    target_type="SCHOOL_REGISTRY",
                    target_id=synced_row.id,
                    target_code=synced_row.school_code,
                    details={
                        "legacy_school_id": legacy_uuid,
                        "erp_school_id": synced_row.id,
                        "school_code": synced_row.school_code,
                        "school_sync": school_summary.to_dict(),
                        "staff_sync": staff_summary.to_dict(),
                    },
                    ip_address=ip_address,
                    request_id=request_id,
                )

        return {
            "onboarded": True,
            "already_onboarded": existing_locked is not None,
            "sync_status": "RESYNCHRONIZED" if existing_locked is not None else "ONBOARDED",
            "legacy_school_id": synced_row.id,
            "erp_school_id": synced_row.id,
            "school": _serialize_school_row(synced_row),
            "school_sync": school_summary.to_dict(),
            "staff_sync": staff_summary.to_dict(),
        }
