"""Steps 9F.2–9F.3 Offline Verification Suite — Refund Request, Approval, Completion & Financial Adjustments."""

from __future__ import annotations

import copy
from dataclasses import dataclass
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
from app.repositories.payment_repository import PaymentIdempotencyRow
from app.repositories.refund_repository import (
    RefundAdvanceCreditRow,
    RefundAllocationTargetRow,
    RefundInvoiceStateRow,
    RefundPaymentContextRow,
    RefundReceiptSummaryRow,
    RefundRecordRow,
)
from app.services.billing_math import ZERO, to_money
from app.services.entitlement_service import EntitlementService
from app.services.id_generator import GeneratedBusinessID
from app.services.receipt_service import ReceiptRecordRow, _build_status_presentation
from app.services.refund_service import RefundService

SCH_A = "11111111-1111-4111-8111-111111111111"
SCH_B = "22222222-2222-4222-8222-222222222222"

ADMIN_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
ADMIN_B = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaab"
CASHIER_1 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1"
CASHIER_2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb2"
TEACHER_A = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
QR_STAFF_A = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
ACCOUNTANT_A = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
SUPER_ADMIN = "ffffffff-ffff-4fff-8fff-ffffffffffff"

AY_CURR = "10000000-0000-4000-8000-000000000002"
STU_1 = "20000000-0000-4000-8000-000000000001"
STU_2 = "20000000-0000-4000-8000-000000000002"
GUARDIAN_1 = "30000000-0000-4000-8000-000000000001"

INV_1 = "40000000-0000-4000-8000-000000000001"
INV_2 = "40000000-0000-4000-8000-000000000002"
INV_3 = "40000000-0000-4000-8000-000000000003"

PAY_IND = "50000000-0000-4000-8000-000000000001"
PAY_FAM_MIX = "50000000-0000-4000-8000-000000000002"
PAY_PENDING = "50000000-0000-4000-8000-000000000003"
PAY_REVERSED = "50000000-0000-4000-8000-000000000004"
PAY_BOUNCED = "50000000-0000-4000-8000-000000000005"
PAY_C2 = "50000000-0000-4000-8000-000000000006"

CRED_FAM = "60000000-0000-4000-8000-000000000001"


class _DummyCursor:
    def execute(self, sql: str, params=None) -> None:
        normalized = " ".join(sql.split()).upper()
        for forbidden in ("PAYMENT_ALLOCATIONS", "STUDENT_FEE_LEDGER", "FEE_INVOICES", "RECEIPTS"):
            if f"INSERT INTO {forbidden}" in normalized or f"UPDATE {forbidden}" in normalized or f"DELETE FROM {forbidden}" in normalized:
                raise AssertionError(f"Step 9F.2 must never mutate {forbidden}: {normalized}")

    def fetchone(self):
        return None

    def fetchall(self):
        return []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class _DummyConn:
    def __init__(self, db: "_OfflineFakeDB") -> None:
        self._db = db

    def cursor(self) -> _DummyCursor:
        return _DummyCursor()

    def commit(self) -> None:
        self._db.commits += 1

    def rollback(self) -> None:
        self._db.rollbacks += 1

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class _OfflineFakeDB:
    def __init__(self) -> None:
        self.read_calls = 0
        self.tx_calls = 0
        self.commits = 0
        self.rollbacks = 0
        self.snapshot_provider = None

    def connection(self) -> _DummyConn:
        self.read_calls += 1
        return _DummyConn(self)

    def transaction(self):
        from contextlib import contextmanager

        @contextmanager
        def _tx():
            self.tx_calls += 1
            conn = _DummyConn(self)
            snap = self.snapshot_provider[0]() if self.snapshot_provider else None
            try:
                yield conn
                self.commits += 1
            except Exception:
                self.rollbacks += 1
                if snap is not None and self.snapshot_provider:
                    self.snapshot_provider[1](snap)
                raise

        return _tx()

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


def _access_state(
    *,
    erp_status: str = "ACTIVE",
    grace_policy: str | None = None,
    payments_enabled: bool = True,
) -> dict[str, Any]:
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


class _FakeIDGenerator:
    def __init__(self) -> None:
        self.serial = 0
        self.calls: list[str] = []

    def next_id(self, cur, school_id: str, entity_type: str, require_active_school: bool = True) -> GeneratedBusinessID:
        self.serial += 1
        self.calls.append(f"{entity_type}:{self.serial}")
        return GeneratedBusinessID(
            business_id=f"SCHA-REF-{self.serial:06d}",
            school_id=school_id,
            school_code="SCHA",
            entity_type=entity_type,
            serial=self.serial,
        )


class _FakeAuditRepo:
    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []

    def insert_erp_audit(self, cur, **kwargs) -> None:
        self.entries.append(copy.deepcopy(kwargs))


@dataclass
class _RefundState:
    id: str
    school_id: str
    refund_no: str
    payment_id: str
    student_id: str
    invoice_id: str | None
    amount: Decimal
    refund_mode: str
    reference_no: str | None
    reason: str
    status: str
    idempotency_key: str
    requested_by: str
    approved_by: str | None = None
    rejected_by: str | None = None
    rejected_at: datetime | None = None
    rejection_reason: str | None = None
    completed_by: str | None = None
    processed_at: datetime | None = None
    created_at: datetime = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
    updated_at: datetime = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)


