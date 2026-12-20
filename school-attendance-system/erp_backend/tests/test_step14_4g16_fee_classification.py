"""Step 14.4G.16 backend regression tests: Billing period horizon classification & additive summary breakdowns."""

from __future__ import annotations

import os
import sys
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
BACKEND_DIR = os.path.join(ROOT_DIR, "erp_backend")
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app.repositories.invoice_repository import FeeInvoiceRow
from app.repositories.payment_repository import (
    CurrentAcademicSessionRow,
    OutstandingInvoiceRow,
    StudentAdvanceSummaryRow,
    StudentPaymentIdentityRow,
    VerifiedFamilyGuardianRow,
    VerifiedFamilyMemberRow,
)
from app.services.billing_math import (
    PERIOD_BUCKET_CURRENT,
    PERIOD_BUCKET_PREVIOUS,
    PERIOD_BUCKET_UNKNOWN,
    PERIOD_BUCKET_UPCOMING,
    classify_invoice_period,
    summarize_classified_invoices,
)
from app.services.invoice_service import InvoiceService
from app.services.payment_service import PaymentService

SCH_A = "11111111-1111-4111-8111-111111111111"
STU_1 = "22222222-2222-4222-8222-222222222221"
STU_2 = "22222222-2222-4222-8222-222222222222"
GRD_1 = "33333333-3333-4333-8333-333333333331"
AY_CURR = "44444444-4444-4444-8444-444444444401"
AY_PREV = "44444444-4444-4444-8444-444444444400"
AY_NEXT = "44444444-4444-4444-8444-444444444402"


def _mk_out_row(
    inv_id: str,
    *,
    student_id: str = STU_1,
    ay_id: str = AY_CURR,
    ay_code: str = "2026-27",
    ay_start: date = date(2026, 4, 1),
    ay_end: date = date(2027, 3, 31),
    ay_status: str = "ACTIVE",
    period_code: str = "2027-01",
    bp_start: date | None = None,
    bp_end: date | None = None,
    bp_type: str | None = "MONTHLY",
    due_date: date = date(2027, 1, 10),
    total: str = "1200.00",
    paid: str = "0.00",
    adj: str = "0.00",
    status: str = "ISSUED",
) -> OutstandingInvoiceRow:
    return OutstandingInvoiceRow(
        id=inv_id,
        school_id=SCH_A,
        student_id=student_id,
        invoice_no=f"INV-{inv_id[:6]}",
        academic_year_id=ay_id,
        academic_year_code=ay_code,
        academic_year_name=ay_code,
        academic_year_start_date=ay_start,
        billing_period=period_code,
        issue_date=date(2026, 12, 19),
        due_date=due_date,
        total_amount=Decimal(total),
        paid_amount=Decimal(paid),
        adjusted_amount=Decimal(adj),
        status=status,
        updated_at=datetime(2026, 12, 19, tzinfo=timezone.utc),
        academic_year_end_date=ay_end,
        academic_year_status=ay_status,
        billing_period_start_date=bp_start,
        billing_period_end_date=bp_end,
        billing_period_type=bp_type,
    )


def test_scenario_a_december_19_2026_jan_feb_mar_upcoming():
    rows = [
        {"academic_year_id": AY_CURR, "billing_period": "2027-01", "remaining_amount": Decimal("1200.00")},
        {"academic_year_id": AY_CURR, "billing_period": "2027-02", "remaining_amount": Decimal("1200.00")},
        {"academic_year_id": AY_CURR, "billing_period": "2027-03", "remaining_amount": Decimal("1200.00")},
    ]
    res = summarize_classified_invoices(
        rows,
        as_of_date=date(2026, 12, 19),
        current_year_id=AY_CURR,
        current_year_start_date=date(2026, 4, 1),
    )
    assert res["previous_dues_outstanding"] == Decimal("0.00")
    assert res["current_month_outstanding"] == Decimal("0.00")
    assert res["total_payable_outstanding"] == Decimal("0.00")
    assert res["upcoming_outstanding"] == Decimal("3600.00")
    assert res["classification_complete"] is True


