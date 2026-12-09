"""Step 9F.5 Offline Verification Suite — Cheque Collection, Clearance, Bounce, History & RBAC."""

from __future__ import annotations

import copy
from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

import pytest

from app import create_app
from app.auth.authentication_service import AuthenticatedERPIdentity
from app.auth.permissions import (
    FUTURE_PERMISSION_NAMESPACES,
    ROLE_PERMISSIONS,
    SCHOOL_ACTIVE_PERMISSIONS,
)
from app.repositories.cheque_repository import ChequePaymentRow
from app.repositories.payment_repository import (
    CurrentAcademicSessionRow,
    CurrentStudentEnrollmentRow,
    OutstandingInvoiceRow,
    PaymentIdempotencyRow,
    StudentPaymentIdentityRow,
)
from app.repositories.reversal_repository import (
    ReversalAllocationRow,
    ReversalCreditRow,
    ReversalInvoiceRow,
    ReversalPaymentRow,
    ReversalReceiptRow,
    ReversalRefundDependencyCounts,
)
from app.services.billing_math import ZERO, to_money
from app.services.cheque_service import ChequeService
from app.services.entitlement_service import EntitlementService
from app.services.id_generator import GeneratedBusinessID

SCH_A = "11111111-1111-4111-8111-111111111111"
SCH_B = "22222222-2222-4222-8222-222222222222"

ADMIN_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
ADMIN_B = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaab"
CASHIER_1 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1"
CASHIER_2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb2"
TEACHER_A = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
ACCOUNTANT_A = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
SUPER_ADMIN = "ffffffff-ffff-4fff-8fff-ffffffffffff"

AY_CURR = "10000000-0000-4000-8000-000000000002"
STU_1 = "20000000-0000-4000-8000-000000000001"
STU_2 = "20000000-0000-4000-8000-000000000002"

INV_1 = "40000000-0000-4000-8000-000000000001"
INV_2 = "40000000-0000-4000-8000-000000000002"


class _DummyCursor:
    def execute(self, sql: str, params=None) -> None:
        return None

    def fetchone(self):
        return None

    def fetchall(self):
        return []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class _DummyConn:
    def cursor(self) -> _DummyCursor:
        return _DummyCursor()


class _OfflineTxDB:
    def __init__(self) -> None:
        self.tx_calls = 0
        self.commits = 0
        self.rollbacks = 0
        self.snapshot_provider = None

    @contextmanager
    def connection(self):
        yield _DummyConn()

    @contextmanager
    def transaction(self):
        self.tx_calls += 1
        snap = self.snapshot_provider[0]() if self.snapshot_provider else None
        try:
            yield _DummyConn()
            self.commits += 1
        except Exception:
            self.rollbacks += 1
            if snap is not None and self.snapshot_provider:
                self.snapshot_provider[1](snap)
            raise

    def close_all(self) -> None:
        return None


class _FakeRevokedRepo:
    def is_revoked(self, cur, jti: str) -> bool:
        return False


class _FakeEntitlementService(EntitlementService):
    def __init__(self, db) -> None:
        super().__init__(db)
        self.school_states: dict[str, dict[str, Any]] = {}

    def get_effective_access(self, school_id: str, *, now=None) -> dict[str, Any]:
        return self.school_states[school_id]


