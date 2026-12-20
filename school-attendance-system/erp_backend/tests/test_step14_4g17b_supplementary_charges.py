"""Step 14.4G.17B offline backend tests: Student-specific supplementary charges & security contracts."""

from __future__ import annotations

import os
import sys
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
BACKEND_DIR = os.path.join(ROOT_DIR, "erp_backend")
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app import create_app
from app.auth.permissions import ROLE_PERMISSIONS
from app.legacy.identity_provider import VerifiedLegacyIdentity
from app.repositories.academic_session_repository import AcademicSessionRow
from app.repositories.enrollment_repository import EnrollmentRow
from app.repositories.fee_config_repository import BillingPeriodRow, FeeHeadRow
from app.repositories.invoice_repository import (
    FeeInvoiceItemRow,
    FeeInvoiceRow,
    InvoiceGenerationBatchRow,
)
from app.repositories.student_repository import StudentRow
from app.services.billing_math import (
    canonical_obligation_key,
    canonical_supplementary_obligation_key,
    to_money,
)
from app.services.invoice_service import InvoiceService
from app.utils.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)

SCH_A = "11111111-1111-4111-8111-111111111111"
SCH_B = "99999999-9999-4999-8999-999999999999"
ACTOR_ADMIN = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1"
ACTOR_CASHIER = "cccccccc-cccc-4ccc-8ccc-ccccccccccc1"
STU_DEEPAK = "22222222-2222-4222-8222-222222222221"
STU_SIB = "22222222-2222-4222-8222-222222222222"
AY_OPEN = "44444444-4444-4444-8444-444444444401"
AY_CLOSED = "44444444-4444-4444-8444-444444444400"
BP_DEC = "55555555-5555-4555-8555-555555555512"
BP_CLOSED = "55555555-5555-4555-8555-555555555500"
CLASS_1 = "66666666-6666-4666-8666-666666666601"
ENR_DEEPAK = "77777777-7777-4777-8777-777777777701"
ENR_DEEPAK_CLOSED = "77777777-7777-4777-8777-777777777700"
FH_ACTIVITY = "88888888-8888-4888-8888-888888888801"
FH_PICNIC = "88888888-8888-4888-8888-888888888802"
FH_INACTIVE = "88888888-8888-4888-8888-888888888803"
FH_ADMISSION = "88888888-8888-4888-8888-888888888804"
FH_TUITION = "88888888-8888-4888-8888-888888888805"


class _FakeCur:
    def __init__(self, state: "_FakeStore") -> None:
        self._state = state
        self._one: Any = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        q = " ".join(sql.split())
        if "FROM students WHERE school_id" in q:
            sch_id, sid = params[0], params[1]
            stu = self._state.students.get((sch_id, sid))
            self._one = (stu.id,) if stu else None
        elif "FROM payment_allocations" in q:
            inv_id = params[1]
            self._one = (inv_id in self._state.allocated_invoice_ids,)
        else:
            self._one = None

    def fetchone(self):
        return self._one


class _FakeConn:
    def __init__(self, state: "_FakeStore") -> None:
        self._state = state

    def cursor(self):
        return _FakeCur(self._state)


class _FakeDb:
    def __init__(self, state: "_FakeStore") -> None:
        self._state = state

    @contextmanager
    def transaction(self):
        yield _FakeConn(self._state)

    @contextmanager
    def connection(self):
        yield _FakeConn(self._state)


