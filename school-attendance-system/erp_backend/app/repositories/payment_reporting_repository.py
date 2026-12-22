"""School-scoped repository for Step 9G collection reports and cashier daily closings."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.repositories.base import BaseRepository
from app.services.billing_math import ZERO, money_str, to_money
from app.utils.timezone import DEFAULT_SCHOOL_TIMEZONE

_RECOGNITION_DATE_SQL = (
    "CASE WHEN p.payment_mode = 'CHEQUE' "
    "THEN COALESCE(p.cleared_date, (p.cleared_at AT TIME ZONE 'Asia/Kolkata')::date) "
    "ELSE (p.paid_at AT TIME ZONE 'Asia/Kolkata')::date END"
)

_CONFIRMED_PAYMENT_FILTER_SQL = (
    "p.status IN ('COMPLETED', 'PARTIALLY_REFUNDED', 'REFUNDED', 'REVERSED', 'BOUNCED') "
    "AND NOT (p.payment_mode = 'CHEQUE' AND p.cleared_at IS NULL AND p.cleared_date IS NULL)"
)

_BOUNCED_POST_CLEAR_DATE_SQL = (
    "COALESCE(p.bounced_date, (p.bounced_at AT TIME ZONE 'Asia/Kolkata')::date)"
)

_ACTIVE_CLASS_LATERAL_SQL = """
    LEFT JOIN LATERAL (
        SELECT se_cur.class_id, c_cur.class_code, c_cur.name AS class_name
        FROM student_enrollments se_cur
        JOIN classes c_cur
          ON c_cur.school_id = se_cur.school_id
         AND c_cur.id = se_cur.class_id
        WHERE se_cur.school_id = st_ref.school_id
          AND se_cur.student_id = st_ref.id
          AND se_cur.enrollment_status = 'ACTIVE'
        ORDER BY se_cur.created_at DESC, se_cur.id DESC
        LIMIT 1
    ) cls_cur ON TRUE
