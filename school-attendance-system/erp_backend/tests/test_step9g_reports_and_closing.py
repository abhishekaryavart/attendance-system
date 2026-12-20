"""Step 9G Offline Verification Suite — Collection Reports, Cashier Daily Closing, RBAC & Isolation."""

from __future__ import annotations

import copy
import os
import re
from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

import pytest

from app import create_app
from app.auth.authentication_service import AuthenticatedERPIdentity
from app.auth.permissions import FUTURE_PERMISSION_NAMESPACES, ROLE_PERMISSIONS, SCHOOL_ACTIVE_PERMISSIONS
from app.repositories.payment_reporting_repository import CashierClosingRow, PaymentReportingRepository
from app.services.billing_math import ZERO
from app.services.entitlement_service import EntitlementService
from app.services.id_generator import GeneratedBusinessID
from app.services.payment_reporting_service import PaymentReportingService

SCH_A = "11111111-1111-4111-8111-111111111111"
SCH_B = "22222222-2222-4222-8222-222222222222"

ADMIN_1 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1"
ADMIN_2 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2"
CASHIER_1 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1"
CASHIER_2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb2"
TEACHER_A = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
ACCOUNTANT_A = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
SUPER_ADMIN = "ffffffff-ffff-4fff-8fff-ffffffffffff"

AY_CURR = "10000000-0000-4000-8000-000000000002"
CLS_1 = "20000000-0000-4000-8000-000000000101"
CLS_2 = "20000000-0000-4000-8000-000000000102"
STU_1 = "30000000-0000-4000-8000-000000000001"
STU_2 = "30000000-0000-4000-8000-000000000002"


class _FakeCur:
    def __init__(self, db: "_FakeTxDB") -> None:
        self._db = db
        self.rowcount = 0

    def execute(self, sql: str, params: Any = None) -> None:
        self._db.executed_sql.append((" ".join(sql.split()), tuple(params or ())))

    def fetchone(self):
        return None

    def fetchall(self):
        return []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeConn:
    def __init__(self, db: "_FakeTxDB") -> None:
        self._db = db

    def cursor(self):
        return _FakeCur(self._db)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeTxDB:
    def __init__(self) -> None:
        self.executed_sql: list[tuple[str, tuple[Any, ...]]] = []
        self.transaction_count = 0
        self.snapshot_provider = None

    @contextmanager
    def connection(self):
        yield _FakeConn(self)

    @contextmanager
    def transaction(self):
        self.transaction_count += 1
        snap = self.snapshot_provider[0]() if self.snapshot_provider else None
        try:
            yield _FakeConn(self)
        except Exception:
            if self.snapshot_provider and snap is not None:
                self.snapshot_provider[1](snap)
            raise

    def close_all(self) -> None:
        return None


class _FakeRevokedRepo:
    def is_revoked(self, cur, jti: str) -> bool:
        return False


class _FakeIDGen:
    def __init__(self) -> None:
        self.seq = 0

    def next_id(self, cur, school_id: str, entity_type: str, *, require_active_school: bool = False):
        self.seq += 1
        return GeneratedBusinessID(f"SCHA-CLS-{self.seq:06d}", school_id, "SCHA", entity_type, self.seq)


class _FakeAuditRepo:
    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []
        self.fail_next = False

    def insert_erp_audit(self, cur, **kwargs) -> None:
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("Simulated audit DB failure inside transaction")
        self.entries.append(kwargs)


class _FakeEntitlement(EntitlementService):
    def __init__(self, db) -> None:
        super().__init__(db)
        self.school_states: dict[str, dict[str, Any]] = {}

    def get_effective_access(self, school_id: str, *, now=None) -> dict[str, Any]:
        return self.school_states[school_id]


def _access_state(*, payments_enabled: bool = True, erp_valid: bool = True) -> dict[str, Any]:
    return {
        "school": {"status": "ACTIVE"},
        "subscriptions": {
            "ERP": {
                "is_valid": erp_valid,
                "effective_status": "ACTIVE" if erp_valid else "EXPIRED",
                "grace_policy": None,
            }
        },
        "modules": {
            "PAYMENTS": {
                "module_key": "PAYMENTS",
                "subscription_scope": "ERP",
                "configured_enabled": payments_enabled,
            }
        },
        "features": {},
    }


