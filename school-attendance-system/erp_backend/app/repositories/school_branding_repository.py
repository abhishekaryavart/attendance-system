"""Repository for erp_db.school_branding_settings."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.repositories.base import BaseRepository

ASSET_CATEGORY_TO_COLUMN: dict[str, str] = {
    "LOGO": "logo_file_id",
    "PRINCIPAL_SIGNATURE": "principal_signature_file_id",
    "AUTHORIZED_SIGNATURE": "authorized_signature_file_id",
    "SCHOOL_STAMP": "stamp_file_id",
}

EDITABLE_BRANDING_PREF_COLUMNS: tuple[str, ...] = (
    "show_logo",
    "show_udise_code",
    "show_affiliation_details",
    "show_contact_info",
    "show_principal_signature",
    "show_authorized_signature",
    "show_school_stamp",
    "report_header_text",
    "report_footer_text",
    "receipt_declaration",
    "authorized_signatory_designation",
    "default_paper_size",
    "default_orientation",
)


@dataclass(frozen=True)
class SchoolBrandingRow:
    school_id: str
    logo_file_id: str | None = None
    principal_signature_file_id: str | None = None
    authorized_signature_file_id: str | None = None
    stamp_file_id: str | None = None
    show_logo: bool = True
    show_udise_code: bool = True
    show_affiliation_details: bool = True
    show_contact_info: bool = True
    show_principal_signature: bool = False
    show_authorized_signature: bool = False
    show_school_stamp: bool = False
    report_header_text: str | None = None
    report_footer_text: str | None = None
    receipt_declaration: str | None = None
    authorized_signatory_designation: str | None = None
    default_paper_size: str = "A4"
    default_orientation: str = "PORTRAIT"
    branding_version: int = 1
    updated_by: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class SchoolBrandingRepository(BaseRepository):
    """Tenant-scoped SQL access for erp_db.school_branding_settings."""

    _SELECT = """
        SELECT school_id::text,
               logo_file_id::text,
               principal_signature_file_id::text,
               authorized_signature_file_id::text,
               stamp_file_id::text,
               show_logo,
               show_udise_code,
               show_affiliation_details,
               show_contact_info,
               show_principal_signature,
               show_authorized_signature,
               show_school_stamp,
               report_header_text,
               report_footer_text,
               receipt_declaration,
               authorized_signatory_designation,
               default_paper_size,
               default_orientation,
               branding_version,
               updated_by::text,
               created_at,
               updated_at
        FROM school_branding_settings
    """

    def get_by_school(
        self,
        cur,
        school_id: str,
        *,
        for_update: bool = False,
        for_share: bool = False,
    ) -> SchoolBrandingRow | None:
        lock_sql = " FOR UPDATE" if for_update else (" FOR SHARE" if for_share else "")
        row = self.fetch_one(
            cur,
            f"{self._SELECT} WHERE school_id = %s{lock_sql};",
            (school_id,),
        )
        return self._to_row(row) if row else None

    def ensure_row(self, cur, *, school_id: str, actor_id: str | None) -> SchoolBrandingRow:
        cur.execute(
            """
            INSERT INTO school_branding_settings (school_id, updated_by)
            VALUES (%s, %s)
            ON CONFLICT (school_id) DO NOTHING;
            """,
            (school_id, actor_id),
        )
        row = self.get_by_school(cur, school_id, for_update=True)
        assert row is not None
        return row

    def upsert_preferences(
        self,
        cur,
        *,
        school_id: str,
        updates: dict[str, Any],
        actor_id: str,
    ) -> SchoolBrandingRow:
        self.ensure_row(cur, school_id=school_id, actor_id=actor_id)
        clean_keys = [k for k in updates.keys() if k in EDITABLE_BRANDING_PREF_COLUMNS]
        set_clauses = [f"{col} = %s" for col in clean_keys]
        set_clauses.append("branding_version = branding_version + 1")
        set_clauses.append("updated_by = %s")
        params: list[Any] = [updates[col] for col in clean_keys]
        params.append(actor_id)
        params.append(school_id)
        row = self.fetch_one(
            cur,
            f"""
            UPDATE school_branding_settings
            SET {", ".join(set_clauses)}
            WHERE school_id = %s
            RETURNING school_id::text, logo_file_id::text, principal_signature_file_id::text,
                      authorized_signature_file_id::text, stamp_file_id::text,
                      show_logo, show_udise_code, show_affiliation_details, show_contact_info,
                      show_principal_signature, show_authorized_signature, show_school_stamp,
                      report_header_text, report_footer_text, receipt_declaration,
                      authorized_signatory_designation, default_paper_size, default_orientation,
                      branding_version, updated_by::text, created_at, updated_at;
            """,
            tuple(params),
        )
        return self._to_row(row)

    def set_asset_file_id(
        self,
        cur,
        *,
        school_id: str,
        category: str,
        file_id: str | None,
        actor_id: str,
    ) -> SchoolBrandingRow:
        col = ASSET_CATEGORY_TO_COLUMN[category]
        self.ensure_row(cur, school_id=school_id, actor_id=actor_id)
        row = self.fetch_one(
            cur,
            f"""
            UPDATE school_branding_settings
            SET {col} = %s,
                branding_version = branding_version + 1,
                updated_by = %s
            WHERE school_id = %s
            RETURNING school_id::text, logo_file_id::text, principal_signature_file_id::text,
                      authorized_signature_file_id::text, stamp_file_id::text,
                      show_logo, show_udise_code, show_affiliation_details, show_contact_info,
                      show_principal_signature, show_authorized_signature, show_school_stamp,
                      report_header_text, report_footer_text, receipt_declaration,
                      authorized_signatory_designation, default_paper_size, default_orientation,
                      branding_version, updated_by::text, created_at, updated_at;
            """,
            (file_id, actor_id, school_id),
        )
        return self._to_row(row)

    @staticmethod
    def _to_row(row: tuple) -> SchoolBrandingRow:
        return SchoolBrandingRow(
            school_id=row[0],
            logo_file_id=row[1],
            principal_signature_file_id=row[2],
            authorized_signature_file_id=row[3],
            stamp_file_id=row[4],
            show_logo=bool(row[5]),
            show_udise_code=bool(row[6]),
            show_affiliation_details=bool(row[7]),
            show_contact_info=bool(row[8]),
            show_principal_signature=bool(row[9]),
            show_authorized_signature=bool(row[10]),
            show_school_stamp=bool(row[11]),
            report_header_text=row[12],
            report_footer_text=row[13],
            receipt_declaration=row[14],
            authorized_signatory_designation=row[15],
            default_paper_size=row[16],
            default_orientation=row[17],
            branding_version=int(row[18]),
            updated_by=row[19],
            created_at=row[20],
            updated_at=row[21],
        )
