"""Step 14.4G.5 backend verification: ES5-1002-S-0001 admission + tuition billing, one-time protection & dates."""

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
from app.services.invoice_service import InvoiceService

SCH_A = "11111111-1111-4111-8111-111111111111"
ADMIN_A = "33333333-3333-4333-8333-333333333331"
AY_26 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1"
AY_27 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2"
CLS_1 = "cccccccc-cccc-4ccc-8ccc-ccccccccccc1"
CLS_2 = "cccccccc-cccc-4ccc-8ccc-ccccccccccc2"
STU_1 = "55555555-5555-4555-8555-555555555501"
ENR_1 = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeee1"
ENR_2 = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeee2"
HEAD_ADM = "hhhhhhhh-hhhh-4hhh-8hhh-hhhhhhhhhhh1"
HEAD_ADM_2 = "hhhhhhhh-hhhh-4hhh-8hhh-hhhhhhhhhhh2"
HEAD_TUI = "hhhhhhhh-hhhh-4hhh-8hhh-hhhhhhhhhhh3"
FSET_1 = "ffffffff-ffff-4fff-8fff-fffffffffff1"
FSET_2 = "ffffffff-ffff-4fff-8fff-fffffffffff2"
BP_DEC_26 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1"
BP_JAN_27 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb2"
BP_APR_27 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb3"


class _ScenarioCursor:
    def __init__(self, state: dict[str, Any]) -> None:
        self.state = state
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

        if "FROM fee_invoice_items fii" in norm:
            # Return active invoice items across all sessions with fee_heads.category
            head_cats = {HEAD_ADM: "ADMISSION", HEAD_ADM_2: "ADMISSION", HEAD_TUI: "TUITION"}
            self._all = [
                (it.fee_head_id if False else self.state["invoice_student_by_inv"][it.invoice_id], it.fee_head_id, it.billing_obligation_key, it.is_one_time_charge, head_cats.get(it.fee_head_id, "TUITION"))
                for it in self.state["invoice_items"]
                if it.is_active_charge and self.state["invoice_student_by_inv"][it.invoice_id] in params[1]
            ]
        elif "FROM student_enrollments se" in norm and "se.student_id = %s" in norm:
            sid, ay_id = params[1], params[2]
            enr = self.state["enrollments"].get((sid, ay_id))
            self._one = enr
        elif "FROM student_enrollments se" in norm and "ANY(%s::uuid[])" in norm:
            sids, ay_id = params[1], params[2]
            self._all = [self.state["enrollments"][(sid, ay_id)] for sid in sids if (sid, ay_id) in self.state["enrollments"]]

    def fetchone(self):
        return self._one

    def fetchall(self):
        return list(self._all)


class _ScenarioDB:
    def __init__(self, state: dict[str, Any]) -> None:
        self.state = state

    @contextmanager
    def transaction(self):
        st = self.state

        class _Conn:
            def cursor(self):
                return _ScenarioCursor(st)

        yield _Conn()

    @contextmanager
    def connection(self):
        with self.transaction() as c:
            yield c