"""


@dataclass(frozen=True)
class CashierClosingRow:
    """Persistent row representation from cashier_daily_closings."""

    id: str
    school_id: str
    closing_no: str
    cashier_id: str
    cashier_role: str
    cashier_code: str | None
    cashier_name: str | None
    business_date: date
    opening_cash_amount: Decimal | None
    confirmed_cash_collections: Decimal
    cash_refunds_outflow: Decimal
    authorized_cash_corrections: Decimal
    correction_reason: str | None
    correction_authorized_by: str | None
    correction_authorized_by_name: str | None
    expected_closing_cash: Decimal | None
    actual_counted_cash: Decimal
    difference_amount: Decimal | None
    non_cash_summary_snapshot: dict[str, Any]
    status: str
    closing_remarks: str | None
    closed_at: datetime
    approved_by: str | None
    approved_by_name: str | None
    approved_by_code: str | None
    approved_at: datetime | None
    approval_remarks: str | None
    idempotency_key: str | None
    created_at: datetime
    updated_at: datetime


class PaymentReportingRepository(BaseRepository):
    """Database queries for Step 9G collection reports and cashier daily closings."""

    def __init__(self, default_timezone: str = DEFAULT_SCHOOL_TIMEZONE) -> None:
        self.default_timezone = default_timezone

    # -----------------------------------------------------------------------
    # Shared helpers for slice-accurate report SQL
    # -----------------------------------------------------------------------

    @staticmethod
    def _build_collection_header_filters(
        *,
        school_id: str,
        cashier_actor_id: str | None,
        filter_cashier_id: str | None,
        from_date: date | None,
        to_date: date | None,
    ) -> tuple[str, list[Any]]:
        clauses = ["p.school_id = %s", _CONFIRMED_PAYMENT_FILTER_SQL]
        params: list[Any] = [school_id]
        if cashier_actor_id is not None:
            clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            params.append(cashier_actor_id)
        elif filter_cashier_id is not None:
            clauses.append("p.collected_by = %s")
            params.append(filter_cashier_id)
        if from_date is not None:
            clauses.append(f"{_RECOGNITION_DATE_SQL} >= %s")
            params.append(from_date)
        if to_date is not None:
            clauses.append(f"{_RECOGNITION_DATE_SQL} <= %s")
            params.append(to_date)
        return " AND ".join(clauses), params

    # -----------------------------------------------------------------------
    # 5. Step 14.4G.19 Session-wise & Month-wise Fee Dashboard Aggregation
    # -----------------------------------------------------------------------

    def get_fee_dashboard_context(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str | None = None,
    ) -> dict[str, Any]:
        """Return school timezone, active/available academic sessions & selected session row."""
        tz_row = self.fetch_one(
            cur,
            "SELECT COALESCE(timezone, 'Asia/Kolkata') FROM school_settings WHERE school_id = %s LIMIT 1;",
            (school_id,),
        )
        tz_name = str(tz_row[0]).strip() if tz_row and tz_row[0] else "Asia/Kolkata"

        sess_rows = self.fetch_all(
            cur,
            """
            SELECT id::text, year_code, name, start_date, end_date, status, is_current
            FROM academic_years
            WHERE school_id = %s
            ORDER BY CASE status WHEN 'ACTIVE' THEN 0 WHEN 'UPCOMING' THEN 1 ELSE 2 END,
                     start_date DESC, created_at DESC;
            """,
            (school_id,),
        )
        sessions = [
            {
                "id": r[0],
                "year_code": r[1],
                "name": r[2],
                "start_date": r[3],
                "end_date": r[4],
                "status": r[5],
                "is_current": bool(r[6]),
            }
            for r in sess_rows
        ]
        selected = None
        if academic_year_id is not None:
            selected = next((s for s in sessions if s["id"] == academic_year_id), None)
            if selected is None:
                return {"timezone": tz_name, "sessions": sessions, "selected_session": None, "session_not_found": True}
        elif sessions:
            selected = next((s for s in sessions if s["is_current"] or s["status"] == "ACTIVE"), sessions[0])
        return {
            "timezone": tz_name,
            "sessions": sessions,
            "selected_session": selected,
            "session_not_found": False,
        }

    def query_fee_dashboard_data(
        self,
        cur,
        *,
        school_id: str,
        tz_name: str,
        academic_year_id: str | None,
        cashier_actor_id: str | None,
        tx_from_date: date | None,
        tx_to_date: date | None,
        trend_from_date: date | None,
        trend_to_date: date | None,
        period_month_code: str | None,
        include_portfolio: bool,
    ) -> dict[str, Any]:
        """Execute bounded scoped SQL aggregations for the Fee Dashboard."""
        tz_safe = tz_name or "Asia/Kolkata"
        rec_date_sql = (
            f"CASE WHEN p.payment_mode = 'CHEQUE' "
            f"THEN COALESCE(p.cleared_date, (p.cleared_at AT TIME ZONE %s)::date) "
            f"ELSE (p.paid_at AT TIME ZONE %s)::date END"
        )
        bnc_date_sql = f"COALESCE(p.bounced_date, (p.bounced_at AT TIME ZONE %s)::date)"

        # 1. Valid non-void invoices for demand, outstanding classification & monthly demand/settled chart
        invoice_rows: list[tuple[Any, ...]] = []
        avail_adv_total = ZERO
        if include_portfolio:
            inv_clauses = ["fi.school_id = %s", "fi.status IN ('ISSUED', 'PARTIAL', 'OVERDUE', 'PAID')"]
            inv_params: list[Any] = [school_id]
            if academic_year_id is not None:
                inv_clauses.append("fi.academic_year_id = %s")
                inv_params.append(academic_year_id)
            invoice_rows = self.fetch_all(
                cur,
                f"""
                SELECT fi.id::text,
                       fi.student_id::text,
                       fi.academic_year_id::text,
                       ay.start_date,
                       ay.end_date,
                       ay.status,
                       fi.billing_period,
                       COALESCE(bp.period_type, bp_code.period_type),
                       COALESCE(bp.start_date, bp_code.start_date),
                       COALESCE(bp.end_date, bp_code.end_date),
                       fi.issue_date,
                       fi.due_date,
                       fi.subtotal_amount,
                       fi.discount_amount,
                       fi.fine_amount,
                       fi.total_amount,
                       fi.paid_amount,
                       fi.adjusted_amount,
                       fi.status
                FROM fee_invoices fi
                JOIN academic_years ay
                  ON ay.school_id = fi.school_id AND ay.id = fi.academic_year_id
                LEFT JOIN billing_periods bp
                  ON bp.school_id = fi.school_id AND bp.id = fi.billing_period_id
                LEFT JOIN billing_periods bp_code
                  ON fi.billing_period_id IS NULL
                 AND bp_code.school_id = fi.school_id
                 AND bp_code.academic_year_id = fi.academic_year_id
                 AND UPPER(bp_code.period_code) = UPPER(fi.billing_period)
                WHERE {' AND '.join(inv_clauses)};
                """,
                tuple(inv_params),
            )

            adv_clauses = [
                "sac.school_id = %s",
                "sac.status = 'AVAILABLE'",
                "(sac.original_amount - sac.utilized_amount - sac.refunded_amount - sac.reversed_amount) > 0",
            ]
            adv_params: list[Any] = [school_id]
            if academic_year_id is not None:
                adv_clauses.append("sac.academic_year_id = %s")
                adv_params.append(academic_year_id)
            adv_row = self.fetch_one(
                cur,
                f"""
                SELECT COALESCE(SUM(sac.original_amount - sac.utilized_amount - sac.refunded_amount - sac.reversed_amount), 0.00)
                FROM student_advance_credits sac
                WHERE {' AND '.join(adv_clauses)};
                """,
                tuple(adv_params),
            )
            avail_adv_total = to_money(adv_row[0]) if adv_row and adv_row[0] is not None else ZERO

        # 2. Payment collection slices (covers trend window; filtered in-service to tx_from..tx_to as well!)
        pay_clauses = ["p.school_id = %s", _CONFIRMED_PAYMENT_FILTER_SQL]
        pay_params: list[Any] = [tz_safe, tz_safe, school_id]
        if cashier_actor_id is not None:
            pay_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            pay_params.append(cashier_actor_id)
        if trend_from_date is not None:
            pay_clauses.append(f"{rec_date_sql} >= %s")
            pay_params.extend([tz_safe, tz_safe, trend_from_date])
        if trend_to_date is not None:
            pay_clauses.append(f"{rec_date_sql} <= %s")
            pay_params.extend([tz_safe, tz_safe, trend_to_date])

        slice_ay_clauses = ["1=1"]
        slice_ay_params: list[Any] = []
        if academic_year_id is not None:
            slice_ay_clauses.append("sl.ay_id = %s")
            slice_ay_params.append(academic_year_id)

        collection_slice_rows = self.fetch_all(
            cur,
            f"""
            WITH eligible_payments AS (
                SELECT p.id, p.school_id, p.payment_mode, p.advance_amount, p.advance_student_id,
                       p.academic_year_id,
                       {rec_date_sql} AS op_date
                FROM payments p
                WHERE {' AND '.join(pay_clauses)}
            ),
            raw_slices AS (
                SELECT ep.op_date, ep.id AS payment_id, r.id AS receipt_id, ep.payment_mode,
                       fi.academic_year_id AS ay_id,
                       COALESCE(TO_CHAR(COALESCE(bp.start_date, bp_code.start_date), 'YYYY-MM'), UPPER(fi.billing_period)) AS inv_period_ym,
                       pa.allocated_amount AS alloc_amt,
                       0.00::numeric(12,2) AS adv_amt
                FROM eligible_payments ep
                JOIN payment_allocations pa
                  ON pa.school_id = ep.school_id AND pa.payment_id = ep.id
                JOIN fee_invoices fi
                  ON fi.school_id = pa.school_id AND fi.id = pa.invoice_id
                LEFT JOIN billing_periods bp
                  ON bp.school_id = fi.school_id AND bp.id = fi.billing_period_id
                LEFT JOIN billing_periods bp_code
                  ON fi.billing_period_id IS NULL
                 AND bp_code.school_id = fi.school_id
                 AND bp_code.academic_year_id = fi.academic_year_id
                 AND UPPER(bp_code.period_code) = UPPER(fi.billing_period)
                LEFT JOIN receipts r
                  ON r.school_id = ep.school_id AND r.payment_id = ep.id
                UNION ALL
                SELECT ep.op_date, ep.id AS payment_id, r.id AS receipt_id, ep.payment_mode,
                       COALESCE(sac.academic_year_id, ep.academic_year_id) AS ay_id,
                       NULL::text AS inv_period_ym,
                       0.00::numeric(12,2) AS alloc_amt,
                       ep.advance_amount AS adv_amt
                FROM eligible_payments ep
                LEFT JOIN student_advance_credits sac
                  ON sac.school_id = ep.school_id AND sac.source_payment_id = ep.id
                LEFT JOIN receipts r
                  ON r.school_id = ep.school_id AND r.payment_id = ep.id
                WHERE ep.advance_amount > 0
            )
            SELECT sl.op_date,
                   sl.payment_id::text,
                   sl.receipt_id::text,
                   sl.payment_mode,
                   sl.inv_period_ym,
                   COALESCE(SUM(sl.alloc_amt), 0.00),
                   COALESCE(SUM(sl.adv_amt), 0.00)
            FROM raw_slices sl
            WHERE {' AND '.join(slice_ay_clauses)}
            GROUP BY 1, 2, 3, 4, 5
            ORDER BY 1 ASC, 2 ASC;
            """,
            tuple([*pay_params, *slice_ay_params]),
        )

        # 2B. Separate check for all payments ever allocated to the selected billing month (even if paid in another month!)
        allocated_to_period_total = ZERO
        if period_month_code:
            per_clauses = ["p.school_id = %s", _CONFIRMED_PAYMENT_FILTER_SQL]
            per_params: list[Any] = [school_id]
            if cashier_actor_id is not None:
                per_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
                per_params.append(cashier_actor_id)
            if academic_year_id is not None:
                per_clauses.append("fi.academic_year_id = %s")
                per_params.append(academic_year_id)
            per_clauses.append(
                "(COALESCE(TO_CHAR(COALESCE(bp.start_date, bp_code.start_date), 'YYYY-MM'), UPPER(fi.billing_period)) = UPPER(%s))"
            )
            per_params.append(period_month_code)
            per_row = self.fetch_one(
                cur,
                f"""
                SELECT COALESCE(SUM(pa.allocated_amount), 0.00)
                FROM payment_allocations pa
                JOIN payments p
                  ON p.school_id = pa.school_id AND p.id = pa.payment_id
                JOIN fee_invoices fi
                  ON fi.school_id = pa.school_id AND fi.id = pa.invoice_id
                LEFT JOIN billing_periods bp
                  ON bp.school_id = fi.school_id AND bp.id = fi.billing_period_id
                LEFT JOIN billing_periods bp_code
                  ON fi.billing_period_id IS NULL
                 AND bp_code.school_id = fi.school_id
                 AND bp_code.academic_year_id = fi.academic_year_id
                 AND UPPER(bp_code.period_code) = UPPER(fi.billing_period)
                WHERE {' AND '.join(per_clauses)};
                """,
                tuple(per_params),
            )
            allocated_to_period_total = to_money(per_row[0]) if per_row and per_row[0] is not None else ZERO

        # 3. Refunds in trend window
        rf_clauses = ["rf.school_id = %s", "rf.status = 'PROCESSED'"]
        rf_params: list[Any] = [tz_safe, school_id]
        if cashier_actor_id is not None:
            rf_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            rf_params.append(cashier_actor_id)
        if trend_from_date is not None:
            rf_clauses.append(f"(rf.processed_at AT TIME ZONE %s)::date >= %s")
            rf_params.extend([tz_safe, trend_from_date])
        if trend_to_date is not None:
            rf_clauses.append(f"(rf.processed_at AT TIME ZONE %s)::date <= %s")
            rf_params.extend([tz_safe, trend_to_date])
        if academic_year_id is not None:
            rf_clauses.append("COALESCE(fi.academic_year_id, sac.academic_year_id, p.academic_year_id) = %s")
            rf_params.append(academic_year_id)

        refund_rows = self.fetch_all(
            cur,
            f"""
            SELECT (rf.processed_at AT TIME ZONE %s)::date AS op_date,
                   p.payment_mode,
                   COUNT(rf.id),
                   COALESCE(SUM(rf.amount), 0.00)
            FROM refunds rf
            JOIN payments p
              ON p.school_id = rf.school_id AND p.id = rf.payment_id
            LEFT JOIN fee_invoices fi
              ON fi.school_id = rf.school_id AND fi.id = rf.invoice_id
            LEFT JOIN student_advance_credits sac
              ON sac.school_id = p.school_id AND sac.source_payment_id = p.id AND rf.invoice_id IS NULL
            WHERE {' AND '.join(rf_clauses)}
            GROUP BY 1, 2
            ORDER BY 1 ASC;
            """,
            tuple(rf_params),
        )

        # 4. Reversals & post-clearance bounces in trend window
        rev_dt_sql = f"CASE WHEN p.status = 'REVERSED' THEN (p.reversed_at AT TIME ZONE %s)::date ELSE {bnc_date_sql} END"
        rev_clauses = [
            "p.school_id = %s",
            "(p.status = 'REVERSED' OR (p.status = 'BOUNCED' AND (p.cleared_at IS NOT NULL OR p.cleared_date IS NOT NULL)))",
        ]
        rev_params: list[Any] = [tz_safe, tz_safe, school_id]
        if cashier_actor_id is not None:
            rev_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            rev_params.append(cashier_actor_id)
        if trend_from_date is not None:
            rev_clauses.append(f"{rev_dt_sql} >= %s")
            rev_params.extend([tz_safe, tz_safe, trend_from_date])
        if trend_to_date is not None:
            rev_clauses.append(f"{rev_dt_sql} <= %s")
            rev_params.extend([tz_safe, tz_safe, trend_to_date])

        rev_slice_clauses = ["1=1"]
        rev_slice_params: list[Any] = []
        if academic_year_id is not None:
            rev_slice_clauses.append("sl.ay_id = %s")
            rev_slice_params.append(academic_year_id)

        reversal_rows = self.fetch_all(
            cur,
            f"""
            WITH rev_payments AS (
                SELECT p.id, p.school_id, p.status, p.payment_mode, p.advance_amount, p.academic_year_id,
                       {rev_dt_sql} AS op_date
                FROM payments p
                WHERE {' AND '.join(rev_clauses)}
            ),
            raw_rev AS (
                SELECT rp.op_date, rp.status, rp.payment_mode, fi.academic_year_id AS ay_id, pa.allocated_amount AS amt
                FROM rev_payments rp
                JOIN payment_allocations pa
                  ON pa.school_id = rp.school_id AND pa.payment_id = rp.id
                JOIN fee_invoices fi
                  ON fi.school_id = pa.school_id AND fi.id = pa.invoice_id
                UNION ALL
                SELECT rp.op_date, rp.status, rp.payment_mode, COALESCE(sac.academic_year_id, rp.academic_year_id) AS ay_id, rp.advance_amount AS amt
                FROM rev_payments rp
                LEFT JOIN student_advance_credits sac
                  ON sac.school_id = rp.school_id AND sac.source_payment_id = rp.id
                WHERE rp.advance_amount > 0
            )
            SELECT sl.op_date, sl.status, sl.payment_mode, COALESCE(SUM(sl.amt), 0.00)
            FROM raw_rev sl
            WHERE {' AND '.join(rev_slice_clauses)}
            GROUP BY 1, 2, 3
            ORDER BY 1 ASC;
            """,
            tuple([*rev_params, *rev_slice_params]),
        )

        # 5. Pending cheques (current stock, excluding clearance)
        pc_clauses = ["p.school_id = %s", "p.payment_mode = 'CHEQUE'", "p.status = 'PENDING'"]
        pc_params: list[Any] = [school_id]
        if cashier_actor_id is not None:
            pc_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            pc_params.append(cashier_actor_id)
        if academic_year_id is not None:
            pc_clauses.append("p.academic_year_id = %s")
            pc_params.append(academic_year_id)
        pc_row = self.fetch_one(
            cur,
            f"SELECT COUNT(p.id), COALESCE(SUM(p.total_amount), 0.00) FROM payments p WHERE {' AND '.join(pc_clauses)};",
            tuple(pc_params),
        )
        pending_cheque_count = int(pc_row[0]) if pc_row else 0
        pending_cheque_amount = to_money(pc_row[1]) if pc_row and pc_row[1] is not None else ZERO

        # 6. Recent collections matching selected transaction date & session scope
        rec_clauses = ["p.school_id = %s"]
        rec_params: list[Any] = [tz_safe, tz_safe, school_id]
        if cashier_actor_id is not None:
            rec_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            rec_params.append(cashier_actor_id)
        if tx_from_date is not None:
            rec_clauses.append(f"COALESCE({rec_date_sql}, (p.paid_at AT TIME ZONE %s)::date) >= %s")
            rec_params.extend([tz_safe, tz_safe, tz_safe, tx_from_date])
        if tx_to_date is not None:
            rec_clauses.append(f"COALESCE({rec_date_sql}, (p.paid_at AT TIME ZONE %s)::date) <= %s")
            rec_params.extend([tz_safe, tz_safe, tz_safe, tx_to_date])
        if academic_year_id is not None:
            rec_clauses.append(
                "(p.academic_year_id = %s OR EXISTS (SELECT 1 FROM payment_allocations pa2 JOIN fee_invoices fi2 ON fi2.school_id = pa2.school_id AND fi2.id = pa2.invoice_id WHERE pa2.school_id = p.school_id AND pa2.payment_id = p.id AND fi2.academic_year_id = %s))"
            )
            rec_params.extend([academic_year_id, academic_year_id])

        recent_rows = self.fetch_all(
            cur,
            f"""
            SELECT p.id::text,
                   r.id::text,
                   r.receipt_no,
                   p.payment_no,
                   p.paid_at,
                   {rec_date_sql} AS op_date,
                   p.payer_name,
                   p.primary_student_id::text,
                   COALESCE(st.full_name, ast.full_name) AS student_name,
                   p.payment_mode,
                   p.total_amount,
                   p.is_family_payment,
                   (p.allocated_amount = 0 AND p.advance_amount > 0) AS is_advance_only,
                   p.status
            FROM payments p
            LEFT JOIN receipts r
              ON r.school_id = p.school_id AND r.payment_id = p.id
            LEFT JOIN students st
              ON st.school_id = p.school_id AND st.id = p.primary_student_id
            LEFT JOIN students ast
              ON ast.school_id = p.school_id AND ast.id = p.advance_student_id
            WHERE {' AND '.join(rec_clauses)}
            ORDER BY p.paid_at DESC, p.id DESC
            LIMIT 10;
            """,
            tuple(rec_params),
        )

        return {
            "invoice_rows": invoice_rows,
            "available_advance_balance": avail_adv_total,
            "collection_slice_rows": collection_slice_rows,
            "allocated_to_period_total": allocated_to_period_total,
            "refund_rows": refund_rows,
            "reversal_rows": reversal_rows,
            "pending_cheque_count": pending_cheque_count,
            "pending_cheque_amount": pending_cheque_amount,
            "recent_rows": recent_rows,
        }

    @staticmethod
    def _build_refund_filters(
        *,
        school_id: str,
        cashier_actor_id: str | None,
        filter_cashier_id: str | None,
        from_date: date | None,
        to_date: date | None,
        academic_year_id: str | None = None,
        class_id: str | None = None,
        student_id: str | None = None,
    ) -> tuple[str, list[Any]]:
        clauses = ["rf.school_id = %s", "rf.status = 'PROCESSED'"]
        params: list[Any] = [school_id]
        if cashier_actor_id is not None:
            clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            params.append(cashier_actor_id)
        elif filter_cashier_id is not None:
            clauses.append("p.collected_by = %s")
            params.append(filter_cashier_id)
        if from_date is not None:
            clauses.append("(rf.processed_at AT TIME ZONE 'Asia/Kolkata')::date >= %s")
            params.append(from_date)
        if to_date is not None:
            clauses.append("(rf.processed_at AT TIME ZONE 'Asia/Kolkata')::date <= %s")
            params.append(to_date)
        if academic_year_id is not None:
            clauses.append("COALESCE(fi.academic_year_id, sac.academic_year_id, p.academic_year_id) = %s")
            params.append(academic_year_id)
        if class_id is not None:
            clauses.append("COALESCE(se_inv.class_id, cls_cur.class_id) = %s")
            params.append(class_id)
        if student_id is not None:
            clauses.append("rf.student_id = %s")
            params.append(student_id)
        return " AND ".join(clauses), params

    # -----------------------------------------------------------------------
    # 5. Step 14.4G.19 Session-wise & Month-wise Fee Dashboard Aggregation
    # -----------------------------------------------------------------------

    def get_fee_dashboard_context(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str | None = None,
    ) -> dict[str, Any]:
        """Return school timezone, active/available academic sessions & selected session row."""
        tz_row = self.fetch_one(
            cur,
            "SELECT COALESCE(timezone, 'Asia/Kolkata') FROM school_settings WHERE school_id = %s LIMIT 1;",
            (school_id,),
        )
        tz_name = str(tz_row[0]).strip() if tz_row and tz_row[0] else "Asia/Kolkata"

        sess_rows = self.fetch_all(
            cur,
            """
            SELECT id::text, year_code, name, start_date, end_date, status, is_current
            FROM academic_years
            WHERE school_id = %s
            ORDER BY CASE status WHEN 'ACTIVE' THEN 0 WHEN 'UPCOMING' THEN 1 ELSE 2 END,
                     start_date DESC, created_at DESC;
            """,
            (school_id,),
        )
        sessions = [
            {
                "id": r[0],
                "year_code": r[1],
                "name": r[2],
                "start_date": r[3],
                "end_date": r[4],
                "status": r[5],
                "is_current": bool(r[6]),
            }
            for r in sess_rows
        ]
        selected = None
        if academic_year_id is not None:
            selected = next((s for s in sessions if s["id"] == academic_year_id), None)
            if selected is None:
                return {"timezone": tz_name, "sessions": sessions, "selected_session": None, "session_not_found": True}
        elif sessions:
            selected = next((s for s in sessions if s["is_current"] or s["status"] == "ACTIVE"), sessions[0])
        return {
            "timezone": tz_name,
            "sessions": sessions,
            "selected_session": selected,
            "session_not_found": False,
        }

    def query_fee_dashboard_data(
        self,
        cur,
        *,
        school_id: str,
        tz_name: str,
        academic_year_id: str | None,
        cashier_actor_id: str | None,
        tx_from_date: date | None,
        tx_to_date: date | None,
        trend_from_date: date | None,
        trend_to_date: date | None,
        period_month_code: str | None,
        include_portfolio: bool,
    ) -> dict[str, Any]:
        """Execute bounded scoped SQL aggregations for the Fee Dashboard."""
        tz_safe = tz_name or "Asia/Kolkata"
        rec_date_sql = (
            f"CASE WHEN p.payment_mode = 'CHEQUE' "
            f"THEN COALESCE(p.cleared_date, (p.cleared_at AT TIME ZONE %s)::date) "
            f"ELSE (p.paid_at AT TIME ZONE %s)::date END"
        )
        bnc_date_sql = f"COALESCE(p.bounced_date, (p.bounced_at AT TIME ZONE %s)::date)"

        # 1. Valid non-void invoices for demand, outstanding classification & monthly demand/settled chart
        invoice_rows: list[tuple[Any, ...]] = []
        avail_adv_total = ZERO
        if include_portfolio:
            inv_clauses = ["fi.school_id = %s", "fi.status IN ('ISSUED', 'PARTIAL', 'OVERDUE', 'PAID')"]
            inv_params: list[Any] = [school_id]
            if academic_year_id is not None:
                inv_clauses.append("fi.academic_year_id = %s")
                inv_params.append(academic_year_id)
            invoice_rows = self.fetch_all(
                cur,
                f"""
                SELECT fi.id::text,
                       fi.student_id::text,
                       fi.academic_year_id::text,
                       ay.start_date,
                       ay.end_date,
                       ay.status,
                       fi.billing_period,
                       COALESCE(bp.period_type, bp_code.period_type),
                       COALESCE(bp.start_date, bp_code.start_date),
                       COALESCE(bp.end_date, bp_code.end_date),
                       fi.issue_date,
                       fi.due_date,
                       fi.subtotal_amount,
                       fi.discount_amount,
                       fi.fine_amount,
                       fi.total_amount,
                       fi.paid_amount,
                       fi.adjusted_amount,
                       fi.status
                FROM fee_invoices fi
                JOIN academic_years ay
                  ON ay.school_id = fi.school_id AND ay.id = fi.academic_year_id
                LEFT JOIN billing_periods bp
                  ON bp.school_id = fi.school_id AND bp.id = fi.billing_period_id
                LEFT JOIN billing_periods bp_code
                  ON fi.billing_period_id IS NULL
                 AND bp_code.school_id = fi.school_id
                 AND bp_code.academic_year_id = fi.academic_year_id
                 AND UPPER(bp_code.period_code) = UPPER(fi.billing_period)
                WHERE {' AND '.join(inv_clauses)};
                """,
                tuple(inv_params),
            )

            adv_clauses = [
                "sac.school_id = %s",
                "sac.status = 'AVAILABLE'",
                "(sac.original_amount - sac.utilized_amount - sac.refunded_amount - sac.reversed_amount) > 0",
            ]
            adv_params: list[Any] = [school_id]
            if academic_year_id is not None:
                adv_clauses.append("sac.academic_year_id = %s")
                adv_params.append(academic_year_id)
            adv_row = self.fetch_one(
                cur,
                f"""
                SELECT COALESCE(SUM(sac.original_amount - sac.utilized_amount - sac.refunded_amount - sac.reversed_amount), 0.00)
                FROM student_advance_credits sac
                WHERE {' AND '.join(adv_clauses)};
                """,
                tuple(adv_params),
            )
            avail_adv_total = to_money(adv_row[0]) if adv_row and adv_row[0] is not None else ZERO

        # 2. Payment collection slices (covers trend window; filtered in-service to tx_from..tx_to as well!)
        pay_clauses = ["p.school_id = %s", _CONFIRMED_PAYMENT_FILTER_SQL]
        pay_params: list[Any] = [tz_safe, tz_safe, school_id]
        if cashier_actor_id is not None:
            pay_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            pay_params.append(cashier_actor_id)
        if trend_from_date is not None:
            pay_clauses.append(f"{rec_date_sql} >= %s")
            pay_params.extend([tz_safe, tz_safe, trend_from_date])
        if trend_to_date is not None:
            pay_clauses.append(f"{rec_date_sql} <= %s")
            pay_params.extend([tz_safe, tz_safe, trend_to_date])

        slice_ay_clauses = ["1=1"]
        slice_ay_params: list[Any] = []
        if academic_year_id is not None:
            slice_ay_clauses.append("sl.ay_id = %s")
            slice_ay_params.append(academic_year_id)

        collection_slice_rows = self.fetch_all(
            cur,
            f"""
            WITH eligible_payments AS (
                SELECT p.id, p.school_id, p.payment_mode, p.advance_amount, p.advance_student_id,
                       p.academic_year_id,
                       {rec_date_sql} AS op_date
                FROM payments p
                WHERE {' AND '.join(pay_clauses)}
            ),
            raw_slices AS (
                SELECT ep.op_date, ep.id AS payment_id, r.id AS receipt_id, ep.payment_mode,
                       fi.academic_year_id AS ay_id,
                       COALESCE(TO_CHAR(COALESCE(bp.start_date, bp_code.start_date), 'YYYY-MM'), UPPER(fi.billing_period)) AS inv_period_ym,
                       pa.allocated_amount AS alloc_amt,
                       0.00::numeric(12,2) AS adv_amt
                FROM eligible_payments ep
                JOIN payment_allocations pa
                  ON pa.school_id = ep.school_id AND pa.payment_id = ep.id
                JOIN fee_invoices fi
                  ON fi.school_id = pa.school_id AND fi.id = pa.invoice_id
                LEFT JOIN billing_periods bp
                  ON bp.school_id = fi.school_id AND bp.id = fi.billing_period_id
                LEFT JOIN billing_periods bp_code
                  ON fi.billing_period_id IS NULL
                 AND bp_code.school_id = fi.school_id
                 AND bp_code.academic_year_id = fi.academic_year_id
                 AND UPPER(bp_code.period_code) = UPPER(fi.billing_period)
                LEFT JOIN receipts r
                  ON r.school_id = ep.school_id AND r.payment_id = ep.id
                UNION ALL
                SELECT ep.op_date, ep.id AS payment_id, r.id AS receipt_id, ep.payment_mode,
                       COALESCE(sac.academic_year_id, ep.academic_year_id) AS ay_id,
                       NULL::text AS inv_period_ym,
                       0.00::numeric(12,2) AS alloc_amt,
                       ep.advance_amount AS adv_amt
                FROM eligible_payments ep
                LEFT JOIN student_advance_credits sac
                  ON sac.school_id = ep.school_id AND sac.source_payment_id = ep.id
                LEFT JOIN receipts r
                  ON r.school_id = ep.school_id AND r.payment_id = ep.id
                WHERE ep.advance_amount > 0
            )
            SELECT sl.op_date,
                   sl.payment_id::text,
                   sl.receipt_id::text,
                   sl.payment_mode,
                   sl.inv_period_ym,
                   COALESCE(SUM(sl.alloc_amt), 0.00),
                   COALESCE(SUM(sl.adv_amt), 0.00)
            FROM raw_slices sl
            WHERE {' AND '.join(slice_ay_clauses)}
            GROUP BY 1, 2, 3, 4, 5
            ORDER BY 1 ASC, 2 ASC;
            """,
            tuple([*pay_params, *slice_ay_params]),
        )

        # 2B. Separate check for all payments ever allocated to the selected billing month (even if paid in another month!)
        allocated_to_period_total = ZERO
        if period_month_code:
            per_clauses = ["p.school_id = %s", _CONFIRMED_PAYMENT_FILTER_SQL]
            per_params: list[Any] = [school_id]
            if cashier_actor_id is not None:
                per_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
                per_params.append(cashier_actor_id)
            if academic_year_id is not None:
                per_clauses.append("fi.academic_year_id = %s")
                per_params.append(academic_year_id)
            per_clauses.append(
                "(COALESCE(TO_CHAR(COALESCE(bp.start_date, bp_code.start_date), 'YYYY-MM'), UPPER(fi.billing_period)) = UPPER(%s))"
            )
            per_params.append(period_month_code)
            per_row = self.fetch_one(
                cur,
                f"""
                SELECT COALESCE(SUM(pa.allocated_amount), 0.00)
                FROM payment_allocations pa
                JOIN payments p
                  ON p.school_id = pa.school_id AND p.id = pa.payment_id
                JOIN fee_invoices fi
                  ON fi.school_id = pa.school_id AND fi.id = pa.invoice_id
                LEFT JOIN billing_periods bp
                  ON bp.school_id = fi.school_id AND bp.id = fi.billing_period_id
                LEFT JOIN billing_periods bp_code
                  ON fi.billing_period_id IS NULL
                 AND bp_code.school_id = fi.school_id
                 AND bp_code.academic_year_id = fi.academic_year_id
                 AND UPPER(bp_code.period_code) = UPPER(fi.billing_period)
                WHERE {' AND '.join(per_clauses)};
                """,
                tuple(per_params),
            )
            allocated_to_period_total = to_money(per_row[0]) if per_row and per_row[0] is not None else ZERO

        # 3. Refunds in trend window
        rf_clauses = ["rf.school_id = %s", "rf.status = 'PROCESSED'"]
        rf_params: list[Any] = [tz_safe, school_id]
        if cashier_actor_id is not None:
            rf_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            rf_params.append(cashier_actor_id)
        if trend_from_date is not None:
            rf_clauses.append(f"(rf.processed_at AT TIME ZONE %s)::date >= %s")
            rf_params.extend([tz_safe, trend_from_date])
        if trend_to_date is not None:
            rf_clauses.append(f"(rf.processed_at AT TIME ZONE %s)::date <= %s")
            rf_params.extend([tz_safe, trend_to_date])
        if academic_year_id is not None:
            rf_clauses.append("COALESCE(fi.academic_year_id, sac.academic_year_id, p.academic_year_id) = %s")
            rf_params.append(academic_year_id)

        refund_rows = self.fetch_all(
            cur,
            f"""
            SELECT (rf.processed_at AT TIME ZONE %s)::date AS op_date,
                   p.payment_mode,
                   COUNT(rf.id),
                   COALESCE(SUM(rf.amount), 0.00)
            FROM refunds rf
            JOIN payments p
              ON p.school_id = rf.school_id AND p.id = rf.payment_id
            LEFT JOIN fee_invoices fi
              ON fi.school_id = rf.school_id AND fi.id = rf.invoice_id
            LEFT JOIN student_advance_credits sac
              ON sac.school_id = p.school_id AND sac.source_payment_id = p.id AND rf.invoice_id IS NULL
            WHERE {' AND '.join(rf_clauses)}
            GROUP BY 1, 2
            ORDER BY 1 ASC;
            """,
            tuple(rf_params),
        )

        # 4. Reversals & post-clearance bounces in trend window
        rev_dt_sql = f"CASE WHEN p.status = 'REVERSED' THEN (p.reversed_at AT TIME ZONE %s)::date ELSE {bnc_date_sql} END"
        rev_clauses = [
            "p.school_id = %s",
            "(p.status = 'REVERSED' OR (p.status = 'BOUNCED' AND (p.cleared_at IS NOT NULL OR p.cleared_date IS NOT NULL)))",
        ]
        rev_params: list[Any] = [tz_safe, tz_safe, school_id]
        if cashier_actor_id is not None:
            rev_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            rev_params.append(cashier_actor_id)
        if trend_from_date is not None:
            rev_clauses.append(f"{rev_dt_sql} >= %s")
            rev_params.extend([tz_safe, tz_safe, trend_from_date])
        if trend_to_date is not None:
            rev_clauses.append(f"{rev_dt_sql} <= %s")
            rev_params.extend([tz_safe, tz_safe, trend_to_date])

        rev_slice_clauses = ["1=1"]
        rev_slice_params: list[Any] = []
        if academic_year_id is not None:
            rev_slice_clauses.append("sl.ay_id = %s")
            rev_slice_params.append(academic_year_id)

        reversal_rows = self.fetch_all(
            cur,
            f"""
            WITH rev_payments AS (
                SELECT p.id, p.school_id, p.status, p.payment_mode, p.advance_amount, p.academic_year_id,
                       {rev_dt_sql} AS op_date
                FROM payments p
                WHERE {' AND '.join(rev_clauses)}
            ),
            raw_rev AS (
                SELECT rp.op_date, rp.status, rp.payment_mode, fi.academic_year_id AS ay_id, pa.allocated_amount AS amt
                FROM rev_payments rp
                JOIN payment_allocations pa
                  ON pa.school_id = rp.school_id AND pa.payment_id = rp.id
                JOIN fee_invoices fi
                  ON fi.school_id = pa.school_id AND fi.id = pa.invoice_id
                UNION ALL
                SELECT rp.op_date, rp.status, rp.payment_mode, COALESCE(sac.academic_year_id, rp.academic_year_id) AS ay_id, rp.advance_amount AS amt
                FROM rev_payments rp
                LEFT JOIN student_advance_credits sac
                  ON sac.school_id = rp.school_id AND sac.source_payment_id = rp.id
                WHERE rp.advance_amount > 0
            )
            SELECT sl.op_date, sl.status, sl.payment_mode, COALESCE(SUM(sl.amt), 0.00)
            FROM raw_rev sl
            WHERE {' AND '.join(rev_slice_clauses)}
            GROUP BY 1, 2, 3
            ORDER BY 1 ASC;
            """,
            tuple([*rev_params, *rev_slice_params]),
        )

        # 5. Pending cheques (current stock, excluding clearance)
        pc_clauses = ["p.school_id = %s", "p.payment_mode = 'CHEQUE'", "p.status = 'PENDING'"]
        pc_params: list[Any] = [school_id]
        if cashier_actor_id is not None:
            pc_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            pc_params.append(cashier_actor_id)
        if academic_year_id is not None:
            pc_clauses.append("p.academic_year_id = %s")
            pc_params.append(academic_year_id)
        pc_row = self.fetch_one(
            cur,
            f"SELECT COUNT(p.id), COALESCE(SUM(p.total_amount), 0.00) FROM payments p WHERE {' AND '.join(pc_clauses)};",
            tuple(pc_params),
        )
        pending_cheque_count = int(pc_row[0]) if pc_row else 0
        pending_cheque_amount = to_money(pc_row[1]) if pc_row and pc_row[1] is not None else ZERO

        # 6. Recent collections matching selected transaction date & session scope
        rec_clauses = ["p.school_id = %s"]
        rec_params: list[Any] = [tz_safe, tz_safe, school_id]
        if cashier_actor_id is not None:
            rec_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            rec_params.append(cashier_actor_id)
        if tx_from_date is not None:
            rec_clauses.append(f"COALESCE({rec_date_sql}, (p.paid_at AT TIME ZONE %s)::date) >= %s")
            rec_params.extend([tz_safe, tz_safe, tz_safe, tx_from_date])
        if tx_to_date is not None:
            rec_clauses.append(f"COALESCE({rec_date_sql}, (p.paid_at AT TIME ZONE %s)::date) <= %s")
            rec_params.extend([tz_safe, tz_safe, tz_safe, tx_to_date])
        if academic_year_id is not None:
            rec_clauses.append(
                "(p.academic_year_id = %s OR EXISTS (SELECT 1 FROM payment_allocations pa2 JOIN fee_invoices fi2 ON fi2.school_id = pa2.school_id AND fi2.id = pa2.invoice_id WHERE pa2.school_id = p.school_id AND pa2.payment_id = p.id AND fi2.academic_year_id = %s))"
            )
            rec_params.extend([academic_year_id, academic_year_id])

        recent_rows = self.fetch_all(
            cur,
            f"""
            SELECT p.id::text,
                   r.id::text,
                   r.receipt_no,
                   p.payment_no,
                   p.paid_at,
                   {rec_date_sql} AS op_date,
                   p.payer_name,
                   p.primary_student_id::text,
                   COALESCE(st.full_name, ast.full_name) AS student_name,
                   p.payment_mode,
                   p.total_amount,
                   p.is_family_payment,
                   (p.allocated_amount = 0 AND p.advance_amount > 0) AS is_advance_only,
                   p.status
            FROM payments p
            LEFT JOIN receipts r
              ON r.school_id = p.school_id AND r.payment_id = p.id
            LEFT JOIN students st
              ON st.school_id = p.school_id AND st.id = p.primary_student_id
            LEFT JOIN students ast
              ON ast.school_id = p.school_id AND ast.id = p.advance_student_id
            WHERE {' AND '.join(rec_clauses)}
            ORDER BY p.paid_at DESC, p.id DESC
            LIMIT 10;
            """,
            tuple(rec_params),
        )

        return {
            "invoice_rows": invoice_rows,
            "available_advance_balance": avail_adv_total,
            "collection_slice_rows": collection_slice_rows,
            "allocated_to_period_total": allocated_to_period_total,
            "refund_rows": refund_rows,
            "reversal_rows": reversal_rows,
            "pending_cheque_count": pending_cheque_count,
            "pending_cheque_amount": pending_cheque_amount,
            "recent_rows": recent_rows,
        }

    # -----------------------------------------------------------------------
    # 1. Daily / Date-Range, Cashier-Wise, Mode-Wise Reports
    # -----------------------------------------------------------------------

    def query_daily_or_range_collections(
        self,
        cur,
        *,
        school_id: str,
        cashier_actor_id: str | None,
        filter_cashier_id: str | None,
        from_date: date | None,
        to_date: date | None,
        academic_year_id: str | None,
        class_id: str | None,
    ) -> dict[str, Any]:
        """Compute daily buckets & aggregate totals without double-counting family/advance/reversed items."""
        # Use slice-based SQL when academic_year_id or class_id is requested so sibling allocations never leak across classes/years
        slice_rows = self._query_student_attributed_flows(
            cur,
            school_id=school_id,
            cashier_actor_id=cashier_actor_id,
            filter_cashier_id=filter_cashier_id,
            from_date=from_date,
            to_date=to_date,
            academic_year_id=academic_year_id,
            class_id=class_id,
            student_id=None,
            include_header_payment_metrics=(academic_year_id is None and class_id is None),
        )
        return slice_rows

    def _query_student_attributed_flows(
        self,
        cur,
        *,
        school_id: str,
        cashier_actor_id: str | None,
        filter_cashier_id: str | None,
        from_date: date | None,
        to_date: date | None,
        academic_year_id: str | None,
        class_id: str | None,
        student_id: str | None,
        include_header_payment_metrics: bool,
    ) -> dict[str, Any]:
        """Execute read-only SQL queries returning gross, refunds, reversals, bounces & pending cheques."""
        # 1. Gross payments (header-level when unfiltered by class/session, slice-level otherwise)
        if include_header_payment_metrics and student_id is None:
            where_pay, p_params = self._build_collection_header_filters(
                school_id=school_id,
                cashier_actor_id=cashier_actor_id,
                filter_cashier_id=filter_cashier_id,
                from_date=from_date,
                to_date=to_date,
            )
            gross_rows = self.fetch_all(
                cur,
                f"""
                SELECT {_RECOGNITION_DATE_SQL} AS op_date,
                       p.collected_by::text,
                       p.collected_by_role,
                       COALESCE(eu.full_name, sr.full_name) AS collector_name,
                       COALESCE(eu.user_code, sr.staff_code) AS collector_code,
                       p.payment_mode,
                       COUNT(p.id),
                       COALESCE(SUM(p.total_amount), 0.00)
                FROM payments p
                LEFT JOIN erp_users eu
                  ON eu.school_id = p.school_id AND eu.id = p.collected_by AND p.collected_by_role = 'CASHIER'
                LEFT JOIN staff_registry sr
                  ON sr.school_id = p.school_id AND sr.id = p.collected_by AND p.collected_by_role <> 'CASHIER'
                WHERE {where_pay}
                GROUP BY 1, 2, 3, 4, 5, 6
                ORDER BY 1 DESC, 2 ASC, 6 ASC;
                """,
                tuple(p_params),
            )
        else:
            # Slice query: payment_allocations + unallocated advance slice per (payment, student, year, class)
            where_pay, p_params = self._build_collection_header_filters(
                school_id=school_id,
                cashier_actor_id=cashier_actor_id,
                filter_cashier_id=filter_cashier_id,
                from_date=from_date,
                to_date=to_date,
            )
            slice_clauses = ["1=1"]
            slice_params: list[Any] = []
            if academic_year_id is not None:
                slice_clauses.append("sl.ay_id = %s")
                slice_params.append(academic_year_id)
            if class_id is not None:
                slice_clauses.append("sl.cls_id = %s")
                slice_params.append(class_id)
            if student_id is not None:
                slice_clauses.append("sl.student_id = %s")
                slice_params.append(student_id)
            slice_where = " AND ".join(slice_clauses)
            gross_rows = self.fetch_all(
                cur,
                f"""
                WITH eligible_payments AS (
                    SELECT p.id, p.school_id, p.collected_by, p.collected_by_role,
                           p.payment_mode, p.advance_student_id, p.advance_amount,
                           p.academic_year_id,
                           {_RECOGNITION_DATE_SQL} AS op_date
                    FROM payments p
                    WHERE {where_pay}
                ),
                raw_slices AS (
                    SELECT ep.op_date, ep.id AS payment_id, ep.collected_by, ep.collected_by_role, ep.payment_mode,
                           pa.student_id, fi.academic_year_id AS ay_id, se_inv.class_id AS cls_id,
                           pa.allocated_amount AS alloc_amt, 0.00::numeric(12,2) AS adv_amt
                    FROM eligible_payments ep
                    JOIN payment_allocations pa
                      ON pa.school_id = ep.school_id AND pa.payment_id = ep.id
                    JOIN fee_invoices fi
                      ON fi.school_id = pa.school_id AND fi.id = pa.invoice_id
                    LEFT JOIN student_enrollments se_inv
                      ON se_inv.school_id = fi.school_id AND se_inv.id = fi.enrollment_id
                    UNION ALL
                    SELECT ep.op_date, ep.id AS payment_id, ep.collected_by, ep.collected_by_role, ep.payment_mode,
                           ep.advance_student_id AS student_id,
                           COALESCE(sac.academic_year_id, ep.academic_year_id) AS ay_id,
                           cls_cur.class_id AS cls_id,
                           0.00::numeric(12,2) AS alloc_amt, ep.advance_amount AS adv_amt
                    FROM eligible_payments ep
                    LEFT JOIN student_advance_credits sac
                      ON sac.school_id = ep.school_id AND sac.source_payment_id = ep.id
                    JOIN students st_ref
                      ON st_ref.school_id = ep.school_id AND st_ref.id = ep.advance_student_id
                    {_ACTIVE_CLASS_LATERAL_SQL}
                    WHERE ep.advance_amount > 0 AND ep.advance_student_id IS NOT NULL
                )
                SELECT sl.op_date,
                       sl.collected_by::text,
                       sl.collected_by_role,
                       COALESCE(eu.full_name, sr.full_name) AS collector_name,
                       COALESCE(eu.user_code, sr.staff_code) AS collector_code,
                       sl.payment_mode,
                       COUNT(DISTINCT sl.payment_id),
                       COALESCE(SUM(sl.alloc_amt + sl.adv_amt), 0.00),
                       sl.student_id::text,
                       st.student_code,
                       st.admission_no,
                       st.full_name,
                       COALESCE(sl.cls_id, cls_cur.class_id)::text,
                       COALESCE(c_sl.class_code, cls_cur.class_code),
                       COALESCE(c_sl.name, cls_cur.class_name),
                       COALESCE(SUM(sl.alloc_amt), 0.00),
                       COALESCE(SUM(sl.adv_amt), 0.00)
                FROM raw_slices sl
                JOIN students st_ref
                  ON st_ref.school_id = %s AND st_ref.id = sl.student_id
                JOIN students st
                  ON st.school_id = %s AND st.id = sl.student_id
                {_ACTIVE_CLASS_LATERAL_SQL}
                LEFT JOIN classes c_sl
                  ON c_sl.school_id = %s AND c_sl.id = sl.cls_id
                LEFT JOIN erp_users eu
                  ON eu.school_id = %s AND eu.id = sl.collected_by AND sl.collected_by_role = 'CASHIER'
                LEFT JOIN staff_registry sr
                  ON sr.school_id = %s AND sr.id = sl.collected_by AND sl.collected_by_role <> 'CASHIER'
                WHERE {slice_where}
                GROUP BY 1, 2, 3, 4, 5, 6, 9, 10, 11, 12, 13, 14, 15
                ORDER BY 1 DESC, 9 ASC;
                """,
                tuple([*p_params, school_id, school_id, school_id, school_id, school_id, *slice_params]),
            )

        # 2. Processed refunds attributed on rf.processed_at date
        where_rf, rf_params = self._build_refund_filters(
            school_id=school_id,
            cashier_actor_id=cashier_actor_id,
            filter_cashier_id=filter_cashier_id,
            from_date=from_date,
            to_date=to_date,
            academic_year_id=academic_year_id,
            class_id=class_id,
            student_id=student_id,
        )
        refund_rows = self.fetch_all(
            cur,
            f"""
            SELECT (rf.processed_at AT TIME ZONE 'Asia/Kolkata')::date AS op_date,
                   p.collected_by::text,
                   p.payment_mode,
                   rf.refund_mode,
                   rf.student_id::text,
                   COALESCE(se_inv.class_id, cls_cur.class_id)::text,
                   COUNT(rf.id),
                   COALESCE(SUM(rf.amount), 0.00)
            FROM refunds rf
            JOIN payments p
              ON p.school_id = rf.school_id AND p.id = rf.payment_id
            LEFT JOIN fee_invoices fi
              ON fi.school_id = rf.school_id AND fi.id = rf.invoice_id
            LEFT JOIN student_enrollments se_inv
              ON se_inv.school_id = fi.school_id AND se_inv.id = fi.enrollment_id
            LEFT JOIN student_advance_credits sac
              ON sac.school_id = p.school_id AND sac.source_payment_id = p.id AND rf.invoice_id IS NULL
            JOIN students st_ref
              ON st_ref.school_id = rf.school_id AND st_ref.id = rf.student_id
            {_ACTIVE_CLASS_LATERAL_SQL}
            WHERE {where_rf}
            GROUP BY 1, 2, 3, 4, 5, 6
            ORDER BY 1 DESC;
            """,
            tuple(rf_params),
        )

        # 3. Payment reversals & post-clearance cheque bounces on actual reversal / bounce date
        rev_clauses = [
            "p.school_id = %s",
            "(p.status = 'REVERSED' OR (p.status = 'BOUNCED' AND (p.cleared_at IS NOT NULL OR p.cleared_date IS NOT NULL)))",
        ]
        rev_params: list[Any] = [school_id]
        if cashier_actor_id is not None:
            rev_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            rev_params.append(cashier_actor_id)
        elif filter_cashier_id is not None:
            rev_clauses.append("p.collected_by = %s")
            rev_params.append(filter_cashier_id)
        op_dt_expr = f"CASE WHEN p.status = 'REVERSED' THEN (p.reversed_at AT TIME ZONE 'Asia/Kolkata')::date ELSE {_BOUNCED_POST_CLEAR_DATE_SQL} END"
        if from_date is not None:
            rev_clauses.append(f"{op_dt_expr} >= %s")
            rev_params.append(from_date)
        if to_date is not None:
            rev_clauses.append(f"{op_dt_expr} <= %s")
            rev_params.append(to_date)
        where_rev = " AND ".join(rev_clauses)

        if include_header_payment_metrics and student_id is None:
            rev_rows = self.fetch_all(
                cur,
                f"""
                SELECT {op_dt_expr} AS op_date,
                       p.status,
                       p.collected_by::text,
                       p.payment_mode,
                       COUNT(p.id),
                       COALESCE(SUM(p.total_amount), 0.00)
                FROM payments p
                WHERE {where_rev}
                GROUP BY 1, 2, 3, 4
                ORDER BY 1 DESC;
                """,
                tuple(rev_params),
            )
        else:
            rev_slice_clauses = ["1=1"]
            rev_slice_params: list[Any] = []
            if academic_year_id is not None:
                rev_slice_clauses.append("sl.ay_id = %s")
                rev_slice_params.append(academic_year_id)
            if class_id is not None:
                rev_slice_clauses.append("sl.cls_id = %s")
                rev_slice_params.append(class_id)
            if student_id is not None:
                rev_slice_clauses.append("sl.student_id = %s")
                rev_slice_params.append(student_id)
            rev_rows = self.fetch_all(
                cur,
                f"""
                WITH rev_payments AS (
                    SELECT p.id, p.school_id, p.status, p.collected_by, p.payment_mode,
                           p.advance_student_id, p.advance_amount, p.academic_year_id,
                           {op_dt_expr} AS op_date
                    FROM payments p
                    WHERE {where_rev}
                ),
                raw_rev_slices AS (
                    SELECT rp.op_date, rp.status, rp.id AS payment_id, rp.collected_by, rp.payment_mode,
                           pa.student_id, fi.academic_year_id AS ay_id, se_inv.class_id AS cls_id,
                           pa.allocated_amount AS amt
                    FROM rev_payments rp
                    JOIN payment_allocations pa
                      ON pa.school_id = rp.school_id AND pa.payment_id = rp.id
                    JOIN fee_invoices fi
                      ON fi.school_id = pa.school_id AND fi.id = pa.invoice_id
                    LEFT JOIN student_enrollments se_inv
                      ON se_inv.school_id = fi.school_id AND se_inv.id = fi.enrollment_id
                    UNION ALL
                    SELECT rp.op_date, rp.status, rp.id AS payment_id, rp.collected_by, rp.payment_mode,
                           rp.advance_student_id AS student_id,
                           COALESCE(sac.academic_year_id, rp.academic_year_id) AS ay_id,
                           cls_cur.class_id AS cls_id,
                           rp.advance_amount AS amt
                    FROM rev_payments rp
                    LEFT JOIN student_advance_credits sac
                      ON sac.school_id = rp.school_id AND sac.source_payment_id = rp.id
                    JOIN students st_ref
                      ON st_ref.school_id = rp.school_id AND st_ref.id = rp.advance_student_id
                    {_ACTIVE_CLASS_LATERAL_SQL}
                    WHERE rp.advance_amount > 0 AND rp.advance_student_id IS NOT NULL
                )
                SELECT sl.op_date,
                       sl.status,
                       sl.collected_by::text,
                       sl.payment_mode,
                       COUNT(DISTINCT sl.payment_id),
                       COALESCE(SUM(sl.amt), 0.00),
                       sl.student_id::text,
                       sl.cls_id::text
                FROM raw_rev_slices sl
                WHERE {" AND ".join(rev_slice_clauses)}
                GROUP BY 1, 2, 3, 4, 7, 8
                ORDER BY 1 DESC;
                """,
                tuple([*rev_params, *rev_slice_params]),
            )

        # 4. Pending cheque memo (excluded from gross/net confirmed totals)
        pend_clauses = ["p.school_id = %s", "p.payment_mode = 'CHEQUE'", "p.status = 'PENDING'"]
        pend_params: list[Any] = [school_id]
        if cashier_actor_id is not None:
            pend_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            pend_params.append(cashier_actor_id)
        elif filter_cashier_id is not None:
            pend_clauses.append("p.collected_by = %s")
            pend_params.append(filter_cashier_id)
        if from_date is not None:
            pend_clauses.append("(p.paid_at AT TIME ZONE 'Asia/Kolkata')::date >= %s")
            pend_params.append(from_date)
        if to_date is not None:
            pend_clauses.append("(p.paid_at AT TIME ZONE 'Asia/Kolkata')::date <= %s")
            pend_params.append(to_date)
        pend_row = self.fetch_one(
            cur,
            f"SELECT COUNT(p.id), COALESCE(SUM(p.total_amount), 0.00) FROM payments p WHERE {' AND '.join(pend_clauses)};",
            tuple(pend_params),
        )
        return {
            "gross_rows": gross_rows,
            "refund_rows": refund_rows,
            "reversal_rows": rev_rows,
            "pending_cheque_count": int(pend_row[0]) if pend_row else 0,
            "pending_cheque_amount": to_money(pend_row[1]) if pend_row and pend_row[1] is not None else ZERO,
            "is_slice": not (include_header_payment_metrics and student_id is None),
        }

    # -----------------------------------------------------------------------
    # 2. Outstanding Fees & Available Student Advances
    # -----------------------------------------------------------------------

    def query_outstanding_fees(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str | None = None,
        class_id: str | None = None,
        student_id: str | None = None,
        overdue_only: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        clauses = [
            "fi.school_id = %s",
            "fi.status IN ('ISSUED', 'PARTIAL', 'OVERDUE')",
            "(fi.total_amount - fi.paid_amount - fi.adjusted_amount) > 0",
        ]
        params: list[Any] = [school_id]
        if academic_year_id is not None:
            clauses.append("fi.academic_year_id = %s")
            params.append(academic_year_id)
        if class_id is not None:
            clauses.append("COALESCE(se_inv.class_id, cls_cur.class_id) = %s")
            params.append(class_id)
        if student_id is not None:
            clauses.append("fi.student_id = %s")
            params.append(student_id)
        if overdue_only:
            clauses.append("fi.status = 'OVERDUE'")
        where_sql = " AND ".join(clauses)

        summary_row = self.fetch_one(
            cur,
            f"""
            SELECT COUNT(DISTINCT fi.student_id),
                   COUNT(fi.id),
                   COALESCE(SUM(fi.total_amount), 0.00),
                   COALESCE(SUM(fi.paid_amount), 0.00),
                   COALESCE(SUM(fi.adjusted_amount), 0.00),
                   COALESCE(SUM(fi.total_amount - fi.paid_amount - fi.adjusted_amount), 0.00),
                   COALESCE(SUM(CASE WHEN fi.status = 'OVERDUE' THEN (fi.total_amount - fi.paid_amount - fi.adjusted_amount) ELSE 0.00 END), 0.00),
                   COALESCE(SUM(fi.discount_amount), 0.00),
                   COALESCE(SUM((SELECT COALESCE(SUM(fa.amount), 0.00) FROM fee_adjustments fa
                                 WHERE fa.school_id = fi.school_id AND fa.invoice_id = fi.id
                                   AND fa.adjustment_type = 'DISCOUNT' AND fa.direction = 'CREDIT'
                                   AND fa.status = 'APPLIED')), 0.00)
            FROM fee_invoices fi
            JOIN students st_ref
              ON st_ref.school_id = fi.school_id AND st_ref.id = fi.student_id
            LEFT JOIN student_enrollments se_inv
              ON se_inv.school_id = fi.school_id AND se_inv.id = fi.enrollment_id
            {_ACTIVE_CLASS_LATERAL_SQL}
            WHERE {where_sql};
            """,
            tuple(params),
        )
        group_count_row = self.fetch_one(
            cur,
            f"""
            SELECT COUNT(*) FROM (
                SELECT fi.student_id, fi.academic_year_id
                FROM fee_invoices fi
                JOIN students st_ref
                  ON st_ref.school_id = fi.school_id AND st_ref.id = fi.student_id
                LEFT JOIN student_enrollments se_inv
                  ON se_inv.school_id = fi.school_id AND se_inv.id = fi.enrollment_id
                {_ACTIVE_CLASS_LATERAL_SQL}
                WHERE {where_sql}
                GROUP BY fi.student_id, fi.academic_year_id
            ) g;
            """,
            tuple(params),
        )
        rows = self.fetch_all(
            cur,
            f"""
            SELECT fi.student_id::text,
                   st_ref.student_code,
                   st_ref.admission_no,
                   st_ref.full_name,
                   COALESCE(se_inv.class_id, cls_cur.class_id)::text,
                   COALESCE(c_inv.name, cls_cur.class_name),
                   fi.academic_year_id::text,
                   ay.year_code,
                   COUNT(fi.id),
                   COALESCE(SUM(fi.total_amount), 0.00),
                   COALESCE(SUM(fi.paid_amount), 0.00),
                   COALESCE(SUM(fi.adjusted_amount), 0.00),
                   COALESCE(SUM(fi.total_amount - fi.paid_amount - fi.adjusted_amount), 0.00),
                   COALESCE(SUM(CASE WHEN fi.status = 'OVERDUE' THEN (fi.total_amount - fi.paid_amount - fi.adjusted_amount) ELSE 0.00 END), 0.00),
                   COALESCE(SUM(fi.discount_amount), 0.00),
                   COALESCE(SUM((SELECT COALESCE(SUM(fa.amount), 0.00) FROM fee_adjustments fa
                                 WHERE fa.school_id = fi.school_id AND fa.invoice_id = fi.id
                                   AND fa.adjustment_type = 'DISCOUNT' AND fa.direction = 'CREDIT'
                                   AND fa.status = 'APPLIED')), 0.00)
            FROM fee_invoices fi
            JOIN students st_ref
              ON st_ref.school_id = fi.school_id AND st_ref.id = fi.student_id
            LEFT JOIN student_enrollments se_inv
              ON se_inv.school_id = fi.school_id AND se_inv.id = fi.enrollment_id
            LEFT JOIN classes c_inv
              ON c_inv.school_id = se_inv.school_id AND c_inv.id = se_inv.class_id
            LEFT JOIN academic_years ay
              ON ay.school_id = fi.school_id AND ay.id = fi.academic_year_id
            {_ACTIVE_CLASS_LATERAL_SQL}
            WHERE {where_sql}
            GROUP BY 1, 2, 3, 4, 5, 6, 7, 8
            ORDER BY 13 DESC, st_ref.full_name ASC
            LIMIT %s OFFSET %s;
            """,
            tuple([*params, limit, offset]),
        )
        return {
            "summary": summary_row,
            "total_count": int(group_count_row[0]) if group_count_row else 0,
            "rows": rows,
        }

    def query_available_advances(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str | None,
        class_id: str | None,
        student_id: str | None,
        limit: int,
        offset: int,
    ) -> dict[str, Any]:
        clauses = [
            "sac.school_id = %s",
            "sac.status = 'AVAILABLE'",
            "(sac.original_amount - sac.utilized_amount - sac.refunded_amount - sac.reversed_amount) > 0",
        ]
        params: list[Any] = [school_id]
        if academic_year_id is not None:
            clauses.append("sac.academic_year_id = %s")
            params.append(academic_year_id)
        if class_id is not None:
            clauses.append("cls_cur.class_id = %s")
            params.append(class_id)
        if student_id is not None:
            clauses.append("sac.student_id = %s")
            params.append(student_id)
        where_sql = " AND ".join(clauses)

        summary_row = self.fetch_one(
            cur,
            f"""
            SELECT COUNT(DISTINCT sac.student_id),
                   COUNT(sac.id),
                   COALESCE(SUM(sac.original_amount), 0.00),
                   COALESCE(SUM(sac.utilized_amount), 0.00),
                   COALESCE(SUM(sac.refunded_amount), 0.00),
                   COALESCE(SUM(sac.reversed_amount), 0.00),
                   COALESCE(SUM(sac.original_amount - sac.utilized_amount - sac.refunded_amount - sac.reversed_amount), 0.00)
            FROM student_advance_credits sac
            JOIN students st_ref
              ON st_ref.school_id = sac.school_id AND st_ref.id = sac.student_id
            {_ACTIVE_CLASS_LATERAL_SQL}
            WHERE {where_sql};
            """,
            tuple(params),
        )
        count_row = self.fetch_one(
            cur,
            f"""
            SELECT COUNT(DISTINCT sac.student_id)
            FROM student_advance_credits sac
            JOIN students st_ref
              ON st_ref.school_id = sac.school_id AND st_ref.id = sac.student_id
            {_ACTIVE_CLASS_LATERAL_SQL}
            WHERE {where_sql};
            """,
            tuple(params),
        )
        rows = self.fetch_all(
            cur,
            f"""
            SELECT sac.student_id::text,
                   st_ref.student_code,
                   st_ref.admission_no,
                   st_ref.full_name,
                   st_ref.status,
                   cls_cur.class_id::text,
                   cls_cur.class_name,
                   COUNT(sac.id),
                   COALESCE(SUM(sac.original_amount), 0.00),
                   COALESCE(SUM(sac.utilized_amount), 0.00),
                   COALESCE(SUM(sac.refunded_amount), 0.00),
                   COALESCE(SUM(sac.reversed_amount), 0.00),
                   COALESCE(SUM(sac.original_amount - sac.utilized_amount - sac.refunded_amount - sac.reversed_amount), 0.00)
            FROM student_advance_credits sac
            JOIN students st_ref
              ON st_ref.school_id = sac.school_id AND st_ref.id = sac.student_id
            {_ACTIVE_CLASS_LATERAL_SQL}
            WHERE {where_sql}
            GROUP BY 1, 2, 3, 4, 5, 6, 7
            ORDER BY 13 DESC, st_ref.full_name ASC
            LIMIT %s OFFSET %s;
            """,
            tuple([*params, limit, offset]),
        )
        return {
            "summary": summary_row,
            "total_count": int(count_row[0]) if count_row else 0,
            "rows": rows,
        }

    def query_refunds_reversals_cheques(
        self,
        cur,
        *,
        school_id: str,
        cashier_actor_id: str | None,
        filter_cashier_id: str | None,
        from_date: date | None,
        to_date: date | None,
        academic_year_id: str | None,
        limit: int,
        offset: int,
    ) -> dict[str, Any]:
        """Return summary metrics & paginated items for refunds, reversals, and cheques."""
        # Refunds summary & rows
        rf_clauses = ["rf.school_id = %s"]
        rf_params: list[Any] = [school_id]
        if cashier_actor_id is not None:
            rf_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            rf_params.append(cashier_actor_id)
        elif filter_cashier_id is not None:
            rf_clauses.append("p.collected_by = %s")
            rf_params.append(filter_cashier_id)
        if from_date is not None:
            rf_clauses.append("(COALESCE(rf.processed_at, rf.created_at) AT TIME ZONE 'Asia/Kolkata')::date >= %s")
            rf_params.append(from_date)
        if to_date is not None:
            rf_clauses.append("(COALESCE(rf.processed_at, rf.created_at) AT TIME ZONE 'Asia/Kolkata')::date <= %s")
            rf_params.append(to_date)
        if academic_year_id is not None:
            rf_clauses.append("COALESCE(fi.academic_year_id, p.academic_year_id) = %s")
            rf_params.append(academic_year_id)

        rf_summary = self.fetch_all(
            cur,
            f"""
            SELECT rf.status, COUNT(rf.id), COALESCE(SUM(rf.amount), 0.00)
            FROM refunds rf
            JOIN payments p ON p.school_id = rf.school_id AND p.id = rf.payment_id
            LEFT JOIN fee_invoices fi ON fi.school_id = rf.school_id AND fi.id = rf.invoice_id
            WHERE {' AND '.join(rf_clauses)}
            GROUP BY rf.status;
            """,
            tuple(rf_params),
        )
        rf_rows = self.fetch_all(
            cur,
            f"""
            SELECT rf.id::text, rf.refund_no, rf.payment_id::text, p.payment_no,
                   rf.student_id::text, st.full_name, rf.amount, rf.refund_mode,
                   rf.status, rf.reason, rf.processed_at, rf.created_at
            FROM refunds rf
            JOIN payments p ON p.school_id = rf.school_id AND p.id = rf.payment_id
            LEFT JOIN fee_invoices fi ON fi.school_id = rf.school_id AND fi.id = rf.invoice_id
            LEFT JOIN students st ON st.school_id = rf.school_id AND st.id = rf.student_id
            WHERE {' AND '.join(rf_clauses)}
            ORDER BY COALESCE(rf.processed_at, rf.created_at) DESC, rf.id DESC
            LIMIT %s OFFSET %s;
            """,
            tuple([*rf_params, limit, offset]),
        )

        # Reversals summary & rows
        rv_clauses = ["p.school_id = %s", "p.status = 'REVERSED'"]
        rv_params: list[Any] = [school_id]
        if cashier_actor_id is not None:
            rv_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            rv_params.append(cashier_actor_id)
        elif filter_cashier_id is not None:
            rv_clauses.append("p.collected_by = %s")
            rv_params.append(filter_cashier_id)
        if from_date is not None:
            rv_clauses.append("(p.reversed_at AT TIME ZONE 'Asia/Kolkata')::date >= %s")
            rv_params.append(from_date)
        if to_date is not None:
            rv_clauses.append("(p.reversed_at AT TIME ZONE 'Asia/Kolkata')::date <= %s")
            rv_params.append(to_date)
        if academic_year_id is not None:
            rv_clauses.append(
                "(p.academic_year_id = %s OR EXISTS (SELECT 1 FROM payment_allocations pa JOIN fee_invoices fi ON fi.school_id=pa.school_id AND fi.id=pa.invoice_id WHERE pa.school_id=p.school_id AND pa.payment_id=p.id AND fi.academic_year_id=%s))"
            )
            rv_params.extend([academic_year_id, academic_year_id])
        rv_summary = self.fetch_one(
            cur,
            f"SELECT COUNT(p.id), COALESCE(SUM(p.total_amount), 0.00) FROM payments p WHERE {' AND '.join(rv_clauses)};",
            tuple(rv_params),
        )
        rv_rows = self.fetch_all(
            cur,
            f"""
            SELECT p.id::text, p.payment_no, p.payment_mode, p.total_amount,
                   p.reversal_reason, p.reversed_at, p.paid_at
            FROM payments p
            WHERE {' AND '.join(rv_clauses)}
            ORDER BY p.reversed_at DESC, p.id DESC
            LIMIT %s OFFSET %s;
            """,
            tuple([*rv_params, limit, offset]),
        )

        # Cheque lifecycle summary & rows
        ch_clauses = ["p.school_id = %s", "p.payment_mode = 'CHEQUE'"]
        ch_params: list[Any] = [school_id]
        if cashier_actor_id is not None:
            ch_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            ch_params.append(cashier_actor_id)
        elif filter_cashier_id is not None:
            ch_clauses.append("p.collected_by = %s")
            ch_params.append(filter_cashier_id)
        ch_op_date = (
            "CASE WHEN p.status = 'BOUNCED' THEN COALESCE(p.bounced_date, (p.bounced_at AT TIME ZONE 'Asia/Kolkata')::date, (p.paid_at AT TIME ZONE 'Asia/Kolkata')::date) "
            "WHEN p.cleared_at IS NOT NULL OR p.cleared_date IS NOT NULL THEN COALESCE(p.cleared_date, (p.cleared_at AT TIME ZONE 'Asia/Kolkata')::date) "
            "ELSE (p.paid_at AT TIME ZONE 'Asia/Kolkata')::date END"
        )
        if from_date is not None:
            ch_clauses.append(f"{ch_op_date} >= %s")
            ch_params.append(from_date)
        if to_date is not None:
            ch_clauses.append(f"{ch_op_date} <= %s")
            ch_params.append(to_date)
        if academic_year_id is not None:
            ch_clauses.append("p.academic_year_id = %s")
            ch_params.append(academic_year_id)
        ch_summary = self.fetch_all(
            cur,
            f"""
            SELECT p.status,
                   (p.cleared_at IS NOT NULL OR p.cleared_date IS NOT NULL) AS was_cleared,
                   COUNT(p.id),
                   COALESCE(SUM(p.total_amount), 0.00)
            FROM payments p
            WHERE {' AND '.join(ch_clauses)}
            GROUP BY 1, 2;
            """,
            tuple(ch_params),
        )
        ch_rows = self.fetch_all(
            cur,
            f"""
            SELECT p.id::text, p.payment_no, p.instrument_ref, p.bank_name,
                   p.instrument_date, p.total_amount, p.status,
                   p.cleared_date, p.bounced_date, p.bounce_reason, p.paid_at
            FROM payments p
            WHERE {' AND '.join(ch_clauses)}
            ORDER BY {ch_op_date} DESC, p.id DESC
            LIMIT %s OFFSET %s;
            """,
            tuple([*ch_params, limit, offset]),
        )
        return {
            "refund_summary": rf_summary,
            "refund_rows": rf_rows,
            "reversal_summary": rv_summary,
            "reversal_rows": rv_rows,
            "cheque_summary": ch_summary,
            "cheque_rows": ch_rows,
        }

    # -----------------------------------------------------------------------
    # 3. Cashier Daily Closings
    # -----------------------------------------------------------------------

    def get_server_timestamp(self, cur) -> datetime:
        r = self.fetch_one(cur, "SELECT CURRENT_TIMESTAMP;")
        return r[0]

    def get_actor_identity_info(
        self,
        cur,
        school_id: str,
        actor_id: str,
        actor_role: str,
    ) -> tuple[str, str] | None:
        if actor_role == "CASHIER":
            r = self.fetch_one(
                cur,
                "SELECT full_name, user_code FROM erp_users WHERE school_id = %s AND id = %s AND role = 'CASHIER' AND status = 'active';",
                (school_id, actor_id),
            )
            return (r[0], r[1]) if r else None
        r = self.fetch_one(
            cur,
            "SELECT full_name, staff_code FROM staff_registry WHERE school_id = %s AND id = %s AND role = %s AND status = 'active';",
            (school_id, actor_id, actor_role),
        )
        return (r[0], r[1]) if r else None

    def is_valid_correction_authorizer(self, cur, school_id: str, authorizer_id: str) -> bool:
        r = self.fetch_one(
            cur,
            """
            SELECT 1 FROM (
                SELECT id FROM staff_registry
                WHERE school_id = %s AND id = %s AND role IN ('TEACHER_ADMIN', 'ACCOUNTANT') AND status = 'active'
                UNION ALL
                SELECT id FROM erp_users
                WHERE school_id = %s AND id = %s AND role IN ('TEACHER_ADMIN', 'ACCOUNTANT') AND status = 'active'
            ) a LIMIT 1;
            """,
            (school_id, authorizer_id, school_id, authorizer_id),
        )
        return r is not None

    def get_cash_closing_source_figures(
        self,
        cur,
        *,
        school_id: str,
        cashier_id: str,
        business_date: date,
    ) -> dict[str, Any]:
        """Compute physical cash inflows, cash outflows/reversals, and non-cash informational snapshot."""
        cash_row = self.fetch_one(
            cur,
            """
            SELECT COUNT(p.id), COALESCE(SUM(p.total_amount), 0.00)
            FROM payments p
            WHERE p.school_id = %s
              AND p.collected_by = %s
              AND p.payment_mode = 'CASH'
              AND (p.paid_at AT TIME ZONE 'Asia/Kolkata')::date = %s
              AND p.status IN ('COMPLETED', 'PARTIALLY_REFUNDED', 'REFUNDED', 'REVERSED');
            """,
            (school_id, cashier_id, business_date),
        )
        cash_ref_row = self.fetch_one(
            cur,
            """
            SELECT COUNT(rf.id), COALESCE(SUM(rf.amount), 0.00)
            FROM refunds rf
            WHERE rf.school_id = %s
              AND rf.status = 'PROCESSED'
              AND rf.refund_mode = 'CASH'
              AND rf.completed_by = %s
              AND (rf.processed_at AT TIME ZONE 'Asia/Kolkata')::date = %s;
            """,
            (school_id, cashier_id, business_date),
        )
        cash_rev_row = self.fetch_one(
            cur,
            """
            SELECT COUNT(p.id), COALESCE(SUM(p.total_amount), 0.00)
            FROM payments p
            WHERE p.school_id = %s
              AND p.collected_by = %s
              AND p.payment_mode = 'CASH'
              AND p.status = 'REVERSED'
              AND (p.paid_at AT TIME ZONE 'Asia/Kolkata')::date = %s
              AND (p.reversed_at AT TIME ZONE 'Asia/Kolkata')::date = %s;
            """,
            (school_id, cashier_id, business_date, business_date),
        )
        non_cash_rows = self.fetch_all(
            cur,
            """
            SELECT p.payment_mode, COUNT(p.id), COALESCE(SUM(p.total_amount), 0.00)
            FROM payments p
            WHERE p.school_id = %s
              AND p.collected_by = %s
              AND p.payment_mode <> 'CASH'
              AND (
                  (p.payment_mode <> 'CHEQUE' AND (p.paid_at AT TIME ZONE 'Asia/Kolkata')::date = %s AND p.status IN ('COMPLETED', 'PARTIALLY_REFUNDED', 'REFUNDED', 'REVERSED'))
                  OR
                  (p.payment_mode = 'CHEQUE' AND (p.cleared_at IS NOT NULL OR p.cleared_date IS NOT NULL) AND COALESCE(p.cleared_date, (p.cleared_at AT TIME ZONE 'Asia/Kolkata')::date) = %s)
              )
            GROUP BY p.payment_mode
            ORDER BY p.payment_mode ASC;
            """,
            (school_id, cashier_id, business_date, business_date),
        )
        pend_chq = self.fetch_one(
            cur,
            """
            SELECT COUNT(p.id), COALESCE(SUM(p.total_amount), 0.00)
            FROM payments p
            WHERE p.school_id = %s
              AND p.collected_by = %s
              AND p.payment_mode = 'CHEQUE'
              AND p.status = 'PENDING'
              AND (p.paid_at AT TIME ZONE 'Asia/Kolkata')::date = %s;
            """,
            (school_id, cashier_id, business_date),
        )

        cash_received = to_money(cash_row[1]) if cash_row and cash_row[1] is not None else ZERO
        cash_refunds = to_money(cash_ref_row[1]) if cash_ref_row and cash_ref_row[1] is not None else ZERO
        cash_reversals = to_money(cash_rev_row[1]) if cash_rev_row and cash_rev_row[1] is not None else ZERO
        cash_outflow = to_money(cash_refunds + cash_reversals)

        non_cash_modes: dict[str, dict[str, Any]] = {}
        non_cash_total = ZERO
        for mode, cnt, amt in non_cash_rows:
            dec_amt = to_money(amt)
            non_cash_total = to_money(non_cash_total + dec_amt)
            non_cash_modes[mode] = {"count": int(cnt), "amount": money_str(dec_amt)}

        snapshot = {
            "informational_only": True,
            "excluded_from_physical_cash": True,
            "non_cash_total_amount": money_str(non_cash_total),
            "non_cash_by_mode": non_cash_modes,
            "pending_cheques_recorded": {
                "count": int(pend_chq[0]) if pend_chq else 0,
                "amount": money_str(to_money(pend_chq[1]) if pend_chq and pend_chq[1] is not None else ZERO),
            },
            "cash_outflow_breakdown": {
                "cash_refunds_processed": money_str(cash_refunds),
                "cash_refunds_count": int(cash_ref_row[0]) if cash_ref_row else 0,
                "same_day_cash_reversals": money_str(cash_reversals),
                "same_day_cash_reversals_count": int(cash_rev_row[0]) if cash_rev_row else 0,
            },
        }
        return {
            "cash_payment_count": int(cash_row[0]) if cash_row else 0,
            "confirmed_cash_collections": cash_received,
            "cash_refunds_amount": cash_refunds,
            "same_day_cash_reversals_amount": cash_reversals,
            "cash_refunds_outflow": cash_outflow,
            "non_cash_summary_snapshot": snapshot,
        }

    _CLOSING_SELECT = """
        SELECT c.id::text,
               c.school_id::text,
               c.closing_no,
               c.cashier_id::text,
               c.cashier_role,
               c.cashier_code,
               COALESCE(eu.full_name, sr.full_name) AS cashier_name,
               c.business_date,
               c.opening_cash_amount,
               c.confirmed_cash_collections,
               c.cash_refunds_outflow,
               c.authorized_cash_corrections,
               c.correction_reason,
               c.correction_authorized_by::text,
               COALESCE(auth_sr.full_name, auth_eu.full_name) AS correction_authorized_by_name,
               c.expected_closing_cash,
               c.actual_counted_cash,
               c.difference_amount,
               c.non_cash_summary_snapshot,
               c.status,
               c.closing_remarks,
               c.closed_at,
               c.approved_by::text,
               COALESCE(app_sr.full_name, app_eu.full_name) AS approved_by_name,
               COALESCE(app_sr.staff_code, app_eu.user_code) AS approved_by_code,
               c.approved_at,
               c.approval_remarks,
               c.idempotency_key,
               c.created_at,
               c.updated_at
        FROM cashier_daily_closings c
        LEFT JOIN erp_users eu
          ON eu.school_id = c.school_id AND eu.id = c.cashier_id AND c.cashier_role = 'CASHIER'
        LEFT JOIN staff_registry sr
          ON sr.school_id = c.school_id AND sr.id = c.cashier_id AND c.cashier_role <> 'CASHIER'
        LEFT JOIN staff_registry auth_sr
          ON auth_sr.school_id = c.school_id AND auth_sr.id = c.correction_authorized_by
        LEFT JOIN erp_users auth_eu
          ON auth_eu.school_id = c.school_id AND auth_eu.id = c.correction_authorized_by
        LEFT JOIN staff_registry app_sr
          ON app_sr.school_id = c.school_id AND app_sr.id = c.approved_by
        LEFT JOIN erp_users app_eu
          ON app_eu.school_id = c.school_id AND app_eu.id = c.approved_by
    """

    @staticmethod
    def _to_closing_row(r: tuple[Any, ...]) -> CashierClosingRow:
        return CashierClosingRow(
            id=r[0],
            school_id=r[1],
            closing_no=r[2],
            cashier_id=r[3],
            cashier_role=r[4],
            cashier_code=r[5],
            cashier_name=r[6],
            business_date=r[7],
            opening_cash_amount=Decimal(str(r[8])) if r[8] is not None else None,
            confirmed_cash_collections=Decimal(str(r[9])),
            cash_refunds_outflow=Decimal(str(r[10])),
            authorized_cash_corrections=Decimal(str(r[11])),
            correction_reason=r[12],
            correction_authorized_by=r[13],
            correction_authorized_by_name=r[14],
            expected_closing_cash=Decimal(str(r[15])) if r[15] is not None else None,
            actual_counted_cash=Decimal(str(r[16])),
            difference_amount=Decimal(str(r[17])) if r[17] is not None else None,
            non_cash_summary_snapshot=r[18] if isinstance(r[18], dict) else {},
            status=r[19],
            closing_remarks=r[20],
            closed_at=r[21],
            approved_by=r[22],
            approved_by_name=r[23],
            approved_by_code=r[24],
            approved_at=r[25],
            approval_remarks=r[26],
            idempotency_key=r[27],
            created_at=r[28],
            updated_at=r[29],
        )

    def get_closing_by_id(
        self,
        cur,
        school_id: str,
        closing_id: str,
        *,
        cashier_actor_id: str | None = None,
        for_update: bool = False,
    ) -> CashierClosingRow | None:
        clauses = ["c.school_id = %s", "c.id = %s"]
        params: list[Any] = [school_id, closing_id]
        if cashier_actor_id is not None:
            clauses.append("c.cashier_id = %s")
            params.append(cashier_actor_id)
        lock = " FOR UPDATE OF c" if for_update else ""
        r = self.fetch_one(
            cur,
            f"{self._CLOSING_SELECT} WHERE {' AND '.join(clauses)}{lock};",
            tuple(params),
        )
        return self._to_closing_row(r) if r else None

    def get_closing_by_cashier_date(
        self,
        cur,
        school_id: str,
        cashier_id: str,
        business_date: date,
    ) -> CashierClosingRow | None:
        r = self.fetch_one(
            cur,
            f"{self._CLOSING_SELECT} WHERE c.school_id = %s AND c.cashier_id = %s AND c.business_date = %s;",
            (school_id, cashier_id, business_date),
        )
        return self._to_closing_row(r) if r else None

    def get_closing_by_idempotency_key(
        self,
        cur,
        school_id: str,
        idempotency_key: str,
    ) -> CashierClosingRow | None:
        r = self.fetch_one(
            cur,
            f"{self._CLOSING_SELECT} WHERE c.school_id = %s AND c.idempotency_key = %s;",
            (school_id, idempotency_key),
        )
        return self._to_closing_row(r) if r else None

    def insert_cashier_closing(
        self,
        cur,
        *,
        school_id: str,
        closing_no: str,
        cashier_id: str,
        cashier_role: str,
        cashier_code: str | None,
        business_date: date,
        opening_cash_amount: Decimal | None,
        confirmed_cash_collections: Decimal,
        cash_refunds_outflow: Decimal,
        authorized_cash_corrections: Decimal,
        correction_reason: str | None,
        correction_authorized_by: str | None,
        expected_closing_cash: Decimal | None,
        actual_counted_cash: Decimal,
        difference_amount: Decimal | None,
        non_cash_summary_snapshot: dict[str, Any],
        closing_remarks: str | None,
        closed_at: datetime,
        idempotency_key: str,
    ) -> str:
        r = self.fetch_one(
            cur,
            """
            INSERT INTO cashier_daily_closings (
                school_id, closing_no, cashier_id, cashier_role, cashier_code,
                business_date, opening_cash_amount, confirmed_cash_collections,
                cash_refunds_outflow, authorized_cash_corrections, correction_reason,
                correction_authorized_by, expected_closing_cash, actual_counted_cash,
                difference_amount, non_cash_summary_snapshot, status, closing_remarks,
                closed_at, idempotency_key
            )
            VALUES (
                %s, %s, %s, %s, %s,
                %s, %s, %s,
                %s, %s, %s,
                %s, %s, %s,
                %s, %s::jsonb, 'SUBMITTED', %s,
                %s, %s
            )
            RETURNING id::text;
            """,
            (
                school_id,
                closing_no,
                cashier_id,
                cashier_role,
                cashier_code,
                business_date,
                opening_cash_amount,
                confirmed_cash_collections,
                cash_refunds_outflow,
                authorized_cash_corrections,
                correction_reason,
                correction_authorized_by,
                expected_closing_cash,
                actual_counted_cash,
                difference_amount,
                json.dumps(non_cash_summary_snapshot, sort_keys=True),
                closing_remarks,
                closed_at,
                idempotency_key,
            ),
        )
        return r[0]

    def approve_cashier_closing(
        self,
        cur,
        *,
        school_id: str,
        closing_id: str,
        approved_by: str,
        approved_at: datetime,
        approval_remarks: str | None,
    ) -> bool:
        cur.execute(
            """
            UPDATE cashier_daily_closings
            SET status = 'APPROVED',
                approved_by = %s,
                approved_at = %s,
                approval_remarks = %s
            WHERE school_id = %s
              AND id = %s
              AND status = 'SUBMITTED';
            """,
            (approved_by, approved_at, approval_remarks, school_id, closing_id),
        )
        return cur.rowcount == 1

    def count_closings(
        self,
        cur,
        *,
        school_id: str,
        cashier_actor_id: str | None,
        filter_cashier_id: str | None,
        status: str | None,
        from_date: date | None,
        to_date: date | None,
    ) -> int:
        clauses, params = self._build_closing_where(
            school_id=school_id,
            cashier_actor_id=cashier_actor_id,
            filter_cashier_id=filter_cashier_id,
            status=status,
            from_date=from_date,
            to_date=to_date,
        )
        r = self.fetch_one(cur, f"SELECT COUNT(*) FROM cashier_daily_closings c WHERE {clauses};", tuple(params))
        return int(r[0]) if r else 0

    def list_closings(
        self,
        cur,
        *,
        school_id: str,
        cashier_actor_id: str | None,
        filter_cashier_id: str | None,
        status: str | None,
        from_date: date | None,
        to_date: date | None,
        limit: int,
        offset: int,
    ) -> list[CashierClosingRow]:
        clauses, params = self._build_closing_where(
            school_id=school_id,
            cashier_actor_id=cashier_actor_id,
            filter_cashier_id=filter_cashier_id,
            status=status,
            from_date=from_date,
            to_date=to_date,
        )
        rows = self.fetch_all(
            cur,
            f"""
            {self._CLOSING_SELECT}
            WHERE {clauses}
            ORDER BY c.business_date DESC, c.closed_at DESC, c.id DESC
            LIMIT %s OFFSET %s;
            """,
            tuple([*params, limit, offset]),
        )
        return [self._to_closing_row(r) for r in rows]

    @staticmethod
    def _build_closing_where(
        *,
        school_id: str,
        cashier_actor_id: str | None,
        filter_cashier_id: str | None,
        status: str | None,
        from_date: date | None,
        to_date: date | None,
    ) -> tuple[str, list[Any]]:
        clauses = ["c.school_id = %s"]
        params: list[Any] = [school_id]
        if cashier_actor_id is not None:
            clauses.append("c.cashier_id = %s")
            params.append(cashier_actor_id)
        elif filter_cashier_id is not None:
            clauses.append("c.cashier_id = %s")
            params.append(filter_cashier_id)
        if status is not None:
            clauses.append("c.status = %s")
            params.append(status)
        if from_date is not None:
            clauses.append("c.business_date >= %s")
            params.append(from_date)
        if to_date is not None:
            clauses.append("c.business_date <= %s")
            params.append(to_date)
        return " AND ".join(clauses), params

    # -----------------------------------------------------------------------
    # 5. Step 14.4G.19 Session-wise & Month-wise Fee Dashboard Aggregation
    # -----------------------------------------------------------------------

    def get_fee_dashboard_context(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str | None = None,
    ) -> dict[str, Any]:
        """Return school timezone, active/available academic sessions & selected session row."""
        tz_row = self.fetch_one(
            cur,
            "SELECT COALESCE(timezone, 'Asia/Kolkata') FROM school_settings WHERE school_id = %s LIMIT 1;",
            (school_id,),
        )
        tz_name = str(tz_row[0]).strip() if tz_row and tz_row[0] else "Asia/Kolkata"

        sess_rows = self.fetch_all(
            cur,
            """
            SELECT id::text, year_code, name, start_date, end_date, status, is_current
            FROM academic_years
            WHERE school_id = %s
            ORDER BY CASE status WHEN 'ACTIVE' THEN 0 WHEN 'UPCOMING' THEN 1 ELSE 2 END,
                     start_date DESC, created_at DESC;
            """,
            (school_id,),
        )
        sessions = [
            {
                "id": r[0],
                "year_code": r[1],
                "name": r[2],
                "start_date": r[3],
                "end_date": r[4],
                "status": r[5],
                "is_current": bool(r[6]),
            }
            for r in sess_rows
        ]
        selected = None
        if academic_year_id is not None:
            selected = next((s for s in sessions if s["id"] == academic_year_id), None)
            if selected is None:
                return {"timezone": tz_name, "sessions": sessions, "selected_session": None, "session_not_found": True}
        elif sessions:
            selected = next((s for s in sessions if s["is_current"] or s["status"] == "ACTIVE"), sessions[0])
        return {
            "timezone": tz_name,
            "sessions": sessions,
            "selected_session": selected,
            "session_not_found": False,
        }

    def query_fee_dashboard_data(
        self,
        cur,
        *,
        school_id: str,
        tz_name: str,
        academic_year_id: str | None,
        cashier_actor_id: str | None,
        tx_from_date: date | None,
        tx_to_date: date | None,
        trend_from_date: date | None,
        trend_to_date: date | None,
        period_month_code: str | None,
        include_portfolio: bool,
    ) -> dict[str, Any]:
        """Execute bounded scoped SQL aggregations for the Fee Dashboard."""
        tz_safe = tz_name or "Asia/Kolkata"
        rec_date_sql = (
            f"CASE WHEN p.payment_mode = 'CHEQUE' "
            f"THEN COALESCE(p.cleared_date, (p.cleared_at AT TIME ZONE %s)::date) "
            f"ELSE (p.paid_at AT TIME ZONE %s)::date END"
        )
        bnc_date_sql = f"COALESCE(p.bounced_date, (p.bounced_at AT TIME ZONE %s)::date)"

        # 1. Valid non-void invoices for demand, outstanding classification & monthly demand/settled chart
        invoice_rows: list[tuple[Any, ...]] = []
        avail_adv_total = ZERO
        if include_portfolio:
            inv_clauses = ["fi.school_id = %s", "fi.status IN ('ISSUED', 'PARTIAL', 'OVERDUE', 'PAID')"]
            inv_params: list[Any] = [school_id]
            if academic_year_id is not None:
                inv_clauses.append("fi.academic_year_id = %s")
                inv_params.append(academic_year_id)
            invoice_rows = self.fetch_all(
                cur,
                f"""
                SELECT fi.id::text,
                       fi.student_id::text,
                       fi.academic_year_id::text,
                       ay.start_date,
                       ay.end_date,
                       ay.status,
                       fi.billing_period,
                       COALESCE(bp.period_type, bp_code.period_type),
                       COALESCE(bp.start_date, bp_code.start_date),
                       COALESCE(bp.end_date, bp_code.end_date),
                       fi.issue_date,
                       fi.due_date,
                       fi.subtotal_amount,
                       fi.discount_amount,
                       fi.fine_amount,
                       fi.total_amount,
                       fi.paid_amount,
                       fi.adjusted_amount,
                       fi.status
                FROM fee_invoices fi
                JOIN academic_years ay
                  ON ay.school_id = fi.school_id AND ay.id = fi.academic_year_id
                LEFT JOIN billing_periods bp
                  ON bp.school_id = fi.school_id AND bp.id = fi.billing_period_id
                LEFT JOIN billing_periods bp_code
                  ON fi.billing_period_id IS NULL
                 AND bp_code.school_id = fi.school_id
                 AND bp_code.academic_year_id = fi.academic_year_id
                 AND UPPER(bp_code.period_code) = UPPER(fi.billing_period)
                WHERE {' AND '.join(inv_clauses)};
                """,
                tuple(inv_params),
            )

            adv_clauses = [
                "sac.school_id = %s",
                "sac.status = 'AVAILABLE'",
                "(sac.original_amount - sac.utilized_amount - sac.refunded_amount - sac.reversed_amount) > 0",
            ]
            adv_params: list[Any] = [school_id]
            if academic_year_id is not None:
                adv_clauses.append("sac.academic_year_id = %s")
                adv_params.append(academic_year_id)
            adv_row = self.fetch_one(
                cur,
                f"""
                SELECT COALESCE(SUM(sac.original_amount - sac.utilized_amount - sac.refunded_amount - sac.reversed_amount), 0.00)
                FROM student_advance_credits sac
                WHERE {' AND '.join(adv_clauses)};
                """,
                tuple(adv_params),
            )
            avail_adv_total = to_money(adv_row[0]) if adv_row and adv_row[0] is not None else ZERO

        # 2. Payment collection slices (covers trend window; filtered in-service to tx_from..tx_to as well!)
        pay_clauses = ["p.school_id = %s", _CONFIRMED_PAYMENT_FILTER_SQL]
        pay_params: list[Any] = [tz_safe, tz_safe, school_id]
        if cashier_actor_id is not None:
            pay_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            pay_params.append(cashier_actor_id)
        if trend_from_date is not None:
            pay_clauses.append(f"{rec_date_sql} >= %s")
            pay_params.extend([tz_safe, tz_safe, trend_from_date])
        if trend_to_date is not None:
            pay_clauses.append(f"{rec_date_sql} <= %s")
            pay_params.extend([tz_safe, tz_safe, trend_to_date])

        slice_ay_clauses = ["1=1"]
        slice_ay_params: list[Any] = []
        if academic_year_id is not None:
            slice_ay_clauses.append("sl.ay_id = %s")
            slice_ay_params.append(academic_year_id)

        collection_slice_rows = self.fetch_all(
            cur,
            f"""
            WITH eligible_payments AS (
                SELECT p.id, p.school_id, p.payment_mode, p.advance_amount, p.advance_student_id,
                       p.academic_year_id,
                       {rec_date_sql} AS op_date
                FROM payments p
                WHERE {' AND '.join(pay_clauses)}
            ),
            raw_slices AS (
                SELECT ep.op_date, ep.id AS payment_id, r.id AS receipt_id, ep.payment_mode,
                       fi.academic_year_id AS ay_id,
                       COALESCE(TO_CHAR(COALESCE(bp.start_date, bp_code.start_date), 'YYYY-MM'), UPPER(fi.billing_period)) AS inv_period_ym,
                       pa.allocated_amount AS alloc_amt,
                       0.00::numeric(12,2) AS adv_amt
                FROM eligible_payments ep
                JOIN payment_allocations pa
                  ON pa.school_id = ep.school_id AND pa.payment_id = ep.id
                JOIN fee_invoices fi
                  ON fi.school_id = pa.school_id AND fi.id = pa.invoice_id
                LEFT JOIN billing_periods bp
                  ON bp.school_id = fi.school_id AND bp.id = fi.billing_period_id
                LEFT JOIN billing_periods bp_code
                  ON fi.billing_period_id IS NULL
                 AND bp_code.school_id = fi.school_id
                 AND bp_code.academic_year_id = fi.academic_year_id
                 AND UPPER(bp_code.period_code) = UPPER(fi.billing_period)
                LEFT JOIN receipts r
                  ON r.school_id = ep.school_id AND r.payment_id = ep.id
                UNION ALL
                SELECT ep.op_date, ep.id AS payment_id, r.id AS receipt_id, ep.payment_mode,
                       COALESCE(sac.academic_year_id, ep.academic_year_id) AS ay_id,
                       NULL::text AS inv_period_ym,
                       0.00::numeric(12,2) AS alloc_amt,
                       ep.advance_amount AS adv_amt
                FROM eligible_payments ep
                LEFT JOIN student_advance_credits sac
                  ON sac.school_id = ep.school_id AND sac.source_payment_id = ep.id
                LEFT JOIN receipts r
                  ON r.school_id = ep.school_id AND r.payment_id = ep.id
                WHERE ep.advance_amount > 0
            )
            SELECT sl.op_date,
                   sl.payment_id::text,
                   sl.receipt_id::text,
                   sl.payment_mode,
                   sl.inv_period_ym,
                   COALESCE(SUM(sl.alloc_amt), 0.00),
                   COALESCE(SUM(sl.adv_amt), 0.00)
            FROM raw_slices sl
            WHERE {' AND '.join(slice_ay_clauses)}
            GROUP BY 1, 2, 3, 4, 5
            ORDER BY 1 ASC, 2 ASC;
            """,
            tuple([*pay_params, *slice_ay_params]),
        )

        # 2B. Separate check for all payments ever allocated to the selected billing month (even if paid in another month!)
        allocated_to_period_total = ZERO
        if period_month_code:
            per_clauses = ["p.school_id = %s", _CONFIRMED_PAYMENT_FILTER_SQL]
            per_params: list[Any] = [school_id]
            if cashier_actor_id is not None:
                per_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
                per_params.append(cashier_actor_id)
            if academic_year_id is not None:
                per_clauses.append("fi.academic_year_id = %s")
                per_params.append(academic_year_id)
            per_clauses.append(
                "(COALESCE(TO_CHAR(COALESCE(bp.start_date, bp_code.start_date), 'YYYY-MM'), UPPER(fi.billing_period)) = UPPER(%s))"
            )
            per_params.append(period_month_code)
            per_row = self.fetch_one(
                cur,
                f"""
                SELECT COALESCE(SUM(pa.allocated_amount), 0.00)
                FROM payment_allocations pa
                JOIN payments p
                  ON p.school_id = pa.school_id AND p.id = pa.payment_id
                JOIN fee_invoices fi
                  ON fi.school_id = pa.school_id AND fi.id = pa.invoice_id
                LEFT JOIN billing_periods bp
                  ON bp.school_id = fi.school_id AND bp.id = fi.billing_period_id
                LEFT JOIN billing_periods bp_code
                  ON fi.billing_period_id IS NULL
                 AND bp_code.school_id = fi.school_id
                 AND bp_code.academic_year_id = fi.academic_year_id
                 AND UPPER(bp_code.period_code) = UPPER(fi.billing_period)
                WHERE {' AND '.join(per_clauses)};
                """,
                tuple(per_params),
            )
            allocated_to_period_total = to_money(per_row[0]) if per_row and per_row[0] is not None else ZERO

        # 3. Refunds in trend window
        rf_clauses = ["rf.school_id = %s", "rf.status = 'PROCESSED'"]
        rf_params: list[Any] = [tz_safe, school_id]
        if cashier_actor_id is not None:
            rf_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            rf_params.append(cashier_actor_id)
        if trend_from_date is not None:
            rf_clauses.append(f"(rf.processed_at AT TIME ZONE %s)::date >= %s")
            rf_params.extend([tz_safe, trend_from_date])
        if trend_to_date is not None:
            rf_clauses.append(f"(rf.processed_at AT TIME ZONE %s)::date <= %s")
            rf_params.extend([tz_safe, trend_to_date])
        if academic_year_id is not None:
            rf_clauses.append("COALESCE(fi.academic_year_id, sac.academic_year_id, p.academic_year_id) = %s")
            rf_params.append(academic_year_id)

        refund_rows = self.fetch_all(
            cur,
            f"""
            SELECT (rf.processed_at AT TIME ZONE %s)::date AS op_date,
                   p.payment_mode,
                   COUNT(rf.id),
                   COALESCE(SUM(rf.amount), 0.00)
            FROM refunds rf
            JOIN payments p
              ON p.school_id = rf.school_id AND p.id = rf.payment_id
            LEFT JOIN fee_invoices fi
              ON fi.school_id = rf.school_id AND fi.id = rf.invoice_id
            LEFT JOIN student_advance_credits sac
              ON sac.school_id = p.school_id AND sac.source_payment_id = p.id AND rf.invoice_id IS NULL
            WHERE {' AND '.join(rf_clauses)}
            GROUP BY 1, 2
            ORDER BY 1 ASC;
            """,
            tuple(rf_params),
        )

        # 4. Reversals & post-clearance bounces in trend window
        rev_dt_sql = f"CASE WHEN p.status = 'REVERSED' THEN (p.reversed_at AT TIME ZONE %s)::date ELSE {bnc_date_sql} END"
        rev_clauses = [
            "p.school_id = %s",
            "(p.status = 'REVERSED' OR (p.status = 'BOUNCED' AND (p.cleared_at IS NOT NULL OR p.cleared_date IS NOT NULL)))",
        ]
        rev_params: list[Any] = [tz_safe, tz_safe, school_id]
        if cashier_actor_id is not None:
            rev_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            rev_params.append(cashier_actor_id)
        if trend_from_date is not None:
            rev_clauses.append(f"{rev_dt_sql} >= %s")
            rev_params.extend([tz_safe, tz_safe, trend_from_date])
        if trend_to_date is not None:
            rev_clauses.append(f"{rev_dt_sql} <= %s")
            rev_params.extend([tz_safe, tz_safe, trend_to_date])

        rev_slice_clauses = ["1=1"]
        rev_slice_params: list[Any] = []
        if academic_year_id is not None:
            rev_slice_clauses.append("sl.ay_id = %s")
            rev_slice_params.append(academic_year_id)

        reversal_rows = self.fetch_all(
            cur,
            f"""
            WITH rev_payments AS (
                SELECT p.id, p.school_id, p.status, p.payment_mode, p.advance_amount, p.academic_year_id,
                       {rev_dt_sql} AS op_date
                FROM payments p
                WHERE {' AND '.join(rev_clauses)}
            ),
            raw_rev AS (
                SELECT rp.op_date, rp.status, rp.payment_mode, fi.academic_year_id AS ay_id, pa.allocated_amount AS amt
                FROM rev_payments rp
                JOIN payment_allocations pa
                  ON pa.school_id = rp.school_id AND pa.payment_id = rp.id
                JOIN fee_invoices fi
                  ON fi.school_id = pa.school_id AND fi.id = pa.invoice_id
                UNION ALL
                SELECT rp.op_date, rp.status, rp.payment_mode, COALESCE(sac.academic_year_id, rp.academic_year_id) AS ay_id, rp.advance_amount AS amt
                FROM rev_payments rp
                LEFT JOIN student_advance_credits sac
                  ON sac.school_id = rp.school_id AND sac.source_payment_id = rp.id
                WHERE rp.advance_amount > 0
            )
            SELECT sl.op_date, sl.status, sl.payment_mode, COALESCE(SUM(sl.amt), 0.00)
            FROM raw_rev sl
            WHERE {' AND '.join(rev_slice_clauses)}
            GROUP BY 1, 2, 3
            ORDER BY 1 ASC;
            """,
            tuple([*rev_params, *rev_slice_params]),
        )

        # 5. Pending cheques (current stock, excluding clearance)
        pc_clauses = ["p.school_id = %s", "p.payment_mode = 'CHEQUE'", "p.status = 'PENDING'"]
        pc_params: list[Any] = [school_id]
        if cashier_actor_id is not None:
            pc_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            pc_params.append(cashier_actor_id)
        if academic_year_id is not None:
            pc_clauses.append("p.academic_year_id = %s")
            pc_params.append(academic_year_id)
        pc_row = self.fetch_one(
            cur,
            f"SELECT COUNT(p.id), COALESCE(SUM(p.total_amount), 0.00) FROM payments p WHERE {' AND '.join(pc_clauses)};",
            tuple(pc_params),
        )
        pending_cheque_count = int(pc_row[0]) if pc_row else 0
        pending_cheque_amount = to_money(pc_row[1]) if pc_row and pc_row[1] is not None else ZERO

        # 6. Recent collections matching selected transaction date & session scope
        rec_clauses = ["p.school_id = %s"]
        rec_params: list[Any] = [tz_safe, tz_safe, school_id]
        if cashier_actor_id is not None:
            rec_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            rec_params.append(cashier_actor_id)
        if tx_from_date is not None:
            rec_clauses.append(f"COALESCE({rec_date_sql}, (p.paid_at AT TIME ZONE %s)::date) >= %s")
            rec_params.extend([tz_safe, tz_safe, tz_safe, tx_from_date])
        if tx_to_date is not None:
            rec_clauses.append(f"COALESCE({rec_date_sql}, (p.paid_at AT TIME ZONE %s)::date) <= %s")
            rec_params.extend([tz_safe, tz_safe, tz_safe, tx_to_date])
        if academic_year_id is not None:
            rec_clauses.append(
                "(p.academic_year_id = %s OR EXISTS (SELECT 1 FROM payment_allocations pa2 JOIN fee_invoices fi2 ON fi2.school_id = pa2.school_id AND fi2.id = pa2.invoice_id WHERE pa2.school_id = p.school_id AND pa2.payment_id = p.id AND fi2.academic_year_id = %s))"
            )
            rec_params.extend([academic_year_id, academic_year_id])

        recent_rows = self.fetch_all(
            cur,
            f"""
            SELECT p.id::text,
                   r.id::text,
                   r.receipt_no,
                   p.payment_no,
                   p.paid_at,
                   {rec_date_sql} AS op_date,
                   p.payer_name,
                   p.primary_student_id::text,
                   COALESCE(st.full_name, ast.full_name) AS student_name,
                   p.payment_mode,
                   p.total_amount,
                   p.is_family_payment,
                   (p.allocated_amount = 0 AND p.advance_amount > 0) AS is_advance_only,
                   p.status
            FROM payments p
            LEFT JOIN receipts r
              ON r.school_id = p.school_id AND r.payment_id = p.id
            LEFT JOIN students st
              ON st.school_id = p.school_id AND st.id = p.primary_student_id
            LEFT JOIN students ast
              ON ast.school_id = p.school_id AND ast.id = p.advance_student_id
            WHERE {' AND '.join(rec_clauses)}
            ORDER BY p.paid_at DESC, p.id DESC
            LIMIT 10;
            """,
            tuple(rec_params),
        )

        return {
            "invoice_rows": invoice_rows,
            "available_advance_balance": avail_adv_total,
            "collection_slice_rows": collection_slice_rows,
            "allocated_to_period_total": allocated_to_period_total,
            "refund_rows": refund_rows,
            "reversal_rows": reversal_rows,
            "pending_cheque_count": pending_cheque_count,
            "pending_cheque_amount": pending_cheque_amount,
            "recent_rows": recent_rows,
        }

    # -----------------------------------------------------------------------
    # 5. Step 14.4G.19 Session-wise & Month-wise Fee Dashboard Aggregation
    # -----------------------------------------------------------------------

    def get_fee_dashboard_context(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str | None = None,
    ) -> dict[str, Any]:
        """Return school timezone, active/available academic sessions & selected session row."""
        # The existing ERP configuration supplies the school-local default timezone.
        tz_name = self.default_timezone

        sess_rows = self.fetch_all(
            cur,
            """
            SELECT id::text, year_code, name, start_date, end_date, status, is_current
            FROM academic_years
            WHERE school_id = %s
            ORDER BY CASE status WHEN 'ACTIVE' THEN 0 WHEN 'UPCOMING' THEN 1 ELSE 2 END,
                     start_date DESC, created_at DESC;
            """,
            (school_id,),
        )
        sessions = [
            {
                "id": r[0],
                "year_code": r[1],
                "name": r[2],
                "start_date": r[3],
                "end_date": r[4],
                "status": r[5],
                "is_current": bool(r[6]),
            }
            for r in sess_rows
        ]
        selected = None
        if academic_year_id is not None:
            selected = next((s for s in sessions if s["id"] == academic_year_id), None)
            if selected is None:
                return {"timezone": tz_name, "sessions": sessions, "selected_session": None, "session_not_found": True}
        elif sessions:
            selected = next((s for s in sessions if s["is_current"] or s["status"] == "ACTIVE"), sessions[0])
        return {
            "timezone": tz_name,
            "sessions": sessions,
            "selected_session": selected,
            "session_not_found": False,
        }

    def query_fee_dashboard_data(
        self,
        cur,
        *,
        school_id: str,
        tz_name: str,
        academic_year_id: str | None,
        cashier_actor_id: str | None,
        tx_from_date: date | None,
        tx_to_date: date | None,
        trend_from_date: date | None,
        trend_to_date: date | None,
        period_month_code: str | None,
        include_portfolio: bool,
    ) -> dict[str, Any]:
        """Execute bounded scoped SQL aggregations for the Fee Dashboard."""
        tz_safe = tz_name or "Asia/Kolkata"
        rec_date_sql = (
            f"CASE WHEN p.payment_mode = 'CHEQUE' "
            f"THEN COALESCE(p.cleared_date, (p.cleared_at AT TIME ZONE %s)::date) "
            f"ELSE (p.paid_at AT TIME ZONE %s)::date END"
        )
        bnc_date_sql = f"COALESCE(p.bounced_date, (p.bounced_at AT TIME ZONE %s)::date)"

        # 1. Valid non-void invoices for demand, outstanding classification & monthly demand/settled chart
        invoice_rows: list[tuple[Any, ...]] = []
        avail_adv_total = ZERO
        if include_portfolio:
            inv_clauses = ["fi.school_id = %s", "fi.status IN ('ISSUED', 'PARTIAL', 'OVERDUE', 'PAID')"]
            inv_params: list[Any] = [school_id]
            if academic_year_id is not None:
                inv_clauses.append("fi.academic_year_id = %s")
                inv_params.append(academic_year_id)
            invoice_rows = self.fetch_all(
                cur,
                f"""
                SELECT fi.id::text,
                       fi.student_id::text,
                       fi.academic_year_id::text,
                       ay.start_date,
                       ay.end_date,
                       ay.status,
                       fi.billing_period,
                       COALESCE(bp.period_type, bp_code.period_type),
                       COALESCE(bp.start_date, bp_code.start_date),
                       COALESCE(bp.end_date, bp_code.end_date),
                       fi.issue_date,
                       fi.due_date,
                       fi.subtotal_amount,
                       fi.discount_amount,
                       fi.fine_amount,
                       fi.total_amount,
                       fi.paid_amount,
                       fi.adjusted_amount,
                       fi.status,
                       COALESCE((SELECT SUM(fa.amount) FROM fee_adjustments fa
                                 WHERE fa.school_id = fi.school_id AND fa.invoice_id = fi.id
                                   AND fa.adjustment_type = 'DISCOUNT' AND fa.direction = 'CREDIT'
                                   AND fa.status = 'APPLIED'), 0.00)
                FROM fee_invoices fi
                JOIN academic_years ay
                  ON ay.school_id = fi.school_id AND ay.id = fi.academic_year_id
                LEFT JOIN billing_periods bp
                  ON bp.school_id = fi.school_id AND bp.id = fi.billing_period_id
                LEFT JOIN billing_periods bp_code
                  ON fi.billing_period_id IS NULL
                 AND bp_code.school_id = fi.school_id
                 AND bp_code.academic_year_id = fi.academic_year_id
                 AND UPPER(bp_code.period_code) = UPPER(fi.billing_period)
                WHERE {' AND '.join(inv_clauses)};
                """,
                tuple(inv_params),
            )

            adv_clauses = [
                "sac.school_id = %s",
                "sac.status = 'AVAILABLE'",
                "(sac.original_amount - sac.utilized_amount - sac.refunded_amount - sac.reversed_amount) > 0",
            ]
            adv_params: list[Any] = [school_id]
            if academic_year_id is not None:
                adv_clauses.append("sac.academic_year_id = %s")
                adv_params.append(academic_year_id)
            adv_row = self.fetch_one(
                cur,
                f"""
                SELECT COALESCE(SUM(sac.original_amount - sac.utilized_amount - sac.refunded_amount - sac.reversed_amount), 0.00)
                FROM student_advance_credits sac
                WHERE {' AND '.join(adv_clauses)};
                """,
                tuple(adv_params),
            )
            avail_adv_total = to_money(adv_row[0]) if adv_row and adv_row[0] is not None else ZERO

        # 2. Payment collection slices (covers trend window; filtered in-service to tx_from..tx_to as well!)
        pay_clauses = ["p.school_id = %s", _CONFIRMED_PAYMENT_FILTER_SQL]
        pay_params: list[Any] = [tz_safe, tz_safe, school_id]
        if cashier_actor_id is not None:
            pay_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            pay_params.append(cashier_actor_id)
        if trend_from_date is not None:
            pay_clauses.append(f"{rec_date_sql} >= %s")
            pay_params.extend([tz_safe, tz_safe, trend_from_date])
        if trend_to_date is not None:
            pay_clauses.append(f"{rec_date_sql} <= %s")
            pay_params.extend([tz_safe, tz_safe, trend_to_date])

        slice_ay_clauses = ["1=1"]
        slice_ay_params: list[Any] = []
        if academic_year_id is not None:
            slice_ay_clauses.append("sl.ay_id = %s")
            slice_ay_params.append(academic_year_id)

        collection_slice_rows = self.fetch_all(
            cur,
            f"""
            WITH eligible_payments AS (
                SELECT p.id, p.school_id, p.payment_mode, p.advance_amount, p.advance_student_id,
                       p.academic_year_id,
                       {rec_date_sql} AS op_date
                FROM payments p
                WHERE {' AND '.join(pay_clauses)}
            ),
            raw_slices AS (
                SELECT ep.op_date, ep.id AS payment_id, r.id AS receipt_id, ep.payment_mode,
                       fi.academic_year_id AS ay_id,
                       COALESCE(TO_CHAR(COALESCE(bp.start_date, bp_code.start_date), 'YYYY-MM'), UPPER(fi.billing_period)) AS inv_period_ym,
                       pa.allocated_amount AS alloc_amt,
                       0.00::numeric(12,2) AS adv_amt
                FROM eligible_payments ep
                JOIN payment_allocations pa
                  ON pa.school_id = ep.school_id AND pa.payment_id = ep.id
                JOIN fee_invoices fi
                  ON fi.school_id = pa.school_id AND fi.id = pa.invoice_id
                LEFT JOIN billing_periods bp
                  ON bp.school_id = fi.school_id AND bp.id = fi.billing_period_id
                LEFT JOIN billing_periods bp_code
                  ON fi.billing_period_id IS NULL
                 AND bp_code.school_id = fi.school_id
                 AND bp_code.academic_year_id = fi.academic_year_id
                 AND UPPER(bp_code.period_code) = UPPER(fi.billing_period)
                LEFT JOIN receipts r
                  ON r.school_id = ep.school_id AND r.payment_id = ep.id
                UNION ALL
                SELECT ep.op_date, ep.id AS payment_id, r.id AS receipt_id, ep.payment_mode,
                       COALESCE(sac.academic_year_id, ep.academic_year_id) AS ay_id,
                       NULL::text AS inv_period_ym,
                       0.00::numeric(12,2) AS alloc_amt,
                       ep.advance_amount AS adv_amt
                FROM eligible_payments ep
                LEFT JOIN student_advance_credits sac
                  ON sac.school_id = ep.school_id AND sac.source_payment_id = ep.id
                LEFT JOIN receipts r
                  ON r.school_id = ep.school_id AND r.payment_id = ep.id
                WHERE ep.advance_amount > 0
            )
            SELECT sl.op_date,
                   sl.payment_id::text,
                   sl.receipt_id::text,
                   sl.payment_mode,
                   sl.inv_period_ym,
                   COALESCE(SUM(sl.alloc_amt), 0.00),
                   COALESCE(SUM(sl.adv_amt), 0.00)
            FROM raw_slices sl
            WHERE {' AND '.join(slice_ay_clauses)}
            GROUP BY 1, 2, 3, 4, 5
            ORDER BY 1 ASC, 2 ASC;
            """,
            tuple([*pay_params, *slice_ay_params]),
        )

        # 2B. Separate check for all payments ever allocated to the selected billing month (even if paid in another month!)
        allocated_to_period_total = ZERO
        if period_month_code:
            per_clauses = ["p.school_id = %s", _CONFIRMED_PAYMENT_FILTER_SQL]
            per_params: list[Any] = [school_id]
            if cashier_actor_id is not None:
                per_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
                per_params.append(cashier_actor_id)
            if academic_year_id is not None:
                per_clauses.append("fi.academic_year_id = %s")
                per_params.append(academic_year_id)
            per_clauses.append(
                "(COALESCE(TO_CHAR(COALESCE(bp.start_date, bp_code.start_date), 'YYYY-MM'), UPPER(fi.billing_period)) = UPPER(%s))"
            )
            per_params.append(period_month_code)
            per_row = self.fetch_one(
                cur,
                f"""
                SELECT COALESCE(SUM(pa.allocated_amount), 0.00)
                FROM payment_allocations pa
                JOIN payments p
                  ON p.school_id = pa.school_id AND p.id = pa.payment_id
                JOIN fee_invoices fi
                  ON fi.school_id = pa.school_id AND fi.id = pa.invoice_id
                LEFT JOIN billing_periods bp
                  ON bp.school_id = fi.school_id AND bp.id = fi.billing_period_id
                LEFT JOIN billing_periods bp_code
                  ON fi.billing_period_id IS NULL
                 AND bp_code.school_id = fi.school_id
                 AND bp_code.academic_year_id = fi.academic_year_id
                 AND UPPER(bp_code.period_code) = UPPER(fi.billing_period)
                WHERE {' AND '.join(per_clauses)};
                """,
                tuple(per_params),
            )
            allocated_to_period_total = to_money(per_row[0]) if per_row and per_row[0] is not None else ZERO

        # 3. Refunds in trend window
        rf_clauses = ["rf.school_id = %s", "rf.status = 'PROCESSED'"]
        rf_params: list[Any] = [tz_safe, school_id]
        if cashier_actor_id is not None:
            rf_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            rf_params.append(cashier_actor_id)
        if trend_from_date is not None:
            rf_clauses.append(f"(rf.processed_at AT TIME ZONE %s)::date >= %s")
            rf_params.extend([tz_safe, trend_from_date])
        if trend_to_date is not None:
            rf_clauses.append(f"(rf.processed_at AT TIME ZONE %s)::date <= %s")
            rf_params.extend([tz_safe, trend_to_date])
        if academic_year_id is not None:
            rf_clauses.append("COALESCE(fi.academic_year_id, sac.academic_year_id, p.academic_year_id) = %s")
            rf_params.append(academic_year_id)

        refund_rows = self.fetch_all(
            cur,
            f"""
            SELECT (rf.processed_at AT TIME ZONE %s)::date AS op_date,
                   p.payment_mode,
                   COUNT(rf.id),
                   COALESCE(SUM(rf.amount), 0.00)
            FROM refunds rf
            JOIN payments p
              ON p.school_id = rf.school_id AND p.id = rf.payment_id
            LEFT JOIN fee_invoices fi
              ON fi.school_id = rf.school_id AND fi.id = rf.invoice_id
            LEFT JOIN student_advance_credits sac
              ON sac.school_id = p.school_id AND sac.source_payment_id = p.id AND rf.invoice_id IS NULL
            WHERE {' AND '.join(rf_clauses)}
            GROUP BY 1, 2
            ORDER BY 1 ASC;
            """,
            tuple(rf_params),
        )

        # 4. Reversals & post-clearance bounces in trend window
        rev_dt_sql = f"CASE WHEN p.status = 'REVERSED' THEN (p.reversed_at AT TIME ZONE %s)::date ELSE {bnc_date_sql} END"
        rev_clauses = [
            "p.school_id = %s",
            "(p.status = 'REVERSED' OR (p.status = 'BOUNCED' AND (p.cleared_at IS NOT NULL OR p.cleared_date IS NOT NULL)))",
        ]
        rev_params: list[Any] = [tz_safe, tz_safe, school_id]
        if cashier_actor_id is not None:
            rev_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            rev_params.append(cashier_actor_id)
        if trend_from_date is not None:
            rev_clauses.append(f"{rev_dt_sql} >= %s")
            rev_params.extend([tz_safe, tz_safe, trend_from_date])
        if trend_to_date is not None:
            rev_clauses.append(f"{rev_dt_sql} <= %s")
            rev_params.extend([tz_safe, tz_safe, trend_to_date])

        rev_slice_clauses = ["1=1"]
        rev_slice_params: list[Any] = []
        if academic_year_id is not None:
            rev_slice_clauses.append("sl.ay_id = %s")
            rev_slice_params.append(academic_year_id)

        reversal_rows = self.fetch_all(
            cur,
            f"""
            WITH rev_payments AS (
                SELECT p.id, p.school_id, p.status, p.payment_mode, p.advance_amount, p.academic_year_id,
                       {rev_dt_sql} AS op_date
                FROM payments p
                WHERE {' AND '.join(rev_clauses)}
            ),
            raw_rev AS (
                SELECT rp.op_date, rp.status, rp.payment_mode, fi.academic_year_id AS ay_id, pa.allocated_amount AS amt
                FROM rev_payments rp
                JOIN payment_allocations pa
                  ON pa.school_id = rp.school_id AND pa.payment_id = rp.id
                JOIN fee_invoices fi
                  ON fi.school_id = pa.school_id AND fi.id = pa.invoice_id
                UNION ALL
                SELECT rp.op_date, rp.status, rp.payment_mode, COALESCE(sac.academic_year_id, rp.academic_year_id) AS ay_id, rp.advance_amount AS amt
                FROM rev_payments rp
                LEFT JOIN student_advance_credits sac
                  ON sac.school_id = rp.school_id AND sac.source_payment_id = rp.id
                WHERE rp.advance_amount > 0
            )
            SELECT sl.op_date, sl.status, sl.payment_mode, COALESCE(SUM(sl.amt), 0.00)
            FROM raw_rev sl
            WHERE {' AND '.join(rev_slice_clauses)}
            GROUP BY 1, 2, 3
            ORDER BY 1 ASC;
            """,
            tuple([*rev_params, *rev_slice_params]),
        )

        # 5. Pending cheques (current stock, excluding clearance)
        pc_clauses = ["p.school_id = %s", "p.payment_mode = 'CHEQUE'", "p.status = 'PENDING'"]
        pc_params: list[Any] = [school_id]
        if cashier_actor_id is not None:
            pc_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            pc_params.append(cashier_actor_id)
        if academic_year_id is not None:
            pc_clauses.append("p.academic_year_id = %s")
            pc_params.append(academic_year_id)
        pc_row = self.fetch_one(
            cur,
            f"SELECT COUNT(p.id), COALESCE(SUM(p.total_amount), 0.00) FROM payments p WHERE {' AND '.join(pc_clauses)};",
            tuple(pc_params),
        )
        pending_cheque_count = int(pc_row[0]) if pc_row else 0
        pending_cheque_amount = to_money(pc_row[1]) if pc_row and pc_row[1] is not None else ZERO

        # 6. Recent collections matching selected transaction date & session scope
        rec_clauses = ["p.school_id = %s"]
        rec_params: list[Any] = [tz_safe, tz_safe, school_id]
        if cashier_actor_id is not None:
            rec_clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            rec_params.append(cashier_actor_id)
        if tx_from_date is not None:
            rec_clauses.append(f"COALESCE({rec_date_sql}, (p.paid_at AT TIME ZONE %s)::date) >= %s")
            rec_params.extend([tz_safe, tz_safe, tz_safe, tx_from_date])
        if tx_to_date is not None:
            rec_clauses.append(f"COALESCE({rec_date_sql}, (p.paid_at AT TIME ZONE %s)::date) <= %s")
            rec_params.extend([tz_safe, tz_safe, tz_safe, tx_to_date])
        if academic_year_id is not None:
            rec_clauses.append(
                "(p.academic_year_id = %s OR EXISTS (SELECT 1 FROM payment_allocations pa2 JOIN fee_invoices fi2 ON fi2.school_id = pa2.school_id AND fi2.id = pa2.invoice_id WHERE pa2.school_id = p.school_id AND pa2.payment_id = p.id AND fi2.academic_year_id = %s))"
            )
            rec_params.extend([academic_year_id, academic_year_id])

        recent_rows = self.fetch_all(
            cur,
            f"""
            SELECT p.id::text,
                   r.id::text,
                   r.receipt_no,
                   p.payment_no,
                   p.paid_at,
                   {rec_date_sql} AS op_date,
                   r.payer_name,
                   p.primary_student_id::text,
                   COALESCE(st.full_name, ast.full_name) AS student_name,
                   p.payment_mode,
                   p.total_amount,
                   p.is_family_payment,
                   (p.allocated_amount = 0 AND p.advance_amount > 0) AS is_advance_only,
                   p.status
            FROM payments p
            LEFT JOIN receipts r
              ON r.school_id = p.school_id AND r.payment_id = p.id
            LEFT JOIN students st
              ON st.school_id = p.school_id AND st.id = p.primary_student_id
            LEFT JOIN students ast
              ON ast.school_id = p.school_id AND ast.id = p.advance_student_id
            WHERE {' AND '.join(rec_clauses)}
            ORDER BY p.paid_at DESC, p.id DESC
            LIMIT 10;
            """,
            tuple(rec_params),
        )

        return {
            "invoice_rows": invoice_rows,
            "available_advance_balance": avail_adv_total,
            "collection_slice_rows": collection_slice_rows,
            "allocated_to_period_total": allocated_to_period_total,
            "refund_rows": refund_rows,
            "reversal_rows": reversal_rows,
            "pending_cheque_count": pending_cheque_count,
            "pending_cheque_amount": pending_cheque_amount,
            "recent_rows": recent_rows,
        }
