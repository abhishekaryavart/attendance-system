"""Idempotent synchronization of legacy teachers and school admins into erp_db.staff_registry."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field

from app.legacy.staff_repository import LegacyStaffRecord
from app.repositories.school_registry_repository import ERPSchoolRow, SchoolRegistryRepository
from app.repositories.staff_registry_repository import ERPStaffRow, StaffRegistryRepository

logger = logging.getLogger("erp_backend.sync.staff")

_VALID_STAFF_STATUSES = frozenset({"active", "inactive", "on_leave", "archived", "suspended"})


def _map_legacy_staff_role(source_table: str, raw_role: str | None) -> tuple[str | None, str | None]:
    """Return (mapped_role, skip_or_reject_reason)."""
    r = (raw_role or "").strip().upper()
    if source_table == "teachers":
        if r in ("TEACHER", "QR_STAFF"):
            return r, None
        return None, "UNSUPPORTED_TEACHER_ROLE"
    if source_table == "admin_users":
        if r in ("SUPER_ADMIN", "SUPERADMIN"):
            return None, "PLATFORM_SUPER_ADMIN"
        if r in ("ADMIN", "TEACHER_ADMIN", "TEACHERADMIN"):
            return "TEACHER_ADMIN", None
        if r in ("STAFF", "QR_OPERATOR", "QROPERATOR", "OPERATOR"):
            return "QR_OPERATOR", None
        return None, "UNSUPPORTED_ADMIN_ROLE"
    return None, "UNSUPPORTED_SOURCE_TABLE"


@dataclass
class StaffSyncSummary:
    dry_run: bool
    source_total: int = 0
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    skipped_platform_admins: int = 0
    rejected: int = 0
    conflicts: int = 0
    missing_from_source: list[str] = field(default_factory=list)
    rejected_details: list[dict[str, str]] = field(default_factory=list)
    conflict_details: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "dry_run": self.dry_run,
            "source_total": self.source_total,
            "inserted": self.inserted,
            "updated": self.updated,
            "unchanged": self.unchanged,
            "skipped_platform_admins": self.skipped_platform_admins,
            "rejected": self.rejected,
            "conflicts": self.conflicts,
            "missing_from_source_count": len(self.missing_from_source),
            "missing_from_source": self.missing_from_source,
            "rejected_details": self.rejected_details,
            "conflict_details": self.conflict_details,
        }


class StaffSyncService:
    """Synchronizes teachers and school-scoped admins into staff_registry."""

    def __init__(
        self,
        staff_repo: StaffRegistryRepository | None = None,
        school_repo: SchoolRegistryRepository | None = None,
    ) -> None:
        self._staff_repo = staff_repo or StaffRegistryRepository()
        self._school_repo = school_repo or SchoolRegistryRepository()

    def sync_records(
        self,
        cur,
        source_records: list[LegacyStaffRecord],
        *,
        dry_run: bool = False,
        projected_schools: dict[str, ERPSchoolRow] | None = None,
        scope_school_id: str | None = None,
    ) -> StaffSyncSummary:
        summary = StaffSyncSummary(dry_run=dry_run, source_total=len(source_records))

        if projected_schools is not None:
            school_map = dict(projected_schools)
        elif scope_school_id:
            one_school = self._school_repo.get_by_id(cur, scope_school_id)
            school_map = {one_school.id: one_school} if one_school is not None else {}
        else:
            school_map = {row.id: row for row in self._school_repo.list_all(cur)}

        existing_staff = (
            self._staff_repo.list_by_school(cur, scope_school_id, for_update=not dry_run)
            if scope_school_id
            else self._staff_repo.list_all(cur, for_update=not dry_run)
        )
        by_id: dict[str, ERPStaffRow] = {row.id: row for row in existing_staff}
        by_school_code: dict[tuple[str, str], ERPStaffRow] = {
            (row.school_id, row.staff_code.upper()): row for row in existing_staff
        }

        seen_source_ids: set[str] = set()
        seen_source_school_codes: set[tuple[str, str]] = set()
        matched_erp_ids: set[str] = set()

        for rec in source_records:
            raw_code = (rec.staff_code or "").strip()
            norm_code_key = raw_code.upper()

            mapped_role, role_reason = _map_legacy_staff_role(rec.source_table, rec.raw_role)
            if role_reason == "PLATFORM_SUPER_ADMIN":
                summary.skipped_platform_admins += 1
                continue
            if mapped_role is None:
                summary.rejected += 1
                summary.rejected_details.append({"staff_code": raw_code or "UNKNOWN", "reason": role_reason or "INVALID_ROLE"})
                continue

            try:
                norm_id = str(uuid.UUID((rec.id or "").strip()))
            except (ValueError, AttributeError):
                summary.rejected += 1
                summary.rejected_details.append({"staff_code": raw_code or "UNKNOWN", "reason": "INVALID_STAFF_UUID"})
                continue

            try:
                norm_school_id = str(uuid.UUID((rec.school_id or "").strip()))
            except (ValueError, AttributeError):
                summary.rejected += 1
                summary.rejected_details.append({"staff_code": raw_code or "UNKNOWN", "reason": "MISSING_OR_INVALID_SCHOOL_ID"})
                continue

            school_row = school_map.get(norm_school_id)
            if school_row is None:
                summary.rejected += 1
                summary.rejected_details.append({"staff_code": raw_code or "UNKNOWN", "reason": "SCHOOL_NOT_IN_ERP_REGISTRY"})
                continue

            full_name = (rec.full_name or "").strip()
            if not raw_code or len(raw_code) > 40 or not full_name or len(full_name) > 100:
                summary.rejected += 1
                summary.rejected_details.append({"staff_code": raw_code or "UNKNOWN", "reason": "INVALID_CODE_OR_NAME"})
                continue

            status = (rec.status or "active").strip().lower()
            if status not in _VALID_STAFF_STATUSES:
                summary.rejected += 1
                summary.rejected_details.append({"staff_code": raw_code, "reason": "INVALID_STAFF_STATUS"})
                continue

            # Source duplicate checks
            if norm_id in seen_source_ids:
                summary.conflicts += 1
                summary.conflict_details.append({"staff_code": raw_code, "reason": "DUPLICATE_SOURCE_STAFF_ID"})
                continue
            if (norm_school_id, norm_code_key) in seen_source_school_codes:
                summary.conflicts += 1
                summary.conflict_details.append({"staff_code": raw_code, "reason": "DUPLICATE_SOURCE_STAFF_CODE"})
                continue
            seen_source_ids.add(norm_id)
            seen_source_school_codes.add((norm_school_id, norm_code_key))

            existing = by_id.get(norm_id)
            if existing is not None and existing.school_id != norm_school_id:
                summary.conflicts += 1
                summary.conflict_details.append({"staff_code": raw_code, "reason": "CROSS_SCHOOL_STAFF_TRANSFER_BLOCKED"})
                continue

            existing_code_row = by_school_code.get((norm_school_id, norm_code_key))
            if existing_code_row is not None and existing_code_row.id != norm_id:
                summary.conflicts += 1
                summary.conflict_details.append({"staff_code": raw_code, "reason": "SCHOOL_STAFF_CODE_UUID_CONFLICT"})
                continue

            # Permanent staff_code & source_table: never silently rename or rebind an existing ERP staff identity.
            if existing is not None and existing.source_table != rec.source_table:
                matched_erp_ids.add(norm_id)
                summary.conflicts += 1
                summary.conflict_details.append(
                    {
                        "staff_id": norm_id,
                        "staff_code": existing.staff_code,
                        "source_table": existing.source_table,
                        "legacy_source_table": rec.source_table,
                        "reason": "STAFF_SOURCE_TABLE_MISMATCH_QUARANTINED",
                        "action": "MANUAL_REVIEW_REQUIRED",
                    }
                )
                logger.warning(
                    "Legacy staff source_table mismatch quarantined for manual review",
                    extra={"staff_id": norm_id, "erp_source": existing.source_table, "legacy_source": rec.source_table},
                )
                continue

            if existing is not None and existing.staff_code != raw_code:
                matched_erp_ids.add(norm_id)
                summary.conflicts += 1
                summary.conflict_details.append(
                    {
                        "staff_id": norm_id,
                        "staff_code": existing.staff_code,
                        "legacy_staff_code": raw_code,
                        "reason": "STAFF_CODE_MISMATCH_QUARANTINED",
                        "action": "MANUAL_REVIEW_REQUIRED",
                    }
                )
                logger.warning(
                    "Legacy staff_code mismatch quarantined for manual review",
                    extra={"staff_id": norm_id, "erp_staff_code": existing.staff_code, "legacy_staff_code": raw_code},
                )
                continue

            dept = rec.department.strip()[:100] if rec.department else None
            desig = rec.designation.strip()[:100] if rec.designation else None

            if existing is None:
                if not dry_run:
                    self._staff_repo.insert_staff(
                        cur,
                        staff_id=norm_id,
                        school_id=norm_school_id,
                        staff_code=raw_code,
                        source_table=rec.source_table,
                        full_name=full_name,
                        role=mapped_role,
                        department=dept,
                        designation=desig,
                        status=status,
                        is_test=school_row.is_test,
                        legacy_updated_at=rec.updated_at,
                    )
                matched_erp_ids.add(norm_id)
                summary.inserted += 1
            else:
                matched_erp_ids.add(norm_id)
                changed = (
                    existing.full_name != full_name
                    or existing.role != mapped_role
                    or existing.department != dept
                    or existing.designation != desig
                    or existing.status != status
                    or existing.legacy_updated_at != rec.updated_at
                )
                if changed:
                    if not dry_run:
                        self._staff_repo.update_legacy_fields(
                            cur,
                            staff_id=norm_id,
                            school_id=norm_school_id,
                            full_name=full_name,
                            role=mapped_role,
                            department=dept,
                            designation=desig,
                            status=status,
                            legacy_updated_at=rec.updated_at,
                        )
                    summary.updated += 1
                else:
                    summary.unchanged += 1

        for row in existing_staff:
            if row.id not in matched_erp_ids:
                summary.missing_from_source.append(row.staff_code)

        logger.info("Staff registry synchronization evaluated", extra=summary.to_dict())
        return summary