class _StubInvRepo:
    def __init__(self, st: dict[str, Any]) -> None:
        self.st = st

    def get_student_account_summary(self, cur, *, school_id, student_id, current_year_id):
        prev = Decimal("0.00")
        for inv in self.st["invoices"]:
            if inv.student_id == student_id and inv.academic_year_id != current_year_id and inv.status != "VOID":
                prev += inv.total_amount - inv.paid_amount - inv.adjusted_amount
        return {
            "current_demand": Decimal("0.00"),
            "total_collected": Decimal("0.00"),
            "current_outstanding": Decimal("0.00"),
            "previous_outstanding": prev,
            "total_outstanding": prev,
            "advance_credit": self.st.get("advance_credit", Decimal("0.00")),
            "net_account_balance": prev - self.st.get("advance_credit", Decimal("0.00")),
        }

    def create_batch(self, cur, **kw):
        b = InvoiceGenerationBatchRow(
            id=f"99999999-0000-4000-8000-{len(self.st['batches']) + 1:012d}",
            school_id=kw["school_id"],
            academic_year_id=kw["academic_year_id"],
            class_id=kw["class_id"],
            billing_period=kw["billing_period"],
            billing_period_id=kw["billing_period_id"],
            preview_hash=kw["preview_hash"],
            preview_payload=kw["preview_payload"],
            preview_expires_at=kw["preview_expires_at"],
            idempotency_key=None,
            status="PREVIEWED",
            generated_count=0,
            skipped_count=0,
            created_by=kw["created_by"],
            executed_at=None,
            created_at=datetime.now(timezone.utc),
        )
        self.st["batches"][b.id] = b
        return b

    def get_batch_by_id(self, cur, school_id, batch_id, *, for_update=False):
        b = self.st["batches"].get(batch_id)
        return b if b and b.school_id == school_id else None

    def get_batch_by_idempotency(self, cur, school_id, idem):
        for b in self.st["batches"].values():
            if b.school_id == school_id and b.idempotency_key == idem:
                return b
        return None

    def complete_batch(self, cur, **kw):
        b = self.st["batches"][kw["batch_id"]]
        done = InvoiceGenerationBatchRow(
            **{**b.__dict__, "status": kw["status"], "idempotency_key": kw["idempotency_key"], "generated_count": kw["generated_count"], "skipped_count": kw["skipped_count"]}
        )
        self.st["batches"][b.id] = done
        return done

    def create_invoice(self, cur, **kw):
        inv = FeeInvoiceRow(
            id=f"88888888-0000-4000-8000-{len(self.st['invoices']) + 1:012d}",
            school_id=kw["school_id"],
            invoice_no=kw["invoice_no"],
            student_id=kw["student_id"],
            student_code="ES5-1002-S-0001",
            student_name="Aarav Sharma",
            academic_year_id=kw["academic_year_id"],
            academic_year_code=self.st["sessions"][kw["academic_year_id"]].year_code,
            enrollment_id=kw["enrollment_id"],
            class_id=CLS_1,
            class_code="CLASS1",
            class_name="CLASS1",
            section_name="A",
            billing_period=kw["billing_period"],
            billing_period_id=kw["billing_period_id"],
            structure_set_id=kw["structure_set_id"],
            generation_batch_id=kw["generation_batch_id"],
            idempotency_key=kw["idempotency_key"],
            pdf_file_id=None,
            issue_date=kw["issue_date"],
            due_date=kw["due_date"],
            subtotal_amount=kw["subtotal_amount"],
            discount_amount=kw["discount_amount"],
            fine_amount=kw["fine_amount"],
            total_amount=kw["total_amount"],
            paid_amount=Decimal("0.00"),
            adjusted_amount=Decimal("0.00"),
            status=kw["status"],
            notes=kw["notes"],
            calculation_policy_snapshot=kw["calculation_policy_snapshot"],
            previous_outstanding_snapshot=kw["previous_outstanding_snapshot"],
            created_by=kw["created_by"],
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
            branding_snapshot=kw["branding_snapshot"],
        )
        self.st["invoices"].append(inv)
        self.st["invoice_student_by_inv"][inv.id] = inv.student_id
        return inv

    def insert_invoice_item(self, cur, **kw):
        it = FeeInvoiceItemRow(
            id=f"77777777-0000-4000-8000-{len(self.st['invoice_items']) + 1:012d}",
            school_id=kw["school_id"],
            invoice_id=kw["invoice_id"],
            fee_head_id=kw["fee_head_id"],
            fee_head_code=kw["fee_head_code"],
            fee_head_name=kw["fee_head_name"],
            fee_frequency=kw["fee_frequency"],
            description=kw["description"],
            quantity=kw["quantity"],
            unit_amount=kw["unit_amount"],
            discount_amount=kw["discount_amount"],
            net_amount=kw["net_amount"],
            billing_obligation_key=kw["billing_obligation_key"],
            is_one_time_charge=kw["is_one_time_charge"],
            is_active_charge=True,
            source_structure_id=kw["source_structure_id"],
            source_structure_set_id=kw["source_structure_set_id"],
            source_assignment_id=kw["source_assignment_id"],
            concession_snapshot=kw["concession_snapshot"],
            calculation_snapshot=kw["calculation_snapshot"],
        )
        self.st["invoice_items"].append(it)
        return it

    def append_ledger_entry(self, cur, **kw):
        return Decimal("0.00")