class _InMemoryReportingRepo(PaymentReportingRepository):
    """Stores normalized payment/refund/closing datasets and audits SQL parameter shapes."""

    def __init__(self) -> None:
        self.payments: list[dict[str, Any]] = []
        self.refunds: list[dict[str, Any]] = []
        self.outstanding_rows: list[tuple[Any, ...]] = []
        self.advance_rows: list[tuple[Any, ...]] = []
        self.closings: dict[str, CashierClosingRow] = {}
        self.server_now = datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)
        self.actors = {
            (SCH_A, CASHIER_1, "CASHIER"): ("Cashier One", "CSH-001"),
            (SCH_A, CASHIER_2, "CASHIER"): ("Cashier Two", "CSH-002"),
            (SCH_A, ADMIN_1, "TEACHER_ADMIN"): ("Admin One", "ADM-001"),
            (SCH_A, ADMIN_2, "TEACHER_ADMIN"): ("Admin Two", "ADM-002"),
        }
        self.authorizers = {(SCH_A, ADMIN_1), (SCH_A, ADMIN_2), (SCH_A, ACCOUNTANT_A)}
        self._closing_seq = 0

    def get_server_timestamp(self, cur) -> datetime:
        return self.server_now

    def get_actor_identity_info(self, cur, school_id: str, actor_id: str, actor_role: str):
        return self.actors.get((school_id, actor_id, actor_role))

    def is_valid_correction_authorizer(self, cur, school_id: str, authorizer_id: str) -> bool:
        return (school_id, authorizer_id) in self.authorizers

    @staticmethod
    def _rec_date(p: dict[str, Any]) -> date | None:
        if p["status"] in ("PENDING", "FAILED"):
            return None
        if p["mode"] == "CHEQUE":
            if p.get("cleared_date") is None:
                return None
            return p["cleared_date"]
        return p["paid_date"]

    def _match_pay_scope(self, p: dict[str, Any], school_id: str, cashier_actor_id: str | None, filter_cashier_id: str | None) -> bool:
        if p["school_id"] != school_id:
            return False
        if cashier_actor_id is not None:
            return p["collected_by"] == cashier_actor_id and p["collected_by_role"] == "CASHIER"
        if filter_cashier_id is not None:
            return p["collected_by"] == filter_cashier_id
        return True

    def _query_student_attributed_flows(
        self,
        cur,
        *,
        school_id: str,
        cashier_actor_id: str | None,
        filter_cashier_id: str | None,
        from_date: date | None,
        to_date: date | None,
        academic_year_id: str | None,
        class_id: str | None,
        student_id: str | None,
        include_header_payment_metrics: bool,
    ) -> dict[str, Any]:
        # Run query string check on base dummy cursor before returning in-memory aggregated tuples
        gross_rows: list[tuple[Any, ...]] = []
        rev_rows: list[tuple[Any, ...]] = []
        refund_rows: list[tuple[Any, ...]] = []
        pend_cnt = 0
        pend_amt = ZERO

        for p in self.payments:
            if not self._match_pay_scope(p, school_id, cashier_actor_id, filter_cashier_id):
                continue
            if p["mode"] == "CHEQUE" and p["status"] == "PENDING":
                if (from_date is None or p["paid_date"] >= from_date) and (to_date is None or p["paid_date"] <= to_date):
                    pend_cnt += 1
                    pend_amt += p["total_amount"]
                continue

            rdt = self._rec_date(p)
            if rdt is not None and (from_date is None or rdt >= from_date) and (to_date is None or rdt <= to_date):
                if include_header_payment_metrics and student_id is None:
                    gross_rows.append((rdt, p["collected_by"], p["collected_by_role"], p["collector_name"], p["collector_code"], p["mode"], 1, p["total_amount"]))
                else:
                    for sl in p["slices"]:
                        if academic_year_id and sl["ay_id"] != academic_year_id:
                            continue
                        if class_id and sl["cls_id"] != class_id:
                            continue
                        if student_id and sl["student_id"] != student_id:
                            continue
                        gross_rows.append((
                            rdt, p["collected_by"], p["collected_by_role"], p["collector_name"], p["collector_code"], p["mode"],
                            1, sl["alloc_amt"] + sl["adv_amt"],
                            sl["student_id"], sl["student_code"], sl["admission_no"], sl["student_name"],
                            sl["cls_id"], sl["cls_code"], sl["cls_name"], sl["alloc_amt"], sl["adv_amt"],
                        ))

            # Reversals & post-clearance bounces on actual op date
            op_dt = p.get("reversed_date") if p["status"] == "REVERSED" else (p.get("bounced_date") if (p["status"] == "BOUNCED" and p.get("cleared_date") is not None) else None)
            if op_dt is not None and (from_date is None or op_dt >= from_date) and (to_date is None or op_dt <= to_date):
                if include_header_payment_metrics and student_id is None:
                    rev_rows.append((op_dt, p["status"], p["collected_by"], p["mode"], 1, p["total_amount"]))
                else:
                    for sl in p["slices"]:
                        if academic_year_id and sl["ay_id"] != academic_year_id:
                            continue
                        if class_id and sl["cls_id"] != class_id:
                            continue
                        if student_id and sl["student_id"] != student_id:
                            continue
                        rev_rows.append((op_dt, p["status"], p["collected_by"], p["mode"], 1, sl["alloc_amt"] + sl["adv_amt"], sl["student_id"], sl["cls_id"]))

        for rf in self.refunds:
            if rf["school_id"] != school_id or rf["status"] != "PROCESSED":
                continue
            p = next((x for x in self.payments if x["id"] == rf["payment_id"]), None)
            if not p or not self._match_pay_scope(p, school_id, cashier_actor_id, filter_cashier_id):
                continue
            pdt = rf["processed_date"]
            if (from_date and pdt < from_date) or (to_date and pdt > to_date):
                continue
            if academic_year_id and rf["ay_id"] != academic_year_id:
                continue
            if class_id and rf["cls_id"] != class_id:
                continue
            if student_id and rf["student_id"] != student_id:
                continue
            refund_rows.append((pdt, p["collected_by"], p["mode"], rf["refund_mode"], rf["student_id"], rf["cls_id"], 1, rf["amount"]))

        return {
            "gross_rows": gross_rows,
            "refund_rows": refund_rows,
            "reversal_rows": rev_rows,
            "pending_cheque_count": pend_cnt,
            "pending_cheque_amount": pend_amt,
            "is_slice": not (include_header_payment_metrics and student_id is None),
        }

    def query_outstanding_fees(self, cur, *, school_id, academic_year_id, class_id, student_id, overdue_only, limit, offset):
        matched = [r for r in self.outstanding_rows if (not class_id or r[4] == class_id) and (not student_id or r[0] == student_id)]
        tot_billed = sum((r[9] for r in matched), ZERO)
        tot_paid = sum((r[10] for r in matched), ZERO)
        tot_adj = sum((r[11] for r in matched), ZERO)
        tot_out = sum((r[12] for r in matched), ZERO)
        tot_ov = sum((r[13] for r in matched), ZERO)
        return {
            "summary": (len(matched), sum(r[8] for r in matched), tot_billed, tot_paid, tot_adj, tot_out, tot_ov),
            "total_count": len(matched),
            "rows": matched[offset : offset + limit],
        }

    def query_available_advances(self, cur, *, school_id, academic_year_id, class_id, student_id, limit, offset):
        matched = [r for r in self.advance_rows if (not class_id or r[5] == class_id) and (not student_id or r[0] == student_id)]
        return {
            "summary": (
                len(matched),
                sum(r[7] for r in matched),
                sum((r[8] for r in matched), ZERO),
                sum((r[9] for r in matched), ZERO),
                sum((r[10] for r in matched), ZERO),
                sum((r[11] for r in matched), ZERO),
                sum((r[12] for r in matched), ZERO),
            ),
            "total_count": len(matched),
            "rows": matched[offset : offset + limit],
        }

    def query_refunds_reversals_cheques(self, cur, *, school_id, cashier_actor_id, filter_cashier_id, from_date, to_date, academic_year_id, limit, offset):
        rf_rows = [
            (r["id"], r["refund_no"], r["payment_id"], r["payment_no"], r["student_id"], r["student_name"], r["amount"], r["refund_mode"], r["status"], r["reason"], r["processed_at"], r["created_at"])
            for r in self.refunds
            if r["school_id"] == school_id
        ]
        rv_rows = [
            (p["id"], p["payment_no"], p["mode"], p["total_amount"], p.get("reversal_reason"), p.get("reversed_at"), p["paid_at"])
            for p in self.payments
            if self._match_pay_scope(p, school_id, cashier_actor_id, filter_cashier_id) and p["status"] == "REVERSED"
        ]
        ch_rows = [
            (p["id"], p["payment_no"], p.get("cheque_no"), p.get("bank_name"), p.get("cheque_date"), p["total_amount"], p["status"], p.get("cleared_date"), p.get("bounced_date"), p.get("bounce_reason"), p["paid_at"])
            for p in self.payments
            if self._match_pay_scope(p, school_id, cashier_actor_id, filter_cashier_id) and p["mode"] == "CHEQUE"
        ]
        rf_sum = [("PROCESSED", len(rf_rows), sum((r[6] for r in rf_rows), ZERO))] if rf_rows else []
        ch_sum = []
        for p in self.payments:
            if self._match_pay_scope(p, school_id, cashier_actor_id, filter_cashier_id) and p["mode"] == "CHEQUE":
                ch_sum.append((p["status"], p.get("cleared_date") is not None, 1, p["total_amount"]))
        return {
            "refund_summary": rf_sum,
            "refund_rows": rf_rows[offset : offset + limit],
            "reversal_summary": (len(rv_rows), sum((r[3] for r in rv_rows), ZERO)),
            "reversal_rows": rv_rows[offset : offset + limit],
            "cheque_summary": ch_sum,
            "cheque_rows": ch_rows[offset : offset + limit],
        }

    def get_cash_closing_source_figures(self, cur, *, school_id: str, cashier_id: str, business_date: date) -> dict[str, Any]:
        super().get_cash_closing_source_figures(cur, school_id=school_id, cashier_id=cashier_id, business_date=business_date)
        cash_in = ZERO
        cash_cnt = 0
        cash_revs = ZERO
        cash_rev_cnt = 0
        non_cash: dict[str, dict[str, Any]] = {}
        non_cash_tot = ZERO
        pend_cnt = 0
        pend_amt = ZERO

        for p in self.payments:
            if p["school_id"] != school_id or p["collected_by"] != cashier_id:
                continue
            if p["mode"] == "CASH" and p["paid_date"] == business_date and p["status"] in ("COMPLETED", "PARTIALLY_REFUNDED", "REFUNDED", "REVERSED"):
                cash_in += p["total_amount"]
                cash_cnt += 1
                if p["status"] == "REVERSED" and p.get("reversed_date") == business_date:
                    cash_revs += p["total_amount"]
                    cash_rev_cnt += 1
            elif p["mode"] == "CHEQUE" and p["status"] == "PENDING" and p["paid_date"] == business_date:
                pend_cnt += 1
                pend_amt += p["total_amount"]
            elif p["mode"] != "CASH":
                rec = self._rec_date(p)
                if rec == business_date:
                    entry = non_cash.setdefault(p["mode"], {"count": 0, "amount": Decimal("0.00")})
                    entry["count"] += 1
                    entry["amount"] += p["total_amount"]
                    non_cash_tot += p["total_amount"]

        cash_refs = ZERO
        cash_ref_cnt = 0
        for rf in self.refunds:
            if rf["school_id"] == school_id and rf["status"] == "PROCESSED" and rf["refund_mode"] == "CASH" and rf.get("completed_by") == cashier_id and rf["processed_date"] == business_date:
                cash_refs += rf["amount"]
                cash_ref_cnt += 1

        formatted_nc = {m: {"count": v["count"], "amount": f"{v['amount']:.2f}"} for m, v in sorted(non_cash.items())}
        return {
            "cash_payment_count": cash_cnt,
            "confirmed_cash_collections": cash_in,
            "cash_refunds_amount": cash_refs,
            "same_day_cash_reversals_amount": cash_revs,
            "cash_refunds_outflow": cash_refs + cash_revs,
            "non_cash_summary_snapshot": {
                "informational_only": True,
                "excluded_from_physical_cash": True,
                "non_cash_total_amount": f"{non_cash_tot:.2f}",
                "non_cash_by_mode": formatted_nc,
                "pending_cheques_recorded": {"count": pend_cnt, "amount": f"{pend_amt:.2f}"},
                "cash_outflow_breakdown": {
                    "cash_refunds_processed": f"{cash_refs:.2f}",
                    "cash_refunds_count": cash_ref_cnt,
                    "same_day_cash_reversals": f"{cash_revs:.2f}",
                    "same_day_cash_reversals_count": cash_rev_cnt,
                },
            },
        }

    def get_closing_by_id(self, cur, school_id: str, closing_id: str, *, cashier_actor_id=None, for_update=False):
        c = self.closings.get(closing_id)
        if not c or c.school_id != school_id:
            return None
        if cashier_actor_id is not None and c.cashier_id != cashier_actor_id:
            return None
        return c

    def get_closing_by_cashier_date(self, cur, school_id: str, cashier_id: str, business_date: date):
        return next((c for c in self.closings.values() if c.school_id == school_id and c.cashier_id == cashier_id and c.business_date == business_date), None)

    def get_closing_by_idempotency_key(self, cur, school_id: str, idempotency_key: str):
        return next((c for c in self.closings.values() if c.school_id == school_id and c.idempotency_key == idempotency_key), None)

    def insert_cashier_closing(self, cur, **kw) -> str:
        self._closing_seq += 1
        cid = f"99000000-0000-4000-8000-{self._closing_seq:012d}"
        name, _ = self.actors.get((kw["school_id"], kw["cashier_id"], kw["cashier_role"]), (None, None))
        row = CashierClosingRow(
            id=cid,
            school_id=kw["school_id"],
            closing_no=kw["closing_no"],
            cashier_id=kw["cashier_id"],
            cashier_role=kw["cashier_role"],
            cashier_code=kw["cashier_code"],
            cashier_name=name,
            business_date=kw["business_date"],
            opening_cash_amount=kw["opening_cash_amount"],
            confirmed_cash_collections=kw["confirmed_cash_collections"],
            cash_refunds_outflow=kw["cash_refunds_outflow"],
            authorized_cash_corrections=kw["authorized_cash_corrections"],
            correction_reason=kw["correction_reason"],
            correction_authorized_by=kw["correction_authorized_by"],
            correction_authorized_by_name="Admin Two" if kw["correction_authorized_by"] else None,
            expected_closing_cash=kw["expected_closing_cash"],
            actual_counted_cash=kw["actual_counted_cash"],
            difference_amount=kw["difference_amount"],
            non_cash_summary_snapshot=kw["non_cash_summary_snapshot"],
            status="SUBMITTED",
            closing_remarks=kw["closing_remarks"],
            closed_at=kw["closed_at"],
            approved_by=None,
            approved_by_name=None,
            approved_by_code=None,
            approved_at=None,
            approval_remarks=None,
            idempotency_key=kw["idempotency_key"],
            created_at=kw["closed_at"],
            updated_at=kw["closed_at"],
        )
        self.closings[cid] = row
        return cid

    def approve_cashier_closing(self, cur, *, school_id, closing_id, approved_by, approved_at, approval_remarks) -> bool:
        c = self.closings.get(closing_id)
        if not c or c.school_id != school_id or c.status != "SUBMITTED":
            return False
        approver_name = c.cashier_name if c.cashier_id == approved_by else "Admin Two"
        approver_code = c.cashier_code if c.cashier_id == approved_by else "ADM-002"
        self.closings[closing_id] = CashierClosingRow(
            **{**c.__dict__, "status": "APPROVED", "approved_by": approved_by, "approved_by_name": approver_name, "approved_by_code": approver_code, "approved_at": approved_at, "approval_remarks": approval_remarks, "updated_at": approved_at}
        )
        return True

    def count_closings(self, cur, *, school_id, cashier_actor_id, filter_cashier_id, status, from_date, to_date) -> int:
        return len(self.list_closings(cur, school_id=school_id, cashier_actor_id=cashier_actor_id, filter_cashier_id=filter_cashier_id, status=status, from_date=from_date, to_date=to_date, limit=1000, offset=0))

    def list_closings(self, cur, *, school_id, cashier_actor_id, filter_cashier_id, status, from_date, to_date, limit, offset):
        out = [
            c for c in self.closings.values()
            if c.school_id == school_id
            and (cashier_actor_id is None or c.cashier_id == cashier_actor_id)
            and (filter_cashier_id is None or c.cashier_id == filter_cashier_id)
            and (status is None or c.status == status)
            and (from_date is None or c.business_date >= from_date)
            and (to_date is None or c.business_date <= to_date)
        ]
        out.sort(key=lambda x: (x.business_date, x.closed_at), reverse=True)
        return out[offset : offset + limit]