def _access_state(*, erp_status: str = "ACTIVE", grace_policy: str | None = None, payments_enabled: bool = True):
    is_valid = erp_status in ("TRIAL", "ACTIVE", "GRACE") and grace_policy != "LOCKED"
    eff_status = "GRACE_LOCKED" if (erp_status == "GRACE" and grace_policy == "LOCKED") else erp_status
    return {
        "school": {"status": "ACTIVE"},
        "subscriptions": {
            "ERP": {
                "is_valid": is_valid,
                "effective_status": eff_status,
                "grace_policy": grace_policy,
                "grace_ends_at": None,
                "blocked_reason": None if is_valid else f"ERP_SUBSCRIPTION_{eff_status}",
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


class _FakeIDGen:
    def __init__(self) -> None:
        self.pay_seq = 0
        self.rcp_seq = 0

    def next_id(self, cur, school_id: str, entity_type: str, require_active_school: bool = True) -> GeneratedBusinessID:
        if entity_type == "PAYMENT":
            self.pay_seq += 1
            return GeneratedBusinessID(f"SCHA-PAY-{self.pay_seq:06d}", school_id, "SCHA", "PAYMENT", self.pay_seq)
        self.rcp_seq += 1
        return GeneratedBusinessID(f"SCHA-RCP-{self.rcp_seq:06d}", school_id, "SCHA", "RECEIPT", self.rcp_seq)


class _FakeBrandingService:
    def build_invoice_snapshot_in_cursor(self, cur, school_id: str) -> dict[str, Any]:
        return {
            "school_id": school_id,
            "school_code": "SCHA",
            "school_name": "Alpha Public School",
            "branding": {"branding_version": 1},
        }


class _FakeAuditRepo:
    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []

    def insert_erp_audit(self, cur, **kwargs) -> None:
        self.entries.append(copy.deepcopy(kwargs))


class _UnifiedInMemoryStore:
    """Shared state backing ChequeRepository, PaymentRepository, and PaymentReversalRepository in memory."""

    def __init__(self) -> None:
        self.server_now = datetime(2026, 12, 7, 15, 50, tzinfo=timezone.utc)
        self.actors = {
            (SCH_A, ADMIN_A, "TEACHER_ADMIN"): ("Principal Admin", "ADM-001"),
            (SCH_A, CASHIER_1, "CASHIER"): ("Cashier One", "CSH-001"),
            (SCH_A, CASHIER_2, "CASHIER"): ("Cashier Two", "CSH-002"),
            (SCH_B, ADMIN_B, "TEACHER_ADMIN"): ("School B Admin", "ADM-B01"),
        }
        self.students = {
            (SCH_A, STU_1): StudentPaymentIdentityRow(STU_1, SCH_A, "SCHA-STU-001", "2026-001", "Aarav Verma", "ACTIVE"),
            (SCH_A, STU_2): StudentPaymentIdentityRow(STU_2, SCH_A, "SCHA-STU-002", "2026-002", "Ananya Verma", "ACTIVE"),
        }
        self.invoices: dict[tuple[str, str], OutstandingInvoiceRow] = {
            (SCH_A, INV_1): OutstandingInvoiceRow(
                INV_1, SCH_A, STU_1, "SCHA-INV-0001", AY_CURR, "2026-27", "2026-27", date(2026, 4, 1),
                "2026-12", date(2026, 12, 1), date(2026, 12, 20), Decimal("1000.00"), Decimal("0.00"), Decimal("0.00"), "ISSUED", self.server_now,
            ),
            (SCH_A, INV_2): OutstandingInvoiceRow(
                INV_2, SCH_A, STU_1, "SCHA-INV-0002", AY_CURR, "2026-27", "2026-27", date(2026, 4, 1),
                "2026-10", date(2026, 4, 1), date(2026, 4, 15), Decimal("500.00"), Decimal("0.00"), Decimal("0.00"), "OVERDUE", self.server_now,
            ),
        }
        self.payments: dict[tuple[str, str], ChequePaymentRow] = {}
        self.allocations: dict[tuple[str, str], list[ReversalAllocationRow]] = {}
        self.credits: dict[tuple[str, str], ReversalCreditRow] = {}
        self.receipts: dict[tuple[str, str], ReversalReceiptRow] = {}
        self.refund_deps: dict[tuple[str, str], ReversalRefundDependencyCounts] = {}
        self.idemp: dict[tuple[str, str], PaymentIdempotencyRow] = {}
        self.ledger: list[dict[str, Any]] = []
        self.inject_receipt_fail = False
        self._seq = 0
        self._id_seq = 0


class _MemChequeRepo:
    def __init__(self, s: _UnifiedInMemoryStore) -> None:
        self.s = s

    def create_pending_cheque_payment(self, cur, **kw) -> tuple[str, datetime]:
        self.s._seq += 1
        pid = f"55000000-0000-4000-8000-{self.s._seq:012d}"
        st = self.s.students[(kw["school_id"], kw["student_id"])]
        act = self.s.actors[(kw["school_id"], kw["collected_by"], kw["collected_by_role"])]
        now = self.s.server_now
        self.s.payments[(kw["school_id"], pid)] = ChequePaymentRow(
            id=pid,
            school_id=kw["school_id"],
            payment_no=kw["payment_no"],
            primary_student_id=kw["student_id"],
            student_code=st.student_code,
            student_admission_no=st.admission_no,
            student_name=st.full_name,
            advance_student_id=kw["advance_student_id"],
            academic_year_id=kw["academic_year_id"],
            total_amount=kw["total_amount"],
            allocated_amount=kw["allocated_amount"],
            advance_amount=kw["advance_amount"],
            refunded_amount=ZERO,
            payment_mode="CHEQUE",
            instrument_ref=kw["cheque_number"],
            instrument_date=kw["cheque_date"],
            bank_name=kw["bank_name"],
            deposit_date=kw["deposit_date"],
            cleared_date=None,
            cleared_at=None,
            cleared_by=None,
            bounced_date=None,
            bounced_at=None,
            bounced_by=None,
            bounce_reason=None,
            pending_allocation_plan=copy.deepcopy(kw["pending_allocation_plan"]),
            status="PENDING",
            collected_by=kw["collected_by"],
            collected_by_role=kw["collected_by_role"],
            collector_name=act[0],
            collector_code=act[1],
            paid_at=now,
            remarks=kw["remarks"],
            payer_name=kw["pending_allocation_plan"].get("payer_name"),
        )
        return pid, now

    def get_cheque_payment(self, cur, school_id: str, payment_id: str, *, for_update: bool = False, cashier_actor_id: str | None = None):
        row = self.s.payments.get((school_id, payment_id))
        if not row:
            return None
        if cashier_actor_id and (row.collected_by != cashier_actor_id or row.collected_by_role != "CASHIER"):
            return None
        rcp = self.s.receipts.get((school_id, payment_id))
        if rcp:
            return ChequePaymentRow(**{**row.__dict__, "receipt_id": rcp.id, "receipt_no": rcp.receipt_no, "receipt_status": rcp.status})
        return row

    def mark_cheque_cleared(self, cur, *, school_id: str, payment_id: str, cleared_date: date, cleared_at: datetime, cleared_by: str, clearance_idempotency_key: str, deposit_date: date | None) -> bool:
        row = self.s.payments.get((school_id, payment_id))
        if not row or row.status != "PENDING":
            return False
        self.s.payments[(school_id, payment_id)] = ChequePaymentRow(
            **{
                **row.__dict__,
                "status": "COMPLETED",
                "cleared_date": cleared_date,
                "cleared_at": cleared_at,
                "cleared_by": cleared_by,
                "deposit_date": deposit_date or row.deposit_date,
            }
        )
        return True

    def mark_cheque_bounced(self, cur, *, school_id: str, payment_id: str, expected_status: str, bounced_date: date, bounced_at: datetime, bounced_by: str, bounce_reason: str, bounce_idempotency_key: str) -> bool:
        row = self.s.payments.get((school_id, payment_id))
        if not row or row.status != expected_status:
            return False
        self.s.payments[(school_id, payment_id)] = ChequePaymentRow(
            **{
                **row.__dict__,
                "status": "BOUNCED",
                "bounced_date": bounced_date,
                "bounced_at": bounced_at,
                "bounced_by": bounced_by,
                "bounce_reason": bounce_reason,
            }
        )
        return True

    def _filter(self, *, school_id: str, cashier_actor_id=None, status=None, student_id=None, cheque_number=None, from_date=None, to_date=None):
        rows = [r for (sid, _), r in self.s.payments.items() if sid == school_id]
        if cashier_actor_id:
            rows = [r for r in rows if r.collected_by == cashier_actor_id and r.collected_by_role == "CASHIER"]
        if status:
            rows = [r for r in rows if r.status == status]
        if student_id:
            rows = [r for r in rows if r.primary_student_id == student_id]
        if cheque_number:
            rows = [r for r in rows if cheque_number.lower() in (r.instrument_ref or "").lower()]
        if from_date:
            rows = [r for r in rows if r.paid_at.date() >= from_date]
        if to_date:
            rows = [r for r in rows if r.paid_at.date() <= to_date]
        rows.sort(key=lambda r: (r.paid_at, r.id), reverse=True)
        return rows

    def count_cheques(self, cur, **kw) -> int:
        return len(self._filter(**kw))

    def list_cheques(self, cur, *, limit: int = 50, offset: int = 0, **kw):
        rows = self._filter(**kw)[offset : offset + limit]
        return [self.get_cheque_payment(cur, r.school_id, r.id) for r in rows]


class _MemPayRepo:
    def __init__(self, s: _UnifiedInMemoryStore) -> None:
        self.s = s

    def get_actor_display_info(self, cur, school_id: str, actor_id: str, actor_role: str):
        return self.s.actors.get((school_id, actor_id, actor_role))

    def reserve_idempotency_key(self, cur, *, school_id: str, idempotency_key: str, request_hash: str, expires_at: datetime):
        if (school_id, idempotency_key) in self.s.idemp:
            return None
        self.s._id_seq += 1
        rid = f"79000000-0000-4000-8000-{self.s._id_seq:012d}"
        self.s.idemp[(school_id, idempotency_key)] = PaymentIdempotencyRow(
            rid, school_id, idempotency_key, request_hash, None, None, None, expires_at, self.s.server_now
        )
        return rid

    def get_idempotency_key(self, cur, school_id: str, idempotency_key: str, *, for_update: bool = True):
        return self.s.idemp.get((school_id, idempotency_key))

    def complete_idempotency_key(self, cur, *, school_id: str, idempotency_row_id: str, payment_id: str, response_status: int, response_body: dict[str, Any]):
        for k, r in list(self.s.idemp.items()):
            if r.school_id == school_id and r.id == idempotency_row_id:
                self.s.idemp[k] = PaymentIdempotencyRow(
                    r.id, r.school_id, r.idempotency_key, r.request_hash, payment_id, response_status, copy.deepcopy(response_body), r.expires_at, r.created_at
                )

    def lock_students_for_update(self, cur, school_id: str, student_ids: list[str]):
        return sorted({x for x in student_ids if (school_id, x) in self.s.students})

    def get_student_identity(self, cur, school_id: str, student_id: str):
        return self.s.students.get((school_id, student_id))

    def get_invoices_by_ids(self, cur, school_id: str, invoice_ids: list[str], *, for_update: bool = False):
        return [self.s.invoices[(school_id, iid)] for iid in sorted(set(invoice_ids)) if (school_id, iid) in self.s.invoices]

    def get_current_academic_session(self, cur, school_id: str):
        return CurrentAcademicSessionRow(AY_CURR, "2026-27", "2026-27", date(2026, 4, 1))

    def get_current_student_enrollment(self, cur, school_id: str, student_id: str):
        return CurrentStudentEnrollmentRow("99000000-0000-4000-8000-000000000001", AY_CURR, "2026-27", "2026-27", True, "cls1", "10", "Class 10", None, None)

    def get_fallback_school_academic_year_id(self, cur, school_id: str):
        return AY_CURR

    def insert_payment_allocations(self, cur, *, school_id: str, payment_id: str, student_id: str | None = None, allocations=None, **_kw):
        rows = []
        for idx, (iid, amt) in enumerate(allocations or [], start=1):
            inv = self.s.invoices[(school_id, iid)]
            st = self.s.students[(school_id, student_id)]
            rows.append(ReversalAllocationRow(f"82000000-0000-4000-8000-{idx:012d}", payment_id, student_id, st.student_code, st.full_name, iid, inv.invoice_no, inv.academic_year_id, inv.academic_year_code, amt))
        self.s.allocations[(school_id, payment_id)] = rows

    def get_latest_student_ledger_balance(self, cur, school_id: str, student_id: str) -> Decimal:
        rows = [e for e in self.s.ledger if e["school_id"] == school_id and e["student_id"] == student_id]
        return rows[-1]["balance_after"] if rows else ZERO

    def append_payment_ledger_entry(self, cur, **kw) -> None:
        self.s.ledger.append({"entry_type": "PAYMENT", "direction": "CREDIT", **kw})

    def update_invoice_payment_balance(self, cur, *, school_id: str, invoice_id: str, new_paid_amount: Decimal, new_status: str) -> None:
        inv = self.s.invoices[(school_id, invoice_id)]
        self.s.invoices[(school_id, invoice_id)] = OutstandingInvoiceRow(
            **{**inv.__dict__, "paid_amount": new_paid_amount, "status": new_status}
        )

    def create_advance_credit_record(self, cur, *, school_id: str, student_id: str, source_payment_id: str, academic_year_id: str | None, original_amount: Decimal, created_by: str):
        cid = "62000000-0000-4000-8000-000000000001"
        st = self.s.students[(school_id, student_id)]
        self.s.credits[(school_id, source_payment_id)] = ReversalCreditRow(
            cid, source_payment_id, student_id, st.student_code, st.full_name, academic_year_id, original_amount, ZERO, ZERO, ZERO, "AVAILABLE"
        )
        return cid, self.s.server_now

    def append_advance_credit_ledger_entry(self, cur, **kw) -> None:
        self.s.ledger.append({"entry_type": "ADVANCE_CREDIT", "direction": "CREDIT", **kw})

    def create_receipt_record(self, cur, *, school_id: str, receipt_no: str, payment_id: str, payer_name: str, total_amount: Decimal, issued_at: datetime, **_kw) -> str:
        if self.s.inject_receipt_fail:
            raise RuntimeError("Injected DB failure creating receipt")
        rid = "95000000-0000-4000-8000-000000000001"
        self.s.receipts[(school_id, payment_id)] = ReversalReceiptRow(rid, receipt_no, total_amount, "ACTIVE", issued_at, None, None, None)
        return rid


class _MemRevRepo:
    def __init__(self, s: _UnifiedInMemoryStore) -> None:
        self.s = s

    def get_server_timestamp(self, cur) -> datetime:
        return self.s.server_now

    def get_payment_for_reversal(self, cur, school_id: str, payment_id: str, *, for_update: bool = False):
        p = self.s.payments.get((school_id, payment_id))
        if not p:
            return None
        return ReversalPaymentRow(
            p.id, p.school_id, p.payment_no, p.primary_student_id, None, p.advance_student_id,
            False, p.academic_year_id, p.total_amount, p.allocated_amount, p.advance_amount,
            p.refunded_amount, p.payment_mode, p.status, p.collected_by, p.collected_by_role,
            p.paid_at, p.cleared_at, None, None, None, None, None, None,
        )

    def list_payment_allocations(self, cur, school_id: str, payment_id: str):
        return list(self.s.allocations.get((school_id, payment_id), []))

    def get_advance_credit_for_payment(self, cur, school_id: str, payment_id: str, *, for_update: bool = False):
        return self.s.credits.get((school_id, payment_id))

    def get_invoices_by_ids(self, cur, school_id: str, invoice_ids: list[str], *, for_update: bool = False):
        out = []
        for iid in sorted(set(invoice_ids)):
            inv = self.s.invoices.get((school_id, iid))
            if inv:
                out.append(ReversalInvoiceRow(inv.id, inv.invoice_no, inv.student_id, inv.academic_year_id, inv.total_amount, inv.paid_amount, inv.adjusted_amount, inv.status, inv.due_date))
        return out

    def get_refund_dependencies(self, cur, school_id: str, payment_id: str):
        return self.s.refund_deps.get((school_id, payment_id), ReversalRefundDependencyCounts(0, 0, 0, ZERO))

    def get_receipt_for_payment(self, cur, school_id: str, payment_id: str, *, for_update: bool = False):
        return self.s.receipts.get((school_id, payment_id))

    def get_latest_student_ledger_balance(self, cur, school_id: str, student_id: str) -> Decimal:
        rows = [e for e in self.s.ledger if e["school_id"] == school_id and e["student_id"] == student_id]
        return rows[-1]["balance_after"] if rows else ZERO

    def update_invoice_reversal_balance(self, cur, *, school_id: str, invoice_id: str, new_paid_amount: Decimal, new_status: str) -> None:
        inv = self.s.invoices[(school_id, invoice_id)]
        self.s.invoices[(school_id, invoice_id)] = OutstandingInvoiceRow(**{**inv.__dict__, "paid_amount": new_paid_amount, "status": new_status})

    def get_origin_credit_ledger_academic_year_id(self, cur, school_id: str, credit_id: str):
        return AY_CURR

    def get_fallback_academic_year_id(self, cur, school_id: str):
        return AY_CURR

    def reverse_advance_credit(self, cur, *, school_id: str, credit_id: str, reversed_amount: Decimal) -> None:
        for k, c in list(self.s.credits.items()):
            if k[0] == school_id and c.id == credit_id:
                self.s.credits[k] = ReversalCreditRow(**{**c.__dict__, "reversed_amount": reversed_amount, "status": "REVERSED"})

    def append_reversal_ledger_entry(self, cur, **kw) -> None:
        self.s.ledger.append({"entry_type": "REVERSAL", "direction": "DEBIT", **kw})

    def void_receipt(self, cur, *, school_id: str, receipt_id: str, void_reason: str, voided_by: str, voided_at: datetime) -> bool:
        for k, r in list(self.s.receipts.items()):
            if k[0] == school_id and r.id == receipt_id and r.status == "ACTIVE":
                self.s.receipts[k] = ReversalReceiptRow(**{**r.__dict__, "status": "VOID", "void_reason": void_reason, "voided_by": voided_by, "voided_at": voided_at})
                return True
        return False


def _build_env():
    app = create_app(
        config_name="testing",
        config_overrides={
            "ERP_DATABASE_URL": "postgresql://postgres:unused@127.0.0.1:59999/unused",
            "ERP_DB_CONNECT_TIMEOUT": 1,
        },
        load_dotenv_file=False,
    )
    fake_db = _OfflineTxDB()
    store = _UnifiedInMemoryStore()
    fake_audit = _FakeAuditRepo()

    def _snap():
        return (
            copy.deepcopy(store.invoices),
            copy.deepcopy(store.payments),
            copy.deepcopy(store.allocations),
            copy.deepcopy(store.credits),
            copy.deepcopy(store.receipts),
            copy.deepcopy(store.idemp),
            copy.deepcopy(store.ledger),
            copy.deepcopy(fake_audit.entries),
        )

    def _restore(sn):
        store.invoices, store.payments, store.allocations, store.credits, store.receipts, store.idemp, store.ledger, fake_audit.entries = sn

    fake_db.snapshot_provider = (_snap, _restore)
    app.extensions["db"] = fake_db
    ent = _FakeEntitlementService(fake_db)
    ent.school_states[SCH_A] = _access_state()
    ent.school_states[SCH_B] = _access_state()
    app.extensions["entitlement_service"] = ent
    app.extensions["cheque_service"] = ChequeService(
        db=fake_db,
        id_generator=_FakeIDGen(),
        branding_service=_FakeBrandingService(),
        cheque_repo=_MemChequeRepo(store),
        payment_repo=_MemPayRepo(store),
        reversal_repo=_MemRevRepo(store),
        audit_repo=fake_audit,
    )

    identities = {
        ADMIN_A: AuthenticatedERPIdentity(ADMIN_A, SCH_A, "SCHA", "LEGACY_STAFF", "TEACHER_ADMIN", "ADM-001", "Principal Admin"),
        ADMIN_B: AuthenticatedERPIdentity(ADMIN_B, SCH_B, "SCHB", "LEGACY_STAFF", "TEACHER_ADMIN", "ADM-B01", "School B Admin"),
        CASHIER_1: AuthenticatedERPIdentity(CASHIER_1, SCH_A, "SCHA", "ERP_CASHIER", "CASHIER", "CSH-001", "Cashier One", 1),
        CASHIER_2: AuthenticatedERPIdentity(CASHIER_2, SCH_A, "SCHA", "ERP_CASHIER", "CASHIER", "CSH-002", "Cashier Two", 1),
        TEACHER_A: AuthenticatedERPIdentity(TEACHER_A, SCH_A, "SCHA", "LEGACY_STAFF", "TEACHER", "TCH-001", "Teacher A"),
        ACCOUNTANT_A: AuthenticatedERPIdentity(ACCOUNTANT_A, SCH_A, "SCHA", "LEGACY_STAFF", "ACCOUNTANT", "ACC-001", "Accountant"),
        SUPER_ADMIN: AuthenticatedERPIdentity(SUPER_ADMIN, None, None, "PLATFORM_SUPER_ADMIN", "SUPER_ADMIN", "SA-1", "Super Admin", 1),
    }
    toks = {
        uid: app.extensions["token_service"].issue_access_token(
            user_id=ident.user_id,
            school_id=ident.school_id,
            identity_type=ident.identity_type,
            role=ident.role,
            token_version=ident.token_version,
        )[0]
        for uid, ident in identities.items()
    }
    app.extensions["auth_service"].verify_active_erp_identity = lambda claims: identities[claims.sub]
    app.extensions["revoked_token_repo"] = _FakeRevokedRepo()
    return app, app.test_client(), fake_db, store, fake_audit, ent, toks


def _auth(tok: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {tok}"}


def test_step9f5_cheque_permissions_preserve_future_namespace():
    for p in ("payments:cheques:read", "payments:cheques:collect", "payments:cheques:manage"):
        assert p in SCHOOL_ACTIVE_PERMISSIONS
        assert p in ROLE_PERMISSIONS["TEACHER_ADMIN"]
    assert "payments:cheques:collect" in ROLE_PERMISSIONS["CASHIER"]
    assert "payments:cheques:read" in ROLE_PERMISSIONS["CASHIER"]
    assert "payments:cheques:manage" not in ROLE_PERMISSIONS["CASHIER"]
    assert "payments:refunds:create" in FUTURE_PERMISSION_NAMESPACES["payments"]


def test_step9f5_pending_intake_clearance_and_receipt_issuance():
    _, client, _, store, fake_audit, _, toks = _build_env()

    # 1. Pending cheque collected by cashier -> zero settlement, zero receipt
    payload = {
        "student_id": STU_1,
        "amount": "1200.00",
        "allocations": [{"invoice_id": INV_1, "amount": "1000.00"}],
        "advance_amount": "200.00",
        "cheque_number": "CHQ-881201",
        "cheque_date": "2026-12-06",
        "bank_name": "State Bank of India",
        "deposit_date": "2026-12-07",
        "idempotency_key": "chq-in-001",
    }
    in_r = client.post("/api/erp/payments/cheques", headers=_auth(toks[CASHIER_1]), json=payload)
    assert in_r.status_code == 201
    assert in_r.headers["Cache-Control"] == "private, no-store"
    assert in_r.headers["X-Content-Type-Options"] == "nosniff"
    in_d = in_r.get_json()["data"]
    pid = in_d["cheque"]["payment_id"]
    assert in_d["acknowledgment_type"] == "PENDING_CHEQUE_INTAKE"
    assert in_d["receipt_issued"] is False
    assert in_d["cheque"]["status"] == "PENDING"
    assert store.invoices[(SCH_A, INV_1)].paid_amount == ZERO
    assert store.invoices[(SCH_A, INV_1)].status == "ISSUED"
    assert len(store.allocations) == 0
    assert len(store.credits) == 0
    assert len(store.receipts) == 0
    assert len(store.ledger) == 0

    # Duplicate intake idempotent replay -> 200 without creating a second payment
    in_rep = client.post("/api/erp/payments/cheques", headers=_auth(toks[CASHIER_1]), json=payload)
    assert in_rep.status_code == 200
    assert in_rep.get_json()["data"]["idempotent_replay"] is True
    assert len(store.payments) == 1

    # 2. Admin confirms clearance -> settles invoice, creates advance credit, appends ledger, issues receipt!
    clr_body = {"confirmed_cleared": True, "cleared_date": "2026-12-07", "idempotency_key": "chq-clr-001"}
    clr_r = client.post(f"/api/erp/payments/cheques/{pid}/clear", headers=_auth(toks[ADMIN_A]), json=clr_body)
    assert clr_r.status_code == 200
    cd = clr_r.get_json()["data"]
    assert cd["cheque"]["status"] == "COMPLETED"
    assert cd["receipt_issued"] is True
    assert cd["receipt"]["status"] == "ACTIVE"
    assert cd["receipt"]["receipt_no"] == "SCHA-RCP-000001"
    assert store.invoices[(SCH_A, INV_1)].paid_amount == Decimal("1000.00")
    assert store.invoices[(SCH_A, INV_1)].status == "PAID"
    assert store.credits[(SCH_A, pid)].original_amount == Decimal("200.00")
    assert len(store.ledger) == 2

    # Duplicate clearance replay -> 200 idempotent_replay, no extra ledger/receipt; new key -> 409!
    assert client.post(f"/api/erp/payments/cheques/{pid}/clear", headers=_auth(toks[ADMIN_A]), json=clr_body).get_json()["data"]["idempotent_replay"] is True
    assert len(store.ledger) == 2
    assert client.post(f"/api/erp/payments/cheques/{pid}/clear", headers=_auth(toks[ADMIN_A]), json={**clr_body, "idempotency_key": "chq-clr-new"}).status_code == 409
    assert [e["action"] for e in fake_audit.entries] == ["CHEQUE_RECORDED", "CHEQUE_CLEARED"]


def test_step9f5_bounce_before_and_after_clearance_and_dependencies():
    _, client, _, store, _, _, toks = _build_env()
    store.ledger.append({"school_id": SCH_A, "student_id": STU_1, "balance_after": Decimal("1500.00")})

    # Pre-clearance bounce on INV_2
    r1 = client.post(
        "/api/erp/payments/cheques",
        headers=_auth(toks[ADMIN_A]),
        json={
            "student_id": STU_1,
            "amount": "500.00",
            "allocations": [{"invoice_id": INV_2, "amount": "500.00"}],
            "cheque_number": "CHQ-PRE-01",
            "cheque_date": "2026-12-06",
            "bank_name": "HDFC Bank",
            "idempotency_key": "b-pre-in",
        },
    ).get_json()["data"]["cheque"]["payment_id"]
    b_pre = client.post(
        f"/api/erp/payments/cheques/{r1}/bounce",
        headers=_auth(toks[ADMIN_A]),
        json={"reason": "Insufficient funds", "confirmed_bounced": True, "idempotency_key": "b-pre-do"},
    )
    assert b_pre.status_code == 200
    assert b_pre.get_json()["data"]["cheque"]["status"] == "BOUNCED"
    assert b_pre.get_json()["data"]["post_clearance_reversal_applied"] is False
    assert store.invoices[(SCH_A, INV_2)].status == "OVERDUE"
    assert len(store.ledger) == 1

    # Intake + clear + post-clearance bounce on INV_2 -> restores OVERDUE, appends REVERSAL DEBIT, voids receipt!
    r2 = client.post(
        "/api/erp/payments/cheques",
        headers=_auth(toks[ADMIN_A]),
        json={
            "student_id": STU_1,
            "amount": "500.00",
            "allocations": [{"invoice_id": INV_2, "amount": "500.00"}],
            "cheque_number": "CHQ-POST-02",
            "cheque_date": "2026-12-06",
            "bank_name": "ICICI Bank",
            "idempotency_key": "b-post-in",
        },
    ).get_json()["data"]["cheque"]["payment_id"]
    assert client.post(
        f"/api/erp/payments/cheques/{r2}/clear",
        headers=_auth(toks[ADMIN_A]),
        json={"confirmed_cleared": True, "idempotency_key": "b-post-clr"},
    ).status_code == 200
    assert store.invoices[(SCH_A, INV_2)].status == "PAID"
    assert store.receipts[(SCH_A, r2)].status == "ACTIVE"

    # Unresolved refund dependency blocks post-clearance bounce (409)
    store.refund_deps[(SCH_A, r2)] = ReversalRefundDependencyCounts(1, 0, 0, Decimal("100.00"))
    assert client.post(
        f"/api/erp/payments/cheques/{r2}/bounce",
        headers=_auth(toks[ADMIN_A]),
        json={"reason": "Cheque returned after refund", "confirmed_bounced": True, "idempotency_key": "b-post-blk"},
    ).status_code == 409
    del store.refund_deps[(SCH_A, r2)]

    b_post = client.post(
        f"/api/erp/payments/cheques/{r2}/bounce",
        headers=_auth(toks[ADMIN_A]),
        json={"reason": "Drawer signature mismatch", "confirmed_bounced": True, "idempotency_key": "b-post-ok"},
    )
    assert b_post.status_code == 200
    bp_d = b_post.get_json()["data"]
    assert bp_d["cheque"]["status"] == "BOUNCED"
    assert bp_d["cheque"]["is_post_clearance_bounce"] is True
    assert bp_d["post_clearance_reversal_applied"] is True
    assert bp_d["receipt"]["status"] == "VOID"
    assert bp_d["receipt"]["is_active_payment_confirmation"] is False
    assert store.invoices[(SCH_A, INV_2)].paid_amount == ZERO
    assert store.invoices[(SCH_A, INV_2)].status == "OVERDUE"
    assert store.ledger[-1]["entry_type"] == "REVERSAL"
    assert store.ledger[-1]["balance_after"] == Decimal("1500.00")


def test_step9f5_stale_allocation_conflict_history_rbac_and_rollback():
    _, client, fake_db, store, _, ent, toks = _build_env()

    p_c1 = client.post(
        "/api/erp/payments/cheques",
        headers=_auth(toks[CASHIER_1]),
        json={
            "student_id": STU_1,
            "amount": "1000.00",
            "allocations": [{"invoice_id": INV_1, "amount": "1000.00"}],
            "cheque_number": "CHQ-CSH1-01",
            "cheque_date": "2026-12-06",
            "bank_name": "Axis Bank",
            "idempotency_key": "hist-c1",
        },
    ).get_json()["data"]["cheque"]["payment_id"]
    p_c2 = client.post(
        "/api/erp/payments/cheques",
        headers=_auth(toks[CASHIER_2]),
        json={
            "student_id": STU_1,
            "amount": "500.00",
            "allocations": [{"invoice_id": INV_2, "amount": "500.00"}],
            "cheque_number": "CHQ-CSH2-02",
            "cheque_date": "2026-12-06",
            "bank_name": "PNB",
            "idempotency_key": "hist-c2",
        },
    ).get_json()["data"]["cheque"]["payment_id"]

    # History isolation: CASHIER_1 sees only own cheque, gets 404 on CASHIER_2 detail, 403 on clear/bounce
    c1_list = client.get("/api/erp/payments/cheques?status=PENDING", headers=_auth(toks[CASHIER_1])).get_json()["data"]
    assert [x["payment_id"] for x in c1_list["cheques"]] == [p_c1]
    assert client.get(f"/api/erp/payments/cheques/{p_c2}", headers=_auth(toks[CASHIER_1])).status_code == 404
    assert client.post(f"/api/erp/payments/cheques/{p_c1}/clear", headers=_auth(toks[CASHIER_1]), json={"confirmed_cleared": True, "idempotency_key": "c-deny"}).status_code == 403
    assert client.post(f"/api/erp/payments/cheques/{p_c1}/bounce", headers=_auth(toks[CASHIER_1]), json={"reason": "No", "confirmed_bounced": True, "idempotency_key": "b-deny"}).status_code == 403

    # Admin sees all cheques + filters cleanly
    adm_list = client.get("/api/erp/payments/cheques?cheque_number=CSH2", headers=_auth(toks[ADMIN_A])).get_json()["data"]
    assert [x["payment_id"] for x in adm_list["cheques"]] == [p_c2]

    # Denied roles + cross-tenant + subscription restrictions
    for uid in (TEACHER_A, ACCOUNTANT_A, SUPER_ADMIN):
        assert client.get("/api/erp/payments/cheques", headers=_auth(toks[uid])).status_code == 403
    assert client.get(f"/api/erp/payments/cheques/{p_c1}", headers=_auth(toks[ADMIN_B])).status_code == 404
    ent.school_states[SCH_A] = _access_state(erp_status="GRACE", grace_policy="LOCKED")
    assert client.get("/api/erp/payments/cheques", headers=_auth(toks[ADMIN_A])).status_code == 403
    ent.school_states[SCH_A] = _access_state()

    # Stale allocation conflict -> 409 CHEQUE_CLEARANCE_ALLOCATION_CONFLICT if invoice paid before clear
    store.invoices[(SCH_A, INV_1)] = OutstandingInvoiceRow(
        **{**store.invoices[(SCH_A, INV_1)].__dict__, "paid_amount": Decimal("1000.00"), "status": "PAID"}
    )
    stale = client.post(
        f"/api/erp/payments/cheques/{p_c1}/clear",
        headers=_auth(toks[ADMIN_A]),
        json={"confirmed_cleared": True, "idempotency_key": "clr-stale"},
    )
    assert stale.status_code == 409
    assert store.payments[(SCH_A, p_c1)].status == "PENDING"

    # Rollback on mid-clearance DB failure leaves payment PENDING, invoice unpaid, zero ledger/receipt!
    store.invoices[(SCH_A, INV_1)] = OutstandingInvoiceRow(
        **{**store.invoices[(SCH_A, INV_1)].__dict__, "paid_amount": ZERO, "status": "ISSUED"}
    )
    store.inject_receipt_fail = True
    failed = client.post(
        f"/api/erp/payments/cheques/{p_c1}/clear",
        headers=_auth(toks[ADMIN_A]),
        json={"confirmed_cleared": True, "idempotency_key": "clr-rb"},
    )
    assert failed.status_code == 500
    assert store.payments[(SCH_A, p_c1)].status == "PENDING"
    assert store.invoices[(SCH_A, INV_1)].paid_amount == ZERO
    assert len(store.allocations) == 0
    assert len(store.receipts) == 0
    assert fake_db.rollbacks >= 1


def test_step9f5_live_postgres_cheque_triggers_and_concurrency_configured_online():
    """Deferred live PostgreSQL verification for Step 9F.5 triggers, erp_guard_cheque_state & races."""
    pytest.skip("Deferred to live PostgreSQL validation; offline environment verified without database connection.")