class _InMemoryRefundRepository:
    def __init__(self) -> None:
        self.payments: dict[tuple[str, str], RefundPaymentContextRow] = {}
        self.allocations: dict[tuple[str, str], list[RefundAllocationTargetRow]] = {}
        self.credits: dict[tuple[str, str], RefundAdvanceCreditRow] = {}
        self.invoices: dict[tuple[str, str], RefundInvoiceStateRow] = {}
        self.receipts: dict[tuple[str, str], RefundReceiptSummaryRow] = {}
        self.refunds: dict[str, _RefundState] = {}
        self.idemp: dict[tuple[str, str], PaymentIdempotencyRow] = {}
        self.ledger: list[dict[str, Any]] = []
        self.inject_ledger_failure: bool = False
        self.server_now = datetime(2026, 12, 7, 15, 0, tzinfo=timezone.utc)
        self.actors: dict[tuple[str, str, str], tuple[str, str]] = {
            (SCH_A, ADMIN_A, "TEACHER_ADMIN"): ("Principal Admin", "ADM-001"),
            (SCH_A, CASHIER_1, "CASHIER"): ("Cashier One", "CSH-001"),
            (SCH_A, CASHIER_2, "CASHIER"): ("Cashier Two", "CSH-002"),
            (SCH_B, ADMIN_B, "TEACHER_ADMIN"): ("School B Admin", "ADM-B01"),
        }
        self.students_meta: dict[str, tuple[str, str, str]] = {
            STU_1: ("SCHA-STU-001", "2026-001", "Aarav Verma"),
            STU_2: ("SCHA-STU-002", "2026-002", "Ananya Verma"),
        }
        self.invoices_meta: dict[str, str] = {
            INV_1: "SCHA-INV-0001",
            INV_2: "SCHA-INV-0002",
            INV_3: "SCHA-INV-0003",
        }
        self.lock_trace: list[str] = []
        self.origin_credit_years: dict[tuple[str, str], str] = {}
        self._seq = 0
        self._idemp_seq = 0

    def verify_active_actor(self, cur, school_id: str, actor_id: str, actor_role: str):
        return self.actors.get((school_id, actor_id, actor_role))

    def lock_students_for_share(self, cur, school_id: str, student_ids: list[str]) -> None:
        self.lock_trace.append(f"students_share:{','.join(sorted(set(student_ids)))}")

    def lock_students_for_update(self, cur, school_id: str, student_ids: list[str]) -> None:
        self.lock_trace.append(f"students_for_update:{','.join(sorted(set(student_ids)))}")

    def get_payment_for_refund(self, cur, school_id: str, payment_id: str, *, for_update: bool = False):
        if for_update:
            self.lock_trace.append(f"payment_for_update:{payment_id}")
        return self.payments.get((school_id, payment_id))

    def list_payment_allocation_targets(self, cur, school_id: str, payment_id: str):
        base = self.allocations.get((school_id, payment_id), [])
        out: list[RefundAllocationTargetRow] = []
        for a in base:
            live_inv = self.invoices.get((school_id, a.invoice_id))
            if live_inv is not None:
                out.append(
                    RefundAllocationTargetRow(
                        allocation_id=a.allocation_id,
                        payment_id=a.payment_id,
                        student_id=a.student_id,
                        student_code=a.student_code,
                        admission_no=a.admission_no,
                        student_name=a.student_name,
                        invoice_id=a.invoice_id,
                        invoice_no=a.invoice_no,
                        academic_year_id=a.academic_year_id,
                        academic_year_code=a.academic_year_code,
                        allocated_amount=a.allocated_amount,
                        invoice_total_amount=live_inv.total_amount,
                        invoice_paid_amount=live_inv.paid_amount,
                        invoice_adjusted_amount=live_inv.adjusted_amount,
                        invoice_status=live_inv.status,
                    )
                )
            else:
                out.append(a)
        return out

    def get_advance_credit_for_payment(self, cur, school_id: str, payment_id: str, *, for_update: bool = False):
        if for_update:
            self.lock_trace.append(f"credit_for_update:{payment_id}")
        return self.credits.get((school_id, payment_id))

    def list_payment_refund_summaries(self, cur, school_id: str, payment_id: str):
        return [
            {
                "id": r.id,
                "refund_no": r.refund_no,
                "student_id": r.student_id,
                "invoice_id": r.invoice_id,
                "amount": r.amount,
                "refund_mode": r.refund_mode,
                "status": r.status,
                "created_at": r.created_at,
                "processed_at": r.processed_at,
            }
            for r in self.refunds.values()
            if r.school_id == school_id and r.payment_id == payment_id
        ]

    def get_active_refund_breakdown(self, cur, school_id: str, payment_id: str, *, exclude_refund_id: str | None = None):
        total_active = ZERO
        invoice_reserved: dict[str, Decimal] = {}
        invoice_processed: dict[str, Decimal] = {}
        advance_pending = ZERO
        advance_processed = ZERO
        for r in self.refunds.values():
            if r.school_id != school_id or r.payment_id != payment_id or r.id == exclude_refund_id:
                continue
            if r.status not in ("REQUESTED", "APPROVED", "PROCESSED"):
                continue
            total_active = to_money(total_active + r.amount)
            if r.invoice_id is None:
                if r.status in ("REQUESTED", "APPROVED"):
                    advance_pending = to_money(advance_pending + r.amount)
                else:
                    advance_processed = to_money(advance_processed + r.amount)
            else:
                if r.status in ("REQUESTED", "APPROVED"):
                    invoice_reserved[r.invoice_id] = to_money(invoice_reserved.get(r.invoice_id, ZERO) + r.amount)
                else:
                    invoice_processed[r.invoice_id] = to_money(invoice_processed.get(r.invoice_id, ZERO) + r.amount)
        return {
            "total_active": total_active,
            "invoice_reserved": invoice_reserved,
            "invoice_processed": invoice_processed,
            "advance_pending": advance_pending,
            "advance_processed": advance_processed,
        }

    def _to_record_row(self, r: _RefundState) -> RefundRecordRow:
        pay = self.payments[(r.school_id, r.payment_id)]
        st_code, st_adm, st_name = self.students_meta.get(r.student_id, (None, None, None))
        inv_no = self.invoices_meta.get(r.invoice_id) if r.invoice_id else None
        req_info = self._lookup_actor_name(r.school_id, r.requested_by)
        app_info = self._lookup_actor_name(r.school_id, r.approved_by)
        rej_info = self._lookup_actor_name(r.school_id, r.rejected_by)
        comp_info = self._lookup_actor_name(r.school_id, r.completed_by)
        return RefundRecordRow(
            id=r.id,
            school_id=r.school_id,
            refund_no=r.refund_no,
            payment_id=r.payment_id,
            payment_no=pay.payment_no,
            payment_mode=pay.payment_mode,
            payment_status=pay.status,
            payment_total_amount=pay.total_amount,
            payment_collected_by=pay.collected_by,
            payment_collected_by_role=pay.collected_by_role,
            student_id=r.student_id,
            student_code=st_code,
            student_admission_no=st_adm,
            student_name=st_name,
            invoice_id=r.invoice_id,
            invoice_no=inv_no,
            amount=r.amount,
            refund_mode=r.refund_mode,
            reference_no=r.reference_no,
            reason=r.reason,
            status=r.status,
            idempotency_key=r.idempotency_key,
            requested_by=r.requested_by,
            requested_by_name=req_info[0],
            requested_by_code=req_info[1],
            approved_by=r.approved_by,
            approved_by_name=app_info[0],
            approved_by_code=app_info[1],
            rejected_by=r.rejected_by,
            rejected_by_name=rej_info[0],
            rejected_by_code=rej_info[1],
            rejected_at=r.rejected_at,
            rejection_reason=r.rejection_reason,
            completed_by=r.completed_by,
            completed_by_name=comp_info[0],
            completed_by_code=comp_info[1],
            processed_at=r.processed_at,
            created_at=r.created_at,
            updated_at=r.updated_at,
        )

    def _lookup_actor_name(self, school_id: str, actor_id: str | None) -> tuple[str | None, str | None]:
        if not actor_id:
            return None, None
        for (sid, aid, _role), info in self.actors.items():
            if sid == school_id and aid == actor_id:
                return info
        return None, None

    def get_refund_by_idempotency_key(self, cur, school_id: str, idempotency_key: str):
        for r in self.refunds.values():
            if r.school_id == school_id and r.idempotency_key == idempotency_key:
                return self._to_record_row(r)
        return None

    def create_refund_record(self, cur, **kwargs) -> str:
        self._seq += 1
        rid = f"90000000-0000-4000-8000-{self._seq:012d}"
        now = datetime(2026, 12, 7, 10, self._seq % 60, tzinfo=timezone.utc)
        self.refunds[rid] = _RefundState(
            id=rid,
            school_id=kwargs["school_id"],
            refund_no=kwargs["refund_no"],
            payment_id=kwargs["payment_id"],
            student_id=kwargs["student_id"],
            invoice_id=kwargs["invoice_id"],
            amount=kwargs["amount"],
            refund_mode=kwargs["refund_mode"],
            reference_no=kwargs["reference_no"],
            reason=kwargs["reason"],
            status="REQUESTED",
            idempotency_key=kwargs["idempotency_key"],
            requested_by=kwargs["requested_by"],
            created_at=now,
            updated_at=now,
        )
        return rid

    def get_refund_detail(self, cur, school_id: str, refund_id: str, *, for_update: bool = False):
        if for_update:
            self.lock_trace.append(f"refund_for_update:{refund_id}")
        r = self.refunds.get(refund_id)
        if not r or r.school_id != school_id:
            return None
        return self._to_record_row(r)

    def approve_refund_record(self, cur, *, school_id: str, refund_id: str, approved_by: str) -> bool:
        r = self.refunds.get(refund_id)
        if not r or r.school_id != school_id or r.status != "REQUESTED":
            return False
        r.status = "APPROVED"
        r.approved_by = approved_by
        r.updated_at = datetime(2026, 12, 7, 11, 0, tzinfo=timezone.utc)
        return True

    def reject_refund_record(self, cur, *, school_id: str, refund_id: str, rejected_by: str, rejection_reason: str) -> bool:
        r = self.refunds.get(refund_id)
        if not r or r.school_id != school_id or r.status not in ("REQUESTED", "APPROVED"):
            return False
        r.status = "REJECTED"
        r.rejected_by = rejected_by
        r.rejected_at = datetime(2026, 12, 7, 11, 5, tzinfo=timezone.utc)
        r.rejection_reason = rejection_reason
        r.updated_at = r.rejected_at
        return True

    def _filter_rows(self, school_id: str, **filters) -> list[_RefundState]:
        rows = [r for r in self.refunds.values() if r.school_id == school_id]
        if filters.get("payment_id"):
            rows = [r for r in rows if r.payment_id == filters["payment_id"]]
        if filters.get("student_id"):
            rows = [r for r in rows if r.student_id == filters["student_id"]]
        if filters.get("invoice_id"):
            rows = [r for r in rows if r.invoice_id == filters["invoice_id"]]
        if filters.get("status"):
            rows = [r for r in rows if r.status == filters["status"]]
        if filters.get("refund_mode"):
            rows = [r for r in rows if r.refund_mode == filters["refund_mode"]]
        if filters.get("refund_no"):
            needle = filters["refund_no"].lower()
            rows = [r for r in rows if needle in r.refund_no.lower()]
        if filters.get("requested_by"):
            rows = [r for r in rows if r.requested_by == filters["requested_by"]]
        if filters.get("from_date"):
            rows = [r for r in rows if r.created_at.date() >= filters["from_date"]]
        if filters.get("to_date"):
            rows = [r for r in rows if r.created_at.date() <= filters["to_date"]]
        rows.sort(key=lambda r: (r.created_at, r.id), reverse=True)
        return rows

    def count_refunds(self, cur, school_id: str, **filters) -> int:
        return len(self._filter_rows(school_id, **filters))

    def list_refunds(self, cur, school_id: str, *, limit: int = 50, offset: int = 0, **filters):
        rows = self._filter_rows(school_id, **filters)
        return [self._to_record_row(r) for r in rows[offset : offset + limit]]

    def get_server_timestamp(self, cur) -> datetime:
        return self.server_now

    def reserve_completion_idempotency_key(self, cur, *, school_id: str, idempotency_key: str, request_hash: str, expires_at: datetime):
        if (school_id, idempotency_key) in self.idemp:
            return None
        self._idemp_seq += 1
        row_id = f"80000000-0000-4000-8000-{self._idemp_seq:012d}"
        self.idemp[(school_id, idempotency_key)] = PaymentIdempotencyRow(
            id=row_id,
            school_id=school_id,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            payment_id=None,
            response_status=None,
            response_body=None,
            expires_at=expires_at,
            created_at=self.server_now,
        )
        return row_id

    def get_completion_idempotency_key(self, cur, school_id: str, idempotency_key: str, *, for_update: bool = True):
        return self.idemp.get((school_id, idempotency_key))

    def save_completion_idempotency_response(self, cur, *, school_id: str, idempotency_row_id: str, payment_id: str, response_status: int, response_body: dict[str, Any]):
        for k, row in list(self.idemp.items()):
            if row.school_id == school_id and row.id == idempotency_row_id:
                self.idemp[k] = PaymentIdempotencyRow(
                    id=row.id,
                    school_id=row.school_id,
                    idempotency_key=row.idempotency_key,
                    request_hash=row.request_hash,
                    payment_id=payment_id,
                    response_status=response_status,
                    response_body=copy.deepcopy(response_body),
                    expires_at=row.expires_at,
                    created_at=row.created_at,
                )

    def lock_invoice_for_refund(self, cur, school_id: str, invoice_id: str):
        self.lock_trace.append(f"invoice_for_update:{invoice_id}")
        return self.invoices.get((school_id, invoice_id))

    def get_receipt_summary_for_payment(self, cur, school_id: str, payment_id: str, *, for_share: bool = False):
        if for_share:
            self.lock_trace.append(f"receipt_for_share:{payment_id}")
        return self.receipts.get((school_id, payment_id))

    def get_origin_credit_ledger_academic_year_id(self, cur, school_id: str, credit_id: str):
        return self.origin_credit_years.get((school_id, credit_id))

    def get_fallback_academic_year_id(self, cur, school_id: str) -> str:
        return AY_CURR

    def complete_refund_record(self, cur, *, school_id: str, refund_id: str, refund_mode: str, reference_no: str | None, completed_by: str, processed_at: datetime) -> bool:
        r = self.refunds.get(refund_id)
        if not r or r.school_id != school_id or r.status != "APPROVED":
            return False
        r.status = "PROCESSED"
        r.refund_mode = refund_mode
        r.reference_no = reference_no
        r.completed_by = completed_by
        r.processed_at = processed_at
        r.updated_at = processed_at
        return True

    def update_payment_refund_totals(self, cur, *, school_id: str, payment_id: str, new_refunded_amount: Decimal, new_status: str) -> bool:
        p = self.payments.get((school_id, payment_id))
        if not p or p.status not in ("COMPLETED", "PARTIALLY_REFUNDED"):
            return False
        self.payments[(school_id, payment_id)] = RefundPaymentContextRow(
            **{**p.__dict__, "refunded_amount": new_refunded_amount, "status": new_status}
        )
        return True

    def update_invoice_refund_balance(self, cur, *, school_id: str, invoice_id: str, new_paid_amount: Decimal, new_status: str) -> None:
        inv = self.invoices[(school_id, invoice_id)]
        self.invoices[(school_id, invoice_id)] = RefundInvoiceStateRow(
            **{**inv.__dict__, "paid_amount": new_paid_amount, "status": new_status}
        )

    def update_advance_credit_refund_balance(self, cur, *, school_id: str, credit_id: str, new_refunded_amount: Decimal, new_status: str) -> None:
        for k, c in list(self.credits.items()):
            if c.school_id if hasattr(c, "school_id") else True:
                if c.id == credit_id and k[0] == school_id:
                    self.credits[k] = RefundAdvanceCreditRow(
                        **{**c.__dict__, "refunded_amount": new_refunded_amount, "status": new_status}
                    )

    def get_latest_student_ledger_balance(self, cur, school_id: str, student_id: str) -> Decimal:
        matches = [e for e in self.ledger if e["school_id"] == school_id and e["student_id"] == student_id]
        return matches[-1]["balance_after"] if matches else ZERO

    def append_refund_ledger_entry(self, cur, **kwargs) -> None:
        if self.inject_ledger_failure:
            raise RuntimeError("Simulated PostgreSQL write failure during ledger append")
        self.ledger.append({"entry_type": "REFUND", "direction": "DEBIT", **kwargs})