class _StubPolicyRepo:
    def __init__(self, st: dict[str, Any]) -> None:
        self.st = st

    def get_by_school(self, cur, school_id):
        return self.st["policy"]


class _StubPeriodRepo:
    def __init__(self, st: dict[str, Any]) -> None:
        self.st = st

    def get_by_id(self, cur, school_id, pid):
        return self.st["periods"].get(pid)

    def get_by_code(self, cur, school_id, ay_id, pcode):
        for p in self.st["periods"].values():
            if p.academic_year_id == ay_id and p.period_code.upper() == pcode.upper():
                return p
        return None


class _StubStructureRepo:
    def __init__(self, st: dict[str, Any]) -> None:
        self.st = st

    def get_live_set_for_class_year(self, cur, school_id, ay_id, cls_id, *, as_of_date=None):
        return self.st["sets"].get((ay_id, cls_id))

    def list_lines_for_set(self, cur, school_id, set_id):
        return self.st["lines"].get(set_id, [])


class _StubAssignRepo:
    def list_active_for_billing(self, cur, **kw):
        return {}


class _StubConcRepo:
    def list_approved_for_billing(self, cur, **kw):
        return {}


class _StubSessionRepo:
    def __init__(self, st: dict[str, Any]) -> None:
        self.st = st

    def get_by_id(self, cur, school_id, ay_id):
        return self.st["sessions"].get(ay_id)


class _StubIdGen:
    def __init__(self) -> None:
        self.n = 0

    def next_id(self, cur, school_id, entity_type, require_active_school=True):
        self.n += 1

        class _R:
            business_id = f"ES5-1002-INV-{self.n:06d}"

        return _R()


class _StubBranding:
    def build_invoice_snapshot_in_cursor(self, cur, school_id):
        return {"school_name": "ES5 Model School"}


class _AllowEnt:
    def assert_access(self, **kwargs):
        return None


class _StubAudit:
    def insert_erp_audit(self, cur, **kwargs):
        return None