class _FakeStore:
    def __init__(self) -> None:
        now = datetime(2026, 12, 19, 10, 0, tzinfo=timezone.utc)
        self.students: dict[tuple[str, str], StudentRow] = {
            (SCH_A, STU_DEEPAK): StudentRow(
                id=STU_DEEPAK, school_id=SCH_A, student_code="ES5-1002-S-0001", admission_no="ADM-001",
                admission_application_id=None, first_name="Deepak", middle_name=None, last_name="Kumar",
                full_name="Deepak Kumar", date_of_birth=date(2015, 5, 1), gender="MALE", blood_group="O+",
                nationality="Indian", category="GEN", religion=None, identification_mark=None, aadhaar_last4=None,
                mobile="9876543210", email=None, previous_school=None, previous_school_address=None,
                previous_class=None, previous_education_board=None, tc_number=None, tc_date=None,
                pen_number=None, apaar_id=None, admission_type="NEW", transport_required=False,
                hostel_required=False, address=None, current_address_line1=None, current_address_line2=None,
                current_village_locality=None, city=None, current_district=None, state=None, pincode=None,
                permanent_address_line1=None, permanent_address_line2=None,
                permanent_village_locality=None, permanent_city=None, permanent_district=None,
                permanent_state=None, permanent_pincode=None, permanent_country=None,
                current_country=None, same_as_current_address=True,
                status="ACTIVE", lifecycle_effective_date=None, lifecycle_reason=None,
                is_test=False, admission_date=date(2026, 4, 1), photo_file_id=None,
                created_at=now, updated_at=now,
            ),
        }
        self.sessions: dict[tuple[str, str], AcademicSessionRow] = {
            (SCH_A, AY_OPEN): AcademicSessionRow(
                id=AY_OPEN, school_id=SCH_A, year_code="2026-27", name="2026-27",
                start_date=date(2026, 4, 1), end_date=date(2027, 3, 31),
                status="ACTIVE", is_current=True, created_at=now, updated_at=now,
            ),
            (SCH_A, AY_CLOSED): AcademicSessionRow(
                id=AY_CLOSED, school_id=SCH_A, year_code="2025-26", name="2025-26",
                start_date=date(2025, 4, 1), end_date=date(2026, 3, 31),
                status="CLOSED", is_current=False, created_at=now, updated_at=now,
            ),
        }
        self.enrollments: dict[tuple[str, str, str], EnrollmentRow] = {
            (SCH_A, STU_DEEPAK, AY_OPEN): EnrollmentRow(
                id=ENR_DEEPAK, school_id=SCH_A, student_id=STU_DEEPAK, student_code="ES5-1002-S-0001",
                admission_no="ADM-001", student_name="Deepak Kumar", student_status="ACTIVE",
                academic_year_id=AY_OPEN, academic_year_code="2026-27", academic_year_status="ACTIVE",
                academic_year_start_date=date(2026, 4, 1), academic_year_is_current=True,
                class_id=CLASS_1, class_code="CLASS1", class_name="Class 1", class_is_terminal=False,
                class_next_id=None, section_id=None, section_name="A", section_capacity=40,
                roll_no="1", enrollment_status="ACTIVE", enrolled_date=date(2026, 4, 1),
                promoted_from_enrollment_id=None, promotion_decision=None, promotion_remarks=None,
                promoted_by=None, promoted_at=None, decision_updated_at=None, created_at=now, updated_at=now,
            ),
            (SCH_A, STU_DEEPAK, AY_CLOSED): EnrollmentRow(
                id=ENR_DEEPAK_CLOSED, school_id=SCH_A, student_id=STU_DEEPAK, student_code="ES5-1002-S-0001",
                admission_no="ADM-001", student_name="Deepak Kumar", student_status="ACTIVE",
                academic_year_id=AY_CLOSED, academic_year_code="2025-26", academic_year_status="CLOSED",
                academic_year_start_date=date(2025, 4, 1), academic_year_is_current=False,
                class_id=CLASS_1, class_code="CLASS1", class_name="Class 1", class_is_terminal=False,
                class_next_id=None, section_id=None, section_name="A", section_capacity=40,
                roll_no="1", enrollment_status="ACTIVE", enrolled_date=date(2025, 4, 1),
                promoted_from_enrollment_id=None, promotion_decision=None, promotion_remarks=None,
                promoted_by=None, promoted_at=None, decision_updated_at=None, created_at=now, updated_at=now,
            ),
        }
        self.periods: dict[tuple[str, str], BillingPeriodRow] = {
            (SCH_A, BP_DEC): BillingPeriodRow(
                id=BP_DEC, school_id=SCH_A, academic_year_id=AY_OPEN, academic_year_code="2026-27",
                period_code="2026-12", name="December 2026", period_type="MONTHLY",
                start_date=date(2026, 12, 1), end_date=date(2026, 12, 31), due_date=date(2026, 12, 10),
                is_active=True, created_by=ACTOR_ADMIN, created_at=now, updated_at=now,
            ),
            (SCH_A, BP_CLOSED): BillingPeriodRow(
                id=BP_CLOSED, school_id=SCH_A, academic_year_id=AY_CLOSED, academic_year_code="2025-26",
                period_code="2025-12", name="December 2025", period_type="MONTHLY",
                start_date=date(2025, 12, 1), end_date=date(2025, 12, 31), due_date=date(2025, 12, 10),
                is_active=True, created_by=ACTOR_ADMIN, created_at=now, updated_at=now,
            ),
        }
        self.fee_heads: dict[tuple[str, str], FeeHeadRow] = {
            (SCH_A, FH_ACTIVITY): FeeHeadRow(
                id=FH_ACTIVITY, school_id=SCH_A, head_code="ACTIVITY", name="Activity Fee",
                category="OTHER", frequency="CUSTOM", is_optional=True, is_active=True,
                description="Student activity", created_at=now, updated_at=now,
            ),
            (SCH_A, FH_PICNIC): FeeHeadRow(
                id=FH_PICNIC, school_id=SCH_A, head_code="PICNIC", name="Picnic Charge",
                category="SPORTS", frequency="ONE_TIME", is_optional=True, is_active=True,
                description="Picnic/excursion", created_at=now, updated_at=now,
            ),
            (SCH_A, FH_INACTIVE): FeeHeadRow(
                id=FH_INACTIVE, school_id=SCH_A, head_code="OLD_MISC", name="Old Misc Fee",
                category="OTHER", frequency="CUSTOM", is_optional=True, is_active=False,
                description="Inactive head", created_at=now, updated_at=now,
            ),
            (SCH_A, FH_ADMISSION): FeeHeadRow(
                id=FH_ADMISSION, school_id=SCH_A, head_code="ADM_FEE", name="Admission Fee",
                category="ADMISSION", frequency="ONE_TIME", is_optional=False, is_active=True,
                description="Admission", created_at=now, updated_at=now,
            ),
        }
        self.batches: dict[str, InvoiceGenerationBatchRow] = {}
        self.invoices: dict[str, FeeInvoiceRow] = {}
        self.items: dict[str, list[FeeInvoiceItemRow]] = {}
        self.allocated_invoice_ids: set[str] = set()
        self.active_obl_index: set[tuple[str, str, str, str]] = set()
        self.ledger: list[dict[str, Any]] = []
        self.audits: list[dict[str, Any]] = []
        self._inv_seq = 0

    def seed_tuition_invoice(self, *, total: str = "1200.00", paid: str = "0.00", status: str = "ISSUED") -> str:
        self._inv_seq += 1
        inv_id = f"10000000-0000-4000-8000-{self._inv_seq:012d}"
        tot = Decimal(total)
        pd = Decimal(paid)
        inv = FeeInvoiceRow(
            id=inv_id, school_id=SCH_A, invoice_no=f"ES5-1002-INV-{self._inv_seq:06d}",
            student_id=STU_DEEPAK, student_code="ES5-1002-S-0001", student_name="Deepak Kumar",
            academic_year_id=AY_OPEN, academic_year_code="2026-27", enrollment_id=ENR_DEEPAK,
            class_id=CLASS_1, class_code="CLASS1", class_name="Class 1", section_name="A",
            billing_period="2026-12", billing_period_id=BP_DEC, structure_set_id=str(uuid.uuid4()),
            generation_batch_id=str(uuid.uuid4()), idempotency_key=f"seed:{self._inv_seq}",
            pdf_file_id=None, issue_date=date(2026, 12, 1), due_date=date(2026, 12, 10),
            subtotal_amount=tot, discount_amount=Decimal("0.00"), fine_amount=Decimal("0.00"),
            total_amount=tot, paid_amount=pd, adjusted_amount=Decimal("0.00"),
            status=status, notes="Regular monthly tuition", calculation_policy_snapshot={},
            previous_outstanding_snapshot=Decimal("0.00"), created_by=ACTOR_ADMIN,
            created_at=datetime(2026, 12, 1, tzinfo=timezone.utc), updated_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
            billing_period_name="December 2026", billing_period_type="MONTHLY",
            billing_period_start_date=date(2026, 12, 1), billing_period_end_date=date(2026, 12, 31),
        )
        self.invoices[inv_id] = inv
        obl_key, _ = canonical_obligation_key("MONTHLY", academic_year_code="2026-27", billing_period_code="2026-12")
        self.active_obl_index.add((SCH_A, STU_DEEPAK, obl_key, FH_TUITION))
        self.items[inv_id] = [
            FeeInvoiceItemRow(
                id=str(uuid.uuid4()), school_id=SCH_A, invoice_id=inv_id, fee_head_id=FH_TUITION,
                fee_head_code="TUITION", fee_head_name="Tuition Fee", fee_frequency="MONTHLY",
                description="Tuition Fee", quantity=1, unit_amount=tot, discount_amount=Decimal("0.00"),
                net_amount=tot, billing_obligation_key=obl_key, is_one_time_charge=False,
                is_active_charge=True, source_structure_id=None, source_structure_set_id=inv.structure_set_id,
                source_assignment_id=None, concession_snapshot=[], calculation_snapshot={},
            )
        ]
        prev_bal = Decimal(str(self.ledger[-1]["balance_after"])) if self.ledger else Decimal("0.00")
        bal_after = prev_bal + tot
        self.ledger.append({"entry_type": "INVOICE_CHARGE", "direction": "DEBIT", "amount": tot, "balance_after": bal_after, "ref": inv_id})
        if pd > Decimal("0.00"):
            bal_after = bal_after - pd
            self.ledger.append({"entry_type": "PAYMENT", "direction": "CREDIT", "amount": pd, "balance_after": bal_after, "ref": inv_id})
            self.allocated_invoice_ids.add(inv_id)
        return inv_id


