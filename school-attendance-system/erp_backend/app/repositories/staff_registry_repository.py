"""Repository for erp_db.staff_registry."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class ERPStaffRow:
    id: str
    school_id: str
    staff_code: str
    source_table: str
    full_name: str
    role: str
    department: str | None
    designation: str | None
    status: str
    is_test: bool
    legacy_updated_at: datetime | None


class StaffRegistryRepository(BaseRepository):
    """Data access for erp_db.staff_registry."""

    def get_by_id(self, cur, staff_id: str) -> ERPStaffRow | None:
        row = self.fetch_one(
            cur,
            """
            SELECT id::text, school_id::text, staff_code, source_table, full_name,
                   role, department, designation, status, is_test, legacy_updated_at
            FROM staff_registry
            WHERE id = %s;
            """,
            (staff_id,),
        )
        return self._to_row(row) if row else None

    def list_all(self, cur, *, for_update: bool = False) -> list[ERPStaffRow]:
        lock_sql = " FOR UPDATE" if for_update else ""
        rows = self.fetch_all(
            cur,
            f"""
            SELECT id::text, school_id::text, staff_code, source_table, full_name,
                   role, department, designation, status, is_test, legacy_updated_at
            FROM staff_registry
            ORDER BY school_id ASC, staff_code ASC{lock_sql};
            """,
        )
        return [self._to_row(r) for r in rows]

    def list_by_school(self, cur, school_id: str, *, for_update: bool = False) -> list[ERPStaffRow]:
        lock_sql = " FOR UPDATE" if for_update else ""
        rows = self.fetch_all(
            cur,
            f"""
            SELECT id::text, school_id::text, staff_code, source_table, full_name,
                   role, department, designation, status, is_test, legacy_updated_at
            FROM staff_registry
            WHERE school_id = %s
            ORDER BY staff_code ASC{lock_sql};
            """,
            (school_id,),
        )
        return [self._to_row(r) for r in rows]

    def insert_staff(
        self,
        cur,
        *,
        staff_id: str,
        school_id: str,
        staff_code: str,
        source_table: str,
        full_name: str,
        role: str,
        department: str | None,
        designation: str | None,
        status: str,
        is_test: bool,
        legacy_updated_at: datetime | None,
    ) -> None:
        cur.execute(
            """
            INSERT INTO staff_registry (
                id, school_id, staff_code, source_table, full_name,
                role, department, designation, status, is_test, legacy_updated_at, synced_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP);
            """,
            (
                staff_id,
                school_id,
                staff_code,
                source_table,
                full_name,
                role,
                department,
                designation,
                status,
                is_test,
                legacy_updated_at,
            ),
        )

    def update_legacy_fields(
        self,
        cur,
        *,
        staff_id: str,
        school_id: str,
        full_name: str,
        role: str,
        department: str | None,
        designation: str | None,
        status: str,
        legacy_updated_at: datetime | None,
    ) -> None:
        """Update legacy-owned staff fields inside existing school_id & source_table (staff_code is permanent)."""
        cur.execute(
            """
            UPDATE staff_registry
            SET full_name = %s,
                role = %s,
                department = %s,
                designation = %s,
                status = %s,
                legacy_updated_at = %s,
                synced_at = CURRENT_TIMESTAMP
            WHERE id = %s AND school_id = %s;
            """,
            (
                full_name,
                role,
                department,
                designation,
                status,
                legacy_updated_at,
                staff_id,
                school_id,
            ),
        )

    @staticmethod
    def _to_row(row: tuple) -> ERPStaffRow:
        return ERPStaffRow(
            id=row[0],
            school_id=row[1],
            staff_code=row[2],
            source_table=row[3],
            full_name=row[4],
            role=row[5],
            department=row[6],
            designation=row[7],
            status=row[8],
            is_test=bool(row[9]),
            legacy_updated_at=row[10],
        )

