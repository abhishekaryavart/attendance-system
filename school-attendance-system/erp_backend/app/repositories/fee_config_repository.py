"""Repositories for Fee Heads, Billing Policies, Billing Periods & Versioned Fee Structures (Step 8B)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class FeeHeadRow:
    id: str
    school_id: str
    head_code: str
    name: str
    category: str
    frequency: str
    is_optional: bool
    is_active: bool
    description: str | None
    created_at: datetime | None
    updated_at: datetime | None


@dataclass(frozen=True)
class BillingPolicyRow:
    id: str
    school_id: str
    mid_session_policy: str
    allow_discount_stacking: bool
    discount_stacking_mode: str
    rounding_mode: str
    allow_fine_compounding: bool
    max_total_discount_percent: Decimal
    default_grace_days: int
    updated_by: str | None
    created_at: datetime | None
    updated_at: datetime | None


@dataclass(frozen=True)
class BillingPeriodRow:
    id: str
    school_id: str
    academic_year_id: str
    academic_year_code: str | None
    period_code: str
    name: str
    period_type: str
    start_date: date
    end_date: date
    due_date: date
    is_active: bool
    created_by: str
    created_at: datetime | None
    updated_at: datetime | None


@dataclass(frozen=True)
class FeeStructureSetRow:
    id: str
    school_id: str
    structure_code: str
    name: str
    academic_year_id: str
    academic_year_code: str | None
    class_id: str
    class_code: str | None
    class_name: str | None
    version_no: int
    previous_revision_id: str | None
    status: str
    effective_from: date | None
    effective_to: date | None
    installment_config: list[Any]
    notes: str | None
    activated_at: datetime | None
    activated_by: str | None
    finalized_at: datetime | None
    finalized_by: str | None
    created_by: str
    created_at: datetime | None
    updated_at: datetime | None


@dataclass(frozen=True)
class FeeStructureLineRow:
    id: str
    school_id: str
    structure_set_id: str | None
    academic_year_id: str
    class_id: str
    fee_head_id: str
    head_code: str | None
    head_name: str | None
    head_category: str | None
    head_frequency: str | None
    amount: Decimal
    due_day: int | None
    late_fee_per_day: Decimal
    is_optional: bool
    installment_count: int | None
    installment_config: list[Any]
    effective_from: date | None
    effective_to: date | None
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


class FeeHeadRepository(BaseRepository):
    _SELECT = """
        SELECT id::text, school_id::text, head_code, name, category, frequency,
               is_optional, is_active, description, created_at, updated_at
        FROM fee_heads
    """

    @staticmethod
    def _to_row(r: tuple[Any, ...]) -> FeeHeadRow:
        return FeeHeadRow(
            id=r[0], school_id=r[1], head_code=r[2], name=r[3], category=r[4],
            frequency=r[5], is_optional=bool(r[6]), is_active=bool(r[7]),
            description=r[8], created_at=r[9], updated_at=r[10],
        )

    def create(
        self, cur, *, school_id: str, head_code: str, name: str, category: str,
        frequency: str, is_optional: bool, is_active: bool = True, description: str | None = None,
    ) -> FeeHeadRow:
        row = self.fetch_one(
            cur,
            """
            INSERT INTO fee_heads (school_id, head_code, name, category, frequency, is_optional, is_active, description)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id::text, school_id::text, head_code, name, category, frequency,
                      is_optional, is_active, description, created_at, updated_at;
            """,
            (school_id, head_code, name, category, frequency, is_optional, is_active, description),
        )
        return self._to_row(row)

    def get_by_id(self, cur, school_id: str, head_id: str, *, for_update: bool = False) -> FeeHeadRow | None:
        lock = " FOR UPDATE" if for_update else ""
        row = self.fetch_one(cur, f"{self._SELECT} WHERE school_id = %s AND id = %s{lock};", (school_id, head_id))
        return self._to_row(row) if row else None

    def list_by_school(
        self, cur, school_id: str, *, category: str | None = None, frequency: str | None = None,
        is_active: bool | None = None, limit: int = 50, offset: int = 0,
    ) -> list[FeeHeadRow]:
        clauses = ["school_id = %s"]
        params: list[Any] = [school_id]
        if category:
            clauses.append("category = %s")
            params.append(category)
        if frequency:
            clauses.append("frequency = %s")
            params.append(frequency)
        if is_active is not None:
            clauses.append("is_active = %s")
            params.append(is_active)
        params.extend([limit, offset])
        rows = self.fetch_all(
            cur,
            f"{self._SELECT} WHERE {' AND '.join(clauses)} ORDER BY category ASC, head_code ASC LIMIT %s OFFSET %s;",
            tuple(params),
        )
        return [self._to_row(r) for r in rows]

    def update(
        self, cur, *, school_id: str, head_id: str, name: str, category: str,
        frequency: str, is_optional: bool, is_active: bool, description: str | None,
    ) -> FeeHeadRow:
        row = self.fetch_one(
            cur,
            """
            UPDATE fee_heads
            SET name = %s, category = %s, frequency = %s, is_optional = %s, is_active = %s, description = %s
            WHERE school_id = %s AND id = %s
            RETURNING id::text, school_id::text, head_code, name, category, frequency,
                      is_optional, is_active, description, created_at, updated_at;
            """,
            (name, category, frequency, is_optional, is_active, description, school_id, head_id),
        )
        return self._to_row(row)


class BillingPolicyRepository(BaseRepository):
    _SELECT = """
        SELECT id::text, school_id::text, mid_session_policy, allow_discount_stacking,
               discount_stacking_mode, rounding_mode, allow_fine_compounding,
               max_total_discount_percent, default_grace_days, updated_by::text,
               created_at, updated_at
        FROM school_billing_policies
    """

    @staticmethod
    def _to_row(r: tuple[Any, ...]) -> BillingPolicyRow:
        return BillingPolicyRow(
            id=r[0], school_id=r[1], mid_session_policy=r[2],
            allow_discount_stacking=bool(r[3]), discount_stacking_mode=r[4],
            rounding_mode=r[5], allow_fine_compounding=bool(r[6]),
            max_total_discount_percent=Decimal(str(r[7])), default_grace_days=int(r[8]),
            updated_by=r[9], created_at=r[10], updated_at=r[11],
        )

    def get_by_school(self, cur, school_id: str) -> BillingPolicyRow | None:
        row = self.fetch_one(cur, f"{self._SELECT} WHERE school_id = %s;", (school_id,))
        return self._to_row(row) if row else None

    def upsert(
        self, cur, *, school_id: str, mid_session_policy: str, allow_discount_stacking: bool,
        discount_stacking_mode: str, rounding_mode: str, allow_fine_compounding: bool,
        max_total_discount_percent: Decimal, default_grace_days: int, updated_by: str,
    ) -> BillingPolicyRow:
        row = self.fetch_one(
            cur,
            """
            INSERT INTO school_billing_policies (
                school_id, mid_session_policy, allow_discount_stacking, discount_stacking_mode,
                rounding_mode, allow_fine_compounding, max_total_discount_percent, default_grace_days, updated_by
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (school_id) DO UPDATE SET
                mid_session_policy = EXCLUDED.mid_session_policy,
                allow_discount_stacking = EXCLUDED.allow_discount_stacking,
                discount_stacking_mode = EXCLUDED.discount_stacking_mode,
                rounding_mode = EXCLUDED.rounding_mode,
                allow_fine_compounding = EXCLUDED.allow_fine_compounding,
                max_total_discount_percent = EXCLUDED.max_total_discount_percent,
                default_grace_days = EXCLUDED.default_grace_days,
                updated_by = EXCLUDED.updated_by
            RETURNING id::text, school_id::text, mid_session_policy, allow_discount_stacking,
                      discount_stacking_mode, rounding_mode, allow_fine_compounding,
                      max_total_discount_percent, default_grace_days, updated_by::text,
                      created_at, updated_at;
            """,
            (
                school_id, mid_session_policy, allow_discount_stacking, discount_stacking_mode,
                rounding_mode, allow_fine_compounding, max_total_discount_percent, default_grace_days, updated_by,
            ),
        )
        return self._to_row(row)


class BillingPeriodRepository(BaseRepository):
    _SELECT = """
        SELECT bp.id::text, bp.school_id::text, bp.academic_year_id::text, ay.year_code,
               bp.period_code, bp.name, bp.period_type, bp.start_date, bp.end_date,
               bp.due_date, bp.is_active, bp.created_by::text, bp.created_at, bp.updated_at
        FROM billing_periods bp
        JOIN academic_years ay ON ay.school_id = bp.school_id AND ay.id = bp.academic_year_id
    """

    @staticmethod
    def _to_row(r: tuple[Any, ...]) -> BillingPeriodRow:
        return BillingPeriodRow(
            id=r[0], school_id=r[1], academic_year_id=r[2], academic_year_code=r[3],
            period_code=r[4], name=r[5], period_type=r[6], start_date=r[7],
            end_date=r[8], due_date=r[9], is_active=bool(r[10]),
            created_by=r[11], created_at=r[12], updated_at=r[13],
        )

    def create(
        self, cur, *, school_id: str, academic_year_id: str, period_code: str,
        name: str, period_type: str, start_date: date, end_date: date,
        due_date: date, is_active: bool, created_by: str,
    ) -> BillingPeriodRow:
        ins = self.fetch_one(
            cur,
            """
            INSERT INTO billing_periods (
                school_id, academic_year_id, period_code, name, period_type,
                start_date, end_date, due_date, is_active, created_by
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id::text;
            """,
            (school_id, academic_year_id, period_code, name, period_type, start_date, end_date, due_date, is_active, created_by),
        )
        return self.get_by_id(cur, school_id, ins[0])

    def get_by_id(self, cur, school_id: str, period_id: str) -> BillingPeriodRow | None:
        row = self.fetch_one(cur, f"{self._SELECT} WHERE bp.school_id = %s AND bp.id = %s;", (school_id, period_id))
        return self._to_row(row) if row else None

    def get_by_code(self, cur, school_id: str, academic_year_id: str, period_code: str) -> BillingPeriodRow | None:
        row = self.fetch_one(
            cur,
            f"{self._SELECT} WHERE bp.school_id = %s AND bp.academic_year_id = %s AND UPPER(bp.period_code) = UPPER(%s);",
            (school_id, academic_year_id, period_code),
        )
        return self._to_row(row) if row else None

    def list_by_school(
        self, cur, school_id: str, *, academic_year_id: str | None = None,
        period_type: str | None = None, is_active: bool | None = None, limit: int = 50, offset: int = 0,
    ) -> list[BillingPeriodRow]:
        clauses = ["bp.school_id = %s"]
        params: list[Any] = [school_id]
        if academic_year_id:
            clauses.append("bp.academic_year_id = %s")
            params.append(academic_year_id)
        if period_type:
            clauses.append("bp.period_type = %s")
            params.append(period_type)
        if is_active is not None:
            clauses.append("bp.is_active = %s")
            params.append(is_active)
        params.extend([limit, offset])
        rows = self.fetch_all(
            cur,
            f"{self._SELECT} WHERE {' AND '.join(clauses)} ORDER BY bp.start_date ASC, bp.period_code ASC LIMIT %s OFFSET %s;",
            tuple(params),
        )
        return [self._to_row(r) for r in rows]


class FeeStructureRepository(BaseRepository):
    _SET_SELECT = """
        SELECT fss.id::text, fss.school_id::text, fss.structure_code, fss.name,
               fss.academic_year_id::text, ay.year_code, fss.class_id::text, c.class_code, c.name,
               fss.version_no, fss.previous_revision_id::text, fss.status,
               fss.effective_from, fss.effective_to, fss.installment_config, fss.notes,
               fss.activated_at, fss.activated_by::text, fss.finalized_at, fss.finalized_by::text,
               fss.created_by::text, fss.created_at, fss.updated_at
        FROM fee_structure_sets fss
        JOIN academic_years ay ON ay.school_id = fss.school_id AND ay.id = fss.academic_year_id
        JOIN classes c ON c.school_id = fss.school_id AND c.id = fss.class_id
    """

    _LINE_SELECT = """
        SELECT fs.id::text, fs.school_id::text, fs.structure_set_id::text,
               fs.academic_year_id::text, fs.class_id::text, fs.fee_head_id::text,
               fh.head_code, fh.name, fh.category, fh.frequency,
               fs.amount, fs.due_day, fs.late_fee_per_day, fs.is_optional,
               fs.installment_count, fs.installment_config,
               fs.effective_from, fs.effective_to, fs.is_active,
               fs.created_at, fs.updated_at
        FROM fee_structures fs
        JOIN fee_heads fh ON fh.school_id = fs.school_id AND fh.id = fs.fee_head_id
    """

    @staticmethod
    def _to_set(r: tuple[Any, ...]) -> FeeStructureSetRow:
        return FeeStructureSetRow(
            id=r[0], school_id=r[1], structure_code=r[2], name=r[3],
            academic_year_id=r[4], academic_year_code=r[5], class_id=r[6],
            class_code=r[7], class_name=r[8], version_no=int(r[9]),
            previous_revision_id=r[10], status=r[11], effective_from=r[12],
            effective_to=r[13], installment_config=list(r[14] or []), notes=r[15],
            activated_at=r[16], activated_by=r[17], finalized_at=r[18],
            finalized_by=r[19], created_by=r[20], created_at=r[21], updated_at=r[22],
        )

    @staticmethod
    def _to_line(r: tuple[Any, ...]) -> FeeStructureLineRow:
        return FeeStructureLineRow(
            id=r[0], school_id=r[1], structure_set_id=r[2], academic_year_id=r[3],
            class_id=r[4], fee_head_id=r[5], head_code=r[6], head_name=r[7],
            head_category=r[8], head_frequency=r[9], amount=Decimal(str(r[10])),
            due_day=r[11], late_fee_per_day=Decimal(str(r[12])), is_optional=bool(r[13]),
            installment_count=r[14], installment_config=list(r[15] or []),
            effective_from=r[16], effective_to=r[17], is_active=bool(r[18]),
            created_at=r[19], updated_at=r[20],
        )

    def create_set(
        self, cur, *, school_id: str, structure_code: str, name: str,
        academic_year_id: str, class_id: str, version_no: int,
        previous_revision_id: str | None, status: str,
        effective_from: date | None, effective_to: date | None,
        installment_config: list[Any], notes: str | None, created_by: str,
    ) -> FeeStructureSetRow:
        ins = self.fetch_one(
            cur,
            """
            INSERT INTO fee_structure_sets (
                school_id, structure_code, name, academic_year_id, class_id, version_no,
                previous_revision_id, status, effective_from, effective_to,
                installment_config, notes, created_by
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s)
            RETURNING id::text;
            """,
            (
                school_id, structure_code, name, academic_year_id, class_id, version_no,
                previous_revision_id, status, effective_from, effective_to,
                json.dumps(installment_config), notes, created_by,
            ),
        )
        return self.get_set_by_id(cur, school_id, ins[0])

    def get_set_by_id(self, cur, school_id: str, set_id: str, *, for_update: bool = False) -> FeeStructureSetRow | None:
        lock = " FOR UPDATE OF fss" if for_update else ""
        row = self.fetch_one(cur, f"{self._SET_SELECT} WHERE fss.school_id = %s AND fss.id = %s{lock};", (school_id, set_id))
        return self._to_set(row) if row else None

    def get_live_set_for_class_year(
        self, cur, school_id: str, academic_year_id: str, class_id: str, *, as_of_date: date | None = None,
    ) -> FeeStructureSetRow | None:
        clauses = [
            "fss.school_id = %s",
            "fss.academic_year_id = %s",
            "fss.class_id = %s",
            "fss.status IN ('ACTIVE', 'FINALIZED')",
        ]
        params: list[Any] = [school_id, academic_year_id, class_id]
        if as_of_date is not None:
            clauses.append("(fss.effective_from IS NULL OR fss.effective_from <= %s)")
            clauses.append("(fss.effective_to IS NULL OR fss.effective_to >= %s)")
            params.extend([as_of_date, as_of_date])
        row = self.fetch_one(
            cur,
            f"{self._SET_SELECT} WHERE {' AND '.join(clauses)} ORDER BY fss.version_no DESC LIMIT 1;",
            tuple(params),
        )
        return self._to_set(row) if row else None

    def list_sets(
        self, cur, school_id: str, *, academic_year_id: str | None = None,
        class_id: str | None = None, status: str | None = None, limit: int = 50, offset: int = 0,
    ) -> list[FeeStructureSetRow]:
        clauses = ["fss.school_id = %s"]
        params: list[Any] = [school_id]
        if academic_year_id:
            clauses.append("fss.academic_year_id = %s")
            params.append(academic_year_id)
        if class_id:
            clauses.append("fss.class_id = %s")
            params.append(class_id)
        if status:
            clauses.append("fss.status = %s")
            params.append(status)
        params.extend([limit, offset])
        rows = self.fetch_all(
            cur,
            f"{self._SET_SELECT} WHERE {' AND '.join(clauses)} ORDER BY ay.start_date DESC, c.numeric_order ASC, fss.version_no DESC LIMIT %s OFFSET %s;",
            tuple(params),
        )
        return [self._to_set(r) for r in rows]

    def find_overlapping_live_sets(
        self,
        cur,
        school_id: str,
        academic_year_id: str,
        class_id: str,
        *,
        effective_from: date | None = None,
        effective_to: date | None = None,
        exclude_set_id: str | None = None,
    ) -> list[FeeStructureSetRow]:
        clauses = [
            "fss.school_id = %s",
            "fss.academic_year_id = %s",
            "fss.class_id = %s",
            "fss.status IN ('ACTIVE', 'FINALIZED')",
            "daterange(COALESCE(fss.effective_from, '1900-01-01'::date), COALESCE(fss.effective_to, '2999-12-31'::date), '[]') && daterange(COALESCE(%s, '1900-01-01'::date), COALESCE(%s, '2999-12-31'::date), '[]')",
        ]
        params: list[Any] = [school_id, academic_year_id, class_id, effective_from, effective_to]
        if exclude_set_id:
            clauses.append("fss.id <> %s")
            params.append(exclude_set_id)
        rows = self.fetch_all(
            cur,
            f"{self._SET_SELECT} WHERE {' AND '.join(clauses)} ORDER BY fss.version_no DESC;",
            tuple(params),
        )
        return [self._to_set(r) for r in rows]

    def next_version_no(self, cur, school_id: str, academic_year_id: str, class_id: str) -> int:
        row = self.fetch_one(
            cur,
            "SELECT COALESCE(MAX(version_no), 0) + 1 FROM fee_structure_sets WHERE school_id = %s AND academic_year_id = %s AND class_id = %s;",
            (school_id, academic_year_id, class_id),
        )
        return int(row[0])

    def set_status(
        self, cur, *, school_id: str, set_id: str, status: str, actor_id: str | None = None,
    ) -> FeeStructureSetRow:
        if status == "ACTIVE":
            cur.execute(
                "UPDATE fee_structure_sets SET status = 'ACTIVE', activated_at = CURRENT_TIMESTAMP, activated_by = %s WHERE school_id = %s AND id = %s;",
                (actor_id, school_id, set_id),
            )
        elif status == "FINALIZED":
            cur.execute(
                "UPDATE fee_structure_sets SET status = 'FINALIZED', finalized_at = CURRENT_TIMESTAMP, finalized_by = %s WHERE school_id = %s AND id = %s;",
                (actor_id, school_id, set_id),
            )
        else:
            cur.execute(
                "UPDATE fee_structure_sets SET status = %s WHERE school_id = %s AND id = %s;",
                (status, school_id, set_id),
            )
        return self.get_set_by_id(cur, school_id, set_id)

    def count_issued_invoices_using_set(self, cur, school_id: str, set_id: str) -> int:
        row = self.fetch_one(
            cur,
            """
            SELECT COUNT(*) FROM fee_invoice_items
            WHERE school_id = %s AND source_structure_set_id = %s AND is_active_charge = TRUE;
            """,
            (school_id, set_id),
        )
        return int(row[0])

    def insert_line(
        self, cur, *, school_id: str, structure_set_id: str, academic_year_id: str,
        class_id: str, fee_head_id: str, amount: Decimal, due_day: int | None,
        late_fee_per_day: Decimal, is_optional: bool, installment_count: int | None,
        installment_config: list[Any], effective_from: date | None, effective_to: date | None,
        is_active: bool = True,
    ) -> FeeStructureLineRow:
        ins = self.fetch_one(
            cur,
            """
            INSERT INTO fee_structures (
                school_id, structure_set_id, academic_year_id, class_id, fee_head_id,
                amount, due_day, late_fee_per_day, is_optional,
                installment_count, installment_config, effective_from, effective_to, is_active
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s)
            RETURNING id::text;
            """,
            (
                school_id, structure_set_id, academic_year_id, class_id, fee_head_id,
                amount, due_day, late_fee_per_day, is_optional,
                installment_count, json.dumps(installment_config), effective_from, effective_to, is_active,
            ),
        )
        row = self.fetch_one(cur, f"{self._LINE_SELECT} WHERE fs.school_id = %s AND fs.id = %s;", (school_id, ins[0]))
        return self._to_line(row)

    def delete_lines_for_draft(self, cur, school_id: str, set_id: str) -> None:
        cur.execute("DELETE FROM fee_structures WHERE school_id = %s AND structure_set_id = %s;", (school_id, set_id))

    def list_lines_for_set(self, cur, school_id: str, set_id: str) -> list[FeeStructureLineRow]:
        rows = self.fetch_all(
            cur,
            f"{self._LINE_SELECT} WHERE fs.school_id = %s AND fs.structure_set_id = %s ORDER BY fh.category ASC, fh.head_code ASC;",
            (school_id, set_id),
        )
        return [self._to_line(r) for r in rows]