def _build_test_service(store: _FakeStore) -> InvoiceService:
    class _StuRepo:
        def get_by_id(self, cur, school_id, student_id):
            return store.students.get((school_id, student_id))

    class _SessRepo:
        def get_by_id(self, cur, school_id, ay_id):
            return store.sessions.get((school_id, ay_id))
        def get_current(self, cur, school_id):
            return store.sessions.get((school_id, AY_OPEN))

    class _EnrRepo:
        def get_for_student_year(self, cur, *, school_id, student_id, academic_year_id):
            return store.enrollments.get((school_id, student_id, academic_year_id))

    class _PeriodRepo:
        def get_by_id(self, cur, school_id, bp_id):
            return store.periods.get((school_id, bp_id))
        def get_by_code(self, cur, school_id, ay_id, code):
            for p in store.periods.values():
                if p.school_id == school_id and p.academic_year_id == ay_id and p.period_code == code:
                    return p
            return None

    class _HeadRepo:
        def get_by_id(self, cur, school_id, fh_id):
            return store.fee_heads.get((school_id, fh_id))

    class _AuditRepo:
        def insert_erp_audit(self, cur, **kwargs):
            store.audits.append(kwargs)

    class _IdGen:
        def next_id(self, cur, school_id, entity_type, require_active_school=True):
            store._inv_seq += 1
            class _G:
                business_id = f"ES5-1002-INV-{store._inv_seq:06d}"
            return _G()

    class _BrandSvc:
        def build_invoice_snapshot_in_cursor(self, cur, school_id):
            return {"school_name": "Staging ES5-1002"}

    class _InvRepo:
        def create_batch(self, cur, **kw):
            bid = str(uuid.uuid4())
            b = InvoiceGenerationBatchRow(
                id=bid, school_id=kw["school_id"], academic_year_id=kw["academic_year_id"],
                class_id=kw["class_id"], billing_period=kw["billing_period"],
                billing_period_id=kw["billing_period_id"], preview_hash=kw["preview_hash"],
                preview_payload=kw["preview_payload"], preview_expires_at=kw["preview_expires_at"],
                idempotency_key=None, status="PREVIEWED", generated_count=0, skipped_count=0,
                created_by=kw["created_by"], executed_at=None, created_at=datetime.now(timezone.utc),
            )
            store.batches[bid] = b
            return b

        def get_batch_by_id(self, cur, school_id, batch_id, for_update=False):
            b = store.batches.get(batch_id)
            return b if (b and b.school_id == school_id) else None

        def get_batch_by_idempotency(self, cur, school_id, idem_key):
            return next((b for b in store.batches.values() if b.school_id == school_id and b.idempotency_key == idem_key), None)

        def complete_batch(self, cur, *, school_id, batch_id, idempotency_key, status, generated_count, skipped_count):
            old = store.batches[batch_id]
            new_b = InvoiceGenerationBatchRow(
                id=old.id, school_id=old.school_id, academic_year_id=old.academic_year_id,
                class_id=old.class_id, billing_period=old.billing_period,
                billing_period_id=old.billing_period_id, preview_hash=old.preview_hash,
                preview_payload=old.preview_payload, preview_expires_at=old.preview_expires_at,
                idempotency_key=idempotency_key, status=status, generated_count=generated_count,
                skipped_count=skipped_count, created_by=old.created_by,
                executed_at=datetime.now(timezone.utc), created_at=old.created_at,
            )
            store.batches[batch_id] = new_b
            return new_b

        def create_invoice(self, cur, **kw):
            inv_id = str(uuid.uuid4())
            bp = store.periods.get((kw["school_id"], kw["billing_period_id"]))
            ay = store.sessions.get((kw["school_id"], kw["academic_year_id"]))
            stu = store.students.get((kw["school_id"], kw["student_id"]))
            enr = store.enrollments.get((kw["school_id"], kw["student_id"], kw["academic_year_id"]))
            inv = FeeInvoiceRow(
                id=inv_id, school_id=kw["school_id"], invoice_no=kw["invoice_no"],
                student_id=kw["student_id"], student_code=stu.student_code if stu else None,
                student_name=stu.full_name if stu else None, academic_year_id=kw["academic_year_id"],
                academic_year_code=ay.year_code if ay else None, enrollment_id=kw["enrollment_id"],
                class_id=enr.class_id if enr else None, class_code=enr.class_code if enr else None,
                class_name=enr.class_name if enr else None, section_name=enr.section_name if enr else None,
                billing_period=kw["billing_period"], billing_period_id=kw["billing_period_id"],
                structure_set_id=kw["structure_set_id"], generation_batch_id=kw["generation_batch_id"],
                idempotency_key=kw["idempotency_key"], pdf_file_id=None, issue_date=kw["issue_date"],
                due_date=kw["due_date"], subtotal_amount=kw["subtotal_amount"],
                discount_amount=kw["discount_amount"], fine_amount=kw["fine_amount"],
                total_amount=kw["total_amount"], paid_amount=Decimal("0.00"),
                adjusted_amount=Decimal("0.00"), status=kw["status"], notes=kw["notes"],
                calculation_policy_snapshot=kw["calculation_policy_snapshot"],
                previous_outstanding_snapshot=kw["previous_outstanding_snapshot"],
                created_by=kw["created_by"], created_at=datetime.now(timezone.utc),
                updated_at=datetime.now(timezone.utc), branding_snapshot=kw.get("branding_snapshot") or {},
                billing_period_name=bp.name if bp else None, billing_period_type=bp.period_type if bp else None,
                billing_period_start_date=bp.start_date if bp else None, billing_period_end_date=bp.end_date if bp else None,
            )
            store.invoices[inv_id] = inv
            store.items[inv_id] = []
            return inv

        def insert_invoice_item(self, cur, **kw):
            obl = kw["billing_obligation_key"]
            assert obl is not None and obl.startswith("SUPP:"), "Supplementary item must never use NULL obligation key"
            inv = store.invoices[kw["invoice_id"]]
            idx_key = (kw["school_id"], inv.student_id, obl, kw["fee_head_id"])
            if idx_key in store.active_obl_index:
                raise ConflictError("Duplicate active obligation key", error_code="DUPLICATE_OBLIGATION")
            store.active_obl_index.add(idx_key)
            item = FeeInvoiceItemRow(
                id=str(uuid.uuid4()), school_id=kw["school_id"], invoice_id=kw["invoice_id"],
                fee_head_id=kw["fee_head_id"], fee_head_code=kw["fee_head_code"],
                fee_head_name=kw["fee_head_name"], fee_frequency=kw["fee_frequency"],
                description=kw["description"], quantity=kw["quantity"], unit_amount=kw["unit_amount"],
                discount_amount=kw["discount_amount"], net_amount=kw["net_amount"],
                billing_obligation_key=obl, is_one_time_charge=bool(kw["is_one_time_charge"]),
                is_active_charge=True, source_structure_id=None, source_structure_set_id=None,
                source_assignment_id=None, concession_snapshot=kw["concession_snapshot"],
                calculation_snapshot=kw["calculation_snapshot"],
            )
            store.items[kw["invoice_id"]].append(item)
            return item

        def get_invoice_by_id(self, cur, school_id, invoice_id, for_update=False):
            inv = store.invoices.get(invoice_id)
            return inv if (inv and inv.school_id == school_id) else None

        def list_invoices(self, cur, school_id, *, student_id=None, academic_year_id=None, status=None, billing_period=None, limit=50, offset=0):
            res = [
                i for i in store.invoices.values()
                if i.school_id == school_id
                and (not student_id or i.student_id == student_id)
                and (not academic_year_id or i.academic_year_id == academic_year_id)
                and (not status or i.status == status)
                and (not billing_period or i.billing_period == billing_period)
            ]
            return res[offset : offset + limit]

        def list_invoice_items(self, cur, school_id, invoice_id):
            return list(store.items.get(invoice_id, []))

        def void_unpaid_invoice(self, cur, *, school_id, invoice_id, notes):
            old = store.invoices[invoice_id]
            new_inv = FeeInvoiceRow(
                **{
                    **old.__dict__,
                    "status": "VOID",
                    "notes": notes,
                }
            )
            store.invoices[invoice_id] = new_inv
            for it in store.items.get(invoice_id, []):
                if it.billing_obligation_key:
                    store.active_obl_index.discard((school_id, old.student_id, it.billing_obligation_key, it.fee_head_id))
            return new_inv

        def append_ledger_entry(self, cur, **kw):
            prev = Decimal(str(store.ledger[-1]["balance_after"])) if store.ledger else Decimal("0.00")
            new_bal = (prev + kw["amount"]) if kw["direction"] == "DEBIT" else (prev - kw["amount"])
            store.ledger.append({"entry_type": kw["entry_type"], "direction": kw["direction"], "amount": kw["amount"], "balance_after": new_bal, "ref": kw["reference_id"]})
            return new_bal

        def get_student_account_summary(self, cur, *, school_id, student_id, current_year_id):
            invs = [i for i in store.invoices.values() if i.school_id == school_id and i.student_id == student_id and i.status != "VOID"]
            tot_out = sum((max(Decimal("0.00"), i.total_amount - i.paid_amount - i.adjusted_amount) for i in invs), Decimal("0.00"))
            tot_col = sum((i.paid_amount for i in invs), Decimal("0.00"))
            return {
                "current_demand": sum((i.total_amount for i in invs), Decimal("0.00")),
                "total_collected": tot_col,
                "total_adjusted": Decimal("0.00"),
                "total_settled": tot_col,
                "current_outstanding": tot_out,
                "previous_outstanding": Decimal("0.00"),
                "total_outstanding": tot_out,
                "advance_credit": Decimal("0.00"),
                "net_account_balance": tot_out,
            }

    return InvoiceService(
        _FakeDb(store),
        _IdGen(),
        repo=_InvRepo(),
        period_repo=_PeriodRepo(),
        student_repo=_StuRepo(),
        session_repo=_SessRepo(),
        enrollment_repo=_EnrRepo(),
        head_repo=_HeadRepo(),
        audit_repo=_AuditRepo(),
        branding_service=_BrandSvc(),
    )


