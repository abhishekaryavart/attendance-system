"""Repository for school-scoped session student_enrollments & Option A rollover lineage."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class EnrollmentRow:
    id: str
    school_id: str
    student_id: str
    student_code: str
    admission_no: str | None
    student_name: str
    student_status: str
    academic_year_id: str
    academic_year_code: str
    academic_year_status: str
    academic_year_start_date: date
    academic_year_is_current: bool
    class_id: str
    class_code: str
    class_name: str
    class_is_terminal: bool
    class_next_id: str | None
    section_id: str | None
    section_name: str | None
    section_capacity: int | None
    roll_no: str | None
    enrollment_status: str
    enrolled_date: date
    promoted_from_enrollment_id: str | None
    promotion_decision: str | None
    promotion_remarks: str | None
    promoted_by: str | None
    promoted_at: datetime | None
    decision_updated_at: datetime | None
    created_at: datetime | None
    updated_at: datetime | None


class EnrollmentRepository(BaseRepository):
    """Tenant-scoped SQL access for erp_db.student_enrollments."""

    _SELECT = """
        SELECT se.id::text, se.school_id::text,
               se.student_id::text, s.student_code, s.admission_no, s.full_name, s.status,
               se.academic_year_id::text, ay.year_code, ay.status, ay.start_date, ay.is_current,
               se.class_id::text, c.class_code, c.name, c.is_terminal, c.next_class_id::text,
               se.section_id::text, sec.name, sec.capacity,
               se.roll_no, se.enrollment_status, se.enrolled_date,
               se.promoted_from_enrollment_id::text,
               se.promotion_decision, se.promotion_remarks,
               se.promoted_by::text, se.promoted_at, se.decision_updated_at,
               se.created_at, se.updated_at
        FROM student_enrollments se
        JOIN students s ON s.school_id = se.school_id AND s.id = se.student_id
        JOIN academic_years ay ON ay.school_id = se.school_id AND ay.id = se.academic_year_id
        JOIN classes c ON c.school_id = se.school_id AND c.id = se.class_id
        LEFT JOIN sections sec ON sec.school_id = se.school_id AND sec.id = se.section_id
    """

    def authorize_rollover_context(self, cur) -> None:
        cur.execute("SET LOCAL erp.rollover_context = 'AUTHORIZED';")

    def lock_section_allocation(
        self, cur, *, school_id: str, academic_year_id: str, class_id: str, section_id: str | None
    ) -> None:
        if section_id:
            cur.execute(
                "SELECT id::text FROM sections WHERE school_id = %s AND id = %s FOR UPDATE;",
                (school_id, section_id),
            )
        cur.execute(
            "SELECT pg_advisory_xact_lock(hashtext(%s));",
            (f"erp_enr:{school_id}:{academic_year_id}:{class_id}:{section_id or 'NONE'}",),
        )

    def count_active_in_section(self, cur, *, school_id: str, academic_year_id: str, section_id: str) -> int:
        row = self.fetch_one(
            cur,
            """
            SELECT COUNT(*) FROM student_enrollments
            WHERE school_id = %s
              AND academic_year_id = %s
              AND section_id = %s
              AND enrollment_status = 'ACTIVE';
            """,
            (school_id, academic_year_id, section_id),
        )
        return int(row[0]) if row else 0

    def create(
        self,
        cur,
        *,
        school_id: str,
        student_id: str,
        academic_year_id: str,
        class_id: str,
        section_id: str | None = None,
        roll_no: str | None = None,
        enrollment_status: str = "ACTIVE",
        enrolled_date: date | None = None,
        promoted_from_enrollment_id: str | None = None,
    ) -> EnrollmentRow:
        inserted = self.fetch_one(
            cur,
            """
            INSERT INTO student_enrollments (
                school_id, student_id, academic_year_id, class_id, section_id,
                roll_no, enrollment_status, enrolled_date, promoted_from_enrollment_id
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, COALESCE(%s, CURRENT_DATE), %s
            )
            RETURNING id::text;
            """,
            (
                school_id,
                student_id,
                academic_year_id,
                class_id,
                section_id,
                roll_no,
                enrollment_status,
                enrolled_date,
                promoted_from_enrollment_id,
            ),
        )
        return self.get_by_id(cur, school_id, inserted[0])

    def get_by_id(self, cur, school_id: str, enrollment_id: str, *, for_update: bool = False) -> EnrollmentRow | None:
        if for_update:
            self.fetch_one(
                cur,
                "SELECT id::text FROM student_enrollments WHERE school_id = %s AND id = %s FOR UPDATE;",
                (school_id, enrollment_id),
            )
        row = self.fetch_one(
            cur,
            f"{self._SELECT} WHERE se.school_id = %s AND se.id = %s;",
            (school_id, enrollment_id),
        )
        return self._to_row(row) if row else None

    def get_for_student_year(
        self, cur, *, school_id: str, student_id: str, academic_year_id: str, for_update: bool = False
    ) -> EnrollmentRow | None:
        if for_update:
            self.fetch_one(
                cur,
                """
                SELECT id::text FROM student_enrollments
                WHERE school_id = %s AND student_id = %s AND academic_year_id = %s FOR UPDATE;
                """,
                (school_id, student_id, academic_year_id),
            )
        row = self.fetch_one(
            cur,
            f"{self._SELECT} WHERE se.school_id = %s AND se.student_id = %s AND se.academic_year_id = %s;",
            (school_id, student_id, academic_year_id),
        )
        return self._to_row(row) if row else None

    def get_current_for_student(
        self, cur, *, school_id: str, student_id: str, academic_year_id: str | None = None
    ) -> EnrollmentRow | None:
        if academic_year_id is not None:
            row = self.fetch_one(
                cur,
                f"""
                {self._SELECT}
                WHERE se.school_id = %s AND se.student_id = %s AND se.academic_year_id = %s
                ORDER BY (se.enrollment_status = 'ACTIVE') DESC, se.created_at DESC
                LIMIT 1;
                """,
                (school_id, student_id, academic_year_id),
            )
            return self._to_row(row) if row else None

        row = self.fetch_one(
            cur,
            f"""
            {self._SELECT}
            WHERE se.school_id = %s AND se.student_id = %s
            ORDER BY ay.is_current DESC,
                     (ay.status = 'ACTIVE') DESC,
                     (ay.status = 'UPCOMING') DESC,
                     (se.enrollment_status = 'ACTIVE') DESC,
                     ay.start_date DESC,
                     se.created_at DESC
            LIMIT 1;
            """,
            (school_id, student_id),
        )
        return self._to_row(row) if row else None

    def list_current_by_student_ids(
        self, cur, *, school_id: str, student_ids: list[str], academic_year_id: str | None = None
    ) -> dict[str, EnrollmentRow]:
        """Batch-fetch best matching academic session enrollment per student without N+1 queries."""
        if not student_ids:
            return {}
        if academic_year_id is not None:
            rows = self.fetch_all(
                cur,
                f"""
                SELECT DISTINCT ON (se.student_id)
                       se.id::text, se.school_id::text,
                       se.student_id::text, s.student_code, s.admission_no, s.full_name, s.status,
                       se.academic_year_id::text, ay.year_code, ay.status, ay.start_date, ay.is_current,
                       se.class_id::text, c.class_code, c.name, c.is_terminal, c.next_class_id::text,
                       se.section_id::text, sec.name, sec.capacity,
                       se.roll_no, se.enrollment_status, se.enrolled_date,
                       se.promoted_from_enrollment_id::text,
                       se.promotion_decision, se.promotion_remarks,
                       se.promoted_by::text, se.promoted_at, se.decision_updated_at,
                       se.created_at, se.updated_at
                FROM student_enrollments se
                JOIN students s ON s.school_id = se.school_id AND s.id = se.student_id
                JOIN academic_years ay ON ay.school_id = se.school_id AND ay.id = se.academic_year_id
                JOIN classes c ON c.school_id = se.school_id AND c.id = se.class_id
                LEFT JOIN sections sec ON sec.school_id = se.school_id AND sec.id = se.section_id
                WHERE se.school_id = %s
                  AND se.student_id = ANY(%s::uuid[])
                  AND se.academic_year_id = %s
                ORDER BY se.student_id, (se.enrollment_status = 'ACTIVE') DESC, se.created_at DESC;
                """,
                (school_id, student_ids, academic_year_id),
            )
        else:
            rows = self.fetch_all(
                cur,
                f"""
                SELECT DISTINCT ON (se.student_id)
                       se.id::text, se.school_id::text,
                       se.student_id::text, s.student_code, s.admission_no, s.full_name, s.status,
                       se.academic_year_id::text, ay.year_code, ay.status, ay.start_date, ay.is_current,
                       se.class_id::text, c.class_code, c.name, c.is_terminal, c.next_class_id::text,
                       se.section_id::text, sec.name, sec.capacity,
                       se.roll_no, se.enrollment_status, se.enrolled_date,
                       se.promoted_from_enrollment_id::text,
                       se.promotion_decision, se.promotion_remarks,
                       se.promoted_by::text, se.promoted_at, se.decision_updated_at,
                       se.created_at, se.updated_at
                FROM student_enrollments se
                JOIN students s ON s.school_id = se.school_id AND s.id = se.student_id
                JOIN academic_years ay ON ay.school_id = se.school_id AND ay.id = se.academic_year_id
                JOIN classes c ON c.school_id = se.school_id AND c.id = se.class_id
                LEFT JOIN sections sec ON sec.school_id = se.school_id AND sec.id = se.section_id
                WHERE se.school_id = %s
                  AND se.student_id = ANY(%s::uuid[])
                ORDER BY se.student_id,
                         ay.is_current DESC,
                         (ay.status = 'ACTIVE') DESC,
                         (ay.status = 'UPCOMING') DESC,
                         (se.enrollment_status = 'ACTIVE') DESC,
                         ay.start_date DESC,
                         se.created_at DESC;
                """,
                (school_id, student_ids),
            )
        mapping: dict[str, EnrollmentRow] = {}
        for r in rows:
            enr = self._to_row(r)
            mapping[enr.student_id] = enr
        return mapping

    def list_for_student(self, cur, *, school_id: str, student_id: str, limit: int = 50, offset: int = 0) -> list[EnrollmentRow]:
        rows = self.fetch_all(
            cur,
            f"""
            {self._SELECT}
            WHERE se.school_id = %s AND se.student_id = %s
            ORDER BY ay.start_date DESC, se.created_at DESC
            LIMIT %s OFFSET %s;
            """,
            (school_id, student_id, limit, offset),
        )
        return [self._to_row(r) for r in rows]

    def list_by_school(
        self,
        cur,
        school_id: str,
        *,
        academic_year_id: str | None = None,
        class_id: str | None = None,
        section_id: str | None = None,
        student_id: str | None = None,
        enrollment_status: str | None = None,
        promotion_decision: str | None = None,
        teacher_scope_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[EnrollmentRow]:
        clauses = ["se.school_id = %s"]
        params: list[object] = [school_id]
        if academic_year_id is not None:
            clauses.append("se.academic_year_id = %s")
            params.append(academic_year_id)
        if class_id is not None:
            clauses.append("se.class_id = %s")
            params.append(class_id)
        if section_id is not None:
            clauses.append("se.section_id = %s")
            params.append(section_id)
        if student_id is not None:
            clauses.append("se.student_id = %s")
            params.append(student_id)
        if enrollment_status is not None:
            clauses.append("se.enrollment_status = %s")
            params.append(enrollment_status)
        if promotion_decision is not None:
            clauses.append("se.promotion_decision = %s")
            params.append(promotion_decision)
        if teacher_scope_id is not None:
            clauses.append(
                """
                (
                    EXISTS (
                        SELECT 1 FROM class_teacher_assignments cta
                        WHERE cta.school_id = se.school_id
                          AND cta.academic_year_id = se.academic_year_id
                          AND cta.section_id = se.section_id
                          AND cta.teacher_id = %s
                          AND cta.status = 'ACTIVE'
                    )
                    OR EXISTS (
                        SELECT 1 FROM class_subjects cs
                        WHERE cs.school_id = se.school_id
                          AND cs.academic_year_id = se.academic_year_id
                          AND cs.class_id = se.class_id
                          AND (cs.section_id IS NULL OR cs.section_id = se.section_id)
                          AND cs.teacher_id = %s
                    )
                )
                """
            )
            params.extend([teacher_scope_id, teacher_scope_id])
        params.extend([limit, offset])

        rows = self.fetch_all(
            cur,
            f"""
            {self._SELECT}
            WHERE {' AND '.join(clauses)}
            ORDER BY ay.start_date DESC, c.numeric_order ASC, sec.name ASC NULLS FIRST, se.roll_no ASC NULLS LAST, s.full_name ASC, se.id ASC
            LIMIT %s OFFSET %s;
            """,
            tuple(params),
        )
        return [self._to_row(r) for r in rows]

    def update_placement(
        self,
        cur,
        *,
        school_id: str,
        enrollment_id: str,
        class_id: str,
        section_id: str | None,
        roll_no: str | None,
    ) -> EnrollmentRow | None:
        updated = self.fetch_one(
            cur,
            """
            UPDATE student_enrollments
            SET class_id = %s,
                section_id = %s,
                roll_no = %s
            WHERE school_id = %s AND id = %s
            RETURNING id::text;
            """,
            (class_id, section_id, roll_no, school_id, enrollment_id),
        )
        return self.get_by_id(cur, school_id, enrollment_id) if updated else None

    def set_rollover_outcome(
        self,
        cur,
        *,
        school_id: str,
        enrollment_id: str,
        enrollment_status: str,
        promotion_decision: str,
        promotion_remarks: str | None,
        actor_id: str,
        mark_promoted_timestamp: bool,
    ) -> EnrollmentRow | None:
        updated = self.fetch_one(
            cur,
            """
            UPDATE student_enrollments
            SET enrollment_status = %s,
                promotion_decision = %s,
                promotion_remarks = %s,
                promoted_by = %s,
                decision_updated_at = CURRENT_TIMESTAMP,
                promoted_at = CASE WHEN %s THEN CURRENT_TIMESTAMP ELSE promoted_at END
            WHERE school_id = %s AND id = %s
            RETURNING id::text;
            """,
            (
                enrollment_status,
                promotion_decision,
                promotion_remarks,
                actor_id,
                mark_promoted_timestamp,
                school_id,
                enrollment_id,
            ),
        )
        return self.get_by_id(cur, school_id, enrollment_id) if updated else None

    def set_lifecycle_outcome(
        self,
        cur,
        *,
        school_id: str,
        enrollment_id: str,
        enrollment_status: str,
    ) -> EnrollmentRow | None:
        updated = self.fetch_one(
            cur,
            """
            UPDATE student_enrollments
            SET enrollment_status = %s
            WHERE school_id = %s AND id = %s
            RETURNING id::text;
            """,
            (enrollment_status, school_id, enrollment_id),
        )
        return self.get_by_id(cur, school_id, enrollment_id) if updated else None

    @staticmethod
    def _to_row(row: tuple) -> EnrollmentRow:
        return EnrollmentRow(
            id=row[0],
            school_id=row[1],
            student_id=row[2],
            student_code=row[3],
            admission_no=row[4],
            student_name=row[5],
            student_status=row[6],
            academic_year_id=row[7],
            academic_year_code=row[8],
            academic_year_status=row[9],
            academic_year_start_date=row[10],
            academic_year_is_current=bool(row[11]),
            class_id=row[12],
            class_code=row[13],
            class_name=row[14],
            class_is_terminal=bool(row[15]),
            class_next_id=row[16],
            section_id=row[17],
            section_name=row[18],
            section_capacity=int(row[19]) if row[19] is not None else None,
            roll_no=row[20],
            enrollment_status=row[21],
            enrolled_date=row[22],
            promoted_from_enrollment_id=row[23],
            promotion_decision=row[24],
            promotion_remarks=row[25],
            promoted_by=row[26],
            promoted_at=row[27],
            decision_updated_at=row[28],
            created_at=row[29],
            updated_at=row[30],
        )
