"""Repositories for Invoices, Items, Generation Batches, Append-Only Ledger & Late Fees (Steps 8D-8E)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class InvoiceGenerationBatchRow:
    id: str
    school_id: str
    academic_year_id: str
    class_id: str | None
    billing_period: str
    billing_period_id: str | None
    preview_hash: str
    preview_payload: dict[str, Any]
    preview_expires_at: datetime
    idempotency_key: str | None
    status: str
    generated_count: int
    skipped_count: int
    created_by: str
    executed_at: datetime | None
    created_at: datetime | None


@dataclass(frozen=True)
class FeeInvoiceRow:
    id: str
    school_id: str
    invoice_no: str
    student_id: str
    student_code: str | None
    student_name: str | None
    academic_year_id: str
    academic_year_code: str | None
    enrollment_id: str | None
    class_id: str | None
    class_code: str | None
    class_name: str | None
    section_name: str | None
    billing_period: str
    billing_period_id: str | None
    structure_set_id: str | None
    generation_batch_id: str | None
    idempotency_key: str | None
    pdf_file_id: str | None
    issue_date: date
    due_date: date
    subtotal_amount: Decimal
    discount_amount: Decimal
    fine_amount: Decimal
    total_amount: Decimal
    paid_amount: Decimal
    adjusted_amount: Decimal
    status: str
    notes: str | None
    calculation_policy_snapshot: dict[str, Any]
    previous_outstanding_snapshot: Decimal | None
    created_by: str
    created_at: datetime | None
    updated_at: datetime | None
    branding_snapshot: dict[str, Any] = field(default_factory=dict)
    academic_year_start_date: date | None = None
    academic_year_end_date: date | None = None
    academic_year_status: str | None = None
    billing_period_name: str | None = None
    billing_period_type: str | None = None
    billing_period_start_date: date | None = None
    billing_period_end_date: date | None = None


@dataclass(frozen=True)
class FeeInvoiceItemRow:
    id: str
    school_id: str
    invoice_id: str
    fee_head_id: str
    fee_head_code: str | None
    fee_head_name: str | None
    fee_frequency: str | None
    description: str
    quantity: int
    unit_amount: Decimal
    discount_amount: Decimal
    net_amount: Decimal
    billing_obligation_key: str | None
    is_one_time_charge: bool
    is_active_charge: bool
    source_structure_id: str | None
    source_structure_set_id: str | None
    source_assignment_id: str | None
    concession_snapshot: list[Any]
    calculation_snapshot: dict[str, Any]


@dataclass(frozen=True)
class LateFeeRuleRow:
    id: str
    school_id: str
    rule_code: str
    name: str
    academic_year_id: str | None
    fee_head_id: str | None
    calculation_type: str
    rate_value: Decimal
    grace_days: int
    max_late_fee: Decimal | None
    effective_from: date | None
    effective_to: date | None
    allow_compounding: bool
    is_active: bool
    created_by: str
    created_at: datetime | None
    updated_at: datetime | None


@dataclass(frozen=True)
class LateFeeApplicationRow:
    id: str
    school_id: str
    source_invoice_id: str
    fine_invoice_id: str
    fine_invoice_no: str | None
    fine_rule_id: str
    rule_code: str | None
    application_period_key: str
    charge_start_date: date
    charge_end_date: date
    overdue_days: int
    base_amount: Decimal
    fine_amount: Decimal
    applied_by: str
    applied_at: datetime | None


class InvoiceRepository(BaseRepository):
    _INV_SELECT = """
        SELECT fi.id::text, fi.school_id::text, fi.invoice_no,
               fi.student_id::text, s.student_code, s.full_name,
               fi.academic_year_id::text, ay.year_code,
               fi.enrollment_id::text, se.class_id::text, c.class_code, c.name, sec.name,
               fi.billing_period, fi.billing_period_id::text, fi.structure_set_id::text,
               fi.generation_batch_id::text, fi.idempotency_key, fi.pdf_file_id::text,
               fi.issue_date, fi.due_date,
               fi.subtotal_amount, fi.discount_amount, fi.fine_amount,
               fi.total_amount, fi.paid_amount, fi.adjusted_amount,
               fi.status, fi.notes, fi.calculation_policy_snapshot,
               fi.previous_outstanding_snapshot, fi.created_by::text,
               fi.created_at, fi.updated_at, fi.branding_snapshot,
               ay.start_date, ay.end_date, ay.status,
               COALESCE(bp.name, bp_code.name),
               COALESCE(bp.period_type, bp_code.period_type),
               COALESCE(bp.start_date, bp_code.start_date),
               COALESCE(bp.end_date, bp_code.end_date)
        FROM fee_invoices fi
        JOIN students s ON s.school_id = fi.school_id AND s.id = fi.student_id
        JOIN academic_years ay ON ay.school_id = fi.school_id AND ay.id = fi.academic_year_id
        LEFT JOIN student_enrollments se ON se.school_id = fi.school_id AND se.id = fi.enrollment_id
        LEFT JOIN classes c ON c.school_id = se.school_id AND c.id = se.class_id
        LEFT JOIN sections sec ON sec.school_id = se.school_id AND sec.id = se.section_id
        LEFT JOIN billing_periods bp ON bp.school_id = fi.school_id AND bp.id = fi.billing_period_id
        LEFT JOIN billing_periods bp_code
          ON fi.billing_period_id IS NULL
         AND bp_code.school_id = fi.school_id
         AND bp_code.academic_year_id = fi.academic_year_id
         AND UPPER(bp_code.period_code) = UPPER(fi.billing_period)
    """

    @staticmethod
    def _to_inv(r: tuple[Any, ...]) -> FeeInvoiceRow:
        return FeeInvoiceRow(
            id=r[0], school_id=r[1], invoice_no=r[2],
            student_id=r[3], student_code=r[4], student_name=r[5],
            academic_year_id=r[6], academic_year_code=r[7],
            enrollment_id=r[8], class_id=r[9], class_code=r[10], class_name=r[11], section_name=r[12],
            billing_period=r[13], billing_period_id=r[14], structure_set_id=r[15],
            generation_batch_id=r[16], idempotency_key=r[17], pdf_file_id=r[18],
            issue_date=r[19], due_date=r[20],
            subtotal_amount=Decimal(str(r[21])), discount_amount=Decimal(str(r[22])),
            fine_amount=Decimal(str(r[23])), total_amount=Decimal(str(r[24])),
            paid_amount=Decimal(str(r[25])), adjusted_amount=Decimal(str(r[26])),
            status=r[27], notes=r[28], calculation_policy_snapshot=dict(r[29] or {}),
            previous_outstanding_snapshot=Decimal(str(r[30])) if r[30] is not None else None,
            created_by=r[31], created_at=r[32], updated_at=r[33],
            branding_snapshot=dict(r[34] or {}) if len(r) > 34 else {},
            academic_year_start_date=r[35] if len(r) > 35 else None,
            academic_year_end_date=r[36] if len(r) > 36 else None,
            academic_year_status=r[37] if len(r) > 37 else None,
            billing_period_name=r[38] if len(r) > 38 else None,
            billing_period_type=r[39] if len(r) > 39 else None,
            billing_period_start_date=r[40] if len(r) > 40 else None,
            billing_period_end_date=r[41] if len(r) > 41 else None,
        )

    @staticmethod
    def _to_item(r: tuple[Any, ...]) -> FeeInvoiceItemRow:
        return FeeInvoiceItemRow(
            id=r[0], school_id=r[1], invoice_id=r[2], fee_head_id=r[3],
            fee_head_code=r[4], fee_head_name=r[5], fee_frequency=r[6],
            description=r[7], quantity=int(r[8]),
            unit_amount=Decimal(str(r[9])), discount_amount=Decimal(str(r[10])),
            net_amount=Decimal(str(r[11])), billing_obligation_key=r[12],
            is_one_time_charge=bool(r[13]), is_active_charge=bool(r[14]),
            source_structure_id=r[15], source_structure_set_id=r[16],
            source_assignment_id=r[17], concession_snapshot=list(r[18] or []),
            calculation_snapshot=dict(r[19] or {}),
        )

    @staticmethod
    def _to_batch(r: tuple[Any, ...]) -> InvoiceGenerationBatchRow:
        return InvoiceGenerationBatchRow(
            id=r[0], school_id=r[1], academic_year_id=r[2], class_id=r[3],
            billing_period=r[4], billing_period_id=r[5], preview_hash=r[6],
            preview_payload=dict(r[7] or {}), preview_expires_at=r[8],
            idempotency_key=r[9], status=r[10], generated_count=int(r[11]),
            skipped_count=int(r[12]), created_by=r[13], executed_at=r[14], created_at=r[15],
        )

    def create_batch(
        self, cur, *, school_id: str, academic_year_id: str, class_id: str | None,
        billing_period: str, billing_period_id: str | None, preview_hash: str,
        preview_payload: dict[str, Any], preview_expires_at: datetime, created_by: str,
    ) -> InvoiceGenerationBatchRow:
        row = self.fetch_one(
            cur,
            """
            INSERT INTO invoice_generation_batches (
                school_id, academic_year_id, class_id, billing_period, billing_period_id,
                preview_hash, preview_payload, preview_expires_at, status, created_by
            ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, 'PREVIEWED', %s)
            RETURNING id::text, school_id::text, academic_year_id::text, class_id::text,
                      billing_period, billing_period_id::text, preview_hash, preview_payload,
                      preview_expires_at, idempotency_key, status, generated_count,
                      skipped_count, created_by::text, executed_at, created_at;
            """,
            (
                school_id, academic_year_id, class_id, billing_period, billing_period_id,
                preview_hash, json.dumps(preview_payload), preview_expires_at, created_by,
            ),
        )
        return self._to_batch(row)

    def get_batch_by_id(self, cur, school_id: str, batch_id: str, *, for_update: bool = False) -> InvoiceGenerationBatchRow | None:
        lock = " FOR UPDATE" if for_update else ""
        row = self.fetch_one(
            cur,
            f"""
            SELECT id::text, school_id::text, academic_year_id::text, class_id::text,
                   billing_period, billing_period_id::text, preview_hash, preview_payload,
                   preview_expires_at, idempotency_key, status, generated_count,
                   skipped_count, created_by::text, executed_at, created_at
            FROM invoice_generation_batches WHERE school_id = %s AND id = %s{lock};
            """,
            (school_id, batch_id),
        )
        return self._to_batch(row) if row else None

    def get_batch_by_idempotency(self, cur, school_id: str, idempotency_key: str) -> InvoiceGenerationBatchRow | None:
        row = self.fetch_one(
            cur,
            """
            SELECT id::text, school_id::text, academic_year_id::text, class_id::text,
                   billing_period, billing_period_id::text, preview_hash, preview_payload,
                   preview_expires_at, idempotency_key, status, generated_count,
                   skipped_count, created_by::text, executed_at, created_at
            FROM invoice_generation_batches WHERE school_id = %s AND idempotency_key = %s;
            """,
            (school_id, idempotency_key),
        )
        return self._to_batch(row) if row else None

    def complete_batch(
        self, cur, *, school_id: str, batch_id: str, idempotency_key: str | None,
        status: str, generated_count: int, skipped_count: int,
    ) -> InvoiceGenerationBatchRow:
        row = self.fetch_one(
            cur,
            """
            UPDATE invoice_generation_batches
            SET status = %s, idempotency_key = %s, generated_count = %s, skipped_count = %s,
                executed_at = CURRENT_TIMESTAMP
            WHERE school_id = %s AND id = %s
            RETURNING id::text, school_id::text, academic_year_id::text, class_id::text,
                      billing_period, billing_period_id::text, preview_hash, preview_payload,
                      preview_expires_at, idempotency_key, status, generated_count,
                      skipped_count, created_by::text, executed_at, created_at;
            """,
            (status, idempotency_key, generated_count, skipped_count, school_id, batch_id),
        )
        return self._to_batch(row)

    def create_invoice(
        self, cur, *, school_id: str, invoice_no: str, student_id: str, academic_year_id: str,
        enrollment_id: str | None, billing_period: str, billing_period_id: str | None,
        structure_set_id: str | None, generation_batch_id: str | None, idempotency_key: str | None,
        issue_date: date, due_date: date, subtotal_amount: Decimal, discount_amount: Decimal,
        fine_amount: Decimal, total_amount: Decimal, status: str, notes: str | None,
        calculation_policy_snapshot: dict[str, Any], previous_outstanding_snapshot: Decimal | None,
        created_by: str, branding_snapshot: dict[str, Any] | None = None,
    ) -> FeeInvoiceRow:
        ins = self.fetch_one(
            cur,
            """
            INSERT INTO fee_invoices (
                school_id, invoice_no, student_id, academic_year_id, enrollment_id,
                billing_period, billing_period_id, structure_set_id, generation_batch_id, idempotency_key,
                issue_date, due_date, subtotal_amount, discount_amount, fine_amount, total_amount,
                status, notes, calculation_policy_snapshot, branding_snapshot,
                previous_outstanding_snapshot, created_by
            ) VALUES (
                %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s,
                %s, %s, %s::jsonb, %s::jsonb, %s, %s
            )
            RETURNING id::text;
            """,
            (
                school_id, invoice_no, student_id, academic_year_id, enrollment_id,
                billing_period, billing_period_id, structure_set_id, generation_batch_id, idempotency_key,
                issue_date, due_date, subtotal_amount, discount_amount, fine_amount, total_amount,
                status, notes, json.dumps(calculation_policy_snapshot), json.dumps(branding_snapshot or {}),
                previous_outstanding_snapshot, created_by,
            ),
        )
        return self.get_invoice_by_id(cur, school_id, ins[0])

    def insert_invoice_item(
        self, cur, *, school_id: str, invoice_id: str, fee_head_id: str,
        fee_head_code: str, fee_head_name: str, fee_frequency: str,
        description: str, quantity: int, unit_amount: Decimal, discount_amount: Decimal,
        net_amount: Decimal, billing_obligation_key: str | None, is_one_time_charge: bool,
        source_structure_id: str | None, source_structure_set_id: str | None,
        source_assignment_id: str | None, concession_snapshot: list[Any],
        calculation_snapshot: dict[str, Any],
    ) -> FeeInvoiceItemRow:
        row = self.fetch_one(
            cur,
            """
            INSERT INTO fee_invoice_items (
                school_id, invoice_id, fee_head_id, fee_head_code, fee_head_name, fee_frequency,
                description, quantity, unit_amount, discount_amount, net_amount,
                billing_obligation_key, is_one_time_charge, source_structure_id,
                source_structure_set_id, source_assignment_id, concession_snapshot, calculation_snapshot
            ) VALUES (
                %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb
            )
            RETURNING id::text, school_id::text, invoice_id::text, fee_head_id::text,
                      fee_head_code, fee_head_name, fee_frequency, description, quantity,
                      unit_amount, discount_amount, net_amount, billing_obligation_key,
                      is_one_time_charge, is_active_charge, source_structure_id::text,
                      source_structure_set_id::text, source_assignment_id::text,
                      concession_snapshot, calculation_snapshot;
            """,
            (
                school_id, invoice_id, fee_head_id, fee_head_code, fee_head_name, fee_frequency,
                description, quantity, unit_amount, discount_amount, net_amount,
                billing_obligation_key, is_one_time_charge, source_structure_id,
                source_structure_set_id, source_assignment_id,
                json.dumps(concession_snapshot), json.dumps(calculation_snapshot),
            ),
        )
        return self._to_item(row)

    def get_invoice_by_id(self, cur, school_id: str, invoice_id: str, *, for_update: bool = False) -> FeeInvoiceRow | None:
        lock = " FOR UPDATE OF fi" if for_update else ""
        row = self.fetch_one(cur, f"{self._INV_SELECT} WHERE fi.school_id = %s AND fi.id = %s{lock};", (school_id, invoice_id))
        return self._to_inv(row) if row else None

    def get_invoice_by_idempotency(self, cur, school_id: str, idempotency_key: str) -> FeeInvoiceRow | None:
        row = self.fetch_one(cur, f"{self._INV_SELECT} WHERE fi.school_id = %s AND fi.idempotency_key = %s;", (school_id, idempotency_key))
        return self._to_inv(row) if row else None

    def list_invoices(
        self, cur, school_id: str, *, student_id: str | None = None, academic_year_id: str | None = None,
        status: str | None = None, billing_period: str | None = None,
        limit: int = 50, offset: int = 0,
    ) -> list[FeeInvoiceRow]:
        clauses = ["fi.school_id = %s"]
        params: list[Any] = [school_id]
        if student_id:
            clauses.append("fi.student_id = %s")
            params.append(student_id)
        if academic_year_id:
            clauses.append("fi.academic_year_id = %s")
            params.append(academic_year_id)
        if status:
            clauses.append("fi.status = %s")
            params.append(status)
        if billing_period:
            clauses.append("fi.billing_period = %s")
            params.append(billing_period)
        params.extend([limit, offset])
        rows = self.fetch_all(
            cur,
            f"{self._INV_SELECT} WHERE {' AND '.join(clauses)} ORDER BY fi.created_at DESC LIMIT %s OFFSET %s;",
            tuple(params),
        )
        return [self._to_inv(r) for r in rows]

    def list_invoice_items(self, cur, school_id: str, invoice_id: str) -> list[FeeInvoiceItemRow]:
        rows = self.fetch_all(
            cur,
            """
            SELECT fii.id::text, fii.school_id::text, fii.invoice_id::text, fii.fee_head_id::text,
                   COALESCE(fii.fee_head_code, fh.head_code), COALESCE(fii.fee_head_name, fh.name),
                   COALESCE(fii.fee_frequency, fh.frequency), fii.description, fii.quantity,
                   fii.unit_amount, fii.discount_amount, fii.net_amount, fii.billing_obligation_key,
                   fii.is_one_time_charge, fii.is_active_charge, fii.source_structure_id::text,
                   fii.source_structure_set_id::text, fii.source_assignment_id::text,
                   fii.concession_snapshot, fii.calculation_snapshot
            FROM fee_invoice_items fii
            LEFT JOIN fee_heads fh ON fh.school_id = fii.school_id AND fh.id = fii.fee_head_id
            WHERE fii.school_id = %s AND fii.invoice_id = %s
            ORDER BY fii.created_at ASC, fii.id ASC;
            """,
            (school_id, invoice_id),
        )
        return [self._to_item(r) for r in rows]

    def set_pdf_file_id(self, cur, *, school_id: str, invoice_id: str, pdf_file_id: str) -> FeeInvoiceRow:
        cur.execute(
            "UPDATE fee_invoices SET pdf_file_id = %s WHERE school_id = %s AND id = %s;",
            (pdf_file_id, school_id, invoice_id),
        )
        return self.get_invoice_by_id(cur, school_id, invoice_id)

    def void_unpaid_invoice(self, cur, *, school_id: str, invoice_id: str, notes: str) -> FeeInvoiceRow:
        cur.execute(
            "UPDATE fee_invoices SET status = 'VOID', notes = %s WHERE school_id = %s AND id = %s;",
            (notes, school_id, invoice_id),
        )
        return self.get_invoice_by_id(cur, school_id, invoice_id)

    def append_ledger_entry(
        self, cur, *, school_id: str, student_id: str, academic_year_id: str,
        entry_type: str, direction: str, amount: Decimal,
        reference_type: str, reference_id: str, reference_code: str,
        description: str, posted_by: str,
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
        prev_bal = Decimal(str(row[0])) if row else Decimal("0.00")
        new_bal = (prev_bal + amount) if direction == "DEBIT" else (prev_bal - amount)
        cur.execute(
            """
            INSERT INTO student_fee_ledger (
                school_id, student_id, academic_year_id, entry_type, direction,
                amount, balance_after, reference_type, reference_id, reference_code,
                description, posted_by
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s);
            """,
            (
                school_id, student_id, academic_year_id, entry_type, direction,
                amount, new_bal, reference_type, reference_id, reference_code,
                description, posted_by,
            ),
        )
        return new_bal

    def list_non_void_invoice_classification_rows(
        self,
        cur,
        school_id: str,
        student_id: str,
    ) -> list[dict[str, Any]]:
        """Fetch all unpaid non-void invoice period metadata for full statement summary breakdown."""
        rows = self.fetch_all(
            cur,
            """
            SELECT fi.academic_year_id::text,
                   ay.start_date,
                   ay.end_date,
                   ay.status,
                   fi.billing_period,
                   COALESCE(bp.start_date, bp_code.start_date),
                   COALESCE(bp.end_date, bp_code.end_date),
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
              AND fi.student_id = %s
              AND fi.status NOT IN ('DRAFT', 'VOID', 'PAID')
              AND (fi.total_amount - fi.paid_amount - fi.adjusted_amount) > 0.00;
            """,
            (school_id, student_id),
        )
        return [
            {
                "academic_year_id": r[0],
                "academic_year_start_date": r[1],
                "academic_year_end_date": r[2],
                "academic_year_status": r[3],
                "billing_period": r[4],
                "period_start_date": r[5],
                "period_end_date": r[6],
                "remaining_amount": Decimal(str(r[7])),
            }
            for r in rows
        ]

    def get_student_account_summary(self, cur, *, school_id: str, student_id: str, current_year_id: str | None) -> dict[str, Decimal]:
        cur.execute(
            """
            SELECT
                COALESCE(SUM(total_amount) FILTER (WHERE status <> 'VOID' AND (%s IS NULL OR academic_year_id = %s::uuid)), 0.00),
                COALESCE(SUM(paid_amount) FILTER (WHERE status <> 'VOID'), 0.00),
                COALESCE(SUM(total_amount - paid_amount - adjusted_amount) FILTER (WHERE status <> 'VOID' AND (%s IS NULL OR academic_year_id = %s::uuid)), 0.00),
                COALESCE(SUM(total_amount - paid_amount - adjusted_amount) FILTER (WHERE status <> 'VOID' AND %s IS NOT NULL AND academic_year_id <> %s::uuid), 0.00),
                COALESCE(SUM(total_amount - paid_amount - adjusted_amount) FILTER (WHERE status <> 'VOID'), 0.00),
                COALESCE(SUM(adjusted_amount) FILTER (WHERE status <> 'VOID'), 0.00)
            FROM fee_invoices
            WHERE school_id = %s AND student_id = %s;
            """,
            (current_year_id, current_year_id, current_year_id, current_year_id, current_year_id, current_year_id, school_id, student_id),
        )
        r = cur.fetchone()
        cur.execute(
            """
            SELECT
                COALESCE(SUM(amount) FILTER (WHERE entry_type = 'ADVANCE_CREDIT'), 0.00)
                - COALESCE(SUM(amount) FILTER (WHERE entry_type = 'ADVANCE_APPLIED'), 0.00)
            FROM student_fee_ledger
            WHERE school_id = %s AND student_id = %s;
            """,
            (school_id, student_id),
        )
        adv_raw = Decimal(str((cur.fetchone() or [0])[0]))
        advance_credit = adv_raw if adv_raw > Decimal("0.00") else Decimal("0.00")
        total_collected = Decimal(str(r[1]))
        total_adjusted = Decimal(str(r[5]))
        total_out = Decimal(str(r[4]))
        return {
            "current_demand": Decimal(str(r[0])),
            "total_collected": total_collected,
            "total_adjusted": total_adjusted,
            "total_settled": total_collected + total_adjusted,
            "current_outstanding": Decimal(str(r[2])),
            "previous_outstanding": Decimal(str(r[3])),
            "total_outstanding": total_out,
            "advance_credit": advance_credit,
            "net_account_balance": total_out - advance_credit,
        }

    def list_receipt_allocations_for_invoices(
        self,
        cur,
        school_id: str,
        invoice_ids: list[str],
    ) -> dict[str, list[dict[str, Any]]]:
        """Batch fetch chronological receipt allocations linked to a list of invoices."""
        if not invoice_ids:
            return {}
        rows = self.fetch_all(
            cur,
            """
            SELECT pa.invoice_id::text,
                   r.id::text,
                   r.receipt_no,
                   p.payment_no,
                   p.payment_mode,
                   p.status,
                   r.status,
                   COALESCE(p.paid_at, r.issued_at, p.created_at) AS paid_ts,
                   pa.allocated_amount
            FROM payment_allocations pa
            JOIN payments p
              ON p.school_id = pa.school_id AND p.id = pa.payment_id
            LEFT JOIN receipts r
              ON r.school_id = p.school_id AND r.payment_id = p.id
            WHERE pa.school_id = %s
              AND pa.invoice_id = ANY(%s::uuid[])
            ORDER BY COALESCE(p.paid_at, r.issued_at, p.created_at) ASC, p.id ASC, pa.id ASC;
            """,
            (school_id, invoice_ids),
        )
        out: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            out.setdefault(str(r[0]), []).append(
                {
                    "receipt_id": r[1],
                    "receipt_no": r[2],
                    "payment_no": r[3],
                    "payment_mode": r[4],
                    "payment_status": r[5],
                    "receipt_status": r[6],
                    "paid_at": r[7].isoformat() if r[7] else None,
                    "allocated_amount": f"{Decimal(str(r[8])):.2f}",
                }
            )
        return out

    def list_applied_adjustments_for_invoices(self, cur, school_id: str, invoice_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
        from app.services.billing_math import money_str

        if not invoice_ids:
            return {}
        rows = self.fetch_all(
            cur,
            """
            SELECT fa.invoice_id::text, fa.id::text, fa.adjustment_no, fa.amount,
                   fa.reason, fa.created_by::text, fa.approved_by::text, fa.applied_at
            FROM fee_adjustments fa
            WHERE fa.school_id = %s AND fa.invoice_id = ANY(%s::uuid[])
              AND fa.adjustment_type = 'DISCOUNT' AND fa.direction = 'CREDIT' AND fa.status = 'APPLIED'
            ORDER BY fa.applied_at, fa.id;
            """,
            (school_id, invoice_ids),
        )
        out: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            out.setdefault(row[0], []).append({
                "adjustment_id": row[1], "adjustment_no": row[2], "amount": money_str(Decimal(str(row[3]))),
                "reason": row[4], "authorized_actor_id": row[5], "approved_by": row[6],
                "applied_at": row[7].isoformat() if row[7] else None,
            })
        return out


class LateFeeRepository(BaseRepository):
    _SELECT = """
        SELECT id::text, school_id::text, rule_code, name, academic_year_id::text,
               fee_head_id::text, calculation_type, rate_value, grace_days, max_late_fee,
               effective_from, effective_to, allow_compounding, is_active,
               created_by::text, created_at, updated_at
        FROM late_fee_rules
    """

    @staticmethod
    def _to_rule(r: tuple[Any, ...]) -> LateFeeRuleRow:
        return LateFeeRuleRow(
            id=r[0], school_id=r[1], rule_code=r[2], name=r[3], academic_year_id=r[4],
            fee_head_id=r[5], calculation_type=r[6], rate_value=Decimal(str(r[7])),
            grace_days=int(r[8]), max_late_fee=Decimal(str(r[9])) if r[9] is not None else None,
            effective_from=r[10], effective_to=r[11], allow_compounding=bool(r[12]),
            is_active=bool(r[13]), created_by=r[14], created_at=r[15], updated_at=r[16],
        )

    def create_rule(
        self, cur, *, school_id: str, rule_code: str, name: str, academic_year_id: str | None,
        fee_head_id: str | None, calculation_type: str, rate_value: Decimal, grace_days: int,
        max_late_fee: Decimal | None, effective_from: date | None, effective_to: date | None,
        allow_compounding: bool, is_active: bool, created_by: str,
    ) -> LateFeeRuleRow:
        row = self.fetch_one(
            cur,
            """
            INSERT INTO late_fee_rules (
                school_id, rule_code, name, academic_year_id, fee_head_id,
                calculation_type, rate_value, grace_days, max_late_fee,
                effective_from, effective_to, allow_compounding, is_active, created_by
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id::text, school_id::text, rule_code, name, academic_year_id::text,
                      fee_head_id::text, calculation_type, rate_value, grace_days, max_late_fee,
                      effective_from, effective_to, allow_compounding, is_active,
                      created_by::text, created_at, updated_at;
            """,
            (
                school_id, rule_code, name, academic_year_id, fee_head_id,
                calculation_type, rate_value, grace_days, max_late_fee,
                effective_from, effective_to, allow_compounding, is_active, created_by,
            ),
        )
        return self._to_rule(row)

    def get_rule_by_id(self, cur, school_id: str, rule_id: str) -> LateFeeRuleRow | None:
        row = self.fetch_one(cur, f"{self._SELECT} WHERE school_id = %s AND id = %s;", (school_id, rule_id))
        return self._to_rule(row) if row else None

    def list_rules(
        self, cur, school_id: str, *, academic_year_id: str | None = None,
        is_active: bool | None = None, limit: int = 50, offset: int = 0,
    ) -> list[LateFeeRuleRow]:
        clauses = ["school_id = %s"]
        params: list[Any] = [school_id]
        if academic_year_id:
            clauses.append("(academic_year_id IS NULL OR academic_year_id = %s)")
            params.append(academic_year_id)
        if is_active is not None:
            clauses.append("is_active = %s")
            params.append(is_active)
        params.extend([limit, offset])
        rows = self.fetch_all(
            cur,
            f"{self._SELECT} WHERE {' AND '.join(clauses)} ORDER BY created_at DESC LIMIT %s OFFSET %s;",
            tuple(params),
        )
        return [self._to_rule(r) for r in rows]

    def update_rule(
        self, cur, *, school_id: str, rule_id: str, name: str, rate_value: Decimal,
        grace_days: int, max_late_fee: Decimal | None, is_active: bool,
    ) -> LateFeeRuleRow:
        row = self.fetch_one(
            cur,
            """
            UPDATE late_fee_rules
            SET name = %s, rate_value = %s, grace_days = %s, max_late_fee = %s, is_active = %s
            WHERE school_id = %s AND id = %s
            RETURNING id::text, school_id::text, rule_code, name, academic_year_id::text,
                      fee_head_id::text, calculation_type, rate_value, grace_days, max_late_fee,
                      effective_from, effective_to, allow_compounding, is_active,
                      created_by::text, created_at, updated_at;
            """,
            (name, rate_value, grace_days, max_late_fee, is_active, school_id, rule_id),
        )
        return self._to_rule(row)

    def insert_application(
        self, cur, *, school_id: str, source_invoice_id: str, fine_invoice_id: str,
        fine_rule_id: str, application_period_key: str, charge_start_date: date,
        charge_end_date: date, overdue_days: int, base_amount: Decimal,
        fine_amount: Decimal, applied_by: str,
    ) -> None:
        cur.execute(
            """
            INSERT INTO invoice_late_fee_applications (
                school_id, source_invoice_id, fine_invoice_id, fine_rule_id,
                application_period_key, charge_start_date, charge_end_date,
                overdue_days, base_amount, fine_amount, applied_by
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s);
            """,
            (
                school_id, source_invoice_id, fine_invoice_id, fine_rule_id,
                application_period_key, charge_start_date, charge_end_date,
                overdue_days, base_amount, fine_amount, applied_by,
            ),
        )

    def list_applications_for_invoice(self, cur, school_id: str, source_invoice_id: str) -> list[LateFeeApplicationRow]:
        rows = self.fetch_all(
            cur,
            """
            SELECT ilfa.id::text, ilfa.school_id::text, ilfa.source_invoice_id::text,
                   ilfa.fine_invoice_id::text, fi.invoice_no, ilfa.fine_rule_id::text,
                   lfr.rule_code, ilfa.application_period_key, ilfa.charge_start_date,
                   ilfa.charge_end_date, ilfa.overdue_days, ilfa.base_amount,
                   ilfa.fine_amount, ilfa.applied_by::text, ilfa.applied_at
            FROM invoice_late_fee_applications ilfa
            JOIN fee_invoices fi ON fi.school_id = ilfa.school_id AND fi.id = ilfa.fine_invoice_id
            JOIN late_fee_rules lfr ON lfr.school_id = ilfa.school_id AND lfr.id = ilfa.fine_rule_id
            WHERE ilfa.school_id = %s AND ilfa.source_invoice_id = %s
            ORDER BY ilfa.applied_at ASC;
            """,
            (school_id, source_invoice_id),
        )
        return [
            LateFeeApplicationRow(
                id=r[0], school_id=r[1], source_invoice_id=r[2], fine_invoice_id=r[3],
                fine_invoice_no=r[4], fine_rule_id=r[5], rule_code=r[6],
                application_period_key=r[7], charge_start_date=r[8], charge_end_date=r[9],
                overdue_days=int(r[10]), base_amount=Decimal(str(r[11])),
                fine_amount=Decimal(str(r[12])), applied_by=r[13], applied_at=r[14],
            )
            for r in rows
        ]