def _build_test_env():
    app = create_app(
        config_name="testing",
        config_overrides={
            "ERP_DATABASE_URL": "postgresql://postgres:unused@127.0.0.1:59999/unused",
            "ERP_DB_CONNECT_TIMEOUT": 1,
        },
        load_dotenv_file=False,
    )
    fake_db = _FakeTxDB()
    repo = _InMemoryReportingRepo()
    audit = _FakeAuditRepo()
    id_gen = _FakeIDGen()
    ent = _FakeEntitlement(fake_db)
    ent.school_states[SCH_A] = _access_state()
    ent.school_states[SCH_B] = _access_state()

    ts_dec7 = datetime(2026, 12, 7, 5, 0, tzinfo=timezone.utc)
    ts_dec8 = datetime(2026, 12, 8, 5, 0, tzinfo=timezone.utc)
    ts_dec9 = datetime(2026, 12, 9, 5, 0, tzinfo=timezone.utc)

    def _sl(sid, scode, sname, clsid, clsname, alloc, adv):
        return {
            "student_id": sid, "student_code": scode, "admission_no": f"ADM-{scode[-3:]}", "student_name": sname,
            "ay_id": AY_CURR, "cls_id": clsid, "cls_code": clsid[-3:], "cls_name": clsname,
            "alloc_amt": Decimal(alloc), "adv_amt": Decimal(adv),
        }

    repo.payments = [
        # Dec 7: CASH 1000.00 (CASHIER_1) — STU_1
        {"id": "51000000-0000-4000-8000-000000000001", "school_id": SCH_A, "payment_no": "SCHA-PAY-001", "mode": "CASH", "status": "PARTIALLY_REFUNDED", "total_amount": Decimal("1000.00"), "collected_by": CASHIER_1, "collected_by_role": "CASHIER", "collector_name": "Cashier One", "collector_code": "CSH-001", "paid_date": date(2026, 12, 7), "paid_at": ts_dec7, "slices": [_sl(STU_1, "STU-001", "Aarav", CLS_1, "Class 1", "1000.00", "0.00")]},
        # Dec 7: UPI Family payment 2000.00 (CASHIER_1) split 1200 STU_1 (CLS_1) + 800 STU_2 (CLS_2)
        {"id": "51000000-0000-4000-8000-000000000002", "school_id": SCH_A, "payment_no": "SCHA-PAY-002", "mode": "UPI", "status": "COMPLETED", "total_amount": Decimal("2000.00"), "collected_by": CASHIER_1, "collected_by_role": "CASHIER", "collector_name": "Cashier One", "collector_code": "CSH-001", "paid_date": date(2026, 12, 7), "paid_at": ts_dec7, "slices": [_sl(STU_1, "STU-001", "Aarav", CLS_1, "Class 1", "1200.00", "0.00"), _sl(STU_2, "STU-002", "Ananya", CLS_2, "Class 2", "800.00", "0.00")]},
        # Dec 7: CASHIER_2 PENDING cheque 750.00 — excluded from gross & net collections
        {"id": "51000000-0000-4000-8000-000000000003", "school_id": SCH_A, "payment_no": "SCHA-PAY-003", "mode": "CHEQUE", "status": "PENDING", "total_amount": Decimal("750.00"), "collected_by": CASHIER_2, "collected_by_role": "CASHIER", "collector_name": "Cashier Two", "collector_code": "CSH-002", "paid_date": date(2026, 12, 7), "paid_at": ts_dec7, "cheque_no": "CHQ-101", "bank_name": "SBI", "cheque_date": date(2026, 12, 6), "slices": [_sl(STU_1, "STU-001", "Aarav", CLS_1, "Class 1", "750.00", "0.00")]},
        # Dec 5 intake, Dec 7 CLEARANCE: CHEQUE 900.00 (CASHIER_1) — recognized on Dec 7!
        {"id": "51000000-0000-4000-8000-000000000004", "school_id": SCH_A, "payment_no": "SCHA-PAY-004", "mode": "CHEQUE", "status": "COMPLETED", "total_amount": Decimal("900.00"), "collected_by": CASHIER_1, "collected_by_role": "CASHIER", "collector_name": "Cashier One", "collector_code": "CSH-001", "paid_date": date(2026, 12, 5), "paid_at": ts_dec7, "cleared_date": date(2026, 12, 7), "cheque_no": "CHQ-102", "bank_name": "HDFC", "cheque_date": date(2026, 12, 4), "slices": [_sl(STU_2, "STU-002", "Ananya", CLS_2, "Class 2", "400.00", "500.00")]},
        # Dec 8: CASH 300.00 collected AND REVERSED same day (CASHIER_1) -> Dec 8 gross +300, reversals +300, net 0
        {"id": "51000000-0000-4000-8000-000000000005", "school_id": SCH_A, "payment_no": "SCHA-PAY-005", "mode": "CASH", "status": "REVERSED", "total_amount": Decimal("300.00"), "collected_by": CASHIER_1, "collected_by_role": "CASHIER", "collector_name": "Cashier One", "collector_code": "CSH-001", "paid_date": date(2026, 12, 8), "paid_at": ts_dec8, "reversed_date": date(2026, 12, 8), "reversed_at": ts_dec8, "reversal_reason": "Duplicate cash entry", "slices": [_sl(STU_1, "STU-001", "Aarav", CLS_1, "Class 1", "300.00", "0.00")]},
        # Dec 7 cleared CHEQUE 600.00, Dec 9 BOUNCED post-clearance (CASHIER_2) -> Dec 7 gross 600, Dec 9 bounced 600
        {"id": "51000000-0000-4000-8000-000000000006", "school_id": SCH_A, "payment_no": "SCHA-PAY-006", "mode": "CHEQUE", "status": "BOUNCED", "total_amount": Decimal("600.00"), "collected_by": CASHIER_2, "collected_by_role": "CASHIER", "collector_name": "Cashier Two", "collector_code": "CSH-002", "paid_date": date(2026, 12, 6), "paid_at": ts_dec7, "cleared_date": date(2026, 12, 7), "bounced_date": date(2026, 12, 9), "cheque_no": "CHQ-103", "bank_name": "ICICI", "cheque_date": date(2026, 12, 5), "bounce_reason": "Insufficient funds", "slices": [_sl(STU_2, "STU-002", "Ananya", CLS_2, "Class 2", "600.00", "0.00")]},
    ]
    repo.refunds = [
        {
            "id": "71000000-0000-4000-8000-000000000001",
            "school_id": SCH_A,
            "refund_no": "SCHA-REF-001",
            "payment_id": "51000000-0000-4000-8000-000000000001",
            "payment_no": "SCHA-PAY-001",
            "student_id": STU_1,
            "student_name": "Aarav",
            "ay_id": AY_CURR,
            "cls_id": CLS_1,
            "amount": Decimal("400.00"),
            "refund_mode": "CASH",
            "status": "PROCESSED",
            "reason": "Fee concession",
            "completed_by": ADMIN_1,
            "processed_date": date(2026, 12, 8),
            "processed_at": ts_dec8,
            "created_at": ts_dec8,
        }
    ]
    repo.outstanding_rows = [
        (STU_1, "STU-001", "ADM-001", "Aarav", CLS_1, "Class 1", AY_CURR, "2026-27", 1, Decimal("2200.00"), Decimal("1450.00"), Decimal("0.00"), Decimal("750.00"), Decimal("0.00"))
    ]
    repo.advance_rows = [
        (STU_2, "STU-002", "ADM-002", "Ananya", "ACTIVE", CLS_2, "Class 2", 1, Decimal("500.00"), Decimal("100.00"), Decimal("0.00"), Decimal("0.00"), Decimal("400.00"))
    ]

    def _take():
        return copy.deepcopy(repo.closings), copy.deepcopy(audit.entries), id_gen.seq, repo._closing_seq

    def _restore(s):
        repo.closings, audit.entries, id_gen.seq, repo._closing_seq = s

    fake_db.snapshot_provider = (_take, _restore)

    identities = {
        ADMIN_1: AuthenticatedERPIdentity(ADMIN_1, SCH_A, "SCHA", "LEGACY_STAFF", "TEACHER_ADMIN", "ADM-001", "Admin One"),
        ADMIN_2: AuthenticatedERPIdentity(ADMIN_2, SCH_A, "SCHA", "LEGACY_STAFF", "TEACHER_ADMIN", "ADM-002", "Admin Two"),
        CASHIER_1: AuthenticatedERPIdentity(CASHIER_1, SCH_A, "SCHA", "ERP_CASHIER", "CASHIER", "CSH-001", "Cashier One", 1),
        CASHIER_2: AuthenticatedERPIdentity(CASHIER_2, SCH_A, "SCHA", "ERP_CASHIER", "CASHIER", "CSH-002", "Cashier Two", 1),
        TEACHER_A: AuthenticatedERPIdentity(TEACHER_A, SCH_A, "SCHA", "LEGACY_STAFF", "TEACHER", "TCH-001", "Teacher A"),
        ACCOUNTANT_A: AuthenticatedERPIdentity(ACCOUNTANT_A, SCH_A, "SCHA", "LEGACY_STAFF", "ACCOUNTANT", "ACC-001", "Accountant A"),
        SUPER_ADMIN: AuthenticatedERPIdentity(SUPER_ADMIN, None, None, "PLATFORM_SUPER_ADMIN", "SUPER_ADMIN", "SA-001", "Super Admin", 1),
    }
    OTHER_ADM = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa99"
    identities[OTHER_ADM] = AuthenticatedERPIdentity(OTHER_ADM, SCH_B, "SCHB", "LEGACY_STAFF", "TEACHER_ADMIN", "ADMB-1", "Admin B")

    app.extensions["db"] = fake_db
    app.extensions["revoked_token_repo"] = _FakeRevokedRepo()
    app.extensions["entitlement_service"] = ent
    app.extensions["payment_reporting_service"] = PaymentReportingService(fake_db, id_generator=id_gen, repo=repo, audit_repo=audit)
    app.extensions["auth_service"].verify_active_erp_identity = lambda claims: identities[claims.sub]

    tok = app.extensions["token_service"]
    tokens = {
        "admin1": tok.issue_access_token(user_id=ADMIN_1, school_id=SCH_A, identity_type="LEGACY_STAFF", role="TEACHER_ADMIN")[0],
        "admin2": tok.issue_access_token(user_id=ADMIN_2, school_id=SCH_A, identity_type="LEGACY_STAFF", role="TEACHER_ADMIN")[0],
        "cash1": tok.issue_access_token(user_id=CASHIER_1, school_id=SCH_A, identity_type="ERP_CASHIER", role="CASHIER", token_version=1)[0],
        "cash2": tok.issue_access_token(user_id=CASHIER_2, school_id=SCH_A, identity_type="ERP_CASHIER", role="CASHIER", token_version=1)[0],
        "teacher": tok.issue_access_token(user_id=TEACHER_A, school_id=SCH_A, identity_type="LEGACY_STAFF", role="TEACHER")[0],
        "accountant": tok.issue_access_token(user_id=ACCOUNTANT_A, school_id=SCH_A, identity_type="LEGACY_STAFF", role="ACCOUNTANT")[0],
        "super": tok.issue_access_token(user_id=SUPER_ADMIN, school_id=None, identity_type="PLATFORM_SUPER_ADMIN", role="SUPER_ADMIN", token_version=1)[0],
        "other_school": tok.issue_access_token(user_id=OTHER_ADM, school_id=SCH_B, identity_type="LEGACY_STAFF", role="TEACHER_ADMIN")[0],
    }
    return app, app.test_client(), fake_db, repo, audit, ent, tokens