def test_scenario_b_january_2027_and_automatic_month_rollover():
    rows = [
        {"academic_year_id": AY_CURR, "billing_period": "2026-11", "remaining_amount": Decimal("500.00")},
        {"academic_year_id": AY_CURR, "billing_period": "2026-12", "remaining_amount": Decimal("1200.00")},
        {"academic_year_id": AY_CURR, "billing_period": "2027-01", "remaining_amount": Decimal("1200.00")},
        {"academic_year_id": AY_CURR, "billing_period": "2027-02", "remaining_amount": Decimal("1200.00")},
        {"academic_year_id": AY_CURR, "billing_period": "2027-03", "remaining_amount": Decimal("1200.00")},
    ]
    jan = summarize_classified_invoices(rows, as_of_date=date(2027, 1, 15), current_year_id=AY_CURR)
    assert jan["previous_dues_outstanding"] == Decimal("1700.00")
    assert jan["current_month_outstanding"] == Decimal("1200.00")
    assert jan["total_payable_outstanding"] == Decimal("2900.00")
    assert jan["upcoming_outstanding"] == Decimal("2400.00")
    assert jan["classification_complete"] is True

    # Automatic month rollover from Jan -> Feb without regenerating invoices
    feb = summarize_classified_invoices(rows, as_of_date=date(2027, 2, 1), current_year_id=AY_CURR)
    assert feb["previous_dues_outstanding"] == Decimal("2900.00")
    assert feb["current_month_outstanding"] == Decimal("1200.00")
    assert feb["total_payable_outstanding"] == Decimal("4100.00")
    assert feb["upcoming_outstanding"] == Decimal("1200.00")


def test_non_monthly_previous_future_session_and_missing_metadata():
    # Quarterly spanning Jan-Mar 2027 viewed in Jan 2027 -> CURRENT_MONTH (not duplicated)
    q4 = classify_invoice_period(
        as_of_date=date(2027, 1, 5),
        academic_year_id=AY_CURR,
        current_year_id=AY_CURR,
        billing_period="Q4-2026-27",
        period_start_date=date(2027, 1, 1),
        period_end_date=date(2027, 3, 31),
    )
    assert q4["period_bucket"] == PERIOD_BUCKET_CURRENT

    # Quarterly ending 2026-12-31 viewed in Jan 2027 -> PREVIOUS_DUES
    q3 = classify_invoice_period(
        as_of_date=date(2027, 1, 5),
        academic_year_id=AY_CURR,
        current_year_id=AY_CURR,
        billing_period="Q3-2026-27",
        period_start_date=date(2026, 10, 1),
        period_end_date=date(2026, 12, 31),
    )
    assert q3["period_bucket"] == PERIOD_BUCKET_PREVIOUS

    # Previous closed academic year -> PREVIOUS_DUES regardless of code
    prev_ay = classify_invoice_period(
        as_of_date=date(2026, 12, 19),
        academic_year_id=AY_PREV,
        current_year_id=AY_CURR,
        current_year_start_date=date(2026, 4, 1),
        academic_year_start_date=date(2025, 4, 1),
        academic_year_end_date=date(2026, 3, 31),
        academic_year_status="CLOSED",
        is_previous_session=True,
        billing_period="CUSTOM-2025",
    )
    assert prev_ay["period_bucket"] == PERIOD_BUCKET_PREVIOUS

    # Future UPCOMING session -> UPCOMING
    fut_ay = classify_invoice_period(
        as_of_date=date(2026, 12, 19),
        academic_year_id=AY_NEXT,
        current_year_id=AY_CURR,
        current_year_start_date=date(2026, 4, 1),
        academic_year_start_date=date(2027, 4, 1),
        academic_year_end_date=date(2028, 3, 31),
        academic_year_status="UPCOMING",
        is_previous_session=True,
        billing_period="ANNUAL-2027",
    )
    assert fut_ay["period_bucket"] == PERIOD_BUCKET_UPCOMING

    # Missing period dates for non-YYYY-MM custom period -> UNKNOWN & classification_complete=False
    unk = summarize_classified_invoices(
        [{"academic_year_id": AY_CURR, "billing_period": "CUSTOM-SPECIAL", "remaining_amount": Decimal("400.00")}],
        as_of_date=date(2026, 12, 19),
        current_year_id=AY_CURR,
    )
    assert unk["unclassified_outstanding"] == Decimal("400.00")
    assert unk["unclassified_count"] == 1
    assert unk["classification_complete"] is False


