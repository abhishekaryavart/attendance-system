"""Repository for Step 12 Centralized Reports (Migration 011 views), School Dashboard & Non-Test Platform Aggregates."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from app.repositories.base import BaseRepository


class CentralizedReportRepository(BaseRepository):
    """Parameterized SQL aggregations reusing Migration 011 views and core ERP tables."""

    def resolve_active_academic_year_id(self, cur, school_id: str) -> str | None:
        row = self.fetch_one(
            cur,
            """
            SELECT id::text
            FROM academic_years
            WHERE school_id = %s AND status = 'ACTIVE'
            ORDER BY is_current DESC, start_date DESC
            LIMIT 1;
            """,
            (school_id,),
        )
        return row[0] if row else None

    @staticmethod
    def _teacher_class_section_scope_sql(alias_ay: str, alias_cls: str, alias_sec: str) -> str:
        return f"""
            (
                EXISTS (
                    SELECT 1 FROM class_teacher_assignments cta_sc
                    WHERE cta_sc.school_id = {alias_cls}.school_id
                      AND cta_sc.academic_year_id = {alias_ay}
                      AND cta_sc.class_id = {alias_cls}.class_id
                      AND cta_sc.section_id IS NOT DISTINCT FROM {alias_sec}
                      AND cta_sc.teacher_id = %s
                      AND cta_sc.status = 'ACTIVE'
                )
                OR EXISTS (
                    SELECT 1 FROM class_subjects cs_sc
                    WHERE cs_sc.school_id = {alias_cls}.school_id
                      AND cs_sc.academic_year_id = {alias_ay}
                      AND cs_sc.class_id = {alias_cls}.class_id
                      AND (cs_sc.section_id IS NULL OR cs_sc.section_id IS NOT DISTINCT FROM {alias_sec})
                      AND cs_sc.teacher_id = %s
                )
            )
        """

    # ------------------------------------------------------------------
    # 1. Student Directory & Admission Summary Reports
    # ------------------------------------------------------------------

    def query_student_directory(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str | None = None,
        class_id: str | None = None,
        section_id: str | None = None,
        status: str | None = None,
        teacher_scope_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        clauses = ["s.school_id = %s"]
        params: list[Any] = [school_id]
        enr_join = "LEFT JOIN"
        if academic_year_id or class_id or section_id or teacher_scope_id:
            enr_join = "JOIN"

        enr_on = ["se.school_id = s.school_id", "se.student_id = s.id"]
        if academic_year_id:
            enr_on.append("se.academic_year_id = %s")
            params.append(academic_year_id)
        else:
            enr_on.append("se.enrollment_status = 'ACTIVE'")

        if class_id:
            clauses.append("se.class_id = %s")
            params.append(class_id)
        if section_id:
            clauses.append("se.section_id = %s")
            params.append(section_id)
        if status:
            clauses.append("s.status = %s")
            params.append(status)
        if teacher_scope_id:
            clauses.append(self._teacher_class_section_scope_sql("se.academic_year_id", "se", "se.section_id"))
            params.extend([teacher_scope_id, teacher_scope_id])

        from_sql = f"""
            FROM students s
            {enr_join} student_enrollments se ON {' AND '.join(enr_on)}
            LEFT JOIN academic_years ay ON ay.school_id = se.school_id AND ay.id = se.academic_year_id
            LEFT JOIN classes c ON c.school_id = se.school_id AND c.id = se.class_id
            LEFT JOIN sections sec ON sec.school_id = se.school_id AND sec.id = se.section_id
            LEFT JOIN LATERAL (
                SELECT g_in.full_name, g_in.mobile
                FROM student_guardians sg
                JOIN guardians g_in ON g_in.school_id = sg.school_id AND g_in.id = sg.guardian_id
                WHERE sg.school_id = s.school_id AND sg.student_id = s.id
                ORDER BY sg.is_primary_contact DESC, sg.is_fee_payer DESC, sg.created_at ASC
                LIMIT 1
            ) g ON TRUE
            WHERE {' AND '.join(clauses)}
        """
        cnt_row = self.fetch_one(cur, f"SELECT COUNT(*)::int {from_sql};", tuple(params))
        total_count = int(cnt_row[0]) if cnt_row else 0

        rows = self.fetch_all(
            cur,
            f"""
            SELECT s.id::text, s.student_code, s.full_name, s.gender, s.date_of_birth,
                   s.status, s.admission_date,
                   ay.id::text, ay.year_code,
                   c.id::text, c.class_code, c.name,
                   sec.id::text, sec.name,
                   se.roll_no, se.enrollment_status,
                   g.full_name, g.mobile
            {from_sql}
            ORDER BY c.display_order ASC NULLS LAST, sec.name ASC NULLS LAST, s.full_name ASC
            LIMIT %s OFFSET %s;
            """,
            tuple(params + [limit, offset]),
        )
        items = [
            {
                "student_id": r[0],
                "student_code": r[1],
                "full_name": r[2],
                "gender": r[3],
                "date_of_birth": r[4].isoformat() if r[4] else None,
                "student_status": r[5],
                "admission_date": r[6].isoformat() if r[6] else None,
                "academic_year_id": r[7],
                "academic_year_code": r[8],
                "class_id": r[9],
                "class_code": r[10],
                "class_name": r[11],
                "section_id": r[12],
                "section_name": r[13],
                "roll_no": r[14],
                "enrollment_status": r[15],
                "primary_guardian_name": r[16],
                "primary_guardian_mobile": r[17],
            }
            for r in rows
        ]
        return items, total_count

    def query_admission_summary(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str | None = None,
        class_id: str | None = None,
        status: str | None = None,
        from_date: date | None = None,
        to_date: date | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[dict[str, Any], list[dict[str, Any]], int]:
        clauses = ["aa.school_id = %s"]
        params: list[Any] = [school_id]
        if academic_year_id:
            clauses.append("aa.academic_year_id = %s")
            params.append(academic_year_id)
        if class_id:
            clauses.append("aa.applied_class_id = %s")
            params.append(class_id)
        if status:
            clauses.append("aa.admission_status = %s")
            params.append(status)
        if from_date:
            clauses.append("(aa.created_at AT TIME ZONE 'Asia/Kolkata')::date >= %s")
            params.append(from_date)
        if to_date:
            clauses.append("(aa.created_at AT TIME ZONE 'Asia/Kolkata')::date <= %s")
            params.append(to_date)

        where_sql = " AND ".join(clauses)
        status_rows = self.fetch_all(
            cur,
            f"""
            SELECT aa.admission_status, COUNT(*)::int
            FROM admission_applications aa
            WHERE {where_sql}
            GROUP BY aa.admission_status
            ORDER BY aa.admission_status ASC;
            """,
            tuple(params),
        )
        by_status = {r[0]: int(r[1]) for r in status_rows}
        total_count = sum(by_status.values())

        rows = self.fetch_all(
            cur,
            f"""
            SELECT aa.id::text, aa.application_no, aa.student_name, aa.gender,
                   aa.academic_year_id::text, ay.year_code,
                   aa.applied_class_id::text, c.class_code, c.name,
                   aa.guardian_name, aa.guardian_phone,
                   aa.admission_status, aa.application_fee_amount, aa.created_at
            FROM admission_applications aa
            JOIN academic_years ay ON ay.school_id = aa.school_id AND ay.id = aa.academic_year_id
            JOIN classes c ON c.school_id = aa.school_id AND c.id = aa.applied_class_id
            WHERE {where_sql}
            ORDER BY aa.created_at DESC
            LIMIT %s OFFSET %s;
            """,
            tuple(params + [limit, offset]),
        )
        items = [
            {
                "application_id": r[0],
                "application_no": r[1],
                "student_name": r[2],
                "gender": r[3],
                "academic_year_id": r[4],
                "academic_year_code": r[5],
                "applied_class_id": r[6],
                "applied_class_code": r[7],
                "applied_class_name": r[8],
                "guardian_name": r[9],
                "guardian_phone": r[10],
                "admission_status": r[11],
                "application_fee_amount": f"{Decimal(str(r[12] or '0.00')):.2f}",
                "applied_at": r[13].isoformat() if r[13] else None,
            }
            for r in rows
        ]
        summary = {"total_applications": total_count, "by_status": by_status}
        return summary, items, total_count

    # ------------------------------------------------------------------
    # 2. Academic & Class Strength Report
    # ------------------------------------------------------------------

    def query_class_strength(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str,
        class_id: str | None = None,
        section_id: str | None = None,
        enrollment_status: str = "ACTIVE",
        teacher_scope_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[dict[str, Any], list[dict[str, Any]], int]:
        clauses = ["se.school_id = %s", "se.academic_year_id = %s", "se.enrollment_status = %s"]
        params: list[Any] = [school_id, academic_year_id, enrollment_status]
        if class_id:
            clauses.append("se.class_id = %s")
            params.append(class_id)
        if section_id:
            clauses.append("se.section_id = %s")
            params.append(section_id)
        if teacher_scope_id:
            clauses.append(self._teacher_class_section_scope_sql("se.academic_year_id", "se", "se.section_id"))
            params.extend([teacher_scope_id, teacher_scope_id])

        where_sql = " AND ".join(clauses)
        rows = self.fetch_all(
            cur,
            f"""
            SELECT se.class_id::text, c.class_code, c.name, c.display_order,
                   se.section_id::text, sec.name,
                   COUNT(*)::int AS student_count,
                   COUNT(*) FILTER (WHERE s.gender = 'MALE')::int AS male_count,
                   COUNT(*) FILTER (WHERE s.gender = 'FEMALE')::int AS female_count,
                   COUNT(*) FILTER (WHERE s.gender IS NULL OR s.gender = 'OTHER')::int AS other_count
            FROM student_enrollments se
            JOIN students s ON s.school_id = se.school_id AND s.id = se.student_id
            JOIN classes c ON c.school_id = se.school_id AND c.id = se.class_id
            LEFT JOIN sections sec ON sec.school_id = se.school_id AND sec.id = se.section_id
            WHERE {where_sql}
            GROUP BY se.class_id, c.class_code, c.name, c.display_order, se.section_id, sec.name
            ORDER BY c.display_order ASC, c.class_code ASC, sec.name ASC NULLS LAST;
            """,
            tuple(params),
        )
        all_items = [
            {
                "class_id": r[0],
                "class_code": r[1],
                "class_name": r[2],
                "section_id": r[4],
                "section_name": r[5],
                "student_count": int(r[6]),
                "male_count": int(r[7]),
                "female_count": int(r[8]),
                "other_or_unspecified_count": int(r[9]),
            }
            for r in rows
        ]
        summary = {
            "academic_year_id": academic_year_id,
            "enrollment_status": enrollment_status,
            "class_section_groups": len(all_items),
            "total_students": sum(i["student_count"] for i in all_items),
            "male_count": sum(i["male_count"] for i in all_items),
            "female_count": sum(i["female_count"] for i in all_items),
            "other_or_unspecified_count": sum(i["other_or_unspecified_count"] for i in all_items),
        }
        return summary, all_items[offset : offset + limit], len(all_items)

    # ------------------------------------------------------------------
    # 3. Examination Results Summary Report (reusing v_exam_student_results)
    # ------------------------------------------------------------------

    def query_exam_results_summary(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str | None = None,
        exam_id: str | None = None,
        class_id: str | None = None,
        section_id: str | None = None,
        status: str | None = None,
        teacher_scope_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        clauses = ["vr.school_id = %s"]
        params: list[Any] = [school_id]
        if academic_year_id:
            clauses.append("e.academic_year_id = %s")
            params.append(academic_year_id)
        if exam_id:
            clauses.append("vr.exam_id = %s")
            params.append(exam_id)
        if class_id:
            clauses.append("vr.class_id = %s")
            params.append(class_id)
        if section_id:
            clauses.append("se.section_id = %s")
            params.append(section_id)
        if status:
            clauses.append("e.status = %s")
            params.append(status)
        if teacher_scope_id:
            clauses.append("e.status <> 'DRAFT'")
            clauses.append(self._teacher_class_section_scope_sql("e.academic_year_id", "vr", "se.section_id"))
            params.extend([teacher_scope_id, teacher_scope_id])

        from_sql = f"""
            FROM v_exam_student_results vr
            JOIN exams e ON e.school_id = vr.school_id AND e.id = vr.exam_id
            JOIN classes c ON c.school_id = vr.school_id AND c.id = vr.class_id
            LEFT JOIN student_enrollments se
              ON se.school_id = vr.school_id
             AND se.student_id = vr.student_id
             AND se.academic_year_id = e.academic_year_id
            LEFT JOIN sections sec
              ON sec.school_id = se.school_id AND sec.id = se.section_id
            WHERE {' AND '.join(clauses)}
        """
        cnt_row = self.fetch_one(cur, f"SELECT COUNT(*)::int {from_sql};", tuple(params))
        total_count = int(cnt_row[0]) if cnt_row else 0

        rows = self.fetch_all(
            cur,
            f"""
            SELECT vr.exam_id::text, e.exam_code, vr.exam_name, e.status,
                   e.academic_year_id::text,
                   vr.class_id::text, c.class_code, c.name,
                   se.section_id::text, sec.name,
                   vr.student_id::text, vr.student_code, vr.student_name,
                   vr.subject_count, vr.absent_count,
                   vr.total_max_marks, vr.total_obtained_marks, vr.percentage
            {from_sql}
            ORDER BY vr.percentage DESC, vr.student_name ASC
            LIMIT %s OFFSET %s;
            """,
            tuple(params + [limit, offset]),
        )
        items = [
            {
                "exam_id": r[0],
                "exam_code": r[1],
                "exam_name": r[2],
                "exam_status": r[3],
                "academic_year_id": r[4],
                "class_id": r[5],
                "class_code": r[6],
                "class_name": r[7],
                "section_id": r[8],
                "section_name": r[9],
                "student_id": r[10],
                "student_code": r[11],
                "student_name": r[12],
                "subject_count": int(r[13]),
                "absent_count": int(r[14]),
                "total_max_marks": f"{Decimal(str(r[15])):.2f}",
                "total_obtained_marks": f"{Decimal(str(r[16])):.2f}",
                "percentage": f"{Decimal(str(r[17])):.2f}",
            }
            for r in rows
        ]
        return items, total_count

    # ------------------------------------------------------------------
    # 4. Transport Route Occupancy Report (reusing v_transport_route_occupancy)
    # ------------------------------------------------------------------

    def query_transport_route_occupancy(
        self,
        cur,
        *,
        school_id: str,
        route_id: str | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[dict[str, Any], list[dict[str, Any]], int]:
        clauses = ["vo.school_id = %s"]
        params: list[Any] = [school_id]
        if route_id:
            clauses.append("vo.route_id = %s")
            params.append(route_id)
        if status:
            clauses.append("tr.status = %s")
            params.append(status)

        rows = self.fetch_all(
            cur,
            f"""
            SELECT vo.route_id::text, vo.route_code, vo.route_name, tr.status,
                   vo.vehicle_code, vo.registration_no,
                   vo.vehicle_capacity, vo.active_students, vo.available_seats,
                   vo.expected_monthly_revenue
            FROM v_transport_route_occupancy vo
            JOIN transport_routes tr ON tr.school_id = vo.school_id AND tr.id = vo.route_id
            WHERE {' AND '.join(clauses)}
            ORDER BY vo.route_code ASC;
            """,
            tuple(params),
        )
        all_items = [
            {
                "route_id": r[0],
                "route_code": r[1],
                "route_name": r[2],
                "route_status": r[3],
                "vehicle_code": r[4],
                "registration_no": r[5],
                "vehicle_capacity": int(r[6]),
                "active_students": int(r[7]),
                "available_seats": int(r[8]),
                "expected_monthly_revenue": f"{Decimal(str(r[9] or '0.00')):.2f}",
            }
            for r in rows
        ]
        total_rev = sum((Decimal(i["expected_monthly_revenue"]) for i in all_items), Decimal("0.00"))
        summary = {
            "route_count": len(all_items),
            "total_capacity": sum(i["vehicle_capacity"] for i in all_items),
            "total_active_students": sum(i["active_students"] for i in all_items),
            "total_available_seats": sum(i["available_seats"] for i in all_items),
            "total_expected_monthly_revenue": f"{total_rev:.2f}",
        }
        return summary, all_items[offset : offset + limit], len(all_items)

    # ------------------------------------------------------------------
    # 5. School Dashboard Lightweight Queries
    # ------------------------------------------------------------------

    def count_active_students(self, cur, school_id: str) -> int:
        row = self.fetch_one(
            cur,
            "SELECT COUNT(*)::int FROM students WHERE school_id = %s AND status = 'ACTIVE';",
            (school_id,),
        )
        return int(row[0]) if row else 0

    def count_active_staff_and_teachers(self, cur, school_id: str) -> dict[str, int]:
        row = self.fetch_one(
            cur,
            """
            SELECT COUNT(*) FILTER (WHERE role IN ('TEACHER', 'TEACHER_ADMIN'))::int,
                   COUNT(*)::int
            FROM staff_registry
            WHERE school_id = %s AND status = 'active';
            """,
            (school_id,),
        )
        return {
            "total_active_teachers": int(row[0]) if row else 0,
            "total_active_staff": int(row[1]) if row else 0,
        }

    def count_active_classes_and_sections(self, cur, school_id: str) -> dict[str, int]:
        row = self.fetch_one(
            cur,
            """
            SELECT (SELECT COUNT(*)::int FROM classes WHERE school_id = %s AND is_active = TRUE),
                   (SELECT COUNT(*)::int FROM sections WHERE school_id = %s AND is_active = TRUE);
            """,
            (school_id, school_id),
        )
        return {
            "active_classes": int(row[0]) if row else 0,
            "active_sections": int(row[1]) if row else 0,
        }

    def summarize_recorded_student_attendance(self, cur, school_id: str, target_date: date) -> dict[str, Any]:
        row = self.fetch_one(
            cur,
            """
            SELECT COUNT(*)::int AS total_marked,
                   COUNT(*) FILTER (WHERE status = 'PRESENT')::int AS present_count,
                   COUNT(*) FILTER (WHERE status = 'ABSENT')::int AS absent_count,
                   COUNT(*) FILTER (WHERE status = 'LEAVE')::int AS leave_count
            FROM student_attendance
            WHERE school_id = %s AND attendance_date = %s;
            """,
            (school_id, target_date),
        )
        total = int(row[0]) if row else 0
        pres = int(row[1]) if row else 0
        ab = int(row[2]) if row else 0
        lv = int(row[3]) if row else 0
        pct = f"{((Decimal(pres) * Decimal('100')) / Decimal(total)).quantize(Decimal('0.01'))}" if total > 0 else "0.00"
        return {
            "attendance_date": target_date.isoformat(),
            "total_marked": total,
            "present_count": pres,
            "absent_count": ab,
            "leave_count": lv,
            "attendance_percentage": pct,
            "unmarked_days_counted_as_absent": False,
        }

    def list_upcoming_examinations(self, cur, school_id: str, from_date: date, *, limit: int = 5) -> list[dict[str, Any]]:
        rows = self.fetch_all(
            cur,
            """
            SELECT e.id::text, e.exam_code, e.name, e.exam_type,
                   e.start_date, e.end_date, e.status, ay.year_code
            FROM exams e
            JOIN academic_years ay ON ay.school_id = e.school_id AND ay.id = e.academic_year_id
            WHERE e.school_id = %s
              AND e.status IN ('SCHEDULED', 'ONGOING')
              AND e.end_date >= %s
            ORDER BY e.start_date ASC, e.exam_code ASC
            LIMIT %s;
            """,
            (school_id, from_date, limit),
        )
        return [
            {
                "exam_id": r[0],
                "exam_code": r[1],
                "name": r[2],
                "exam_type": r[3],
                "start_date": r[4].isoformat(),
                "end_date": r[5].isoformat(),
                "status": r[6],
                "academic_year_code": r[7],
            }
            for r in rows
        ]

    # ------------------------------------------------------------------
    # 6. Platform-Wide Business Aggregates (Strictly Excluding Test Schools)
    # ------------------------------------------------------------------

    def query_platform_business_summary(
        self,
        cur,
        *,
        excluded_test_school_codes: tuple[str, ...],
    ) -> dict[str, Any]:
        upper_codes = [c.strip().upper() for c in excluded_test_school_codes if c and c.strip()]
        row = self.fetch_one(
            cur,
            """
            WITH non_test_schools AS (
                SELECT id, status
                FROM school_registry
                WHERE is_test = FALSE
                  AND UPPER(school_code) <> ALL(%s::text[])
            )
            SELECT
                (SELECT COUNT(*)::int FROM non_test_schools WHERE status = 'ACTIVE') AS active_schools,
                (SELECT COUNT(*)::int FROM non_test_schools) AS total_non_test_schools,
                (
                    SELECT COUNT(*)::int
                    FROM students s
                    JOIN non_test_schools nts ON nts.id = s.school_id
                    WHERE nts.status = 'ACTIVE' AND s.status = 'ACTIVE' AND s.is_test = FALSE
                ) AS active_students,
                (
                    SELECT COUNT(*)::int
                    FROM staff_registry sf
                    JOIN non_test_schools nts ON nts.id = sf.school_id
                    WHERE nts.status = 'ACTIVE' AND sf.status = 'active' AND sf.is_test = FALSE
                ) AS active_staff,
                (
                    SELECT COUNT(*)::int
                    FROM school_registry
                    WHERE is_test = TRUE OR UPPER(school_code) = ANY(%s::text[])
                ) AS excluded_test_schools_count;
            """,
            (upper_codes, upper_codes),
        )
        return {
            "active_schools": int(row[0]) if row else 0,
            "total_non_test_schools": int(row[1]) if row else 0,
            "active_students": int(row[2]) if row else 0,
            "active_staff": int(row[3]) if row else 0,
            "excluded_test_schools_count": int(row[4]) if row else 0,
            "test_schools_excluded": True,
        }
