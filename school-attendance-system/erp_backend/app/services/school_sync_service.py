"""Idempotent synchronization of legacy attendance_db.schools into erp_db.school_registry."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field

from app.legacy.school_repository import LegacySchoolRecord
from app.repositories.school_registry_repository import ERPSchoolRow, SchoolRegistryRepository

logger = logging.getLogger("erp_backend.sync.schools")

_VALID_SCHOOL_STATUSES = frozenset({"ACTIVE", "INACTIVE", "DEACTIVATED", "REJECTED"})
_VALID_APPROVAL_STATUSES = frozenset({"PENDING", "APPROVED", "REJECTED"})


@dataclass
class SchoolSyncSummary:
    dry_run: bool
    source_total: int = 0
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    rejected: int = 0
    conflicts: int = 0
    test_schools_classified: int = 0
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
            "rejected": self.rejected,
            "conflicts": self.conflicts,
            "test_schools_classified": self.test_schools_classified,
            "missing_from_source_count": len(self.missing_from_source),
            "missing_from_source": self.missing_from_source,
            "rejected_details": self.rejected_details,
            "conflict_details": self.conflict_details,
        }


class SchoolSyncService:
    """Synchronizes schools from legacy read-only snapshot into school_registry."""

    def __init__(
        self,
        repo: SchoolRegistryRepository | None = None,
        confirmed_test_codes: tuple[str, ...] | frozenset[str] = (),
    ) -> None:
        self._repo = repo or SchoolRegistryRepository()
        self._confirmed_test_codes = frozenset(c.strip().upper() for c in confirmed_test_codes if c and c.strip())

    def sync_records(
        self,
        cur,
        source_records: list[LegacySchoolRecord],
        *,
        dry_run: bool = False,
        scope_school_id: str | None = None,
    ) -> SchoolSyncSummary:
        summary = SchoolSyncSummary(dry_run=dry_run, source_total=len(source_records))

        if scope_school_id:
            existing_rows: list[ERPSchoolRow] = []
            seen_existing_ids: set[str] = set()
            by_id_row = self._repo.get_by_id(cur, scope_school_id, for_update=not dry_run)
            if by_id_row is not None:
                existing_rows.append(by_id_row)
                seen_existing_ids.add(by_id_row.id)
            for rec in source_records:
                code_u = (rec.school_code or "").strip().upper()
                if code_u:
                    by_code_row = self._repo.get_by_code(cur, code_u)
                    if by_code_row is not None and by_code_row.id not in seen_existing_ids:
                        existing_rows.append(by_code_row)
                        seen_existing_ids.add(by_code_row.id)
        else:
            existing_rows = self._repo.list_all(cur, for_update=not dry_run)
        by_id: dict[str, ERPSchoolRow] = {row.id: row for row in existing_rows}
        by_code: dict[str, ERPSchoolRow] = {row.school_code.upper(): row for row in existing_rows}

        seen_source_ids: dict[str, str] = {}
        seen_source_codes: dict[str, str] = {}
        matched_erp_ids: set[str] = set()

        for rec in source_records:
            raw_id = (rec.id or "").strip()
            raw_code = (rec.school_code or "").strip().upper()
            raw_name = (rec.school_name or "").strip()

            # 1. Validate required identity fields
            try:
                norm_id = str(uuid.UUID(raw_id))
            except (ValueError, AttributeError):
                summary.rejected += 1
                summary.rejected_details.append({"school_code": raw_code or "UNKNOWN", "reason": "INVALID_UUID"})
                continue

            if not raw_code or len(raw_code) > 40:
                summary.rejected += 1
                summary.rejected_details.append({"school_id": norm_id, "reason": "INVALID_SCHOOL_CODE"})
                continue

            if not raw_name or len(raw_name) > 200:
                summary.rejected += 1
                summary.rejected_details.append({"school_code": raw_code, "reason": "INVALID_SCHOOL_NAME"})
                continue

            status = (rec.status or "INACTIVE").strip().upper()
            approval = (rec.approval_status or "PENDING").strip().upper()
            if status not in _VALID_SCHOOL_STATUSES or approval not in _VALID_APPROVAL_STATUSES:
                summary.rejected += 1
                summary.rejected_details.append({"school_code": raw_code, "reason": "INVALID_STATUS_OR_APPROVAL"})
                continue

            # 2. Detect duplicates inside legacy snapshot
            if norm_id in seen_source_ids:
                summary.conflicts += 1
                summary.conflict_details.append({"school_code": raw_code, "reason": "DUPLICATE_SOURCE_ID"})
                continue
            if raw_code in seen_source_codes:
                summary.conflicts += 1
                summary.conflict_details.append({"school_code": raw_code, "reason": "DUPLICATE_SOURCE_CODE"})
                continue
            seen_source_ids[norm_id] = raw_code
            seen_source_codes[raw_code] = norm_id

            # 3. Check identifier conflicts against existing ERP registry
            existing = by_id.get(norm_id)
            existing_by_code = by_code.get(raw_code)
            if existing_by_code is not None and existing_by_code.id != norm_id:
                summary.conflicts += 1
                summary.conflict_details.append({"school_code": raw_code, "reason": "SCHOOL_CODE_UUID_CONFLICT"})
                continue

            email = rec.official_email.strip()[:255] if rec.official_email else None
            phone = rec.official_phone.strip()[:20] if rec.official_phone else None
            city = rec.city.strip()[:100] if rec.city else None
            state = rec.state.strip()[:100] if rec.state else None

            if existing is None:
                # Exact confirmed test-school classification only (never prefix inference)
                is_test = raw_code in self._confirmed_test_codes
                if is_test:
                    summary.test_schools_classified += 1
                if not dry_run:
                    self._repo.insert_school(
                        cur,
                        school_id=norm_id,
                        school_code=raw_code,
                        school_name=raw_name,
                        status=status,
                        approval_status=approval,
                        official_email=email,
                        official_phone=phone,
                        city=city,
                        state=state,
                        is_test=is_test,
                        legacy_updated_at=rec.updated_at,
                    )
                new_row = ERPSchoolRow(
                    id=norm_id,
                    school_code=raw_code,
                    school_name=raw_name,
                    status=status,
                    approval_status=approval,
                    official_email=email,
                    official_phone=phone,
                    city=city,
                    state=state,
                    is_test=is_test,
                    legacy_updated_at=rec.updated_at,
                )
                by_id[norm_id] = new_row
                by_code[raw_code] = new_row
                matched_erp_ids.add(norm_id)
                summary.inserted += 1
            else:
                matched_erp_ids.add(norm_id)
                if existing.is_test:
                    summary.test_schools_classified += 1

                # Permanent school_code: never silently rename an existing ERP school identity.
                if existing.school_code != raw_code:
                    summary.conflicts += 1
                    summary.conflict_details.append(
                        {
                            "school_id": norm_id,
                            "school_code": existing.school_code,
                            "legacy_school_code": raw_code,
                            "reason": "SCHOOL_CODE_MISMATCH_QUARANTINED",
                            "action": "MANUAL_REVIEW_REQUIRED",
                        }
                    )
                    logger.warning(
                        "Legacy school_code mismatch quarantined for manual review",
                        extra={"school_id": norm_id, "erp_school_code": existing.school_code, "legacy_school_code": raw_code},
                    )
                    continue
                overridden = frozenset(existing.erp_overridden_fields or ())
                target_name = existing.school_name if "school_name" in overridden else raw_name
                target_email = existing.official_email if "official_email" in overridden else email
                target_phone = existing.official_phone if "official_phone" in overridden else phone
                target_city = existing.city if "city" in overridden else city
                target_state = existing.state if "state" in overridden else state

                changed = (
                    existing.school_name != target_name
                    or existing.status != status
                    or existing.approval_status != approval
                    or existing.official_email != target_email
                    or existing.official_phone != target_phone
                    or existing.city != target_city
                    or existing.state != target_state
                    or existing.legacy_updated_at != rec.updated_at
                )
                if changed:
                    if not dry_run:
                        self._repo.update_legacy_fields(
                            cur,
                            school_id=norm_id,
                            school_name=target_name,
                            status=status,
                            approval_status=approval,
                            official_email=target_email,
                            official_phone=target_phone,
                            city=target_city,
                            state=target_state,
                            legacy_updated_at=rec.updated_at,
                        )
                    summary.updated += 1
                else:
                    summary.unchanged += 1

        if not scope_school_id:
            for row in existing_rows:
                if row.id not in matched_erp_ids:
                    summary.missing_from_source.append(row.school_code)

        logger.info("School registry synchronization evaluated", extra=summary.to_dict())
        return summary