def test_step9g_permissions_and_routes():
    for perm in ("payments:reports:read", "payments:closings:read", "payments:closings:submit", "payments:closings:approve"):
        assert perm in SCHOOL_ACTIVE_PERMISSIONS
        assert perm in ROLE_PERMISSIONS["TEACHER_ADMIN"]
    assert "payments:reports:read" in ROLE_PERMISSIONS["CASHIER"]
    assert "payments:closings:read" in ROLE_PERMISSIONS["CASHIER"]
    assert "payments:closings:submit" in ROLE_PERMISSIONS["CASHIER"]
    assert "payments:closings:approve" not in ROLE_PERMISSIONS["CASHIER"]
    assert "payments:refunds:create" in FUTURE_PERMISSION_NAMESPACES["payments"]
    assert "payments:reversals:create" in FUTURE_PERMISSION_NAMESPACES["payments"]

    app, client, _db, _repo, _audit, _ent, toks = _build_test_env()
    rules = [r.rule for r in app.url_map.iter_rules() if "/api/erp/payments/" in r.rule]
    assert "/api/erp/payments/reports/<report_name>" in rules
    assert "/api/erp/payments/cashier-closings" in rules
    assert "/api/erp/payments/cashier-closings/preview" in rules
    assert "/api/erp/payments/cashier-closings/<closing_id>/approve" in rules

    resp = client.get("/api/erp/payments/reports/daily", headers={"Authorization": f"Bearer {toks['admin1']}"})
    assert resp.status_code == 200
    assert "no-store" in resp.headers.get("Cache-Control", "")


