"""Step 14.4G.10 backend tests: multi-scope bulk preview, additive statement filters, RBAC & reconciliation."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from app import create_app
from app.auth.authentication_service import AuthenticatedERPIdentity
from app.repositories.academic_session_repository import AcademicSessionRow
from app.repositories.fee_config_repository import (
    BillingPeriodRow,
    BillingPolicyRow,
    FeeStructureLineRow,
    FeeStructureSetRow,
)
from app.repositories.invoice_repository import (
    FeeInvoiceItemRow,
    FeeInvoiceRow,
    InvoiceGenerationBatchRow,
)
from app.repositories.student_repository import StudentRow
from app.services.invoice_service import InvoiceService, canonical_obligation_key

SCH_A = "11111111-1111-4111-8111-111111111111"
SCH_B = "22222222-2222-4222-8222-222222222222"
ADMIN_A = "33333333-3333-4333-8333-333333333331"
CASHIER_A = "33333333-3333-4333-8333-333333333332"
ADMIN_B = "33333333-3333-4333-8333-333333333339"

AY_26 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1"
AY_25 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa0"
CLS_1 = "cccccccc-cccc-4ccc-8ccc-ccccccccccc1"
CLS_2 = "cccccccc-cccc-4ccc-8ccc-ccccccccccc2"
CLS_NO_STRUCT = "cccccccc-cccc-4ccc-8ccc-ccccccccccc3"
SEC_1A = "dddddddd-dddd-4ddd-8ddd-ddddddddddd1"
SEC_1B = "dddddddd-dddd-4ddd-8ddd-ddddddddddd2"
SEC_2A = "dddddddd-dddd-4ddd-8ddd-ddddddddddd3"

STU_1 = "55555555-5555-4555-8555-555555555501"
STU_2 = "55555555-5555-4555-8555-555555555502"
STU_3 = "55555555-5555-4555-8555-555555555503"
STU_4_NO_STRUCT = "55555555-5555-4555-8555-555555555504"

HEAD_ADM = "10000000-0000-4000-8000-000000000001"
HEAD_TUI = "10000000-0000-4000-8000-000000000002"
FSET_1 = "20000000-0000-4000-8000-000000000001"
FSET_2 = "20000000-0000-4000-8000-000000000002"
BP_DEC = "30000000-0000-4000-8000-000000000001"
BP_JAN = "30000000-0000-4000-8000-000000000002"


class _Cursor:
    def __init__(self, st: dict[str, Any]) -> None:
        self.st = st
        self._one: Any = None
        self._all: list[Any] = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def execute(self, sql: str, params: Any = ()) -> None:
        norm = " ".join(sql.split())
        self._one = None
        self._all = []

        if "FROM fee_invoice_items fii" in norm and "ANY(%s::uuid[])" in norm:
            sids = set(params[1])
            head_cats = {HEAD_ADM: "ADMISSION", HEAD_TUI: "TUITION"}
            self._all = [
                (
                    self.st["inv_student"][it.invoice_id],
                    it.fee_head_id,
                    it.billing_obligation_key,
                    it.is_one_time_charge,
                    head_cats.get(it.fee_head_id, "TUITION"),
                )
                for it in self.st["invoice_items"]
                if it.is_active_charge and self.st["inv_student"][it.invoice_id] in sids
            ]
        elif "FROM student_enrollments se" in norm:
            # Handle dynamic clauses emitted by bulk_preview
            ay_id = params[1]
            idx = 2
            cls_filter = None
            sec_filter = None
            sid_filter = None
            if "se.class_id = %s" in norm:
                cls_filter = params[idx]
                idx += 1
            if "se.section_id = %s" in norm:
                sec_filter = params[idx]
                idx += 1
            if "se.student_id = ANY(%s::uuid[])" in norm:
                sid_filter = set(params[idx])
                idx += 1
            rows = []
            for row in self.st["enrollments"]:
                # row: (sid, enr_id, cls_id, sec_id, s_code, s_name, enrolled_dt, promoted_from, row_ay_id)
                if row[8] != ay_id:
                    continue
                if cls_filter and row[2] != cls_filter:
                    continue
                if sec_filter and row[3] != sec_filter:
                    continue
                if sid_filter is not None and row[0] not in sid_filter:
                    continue
                rows.append((row[0], row[1], row[2], row[4], row[5], row[6], row[7]))
            self._all = rows
        elif "FROM student_fee_ledger l" in norm:
            sid = params[1]
            ay_filter = params[2]
            from_dt = params[4]
            to_dt = params[6]
            out_rows = []
            for lr in self.st["ledger"]:
                if lr["student_id"] != sid:
                    continue
                if ay_filter and lr["academic_year_id"] != ay_filter:
                    continue
                pdt = lr["posted_at"].date()
                if from_dt and pdt < from_dt:
                    continue
                if to_dt and pdt > to_dt:
                    continue
                out_rows.append(
                    (
                        lr["id"],
                        lr["academic_year_id"],
                        lr["entry_type"],
                        lr["direction"],
                        lr["amount"],
                        lr["balance_after"],
                        lr["reference_type"],
                        lr["reference_code"],
                        lr["description"],
                        lr["posted_at"],
                    )
                )
            self._all = out_rows

    def fetchone(self):
        return self._one

    def fetchall(self):
        return list(self._all)


class _DB:
    def __init__(self, st: dict[str, Any]) -> None:
        self.st = st

    @contextmanager
    def transaction(self):
        st = self.st

        class _Conn:
            def cursor(self):
                return _Cursor(st)

        yield _Conn()

    @contextmanager
    def connection(self):
        st = self.st

        class _Conn:
            def cursor(self):
                return _Cursor(st)

        yield _Conn()


class _FakeIDGen:
    def __init__(self) -> None:
        self.seq = 0

    def next_entity_id(self, cur, school_id: str, entity_type: str) -> tuple[str, int]:
        self.seq += 1
        return f"ES5-1002-INV-{self.seq:06d}", self.seq


class _FakePolicyRepo:
    def get_by_school(self, cur, school_id: str):
        return BillingPolicyRow(
            id="pol-1",
            school_id=school_id,
            mid_session_policy="FULL_PERIOD",
            allow_discount_stacking=False,
            discount_stacking_mode="HIGHEST_ONLY",
            rounding_mode="HALF_UP",
            allow_fine_compounding=False,
            max_total_discount_percent=Decimal("100.00"),
            default_grace_days=0,
            updated_by=ADMIN_A,
            created_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
            updated_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        )


class _FakeSessionRepo:
    def __init__(self, st: dict[str, Any]) -> None:
        self.st = st

    def get_by_id(self, cur, school_id: str, ay_id: str):
        return self.st["sessions"].get((school_id, ay_id))

    def get_current(self, cur, school_id: str):
        return self.st["sessions"].get((school_id, AY_26))


class _FakePeriodRepo:
    def __init__(self, st: dict[str, Any]) -> None:
        self.st = st

    def get_by_id(self, cur, school_id: str, bp_id: str):
        for bp in self.st["periods"]:
            if bp.school_id == school_id and bp.id == bp_id:
                return bp
        return None

    def get_by_code(self, cur, school_id: str, ay_id: str, code: str):
        for bp in self.st["periods"]:
            if bp.school_id == school_id and bp.academic_year_id == ay_id and bp.period_code == code:
                return bp
        return None


class _FakeStructureRepo:
    def __init__(self, st: dict[str, Any]) -> None:
        self.st = st

    def get_live_set_for_class_year(self, cur, school_id: str, ay_id: str, class_id: str, *, as_of_date: date):
        return self.st["structure_sets"].get((school_id, ay_id, class_id))

    def list_lines_for_set(self, cur, school_id: str, set_id: str):
        return self.st["structure_lines"].get(set_id, [])


class _FakeAssignRepo:
    def list_active_for_billing(self, cur, *, school_id: str, student_ids: list[str], academic_year_id: str, as_of_date: date):
        return {}


class _FakeConcRepo:
    def list_approved_for_billing(self, cur, *, school_id: str, student_ids: list[str], academic_year_id: str, as_of_date: date):
        return {}


class _FakeStudentRepo:
    def __init__(self, st: dict[str, Any]) -> None:
        self.st = st

    def get_by_id(self, cur, school_id: str, student_id: str):
        s = self.st["students"].get(student_id)
        if s and s.school_id == school_id:
            return s
        return None


class _FakeAuditRepo:
    def insert_erp_audit(self, *args, **kwargs):
        return None


class _FakeBrandingSvc:
    pass


class _FakeInvoiceRepo:
    def __init__(self, st: dict[str, Any]) -> None:
        self.st = st
        self._bseq = 0

    def get_student_account_summary(self, cur, *, school_id: str, student_id: str, current_year_id: str | None) -> dict[str, Decimal]:
        invs = [i for i in self.st["invoices"] if i.school_id == school_id and i.student_id == student_id and i.status != "VOID"]
        cur_invs = [i for i in invs if current_year_id is None or i.academic_year_id == current_year_id]
        prev_invs = [i for i in invs if current_year_id is not None and i.academic_year_id != current_year_id]
        cur_dem = sum((i.total_amount for i in cur_invs), Decimal("0.00"))
        tot_col = sum((i.paid_amount for i in invs), Decimal("0.00"))
        tot_adj = sum((i.adjusted_amount for i in invs), Decimal("0.00"))
        cur_out = sum((max(Decimal("0.00"), i.total_amount - i.paid_amount - i.adjusted_amount) for i in cur_invs), Decimal("0.00"))
        prev_out = sum((max(Decimal("0.00"), i.total_amount - i.paid_amount - i.adjusted_amount) for i in prev_invs), Decimal("0.00"))
        tot_out = cur_out + prev_out
        adv = self.st.get("advance_by_stu", {}).get(student_id, Decimal("0.00"))
        return {
            "current_demand": cur_dem,
            "total_collected": tot_col,
            "total_adjusted": tot_adj,
            "total_settled": tot_col + tot_adj,
            "current_outstanding": cur_out,
            "previous_outstanding": prev_out,
            "total_outstanding": tot_out,
            "advance_credit": adv,
            "net_account_balance": tot_out - adv,
        }

    def list_invoices(self, cur, school_id: str, *, student_id: str | None = None, academic_year_id: str | None = None, status: str | None = None, billing_period: str | None = None, limit: int = 50, offset: int = 0):
        rows = [i for i in self.st["invoices"] if i.school_id == school_id]
        if student_id:
            rows = [i for i in rows if i.student_id == student_id]
        if academic_year_id:
            rows = [i for i in rows if i.academic_year_id == academic_year_id]
        if status:
            rows = [i for i in rows if i.status == status]
        if billing_period:
            rows = [i for i in rows if i.billing_period == billing_period]
        return rows[offset: offset + limit]

    def list_invoice_items(self, cur, school_id: str, invoice_id: str):
        return [it for it in self.st["invoice_items"] if it.school_id == school_id and it.invoice_id == invoice_id]

    def create_batch(self, cur, **kwargs):
        self._bseq += 1
        bid = f"40000000-0000-4000-8000-{self._bseq:012d}"
        row = InvoiceGenerationBatchRow(
            id=bid,
            school_id=kwargs["school_id"],
            academic_year_id=kwargs["academic_year_id"],
            class_id=kwargs.get("class_id"),
            billing_period=kwargs["billing_period"],
            billing_period_id=kwargs.get("billing_period_id"),
            preview_hash=kwargs["preview_hash"],
            preview_payload=kwargs["preview_payload"],
            preview_expires_at=kwargs["preview_expires_at"],
            idempotency_key=None,
            status="PREVIEW",
            generated_count=0,
            skipped_count=0,
            created_by=kwargs["created_by"],
            executed_at=None,
            created_at=datetime(2026, 12, 16, tzinfo=timezone.utc),
        )
        self.st["batches"][bid] = row
        return row


def _make_student(sid: str, school_id: str, code: str, adm_no: str, name: str, adm_date: date) -> StudentRow:
    return StudentRow(
        id=sid, school_id=school_id, student_code=code, admission_no=adm_no, admission_application_id=None,
        first_name=name.split()[0], middle_name=None, last_name=name.split()[-1], full_name=name,
        date_of_birth=date(2016, 4, 10), gender="M", blood_group=None, nationality="IN", category=None,
        religion=None, identification_mark=None, aadhaar_last4=None, mobile="9876543210", email=None,
        previous_school=None, previous_school_address=None, previous_class=None, previous_education_board=None,
        tc_number=None, tc_date=None, pen_number=None, apaar_id=None, admission_type="REGULAR",
        transport_required=False, hostel_required=False, address=None, current_address_line1=None,
        current_address_line2=None, current_village_locality=None, city=None, current_district=None,
        state=None, pincode=None, current_country=None, same_as_current_address=True,
        permanent_address_line1=None, permanent_address_line2=None, permanent_village_locality=None,
        permanent_city=None, permanent_district=None, permanent_state=None, permanent_pincode=None,
        permanent_country=None, admission_date=adm_date, photo_file_id=None, status="ACTIVE",
        lifecycle_effective_date=None, lifecycle_reason=None, is_test=True, created_at=None, updated_at=None,
    )


def _build_state() -> dict[str, Any]:
    now = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
    inv_dec = FeeInvoiceRow(
        id="50000000-0000-4000-8000-000000000001",
        school_id=SCH_A,
        invoice_no="ES5-1002-INV-000001",
        student_id=STU_1,
        student_code="ES5-1002-S-0001",
        student_name="Aarav Sharma",
        academic_year_id=AY_26,
        academic_year_code="2026-27",
        enrollment_id="e-1",
        class_id=CLS_1,
        class_code="CLASS1",
        class_name="Class 1",
        section_name="A",
        billing_period="2026-12",
        billing_period_id=BP_DEC,
        structure_set_id=FSET_1,
        generation_batch_id=None,
        idempotency_key="ik-1",
        pdf_file_id=None,
        issue_date=date(2026, 12, 16),
        due_date=date(2026, 12, 16),
        subtotal_amount=Decimal("2700.00"),
        discount_amount=Decimal("0.00"),
        fine_amount=Decimal("0.00"),
        total_amount=Decimal("2700.00"),
        paid_amount=Decimal("2000.00"),
        adjusted_amount=Decimal("500.00"),
        status="PARTIAL",
        notes=None,
        calculation_policy_snapshot={},
        previous_outstanding_snapshot=Decimal("0.00"),
        created_by=ADMIN_A,
        created_at=now,
        updated_at=now,
        branding_snapshot={},
    )
    inv_prev = FeeInvoiceRow(
        id="50000000-0000-4000-8000-000000000002",
        school_id=SCH_A,
        invoice_no="ES5-1002-INV-000000",
        student_id=STU_1,
        student_code="ES5-1002-S-0001",
        student_name="Aarav Sharma",
        academic_year_id=AY_25,
        academic_year_code="2025-26",
        enrollment_id="e-0",
        class_id=CLS_1,
        class_code="UKG",
        class_name="UKG",
        section_name="A",
        billing_period="2026-03",
        billing_period_id=None,
        structure_set_id=FSET_1,
        generation_batch_id=None,
        idempotency_key="ik-0",
        pdf_file_id=None,
        issue_date=date(2026, 3, 5),
        due_date=date(2026, 3, 15),
        subtotal_amount=Decimal("1000.00"),
        discount_amount=Decimal("0.00"),
        fine_amount=Decimal("0.00"),
        total_amount=Decimal("1000.00"),
        paid_amount=Decimal("1000.00"),
        adjusted_amount=Decimal("0.00"),
        status="PAID",
        notes=None,
        calculation_policy_snapshot={},
        previous_outstanding_snapshot=Decimal("0.00"),
        created_by=ADMIN_A,
        created_at=now,
        updated_at=now,
        branding_snapshot={},
    )
    it_adm = FeeInvoiceItemRow(
        id="60000000-0000-4000-8000-000000000001",
        school_id=SCH_A,
        invoice_id=inv_dec.id,
        fee_head_id=HEAD_ADM,
        fee_head_code="ADMISSION",
        fee_head_name="Admission Fee",
        fee_frequency="ONE_TIME",
        description="Admission Fee",
        quantity=Decimal("1.00"),
        unit_amount=Decimal("1500.00"),
        discount_amount=Decimal("0.00"),
        net_amount=Decimal("1500.00"),
        billing_obligation_key=canonical_obligation_key("ADMISSION" if False else "ONE_TIME", academic_year_code="2026-27", billing_period_code="2026-12", installment_no=None)[0],
        is_one_time_charge=True,
        is_active_charge=True,
        source_structure_id="fs-1",
        source_structure_set_id=FSET_1,
        source_assignment_id=None,
        concession_snapshot={},
        calculation_snapshot={},
    )
    it_tui = FeeInvoiceItemRow(
        id="60000000-0000-4000-8000-000000000002",
        school_id=SCH_A,
        invoice_id=inv_dec.id,
        fee_head_id=HEAD_TUI,
        fee_head_code="TUITION",
        fee_head_name="Monthly Tuition Fee",
        fee_frequency="MONTHLY",
        description="December Tuition",
        quantity=Decimal("1.00"),
        unit_amount=Decimal("1200.00"),
        discount_amount=Decimal("0.00"),
        net_amount=Decimal("1200.00"),
        billing_obligation_key=canonical_obligation_key("MONTHLY", academic_year_code="2026-27", billing_period_code="2026-12", installment_no=None)[0],
        is_one_time_charge=False,
        is_active_charge=True,
        source_structure_id="fs-1",
        source_structure_set_id=FSET_1,
        source_assignment_id=None,
        concession_snapshot={},
        calculation_snapshot={},
    )
    return {
        "sessions": {
            (SCH_A, AY_26): AcademicSessionRow(id=AY_26, school_id=SCH_A, year_code="2026-27", name="2026-27", start_date=date(2026, 4, 1), end_date=date(2027, 3, 31), is_current=True, status="ACTIVE", created_at=now, updated_at=now),
            (SCH_A, AY_25): AcademicSessionRow(id=AY_25, school_id=SCH_A, year_code="2025-26", name="2025-26", start_date=date(2025, 4, 1), end_date=date(2026, 3, 31), is_current=False, status="COMPLETED", created_at=now, updated_at=now),
        },
        "periods": [
            BillingPeriodRow(id=BP_DEC, school_id=SCH_A, academic_year_id=AY_26, academic_year_code="2026-27", period_code="2026-12", name="December 2026", period_type="MONTHLY", start_date=date(2026, 12, 1), end_date=date(2026, 12, 31), due_date=date(2026, 12, 10), is_active=True, created_by=ADMIN_A, created_at=now, updated_at=now),
            BillingPeriodRow(id=BP_JAN, school_id=SCH_A, academic_year_id=AY_26, academic_year_code="2026-27", period_code="2027-01", name="January 2027", period_type="MONTHLY", start_date=date(2027, 1, 1), end_date=date(2027, 1, 31), due_date=date(2027, 1, 10), is_active=True, created_by=ADMIN_A, created_at=now, updated_at=now),
        ],
        "structure_sets": {
            (SCH_A, AY_26, CLS_1): FeeStructureSetRow(
                id=FSET_1, school_id=SCH_A, structure_code="FS_C1", name="Class 1 Set", academic_year_id=AY_26, academic_year_code="2026-27",
                class_id=CLS_1, class_code="CLASS1", class_name="Class 1", version_no=1, previous_revision_id=None, status="FINALIZED",
                effective_from=None, effective_to=None, installment_config=[], notes=None, activated_at=now, activated_by=ADMIN_A,
                finalized_by=ADMIN_A, finalized_at=now, created_by=ADMIN_A, created_at=now, updated_at=now,
            ),
            (SCH_A, AY_26, CLS_2): FeeStructureSetRow(
                id=FSET_2, school_id=SCH_A, structure_code="FS_C2", name="Class 2 Set", academic_year_id=AY_26, academic_year_code="2026-27",
                class_id=CLS_2, class_code="CLASS2", class_name="Class 2", version_no=1, previous_revision_id=None, status="FINALIZED",
                effective_from=None, effective_to=None, installment_config=[], notes=None, activated_at=now, activated_by=ADMIN_A,
                finalized_by=ADMIN_A, finalized_at=now, created_by=ADMIN_A, created_at=now, updated_at=now,
            ),
        },
        "structure_lines": {
            FSET_1: [
                FeeStructureLineRow(id="l-1", school_id=SCH_A, structure_set_id=FSET_1, academic_year_id=AY_26, class_id=CLS_1, fee_head_id=HEAD_ADM, head_code="ADMISSION", head_name="Admission Fee", head_category="ADMISSION", head_frequency="ONE_TIME", amount=Decimal("1500.00"), due_day=None, late_fee_per_day=Decimal("0.00"), is_optional=False, installment_count=None, installment_config=[], effective_from=None, effective_to=None, is_active=True, created_at=now, updated_at=now),
                FeeStructureLineRow(id="l-2", school_id=SCH_A, structure_set_id=FSET_1, academic_year_id=AY_26, class_id=CLS_1, fee_head_id=HEAD_TUI, head_code="TUITION", head_name="Monthly Tuition Fee", head_category="TUITION", head_frequency="MONTHLY", amount=Decimal("1200.00"), due_day=10, late_fee_per_day=Decimal("0.00"), is_optional=False, installment_count=None, installment_config=[], effective_from=None, effective_to=None, is_active=True, created_at=now, updated_at=now),
            ],
            FSET_2: [
                FeeStructureLineRow(id="l-3", school_id=SCH_A, structure_set_id=FSET_2, academic_year_id=AY_26, class_id=CLS_2, fee_head_id=HEAD_TUI, head_code="TUITION", head_name="Monthly Tuition Fee", head_category="TUITION", head_frequency="MONTHLY", amount=Decimal("1400.00"), due_day=10, late_fee_per_day=Decimal("0.00"), is_optional=False, installment_count=None, installment_config=[], effective_from=None, effective_to=None, is_active=True, created_at=now, updated_at=now),
            ],
        },
        "students": {
            STU_1: _make_student(STU_1, SCH_A, "ES5-1002-S-0001", "ADM-001", "Aarav Sharma", date(2026, 5, 1)),
            STU_2: _make_student(STU_2, SCH_A, "ES5-1002-S-0002", "ADM-002", "Dia Verma", date(2026, 5, 1)),
            STU_3: _make_student(STU_3, SCH_A, "ES5-1002-S-0003", "ADM-003", "Kabir Nair", date(2026, 5, 1)),
            STU_4_NO_STRUCT: _make_student(STU_4_NO_STRUCT, SCH_A, "ES5-1002-S-0004", "ADM-004", "Neha Rao", date(2026, 5, 1)),
        },
        "enrollments": [
            (STU_1, "e-1", CLS_1, SEC_1A, "ES5-1002-S-0001", "Aarav Sharma", date(2026, 5, 1), None, AY_26),
            (STU_2, "e-2", CLS_1, SEC_1B, "ES5-1002-S-0002", "Dia Verma", date(2026, 5, 1), None, AY_26),
            (STU_3, "e-3", CLS_2, SEC_2A, "ES5-1002-S-0003", "Kabir Nair", date(2026, 5, 1), None, AY_26),
            (STU_4_NO_STRUCT, "e-4", CLS_NO_STRUCT, SEC_2A, "ES5-1002-S-0004", "Neha Rao", date(2026, 5, 1), None, AY_26),
        ],
        "invoices": [inv_dec, inv_prev],
        "invoice_items": [it_adm, it_tui],
        "inv_student": {inv_dec.id: STU_1, inv_prev.id: STU_1},
        "ledger": [
            {"id": "lg-1", "student_id": STU_1, "academic_year_id": AY_25, "entry_type": "INVOICE_DEBIT", "direction": "DEBIT", "amount": Decimal("1000.00"), "balance_after": Decimal("1000.00"), "reference_type": "INVOICE", "reference_code": "ES5-1002-INV-000000", "description": "Prev session fee", "posted_at": datetime(2026, 3, 5, tzinfo=timezone.utc)},
            {"id": "lg-2", "student_id": STU_1, "academic_year_id": AY_26, "entry_type": "INVOICE_DEBIT", "direction": "DEBIT", "amount": Decimal("2700.00"), "balance_after": Decimal("2700.00"), "reference_type": "INVOICE", "reference_code": "ES5-1002-INV-000001", "description": "Dec 2026 fee", "posted_at": datetime(2026, 12, 16, tzinfo=timezone.utc)},
        ],
        "advance_by_stu": {STU_1: Decimal("0.00")},
        "batches": {},
    }


def _make_app(st: dict[str, Any], *, identity: AuthenticatedERPIdentity):
    app = create_app("testing")
    svc = InvoiceService(
        _DB(st),
        _FakeIDGen(),
        repo=_FakeInvoiceRepo(st),
        policy_repo=_FakePolicyRepo(),
        period_repo=_FakePeriodRepo(st),
        structure_repo=_FakeStructureRepo(st),
        assign_repo=_FakeAssignRepo(),
        concession_repo=_FakeConcRepo(),
        student_repo=_FakeStudentRepo(st),
        session_repo=_FakeSessionRepo(st),
        audit_repo=_FakeAuditRepo(),
        branding_service=_FakeBrandingSvc(),
    )
    app.extensions["invoice_service"] = svc

    class _AuthSvc:
        def verify_active_erp_identity(self, claims):
            return identity

    class _EntRepo:
        def assert_access(self, **kwargs):
            return None

    app.extensions["auth_service"] = _AuthSvc()
    app.extensions["entitlement_service"] = _EntRepo()
    tok, _ = app.extensions["token_service"].issue_access_token(
        user_id=identity.user_id,
        school_id=identity.school_id,
        identity_type=identity.identity_type,
        role=identity.role,
        token_version=identity.token_version,
        session_channel="STANDARD",
    )
    return app, tok


def _id(role: str, school_id: str = SCH_A) -> AuthenticatedERPIdentity:
    return AuthenticatedERPIdentity(
        user_id=ADMIN_A if role == "TEACHER_ADMIN" else CASHIER_A,
        school_id=school_id,
        school_code="ES5-1002",
        identity_type="LEGACY_STAFF",
        role=role,
        user_code=f"{role}-1",
        full_name=f"Actor {role}",
        session_channel="STANDARD",
    )


def test_bulk_preview_all_scopes_section_class_all_students_and_multi_period_dedup():
    st = _build_state()
    app, tok = _make_app(st, identity=_id("TEACHER_ADMIN"))
    c = app.test_client()
    hdr = {"Authorization": f"Bearer {tok}"}

    # 1. Section Wise (CLASS1 Section A -> only STU_1, already billed 2026-12 so skipped; 2027-01 charges ONLY Tuition 1200)
    r_sec = c.post(
        "/api/erp/billing/invoices/bulk-preview",
        headers=hdr,
        json={
            "academic_year_id": AY_26,
            "class_id": CLS_1,
            "section_id": SEC_1A,
            "billing_period": "2027-01",
            "issue_date": "2026-12-16",
            "due_date": "2027-01-10",
        },
    )
    assert r_sec.status_code == 200, r_sec.get_json()
    d_sec = r_sec.get_json()["data"]
    assert d_sec["candidate_count"] == 1
    assert d_sec["candidates"][0]["student_id"] == STU_1
    assert d_sec["candidates"][0]["total_amount"] == "1200.00"  # One-time admission skipped!

    # 2. Class Wise (CLASS1 -> STU_1 & STU_2; STU_1 already has 2026-12 so skipped, STU_2 gets Admission 1500 + Tuition 1200 = 2700)
    r_cls = c.post(
        "/api/erp/billing/invoices/bulk-preview",
        headers=hdr,
        json={
            "academic_year_id": AY_26,
            "class_id": CLS_1,
            "billing_period": "2026-12",
            "issue_date": "2026-12-16",
            "due_date": "2026-12-16",
        },
    )
    assert r_cls.status_code == 200
    d_cls = r_cls.get_json()["data"]
    assert d_cls["candidate_count"] == 1
    assert d_cls["candidates"][0]["student_id"] == STU_2
    assert d_cls["candidates"][0]["total_amount"] == "2700.00"
    assert d_cls["skipped_count"] == 1

    # 3. All Students (all_students=True -> STU_2 (2700), STU_3 (1400), STU_1 skipped already billed, STU_4 skipped NO_ACTIVE_FEE_STRUCTURE)
    r_all = c.post(
        "/api/erp/billing/invoices/bulk-preview",
        headers=hdr,
        json={
            "academic_year_id": AY_26,
            "all_students": True,
            "billing_period": "2026-12",
            "issue_date": "2026-12-16",
            "due_date": "2026-12-16",
        },
    )
    assert r_all.status_code == 200, r_all.get_json()
    d_all = r_all.get_json()["data"]
    assert d_all["candidate_count"] == 2
    by_sid = {x["student_id"]: x for x in d_all["candidates"]}
    assert by_sid[STU_2]["total_amount"] == "2700.00"
    assert by_sid[STU_3]["total_amount"] == "1400.00"
    skip_reasons = {x["student_id"]: x["reason"] for x in d_all["skipped"]}
    assert skip_reasons[STU_1] == "NO_NEW_CHARGES_OR_ALREADY_BILLED"
    assert skip_reasons[STU_4_NO_STRUCT] == "NO_ACTIVE_FEE_STRUCTURE"

    # 4. Strict boolean & missing criteria checks
    r_bad_bool = c.post(
        "/api/erp/billing/invoices/bulk-preview",
        headers=hdr,
        json={"academic_year_id": AY_26, "all_students": "yes", "billing_period": "2026-12", "issue_date": "2026-12-16", "due_date": "2026-12-16"},
    )
    assert r_bad_bool.status_code == 400
    r_no_scope = c.post(
        "/api/erp/billing/invoices/bulk-preview",
        headers=hdr,
        json={"academic_year_id": AY_26, "billing_period": "2026-12", "issue_date": "2026-12-16", "due_date": "2026-12-16"},
    )
    assert r_no_scope.status_code == 400


def test_student_statement_additive_filters_rbac_and_reconciliation():
    st = _build_state()

    # 1. Backward compatibility (TEACHER_ADMIN gets full statement + ledger + new admission metadata)
    app_adm, tok_adm = _make_app(st, identity=_id("TEACHER_ADMIN"))
    c_adm = app_adm.test_client()
    r_def = c_adm.get(f"/api/erp/billing/students/{STU_1}/statement", headers={"Authorization": f"Bearer {tok_adm}"})
    assert r_def.status_code == 200
    d_def = r_def.get_json()["data"]
    assert d_def["student"]["admission_no"] == "ADM-001"
    assert d_def["student"]["admission_date"] == "2026-05-01"
    assert len(d_def["invoices"]) == 2
    assert len(d_def["ledger"]) == 2
    assert d_def["summary"]["total_settled"] == "3500.00"  # 2000 paid + 500 adv (AY_26) + 1000 paid (AY_25)
    assert d_def["summary"]["current_outstanding"] == "200.00"  # 2700 - 2000 - 500

    # 2. All sessions + include_items=true + date filter
    r_flt = c_adm.get(
        f"/api/erp/billing/students/{STU_1}/statement?academic_year_id={AY_26}&from_date=2026-12-01&to_date=2026-12-31&include_items=true",
        headers={"Authorization": f"Bearer {tok_adm}"},
    )
    assert r_flt.status_code == 200
    d_flt = r_flt.get_json()["data"]
    assert len(d_flt["invoices"]) == 1
    assert d_flt["invoices"][0]["invoice_no"] == "ES5-1002-INV-000001"
    assert [it["fee_head_code"] for it in d_flt["invoices"][0]["items"]] == ["ADMISSION", "TUITION"]
    assert d_flt["filtered_summary"]["billed_amount"] == "2700.00"
    assert d_flt["filtered_summary"]["paid_amount"] == "2000.00"
    assert d_flt["filtered_summary"]["adjusted_amount"] == "500.00"
    assert d_flt["filtered_summary"]["settled_amount"] == "2500.00"
    assert d_flt["filtered_summary"]["outstanding_amount"] == "200.00"
    assert len(d_flt["ledger"]) == 1

    # 3. Validation error on reversed date bounds
    r_bad_dt = c_adm.get(
        f"/api/erp/billing/students/{STU_1}/statement?from_date=2026-12-31&to_date=2026-12-01",
        headers={"Authorization": f"Bearer {tok_adm}"},
    )
    assert r_bad_dt.status_code == 400

    # 4. CASHIER gets minimal=True (no ledger, items still work!)
    app_cash, tok_cash = _make_app(st, identity=_id("CASHIER"))
    r_cash = app_cash.test_client().get(
        f"/api/erp/billing/students/{STU_1}/statement?all_sessions=true&include_items=true",
        headers={"Authorization": f"Bearer {tok_cash}"},
    )
    assert r_cash.status_code == 200
    d_cash = r_cash.get_json()["data"]
    assert "ledger" not in d_cash
    assert len(d_cash["invoices"]) == 2

    # 5. Cross-school isolation
    app_b, tok_b = _make_app(st, identity=_id("TEACHER_ADMIN", school_id=SCH_B))
    r_b = app_b.test_client().get(
        f"/api/erp/billing/students/{STU_1}/statement",
        headers={"Authorization": f"Bearer {tok_b}"},
    )
    assert r_b.status_code == 404