class _DummyConn:
    def cursor(self):
        return self

    def execute(self, *args, **kwargs):
        return None

    def fetchall(self):
        return []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _DummyDB:
    def connection(self):
        return _DummyConn()


class _FakePayRepo:
    def __init__(self, all_rows: list[OutstandingInvoiceRow]):
        self.all_rows = all_rows

    def get_student_payment_identity(self, cur, school_id, student_id):
        return StudentPaymentIdentityRow(student_id, school_id, "S-001", "ADM-01", "Aarav", "ACTIVE")

    def get_current_academic_session(self, cur, school_id):
        return CurrentAcademicSessionRow(AY_CURR, "2026-27", "2026-27", date(2026, 4, 1))

    def get_current_student_enrollment(self, cur, school_id, student_id):
        return None

    def get_student_outstanding_summary(self, cur, school_id, student_id, *, current_year_id=None):
        s_rows = [r for r in self.all_rows if r.student_id == student_id]
        tot = sum((r.total_amount - r.paid_amount - r.adjusted_amount for r in s_rows), Decimal("0.00"))
        curr = sum((r.total_amount - r.paid_amount - r.adjusted_amount for r in s_rows if r.academic_year_id == current_year_id), Decimal("0.00"))
        prev = sum((r.total_amount - r.paid_amount - r.adjusted_amount for r in s_rows if r.academic_year_id != current_year_id), Decimal("0.00"))
        return len(s_rows), tot, curr, prev

    def list_student_outstanding_invoices(self, cur, school_id, student_id, *, limit=50, offset=0):
        s_rows = [r for r in self.all_rows if r.student_id == student_id]
        return s_rows[offset : offset + limit]

    def list_all_outstanding_classification_rows(self, cur, school_id, student_ids):
        return [
            {
                "student_id": r.student_id,
                "academic_year_id": r.academic_year_id,
                "academic_year_start_date": r.academic_year_start_date,
                "academic_year_end_date": r.academic_year_end_date,
                "academic_year_status": r.academic_year_status,
                "billing_period": r.billing_period,
                "period_start_date": r.billing_period_start_date,
                "period_end_date": r.billing_period_end_date,
                "period_type": r.billing_period_type,
                "remaining_amount": r.total_amount - r.paid_amount - r.adjusted_amount,
            }
            for r in self.all_rows
            if r.student_id in student_ids
        ]

    def list_invoice_items_by_invoice_ids(self, cur, school_id, invoice_ids):
        return {}

    def get_family_guardian_minimal(self, cur, school_id, guardian_id):
        return VerifiedFamilyGuardianRow(guardian_id, school_id, "Rohan Parent", True)

    def list_active_family_members_for_guardians(self, cur, school_id, guardian_ids):
        return [
            VerifiedFamilyMemberRow(GRD_1, STU_1, "S-001", "ADM-01", "Aarav", "ACTIVE", "FATHER", True, True),
            VerifiedFamilyMemberRow(GRD_1, STU_2, "S-002", "ADM-02", "Diya", "ACTIVE", "FATHER", False, True),
        ]

    def get_outstanding_summaries_for_students(self, cur, school_id, student_ids, *, current_year_id=None):
        return {sid: self.get_student_outstanding_summary(cur, school_id, sid, current_year_id=current_year_id) for sid in student_ids}

    def get_current_enrollments_for_students(self, cur, school_id, student_ids):
        return {}

    def list_partitioned_outstanding_invoices_for_students(self, cur, school_id, student_ids, *, invoice_limit=50, invoice_offset=0):
        return {sid: [r for r in self.all_rows if r.student_id == sid][invoice_offset : invoice_offset + invoice_limit] for sid in student_ids}


