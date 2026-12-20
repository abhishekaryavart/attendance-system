"""Read-only repository reading allowlisted staff fields from legacy teachers & admin_users.

Never selects password_hash, biometric embeddings, face images, QR secrets,
attendance records, or session tokens.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.legacy.connection import LegacyDatabaseManager

_SELECT_TEACHERS_SQL = """
SELECT
    id::text,
    school_id::text,
    teacher_code,
    name,
    role,
    department,
    designation,
    status,
    updated_at
FROM public.teachers
ORDER BY created_at ASC, id ASC
LIMIT %s OFFSET %s;
"""

_SELECT_TEACHERS_FOR_SCHOOL_SQL = """
SELECT
    id::text,
    school_id::text,
    teacher_code,
    name,
    role,
    department,
    designation,
    status,
    updated_at
FROM public.teachers
WHERE school_id = %s
ORDER BY created_at ASC, id ASC
LIMIT %s OFFSET %s;
"""

_SELECT_ADMINS_SQL = """
SELECT
    id::text,
    school_id::text,
    username,
    full_name,
    role,
    status,
    updated_at
FROM public.admin_users
ORDER BY created_at ASC, id ASC
LIMIT %s OFFSET %s;
"""

_SELECT_ADMINS_FOR_SCHOOL_SQL = """
SELECT
    id::text,
    school_id::text,
    username,
    full_name,
    role,
    status,
    updated_at
FROM public.admin_users
WHERE school_id = %s
ORDER BY created_at ASC, id ASC
LIMIT %s OFFSET %s;
"""


@dataclass(frozen=True)
class LegacyStaffRecord:
    id: str | None
    school_id: str | None
    staff_code: str | None
    source_table: str  # 'teachers' | 'admin_users'
    full_name: str | None
    raw_role: str | None
    department: str | None
    designation: str | None
    status: str | None
    updated_at: datetime | None


class LegacyStaffRepository:
    """Strictly read-only repository over legacy public.teachers and public.admin_users."""

    def __init__(self, legacy_db: LegacyDatabaseManager) -> None:
        self._legacy_db = legacy_db

    def fetch_all_teachers(self, batch_size: int = 200) -> list[LegacyStaffRecord]:
        items: list[LegacyStaffRecord] = []
        offset = 0
        while True:
            rows = self._legacy_db.fetch_all(_SELECT_TEACHERS_SQL, (batch_size, offset))
            if not rows:
                break
            for r in rows:
                items.append(
                    LegacyStaffRecord(
                        id=r[0],
                        school_id=r[1],
                        staff_code=r[2],
                        source_table="teachers",
                        full_name=r[3],
                        raw_role=r[4],
                        department=r[5],
                        designation=r[6],
                        status=r[7],
                        updated_at=r[8],
                    )
                )
            if len(rows) < batch_size:
                break
            offset += batch_size
        return items

    def fetch_all_admins(self, batch_size: int = 200) -> list[LegacyStaffRecord]:
        items: list[LegacyStaffRecord] = []
        offset = 0
        while True:
            rows = self._legacy_db.fetch_all(_SELECT_ADMINS_SQL, (batch_size, offset))
            if not rows:
                break
            for r in rows:
                items.append(
                    LegacyStaffRecord(
                        id=r[0],
                        school_id=r[1],
                        staff_code=r[2],
                        source_table="admin_users",
                        full_name=r[3],
                        raw_role=r[4],
                        department=None,
                        designation=None,
                        status=r[5],
                        updated_at=r[6],
                    )
                )
            if len(rows) < batch_size:
                break
            offset += batch_size
        return items

    def fetch_all_staff(self, batch_size: int = 200) -> list[LegacyStaffRecord]:
        return self.fetch_all_teachers(batch_size=batch_size) + self.fetch_all_admins(batch_size=batch_size)

    def fetch_teachers_for_school(self, school_id: str, batch_size: int = 200) -> list[LegacyStaffRecord]:
        items: list[LegacyStaffRecord] = []
        offset = 0
        while True:
            rows = self._legacy_db.fetch_all(_SELECT_TEACHERS_FOR_SCHOOL_SQL, (school_id, batch_size, offset))
            if not rows:
                break
            for r in rows:
                items.append(
                    LegacyStaffRecord(
                        id=r[0],
                        school_id=r[1],
                        staff_code=r[2],
                        source_table="teachers",
                        full_name=r[3],
                        raw_role=r[4],
                        department=r[5],
                        designation=r[6],
                        status=r[7],
                        updated_at=r[8],
                    )
                )
            if len(rows) < batch_size:
                break
            offset += batch_size
        return items

    def fetch_admins_for_school(self, school_id: str, batch_size: int = 200) -> list[LegacyStaffRecord]:
        items: list[LegacyStaffRecord] = []
        offset = 0
        while True:
            rows = self._legacy_db.fetch_all(_SELECT_ADMINS_FOR_SCHOOL_SQL, (school_id, batch_size, offset))
            if not rows:
                break
            for r in rows:
                items.append(
                    LegacyStaffRecord(
                        id=r[0],
                        school_id=r[1],
                        staff_code=r[2],
                        source_table="admin_users",
                        full_name=r[3],
                        raw_role=r[4],
                        department=None,
                        designation=None,
                        status=r[5],
                        updated_at=r[6],
                    )
                )
            if len(rows) < batch_size:
                break
            offset += batch_size
        return items

    def fetch_staff_for_school(self, school_id: str, batch_size: int = 200) -> list[LegacyStaffRecord]:
        return self.fetch_teachers_for_school(school_id, batch_size=batch_size) + self.fetch_admins_for_school(
            school_id, batch_size=batch_size
        )