def test_scenario_a_unpaid_monthly_plus_supplementary_charge():
    store = _FakeStore()
    store.seed_tuition_invoice(total="1200.00", paid="0.00", status="ISSUED")
    svc = _build_test_service(store)

    prev = svc.preview_supplementary_charge(
        school_id=SCH_A,
        actor_id=ACTOR_CASHIER,
        actor_role="CASHIER",
        payload={
            "student_id": STU_DEEPAK,
            "academic_year_id": AY_OPEN,
            "billing_period_id": BP_DEC,
            "fee_head_id": FH_ACTIVITY,
            "description": "Science Exhibition Activity Charge",
            "amount": "300.00",
            "reason": "Student participated in Dec science expo",
        },
    )
    assert prev["existing_period_outstanding"] == "1200.00"
    assert prev["additional_charge_amount"] == "300.00"
    assert prev["revised_period_outstanding"] == "1500.00"
    assert prev["revised_total_outstanding"] == "1500.00"
    assert prev["billing_obligation_key"].startswith("SUPP:2026-12:")

    gen = svc.execute_supplementary_charge(
        school_id=SCH_A,
        actor_id=ACTOR_CASHIER,
        actor_role="CASHIER",
        payload={
            "preview_id": prev["preview_id"],
            "preview_hash": prev["preview_hash"],
            "idempotency_key": "idem-a-1",
        },
    )
    assert gen["idempotent_replay"] is False
    supp_inv = gen["invoice"]
    assert supp_inv["total_amount"] == "300.00"
    assert supp_inv["outstanding_amount"] == "300.00"
    assert supp_inv["structure_set_id"] is None
    assert supp_inv["billing_period"] == "2026-12"
    assert supp_inv["items"][0]["description"] == "Science Exhibition Activity Charge"
    assert supp_inv["items"][0]["billing_obligation_key"].startswith("SUPP:2026-12:")
    assert supp_inv["items"][0]["is_one_time_charge"] is False
    # Ledger debit balance is 1200 + 300 = 1500; advance_credit stays 0.00
    assert store.ledger[-1]["entry_type"] == "INVOICE_CHARGE"
    assert store.ledger[-1]["balance_after"] == Decimal("1500.00")


