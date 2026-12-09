"""Repositories for Student Fee Assignments & Concessions / Scholarships (Step 8C)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class StudentFeeAssignmentRow:
    id: str
    school_id: str
    student_id: str
    student_code: str | None
    student_name: str | None
    academic_year_id: str
    academic_year_code: str | None
    enrollment_id: str | None
    fee_head_id: str
    head_code: str | None
    head_name: str | None
    assignment_type: str
    override_amount: Decimal | None
    is_exempt: bool
    effective_from: date | None
    effective_to: date | None
    reason: str | None
    approved_by: str
    is_active: bool
    ended_at: datetime | None
    ended_by: str | None
    created_at: datetime | None
    updated_at: datetime | None


@dataclass(frozen=True)
class ConcessionRow:
    id: str
    school_id: str
    student_id: str
    student_code: str | None
    student_name: str | None
    academic_year_id: str
    academic_year_code: str | None
    fee_head_id: str | None
    head_code: str | None
    head_name: str | None
    concession_category: str
    discount_type: str
    discount_value: Decimal
    reason: str
    status: str
    requested_by: str | None
    approved_by: str
    approved_at: datetime | None
    rejected_reason: str | None
    linked_guardian_id: str | None
    sibling_student_id: str | None
    linked_staff_id: str | None
    stacking_order: int
    is_stackable: bool
    max_discount_amount: Decimal | None
    effective_from: date | None
    effective_to: date | None
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


class StudentFeeAssignmentRepository(BaseRepository):
    _SELECT = """
        SELECT sfa.id::text, sfa.school_id::text, sfa.student_id::text, s.student_code, s.full_name,
               sfa.academic_year_id::text, ay.year_code, sfa.enrollment_id::text,
               sfa.fee_head_id::text, fh.head_code, fh.name, sfa.assignment_type,
               sfa.override_amount, sfa.is_exempt, sfa.effective_from, sfa.effective_to,
               sfa.reason, sfa.approved_by::text, sfa.is_active, sfa.ended_at, sfa.ended_by::text,
               sfa.created_at, sfa.updated_at
        FROM student_fee_assignments sfa
        JOIN students s ON s.school_id = sfa.school_id AND s.id = sfa.student_id
        JOIN academic_years ay ON ay.school_id = sfa.school_id AND ay.id = sfa.academic_year_id
        JOIN fee_heads fh ON fh.school_id = sfa.school_id AND fh.id = sfa.fee_head_id
    """

    @staticmethod
    def _to_row(r: tuple[Any, ...]) -> StudentFeeAssignmentRow:
        return StudentFeeAssignmentRow(
            id=r[0], school_id=r[1], student_id=r[2], student_code=r[3], student_name=r[4],
            academic_year_id=r[5], academic_year_code=r[6], enrollment_id=r[7],
            fee_head_id=r[8], head_code=r[9], head_name=r[10], assignment_type=r[11],
            override_amount=Decimal(str(r[12])) if r[12] is not None else None,
            is_exempt=bool(r[13]), effective_from=r[14], effective_to=r[15],
            reason=r[16], approved_by=r[17], is_active=bool(r[18]),
            ended_at=r[19], ended_by=r[20], created_at=r[21], updated_at=r[22],
        )

    def create(
        self, cur, *, school_id: str, student_id: str, academic_year_id: str, enrollment_id: str | None,
        fee_head_id: str, assignment_type: str, override_amount: Decimal | None, is_exempt: bool,
        effective_from: date | None, effective_to: date | None, reason: str | None, approved_by: str,
    ) -> StudentFeeAssignmentRow:
        ins = self.fetch_one(
            cur,
            """
            INSERT INTO student_fee_assignments (
                school_id, student_id, academic_year_id, enrollment_id, fee_head_id,
                assignment_type, override_amount, is_exempt, effective_from, effective_to,
                reason, approved_by, is_active
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, TRUE)
            RETURNING id::text;
            """,
            (
                school_id, student_id, academic_year_id, enrollment_id, fee_head_id,
                assignment_type, override_amount, is_exempt, effective_from, effective_to,
                reason, approved_by,
            ),
        )
        return self.get_by_id(cur, school_id, ins[0])

    def get_by_id(self, cur, school_id: str, assignment_id: str, *, for_update: bool = False) -> StudentFeeAssignmentRow | None:
        lock = " FOR UPDATE OF sfa" if for_update else ""
        row = self.fetch_one(cur, f"{self._SELECT} WHERE sfa.school_id = %s AND sfa.id = %s{lock};", (school_id, assignment_id))
        return self._to_row(row) if row else None

    def list_assignments(
        self, cur, school_id: str, *, student_id: str | None = None, academic_year_id: str | None = None,
        fee_head_id: str | None = None, is_active: bool | None = None, include_history: bool = False,
        limit: int = 50, offset: int = 0,
    ) -> list[StudentFeeAssignmentRow]:
        clauses = ["sfa.school_id = %s"]
        params: list[Any] = [school_id]
        if student_id:
            clauses.append("sfa.student_id = %s")
            params.append(student_id)
        if academic_year_id:
            clauses.append("sfa.academic_year_id = %s")
            params.append(academic_year_id)
        if fee_head_id:
            clauses.append("sfa.fee_head_id = %s")
            params.append(fee_head_id)
        if is_active is not None:
            clauses.append("sfa.is_active = %s")
            params.append(is_active)
        elif not include_history:
            clauses.append("sfa.is_active = TRUE")
        params.extend([limit, offset])
        rows = self.fetch_all(
            cur,
            f"{self._SELECT} WHERE {' AND '.join(clauses)} ORDER BY sfa.created_at DESC LIMIT %s OFFSET %s;",
            tuple(params),
        )
        return [self._to_row(r) for r in rows]

    def list_active_for_billing(
        self, cur, *, school_id: str, student_ids: list[str], academic_year_id: str, as_of_date: date,
    ) -> dict[str, list[StudentFeeAssignmentRow]]:
        if not student_ids:
            return {}
        rows = self.fetch_all(
            cur,
            f"""
            {self._SELECT}
            WHERE sfa.school_id = %s
              AND sfa.student_id = ANY(%s::uuid[])
              AND sfa.academic_year_id = %s
              AND sfa.is_active = TRUE
              AND (sfa.effective_from IS NULL OR sfa.effective_from <= %s)
              AND (sfa.effective_to IS NULL OR sfa.effective_to >= %s)
            ORDER BY sfa.created_at DESC;
            """,
            (school_id, student_ids, academic_year_id, as_of_date, as_of_date),
        )
        out: dict[str, list[StudentFeeAssignmentRow]] = {}
        for r in rows:
            item = self._to_row(r)
            out.setdefault(item.student_id, []).append(item)
        return out

    def deactivate(self, cur, *, school_id: str, assignment_id: str, ended_by: str) -> StudentFeeAssignmentRow:
        cur.execute(
            """
            UPDATE student_fee_assignments
            SET is_active = FALSE, ended_at = CURRENT_TIMESTAMP, ended_by = %s
            WHERE school_id = %s AND id = %s;
            """,
            (ended_by, school_id, assignment_id),
        )
        return self.get_by_id(cur, school_id, assignment_id)


class ConcessionRepository(BaseRepository):
    _SELECT = """
        SELECT sfd.id::text, sfd.school_id::text, sfd.student_id::text, s.student_code, s.full_name,
               sfd.academic_year_id::text, ay.year_code, sfd.fee_head_id::text,
               fh.head_code, fh.name, sfd.concession_category, sfd.discount_type,
               sfd.discount_value, sfd.reason, sfd.status, sfd.requested_by::text,
               sfd.approved_by::text, sfd.approved_at, sfd.rejected_reason,
               sfd.linked_guardian_id::text, sfd.sibling_student_id::text, sfd.linked_staff_id::text,
               sfd.stacking_order, sfd.is_stackable, sfd.max_discount_amount,
               sfd.effective_from, sfd.effective_to, sfd.is_active,
               sfd.created_at, sfd.updated_at
        FROM student_fee_discounts sfd
        JOIN students s ON s.school_id = sfd.school_id AND s.id = sfd.student_id
        JOIN academic_years ay ON ay.school_id = sfd.school_id AND ay.id = sfd.academic_year_id
        LEFT JOIN fee_heads fh ON fh.school_id = sfd.school_id AND fh.id = sfd.fee_head_id
    """

    @staticmethod
    def _to_row(r: tuple[Any, ...]) -> ConcessionRow:
        return ConcessionRow(
            id=r[0], school_id=r[1], student_id=r[2], student_code=r[3], student_name=r[4],
            academic_year_id=r[5], academic_year_code=r[6], fee_head_id=r[7],
            head_code=r[8], head_name=r[9], concession_category=r[10], discount_type=r[11],
            discount_value=Decimal(str(r[12])), reason=r[13], status=r[14],
            requested_by=r[15], approved_by=r[16], approved_at=r[17], rejected_reason=r[18],
            linked_guardian_id=r[19], sibling_student_id=r[20], linked_staff_id=r[21],
            stacking_order=int(r[22]), is_stackable=bool(r[23]),
            max_discount_amount=Decimal(str(r[24])) if r[24] is not None else None,
            effective_from=r[25], effective_to=r[26], is_active=bool(r[27]),
            created_at=r[28], updated_at=r[29],
        )

    def create(
        self, cur, *, school_id: str, student_id: str, academic_year_id: str, fee_head_id: str | None,
        concession_category: str, discount_type: str, discount_value: Decimal, reason: str,
        status: str, requested_by: str | None, approved_by: str, approved_at_now: bool,
        linked_guardian_id: str | None, sibling_student_id: str | None, linked_staff_id: str | None,
        stacking_order: int, is_stackable: bool, max_discount_amount: Decimal | None,
        effective_from: date | None, effective_to: date | None,
    ) -> ConcessionRow:
        ins = self.fetch_one(
            cur,
            """
            INSERT INTO student_fee_discounts (
                school_id, student_id, academic_year_id, fee_head_id,
                concession_category, discount_type, discount_value, reason,
                status, requested_by, approved_by, approved_at,
                linked_guardian_id, sibling_student_id, linked_staff_id,
                stacking_order, is_stackable, max_discount_amount,
                effective_from, effective_to, is_active
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                CASE WHEN %s THEN CURRENT_TIMESTAMP ELSE NULL END,
                %s, %s, %s, %s, %s, %s, %s, %s, %s
            )
            RETURNING id::text;
            """,
            (
                school_id, student_id, academic_year_id, fee_head_id,
                concession_category, discount_type, discount_value, reason,
                status, requested_by, approved_by, approved_at_now,
                linked_guardian_id, sibling_student_id, linked_staff_id,
                stacking_order, is_stackable, max_discount_amount,
                effective_from, effective_to, status == "APPROVED",
            ),
        )
        return self.get_by_id(cur, school_id, ins[0])

    def get_by_id(self, cur, school_id: str, concession_id: str, *, for_update: bool = False) -> ConcessionRow | None:
        lock = " FOR UPDATE OF sfd" if for_update else ""
        row = self.fetch_one(cur, f"{self._SELECT} WHERE sfd.school_id = %s AND sfd.id = %s{lock};", (school_id, concession_id))
        return self._to_row(row) if row else None

    def list_concessions(
        self, cur, school_id: str, *, student_id: str | None = None, academic_year_id: str | None = None,
        status: str | None = None, category: str | None = None, limit: int = 50, offset: int = 0,
    ) -> list[ConcessionRow]:
        clauses = ["sfd.school_id = %s"]
        params: list[Any] = [school_id]
        if student_id:
            clauses.append("sfd.student_id = %s")
            params.append(student_id)
        if academic_year_id:
            clauses.append("sfd.academic_year_id = %s")
            params.append(academic_year_id)
        if status:
            clauses.append("sfd.status = %s")
            params.append(status)
        if category:
            clauses.append("sfd.concession_category = %s")
            params.append(category)
        params.extend([limit, offset])
        rows = self.fetch_all(
            cur,
            f"{self._SELECT} WHERE {' AND '.join(clauses)} ORDER BY sfd.created_at DESC LIMIT %s OFFSET %s;",
            tuple(params),
        )
        return [self._to_row(r) for r in rows]

    def list_approved_for_billing(
        self, cur, *, school_id: str, student_ids: list[str], academic_year_id: str, as_of_date: date,
    ) -> dict[str, list[ConcessionRow]]:
        if not student_ids:
            return {}
        rows = self.fetch_all(
            cur,
            f"""
            {self._SELECT}
            WHERE sfd.school_id = %s
              AND sfd.student_id = ANY(%s::uuid[])
              AND sfd.academic_year_id = %s
              AND sfd.status = 'APPROVED'
              AND sfd.is_active = TRUE
              AND (sfd.effective_from IS NULL OR sfd.effective_from <= %s)
              AND (sfd.effective_to IS NULL OR sfd.effective_to >= %s)
            ORDER BY sfd.stacking_order ASC, sfd.created_at ASC;
            """,
            (school_id, student_ids, academic_year_id, as_of_date, as_of_date),
        )
        out: dict[str, list[ConcessionRow]] = {}
        for r in rows:
            item = self._to_row(r)
            out.setdefault(item.student_id, []).append(item)
        return out

    def set_status(
        self, cur, *, school_id: str, concession_id: str, status: str,
        actor_id: str, reason: str | None = None,
    ) -> ConcessionRow:
        if status == "APPROVED":
            cur.execute(
                """
                UPDATE student_fee_discounts
                SET status = 'APPROVED', is_active = TRUE, approved_by = %s, approved_at = CURRENT_TIMESTAMP, rejected_reason = NULL
                WHERE school_id = %s AND id = %s;
                """,
                (actor_id, school_id, concession_id),
            )
        else:
            cur.execute(
                """
                UPDATE student_fee_discounts
                SET status = %s, is_active = FALSE, approved_by = %s, rejected_reason = %s
                WHERE school_id = %s AND id = %s;
                """,
                (status, actor_id, reason, school_id, concession_id),
            )
        return self.get_by_id(cur, school_id, concession_id)
