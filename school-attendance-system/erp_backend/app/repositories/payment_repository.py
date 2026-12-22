"""School-scoped repository for student payments, previews, idempotency, allocations, ledger, receipts & history (Steps 9C.2–9C.5)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.repositories.base import BaseRepository


def _escape_like_bang(term: str) -> str:
    return term.replace("!", "!!").replace("%", "!%").replace("_", "!_")


@dataclass(frozen=True)
class StudentPaymentIdentityRow:
    id: str
    school_id: str
    student_code: str
    admission_no: str | None
    full_name: str
    status: str


@dataclass(frozen=True)
class CurrentAcademicSessionRow:
    id: str
    year_code: str
    name: str
    start_date: date


@dataclass(frozen=True)
class CurrentStudentEnrollmentRow:
    enrollment_id: str
    academic_year_id: str
    academic_year_code: str
    academic_year_name: str
    is_current_year: bool
    class_id: str
    class_code: str
    class_name: str
    section_id: str | None
    section_name: str | None


@dataclass(frozen=True)
class OutstandingInvoiceRow:
    id: str
    school_id: str
    student_id: str
    invoice_no: str
    academic_year_id: str
    academic_year_code: str
    academic_year_name: str
    academic_year_start_date: date
    billing_period: str
    issue_date: date
    due_date: date
    total_amount: Decimal
    paid_amount: Decimal
    adjusted_amount: Decimal
    status: str
    updated_at: datetime
    academic_year_end_date: date | None = None
    academic_year_status: str | None = None
    billing_period_id: str | None = None
    billing_period_name: str | None = None
    billing_period_type: str | None = None
    billing_period_start_date: date | None = None
    billing_period_end_date: date | None = None
    discount_amount: Decimal = Decimal("0.00")


@dataclass(frozen=True)
class PaymentPreviewBatchRow:
    id: str
    school_id: str
    created_by: str
    created_by_role: str
    primary_student_id: str | None
    is_family_payment: bool
    payment_mode: str
    total_amount: Decimal
    allocated_amount: Decimal
    advance_amount: Decimal
    preview_hash: str
    state_fingerprint: str
    preview_payload: dict[str, Any]
    preview_expires_at: datetime
    status: str
    executed_payment_id: str | None
    executed_at: datetime | None
    created_at: datetime
    payer_guardian_id: str | None = None
    advance_student_id: str | None = None


@dataclass(frozen=True)
class PaymentIdempotencyRow:
    id: str
    school_id: str
    idempotency_key: str
    request_hash: str
    payment_id: str | None
    response_status: int | None
    response_body: dict[str, Any] | None
    expires_at: datetime
    created_at: datetime


@dataclass(frozen=True)
class PaymentHistoryRecordRow:
    id: str
    school_id: str
    payment_no: str
    primary_student_id: str | None
    student_code: str | None
    student_admission_no: str | None
    student_name: str | None
    is_family_payment: bool
    academic_year_id: str | None
    academic_year_code: str | None
    academic_year_name: str | None
    total_amount: Decimal
    allocated_amount: Decimal
    advance_amount: Decimal
    refunded_amount: Decimal
    payment_mode: str
    instrument_ref: str | None
    instrument_date: date | None
    bank_name: str | None
    status: str
    collected_by: str
    collected_by_role: str
    collector_name: str | None
    collector_code: str | None
    paid_at: datetime
    remarks: str | None
    reversed_at: datetime | None
    reversal_reason: str | None
    receipt_id: str | None
    receipt_no: str | None
    receipt_status: str | None
    receipt_payer_name: str | None
    receipt_issued_at: datetime | None
    payer_guardian_id: str | None = None
    guardian_name: str | None = None
    advance_student_id: str | None = None
    advance_student_code: str | None = None
    advance_student_admission_no: str | None = None
    advance_student_name: str | None = None
    advance_credit_id: str | None = None
    advance_credit_status: str | None = None
    advance_credit_utilized_amount: Decimal | None = None
    advance_credit_refunded_amount: Decimal | None = None
    advance_credit_reversed_amount: Decimal | None = None


@dataclass(frozen=True)
class StudentAdvanceSummaryRow:
    credit_count: int
    available_credit_count: int
    total_original_amount: Decimal
    total_utilized_amount: Decimal
    total_refunded_amount: Decimal
    total_reversed_amount: Decimal
    total_available_advance: Decimal


@dataclass(frozen=True)
class StudentAdvanceCreditRow:
    id: str
    school_id: str
    student_id: str
    source_payment_id: str
    payment_no: str
    payment_mode: str
    payment_status: str
    payment_paid_at: datetime
    collected_by: str
    collected_by_role: str
    collector_name: str | None
    receipt_id: str | None
    receipt_no: str | None
    academic_year_id: str | None
    academic_year_code: str | None
    academic_year_name: str | None
    original_amount: Decimal
    utilized_amount: Decimal
    refunded_amount: Decimal
    reversed_amount: Decimal
    status: str
    created_at: datetime
    updated_at: datetime | None = None


@dataclass(frozen=True)
class AdvanceCreditApplicationDetailRow:
    id: str
    school_id: str
    advance_credit_id: str
    student_id: str
    invoice_id: str
    invoice_no: str
    academic_year_id: str
    academic_year_code: str
    academic_year_name: str
    applied_amount: Decimal
    remarks: str | None
    applied_by: str
    applied_at: datetime
    source_payment_id: str
    source_payment_no: str
    source_collected_by: str
    source_collected_by_role: str


@dataclass(frozen=True)
class PaymentAllocationDetailRow:
    id: str
    payment_id: str
    invoice_id: str
    invoice_no: str
    student_id: str
    student_code: str
    admission_no: str | None
    student_name: str
    academic_year_id: str
    academic_year_code: str
    academic_year_name: str
    billing_period: str
    issue_date: date
    due_date: date
    allocated_amount: Decimal
    invoice_total_amount: Decimal
    invoice_paid_amount: Decimal
    invoice_adjusted_amount: Decimal
    invoice_status: str


@dataclass(frozen=True)
class PaymentAllocationMetaRow:
    payment_id: str
    student_id: str
    academic_year_id: str
    academic_year_code: str
    academic_year_name: str
    allocated_amount: Decimal
    invoice_id: str | None = None
    invoice_no: str | None = None
    billing_period: str | None = None


@dataclass(frozen=True)
class VerifiedFamilyGuardianRow:
    id: str
    school_id: str
    full_name: str
    is_active: bool
    relationship: str | None = None
    is_primary_contact: bool = False
    is_fee_payer: bool = False


@dataclass(frozen=True)
class VerifiedFamilyMemberRow:
    guardian_id: str
    student_id: str
    student_code: str
    admission_no: str | None
    student_name: str
    student_status: str
    relationship: str
    is_primary_contact: bool
    is_fee_payer: bool


class PaymentRepository(BaseRepository):
    """Parameterized, school-scoped queries for payments & student outstanding dues."""

    def get_student_payment_identity(
        self,
        cur,
        school_id: str,
        student_id: str,
    ) -> StudentPaymentIdentityRow | None:
        """Fetch non-sensitive student identifiers required for payment display."""
        r = self.fetch_one(
            cur,
            """
            SELECT id::text, school_id::text, student_code, admission_no, full_name, status
            FROM students
            WHERE school_id = %s AND id = %s;
            """,
            (school_id, student_id),
        )
        if not r:
            return None
        return StudentPaymentIdentityRow(
            id=r[0],
            school_id=r[1],
            student_code=r[2],
            admission_no=r[3],
            full_name=r[4],
            status=r[5],
        )

    def get_student_identity(self, cur, school_id: str, student_id: str) -> StudentPaymentIdentityRow | None:
        return self.get_student_payment_identity(cur, school_id, student_id)

    def get_current_academic_session(
        self,
        cur,
        school_id: str,
    ) -> CurrentAcademicSessionRow | None:
        r = self.fetch_one(
            cur,
            """
            SELECT id::text, year_code, name, start_date
            FROM academic_years
            WHERE school_id = %s AND is_current = TRUE AND status = 'ACTIVE'
            ORDER BY start_date DESC
            LIMIT 1;
            """,
            (school_id,),
        )
        if not r:
            return None
        return CurrentAcademicSessionRow(id=r[0], year_code=r[1], name=r[2], start_date=r[3])

    def get_current_student_enrollment(
        self,
        cur,
        school_id: str,
        student_id: str,
    ) -> CurrentStudentEnrollmentRow | None:
        """Fetch student's active enrollment (preferring current active academic session)."""
        r = self.fetch_one(
            cur,
            """
            SELECT se.id::text,
                   se.academic_year_id::text, ay.year_code, ay.name, ay.is_current,
                   se.class_id::text, c.class_code, c.name,
                   se.section_id::text, sec.name
            FROM student_enrollments se
            JOIN academic_years ay
              ON ay.school_id = se.school_id AND ay.id = se.academic_year_id
            JOIN classes c
              ON c.school_id = se.school_id AND c.id = se.class_id
            LEFT JOIN sections sec
              ON sec.school_id = se.school_id AND sec.id = se.section_id
            WHERE se.school_id = %s
              AND se.student_id = %s
              AND se.enrollment_status = 'ACTIVE'
            ORDER BY CASE WHEN ay.is_current AND ay.status = 'ACTIVE' THEN 0 ELSE 1 END ASC,
                     ay.start_date DESC,
                     se.created_at DESC
            LIMIT 1;
            """,
            (school_id, student_id),
        )
        if not r:
            return None
        return CurrentStudentEnrollmentRow(
            enrollment_id=r[0],
            academic_year_id=r[1],
            academic_year_code=r[2],
            academic_year_name=r[3],
            is_current_year=bool(r[4]),
            class_id=r[5],
            class_code=r[6],
            class_name=r[7],
            section_id=r[8],
            section_name=r[9],
        )

    def get_student_outstanding_summary(
        self,
        cur,
        school_id: str,
        student_id: str,
        *,
        current_year_id: str | None,
    ) -> tuple[int, Decimal, Decimal, Decimal]:
        """Return (total_count, total_outstanding, current_session_outstanding, previous_session_outstanding)."""
        r = self.fetch_one(
            cur,
            """
            SELECT COUNT(*),
                   COALESCE(SUM(total_amount - paid_amount - adjusted_amount), 0.00),
                   COALESCE(
                       SUM(total_amount - paid_amount - adjusted_amount)
                           FILTER (WHERE %s IS NOT NULL AND academic_year_id = %s::uuid),
                       0.00
                   ),
                   COALESCE(
                       SUM(total_amount - paid_amount - adjusted_amount)
                           FILTER (WHERE %s IS NOT NULL AND academic_year_id <> %s::uuid),
                       0.00
                   )
            FROM fee_invoices
            WHERE school_id = %s
              AND student_id = %s
              AND status NOT IN ('DRAFT', 'VOID', 'PAID')
              AND (total_amount - paid_amount - adjusted_amount) > 0.00;
            """,
            (current_year_id, current_year_id, current_year_id, current_year_id, school_id, student_id),
        )
        if not r:
            return 0, Decimal("0.00"), Decimal("0.00"), Decimal("0.00")
        return int(r[0]), Decimal(str(r[1])), Decimal(str(r[2])), Decimal(str(r[3]))

    def list_student_outstanding_invoices(
        self,
        cur,
        school_id: str,
        student_id: str,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> list[OutstandingInvoiceRow]:
        """Return paginated unpaid eligible invoices across all sessions in deterministic order."""
        rows = self.fetch_all(
            cur,
            """
            SELECT fi.id::text, fi.school_id::text, fi.student_id::text, fi.invoice_no,
                   fi.academic_year_id::text, ay.year_code, ay.name, ay.start_date,
                   fi.billing_period, fi.issue_date, fi.due_date,
                   fi.total_amount, fi.paid_amount, fi.adjusted_amount,
                   fi.status, fi.updated_at,
                   ay.end_date, ay.status,
                   COALESCE(bp.id, bp_code.id)::text,
                   COALESCE(bp.name, bp_code.name),
                   COALESCE(bp.period_type, bp_code.period_type),
                   COALESCE(bp.start_date, bp_code.start_date),
                   COALESCE(bp.end_date, bp_code.end_date),
                   fi.discount_amount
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
            WHERE fi.school_id = %s
              AND fi.student_id = %s
              AND fi.status NOT IN ('DRAFT', 'VOID', 'PAID')
              AND (fi.total_amount - fi.paid_amount - fi.adjusted_amount) > 0.00
            ORDER BY ay.start_date ASC,
                     COALESCE(bp.start_date, bp_code.start_date, fi.due_date) ASC,
                     fi.due_date ASC, fi.issue_date ASC, fi.invoice_no ASC, fi.id ASC
            LIMIT %s OFFSET %s;
            """,
            (school_id, student_id, limit, offset),
        )
        return [self._to_invoice_row(r) for r in rows]

    @staticmethod
    def _to_invoice_row(r: tuple[Any, ...]) -> OutstandingInvoiceRow:
        return OutstandingInvoiceRow(
            id=r[0],
            school_id=r[1],
            student_id=r[2],
            invoice_no=r[3],
            academic_year_id=r[4],
            academic_year_code=r[5],
            academic_year_name=r[6],
            academic_year_start_date=r[7],
            billing_period=r[8],
            issue_date=r[9],
            due_date=r[10],
            total_amount=Decimal(str(r[11])),
            paid_amount=Decimal(str(r[12])),
            adjusted_amount=Decimal(str(r[13])),
            status=r[14],
            updated_at=r[15],
            academic_year_end_date=r[16] if len(r) > 23 else None,
            academic_year_status=r[17] if len(r) > 23 else None,
            billing_period_id=r[18] if len(r) > 23 else None,
            billing_period_name=r[19] if len(r) > 23 else None,
            billing_period_type=r[20] if len(r) > 23 else None,
            billing_period_start_date=r[21] if len(r) > 23 else None,
            billing_period_end_date=r[22] if len(r) > 23 else None,
            discount_amount=Decimal(str(r[23] if len(r) > 23 else r[16])) if len(r) > 16 else Decimal("0.00"),
        )

    def get_invoices_by_ids(
        self,
        cur,
        school_id: str,
        invoice_ids: list[str],
        *,
        for_update: bool = False,
    ) -> list[OutstandingInvoiceRow]:
        """Fetch selected invoices in deterministic UUID order (optional FOR UPDATE lock)."""
        if not invoice_ids:
            return []
        lock_clause = " FOR UPDATE OF fi" if for_update else ""
        rows = self.fetch_all(
            cur,
            f"""
            SELECT fi.id::text, fi.school_id::text, fi.student_id::text, fi.invoice_no,
                   fi.academic_year_id::text, ay.year_code, ay.name, ay.start_date,
                   fi.billing_period, fi.issue_date, fi.due_date,
                   fi.total_amount, fi.paid_amount, fi.adjusted_amount,
                   fi.status, fi.updated_at, fi.discount_amount
            FROM fee_invoices fi
            JOIN academic_years ay
              ON ay.school_id = fi.school_id AND ay.id = fi.academic_year_id
            WHERE fi.school_id = %s
              AND fi.id = ANY(%s::uuid[])
            ORDER BY fi.id ASC{lock_clause};
            """,
            (school_id, invoice_ids),
        )
        return [self._to_invoice_row(r) for r in rows]

    def list_applied_rebate_summaries(self, cur, school_id: str, invoice_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not invoice_ids:
            return {}
        rows = self.fetch_all(
            cur,
            """
            SELECT invoice_id::text,
                   COALESCE(SUM(amount), 0.00),
                   COALESCE(jsonb_agg(jsonb_build_object(
                       'adjustment_id', id::text,
                       'adjustment_no', adjustment_no,
                       'amount', amount::text,
                       'reason', reason,
                       'created_by', created_by::text,
                       'approved_by', approved_by::text,
                       'applied_at', applied_at
                   ) ORDER BY applied_at, id), '[]'::jsonb)
            FROM fee_adjustments
            WHERE school_id = %s AND invoice_id = ANY(%s::uuid[])
              AND adjustment_type = 'DISCOUNT' AND direction = 'CREDIT' AND status = 'APPLIED'
            GROUP BY invoice_id;
            """,
            (school_id, invoice_ids),
        )
        return {
            row[0]: {"amount": Decimal(str(row[1])), "entries": row[2] or []}
            for row in rows
        }

    @staticmethod
    def _to_preview_batch(r: tuple[Any, ...]) -> PaymentPreviewBatchRow:
        return PaymentPreviewBatchRow(
            id=r[0],
            school_id=r[1],
            created_by=r[2],
            created_by_role=r[3],
            primary_student_id=r[4],
            is_family_payment=bool(r[5]),
            payment_mode=r[6],
            total_amount=Decimal(str(r[7])),
            allocated_amount=Decimal(str(r[8])),
            advance_amount=Decimal(str(r[9])),
            preview_hash=r[10],
            state_fingerprint=r[11],
            preview_payload=dict(r[12] or {}),
            preview_expires_at=r[13],
            status=r[14],
            executed_payment_id=r[15],
            executed_at=r[16],
            created_at=r[17],
            payer_guardian_id=r[18] if len(r) > 18 else None,
            advance_student_id=r[19] if len(r) > 19 else None,
        )

    def expire_stale_previews(
        self,
        cur,
        school_id: str,
        *,
        limit: int = 200,
    ) -> int:
        """Bounded opportunistic expiry of unexecuted PREVIEWED rows; never alters EXECUTED history."""
        safe_limit = max(1, min(int(limit), 200))
        cur.execute(
            """
            UPDATE payment_preview_batches
            SET status = 'EXPIRED'
            WHERE id IN (
                SELECT id
                FROM payment_preview_batches
                WHERE school_id = %s
                  AND status = 'PREVIEWED'
                  AND preview_expires_at < CURRENT_TIMESTAMP
                ORDER BY preview_expires_at ASC
                LIMIT %s
                FOR UPDATE SKIP LOCKED
            );
            """,
            (school_id, safe_limit),
        )
        return int(cur.rowcount or 0)

    def create_payment_preview_batch(
        self,
        cur,
        *,
        school_id: str,
        created_by: str,
        created_by_role: str,
        primary_student_id: str | None = None,
        payer_guardian_id: str | None = None,
        advance_student_id: str | None = None,
        is_family_payment: bool = False,
        payment_mode: str,
        total_amount: Decimal,
        allocated_amount: Decimal,
        advance_amount: Decimal = Decimal("0.00"),
        preview_hash: str,
        state_fingerprint: str,
        preview_payload: dict[str, Any],
        preview_expires_at: datetime,
    ) -> PaymentPreviewBatchRow:
        row = self.fetch_one(
            cur,
            """
            INSERT INTO payment_preview_batches (
                school_id, created_by, created_by_role,
                payer_guardian_id, primary_student_id, advance_student_id,
                is_family_payment, payment_mode,
                total_amount, allocated_amount, advance_amount,
                preview_hash, state_fingerprint, preview_payload,
                preview_expires_at, status
            ) VALUES (
                %s, %s, %s,
                %s, %s, %s,
                %s, %s,
                %s, %s, %s,
                %s, %s, %s::jsonb,
                %s, 'PREVIEWED'
            )
            RETURNING id::text, school_id::text, created_by::text, created_by_role,
                      primary_student_id::text, is_family_payment, payment_mode,
                      total_amount, allocated_amount, advance_amount,
                      preview_hash, state_fingerprint, preview_payload,
                      preview_expires_at, status, executed_payment_id::text,
                      executed_at, created_at, payer_guardian_id::text,
                      advance_student_id::text;
            """,
            (
                school_id,
                created_by,
                created_by_role,
                payer_guardian_id,
                primary_student_id,
                advance_student_id,
                is_family_payment,
                payment_mode,
                total_amount,
                allocated_amount,
                advance_amount,
                preview_hash,
                state_fingerprint,
                json.dumps(preview_payload, sort_keys=True),
                preview_expires_at,
            ),
        )
        return self._to_preview_batch(row)

    def get_preview_batch_by_id(
        self,
        cur,
        school_id: str,
        preview_id: str,
        *,
        for_update: bool = False,
    ) -> PaymentPreviewBatchRow | None:
        lock_clause = " FOR UPDATE" if for_update else ""
        row = self.fetch_one(
            cur,
            f"""
            SELECT id::text, school_id::text, created_by::text, created_by_role,
                   primary_student_id::text, is_family_payment, payment_mode,
                   total_amount, allocated_amount, advance_amount,
                   preview_hash, state_fingerprint, preview_payload,
                   preview_expires_at, status, executed_payment_id::text,
                   executed_at, created_at, payer_guardian_id::text,
                   advance_student_id::text
            FROM payment_preview_batches
            WHERE school_id = %s AND id = %s{lock_clause};
            """,
            (school_id, preview_id),
        )
        return self._to_preview_batch(row) if row else None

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
        """Atomically reserve an idempotency key; returns row ID if inserted, None if already exists."""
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
        lock_clause = " FOR UPDATE" if for_update else ""
        row = self.fetch_one(
            cur,
            f"""
            SELECT id::text, school_id::text, idempotency_key, request_hash,
                   payment_id::text, response_status, response_body,
                   expires_at, created_at
            FROM payment_idempotency_keys
            WHERE school_id = %s AND idempotency_key = %s{lock_clause};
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

    def complete_idempotency_key(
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

    def get_payment_collector(
        self,
        cur,
        school_id: str,
        payment_id: str,
    ) -> tuple[str, str] | None:
        row = self.fetch_one(
            cur,
            """
            SELECT collected_by::text, collected_by_role
            FROM payments
            WHERE school_id = %s AND id = %s;
            """,
            (school_id, payment_id),
        )
        if row is None:
            return None
        return row[0], row[1]

    def get_actor_display_info(
        self,
        cur,
        school_id: str,
        actor_id: str,
        actor_role: str,
    ) -> tuple[str, str] | None:
        """Verify active actor within school and return (full_name, user_or_staff_code)."""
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

    def create_payment_record(
        self,
        cur,
        *,
        school_id: str,
        payment_no: str,
        primary_student_id: str | None = None,
        payer_guardian_id: str | None = None,
        advance_student_id: str | None = None,
        is_family_payment: bool = False,
        academic_year_id: str | None,
        total_amount: Decimal,
        allocated_amount: Decimal,
        advance_amount: Decimal = Decimal("0.00"),
        payment_mode: str,
        instrument_ref: str | None,
        instrument_date: date | None,
        bank_name: str | None,
        idempotency_key: str,
        collected_by: str,
        collected_by_role: str,
        remarks: str | None,
    ) -> tuple[str, datetime]:
        row = self.fetch_one(
            cur,
            """
            INSERT INTO payments (
                school_id, payment_no,
                payer_guardian_id, primary_student_id, advance_student_id,
                is_family_payment, academic_year_id,
                total_amount, allocated_amount, advance_amount,
                payment_mode, instrument_ref, instrument_date, bank_name,
                status, idempotency_key,
                collected_by, collected_by_role, paid_at, remarks
            ) VALUES (
                %s, %s,
                %s, %s, %s,
                %s, %s,
                %s, %s, %s,
                %s, %s, %s, %s,
                'COMPLETED', %s,
                %s, %s, CURRENT_TIMESTAMP, %s
            )
            RETURNING id::text, paid_at;
            """,
            (
                school_id,
                payment_no,
                payer_guardian_id,
                primary_student_id,
                advance_student_id,
                is_family_payment,
                academic_year_id,
                total_amount,
                allocated_amount,
                advance_amount,
                payment_mode,
                instrument_ref,
                instrument_date,
                bank_name,
                idempotency_key,
                collected_by,
                collected_by_role,
                remarks,
            ),
        )
        return row[0], row[1]

    def insert_payment_allocations(
        self,
        cur,
        *,
        school_id: str,
        payment_id: str,
        student_id: str | None = None,
        allocations: list[tuple[str, Decimal]] | None = None,
        student_allocations: list[tuple[str, str, Decimal]] | None = None,
    ) -> None:
        if student_allocations is not None:
            for row_student_id, invoice_id, allocated_amount in student_allocations:
                cur.execute(
                    """
                    INSERT INTO payment_allocations (
                        school_id, payment_id, student_id, invoice_id, allocated_amount
                    ) VALUES (%s, %s, %s, %s, %s);
                    """,
                    (school_id, payment_id, row_student_id, invoice_id, allocated_amount),
                )
            return
        if allocations is None or student_id is None:
            return
        for invoice_id, allocated_amount in allocations:
            cur.execute(
                """
                INSERT INTO payment_allocations (
                    school_id, payment_id, student_id, invoice_id, allocated_amount
                ) VALUES (%s, %s, %s, %s, %s);
                """,
                (school_id, payment_id, student_id, invoice_id, allocated_amount),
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
        return Decimal(str(row[0])) if row else Decimal("0.00")

    def append_payment_ledger_entry(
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
            ) VALUES (%s, %s, %s, 'PAYMENT', 'CREDIT', %s, %s, 'PAYMENT', %s, %s, %s, %s, %s);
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

    def append_adjustment_credit_ledger_entry(
        self,
        cur,
        *,
        school_id: str,
        student_id: str,
        academic_year_id: str,
        amount: Decimal,
        balance_after: Decimal,
        adjustment_id: str,
        adjustment_no: str,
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
            ) VALUES (%s, %s, %s, 'ADJUSTMENT_CREDIT', 'CREDIT', %s, %s,
                      'ADJUSTMENT', %s, %s, %s, %s, %s);
            """,
            (
                school_id, student_id, academic_year_id, amount, balance_after,
                adjustment_id, adjustment_no, description, posted_by, posted_at,
            ),
        )

    def update_invoice_payment_balance(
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
            WHERE school_id = %s AND id = %s;
            """,
            (new_paid_amount, new_status, school_id, invoice_id),
        )

    def create_receipt_record(
        self,
        cur,
        *,
        school_id: str,
        receipt_no: str,
        payment_id: str,
        payer_name: str,
        total_amount: Decimal,
        allocation_snapshot: list[dict[str, Any]],
        branding_snapshot: dict[str, Any],
        payment_snapshot: dict[str, Any],
        issued_by: str,
        issued_at: datetime,
    ) -> str:
        row = self.fetch_one(
            cur,
            """
            INSERT INTO receipts (
                school_id, receipt_no, payment_id, payer_name, total_amount,
                allocation_snapshot, branding_snapshot, payment_snapshot,
                pdf_file_id, status, issued_by, issued_at
            ) VALUES (
                %s, %s, %s, %s, %s,
                %s::jsonb, %s::jsonb, %s::jsonb,
                NULL, 'ACTIVE', %s, %s
            )
            RETURNING id::text;
            """,
            (
                school_id,
                receipt_no,
                payment_id,
                payer_name,
                total_amount,
                json.dumps(allocation_snapshot, sort_keys=True),
                json.dumps(branding_snapshot, sort_keys=True),
                json.dumps(payment_snapshot, sort_keys=True),
                issued_by,
                issued_at,
            ),
        )
        return row[0]

    def mark_preview_executed(
        self,
        cur,
        *,
        school_id: str,
        preview_id: str,
        idempotency_key: str,
        payment_id: str,
        executed_at: datetime,
    ) -> None:
        cur.execute(
            """
            UPDATE payment_preview_batches
            SET status = 'EXECUTED',
                idempotency_key = %s,
                executed_payment_id = %s,
                executed_at = %s
            WHERE school_id = %s AND id = %s;
            """,
            (idempotency_key, payment_id, executed_at, school_id, preview_id),
        )

    @staticmethod
    def _build_payment_where_clause(
        *,
        school_id: str,
        cashier_actor_id: str | None = None,
        filter_cashier_id: str | None = None,
        payment_no: str | None = None,
        receipt_no: str | None = None,
        student_id: str | None = None,
        student_code: str | None = None,
        admission_no: str | None = None,
        payment_mode: str | None = None,
        payment_status: str | None = None,
        academic_year_id: str | None = None,
        from_date: date | None = None,
        to_date: date | None = None,
    ) -> tuple[str, list[Any]]:
        clauses = ["p.school_id = %s"]
        params: list[Any] = [school_id]

        # Enforce cashier row isolation strictly at SQL level
        if cashier_actor_id is not None:
            clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            params.append(cashier_actor_id)
        elif filter_cashier_id is not None:
            clauses.append("p.collected_by = %s")
            params.append(filter_cashier_id)

        if payment_no is not None:
            clauses.append("LOWER(p.payment_no) LIKE %s ESCAPE '!'")
            params.append(f"%{_escape_like_bang(payment_no.lower())}%")

        if receipt_no is not None:
            clauses.append(
                """
                EXISTS (
                    SELECT 1
                    FROM receipts rf
                    WHERE rf.school_id = p.school_id
                      AND rf.payment_id = p.id
                      AND LOWER(rf.receipt_no) LIKE %s ESCAPE '!'
                )
                """
            )
            params.append(f"%{_escape_like_bang(receipt_no.lower())}%")

        if student_id is not None:
            clauses.append(
                """
                (
                    p.primary_student_id = %s
                    OR p.advance_student_id = %s
                    OR EXISTS (
                        SELECT 1
                        FROM payment_allocations pas
                        WHERE pas.school_id = p.school_id
                          AND pas.payment_id = p.id
                          AND pas.student_id = %s
                    )
                )
                """
            )
            params.extend([student_id, student_id, student_id])

        if student_code is not None:
            pat = f"%{_escape_like_bang(student_code.lower())}%"
            clauses.append(
                """
                EXISTS (
                    SELECT 1
                    FROM students sc
                    WHERE sc.school_id = p.school_id
                      AND LOWER(sc.student_code) LIKE %s ESCAPE '!'
                      AND (
                          sc.id = p.primary_student_id
                          OR sc.id = p.advance_student_id
                          OR EXISTS (
                              SELECT 1
                              FROM payment_allocations pasc
                              WHERE pasc.school_id = p.school_id
                                AND pasc.payment_id = p.id
                                AND pasc.student_id = sc.id
                          )
                      )
                )
                """
            )
            params.append(pat)

        if admission_no is not None:
            pat = f"%{_escape_like_bang(admission_no.lower())}%"
            clauses.append(
                """
                EXISTS (
                    SELECT 1
                    FROM students sa
                    WHERE sa.school_id = p.school_id
                      AND sa.admission_no IS NOT NULL
                      AND LOWER(sa.admission_no) LIKE %s ESCAPE '!'
                      AND (
                          sa.id = p.primary_student_id
                          OR sa.id = p.advance_student_id
                          OR EXISTS (
                              SELECT 1
                              FROM payment_allocations pasa
                              WHERE pasa.school_id = p.school_id
                                AND pasa.payment_id = p.id
                                AND pasa.student_id = sa.id
                          )
                      )
                )
                """
            )
            params.append(pat)

        if payment_mode is not None:
            clauses.append("p.payment_mode = %s")
            params.append(payment_mode)

        if payment_status is not None:
            clauses.append("p.status = %s")
            params.append(payment_status)

        if academic_year_id is not None:
            clauses.append(
                """
                (
                    EXISTS (
                        SELECT 1
                        FROM payment_allocations paa
                        JOIN fee_invoices fia
                          ON fia.school_id = paa.school_id
                         AND fia.id = paa.invoice_id
                        WHERE paa.school_id = p.school_id
                          AND paa.payment_id = p.id
                          AND fia.academic_year_id = %s
                    )
                    OR p.academic_year_id = %s
                )
                """
            )
            params.extend([academic_year_id, academic_year_id])

        if from_date is not None:
            clauses.append("p.paid_at >= (%s::date)::timestamptz")
            params.append(from_date)

        if to_date is not None:
            clauses.append("p.paid_at < ((%s::date + 1))::timestamptz")
            params.append(to_date)

        return " AND ".join(clauses), params

    @staticmethod
    def _to_payment_history_row(r: tuple[Any, ...]) -> PaymentHistoryRecordRow:
        return PaymentHistoryRecordRow(
            id=r[0],
            school_id=r[1],
            payment_no=r[2],
            primary_student_id=r[3],
            student_code=r[4],
            student_admission_no=r[5],
            student_name=r[6],
            is_family_payment=bool(r[7]),
            academic_year_id=r[8],
            academic_year_code=r[9],
            academic_year_name=r[10],
            total_amount=Decimal(str(r[11])),
            allocated_amount=Decimal(str(r[12])),
            advance_amount=Decimal(str(r[13])),
            refunded_amount=Decimal(str(r[14])),
            payment_mode=r[15],
            instrument_ref=r[16],
            instrument_date=r[17],
            bank_name=r[18],
            status=r[19],
            collected_by=r[20],
            collected_by_role=r[21],
            collector_name=r[22],
            collector_code=r[23],
            paid_at=r[24],
            remarks=r[25],
            reversed_at=r[26],
            reversal_reason=r[27],
            receipt_id=r[28],
            receipt_no=r[29],
            receipt_status=r[30],
            receipt_payer_name=r[31],
            receipt_issued_at=r[32],
            payer_guardian_id=r[33] if len(r) > 33 else None,
            guardian_name=r[34] if len(r) > 34 else None,
            advance_student_id=r[35] if len(r) > 35 else None,
            advance_student_code=r[36] if len(r) > 36 else None,
            advance_student_admission_no=r[37] if len(r) > 37 else None,
            advance_student_name=r[38] if len(r) > 38 else None,
            advance_credit_id=r[39] if len(r) > 39 else None,
            advance_credit_status=r[40] if len(r) > 40 else None,
            advance_credit_utilized_amount=Decimal(str(r[41])) if len(r) > 41 and r[41] is not None else None,
            advance_credit_refunded_amount=Decimal(str(r[42])) if len(r) > 42 and r[42] is not None else None,
            advance_credit_reversed_amount=Decimal(str(r[43])) if len(r) > 43 and r[43] is not None else None,
        )

    _HISTORY_SELECT_PREFIX = """
        SELECT p.id::text, p.school_id::text, p.payment_no,
               p.primary_student_id::text, st.student_code, st.admission_no, st.full_name,
               p.is_family_payment,
               p.academic_year_id::text, ay.year_code, ay.name,
               p.total_amount, p.allocated_amount, p.advance_amount, p.refunded_amount,
               p.payment_mode, p.instrument_ref, p.instrument_date, p.bank_name,
               p.status, p.collected_by::text, p.collected_by_role,
               COALESCE(eu.full_name, sr.full_name) AS collector_name,
               COALESCE(eu.user_code, sr.staff_code) AS collector_code,
               p.paid_at, p.remarks, p.reversed_at, p.reversal_reason,
               r.id::text, r.receipt_no, r.status, r.payer_name, r.issued_at,
               p.payer_guardian_id::text, g.full_name AS guardian_name,
               p.advance_student_id::text, ast.student_code, ast.admission_no, ast.full_name,
               sac.id::text, sac.status, sac.utilized_amount, sac.refunded_amount, sac.reversed_amount
        FROM payments p
        LEFT JOIN students st
          ON st.school_id = p.school_id AND st.id = p.primary_student_id
        LEFT JOIN students ast
          ON ast.school_id = p.school_id AND ast.id = p.advance_student_id
        LEFT JOIN student_advance_credits sac
          ON sac.school_id = p.school_id AND sac.source_payment_id = p.id
        LEFT JOIN guardians g
          ON g.school_id = p.school_id AND g.id = p.payer_guardian_id
        LEFT JOIN academic_years ay
          ON ay.school_id = p.school_id AND ay.id = p.academic_year_id
        LEFT JOIN erp_users eu
          ON eu.school_id = p.school_id AND eu.id = p.collected_by AND p.collected_by_role = 'CASHIER'
        LEFT JOIN staff_registry sr
          ON sr.school_id = p.school_id AND sr.id = p.collected_by AND p.collected_by_role <> 'CASHIER'
        LEFT JOIN receipts r
          ON r.school_id = p.school_id AND r.payment_id = p.id
    """

    def count_payments(self, cur, **filters) -> int:
        where_sql, params = self._build_payment_where_clause(**filters)
        r = self.fetch_one(cur, f"SELECT COUNT(*) FROM payments p WHERE {where_sql};", tuple(params))
        return int(r[0]) if r else 0

    def list_payments(
        self,
        cur,
        *,
        limit: int = 50,
        offset: int = 0,
        **filters,
    ) -> list[PaymentHistoryRecordRow]:
        where_sql, params = self._build_payment_where_clause(**filters)
        rows = self.fetch_all(
            cur,
            f"""
            {self._HISTORY_SELECT_PREFIX}
            WHERE {where_sql}
            ORDER BY p.paid_at DESC, p.id DESC
            LIMIT %s OFFSET %s;
            """,
            tuple([*params, limit, offset]),
        )
        return [self._to_payment_history_row(r) for r in rows]

    def get_payment_detail(
        self,
        cur,
        *,
        school_id: str,
        payment_id: str,
        cashier_actor_id: str | None = None,
    ) -> PaymentHistoryRecordRow | None:
        clauses = ["p.school_id = %s", "p.id = %s"]
        params: list[Any] = [school_id, payment_id]
        if cashier_actor_id is not None:
            clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            params.append(cashier_actor_id)
        where_sql = " AND ".join(clauses)
        row = self.fetch_one(
            cur,
            f"{self._HISTORY_SELECT_PREFIX} WHERE {where_sql};",
            tuple(params),
        )
        return self._to_payment_history_row(row) if row else None

    def get_allocation_metadata_for_payments(
        self,
        cur,
        *,
        school_id: str,
        payment_ids: list[str],
    ) -> list[PaymentAllocationMetaRow]:
        """Batch fetch allocation student/session attributes across page payment IDs (avoids N+1)."""
        if not payment_ids:
            return []
        rows = self.fetch_all(
            cur,
            """
            SELECT pa.payment_id::text, pa.student_id::text,
                   fi.academic_year_id::text, ay.year_code, ay.name,
                   pa.allocated_amount,
                   pa.invoice_id::text, fi.invoice_no, fi.billing_period
            FROM payment_allocations pa
            JOIN fee_invoices fi
              ON fi.school_id = pa.school_id AND fi.id = pa.invoice_id
            JOIN academic_years ay
              ON ay.school_id = fi.school_id AND ay.id = fi.academic_year_id
            WHERE pa.school_id = %s
              AND pa.payment_id = ANY(%s::uuid[])
            ORDER BY pa.payment_id ASC, ay.start_date ASC, pa.id ASC;
            """,
            (school_id, payment_ids),
        )
        return [
            PaymentAllocationMetaRow(
                payment_id=r[0],
                student_id=r[1],
                academic_year_id=r[2],
                academic_year_code=r[3],
                academic_year_name=r[4],
                allocated_amount=Decimal(str(r[5])),
                invoice_id=r[6],
                invoice_no=r[7],
                billing_period=r[8],
            )
            for r in rows
        ]

    def count_payment_allocations(self, cur, *, school_id: str, payment_id: str) -> int:
        r = self.fetch_one(
            cur,
            "SELECT COUNT(*) FROM payment_allocations WHERE school_id = %s AND payment_id = %s;",
            (school_id, payment_id),
        )
        return int(r[0]) if r else 0

    def list_payment_allocations(
        self,
        cur,
        *,
        school_id: str,
        payment_id: str,
        limit: int = 100,
        offset: int = 0,
    ) -> list[PaymentAllocationDetailRow]:
        rows = self.fetch_all(
            cur,
            """
            SELECT pa.id::text, pa.payment_id::text,
                   fi.id::text, fi.invoice_no,
                   st.id::text, st.student_code, st.admission_no, st.full_name,
                   ay.id::text, ay.year_code, ay.name,
                   fi.billing_period, fi.issue_date, fi.due_date,
                   pa.allocated_amount,
                   fi.total_amount, fi.paid_amount, fi.adjusted_amount, fi.status
            FROM payment_allocations pa
            JOIN fee_invoices fi
              ON fi.school_id = pa.school_id AND fi.id = pa.invoice_id
            JOIN students st
              ON st.school_id = pa.school_id AND st.id = pa.student_id
            JOIN academic_years ay
              ON ay.school_id = fi.school_id AND ay.id = fi.academic_year_id
            WHERE pa.school_id = %s AND pa.payment_id = %s
            ORDER BY ay.start_date ASC, fi.due_date ASC, fi.invoice_no ASC, pa.id ASC
            LIMIT %s OFFSET %s;
            """,
            (school_id, payment_id, limit, offset),
        )
        return [
            PaymentAllocationDetailRow(
                id=r[0],
                payment_id=r[1],
                invoice_id=r[2],
                invoice_no=r[3],
                student_id=r[4],
                student_code=r[5],
                admission_no=r[6],
                student_name=r[7],
                academic_year_id=r[8],
                academic_year_code=r[9],
                academic_year_name=r[10],
                billing_period=r[11],
                issue_date=r[12],
                due_date=r[13],
                allocated_amount=Decimal(str(r[14])),
                invoice_total_amount=Decimal(str(r[15])),
                invoice_paid_amount=Decimal(str(r[16])),
                invoice_adjusted_amount=Decimal(str(r[17])),
                invoice_status=r[18],
            )
            for r in rows
        ]

    # -----------------------------------------------------------------------
    # Step 9D.2 — Read-only verified sibling discovery & family dues queries
    # -----------------------------------------------------------------------

    def get_family_guardian_minimal(
        self,
        cur,
        school_id: str,
        guardian_id: str,
    ) -> VerifiedFamilyGuardianRow | None:
        """Fetch minimal non-sensitive guardian identity inside the school."""
        r = self.fetch_one(
            cur,
            """
            SELECT id::text, school_id::text, full_name, is_active
            FROM guardians
            WHERE school_id = %s AND id = %s;
            """,
            (school_id, guardian_id),
        )
        if not r:
            return None
        return VerifiedFamilyGuardianRow(
            id=r[0],
            school_id=r[1],
            full_name=r[2],
            is_active=bool(r[3]),
        )

    def list_active_guardians_for_student(
        self,
        cur,
        school_id: str,
        student_id: str,
    ) -> list[VerifiedFamilyGuardianRow]:
        """Return active guardians actively linked to `student_id` within `school_id`."""
        rows = self.fetch_all(
            cur,
            """
            SELECT g.id::text, g.school_id::text, g.full_name, g.is_active,
                   sg.relationship, sg.is_primary_contact, sg.is_fee_payer
            FROM student_guardians sg
            JOIN guardians g
              ON g.school_id = sg.school_id AND g.id = sg.guardian_id
            WHERE sg.school_id = %s
              AND sg.student_id = %s
              AND sg.is_active = TRUE
              AND g.is_active = TRUE
            ORDER BY sg.is_fee_payer DESC, sg.is_primary_contact DESC, g.full_name ASC, g.id ASC;
            """,
            (school_id, student_id),
        )
        return [
            VerifiedFamilyGuardianRow(
                id=r[0],
                school_id=r[1],
                full_name=r[2],
                is_active=bool(r[3]),
                relationship=r[4],
                is_primary_contact=bool(r[5]),
                is_fee_payer=bool(r[6]),
            )
            for r in rows
        ]

    def list_active_family_members_for_guardians(
        self,
        cur,
        school_id: str,
        guardian_ids: list[str],
    ) -> list[VerifiedFamilyMemberRow]:
        """Batch fetch actively linked students across active guardians in a single query."""
        if not guardian_ids:
            return []
        rows = self.fetch_all(
            cur,
            """
            SELECT sg.guardian_id::text,
                   st.id::text, st.student_code, st.admission_no, st.full_name, st.status,
                   sg.relationship, sg.is_primary_contact, sg.is_fee_payer
            FROM student_guardians sg
            JOIN guardians g
              ON g.school_id = sg.school_id AND g.id = sg.guardian_id
            JOIN students st
              ON st.school_id = sg.school_id AND st.id = sg.student_id
            WHERE sg.school_id = %s
              AND sg.guardian_id = ANY(%s::uuid[])
              AND sg.is_active = TRUE
              AND g.is_active = TRUE
            ORDER BY sg.guardian_id ASC, st.student_code ASC, st.id ASC;
            """,
            (school_id, guardian_ids),
        )
        return [
            VerifiedFamilyMemberRow(
                guardian_id=r[0],
                student_id=r[1],
                student_code=r[2],
                admission_no=r[3],
                student_name=r[4],
                student_status=r[5],
                relationship=r[6],
                is_primary_contact=bool(r[7]),
                is_fee_payer=bool(r[8]),
            )
            for r in rows
        ]

    def get_current_enrollments_for_students(
        self,
        cur,
        school_id: str,
        student_ids: list[str],
    ) -> dict[str, CurrentStudentEnrollmentRow]:
        """Batch fetch active enrollment metadata per student without fabricating former enrollments."""
        if not student_ids:
            return {}
        rows = self.fetch_all(
            cur,
            """
            SELECT DISTINCT ON (se.student_id)
                   se.student_id::text, se.id::text,
                   se.academic_year_id::text, ay.year_code, ay.name, ay.is_current,
                   se.class_id::text, c.class_code, c.name,
                   se.section_id::text, sec.name
            FROM student_enrollments se
            JOIN academic_years ay
              ON ay.school_id = se.school_id AND ay.id = se.academic_year_id
            JOIN classes c
              ON c.school_id = se.school_id AND c.id = se.class_id
            LEFT JOIN sections sec
              ON sec.school_id = se.school_id AND sec.id = se.section_id
            WHERE se.school_id = %s
              AND se.student_id = ANY(%s::uuid[])
              AND se.enrollment_status = 'ACTIVE'
            ORDER BY se.student_id,
                     CASE WHEN ay.is_current AND ay.status = 'ACTIVE' THEN 0 ELSE 1 END ASC,
                     ay.start_date DESC,
                     se.created_at DESC;
            """,
            (school_id, student_ids),
        )
        return {
            r[0]: CurrentStudentEnrollmentRow(
                enrollment_id=r[1],
                academic_year_id=r[2],
                academic_year_code=r[3],
                academic_year_name=r[4],
                is_current_year=bool(r[5]),
                class_id=r[6],
                class_code=r[7],
                class_name=r[8],
                section_id=r[9],
                section_name=r[10],
            )
            for r in rows
        }

    def get_outstanding_summaries_for_students(
        self,
        cur,
        school_id: str,
        student_ids: list[str],
        *,
        current_year_id: str | None,
    ) -> dict[str, tuple[int, Decimal, Decimal, Decimal]]:
        """Batch compute per-student collectible outstanding totals (invoice_count, total, curr, prev)."""
        if not student_ids:
            return {}
        rows = self.fetch_all(
            cur,
            """
            SELECT student_id::text,
                   COUNT(*),
                   COALESCE(SUM(total_amount - paid_amount - adjusted_amount), 0.00),
                   COALESCE(
                       SUM(total_amount - paid_amount - adjusted_amount)
                           FILTER (WHERE %s IS NOT NULL AND academic_year_id = %s::uuid),
                       0.00
                   ),
                   COALESCE(
                       SUM(total_amount - paid_amount - adjusted_amount)
                           FILTER (WHERE %s IS NOT NULL AND academic_year_id <> %s::uuid),
                       0.00
                   )
            FROM fee_invoices
            WHERE school_id = %s
              AND student_id = ANY(%s::uuid[])
              AND status NOT IN ('DRAFT', 'VOID', 'PAID')
              AND (total_amount - paid_amount - adjusted_amount) > 0.00
            GROUP BY student_id;
            """,
            (current_year_id, current_year_id, current_year_id, current_year_id, school_id, student_ids),
        )
        return {
            r[0]: (int(r[1]), Decimal(str(r[2])), Decimal(str(r[3])), Decimal(str(r[4])))
            for r in rows
        }

    def list_all_outstanding_classification_rows(
        self,
        cur,
        school_id: str,
        student_ids: list[str],
    ) -> list[dict[str, Any]]:
        """Fetch all unpaid collectible invoice metadata across all pages for full classification totals."""
        if not student_ids:
            return []
        rows = self.fetch_all(
            cur,
            """
            SELECT fi.student_id::text,
                   fi.academic_year_id::text,
                   ay.start_date,
                   ay.end_date,
                   ay.status,
                   fi.billing_period,
                   COALESCE(bp.start_date, bp_code.start_date),
                   COALESCE(bp.end_date, bp_code.end_date),
                   COALESCE(bp.period_type, bp_code.period_type),
                   (fi.total_amount - fi.paid_amount - fi.adjusted_amount) AS remaining_amount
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
            WHERE fi.school_id = %s
              AND fi.student_id = ANY(%s::uuid[])
              AND fi.status NOT IN ('DRAFT', 'VOID', 'PAID')
              AND (fi.total_amount - fi.paid_amount - fi.adjusted_amount) > 0.00;
            """,
            (school_id, student_ids),
        )
        return [
            {
                "student_id": r[0],
                "academic_year_id": r[1],
                "academic_year_start_date": r[2],
                "academic_year_end_date": r[3],
                "academic_year_status": r[4],
                "billing_period": r[5],
                "period_start_date": r[6],
                "period_end_date": r[7],
                "period_type": r[8],
                "remaining_amount": Decimal(str(r[9])),
            }
            for r in rows
        ]

    def list_partitioned_outstanding_invoices_for_students(
        self,
        cur,
        school_id: str,
        student_ids: list[str],
        *,
        invoice_limit: int = 50,
        invoice_offset: int = 0,
    ) -> dict[str, list[OutstandingInvoiceRow]]:
        """Batch fetch bounded deterministically ordered collectible invoices per student."""
        if not student_ids:
            return {}
        start_rn = invoice_offset + 1
        end_rn = invoice_offset + invoice_limit
        rows = self.fetch_all(
            cur,
            """
            SELECT id_txt, school_txt, student_txt, invoice_no,
                   ay_txt, year_code, ay_name, start_date,
                   billing_period, issue_date, due_date,
                   total_amount, paid_amount, adjusted_amount,
                   status, updated_at,
                   ay_end_date, ay_status,
                   bp_id_txt, bp_name, bp_type, bp_start_date, bp_end_date, discount_amount
            FROM (
                SELECT fi.id::text AS id_txt,
                       fi.school_id::text AS school_txt,
                       fi.student_id::text AS student_txt,
                       fi.invoice_no,
                       fi.academic_year_id::text AS ay_txt,
                       ay.year_code,
                       ay.name AS ay_name,
                       ay.start_date,
                       fi.billing_period,
                       fi.issue_date,
                       fi.due_date,
                       fi.total_amount,
                       fi.paid_amount,
                       fi.adjusted_amount,
                       fi.status,
                       fi.updated_at,
                       ay.end_date AS ay_end_date,
                       ay.status AS ay_status,
                       COALESCE(bp.id, bp_code.id)::text AS bp_id_txt,
                       COALESCE(bp.name, bp_code.name) AS bp_name,
                       COALESCE(bp.period_type, bp_code.period_type) AS bp_type,
                       COALESCE(bp.start_date, bp_code.start_date) AS bp_start_date,
                       COALESCE(bp.end_date, bp_code.end_date) AS bp_end_date,
                       fi.discount_amount,
                       ROW_NUMBER() OVER (
                           PARTITION BY fi.student_id
                           ORDER BY ay.start_date ASC,
                                    COALESCE(bp.start_date, bp_code.start_date, fi.due_date) ASC,
                                    fi.due_date ASC, fi.issue_date ASC, fi.invoice_no ASC, fi.id ASC
                       ) AS rn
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
                WHERE fi.school_id = %s
                  AND fi.student_id = ANY(%s::uuid[])
                  AND fi.status NOT IN ('DRAFT', 'VOID', 'PAID')
                  AND (fi.total_amount - fi.paid_amount - fi.adjusted_amount) > 0.00
            ) ranked
            WHERE rn BETWEEN %s AND %s
            ORDER BY student_txt ASC, rn ASC;
            """,
            (school_id, student_ids, start_rn, end_rn),
        )
        grouped: dict[str, list[OutstandingInvoiceRow]] = {}
        for r in rows:
            inv = self._to_invoice_row(r)
            grouped.setdefault(inv.student_id, []).append(inv)
        return grouped

    def get_students_payment_identities(
        self,
        cur,
        school_id: str,
        student_ids: list[str],
    ) -> dict[str, StudentPaymentIdentityRow]:
        """Batch fetch non-sensitive student identities for multiple selected siblings."""
        if not student_ids:
            return {}
        rows = self.fetch_all(
            cur,
            """
            SELECT id::text, school_id::text, student_code, admission_no, full_name, status
            FROM students
            WHERE school_id = %s AND id = ANY(%s::uuid[]);
            """,
            (school_id, student_ids),
        )
        return {
            r[0]: StudentPaymentIdentityRow(
                id=r[0],
                school_id=r[1],
                student_code=r[2],
                admission_no=r[3],
                full_name=r[4],
                status=r[5],
            )
            for r in rows
        }

    def lock_family_guardian_for_share(
        self,
        cur,
        school_id: str,
        guardian_id: str,
    ) -> VerifiedFamilyGuardianRow | None:
        """Acquire FOR SHARE lock on guardians row to block concurrent deactivation mid-payment."""
        r = self.fetch_one(
            cur,
            """
            SELECT id::text, school_id::text, full_name, is_active
            FROM guardians
            WHERE school_id = %s AND id = %s
            FOR SHARE;
            """,
            (school_id, guardian_id),
        )
        if not r:
            return None
        return VerifiedFamilyGuardianRow(
            id=r[0],
            school_id=r[1],
            full_name=r[2],
            is_active=bool(r[3]),
        )

    def list_active_family_members_for_guardian_for_share(
        self,
        cur,
        school_id: str,
        guardian_id: str,
    ) -> list[VerifiedFamilyMemberRow]:
        """Acquire FOR SHARE locks on active student_guardians rows to block mid-payment soft-end."""
        rows = self.fetch_all(
            cur,
            """
            SELECT sg.guardian_id::text,
                   st.id::text, st.student_code, st.admission_no, st.full_name, st.status,
                   sg.relationship, sg.is_primary_contact, sg.is_fee_payer
            FROM student_guardians sg
            JOIN guardians g
              ON g.school_id = sg.school_id AND g.id = sg.guardian_id
            JOIN students st
              ON st.school_id = sg.school_id AND st.id = sg.student_id
            WHERE sg.school_id = %s
              AND sg.guardian_id = %s
              AND sg.is_active = TRUE
              AND g.is_active = TRUE
            ORDER BY st.student_code ASC, st.id ASC
            FOR SHARE OF sg;
            """,
            (school_id, guardian_id),
        )
        return [
            VerifiedFamilyMemberRow(
                guardian_id=r[0],
                student_id=r[1],
                student_code=r[2],
                admission_no=r[3],
                student_name=r[4],
                student_status=r[5],
                relationship=r[6],
                is_primary_contact=bool(r[7]),
                is_fee_payer=bool(r[8]),
            )
            for r in rows
        ]

    def get_latest_student_ledger_balances(
        self,
        cur,
        school_id: str,
        student_ids: list[str],
    ) -> dict[str, Decimal]:
        """Batch fetch latest student_fee_ledger running balance per student (zero N+1)."""
        if not student_ids:
            return {}
        rows = self.fetch_all(
            cur,
            """
            SELECT DISTINCT ON (student_id)
                   student_id::text, balance_after
            FROM student_fee_ledger
            WHERE school_id = %s AND student_id = ANY(%s::uuid[])
            ORDER BY student_id, posted_at DESC, created_at DESC, id DESC;
            """,
            (school_id, student_ids),
        )
        return {r[0]: Decimal(str(r[1])) for r in rows}

    # -----------------------------------------------------------------------
    # Step 9D.5 — Advance Fee Collection & Authoritative Balance Queries
    # -----------------------------------------------------------------------

    def lock_students_for_update(
        self,
        cur,
        school_id: str,
        student_ids: list[str],
    ) -> list[str]:
        """Acquire deterministic ascending-UUID FOR UPDATE locks on target student rows."""
        ordered = sorted({sid for sid in student_ids if sid})
        if not ordered:
            return []
        rows = self.fetch_all(
            cur,
            """
            SELECT id::text
            FROM students
            WHERE school_id = %s AND id = ANY(%s::uuid[])
            ORDER BY id ASC
            FOR UPDATE;
            """,
            (school_id, ordered),
        )
        return [r[0] for r in rows]

    def get_fallback_school_academic_year_id(
        self,
        cur,
        school_id: str,
    ) -> str | None:
        """Resolve an existing real academic year ID for required ledger FK posting (never fabricated)."""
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

    def create_advance_credit_record(
        self,
        cur,
        *,
        school_id: str,
        student_id: str,
        source_payment_id: str,
        academic_year_id: str | None,
        original_amount: Decimal,
        created_by: str,
    ) -> tuple[str, datetime]:
        """Create one authoritative student_advance_credits row linked to its source payment."""
        row = self.fetch_one(
            cur,
            """
            INSERT INTO student_advance_credits (
                school_id, student_id, source_payment_id, academic_year_id,
                original_amount, utilized_amount, refunded_amount, reversed_amount,
                status, created_by
            ) VALUES (
                %s, %s, %s, %s,
                %s, 0.00, 0.00, 0.00,
                'AVAILABLE', %s
            )
            RETURNING id::text, created_at;
            """,
            (
                school_id,
                student_id,
                source_payment_id,
                academic_year_id,
                original_amount,
                created_by,
            ),
        )
        return row[0], row[1]

    def append_advance_credit_ledger_entry(
        self,
        cur,
        *,
        school_id: str,
        student_id: str,
        academic_year_id: str,
        amount: Decimal,
        balance_after: Decimal,
        credit_id: str,
        payment_no: str,
        description: str,
        posted_by: str,
        posted_at: datetime,
    ) -> None:
        """Append immutable ADVANCE_CREDIT CREDIT ledger entry referencing student_advance_credits.id."""
        cur.execute(
            """
            INSERT INTO student_fee_ledger (
                school_id, student_id, academic_year_id, entry_type, direction,
                amount, balance_after, reference_type, reference_id, reference_code,
                description, posted_by, posted_at
            ) VALUES (%s, %s, %s, 'ADVANCE_CREDIT', 'CREDIT', %s, %s, 'ADVANCE', %s, %s, %s, %s, %s);
            """,
            (
                school_id,
                student_id,
                academic_year_id,
                amount,
                balance_after,
                credit_id,
                payment_no,
                description,
                posted_by,
                posted_at,
            ),
        )

    def get_student_advance_summary(
        self,
        cur,
        school_id: str,
        student_id: str,
    ) -> StudentAdvanceSummaryRow:
        """Compute complete pagination-independent advance totals from student_advance_credits."""
        row = self.fetch_one(
            cur,
            """
            SELECT
                COUNT(*),
                COUNT(*) FILTER (
                    WHERE status = 'AVAILABLE'
                      AND (original_amount - utilized_amount - refunded_amount - reversed_amount) > 0.00
                ),
                COALESCE(SUM(original_amount), 0.00),
                COALESCE(SUM(utilized_amount), 0.00),
                COALESCE(SUM(refunded_amount), 0.00),
                COALESCE(SUM(reversed_amount), 0.00),
                COALESCE(
                    SUM(
                        CASE
                            WHEN status = 'AVAILABLE'
                            THEN GREATEST(original_amount - utilized_amount - refunded_amount - reversed_amount, 0.00)
                            ELSE 0.00
                        END
                    ),
                    0.00
                )
            FROM student_advance_credits
            WHERE school_id = %s AND student_id = %s;
            """,
            (school_id, student_id),
        )
        return StudentAdvanceSummaryRow(
            credit_count=int(row[0] or 0),
            available_credit_count=int(row[1] or 0),
            total_original_amount=Decimal(str(row[2])),
            total_utilized_amount=Decimal(str(row[3])),
            total_refunded_amount=Decimal(str(row[4])),
            total_reversed_amount=Decimal(str(row[5])),
            total_available_advance=Decimal(str(row[6])),
        )

    def list_student_advance_credits(
        self,
        cur,
        school_id: str,
        student_id: str,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> list[StudentAdvanceCreditRow]:
        """Fetch deterministically ordered paginated student_advance_credits with source payment metadata."""
        rows = self.fetch_all(
            cur,
            """
            SELECT sac.id::text, sac.school_id::text, sac.student_id::text,
                   sac.source_payment_id::text, p.payment_no, p.payment_mode, p.status,
                   p.paid_at, p.collected_by::text, p.collected_by_role,
                   COALESCE(eu.full_name, sr.full_name) AS collector_name,
                   r.id::text, r.receipt_no,
                   sac.academic_year_id::text, ay.year_code, ay.name,
                   sac.original_amount, sac.utilized_amount, sac.refunded_amount, sac.reversed_amount,
                   sac.status, sac.created_at, sac.updated_at
            FROM student_advance_credits sac
            JOIN payments p
              ON p.school_id = sac.school_id AND p.id = sac.source_payment_id
            LEFT JOIN receipts r
              ON r.school_id = p.school_id AND r.payment_id = p.id
            LEFT JOIN academic_years ay
              ON ay.school_id = sac.school_id AND ay.id = sac.academic_year_id
            LEFT JOIN erp_users eu
              ON eu.school_id = p.school_id AND eu.id = p.collected_by AND p.collected_by_role = 'CASHIER'
            LEFT JOIN staff_registry sr
              ON sr.school_id = p.school_id AND sr.id = p.collected_by AND p.collected_by_role <> 'CASHIER'
            WHERE sac.school_id = %s AND sac.student_id = %s
            ORDER BY sac.created_at DESC, sac.id DESC
            LIMIT %s OFFSET %s;
            """,
            (school_id, student_id, limit, offset),
        )
        return [
            StudentAdvanceCreditRow(
                id=r[0],
                school_id=r[1],
                student_id=r[2],
                source_payment_id=r[3],
                payment_no=r[4],
                payment_mode=r[5],
                payment_status=r[6],
                payment_paid_at=r[7],
                collected_by=r[8],
                collected_by_role=r[9],
                collector_name=r[10],
                receipt_id=r[11],
                receipt_no=r[12],
                academic_year_id=r[13],
                academic_year_code=r[14],
                academic_year_name=r[15],
                original_amount=Decimal(str(r[16])),
                utilized_amount=Decimal(str(r[17])),
                refunded_amount=Decimal(str(r[18])),
                reversed_amount=Decimal(str(r[19])),
                status=r[20],
                created_at=r[21],
                updated_at=r[22],
            )
            for r in rows
        ]

    # -----------------------------------------------------------------------
    # Step 9D.6 — Advance Utilization & Carry-Forward Repository Methods
    # -----------------------------------------------------------------------

    def lock_payments_for_share(
        self,
        cur,
        school_id: str,
        payment_ids: list[str],
    ) -> list[str]:
        """Acquire ascending-UUID FOR SHARE locks on source payments (matches refund trigger order)."""
        ordered = sorted({pid for pid in payment_ids if pid})
        if not ordered:
            return []
        rows = self.fetch_all(
            cur,
            """
            SELECT id::text
            FROM payments
            WHERE school_id = %s AND id = ANY(%s::uuid[])
            ORDER BY id ASC
            FOR SHARE;
            """,
            (school_id, ordered),
        )
        return [r[0] for r in rows]

    def get_advance_credits_by_ids(
        self,
        cur,
        school_id: str,
        credit_ids: list[str],
        *,
        for_update: bool = False,
    ) -> list[StudentAdvanceCreditRow]:
        """Fetch selected student_advance_credits in ascending UUID order (optional FOR UPDATE OF sac)."""
        ordered = sorted({cid for cid in credit_ids if cid})
        if not ordered:
            return []
        lock_clause = " FOR UPDATE OF sac" if for_update else ""
        rows = self.fetch_all(
            cur,
            f"""
            SELECT sac.id::text, sac.school_id::text, sac.student_id::text,
                   sac.source_payment_id::text, p.payment_no, p.payment_mode, p.status,
                   p.paid_at, p.collected_by::text, p.collected_by_role,
                   COALESCE(eu.full_name, sr.full_name) AS collector_name,
                   r.id::text, r.receipt_no,
                   sac.academic_year_id::text, ay.year_code, ay.name,
                   sac.original_amount, sac.utilized_amount, sac.refunded_amount, sac.reversed_amount,
                   sac.status, sac.created_at, sac.updated_at
            FROM student_advance_credits sac
            JOIN payments p
              ON p.school_id = sac.school_id AND p.id = sac.source_payment_id
            LEFT JOIN receipts r
              ON r.school_id = p.school_id AND r.payment_id = p.id
            LEFT JOIN academic_years ay
              ON ay.school_id = sac.school_id AND ay.id = sac.academic_year_id
            LEFT JOIN erp_users eu
              ON eu.school_id = p.school_id AND eu.id = p.collected_by AND p.collected_by_role = 'CASHIER'
            LEFT JOIN staff_registry sr
              ON sr.school_id = p.school_id AND sr.id = p.collected_by AND p.collected_by_role <> 'CASHIER'
            WHERE sac.school_id = %s AND sac.id = ANY(%s::uuid[])
            ORDER BY sac.id ASC{lock_clause};
            """,
            (school_id, ordered),
        )
        return [
            StudentAdvanceCreditRow(
                id=r[0],
                school_id=r[1],
                student_id=r[2],
                source_payment_id=r[3],
                payment_no=r[4],
                payment_mode=r[5],
                payment_status=r[6],
                payment_paid_at=r[7],
                collected_by=r[8],
                collected_by_role=r[9],
                collector_name=r[10],
                receipt_id=r[11],
                receipt_no=r[12],
                academic_year_id=r[13],
                academic_year_code=r[14],
                academic_year_name=r[15],
                original_amount=Decimal(str(r[16])),
                utilized_amount=Decimal(str(r[17])),
                refunded_amount=Decimal(str(r[18])),
                reversed_amount=Decimal(str(r[19])),
                status=r[20],
                created_at=r[21],
                updated_at=r[22],
            )
            for r in rows
        ]

    def get_reserved_advance_refunds_by_payment(
        self,
        cur,
        school_id: str,
        source_payment_ids: list[str],
    ) -> dict[str, Decimal]:
        """Batch fetch pending REQUESTED/APPROVED advance-only refunds reserving credit balance."""
        ordered = sorted({pid for pid in source_payment_ids if pid})
        if not ordered:
            return {}
        rows = self.fetch_all(
            cur,
            """
            SELECT payment_id::text, COALESCE(SUM(amount), 0.00)
            FROM refunds
            WHERE school_id = %s
              AND payment_id = ANY(%s::uuid[])
              AND invoice_id IS NULL
              AND status IN ('REQUESTED', 'APPROVED')
            GROUP BY payment_id;
            """,
            (school_id, ordered),
        )
        return {r[0]: Decimal(str(r[1])) for r in rows}

    def insert_advance_credit_applications(
        self,
        cur,
        *,
        school_id: str,
        student_id: str,
        applied_by: str,
        applied_at: datetime,
        applications: list[tuple[str, str, Decimal, str, str]],
    ) -> list[str]:
        """Insert append-only advance_credit_applications rows and return generated IDs."""
        created_ids: list[str] = []
        for credit_id, invoice_id, applied_amount, row_idem_key, remarks in applications:
            row = self.fetch_one(
                cur,
                """
                INSERT INTO advance_credit_applications (
                    school_id, advance_credit_id, student_id, invoice_id,
                    applied_amount, idempotency_key, remarks, applied_by, applied_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id::text;
                """,
                (
                    school_id,
                    credit_id,
                    student_id,
                    invoice_id,
                    applied_amount,
                    row_idem_key,
                    remarks,
                    applied_by,
                    applied_at,
                ),
            )
            created_ids.append(row[0])
        return created_ids

    def update_advance_credit_utilized_balance(
        self,
        cur,
        *,
        school_id: str,
        credit_id: str,
        new_utilized_amount: Decimal,
        new_status: str,
    ) -> None:
        cur.execute(
            """
            UPDATE student_advance_credits
            SET utilized_amount = %s,
                status = %s
            WHERE school_id = %s AND id = %s;
            """,
            (new_utilized_amount, new_status, school_id, credit_id),
        )

    def update_invoice_advance_adjusted_balance(
        self,
        cur,
        *,
        school_id: str,
        invoice_id: str,
        new_adjusted_amount: Decimal,
        new_status: str,
    ) -> None:
        """Update fee_invoices.adjusted_amount and status without altering paid_amount."""
        cur.execute(
            """
            UPDATE fee_invoices
            SET adjusted_amount = %s,
                status = %s
            WHERE school_id = %s AND id = %s;
            """,
            (new_adjusted_amount, new_status, school_id, invoice_id),
        )

    def append_advance_applied_ledger_entry(
        self,
        cur,
        *,
        school_id: str,
        student_id: str,
        academic_year_id: str,
        amount: Decimal,
        balance_after: Decimal,
        invoice_id: str,
        invoice_no: str,
        description: str,
        posted_by: str,
        posted_at: datetime,
    ) -> None:
        """Append ADVANCE_APPLIED DEBIT reclassification entry preserving neutral net balance_after."""
        cur.execute(
            """
            INSERT INTO student_fee_ledger (
                school_id, student_id, academic_year_id, entry_type, direction,
                amount, balance_after, reference_type, reference_id, reference_code,
                description, posted_by, posted_at
            ) VALUES (%s, %s, %s, 'ADVANCE_APPLIED', 'DEBIT', %s, %s, 'INVOICE', %s, %s, %s, %s, %s);
            """,
            (
                school_id,
                student_id,
                academic_year_id,
                amount,
                balance_after,
                invoice_id,
                invoice_no,
                description,
                posted_by,
                posted_at,
            ),
        )

    def list_applications_for_credits(
        self,
        cur,
        school_id: str,
        credit_ids: list[str],
    ) -> list[AdvanceCreditApplicationDetailRow]:
        """Batch fetch utilization history across displayed advance credit IDs (zero N+1)."""
        if not credit_ids:
            return []
        rows = self.fetch_all(
            cur,
            """
            SELECT aca.id::text, aca.school_id::text, aca.advance_credit_id::text,
                   aca.student_id::text, fi.id::text, fi.invoice_no,
                   fi.academic_year_id::text, ay.year_code, ay.name,
                   aca.applied_amount, aca.remarks, aca.applied_by::text, aca.applied_at,
                   sac.source_payment_id::text, p.payment_no,
                   p.collected_by::text, p.collected_by_role
            FROM advance_credit_applications aca
            JOIN student_advance_credits sac
              ON sac.school_id = aca.school_id AND sac.id = aca.advance_credit_id
            JOIN payments p
              ON p.school_id = sac.school_id AND p.id = sac.source_payment_id
            JOIN fee_invoices fi
              ON fi.school_id = aca.school_id AND fi.id = aca.invoice_id
            JOIN academic_years ay
              ON ay.school_id = fi.school_id AND ay.id = fi.academic_year_id
            WHERE aca.school_id = %s AND aca.advance_credit_id = ANY(%s::uuid[])
            ORDER BY aca.applied_at DESC, aca.id DESC;
            """,
            (school_id, credit_ids),
        )
        return [
            AdvanceCreditApplicationDetailRow(
                id=r[0],
                school_id=r[1],
                advance_credit_id=r[2],
                student_id=r[3],
                invoice_id=r[4],
                invoice_no=r[5],
                academic_year_id=r[6],
                academic_year_code=r[7],
                academic_year_name=r[8],
                applied_amount=Decimal(str(r[9])),
                remarks=r[10],
                applied_by=r[11],
                applied_at=r[12],
                source_payment_id=r[13],
                source_payment_no=r[14],
                source_collected_by=r[15],
                source_collected_by_role=r[16],
            )
            for r in rows
        ]

    def count_student_advance_applications(
        self,
        cur,
        school_id: str,
        student_id: str,
    ) -> int:
        r = self.fetch_one(
            cur,
            "SELECT COUNT(*) FROM advance_credit_applications WHERE school_id = %s AND student_id = %s;",
            (school_id, student_id),
        )
        return int(r[0]) if r else 0

    def list_student_advance_applications(
        self,
        cur,
        school_id: str,
        student_id: str,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> list[AdvanceCreditApplicationDetailRow]:
        """Paginated utilization applications for a student in deterministic newest-first order."""
        rows = self.fetch_all(
            cur,
            """
            SELECT aca.id::text, aca.school_id::text, aca.advance_credit_id::text,
                   aca.student_id::text, fi.id::text, fi.invoice_no,
                   fi.academic_year_id::text, ay.year_code, ay.name,
                   aca.applied_amount, aca.remarks, aca.applied_by::text, aca.applied_at,
                   sac.source_payment_id::text, p.payment_no,
                   p.collected_by::text, p.collected_by_role
            FROM advance_credit_applications aca
            JOIN student_advance_credits sac
              ON sac.school_id = aca.school_id AND sac.id = aca.advance_credit_id
            JOIN payments p
              ON p.school_id = sac.school_id AND p.id = sac.source_payment_id
            JOIN fee_invoices fi
              ON fi.school_id = aca.school_id AND fi.id = aca.invoice_id
            JOIN academic_years ay
              ON ay.school_id = fi.school_id AND ay.id = fi.academic_year_id
            WHERE aca.school_id = %s AND aca.student_id = %s
            ORDER BY aca.applied_at DESC, aca.id DESC
            LIMIT %s OFFSET %s;
            """,
            (school_id, student_id, limit, offset),
        )
        return [
            AdvanceCreditApplicationDetailRow(
                id=r[0],
                school_id=r[1],
                advance_credit_id=r[2],
                student_id=r[3],
                invoice_id=r[4],
                invoice_no=r[5],
                academic_year_id=r[6],
                academic_year_code=r[7],
                academic_year_name=r[8],
                applied_amount=Decimal(str(r[9])),
                remarks=r[10],
                applied_by=r[11],
                applied_at=r[12],
                source_payment_id=r[13],
                source_payment_no=r[14],
                source_collected_by=r[15],
                source_collected_by_role=r[16],
            )
            for r in rows
        ]

    def mark_utilization_preview_executed(
        self,
        cur,
        *,
        school_id: str,
        preview_id: str,
        idempotency_key: str,
        executed_at: datetime,
    ) -> None:
        """Mark ADVANCE_UTILIZATION preview EXECUTED without creating a fake executed_payment_id."""
        cur.execute(
            """
            UPDATE payment_preview_batches
            SET status = 'EXECUTED',
                idempotency_key = %s,
                executed_payment_id = NULL,
                executed_at = %s
            WHERE school_id = %s AND id = %s;
            """,
            (idempotency_key, executed_at, school_id, preview_id),
        )

    def list_invoice_items_by_invoice_ids(
        self,
        cur,
        school_id: str,
        invoice_ids: list[str],
    ) -> dict[str, list[dict[str, Any]]]:
        """Batch fetch lightweight fee-head items for a page of outstanding invoices."""
        if not invoice_ids:
            return {}
        rows = self.fetch_all(
            cur,
            """
            SELECT fii.invoice_id::text,
                   fii.fee_head_id::text,
                   COALESCE(fii.fee_head_code, fh.head_code),
                   COALESCE(fii.fee_head_name, fh.name),
                   COALESCE(fii.fee_frequency, fh.frequency),
                   fii.unit_amount,
                   fii.discount_amount,
                   fii.net_amount
            FROM fee_invoice_items fii
            LEFT JOIN fee_heads fh
              ON fh.school_id = fii.school_id AND fh.id = fii.fee_head_id
            WHERE fii.school_id = %s
              AND fii.invoice_id = ANY(%s::uuid[])
              AND fii.is_active_charge = TRUE
            ORDER BY fii.created_at ASC, fii.id ASC;
            """,
            (school_id, invoice_ids),
        )
        out: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            out.setdefault(r[0], []).append(
                {
                    "fee_head_id": r[1],
                    "fee_head_code": r[2],
                    "fee_head_name": r[3],
                    "fee_frequency": r[4],
                    "unit_amount": f"{Decimal(str(r[5])):.2f}",
                    "discount_amount": f"{Decimal(str(r[6])):.2f}",
                    "net_amount": f"{Decimal(str(r[7])):.2f}",
                }
            )
        return out