def _build_env():
    app = create_app(
        config_name="testing",
        config_overrides={
            "ERP_DATABASE_URL": "postgresql://postgres:unused@127.0.0.1:59999/unused",
            "ERP_DB_CONNECT_TIMEOUT": 1,
        },
        load_dotenv_file=False,
    )
    fake_db = _OfflineFakeDB()
    fake_repo = _InMemoryRefundRepository()
    fake_id_gen = _FakeIDGenerator()
    fake_audit = _FakeAuditRepo()
    paid_at = datetime(2026, 12, 6, 9, 30, tzinfo=timezone.utc)

    fake_repo.payments[(SCH_A, PAY_IND)] = RefundPaymentContextRow(
        id=PAY_IND,
        school_id=SCH_A,
        payment_no="SCHA-PAY-000001",
        primary_student_id=STU_1,
        payer_guardian_id=None,
        advance_student_id=None,
        is_family_payment=False,
        academic_year_id=AY_CURR,
        total_amount=Decimal("1000.00"),
        allocated_amount=Decimal("1000.00"),
        advance_amount=Decimal("0.00"),
        refunded_amount=Decimal("0.00"),
        payment_mode="CASH",
        status="COMPLETED",
        collected_by=CASHIER_1,
        collected_by_role="CASHIER",
        paid_at=paid_at,
        payer_name="Rajesh Verma",
        primary_student_code="SCHA-STU-001",
        primary_student_name="Aarav Verma",
    )
    fake_repo.allocations[(SCH_A, PAY_IND)] = [
        RefundAllocationTargetRow(
            allocation_id="70000000-0000-4000-8000-000000000001",
            payment_id=PAY_IND,
            student_id=STU_1,
            student_code="SCHA-STU-001",
            admission_no="2026-001",
            student_name="Aarav Verma",
            invoice_id=INV_1,
            invoice_no="SCHA-INV-0001",
            academic_year_id=AY_CURR,
            academic_year_code="2026-27",
            allocated_amount=Decimal("1000.00"),
            invoice_total_amount=Decimal("1000.00"),
            invoice_paid_amount=Decimal("1000.00"),
            invoice_adjusted_amount=Decimal("0.00"),
            invoice_status="PAID",
        )
    ]

    # Mixed family payment (Stu 1 inv2 700 + Stu 2 inv3 500 + Stu 2 advance 800 where 300 already utilized)
    fake_repo.payments[(SCH_A, PAY_FAM_MIX)] = RefundPaymentContextRow(
        id=PAY_FAM_MIX,
        school_id=SCH_A,
        payment_no="SCHA-PAY-000002",
        primary_student_id=STU_1,
        payer_guardian_id=GUARDIAN_1,
        advance_student_id=STU_2,
        is_family_payment=True,
        academic_year_id=AY_CURR,
        total_amount=Decimal("2000.00"),
        allocated_amount=Decimal("1200.00"),
        advance_amount=Decimal("800.00"),
        refunded_amount=Decimal("0.00"),
        payment_mode="UPI",
        status="COMPLETED",
        collected_by=ADMIN_A,
        collected_by_role="TEACHER_ADMIN",
        paid_at=paid_at,
        payer_name="Sunita Verma",
        primary_student_code="SCHA-STU-001",
        primary_student_name="Aarav Verma",
        advance_student_code="SCHA-STU-002",
        advance_student_name="Ananya Verma",
    )
    fake_repo.allocations[(SCH_A, PAY_FAM_MIX)] = [
        RefundAllocationTargetRow(
            allocation_id="70000000-0000-4000-8000-000000000002",
            payment_id=PAY_FAM_MIX,
            student_id=STU_1,
            student_code="SCHA-STU-001",
            admission_no="2026-001",
            student_name="Aarav Verma",
            invoice_id=INV_2,
            invoice_no="SCHA-INV-0002",
            academic_year_id=AY_CURR,
            academic_year_code="2026-27",
            allocated_amount=Decimal("700.00"),
            invoice_total_amount=Decimal("700.00"),
            invoice_paid_amount=Decimal("700.00"),
            invoice_adjusted_amount=Decimal("0.00"),
            invoice_status="PAID",
        ),
        RefundAllocationTargetRow(
            allocation_id="70000000-0000-4000-8000-000000000003",
            payment_id=PAY_FAM_MIX,
            student_id=STU_2,
            student_code="SCHA-STU-002",
            admission_no="2026-002",
            student_name="Ananya Verma",
            invoice_id=INV_3,
            invoice_no="SCHA-INV-0003",
            academic_year_id=AY_CURR,
            academic_year_code="2026-27",
            allocated_amount=Decimal("500.00"),
            invoice_total_amount=Decimal("500.00"),
            invoice_paid_amount=Decimal("500.00"),
            invoice_adjusted_amount=Decimal("0.00"),
            invoice_status="PAID",
        ),
    ]
    fake_repo.credits[(SCH_A, PAY_FAM_MIX)] = RefundAdvanceCreditRow(
        id=CRED_FAM,
        source_payment_id=PAY_FAM_MIX,
        student_id=STU_2,
        student_code="SCHA-STU-002",
        student_name="Ananya Verma",
        academic_year_id=AY_CURR,
        original_amount=Decimal("800.00"),
        utilized_amount=Decimal("300.00"),
        refunded_amount=Decimal("0.00"),
        reversed_amount=Decimal("0.00"),
        status="AVAILABLE",
    )

    # Ineligible states
    for pid, pno, st, mode in (
        (PAY_PENDING, "SCHA-PAY-000003", "PENDING", "CHEQUE"),
        (PAY_REVERSED, "SCHA-PAY-000004", "REVERSED", "CASH"),
        (PAY_BOUNCED, "SCHA-PAY-000005", "BOUNCED", "CHEQUE"),
    ):
        fake_repo.payments[(SCH_A, pid)] = RefundPaymentContextRow(
            id=pid,
            school_id=SCH_A,
            payment_no=pno,
            primary_student_id=STU_1,
            payer_guardian_id=None,
            advance_student_id=None,
            is_family_payment=False,
            academic_year_id=AY_CURR,
            total_amount=Decimal("500.00"),
            allocated_amount=Decimal("500.00"),
            advance_amount=Decimal("0.00"),
            refunded_amount=Decimal("0.00"),
            payment_mode=mode,
            status=st,
            collected_by=ADMIN_A,
            collected_by_role="TEACHER_ADMIN",
            paid_at=paid_at,
            payer_name="Rajesh Verma",
        )

    fake_repo.payments[(SCH_A, PAY_C2)] = RefundPaymentContextRow(
        id=PAY_C2,
        school_id=SCH_A,
        payment_no="SCHA-PAY-000006",
        primary_student_id=STU_2,
        payer_guardian_id=None,
        advance_student_id=None,
        is_family_payment=False,
        academic_year_id=AY_CURR,
        total_amount=Decimal("600.00"),
        allocated_amount=Decimal("600.00"),
        advance_amount=Decimal("0.00"),
        refunded_amount=Decimal("0.00"),
        payment_mode="CASH",
        status="COMPLETED",
        collected_by=CASHIER_2,
        collected_by_role="CASHIER",
        paid_at=paid_at,
        payer_name="Sunita Verma",
    )
    fake_repo.allocations[(SCH_A, PAY_C2)] = [
        RefundAllocationTargetRow(
            allocation_id="70000000-0000-4000-8000-000000000004",
            payment_id=PAY_C2,
            student_id=STU_2,
            student_code="SCHA-STU-002",
            admission_no="2026-002",
            student_name="Ananya Verma",
            invoice_id=INV_3,
            invoice_no="SCHA-INV-0003",
            academic_year_id=AY_CURR,
            academic_year_code="2026-27",
            allocated_amount=Decimal("600.00"),
            invoice_total_amount=Decimal("600.00"),
            invoice_paid_amount=Decimal("600.00"),
            invoice_adjusted_amount=Decimal("0.00"),
            invoice_status="PAID",
        )
    ]
    fake_repo.invoices[(SCH_A, INV_1)] = RefundInvoiceStateRow(
        id=INV_1,
        invoice_no="SCHA-INV-0001",
        student_id=STU_1,
        academic_year_id=AY_CURR,
        total_amount=Decimal("1000.00"),
        paid_amount=Decimal("1000.00"),
        adjusted_amount=Decimal("0.00"),
        status="PAID",
        due_date=date(2026, 12, 15),
    )
    fake_repo.invoices[(SCH_A, INV_2)] = RefundInvoiceStateRow(
        id=INV_2,
        invoice_no="SCHA-INV-0002",
        student_id=STU_1,
        academic_year_id="10000000-0000-4000-8000-000000000001",
        total_amount=Decimal("900.00"),
        paid_amount=Decimal("700.00"),
        adjusted_amount=Decimal("200.00"),
        status="PAID",
        due_date=date(2026, 4, 15),
    )
    fake_repo.invoices[(SCH_A, INV_3)] = RefundInvoiceStateRow(
        id=INV_3,
        invoice_no="SCHA-INV-0003",
        student_id=STU_2,
        academic_year_id=AY_CURR,
        total_amount=Decimal("500.00"),
        paid_amount=Decimal("500.00"),
        adjusted_amount=Decimal("0.00"),
        status="PAID",
        due_date=date(2026, 12, 15),
    )
    fake_repo.receipts[(SCH_A, PAY_IND)] = RefundReceiptSummaryRow(
        id="91000000-0000-4000-8000-000000000001",
        receipt_no="SCHA-RCP-000001",
        status="ACTIVE",
        total_amount=Decimal("1000.00"),
        issued_at=paid_at,
    )
    fake_repo.receipts[(SCH_A, PAY_FAM_MIX)] = RefundReceiptSummaryRow(
        id="91000000-0000-4000-8000-000000000002",
        receipt_no="SCHA-RCP-000002",
        status="ACTIVE",
        total_amount=Decimal("2000.00"),
        issued_at=paid_at,
    )
    # Initial reconciled student_fee_ledger balances (INV_1 paid 0.00, INV_2 paid + INV_3 paid - STU_2 avail advance 500.00 = -500.00)
    fake_repo.ledger.append({"school_id": SCH_A, "student_id": STU_1, "balance_after": Decimal("0.00")})
    fake_repo.ledger.append({"school_id": SCH_A, "student_id": STU_2, "balance_after": Decimal("-500.00")})

    def _take_snapshot():
        return (
            copy.deepcopy(fake_repo.payments),
            copy.deepcopy(fake_repo.credits),
            copy.deepcopy(fake_repo.invoices),
            copy.deepcopy(fake_repo.refunds),
            copy.deepcopy(fake_repo.idemp),
            copy.deepcopy(fake_repo.ledger),
            copy.deepcopy(fake_audit.entries),
        )

    def _restore_snapshot(snap):
        fake_repo.payments, fake_repo.credits, fake_repo.invoices, fake_repo.refunds, fake_repo.idemp, fake_repo.ledger, fake_audit.entries = snap

    fake_db.snapshot_provider = (_take_snapshot, _restore_snapshot)

    app.extensions["db"] = fake_db
    ent = _FakeEntitlementService(fake_db)
    ent.school_states[SCH_A] = _access_state()
    ent.school_states[SCH_B] = _access_state()
    app.extensions["entitlement_service"] = ent
    app.extensions["refund_service"] = RefundService(
        db=fake_db,
        id_generator=fake_id_gen,
        repository=fake_repo,
        audit_repo=fake_audit,
    )

    identities = {
        ADMIN_A: AuthenticatedERPIdentity(ADMIN_A, SCH_A, "SCHA", "LEGACY_STAFF", "TEACHER_ADMIN", "ADM-001", "Principal Admin"),
        ADMIN_B: AuthenticatedERPIdentity(ADMIN_B, SCH_B, "SCHB", "LEGACY_STAFF", "TEACHER_ADMIN", "ADM-B01", "School B Admin"),
        CASHIER_1: AuthenticatedERPIdentity(CASHIER_1, SCH_A, "SCHA", "ERP_CASHIER", "CASHIER", "CSH-001", "Cashier One", 1),
        CASHIER_2: AuthenticatedERPIdentity(CASHIER_2, SCH_A, "SCHA", "ERP_CASHIER", "CASHIER", "CSH-002", "Cashier Two", 1),
        TEACHER_A: AuthenticatedERPIdentity(TEACHER_A, SCH_A, "SCHA", "LEGACY_STAFF", "TEACHER", "TCH-001", "Teacher A"),
        QR_STAFF_A: AuthenticatedERPIdentity(QR_STAFF_A, SCH_A, "SCHA", "LEGACY_STAFF", "QR_STAFF", "QR-001", "QR Staff"),
        ACCOUNTANT_A: AuthenticatedERPIdentity(ACCOUNTANT_A, SCH_A, "SCHA", "LEGACY_STAFF", "ACCOUNTANT", "ACC-001", "Accountant"),
        SUPER_ADMIN: AuthenticatedERPIdentity(SUPER_ADMIN, None, None, "PLATFORM_SUPER_ADMIN", "SUPER_ADMIN", "SA-001", "Super Admin", 1),
    }

    token_svc = app.extensions["token_service"]
    tokens = {
        uid: token_svc.issue_access_token(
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
    return app, app.test_client(), fake_db, fake_repo, fake_id_gen, fake_audit, ent, tokens


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_step9f2_permissions_and_future_namespace_guard():
    for perm in ("payments:refunds:read", "payments:refunds:request", "payments:refunds:approve"):
        assert perm in SCHOOL_ACTIVE_PERMISSIONS
        assert perm in ROLE_PERMISSIONS["TEACHER_ADMIN"]

    assert "payments:refunds:read" in ROLE_PERMISSIONS["CASHIER"]
    assert "payments:refunds:request" in ROLE_PERMISSIONS["CASHIER"]
    assert "payments:refunds:approve" not in ROLE_PERMISSIONS["CASHIER"]
    assert "payments:refunds:create" in FUTURE_PERMISSION_NAMESPACES["payments"]
    assert len(FUTURE_PERMISSION_NAMESPACES["payments"]) >= 2

    for denied_role in ("TEACHER", "QR_STAFF", "QR_OPERATOR", "ACCOUNTANT", "TRANSPORT_MANAGER", "LIBRARIAN"):
        assert "payments:refunds:read" not in ROLE_PERMISSIONS[denied_role]
        assert "payments:refunds:request" not in ROLE_PERMISSIONS[denied_role]
        assert "payments:refunds:approve" not in ROLE_PERMISSIONS[denied_role]


def test_step9f2_eligibility_and_individual_partial_full_requests():
    _, client, fake_db, fake_repo, fake_id_gen, fake_audit, _, toks = _build_env()
    pay_before = copy.deepcopy(fake_repo.payments[(SCH_A, PAY_IND)])

    elig_resp = client.get(
        f"/api/erp/payments/{PAY_IND}/refund-eligibility",
        headers=_auth(toks[CASHIER_1]),
    )
    assert elig_resp.status_code == 200
    assert elig_resp.headers["Cache-Control"] == "private, no-store"
    assert elig_resp.headers["X-Content-Type-Options"] == "nosniff"
    elig = elig_resp.get_json()["data"]
    assert elig["is_eligible"] is True
    assert elig["total_refundable_remaining"] == "1000.00"
    assert elig["allocations"][0]["remaining_refundable_amount"] == "1000.00"

    # First partial request (400.00)
    r1 = client.post(
        "/api/erp/payments/refunds",
        headers=_auth(toks[CASHIER_1]),
        json={
            "payment_id": PAY_IND,
            "student_id": STU_1,
            "invoice_id": INV_1,
            "amount": "400.00",
            "refund_mode": "CASH",
            "reason": "Fee concession approved post payment",
            "idempotency_key": "req-ind-001",
        },
    )
    assert r1.status_code == 201
    assert r1.headers["Cache-Control"] == "private, no-store"
    d1 = r1.get_json()["data"]["refund"]
    assert d1["refund_no"] == "SCHA-REF-000001"
    assert d1["status"] == "REQUESTED"
    assert d1["reserved_against_balance"] is True
    assert d1["financial_mutation_applied"] is False

    # Eligibility reflects reserved 400.00 -> 600.00 left; payment header untouched!
    elig2 = client.get(
        f"/api/erp/payments/{PAY_IND}/refund-eligibility",
        headers=_auth(toks[CASHIER_1]),
    ).get_json()["data"]
    assert elig2["total_active_refund_amount"] == "400.00"
    assert elig2["total_refundable_remaining"] == "600.00"
    assert fake_repo.payments[(SCH_A, PAY_IND)] == pay_before

    # Second partial request for exact remaining 600.00 succeeds
    r2 = client.post(
        "/api/erp/payments/refunds",
        headers=_auth(toks[CASHIER_1]),
        json={
            "payment_id": PAY_IND,
            "student_id": STU_1,
            "invoice_id": INV_1,
            "amount": "600.00",
            "refund_mode": "UPI",
            "reference_no": "REF-REQ-991",
            "reason": "Balance returned after withdrawal",
            "idempotency_key": "req-ind-002",
        },
    )
    assert r2.status_code == 201
    assert r2.get_json()["data"]["refund"]["refund_no"] == "SCHA-REF-000002"

    # Excessive third request (0.01) blocked with 409 and does NOT burn a refund ID serial
    r3 = client.post(
        "/api/erp/payments/refunds",
        headers=_auth(toks[CASHIER_1]),
        json={
            "payment_id": PAY_IND,
            "student_id": STU_1,
            "invoice_id": INV_1,
            "amount": "0.01",
            "refund_mode": "CASH",
            "reason": "Over-refund attempt",
            "idempotency_key": "req-ind-003",
        },
    )
    assert r3.status_code == 409
    assert len(fake_id_gen.calls) == 2
    assert len(fake_audit.entries) == 2
    assert all(e["action"] == "REFUND_REQUESTED" for e in fake_audit.entries)
    assert fake_db.commits == 2
    assert fake_db.rollbacks == 1


def test_step9f2_family_attribution_and_mixed_advance_refunds():
    _, client, _, fake_repo, _, _, _, toks = _build_env()

    # Family eligibility exposes sibling1 (700), sibling2 (500), and unused advance (800 - 300 = 500)
    elig = client.get(
        f"/api/erp/payments/{PAY_FAM_MIX}/refund-eligibility",
        headers=_auth(toks[ADMIN_A]),
    ).get_json()["data"]
    assert elig["total_refundable_remaining"] == "1700.00"
    assert elig["advance"]["utilized_amount"] == "300.00"
    assert elig["advance"]["remaining_refundable_amount"] == "500.00"

    # Multi-target lump sum blocked
    r_multi = client.post(
        "/api/erp/payments/refunds",
        headers=_auth(toks[ADMIN_A]),
        json={
            "payment_id": PAY_FAM_MIX,
            "student_id": STU_1,
            "amount": "200.00",
            "refund_mode": "CASH",
            "reason": "Multi target attempt",
            "idempotency_key": "req-fam-bad1",
            "allocations": [{"invoice_id": INV_2, "amount": "200.00"}],
        },
    )
    assert r_multi.status_code == 400

    # Mismatched student + invoice attribution rejected (STU_2 did not pay INV_2)
    r_mismatch = client.post(
        "/api/erp/payments/refunds",
        headers=_auth(toks[ADMIN_A]),
        json={
            "payment_id": PAY_FAM_MIX,
            "student_id": STU_2,
            "invoice_id": INV_2,
            "amount": "200.00",
            "refund_mode": "CASH",
            "reason": "Wrong sibling invoice attribution",
            "idempotency_key": "req-fam-bad2",
        },
    )
    assert r_mismatch.status_code == 400

    # Wrong student for advance (advance belongs to STU_2, not STU_1)
    r_adv_wrong = client.post(
        "/api/erp/payments/refunds",
        headers=_auth(toks[ADMIN_A]),
        json={
            "payment_id": PAY_FAM_MIX,
            "student_id": STU_1,
            "invoice_id": None,
            "amount": "200.00",
            "refund_mode": "BANK_TRANSFER",
            "reason": "Wrong advance owner",
            "idempotency_key": "req-fam-bad3",
        },
    )
    assert r_adv_wrong.status_code == 400

    # Valid sibling 1 invoice refund
    r_sib1 = client.post(
        "/api/erp/payments/refunds",
        headers=_auth(toks[ADMIN_A]),
        json={
            "payment_id": PAY_FAM_MIX,
            "student_id": STU_1,
            "invoice_id": INV_2,
            "amount": "300.00",
            "refund_mode": "NEFT",
            "reason": "Sibling 1 tuition adjustment",
            "idempotency_key": "req-fam-sib1",
        },
    )
    assert r_sib1.status_code == 201
    assert r_sib1.get_json()["data"]["refund"]["target_type"] == "INVOICE_ALLOCATION"

    # Advance refund exceeding unused 500.00 blocked (600.00 > 800 - 300)
    r_adv_over = client.post(
        "/api/erp/payments/refunds",
        headers=_auth(toks[ADMIN_A]),
        json={
            "payment_id": PAY_FAM_MIX,
            "student_id": STU_2,
            "invoice_id": None,
            "amount": "600.00",
            "refund_mode": "IMPS",
            "reason": "Over unused advance",
            "idempotency_key": "req-fam-adv-over",
        },
    )
    assert r_adv_over.status_code == 409

    # Valid unused advance refund (400.00 <= 500.00)
    r_adv_ok = client.post(
        "/api/erp/payments/refunds",
        headers=_auth(toks[ADMIN_A]),
        json={
            "payment_id": PAY_FAM_MIX,
            "student_id": STU_2,
            "invoice_id": None,
            "amount": "400.00",
            "refund_mode": "BANK_TRANSFER",
            "reason": "Refund unused advance credit",
            "idempotency_key": "req-fam-adv-ok",
        },
    )
    assert r_adv_ok.status_code == 201
    d_adv = r_adv_ok.get_json()["data"]["refund"]
    assert d_adv["target_type"] == "ADVANCE_CREDIT"
    assert d_adv["invoice_id"] is None
    assert d_adv["student_id"] == STU_2
    assert fake_repo.credits[(SCH_A, PAY_FAM_MIX)].refunded_amount == ZERO


def test_step9f2_idempotency_replay_conflict_and_validation():
    _, client, _, _, fake_id_gen, _, _, toks = _build_env()
    payload = {
        "payment_id": PAY_IND,
        "student_id": STU_1,
        "invoice_id": INV_1,
        "amount": "250.00",
        "refund_mode": "UPI",
        "reason": "Duplicate transfer correction",
        "idempotency_key": "idem-exact-001",
    }
    first = client.post("/api/erp/payments/refunds", headers=_auth(toks[CASHIER_1]), json=payload)
    assert first.status_code == 201
    assert first.get_json()["data"]["refund"]["idempotent_replay"] is False

    replay = client.post("/api/erp/payments/refunds", headers=_auth(toks[CASHIER_1]), json=payload)
    assert replay.status_code == 200
    assert replay.get_json()["data"]["refund"]["idempotent_replay"] is True
    assert replay.get_json()["data"]["refund"]["refund_no"] == "SCHA-REF-000001"
    assert len(fake_id_gen.calls) == 1

    mismatch = client.post(
        "/api/erp/payments/refunds",
        headers=_auth(toks[CASHIER_1]),
        json={**payload, "amount": "260.00"},
    )
    assert mismatch.status_code == 409

    for bad_payload in (
        {**payload, "idempotency_key": "bad-float", "amount": 25.5},
        {**payload, "idempotency_key": "bad-zero", "amount": "0.00"},
        {**payload, "idempotency_key": "bad-gw", "refund_mode": "ONLINE_GATEWAY"},
        {**payload, "idempotency_key": "bad-chq", "refund_mode": "CHEQUE_REVERSAL"},
        {**payload, "idempotency_key": "bad-pan", "card_number": "4111111111111111"},
        {**payload, "idempotency_key": "bad-short", "reason": "ok"},
    ):
        resp = client.post("/api/erp/payments/refunds", headers=_auth(toks[CASHIER_1]), json=bad_payload)
        assert resp.status_code == 400


def test_step9f2_approve_reject_cancel_lifecycle_and_lock_order():
    _, client, _, fake_repo, _, fake_audit, _, toks = _build_env()

    # Ineligible payment statuses (PENDING / REVERSED / BOUNCED)
    for bad_pid in (PAY_PENDING, PAY_REVERSED, PAY_BOUNCED):
        e = client.get(f"/api/erp/payments/{bad_pid}/refund-eligibility", headers=_auth(toks[ADMIN_A]))
        assert e.status_code == 200
        assert e.get_json()["data"]["is_eligible"] is False
        req = client.post(
            "/api/erp/payments/refunds",
            headers=_auth(toks[ADMIN_A]),
            json={
                "payment_id": bad_pid,
                "student_id": STU_1,
                "invoice_id": INV_1,
                "amount": "100.00",
                "refund_mode": "CASH",
                "reason": "Attempt on ineligible payment",
                "idempotency_key": f"inelig-{bad_pid}",
            },
        )
        assert req.status_code == 409

    # Create + Verify canonical lock order (students_share -> payment_for_update -> credit_for_update -> refund/id)
    fake_repo.lock_trace.clear()
    c_adv = client.post(
        "/api/erp/payments/refunds",
        headers=_auth(toks[ADMIN_A]),
        json={
            "payment_id": PAY_FAM_MIX,
            "student_id": STU_2,
            "invoice_id": None,
            "amount": "200.00",
            "refund_mode": "CASH",
            "reason": "Advance refund lifecycle test",
            "idempotency_key": "life-adv-01",
        },
    )
    assert c_adv.status_code == 201
    rid_adv = c_adv.get_json()["data"]["refund"]["refund_id"]
    assert fake_repo.lock_trace[0].startswith("students_share:")
    assert fake_repo.lock_trace[1] == f"payment_for_update:{PAY_FAM_MIX}"
    assert fake_repo.lock_trace[2] == f"credit_for_update:{PAY_FAM_MIX}"

    # Approve REQUESTED -> APPROVED
    app_resp = client.post(
        f"/api/erp/payments/refunds/{rid_adv}/approve",
        headers=_auth(toks[ADMIN_A]),
        json={"remarks": "Verified guardian bank proof"},
    )
    assert app_resp.status_code == 200
    assert app_resp.get_json()["data"]["refund"]["status"] == "APPROVED"
    assert app_resp.get_json()["data"]["refund"]["financial_mutation_applied"] is False

    # Re-approving APPROVED rejected (409)
    re_app = client.post(f"/api/erp/payments/refunds/{rid_adv}/approve", headers=_auth(toks[ADMIN_A]), json={})
    assert re_app.status_code == 409

    # Admin rejects APPROVED refund (or could cancel) -> REJECTED + reservation freed
    rej_resp = client.post(
        f"/api/erp/payments/refunds/{rid_adv}/reject",
        headers=_auth(toks[ADMIN_A]),
        json={"reason": "Parent withdrew refund request"},
    )
    assert rej_resp.status_code == 200
    assert rej_resp.get_json()["data"]["refund"]["status"] == "REJECTED"
    assert rej_resp.get_json()["data"]["refund"]["reserved_against_balance"] is False

    # Rejecting terminal REJECTED fails (409)
    re_rej = client.post(
        f"/api/erp/payments/refunds/{rid_adv}/reject",
        headers=_auth(toks[ADMIN_A]),
        json={"reason": "Repeat reject"},
    )
    assert re_rej.status_code == 409

    # Cashier creates + cancels own REQUESTED refund -> REJECTED with CANCELLED_BY_REQUESTER prefix
    c_csh = client.post(
        "/api/erp/payments/refunds",
        headers=_auth(toks[CASHIER_1]),
        json={
            "payment_id": PAY_IND,
            "student_id": STU_1,
            "invoice_id": INV_1,
            "amount": "500.00",
            "refund_mode": "CASH",
            "reason": "Entered wrong amount initially",
            "idempotency_key": "life-csh-01",
        },
    )
    rid_csh = c_csh.get_json()["data"]["refund"]["refund_id"]
    can_resp = client.post(
        f"/api/erp/payments/refunds/{rid_csh}/cancel",
        headers=_auth(toks[CASHIER_1]),
        json={"reason": "Corrected amount needed"},
    )
    assert can_resp.status_code == 200
    can_data = can_resp.get_json()["data"]["refund"]
    assert can_data["status"] == "REJECTED"
    assert can_data["is_cancelled"] is True
    assert can_data["workflow_outcome"] == "CANCELLED"
    assert can_data["rejection_reason"].startswith("CANCELLED_BY_REQUESTER:")

    # Eligibility returns to 1000.00 after cancellation!
    elig_after = client.get(
        f"/api/erp/payments/{PAY_IND}/refund-eligibility",
        headers=_auth(toks[CASHIER_1]),
    ).get_json()["data"]
    assert elig_after["total_refundable_remaining"] == "1000.00"

    assert [e["action"] for e in fake_audit.entries] == [
        "REFUND_REQUESTED",
        "REFUND_APPROVED",
        "REFUND_REJECTED",
        "REFUND_REQUESTED",
        "REFUND_CANCELLED",
    ]
    # Step 9F.3 /complete, 9F.4 /reverse, and 9F.5 /cheques/*/clear are all implemented
    assert (
        client.post(
            f"/api/erp/payments/refunds/{rid_csh}/complete",
            headers=_auth(toks[ADMIN_A]),
            json={"refund_mode": "CASH", "confirmed_returned": True, "idempotency_key": "term-can-01"},
        ).status_code
        == 409
    )
    assert client.post(f"/api/erp/payments/{PAY_IND}/reverse", headers=_auth(toks[ADMIN_A]), json={}).status_code == 400
    assert client.post(f"/api/erp/payments/cheques/{PAY_IND}/clear", headers=_auth(toks[ADMIN_A]), json={}).status_code == 400


def test_step9f2_rbac_cashier_isolation_cross_tenant_and_entitlements():
    _, client, _, fake_repo, _, _, ent, toks = _build_env()

    # Create cashier1 and admin refunds
    r_c1 = client.post(
        "/api/erp/payments/refunds",
        headers=_auth(toks[CASHIER_1]),
        json={
            "payment_id": PAY_IND,
            "student_id": STU_1,
            "invoice_id": INV_1,
            "amount": "300.00",
            "refund_mode": "CASH",
            "reason": "Cashier 1 request",
            "idempotency_key": "sec-c1-01",
        },
    )
    rid_c1 = r_c1.get_json()["data"]["refund"]["refund_id"]

    r_c2 = client.post(
        "/api/erp/payments/refunds",
        headers=_auth(toks[CASHIER_2]),
        json={
            "payment_id": PAY_C2,
            "student_id": STU_2,
            "invoice_id": INV_3,
            "amount": "200.00",
            "refund_mode": "CASH",
            "reason": "Cashier 2 request",
            "idempotency_key": "sec-c2-01",
        },
    )
    rid_c2 = r_c2.get_json()["data"]["refund"]["refund_id"]

    # Cashier 1 cannot approve/reject own request, view Cashier 2 payment eligibility/refund, or filter by Cashier 2
    assert client.post(f"/api/erp/payments/refunds/{rid_c1}/approve", headers=_auth(toks[CASHIER_1]), json={}).status_code == 403
    assert client.post(f"/api/erp/payments/refunds/{rid_c1}/reject", headers=_auth(toks[CASHIER_1]), json={"reason": "bad"}).status_code == 403
    assert client.get(f"/api/erp/payments/{PAY_C2}/refund-eligibility", headers=_auth(toks[CASHIER_1])).status_code == 403
    assert client.get(f"/api/erp/payments/refunds/{rid_c2}", headers=_auth(toks[CASHIER_1])).status_code == 403
    assert client.post(f"/api/erp/payments/refunds/{rid_c2}/cancel", headers=_auth(toks[CASHIER_1]), json={}).status_code == 403
    assert client.get(f"/api/erp/payments/refunds?requested_by={CASHIER_2}", headers=_auth(toks[CASHIER_1])).status_code == 403

    # Cashier list only returns Cashier 1's own refunds
    c1_list = client.get("/api/erp/payments/refunds", headers=_auth(toks[CASHIER_1])).get_json()["data"]
    assert c1_list["scope"] == "OWN_REQUESTS_ONLY"
    assert [x["refund_id"] for x in c1_list["refunds"]] == [rid_c1]

    # Admin sees both refunds school-wide
    adm_list = client.get("/api/erp/payments/refunds", headers=_auth(toks[ADMIN_A])).get_json()["data"]
    assert adm_list["scope"] == "SCHOOL_WIDE"
    assert adm_list["pagination"]["total_count"] == 2

    # Cashier cannot cancel APPROVED refund
    assert client.post(f"/api/erp/payments/refunds/{rid_c1}/approve", headers=_auth(toks[ADMIN_A]), json={}).status_code == 200
    assert client.post(f"/api/erp/payments/refunds/{rid_c1}/cancel", headers=_auth(toks[CASHIER_1]), json={}).status_code == 403

    # Non-financial roles & SUPER_ADMIN blocked (403)
    for denied_uid in (TEACHER_A, QR_STAFF_A, ACCOUNTANT_A, SUPER_ADMIN):
        assert client.get("/api/erp/payments/refunds", headers=_auth(toks[denied_uid])).status_code == 403
        assert client.post(f"/api/erp/payments/refunds/{rid_c2}/approve", headers=_auth(toks[denied_uid]), json={}).status_code == 403

    # Cross-tenant SCH_B admin blocked (404)
    assert client.get(f"/api/erp/payments/{PAY_IND}/refund-eligibility", headers=_auth(toks[ADMIN_B])).status_code == 404
    assert client.get(f"/api/erp/payments/refunds/{rid_c1}", headers=_auth(toks[ADMIN_B])).status_code == 404
    assert client.post(f"/api/erp/payments/refunds/{rid_c2}/approve", headers=_auth(toks[ADMIN_B]), json={}).status_code == 404

    # Subscription / Module / Inactive actor enforcement
    ent.school_states[SCH_A] = _access_state(erp_status="GRACE", grace_policy="READ_ONLY")
    assert client.get("/api/erp/payments/refunds", headers=_auth(toks[ADMIN_A])).status_code == 200

    ent.school_states[SCH_A] = _access_state(erp_status="GRACE", grace_policy="LOCKED")
    assert client.get("/api/erp/payments/refunds", headers=_auth(toks[ADMIN_A])).status_code == 403

    ent.school_states[SCH_A] = _access_state(payments_enabled=False)
    assert client.post(
        "/api/erp/payments/refunds",
        headers=_auth(toks[ADMIN_A]),
        json={
            "payment_id": PAY_IND,
            "student_id": STU_1,
            "invoice_id": INV_1,
            "amount": "50.00",
            "refund_mode": "CASH",
            "reason": "Module off check",
            "idempotency_key": "mod-off-01",
        },
    ).status_code == 403

    ent.school_states[SCH_A] = _access_state()
    del fake_repo.actors[(SCH_A, CASHIER_1, "CASHIER")]
    assert client.get("/api/erp/payments/refunds", headers=_auth(toks[CASHIER_1])).status_code == 403


def test_step9f2_list_filters_pagination_and_empty_body_actions():
    _, client, _, _, _, _, _, toks = _build_env()

    c1 = client.post(
        "/api/erp/payments/refunds",
        headers=_auth(toks[CASHIER_1]),
        json={
            "payment_id": PAY_IND,
            "student_id": STU_1,
            "invoice_id": INV_1,
            "amount": "150.00",
            "refund_mode": "CASH",
            "reason": "Filter check 1",
            "idempotency_key": "flt-001",
        },
    )
    rid1 = c1.get_json()["data"]["refund"]["refund_id"]
    c2 = client.post(
        "/api/erp/payments/refunds",
        headers=_auth(toks[ADMIN_A]),
        json={
            "payment_id": PAY_FAM_MIX,
            "student_id": STU_1,
            "invoice_id": INV_2,
            "amount": "225.00",
            "refund_mode": "NEFT",
            "reason": "Filter check 2",
            "idempotency_key": "flt-002",
        },
    )
    rid2 = c2.get_json()["data"]["refund"]["refund_id"]

    # Empty body on /approve and /cancel works without Content-Type or JSON errors
    assert client.post(f"/api/erp/payments/refunds/{rid2}/approve", headers=_auth(toks[ADMIN_A])).status_code == 200
    assert client.post(f"/api/erp/payments/refunds/{rid1}/cancel", headers=_auth(toks[CASHIER_1])).status_code == 200

    # Filters + pagination
    flt_st = client.get("/api/erp/payments/refunds?status=APPROVED&refund_mode=NEFT", headers=_auth(toks[ADMIN_A]))
    assert flt_st.status_code == 200
    assert [x["refund_id"] for x in flt_st.get_json()["data"]["refunds"]] == [rid2]

    pg = client.get("/api/erp/payments/refunds?limit=1&offset=1", headers=_auth(toks[ADMIN_A])).get_json()["data"]
    assert pg["pagination"]["limit"] == 1
    assert pg["pagination"]["offset"] == 1
    assert pg["pagination"]["total_count"] == 2
    assert pg["pagination"]["returned_count"] == 1

    bad_range = client.get(
        "/api/erp/payments/refunds?from_date=2026-12-10&to_date=2026-12-01",
        headers=_auth(toks[ADMIN_A]),
    )
    assert bad_range.status_code == 400


def _reconciled_student_balance(fake_repo: _InMemoryRefundRepository, student_id: str) -> Decimal:
    inv_rem = sum(
        (
            max(ZERO, to_money(inv.total_amount - inv.paid_amount - inv.adjusted_amount))
            for (sid, _), inv in fake_repo.invoices.items()
            if sid == SCH_A and inv.student_id == student_id and inv.status not in ("DRAFT", "VOID")
        ),
        ZERO,
    )
    adv_avail = sum(
        (
            max(ZERO, to_money(c.original_amount - c.utilized_amount - c.refunded_amount - c.reversed_amount))
            for (sid, _), c in fake_repo.credits.items()
            if sid == SCH_A and c.student_id == student_id and c.status == "AVAILABLE"
        ),
        ZERO,
    )
    return to_money(inv_rem - adv_avail)


def _create_and_approve(client, toks, *, payload: dict[str, Any]) -> str:
    req = client.post("/api/erp/payments/refunds", headers=_auth(toks[ADMIN_A]), json=payload)
    assert req.status_code == 201
    rid = req.get_json()["data"]["refund"]["refund_id"]
    app_r = client.post(f"/api/erp/payments/refunds/{rid}/approve", headers=_auth(toks[ADMIN_A]), json={})
    assert app_r.status_code == 200
    return rid


def test_step9f3_permissions_and_complete_validation_guards():
    _, client, _, _, _, _, _, toks = _build_env()
    assert "payments:refunds:complete" in SCHOOL_ACTIVE_PERMISSIONS
    assert "payments:refunds:complete" in ROLE_PERMISSIONS["TEACHER_ADMIN"]
    assert "payments:refunds:complete" not in ROLE_PERMISSIONS["CASHIER"]
    assert "payments:refunds:create" in FUTURE_PERMISSION_NAMESPACES["payments"]

    rid = _create_and_approve(
        client,
        toks,
        payload={
            "payment_id": PAY_IND,
            "student_id": STU_1,
            "invoice_id": INV_1,
            "amount": "200.00",
            "refund_mode": "UPI",
            "reason": "Validation guard test",
            "idempotency_key": "9f3-val-req-1",
        },
    )

    # Disallowed amount/attribution override, missing confirmation, missing reference for UPI, blocked mode
    for bad_body in (
        {"refund_mode": "CASH", "confirmed_returned": True, "idempotency_key": "b1", "amount": "100.00"},
        {"refund_mode": "CASH", "confirmed_returned": True, "idempotency_key": "b2", "invoice_id": INV_2},
        {"refund_mode": "CASH", "confirmed_returned": False, "idempotency_key": "b3"},
        {"refund_mode": "UPI", "confirmed_returned": True, "idempotency_key": "b4"},
        {"refund_mode": "ONLINE_GATEWAY", "reference_no": "GW123", "confirmed_returned": True, "idempotency_key": "b5"},
        {"refund_mode": "CASH", "confirmed_returned": True, "idempotency_key": "b6", "card_number": "4111111111111111"},
    ):
        resp = client.post(f"/api/erp/payments/refunds/{rid}/complete", headers=_auth(toks[ADMIN_A]), json=bad_body)
        assert resp.status_code == 400


def test_step9f3_invoice_allocated_partial_and_full_completion():
    _, client, _, fake_repo, _, fake_audit, _, toks = _build_env()
    orig_allocs = copy.deepcopy(fake_repo.allocations[(SCH_A, PAY_IND)])

    # 1. Partial refund 400.00 of 1000.00 (CASH)
    rid1 = _create_and_approve(
        client,
        toks,
        payload={
            "payment_id": PAY_IND,
            "student_id": STU_1,
            "invoice_id": INV_1,
            "amount": "400.00",
            "refund_mode": "CASH",
            "reason": "Partial fee revision",
            "idempotency_key": "9f3-p1",
        },
    )
    fake_repo.lock_trace.clear()
    comp1 = client.post(
        f"/api/erp/payments/refunds/{rid1}/complete",
        headers=_auth(toks[ADMIN_A]),
        json={"refund_mode": "CASH", "confirmed_refund_paid": True, "idempotency_key": "9f3-c1"},
    )
    assert comp1.status_code == 200
    assert comp1.get_json()["message"] == "Manual refund completion recorded"
    assert comp1.headers["Cache-Control"] == "private, no-store"
    assert comp1.headers["X-Content-Type-Options"] == "nosniff"
    assert fake_repo.lock_trace[0] == f"students_for_update:{STU_1}"
    assert fake_repo.lock_trace[1] == f"payment_for_update:{PAY_IND}"
    d1 = comp1.get_json()["data"]
    assert "payout completed" not in str(d1).lower()
    assert "does not initiate or verify" in d1["refund"]["policy_notice"]
    assert d1["refund"]["status"] == "PROCESSED"
    assert d1["refund"]["completed_by"]["id"] == ADMIN_A
    assert d1["payment"]["status"] == "PARTIALLY_REFUNDED"
    assert d1["payment"]["original_received_amount"] == "1000.00"
    assert d1["payment"]["cumulative_refunded_amount"] == "400.00"
    assert d1["payment"]["net_settled_amount"] == "600.00"
    assert d1["payment"]["remaining_refundable_amount"] == "600.00"
    assert d1["receipt"]["status"] == "ACTIVE"
    assert d1["receipt"]["is_active_payment_confirmation"] is True
    assert d1["financial_adjustment"]["invoice"]["paid_before"] == "1000.00"
    assert d1["financial_adjustment"]["invoice"]["paid_after"] == "600.00"
    assert d1["financial_adjustment"]["invoice"]["remaining_after"] == "400.00"
    assert d1["financial_adjustment"]["invoice"]["status_after"] == "PARTIAL"
    assert d1["financial_adjustment"]["ledger_entry"]["entry_type"] == "REFUND"
    assert d1["financial_adjustment"]["ledger_entry"]["direction"] == "DEBIT"
    assert d1["financial_adjustment"]["ledger_entry"]["balance_after"] == "400.00"
    assert fake_repo.allocations[(SCH_A, PAY_IND)] == orig_allocs
    assert fake_repo.get_latest_student_ledger_balance(None, SCH_A, STU_1) == _reconciled_student_balance(fake_repo, STU_1)

    # 2. Remaining 600.00 completed (NEFT) -> payment REFUNDED, invoice ISSUED, receipt ACTIVE + non-confirming
    rid2 = _create_and_approve(
        client,
        toks,
        payload={
            "payment_id": PAY_IND,
            "student_id": STU_1,
            "invoice_id": INV_1,
            "amount": "600.00",
            "refund_mode": "NEFT",
            "reason": "Balance transfer cancellation",
            "idempotency_key": "9f3-p2",
        },
    )
    comp2 = client.post(
        f"/api/erp/payments/refunds/{rid2}/complete",
        headers=_auth(toks[ADMIN_A]),
        json={
            "refund_mode": "NEFT",
            "reference_no": "NEFT-HDFC-88412",
            "confirmed_returned": True,
            "idempotency_key": "9f3-c2",
        },
    )
    assert comp2.status_code == 200
    d2 = comp2.get_json()["data"]
    assert d2["payment"]["status"] == "REFUNDED"
    assert d2["payment"]["cumulative_refunded_amount"] == "1000.00"
    assert d2["payment"]["net_settled_amount"] == "0.00"
    assert d2["payment"]["remaining_refundable_amount"] == "0.00"
    assert d2["receipt"]["status"] == "ACTIVE"
    assert d2["receipt"]["is_active_payment_confirmation"] is False
    assert d2["financial_adjustment"]["invoice"]["paid_after"] == "0.00"
    assert d2["financial_adjustment"]["invoice"]["status_after"] == "ISSUED"
    assert d2["financial_adjustment"]["ledger_entry"]["balance_after"] == "1000.00"
    assert fake_repo.allocations[(SCH_A, PAY_IND)] == orig_allocs
    assert fake_repo.get_latest_student_ledger_balance(None, SCH_A, STU_1) == _reconciled_student_balance(fake_repo, STU_1)

    # Step 9E receipt presentation guard: REFUNDED payment never shows active payment confirmation
    rcp_row = ReceiptRecordRow(
        id=d2["receipt"]["receipt_id"],
        school_id=SCH_A,
        receipt_no="SCHA-RCP-000001",
        payment_id=PAY_IND,
        payer_name="Rajesh Verma",
        total_amount=Decimal("1000.00"),
        status="ACTIVE",
        void_reason=None,
        voided_by=None,
        voided_at=None,
        issued_by=CASHIER_1,
        issued_at=datetime(2026, 12, 6, 9, 30, tzinfo=timezone.utc),
        pdf_file_id=None,
        payment_no="SCHA-PAY-000001",
        payment_mode="CASH",
        payment_status="REFUNDED",
        payment_allocated_amount=Decimal("1000.00"),
        payment_advance_amount=Decimal("0.00"),
        payment_refunded_amount=Decimal("1000.00"),
        is_family_payment=False,
        payer_guardian_id=None,
        guardian_name=None,
        primary_student_id=STU_1,
        student_code="SCHA-STU-001",
        student_admission_no="2026-001",
        student_name="Aarav Verma",
        advance_student_id=None,
        advance_student_code=None,
        advance_student_admission_no=None,
        advance_student_name=None,
        academic_year_id=AY_CURR,
        academic_year_code="2026-27",
        academic_year_name="2026-27",
        instrument_ref=None,
        instrument_date=None,
        bank_name=None,
        remarks=None,
        collected_by=CASHIER_1,
        collected_by_role="CASHIER",
        collector_name="Cashier One",
        collector_code="CSH-001",
        paid_at=datetime(2026, 12, 6, 9, 30, tzinfo=timezone.utc),
        reversed_at=None,
        reversal_reason=None,
    )
    pres = _build_status_presentation(rcp_row)
    assert pres["is_active_payment_confirmation"] is False
    assert pres["is_fully_refunded"] is True
    assert pres["watermark_label"] == "FULLY REFUNDED"
    assert any(e["action"] == "REFUND_COMPLETED" for e in fake_audit.entries)


def test_step9f3_family_mixed_sessions_and_concession_preservation():
    _, client, _, fake_repo, _, _, _, toks = _build_env()

    # Family payment INV_2 has total 900, paid 700, adjusted_amount 200 (previous session 2025-26).
    # Refunding full cash paid 700 must leave adjusted_amount=200 intact and status PARTIAL (NOT ISSUED!).
    rid = _create_and_approve(
        client,
        toks,
        payload={
            "payment_id": PAY_FAM_MIX,
            "student_id": STU_1,
            "invoice_id": INV_2,
            "amount": "700.00",
            "refund_mode": "BANK_TRANSFER",
            "reason": "Sibling 1 refund preserving concession",
            "idempotency_key": "9f3-fam-inv2",
        },
    )
    comp = client.post(
        f"/api/erp/payments/refunds/{rid}/complete",
        headers=_auth(toks[ADMIN_A]),
        json={"refund_mode": "BANK_TRANSFER", "reference_no": "TXN-FAM-101", "confirmed_returned": True, "idempotency_key": "9f3-c-fam"},
    )
    assert comp.status_code == 200
    d = comp.get_json()["data"]
    assert d["financial_adjustment"]["invoice"]["paid_after"] == "0.00"
    assert d["financial_adjustment"]["invoice"]["adjusted_amount"] == "200.00"
    assert d["financial_adjustment"]["invoice"]["remaining_after"] == "700.00"
    assert d["financial_adjustment"]["invoice"]["status_after"] == "PARTIAL"
    assert d["financial_adjustment"]["ledger_entry"]["academic_year_id"] == "10000000-0000-4000-8000-000000000001"
    assert fake_repo.get_latest_student_ledger_balance(None, SCH_A, STU_1) == _reconciled_student_balance(fake_repo, STU_1)
    # Other sibling invoice INV_3 paid_amount untouched!
    assert fake_repo.invoices[(SCH_A, INV_3)].paid_amount == Decimal("500.00")

    # Step 9F.4H: Past-due invoice INV_3 with zero concession restores to OVERDUE when fully refunded!
    fake_repo.invoices[(SCH_A, INV_3)] = RefundInvoiceStateRow(
        **{**fake_repo.invoices[(SCH_A, INV_3)].__dict__, "due_date": date(2026, 4, 15)}
    )
    rid_overdue = _create_and_approve(
        client,
        toks,
        payload={
            "payment_id": PAY_FAM_MIX,
            "student_id": STU_2,
            "invoice_id": INV_3,
            "amount": "500.00",
            "refund_mode": "CASH",
            "reason": "Past due restoration check",
            "idempotency_key": "9f4h-overdue-req",
        },
    )
    comp_ov = client.post(
        f"/api/erp/payments/refunds/{rid_overdue}/complete",
        headers=_auth(toks[ADMIN_A]),
        json={"refund_mode": "CASH", "confirmed_returned": True, "idempotency_key": "9f4h-overdue-comp"},
    )
    assert comp_ov.status_code == 200
    assert comp_ov.get_json()["data"]["financial_adjustment"]["invoice"]["status_after"] == "OVERDUE"


def test_step9f3_unused_advance_refund_completion():
    _, client, _, fake_repo, _, _, _, toks = _build_env()
    inv3_before = copy.deepcopy(fake_repo.invoices[(SCH_A, INV_3)])

    # STU_2 has advance 800.00 with 300.00 already utilized -> 500.00 unused.
    rid_partial = _create_and_approve(
        client,
        toks,
        payload={
            "payment_id": PAY_FAM_MIX,
            "student_id": STU_2,
            "invoice_id": None,
            "amount": "200.00",
            "refund_mode": "UPI",
            "reason": "Partial unused advance return",
            "idempotency_key": "9f3-adv-req-1",
        },
    )
    # Simulate an unblocked second approved request OR check insufficient balance if utilization happened while pending!
    rid_excess_after_util = _create_and_approve(
        client,
        toks,
        payload={
            "payment_id": PAY_FAM_MIX,
            "student_id": STU_2,
            "invoice_id": None,
            "amount": "300.00",
            "refund_mode": "UPI",
            "reason": "Remaining unused advance return",
            "idempotency_key": "9f3-adv-req-2",
        },
    )

    # Step 9F.4H: Verify historical origin ADVANCE_CREDIT ledger session overrides null credit.academic_year_id
    prev_session_id = "10000000-0000-4000-8000-000000000001"
    fake_repo.credits[(SCH_A, PAY_FAM_MIX)] = RefundAdvanceCreditRow(
        **{**fake_repo.credits[(SCH_A, PAY_FAM_MIX)].__dict__, "academic_year_id": None}
    )
    fake_repo.origin_credit_years[(SCH_A, CRED_FAM)] = prev_session_id
    c1 = client.post(
        f"/api/erp/payments/refunds/{rid_partial}/complete",
        headers=_auth(toks[ADMIN_A]),
        json={"refund_mode": "UPI", "reference_no": "UPI-ADV-001", "confirmed_refund_paid": True, "idempotency_key": "9f3-adv-c1"},
    )
    assert c1.status_code == 200
    d1 = c1.get_json()["data"]
    assert d1["financial_adjustment"]["ledger_entry"]["academic_year_id"] == prev_session_id
    assert d1["financial_adjustment"]["adjustment_target"] == "ADVANCE_CREDIT"
    assert d1["financial_adjustment"]["advance_credit"]["refunded_after"] == "200.00"
    assert d1["financial_adjustment"]["advance_credit"]["available_after"] == "300.00"
    assert d1["financial_adjustment"]["advance_credit"]["status_after"] == "AVAILABLE"
    assert fake_repo.invoices[(SCH_A, INV_3)] == inv3_before
    assert fake_repo.get_latest_student_ledger_balance(None, SCH_A, STU_2) == _reconciled_student_balance(fake_repo, STU_2)

    # Complete remaining 300.00 -> credit transitions to EXHAUSTED (300 utilized + 500 refunded == 800)
    c2 = client.post(
        f"/api/erp/payments/refunds/{rid_excess_after_util}/complete",
        headers=_auth(toks[ADMIN_A]),
        json={"refund_mode": "UPI", "reference_no": "UPI-ADV-002", "confirmed_refund_paid": True, "idempotency_key": "9f3-adv-c2"},
    )
    assert c2.status_code == 200
    assert c2.get_json()["data"]["financial_adjustment"]["advance_credit"]["status_after"] == "EXHAUSTED"
    assert fake_repo.get_latest_student_ledger_balance(None, SCH_A, STU_2) == _reconciled_student_balance(fake_repo, STU_2)

    # Utilized advance conflict guard: approved request fails completion if utilization reduced unused balance below refund.amount
    fake_repo.credits[(SCH_A, PAY_FAM_MIX)] = RefundAdvanceCreditRow(
        **{**fake_repo.credits[(SCH_A, PAY_FAM_MIX)], "utilized_amount": Decimal("400.00"), "refunded_amount": Decimal("200.00"), "status": "AVAILABLE"}
    ) if False else RefundAdvanceCreditRow(
        id=CRED_FAM,
        source_payment_id=PAY_FAM_MIX,
        student_id=STU_2,
        student_code="SCHA-STU-002",
        student_name="Ananya Verma",
        academic_year_id=AY_CURR,
        original_amount=Decimal("800.00"),
        utilized_amount=Decimal("650.00"),
        refunded_amount=Decimal("0.00"),
        reversed_amount=Decimal("0.00"),
        status="AVAILABLE",
    )
    fake_repo.payments[(SCH_A, PAY_FAM_MIX)] = RefundPaymentContextRow(
        **{**fake_repo.payments[(SCH_A, PAY_FAM_MIX)].__dict__, "refunded_amount": ZERO, "status": "COMPLETED"}
    )
    for rid_reset in list(fake_repo.refunds.keys()):
        del fake_repo.refunds[rid_reset]
    # Simulate an already-approved refund created before advance utilization reduced unused balance to 150.00
    fake_repo.refunds["90000000-0000-4000-8000-000000000099"] = _RefundState(
        id="90000000-0000-4000-8000-000000000099",
        school_id=SCH_A,
        refund_no="SCHA-REF-000099",
        payment_id=PAY_FAM_MIX,
        student_id=STU_2,
        invoice_id=None,
        amount=Decimal("300.00"),
        refund_mode="UPI",
        reference_no=None,
        reason="Approved prior to utilization race",
        status="APPROVED",
        idempotency_key="race-req-99",
        requested_by=ADMIN_A,
        approved_by=ADMIN_A,
    )
    race_fail = client.post(
        "/api/erp/payments/refunds/90000000-0000-4000-8000-000000000099/complete",
        headers=_auth(toks[ADMIN_A]),
        json={"refund_mode": "UPI", "reference_no": "UPI-RACE-1", "confirmed_returned": True, "idempotency_key": "race-comp-1"},
    )
    assert race_fail.status_code == 409
    assert fake_repo.refunds["90000000-0000-4000-8000-000000000099"].status == "APPROVED"


def test_step9f3_idempotency_duplicate_completion_and_lifecycle_errors():
    _, client, _, fake_repo, _, _, _, toks = _build_env()

    # Non-APPROVED statuses rejected cleanly
    req_only = client.post(
        "/api/erp/payments/refunds",
        headers=_auth(toks[ADMIN_A]),
        json={
            "payment_id": PAY_IND,
            "student_id": STU_1,
            "invoice_id": INV_1,
            "amount": "150.00",
            "refund_mode": "CASH",
            "reason": "Not yet approved",
            "idempotency_key": "9f3-req-only",
        },
    ).get_json()["data"]["refund"]["refund_id"]
    assert (
        client.post(
            f"/api/erp/payments/refunds/{req_only}/complete",
            headers=_auth(toks[ADMIN_A]),
            json={"refund_mode": "CASH", "confirmed_returned": True, "idempotency_key": "9f3-c-unapp"},
        ).status_code
        == 409
    )

    assert client.post(f"/api/erp/payments/refunds/{req_only}/approve", headers=_auth(toks[ADMIN_A]), json={}).status_code == 200
    first = client.post(
        f"/api/erp/payments/refunds/{req_only}/complete",
        headers=_auth(toks[ADMIN_A]),
        json={"refund_mode": "CASH", "confirmed_returned": True, "idempotency_key": "9f3-c-dup"},
    )
    assert first.status_code == 200
    ledger_count = len(fake_repo.ledger)

    # Exact replay -> 200 idempotent_replay=True, zero extra ledger entries
    replay = client.post(
        f"/api/erp/payments/refunds/{req_only}/complete",
        headers=_auth(toks[ADMIN_A]),
        json={"refund_mode": "CASH", "confirmed_returned": True, "idempotency_key": "9f3-c-dup"},
    )
    assert replay.status_code == 200
    assert replay.get_json()["data"]["idempotent_replay"] is True
    assert len(fake_repo.ledger) == ledger_count

    # Same key with different payload -> 409 IDEMPOTENCY_KEY_CONFLICT
    conflict_payload = client.post(
        f"/api/erp/payments/refunds/{req_only}/complete",
        headers=_auth(toks[ADMIN_A]),
        json={"refund_mode": "UPI", "reference_no": "UPI-123", "confirmed_returned": True, "idempotency_key": "9f3-c-dup"},
    )
    assert conflict_payload.status_code == 409

    # New key against already PROCESSED refund -> 409
    new_key_processed = client.post(
        f"/api/erp/payments/refunds/{req_only}/complete",
        headers=_auth(toks[ADMIN_A]),
        json={"refund_mode": "CASH", "confirmed_returned": True, "idempotency_key": "9f3-c-new"},
    )
    assert new_key_processed.status_code == 409


def test_step9f3_rbac_cross_school_grace_and_atomic_rollback():
    _, client, fake_db, fake_repo, _, _, ent, toks = _build_env()
    rid = _create_and_approve(
        client,
        toks,
        payload={
            "payment_id": PAY_IND,
            "student_id": STU_1,
            "invoice_id": INV_1,
            "amount": "250.00",
            "refund_mode": "CASH",
            "reason": "Security & rollback test",
            "idempotency_key": "9f3-sec-req",
        },
    )

    body = {"refund_mode": "CASH", "confirmed_returned": True, "idempotency_key": "9f3-sec-comp"}
    assert client.post(f"/api/erp/payments/refunds/{rid}/complete", headers=_auth(toks[CASHIER_1]), json=body).status_code == 403
    assert client.post(f"/api/erp/payments/refunds/{rid}/complete", headers=_auth(toks[TEACHER_A]), json=body).status_code == 403
    assert client.post(f"/api/erp/payments/refunds/{rid}/complete", headers=_auth(toks[SUPER_ADMIN]), json=body).status_code == 403
    assert client.post(f"/api/erp/payments/refunds/{rid}/complete", headers=_auth(toks[ADMIN_B]), json=body).status_code == 404

    ent.school_states[SCH_A] = _access_state(erp_status="GRACE", grace_policy="LOCKED")
    assert client.post(f"/api/erp/payments/refunds/{rid}/complete", headers=_auth(toks[ADMIN_A]), json=body).status_code == 403
    ent.school_states[SCH_A] = _access_state(payments_enabled=False)
    assert client.post(f"/api/erp/payments/refunds/{rid}/complete", headers=_auth(toks[ADMIN_A]), json=body).status_code == 403
    ent.school_states[SCH_A] = _access_state()

    # Simulated mid-transaction failure rolls back ALL writes atomically
    fake_repo.inject_ledger_failure = True
    failed_resp = client.post(f"/api/erp/payments/refunds/{rid}/complete", headers=_auth(toks[ADMIN_A]), json=body)
    assert failed_resp.status_code == 500
    assert fake_repo.refunds[rid].status == "APPROVED"
    assert fake_repo.payments[(SCH_A, PAY_IND)].refunded_amount == ZERO
    assert fake_repo.payments[(SCH_A, PAY_IND)].status == "COMPLETED"
    assert fake_repo.invoices[(SCH_A, INV_1)].paid_amount == Decimal("1000.00")
    assert fake_repo.invoices[(SCH_A, INV_1)].status == "PAID"
    assert not any("9f3-sec-comp" in k[1] or "__REFUND_COMPLETE__" in k[1] for k in fake_repo.idemp)
    assert fake_db.rollbacks >= 1


def test_step9f2_live_postgres_triggers_and_concurrency_configured_online():
    """Deferred live PostgreSQL verification for Step 9F.2 triggers, idempotency unique index & concurrency."""
    pytest.skip("Deferred to live PostgreSQL validation; offline environment verified without database connection.")


def test_step9f3_live_postgres_completion_concurrency_and_reconciliation_configured_online():
    """Deferred live PostgreSQL verification for Step 9F.3 APPROVED->PROCESSED triggers, rollbacks & races."""
    pytest.skip("Deferred to live PostgreSQL validation; offline environment verified without database connection.")
