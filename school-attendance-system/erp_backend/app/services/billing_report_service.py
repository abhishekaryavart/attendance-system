"""School-Scoped Billing & Demand Reporting Service (Step 8G)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.database.pool import DatabaseManager
from app.services.billing_math import ZERO, money_str
from app.utils.exceptions import ValidationError
from app.utils.validators import parse_uuid

SUPPORTED_BILLING_REPORTS = frozenset(
    {
        "student_demand",
        "class_outstanding",
        "fee_head_demand",
        "session_outstanding",
        "student_outstanding",
        "concession_summary",
        "invoice_status_summary",
    }
)

_DEMAND_NOTE = (
    "Billed demand reflects issued non-VOID invoices; collected revenue and allocations are settled in Payments (Step 9)."
)


class BillingReportService:
    """Read-only paginated school-scoped billing demand, concession & outstanding reports (zero PHI/gov IDs)."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    def generate_report(
        self,
        school_id: str,
        report_name: str,
        *,
        academic_year_id: str | None = None,
        class_id: str | None = None,
        student_id: str | None = None,
        status: str | None = None,
        only_with_dues: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        clean_report = (report_name or "").strip().lower()
        if clean_report not in SUPPORTED_BILLING_REPORTS:
            raise ValidationError(
                f"Unsupported billing report '{clean_report}'.",
                error_code="UNSUPPORTED_REPORT",
            )
        norm_year = parse_uuid(academic_year_id, "academic_year_id") if academic_year_id else None
        norm_class = parse_uuid(class_id, "class_id") if class_id else None
        norm_student = parse_uuid(student_id, "student_id") if student_id else None

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                if clean_report == "student_demand":
                    rows = self._report_student_demand(
                        cur,
                        norm_school,
                        academic_year_id=norm_year,
                        class_id=norm_class,
                        student_id=norm_student,
                        limit=limit,
                        offset=offset,
                    )
                elif clean_report == "class_outstanding":
                    rows = self._report_class_outstanding(
                        cur,
                        norm_school,
                        academic_year_id=norm_year,
                        class_id=norm_class,
                        limit=limit,
                        offset=offset,
                    )
                elif clean_report == "fee_head_demand":
                    rows = self._report_fee_head_demand(
                        cur,
                        norm_school,
                        academic_year_id=norm_year,
                        limit=limit,
                        offset=offset,
                    )
                elif clean_report == "session_outstanding":
                    rows = self._report_session_outstanding(
                        cur,
                        norm_school,
                        academic_year_id=norm_year,
                        limit=limit,
                        offset=offset,
                    )
                elif clean_report == "student_outstanding":
                    rows = self._report_student_outstanding(
                        cur,
                        norm_school,
                        academic_year_id=norm_year,
                        student_id=norm_student,
                        only_with_dues=only_with_dues,
                        limit=limit,
                        offset=offset,
                    )
                elif clean_report == "concession_summary":
                    rows = self._report_concession_summary(
                        cur,
                        norm_school,
                        academic_year_id=norm_year,
                        limit=limit,
                        offset=offset,
                    )
                else:
                    rows = self._report_invoice_status_summary(
                        cur,
                        norm_school,
                        academic_year_id=norm_year,
                        status=status.strip().upper() if status else None,
                        limit=limit,
                        offset=offset,
                    )

        return {
            "report": clean_report,
            "school_id": norm_school,
            "filters": {
                "academic_year_id": norm_year,
                "class_id": norm_class,
                "student_id": norm_student,
                "status": status.strip().upper() if status else None,
                "only_with_dues": bool(only_with_dues),
            },
            "pagination": {"limit": limit, "offset": offset, "returned": len(rows)},
            "demand_vs_collection_note": _DEMAND_NOTE,
            "rows": rows,
        }

    @staticmethod
    def _d(val: Any) -> str:
        if val is None:
            return money_str(ZERO)
        return money_str(Decimal(str(val)))

    def _report_student_demand(
        self,
        cur,
        school_id: str,
        *,
        academic_year_id: str | None,
        class_id: str | None,
        student_id: str | None,
        limit: int,
        offset: int,
    ) -> list[dict[str, Any]]:
        clauses = ["fi.school_id = %s", "fi.status <> 'VOID'"]
        params: list[Any] = [school_id]
        if academic_year_id:
            clauses.append("fi.academic_year_id = %s")
            params.append(academic_year_id)
        if class_id:
            clauses.append("se.class_id = %s")
            params.append(class_id)
        if student_id:
            clauses.append("fi.student_id = %s")
            params.append(student_id)
        params.extend([limit, offset])
        cur.execute(
            f"""
            SELECT fi.student_id::text, s.student_code, s.full_name,
                   fi.academic_year_id::text, ay.year_code,
                   se.class_id::text, c.name,
                   COUNT(fi.id),
                   COALESCE(SUM(fi.subtotal_amount), 0.00),
                   COALESCE(SUM(fi.discount_amount), 0.00),
                   COALESCE(SUM(fi.fine_amount), 0.00),
                   COALESCE(SUM(fi.total_amount), 0.00),
                   COALESCE(SUM(fi.paid_amount), 0.00),
                   COALESCE(SUM(fi.adjusted_amount), 0.00),
                   COALESCE(SUM(fi.total_amount - fi.paid_amount - fi.adjusted_amount), 0.00)
            FROM fee_invoices fi
            JOIN students s ON s.school_id = fi.school_id AND s.id = fi.student_id
            JOIN academic_years ay ON ay.school_id = fi.school_id AND ay.id = fi.academic_year_id
            LEFT JOIN student_enrollments se ON se.school_id = fi.school_id AND se.id = fi.enrollment_id
            LEFT JOIN classes c ON c.school_id = se.school_id AND c.id = se.class_id
            WHERE {' AND '.join(clauses)}
            GROUP BY fi.student_id, s.student_code, s.full_name, fi.academic_year_id, ay.year_code, se.class_id, c.name
            ORDER BY ay.year_code DESC, s.student_code ASC
            LIMIT %s OFFSET %s;
            """,
            tuple(params),
        )
        return [
            {
                "student_id": r[0],
                "student_code": r[1],
                "student_name": r[2],
                "academic_year_id": r[3],
                "academic_year_code": r[4],
                "class_id": r[5],
                "class_name": r[6],
                "invoice_count": int(r[7]),
                "gross_billed_demand": self._d(r[8]),
                "concession_discount_total": self._d(r[9]),
                "late_fine_total": self._d(r[10]),
                "net_billed_demand": self._d(r[11]),
                "collected_recorded": self._d(r[12]),
                "adjusted_amount": self._d(r[13]),
                "outstanding_balance": self._d(r[14]),
            }
            for r in cur.fetchall()
        ]

    def _report_class_outstanding(
        self, cur, school_id: str, *, academic_year_id: str | None, class_id: str | None, limit: int, offset: int
    ) -> list[dict[str, Any]]:
        clauses = ["v.school_id = %s"]
        params: list[Any] = [school_id]
        if academic_year_id:
            clauses.append("v.academic_year_id = %s")
            params.append(academic_year_id)
        if class_id:
            clauses.append("v.class_id = %s")
            params.append(class_id)
        params.extend([limit, offset])
        cur.execute(
            f"""
            SELECT v.academic_year_id::text, ay.year_code, v.class_id::text, v.class_name,
                   v.student_count, v.total_net_payable, v.total_paid, v.total_due, v.overdue_invoice_count
            FROM v_class_fee_dues v
            JOIN academic_years ay ON ay.school_id = v.school_id AND ay.id = v.academic_year_id
            WHERE {' AND '.join(clauses)}
            ORDER BY ay.year_code DESC, v.class_name ASC NULLS LAST
            LIMIT %s OFFSET %s;
            """,
            tuple(params),
        )
        return [
            {
                "academic_year_id": r[0],
                "academic_year_code": r[1],
                "class_id": r[2],
                "class_name": r[3],
                "student_count": int(r[4]),
                "net_billed_demand": self._d(r[5]),
                "collected_recorded": self._d(r[6]),
                "total_outstanding_due": self._d(r[7]),
                "overdue_invoice_count": int(r[8]),
            }
            for r in cur.fetchall()
        ]

    def _report_fee_head_demand(
        self, cur, school_id: str, *, academic_year_id: str | None, limit: int, offset: int
    ) -> list[dict[str, Any]]:
        clauses = ["fi.school_id = %s", "fi.status <> 'VOID'", "fii.is_active_charge = TRUE"]
        params: list[Any] = [school_id]
        if academic_year_id:
            clauses.append("fi.academic_year_id = %s")
            params.append(academic_year_id)
        params.extend([limit, offset])
        cur.execute(
            f"""
            SELECT fii.fee_head_id::text,
                   COALESCE(fii.fee_head_code, fh.head_code),
                   COALESCE(fii.fee_head_name, fh.name),
                   fh.category,
                   COALESCE(fii.fee_frequency, fh.frequency),
                   COUNT(fii.id),
                   COALESCE(SUM(fii.unit_amount * fii.quantity), 0.00),
                   COALESCE(SUM(fii.discount_amount), 0.00),
                   COALESCE(SUM(fii.net_amount), 0.00)
            FROM fee_invoice_items fii
            JOIN fee_invoices fi ON fi.school_id = fii.school_id AND fi.id = fii.invoice_id
            JOIN fee_heads fh ON fh.school_id = fii.school_id AND fh.id = fii.fee_head_id
            WHERE {' AND '.join(clauses)}
            GROUP BY fii.fee_head_id, COALESCE(fii.fee_head_code, fh.head_code),
                     COALESCE(fii.fee_head_name, fh.name), fh.category, COALESCE(fii.fee_frequency, fh.frequency)
            ORDER BY net_amount_sum DESC NULLS LAST, 2 ASC
            LIMIT %s OFFSET %s;
            """.replace("net_amount_sum", "COALESCE(SUM(fii.net_amount), 0.00)"),
            tuple(params),
        )
        return [
            {
                "fee_head_id": r[0],
                "fee_head_code": r[1],
                "fee_head_name": r[2],
                "category": r[3],
                "frequency": r[4],
                "line_item_count": int(r[5]),
                "gross_billed_demand": self._d(r[6]),
                "discount_granted": self._d(r[7]),
                "net_billed_demand": self._d(r[8]),
            }
            for r in cur.fetchall()
        ]

    def _report_session_outstanding(
        self, cur, school_id: str, *, academic_year_id: str | None, limit: int, offset: int
    ) -> list[dict[str, Any]]:
        clauses = ["fi.school_id = %s", "fi.status <> 'VOID'"]
        params: list[Any] = [school_id]
        if academic_year_id:
            clauses.append("fi.academic_year_id = %s")
            params.append(academic_year_id)
        params.extend([limit, offset])
        cur.execute(
            f"""
            SELECT fi.academic_year_id::text, ay.year_code, ay.name,
                   COUNT(DISTINCT fi.student_id), COUNT(fi.id),
                   COALESCE(SUM(fi.subtotal_amount), 0.00),
                   COALESCE(SUM(fi.discount_amount), 0.00),
                   COALESCE(SUM(fi.fine_amount), 0.00),
                   COALESCE(SUM(fi.total_amount), 0.00),
                   COALESCE(SUM(fi.paid_amount), 0.00),
                   COALESCE(SUM(fi.adjusted_amount), 0.00),
                   COALESCE(SUM(fi.total_amount - fi.paid_amount - fi.adjusted_amount), 0.00)
            FROM fee_invoices fi
            JOIN academic_years ay ON ay.school_id = fi.school_id AND ay.id = fi.academic_year_id
            WHERE {' AND '.join(clauses)}
            GROUP BY fi.academic_year_id, ay.year_code, ay.name, ay.start_date
            ORDER BY ay.start_date DESC
            LIMIT %s OFFSET %s;
            """,
            tuple(params),
        )
        return [
            {
                "academic_year_id": r[0],
                "academic_year_code": r[1],
                "academic_year_name": r[2],
                "student_count": int(r[3]),
                "invoice_count": int(r[4]),
                "gross_billed_demand": self._d(r[5]),
                "concession_discount_total": self._d(r[6]),
                "late_fine_total": self._d(r[7]),
                "net_billed_demand": self._d(r[8]),
                "collected_recorded": self._d(r[9]),
                "adjusted_amount": self._d(r[10]),
                "outstanding_balance": self._d(r[11]),
            }
            for r in cur.fetchall()
        ]

    def _report_student_outstanding(
        self,
        cur,
        school_id: str,
        *,
        academic_year_id: str | None,
        student_id: str | None,
        only_with_dues: bool,
        limit: int,
        offset: int,
    ) -> list[dict[str, Any]]:
        clauses = ["v.school_id = %s"]
        params: list[Any] = [school_id]
        if academic_year_id:
            clauses.append("v.academic_year_id = %s")
            params.append(academic_year_id)
        if student_id:
            clauses.append("v.student_id = %s")
            params.append(student_id)
        if only_with_dues:
            clauses.append("v.outstanding_balance > 0.00")
        params.extend([limit, offset])
        cur.execute(
            f"""
            SELECT v.student_id::text, v.student_code, v.student_name, v.academic_year_id::text,
                   ay.year_code, v.invoice_count, v.total_billed, v.total_discount, v.total_fine,
                   v.net_payable, v.total_paid, v.total_adjusted, v.outstanding_balance
            FROM v_student_fee_summary v
            JOIN academic_years ay ON ay.school_id = v.school_id AND ay.id = v.academic_year_id
            WHERE {' AND '.join(clauses)}
            ORDER BY v.outstanding_balance DESC, v.student_code ASC
            LIMIT %s OFFSET %s;
            """,
            tuple(params),
        )
        return [
            {
                "student_id": r[0],
                "student_code": r[1],
                "student_name": r[2],
                "academic_year_id": r[3],
                "academic_year_code": r[4],
                "invoice_count": int(r[5]),
                "gross_billed_demand": self._d(r[6]),
                "total_discount": self._d(r[7]),
                "concession_discount_total": self._d(r[7]),
                "total_fine": self._d(r[8]),
                "net_billed_demand": self._d(r[9]),
                "collected_recorded": self._d(r[10]),
                "total_adjusted": self._d(r[11]),
                "adjusted_amount": self._d(r[11]),
                "outstanding_balance": self._d(r[12]),
            }
            for r in cur.fetchall()
        ]

    def _report_concession_summary(
        self, cur, school_id: str, *, academic_year_id: str | None, limit: int, offset: int
    ) -> list[dict[str, Any]]:
        clauses = ["sfd.school_id = %s"]
        params: list[Any] = [school_id]
        if academic_year_id:
            clauses.append("sfd.academic_year_id = %s")
            params.append(academic_year_id)
        params.extend([limit, offset])
        cur.execute(
            f"""
            SELECT sfd.academic_year_id::text, ay.year_code, sfd.concession_category,
                   sfd.status, sfd.discount_type,
                   COUNT(sfd.id), COUNT(DISTINCT sfd.student_id),
                   COALESCE(SUM(sfd.discount_value) FILTER (WHERE sfd.discount_type = 'FIXED'), 0.00)
            FROM student_fee_discounts sfd
            JOIN academic_years ay ON ay.school_id = sfd.school_id AND ay.id = sfd.academic_year_id
            WHERE {' AND '.join(clauses)}
            GROUP BY sfd.academic_year_id, ay.year_code, sfd.concession_category, sfd.status, sfd.discount_type
            ORDER BY ay.year_code DESC, sfd.concession_category ASC, sfd.status ASC
            LIMIT %s OFFSET %s;
            """,
            tuple(params),
        )
        return [
            {
                "academic_year_id": r[0],
                "academic_year_code": r[1],
                "concession_category": r[2],
                "approval_status": r[3],
                "discount_type": r[4],
                "concession_count": int(r[5]),
                "distinct_student_count": int(r[6]),
                "total_fixed_configured": self._d(r[7]),
            }
            for r in cur.fetchall()
        ]

    def _report_invoice_status_summary(
        self, cur, school_id: str, *, academic_year_id: str | None, status: str | None, limit: int, offset: int
    ) -> list[dict[str, Any]]:
        clauses = ["fi.school_id = %s"]
        params: list[Any] = [school_id]
        if academic_year_id:
            clauses.append("fi.academic_year_id = %s")
            params.append(academic_year_id)
        if status:
            clauses.append("fi.status = %s")
            params.append(status)
        params.extend([limit, offset])
        cur.execute(
            f"""
            SELECT fi.academic_year_id::text, ay.year_code, fi.status,
                   COUNT(fi.id),
                   COALESCE(SUM(fi.subtotal_amount), 0.00),
                   COALESCE(SUM(fi.discount_amount), 0.00),
                   COALESCE(SUM(fi.fine_amount), 0.00),
                   COALESCE(SUM(fi.total_amount), 0.00),
                   COALESCE(SUM(fi.paid_amount), 0.00),
                   COALESCE(SUM(CASE WHEN fi.status = 'VOID' THEN 0.00 ELSE (fi.total_amount - fi.paid_amount - fi.adjusted_amount) END), 0.00)
            FROM fee_invoices fi
            JOIN academic_years ay ON ay.school_id = fi.school_id AND ay.id = fi.academic_year_id
            WHERE {' AND '.join(clauses)}
            GROUP BY fi.academic_year_id, ay.year_code, fi.status
            ORDER BY ay.year_code DESC, fi.status ASC
            LIMIT %s OFFSET %s;
            """,
            tuple(params),
        )
        return [
            {
                "academic_year_id": r[0],
                "academic_year_code": r[1],
                "status": r[2],
                "invoice_count": int(r[3]),
                "gross_amount": self._d(r[4]),
                "discount_amount": self._d(r[5]),
                "fine_amount": self._d(r[6]),
                "total_amount": self._d(r[7]),
                "paid_amount": self._d(r[8]),
                "outstanding_amount": self._d(r[9]),
            }
            for r in cur.fetchall()
        ]
