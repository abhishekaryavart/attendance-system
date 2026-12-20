"""Step 14.4G.18 offline backend tests: Chronological statement, gross/concession/net totals, & receipt allocations."""

from __future__ import annotations

import os
import sys
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
BACKEND_DIR = os.path.join(ROOT_DIR, "erp_backend")
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app.repositories.fee_config_repository import FeeHeadRow
from app.repositories.invoice_repository import FeeInvoiceItemRow, FeeInvoiceRow
from app.repositories.payment_repository import (
    CurrentAcademicSessionRow,
    PaymentAllocationMetaRow,
    PaymentHistoryRecordRow,
    StudentPaymentIdentityRow,
)
from app.repositories.student_repository import StudentRow
from app.services.invoice_service import InvoiceService
from app.services.payment_service import _serialize_payment_record

SCH_A = "11111111-1111-4111-8111-111111111111"
STU_DEEPAK = "22222222-2222-4222-8222-222222222221"
AY_26 = "44444444-4444-4444-8444-444444444401"
ACT_USER = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1"


def test_serialize_payment_record_includes_student_scoped_invoice_allocations():
    now = datetime(2026, 12, 19, 10, 0, tzinfo=timezone.utc)
    pay = PaymentHistoryRecordRow(
        id="pay-1",
        school_id=SCH_A,
        payment_no="ES5-1002-PAY-000008",
        primary_student_id=STU_DEEPAK,
        student_code="ES5-1002-S-0001",
        student_admission_no="ADM-001",
        student_name="Deepak Kumar",
        is_family_payment=True,
        academic_year_id=AY_26,
        academic_year_code="2026-27",
        academic_year_name="2026-27",
        total_amount=Decimal("2300.00"),
        allocated_amount=Decimal("2300.00"),
        advance_amount=Decimal("0.00"),
        refunded_amount=Decimal("0.00"),
        payment_mode="CASH",
        instrument_ref=None,
        instrument_date=None,
        bank_name=None,
        status="COMPLETED",
        collected_by=ACT_USER,
        collected_by_role="CASHIER",
        collector_name="Sunita Cashier",
        collector_code="CSH-01",
        paid_at=now,
        remarks="Exam + Tuition + Sibling",
        reversed_at=None,
        reversal_reason=None,
        receipt_id="rct-8",
        receipt_no="ES5-1002-RCP-000008",
        receipt_status="ACTIVE",
        receipt_payer_name="Ramesh Kumar",
        receipt_issued_at=now,
        payer_guardian_id=None,
        guardian_name="Ramesh Kumar",
    )
    meta = [
        PaymentAllocationMetaRow(
            payment_id="pay-1",
            student_id=STU_DEEPAK,
            academic_year_id=AY_26,
            academic_year_code="2026-27",
            academic_year_name="2026-27",
            allocated_amount=Decimal("1300.00"),
            invoice_id="inv-dec",
            invoice_no="ES5-1002-INV-000005",
            billing_period="2026-12",
        ),
        PaymentAllocationMetaRow(
            payment_id="pay-1",
            student_id="other-sibling",
            academic_year_id=AY_26,
            academic_year_code="2026-27",
            academic_year_name="2026-27",
            allocated_amount=Decimal("1000.00"),
            invoice_id="inv-sib",
            invoice_no="ES5-1002-INV-000006",
            billing_period="2026-12",
        ),
    ]
    out = _serialize_payment_record(pay, meta, filter_student_id=STU_DEEPAK)
    assert out["student_total_attributed_amount"] == "1300.00"
    assert len(out["allocations"]) == 1
    assert out["allocations"][0]["invoice_id"] == "inv-dec"
    assert out["allocations"][0]["invoice_no"] == "ES5-1002-INV-000005"
    assert out["allocations"][0]["allocated_amount"] == "1300.00"


