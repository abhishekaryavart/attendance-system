"""School-scoped repository for manual cheque intake, history, clearance, and bounce (Step 9F.5)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.repositories.base import BaseRepository
from app.repositories.payment_repository import _escape_like_bang
from app.services.billing_math import to_money


@dataclass(frozen=True)
class ChequePaymentRow:
    """School-scoped payment header with cheque lifecycle columns."""

    id: str
    school_id: str
    payment_no: str
    primary_student_id: str | None
    student_code: str | None
    student_admission_no: str | None
    student_name: str | None
    advance_student_id: str | None
    academic_year_id: str | None
    total_amount: Decimal
    allocated_amount: Decimal
    advance_amount: Decimal
    refunded_amount: Decimal
    payment_mode: str
    instrument_ref: str | None
    instrument_date: date | None
    bank_name: str | None
    deposit_date: date | None
    cleared_date: date | None
    cleared_at: datetime | None
    cleared_by: str | None
    bounced_date: date | None
    bounced_at: datetime | None
    bounced_by: str | None
    bounce_reason: str | None
    pending_allocation_plan: dict[str, Any] | None
    status: str
    collected_by: str
    collected_by_role: str
    collector_name: str | None
    collector_code: str | None
    paid_at: datetime
    remarks: str | None
    payer_name: str | None
    receipt_id: str | None = None
    receipt_no: str | None = None
    receipt_status: str | None = None


class ChequeRepository(BaseRepository):
    """Parameterized PostgreSQL queries for CHEQUE payments under existing migrations 001–019."""

    _SELECT_COLUMNS = """
        p.id::text,
        p.school_id::text,
        p.payment_no,
        p.primary_student_id::text,
        st.student_code,
        st.admission_no,
        st.full_name,
        p.advance_student_id::text,
        p.academic_year_id::text,
        p.total_amount,
        p.allocated_amount,
        p.advance_amount,
        p.refunded_amount,
        p.payment_mode,
        p.instrument_ref,
        p.instrument_date,
        p.bank_name,
        p.deposit_date,
        p.cleared_date,
        p.cleared_at,
        p.cleared_by::text,
        p.bounced_date,
        p.bounced_at,
        p.bounced_by::text,
        p.bounce_reason,
        p.pending_allocation_plan,
        p.status,
        p.collected_by::text,
        p.collected_by_role,
        COALESCE(eu.full_name, sr.full_name) AS collector_name,
        COALESCE(eu.user_code, sr.staff_code) AS collector_code,
        p.paid_at,
        p.remarks,
        r.id::text AS receipt_id,
        r.receipt_no,
        r.status AS receipt_status
    """

    _JOINS = """
        FROM payments p
        LEFT JOIN students st
          ON st.school_id = p.school_id
         AND st.id = p.primary_student_id
        LEFT JOIN erp_users eu
          ON eu.school_id = p.school_id
         AND eu.id = p.collected_by
         AND p.collected_by_role = 'CASHIER'
        LEFT JOIN staff_registry sr
          ON sr.school_id = p.school_id
         AND sr.id = p.collected_by
         AND p.collected_by_role <> 'CASHIER'
        LEFT JOIN receipts r
          ON r.school_id = p.school_id
         AND r.payment_id = p.id
    """

    @staticmethod
    def _to_cheque_row(row: tuple[Any, ...]) -> ChequePaymentRow:
        return ChequePaymentRow(
            id=row[0],
            school_id=row[1],
            payment_no=row[2],
            primary_student_id=row[3],
            student_code=row[4],
            student_admission_no=row[5],
            student_name=row[6],
            advance_student_id=row[7],
            academic_year_id=row[8],
            total_amount=to_money(row[9]),
            allocated_amount=to_money(row[10]),
            advance_amount=to_money(row[11]),
            refunded_amount=to_money(row[12]),
            payment_mode=row[13],
            instrument_ref=row[14],
            instrument_date=row[15],
            bank_name=row[16],
            deposit_date=row[17],
            cleared_date=row[18],
            cleared_at=row[19],
            cleared_by=row[20],
            bounced_date=row[21],
            bounced_at=row[22],
            bounced_by=row[23],
            bounce_reason=row[24],
            pending_allocation_plan=dict(row[25]) if isinstance(row[25], dict) else None,
            status=row[26],
            collected_by=row[27],
            collected_by_role=row[28],
            collector_name=row[29],
            collector_code=row[30],
            paid_at=row[31],
            remarks=row[32],
            payer_name=(dict(row[25]).get("payer_name") if isinstance(row[25], dict) else None) or row[6],
            receipt_id=row[33],
            receipt_no=row[34],
            receipt_status=row[35],
        )

    def create_pending_cheque_payment(
        self,
        cur,
        *,
        school_id: str,
        payment_no: str,
        student_id: str,
        advance_student_id: str | None,
        academic_year_id: str | None,
        total_amount: Decimal,
        allocated_amount: Decimal,
        advance_amount: Decimal,
        cheque_number: str,
        cheque_date: date,
        bank_name: str,
        deposit_date: date | None,
        pending_allocation_plan: dict[str, Any],
        idempotency_key: str,
        collected_by: str,
        collected_by_role: str,
        remarks: str | None,
    ) -> tuple[str, datetime]:
        row = self.fetch_one(
            cur,
            """
            INSERT INTO payments (
                school_id, payment_no, primary_student_id, advance_student_id,
                is_family_payment, academic_year_id,
                total_amount, allocated_amount, advance_amount,
                payment_mode, instrument_ref, instrument_date, bank_name, deposit_date,
                pending_allocation_plan, status, idempotency_key,
                collected_by, collected_by_role, paid_at, remarks
            ) VALUES (
                %s, %s, %s, %s,
                FALSE, %s,
                %s, %s, %s,
                'CHEQUE', %s, %s, %s, %s,
                %s::jsonb, 'PENDING', %s,
                %s, %s, CURRENT_TIMESTAMP, %s
            )
            RETURNING id::text, paid_at;
            """,
            (
                school_id,
                payment_no,
                student_id,
                advance_student_id,
                academic_year_id,
                total_amount,
                allocated_amount,
                advance_amount,
                cheque_number,
                cheque_date,
                bank_name,
                deposit_date,
                json.dumps(pending_allocation_plan, sort_keys=True),
                idempotency_key,
                collected_by,
                collected_by_role,
                remarks,
            ),
        )
        return row[0], row[1]

    def get_cheque_payment(
        self,
        cur,
        school_id: str,
        payment_id: str,
        *,
        for_update: bool = False,
        cashier_actor_id: str | None = None,
    ) -> ChequePaymentRow | None:
        clauses = ["p.school_id = %s", "p.id = %s", "p.payment_mode = 'CHEQUE'"]
        params: list[Any] = [school_id, payment_id]
        if cashier_actor_id is not None:
            clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            params.append(cashier_actor_id)
        lock_sql = " FOR UPDATE OF p" if for_update else ""
        row = self.fetch_one(
            cur,
            f"""
            SELECT {self._SELECT_COLUMNS}
            {self._JOINS}
            WHERE {' AND '.join(clauses)}{lock_sql};
            """,
            tuple(params),
        )
        return self._to_cheque_row(row) if row else None

    def mark_cheque_cleared(
        self,
        cur,
        *,
        school_id: str,
        payment_id: str,
        cleared_date: date,
        cleared_at: datetime,
        cleared_by: str,
        clearance_idempotency_key: str,
        deposit_date: date | None,
    ) -> bool:
        cur.execute(
            """
            UPDATE payments
            SET status = 'COMPLETED',
                cleared_date = %s,
                cleared_at = %s,
                cleared_by = %s,
                clearance_idempotency_key = %s,
                deposit_date = COALESCE(%s, deposit_date)
            WHERE school_id = %s
              AND id = %s
              AND payment_mode = 'CHEQUE'
              AND status = 'PENDING';
            """,
            (cleared_date, cleared_at, cleared_by, clearance_idempotency_key, deposit_date, school_id, payment_id),
        )
        return cur.rowcount == 1

    def mark_cheque_bounced(
        self,
        cur,
        *,
        school_id: str,
        payment_id: str,
        expected_status: str,
        bounced_date: date,
        bounced_at: datetime,
        bounced_by: str,
        bounce_reason: str,
        bounce_idempotency_key: str,
    ) -> bool:
        cur.execute(
            """
            UPDATE payments
            SET status = 'BOUNCED',
                bounced_date = %s,
                bounced_at = %s,
                bounced_by = %s,
                bounce_reason = %s,
                bounce_idempotency_key = %s
            WHERE school_id = %s
              AND id = %s
              AND payment_mode = 'CHEQUE'
              AND status = %s;
            """,
            (
                bounced_date,
                bounced_at,
                bounced_by,
                bounce_reason,
                bounce_idempotency_key,
                school_id,
                payment_id,
                expected_status,
            ),
        )
        return cur.rowcount == 1

    @staticmethod
    def _build_where(
        *,
        school_id: str,
        cashier_actor_id: str | None = None,
        status: str | None = None,
        student_id: str | None = None,
        cheque_number: str | None = None,
        from_date: date | None = None,
        to_date: date | None = None,
    ) -> tuple[str, list[Any]]:
        clauses = ["p.school_id = %s", "p.payment_mode = 'CHEQUE'"]
        params: list[Any] = [school_id]
        if cashier_actor_id is not None:
            clauses.append("p.collected_by = %s AND p.collected_by_role = 'CASHIER'")
            params.append(cashier_actor_id)
        if status is not None:
            clauses.append("p.status = %s")
            params.append(status)
        if student_id is not None:
            clauses.append("p.primary_student_id = %s")
            params.append(student_id)
        if cheque_number is not None:
            clauses.append("p.instrument_ref ILIKE %s ESCAPE '!'")
            params.append(f"%{_escape_like_bang(cheque_number)}%")
        if from_date is not None:
            clauses.append("p.paid_at::date >= %s")
            params.append(from_date)
        if to_date is not None:
            clauses.append("p.paid_at::date <= %s")
            params.append(to_date)
        return " WHERE " + " AND ".join(clauses), params

    def count_cheques(self, cur, **filters: Any) -> int:
        where_sql, params = self._build_where(**filters)
        row = self.fetch_one(cur, f"SELECT COUNT(*) FROM payments p {where_sql};", tuple(params))
        return int(row[0]) if row else 0

    def list_cheques(
        self,
        cur,
        *,
        limit: int = 50,
        offset: int = 0,
        **filters: Any,
    ) -> list[ChequePaymentRow]:
        where_sql, params = self._build_where(**filters)
        params.extend([limit, offset])
        rows = self.fetch_all(
            cur,
            f"""
            SELECT {self._SELECT_COLUMNS}
            {self._JOINS}
            {where_sql}
            ORDER BY p.paid_at DESC, p.id DESC
            LIMIT %s OFFSET %s;
            """,
            tuple(params),
        )
        return [self._to_cheque_row(r) for r in rows]
