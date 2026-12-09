"""Repository for Step 11 Mobile-First Student Attendance & Read-Only Reports (Migration 005 & 014)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class AuthorizedAttendanceClassRow:
    academic_year_id: str
    academic_year_code: str
    class_id: str
    class_code: str
    class_name: str
    section_id: str | None
    section_name: str | None
    assignment_id: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "academic_year_id": self.academic_year_id,
            "academic_year_code": self.academic_year_code,
            "class_id": self.class_id,
            "class_code": self.class_code,
            "class_name": self.class_name,
            "section_id": self.section_id,
            "section_name": self.section_name,
            "assignment_id": self.assignment_id,
        }


@dataclass(frozen=True)
class AttendanceRosterStudentRow:
    enrollment_id: str
    student_id: str
    student_code: str
    full_name: str
    roll_no: str | None
    photo_file_id: str | None
    attendance_id: str | None
    attendance_status: str | None
    remarks: str | None
    marked_by: str | None
    marked_at: datetime | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "enrollment_id": self.enrollment_id,
            "student_id": self.student_id,
            "student_code": self.student_code,
            "full_name": self.full_name,
            "roll_no": self.roll_no,
            "photo_file_id": self.photo_file_id,
            "attendance_id": self.attendance_id,
            "attendance_status": self.attendance_status,
            "remarks": self.remarks,
            "marked_by": self.marked_by,
            "marked_at": self.marked_at.isoformat() if self.marked_at else None,
        }


@dataclass(frozen=True)
class StudentAttendanceRecordRow:
    id: str
    school_id: str
    student_id: str
    student_code: str
    student_name: str
    roll_no: str | None
    academic_year_id: str
    academic_year_code: str | None
    class_id: str
    class_code: str | None
    class_name: str | None
    section_id: str | None
    section_name: str | None
    attendance_date: date
    status: str
    marked_by: str | None
    marked_by_code: str | None
    marked_by_name: str | None
    remarks: str | None
    created_at: datetime | None
    updated_at: datetime | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "school_id": self.school_id,
            "student_id": self.student_id,
            "student_code": self.student_code,
            "student_name": self.student_name,
            "roll_no": self.roll_no,
            "academic_year_id": self.academic_year_id,
            "academic_year_code": self.academic_year_code,
            "class_id": self.class_id,
            "class_code": self.class_code,
            "class_name": self.class_name,
            "section_id": self.section_id,
            "section_name": self.section_name,
            "attendance_date": self.attendance_date.isoformat(),
            "status": self.status,
            "marked_by": self.marked_by,
            "marked_by_code": self.marked_by_code,
            "marked_by_name": self.marked_by_name,
            "remarks": self.remarks,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class StudentAttendanceRepository(BaseRepository):
    """Tenant-scoped SQL repository over `student_attendance`, `student_enrollments` & `class_teacher_assignments`."""

    _RECORD_SELECT = """
        SELECT sa.id::text, sa.school_id::text, sa.student_id::text,
               st.student_code, st.full_name, se.roll_no,
               sa.academic_year_id::text, ay.year_code,
               sa.class_id::text, c.class_code, c.name,
               sa.section_id::text, sec.name,
               sa.attendance_date, sa.status,
               sa.marked_by::text, sf.staff_code, sf.full_name,
               sa.remarks, sa.created_at, sa.updated_at
        FROM student_attendance sa
        JOIN students st
          ON st.school_id = sa.school_id AND st.id = sa.student_id
        JOIN academic_years ay
          ON ay.school_id = sa.school_id AND ay.id = sa.academic_year_id
        JOIN classes c
          ON c.school_id = sa.school_id AND c.id = sa.class_id
        LEFT JOIN sections sec
          ON sec.school_id = sa.school_id AND sec.id = sa.section_id
        LEFT JOIN staff_registry sf
          ON sf.school_id = sa.school_id AND sf.id = sa.marked_by
        LEFT JOIN student_enrollments se
          ON se.school_id = sa.school_id
         AND se.student_id = sa.student_id
         AND se.academic_year_id = sa.academic_year_id
    """

    @staticmethod
    def _to_record(r: tuple[Any, ...]) -> StudentAttendanceRecordRow:
        return StudentAttendanceRecordRow(
            id=r[0],
            school_id=r[1],
            student_id=r[2],
            student_code=r[3],
            student_name=r[4],
            roll_no=r[5],
            academic_year_id=r[6],
            academic_year_code=r[7],
            class_id=r[8],
            class_code=r[9],
            class_name=r[10],
            section_id=r[11],
            section_name=r[12],
            attendance_date=r[13],
            status=r[14],
            marked_by=r[15],
            marked_by_code=r[16],
            marked_by_name=r[17],
            remarks=r[18],
            created_at=r[19],
            updated_at=r[20],
        )

    def resolve_academic_year(
        self,
        cur,
        school_id: str,
        academic_year_id: str | None = None,
    ) -> tuple[str, str, str] | None:
        if academic_year_id:
            row = self.fetch_one(
                cur,
                "SELECT id::text, year_code, status FROM academic_years WHERE school_id = %s AND id = %s;",
                (school_id, academic_year_id),
            )
        else:
            row = self.fetch_one(
                cur,
                """
                SELECT id::text, year_code, status
                FROM academic_years
                WHERE school_id = %s AND status = 'ACTIVE'
                ORDER BY is_current DESC, start_date DESC
                LIMIT 1;
                """,
                (school_id,),
            )
        if row is None:
            return None
        return row[0], row[1], row[2]

    def verify_class_section_in_school(
        self,
        cur,
        school_id: str,
        class_id: str,
        section_id: str | None,
    ) -> bool:
        if section_id:
            row = self.fetch_one(
                cur,
                """
                SELECT 1
                FROM classes c
                JOIN sections s ON s.school_id = c.school_id AND s.class_id = c.id
                WHERE c.school_id = %s AND c.id = %s AND s.id = %s;
                """,
                (school_id, class_id, section_id),
            )
        else:
            row = self.fetch_one(
                cur,
                "SELECT 1 FROM classes WHERE school_id = %s AND id = %s;",
                (school_id, class_id),
            )
        return row is not None

    def is_teacher_class_teacher(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str,
        class_id: str,
        section_id: str | None,
        teacher_id: str,
    ) -> bool:
        """Strictly checks `class_teacher_assignments` ONLY (subject assignments excluded)."""
        if not section_id:
            return False
        row = self.fetch_one(
            cur,
            """
            SELECT 1
            FROM class_teacher_assignments
            WHERE school_id = %s
              AND academic_year_id = %s
              AND class_id = %s
              AND section_id = %s
              AND teacher_id = %s
              AND status = 'ACTIVE'
            LIMIT 1;
            """,
            (school_id, academic_year_id, class_id, section_id, teacher_id),
        )
        return row is not None

    def list_authorized_classes_for_teacher(
        self,
        cur,
        *,
        school_id: str,
        teacher_id: str,
        academic_year_id: str | None = None,
    ) -> list[AuthorizedAttendanceClassRow]:
        clauses = ["cta.school_id = %s", "cta.teacher_id = %s", "cta.status = 'ACTIVE'"]
        params: list[Any] = [school_id, teacher_id]
        if academic_year_id:
            clauses.append("cta.academic_year_id = %s")
            params.append(academic_year_id)
        else:
            clauses.append("ay.is_current = TRUE")

        rows = self.fetch_all(
            cur,
            f"""
            SELECT cta.academic_year_id::text, ay.year_code,
                   cta.class_id::text, c.class_code, c.name,
                   cta.section_id::text, s.name, cta.id::text
            FROM class_teacher_assignments cta
            JOIN academic_years ay ON ay.school_id = cta.school_id AND ay.id = cta.academic_year_id
            JOIN classes c ON c.school_id = cta.school_id AND c.id = cta.class_id
            JOIN sections s ON s.school_id = cta.school_id AND s.id = cta.section_id
            WHERE {' AND '.join(clauses)}
            ORDER BY c.display_order ASC, c.class_code ASC, s.name ASC;
            """,
            tuple(params),
        )
        return [
            AuthorizedAttendanceClassRow(
                academic_year_id=r[0],
                academic_year_code=r[1],
                class_id=r[2],
                class_code=r[3],
                class_name=r[4],
                section_id=r[5],
                section_name=r[6],
                assignment_id=r[7],
            )
            for r in rows
        ]

    def list_all_school_classes(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str,
        academic_year_code: str,
    ) -> list[AuthorizedAttendanceClassRow]:
        rows = self.fetch_all(
            cur,
            """
            SELECT c.id::text, c.class_code, c.name,
                   s.id::text, s.name
            FROM classes c
            LEFT JOIN sections s
              ON s.school_id = c.school_id AND s.class_id = c.id AND s.is_active = TRUE
            WHERE c.school_id = %s AND c.is_active = TRUE
            ORDER BY c.display_order ASC, c.class_code ASC, s.name ASC NULLS LAST;
            """,
            (school_id,),
        )
        return [
            AuthorizedAttendanceClassRow(
                academic_year_id=academic_year_id,
                academic_year_code=academic_year_code,
                class_id=r[0],
                class_code=r[1],
                class_name=r[2],
                section_id=r[3],
                section_name=r[4],
                assignment_id=None,
            )
            for r in rows
        ]

    def get_class_roster(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str,
        class_id: str,
        section_id: str | None,
        attendance_date: date,
    ) -> list[AttendanceRosterStudentRow]:
        rows = self.fetch_all(
            cur,
            """
            SELECT se.id::text, se.student_id::text, st.student_code, st.full_name,
                   se.roll_no, st.photo_file_id::text,
                   sa.id::text, sa.status, sa.remarks, sa.marked_by::text, sa.updated_at
            FROM student_enrollments se
            JOIN students st
              ON st.school_id = se.school_id AND st.id = se.student_id
            LEFT JOIN student_attendance sa
              ON sa.school_id = se.school_id
             AND sa.student_id = se.student_id
             AND sa.attendance_date = %s
            WHERE se.school_id = %s
              AND se.academic_year_id = %s
              AND se.class_id = %s
              AND se.section_id IS NOT DISTINCT FROM %s
              AND se.enrollment_status = 'ACTIVE'
            ORDER BY NULLIF(regexp_replace(COALESCE(se.roll_no, ''), '[^0-9]', '', 'g'), '')::int NULLS LAST,
                     se.roll_no ASC NULLS LAST,
                     st.full_name ASC;
            """,
            (attendance_date, school_id, academic_year_id, class_id, section_id),
        )
        return [
            AttendanceRosterStudentRow(
                enrollment_id=r[0],
                student_id=r[1],
                student_code=r[2],
                full_name=r[3],
                roll_no=r[4],
                photo_file_id=r[5],
                attendance_id=r[6],
                attendance_status=r[7],
                remarks=r[8],
                marked_by=r[9],
                marked_at=r[10],
            )
            for r in rows
        ]

    def get_active_enrolled_student_ids(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str,
        class_id: str,
        section_id: str | None,
    ) -> set[str]:
        rows = self.fetch_all(
            cur,
            """
            SELECT student_id::text
            FROM student_enrollments
            WHERE school_id = %s
              AND academic_year_id = %s
              AND class_id = %s
              AND section_id IS NOT DISTINCT FROM %s
              AND enrollment_status = 'ACTIVE';
            """,
            (school_id, academic_year_id, class_id, section_id),
        )
        return {r[0] for r in rows}

    def lock_class_date(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str,
        class_id: str,
        section_id: str | None,
        attendance_date: date,
    ) -> None:
        cur.execute(
            "SELECT pg_advisory_xact_lock(hashtext(%s));",
            (f"erp_stu_att:{school_id}:{academic_year_id}:{class_id}:{section_id or 'NONE'}:{attendance_date.isoformat()}",),
        )

    def get_existing_marks_for_students_on_date(
        self,
        cur,
        *,
        school_id: str,
        student_ids: list[str],
        attendance_date: date,
    ) -> dict[str, tuple[str, str, str | None]]:
        if not student_ids:
            return {}
        rows = self.fetch_all(
            cur,
            """
            SELECT student_id::text, id::text, status, remarks
            FROM student_attendance
            WHERE school_id = %s
              AND attendance_date = %s
              AND student_id = ANY(%s::uuid[]);
            """,
            (school_id, attendance_date, student_ids),
        )
        return {r[0]: (r[1], r[2], r[3]) for r in rows}

    def insert_attendance(
        self,
        cur,
        *,
        school_id: str,
        student_id: str,
        academic_year_id: str,
        class_id: str,
        section_id: str | None,
        attendance_date: date,
        status: str,
        marked_by: str,
        remarks: str | None,
    ) -> str:
        row = self.fetch_one(
            cur,
            """
            INSERT INTO student_attendance (
                school_id, student_id, academic_year_id, class_id, section_id,
                attendance_date, status, marked_by, remarks
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id::text;
            """,
            (school_id, student_id, academic_year_id, class_id, section_id, attendance_date, status, marked_by, remarks),
        )
        assert row is not None
        return row[0]

    def update_attendance(
        self,
        cur,
        *,
        school_id: str,
        attendance_id: str,
        status: str,
        marked_by: str,
        remarks: str | None,
    ) -> str:
        row = self.fetch_one(
            cur,
            """
            UPDATE student_attendance
            SET status = %s,
                marked_by = %s,
                remarks = %s
            WHERE school_id = %s AND id = %s
            RETURNING id::text;
            """,
            (status, marked_by, remarks, school_id, attendance_id),
        )
        assert row is not None
        return row[0]

    def get_record_by_id(self, cur, school_id: str, attendance_id: str) -> StudentAttendanceRecordRow | None:
        row = self.fetch_one(
            cur,
            f"{self._RECORD_SELECT} WHERE sa.school_id = %s AND sa.id = %s;",
            (school_id, attendance_id),
        )
        return self._to_record(row) if row else None

    def get_record_by_student_date(
        self,
        cur,
        school_id: str,
        student_id: str,
        attendance_date: date,
    ) -> StudentAttendanceRecordRow | None:
        row = self.fetch_one(
            cur,
            f"{self._RECORD_SELECT} WHERE sa.school_id = %s AND sa.student_id = %s AND sa.attendance_date = %s;",
            (school_id, student_id, attendance_date),
        )
        return self._to_record(row) if row else None

    @staticmethod
    def _teacher_scope_clause(teacher_id: str | None) -> tuple[str | None, tuple[Any, ...]]:
        if not teacher_id:
            return None, ()
        clause = """
            EXISTS (
                SELECT 1
                FROM class_teacher_assignments cta_scope
                WHERE cta_scope.school_id = sa.school_id
                  AND cta_scope.academic_year_id = sa.academic_year_id
                  AND cta_scope.class_id = sa.class_id
                  AND cta_scope.section_id = sa.section_id
                  AND cta_scope.teacher_id = %s
                  AND cta_scope.status = 'ACTIVE'
            )
        """
        return clause, (teacher_id,)

    def _build_filter_clauses(
        self,
        *,
        school_id: str,
        academic_year_id: str | None = None,
        class_id: str | None = None,
        section_id: str | None = None,
        student_id: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        status: str | None = None,
        teacher_scope_id: str | None = None,
    ) -> tuple[str, list[Any]]:
        clauses = ["sa.school_id = %s"]
        params: list[Any] = [school_id]
        if academic_year_id:
            clauses.append("sa.academic_year_id = %s")
            params.append(academic_year_id)
        if class_id:
            clauses.append("sa.class_id = %s")
            params.append(class_id)
        if section_id:
            clauses.append("sa.section_id = %s")
            params.append(section_id)
        if student_id:
            clauses.append("sa.student_id = %s")
            params.append(student_id)
        if start_date:
            clauses.append("sa.attendance_date >= %s")
            params.append(start_date)
        if end_date:
            clauses.append("sa.attendance_date <= %s")
            params.append(end_date)
        if status:
            clauses.append("sa.status = %s")
            params.append(status)
        t_clause, t_params = self._teacher_scope_clause(teacher_scope_id)
        if t_clause:
            clauses.append(t_clause)
            params.extend(t_params)
        return " AND ".join(clauses), params

    def list_history(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str | None = None,
        class_id: str | None = None,
        section_id: str | None = None,
        student_id: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        status: str | None = None,
        teacher_scope_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[StudentAttendanceRecordRow]:
        where_sql, params = self._build_filter_clauses(
            school_id=school_id,
            academic_year_id=academic_year_id,
            class_id=class_id,
            section_id=section_id,
            student_id=student_id,
            start_date=start_date,
            end_date=end_date,
            status=status,
            teacher_scope_id=teacher_scope_id,
        )
        params.extend([limit, offset])
        rows = self.fetch_all(
            cur,
            f"""
            {self._RECORD_SELECT}
            WHERE {where_sql}
            ORDER BY sa.attendance_date DESC, c.display_order ASC, st.full_name ASC
            LIMIT %s OFFSET %s;
            """,
            tuple(params),
        )
        return [self._to_record(r) for r in rows]

    @staticmethod
    def _pct(present_count: int, marked_count: int) -> str:
        if marked_count <= 0:
            return "0.00"
        pct = (Decimal(present_count) * Decimal("100")) / Decimal(marked_count)
        return f"{pct.quantize(Decimal('0.01'))}"

    def report_daily(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str | None = None,
        class_id: str | None = None,
        section_id: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        teacher_scope_id: str | None = None,
    ) -> list[dict[str, Any]]:
        where_sql, params = self._build_filter_clauses(
            school_id=school_id,
            academic_year_id=academic_year_id,
            class_id=class_id,
            section_id=section_id,
            start_date=start_date,
            end_date=end_date,
            teacher_scope_id=teacher_scope_id,
        )
        rows = self.fetch_all(
            cur,
            f"""
            SELECT sa.attendance_date,
                   sa.class_id::text, c.class_code, c.name,
                   sa.section_id::text, sec.name,
                   COUNT(*)::int AS total_marked,
                   COUNT(*) FILTER (WHERE sa.status = 'PRESENT')::int AS present_count,
                   COUNT(*) FILTER (WHERE sa.status = 'ABSENT')::int AS absent_count,
                   COUNT(*) FILTER (WHERE sa.status = 'LEAVE')::int AS leave_count
            FROM student_attendance sa
            JOIN classes c ON c.school_id = sa.school_id AND c.id = sa.class_id
            LEFT JOIN sections sec ON sec.school_id = sa.school_id AND sec.id = sa.section_id
            WHERE {where_sql}
            GROUP BY sa.attendance_date, sa.class_id, c.class_code, c.name, c.display_order, sa.section_id, sec.name
            ORDER BY sa.attendance_date DESC, c.display_order ASC, sec.name ASC NULLS LAST;
            """,
            tuple(params),
        )
        return [
            {
                "attendance_date": r[0].isoformat(),
                "class_id": r[1],
                "class_code": r[2],
                "class_name": r[3],
                "section_id": r[4],
                "section_name": r[5],
                "total_marked": int(r[6]),
                "present_count": int(r[7]),
                "absent_count": int(r[8]),
                "leave_count": int(r[9]),
                "attendance_percentage": self._pct(int(r[7]), int(r[6])),
            }
            for r in rows
        ]

    def report_monthly(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str | None = None,
        class_id: str | None = None,
        section_id: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        teacher_scope_id: str | None = None,
    ) -> list[dict[str, Any]]:
        where_sql, params = self._build_filter_clauses(
            school_id=school_id,
            academic_year_id=academic_year_id,
            class_id=class_id,
            section_id=section_id,
            start_date=start_date,
            end_date=end_date,
            teacher_scope_id=teacher_scope_id,
        )
        rows = self.fetch_all(
            cur,
            f"""
            SELECT to_char(date_trunc('month', sa.attendance_date), 'YYYY-MM') AS month_key,
                   COUNT(DISTINCT sa.attendance_date)::int AS marked_days,
                   COUNT(*)::int AS total_marked,
                   COUNT(*) FILTER (WHERE sa.status = 'PRESENT')::int AS present_count,
                   COUNT(*) FILTER (WHERE sa.status = 'ABSENT')::int AS absent_count,
                   COUNT(*) FILTER (WHERE sa.status = 'LEAVE')::int AS leave_count
            FROM student_attendance sa
            WHERE {where_sql}
            GROUP BY date_trunc('month', sa.attendance_date)
            ORDER BY month_key DESC;
            """,
            tuple(params),
        )
        return [
            {
                "month": r[0],
                "marked_days": int(r[1]),
                "total_marked": int(r[2]),
                "present_count": int(r[3]),
                "absent_count": int(r[4]),
                "leave_count": int(r[5]),
                "attendance_percentage": self._pct(int(r[3]), int(r[2])),
            }
            for r in rows
        ]

    def report_class_summary(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str | None = None,
        class_id: str | None = None,
        section_id: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        teacher_scope_id: str | None = None,
    ) -> list[dict[str, Any]]:
        where_sql, params = self._build_filter_clauses(
            school_id=school_id,
            academic_year_id=academic_year_id,
            class_id=class_id,
            section_id=section_id,
            start_date=start_date,
            end_date=end_date,
            teacher_scope_id=teacher_scope_id,
        )
        rows = self.fetch_all(
            cur,
            f"""
            SELECT sa.academic_year_id::text, ay.year_code,
                   sa.class_id::text, c.class_code, c.name,
                   sa.section_id::text, sec.name,
                   COUNT(DISTINCT sa.student_id)::int AS marked_students,
                   COUNT(DISTINCT sa.attendance_date)::int AS marked_days,
                   COUNT(*)::int AS total_marked,
                   COUNT(*) FILTER (WHERE sa.status = 'PRESENT')::int AS present_count,
                   COUNT(*) FILTER (WHERE sa.status = 'ABSENT')::int AS absent_count,
                   COUNT(*) FILTER (WHERE sa.status = 'LEAVE')::int AS leave_count
            FROM student_attendance sa
            JOIN academic_years ay ON ay.school_id = sa.school_id AND ay.id = sa.academic_year_id
            JOIN classes c ON c.school_id = sa.school_id AND c.id = sa.class_id
            LEFT JOIN sections sec ON sec.school_id = sa.school_id AND sec.id = sa.section_id
            WHERE {where_sql}
            GROUP BY sa.academic_year_id, ay.year_code, sa.class_id, c.class_code, c.name, c.display_order, sa.section_id, sec.name
            ORDER BY c.display_order ASC, c.class_code ASC, sec.name ASC NULLS LAST;
            """,
            tuple(params),
        )
        return [
            {
                "academic_year_id": r[0],
                "academic_year_code": r[1],
                "class_id": r[2],
                "class_code": r[3],
                "class_name": r[4],
                "section_id": r[5],
                "section_name": r[6],
                "marked_students": int(r[7]),
                "marked_days": int(r[8]),
                "total_marked": int(r[9]),
                "present_count": int(r[10]),
                "absent_count": int(r[11]),
                "leave_count": int(r[12]),
                "attendance_percentage": self._pct(int(r[10]), int(r[9])),
            }
            for r in rows
        ]

    def report_student_percentage(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str | None = None,
        class_id: str | None = None,
        section_id: str | None = None,
        student_id: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        teacher_scope_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        where_sql, params = self._build_filter_clauses(
            school_id=school_id,
            academic_year_id=academic_year_id,
            class_id=class_id,
            section_id=section_id,
            student_id=student_id,
            start_date=start_date,
            end_date=end_date,
            teacher_scope_id=teacher_scope_id,
        )
        params.extend([limit, offset])
        rows = self.fetch_all(
            cur,
            f"""
            SELECT sa.student_id::text, st.student_code, st.full_name, se.roll_no,
                   sa.academic_year_id::text, ay.year_code,
                   sa.class_id::text, c.class_code, c.name,
                   sa.section_id::text, sec.name,
                   COUNT(*)::int AS total_marked_days,
                   COUNT(*) FILTER (WHERE sa.status = 'PRESENT')::int AS present_days,
                   COUNT(*) FILTER (WHERE sa.status = 'ABSENT')::int AS absent_days,
                   COUNT(*) FILTER (WHERE sa.status = 'LEAVE')::int AS leave_days
            FROM student_attendance sa
            JOIN students st ON st.school_id = sa.school_id AND st.id = sa.student_id
            JOIN academic_years ay ON ay.school_id = sa.school_id AND ay.id = sa.academic_year_id
            JOIN classes c ON c.school_id = sa.school_id AND c.id = sa.class_id
            LEFT JOIN sections sec ON sec.school_id = sa.school_id AND sec.id = sa.section_id
            LEFT JOIN student_enrollments se
              ON se.school_id = sa.school_id
             AND se.student_id = sa.student_id
             AND se.academic_year_id = sa.academic_year_id
            WHERE {where_sql}
            GROUP BY sa.student_id, st.student_code, st.full_name, se.roll_no,
                     sa.academic_year_id, ay.year_code,
                     sa.class_id, c.class_code, c.name, c.display_order,
                     sa.section_id, sec.name
            ORDER BY c.display_order ASC, se.roll_no ASC NULLS LAST, st.full_name ASC
            LIMIT %s OFFSET %s;
            """,
            tuple(params),
        )
        return [
            {
                "student_id": r[0],
                "student_code": r[1],
                "full_name": r[2],
                "roll_no": r[3],
                "academic_year_id": r[4],
                "academic_year_code": r[5],
                "class_id": r[6],
                "class_code": r[7],
                "class_name": r[8],
                "section_id": r[9],
                "section_name": r[10],
                "total_marked_days": int(r[11]),
                "present_days": int(r[12]),
                "absent_days": int(r[13]),
                "leave_days": int(r[14]),
                "attendance_percentage": self._pct(int(r[12]), int(r[11])),
            }
            for r in rows
        ]
