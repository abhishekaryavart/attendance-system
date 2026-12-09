"""Repository for school-scoped subjects."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class SubjectRow:
    id: str
    school_id: str
    subject_code: str
    name: str
    subject_type: str
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


class SubjectRepository(BaseRepository):
    """Tenant-scoped SQL access for erp_db.subjects."""

    def create(
        self,
        cur,
        *,
        school_id: str,
        subject_code: str,
        name: str,
        subject_type: str = "CORE",
        is_active: bool = True,
    ) -> SubjectRow:
        row = self.fetch_one(
            cur,
            """
            INSERT INTO subjects (school_id, subject_code, name, subject_type, is_active)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING id::text, school_id::text, subject_code, name, subject_type, is_active, created_at, updated_at;
            """,
            (school_id, subject_code, name, subject_type, is_active),
        )
        return self._to_row(row)

    def get_by_id(self, cur, school_id: str, subject_id: str) -> SubjectRow | None:
        row = self.fetch_one(
            cur,
            """
            SELECT id::text, school_id::text, subject_code, name, subject_type, is_active, created_at, updated_at
            FROM subjects
            WHERE school_id = %s AND id = %s;
            """,
            (school_id, subject_id),
        )
        return self._to_row(row) if row else None

    def list_by_school(
        self,
        cur,
        school_id: str,
        *,
        subject_type: str | None = None,
        is_active: bool | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[SubjectRow]:
        clauses = ["school_id = %s"]
        params: list[object] = [school_id]
        if subject_type is not None:
            clauses.append("subject_type = %s")
            params.append(subject_type)
        if is_active is not None:
            clauses.append("is_active = %s")
            params.append(is_active)
        params.extend([limit, offset])

        rows = self.fetch_all(
            cur,
            f"""
            SELECT id::text, school_id::text, subject_code, name, subject_type, is_active, created_at, updated_at
            FROM subjects
            WHERE {' AND '.join(clauses)}
            ORDER BY name ASC, subject_code ASC
            LIMIT %s OFFSET %s;
            """,
            tuple(params),
        )
        return [self._to_row(r) for r in rows]

    def update_fields(
        self,
        cur,
        *,
        school_id: str,
        subject_id: str,
        subject_code: str,
        name: str,
        subject_type: str,
        is_active: bool,
    ) -> SubjectRow | None:
        row = self.fetch_one(
            cur,
            """
            UPDATE subjects
            SET subject_code = %s,
                name = %s,
                subject_type = %s,
                is_active = %s
            WHERE school_id = %s AND id = %s
            RETURNING id::text, school_id::text, subject_code, name, subject_type, is_active, created_at, updated_at;
            """,
            (subject_code, name, subject_type, is_active, school_id, subject_id),
        )
        return self._to_row(row) if row else None

    @staticmethod
    def _to_row(row: tuple) -> SubjectRow:
        return SubjectRow(
            id=row[0],
            school_id=row[1],
            subject_code=row[2],
            name=row[3],
            subject_type=row[4],
            is_active=bool(row[5]),
            created_at=row[6],
            updated_at=row[7],
        )