def test_scenario_b_paid_monthly_allows_separate_supplementary_and_keeps_original_unchanged():
    store = _FakeStore()
    orig_id = store.seed_tuition_invoice(total="1200.00", paid="1200.00", status="PAID")
    svc = _build_test_service(store)

    prev = svc.preview_supplementary_charge(
        school_id=SCH_A,
        actor_id=ACTOR_ADMIN,
        actor_role="TEACHER_ADMIN",
        payload={
            "student_id": STU_DEEPAK,
            "academic_year_id": AY_OPEN,
            "billing_period_id": BP_DEC,
            "fee_head_id": FH_ACTIVITY,
            "description": "Activity Kit Charge",
            "amount": "300",
        },
    )
    assert prev["existing_period_outstanding"] == "0.00"
    assert prev["revised_period_outstanding"] == "300.00"

    gen = svc.execute_supplementary_charge(
        school_id=SCH_A,
        actor_id=ACTOR_ADMIN,
        actor_role="TEACHER_ADMIN",
        payload={
            "preview_id": prev["preview_id"],
            "preview_hash": prev["preview_hash"],
            "idempotency_key": "idem-b-1",
        },
    )
    assert gen["invoice"]["total_amount"] == "300.00"
    assert store.invoices[orig_id].total_amount == Decimal("1200.00")
    assert store.invoices[orig_id].paid_amount == Decimal("1200.00")
    assert store.invoices[orig_id].status == "PAID"


