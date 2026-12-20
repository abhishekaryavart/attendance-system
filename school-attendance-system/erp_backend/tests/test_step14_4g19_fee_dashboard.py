"""Step 14.4G.19 Backend Regression Tests: Session/Month Fee Dashboard Summary & Reconciliation."""

from __future__ import annotations

import os
import sys
from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

ZERO = Decimal("0.00")

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)


SCH_A = "11111111-1111-4111-8111-111111111111"
SCH_B = "22222222-2222-4222-8222-222222222222"
ACT_ADMIN = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
ACT_CASHIER = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
AY_HIST = "00000000-0000-4000-8000-000000000025"
AY_ACT = "00000000-0000-4000-8000-000000000026"
AY_EMPTY = "00000000-0000-4000-8000-000000000027"
STU_1 = "55555555-5555-4555-8555-555555555501"
STU_2 = "55555555-5555-4555-8555-555555555502"


def _make_dashboard_service(*, server_now: datetime):
    from app.services.payment_reporting_service import PaymentReportingService

    # Scenarios in AY_ACT (2026-04-01 .. 2027-03-31, active on 2026-12-19 IST):
    # STU_1 has 3 invoices:
    #   inv-1 (2026-04): gross 4000, disc 300, net 3700; paid 3200 + adj 500 = 3700 settled (PAID)
    #   inv-2 (2026-12): gross 1500, disc 0, net 1500; paid 500 -> 1000 currently payable (PARTIAL)
    #   inv-3 (2027-01): gross 1200, disc 0, net 1200; paid 0 -> 1200 UPCOMING (ISSUED)
    # STU_2 has 2 invoices:
    #   inv-4 (2026-11): gross 1000, disc 100, net 900; paid 0 -> 900 currently payable (OVERDUE)
    #   inv-5 (2026-12): gross 800, disc 0, net 800; paid 800 -> 800 settled (PAID)
    # Total AY_ACT Demand:
    #   Gross = 4000+1500+1200+1000+800 = 8500.00
    #   Concession = 300+100 = 400.00
    #   Net Demand = 8100.00
    #   Settled = 3700+500+0+0+800 = 5000.00 (via payments=4500.00, via advance=500.00)
    #   Payable Dues = 1000 + 900 = 1900.00 (Prev 900 + Curr 1000)
    #   Upcoming = 1200.00
    #   Total Outstanding = 3100.00 (Net 8100 - Settled 5000 = 3100 exact!)
    #   Distinct students with outstanding = 2 (STU_1 has inv-2 & inv-3, STU_2 has inv-4)
    #   Distinct students with currently payable = 2
    sessions = [
        {
            "id": AY_ACT, "year_code": "2026-27", "name": "Session 2026-27",
            "start_date": date(2026, 4, 1), "end_date": date(2027, 3, 31),
            "status": "ACTIVE", "is_current": True,
        },
        {
            "id": AY_HIST, "year_code": "2025-26", "name": "Session 2025-26",
            "start_date": date(2025, 4, 1), "end_date": date(2026, 3, 31),
            "status": "CLOSED", "is_current": False,
        },
        {
            "id": AY_EMPTY, "year_code": "2027-28", "name": "Session 2027-28",
            "start_date": date(2027, 4, 1), "end_date": date(2028, 3, 31),
            "status": "UPCOMING", "is_current": False,
        },
    ]

    act_invoices = [
        ("inv-1", STU_1, AY_ACT, date(2026, 4, 1), date(2027, 3, 31), "ACTIVE", "2026-04", "MONTHLY", date(2026, 4, 1), date(2026, 4, 30), date(2026, 4, 5), date(2026, 4, 10), Decimal("4000.00"), Decimal("300.00"), Decimal("0.00"), Decimal("3700.00"), Decimal("3200.00"), Decimal("500.00"), "PAID"),
        ("inv-2", STU_1, AY_ACT, date(2026, 4, 1), date(2027, 3, 31), "ACTIVE", "2026-12", "MONTHLY", date(2026, 12, 1), date(2026, 12, 31), date(2026, 12, 1), date(2026, 12, 10), Decimal("1500.00"), Decimal("0.00"), Decimal("0.00"), Decimal("1500.00"), Decimal("500.00"), Decimal("0.00"), "PARTIAL"),
        ("inv-3", STU_1, AY_ACT, date(2026, 4, 1), date(2027, 3, 31), "ACTIVE", "2027-01", "MONTHLY", date(2027, 1, 1), date(2027, 1, 31), date(2026, 12, 19), date(2027, 1, 10), Decimal("1200.00"), Decimal("0.00"), Decimal("0.00"), Decimal("1200.00"), Decimal("0.00"), Decimal("0.00"), "ISSUED"),
        ("inv-4", STU_2, AY_ACT, date(2026, 4, 1), date(2027, 3, 31), "ACTIVE", "2026-11", "MONTHLY", date(2026, 11, 1), date(2026, 11, 30), date(2026, 11, 1), date(2026, 11, 10), Decimal("1000.00"), Decimal("100.00"), Decimal("0.00"), Decimal("900.00"), Decimal("0.00"), Decimal("0.00"), "OVERDUE"),
        ("inv-5", STU_2, AY_ACT, date(2026, 4, 1), date(2027, 3, 31), "ACTIVE", "2026-12", "MONTHLY", date(2026, 12, 1), date(2026, 12, 31), date(2026, 12, 1), date(2026, 12, 10), Decimal("800.00"), Decimal("0.00"), Decimal("0.00"), Decimal("800.00"), Decimal("800.00"), Decimal("0.00"), "PAID"),
    ]
    hist_invoices = [
        ("inv-h1", STU_1, AY_HIST, date(2025, 4, 1), date(2026, 3, 31), "CLOSED", "2026-03", "MONTHLY", date(2026, 3, 1), date(2026, 3, 31), date(2026, 3, 1), date(2026, 3, 10), Decimal("2000.00"), Decimal("0.00"), Decimal("0.00"), Decimal("2000.00"), Decimal("2000.00"), Decimal("0.00"), "PAID"),
    ]

    # Payments in AY_ACT (Note: pay-fam is a mixed-period/family payment sharing one receipt rct-2!)
    #   2026-04-10 pay-1 (rct-1, CASH): 3200 allocated to inv-1 (Apr) + 500 advance deposit = 3700
    #   2026-12-10 pay-2 (rct-2, UPI):  500 allocated to inv-2 (Dec) + 800 allocated to inv-5 (Dec) = 1300 (same payment_id & receipt_id across 2 slices!)
    #   2026-12-19 pay-3 (rct-3, BANK_TRANSFER): 200 refunded later -> test net = 5000 - 200 = 4800
    act_slices = [
        (date(2026, 4, 10), "pay-1", "rct-1", "CASH", "2026-04", Decimal("3200.00"), Decimal("0.00")),
        (date(2026, 4, 10), "pay-1", "rct-1", "CASH", None, Decimal("0.00"), Decimal("500.00")),
        (date(2026, 12, 10), "pay-2", "rct-2", "UPI", "2026-12", Decimal("500.00"), Decimal("0.00")),
        (date(2026, 12, 10), "pay-2", "rct-2", "UPI", "2026-12", Decimal("800.00"), Decimal("0.00")),
    ]
    act_refunds = [
        (date(2026, 12, 15), "CASH", 1, Decimal("200.00")),
    ]
    hist_slices = [
        (date(2026, 3, 12), "pay-h1", "rct-h1", "CASH", "2026-03", Decimal("2000.00"), Decimal("0.00")),
    ]

    class _Repo:
        def get_fee_dashboard_context(self, cur, *, school_id, academic_year_id=None):
            if school_id != SCH_A:
                return {"timezone": "Asia/Kolkata", "sessions": [], "selected_session": None, "session_not_found": bool(academic_year_id)}
            if academic_year_id is not None:
                sel = next((s for s in sessions if s["id"] == academic_year_id), None)
                return {"timezone": "Asia/Kolkata", "sessions": sessions, "selected_session": sel, "session_not_found": sel is None}
            return {"timezone": "Asia/Kolkata", "sessions": sessions, "selected_session": sessions[0], "session_not_found": False}

        def get_server_timestamp(self, cur):
            return server_now

        def query_fee_dashboard_data(self, cur, *, school_id, academic_year_id, include_portfolio, period_month_code, **kw):
            if academic_year_id == AY_EMPTY:
                return {
                    "invoice_rows": [], "available_advance_balance": ZERO, "collection_slice_rows": [],
                    "allocated_to_period_total": ZERO, "refund_rows": [], "reversal_rows": [],
                    "pending_cheque_count": 0, "pending_cheque_amount": ZERO, "recent_rows": [],
                }
            if academic_year_id == AY_HIST:
                return {
                    "invoice_rows": hist_invoices if include_portfolio else [],
                    "available_advance_balance": ZERO,
                    "collection_slice_rows": hist_slices,
                    "allocated_to_period_total": Decimal("2000.00") if period_month_code == "2026-03" else ZERO,
                    "refund_rows": [], "reversal_rows": [],
                    "pending_cheque_count": 0, "pending_cheque_amount": ZERO, "recent_rows": [],
                }
            return {
                "invoice_rows": act_invoices if include_portfolio else [],
                "available_advance_balance": Decimal("350.00"),
                "collection_slice_rows": act_slices,
                "allocated_to_period_total": Decimal("1300.00") if period_month_code == "2026-12" else Decimal("3200.00"),
                "refund_rows": act_refunds,
                "reversal_rows": [],
                "pending_cheque_count": 1,
                "pending_cheque_amount": Decimal("1000.00"),
                "recent_rows": [
                    ("pay-2", "rct-2", "RCP-000002", "PAY-000002", server_now, date(2026, 12, 10), "Parent 1", STU_1, "Deepak Kumar", "UPI", Decimal("1300.00"), True, False, "COMPLETED"),
                ],
            }

    class _Cur:
        def __enter__(self): return self
        def __exit__(self, *a): return False

    class _Conn:
        def cursor(self): return _Cur()

    class _Db:
        @contextmanager
        def connection(self): yield _Conn()

    class _Audit: pass
    class _IdGen: pass

    return PaymentReportingService(_Db(), id_generator=_IdGen(), repo=_Repo(), audit_repo=_Audit())


