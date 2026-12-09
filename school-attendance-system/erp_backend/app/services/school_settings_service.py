"""Centralized School Settings, Branding Preferences & Restricted Signatory Service."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Callable

import psycopg2

from app.database.pool import DatabaseManager, sanitize_db_error
from app.legacy.connection import LegacyDatabaseManager
from app.legacy.school_repository import LegacySchoolRecord, LegacySchoolRepository
from app.repositories.audit_repository import AuditRepository
from app.repositories.file_repository import FileRow
from app.repositories.school_branding_repository import (
    ASSET_CATEGORY_TO_COLUMN,
    EDITABLE_BRANDING_PREF_COLUMNS,
    SchoolBrandingRepository,
    SchoolBrandingRow,
)
from app.repositories.school_registry_repository import (
    EDITABLE_SETTINGS_COLUMNS,
    LEGACY_OVERRIDABLE_FIELDS,
    ERPSchoolRow,
    SchoolRegistryRepository,
)
from app.services.file_storage_service import (
    SIGNATORY_BRANDING_CATEGORIES,
    FileStorageService,
    serialize_file_metadata,
)
from app.services.school_branding_service import SchoolBrandingService, _format_address_display
from app.utils.exceptions import DatabaseError, ForbiddenError, NotFoundError, ValidationError
from app.utils.validators import parse_uuid

_UDISE_RE = re.compile(r"^[0-9]{11}$")
_PHONE_RE = re.compile(r"^[0-9+()\-\s]{6,20}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_URL_RE = re.compile(r"^https?://[^\s/$.?#].[^\s]*$", re.IGNORECASE)
_PINCODE_RE = re.compile(r"^[A-Za-z0-9\-\s]{4,20}$")

_IMMUTABLE_OR_SYSTEM_KEYS = frozenset(
    {
        "id",
        "school_id",
        "school_code",
        "status",
        "approval_status",
        "is_test",
        "legacy_updated_at",
        "erp_overridden_fields",
        "synced_at",
        "created_at",
        "updated_at",
    }
)

_ASSET_URL_SLUGS: dict[str, str] = {
    "LOGO": "LOGO",
    "PRINCIPAL_SIGNATURE": "PRINCIPAL_SIGNATURE",
    "PRINCIPAL-SIGNATURE": "PRINCIPAL_SIGNATURE",
    "AUTHORIZED_SIGNATURE": "AUTHORIZED_SIGNATURE",
    "AUTHORIZED-SIGNATURE": "AUTHORIZED_SIGNATURE",
    "SCHOOL_STAMP": "SCHOOL_STAMP",
    "SCHOOL-STAMP": "SCHOOL_STAMP",
}

_MAX_LENGTHS: dict[str, int] = {
    "school_name": 200,
    "registration_no": 100,
    "affiliation_board": 100,
    "affiliation_no": 100,
    "tagline": 250,
    "principal_name": 150,
    "official_phone": 20,
    "alternate_phone": 20,
    "official_email": 255,
    "website": 255,
    "address_line1": 200,
    "address_line2": 200,
    "village_locality": 120,
    "city": 100,
    "district": 100,
    "state": 100,
    "pincode": 20,
    "country": 100,
}


def normalize_signatory_asset_category(raw_type: str) -> str:
    clean = (raw_type or "").strip().upper()
    cat = _ASSET_URL_SLUGS.get(clean)
    if not cat or cat not in SIGNATORY_BRANDING_CATEGORIES:
        raise ValidationError(
            "asset_type must be principal-signature, authorized-signature, or school-stamp.",
            error_code="INVALID_BRANDING_ASSET_TYPE",
        )
    return cat


class SchoolSettingsService:
    """Manages centralized school profile settings, legacy-sync ownership, branding prefs, and private assets."""

    def __init__(
        self,
        db: DatabaseManager,
        *,
        file_storage: FileStorageService,
        branding_service: SchoolBrandingService,
        school_repo: SchoolRegistryRepository | None = None,
        branding_repo: SchoolBrandingRepository | None = None,
        audit_repo: AuditRepository | None = None,
        legacy_db_url: str | None = None,
        legacy_school_fetcher: Callable[[str], LegacySchoolRecord | None] | None = None,
        allowed_school_codes: tuple[str, ...] | frozenset[str] | set[str] | None = None,
    ) -> None:
        self._db = db
        self._file_storage = file_storage
        self._branding_service = branding_service
        self._school_repo = school_repo or SchoolRegistryRepository()
        self._branding_repo = branding_repo or SchoolBrandingRepository()
        self._audit_repo = audit_repo or AuditRepository()
        self._legacy_db_url = legacy_db_url
        self._legacy_school_fetcher = legacy_school_fetcher
        self._allowed_school_codes: frozenset[str] | None = (
            frozenset(str(c).strip().upper() for c in allowed_school_codes if str(c).strip())
            if allowed_school_codes is not None
            else None
        )

    def _serialize_settings(
        self,
        cur,
        *,
        school: ERPSchoolRow,
        branding: SchoolBrandingRow | None,
    ) -> dict[str, Any]:
        payload = self._branding_service.build_branding_payload_in_cursor(
            cur,
            school=school,
            branding=branding,
            include_signatory_assets=False,
        )
        return {
            "school_id": school.id,
            "school_code": school.school_code,
            "status": school.status,
            "approval_status": school.approval_status,
            "school_name": school.school_name,
            "udise_code": school.udise_code,
            "registration_no": school.registration_no,
            "affiliation_board": school.affiliation_board,
            "affiliation_no": school.affiliation_no,
            "establishment_year": school.establishment_year,
            "tagline": school.tagline,
            "principal_name": school.principal_name,
            "official_phone": school.official_phone,
            "alternate_phone": school.alternate_phone,
            "official_email": school.official_email,
            "website": school.website,
            "address_line1": school.address_line1,
            "address_line2": school.address_line2,
            "village_locality": school.village_locality,
            "city": school.city,
            "district": school.district,
            "state": school.state,
            "pincode": school.pincode,
            "country": school.country,
            "address_display": _format_address_display(school),
            "erp_overridden_fields": list(school.erp_overridden_fields or ()),
            "legacy_overridable_fields": list(LEGACY_OVERRIDABLE_FIELDS),
            "legacy_updated_at": school.legacy_updated_at.isoformat() if school.legacy_updated_at else None,
            "updated_at": school.updated_at.isoformat() if school.updated_at else None,
            "branding": payload["branding"],
        }

    def get_settings(self, *, school_id: str) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                school = self._school_repo.get_by_id(cur, norm_school)
                if school is None:
                    raise NotFoundError("School not found.")
                branding = self._branding_repo.get_by_school(cur, norm_school)
                return self._serialize_settings(cur, school=school, branding=branding)

    @staticmethod
    def _validate_settings_patch(payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict) or not payload:
            raise ValidationError("Request body must be a non-empty JSON object.")

        for key in payload:
            if key in _IMMUTABLE_OR_SYSTEM_KEYS:
                raise ValidationError(
                    f"Field '{key}' is read-only or managed by platform/legacy governance.",
                    error_code="IMMUTABLE_FIELD_REJECTED",
                )
            if key not in EDITABLE_SETTINGS_COLUMNS:
                raise ValidationError(f"Unsupported school setting field '{key}'.")

        updates: dict[str, Any] = {}
        for key, raw_val in payload.items():
            if key == "school_name":
                if not isinstance(raw_val, str) or not raw_val.strip():
                    raise ValidationError("school_name must be a non-empty string.")
                val = raw_val.strip()
                if len(val) > _MAX_LENGTHS["school_name"]:
                    raise ValidationError("school_name exceeds maximum length of 200 characters.")
                updates[key] = val
                continue

            if key == "udise_code":
                if raw_val is None:
                    updates[key] = None
                    continue
                if not isinstance(raw_val, str):
                    raise ValidationError(
                        "UDISE+ code must be supplied as an 11-digit string preserving leading zeros.",
                        error_code="INVALID_UDISE_CODE",
                    )
                val = raw_val.strip()
                if not val:
                    updates[key] = None
                    continue
                if not _UDISE_RE.match(val):
                    raise ValidationError(
                        "UDISE+ code must be an exact 11-digit numeric string (e.g. '01234567890').",
                        error_code="INVALID_UDISE_CODE",
                    )
                updates[key] = val
                continue

            if key == "establishment_year":
                if raw_val is None or raw_val == "":
                    updates[key] = None
                    continue
                if isinstance(raw_val, bool):
                    raise ValidationError("establishment_year must be an integer year between 1800 and 2100.")
                try:
                    yr = int(raw_val)
                except (TypeError, ValueError) as exc:
                    raise ValidationError("establishment_year must be an integer year between 1800 and 2100.") from exc
                if yr < 1800 or yr > 2100:
                    raise ValidationError("establishment_year must be between 1800 and 2100.")
                updates[key] = yr
                continue

            if raw_val is None:
                updates[key] = None
                continue
            if not isinstance(raw_val, str):
                raise ValidationError(f"Field '{key}' must be a string or null.")
            val = raw_val.strip()
            if not val:
                updates[key] = None
                continue

            max_len = _MAX_LENGTHS.get(key, 200)
            if len(val) > max_len:
                raise ValidationError(f"Field '{key}' exceeds maximum length of {max_len} characters.")

            if key == "official_email" and not _EMAIL_RE.match(val):
                raise ValidationError("Invalid official_email format.", error_code="INVALID_EMAIL")
            if key in ("official_phone", "alternate_phone") and not _PHONE_RE.match(val):
                raise ValidationError(f"Invalid phone number format for '{key}'.", error_code="INVALID_PHONE")
            if key == "website" and not _URL_RE.match(val):
                raise ValidationError(
                    "Website URL must begin with http:// or https:// and contain a valid host.",
                    error_code="INVALID_WEBSITE_URL",
                )
            if key == "pincode" and not _PINCODE_RE.match(val):
                raise ValidationError("Invalid postal pincode format.", error_code="INVALID_PINCODE")
            updates[key] = val

        return updates

    def update_settings(
        self,
        *,
        school_id: str,
        payload: dict[str, Any],
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        updates = self._validate_settings_patch(payload)

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    existing = self._school_repo.get_by_id(cur, norm_school, for_update=True)
                    if existing is None:
                        raise NotFoundError("School not found.")

                    overridden = set(existing.erp_overridden_fields or ())
                    before_vals: dict[str, Any] = {}
                    after_vals: dict[str, Any] = {}
                    for col, new_val in updates.items():
                        old_val = getattr(existing, col, None)
                        before_vals[col] = old_val
                        after_vals[col] = new_val
                        if col in LEGACY_OVERRIDABLE_FIELDS and old_val != new_val:
                            overridden.add(col)

                    updated_school = self._school_repo.update_erp_settings(
                        cur,
                        school_id=norm_school,
                        updates=updates,
                        erp_overridden_fields=sorted(overridden),
                    )
                    branding = self._branding_repo.get_by_school(cur, norm_school)

                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action="SCHOOL_SETTINGS_UPDATED",
                        category="SCHOOL",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="SCHOOL",
                        entity_id=norm_school,
                        entity_code=updated_school.school_code,
                        details={
                            "updated_fields": sorted(updates.keys()),
                            "erp_overridden_fields": list(updated_school.erp_overridden_fields),
                            "before": before_vals,
                            "after": after_vals,
                        },
                        ip_address=ip_address,
                        request_id=request_id,
                    )
                    return self._serialize_settings(cur, school=updated_school, branding=branding)
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

    def _fetch_authoritative_legacy_record(self, school_id: str) -> LegacySchoolRecord:
        if self._legacy_school_fetcher is not None:
            rec = self._legacy_school_fetcher(school_id)
            if rec is None:
                raise NotFoundError(
                    "Authoritative legacy school record not found in attendance registry.",
                    error_code="LEGACY_SCHOOL_NOT_FOUND",
                )
            return rec

        url = (self._legacy_db_url or os.getenv("LEGACY_DB_READONLY_URL") or "").strip()
        if not url:
            raise DatabaseError(
                "Legacy read-only database connection is not configured; cannot fabricate reset values.",
                error_code="LEGACY_DB_UNCONFIGURED",
            )
        legacy_db = LegacyDatabaseManager(url)
        try:
            rec = LegacySchoolRepository(legacy_db).fetch_school_by_id(school_id)
        except Exception as exc:
            raise DatabaseError(
                "Unable to query authoritative legacy attendance database.",
                error_code="LEGACY_DB_UNAVAILABLE",
            ) from exc
        if rec is None:
            raise NotFoundError(
                "Authoritative legacy school record not found in attendance registry.",
                error_code="LEGACY_SCHOOL_NOT_FOUND",
            )
        return rec

    def reset_overridden_fields_from_legacy(
        self,
        *,
        school_id: str,
        fields: list[str] | None,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")

        if fields is None:
            target_fields = list(LEGACY_OVERRIDABLE_FIELDS)
        else:
            if not isinstance(fields, list) or not fields:
                raise ValidationError("fields must be a non-empty list of legacy-overridable field names.")
            target_fields = []
            for item in fields:
                clean = str(item or "").strip()
                if clean not in LEGACY_OVERRIDABLE_FIELDS:
                    raise ValidationError(
                        f"Field '{clean}' is not eligible for legacy reset. Allowed: {', '.join(LEGACY_OVERRIDABLE_FIELDS)}."
                    )
                if clean not in target_fields:
                    target_fields.append(clean)

        if self._allowed_school_codes is not None:
            with self._db.connection() as conn:
                with conn.cursor() as cur:
                    existing_check = self._school_repo.get_by_id(cur, norm_school)
            if existing_check is None:
                raise NotFoundError("School not found.")
            if existing_check.school_code.strip().upper() not in self._allowed_school_codes:
                raise ForbiddenError(
                    "This school account is not authorized for staging access.",
                    error_code="STAGING_REAL_SCHOOL_BLOCKED",
                )

        legacy_rec = self._fetch_authoritative_legacy_record(norm_school)
        legacy_map = {
            "school_name": (legacy_rec.school_name or "").strip()[:200],
            "official_email": legacy_rec.official_email.strip()[:255] if legacy_rec.official_email else None,
            "official_phone": legacy_rec.official_phone.strip()[:20] if legacy_rec.official_phone else None,
            "city": legacy_rec.city.strip()[:100] if legacy_rec.city else None,
            "state": legacy_rec.state.strip()[:100] if legacy_rec.state else None,
        }
        if not legacy_map["school_name"] and "school_name" in target_fields:
            raise ValidationError("Legacy school record does not contain a valid school_name.")

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    existing = self._school_repo.get_by_id(cur, norm_school, for_update=True)
                    if existing is None:
                        raise NotFoundError("School not found.")

                    updates = {f: legacy_map[f] for f in target_fields}
                    before_vals = {f: getattr(existing, f, None) for f in target_fields}
                    remaining = [f for f in (existing.erp_overridden_fields or ()) if f not in target_fields]

                    updated_school = self._school_repo.update_erp_settings(
                        cur,
                        school_id=norm_school,
                        updates=updates,
                        erp_overridden_fields=remaining,
                    )
                    branding = self._branding_repo.get_by_school(cur, norm_school)
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action="SCHOOL_SETTINGS_RESET_TO_LEGACY",
                        category="SCHOOL",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="SCHOOL",
                        entity_id=norm_school,
                        entity_code=updated_school.school_code,
                        details={
                            "reset_fields": target_fields,
                            "remaining_overridden_fields": list(updated_school.erp_overridden_fields),
                            "before": before_vals,
                            "after": updates,
                        },
                        ip_address=ip_address,
                        request_id=request_id,
                    )
                    return self._serialize_settings(cur, school=updated_school, branding=branding)
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

    def get_report_branding(self, *, school_id: str) -> dict[str, Any]:
        return self._branding_service.get_school_branding(school_id, include_signatory_assets=False)

    def update_report_branding(
        self,
        *,
        school_id: str,
        payload: dict[str, Any],
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        if not isinstance(payload, dict) or not payload:
            raise ValidationError("Request body must be a non-empty JSON object.")

        updates: dict[str, Any] = {}
        bool_fields = {
            "show_logo",
            "show_udise_code",
            "show_affiliation_details",
            "show_contact_info",
            "show_principal_signature",
            "show_authorized_signature",
            "show_school_stamp",
        }
        for key, raw_val in payload.items():
            if key not in EDITABLE_BRANDING_PREF_COLUMNS:
                raise ValidationError(f"Unsupported report branding field '{key}'.")
            if key in bool_fields:
                if not isinstance(raw_val, bool):
                    raise ValidationError(f"Field '{key}' must be a boolean.")
                updates[key] = raw_val
            elif key == "default_paper_size":
                val = str(raw_val or "").strip().upper()
                if val not in ("A4", "A5"):
                    raise ValidationError("default_paper_size must be 'A4' or 'A5'.")
                updates[key] = val
            elif key == "default_orientation":
                val = str(raw_val or "").strip().upper()
                if val not in ("PORTRAIT", "LANDSCAPE"):
                    raise ValidationError("default_orientation must be 'PORTRAIT' or 'LANDSCAPE'.")
                updates[key] = val
            else:
                if raw_val is None:
                    updates[key] = None
                elif not isinstance(raw_val, str):
                    raise ValidationError(f"Field '{key}' must be a string or null.")
                else:
                    val = raw_val.strip()
                    max_l = 120 if key == "authorized_signatory_designation" else (1000 if key == "receipt_declaration" else 300)
                    if len(val) > max_l:
                        raise ValidationError(f"Field '{key}' exceeds maximum length of {max_l} characters.")
                    updates[key] = val or None

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    school = self._school_repo.get_by_id(cur, norm_school)
                    if school is None:
                        raise NotFoundError("School not found.")
                    updated_branding = self._branding_repo.upsert_preferences(
                        cur,
                        school_id=norm_school,
                        updates=updates,
                        actor_id=norm_actor,
                    )
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action="SCHOOL_REPORT_BRANDING_UPDATED",
                        category="SCHOOL",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="SCHOOL",
                        entity_id=norm_school,
                        entity_code=school.school_code,
                        details={
                            "updated_fields": sorted(updates.keys()),
                            "branding_version": updated_branding.branding_version,
                        },
                        ip_address=ip_address,
                        request_id=request_id,
                    )
                    return self._branding_service.build_branding_payload_in_cursor(
                        cur,
                        school=school,
                        branding=updated_branding,
                        include_signatory_assets=False,
                    )
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

    @staticmethod
    def _is_branding_asset_referenced_in_history(cur, *, school_id: str, file_id: str) -> bool:
        """Return True if a branding file_id is referenced by any historical invoice or receipt snapshot."""
        cur.execute(
            """
            SELECT (
                EXISTS (
                    SELECT 1
                    FROM fee_invoices
                    WHERE school_id = %s
                      AND (
                          branding_snapshot -> 'branding' ->> 'logo_file_id' = %s
                          OR branding_snapshot #>> '{branding,logo,id}' = %s
                      )
                )
                OR EXISTS (
                    SELECT 1
                    FROM receipts
                    WHERE school_id = %s
                      AND (
                          branding_snapshot -> 'branding' ->> 'logo_file_id' = %s
                          OR branding_snapshot #>> '{branding,logo,id}' = %s
                      )
                )
            );
            """,
            (school_id, file_id, file_id, school_id, file_id, file_id),
        )
        row = cur.fetchone()
        return bool(row and row[0])

    def _upload_branding_asset(
        self,
        *,
        school_id: str,
        category: str,
        original_filename: str | None,
        raw_bytes: bytes,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        processed_bytes, mime_type, ext, img_w, img_h = self._file_storage.prepare_school_branding_image(
            category=category,
            raw_bytes=raw_bytes,
        )

        new_path: Path | None = None
        superseded_storage_key: str | None = None
        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    school = self._school_repo.get_by_id(cur, norm_school, for_update=True)
                    if school is None:
                        raise NotFoundError("School not found.")

                    branding_before = self._branding_repo.ensure_row(cur, school_id=norm_school, actor_id=norm_actor)
                    col_attr = ASSET_CATEGORY_TO_COLUMN[category]
                    old_file_id = getattr(branding_before, col_attr)

                    file_row, new_path = self._file_storage.write_school_branding_asset_in_cursor(
                        cur,
                        school_id=norm_school,
                        school_code=school.school_code,
                        category=category,
                        original_filename=original_filename,
                        processed_bytes=processed_bytes,
                        mime_type=mime_type,
                        ext=ext,
                        image_width=img_w,
                        image_height=img_h,
                        actor_id=norm_actor,
                        actor_role=actor_role,
                    )
                    updated_branding = self._branding_repo.set_asset_file_id(
                        cur,
                        school_id=norm_school,
                        category=category,
                        file_id=file_row.id,
                        actor_id=norm_actor,
                    )
                    retained_for_history = False
                    if old_file_id and old_file_id != file_row.id:
                        retained_for_history = self._is_branding_asset_referenced_in_history(
                            cur,
                            school_id=norm_school,
                            file_id=old_file_id,
                        )
                        if not retained_for_history:
                            deleted_old = self._file_storage.soft_delete_file_in_cursor(
                                cur,
                                school_id=norm_school,
                                file_id=old_file_id,
                                deleted_by=norm_actor,
                            )
                            if deleted_old is not None:
                                superseded_storage_key = deleted_old.storage_key

                    action_name = (
                        "SCHOOL_LOGO_UPLOADED"
                        if category == "LOGO"
                        else f"SCHOOL_SIGNATORY_ASSET_UPLOADED"
                    )
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action=action_name,
                        category="SCHOOL",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="SCHOOL",
                        entity_id=norm_school,
                        entity_code=school.school_code,
                        details={
                            "category": category,
                            "file_id": file_row.id,
                            "superseded_file_id": old_file_id,
                            "superseded_retained_for_history": retained_for_history,
                            "mime_type": mime_type,
                            "image_width": img_w,
                            "image_height": img_h,
                            "branding_version": updated_branding.branding_version,
                        },
                        ip_address=ip_address,
                        request_id=request_id,
                    )
                    file_meta = serialize_file_metadata(file_row)
                    branding_payload = self._branding_service.build_branding_payload_in_cursor(
                        cur,
                        school=school,
                        branding=updated_branding,
                        include_signatory_assets=category in SIGNATORY_BRANDING_CATEGORIES,
                    )
        except Exception as exc:
            self._file_storage.safe_unlink_path(new_path)
            if isinstance(exc, psycopg2.Error):
                raise sanitize_db_error(exc) from exc
            raise

        if superseded_storage_key:
            self._file_storage.unlink_storage_key_safe(superseded_storage_key)
        return file_meta, branding_payload

    def _delete_branding_asset(
        self,
        *,
        school_id: str,
        category: str,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        deleted_storage_key: str | None = None

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    school = self._school_repo.get_by_id(cur, norm_school, for_update=True)
                    if school is None:
                        raise NotFoundError("School not found.")

                    branding = self._branding_repo.get_by_school(cur, norm_school, for_update=True)
                    col_attr = ASSET_CATEGORY_TO_COLUMN[category]
                    old_file_id = getattr(branding, col_attr) if branding else None
                    if not old_file_id:
                        raise NotFoundError(f"No active {category.lower()} configured for this school.")

                    updated_branding = self._branding_repo.set_asset_file_id(
                        cur,
                        school_id=norm_school,
                        category=category,
                        file_id=None,
                        actor_id=norm_actor,
                    )
                    retained_for_history = self._is_branding_asset_referenced_in_history(
                        cur,
                        school_id=norm_school,
                        file_id=old_file_id,
                    )
                    if not retained_for_history:
                        deleted_row = self._file_storage.soft_delete_file_in_cursor(
                            cur,
                            school_id=norm_school,
                            file_id=old_file_id,
                            deleted_by=norm_actor,
                        )
                        if deleted_row is not None:
                            deleted_storage_key = deleted_row.storage_key

                    action_name = (
                        "SCHOOL_LOGO_DELETED"
                        if category == "LOGO"
                        else "SCHOOL_SIGNATORY_ASSET_DELETED"
                    )
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action=action_name,
                        category="SCHOOL",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="SCHOOL",
                        entity_id=norm_school,
                        entity_code=school.school_code,
                        details={
                            "category": category,
                            "deleted_file_id": old_file_id,
                            "retained_for_history": retained_for_history,
                            "branding_version": updated_branding.branding_version,
                        },
                        ip_address=ip_address,
                        request_id=request_id,
                    )
                    branding_payload = self._branding_service.build_branding_payload_in_cursor(
                        cur,
                        school=school,
                        branding=updated_branding,
                        include_signatory_assets=category in SIGNATORY_BRANDING_CATEGORIES,
                    )
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        if deleted_storage_key:
            self._file_storage.unlink_storage_key_safe(deleted_storage_key)
        return branding_payload

    def upload_logo(self, **kwargs) -> tuple[dict[str, Any], dict[str, Any]]:
        return self._upload_branding_asset(category="LOGO", **kwargs)

    def delete_logo(self, **kwargs) -> dict[str, Any]:
        return self._delete_branding_asset(category="LOGO", **kwargs)

    def get_signatory_asset_metadata(self, *, school_id: str, asset_type: str) -> dict[str, Any]:
        cat = normalize_signatory_asset_category(asset_type)
        norm_school = parse_uuid(school_id, "school_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                school = self._school_repo.get_by_id(cur, norm_school)
                if school is None:
                    raise NotFoundError("School not found.")
                branding = self._branding_repo.get_by_school(cur, norm_school)
                col_attr = ASSET_CATEGORY_TO_COLUMN[cat]
                file_id = getattr(branding, col_attr) if branding else None
                if not file_id:
                    return {"category": cat, "configured": False, "asset": None}
                row = self._branding_service._active_file(cur, norm_school, file_id)
                if row is None:
                    return {"category": cat, "configured": False, "asset": None}
                return {"category": cat, "configured": True, "asset": serialize_file_metadata(row)}

    def upload_signatory_asset(self, *, asset_type: str, **kwargs) -> tuple[dict[str, Any], dict[str, Any]]:
        cat = normalize_signatory_asset_category(asset_type)
        return self._upload_branding_asset(category=cat, **kwargs)

    def delete_signatory_asset(self, *, asset_type: str, **kwargs) -> dict[str, Any]:
        cat = normalize_signatory_asset_category(asset_type)
        return self._delete_branding_asset(category=cat, **kwargs)

    def get_branding_asset_for_download(
        self,
        *,
        school_id: str,
        category: str,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> tuple[FileRow, Path]:
        norm_school = parse_uuid(school_id, "school_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                branding = self._branding_repo.get_by_school(cur, norm_school)
                col_attr = ASSET_CATEGORY_TO_COLUMN[category]
                file_id = getattr(branding, col_attr) if branding else None
                if not file_id:
                    raise NotFoundError(f"No active {category.lower()} uploaded for this school.")
        return self._file_storage.get_file_for_download(
            school_id=norm_school,
            file_id=file_id,
            actor_id=actor_id,
            actor_role=actor_role,
            actor_code=actor_code,
            ip_address=ip_address,
            request_id=request_id,
        )
