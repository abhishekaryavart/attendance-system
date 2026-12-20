"""Read-only repository reading allowlisted school fields from legacy attendance_db.schools."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Iterator

from app.legacy.connection import LegacyDatabaseManager

_SELECT_SCHOOL_BY_ID_SQL = """
SELECT
    id::text,
    school_code,
    school_name,
    status,
    approval_status,
    official_email,
    official_phone,
    city,
    state,
    updated_at
FROM public.schools
WHERE id = %s;
"""

_SELECT_SCHOOL_BY_CODE_SQL = """
SELECT
    id::text,
    school_code,
    school_name,
    status,
    approval_status,
    official_email,
    official_phone,
    city,
    state,
    updated_at
FROM public.schools
WHERE UPPER(BTRIM(school_code)) = UPPER(BTRIM(%s));
"""

_SELECT_SCHOOLS_SQL = """
SELECT
    id::text,
    school_code,
    school_name,
    status,
    approval_status,
    official_email,
    official_phone,
    city,
    state,
    updated_at
FROM public.schools
ORDER BY created_at ASC, id ASC
LIMIT %s OFFSET %s;
"""


@dataclass(frozen=True)
class LegacySchoolRecord:
    id: str | None
    school_code: str | None
    school_name: str | None
    status: str | None
    approval_status: str | None
    official_email: str | None
    official_phone: str | None
    city: str | None
    state: str | None
    updated_at: datetime | None


class LegacySchoolRepository:
    """Strictly read-only repository over legacy public.schools."""

    def __init__(self, legacy_db: LegacyDatabaseManager) -> None:
        self._legacy_db = legacy_db

    def iter_schools(self, batch_size: int = 200) -> Iterator[list[LegacySchoolRecord]]:
        offset = 0
        while True:
            rows = self._legacy_db.fetch_all(_SELECT_SCHOOLS_SQL, (batch_size, offset))
            if not rows:
                break
            yield [
                LegacySchoolRecord(
                    id=r[0],
                    school_code=r[1],
                    school_name=r[2],
                    status=r[3],
                    approval_status=r[4],
                    official_email=r[5],
                    official_phone=r[6],
                    city=r[7],
                    state=r[8],
                    updated_at=r[9],
                )
                for r in rows
            ]
            if len(rows) < batch_size:
                break
            offset += batch_size

    def fetch_all_schools(self, batch_size: int = 200) -> list[LegacySchoolRecord]:
        result: list[LegacySchoolRecord] = []
        for batch in self.iter_schools(batch_size=batch_size):
            result.extend(batch)
        return result

    def fetch_school_by_id(self, school_id: str) -> LegacySchoolRecord | None:
        rows = self._legacy_db.fetch_all(_SELECT_SCHOOL_BY_ID_SQL, (school_id,))
        if not rows:
            return None
        r = rows[0]
        return LegacySchoolRecord(
            id=r[0],
            school_code=r[1],
            school_name=r[2],
            status=r[3],
            approval_status=r[4],
            official_email=r[5],
            official_phone=r[6],
            city=r[7],
            state=r[8],
            updated_at=r[9],
        )

    def fetch_school_by_code(self, school_code: str) -> LegacySchoolRecord | None:
        rows = self._legacy_db.fetch_all(_SELECT_SCHOOL_BY_CODE_SQL, (school_code,))
        if not rows:
            return None
        r = rows[0]
        return LegacySchoolRecord(
            id=r[0],
            school_code=r[1],
            school_name=r[2],
            status=r[3],
            approval_status=r[4],
            official_email=r[5],
            official_phone=r[6],
            city=r[7],
            state=r[8],
            updated_at=r[9],
        )

