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

    def get_active(self, cur, school_id: str) -> AcademicSessionRow | None:
        row = self.fetch_one(
            cur,
            """
            SELECT id::text, school_id::text, year_code, name, start_date, end_date,
                   is_current, status, created_at, updated_at
            FROM academic_years
            WHERE school_id = %s AND (status = 'ACTIVE' OR is_current = TRUE)
            LIMIT 1;
            """,
            (school_id,),
        )
        return self._to_row(row) if row else None

    def find_overlapping(
        self,
        cur,
        *,
        school_id: str,
        start_date: date,
        end_date: date,
        exclude_session_id: str | None = None,
    ) -> list[AcademicSessionRow]:
        rows = self.fetch_all(
            cur,
            """
            SELECT id::text, school_id::text, year_code, name, start_date, end_date,
                   is_current, status, created_at, updated_at
            FROM academic_years
            WHERE school_id = %s
              AND start_date <= %s
              AND end_date >= %s
              AND (%s::uuid IS NULL OR id <> %s::uuid)
            ORDER BY start_date ASC;
            """,
            (school_id, end_date, start_date, exclude_session_id, exclude_session_id),
        )
        return [self._to_row(r) for r in rows]

    def get_dependency_summary(self, cur, *, school_id: str, session_id: str) -> dict[str, Any]:
        bp = self.fetch_one(
            cur,
            """
            SELECT COUNT(*)::int, MIN(start_date), MAX(end_date)
            FROM billing_periods
            WHERE school_id = %s AND academic_year_id = %s;
            """,
            (school_id, session_id),
        )
        enr = self.fetch_one(
            cur,
            """
            SELECT COUNT(*)::int, MIN(enrolled_date), MAX(enrolled_date)
            FROM student_enrollments
            WHERE school_id = %s AND academic_year_id = %s;
            """,
            (school_id, session_id),
        )
        inv = self.fetch_one(
            cur,
            """
            SELECT COUNT(*)::int, MIN(issue_date), MAX(issue_date)
            FROM fee_invoices
            WHERE school_id = %s AND academic_year_id = %s AND status <> 'VOID';
            """,
            (school_id, session_id),
        )
        fset = self.fetch_one(
            cur,
            """
            SELECT COUNT(*)::int, MIN(effective_from), MAX(effective_to)
            FROM fee_structure_sets
            WHERE school_id = %s AND academic_year_id = %s;
            """,
            (school_id, session_id),
        )
        att = self.fetch_one(
            cur,
            """
            SELECT COUNT(*)::int, MIN(attendance_date), MAX(attendance_date)
            FROM student_attendance
            WHERE school_id = %s AND academic_year_id = %s;
            """,
            (school_id, session_id),
        )
        promo = self.fetch_one(
            cur,
            """
            SELECT
                COUNT(*) FILTER (WHERE se.enrollment_status = 'ACTIVE' AND s.status = 'ACTIVE')::int AS pending_cnt,
                COUNT(*) FILTER (WHERE se.enrollment_status = 'ACTIVE' AND s.status = 'ACTIVE' AND se.promotion_decision IS NULL)::int AS undecided_cnt,
                COUNT(*) FILTER (WHERE se.enrollment_status = 'ACTIVE' AND s.status = 'ACTIVE' AND se.promotion_decision = 'HOLD')::int AS held_cnt,
                COUNT(*) FILTER (WHERE se.enrollment_status IN ('PROMOTED', 'DETAINED', 'COMPLETED'))::int AS decided_cnt
            FROM student_enrollments se
            JOIN students s ON s.school_id = se.school_id AND s.id = se.student_id
            WHERE se.school_id = %s AND se.academic_year_id = %s;
            """,
            (school_id, session_id),
        )
        return {
            "billing_periods_count": int(bp[0]) if bp else 0,
            "min_period_start": bp[1] if bp else None,
            "max_period_end": bp[2] if bp else None,
            "enrollments_count": int(enr[0]) if enr else 0,
            "min_enrolled_date": enr[1] if enr else None,
            "max_enrolled_date": enr[2] if enr else None,
            "invoices_count": int(inv[0]) if inv else 0,
            "min_invoice_issue_date": inv[1] if inv else None,
            "max_invoice_issue_date": inv[2] if inv else None,
            "structure_sets_count": int(fset[0]) if fset else 0,
            "min_structure_from": fset[1] if fset else None,
            "max_structure_to": fset[2] if fset else None,
            "attendance_count": int(att[0]) if att else 0,
            "min_attendance_date": att[1] if att else None,
            "max_attendance_date": att[2] if att else None,
            "pending_promotion_count": int(promo[0]) if promo else 0,
            "undecided_promotion_count": int(promo[1]) if promo else 0,
            "held_promotion_count": int(promo[2]) if promo else 0,
            "decided_promotion_count": int(promo[3]) if promo else 0,
        }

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

