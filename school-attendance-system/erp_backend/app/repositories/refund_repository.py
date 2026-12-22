"""School-scoped repository for refund eligibility, requests, approvals, cancellations, and completion (Steps 9F.2–9F.3)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.repositories.base import BaseRepository
from app.repositories.payment_repository import PaymentIdempotencyRow, _escape_like_bang
from app.services.billing_math import ZERO, to_money


@dataclass(frozen=True)
class RefundInvoiceStateRow:
    """Locked invoice state for Step 9F.3 invoice-allocated refund settlement."""

    id: str
    invoice_no: str
    student_id: str
    academic_year_id: str
    total_amount: Decimal
    paid_amount: Decimal
    adjusted_amount: Decimal
    status: str
    due_date: date


@dataclass(frozen=True)
class RefundReceiptSummaryRow:
    """Immutable receipt metadata linked to a refunded payment."""

    id: str
    receipt_no: str
    status: str
    total_amount: Decimal
    issued_at: datetime


@dataclass(frozen=True)
class RefundPaymentContextRow:
    """Locked or inspected parent payment context for refund eligibility and validation."""

    id: str
    school_id: str
    payment_no: str
    primary_student_id: str | None
    payer_guardian_id: str | None
    advance_student_id: str | None
    is_family_payment: bool
    academic_year_id: str | None
    total_amount: Decimal
    allocated_amount: Decimal
    advance_amount: Decimal
    refunded_amount: Decimal
    payment_mode: str
    status: str
    collected_by: str
    collected_by_role: str
    paid_at: datetime
    payer_name: str
    primary_student_code: str | None = None
    primary_student_name: str | None = None
    advance_student_code: str | None = None
    advance_student_name: str | None = None


@dataclass(frozen=True)
class RefundAllocationTargetRow:
    """Payment allocation row joined with invoice/student state for per-target refund attribution."""

    allocation_id: str
    payment_id: str
    student_id: str
    student_code: str
    admission_no: str | None
    student_name: str
    invoice_id: str
    invoice_no: str
    academic_year_id: str | None
    academic_year_code: str | None
    allocated_amount: Decimal
    invoice_total_amount: Decimal
    invoice_paid_amount: Decimal
    invoice_adjusted_amount: Decimal
    invoice_status: str


@dataclass(frozen=True)
class RefundAdvanceCreditRow:
    """Linked advance credit row for refund validation on advance portions."""

    id: str
    source_payment_id: str
    student_id: str
    student_code: str | None
    student_name: str | None
    academic_year_id: str | None
    original_amount: Decimal
    utilized_amount: Decimal
    refunded_amount: Decimal
    reversed_amount: Decimal
    status: str


@dataclass(frozen=True)
class RefundRecordRow:
    """Joined school-scoped refund record with student, invoice, payment, and actor context."""

    id: str
    school_id: str
    refund_no: str
    payment_id: str
    payment_no: str
    payment_mode: str
    payment_status: str
    payment_total_amount: Decimal
    payment_collected_by: str
    payment_collected_by_role: str
    student_id: str
    student_code: str | None
    student_admission_no: str | None
    student_name: str | None
    invoice_id: str | None
    invoice_no: str | None
    amount: Decimal
    refund_mode: str
    reference_no: str | None
    reason: str
    status: str
    idempotency_key: str | None
    requested_by: str
    requested_by_name: str | None
    requested_by_code: str | None
    approved_by: str | None
    approved_by_name: str | None
    approved_by_code: str | None
    rejected_by: str | None
    rejected_by_name: str | None
    rejected_by_code: str | None
    rejected_at: datetime | None
    rejection_reason: str | None
    completed_by: str | None
    completed_by_name: str | None
    completed_by_code: str | None
    processed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class RefundRepository(BaseRepository):
    """School-scoped parameterized SQL repository for Steps 9F.2–9F.3 refund workflows."""

    _REFUND_COLUMNS = """
        r.id::text,
        r.school_id::text,
        r.refund_no,
        r.payment_id::text,
        p.payment_no,
        p.payment_mode,
        p.status,
        p.total_amount,
        p.collected_by::text,
        p.collected_by_role,
        r.student_id::text,
        st.student_code,
        st.admission_no,
        st.full_name,
        r.invoice_id::text,
        inv.invoice_no,
        r.amount,
        r.refund_mode,
        r.reference_no,
        r.reason,
        r.status,
        r.idempotency_key,
        r.requested_by::text,
        COALESCE(req_eu.full_name, req_sr.full_name) AS requested_by_name,
        COALESCE(req_eu.user_code, req_sr.staff_code) AS requested_by_code,
        r.approved_by::text,
        COALESCE(app_sr.full_name, app_eu.full_name) AS approved_by_name,
        COALESCE(app_sr.staff_code, app_eu.user_code) AS approved_by_code,
        r.rejected_by::text,
        COALESCE(rej_eu.full_name, rej_sr.full_name) AS rejected_by_name,
        COALESCE(rej_eu.user_code, rej_sr.staff_code) AS rejected_by_code,
        r.rejected_at,
        r.rejection_reason,
        r.completed_by::text,
        COALESCE(comp_sr.full_name, comp_eu.full_name) AS completed_by_name,
        COALESCE(comp_sr.staff_code, comp_eu.user_code) AS completed_by_code,
        r.processed_at,
        r.created_at,
        r.updated_at
    """

    _REFUND_JOINS = """
        FROM refunds r
        JOIN payments p
          ON p.school_id = r.school_id
         AND p.id = r.payment_id
        LEFT JOIN students st
          ON st.school_id = r.school_id
         AND st.id = r.student_id
        LEFT JOIN fee_invoices inv
          ON inv.school_id = r.school_id
         AND inv.id = r.invoice_id
        LEFT JOIN erp_users req_eu
          ON req_eu.school_id = r.school_id
         AND req_eu.id = r.requested_by
        LEFT JOIN staff_registry req_sr
          ON req_sr.school_id = r.school_id
         AND req_sr.id = r.requested_by
        LEFT JOIN staff_registry app_sr
          ON app_sr.school_id = r.school_id
         AND app_sr.id = r.approved_by
        LEFT JOIN erp_users app_eu
          ON app_eu.school_id = r.school_id
         AND app_eu.id = r.approved_by
        LEFT JOIN erp_users rej_eu
          ON rej_eu.school_id = r.school_id
         AND rej_eu.id = r.rejected_by
        LEFT JOIN staff_registry rej_sr
          ON rej_sr.school_id = r.school_id
         AND rej_sr.id = r.rejected_by
        LEFT JOIN staff_registry comp_sr
          ON comp_sr.school_id = r.school_id
         AND comp_sr.id = r.completed_by
        LEFT JOIN erp_users comp_eu
          ON comp_eu.school_id = r.school_id
         AND comp_eu.id = r.completed_by
    """

    @staticmethod
    def _row_to_refund_record(row: tuple[Any, ...]) -> RefundRecordRow:
        return RefundRecordRow(
            id=row[0],
            school_id=row[1],
            refund_no=row[2],
            payment_id=row[3],
            payment_no=row[4],
            payment_mode=row[5],
            payment_status=row[6],
            payment_total_amount=to_money(row[7]),
            payment_collected_by=row[8],
            payment_collected_by_role=row[9],
            student_id=row[10],
            student_code=row[11],
            student_admission_no=row[12],
            student_name=row[13],
            invoice_id=row[14],
            invoice_no=row[15],
            amount=to_money(row[16]),
            refund_mode=row[17],
            reference_no=row[18],
            reason=row[19],
            status=row[20],
            idempotency_key=row[21],
            requested_by=row[22],
            requested_by_name=row[23],
            requested_by_code=row[24],
            approved_by=row[25],
            approved_by_name=row[26],
            approved_by_code=row[27],
            rejected_by=row[28],
            rejected_by_name=row[29],
            rejected_by_code=row[30],
            rejected_at=row[31],
            rejection_reason=row[32],
            completed_by=row[33],
            completed_by_name=row[34],
            completed_by_code=row[35],
            processed_at=row[36],
            created_at=row[37],
            updated_at=row[38],
        )

    def verify_active_actor(
        self,
        cur,
        school_id: str,
        actor_id: str,
        actor_role: str,
    ) -> tuple[str, str] | None:
        """Verify actor is currently active within school and return (full_name, actor_code)."""
        if actor_role == "CASHIER":
            row = self.fetch_one(
                cur,
                """
                SELECT full_name, user_code
                FROM erp_users
                WHERE school_id = %s AND id = %s AND role = 'CASHIER' AND status = 'active';
                """,
                (school_id, actor_id),
            )
            return (row[0], row[1]) if row else None

        row = self.fetch_one(
            cur,
            """
            SELECT full_name, staff_code
            FROM staff_registry
            WHERE school_id = %s AND id = %s AND role = %s AND LOWER(status) = 'active';
            """,
            (school_id, actor_id, actor_role),
        )
        return (row[0], row[1]) if row else None

    def lock_students_for_share(
        self,
        cur,
        school_id: str,
        student_ids: list[str],
    ) -> None:
        """Acquire deterministic FOR SHARE locks on target students before payments lock (Step 9D.6 compatibility)."""
        unique_ids = sorted({sid for sid in student_ids if sid})
        if not unique_ids:
            return
        cur.execute(
            """
            SELECT id
            FROM students
            WHERE school_id = %s
              AND id = ANY(%s::uuid[])
            ORDER BY id ASC
            FOR SHARE;
            """,
            (school_id, unique_ids),
        )
        cur.fetchall()

    def lock_students_for_update(
        self,
        cur,
        school_id: str,
        student_ids: list[str],
    ) -> None:
        """Acquire exclusive deterministic FOR UPDATE locks on target students before ledger writes."""
        unique_ids = sorted({sid for sid in student_ids if sid})
        if not unique_ids:
            return
        cur.execute(
            """
            SELECT id
            FROM students
            WHERE school_id = %s
              AND id = ANY(%s::uuid[])
            ORDER BY id ASC
            FOR UPDATE;
            """,
            (school_id, unique_ids),
        )
        cur.fetchall()

    def get_payment_for_refund(
        self,
        cur,
        school_id: str,
        payment_id: str,
        *,
        for_update: bool = False,
    ) -> RefundPaymentContextRow | None:
        lock_sql = " FOR UPDATE OF p" if for_update else ""
        row = self.fetch_one(
            cur,
            f"""
            SELECT
                p.id::text,
                p.school_id::text,
                p.payment_no,
                p.primary_student_id::text,
                p.payer_guardian_id::text,
                p.advance_student_id::text,
                p.is_family_payment,
                p.academic_year_id::text,
                p.total_amount,
                p.allocated_amount,
                p.advance_amount,
                p.refunded_amount,
                p.payment_mode,
                p.status,
                p.collected_by::text,
                p.collected_by_role,
                p.paid_at,
                (SELECT r.payer_name FROM receipts r WHERE r.school_id = p.school_id AND r.payment_id = p.id LIMIT 1),
                pst.student_code,
                pst.full_name,
                ast.student_code,
                ast.full_name
            FROM payments p
            LEFT JOIN students pst
              ON pst.school_id = p.school_id
             AND pst.id = p.primary_student_id
            LEFT JOIN students ast
              ON ast.school_id = p.school_id
             AND ast.id = p.advance_student_id
            WHERE p.school_id = %s
              AND p.id = %s{lock_sql};
            """,
            (school_id, payment_id),
        )
        if not row:
            return None
        return RefundPaymentContextRow(
            id=row[0],
            school_id=row[1],
            payment_no=row[2],
            primary_student_id=row[3],
            payer_guardian_id=row[4],
            advance_student_id=row[5],
            is_family_payment=bool(row[6]),
            academic_year_id=row[7],
            total_amount=to_money(row[8]),
            allocated_amount=to_money(row[9]),
            advance_amount=to_money(row[10]),
            refunded_amount=to_money(row[11]),
            payment_mode=row[12],
            status=row[13],
            collected_by=row[14],
            collected_by_role=row[15],
            paid_at=row[16],
            payer_name=row[17],
            primary_student_code=row[18],
            primary_student_name=row[19],
            advance_student_code=row[20],
            advance_student_name=row[21],
        )

    def list_payment_allocation_targets(
        self,
        cur,
        school_id: str,
        payment_id: str,
    ) -> list[RefundAllocationTargetRow]:
        rows = self.fetch_all(
            cur,
            """
            SELECT
                pa.id::text,
                pa.payment_id::text,
                pa.student_id::text,
                st.student_code,
                st.admission_no,
                st.full_name,
                pa.invoice_id::text,
                inv.invoice_no,
                inv.academic_year_id::text,
                ay.year_code,
                pa.allocated_amount,
                inv.total_amount,
                inv.paid_amount,
                inv.adjusted_amount,
                inv.status
            FROM payment_allocations pa
            JOIN students st
              ON st.school_id = pa.school_id
             AND st.id = pa.student_id
            JOIN fee_invoices inv
              ON inv.school_id = pa.school_id
             AND inv.id = pa.invoice_id
            LEFT JOIN academic_years ay
              ON ay.school_id = inv.school_id
             AND ay.id = inv.academic_year_id
            WHERE pa.school_id = %s
              AND pa.payment_id = %s
            ORDER BY pa.id ASC;
            """,
            (school_id, payment_id),
        )
        return [
            RefundAllocationTargetRow(
                allocation_id=r[0],
                payment_id=r[1],
                student_id=r[2],
                student_code=r[3],
                admission_no=r[4],
                student_name=r[5],
                invoice_id=r[6],
                invoice_no=r[7],
                academic_year_id=r[8],
                academic_year_code=r[9],
                allocated_amount=to_money(r[10]),
                invoice_total_amount=to_money(r[11]),
                invoice_paid_amount=to_money(r[12]),
                invoice_adjusted_amount=to_money(r[13]),
                invoice_status=r[14],
            )
            for r in rows
        ]

    def get_advance_credit_for_payment(
        self,
        cur,
        school_id: str,
        payment_id: str,
        *,
        for_update: bool = False,
    ) -> RefundAdvanceCreditRow | None:
        lock_sql = " FOR UPDATE OF sac" if for_update else ""
        row = self.fetch_one(
            cur,
            f"""
            SELECT
                sac.id::text,
                sac.source_payment_id::text,
                sac.student_id::text,
                st.student_code,
                st.full_name,
                sac.academic_year_id::text,
                sac.original_amount,
                sac.utilized_amount,
                sac.refunded_amount,
                sac.reversed_amount,
                sac.status
            FROM student_advance_credits sac
            LEFT JOIN students st
              ON st.school_id = sac.school_id
             AND st.id = sac.student_id
            WHERE sac.school_id = %s
              AND sac.source_payment_id = %s{lock_sql};
            """,
            (school_id, payment_id),
        )
        if not row:
            return None
        return RefundAdvanceCreditRow(
            id=row[0],
            source_payment_id=row[1],
            student_id=row[2],
            student_code=row[3],
            student_name=row[4],
            academic_year_id=row[5],
            original_amount=to_money(row[6]),
            utilized_amount=to_money(row[7]),
            refunded_amount=to_money(row[8]),
            reversed_amount=to_money(row[9]),
            status=row[10],
        )

    def list_payment_refund_summaries(
        self,
        cur,
        school_id: str,
        payment_id: str,
    ) -> list[dict[str, Any]]:
        rows = self.fetch_all(
            cur,
            """
            SELECT
                r.id::text,
                r.refund_no,
                r.student_id::text,
                r.invoice_id::text,
                r.amount,
                r.refund_mode,
                r.status,
                r.created_at,
                r.processed_at
            FROM refunds r
            WHERE r.school_id = %s
              AND r.payment_id = %s
            ORDER BY r.created_at DESC, r.id DESC;
            """,
            (school_id, payment_id),
        )
        return [
            {
                "id": r[0],
                "refund_no": r[1],
                "student_id": r[2],
                "invoice_id": r[3],
                "amount": to_money(r[4]),
                "refund_mode": r[5],
                "status": r[6],
                "created_at": r[7],
                "processed_at": r[8],
            }
            for r in rows
        ]

    def get_active_refund_breakdown(
        self,
        cur,
        school_id: str,
        payment_id: str,
        *,
        exclude_refund_id: str | None = None,
    ) -> dict[str, Any]:
        """Aggregate active (REQUESTED, APPROVED, PROCESSED) refunds by payment, invoice, and advance."""
        params: list[Any] = [school_id, payment_id]
        excl_sql = ""
        if exclude_refund_id is not None:
            excl_sql = " AND r.id <> %s"
            params.append(exclude_refund_id)

        rows = self.fetch_all(
            cur,
            f"""
            SELECT
                r.invoice_id::text,
                r.status,
                COALESCE(SUM(r.amount), 0.00)
            FROM refunds r
            WHERE r.school_id = %s
              AND r.payment_id = %s
              AND r.status IN ('REQUESTED', 'APPROVED', 'PROCESSED'){excl_sql}
            GROUP BY r.invoice_id, r.status;
            """,
            tuple(params),
        )
        total_active = ZERO
        invoice_reserved: dict[str, Decimal] = {}
        invoice_processed: dict[str, Decimal] = {}
        advance_pending = ZERO
        advance_processed = ZERO

        for inv_id, status, raw_amt in rows:
            amt = to_money(raw_amt)
            total_active = to_money(total_active + amt)
            if inv_id is None:
                if status in ("REQUESTED", "APPROVED"):
                    advance_pending = to_money(advance_pending + amt)
                elif status == "PROCESSED":
                    advance_processed = to_money(advance_processed + amt)
            else:
                if status in ("REQUESTED", "APPROVED"):
                    invoice_reserved[inv_id] = to_money(invoice_reserved.get(inv_id, ZERO) + amt)
                elif status == "PROCESSED":
                    invoice_processed[inv_id] = to_money(invoice_processed.get(inv_id, ZERO) + amt)

        return {
            "total_active": total_active,
            "invoice_reserved": invoice_reserved,
            "invoice_processed": invoice_processed,
            "advance_pending": advance_pending,
            "advance_processed": advance_processed,
        }

    def get_refund_by_idempotency_key(
        self,
        cur,
        school_id: str,
        idempotency_key: str,
    ) -> RefundRecordRow | None:
        row = self.fetch_one(
            cur,
            f"""
            SELECT {self._REFUND_COLUMNS}
            {self._REFUND_JOINS}
            WHERE r.school_id = %s
              AND r.idempotency_key = %s;
            """,
            (school_id, idempotency_key),
        )
        return self._row_to_refund_record(row) if row else None

    def create_refund_record(
        self,
        cur,
        *,
        school_id: str,
        refund_no: str,
        payment_id: str,
        student_id: str,
        invoice_id: str | None,
        amount: Decimal,
        refund_mode: str,
        reference_no: str | None,
        reason: str,
        requested_by: str,
        idempotency_key: str,
    ) -> str:
        row = self.fetch_one(
            cur,
            """
            INSERT INTO refunds (
                school_id, refund_no, payment_id, student_id, invoice_id,
                amount, refund_mode, reference_no, reason, status,
                requested_by, idempotency_key
            ) VALUES (
                %s, %s, %s, %s, %s,
                %s, %s, %s, %s, 'REQUESTED',
                %s, %s
            )
            RETURNING id::text;
            """,
            (
                school_id,
                refund_no,
                payment_id,
                student_id,
                invoice_id,
                amount,
                refund_mode,
                reference_no,
                reason,
                requested_by,
                idempotency_key,
            ),
        )
        return row[0]

    def get_refund_detail(
        self,
        cur,
        school_id: str,
        refund_id: str,
        *,
        for_update: bool = False,
    ) -> RefundRecordRow | None:
        lock_sql = " FOR UPDATE OF r" if for_update else ""
        row = self.fetch_one(
            cur,
            f"""
            SELECT {self._REFUND_COLUMNS}
            {self._REFUND_JOINS}
            WHERE r.school_id = %s
              AND r.id = %s{lock_sql};
            """,
            (school_id, refund_id),
        )
        return self._row_to_refund_record(row) if row else None

    def approve_refund_record(
        self,
        cur,
        *,
        school_id: str,
        refund_id: str,
        approved_by: str,
    ) -> bool:
        cur.execute(
            """
            UPDATE refunds
            SET status = 'APPROVED',
                approved_by = %s
            WHERE school_id = %s
              AND id = %s
              AND status = 'REQUESTED';
            """,
            (approved_by, school_id, refund_id),
        )
        return cur.rowcount == 1

    def reject_refund_record(
        self,
        cur,
        *,
        school_id: str,
        refund_id: str,
        rejected_by: str,
        rejection_reason: str,
    ) -> bool:
        cur.execute(
            """
            UPDATE refunds
            SET status = 'REJECTED',
                rejected_by = %s,
                rejected_at = NOW(),
                rejection_reason = %s
            WHERE school_id = %s
              AND id = %s
              AND status IN ('REQUESTED', 'APPROVED');
            """,
            (rejected_by, rejection_reason, school_id, refund_id),
        )
        return cur.rowcount == 1

    @staticmethod
    def _build_list_where(
        school_id: str,
        *,
        payment_id: str | None = None,
        student_id: str | None = None,
        invoice_id: str | None = None,
        status: str | None = None,
        refund_mode: str | None = None,
        refund_no: str | None = None,
        requested_by: str | None = None,
        from_date: date | None = None,
        to_date: date | None = None,
    ) -> tuple[str, list[Any]]:
        clauses = ["r.school_id = %s"]
        params: list[Any] = [school_id]

        if payment_id:
            clauses.append("r.payment_id = %s")
            params.append(payment_id)
        if student_id:
            clauses.append("r.student_id = %s")
            params.append(student_id)
        if invoice_id:
            clauses.append("r.invoice_id = %s")
            params.append(invoice_id)
        if status:
            clauses.append("r.status = %s")
            params.append(status)
        if refund_mode:
            clauses.append("r.refund_mode = %s")
            params.append(refund_mode)
        if refund_no:
            clauses.append("r.refund_no ILIKE %s ESCAPE '!'")
            params.append(f"%{_escape_like_bang(refund_no)}%")
        if requested_by:
            clauses.append("r.requested_by = %s")
            params.append(requested_by)
        if from_date:
            clauses.append("r.created_at::date >= %s")
            params.append(from_date)
        if to_date:
            clauses.append("r.created_at::date <= %s")
            params.append(to_date)

        return " WHERE " + " AND ".join(clauses), params

    def count_refunds(
        self,
        cur,
        school_id: str,
        **filters: Any,
    ) -> int:
        where_sql, params = self._build_list_where(school_id, **filters)
        row = self.fetch_one(
            cur,
            f"SELECT COUNT(*) FROM refunds r {where_sql};",
            tuple(params),
        )
        return int(row[0]) if row else 0

    def list_refunds(
        self,
        cur,
        school_id: str,
        *,
        limit: int = 20,
        offset: int = 0,
        **filters: Any,
    ) -> list[RefundRecordRow]:
        where_sql, params = self._build_list_where(school_id, **filters)
        params.extend([limit, offset])
        rows = self.fetch_all(
            cur,
            f"""
            SELECT {self._REFUND_COLUMNS}
            {self._REFUND_JOINS}
            {where_sql}
            ORDER BY r.created_at DESC, r.id DESC
            LIMIT %s OFFSET %s;
            """,
            tuple(params),
        )
        return [self._row_to_refund_record(r) for r in rows]

    def get_server_timestamp(self, cur) -> datetime:
        row = self.fetch_one(cur, "SELECT CURRENT_TIMESTAMP;")
        return row[0]

    def reserve_completion_idempotency_key(
        self,
        cur,
        *,
        school_id: str,
        idempotency_key: str,
        request_hash: str,
        expires_at: datetime,
    ) -> str | None:
        row = self.fetch_one(
            cur,
            """
            INSERT INTO payment_idempotency_keys (
                school_id, idempotency_key, request_hash, expires_at
            ) VALUES (%s, %s, %s, %s)
            ON CONFLICT (school_id, idempotency_key) DO NOTHING
            RETURNING id::text;
            """,
            (school_id, idempotency_key, request_hash, expires_at),
        )
        return row[0] if row else None

    def get_completion_idempotency_key(
        self,
        cur,
        school_id: str,
        idempotency_key: str,
        *,
        for_update: bool = True,
    ) -> PaymentIdempotencyRow | None:
        lock_sql = " FOR UPDATE" if for_update else ""
        row = self.fetch_one(
            cur,
            f"""
            SELECT id::text, school_id::text, idempotency_key, request_hash,
                   payment_id::text, response_status, response_body,
                   expires_at, created_at
            FROM payment_idempotency_keys
            WHERE school_id = %s AND idempotency_key = %s{lock_sql};
            """,
            (school_id, idempotency_key),
        )
        if row is None:
            return None
        return PaymentIdempotencyRow(
            id=row[0],
            school_id=row[1],
            idempotency_key=row[2],
            request_hash=row[3],
            payment_id=row[4],
            response_status=int(row[5]) if row[5] is not None else None,
            response_body=dict(row[6]) if row[6] is not None else None,
            expires_at=row[7],
            created_at=row[8],
        )

    def save_completion_idempotency_response(
        self,
        cur,
        *,
        school_id: str,
        idempotency_row_id: str,
        payment_id: str,
        response_status: int,
        response_body: dict[str, Any],
    ) -> None:
        cur.execute(
            """
            UPDATE payment_idempotency_keys
            SET payment_id = %s,
                response_status = %s,
                response_body = %s::jsonb
            WHERE school_id = %s AND id = %s;
            """,
            (payment_id, response_status, json.dumps(response_body, sort_keys=True), school_id, idempotency_row_id),
        )

    def lock_invoice_for_refund(
        self,
        cur,
        school_id: str,
        invoice_id: str,
    ) -> RefundInvoiceStateRow | None:
        row = self.fetch_one(
            cur,
            """
            SELECT
                fi.id::text,
                fi.invoice_no,
                fi.student_id::text,
                fi.academic_year_id::text,
                fi.total_amount,
                fi.paid_amount,
                fi.adjusted_amount,
                fi.status,
                fi.due_date
            FROM fee_invoices fi
            WHERE fi.school_id = %s
              AND fi.id = %s
            FOR UPDATE OF fi;
            """,
            (school_id, invoice_id),
        )
        if not row:
            return None
        return RefundInvoiceStateRow(
            id=row[0],
            invoice_no=row[1],
            student_id=row[2],
            academic_year_id=row[3],
            total_amount=to_money(row[4]),
            paid_amount=to_money(row[5]),
            adjusted_amount=to_money(row[6]),
            status=row[7],
            due_date=row[8],
        )

    def get_receipt_summary_for_payment(
        self,
        cur,
        school_id: str,
        payment_id: str,
        *,
        for_share: bool = False,
    ) -> RefundReceiptSummaryRow | None:
        lock_sql = " FOR SHARE OF r" if for_share else ""
        row = self.fetch_one(
            cur,
            f"""
            SELECT r.id::text, r.receipt_no, r.status, r.total_amount, r.issued_at
            FROM receipts r
            WHERE r.school_id = %s
              AND r.payment_id = %s{lock_sql};
            """,
            (school_id, payment_id),
        )
        if not row:
            return None
        return RefundReceiptSummaryRow(
            id=row[0],
            receipt_no=row[1],
            status=row[2],
            total_amount=to_money(row[3]),
            issued_at=row[4],
        )

    def get_origin_credit_ledger_academic_year_id(
        self,
        cur,
        school_id: str,
        credit_id: str,
    ) -> str | None:
        row = self.fetch_one(
            cur,
            """
            SELECT academic_year_id::text
            FROM student_fee_ledger
            WHERE school_id = %s
              AND reference_type = 'ADVANCE'
              AND reference_id = %s
              AND entry_type = 'ADVANCE_CREDIT'
            ORDER BY posted_at DESC, id DESC
            LIMIT 1;
            """,
            (school_id, credit_id),
        )
        return row[0] if row else None

    def get_fallback_academic_year_id(
        self,
        cur,
        school_id: str,
    ) -> str | None:
        row = self.fetch_one(
            cur,
            """
            SELECT id::text
            FROM academic_years
            WHERE school_id = %s
            ORDER BY is_current DESC, start_date DESC, created_at DESC
            LIMIT 1;
            """,
            (school_id,),
        )
        return row[0] if row else None

    def complete_refund_record(
        self,
        cur,
        *,
        school_id: str,
        refund_id: str,
        refund_mode: str,
        reference_no: str | None,
        completed_by: str,
        processed_at: datetime,
    ) -> bool:
        cur.execute(
            """
            UPDATE refunds
            SET status = 'PROCESSED',
                refund_mode = %s,
                reference_no = %s,
                completed_by = %s,
                processed_at = %s
            WHERE school_id = %s
              AND id = %s
              AND status = 'APPROVED';
            """,
            (refund_mode, reference_no, completed_by, processed_at, school_id, refund_id),
        )
        return cur.rowcount == 1

    def update_payment_refund_totals(
        self,
        cur,
        *,
        school_id: str,
        payment_id: str,
        new_refunded_amount: Decimal,
        new_status: str,
    ) -> bool:
        cur.execute(
            """
            UPDATE payments
            SET refunded_amount = %s,
                status = %s
            WHERE school_id = %s
              AND id = %s
              AND status IN ('COMPLETED', 'PARTIALLY_REFUNDED');
            """,
            (new_refunded_amount, new_status, school_id, payment_id),
        )
        return cur.rowcount == 1

    def update_invoice_refund_balance(
        self,
        cur,
        *,
        school_id: str,
        invoice_id: str,
        new_paid_amount: Decimal,
        new_status: str,
    ) -> None:
        cur.execute(
            """
            UPDATE fee_invoices
            SET paid_amount = %s,
                status = %s
            WHERE school_id = %s
              AND id = %s;
            """,
            (new_paid_amount, new_status, school_id, invoice_id),
        )

    def update_advance_credit_refund_balance(
        self,
        cur,
        *,
        school_id: str,
        credit_id: str,
        new_refunded_amount: Decimal,
        new_status: str,
    ) -> None:
        cur.execute(
            """
            UPDATE student_advance_credits
            SET refunded_amount = %s,
                status = %s
            WHERE school_id = %s
              AND id = %s;
            """,
            (new_refunded_amount, new_status, school_id, credit_id),
        )

    def get_latest_student_ledger_balance(
        self,
        cur,
        school_id: str,
        student_id: str,
    ) -> Decimal:
        row = self.fetch_one(
            cur,
            """
            SELECT balance_after
            FROM student_fee_ledger
            WHERE school_id = %s AND student_id = %s
            ORDER BY posted_at DESC, created_at DESC, id DESC
            LIMIT 1;
            """,
            (school_id, student_id),
        )
        return to_money(row[0]) if row else ZERO

    def append_refund_ledger_entry(
        self,
        cur,
        *,
        school_id: str,
        student_id: str,
        academic_year_id: str,
        amount: Decimal,
        balance_after: Decimal,
        refund_id: str,
        refund_no: str,
        description: str,
        posted_by: str,
        posted_at: datetime,
    ) -> None:
        cur.execute(
            """
            INSERT INTO student_fee_ledger (
                school_id, student_id, academic_year_id, entry_type, direction,
                amount, balance_after, reference_type, reference_id, reference_code,
                description, posted_by, posted_at
            ) VALUES (
                %s, %s, %s, 'REFUND', 'DEBIT',
                %s, %s, 'REFUND', %s, %s,
                %s, %s, %s
            );
            """,
            (
                school_id,
                student_id,
                academic_year_id,
                amount,
                balance_after,
                refund_id,
                refund_no,
                description,
                posted_by,
                posted_at,
            ),
        )