def test_student_statement_chronological_deepak_kumar_gross_concession_net_and_multi_receipts():
    now = datetime(2026, 12, 19, 10, 0, tzinfo=timezone.utc)

    # Deliberately supply December BEFORE April (descending DB order) to verify chronological sort
    inv_dec = FeeInvoiceRow(
        id="inv-dec", school_id=SCH_A, invoice_no="ES5-1002-INV-000005",
        student_id=STU_DEEPAK, student_code="ES5-1002-S-0001", student_name="Deepak Kumar",
        academic_year_id=AY_26, academic_year_code="2026-27", enrollment_id="enr-1",
        class_id="cls-1", class_code="CLASS1", class_name="Class 1", section_name="A",
        billing_period="2026-12", billing_period_id="bp-dec", structure_set_id="fs-1",
        generation_batch_id="gb-2", idempotency_key="k2", pdf_file_id=None,
        issue_date=date(2026, 12, 1), due_date=date(2026, 12, 10),
        subtotal_amount=Decimal("1300.00"), discount_amount=Decimal("0.00"), fine_amount=Decimal("0.00"),
        total_amount=Decimal("1300.00"), paid_amount=Decimal("1300.00"), adjusted_amount=Decimal("0.00"),
        status="PAID", notes=None, calculation_policy_snapshot={}, previous_outstanding_snapshot=Decimal("0.00"),
        created_by=ACT_USER, created_at=now, updated_at=now,
        academic_year_start_date=date(2026, 4, 1), academic_year_end_date=date(2027, 3, 31),
        academic_year_status="ACTIVE", billing_period_name="December 2026", billing_period_type="MONTHLY",
        billing_period_start_date=date(2026, 12, 1), billing_period_end_date=date(2026, 12, 31),
    )
    inv_apr = FeeInvoiceRow(
        id="inv-apr", school_id=SCH_A, invoice_no="ES5-1002-INV-000001",
        student_id=STU_DEEPAK, student_code="ES5-1002-S-0001", student_name="Deepak Kumar",
        academic_year_id=AY_26, academic_year_code="2026-27", enrollment_id="enr-1",
        class_id="cls-1", class_code="CLASS1", class_name="Class 1", section_name="A",
        billing_period="2026-04", billing_period_id="bp-apr", structure_set_id="fs-1",
        generation_batch_id="gb-1", idempotency_key="k1", pdf_file_id=None,
        issue_date=date(2026, 4, 5), due_date=date(2026, 4, 10),
        subtotal_amount=Decimal("5200.00"), discount_amount=Decimal("300.00"), fine_amount=Decimal("0.00"),
        total_amount=Decimal("4900.00"), paid_amount=Decimal("4900.00"), adjusted_amount=Decimal("0.00"),
        status="PAID", notes=None, calculation_policy_snapshot={}, previous_outstanding_snapshot=Decimal("0.00"),
        created_by=ACT_USER, created_at=now, updated_at=now,
        academic_year_start_date=date(2026, 4, 1), academic_year_end_date=date(2027, 3, 31),
        academic_year_status="ACTIVE", billing_period_name="April 2026", billing_period_type="MONTHLY",
        billing_period_start_date=date(2026, 4, 1), billing_period_end_date=date(2026, 4, 30),
    )

    items_map = {
        "inv-apr": [
            FeeInvoiceItemRow(
                id="it-1", school_id=SCH_A, invoice_id="inv-apr", fee_head_id="fh-t",
                fee_head_code="TUITION", fee_head_name="Tuition Fee", fee_frequency="MONTHLY",
                description="Tuition Fee", quantity=1, unit_amount=Decimal("5200.00"),
                discount_amount=Decimal("300.00"), net_amount=Decimal("4900.00"),
                billing_obligation_key="MONTHLY:2026-04", is_one_time_charge=False,
                is_active_charge=True, source_structure_id=None, source_structure_set_id="fs-1",
                source_assignment_id=None, concession_snapshot=[], calculation_snapshot={},
            )
        ],
        "inv-dec": [
            FeeInvoiceItemRow(
                id="it-2", school_id=SCH_A, invoice_id="inv-dec", fee_head_id="fh-ex",
                fee_head_code="EXAM", fee_head_name="Examination Fee", fee_frequency="EXAM_SPECIFIC",
                description="Term 1 Exam", quantity=1, unit_amount=Decimal("200.00"),
                discount_amount=Decimal("0.00"), net_amount=Decimal("200.00"),
                billing_obligation_key="EXAM:2026-12", is_one_time_charge=False,
                is_active_charge=True, source_structure_id=None, source_structure_set_id="fs-1",
                source_assignment_id=None, concession_snapshot=[], calculation_snapshot={},
            ),
            FeeInvoiceItemRow(
                id="it-3", school_id=SCH_A, invoice_id="inv-dec", fee_head_id="fh-t",
                fee_head_code="TUITION", fee_head_name="Tuition Fee", fee_frequency="MONTHLY",
                description="Tuition Fee", quantity=1, unit_amount=Decimal("1100.00"),
                discount_amount=Decimal("0.00"), net_amount=Decimal("1100.00"),
                billing_obligation_key="MONTHLY:2026-12", is_one_time_charge=False,
                is_active_charge=True, source_structure_id=None, source_structure_set_id="fs-1",
                source_assignment_id=None, concession_snapshot=[], calculation_snapshot={},
            ),
        ],
    }

    receipts_map = {
        "inv-apr": [
            {"receipt_id": "r1", "receipt_no": "ES5-1002-RCP-000001", "payment_no": "PAY-1", "payment_mode": "CASH", "payment_status": "COMPLETED", "receipt_status": "ACTIVE", "paid_at": "2026-04-10T10:00:00+00:00", "allocated_amount": "2000.00"},
            {"receipt_id": "r2", "receipt_no": "ES5-1002-RCP-000002", "payment_no": "PAY-2", "payment_mode": "UPI", "payment_status": "COMPLETED", "receipt_status": "ACTIVE", "paid_at": "2026-05-02T11:00:00+00:00", "allocated_amount": "2900.00"},
        ],
        "inv-dec": [
            {"receipt_id": "r8", "receipt_no": "ES5-1002-RCP-000008", "payment_no": "PAY-8", "payment_mode": "CASH", "payment_status": "COMPLETED", "receipt_status": "ACTIVE", "paid_at": "2026-12-19T10:00:00+00:00", "allocated_amount": "1300.00"},
        ],
    }

    class _Cur:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def execute(self, *a): pass
        def fetchall(self): return []

    class _Conn:
        def cursor(self): return _Cur()

    class _Db:
        @contextmanager
        def connection(self): yield _Conn()

    class _StuRepo:
        def get_by_id(self, cur, school_id, sid):
            return StudentRow(
                id=STU_DEEPAK, school_id=SCH_A, student_code="ES5-1002-S-0001", admission_no="ADM-001",
                admission_application_id=None, first_name="Deepak", middle_name=None, last_name="Kumar",
                full_name="Deepak Kumar", date_of_birth=date(2015, 5, 1), gender="MALE", blood_group="O+",
                nationality="Indian", category="GEN", religion=None, identification_mark=None, aadhaar_last4=None,
                mobile="9876543210", email=None, previous_school=None, previous_school_address=None,
                previous_class=None, previous_education_board=None, tc_number=None, tc_date=None,
                pen_number=None, apaar_id=None, admission_type="NEW", transport_required=False,
                hostel_required=False, address=None, current_address_line1=None, current_address_line2=None,
                current_village_locality=None, city=None, current_district=None, state=None, pincode=None,
                current_country=None, same_as_current_address=True, permanent_address_line1=None,
                permanent_address_line2=None, permanent_village_locality=None, permanent_city=None,
                permanent_district=None, permanent_state=None, permanent_pincode=None, permanent_country=None,
                admission_date=date(2026, 4, 1), photo_file_id=None, status="ACTIVE",
                lifecycle_effective_date=None, lifecycle_reason=None, is_test=False, created_at=now, updated_at=now,
            )

    class _SessRepo:
        def get_current(self, cur, school_id):
            class _S:
                id = AY_26
                start_date = date(2026, 4, 1)
            return _S()

    class _InvRepo:
        def get_student_account_summary(self, cur, **kw):
            return {
                "current_demand": Decimal("6200.00"),
                "total_collected": Decimal("6200.00"),
                "total_adjusted": Decimal("0.00"),
                "total_settled": Decimal("6200.00"),
                "current_outstanding": Decimal("0.00"),
                "previous_outstanding": Decimal("0.00"),
                "total_outstanding": Decimal("0.00"),
                "advance_credit": Decimal("0.00"),
                "net_account_balance": Decimal("0.00"),
            }
        def list_invoices(self, cur, *a, **kw):
            return [inv_dec, inv_apr]  # Out-of-order descending from DB
        def list_invoice_items(self, cur, school_id, inv_id):
            return items_map.get(inv_id, [])
        def list_receipt_allocations_for_invoices(self, cur, school_id, inv_ids):
            return receipts_map

    class _Dummy: pass

    svc = InvoiceService(_Db(), _Dummy(), repo=_InvRepo(), student_repo=_StuRepo(), session_repo=_SessRepo())
    stmt = svc.get_student_statement(school_id=SCH_A, student_id=STU_DEEPAK, all_sessions=True, include_items=True)

    fs = stmt["filtered_summary"]
    assert fs["gross_demand"] == "6500.00"
    assert fs["total_concessions"] == "300.00"
    assert fs["net_demand"] == "6200.00"
    assert fs["paid_amount"] == "6200.00"
    assert fs["outstanding_amount"] == "0.00"

    # Chronologically ordered: April before December
    assert [r["billing_period"] for r in stmt["invoices"]] == ["2026-04", "2026-12"]
    assert len(stmt["invoices"][0]["receipt_allocations"]) == 2
    assert stmt["invoices"][1]["receipt_allocations"][0]["receipt_no"] == "ES5-1002-RCP-000008"