def test_service_outstanding_guardian_and_statement_cover_all_pages():
    # Page limit=1 will return only 1 invoice, but summary MUST reflect all 5 Scenario B invoices!
    s1_rows = [
        _mk_out_row("i-nov", period_code="2026-11", total="1200.00", paid="700.00", status="PARTIAL", due_date=date(2026, 11, 10)),
        _mk_out_row("i-dec", period_code="2026-12", total="1200.00", due_date=date(2026, 12, 10)),
        _mk_out_row("i-jan", period_code="2027-01", total="1200.00", due_date=date(2027, 1, 10)),
        _mk_out_row("i-feb", period_code="2027-02", total="1200.00", due_date=date(2027, 2, 10)),
        _mk_out_row("i-mar", period_code="2027-03", total="1200.00", due_date=date(2027, 3, 10)),
    ]
    s2_rows = [
        _mk_out_row("i2-jan", student_id=STU_2, period_code="2027-01", total="1000.00", due_date=date(2027, 1, 10)),
        _mk_out_row("i2-feb", student_id=STU_2, period_code="2027-02", total="1000.00", due_date=date(2027, 2, 10)),
    ]
    repo = _FakePayRepo(s1_rows + s2_rows)
    svc = PaymentService(_DummyDB(), id_generator=None, payment_repo=repo)

    out = svc.get_student_outstanding_invoices(
        school_id=SCH_A,
        student_id=STU_1,
        limit=1,
        offset=0,
        as_of_date=date(2027, 1, 15),
    )
    assert out["pagination"]["has_more"] is True
    assert out["summary"]["previous_dues_outstanding"] == "1700.00"
    assert out["summary"]["current_month_outstanding"] == "1200.00"
    assert out["summary"]["total_payable_outstanding"] == "2900.00"
    assert out["summary"]["upcoming_outstanding"] == "2400.00"
    assert out["summary"]["total_outstanding"] == "5300.00"
    assert out["summary"]["classification_complete"] is True

    # On Dec 19, 2026: Jan+Feb+Mar are ALL UPCOMING (not overdue!)
    dec_out = svc.get_student_outstanding_invoices(
        school_id=SCH_A,
        student_id=STU_1,
        limit=10,
        offset=0,
        as_of_date=date(2026, 12, 19),
    )
    by_id = {x["invoice_id"]: x for x in dec_out["invoices"]}
    assert by_id["i-jan"]["period_bucket"] == "UPCOMING"
    assert by_id["i-jan"]["is_upcoming"] is True
    assert by_id["i-jan"]["is_overdue"] is False
    assert by_id["i-nov"]["period_bucket"] == "PREVIOUS_DUES"
    assert by_id["i-dec"]["period_bucket"] == "CURRENT_MONTH"
    assert dec_out["summary"]["previous_dues_outstanding"] == "500.00"
    assert dec_out["summary"]["current_month_outstanding"] == "1200.00"
    assert dec_out["summary"]["total_payable_outstanding"] == "1700.00"
    assert dec_out["summary"]["upcoming_outstanding"] == "3600.00"

    # Family summary across STU_1 + STU_2 even with invoice_limit=1
    fam = svc.get_guardian_family_outstanding(
        school_id=SCH_A,
        guardian_id=GRD_1,
        student_limit=10,
        invoice_limit=1,
        as_of_date=date(2027, 1, 15),
    )
    assert fam["family_summary"]["previous_dues_outstanding"] == "1700.00"
    assert fam["family_summary"]["current_month_outstanding"] == "2200.00"
    assert fam["family_summary"]["total_payable_outstanding"] == "3900.00"
    assert fam["family_summary"]["upcoming_outstanding"] == "3400.00"
    assert fam["family_summary"]["total_outstanding"] == "7300.00"
    assert fam["family_summary"]["classification_complete"] is True