def test_step9g_collection_reports_accuracy_and_double_count_prevention():
    _app, client, _db, _repo, _audit, _ent, toks = _build_test_env()
    h = {"Authorization": f"Bearer {toks['admin1']}"}

    # Date range Dec 7-9:
    # Gross confirmed = 1000 (Dec7 CASH) + 2000 (Dec7 UPI family) + 900 (Dec7 cleared cheque) + 600 (Dec7 cleared cheque) + 300 (Dec8 cash later reversed) = 4800.00
    # Refunds = 400.00 (Dec8); Reversals = 300.00 (Dec8); Bounced post-clearance = 600.00 (Dec9); Net = 3500.00
    # Pending cheque (750.00) excluded cleanly!
    daily = client.get("/api/erp/payments/reports/daily?from_date=2026-12-07&to_date=2026-12-09", headers=h).get_json()["data"]
    assert daily["summary"]["gross_collection"] == "4800.00"
    assert daily["summary"]["refunds_amount"] == "400.00"
    assert daily["summary"]["reversals_amount"] == "300.00"
    assert daily["summary"]["bounced_amount"] == "600.00"
    assert daily["summary"]["net_collection"] == "3500.00"
    assert daily["summary"]["pending_cheques_excluded"] == {"count": 1, "amount": "750.00"}
    by_day = {d["date"]: d for d in daily["items"]}
    assert by_day["2026-12-07"]["gross_collection"] == "4500.00"
    assert by_day["2026-12-07"]["net_collection"] == "4500.00"
    assert by_day["2026-12-08"]["gross_collection"] == "300.00"
    assert by_day["2026-12-08"]["refunds_amount"] == "400.00"
    assert by_day["2026-12-08"]["reversals_amount"] == "300.00"
    assert by_day["2026-12-08"]["net_collection"] == "-400.00"
    assert by_day["2026-12-09"]["bounced_amount"] == "600.00"
    assert by_day["2026-12-09"]["net_collection"] == "-600.00"

    # Family payment split cleanly across students & classes without double counting (and advance utilization excluded)
    students = client.get("/api/erp/payments/reports/students?from_date=2026-12-07&to_date=2026-12-09", headers=h).get_json()["data"]
    assert students["summary"]["gross_collection"] == "4800.00"
    stu_map = {s["student_id"]: s for s in students["items"]}
    assert stu_map[STU_1]["gross_collection"] == "2500.00"  # 1000 + 1200 + 300
    assert stu_map[STU_1]["net_collection"] == "1800.00"    # 2500 - 400 refund - 300 reversal
    assert stu_map[STU_2]["gross_collection"] == "2300.00"  # 800 + 900 + 600
    assert stu_map[STU_2]["net_collection"] == "1700.00"    # 2300 - 600 bounced

    classes = client.get("/api/erp/payments/reports/classes?from_date=2026-12-07&to_date=2026-12-09", headers=h).get_json()["data"]
    cls_map = {c["class_id"]: c for c in classes["items"]}
    assert cls_map[CLS_1]["net_collection"] == "1800.00"
    assert cls_map[CLS_2]["net_collection"] == "1700.00"

    # Payment modes & cashier reports
    modes = client.get("/api/erp/payments/reports/payment_modes?from_date=2026-12-07&to_date=2026-12-09", headers=h).get_json()["data"]
    mode_map = {m["payment_mode"]: m for m in modes["items"]}
    assert mode_map["CASH"]["net_collection"] == "600.00"
    assert mode_map["UPI"]["net_collection"] == "2000.00"
    assert mode_map["CHEQUE"]["gross_collection"] == "1500.00"
    assert mode_map["CHEQUE"]["bounced_amount"] == "600.00"
    assert mode_map["CHEQUE"]["net_collection"] == "900.00"

    out = client.get("/api/erp/payments/reports/outstanding", headers=h).get_json()["data"]
    assert out["summary"]["total_outstanding"] == "750.00"
    adv = client.get("/api/erp/payments/reports/advances", headers=h).get_json()["data"]
    assert adv["summary"]["total_available_balance"] == "400.00"
    exc = client.get("/api/erp/payments/reports/refunds_reversals_cheques", headers=h).get_json()["data"]
    assert exc["summary"]["cheques_by_lifecycle"]["PENDING"]["count"] == 1
    assert exc["summary"]["cheques_by_lifecycle"]["BOUNCED_POST_CLEARANCE"]["count"] == 1