def _build_scenario_app(*, mid_session_policy: str = "FULL_PERIOD"):
    st: dict[str, Any] = {
        "policy": BillingPolicyRow(
            id="pol-1",
            school_id=SCH_A,
            mid_session_policy=mid_session_policy,
            allow_discount_stacking=False,
            discount_stacking_mode="HIGHEST_ONLY",
            rounding_mode="HALF_UP",
            allow_fine_compounding=False,
            max_total_discount_percent=Decimal("100.00"),
            default_grace_days=0,
            updated_by=ADMIN_A,
            created_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
            updated_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        ),
        "sessions": {
            AY_26: AcademicSessionRow(
                id=AY_26, school_id=SCH_A, year_code="2026-27", name="2026-27",
                start_date=date(2026, 4, 1), end_date=date(2027, 3, 31),
                is_current=True, status="ACTIVE", created_at=None, updated_at=None,
            ),
            AY_27: AcademicSessionRow(
                id=AY_27, school_id=SCH_A, year_code="2027-28", name="2027-28",
                start_date=date(2027, 4, 1), end_date=date(2028, 3, 31),
                is_current=False, status="ACTIVE", created_at=None, updated_at=None,
            ),
        },
        "periods": {
            BP_DEC_26: BillingPeriodRow(
                id=BP_DEC_26, school_id=SCH_A, academic_year_id=AY_26, academic_year_code="2026-27",
                period_code="2026-12", name="December 2026", period_type="MONTHLY",
                start_date=date(2026, 12, 1), end_date=date(2026, 12, 31), due_date=date(2026, 12, 10),
                is_active=True, created_by=ADMIN_A, created_at=None, updated_at=None,
            ),
            BP_JAN_27: BillingPeriodRow(
                id=BP_JAN_27, school_id=SCH_A, academic_year_id=AY_26, academic_year_code="2026-27",
                period_code="2027-01", name="January 2027", period_type="MONTHLY",
                start_date=date(2027, 1, 1), end_date=date(2027, 1, 31), due_date=date(2027, 1, 10),
                is_active=True, created_by=ADMIN_A, created_at=None, updated_at=None,
            ),
            BP_APR_27: BillingPeriodRow(
                id=BP_APR_27, school_id=SCH_A, academic_year_id=AY_27, academic_year_code="2027-28",
                period_code="2027-04", name="April 2027", period_type="MONTHLY",
                start_date=date(2027, 4, 1), end_date=date(2027, 4, 30), due_date=date(2027, 4, 10),
                is_active=True, created_by=ADMIN_A, created_at=None, updated_at=None,
            ),
        },
        "sets": {
            (AY_26, CLS_1): FeeStructureSetRow(
                id=FSET_1, school_id=SCH_A, structure_code="FS_CLASS1_202627", name="Class 1 Fees",
                academic_year_id=AY_26, academic_year_code="2026-27", class_id=CLS_1,
                class_code="CLASS1", class_name="CLASS1", version_no=1, previous_revision_id=None,
                status="FINALIZED", effective_from=None, effective_to=None, installment_config=[],
                notes=None, activated_at=None, activated_by=None, finalized_at=None, finalized_by=None,
                created_by=ADMIN_A, created_at=None, updated_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
            ),
            (AY_27, CLS_2): FeeStructureSetRow(
                id=FSET_2, school_id=SCH_A, structure_code="FS_CLASS2_202728", name="Class 2 Fees",
                academic_year_id=AY_27, academic_year_code="2027-28", class_id=CLS_2,
                class_code="CLASS2", class_name="CLASS2", version_no=1, previous_revision_id=None,
                status="FINALIZED", effective_from=None, effective_to=None, installment_config=[],
                notes=None, activated_at=None, activated_by=None, finalized_at=None, finalized_by=None,
                created_by=ADMIN_A, created_at=None, updated_at=datetime(2027, 4, 1, tzinfo=timezone.utc),
            ),
        },
        "lines": {
            FSET_1: [
                FeeStructureLineRow(
                    id="ln-adm", school_id=SCH_A, structure_set_id=FSET_1, academic_year_id=AY_26, class_id=CLS_1,
                    fee_head_id=HEAD_ADM, head_code="ADMISSION", head_name="Admission Fee", head_category="ADMISSION",
                    head_frequency="ONE_TIME", amount=Decimal("1500.00"), due_day=None,
                    late_fee_per_day=Decimal("0.00"), is_optional=False, installment_count=None,
                    installment_config=[], effective_from=None, effective_to=None, is_active=True,
                    created_at=None, updated_at=None,
                ),
                FeeStructureLineRow(
                    id="ln-tui", school_id=SCH_A, structure_set_id=FSET_1, academic_year_id=AY_26, class_id=CLS_1,
                    fee_head_id=HEAD_TUI, head_code="TUITION", head_name="Monthly Tuition Fee", head_category="TUITION",
                    head_frequency="MONTHLY", amount=Decimal("1200.00"), due_day=10,
                    late_fee_per_day=Decimal("0.00"), is_optional=False, installment_count=None,
                    installment_config=[], effective_from=None, effective_to=None, is_active=True,
                    created_at=None, updated_at=None,
                ),
            ],
            FSET_2: [
                # Second class even has a distinct Admission Fee head ID + regular Tuition
                FeeStructureLineRow(
                    id="ln-adm-2", school_id=SCH_A, structure_set_id=FSET_2, academic_year_id=AY_27, class_id=CLS_2,
                    fee_head_id=HEAD_ADM_2, head_code="ADMISSION_NEW", head_name="Admission Fee", head_category="ADMISSION",
                    head_frequency="ONE_TIME", amount=Decimal("1800.00"), due_day=None,
                    late_fee_per_day=Decimal("0.00"), is_optional=False, installment_count=None,
                    installment_config=[], effective_from=None, effective_to=None, is_active=True,
                    created_at=None, updated_at=None,
                ),
                FeeStructureLineRow(
                    id="ln-tui-2", school_id=SCH_A, structure_set_id=FSET_2, academic_year_id=AY_27, class_id=CLS_2,
                    fee_head_id=HEAD_TUI, head_code="TUITION", head_name="Monthly Tuition Fee", head_category="TUITION",
                    head_frequency="MONTHLY", amount=Decimal("1400.00"), due_day=10,
                    late_fee_per_day=Decimal("0.00"), is_optional=False, installment_count=None,
                    installment_config=[], effective_from=None, effective_to=None, is_active=True,
                    created_at=None, updated_at=None,
                ),
            ],
        },
        "enrollments": {
            # Newly admitted ES5-1002-S-0001 on 2026-12-12 in CLASS1 (not promoted)
            (STU_1, AY_26): (STU_1, ENR_1, CLS_1, "ES5-1002-S-0001", "Aarav Sharma", date(2026, 12, 12), None),
            # Promoted in 2027-28 to CLASS2
            (STU_1, AY_27): (STU_1, ENR_2, CLS_2, "ES5-1002-S-0001", "Aarav Sharma", date(2027, 4, 1), ENR_1),
        },
        "advance_credit": Decimal("500.00"),
        "batches": {},
        "invoices": [],
        "invoice_items": [],
        "invoice_student_by_inv": {},
    }

    app = create_app("testing")
    fake_db = _ScenarioDB(st)
    inv_svc = InvoiceService(
        db=fake_db,
        id_generator=_StubIdGen(),
        repo=_StubInvRepo(st),
        policy_repo=_StubPolicyRepo(st),
        period_repo=_StubPeriodRepo(st),
        structure_repo=_StubStructureRepo(st),
        assign_repo=_StubAssignRepo(),
        concession_repo=_StubConcRepo(),
        session_repo=_StubSessionRepo(st),
        audit_repo=_StubAudit(),
        branding_service=_StubBranding(),
    )
    ident = AuthenticatedERPIdentity(
        user_id=ADMIN_A,
        school_id=SCH_A,
        school_code="ES5-1002",
        identity_type="LEGACY_STAFF",
        role="TEACHER_ADMIN",
        user_code="ADM-1",
        full_name="School Admin",
        session_channel="STANDARD",
    )
    tok, _ = app.extensions["token_service"].issue_access_token(
        user_id=ident.user_id,
        school_id=ident.school_id,
        identity_type=ident.identity_type,
        role=ident.role,
        token_version=ident.token_version,
        session_channel="STANDARD",
    )

    class _Auth:
        def verify_active_erp_identity(self, claims):
            return ident

    app.extensions["auth_service"] = _Auth()
    app.extensions["entitlement_service"] = _AllowEnt()
    app.extensions["invoice_service"] = inv_svc
    return app, tok, st


