"""Repository for school-scoped sections and class teacher references."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class SectionRow:
    id: str
    school_id: str
    class_id: str
    class_code: str | None
    class_name: str | None
    name: str
    capacity: int | None
    class_teacher_id: str | None
    class_teacher_code: str | None
    class_teacher_name: str | None
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


class SectionRepository(BaseRepository):
    """Tenant-scoped SQL access for erp_db.sections."""

    _BASE_SELECT = """
        SELECT s.id::text, s.school_id::text, s.class_id::text,
               c.class_code, c.name, s.name, s.capacity,
               s.class_teacher_id::text, st.staff_code, st.full_name,
               s.is_active, s.created_at, s.updated_at
        FROM sections s
        JOIN classes c ON c.school_id = s.school_id AND c.id = s.class_id
        LEFT JOIN staff_registry st ON st.school_id = s.school_id AND st.id = s.class_teacher_id
    """

    def create(
        self,
        cur,
        *,
        school_id: str,
        class_id: str,
        name: str,
        capacity: int | None = None,
        is_active: bool = True,
    ) -> SectionRow:
        inserted = self.fetch_one(
            cur,
            """
            INSERT INTO sections (school_id, class_id, name, capacity, is_active)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING id::text;
            """,
            (school_id, class_id, name, capacity, is_active),
        )
        return self.get_by_id(cur, school_id, inserted[0])

    def get_by_id(self, cur, school_id: str, section_id: str) -> SectionRow | None:
        row = self.fetch_one(
            cur,
            f"{self._BASE_SELECT} WHERE s.school_id = %s AND s.id = %s;",
            (school_id, section_id),
        )
        return self._to_row(row) if row else None

    def list_by_school(
        self,
        cur,
        school_id: str,
        *,
        class_id: str | None = None,
        is_active: bool | None = None,
        class_teacher_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[SectionRow]:
        clauses = ["s.school_id = %s"]
        params: list[object] = [school_id]
        if class_id is not None:
            clauses.append("s.class_id = %s")
            params.append(class_id)
        if is_active is not None:
            clauses.append("s.is_active = %s")
            params.append(is_active)
        if class_teacher_id is not None:
            clauses.append("s.class_teacher_id = %s")
            params.append(class_teacher_id)
        params.extend([limit, offset])

        rows = self.fetch_all(
            cur,
            f"""
            {self._BASE_SELECT}
            WHERE {' AND '.join(clauses)}
            ORDER BY c.numeric_order ASC, c.name ASC, s.name ASC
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
        section_id: str,
        name: str,
        capacity: int | None,
        is_active: bool,
    ) -> SectionRow | None:
        updated = self.fetch_one(
            cur,
            """
            UPDATE sections
            SET name = %s,
                capacity = %s,
                is_active = %s
            WHERE school_id = %s AND id = %s
            RETURNING id::text;
            """,
            (name, capacity, is_active, school_id, section_id),
        )
        if not updated:
            return None
        return self.get_by_id(cur, school_id, section_id)

    def set_class_teacher(
        self,
        cur,
        *,
        school_id: str,
        section_id: str,
        class_teacher_id: str | None,
    ) -> SectionRow | None:
        updated = self.fetch_one(
            cur,
            """
            UPDATE sections
            SET class_teacher_id = %s
            WHERE school_id = %s AND id = %s
            RETURNING id::text;
            """,
            (class_teacher_id, school_id, section_id),
        )
        if not updated:
            return None
        return self.get_by_id(cur, school_id, section_id)

    @staticmethod
    def _to_row(row: tuple) -> SectionRow:
        return SectionRow(
            id=row[0],
            school_id=row[1],
            class_id=row[2],
            class_code=row[3],
            class_name=row[4],
            name=row[5],
            capacity=int(row[6]) if row[6] is not None else None,
            class_teacher_id=row[7],
            class_teacher_code=row[8],
            class_teacher_name=row[9],
            is_active=bool(row[10]),
            created_at=row[11],
            updated_at=row[12],
        )

