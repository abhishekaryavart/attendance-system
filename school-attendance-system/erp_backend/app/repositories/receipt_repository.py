"""Read-only, school-scoped repository for payment receipts and receipt history (Step 9E.2)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.repositories.base import BaseRepository
from app.repositories.payment_repository import _escape_like_bang
from app.services.billing_math import ZERO, money_str


@dataclass(frozen=True)
class ReceiptRecordRow:
    """Joined read-only view of an immutable receipt header, snapshots, and live payment status."""

    id: str
    school_id: str
    receipt_no: str
    payment_id: str
    payer_name: str
    total_amount: Decimal
    status: str
    void_reason: str | None
    voided_by: str | None
    voided_at: datetime | None
    issued_by: str
    issued_at: datetime
    pdf_file_id: str | None
    payment_no: str
    payment_mode: str
    payment_status: str
    payment_allocated_amount: Decimal
    payment_advance_amount: Decimal
    payment_refunded_amount: Decimal
    is_family_payment: bool
    payer_guardian_id: str | None
    guardian_name: str | None
    primary_student_id: str | None
    student_code: str | None
    student_admission_no: str | None
    student_name: str | None
    advance_student_id: str | None
    advance_student_code: str | None
    advance_student_admission_no: str | None
    advance_student_name: str | None
    academic_year_id: str | None
    academic_year_code: str | None
    academic_year_name: str | None
    instrument_ref: str | None
    instrument_date: date | None
    bank_name: str | None
    remarks: str | None
    collected_by: str
    collected_by_role: str
    collector_name: str | None
    collector_code: str | None
    paid_at: datetime
    reversed_at: datetime | None
    reversal_reason: str | None
    advance_credit_id: str | None = None
    advance_credit_status: str | None = None
    advance_credit_utilized_amount: Decimal | None = None
    advance_credit_refunded_amount: Decimal | None = None
    advance_credit_reversed_amount: Decimal | None = None
    reversed_by: str | None = None
    reversed_by_name: str | None = None
    reversed_by_code: str | None = None
    voided_by_name: str | None = None
    voided_by_code: str | None = None
    payment_total_amount: Decimal | None = None
    deposit_date: date | None = None
    cleared_date: date | None = None
    cleared_at: datetime | None = None
    cleared_by: str | None = None
    bounced_date: date | None = None
    bounced_at: datetime | None = None
    bounced_by: str | None = None
    bounce_reason: str | None = None
    allocation_snapshot: list[dict[str, Any]] | None = None
    payment_snapshot: dict[str, Any] | None = None
    branding_snapshot: dict[str, Any] | None = None


class ReceiptRepository(BaseRepository):
    """School-scoped read-only SQL queries against erp_db.receipts and joined payment headers."""

    _BASE_COLUMNS = """
        r.id::text,
        r.school_id::text,
        r.receipt_no,
        r.payment_id::text,
        r.payer_name,
        r.total_amount,
        r.status,
        r.void_reason,
        r.voided_by::text,
        r.voided_at,
        r.issued_by::text,
        r.issued_at,
        r.pdf_file_id::text,
        p.payment_no,
        p.payment_mode,
        p.status,
        p.allocated_amount,
        p.advance_amount,
        p.refunded_amount,
        p.is_family_payment,
        p.payer_guardian_id::text,
        g.full_name AS guardian_name,
        p.primary_student_id::text,
        st.student_code,
        st.admission_no,
        st.full_name,
        p.advance_student_id::text,
        ast.student_code,
        ast.admission_no,
        ast.full_name,
        p.academic_year_id::text,
        ay.year_code,
        ay.name,
        p.instrument_ref,
        p.instrument_date,
        p.bank_name,
        p.remarks,
        p.collected_by::text,
        p.collected_by_role,
        COALESCE(eu.full_name, sr.full_name) AS collector_name,
        COALESCE(eu.user_code, sr.staff_code) AS collector_code,
        p.paid_at,
        p.reversed_at,
        p.reversal_reason,
        sac.id::text,
        sac.status,
        sac.utilized_amount,
        sac.refunded_amount,
        sac.reversed_amount,
        p.reversed_by::text,
        COALESCE(rev_sr.full_name, rev_eu.full_name) AS reversed_by_name,
        COALESCE(rev_sr.staff_code, rev_eu.user_code) AS reversed_by_code,
        COALESCE(void_sr.full_name, void_eu.full_name) AS voided_by_name,
        COALESCE(void_sr.staff_code, void_eu.user_code) AS voided_by_code,
        p.total_amount,
        p.deposit_date,
        p.cleared_date,
        p.cleared_at,
        p.cleared_by::text,
        p.bounced_date,
        p.bounced_at,
        p.bounced_by::text,
        p.bounce_reason
    """

    _BASE_JOINS = """
        FROM receipts r
        JOIN payments p
          ON p.school_id = r.school_id
         AND p.id = r.payment_id
        LEFT JOIN students st
          ON st.school_id = p.school_id
         AND st.id = p.primary_student_id
        LEFT JOIN students ast
          ON ast.school_id = p.school_id
         AND ast.id = p.advance_student_id
        LEFT JOIN student_advance_credits sac
          ON sac.school_id = p.school_id
         AND sac.source_payment_id = p.id
        LEFT JOIN guardians g
          ON g.school_id = p.school_id
         AND g.id = p.payer_guardian_id
        LEFT JOIN academic_years ay
          ON ay.school_id = p.school_id
         AND ay.id = p.academic_year_id
        LEFT JOIN erp_users eu
          ON eu.school_id = p.school_id
         AND eu.id = p.collected_by
         AND p.collected_by_role = 'CASHIER'
        LEFT JOIN staff_registry sr
          ON sr.school_id = p.school_id
         AND sr.id = p.collected_by
         AND p.collected_by_role <> 'CASHIER'
        LEFT JOIN staff_registry rev_sr
          ON rev_sr.school_id = p.school_id
         AND rev_sr.id = p.reversed_by
        LEFT JOIN erp_users rev_eu
          ON rev_eu.school_id = p.school_id
         AND rev_eu.id = p.reversed_by
        LEFT JOIN staff_registry void_sr
          ON void_sr.school_id = r.school_id
         AND void_sr.id = r.voided_by
        LEFT JOIN erp_users void_eu
          ON void_eu.school_id = r.school_id
         AND void_eu.id = r.voided_by
    """

    @staticmethod
    def _build_receipt_where_clause(
        *,
        school_id: str,
        cashier_actor_id: str | None = None,
        filter_cashier_id: str | None = None,
        receipt_no: str | None = None,
        payment_no: str | None = None,
        student_id: str | None = None,
        student_code: str | None = None,
        admission_no: str | None = None,
        payment_mode: str | None = None,
        receipt_status: str | None = None,
        payment_status: str | None = None,
        academic_year_id: str | None = None,
        is_family_payment: bool | None = None,
        is_advance_only: bool | None = None,
        from_date: date | None = None,
        to_date: date | None = None,
    ) -> tuple[str, list[Any]]:
        clauses = ["r.school_id = %s"]
        params: list[Any] = [school_id]

        # Enforce cashier row isolation strictly at SQL level
        if cashier_actor_id is not None:
            clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            params.append(cashier_actor_id)
        elif filter_cashier_id is not None:
            clauses.append("p.collected_by = %s")
            params.append(filter_cashier_id)

        if receipt_no is not None:
            # Uses uq_receipts_school_no (school_id, receipt_no) for exact lookup
            clauses.append("r.receipt_no = %s")
            params.append(receipt_no)

        if payment_no is not None:
            clauses.append("p.payment_no = %s")
            params.append(payment_no)

        if receipt_status is not None:
            clauses.append("r.status = %s")
            params.append(receipt_status)

        if payment_status is not None:
            clauses.append("p.status = %s")
            params.append(payment_status)

        if payment_mode is not None:
            clauses.append("p.payment_mode = %s")
            params.append(payment_mode)

        if is_family_payment is not None:
            clauses.append("p.is_family_payment = %s")
            params.append(is_family_payment)

        if is_advance_only is True:
            clauses.append("(p.allocated_amount = 0 AND p.advance_amount > 0)")
        elif is_advance_only is False:
            clauses.append("p.allocated_amount > 0")

        if student_id is not None:
            clauses.append(
                """
                (
                    p.primary_student_id = %s
                    OR p.advance_student_id = %s
                    OR EXISTS (
                        SELECT 1
                        FROM payment_allocations pas
                        WHERE pas.school_id = r.school_id
                          AND pas.payment_id = r.payment_id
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
                    WHERE sc.school_id = r.school_id
                      AND LOWER(sc.student_code) LIKE %s ESCAPE '!'
                      AND (
                          sc.id = p.primary_student_id
                          OR sc.id = p.advance_student_id
                          OR EXISTS (
                              SELECT 1
                              FROM payment_allocations pasc
                              WHERE pasc.school_id = r.school_id
                                AND pasc.payment_id = r.payment_id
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
                    WHERE sa.school_id = r.school_id
                      AND sa.admission_no IS NOT NULL
                      AND LOWER(sa.admission_no) LIKE %s ESCAPE '!'
                      AND (
                          sa.id = p.primary_student_id
                          OR sa.id = p.advance_student_id
                          OR EXISTS (
                              SELECT 1
                              FROM payment_allocations pasa
                              WHERE pasa.school_id = r.school_id
                                AND pasa.payment_id = r.payment_id
                                AND pasa.student_id = sa.id
                          )
                      )
                )
                """
            )
            params.append(pat)

        if academic_year_id is not None:
            clauses.append(
                """
                (
                    p.academic_year_id = %s
                    OR EXISTS (
                        SELECT 1
                        FROM payment_allocations paa
                        JOIN fee_invoices fia
                          ON fia.school_id = paa.school_id
                         AND fia.id = paa.invoice_id
                        WHERE paa.school_id = r.school_id
                          AND paa.payment_id = r.payment_id
                          AND fia.academic_year_id = %s
                    )
                )
                """
            )
            params.extend([academic_year_id, academic_year_id])

        if from_date is not None:
            clauses.append("r.issued_at >= (%s::date)::timestamptz")
            params.append(from_date)

        if to_date is not None:
            clauses.append("r.issued_at < ((%s::date + 1))::timestamptz")
            params.append(to_date)

        return " AND ".join(clauses), params

    @staticmethod
    def _to_receipt_row(r: tuple[Any, ...], *, include_snapshots: bool) -> ReceiptRecordRow:
        alloc_snap = r[63] if include_snapshots and len(r) > 63 else None
        pay_snap = r[64] if include_snapshots and len(r) > 64 else None
        brand_snap = r[65] if include_snapshots and len(r) > 65 else None
        return ReceiptRecordRow(
            id=r[0],
            school_id=r[1],
            receipt_no=r[2],
            payment_id=r[3],
            payer_name=r[4],
            total_amount=Decimal(str(r[5])),
            status=r[6],
            void_reason=r[7],
            voided_by=r[8],
            voided_at=r[9],
            issued_by=r[10],
            issued_at=r[11],
            pdf_file_id=r[12],
            payment_no=r[13],
            payment_mode=r[14],
            payment_status=r[15],
            payment_allocated_amount=Decimal(str(r[16])),
            payment_advance_amount=Decimal(str(r[17])),
            payment_refunded_amount=Decimal(str(r[18])),
            is_family_payment=bool(r[19]),
            payer_guardian_id=r[20],
            guardian_name=r[21],
            primary_student_id=r[22],
            student_code=r[23],
            student_admission_no=r[24],
            student_name=r[25],
            advance_student_id=r[26],
            advance_student_code=r[27],
            advance_student_admission_no=r[28],
            advance_student_name=r[29],
            academic_year_id=r[30],
            academic_year_code=r[31],
            academic_year_name=r[32],
            instrument_ref=r[33],
            instrument_date=r[34],
            bank_name=r[35],
            remarks=r[36],
            collected_by=r[37],
            collected_by_role=r[38],
            collector_name=r[39],
            collector_code=r[40],
            paid_at=r[41],
            reversed_at=r[42],
            reversal_reason=r[43],
            advance_credit_id=r[44],
            advance_credit_status=r[45],
            advance_credit_utilized_amount=Decimal(str(r[46])) if r[46] is not None else None,
            advance_credit_refunded_amount=Decimal(str(r[47])) if r[47] is not None else None,
            advance_credit_reversed_amount=Decimal(str(r[48])) if r[48] is not None else None,
            reversed_by=r[49],
            reversed_by_name=r[50],
            reversed_by_code=r[51],
            voided_by_name=r[52],
            voided_by_code=r[53],
            payment_total_amount=Decimal(str(r[54])) if r[54] is not None else Decimal(str(r[5])),
            deposit_date=r[55],
            cleared_date=r[56],
            cleared_at=r[57],
            cleared_by=r[58],
            bounced_date=r[59],
            bounced_at=r[60],
            bounced_by=r[61],
            bounce_reason=r[62],
            allocation_snapshot=alloc_snap if isinstance(alloc_snap, list) else ([] if include_snapshots else None),
            payment_snapshot=pay_snap if isinstance(pay_snap, dict) else ({} if include_snapshots else None),
            branding_snapshot=brand_snap if isinstance(brand_snap, dict) else ({} if include_snapshots else None),
        )

    def count_receipts(self, cur, **filters) -> int:
        where_sql, params = self._build_receipt_where_clause(**filters)
        row = self.fetch_one(
            cur,
            f"""
            SELECT COUNT(*)
            FROM receipts r
            JOIN payments p
              ON p.school_id = r.school_id
             AND p.id = r.payment_id
            WHERE {where_sql};
            """,
            tuple(params),
        )
        return int(row[0]) if row else 0

    def list_receipts(
        self,
        cur,
        *,
        limit: int = 50,
        offset: int = 0,
        **filters,
    ) -> list[ReceiptRecordRow]:
        where_sql, params = self._build_receipt_where_clause(**filters)
        rows = self.fetch_all(
            cur,
            f"""
            SELECT {self._BASE_COLUMNS}
            {self._BASE_JOINS}
            WHERE {where_sql}
            ORDER BY r.issued_at DESC, r.id DESC
            LIMIT %s OFFSET %s;
            """,
            tuple([*params, limit, offset]),
        )
        return [self._to_receipt_row(r, include_snapshots=False) for r in rows]

    def get_receipt_detail(
        self,
        cur,
        *,
        school_id: str,
        receipt_id: str,
        cashier_actor_id: str | None = None,
    ) -> ReceiptRecordRow | None:
        clauses = ["r.school_id = %s", "r.id = %s"]
        params: list[Any] = [school_id, receipt_id]
        if cashier_actor_id is not None:
            clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            params.append(cashier_actor_id)
        where_sql = " AND ".join(clauses)
        row = self.fetch_one(
            cur,
            f"""
            SELECT {self._BASE_COLUMNS},
                   r.allocation_snapshot,
                   r.payment_snapshot,
                   r.branding_snapshot
            {self._BASE_JOINS}
            WHERE {where_sql};
            """,
            tuple(params),
        )
        return self._to_receipt_row(row, include_snapshots=True) if row else None

    def list_invoice_items_by_invoice_ids(
        self,
        cur,
        *,
        school_id: str,
        invoice_ids: list[str],
    ) -> dict[str, list[dict[str, Any]]]:
        """Batch fetch allowlisted immutable fee_invoice_items particulars for allocated invoices."""
        if not invoice_ids:
            return {}
        rows = self.fetch_all(
            cur,
            """
            SELECT fii.id::text,
                   fii.invoice_id::text,
                   fii.fee_head_id::text,
                   COALESCE(fii.fee_head_code, fh.head_code),
                   COALESCE(fii.fee_head_name, fh.name),
                   COALESCE(fii.fee_frequency, fh.frequency),
                   fii.description,
                   fii.quantity,
                   fii.unit_amount,
                   fii.discount_amount,
                   fii.net_amount,
                   fii.is_one_time_charge,
                   fii.is_active_charge
            FROM fee_invoice_items fii
            LEFT JOIN fee_heads fh
              ON fh.school_id = fii.school_id
             AND fh.id = fii.fee_head_id
            WHERE fii.school_id = %s
              AND fii.invoice_id = ANY(%s::uuid[])
            ORDER BY fii.invoice_id ASC, fii.created_at ASC, fii.id ASC;
            """,
            (school_id, invoice_ids),
        )
        grouped: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            qty = int(r[7] or 1)
            unit_amt = Decimal(str(r[8]))
            gross = (unit_amt * Decimal(qty)).quantize(Decimal("0.01"))
            disc_amt = Decimal(str(r[9]))
            net_amt = Decimal(str(r[10]))
            grouped.setdefault(r[1], []).append(
                {
                    "item_id": r[0],
                    "fee_head_id": r[2],
                    "fee_head_code": r[3],
                    "fee_head_name": r[4],
                    "fee_frequency": r[5],
                    "description": r[6],
                    "quantity": qty,
                    "unit_amount": money_str(unit_amt),
                    "original_amount": money_str(gross),
                    "discount_amount": money_str(disc_amt),
                    "net_amount": money_str(net_amt),
                    "is_one_time_charge": bool(r[11]),
                    "is_active_charge": bool(r[12]),
                }
            )
        return grouped

    def get_advance_available_by_students(
        self,
        cur,
        school_id: str,
        student_ids: list[str],
    ) -> dict[str, Decimal]:
        """Batch fetch current available advance credit balances for involved students."""
        if not student_ids:
            return {}
        rows = self.fetch_all(
            cur,
            """
            SELECT student_id::text,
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
            WHERE school_id = %s
              AND student_id = ANY(%s::uuid[])
            GROUP BY student_id;
            """,
            (school_id, student_ids),
        )
        return {r[0]: Decimal(str(r[1])) if r[1] is not None else ZERO for r in rows}

    def list_refund_summaries_for_payment(
        self,
        cur,
        *,
        school_id: str,
        payment_id: str,
    ) -> list[dict[str, Any]]:
        """Read-only batch summary of linked refunds for receipt detail and document-data APIs (Step 9F.6)."""
        rows = self.fetch_all(
            cur,
            """
            SELECT rf.id::text,
                   rf.refund_no,
                   rf.student_id::text,
                   st.student_code,
                   st.full_name,
                   rf.invoice_id::text,
                   inv.invoice_no,
                   rf.amount,
                   rf.refund_mode,
                   rf.reference_no,
                   rf.reason,
                   rf.status,
                   rf.processed_at,
                   rf.created_at
            FROM refunds rf
            LEFT JOIN students st
              ON st.school_id = rf.school_id
             AND st.id = rf.student_id
            LEFT JOIN fee_invoices inv
              ON inv.school_id = rf.school_id
             AND inv.id = rf.invoice_id
            WHERE rf.school_id = %s
              AND rf.payment_id = %s
            ORDER BY COALESCE(rf.processed_at, rf.created_at) ASC, rf.id ASC;
            """,
            (school_id, payment_id),
        )
        out: list[dict[str, Any]] = []
        for r in rows:
            out.append(
                {
                    "refund_id": r[0],
                    "refund_no": r[1],
                    "student_id": r[2],
                    "student_code": r[3],
                    "student_name": r[4],
                    "invoice_id": r[5],
                    "invoice_no": r[6],
                    "amount": money_str(Decimal(str(r[7]))),
                    "refund_mode": r[8],
                    "reference_no": r[9],
                    "reason": r[10],
                    "status": r[11],
                    "processed_at": r[12].isoformat() if r[12] is not None else None,
                    "created_at": r[13].isoformat() if r[13] is not None else None,
                }
            )
        return out

    def get_logo_file_status(
        self,
        cur,
        *,
        school_id: str,
        file_id: str,
    ) -> tuple[bool, str | None]:
        """Return (exists_active, storage_key) for a school-scoped LOGO file without loading bytes."""
        row = self.fetch_one(
            cur,
            """
            SELECT is_deleted, storage_key
            FROM files
            WHERE school_id = %s
              AND id = %s
              AND owner_entity_type = 'SCHOOL'
              AND category = 'LOGO';
            """,
            (school_id, file_id),
        )
        if row is None:
            return False, None
        return (not bool(row[0])), row[1]

    def list_linked_guardians_for_students(
        self,
        cur,
        *,
        school_id: str,
        student_ids: list[str],
    ) -> list[dict[str, Any]]:
        """Read-only active explicitly linked guardians for receipt sharing (no inferred relationships)."""
        if not student_ids:
            return []
        rows = self.fetch_all(
            cur,
            """
            SELECT sg.student_id::text,
                   g.id::text,
                   g.full_name,
                   sg.relationship,
                   g.mobile,
                   g.alternate_mobile,
                   g.email,
                   sg.is_primary_contact,
                   sg.is_fee_payer
            FROM student_guardians sg
            JOIN guardians g
              ON g.school_id = sg.school_id
             AND g.id = sg.guardian_id
            WHERE sg.school_id = %s
              AND sg.student_id = ANY(%s::uuid[])
              AND sg.is_active = TRUE
              AND g.is_active = TRUE
            ORDER BY sg.is_primary_contact DESC,
                     sg.is_fee_payer DESC,
                     sg.created_at ASC,
                     sg.id ASC;
            """,
            (school_id, student_ids),
        )
        return [
            {
                "student_id": r[0],
                "guardian_id": r[1],
                "full_name": r[2],
                "relationship": r[3],
                "mobile": r[4],
                "alternate_mobile": r[5],
                "email": r[6],
                "is_primary_contact": bool(r[7]),
                "is_fee_payer": bool(r[8]),
            }
            for r in rows
        ]

    def get_guardian_contact_by_id(
        self,
        cur,
        *,
        school_id: str,
        guardian_id: str,
    ) -> dict[str, Any] | None:
        """Read-only guardian contact lookup for an explicitly linked payment payer_guardian_id."""
        row = self.fetch_one(
            cur,
            """
            SELECT id::text, full_name, mobile, alternate_mobile, email, is_active
            FROM guardians
            WHERE school_id = %s
              AND id = %s
              AND is_active = TRUE;
            """,
            (school_id, guardian_id),
        )
        if row is None:
            return None
        return {
            "guardian_id": row[0],
            "full_name": row[1],
            "mobile": row[2],
            "alternate_mobile": row[3],
            "email": row[4],
            "is_active": bool(row[5]),
        }
