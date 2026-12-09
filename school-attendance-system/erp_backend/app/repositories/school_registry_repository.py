"""Repository for erp_db.school_registry."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.repositories.base import BaseRepository

LEGACY_OVERRIDABLE_FIELDS: tuple[str, ...] = (
    "school_name",
    "official_email",
    "official_phone",
    "city",
    "state",
)

EDITABLE_SETTINGS_COLUMNS: tuple[str, ...] = (
    "school_name",
    "udise_code",
    "registration_no",
    "affiliation_board",
    "affiliation_no",
    "establishment_year",
    "tagline",
    "principal_name",
    "official_phone",
    "alternate_phone",
    "official_email",
    "website",
    "address_line1",
    "address_line2",
    "village_locality",
    "city",
    "district",
    "state",
    "pincode",
    "country",
)


@dataclass(frozen=True)
class ERPSchoolRow:
    id: str
    school_code: str
    school_name: str
    status: str
    approval_status: str
    official_email: str | None
    official_phone: str | None
    city: str | None
    state: str | None
    is_test: bool
    legacy_updated_at: datetime | None
    udise_code: str | None = None
    registration_no: str | None = None
    affiliation_board: str | None = None
    affiliation_no: str | None = None
    establishment_year: int | None = None
    tagline: str | None = None
    principal_name: str | None = None
    alternate_phone: str | None = None
    website: str | None = None
    address_line1: str | None = None
    address_line2: str | None = None
    village_locality: str | None = None
    district: str | None = None
    pincode: str | None = None
    country: str | None = None
    erp_overridden_fields: tuple[str, ...] = ()
    updated_at: datetime | None = None


class SchoolRegistryRepository(BaseRepository):
    """Data access for erp_db.school_registry."""

    _SELECT = """
        SELECT id::text, school_code, school_name, status, approval_status,
               official_email, official_phone, city, state, is_test, legacy_updated_at,
               udise_code, registration_no, affiliation_board, affiliation_no,
               establishment_year, tagline, principal_name, alternate_phone,
               website, address_line1, address_line2, village_locality,
               district, pincode, country, erp_overridden_fields, updated_at
        FROM school_registry
    """

    def get_by_id(
        self,
        cur,
        school_id: str,
        *,
        for_update: bool = False,
        for_share: bool = False,
    ) -> ERPSchoolRow | None:
        lock_sql = " FOR UPDATE" if for_update else (" FOR SHARE" if for_share else "")
        row = self.fetch_one(
            cur,
            f"""
            {self._SELECT}
            WHERE id = %s{lock_sql};
            """,
            (school_id,),
        )
        return self._to_row(row) if row else None

    def get_by_code(self, cur, school_code: str) -> ERPSchoolRow | None:
        row = self.fetch_one(
            cur,
            f"""
            {self._SELECT}
            WHERE school_code = %s;
            """,
            (school_code,),
        )
        return self._to_row(row) if row else None

    def list_all(self, cur, *, for_update: bool = False) -> list[ERPSchoolRow]:
        lock_sql = " FOR UPDATE" if for_update else ""
        rows = self.fetch_all(
            cur,
            f"""
            {self._SELECT}
            ORDER BY school_code ASC{lock_sql};
            """,
        )
        return [self._to_row(r) for r in rows]

    def insert_school(
        self,
        cur,
        *,
        school_id: str,
        school_code: str,
        school_name: str,
        status: str,
        approval_status: str,
        official_email: str | None,
        official_phone: str | None,
        city: str | None,
        state: str | None,
        is_test: bool,
        legacy_updated_at: datetime | None,
    ) -> None:
        cur.execute(
            """
            INSERT INTO school_registry (
                id, school_code, school_name, status, approval_status,
                official_email, official_phone, city, state, is_test, legacy_updated_at, synced_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP);
            """,
            (
                school_id,
                school_code,
                school_name,
                status,
                approval_status,
                official_email,
                official_phone,
                city,
                state,
                is_test,
                legacy_updated_at,
            ),
        )

    def update_legacy_fields(
        self,
        cur,
        *,
        school_id: str,
        school_name: str,
        status: str,
        approval_status: str,
        official_email: str | None,
        official_phone: str | None,
        city: str | None,
        state: str | None,
        legacy_updated_at: datetime | None,
    ) -> None:
        """Update legacy-owned columns while preserving ERP-customized shared fields and is_test.

        The permanent school_code is NEVER written here; code mismatches are quarantined by
        SchoolSyncService and the erp_validate_school_registry_018() trigger rejects any change.
        """
        cur.execute(
            """
            UPDATE school_registry
            SET school_name = CASE
                    WHEN erp_overridden_fields ? 'school_name' THEN school_name
                    ELSE %s
                END,
                status = %s,
                approval_status = %s,
                official_email = CASE
                    WHEN erp_overridden_fields ? 'official_email' THEN official_email
                    ELSE %s
                END,
                official_phone = CASE
                    WHEN erp_overridden_fields ? 'official_phone' THEN official_phone
                    ELSE %s
                END,
                city = CASE
                    WHEN erp_overridden_fields ? 'city' THEN city
                    ELSE %s
                END,
                state = CASE
                    WHEN erp_overridden_fields ? 'state' THEN state
                    ELSE %s
                END,
                legacy_updated_at = %s,
                synced_at = CURRENT_TIMESTAMP
            WHERE id = %s;
            """,
            (
                school_name,
                status,
                approval_status,
                official_email,
                official_phone,
                city,
                state,
                legacy_updated_at,
                school_id,
            ),
        )

    def update_erp_settings(
        self,
        cur,
        *,
        school_id: str,
        updates: dict[str, Any],
        erp_overridden_fields: list[str] | tuple[str, ...],
    ) -> ERPSchoolRow:
        clean_keys = [k for k in updates.keys() if k in EDITABLE_SETTINGS_COLUMNS]
        set_clauses = [f"{col} = %s" for col in clean_keys]
        params: list[Any] = [updates[col] for col in clean_keys]
        set_clauses.append("erp_overridden_fields = %s::jsonb")
        params.append(json.dumps(sorted({f for f in erp_overridden_fields if f in LEGACY_OVERRIDABLE_FIELDS})))
        params.append(school_id)
        row = self.fetch_one(
            cur,
            f"""
            UPDATE school_registry
            SET {", ".join(set_clauses)}
            WHERE id = %s
            RETURNING id::text, school_code, school_name, status, approval_status,
                      official_email, official_phone, city, state, is_test, legacy_updated_at,
                      udise_code, registration_no, affiliation_board, affiliation_no,
                      establishment_year, tagline, principal_name, alternate_phone,
                      website, address_line1, address_line2, village_locality,
                      district, pincode, country, erp_overridden_fields, updated_at;
            """,
            tuple(params),
        )
        return self._to_row(row)

    @staticmethod
    def _to_row(row: tuple) -> ERPSchoolRow:
        raw_overridden = row[26] if len(row) > 26 else []
        if isinstance(raw_overridden, str):
            try:
                raw_overridden = json.loads(raw_overridden)
            except Exception:
                raw_overridden = []
        overridden_tuple = tuple(str(x) for x in (raw_overridden or []) if isinstance(x, str))
        return ERPSchoolRow(
            id=row[0],
            school_code=row[1],
            school_name=row[2],
            status=row[3],
            approval_status=row[4],
            official_email=row[5],
            official_phone=row[6],
            city=row[7],
            state=row[8],
            is_test=bool(row[9]),
            legacy_updated_at=row[10],
            udise_code=row[11] if len(row) > 11 else None,
            registration_no=row[12] if len(row) > 12 else None,
            affiliation_board=row[13] if len(row) > 13 else None,
            affiliation_no=row[14] if len(row) > 14 else None,
            establishment_year=int(row[15]) if len(row) > 15 and row[15] is not None else None,
            tagline=row[16] if len(row) > 16 else None,
            principal_name=row[17] if len(row) > 17 else None,
            alternate_phone=row[18] if len(row) > 18 else None,
            website=row[19] if len(row) > 19 else None,
            address_line1=row[20] if len(row) > 20 else None,
            address_line2=row[21] if len(row) > 21 else None,
            village_locality=row[22] if len(row) > 22 else None,
            district=row[23] if len(row) > 23 else None,
            pincode=row[24] if len(row) > 24 else None,
            country=row[25] if len(row) > 25 else None,
            erp_overridden_fields=overridden_tuple,
            updated_at=row[27] if len(row) > 27 else None,
        )

