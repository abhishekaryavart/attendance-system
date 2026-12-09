"""Repository for school-scoped classes and configurable class progression."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class ClassRow:
    id: str
    school_id: str
    class_code: str
    name: str
    numeric_order: int
    is_active: bool
    next_class_id: str | None = None
    next_class_code: str | None = None
    next_class_name: str | None = None
    is_terminal: bool = False
    created_at: datetime | None = None
    updated_at: datetime | None = None


class ClassRepository(BaseRepository):
    """Tenant-scoped SQL access for erp_db.classes including Migration 014 progression."""

    _BASE_SELECT = """
        SELECT c.id::text, c.school_id::text, c.class_code, c.name, c.numeric_order,
               c.is_active, c.next_class_id::text, nxt.class_code, nxt.name,
               c.is_terminal, c.created_at, c.updated_at
        FROM classes c
        LEFT JOIN classes nxt
          ON nxt.school_id = c.school_id AND nxt.id = c.next_class_id
    """

    def lock_school_for_progression(self, cur, school_id: str) -> None:
        cur.execute("SELECT id::text FROM school_registry WHERE id = %s FOR UPDATE;", (school_id,))

    def create(
        self,
        cur,
        *,
        school_id: str,
        class_code: str,
        name: str,
        numeric_order: int = 0,
        is_active: bool = True,
        next_class_id: str | None = None,
        is_terminal: bool = False,
    ) -> ClassRow:
        inserted = self.fetch_one(
            cur,
            """
            INSERT INTO classes (school_id, class_code, name, numeric_order, is_active, next_class_id, is_terminal)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            RETURNING id::text;
            """,
            (school_id, class_code, name, numeric_order, is_active, next_class_id, is_terminal),
        )
        return self.get_by_id(cur, school_id, inserted[0])

    def get_by_id(self, cur, school_id: str, class_id: str) -> ClassRow | None:
        row = self.fetch_one(
            cur,
            f"{self._BASE_SELECT} WHERE c.school_id = %s AND c.id = %s;",
            (school_id, class_id),
        )
        return self._to_row(row) if row else None

    def list_by_school(
        self,
        cur,
        school_id: str,
        *,
        is_active: bool | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[ClassRow]:
        if is_active is not None:
            rows = self.fetch_all(
                cur,
                f"""
                {self._BASE_SELECT}
                WHERE c.school_id = %s AND c.is_active = %s
                ORDER BY c.numeric_order ASC, c.name ASC
                LIMIT %s OFFSET %s;
                """,
                (school_id, is_active, limit, offset),
            )
        else:
            rows = self.fetch_all(
                cur,
                f"""
                {self._BASE_SELECT}
                WHERE c.school_id = %s
                ORDER BY c.numeric_order ASC, c.name ASC
                LIMIT %s OFFSET %s;
                """,
                (school_id, limit, offset),
            )
        return [self._to_row(r) for r in rows]

    def list_all_for_school(self, cur, school_id: str) -> list[ClassRow]:
        return self.list_by_school(cur, school_id, is_active=None, limit=500, offset=0)

    def update_fields(
        self,
        cur,
        *,
        school_id: str,
        class_id: str,
        class_code: str,
        name: str,
        numeric_order: int,
        is_active: bool,
        next_class_id: str | None = None,
        is_terminal: bool = False,
    ) -> ClassRow | None:
        updated = self.fetch_one(
            cur,
            """
            UPDATE classes
            SET class_code = %s,
                name = %s,
                numeric_order = %s,
                is_active = %s,
                next_class_id = %s,
                is_terminal = %s
            WHERE school_id = %s AND id = %s
            RETURNING id::text;
            """,
            (class_code, name, numeric_order, is_active, next_class_id, is_terminal, school_id, class_id),
        )
        if not updated:
            return None
        return self.get_by_id(cur, school_id, class_id)

    def update_progression(
        self,
        cur,
        *,
        school_id: str,
        class_id: str,
        next_class_id: str | None,
        is_terminal: bool,
    ) -> ClassRow | None:
        updated = self.fetch_one(
            cur,
            """
            UPDATE classes
            SET next_class_id = %s,
                is_terminal = %s
            WHERE school_id = %s AND id = %s
            RETURNING id::text;
            """,
            (next_class_id, is_terminal, school_id, class_id),
        )
        if not updated:
            return None
        return self.get_by_id(cur, school_id, class_id)

    def list_referrers(self, cur, *, school_id: str, target_class_id: str) -> list[ClassRow]:
        rows = self.fetch_all(
            cur,
            f"""
            {self._BASE_SELECT}
            WHERE c.school_id = %s AND c.next_class_id = %s
            ORDER BY c.numeric_order ASC, c.name ASC;
            """,
            (school_id, target_class_id),
        )
        return [self._to_row(r) for r in rows]

    @staticmethod
    def _to_row(row: tuple) -> ClassRow:
        return ClassRow(
            id=row[0],
            school_id=row[1],
            class_code=row[2],
            name=row[3],
            numeric_order=int(row[4]),
            is_active=bool(row[5]),
            next_class_id=row[6],
            next_class_code=row[7],
            next_class_name=row[8],
            is_terminal=bool(row[9]),
            created_at=row[10],
            updated_at=row[11],
        )
