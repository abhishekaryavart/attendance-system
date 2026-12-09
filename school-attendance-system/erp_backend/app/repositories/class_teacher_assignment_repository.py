"""Repository for authoritative academic-session-scoped historical class teacher assignments."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class ClassTeacherAssignmentRow:
    id: str
    school_id: str
    academic_year_id: str
    academic_year_code: str
    academic_year_status: str
    academic_year_is_current: bool
    class_id: str
    class_code: str
    class_name: str
    section_id: str
    section_name: str
    section_is_active: bool
    teacher_id: str
    teacher_code: str | None
    teacher_name: str | None
    assigned_from: date
    assigned_until: date | None
    status: str
    end_reason: str | None
    created_at: datetime | None
    updated_at: datetime | None


@dataclass(frozen=True)
class UnreconciledLegacySectionRow:
    section_id: str
    school_id: str
    class_id: str
    class_code: str
    class_name: str
    section_name: str
    class_teacher_id: str
    class_teacher_code: str | None
    class_teacher_name: str | None


class ClassTeacherAssignmentRepository(BaseRepository):
    """Tenant-scoped SQL access for erp_db.class_teacher_assignments."""

    _BASE_SELECT = """
        SELECT cta.id::text, cta.school_id::text,
               cta.academic_year_id::text, ay.year_code, ay.status, ay.is_current,
               cta.class_id::text, c.class_code, c.name,
               cta.section_id::text, s.name, s.is_active,
               cta.teacher_id::text, st.staff_code, st.full_name,
               cta.assigned_from, cta.assigned_until, cta.status, cta.end_reason,
               cta.created_at, cta.updated_at
        FROM class_teacher_assignments cta
        JOIN academic_years ay
          ON ay.school_id = cta.school_id AND ay.id = cta.academic_year_id
        JOIN classes c
          ON c.school_id = cta.school_id AND c.id = cta.class_id
        JOIN sections s
          ON s.school_id = cta.school_id AND s.id = cta.section_id
        JOIN staff_registry st
          ON st.school_id = cta.school_id AND st.id = cta.teacher_id
    """

    def lock_section_year(self, cur, school_id: str, academic_year_id: str, section_id: str) -> None:
        cur.execute(
            "SELECT pg_advisory_xact_lock(hashtext(%s));",
            (f"erp_cta:{school_id}:{academic_year_id}:{section_id}",),
        )

    def create(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str,
        class_id: str,
        section_id: str,
        teacher_id: str,
        assigned_from: date,
        assigned_until: date | None = None,
        status: str = "ACTIVE",
        created_by: str | None = None,
    ) -> ClassTeacherAssignmentRow:
        inserted = self.fetch_one(
            cur,
            """
            INSERT INTO class_teacher_assignments (
                school_id, academic_year_id, class_id, section_id, teacher_id,
                assigned_from, assigned_until, status, created_by
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id::text;
            """,
            (
                school_id,
                academic_year_id,
                class_id,
                section_id,
                teacher_id,
                assigned_from,
                assigned_until,
                status,
                created_by,
            ),
        )
        return self.get_by_id(cur, school_id, inserted[0])

    def get_by_id(self, cur, school_id: str, assignment_id: str) -> ClassTeacherAssignmentRow | None:
        row = self.fetch_one(
            cur,
            f"{self._BASE_SELECT} WHERE cta.school_id = %s AND cta.id = %s;",
            (school_id, assignment_id),
        )
        return self._to_row(row) if row else None

    def get_active_for_section_year(
        self, cur, *, school_id: str, academic_year_id: str, section_id: str
    ) -> ClassTeacherAssignmentRow | None:
        row = self.fetch_one(
            cur,
            f"""
            {self._BASE_SELECT}
            WHERE cta.school_id = %s
              AND cta.academic_year_id = %s
              AND cta.section_id = %s
              AND cta.status = 'ACTIVE';
            """,
            (school_id, academic_year_id, section_id),
        )
        return self._to_row(row) if row else None

    def list_by_school(
        self,
        cur,
        school_id: str,
        *,
        academic_year_id: str | None = None,
        class_id: str | None = None,
        section_id: str | None = None,
        teacher_id: str | None = None,
        status: str | None = None,
        include_history: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> list[ClassTeacherAssignmentRow]:
        clauses = ["cta.school_id = %s"]
        params: list[object] = [school_id]
        if academic_year_id is not None:
            clauses.append("cta.academic_year_id = %s")
            params.append(academic_year_id)
        if class_id is not None:
            clauses.append("cta.class_id = %s")
            params.append(class_id)
        if section_id is not None:
            clauses.append("cta.section_id = %s")
            params.append(section_id)
        if teacher_id is not None:
            clauses.append("cta.teacher_id = %s")
            params.append(teacher_id)
        if status is not None:
            clauses.append("cta.status = %s")
            params.append(status)
        elif not include_history:
            clauses.append("cta.status = 'ACTIVE'")
        params.extend([limit, offset])

        rows = self.fetch_all(
            cur,
            f"""
            {self._BASE_SELECT}
            WHERE {' AND '.join(clauses)}
            ORDER BY ay.start_date DESC, c.numeric_order ASC, s.name ASC,
                     cta.assigned_from DESC, cta.created_at DESC
            LIMIT %s OFFSET %s;
            """,
            tuple(params),
        )
        return [self._to_row(r) for r in rows]

    def close_assignment(
        self,
        cur,
        *,
        school_id: str,
        assignment_id: str,
        status: str,
        assigned_until: date,
        end_reason: str | None = None,
    ) -> ClassTeacherAssignmentRow | None:
        updated = self.fetch_one(
            cur,
            """
            UPDATE class_teacher_assignments
            SET status = %s,
                assigned_until = %s,
                end_reason = %s
            WHERE school_id = %s AND id = %s
            RETURNING id::text;
            """,
            (status, assigned_until, end_reason, school_id, assignment_id),
        )
        if not updated:
            return None
        return self.get_by_id(cur, school_id, assignment_id)

    def list_active_map_for_year(self, cur, *, school_id: str, academic_year_id: str) -> dict[str, str]:
        rows = self.fetch_all(
            cur,
            """
            SELECT section_id::text, teacher_id::text
            FROM class_teacher_assignments
            WHERE school_id = %s AND academic_year_id = %s AND status = 'ACTIVE';
            """,
            (school_id, academic_year_id),
        )
        return {r[0]: r[1] for r in rows}

    def list_unreconciled_legacy_sections(self, cur, school_id: str) -> list[UnreconciledLegacySectionRow]:
        rows = self.fetch_all(
            cur,
            """
            SELECT s.id::text, s.school_id::text, s.class_id::text, c.class_code, c.name,
                   s.name, s.class_teacher_id::text, st.staff_code, st.full_name
            FROM sections s
            JOIN classes c ON c.school_id = s.school_id AND c.id = s.class_id
            LEFT JOIN staff_registry st ON st.school_id = s.school_id AND st.id = s.class_teacher_id
            WHERE s.school_id = %s
              AND s.class_teacher_id IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1
                  FROM class_teacher_assignments cta
                  JOIN academic_years ay ON ay.school_id = cta.school_id AND ay.id = cta.academic_year_id
                  WHERE cta.school_id = s.school_id
                    AND cta.section_id = s.id
                    AND cta.status = 'ACTIVE'
                    AND ay.is_current = TRUE
              )
            ORDER BY c.numeric_order ASC, c.name ASC, s.name ASC;
            """,
            (school_id,),
        )
        return [
            UnreconciledLegacySectionRow(
                section_id=r[0],
                school_id=r[1],
                class_id=r[2],
                class_code=r[3],
                class_name=r[4],
                section_name=r[5],
                class_teacher_id=r[6],
                class_teacher_code=r[7],
                class_teacher_name=r[8],
            )
            for r in rows
        ]

    @staticmethod
    def _to_row(row: tuple) -> ClassTeacherAssignmentRow:
        return ClassTeacherAssignmentRow(
            id=row[0],
            school_id=row[1],
            academic_year_id=row[2],
            academic_year_code=row[3],
            academic_year_status=row[4],
            academic_year_is_current=bool(row[5]),
            class_id=row[6],
            class_code=row[7],
            class_name=row[8],
            section_id=row[9],
            section_name=row[10],
            section_is_active=bool(row[11]),
            teacher_id=row[12],
            teacher_code=row[13],
            teacher_name=row[14],
            assigned_from=row[15],
            assigned_until=row[16],
            status=row[17],
            end_reason=row[18],
            created_at=row[19],
            updated_at=row[20],
        )