def test_scenario_c_multiple_charges_same_month_and_separate_namespace_from_regular():
    store = _FakeStore()
    svc = _build_test_service(store)

    # First supplementary: Activity 300
    p1 = svc.preview_supplementary_charge(
        school_id=SCH_A, actor_id=ACTOR_ADMIN, actor_role="TEACHER_ADMIN",
        payload={"student_id": STU_DEEPAK, "academic_year_id": AY_OPEN, "billing_period_id": BP_DEC, "fee_head_id": FH_ACTIVITY, "description": "Activity Fee Dec", "amount": "300.00"},
    )
    g1 = svc.execute_supplementary_charge(
        school_id=SCH_A, actor_id=ACTOR_ADMIN, actor_role="TEACHER_ADMIN",
        payload={"preview_id": p1["preview_id"], "preview_hash": p1["preview_hash"], "idempotency_key": "idem-c-1"},
    )
    # Second supplementary same month & even same or different head: Picnic 200
    p2 = svc.preview_supplementary_charge(
        school_id=SCH_A, actor_id=ACTOR_ADMIN, actor_role="TEACHER_ADMIN",
        payload={"student_id": STU_DEEPAK, "academic_year_id": AY_OPEN, "billing_period_id": BP_DEC, "fee_head_id": FH_PICNIC, "description": "Winter Picnic Charge", "amount": "200.00"},
    )
    g2 = svc.execute_supplementary_charge(
        school_id=SCH_A, actor_id=ACTOR_ADMIN, actor_role="TEACHER_ADMIN",
        payload={"preview_id": p2["preview_id"], "preview_hash": p2["preview_hash"], "idempotency_key": "idem-c-2"},
    )
    # Third supplementary same month reusing Activity head: Extra Workshop 150
    p3 = svc.preview_supplementary_charge(
        school_id=SCH_A, actor_id=ACTOR_CASHIER, actor_role="CASHIER",
        payload={"student_id": STU_DEEPAK, "academic_year_id": AY_OPEN, "billing_period_id": BP_DEC, "fee_head_id": FH_ACTIVITY, "description": "Robotics Activity Workshop", "amount": "150.00"},
    )
    g3 = svc.execute_supplementary_charge(
        school_id=SCH_A, actor_id=ACTOR_CASHIER, actor_role="CASHIER",
        payload={"preview_id": p3["preview_id"], "preview_hash": p3["preview_hash"], "idempotency_key": "idem-c-3"},
    )
    assert g1["invoice"]["id"] != g2["invoice"]["id"] != g3["invoice"]["id"]
    assert p1["billing_obligation_key"] != p3["billing_obligation_key"]
    assert to_money(store.ledger[-1]["balance_after"]) == Decimal("650.00")

    # Separate namespace check: regular monthly tuition key never equals SUPP key
    reg_key, _ = canonical_obligation_key("MONTHLY", academic_year_code="2026-27", billing_period_code="2026-12")
    supp_key = canonical_supplementary_obligation_key(billing_period_code="2026-12", preview_batch_id=p1["preview_id"])
    assert not reg_key.startswith("SUPP:")
    assert supp_key.startswith("SUPP:")


