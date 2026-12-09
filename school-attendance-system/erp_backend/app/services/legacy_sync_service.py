"""Orchestrates locked, atomic legacy->ERP school and staff synchronization."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from app.database.pool import DatabaseManager
from app.legacy.connection import LegacyDatabaseManager
from app.legacy.school_repository import LegacySchoolRepository
from app.legacy.staff_repository import LegacyStaffRepository
from app.repositories.audit_repository import AuditRepository
from app.repositories.school_registry_repository import ERPSchoolRow, SchoolRegistryRepository
from app.repositories.staff_registry_repository import StaffRegistryRepository
from app.services.school_sync_service import SchoolSyncService
from app.services.staff_sync_service import StaffSyncService
from app.utils.exceptions import SyncAlreadyRunningError

logger = logging.getLogger("erp_backend.sync")

# Dedicated advisory lock ID for legacy sync (separate from migration lock)
LEGACY_SYNC_ADVISORY_LOCK_ID = 749201836452110
SYSTEM_SYNC_ACTOR_UUID = "00000000-0000-0000-0000-000000000001"


class LegacySyncService:
    """Coordinates school-first, advisory-locked legacy registry synchronization."""

    def __init__(
        self,
        erp_db: DatabaseManager,
        legacy_db: LegacyDatabaseManager,
        *,
        confirmed_test_codes: tuple[str, ...] = (),
        allowed_school_codes: tuple[str, ...] | frozenset[str] | set[str] | None = None,
        batch_size: int = 200,
    ) -> None:
        self._erp_db = erp_db
        self._legacy_db = legacy_db
        self._batch_size = batch_size
        self._legacy_school_repo = LegacySchoolRepository(legacy_db)
        self._legacy_staff_repo = LegacyStaffRepository(legacy_db)
        self._erp_school_repo = SchoolRegistryRepository()
        self._erp_staff_repo = StaffRegistryRepository()
        self._audit_repo = AuditRepository()
        self._allowed_school_codes: frozenset[str] | None = (
            frozenset(str(c).strip().upper() for c in allowed_school_codes if str(c).strip())
            if allowed_school_codes is not None
            else None
        )
        self._school_sync = SchoolSyncService(
            repo=self._erp_school_repo,
            confirmed_test_codes=confirmed_test_codes,
        )
        self._staff_sync = StaffSyncService(
            staff_repo=self._erp_staff_repo,
            school_repo=self._erp_school_repo,
        )

    def _filter_schools_for_scope(self, records):
        if self._allowed_school_codes is None:
            return records, set(), 0
        kept = []
        allowed_ids: set[str] = set()
        for rec in records:
            code = (rec.school_code or "").strip().upper()
            if code in self._allowed_school_codes:
                kept.append(rec)
                try:
                    allowed_ids.add(str(uuid.UUID((rec.id or "").strip())))
                except (ValueError, AttributeError):
                    pass
        return kept, allowed_ids, len(records) - len(kept)

    def _filter_staff_for_scope(self, records, allowed_school_ids: set[str]):
        if self._allowed_school_codes is None:
            return records, 0
        kept = []
        for rec in records:
            try:
                sid = str(uuid.UUID((rec.school_id or "").strip()))
            except (ValueError, AttributeError):
                continue
            if sid in allowed_school_ids:
                kept.append(rec)
        return kept, len(records) - len(kept)

    def run(
        self,
        *,
        sync_schools: bool = True,
        sync_staff: bool = True,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        if not sync_schools and not sync_staff:
            raise ValueError("At least one of sync_schools or sync_staff must be True.")

        # 1. Fetch read-only legacy snapshots BEFORE mutating anything in erp_db.
        legacy_schools = self._legacy_school_repo.fetch_all_schools(self._batch_size) if sync_schools else []
        legacy_staff = self._legacy_staff_repo.fetch_all_staff(self._batch_size) if sync_staff else []

        legacy_schools, allowed_school_ids, filtered_schools = self._filter_schools_for_scope(legacy_schools)

        result: dict[str, Any] = {
            "dry_run": dry_run,
            "schools": None,
            "staff": None,
        }
        if self._allowed_school_codes is not None:
            result["staging_filter"] = {
                "enabled": True,
                "filtered_non_allowed_schools": filtered_schools,
                "filtered_non_allowed_staff": 0,
            }

        # 2. Acquire non-blocking advisory lock so overlapping sync runs fail fast.
        with self._erp_db.connection() as lock_conn:
            with lock_conn.cursor() as lock_cur:
                lock_cur.execute("SELECT pg_try_advisory_lock(%s);", (LEGACY_SYNC_ADVISORY_LOCK_ID,))
                acquired = bool(lock_cur.fetchone()[0])
                lock_conn.commit()
            if not acquired:
                raise SyncAlreadyRunningError("Another legacy synchronization process is currently running.")

            try:
                if dry_run:
                    with self._erp_db.connection() as read_conn:
                        with read_conn.cursor() as cur:
                            projected: dict[str, ERPSchoolRow] | None = None
                            if sync_schools:
                                school_summary = self._school_sync.sync_records(cur, legacy_schools, dry_run=True)
                                result["schools"] = school_summary.to_dict()
                                # Project schools for accurate dry-run staff preview
                                existing_map = {r.id: r for r in self._erp_school_repo.list_all(cur)}
                                for rec in legacy_schools:
                                    if rec.id and rec.school_code:
                                        try:
                                            uid = str(uuid.UUID(rec.id.strip()))
                                            existing_map.setdefault(
                                                uid,
                                                ERPSchoolRow(
                                                    id=uid,
                                                    school_code=rec.school_code.strip().upper(),
                                                    school_name=(rec.school_name or "").strip(),
                                                    status=(rec.status or "INACTIVE").strip().upper(),
                                                    approval_status=(rec.approval_status or "PENDING").strip().upper(),
                                                    official_email=rec.official_email,
                                                    official_phone=rec.official_phone,
                                                    city=rec.city,
                                                    state=rec.state,
                                                    is_test=False,
                                                    legacy_updated_at=rec.updated_at,
                                                ),
                                            )
                                        except ValueError:
                                            pass
                                projected = existing_map
                            if sync_staff:
                                scoped_staff = legacy_staff
                                if self._allowed_school_codes is not None:
                                    db_allowed_ids = {
                                        row.id
                                        for row in self._erp_school_repo.list_all(cur)
                                        if row.school_code.strip().upper() in self._allowed_school_codes
                                    }
                                    scoped_staff, filtered_staff = self._filter_staff_for_scope(
                                        legacy_staff, allowed_school_ids | db_allowed_ids
                                    )
                                    result["staging_filter"]["filtered_non_allowed_staff"] = filtered_staff
                                staff_summary = self._staff_sync.sync_records(
                                    cur,
                                    scoped_staff,
                                    dry_run=True,
                                    projected_schools=projected,
                                )
                                result["staff"] = staff_summary.to_dict()
                else:
                    with self._erp_db.transaction() as tx_conn:
                        with tx_conn.cursor() as cur:
                            if sync_schools:
                                school_summary = self._school_sync.sync_records(cur, legacy_schools, dry_run=False)
                                result["schools"] = school_summary.to_dict()
                            if sync_staff:
                                scoped_staff = legacy_staff
                                if self._allowed_school_codes is not None:
                                    db_allowed_ids = {
                                        row.id
                                        for row in self._erp_school_repo.list_all(cur)
                                        if row.school_code.strip().upper() in self._allowed_school_codes
                                    }
                                    scoped_staff, filtered_staff = self._filter_staff_for_scope(
                                        legacy_staff, allowed_school_ids | db_allowed_ids
                                    )
                                    result["staging_filter"]["filtered_non_allowed_staff"] = filtered_staff
                                staff_summary = self._staff_sync.sync_records(cur, scoped_staff, dry_run=False)
                                result["staff"] = staff_summary.to_dict()

                            self._audit_repo.insert_platform_audit(
                                cur,
                                actor_user_id=SYSTEM_SYNC_ACTOR_UUID,
                                actor_role="SYSTEM_SYNC",
                                action="LEGACY_SYNC_COMPLETED",
                                category="REGISTRY_SYNC",
                                result="SUCCESS",
                                severity="INFO",
                                target_type="REGISTRY_SYNC",
                                details={
                                    "schools_summary": result["schools"],
                                    "staff_summary": result["staff"],
                                    **({"staging_filter": result["staging_filter"]} if "staging_filter" in result else {}),
                                },
                            )
            finally:
                try:
                    with lock_conn.cursor() as unlock_cur:
                        unlock_cur.execute("SELECT pg_advisory_unlock(%s);", (LEGACY_SYNC_ADVISORY_LOCK_ID,))
                    lock_conn.commit()
                except Exception:  # noqa: BLE001
                    lock_conn.rollback()

        return result

