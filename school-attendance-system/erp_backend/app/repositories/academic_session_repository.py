"""Repository for school-scoped academic_years (academic sessions)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class AcademicSessionRow:
    id: str
    school_id: str
    year_code: str
    name: str
    start_date: date
    end_date: date
    is_current: bool
    status: str
    created_at: datetime | None
    updated_at: datetime | None


class AcademicSessionRepository(BaseRepository):
    """Tenant-scoped SQL access for academic_years."""

    def lock_school_for_session_change(self, cur, school_id: str) -> None:
        cur.execute("SELECT id::text FROM school_registry WHERE id = %s FOR UPDATE;", (school_id,))

    def create(
        self,
        cur,
        *,
        school_id: str,
        year_code: str,
        name: str,
        start_date: date,
        end_date: date,
        status: str = "UPCOMING",
        is_current: bool = False,
    ) -> AcademicSessionRow:
        row = self.fetch_one(
            cur,
            """
            INSERT INTO academic_years (
                school_id, year_code, name, start_date, end_date, status, is_current
            ) VALUES (%s, %s, %s, %s, %s, %s, %s)
            RETURNING id::text, school_id::text, year_code, name, start_date, end_date,
                      is_current, status, created_at, updated_at;
            """,
            (school_id, year_code, name, start_date, end_date, status, is_current),
        )
        return self._to_row(row)

    def get_by_id(self, cur, school_id: str, session_id: str) -> AcademicSessionRow | None:
        row = self.fetch_one(
            cur,
            """
            SELECT id::text, school_id::text, year_code, name, start_date, end_date,
                   is_current, status, created_at, updated_at
            FROM academic_years
            WHERE school_id = %s AND id = %s;
            """,
            (school_id, session_id),
        )
        return self._to_row(row) if row else None

    def get_current(self, cur, school_id: str) -> AcademicSessionRow | None:
        row = self.fetch_one(
            cur,
            """
            SELECT id::text, school_id::text, year_code, name, start_date, end_date,
                   is_current, status, created_at, updated_at
            FROM academic_years
            WHERE school_id = %s AND is_current = TRUE;
            """,
            (school_id,),
        )
        return self._to_row(row) if row else None

    def list_by_school(
        self,
        cur,
        school_id: str,
        *,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[AcademicSessionRow]:
        if status:
            rows = self.fetch_all(
                cur,
                """
                SELECT id::text, school_id::text, year_code, name, start_date, end_date,
                       is_current, status, created_at, updated_at
                FROM academic_years
                WHERE school_id = %s AND status = %s
                ORDER BY start_date DESC, created_at DESC
                LIMIT %s OFFSET %s;
                """,
                (school_id, status, limit, offset),
            )
        else:
            rows = self.fetch_all(
                cur,
                """
                SELECT id::text, school_id::text, year_code, name, start_date, end_date,
                       is_current, status, created_at, updated_at
                FROM academic_years
                WHERE school_id = %s
                ORDER BY start_date DESC, created_at DESC
                LIMIT %s OFFSET %s;
                """,
                (school_id, limit, offset),
            )
        return [self._to_row(r) for r in rows]

    def update_fields(
        self,
        cur,
        *,
        school_id: str,
        session_id: str,
        year_code: str,
        name: str,
        start_date: date,
        end_date: date,
    ) -> AcademicSessionRow | None:
        row = self.fetch_one(
            cur,
            """
            UPDATE academic_years
            SET year_code = %s,
                name = %s,
                start_date = %s,
                end_date = %s
            WHERE school_id = %s AND id = %s
            RETURNING id::text, school_id::text, year_code, name, start_date, end_date,
                      is_current, status, created_at, updated_at;
            """,
            (year_code, name, start_date, end_date, school_id, session_id),
        )
        return self._to_row(row) if row else None

    def activate(self, cur, *, school_id: str, session_id: str) -> AcademicSessionRow | None:
        row = self.fetch_one(
            cur,
            """
            UPDATE academic_years
            SET status = 'ACTIVE',
                is_current = TRUE
            WHERE school_id = %s AND id = %s
            RETURNING id::text, school_id::text, year_code, name, start_date, end_date,
                      is_current, status, created_at, updated_at;
            """,
            (school_id, session_id),
        )
        return self._to_row(row) if row else None

    def close(self, cur, *, school_id: str, session_id: str) -> AcademicSessionRow | None:
        row = self.fetch_one(
            cur,
            """
            UPDATE academic_years
            SET status = 'CLOSED',
                is_current = FALSE
            WHERE school_id = %s AND id = %s
            RETURNING id::text, school_id::text, year_code, name, start_date, end_date,
                      is_current, status, created_at, updated_at;
            """,
            (school_id, session_id),
        )
        return self._to_row(row) if row else None

    @staticmethod
    def _to_row(row: tuple) -> AcademicSessionRow:
        return AcademicSessionRow(
            id=row[0],
            school_id=row[1],
            year_code=row[2],
            name=row[3],
            start_date=row[4],
            end_date=row[5],
            is_current=bool(row[6]),
            status=row[7],
            created_at=row[8],
            updated_at=row[9],
        )