def test_es5_1002_s0001_admission_plus_december_tuition_equals_2700_and_prevents_duplicates():
    app, tok, st = _build_scenario_app(mid_session_policy="FULL_PERIOD")
    c = app.test_client()
    hdrs = {"Authorization": f"Bearer {tok}"}

    # 1. Invalid due_date < issue_date stays strictly enforced (no silent bypass)
    r_bad_date = c.post(
        "/api/erp/billing/invoices/preview",
        headers=hdrs,
        json={
            "student_id": STU_1,
            "academic_year_id": AY_26,
            "billing_period_id": BP_DEC_26,
            "billing_period": "2026-12",
            "issue_date": "2026-12-16",
            "due_date": "2026-12-10",
        },
    )
    assert r_bad_date.status_code == 400
    assert "due_date cannot precede issue_date" in r_bad_date.get_json()["error"]["message"]

    # 2. Honest issue_date=2026-12-16 & due_date=2026-12-16 computes Admission (1500) + Tuition (1200) = 2700
    r_prev = c.post(
        "/api/erp/billing/invoices/preview",
        headers=hdrs,
        json={
            "student_id": STU_1,
            "academic_year_id": AY_26,
            "billing_period_id": BP_DEC_26,
            "billing_period": "2026-12",
            "issue_date": "2026-12-16",
            "due_date": "2026-12-16",
        },
    )
    assert r_prev.status_code == 200
    d = r_prev.get_json()["data"]
    assert d["candidate_count"] == 1
    cand = d["candidates"][0]
    assert cand["student_code"] == "ES5-1002-S-0001"
    assert cand["academic_year_code"] == "2026-27"
    assert cand["class_code"] == "CLASS1"
    assert cand["total_amount"] == "2700.00"
    assert cand["available_advance"] == "500.00"
    assert [(it["fee_head_code"], it["net_amount"]) for it in cand["items"]] == [
        ("ADMISSION", "1500.00"),
        ("TUITION", "1200.00"),
    ]

    # 3. Execute generation creates 1 invoice for 2700.00 cleanly (advance 500 stays untouched for separate utilization)
    r_gen = c.post(
        "/api/erp/billing/invoices/generate",
        headers=hdrs,
        json={"preview_id": d["preview_id"], "preview_hash": d["preview_hash"], "idempotency_key": "idem-dec-1"},
    )
    assert r_gen.status_code == 201
    assert r_gen.get_json()["data"]["invoices"][0]["total_amount"] == "2700.00"

    # 4. Same December period re-previewed -> 0 candidates (no duplicate charges)
    r_dup = c.post(
        "/api/erp/billing/invoices/preview",
        headers=hdrs,
        json={
            "student_id": STU_1,
            "academic_year_id": AY_26,
            "billing_period_id": BP_DEC_26,
            "billing_period": "2026-12",
            "issue_date": "2026-12-16",
            "due_date": "2026-12-16",
        },
    )
    assert r_dup.status_code == 200
    assert r_dup.get_json()["data"]["candidate_count"] == 0
    assert r_dup.get_json()["data"]["skipped"][0]["reason"] == "NO_NEW_CHARGES_OR_ALREADY_BILLED"

    # 5. Next month (2027-01) -> Tuition 1200.00 only (ONE_TIME Admission NOT charged again!)
    r_jan = c.post(
        "/api/erp/billing/invoices/preview",
        headers=hdrs,
        json={
            "student_id": STU_1,
            "academic_year_id": AY_26,
            "billing_period_id": BP_JAN_27,
            "billing_period": "2027-01",
            "issue_date": "2027-01-05",
            "due_date": "2027-01-10",
        },
    )
    assert r_jan.status_code == 200
    jan_cand = r_jan.get_json()["data"]["candidates"][0]
    assert jan_cand["total_amount"] == "1200.00"
    assert [it["fee_head_code"] for it in jan_cand["items"]] == ["TUITION"]

    # 6. Promoted student in next session (2027-28, CLASS2 with a new ADMISSION head) -> Admission NOT charged again!
    r_prom = c.post(
        "/api/erp/billing/invoices/preview",
        headers=hdrs,
        json={
            "student_id": STU_1,
            "academic_year_id": AY_27,
            "billing_period_id": BP_APR_27,
            "billing_period": "2027-04",
            "issue_date": "2027-04-05",
            "due_date": "2027-04-10",
        },
    )
    assert r_prom.status_code == 200
    prom_cand = r_prom.get_json()["data"]["candidates"][0]
    assert prom_cand["total_amount"] == "1400.00"
    assert [it["fee_head_code"] for it in prom_cand["items"]] == ["TUITION"]


def test_one_time_admission_fee_never_prorated_under_prorate_by_days():
    app, tok, _ = _build_scenario_app(mid_session_policy="PRORATE_BY_DAYS")
    c = app.test_client()
    r = c.post(
        "/api/erp/billing/invoices/preview",
        headers={"Authorization": f"Bearer {tok}"},
        json={
            "student_id": STU_1,
            "academic_year_id": AY_26,
            "billing_period_id": BP_DEC_26,
            "billing_period": "2026-12",
            "issue_date": "2026-12-16",
            "due_date": "2026-12-16",
        },
    )
    assert r.status_code == 200
    items = {it["fee_head_code"]: it["net_amount"] for it in r.get_json()["data"]["candidates"][0]["items"]}
    # ADMISSION must remain full 1500.00 even when TUITION is prorated from enrolled_date 2026-12-12
    assert items["ADMISSION"] == "1500.00"
    assert Decimal(items["TUITION"]) < Decimal("1200.00")
