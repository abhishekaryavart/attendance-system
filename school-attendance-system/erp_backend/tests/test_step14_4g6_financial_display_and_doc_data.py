"""Step 14.4G.6 backend verification: invoice document-data, settled totals & advance payment serialization."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from app import create_app
from app.auth.authentication_service import AuthenticatedERPIdentity
from app.repositories.academic_session_repository import AcademicSessionRow
from app.repositories.invoice_repository import FeeInvoiceItemRow, FeeInvoiceRow
from app.repositories.payment_repository import OutstandingInvoiceRow, PaymentAllocationMetaRow, PaymentHistoryRecordRow
from app.repositories.receipt_repository import ReceiptRecordRow
from app.repositories.student_repository import StudentRow
from app.services.invoice_document_service import InvoiceDocumentService
from app.services.invoice_service import serialize_invoice
from app.services.payment_service import _serialize_outstanding_invoice, _serialize_payment_record
from app.services.receipt_service import ReceiptService

SCH_A = "11111111-1111-4111-8111-111111111111"
ADMIN_A = "33333333-3333-4333-8333-333333333331"
CASHIER_A = "33333333-3333-4333-8333-333333333332"
TEACHER_A = "33333333-3333-4333-8333-333333333333"
AY_26 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1"
STU_1 = "55555555-5555-4555-8555-555555555501"
INV_1 = "88888888-0000-4000-8000-000000000001"
PAY_1 = "77777777-0000-4000-8000-000000000001"
RCT_1 = "66666666-0000-4000-8000-000000000001"


class _FakeTxDB:
    @contextmanager
    def transaction(self):
        class _Cur:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return None

        class _Conn:
            def cursor(self):
                return _Cur()

        yield _Conn()

    @contextmanager
    def connection(self):
        with self.transaction() as c:
            yield c


def _make_partial_advance_invoice() -> FeeInvoiceRow:
    return FeeInvoiceRow(
        id=INV_1,
        school_id=SCH_A,
        invoice_no="ES5-1002-INV-000001",
        student_id=STU_1,
        academic_year_id=AY_26,
        academic_year_code="2026-27",
        enrollment_id="eeeeeeee-eeee-4eee-8eee-eeeeeeeeeee1",
        class_id="cccccccc-cccc-4ccc-8ccc-ccccccccccc1",
        class_code="CLASS1",
        class_name="CLASS1",
        section_name="A",
        billing_period="2026-12",
        billing_period_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1",
        structure_set_id="ffffffff-ffff-4fff-8fff-fffffffffff1",
        generation_batch_id="99999999-0000-4000-8000-000000000001",
        idempotency_key="idem-1",
        pdf_file_id=None,
        issue_date=date(2026, 12, 16),
        due_date=date(2026, 12, 16),
        subtotal_amount=Decimal("2700.00"),
        discount_amount=Decimal("0.00"),
        fine_amount=Decimal("0.00"),
        total_amount=Decimal("2700.00"),
        paid_amount=Decimal("0.00"),
        adjusted_amount=Decimal("500.00"),
        status="PARTIAL",
        notes=None,
        calculation_policy_snapshot={"mid_session_policy": "FULL_PERIOD"},
        previous_outstanding_snapshot=Decimal("0.00"),
        created_by=ADMIN_A,
        created_at=datetime(2026, 12, 16, tzinfo=timezone.utc),
        updated_at=datetime(2026, 12, 16, tzinfo=timezone.utc),
        student_code="ES5-1002-S-0001",
        student_name="Aarav Sharma",
        branding_snapshot={
            "school_id": SCH_A,
            "school_code": "ES5-1002",
            "school_name": "IndicPro Model School",
            "udise_code": "09123456789",
            "official_phone": "9999999999",
            "official_email": "office@es5.edu.in",
            "principal_name": "Dr. A. Verma",
            "address": {"display": "Lucknow, UP"},
            "branding": {
                "show_logo": True,
                "show_udise_code": True,
                "show_contact_info": True,
                "authorized_signatory_designation": "Principal",
                "report_footer_text": "Official School Copy",
                "receipt_declaration": "Subject to verification.",
            },
        },
    )


def test_invoice_document_data_and_serializers_reconcile_2700_500_2200():
    inv = _make_partial_advance_invoice()
    items = [
        FeeInvoiceItemRow(
            id="it-1", school_id=SCH_A, invoice_id=INV_1, fee_head_id="h-adm",
            fee_head_code="ADMISSION", fee_head_name="Admission Fee", fee_frequency="ONE_TIME",
            description="Admission Fee (2026-12)", quantity=1,
            unit_amount=Decimal("1500.00"), discount_amount=Decimal("0.00"), net_amount=Decimal("1500.00"),
            billing_obligation_key="ONE_TIME", is_one_time_charge=True, is_active_charge=True,
            source_structure_id=None, source_structure_set_id=None, source_assignment_id=None,
            concession_snapshot=[], calculation_snapshot={},
        ),
        FeeInvoiceItemRow(
            id="it-2", school_id=SCH_A, invoice_id=INV_1, fee_head_id="h-tui",
            fee_head_code="TUITION", fee_head_name="Monthly Tuition Fee", fee_frequency="MONTHLY",
            description="Monthly Tuition Fee (2026-12)", quantity=1,
            unit_amount=Decimal("1200.00"), discount_amount=Decimal("0.00"), net_amount=Decimal("1200.00"),
            billing_obligation_key="MONTHLY:2026-12", is_one_time_charge=False, is_active_charge=True,
            source_structure_id=None, source_structure_set_id=None, source_assignment_id=None,
            concession_snapshot=[], calculation_snapshot={},
        ),
    ]

    class _StubInvRepo:
        def get_invoice_by_id(self, cur, sid, iid):
            return inv if sid == SCH_A and iid == INV_1 else None

        def list_invoice_items(self, cur, sid, iid):
            return items

        def get_student_account_summary(self, cur, *, school_id, student_id, current_year_id):
            return {
                "current_demand": Decimal("2700.00"),
                "total_collected": Decimal("0.00"),
                "total_adjusted": Decimal("500.00"),
                "total_settled": Decimal("500.00"),
                "current_outstanding": Decimal("2200.00"),
                "previous_outstanding": Decimal("0.00"),
                "total_outstanding": Decimal("2200.00"),
                "advance_credit": Decimal("0.00"),
                "net_account_balance": Decimal("2200.00"),
            }

    class _StubStuRepo:
        def get_by_id(self, cur, sid, stu_id):
            return StudentRow(
                id=STU_1, school_id=SCH_A, student_code="ES5-1002-S-0001", admission_no="ADM-001",
                admission_application_id=None,
                first_name="Aarav", middle_name=None, last_name="Sharma", full_name="Aarav Sharma",
                date_of_birth=date(2019, 5, 1), gender="MALE", blood_group=None, nationality="Indian",
                category=None, religion=None, identification_mark=None, aadhaar_last4=None,
                mobile=None, email=None,
                previous_school=None, previous_school_address=None, previous_class=None,
                previous_education_board=None, tc_number=None, tc_date=None,
                pen_number=None, apaar_id=None, admission_type="NEW",
                transport_required=False, hostel_required=False,
                address=None, current_address_line1=None, current_address_line2=None,
                current_village_locality=None, city=None, current_district=None,
                state=None, pincode=None, current_country=None,
                same_as_current_address=True,
                permanent_address_line1=None, permanent_address_line2=None,
                permanent_village_locality=None, permanent_city=None, permanent_district=None,
                permanent_state=None, permanent_pincode=None, permanent_country=None,
                admission_date=date(2026, 12, 12), photo_file_id=None,
                status="ACTIVE", lifecycle_effective_date=None, lifecycle_reason=None,
                is_test=True, created_at=None, updated_at=None,
            )

    class _StubSessionRepo:
        def get_by_id(self, cur, sid, ay_id):
            return AcademicSessionRow(
                id=AY_26, school_id=SCH_A, year_code="2026-27", name="2026-27",
                start_date=date(2026, 4, 1), end_date=date(2027, 3, 31),
                is_current=True, status="ACTIVE", created_at=None, updated_at=None,
            )

    class _StubAudit:
        def insert_erp_audit(self, cur, **kw):
            return None

    app = create_app("testing")
    doc_svc = InvoiceDocumentService(
        db=_FakeTxDB(),
        inv_repo=_StubInvRepo(),
        student_repo=_StubStuRepo(),
        session_repo=_StubSessionRepo(),
        audit_repo=_StubAudit(),
    )
    ident = AuthenticatedERPIdentity(
        user_id=ADMIN_A, school_id=SCH_A, school_code="ES5-1002", identity_type="LEGACY_STAFF",
        role="TEACHER_ADMIN", user_code="ADM-1", full_name="Admin", session_channel="STANDARD",
    )
    tok, _ = app.extensions["token_service"].issue_access_token(
        user_id=ident.user_id, school_id=ident.school_id, identity_type=ident.identity_type,
        role=ident.role, token_version=ident.token_version, session_channel="STANDARD",
    )

    class _Auth:
        def verify_active_erp_identity(self, claims):
            return ident

    class _Ent:
        def assert_access(self, **kw):
            return None

    app.extensions["auth_service"] = _Auth()
    app.extensions["entitlement_service"] = _Ent()
    app.extensions["invoice_document_service"] = doc_svc

    resp = app.test_client().get(
        f"/api/erp/billing/invoices/{INV_1}/document-data",
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert resp.status_code == 200
    d = resp.get_json()["data"]
    assert d["academic_session"]["year_code"] == "2026-27"
    assert d["invoice"]["billing_period"] == "2026-12"
    assert d["invoice"]["final_total_amount"] == "2700.00"
    assert d["invoice"]["paid_amount"] == "0.00"
    assert d["invoice"]["adjusted_amount"] == "500.00"
    assert d["invoice"]["total_settled_amount"] == "500.00"
    assert d["invoice"]["invoice_balance_due"] == "2200.00"
    assert d["current_account_summary"]["total_adjusted"] == "500.00"
    assert d["current_account_summary"]["total_settled"] == "500.00"

    # Also verify serialize_invoice & _serialize_outstanding_invoice stay aligned
    s_inv = serialize_invoice(inv, items)
    assert s_inv["total_amount"] == "2700.00"
    assert s_inv["paid_amount"] == "0.00"
    assert s_inv["adjusted_amount"] == "500.00"
    assert s_inv["total_settled_amount"] == "500.00"
    assert s_inv["outstanding_amount"] == "2200.00"

    out_row = OutstandingInvoiceRow(
        id=INV_1, school_id=SCH_A, student_id=STU_1, invoice_no="ES5-1002-INV-000001",
        academic_year_id=AY_26, academic_year_code="2026-27", academic_year_name="2026-27",
        academic_year_start_date=date(2026, 4, 1),
        billing_period="2026-12", issue_date=date(2026, 12, 16), due_date=date(2026, 12, 16),
        total_amount=Decimal("2700.00"), paid_amount=Decimal("0.00"), adjusted_amount=Decimal("500.00"),
        status="PARTIAL", updated_at=datetime(2026, 12, 16, tzinfo=timezone.utc),
    )
    s_out = _serialize_outstanding_invoice(out_row, current_year_id=AY_26, as_of_date=date(2026, 12, 16))
    assert s_out["adjusted_amount"] == "500.00"
    assert s_out["total_settled_amount"] == "500.00"
    assert s_out["remaining_amount"] == "2200.00"


def test_advance_only_payment_history_exposes_total_and_receipt_number():
    row = PaymentHistoryRecordRow(
        id=PAY_1, school_id=SCH_A, payment_no="ES5-1002-PAY-000001",
        primary_student_id=STU_1, student_code="ES5-1002-S-0001",
        student_admission_no="ADM-001", student_name="Aarav Sharma",
        is_family_payment=False, academic_year_id=AY_26, academic_year_code="2026-27",
        academic_year_name="2026-27", total_amount=Decimal("500.00"),
        allocated_amount=Decimal("0.00"), advance_amount=Decimal("500.00"),
        refunded_amount=Decimal("0.00"), payment_mode="CASH",
        instrument_ref=None, instrument_date=None, bank_name=None,
        status="COMPLETED", collected_by=ADMIN_A, collected_by_role="TEACHER_ADMIN",
        collector_name="Admin", collector_code="ADM-1",
        paid_at=datetime(2026, 12, 10, tzinfo=timezone.utc), remarks=None,
        reversed_at=None, reversal_reason=None,
        receipt_id=RCT_1, receipt_no="ES5-1002-RCT-000001", receipt_status="ISSUED",
        receipt_payer_name="Rajesh Sharma", receipt_issued_at=datetime(2026, 12, 10, tzinfo=timezone.utc),
        payer_guardian_id=None, guardian_name=None,
        advance_student_id=STU_1, advance_student_code="ES5-1002-S-0001",
        advance_student_admission_no="ADM-001", advance_student_name="Aarav Sharma",
        advance_credit_id="adv-1", advance_credit_status="UTILIZED",
        advance_credit_utilized_amount=Decimal("500.00"),
        advance_credit_refunded_amount=Decimal("0.00"),
        advance_credit_reversed_amount=Decimal("0.00"),
    )
    ser = _serialize_payment_record(row, [], filter_student_id=STU_1)
    assert ser["receipt_id"] == RCT_1
    assert ser["receipt_no"] == "ES5-1002-RCT-000001"
    assert ser["is_advance_only"] is True
    assert ser["student_allocated_amount"] == "0.00"
    assert ser["student_advance_amount"] == "500.00"
    assert ser["student_total_attributed_amount"] == "500.00"


def test_receipts_list_and_document_data_advance_vs_payment_cashier_rbac_and_reprint():
    RCT_2 = "66666666-0000-4000-8000-000000000002"
    PAY_2 = "77777777-0000-4000-8000-000000000002"
    brand_snap = {
        "school_id": SCH_A,
        "school_code": "ES5-1002",
        "school_name": "IndicPro Test School",
        "udise_code": "09123456789",
        "branding": {
            "branding_version": 2,
            "show_logo": False,
            "show_udise_code": True,
            "report_footer_text": "Official School Receipt",
            "authorized_signatory_designation": "Accounts Officer",
        },
    }
    rcp_adv = ReceiptRecordRow(
        id=RCT_1, school_id=SCH_A, receipt_no="ES5-1002-RCP-000001", payment_id=PAY_1,
        payer_name="Rajesh Sharma", total_amount=Decimal("500.00"), status="ACTIVE",
        void_reason=None, voided_by=None, voided_at=None, issued_by=CASHIER_A,
        issued_at=datetime(2026, 12, 10, tzinfo=timezone.utc), pdf_file_id=None,
        payment_no="ES5-1002-PAY-000001", payment_mode="CASH", payment_status="COMPLETED",
        payment_allocated_amount=Decimal("0.00"), payment_advance_amount=Decimal("500.00"),
        payment_refunded_amount=Decimal("0.00"), is_family_payment=False,
        payer_guardian_id=None, guardian_name=None,
        primary_student_id=STU_1, student_code="ES5-1002-S-0001",
        student_admission_no="ADM-001", student_name="Aarav Sharma",
        advance_student_id=STU_1, advance_student_code="ES5-1002-S-0001",
        advance_student_admission_no="ADM-001", advance_student_name="Aarav Sharma",
        academic_year_id=AY_26, academic_year_code="2026-27", academic_year_name="2026-27",
        instrument_ref=None, instrument_date=None, bank_name=None, remarks="Advance deposit",
        collected_by=CASHIER_A, collected_by_role="CASHIER",
        collector_name="Sunita Cashier", collector_code="CSH-01",
        paid_at=datetime(2026, 12, 10, tzinfo=timezone.utc),
        reversed_at=None, reversal_reason=None,
        advance_credit_id="adv-1", advance_credit_status="UTILIZED",
        advance_credit_utilized_amount=Decimal("500.00"),
        advance_credit_refunded_amount=Decimal("0.00"),
        advance_credit_reversed_amount=Decimal("0.00"),
        payment_total_amount=Decimal("500.00"),
        allocation_snapshot=[],
        payment_snapshot={"payment_no": "ES5-1002-PAY-000001", "payment_mode": "CASH", "is_advance_only": True},
        branding_snapshot=brand_snap,
    )
    rcp_fee = ReceiptRecordRow(
        id=RCT_2, school_id=SCH_A, receipt_no="ES5-1002-RCP-000002", payment_id=PAY_2,
        payer_name="Rajesh Sharma", total_amount=Decimal("2200.00"), status="ACTIVE",
        void_reason=None, voided_by=None, voided_at=None, issued_by=ADMIN_A,
        issued_at=datetime(2026, 12, 16, tzinfo=timezone.utc), pdf_file_id=None,
        payment_no="ES5-1002-PAY-000002", payment_mode="UPI", payment_status="COMPLETED",
        payment_allocated_amount=Decimal("2200.00"), payment_advance_amount=Decimal("0.00"),
        payment_refunded_amount=Decimal("0.00"), is_family_payment=False,
        payer_guardian_id=None, guardian_name=None,
        primary_student_id=STU_1, student_code="ES5-1002-S-0001",
        student_admission_no="ADM-001", student_name="Aarav Sharma",
        advance_student_id=None, advance_student_code=None,
        advance_student_admission_no=None, advance_student_name=None,
        academic_year_id=AY_26, academic_year_code="2026-27", academic_year_name="2026-27",
        instrument_ref="UTR998877", instrument_date=None, bank_name=None, remarks="Remaining bill",
        collected_by=ADMIN_A, collected_by_role="TEACHER_ADMIN",
        collector_name="Admin User", collector_code="ADM-1",
        paid_at=datetime(2026, 12, 16, tzinfo=timezone.utc),
        reversed_at=None, reversal_reason=None,
        payment_total_amount=Decimal("2200.00"),
        allocation_snapshot=[
            {
                "invoice_id": INV_1, "invoice_no": "ES5-1002-INV-000001",
                "student_id": STU_1, "student_name": "Aarav Sharma",
                "academic_year_id": AY_26, "academic_year_code": "2026-27",
                "billing_period": "2026-12", "invoice_total_amount": "2700.00",
                "paid_before": "0.00", "adjusted_amount": "500.00",
                "remaining_before": "2200.00", "allocated_amount": "2200.00",
                "paid_after": "2200.00", "remaining_after": "0.00",
            }
        ],
        payment_snapshot={"payment_no": "ES5-1002-PAY-000002", "payment_mode": "UPI"},
        branding_snapshot=brand_snap,
    )
    rows = [rcp_fee, rcp_adv]
    recorded_cashier_filters: list[str | None] = []

    class _StubReceiptRepo:
        def _filtered(self, filters):
            recorded_cashier_filters.append(filters.get("cashier_actor_id"))
            cid = filters.get("cashier_actor_id")
            return [r for r in rows if cid is None or (r.collected_by == cid and r.collected_by_role == "CASHIER")]

        def count_receipts(self, cur, **filters):
            return len(self._filtered(filters))

        def list_receipts(self, cur, **filters):
            return self._filtered(filters)

        def get_receipt_detail(self, cur, *, school_id, receipt_id, cashier_actor_id=None):
            recorded_cashier_filters.append(cashier_actor_id)
            for r in rows:
                if r.school_id == school_id and r.id == receipt_id:
                    if cashier_actor_id is not None and not (r.collected_by == cashier_actor_id and r.collected_by_role == "CASHIER"):
                        return None
                    return r
            return None

        def list_refund_summaries_for_payment(self, cur, *, school_id, payment_id):
            return []

        def list_invoice_items_by_invoice_ids(self, cur, *, school_id, invoice_ids):
            if INV_1 in invoice_ids:
                return {
                    INV_1: [
                        {"fee_head_name": "Admission Fee", "net_amount": "1500.00"},
                        {"fee_head_name": "Tuition Fee", "net_amount": "1200.00"},
                    ]
                }
            return {}

        def get_advance_available_by_students(self, cur, school_id, student_ids):
            return {STU_1: Decimal("0.00")}

    class _StubPayRepo:
        def get_allocation_metadata_for_payments(self, cur, *, school_id, payment_ids):
            out = []
            if PAY_2 in payment_ids:
                out.append(
                    PaymentAllocationMetaRow(
                        payment_id=PAY_2, student_id=STU_1,
                        academic_year_id=AY_26, academic_year_code="2026-27",
                        academic_year_name="2026-27", allocated_amount=Decimal("2200.00"),
                    )
                )
            return out

        def get_current_academic_session(self, cur, school_id):
            return AcademicSessionRow(
                id=AY_26, school_id=school_id, year_code="2026-27", name="2026-27",
                start_date=date(2026, 4, 1), end_date=date(2027, 3, 31),
                is_current=True, status="ACTIVE", created_at=None, updated_at=None,
            )

        def get_outstanding_summaries_for_students(self, cur, school_id, student_ids, current_year_id=None):
            return {STU_1: (0, Decimal("0.00"), Decimal("0.00"), Decimal("0.00"))}

    app = create_app("testing")
    app.extensions["receipt_service"] = ReceiptService(
        _FakeTxDB(), receipt_repo=_StubReceiptRepo(), payment_repo=_StubPayRepo()
    )

    class _Ent:
        def assert_access(self, **kw):
            return None

    active_ident: dict[str, AuthenticatedERPIdentity] = {}

    class _Auth:
        def verify_active_erp_identity(self, claims):
            return active_ident[claims.sub]

    app.extensions["entitlement_service"] = _Ent()
    app.extensions["auth_service"] = _Auth()

    def _tok(uid, role):
        ident = AuthenticatedERPIdentity(
            user_id=uid, school_id=SCH_A, school_code="ES5-1002", identity_type="LEGACY_STAFF",
            role=role, user_code=uid[-4:], full_name=role, session_channel="STANDARD",
        )
        active_ident[uid] = ident
        t, _ = app.extensions["token_service"].issue_access_token(
            user_id=ident.user_id, school_id=ident.school_id, identity_type=ident.identity_type,
            role=ident.role, token_version=ident.token_version, session_channel="STANDARD",
        )
        return {"Authorization": f"Bearer {t}"}

    client = app.test_client()
    # 1. Admin gets both receipts with populated top-level payment_no, payment_mode, and amounts
    r_list = client.get("/api/erp/payments/receipts", headers=_tok(ADMIN_A, "TEACHER_ADMIN"))
    assert r_list.status_code == 200
    items = r_list.get_json()["data"]["receipts"]
    by_no = {item["receipt_no"]: item for item in items}

    r1 = by_no["ES5-1002-RCP-000001"]
    assert r1["payment_no"] == "ES5-1002-PAY-000001"
    assert r1["payment_mode"] == "CASH"
    assert r1["total_amount"] == "500.00"
    assert r1["received_amount"] == "500.00"
    assert r1["allocated_amount"] == "0.00"
    assert r1["advance_amount"] == "500.00"
    assert r1["receipt_type"] == "ADVANCE_ONLY"
    assert r1["is_advance_only"] is True
    assert r1["student_name"] == "Aarav Sharma"
    assert r1["original_receipt_data"]["payment_no"] == "ES5-1002-PAY-000001"

    r2 = by_no["ES5-1002-RCP-000002"]
    assert r2["payment_no"] == "ES5-1002-PAY-000002"
    assert r2["payment_mode"] == "UPI"
    assert r2["total_amount"] == "2200.00"
    assert r2["received_amount"] == "2200.00"
    assert r2["allocated_amount"] == "2200.00"
    assert r2["advance_amount"] == "0.00"
    assert r2["receipt_type"] == "INVOICE_PAYMENT"
    assert r2["is_advance_only"] is False

    # 2. Original & Reprint document-data preserve identical financial figures and historical branding
    d1_orig = client.get(f"/api/erp/payments/receipts/{RCT_1}/document-data?reprint=false", headers=_tok(ADMIN_A, "TEACHER_ADMIN")).get_json()["data"]
    d1_rep = client.get(f"/api/erp/payments/receipts/{RCT_1}/document-data?reprint=true", headers=_tok(ADMIN_A, "TEACHER_ADMIN")).get_json()["data"]
    assert d1_orig["receipt"]["receipt_type"] == "ADVANCE_ONLY"
    assert d1_orig["receipt"]["total_received_amount"] == d1_rep["receipt"]["total_received_amount"] == "500.00"
    assert d1_orig["receipt"]["payment_no"] == d1_rep["receipt"]["payment_no"] == "ES5-1002-PAY-000001"
    assert d1_orig["current_status"]["advance_credit"]["utilized_amount"] == "500.00"
    assert d1_orig["document_metadata"]["presentation_mode"] == "ORIGINAL"
    assert d1_rep["document_metadata"]["presentation_mode"] == "REPRINT"
    assert d1_orig["school"]["branding"]["authorized_signatory_designation"] == "Accounts Officer"

    d2_rep = client.get(f"/api/erp/payments/receipts/{RCT_2}/document-data?reprint=true", headers=_tok(ADMIN_A, "TEACHER_ADMIN")).get_json()["data"]
    assert d2_rep["receipt"]["total_received_amount"] == "2200.00"
    assert d2_rep["receipt"]["allocated_amount"] == "2200.00"
    assert d2_rep["receipt"]["allocations"][0]["adjusted_amount"] == "500.00"
    assert d2_rep["reprint_policy"]["advance_utilization_separate"] is True

    # 3. Cashier sees only own receipt (RCP-000001) and cannot access admin receipt (RCP-000002); Teacher gets 403
    c_list = client.get("/api/erp/payments/receipts", headers=_tok(CASHIER_A, "CASHIER"))
    assert c_list.status_code == 200
    assert [x["receipt_no"] for x in c_list.get_json()["data"]["receipts"]] == ["ES5-1002-RCP-000001"]
    assert CASHIER_A in recorded_cashier_filters
    assert client.get(f"/api/erp/payments/receipts/{RCT_2}/document-data", headers=_tok(CASHIER_A, "CASHIER")).status_code == 404
    assert client.get("/api/erp/payments/receipts", headers=_tok(TEACHER_A, "TEACHER")).status_code == 403


def test_step14_4g8_nested_snapshot_class_session_family_history_and_2700_reconciliation():
    STU_2 = "55555555-5555-4555-8555-555555555502"
    PAY_FAM = "77777777-0000-4000-8000-000000000003"
    RCT_2 = "66666666-0000-4000-8000-000000000002"
    PAY_2 = "77777777-0000-4000-8000-000000000002"

    # 1. _serialize_payment_record school-wide vs student-filtered for family payment (3500 total = 2000 A + 1000 B + 500 A advance)
    fam_row = PaymentHistoryRecordRow(
        id=PAY_FAM, school_id=SCH_A, payment_no="ES5-1002-PAY-000003",
        primary_student_id=STU_1, student_code="ES5-1002-S-0001",
        student_admission_no="ADM-001", student_name="Aarav Sharma",
        is_family_payment=True, academic_year_id=AY_26, academic_year_code="2026-27",
        academic_year_name="2026-27", total_amount=Decimal("3500.00"),
        allocated_amount=Decimal("3000.00"), advance_amount=Decimal("500.00"),
        refunded_amount=Decimal("0.00"), payment_mode="UPI",
        instrument_ref="UTR-FAM-1", instrument_date=None, bank_name=None,
        status="COMPLETED", collected_by=ADMIN_A, collected_by_role="TEACHER_ADMIN",
        collector_name="Admin", collector_code="ADM-1",
        paid_at=datetime(2026, 12, 16, 12, 20, tzinfo=timezone.utc), remarks=None,
        reversed_at=None, reversal_reason=None,
        receipt_id=RCT_2, receipt_no="ES5-1002-RCP-000003", receipt_status="ACTIVE",
        receipt_payer_name="Rajesh Sharma", receipt_issued_at=datetime(2026, 12, 16, 12, 20, tzinfo=timezone.utc),
        payer_guardian_id="grd-1", guardian_name="Rajesh Sharma",
        advance_student_id=STU_1, advance_student_code="ES5-1002-S-0001",
        advance_student_admission_no="ADM-001", advance_student_name="Aarav Sharma",
    )
    fam_meta = [
        PaymentAllocationMetaRow(PAY_FAM, STU_1, AY_26, "2026-27", "2026-27", Decimal("2000.00")),
        PaymentAllocationMetaRow(PAY_FAM, STU_2, AY_26, "2026-27", "2026-27", Decimal("1000.00")),
    ]
    school_wide = _serialize_payment_record(fam_row, fam_meta, filter_student_id=None)
    assert school_wide["total_received_amount"] == "3500.00"
    assert school_wide["total_amount"] == "3500.00"
    assert school_wide["student_name"] == "Aarav Sharma"
    assert "student_total_attributed_amount" not in school_wide

    child_b = _serialize_payment_record(fam_row, fam_meta, filter_student_id=STU_2)
    assert child_b["student_allocated_amount"] == "1000.00"
    assert child_b["student_advance_amount"] == "0.00"
    assert child_b["student_total_attributed_amount"] == "1000.00"
    assert child_b["is_shared_family_collection"] is True

    # 2. Receipt document-data with realistic nested enrollment objects & 500 + 2200 = 2700 settled reconciliation
    brand_snap = {
        "school_id": SCH_A, "school_code": "ES5-1002", "school_name": "IndicPro Model School",
        "branding": {"branding_version": 1, "show_logo": False},
    }
    nested_student = {
        "student_id": STU_1,
        "student_code": "ES5-1002-S-0001",
        "admission_no": "ADM-001",
        "student_name": "Aarav Sharma",
        "current_class": {"id": "c1", "class_code": "CLASS1", "name": "Class 1"},
        "current_section": {"id": "s1", "name": "A"},
        "current_academic_session": {"id": AY_26, "year_code": "2026-27", "name": "2026-27"},
    }
    rcp_fee = ReceiptRecordRow(
        id=RCT_2, school_id=SCH_A, receipt_no="ES5-1002-RCP-000002", payment_id=PAY_2,
        payer_name="Rajesh Sharma", total_amount=Decimal("2200.00"), status="ACTIVE",
        void_reason=None, voided_by=None, voided_at=None, issued_by=ADMIN_A,
        issued_at=datetime(2026, 12, 16, 12, 20, tzinfo=timezone.utc), pdf_file_id=None,
        payment_no="ES5-1002-PAY-000002", payment_mode="UPI", payment_status="COMPLETED",
        payment_allocated_amount=Decimal("2200.00"), payment_advance_amount=Decimal("0.00"),
        payment_refunded_amount=Decimal("0.00"), is_family_payment=False,
        payer_guardian_id=None, guardian_name=None,
        primary_student_id=STU_1, student_code="ES5-1002-S-0001",
        student_admission_no="ADM-001", student_name="Aarav Sharma",
        advance_student_id=None, advance_student_code=None,
        advance_student_admission_no=None, advance_student_name=None,
        academic_year_id=AY_26, academic_year_code="2026-27", academic_year_name="2026-27",
        instrument_ref="UTR2200", instrument_date=None, bank_name=None, remarks="Remaining fee",
        collected_by=ADMIN_A, collected_by_role="TEACHER_ADMIN",
        collector_name="Admin User", collector_code="ADM-1",
        paid_at=datetime(2026, 12, 16, 12, 20, tzinfo=timezone.utc),
        reversed_at=None, reversal_reason=None,
        payment_total_amount=Decimal("2200.00"),
        allocation_snapshot=[
            {
                "invoice_id": INV_1, "invoice_no": "ES5-1002-INV-000001",
                "student_id": STU_1, "student_name": "Aarav Sharma",
                "academic_year_id": AY_26, "academic_year_code": "2026-27",
                "billing_period": "2026-12", "invoice_total_amount": "2700.00",
                "paid_before": "0.00", "adjusted_amount": "500.00",
                "remaining_before": "2200.00", "allocated_amount": "2200.00",
                "paid_after": "2200.00", "remaining_after": "0.00",
            }
        ],
        payment_snapshot={"payment_no": "ES5-1002-PAY-000002", "payment_mode": "UPI", "student": nested_student},
        branding_snapshot=brand_snap,
    )

    class _Repo2:
        def get_receipt_detail(self, cur, **kw):
            return rcp_fee

        def list_refund_summaries_for_payment(self, cur, **kw):
            return []

        def list_invoice_items_by_invoice_ids(self, cur, **kw):
            return {INV_1: [{"fee_head_name": "Admission Fee", "net_amount": "1500.00"}, {"fee_head_name": "Tuition Fee", "net_amount": "1200.00"}]}

        def get_advance_available_by_students(self, cur, sid, sids):
            return {STU_1: Decimal("0.00")}

    class _PayRepo2:
        def get_allocation_metadata_for_payments(self, cur, **kw):
            return [PaymentAllocationMetaRow(PAY_2, STU_1, AY_26, "2026-27", "2026-27", Decimal("2200.00"))]

        def get_current_academic_session(self, cur, sid):
            return AcademicSessionRow(AY_26, sid, "2026-27", "2026-27", date(2026, 4, 1), date(2027, 3, 31), True, "ACTIVE", None, None)

        def get_outstanding_summaries_for_students(self, cur, sid, sids, current_year_id=None):
            return {STU_1: (0, Decimal("0.00"), Decimal("0.00"), Decimal("0.00"))}

    svc = ReceiptService(_FakeTxDB(), receipt_repo=_Repo2(), payment_repo=_PayRepo2())
    doc = svc.get_receipt_document_data(school_id=SCH_A, actor_id=ADMIN_A, actor_role="TEACHER_ADMIN", receipt_id=RCT_2, reprint=False)
    assert doc["receipt"]["student"]["current_class"]["class_code"] == "CLASS1"
    assert doc["receipt"]["student"]["current_section"]["name"] == "A"
    assert doc["receipt"]["student"]["current_academic_session"]["year_code"] == "2026-27"
    assert doc["receipt"]["total_received_amount"] == "2200.00"
    assert doc["receipt"]["allocations"][0]["adjusted_amount"] == "500.00"
    assert doc["receipt"]["allocations"][0]["remaining_after"] == "0.00"
    assert doc["current_status"]["student_account_summaries"][0]["total_account_outstanding"] == "0.00"