def test_step14_4g19_session_month_reconciliation_family_advance_cheques_and_isolation():
    from app.utils.exceptions import NotFoundError, ValidationError

    svc = _make_dashboard_service(server_now=datetime(2026, 12, 19, 10, 0, tzinfo=timezone.utc))

    # 1. Default FULL_SESSION selects ACTIVE 2026-27 & reconciles all 15 cards cleanly
    res = svc.get_fee_dashboard_summary(school_id=SCH_A, actor_id=ACT_ADMIN, actor_role="TEACHER_ADMIN")
    assert res["filters_applied"]["academic_year_id"] == AY_ACT
    assert res["portfolio_restricted"] is False
    c = res["cards"]
    assert c["gross_generated_demand"] == "8500.00"
    assert c["total_concessions"] == "400.00"
    assert c["net_generated_demand"] == "8100.00"
    assert c["total_fee_settled"] == "5000.00"
    assert c["settled_via_payments"] == "4500.00"
    assert c["settled_via_advance_utilization"] == "500.00"
    assert c["total_outstanding"] == "3100.00"  # 8100 - 5000 = 3100 exact
    assert c["currently_payable_dues"] == "1900.00"  # inv-2 (1000) + inv-4 (900)
    assert c["previous_dues_outstanding"] == "900.00"
    assert c["current_month_payable_outstanding"] == "1000.00"
    assert c["upcoming_outstanding"] == "1200.00"  # inv-3 (2027-01)
    assert c["students_with_outstanding"] == 2
    assert c["students_with_currently_payable_dues"] == 2

    # Collections: 3200 + 500 adv (Apr) + 1300 family split (Dec) = 5000 gross; refunds 200 -> 4800 net
    # Distinct receipts = 2 (family payment rct-2 counted once despite 2 sibling slices!)
    assert c["gross_collection"] == "5000.00"
    assert c["fresh_invoice_collections"] == "4500.00"
    assert c["advance_deposits_collected"] == "500.00"
    assert c["refunds_reversals_total"] == "200.00"
    assert c["net_collection"] == "4800.00"
    assert c["receipts_issued"] == 2
    assert c["payment_count"] == 2
    assert c["pending_cheques_count"] == 1
    assert c["pending_cheques_amount"] == "1000.00"
    assert c["available_advance_balance"] == "350.00"

    # Progress bar splits match Net 8100 -> Settled 5000, Payable 1900, Upcoming 1200
    pb = res["progress_bar"]
    assert pb["settled_amount"] == "5000.00"
    assert pb["currently_payable_dues"] == "1900.00"
    assert pb["upcoming_outstanding"] == "1200.00"
    assert abs((pb["settled_pct"] + pb["payable_pct"] + pb["upcoming_pct"]) - 100.0) <= 0.3

    # 2. MONTH_WISE filter (2026-12): demand & collection reflect December only, refund on Dec 15 deducted
    dec = svc.get_fee_dashboard_summary(
        school_id=SCH_A, actor_id=ACT_ADMIN, actor_role="TEACHER_ADMIN",
        filters={"academic_year_id": AY_ACT, "view_mode": "MONTH_WISE", "month": "2026-12"},
    )
    dc = dec["cards"]
    assert dc["gross_generated_demand"] == "2300.00"  # inv-2 (1500) + inv-5 (800)
    assert dc["total_fee_settled"] == "1300.00"
    assert dc["currently_payable_dues"] == "1000.00"
    assert dc["gross_collection"] == "1300.00"
    assert dc["refunds_reversals_total"] == "200.00"
    assert dc["net_collection"] == "1100.00"
    assert dc["allocated_to_period_invoices"] == "1300.00"

    # Month outside session rejected cleanly
    with pytest.raises(ValidationError):
        svc.get_fee_dashboard_summary(
            school_id=SCH_A, actor_id=ACT_ADMIN, actor_role="TEACHER_ADMIN",
            filters={"academic_year_id": AY_ACT, "view_mode": "MONTH_WISE", "month": "2025-12"},
        )

    # 3. Historical Session (AY_HIST)
    hist = svc.get_fee_dashboard_summary(
        school_id=SCH_A, actor_id=ACT_ADMIN, actor_role="TEACHER_ADMIN",
        filters={"academic_year_id": AY_HIST, "view_mode": "FULL_SESSION"},
    )
    assert hist["cards"]["net_generated_demand"] == "2000.00"
    assert hist["cards"]["total_outstanding"] == "0.00"
    assert hist["cards"]["students_with_outstanding"] == 0

    # 4. Empty Session (zero division / NaN safe)
    empty = svc.get_fee_dashboard_summary(
        school_id=SCH_A, actor_id=ACT_ADMIN, actor_role="TEACHER_ADMIN",
        filters={"academic_year_id": AY_EMPTY, "view_mode": "FULL_SESSION"},
    )
    assert empty["cards"]["gross_generated_demand"] == "0.00"
    assert empty["cards"]["net_collection"] == "0.00"
    assert empty["progress_bar"]["settled_pct"] == 0.0
    assert empty["charts"]["payment_modes"] == []

    # 5. CASHIER sees own collections/cheques ONLY; demand & school-wide outstanding portfolio restricted
    csh = svc.get_fee_dashboard_summary(school_id=SCH_A, actor_id=ACT_CASHIER, actor_role="CASHIER")
    assert csh["portfolio_restricted"] is True
    assert csh["cards"]["net_generated_demand"] is None
    assert csh["cards"]["total_outstanding"] is None
    assert csh["cards"]["gross_collection"] == "5000.00"

    # 6. Cross-school isolation
    with pytest.raises(NotFoundError):
        svc.get_fee_dashboard_summary(
            school_id=SCH_B, actor_id=ACT_ADMIN, actor_role="TEACHER_ADMIN",
            filters={"academic_year_id": AY_ACT},
        )


def test_step14_4g19_route_registered():
    from app import create_app

    app = create_app(
        config_name="testing",
        config_overrides={"ERP_DATABASE_URL": "postgresql://postgres:unused@127.0.0.1:59999/unused", "ERP_DB_CONNECT_TIMEOUT": 1},
        load_dotenv_file=False,
    )
    rules = {(r.rule, m) for r in app.url_map.iter_rules() for m in (r.methods or set())}
    assert ("/api/erp/payments/dashboard-summary", "GET") in rules
