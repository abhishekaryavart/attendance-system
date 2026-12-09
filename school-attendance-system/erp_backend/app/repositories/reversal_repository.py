"""School-scoped repository for payment reversal eligibility and atomic reversals (Step 9F.4)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.repositories.base import BaseRepository
from app.repositories.payment_repository import PaymentIdempotencyRow
from app.services.billing_math import ZERO, to_money


@dataclass(frozen=True)
class ReversalPaymentRow:
    """Authoritative parent payment header for reversal validation and execution."""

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
    cleared_at: datetime | None
    reversed_at: datetime | None
    reversed_by: str | None
    reversed_by_name: str | None
    reversed_by_code: str | None
    reversal_reason: str | None
    reversal_idempotency_key: str | None


@dataclass(frozen=True)
class ReversalAllocationRow:
    """Append-only payment allocation row joined with target student and invoice metadata."""

    id: str
    payment_id: str
    student_id: str
    student_code: str
    student_name: str
    invoice_id: str
    invoice_no: str
    academic_year_id: str
    academic_year_code: str | None
    allocated_amount: Decimal


@dataclass(frozen=True)
class ReversalInvoiceRow:
    """Locked fee_invoices target row for reversal paid_amount and status restoration."""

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
class ReversalCreditRow:
    """Locked student_advance_credits row linked to the payment."""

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
class ReversalReceiptRow:
    """Locked receipt row linked to the payment."""

    id: str
    receipt_no: str
    total_amount: Decimal
    status: str
    issued_at: datetime
    void_reason: str | None
    voided_by: str | None
    voided_at: datetime | None


@dataclass(frozen=True)
class ReversalRefundDependencyCounts:
    """Counts and sums of blocking refunds linked to a payment."""

    requested_count: int
    approved_count: int
    processed_count: int
    active_or_processed_sum: Decimal


class PaymentReversalRepository(BaseRepository):
    """Parameterized school-scoped PostgreSQL repository for Step 9F.4 payment reversal."""

    def verify_active_actor(
        self,
        cur,
        school_id: str,
        actor_id: str,
        actor_role: str,
    ) -> tuple[str, str] | None:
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

    def get_server_timestamp(self, cur) -> datetime:
        row = self.fetch_one(cur, "SELECT CURRENT_TIMESTAMP;")
        return row[0]

    def reserve_idempotency_key(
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

    def get_idempotency_key(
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

    def save_idempotency_response(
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

    def get_payment_for_reversal(
        self,
        cur,
        school_id: str,
        payment_id: str,
        *,
        for_update: bool = False,
    ) -> ReversalPaymentRow | None:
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
                p.cleared_at,
                p.reversed_at,
                p.reversed_by::text,
                COALESCE(rev_sr.full_name, rev_eu.full_name) AS reversed_by_name,
                COALESCE(rev_sr.staff_code, rev_eu.user_code) AS reversed_by_code,
                p.reversal_reason,
                p.reversal_idempotency_key
            FROM payments p
            LEFT JOIN staff_registry rev_sr
              ON rev_sr.school_id = p.school_id
             AND rev_sr.id = p.reversed_by
            LEFT JOIN erp_users rev_eu
              ON rev_eu.school_id = p.school_id
             AND rev_eu.id = p.reversed_by
            WHERE p.school_id = %s
              AND p.id = %s{lock_sql};
            """,
            (school_id, payment_id),
        )
        if not row:
            return None
        return ReversalPaymentRow(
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
            cleared_at=row[17],
            reversed_at=row[18],
            reversed_by=row[19],
            reversed_by_name=row[20],
            reversed_by_code=row[21],
            reversal_reason=row[22],
            reversal_idempotency_key=row[23],
        )

    def list_payment_allocations(
        self,
        cur,
        school_id: str,
        payment_id: str,
    ) -> list[ReversalAllocationRow]:
        rows = self.fetch_all(
            cur,
            """
            SELECT
                pa.id::text,
                pa.payment_id::text,
                pa.student_id::text,
                st.student_code,
                st.full_name,
                pa.invoice_id::text,
                inv.invoice_no,
                inv.academic_year_id::text,
                ay.year_code,
                pa.allocated_amount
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
            ORDER BY pa.invoice_id ASC, pa.id ASC;
            """,
            (school_id, payment_id),
        )
        return [
            ReversalAllocationRow(
                id=r[0],
                payment_id=r[1],
                student_id=r[2],
                student_code=r[3],
                student_name=r[4],
                invoice_id=r[5],
                invoice_no=r[6],
                academic_year_id=r[7],
                academic_year_code=r[8],
                allocated_amount=to_money(r[9]),
            )
            for r in rows
        ]

    def lock_students_for_update(
        self,
        cur,
        school_id: str,
        student_ids: list[str],
    ) -> list[str]:
        """Acquire exclusive ascending-UUID FOR UPDATE locks on target student rows to serialize ledger writes."""
        ordered = sorted({sid for sid in student_ids if sid})
        if not ordered:
            return []
        rows = self.fetch_all(
            cur,
            """
            SELECT id::text
            FROM students
            WHERE school_id = %s
              AND id = ANY(%s::uuid[])
            ORDER BY id ASC
            FOR UPDATE;
            """,
            (school_id, ordered),
        )
        return [r[0] for r in rows]

    def get_advance_credit_for_payment(
        self,
        cur,
        school_id: str,
        payment_id: str,
        *,
        for_update: bool = False,
    ) -> ReversalCreditRow | None:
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
        return ReversalCreditRow(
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

    def get_invoices_by_ids(
        self,
        cur,
        school_id: str,
        invoice_ids: list[str],
        *,
        for_update: bool = False,
    ) -> list[ReversalInvoiceRow]:
        ordered = sorted({iid for iid in invoice_ids if iid})
        if not ordered:
            return []
        lock_sql = " FOR UPDATE OF fi" if for_update else ""
        rows = self.fetch_all(
            cur,
            f"""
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
              AND fi.id = ANY(%s::uuid[])
            ORDER BY fi.id ASC{lock_sql};
            """,
            (school_id, ordered),
        )
        return [
            ReversalInvoiceRow(
                id=r[0],
                invoice_no=r[1],
                student_id=r[2],
                academic_year_id=r[3],
                total_amount=to_money(r[4]),
                paid_amount=to_money(r[5]),
                adjusted_amount=to_money(r[6]),
                status=r[7],
                due_date=r[8],
            )
            for r in rows
        ]

    def get_refund_dependencies(
        self,
        cur,
        school_id: str,
        payment_id: str,
    ) -> ReversalRefundDependencyCounts:
        rows = self.fetch_all(
            cur,
            """
            SELECT status, COUNT(*), COALESCE(SUM(amount), 0.00)
            FROM refunds
            WHERE school_id = %s
              AND payment_id = %s
              AND status IN ('REQUESTED', 'APPROVED', 'PROCESSED')
            GROUP BY status;
            """,
            (school_id, payment_id),
        )
        req_cnt = 0
        app_cnt = 0
        proc_cnt = 0
        total_sum = ZERO
        for st, cnt, amt in rows:
            c = int(cnt)
            a = to_money(amt)
            if st == "REQUESTED":
                req_cnt = c
                total_sum = to_money(total_sum + a)
            elif st == "APPROVED":
                app_cnt = c
                total_sum = to_money(total_sum + a)
            elif st == "PROCESSED":
                proc_cnt = c
                total_sum = to_money(total_sum + a)
        return ReversalRefundDependencyCounts(
            requested_count=req_cnt,
            approved_count=app_cnt,
            processed_count=proc_cnt,
            active_or_processed_sum=total_sum,
        )

    def get_receipt_for_payment(
        self,
        cur,
        school_id: str,
        payment_id: str,
        *,
        for_update: bool = False,
    ) -> ReversalReceiptRow | None:
        lock_sql = " FOR UPDATE OF r" if for_update else ""
        row = self.fetch_one(
            cur,
            f"""
            SELECT r.id::text, r.receipt_no, r.total_amount, r.status,
                   r.issued_at, r.void_reason, r.voided_by::text, r.voided_at
            FROM receipts r
            WHERE r.school_id = %s
              AND r.payment_id = %s{lock_sql};
            """,
            (school_id, payment_id),
        )
        if not row:
            return None
        return ReversalReceiptRow(
            id=row[0],
            receipt_no=row[1],
            total_amount=to_money(row[2]),
            status=row[3],
            issued_at=row[4],
            void_reason=row[5],
            voided_by=row[6],
            voided_at=row[7],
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

    def get_fallback_academic_year_id(self, cur, school_id: str) -> str | None:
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
            WHERE school_id = %s
              AND student_id = %s
            ORDER BY posted_at DESC, created_at DESC, id DESC
            LIMIT 1;
            """,
            (school_id, student_id),
        )
        return to_money(row[0]) if row else ZERO

    def update_invoice_reversal_balance(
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

    def reverse_advance_credit(
        self,
        cur,
        *,
        school_id: str,
        credit_id: str,
        reversed_amount: Decimal,
    ) -> None:
        cur.execute(
            """
            UPDATE student_advance_credits
            SET reversed_amount = %s,
                status = 'REVERSED'
            WHERE school_id = %s
              AND id = %s
              AND status = 'AVAILABLE'
              AND utilized_amount = 0.00
              AND refunded_amount = 0.00;
            """,
            (reversed_amount, school_id, credit_id),
        )

    def append_reversal_ledger_entry(
        self,
        cur,
        *,
        school_id: str,
        student_id: str,
        academic_year_id: str,
        amount: Decimal,
        balance_after: Decimal,
        payment_id: str,
        payment_no: str,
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
                %s, %s, %s, 'REVERSAL', 'DEBIT',
                %s, %s, 'PAYMENT', %s, %s,
                %s, %s, %s
            );
            """,
            (
                school_id,
                student_id,
                academic_year_id,
                amount,
                balance_after,
                payment_id,
                payment_no,
                description,
                posted_by,
                posted_at,
            ),
        )

    def mark_payment_reversed(
        self,
        cur,
        *,
        school_id: str,
        payment_id: str,
        reversed_at: datetime,
        reversed_by: str,
        reversal_reason: str,
        reversal_idempotency_key: str,
    ) -> bool:
        cur.execute(
            """
            UPDATE payments
            SET status = 'REVERSED',
                reversed_at = %s,
                reversed_by = %s,
                reversal_reason = %s,
                reversal_idempotency_key = %s
            WHERE school_id = %s
              AND id = %s
              AND status = 'COMPLETED';
            """,
            (reversed_at, reversed_by, reversal_reason, reversal_idempotency_key, school_id, payment_id),
        )
        return cur.rowcount == 1

    def void_receipt(
        self,
        cur,
        *,
        school_id: str,
        receipt_id: str,
        void_reason: str,
        voided_by: str,
        voided_at: datetime,
    ) -> bool:
        cur.execute(
            """
            UPDATE receipts
            SET status = 'VOID',
                void_reason = %s,
                voided_by = %s,
                voided_at = %s
            WHERE school_id = %s
              AND id = %s
              AND status = 'ACTIVE';
            """,
            (void_reason, voided_by, voided_at, school_id, receipt_id),
        )
        return cur.rowcount == 1
