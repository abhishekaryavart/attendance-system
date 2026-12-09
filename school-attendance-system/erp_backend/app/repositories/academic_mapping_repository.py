"""Repository for school-scoped class_subjects mappings."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class ClassSubjectRow:
    id: str
    school_id: str
    academic_year_id: str
    academic_year_code: str
    academic_year_status: str
    class_id: str
    class_code: str
    class_name: str
    section_id: str | None
    section_name: str | None
    subject_id: str
    subject_code: str
    subject_name: str
    subject_type: str
    teacher_id: str | None
    teacher_code: str | None
    teacher_name: str | None
    is_mandatory: bool
    created_at: datetime | None
    updated_at: datetime | None


class AcademicMappingRepository(BaseRepository):
    """Tenant-scoped SQL access for erp_db.class_subjects."""

    _BASE_SELECT = """
        SELECT cs.id::text, cs.school_id::text,
               cs.academic_year_id::text, ay.year_code, ay.status,
               cs.class_id::text, c.class_code, c.name,
               cs.section_id::text, sec.name,
               cs.subject_id::text, sub.subject_code, sub.name, sub.subject_type,
               cs.teacher_id::text, st.staff_code, st.full_name,
               cs.is_mandatory, cs.created_at, cs.updated_at
        FROM class_subjects cs
        JOIN academic_years ay ON ay.school_id = cs.school_id AND ay.id = cs.academic_year_id
        JOIN classes c ON c.school_id = cs.school_id AND c.id = cs.class_id
        LEFT JOIN sections sec ON sec.school_id = cs.school_id AND sec.id = cs.section_id
        JOIN subjects sub ON sub.school_id = cs.school_id AND sub.id = cs.subject_id
        LEFT JOIN staff_registry st ON st.school_id = cs.school_id AND st.id = cs.teacher_id
    """

    def create(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str,
        class_id: str,
        section_id: str | None,
        subject_id: str,
        is_mandatory: bool = True,
        teacher_id: str | None = None,
    ) -> ClassSubjectRow:
        inserted = self.fetch_one(
            cur,
            """
            INSERT INTO class_subjects (
                school_id, academic_year_id, class_id, section_id, subject_id, teacher_id, is_mandatory
            ) VALUES (%s, %s, %s, %s, %s, %s, %s)
            RETURNING id::text;
            """,
            (school_id, academic_year_id, class_id, section_id, subject_id, teacher_id, is_mandatory),
        )
        return self.get_by_id(cur, school_id, inserted[0])

    def get_by_id(self, cur, school_id: str, mapping_id: str) -> ClassSubjectRow | None:
        row = self.fetch_one(
            cur,
            f"{self._BASE_SELECT} WHERE cs.school_id = %s AND cs.id = %s;",
            (school_id, mapping_id),
        )
        return self._to_row(row) if row else None

    def find_exact_mapping(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str,
        class_id: str,
        section_id: str | None,
        subject_id: str,
    ) -> ClassSubjectRow | None:
        if section_id is None:
            row = self.fetch_one(
                cur,
                f"""
                {self._BASE_SELECT}
                WHERE cs.school_id = %s
                  AND cs.academic_year_id = %s
                  AND cs.class_id = %s
                  AND cs.section_id IS NULL
                  AND cs.subject_id = %s;
                """,
                (school_id, academic_year_id, class_id, subject_id),
            )
        else:
            row = self.fetch_one(
                cur,
                f"""
                {self._BASE_SELECT}
                WHERE cs.school_id = %s
                  AND cs.academic_year_id = %s
                  AND cs.class_id = %s
                  AND cs.section_id = %s
                  AND cs.subject_id = %s;
                """,
                (school_id, academic_year_id, class_id, section_id, subject_id),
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
        subject_id: str | None = None,
        teacher_id: str | None = None,
        only_assigned_teachers: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> list[ClassSubjectRow]:
        clauses = ["cs.school_id = %s"]
        params: list[object] = [school_id]
        if academic_year_id is not None:
            clauses.append("cs.academic_year_id = %s")
            params.append(academic_year_id)
        if class_id is not None:
            clauses.append("cs.class_id = %s")
            params.append(class_id)
        if section_id is not None:
            clauses.append("cs.section_id = %s")
            params.append(section_id)
        if subject_id is not None:
            clauses.append("cs.subject_id = %s")
            params.append(subject_id)
        if teacher_id is not None:
            clauses.append("cs.teacher_id = %s")
            params.append(teacher_id)
        if only_assigned_teachers:
            clauses.append("cs.teacher_id IS NOT NULL")
        params.extend([limit, offset])

        rows = self.fetch_all(
            cur,
            f"""
            {self._BASE_SELECT}
            WHERE {' AND '.join(clauses)}
            ORDER BY ay.start_date DESC, c.numeric_order ASC, sec.name ASC NULLS FIRST, sub.name ASC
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
        mapping_id: str,
        is_mandatory: bool,
        teacher_id: str | None,
    ) -> ClassSubjectRow | None:
        updated = self.fetch_one(
            cur,
            """
            UPDATE class_subjects
            SET is_mandatory = %s,
                teacher_id = %s
            WHERE school_id = %s AND id = %s
            RETURNING id::text;
            """,
            (is_mandatory, teacher_id, school_id, mapping_id),
        )
        if not updated:
            return None
        return self.get_by_id(cur, school_id, mapping_id)

    def set_teacher(
        self,
        cur,
        *,
        school_id: str,
        mapping_id: str,
        teacher_id: str | None,
    ) -> ClassSubjectRow | None:
        updated = self.fetch_one(
            cur,
            """
            UPDATE class_subjects
            SET teacher_id = %s
            WHERE school_id = %s AND id = %s
            RETURNING id::text;
            """,
            (teacher_id, school_id, mapping_id),
        )
        if not updated:
            return None
        return self.get_by_id(cur, school_id, mapping_id)

    def has_downstream_exam_references(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str,
        class_id: str,
        subject_id: str,
    ) -> bool:
        row = self.fetch_one(
            cur,
            """
            SELECT EXISTS (
                SELECT 1
                FROM exam_schedules es
                JOIN exams e ON e.school_id = es.school_id AND e.id = es.exam_id
                WHERE es.school_id = %s
                  AND e.academic_year_id = %s
                  AND es.class_id = %s
                  AND es.subject_id = %s
            );
            """,
            (school_id, academic_year_id, class_id, subject_id),
        )
        return bool(row and row[0])

    @staticmethod
    def _to_row(row: tuple) -> ClassSubjectRow:
        return ClassSubjectRow(
            id=row[0],
            school_id=row[1],
            academic_year_id=row[2],
            academic_year_code=row[3],
            academic_year_status=row[4],
            class_id=row[5],
            class_code=row[6],
            class_name=row[7],
            section_id=row[8],
            section_name=row[9],
            subject_id=row[10],
            subject_code=row[11],
            subject_name=row[12],
            subject_type=row[13],
            teacher_id=row[14],
            teacher_code=row[15],
            teacher_name=row[16],
            is_mandatory=bool(row[17]),
            created_at=row[18],
            updated_at=row[19],
        )

