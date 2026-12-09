"""School-scoped repository for Step 10 Examinations, Schedules, Admit Cards, Grading & Marks."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from app.repositories.base import BaseRepository
from app.services.billing_math import ZERO, to_money


@dataclass(frozen=True)
class ExamRow:
    id: str
    school_id: str
    exam_code: str
    academic_year_id: str
    academic_year_code: str
    academic_year_name: str
    name: str
    exam_type: str
    start_date: date
    end_date: date
    status: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class ExamScheduleRow:
    id: str
    school_id: str
    exam_id: str
    class_id: str
    class_code: str
    class_name: str
    subject_id: str
    subject_code: str
    subject_name: str
    subject_type: str
    exam_date: date
    start_time: time | None
    end_time: time | None
    room_no: str | None
    max_marks: Decimal
    pass_marks: Decimal
    created_at: datetime


@dataclass(frozen=True)
class GradingBandRow:
    id: str
    school_id: str
    scale_name: str
    min_percent: Decimal
    max_percent: Decimal
    grade: str
    grade_point: Decimal | None
    remarks: str | None


@dataclass(frozen=True)
class EligibilityRuleRow:
    id: str
    school_id: str
    rule_code: str
    rule_type: str
    academic_year_id: str | None
    exam_id: str | None
    feature_key: str
    max_allowed_due_amount: Decimal
    max_allowed_overdue_months: int
    min_attendance_percent: Decimal
    block_on_overdue_invoice: bool
    allow_manual_override: bool
    is_active: bool


@dataclass(frozen=True)
class StudentExamEnrollmentRow:
    enrollment_id: str
    student_id: str
    student_code: str
    admission_no: str | None
    student_name: str
    student_status: str
    photo_file_id: str | None
    academic_year_id: str
    academic_year_code: str
    academic_year_name: str
    class_id: str
    class_code: str
    class_name: str
    section_id: str | None
    section_name: str | None
    roll_no: str | None
    enrollment_status: str


@dataclass(frozen=True)
class AdmitCardRow:
    id: str
    school_id: str
    admit_card_no: str
    exam_id: str
    student_id: str
    enrollment_id: str
    roll_no: str | None
    seat_no: str | None
    exam_center: str | None
    status: str
    eligibility_rule_id: str | None
    eligibility_overridden: bool
    override_reason: str | None
    pdf_file_id: str | None
    generated_by: str
    generated_at: datetime


@dataclass(frozen=True)
class ExamMarkRow:
    id: str
    school_id: str
    exam_schedule_id: str
    student_id: str
    marks_obtained: Decimal | None
    is_absent: bool
    grade: str | None
    remarks: str | None
    entered_by: str
    entered_by_name: str | None
    verified_by: str | None
    is_locked: bool
    updated_at: datetime


class ExamRepository(BaseRepository):
    """Parameterized school-scoped queries for Migration 008 tables."""

    def get_server_timestamp(self, cur) -> datetime:
        r = self.fetch_one(cur, "SELECT CURRENT_TIMESTAMP;")
        return r[0]

    def get_active_staff(self, cur, school_id: str, staff_id: str) -> tuple[str, str, str] | None:
        """Return (id, staff_code, role) if staff exists and is active in school_id."""
        r = self.fetch_one(
            cur,
            """
            SELECT id::text, staff_code, role
            FROM staff_registry
            WHERE school_id = %s AND id = %s AND status = 'active';
            """,
            (school_id, staff_id),
        )
        return (r[0], r[1], r[2]) if r else None

    def get_academic_year_ref(self, cur, school_id: str, academic_year_id: str) -> tuple[str, str, str] | None:
        r = self.fetch_one(
            cur,
            "SELECT id::text, year_code, name FROM academic_years WHERE school_id = %s AND id = %s;",
            (school_id, academic_year_id),
        )
        return (r[0], r[1], r[2]) if r else None

    def get_class_ref(self, cur, school_id: str, class_id: str) -> tuple[str, str, str] | None:
        r = self.fetch_one(
            cur,
            "SELECT id::text, class_code, name FROM classes WHERE school_id = %s AND id = %s;",
            (school_id, class_id),
        )
        return (r[0], r[1], r[2]) if r else None

    def get_subject_ref(self, cur, school_id: str, subject_id: str) -> tuple[str, str, str, str, bool] | None:
        r = self.fetch_one(
            cur,
            "SELECT id::text, subject_code, name, subject_type, is_active FROM subjects WHERE school_id = %s AND id = %s;",
            (school_id, subject_id),
        )
        return (r[0], r[1], r[2], r[3], bool(r[4])) if r else None

    # -----------------------------------------------------------------------
    # Teacher assignment authorization checks
    # -----------------------------------------------------------------------

    def is_teacher_assigned_for_schedule(
        self,
        cur,
        *,
        school_id: str,
        teacher_id: str,
        academic_year_id: str,
        class_id: str,
        subject_id: str,
    ) -> bool:
        r = self.fetch_one(
            cur,
            """
            SELECT (
                EXISTS (
                    SELECT 1 FROM class_subjects cs
                    WHERE cs.school_id = %s
                      AND cs.academic_year_id = %s
                      AND cs.class_id = %s
                      AND cs.subject_id = %s
                      AND cs.teacher_id = %s
                )
                OR EXISTS (
                    SELECT 1 FROM class_teacher_assignments cta
                    WHERE cta.school_id = %s
                      AND cta.academic_year_id = %s
                      AND cta.class_id = %s
                      AND cta.teacher_id = %s
                      AND cta.status = 'ACTIVE'
                )
            );
            """,
            (school_id, academic_year_id, class_id, subject_id, teacher_id, school_id, academic_year_id, class_id, teacher_id),
        )
        return bool(r[0]) if r else False

    def is_teacher_assigned_for_class_or_section(
        self,
        cur,
        *,
        school_id: str,
        teacher_id: str,
        academic_year_id: str,
        class_id: str,
        section_id: str | None = None,
    ) -> bool:
        r = self.fetch_one(
            cur,
            """
            SELECT (
                EXISTS (
                    SELECT 1 FROM class_teacher_assignments cta
                    WHERE cta.school_id = %s
                      AND cta.academic_year_id = %s
                      AND cta.class_id = %s
                      AND (%s::uuid IS NULL OR cta.section_id = %s)
                      AND cta.teacher_id = %s
                      AND cta.status = 'ACTIVE'
                )
                OR EXISTS (
                    SELECT 1 FROM class_subjects cs
                    WHERE cs.school_id = %s
                      AND cs.academic_year_id = %s
                      AND cs.class_id = %s
                      AND (%s::uuid IS NULL OR cs.section_id IS NULL OR cs.section_id = %s)
                      AND cs.teacher_id = %s
                )
            );
            """,
            (
                school_id,
                academic_year_id,
                class_id,
                section_id,
                section_id,
                teacher_id,
                school_id,
                academic_year_id,
                class_id,
                section_id,
                section_id,
                teacher_id,
            ),
        )
        return bool(r[0]) if r else False

    # -----------------------------------------------------------------------
    # Grading scales
    # -----------------------------------------------------------------------

    def list_grading_scales(self, cur, school_id: str, scale_name: str | None = None) -> list[GradingBandRow]:
        clauses = ["school_id = %s"]
        params: list[Any] = [school_id]
        if scale_name is not None:
            clauses.append("scale_name = %s")
            params.append(scale_name)
        rows = self.fetch_all(
            cur,
            f"""
            SELECT id::text, school_id::text, scale_name, min_percent, max_percent, grade, grade_point, remarks
            FROM grading_scales
            WHERE {' AND '.join(clauses)}
            ORDER BY scale_name ASC, min_percent DESC;
            """,
            tuple(params),
        )
        return [
            GradingBandRow(
                id=r[0],
                school_id=r[1],
                scale_name=r[2],
                min_percent=Decimal(str(r[3])),
                max_percent=Decimal(str(r[4])),
                grade=r[5],
                grade_point=Decimal(str(r[6])) if r[6] is not None else None,
                remarks=r[7],
            )
            for r in rows
        ]

    def replace_grading_scale(
        self,
        cur,
        *,
        school_id: str,
        scale_name: str,
        bands: list[dict[str, Any]],
    ) -> list[GradingBandRow]:
        cur.execute(
            "DELETE FROM grading_scales WHERE school_id = %s AND scale_name = %s;",
            (school_id, scale_name),
        )
        for b in bands:
            cur.execute(
                """
                INSERT INTO grading_scales (school_id, scale_name, min_percent, max_percent, grade, grade_point, remarks)
                VALUES (%s, %s, %s, %s, %s, %s, %s);
                """,
                (school_id, scale_name, b["min_percent"], b["max_percent"], b["grade"], b["grade_point"], b["remarks"]),
            )
        return self.list_grading_scales(cur, school_id, scale_name=scale_name)

    # -----------------------------------------------------------------------
    # Exams & Schedules
    # -----------------------------------------------------------------------

    _EXAM_SELECT = """
        SELECT e.id::text, e.school_id::text, e.exam_code,
               e.academic_year_id::text, ay.year_code, ay.name,
               e.name, e.exam_type, e.start_date, e.end_date, e.status,
               e.created_at, e.updated_at
        FROM exams e
        JOIN academic_years ay
          ON ay.school_id = e.school_id AND ay.id = e.academic_year_id
    """

    @staticmethod
    def _to_exam_row(r: tuple[Any, ...]) -> ExamRow:
        return ExamRow(
            id=r[0], school_id=r[1], exam_code=r[2],
            academic_year_id=r[3], academic_year_code=r[4], academic_year_name=r[5],
            name=r[6], exam_type=r[7], start_date=r[8], end_date=r[9], status=r[10],
            created_at=r[11], updated_at=r[12],
        )

    def create_exam(
        self,
        cur,
        *,
        school_id: str,
        exam_code: str,
        academic_year_id: str,
        name: str,
        exam_type: str,
        start_date: date,
        end_date: date,
        status: str = "DRAFT",
    ) -> str:
        r = self.fetch_one(
            cur,
            """
            INSERT INTO exams (school_id, exam_code, academic_year_id, name, exam_type, start_date, end_date, status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id::text;
            """,
            (school_id, exam_code, academic_year_id, name, exam_type, start_date, end_date, status),
        )
        return r[0]

    def get_exam(self, cur, school_id: str, exam_id: str, *, for_update: bool = False) -> ExamRow | None:
        lock = " FOR UPDATE OF e" if for_update else ""
        r = self.fetch_one(cur, f"{self._EXAM_SELECT} WHERE e.school_id = %s AND e.id = %s{lock};", (school_id, exam_id))
        return self._to_exam_row(r) if r else None

    def count_exams(self, cur, *, school_id: str, academic_year_id: str | None, status: str | None) -> int:
        clauses, params = ["e.school_id = %s"], [school_id]
        if academic_year_id:
            clauses.append("e.academic_year_id = %s")
            params.append(academic_year_id)
        if status:
            clauses.append("e.status = %s")
            params.append(status)
        r = self.fetch_one(cur, f"SELECT COUNT(*) FROM exams e WHERE {' AND '.join(clauses)};", tuple(params))
        return int(r[0]) if r else 0

    def list_exams(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str | None,
        status: str | None,
        limit: int,
        offset: int,
    ) -> list[ExamRow]:
        clauses, params = ["e.school_id = %s"], [school_id]
        if academic_year_id:
            clauses.append("e.academic_year_id = %s")
            params.append(academic_year_id)
        if status:
            clauses.append("e.status = %s")
            params.append(status)
        rows = self.fetch_all(
            cur,
            f"{self._EXAM_SELECT} WHERE {' AND '.join(clauses)} ORDER BY e.start_date DESC, e.created_at DESC LIMIT %s OFFSET %s;",
            tuple([*params, limit, offset]),
        )
        return [self._to_exam_row(r) for r in rows]

    def update_exam(
        self,
        cur,
        *,
        school_id: str,
        exam_id: str,
        name: str,
        exam_type: str,
        start_date: date,
        end_date: date,
        status: str,
    ) -> None:
        cur.execute(
            """
            UPDATE exams
            SET name = %s, exam_type = %s, start_date = %s, end_date = %s, status = %s
            WHERE school_id = %s AND id = %s;
            """,
            (name, exam_type, start_date, end_date, status, school_id, exam_id),
        )

    _SCHEDULE_SELECT = """
        SELECT es.id::text, es.school_id::text, es.exam_id::text,
               es.class_id::text, c.class_code, c.name,
               es.subject_id::text, sub.subject_code, sub.name, sub.subject_type,
               es.exam_date, es.start_time, es.end_time, es.room_no,
               es.max_marks, es.pass_marks, es.created_at
        FROM exam_schedules es
        JOIN classes c ON c.school_id = es.school_id AND c.id = es.class_id
        JOIN subjects sub ON sub.school_id = es.school_id AND sub.id = es.subject_id
    """

    @staticmethod
    def _to_schedule_row(r: tuple[Any, ...]) -> ExamScheduleRow:
        return ExamScheduleRow(
            id=r[0], school_id=r[1], exam_id=r[2],
            class_id=r[3], class_code=r[4], class_name=r[5],
            subject_id=r[6], subject_code=r[7], subject_name=r[8], subject_type=r[9],
            exam_date=r[10], start_time=r[11], end_time=r[12], room_no=r[13],
            max_marks=Decimal(str(r[14])), pass_marks=Decimal(str(r[15])), created_at=r[16],
        )

    def create_schedule(
        self,
        cur,
        *,
        school_id: str,
        exam_id: str,
        class_id: str,
        subject_id: str,
        exam_date: date,
        start_time: time | None,
        end_time: time | None,
        room_no: str | None,
        max_marks: Decimal,
        pass_marks: Decimal,
    ) -> str:
        r = self.fetch_one(
            cur,
            """
            INSERT INTO exam_schedules (
                school_id, exam_id, class_id, subject_id, exam_date,
                start_time, end_time, room_no, max_marks, pass_marks
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id::text;
            """,
            (school_id, exam_id, class_id, subject_id, exam_date, start_time, end_time, room_no, max_marks, pass_marks),
        )
        return r[0]

    def get_schedule(self, cur, school_id: str, schedule_id: str, *, exam_id: str | None = None, for_update: bool = False) -> ExamScheduleRow | None:
        clauses = ["es.school_id = %s", "es.id = %s"]
        params: list[Any] = [school_id, schedule_id]
        if exam_id:
            clauses.append("es.exam_id = %s")
            params.append(exam_id)
        lock = " FOR UPDATE OF es" if for_update else ""
        r = self.fetch_one(cur, f"{self._SCHEDULE_SELECT} WHERE {' AND '.join(clauses)}{lock};", tuple(params))
        return self._to_schedule_row(r) if r else None

    def get_schedule_by_exam_class_subject(
        self, cur, school_id: str, exam_id: str, class_id: str, subject_id: str
    ) -> ExamScheduleRow | None:
        r = self.fetch_one(
            cur,
            f"{self._SCHEDULE_SELECT} WHERE es.school_id = %s AND es.exam_id = %s AND es.class_id = %s AND es.subject_id = %s;",
            (school_id, exam_id, class_id, subject_id),
        )
        return self._to_schedule_row(r) if r else None

    def list_schedules(
        self,
        cur,
        *,
        school_id: str,
        exam_id: str,
        class_id: str | None = None,
        teacher_id: str | None = None,
        academic_year_id: str | None = None,
    ) -> list[ExamScheduleRow]:
        clauses = ["es.school_id = %s", "es.exam_id = %s"]
        params: list[Any] = [school_id, exam_id]
        if class_id:
            clauses.append("es.class_id = %s")
            params.append(class_id)
        if teacher_id and academic_year_id:
            clauses.append(
                """
                (
                    EXISTS (
                        SELECT 1 FROM class_subjects cs
                        WHERE cs.school_id = es.school_id
                          AND cs.academic_year_id = %s
                          AND cs.class_id = es.class_id
                          AND cs.subject_id = es.subject_id
                          AND cs.teacher_id = %s
                    )
                    OR EXISTS (
                        SELECT 1 FROM class_teacher_assignments cta
                        WHERE cta.school_id = es.school_id
                          AND cta.academic_year_id = %s
                          AND cta.class_id = es.class_id
                          AND cta.teacher_id = %s
                          AND cta.status = 'ACTIVE'
                    )
                )
                """
            )
            params.extend([academic_year_id, teacher_id, academic_year_id, teacher_id])
        rows = self.fetch_all(
            cur,
            f"{self._SCHEDULE_SELECT} WHERE {' AND '.join(clauses)} ORDER BY es.exam_date ASC, es.start_time ASC NULLS LAST, sub.name ASC;",
            tuple(params),
        )
        return [self._to_schedule_row(r) for r in rows]

    def update_schedule(
        self,
        cur,
        *,
        school_id: str,
        schedule_id: str,
        exam_date: date,
        start_time: time | None,
        end_time: time | None,
        room_no: str | None,
        max_marks: Decimal,
        pass_marks: Decimal,
    ) -> None:
        cur.execute(
            """
            UPDATE exam_schedules
            SET exam_date = %s, start_time = %s, end_time = %s, room_no = %s, max_marks = %s, pass_marks = %s
            WHERE school_id = %s AND id = %s;
            """,
            (exam_date, start_time, end_time, room_no, max_marks, pass_marks, school_id, schedule_id),
        )

    # -----------------------------------------------------------------------
    # Student enrollments, fee eligibility & admit cards
    # -----------------------------------------------------------------------

    _ENR_SELECT = """
        SELECT se.id::text, s.id::text, s.student_code, s.admission_no, s.full_name,
               s.status, s.photo_file_id::text,
               se.academic_year_id::text, ay.year_code, ay.name,
               se.class_id::text, c.class_code, c.name,
               se.section_id::text, sec.name, se.roll_no, se.enrollment_status
        FROM student_enrollments se
        JOIN students s ON s.school_id = se.school_id AND s.id = se.student_id
        JOIN academic_years ay ON ay.school_id = se.school_id AND ay.id = se.academic_year_id
        JOIN classes c ON c.school_id = se.school_id AND c.id = se.class_id
        LEFT JOIN sections sec ON sec.school_id = se.school_id AND sec.id = se.section_id
    """

    @staticmethod
    def _to_enr_row(r: tuple[Any, ...]) -> StudentExamEnrollmentRow:
        return StudentExamEnrollmentRow(
            enrollment_id=r[0], student_id=r[1], student_code=r[2], admission_no=r[3],
            student_name=r[4], student_status=r[5], photo_file_id=r[6],
            academic_year_id=r[7], academic_year_code=r[8], academic_year_name=r[9],
            class_id=r[10], class_code=r[11], class_name=r[12],
            section_id=r[13], section_name=r[14], roll_no=r[15], enrollment_status=r[16],
        )

    def get_student_enrollment_for_year(
        self, cur, school_id: str, student_id: str, academic_year_id: str
    ) -> StudentExamEnrollmentRow | None:
        r = self.fetch_one(
            cur,
            f"{self._ENR_SELECT} WHERE se.school_id = %s AND se.student_id = %s AND se.academic_year_id = %s;",
            (school_id, student_id, academic_year_id),
        )
        return self._to_enr_row(r) if r else None

    def list_enrollments_for_class_year(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str,
        class_id: str,
        section_id: str | None = None,
        active_students_only: bool = True,
    ) -> list[StudentExamEnrollmentRow]:
        clauses = ["se.school_id = %s", "se.academic_year_id = %s", "se.class_id = %s"]
        params: list[Any] = [school_id, academic_year_id, class_id]
        if section_id:
            clauses.append("se.section_id = %s")
            params.append(section_id)
        if active_students_only:
            clauses.append("s.status = 'ACTIVE'")
            clauses.append("se.enrollment_status IN ('ACTIVE', 'PROMOTED', 'COMPLETED')")
        rows = self.fetch_all(
            cur,
            f"{self._ENR_SELECT} WHERE {' AND '.join(clauses)} ORDER BY sec.name ASC NULLS LAST, se.roll_no ASC NULLS LAST, s.full_name ASC;",
            tuple(params),
        )
        return [self._to_enr_row(r) for r in rows]

    def list_eligibility_rules(self, cur, school_id: str, *, rule_type: str = "ADMIT_CARD") -> list[EligibilityRuleRow]:
        rows = self.fetch_all(
            cur,
            """
            SELECT id::text, school_id::text, rule_code, rule_type,
                   academic_year_id::text, exam_id::text, feature_key,
                   max_allowed_due_amount, max_allowed_overdue_months,
                   min_attendance_percent, block_on_overdue_invoice,
                   allow_manual_override, is_active
            FROM eligibility_rules
            WHERE school_id = %s AND rule_type = %s
            ORDER BY is_active DESC, created_at DESC;
            """,
            (school_id, rule_type),
        )
        return [
            EligibilityRuleRow(
                id=r[0], school_id=r[1], rule_code=r[2], rule_type=r[3],
                academic_year_id=r[4], exam_id=r[5], feature_key=r[6],
                max_allowed_due_amount=Decimal(str(r[7])),
                max_allowed_overdue_months=int(r[8]),
                min_attendance_percent=Decimal(str(r[9])),
                block_on_overdue_invoice=bool(r[10]),
                allow_manual_override=bool(r[11]),
                is_active=bool(r[12]),
            )
            for r in rows
        ]

    def get_active_admit_card_rule(
        self, cur, school_id: str, *, exam_id: str, academic_year_id: str
    ) -> EligibilityRuleRow | None:
        r = self.fetch_one(
            cur,
            """
            SELECT id::text, school_id::text, rule_code, rule_type,
                   academic_year_id::text, exam_id::text, feature_key,
                   max_allowed_due_amount, max_allowed_overdue_months,
                   min_attendance_percent, block_on_overdue_invoice,
                   allow_manual_override, is_active
            FROM eligibility_rules
            WHERE school_id = %s
              AND rule_type = 'ADMIT_CARD'
              AND is_active = TRUE
              AND (exam_id IS NULL OR exam_id = %s)
              AND (academic_year_id IS NULL OR academic_year_id = %s)
            ORDER BY (exam_id IS NOT NULL) DESC, (academic_year_id IS NOT NULL) DESC, created_at DESC
            LIMIT 1;
            """,
            (school_id, exam_id, academic_year_id),
        )
        if not r:
            return None
        return EligibilityRuleRow(
            id=r[0], school_id=r[1], rule_code=r[2], rule_type=r[3],
            academic_year_id=r[4], exam_id=r[5], feature_key=r[6],
            max_allowed_due_amount=Decimal(str(r[7])),
            max_allowed_overdue_months=int(r[8]),
            min_attendance_percent=Decimal(str(r[9])),
            block_on_overdue_invoice=bool(r[10]),
            allow_manual_override=bool(r[11]),
            is_active=bool(r[12]),
        )

    def create_eligibility_rule(
        self,
        cur,
        *,
        school_id: str,
        rule_code: str,
        academic_year_id: str | None,
        exam_id: str | None,
        max_allowed_due_amount: Decimal,
        block_on_overdue_invoice: bool,
        allow_manual_override: bool,
        created_by: str,
    ) -> EligibilityRuleRow:
        r = self.fetch_one(
            cur,
            """
            INSERT INTO eligibility_rules (
                school_id, rule_code, rule_type, academic_year_id, exam_id,
                feature_key, max_allowed_due_amount, max_allowed_overdue_months,
                min_attendance_percent, block_on_overdue_invoice, allow_manual_override,
                is_active, created_by
            )
            VALUES (%s, %s, 'ADMIT_CARD', %s, %s, 'ADMIT_CARD_FEE_GATE', %s, 0, 0.00, %s, %s, TRUE, %s)
            RETURNING id::text, school_id::text, rule_code, rule_type,
                      academic_year_id::text, exam_id::text, feature_key,
                      max_allowed_due_amount, max_allowed_overdue_months,
                      min_attendance_percent, block_on_overdue_invoice,
                      allow_manual_override, is_active;
            """,
            (school_id, rule_code, academic_year_id, exam_id, max_allowed_due_amount, block_on_overdue_invoice, allow_manual_override, created_by),
        )
        return EligibilityRuleRow(
            id=r[0], school_id=r[1], rule_code=r[2], rule_type=r[3],
            academic_year_id=r[4], exam_id=r[5], feature_key=r[6],
            max_allowed_due_amount=Decimal(str(r[7])),
            max_allowed_overdue_months=int(r[8]),
            min_attendance_percent=Decimal(str(r[9])),
            block_on_overdue_invoice=bool(r[10]),
            allow_manual_override=bool(r[11]),
            is_active=bool(r[12]),
        )

    def get_students_fee_standing(
        self, cur, school_id: str, student_ids: list[str]
    ) -> dict[str, tuple[Decimal, int]]:
        """Batch fetch (outstanding_due_amount, overdue_invoice_count) per student."""
        if not student_ids:
            return {}
        rows = self.fetch_all(
            cur,
            """
            SELECT fi.student_id::text,
                   COALESCE(SUM(GREATEST(fi.total_amount - fi.paid_amount - fi.adjusted_amount, 0.00)), 0.00),
                   COUNT(*) FILTER (WHERE fi.status = 'OVERDUE' AND (fi.total_amount - fi.paid_amount - fi.adjusted_amount) > 0)
            FROM fee_invoices fi
            WHERE fi.school_id = %s
              AND fi.student_id = ANY(%s::uuid[])
              AND fi.status IN ('ISSUED', 'PARTIAL', 'OVERDUE')
            GROUP BY fi.student_id;
            """,
            (school_id, student_ids),
        )
        return {r[0]: (to_money(r[1]), int(r[2])) for r in rows}

    _ADMIT_SELECT = """
        SELECT ac.id::text, ac.school_id::text, ac.admit_card_no, ac.exam_id::text,
               ac.student_id::text, ac.enrollment_id::text, ac.roll_no, ac.seat_no,
               ac.exam_center, ac.status, ac.eligibility_rule_id::text,
               ac.eligibility_overridden, ac.override_reason, ac.pdf_file_id::text,
               ac.generated_by::text, ac.generated_at
        FROM admit_cards ac
    """

    @staticmethod
    def _to_admit_row(r: tuple[Any, ...]) -> AdmitCardRow:
        return AdmitCardRow(
            id=r[0], school_id=r[1], admit_card_no=r[2], exam_id=r[3],
            student_id=r[4], enrollment_id=r[5], roll_no=r[6], seat_no=r[7],
            exam_center=r[8], status=r[9], eligibility_rule_id=r[10],
            eligibility_overridden=bool(r[11]), override_reason=r[12], pdf_file_id=r[13],
            generated_by=r[14], generated_at=r[15],
        )

    def get_admit_card_by_exam_student(
        self, cur, school_id: str, exam_id: str, student_id: str, *, for_update: bool = False
    ) -> AdmitCardRow | None:
        lock = " FOR UPDATE OF ac" if for_update else ""
        r = self.fetch_one(
            cur,
            f"{self._ADMIT_SELECT} WHERE ac.school_id = %s AND ac.exam_id = %s AND ac.student_id = %s{lock};",
            (school_id, exam_id, student_id),
        )
        return self._to_admit_row(r) if r else None

    def get_admit_card_by_id(
        self, cur, school_id: str, exam_id: str, admit_card_id: str, *, for_update: bool = False
    ) -> AdmitCardRow | None:
        lock = " FOR UPDATE OF ac" if for_update else ""
        r = self.fetch_one(
            cur,
            f"{self._ADMIT_SELECT} WHERE ac.school_id = %s AND ac.exam_id = %s AND ac.id = %s{lock};",
            (school_id, exam_id, admit_card_id),
        )
        return self._to_admit_row(r) if r else None

    def insert_admit_card(
        self,
        cur,
        *,
        school_id: str,
        admit_card_no: str,
        exam_id: str,
        student_id: str,
        enrollment_id: str,
        roll_no: str | None,
        seat_no: str | None,
        exam_center: str | None,
        eligibility_rule_id: str | None,
        eligibility_overridden: bool,
        override_reason: str | None,
        generated_by: str,
        generated_at: datetime,
    ) -> str:
        r = self.fetch_one(
            cur,
            """
            INSERT INTO admit_cards (
                school_id, admit_card_no, exam_id, student_id, enrollment_id,
                roll_no, seat_no, exam_center, status, eligibility_rule_id,
                eligibility_overridden, override_reason, generated_by, generated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'ISSUED', %s, %s, %s, %s, %s)
            RETURNING id::text;
            """,
            (
                school_id, admit_card_no, exam_id, student_id, enrollment_id,
                roll_no, seat_no, exam_center, eligibility_rule_id,
                eligibility_overridden, override_reason, generated_by, generated_at,
            ),
        )
        return r[0]

    def update_admit_card_status(self, cur, *, school_id: str, admit_card_id: str, status: str) -> None:
        cur.execute(
            "UPDATE admit_cards SET status = %s WHERE school_id = %s AND id = %s;",
            (status, school_id, admit_card_id),
        )

    def list_admit_cards(
        self,
        cur,
        *,
        school_id: str,
        exam_id: str,
        class_id: str | None,
        section_id: str | None,
        status: str | None,
        limit: int,
        offset: int,
    ) -> tuple[int, list[tuple[AdmitCardRow, StudentExamEnrollmentRow]]]:
        clauses = ["ac.school_id = %s", "ac.exam_id = %s"]
        params: list[Any] = [school_id, exam_id]
        if class_id:
            clauses.append("se.class_id = %s")
            params.append(class_id)
        if section_id:
            clauses.append("se.section_id = %s")
            params.append(section_id)
        if status:
            clauses.append("ac.status = %s")
            params.append(status)
        where_sql = " AND ".join(clauses)
        cnt_row = self.fetch_one(
            cur,
            f"""
            SELECT COUNT(*)
            FROM admit_cards ac
            JOIN student_enrollments se ON se.school_id = ac.school_id AND se.id = ac.enrollment_id
            WHERE {where_sql};
            """,
            tuple(params),
        )
        rows = self.fetch_all(
            cur,
            f"""
            SELECT ac.id::text, ac.school_id::text, ac.admit_card_no, ac.exam_id::text,
                   ac.student_id::text, ac.enrollment_id::text, ac.roll_no, ac.seat_no,
                   ac.exam_center, ac.status, ac.eligibility_rule_id::text,
                   ac.eligibility_overridden, ac.override_reason, ac.pdf_file_id::text,
                   ac.generated_by::text, ac.generated_at,
                   se.id::text, s.id::text, s.student_code, s.admission_no, s.full_name,
                   s.status, s.photo_file_id::text,
                   se.academic_year_id::text, ay.year_code, ay.name,
                   se.class_id::text, c.class_code, c.name,
                   se.section_id::text, sec.name, se.roll_no, se.enrollment_status
            FROM admit_cards ac
            JOIN student_enrollments se ON se.school_id = ac.school_id AND se.id = ac.enrollment_id
            JOIN students s ON s.school_id = se.school_id AND s.id = se.student_id
            JOIN academic_years ay ON ay.school_id = se.school_id AND ay.id = se.academic_year_id
            JOIN classes c ON c.school_id = se.school_id AND c.id = se.class_id
            LEFT JOIN sections sec ON sec.school_id = se.school_id AND sec.id = se.section_id
            WHERE {where_sql}
            ORDER BY c.display_order ASC, sec.name ASC NULLS LAST, ac.roll_no ASC NULLS LAST, ac.admit_card_no ASC
            LIMIT %s OFFSET %s;
            """,
            tuple([*params, limit, offset]),
        )
        return int(cnt_row[0]) if cnt_row else 0, [
            (self._to_admit_row(r[:16]), self._to_enr_row(r[16:])) for r in rows
        ]

    # -----------------------------------------------------------------------
    # Marks & Results
    # -----------------------------------------------------------------------

    _MARK_SELECT = """
        SELECT em.id::text, em.school_id::text, em.exam_schedule_id::text,
               em.student_id::text, em.marks_obtained, em.is_absent, em.grade,
               em.remarks, em.entered_by::text, sr.full_name, em.verified_by::text,
               em.is_locked, em.updated_at
        FROM exam_marks em
        LEFT JOIN staff_registry sr ON sr.school_id = em.school_id AND sr.id = em.entered_by
    """

    @staticmethod
    def _to_mark_row(r: tuple[Any, ...]) -> ExamMarkRow:
        return ExamMarkRow(
            id=r[0], school_id=r[1], exam_schedule_id=r[2],
            student_id=r[3],
            marks_obtained=Decimal(str(r[4])) if r[4] is not None else None,
            is_absent=bool(r[5]), grade=r[6], remarks=r[7],
            entered_by=r[8], entered_by_name=r[9], verified_by=r[10],
            is_locked=bool(r[11]), updated_at=r[12],
        )

    def get_mark(
        self, cur, school_id: str, exam_schedule_id: str, student_id: str, *, for_update: bool = False
    ) -> ExamMarkRow | None:
        lock = " FOR UPDATE OF em" if for_update else ""
        r = self.fetch_one(
            cur,
            f"{self._MARK_SELECT} WHERE em.school_id = %s AND em.exam_schedule_id = %s AND em.student_id = %s{lock};",
            (school_id, exam_schedule_id, student_id),
        )
        return self._to_mark_row(r) if r else None

    def upsert_mark(
        self,
        cur,
        *,
        school_id: str,
        exam_schedule_id: str,
        student_id: str,
        marks_obtained: Decimal | None,
        is_absent: bool,
        grade: str | None,
        remarks: str | None,
        entered_by: str,
        verified_by: str | None,
    ) -> ExamMarkRow:
        r = self.fetch_one(
            cur,
            """
            INSERT INTO exam_marks (
                school_id, exam_schedule_id, student_id, marks_obtained,
                is_absent, grade, remarks, entered_by, verified_by, is_locked
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, FALSE)
            ON CONFLICT (school_id, exam_schedule_id, student_id)
            DO UPDATE SET
                marks_obtained = EXCLUDED.marks_obtained,
                is_absent = EXCLUDED.is_absent,
                grade = EXCLUDED.grade,
                remarks = EXCLUDED.remarks,
                entered_by = EXCLUDED.entered_by,
                verified_by = COALESCE(EXCLUDED.verified_by, exam_marks.verified_by)
            RETURNING id::text;
            """,
            (school_id, exam_schedule_id, student_id, marks_obtained, is_absent, grade, remarks, entered_by, verified_by),
        )
        return self.get_mark(cur, school_id, exam_schedule_id, student_id)

    def lock_marks_for_exam(self, cur, school_id: str, exam_id: str) -> None:
        cur.execute(
            """
            UPDATE exam_marks em
            SET is_locked = TRUE
            FROM exam_schedules es
            WHERE em.school_id = %s
              AND es.school_id = em.school_id
              AND es.id = em.exam_schedule_id
              AND es.exam_id = %s;
            """,
            (school_id, exam_id),
        )

    def list_marks_for_schedule(self, cur, school_id: str, exam_schedule_id: str) -> list[ExamMarkRow]:
        rows = self.fetch_all(
            cur,
            f"{self._MARK_SELECT} WHERE em.school_id = %s AND em.exam_schedule_id = %s ORDER BY em.student_id ASC;",
            (school_id, exam_schedule_id),
        )
        return [self._to_mark_row(r) for r in rows]

    def list_marks_for_exam_students(
        self, cur, school_id: str, schedule_ids: list[str], student_ids: list[str]
    ) -> dict[tuple[str, str], ExamMarkRow]:
        if not schedule_ids or not student_ids:
            return {}
        rows = self.fetch_all(
            cur,
            f"{self._MARK_SELECT} WHERE em.school_id = %s AND em.exam_schedule_id = ANY(%s::uuid[]) AND em.student_id = ANY(%s::uuid[]);",
            (school_id, schedule_ids, student_ids),
        )
        return {(r[2], r[3]): self._to_mark_row(r) for r in rows}