def test_step9g_cashier_daily_closing_lifecycle_and_constraints():
    _app, client, _db, _repo, _audit, _ent, toks = _build_test_env()
    h_c1 = {"Authorization": f"Bearer {toks['cash1']}"}
    h_a1 = {"Authorization": f"Bearer {toks['admin1']}"}
    h_a2 = {"Authorization": f"Bearer {toks['admin2']}"}

    # Dec 7 CASHIER_1 preview: CASH 1000.00 ONLY (2000 UPI & 900 CHEQUE stay in non_cash_summary!)
    prev = client.get("/api/erp/payments/cashier-closings/preview?business_date=2026-12-07", headers=h_c1)
    assert prev.status_code == 200
    pv = prev.get_json()["data"]
    assert pv["confirmed_cash_collections"] == "1000.00"
    assert pv["cash_refunds_outflow"] == "0.00"
    assert pv["non_cash_summary"]["excluded_from_physical_cash"] is True
    assert pv["non_cash_summary"]["non_cash_total_amount"] == "2900.00"

    # Cash difference requires closing remarks when opening cash is known
    bad_diff = client.post(
        "/api/erp/payments/cashier-closings",
        json={"business_date": "2026-12-07", "opening_cash_amount": "500.00", "actual_counted_cash": "1490.00", "idempotency_key": "cls-diff-1"},
        headers=h_c1,
    )
    assert bad_diff.status_code == 400
    assert bad_diff.get_json()["error"]["code"] == "CASH_DIFFERENCE_REMARKS_REQUIRED"

    # Untracked opening cash must NOT fabricate expected_closing_cash or difference_amount
    c2_untracked = client.post(
        "/api/erp/payments/cashier-closings",
        json={"business_date": "2026-12-07", "actual_counted_cash": "0.00", "idempotency_key": "cls-c2-dec7"},
        headers={"Authorization": f"Bearer {toks['cash2']}"},
    )
    assert c2_untracked.status_code == 201
    c2_obj = c2_untracked.get_json()["data"]["closing"]
    assert c2_obj["opening_cash_tracked"] is False
    assert c2_obj["opening_cash_amount"] is None
    assert c2_obj["expected_closing_cash"] is None
    assert c2_obj["difference_amount"] is None
    assert c2_obj["non_cash_summary"]["pending_cheques_recorded"] == {"count": 1, "amount": "750.00"}

    # Authorized cash correction requires reason + valid authorizer
    bad_corr = client.post(
        "/api/erp/payments/cashier-closings",
        json={"business_date": "2026-12-07", "opening_cash_amount": "500.00", "actual_counted_cash": "1500.00", "authorized_cash_corrections": "10.00", "idempotency_key": "cls-badcorr"},
        headers=h_c1,
    )
    assert bad_corr.status_code == 400

    # Valid submission with difference + remarks + authorized correction
    ok_sub = client.post(
        "/api/erp/payments/cashier-closings",
        json={
            "business_date": "2026-12-07",
            "opening_cash_amount": "500.00",
            "authorized_cash_corrections": "-10.00",
            "correction_reason": "Torn note replacement approved",
            "correction_authorized_by": ACCOUNTANT_A,
            "actual_counted_cash": "1485.00",
            "remarks": "Short by 5 INR coin change",
            "idempotency_key": "cls-c1-dec7",
        },
        headers=h_c1,
    )
    assert ok_sub.status_code == 201
    cls1 = ok_sub.get_json()["data"]["closing"]
    cls1_id = cls1["closing_id"]
    assert cls1["expected_closing_cash"] == "1490.00"
    assert cls1["difference_amount"] == "-5.00"
    assert cls1["status"] == "SUBMITTED"

    # Idempotent replay (200), mismatched idemp (409), duplicate closing for same cashier+date (409)
    rep = client.post(
        "/api/erp/payments/cashier-closings",
        json={
            "business_date": "2026-12-07",
            "opening_cash_amount": "500.00",
            "authorized_cash_corrections": "-10.00",
            "correction_reason": "Torn note replacement approved",
            "correction_authorized_by": ACCOUNTANT_A,
            "actual_counted_cash": "1485.00",
            "remarks": "Short by 5 INR coin change",
            "idempotency_key": "cls-c1-dec7",
        },
        headers=h_c1,
    )
    assert rep.status_code == 200
    assert rep.get_json()["data"]["idempotent_replay"] is True

    dup = client.post(
        "/api/erp/payments/cashier-closings",
        json={"business_date": "2026-12-07", "opening_cash_amount": "500.00", "actual_counted_cash": "1500.00", "idempotency_key": "cls-c1-dec7-dup"},
        headers=h_c1,
    )
    assert dup.status_code == 409
    assert dup.get_json()["error"]["code"] == "DUPLICATE_CASHIER_CLOSING"

    # Same-day reversal subtracts from Dec 8 physical cash collections (300 cash in - 300 same-day cash reversal = 0)
    prev8 = client.get("/api/erp/payments/cashier-closings/preview?business_date=2026-12-08", headers=h_c1).get_json()["data"]
    assert prev8["confirmed_cash_collections"] == "300.00"
    assert prev8["cash_refunds_outflow"] == "300.00"
    assert prev8["net_day_cash_movement"] == "0.00"

    # Approval (Step 14.4G.20):
    # - CASHIER denied own & other closing approval (403); TEACHER / SUPER_ADMIN denied (403)
    # - Cross-school TEACHER_ADMIN denied (404)
    # - Own-school TEACHER_ADMIN can approve cashier closing AND can self-approve own closing with explicit confirmation
    assert client.post(f"/api/erp/payments/cashier-closings/{cls1_id}/approve", json={"confirmed": True}, headers=h_c1).status_code == 403
    assert client.post(f"/api/erp/payments/cashier-closings/{cls1_id}/approve", json={"confirmed": True, "self_approval_confirmed": True}, headers=h_c1).status_code == 403
    assert client.post(f"/api/erp/payments/cashier-closings/{cls1_id}/approve", json={"confirmed": True}, headers={"Authorization": f"Bearer {toks['teacher']}"}).status_code == 403
    assert client.post(f"/api/erp/payments/cashier-closings/{cls1_id}/approve", json={"confirmed": True}, headers={"Authorization": f"Bearer {toks['super']}"}).status_code == 403
    assert client.post(f"/api/erp/payments/cashier-closings/{cls1_id}/approve", json={"confirmed": True}, headers={"Authorization": f"Bearer {toks['other_school']}"}).status_code in (403, 404)

    # Non-zero cash variance without reason is rejected (400)
    adm_no_reason = client.post(
        "/api/erp/payments/cashier-closings",
        json={"business_date": "2026-12-07", "opening_cash_amount": "0.00", "actual_counted_cash": "50.00", "idempotency_key": "cls-adm1-dec7-noreason"},
        headers=h_a1,
    )
    assert adm_no_reason.status_code == 400

    adm_sub = client.post(
        "/api/erp/payments/cashier-closings",
        json={"business_date": "2026-12-07", "opening_cash_amount": "0.00", "actual_counted_cash": "50.00", "remarks": "Excess cash counted", "idempotency_key": "cls-adm1-dec7"},
        headers=h_a1,
    )
    assert adm_sub.status_code == 201
    adm_cls_id = adm_sub.get_json()["data"]["closing"]["closing_id"]
    # Missing explicit self_approval_confirmed -> 400
    self_no_conf = client.post(f"/api/erp/payments/cashier-closings/{adm_cls_id}/approve", json={"confirmed": True}, headers=h_a1)
    assert self_no_conf.status_code == 400
    assert self_no_conf.get_json()["error"]["code"] == "SELF_APPROVAL_CONFIRMATION_REQUIRED"

    # TEACHER_ADMIN explicit self-approval succeeds & records audit trail cleanly
    self_ok = client.post(
        f"/api/erp/payments/cashier-closings/{adm_cls_id}/approve",
        json={"confirmed": True, "self_approval_confirmed": True, "approval_remarks": "Verified own cash drawer"},
        headers=h_a1,
    )
    assert self_ok.status_code == 200
    self_cls = self_ok.get_json()["data"]["closing"]
    assert self_cls["status"] == "APPROVED"
    assert self_cls["is_self_approved"] is True
    assert self_cls["approved_by"] == ADMIN_1
    assert any(
        ev["entity_id"] == adm_cls_id and ev["action"] == "CASHIER_CLOSING_APPROVED" and ev["details"].get("is_self_approved") is True
        for ev in _audit.entries
    )

    # TEACHER_ADMIN approves own-school cashier closing (non-self -> normal approval)
    ok_app = client.post(
        f"/api/erp/payments/cashier-closings/{cls1_id}/approve",
        json={"confirmed": True, "approval_remarks": "Verified physical register"},
        headers=h_a2,
    )
    assert ok_app.status_code == 200
    ok_cls = ok_app.get_json()["data"]["closing"]
    assert ok_cls["status"] == "APPROVED"
    assert ok_cls["is_self_approved"] is False

    # Modifying remarks / duplicate re-approval of approved closing is blocked
    tamper = client.post(
        f"/api/erp/payments/cashier-closings/{cls1_id}/approve",
        json={"confirmed": True, "approval_remarks": "Altered after approval"},
        headers=h_a1,
    )
    assert tamper.status_code == 409
    assert tamper.get_json()["error"]["code"] == "CLOSING_ALREADY_APPROVED"