def test_receipt_share_contacts_primary_detection_isolation_and_no_phone_inference():
    from app.services.receipt_service import ReceiptService
    from app.repositories.receipt_repository import ReceiptRecordRow, ReceiptRepository
    from app.utils.exceptions import NotFoundError
    import inspect

    # Ensure repository SQL uses explicit school_id + student_id FK links, never matching by mobile
    sql_src = inspect.getsource(ReceiptRepository.list_linked_guardians_for_students)
    assert "sg.school_id = %s" in sql_src
    assert "sg.student_id = ANY(%s::uuid[])" in sql_src
    assert "FROM student_guardians sg" in sql_src

    SCH_A = "11111111-1111-4111-8111-111111111111"
    SCH_B = "22222222-2222-4222-8222-222222222222"
    ACT_ADMIN = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    ACT_C1 = "cccccccc-cccc-4ccc-8ccc-ccccccccccc1"
    ACT_C2 = "cccccccc-cccc-4ccc-8ccc-ccccccccccc2"
    RCT_1 = "dddddddd-dddd-4ddd-8ddd-ddddddddddd1"
    PAY_1 = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeee1"
    STU_1 = "ffffffff-ffff-4fff-8fff-fffffffffff1"
    GRD_PRI = "99999999-9999-4999-8999-999999999991"
    GRD_SEC = "99999999-9999-4999-8999-999999999992"
    now = datetime(2026, 12, 19, 10, 0, tzinfo=timezone.utc)

    row = ReceiptRecordRow(
        id=RCT_1, school_id=SCH_A, receipt_no="ES5-1002-RCP-000008", payment_id=PAY_1,
        payer_name="Ramesh Kumar", total_amount=Decimal("1300.00"), status="ACTIVE",
        void_reason=None, voided_by=None, voided_at=None, issued_by=ACT_C1, issued_at=now,
        pdf_file_id=None, payment_no="ES5-1002-PAY-000008", payment_mode="CASH",
        payment_status="COMPLETED", payment_allocated_amount=Decimal("1300.00"),
        payment_advance_amount=Decimal("0.00"), payment_refunded_amount=Decimal("0.00"),
        is_family_payment=False, payer_guardian_id=GRD_SEC, guardian_name="Sunita Devi",
        primary_student_id=STU_1, student_code="ES5-1002-S-0001", student_admission_no="ADM-001",
        student_name="Deepak Kumar", advance_student_id=None, advance_student_code=None,
        advance_student_admission_no=None, advance_student_name=None, academic_year_id="00000000-0000-4000-8000-000000000001",
        academic_year_code="2026-27", academic_year_name="2026-27", instrument_ref=None,
        instrument_date=None, bank_name=None, remarks=None, collected_by=ACT_C1,
        collected_by_role="CASHIER", collector_name="Counter One", collector_code="C1",
        paid_at=now, reversed_at=None, reversal_reason=None,
        payment_snapshot={"students": [{"student_id": STU_1}]},
    )

    class _FakeRepo:
        def get_receipt_detail(self, cur, *, school_id, receipt_id, cashier_actor_id=None):
            if school_id != SCH_A or receipt_id != RCT_1:
                return None
            if cashier_actor_id is not None and cashier_actor_id != ACT_C1:
                return None
            return row

        def list_linked_guardians_for_students(self, cur, *, school_id, student_ids):
            assert school_id == SCH_A
            assert student_ids == [STU_1]
            # Secondary guardian listed before Primary to confirm sorting picks Primary first!
            return [
                {
                    "student_id": STU_1, "guardian_id": GRD_SEC, "full_name": "Sunita Devi",
                    "relationship": "MOTHER", "mobile": "9876500002", "alternate_mobile": None,
                    "email": "sunita@example.com", "is_primary_contact": False, "is_fee_payer": True,
                },
                {
                    "student_id": STU_1, "guardian_id": GRD_PRI, "full_name": "Ramesh Kumar",
                    "relationship": "FATHER", "mobile": "9876543210", "alternate_mobile": "9123456789",
                    "email": "ramesh@example.com", "is_primary_contact": True, "is_fee_payer": True,
                },
            ]

        def get_guardian_contact_by_id(self, cur, *, school_id, guardian_id):
            return None

    class _FakePayRepo:
        def get_allocation_metadata_for_payments(self, cur, *, school_id, payment_ids):
            return []

    class _Cur:
        def __enter__(self): return self
        def __exit__(self, *a): return False

    class _Conn:
        def cursor(self): return _Cur()

    class _Db:
        @contextmanager
        def connection(self): yield _Conn()

    svc = ReceiptService(_Db(), receipt_repo=_FakeRepo(), payment_repo=_FakePayRepo())

    # 1. TEACHER_ADMIN & collecting CASHIER (ACT_C1) retrieve ordered guardian contacts (Primary first)
    admin_res = svc.get_receipt_share_contacts(school_id=SCH_A, actor_id=ACT_ADMIN, actor_role="TEACHER_ADMIN", receipt_id=RCT_1)
    assert admin_res["relationship_inference_used"] is False
    assert [g["guardian_id"] for g in admin_res["guardian_contacts"]] == [GRD_PRI, GRD_SEC]
    assert admin_res["guardian_contacts"][0]["email"] == "ramesh@example.com"
    assert admin_res["guardian_contacts"][0]["alternate_mobile"] == "9123456789"

    c1_res = svc.get_receipt_share_contacts(school_id=SCH_A, actor_id=ACT_C1, actor_role="CASHIER", receipt_id=RCT_1)
    assert c1_res["guardian_contacts"][0]["full_name"] == "Ramesh Kumar"

    # 2. Other cashier (ACT_C2) and cross-school (SCH_B) strictly blocked
    import pytest
    with pytest.raises(NotFoundError):
        svc.get_receipt_share_contacts(school_id=SCH_A, actor_id=ACT_C2, actor_role="CASHIER", receipt_id=RCT_1)
    with pytest.raises(NotFoundError):
        svc.get_receipt_share_contacts(school_id=SCH_B, actor_id=ACT_ADMIN, actor_role="TEACHER_ADMIN", receipt_id=RCT_1)
