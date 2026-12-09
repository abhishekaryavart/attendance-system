"""Centralized reusable school branding and immutable document snapshot service."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.database.pool import DatabaseManager
from app.repositories.file_repository import FileRepository, FileRow
from app.repositories.school_branding_repository import SchoolBrandingRepository, SchoolBrandingRow
from app.repositories.school_registry_repository import ERPSchoolRow, SchoolRegistryRepository
from app.services.file_storage_service import serialize_file_metadata
from app.utils.exceptions import NotFoundError
from app.utils.validators import parse_uuid


def _format_address_display(school: ERPSchoolRow) -> str | None:
    parts = [
        p
        for p in (
            school.address_line1,
            school.address_line2,
            school.village_locality,
            school.city,
            school.district,
            school.state,
            school.pincode,
            school.country,
        )
        if p and str(p).strip()
    ]
    return ", ".join(parts) if parts else None


class SchoolBrandingService:
    """Single source of truth for school profile + branding payload across ERP modules."""

    def __init__(
        self,
        db: DatabaseManager,
        *,
        school_repo: SchoolRegistryRepository | None = None,
        branding_repo: SchoolBrandingRepository | None = None,
        file_repo: FileRepository | None = None,
    ) -> None:
        self._db = db
        self._school_repo = school_repo or SchoolRegistryRepository()
        self._branding_repo = branding_repo or SchoolBrandingRepository()
        self._file_repo = file_repo or FileRepository()

    def _active_file(self, cur, school_id: str, file_id: str | None) -> FileRow | None:
        if not file_id:
            return None
        return self._file_repo.get_by_id(cur, school_id, file_id, include_deleted=False)

    def build_branding_payload_in_cursor(
        self,
        cur,
        *,
        school: ERPSchoolRow,
        branding: SchoolBrandingRow | None,
        include_signatory_assets: bool = False,
    ) -> dict[str, Any]:
        eff_branding = branding or SchoolBrandingRow(school_id=school.id)
        logo_row = self._active_file(cur, school.id, eff_branding.logo_file_id)
        logo_id = logo_row.id if logo_row else None

        branding_block: dict[str, Any] = {
            "branding_version": eff_branding.branding_version,
            "logo_file_id": logo_id,
            "logo_checksum_sha256": logo_row.checksum_sha256 if logo_row else None,
            "logo_download_url": f"/api/erp/files/{logo_id}/download" if logo_id else None,
            "logo": serialize_file_metadata(logo_row) if logo_row else None,
            "show_logo": eff_branding.show_logo,
            "show_udise_code": eff_branding.show_udise_code,
            "show_affiliation_details": eff_branding.show_affiliation_details,
            "show_contact_info": eff_branding.show_contact_info,
            "show_principal_signature": eff_branding.show_principal_signature,
            "show_authorized_signature": eff_branding.show_authorized_signature,
            "show_school_stamp": eff_branding.show_school_stamp,
            "report_header_text": eff_branding.report_header_text,
            "report_footer_text": eff_branding.report_footer_text,
            "receipt_declaration": eff_branding.receipt_declaration,
            "authorized_signatory_designation": eff_branding.authorized_signatory_designation,
            "default_paper_size": eff_branding.default_paper_size,
            "default_orientation": eff_branding.default_orientation,
            "has_principal_signature": bool(eff_branding.principal_signature_file_id),
            "has_authorized_signature": bool(eff_branding.authorized_signature_file_id),
            "has_school_stamp": bool(eff_branding.stamp_file_id),
            "updated_at": eff_branding.updated_at.isoformat() if eff_branding.updated_at else None,
        }

        if include_signatory_assets:
            p_sig = self._active_file(cur, school.id, eff_branding.principal_signature_file_id)
            a_sig = self._active_file(cur, school.id, eff_branding.authorized_signature_file_id)
            stamp = self._active_file(cur, school.id, eff_branding.stamp_file_id)
            branding_block["signatory_assets"] = {
                "principal_signature": serialize_file_metadata(p_sig) if p_sig else None,
                "authorized_signature": serialize_file_metadata(a_sig) if a_sig else None,
                "school_stamp": serialize_file_metadata(stamp) if stamp else None,
            }

        return {
            "school_id": school.id,
            "school_code": school.school_code,
            "school_name": school.school_name,
            "tagline": school.tagline,
            "udise_code": school.udise_code,
            "registration_no": school.registration_no,
            "affiliation_board": school.affiliation_board,
            "affiliation_no": school.affiliation_no,
            "establishment_year": school.establishment_year,
            "principal_name": school.principal_name,
            "official_email": school.official_email,
            "official_phone": school.official_phone,
            "alternate_phone": school.alternate_phone,
            "website": school.website,
            "address": {
                "address_line1": school.address_line1,
                "address_line2": school.address_line2,
                "village_locality": school.village_locality,
                "city": school.city,
                "district": school.district,
                "state": school.state,
                "pincode": school.pincode,
                "country": school.country,
                "display": _format_address_display(school),
            },
            "branding": branding_block,
        }

    def get_school_branding_in_cursor(
        self,
        cur,
        school_id: str,
        *,
        include_signatory_assets: bool = False,
        lock_for_snapshot: bool = False,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        school = self._school_repo.get_by_id(cur, norm_school, for_share=lock_for_snapshot)
        if school is None:
            raise NotFoundError("School not found.")
        branding = self._branding_repo.get_by_school(cur, norm_school, for_share=lock_for_snapshot)
        return self.build_branding_payload_in_cursor(
            cur,
            school=school,
            branding=branding,
            include_signatory_assets=include_signatory_assets,
        )

    def build_invoice_snapshot_in_cursor(self, cur, school_id: str) -> dict[str, Any]:
        """Freeze live non-signatory school profile + report branding for immutable historical invoices/receipts."""
        payload = self.get_school_branding_in_cursor(
            cur,
            school_id,
            include_signatory_assets=False,
            lock_for_snapshot=True,
        )
        payload["snapshot_captured_at_utc"] = datetime.now(timezone.utc).isoformat()
        return payload

    def get_school_branding(self, school_id: str, *, include_signatory_assets: bool = False) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                return self.get_school_branding_in_cursor(
                    cur,
                    norm_school,
                    include_signatory_assets=include_signatory_assets,
                )