def test_scenario_d_security_idempotency_void_and_validation_guards():
    store = _FakeStore()
    svc = _build_test_service(store)

    # 1. Invalid / inactive / ADMISSION fee head rejected
    with pytest.raises(ValidationError):
        svc.preview_supplementary_charge(
            school_id=SCH_A, actor_id=ACTOR_ADMIN, actor_role="TEACHER_ADMIN",
            payload={"student_id": STU_DEEPAK, "academic_year_id": AY_OPEN, "billing_period_id": BP_DEC, "fee_head_id": FH_INACTIVE, "description": "Bad Inactive Head", "amount": "100"},
        )
    with pytest.raises(ValidationError):
        svc.preview_supplementary_charge(
            school_id=SCH_A, actor_id=ACTOR_ADMIN, actor_role="TEACHER_ADMIN",
            payload={"student_id": STU_DEEPAK, "academic_year_id": AY_OPEN, "billing_period_id": BP_DEC, "fee_head_id": FH_ADMISSION, "description": "Ad-hoc Admission", "amount": "100"},
        )

    # 2. Closed academic session rejected
    with pytest.raises(ConflictError) as exc_cls:
        svc.preview_supplementary_charge(
            school_id=SCH_A, actor_id=ACTOR_ADMIN, actor_role="TEACHER_ADMIN",
            payload={"student_id": STU_DEEPAK, "academic_year_id": AY_CLOSED, "billing_period_id": BP_CLOSED, "fee_head_id": FH_ACTIVITY, "description": "Closed Year Charge", "amount": "100"},
        )
    assert exc_cls.value.error_code == "SESSION_CLOSED"

    # 3. Cross-school student rejected
    with pytest.raises(NotFoundError):
        svc.preview_supplementary_charge(
            school_id=SCH_B, actor_id=ACTOR_ADMIN, actor_role="TEACHER_ADMIN",
            payload={"student_id": STU_DEEPAK, "academic_year_id": AY_OPEN, "billing_period_id": BP_DEC, "fee_head_id": FH_ACTIVITY, "description": "Cross School", "amount": "100"},
        )

    # 4. Preview expiry, tampered hash, idempotency replay, and unpaid voiding
    p = svc.preview_supplementary_charge(
        school_id=SCH_A, actor_id=ACTOR_CASHIER, actor_role="CASHIER",
        payload={"student_id": STU_DEEPAK, "academic_year_id": AY_OPEN, "billing_period_id": BP_DEC, "fee_head_id": FH_ACTIVITY, "description": "ID Card Replacement", "amount": "120.00"},
    )
    # Tampered hash blocked
    with pytest.raises(ConflictError) as exc_hash:
        svc.execute_supplementary_charge(
            school_id=SCH_A, actor_id=ACTOR_CASHIER, actor_role="CASHIER",
            payload={"preview_id": p["preview_id"], "preview_hash": "0" * 64, "idempotency_key": "idem-d-bad"},
        )
    assert exc_hash.value.error_code == "STALE_BILLING_PREVIEW"

    # Different actor cannot execute preview
    with pytest.raises(ForbiddenError):
        svc.execute_supplementary_charge(
            school_id=SCH_A, actor_id=ACTOR_ADMIN, actor_role="TEACHER_ADMIN",
            payload={"preview_id": p["preview_id"], "preview_hash": p["preview_hash"], "idempotency_key": "idem-d-steal"},
        )

    # Regular endpoint cannot execute supplementary preview
    with pytest.raises(ValidationError):
        svc.execute_generation(
            school_id=SCH_A, actor_id=ACTOR_CASHIER, actor_role="CASHIER", is_bulk=False,
            payload={"preview_id": p["preview_id"], "preview_hash": p["preview_hash"], "idempotency_key": "idem-d-cross"},
        )

    # Valid generate + exact idempotent replay
    g1 = svc.execute_supplementary_charge(
        school_id=SCH_A, actor_id=ACTOR_CASHIER, actor_role="CASHIER",
        payload={"preview_id": p["preview_id"], "preview_hash": p["preview_hash"], "idempotency_key": "idem-d-ok"},
    )
    g_replay = svc.execute_supplementary_charge(
        school_id=SCH_A, actor_id=ACTOR_CASHIER, actor_role="CASHIER",
        payload={"preview_id": p["preview_id"], "preview_hash": p["preview_hash"], "idempotency_key": "idem-d-ok"},
    )
    assert g_replay["idempotent_replay"] is True
    assert g_replay["invoice"]["id"] == g1["invoice"]["id"]

    # Reuse preview_id with different idempotency key fails closed
    with pytest.raises(ConflictError) as exc_used:
        svc.execute_supplementary_charge(
            school_id=SCH_A, actor_id=ACTOR_CASHIER, actor_role="CASHIER",
            payload={"preview_id": p["preview_id"], "preview_hash": p["preview_hash"], "idempotency_key": "idem-d-new"},
        )
    assert exc_used.value.error_code == "PREVIEW_ALREADY_EXECUTED"

    # Void unpaid supplementary invoice reverses ledger cleanly
    voided = svc.void_unpaid_invoice(
        school_id=SCH_A, invoice_id=g1["invoice"]["id"], reason="Entered in error",
        actor_id=ACTOR_ADMIN, actor_role="TEACHER_ADMIN",
    )
    assert voided["status"] == "VOID"
    assert store.ledger[-1]["entry_type"] == "REVERSAL"
    assert store.ledger[-1]["balance_after"] == Decimal("0.00")