def test_step9g_rbac_tenant_isolation_entitlements_and_rollback():
    _app, client, _db, repo, audit, ent, toks = _build_test_env()

    # Cashier sees only own collection reports, denied cashier_id filter & school-wide outstanding/advances
    c1_daily = client.get("/api/erp/payments/reports/daily?from_date=2026-12-07&to_date=2026-12-09", headers={"Authorization": f"Bearer {toks['cash1']}"})
    assert c1_daily.status_code == 200
    assert c1_daily.get_json()["data"]["scope"] == "OWN_COLLECTIONS_ONLY"
    assert c1_daily.get_json()["data"]["summary"]["net_collection"] == "3500.00"
    assert client.get(f"/api/erp/payments/reports/daily?cashier_id={CASHIER_2}", headers={"Authorization": f"Bearer {toks['cash1']}"}).status_code == 403
    assert client.get("/api/erp/payments/reports/outstanding", headers={"Authorization": f"Bearer {toks['cash1']}"}).status_code == 403
    assert client.get("/api/erp/payments/reports/advances", headers={"Authorization": f"Bearer {toks['cash1']}"}).status_code == 403

    # Other roles & disabled entitlements denied
    for rk in ("teacher", "accountant", "super"):
        assert client.get("/api/erp/payments/reports/daily", headers={"Authorization": f"Bearer {toks[rk]}"}).status_code == 403
        assert client.post("/api/erp/payments/cashier-closings", json={"business_date": "2026-12-07", "actual_counted_cash": "0.00", "idempotency_key": "k"}, headers={"Authorization": f"Bearer {toks[rk]}"}).status_code == 403

    ent.school_states[SCH_A] = _access_state(payments_enabled=False)
    assert client.get("/api/erp/payments/reports/daily", headers={"Authorization": f"Bearer {toks['admin1']}"}).status_code == 403
    ent.school_states[SCH_A] = _access_state(payments_enabled=True, erp_valid=False)
    assert client.get("/api/erp/payments/cashier-closings", headers={"Authorization": f"Bearer {toks['admin1']}"}).status_code == 403
    ent.school_states[SCH_A] = _access_state()

    # Cross-school & cross-cashier closing access returns 404; failed audit rolls back closing row
    c1_sub = client.post(
        "/api/erp/payments/cashier-closings",
        json={"business_date": "2026-12-08", "actual_counted_cash": "0.00", "idempotency_key": "cls-c1-dec8"},
        headers={"Authorization": f"Bearer {toks['cash1']}"},
    )
    assert c1_sub.status_code == 201
    c1_dec8_id = c1_sub.get_json()["data"]["closing"]["closing_id"]
    assert client.get(f"/api/erp/payments/cashier-closings/{c1_dec8_id}", headers={"Authorization": f"Bearer {toks['cash2']}"}).status_code == 404
    assert client.get(f"/api/erp/payments/cashier-closings/{c1_dec8_id}", headers={"Authorization": f"Bearer {toks['other_school']}"}).status_code == 404

    audit.fail_next = True
    r_fail = client.post(
        "/api/erp/payments/cashier-closings",
        json={"business_date": "2026-12-08", "actual_counted_cash": "0.00", "idempotency_key": "cls-c2-dec8"},
        headers={"Authorization": f"Bearer {toks['cash2']}"},
    )
    assert r_fail.status_code == 500
    assert all(c.cashier_id != CASHIER_2 for c in repo.closings.values())


def test_step9g_live_postgres_reports_and_closing_triggers_configured_online():
    """Deferred live PostgreSQL validation placeholder for Step 9G SQL queries & 019 closing triggers."""
    assert os.environ.get("ERP_ONLINE_TESTS_ENABLED") == "1"
    assert re.match(r"^postgres", os.environ.get("ERP_DATABASE_URL", ""))