def test_role_permissions_matrix_and_api_rbac_enforced():
    assert "billing:supplementary_charges:preview" in ROLE_PERMISSIONS["TEACHER_ADMIN"]
    assert "billing:supplementary_charges:create" in ROLE_PERMISSIONS["TEACHER_ADMIN"]
    assert "billing:supplementary_charges:preview" in ROLE_PERMISSIONS["CASHIER"]
    assert "billing:supplementary_charges:create" in ROLE_PERMISSIONS["CASHIER"]
    assert "fees:heads:write" not in ROLE_PERMISSIONS["CASHIER"]
    assert "fees:structures:write" not in ROLE_PERMISSIONS["CASHIER"]
    assert "billing:invoices:void" not in ROLE_PERMISSIONS["CASHIER"]
    assert "billing:supplementary_charges:preview" not in ROLE_PERMISSIONS["TEACHER"]
    assert "billing:supplementary_charges:create" not in ROLE_PERMISSIONS["TEACHER"]

    # Test real Flask route RBAC without live DB using mocked active identity resolution
    from types import SimpleNamespace
    from unittest.mock import patch

    app = create_app(
        "testing",
        config_overrides={
            "ERP_JWT_SECRET_KEY": "test-secret-key-32-chars-minimum!!",
            "ERP_JWT_ISSUER": "indicpro-erp-test",
            "ERP_SERVICE_AUTH_SECRET": "svc-secret-key-32-chars-minimum!!",
        },
        load_dotenv_file=False,
    )
    tok_svc = app.extensions["token_service"]
    tok_teacher, _ = tok_svc.issue_access_token(
        user_id=ACTOR_ADMIN, school_id=SCH_A, identity_type="LEGACY_STAFF", role="TEACHER", token_version=1
    )
    tok_cashier, _ = tok_svc.issue_access_token(
        user_id=ACTOR_CASHIER, school_id=SCH_A, identity_type="ERP_CASHIER", role="CASHIER", token_version=1
    )

    def _fake_verify(claims):
        return SimpleNamespace(
            user_id=claims.sub,
            user_code="U1",
            full_name="Test Actor",
            role=claims.role,
            school_id=claims.school_id,
            school_code="ES5-1002",
            identity_type=claims.identity_type,
        )

    with patch.object(app.extensions["auth_service"], "verify_active_erp_identity", side_effect=_fake_verify), \
         patch.object(app.extensions["entitlement_service"], "assert_access", return_value=None):
        with app.test_client() as c:
            r_teacher = c.post(
                "/api/erp/billing/invoices/supplementary/preview",
                headers={"Authorization": f"Bearer {tok_teacher}"},
                json={},
            )
            assert r_teacher.status_code == 403

            r_cashier_void = c.post(
                f"/api/erp/billing/invoices/{uuid.uuid4()}/void",
                headers={"Authorization": f"Bearer {tok_cashier}"},
                json={"reason": "test"},
            )
            assert r_cashier_void.status_code == 403

            r_cashier_head = c.post(
                "/api/erp/billing/fee-heads",
                headers={"Authorization": f"Bearer {tok_cashier}"},
                json={"head_code": "X", "name": "X"},
            )
            assert r_cashier_head.status_code == 403
