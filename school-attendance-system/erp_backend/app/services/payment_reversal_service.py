"""Authoritative Payment Reversal Eligibility & Atomic Reversal Service (Step 9F.4)."""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

import psycopg2

from app.database.pool import DatabaseManager, sanitize_db_error
from app.repositories.audit_repository import AuditRepository
from app.repositories.reversal_repository import (
    PaymentReversalRepository,
    ReversalAllocationRow,
    ReversalCreditRow,
    ReversalInvoiceRow,
    ReversalPaymentRow,
    ReversalReceiptRow,
    ReversalRefundDependencyCounts,
)
from app.services.billing_math import ZERO, money_str, to_money
from app.services.payment_service import (
    _CARD_PAN_LIKE_RE,
    _SAFE_REF_RE,
    _validate_request_keys,
)
from app.utils.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.utils.validators import parse_uuid, require_non_empty_str

ALLOWED_REVERSE_PAYMENT_FIELDS = frozenset(
    {
        "reason",
        "confirmed_accounting_reversal",
        "confirmed_reversal",
        "confirmed",
        "idempotency_key",
    }
)

_MANUAL_REVERSAL_NOTICE = (
    "Manual accounting reversal recorded by authorized administrator. Original gross collection, "
    "payment allocations, receipt number, and snapshots remain immutable; payment net settled amount "
    "is now 0.00 and linked receipt is VOID."
)
_CLEARED_CHEQUE_NOTE = (
    "For cleared cheques dishonored by the bank, use the separate Step 9F.5 cheque bounce workflow "
    "(COMPLETED -> BOUNCED) rather than erroneous-entry payment reversal."
)


def _iso_dt(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt is not None else None


def _clean_reversal_reason(raw: Any) -> str:
    cleaned = require_non_empty_str(raw, "reason", 500)
    if len(cleaned) < 3:
        raise ValidationError(
            "Field 'reason' must be at least 3 characters.",
            error_code="INVALID_REVERSAL_REASON",
        )
    if _CARD_PAN_LIKE_RE.fullmatch(cleaned):
        raise ValidationError(
            "Sensitive card data must not be placed in 'reason'.",
            error_code="SENSITIVE_PAYMENT_DATA_REJECTED",
        )
    return cleaned


def _validate_reversal_confirmation(payload: dict[str, Any]) -> None:
    flags = [
        payload.get(k)
        for k in ("confirmed_accounting_reversal", "confirmed_reversal", "confirmed")
        if k in payload and payload.get(k) is not None
    ]
    if not flags or any(v is not True for v in flags):
        raise ValidationError(
            "Explicit accounting correction confirmation (confirmed_accounting_reversal: true) is required.",
            error_code="CONFIRMATION_REQUIRED",
        )


def _validate_idempotency_key(raw: Any) -> str:
    key = require_non_empty_str(raw, "idempotency_key", 120)
    if not _SAFE_REF_RE.fullmatch(key):
        raise ValidationError(
            "Field 'idempotency_key' contains unsupported characters.",
            error_code="INVALID_IDEMPOTENCY_KEY",
        )
    return key


def _compute_invoice_status_after_reversal(
    *,
    total_amount: Decimal,
    new_paid_amount: Decimal,
    adjusted_amount: Decimal,
    due_date: date,
    as_of_date: date,
) -> tuple[Decimal, str]:
    new_rem = max(ZERO, to_money(total_amount - new_paid_amount - adjusted_amount))
    if new_rem == ZERO:
        return new_rem, "PAID"
    if new_paid_amount > ZERO or adjusted_amount > ZERO:
        return new_rem, "PARTIAL"
    return new_rem, ("OVERDUE" if due_date < as_of_date else "ISSUED")


class PaymentReversalService:
    """School-scoped manual payment reversal (COMPLETED -> REVERSED) with full ledger & receipt sync."""

    def __init__(
        self,
        *,
        db: DatabaseManager,
        repository: PaymentReversalRepository | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._repo = repository or PaymentReversalRepository()
        self._audit_repo = audit_repo or AuditRepository()

    @staticmethod
    def _ensure_admin_role(actor_role: str) -> str:
        role = (actor_role or "").strip().upper()
        if role != "TEACHER_ADMIN":
            raise ForbiddenError(
                "Only TEACHER_ADMIN may inspect reversal eligibility or reverse a payment.",
                error_code="PAYMENT_REVERSAL_ADMIN_ONLY",
            )
        return role

    def _require_active_actor(self, cur, school_id: str, actor_id: str, actor_role: str) -> tuple[str, str]:
        info = self._repo.verify_active_actor(cur, school_id, actor_id, actor_role)
        if not info:
            raise ForbiddenError(
                "Authenticated administrator is inactive or lacks valid school authorization.",
                error_code="INACTIVE_OR_UNKNOWN_ACTOR",
            )
        return info

    @staticmethod
    def _evaluate_eligibility(
        *,
        payment: ReversalPaymentRow,
        allocations: list[ReversalAllocationRow],
        invoices_by_id: dict[str, ReversalInvoiceRow],
        credit: ReversalCreditRow | None,
        refund_deps: ReversalRefundDependencyCounts,
        receipt: ReversalReceiptRow | None,
    ) -> tuple[bool, str | None, str | None]:
        if payment.status == "REVERSED":
            return False, "PAYMENT_ALREADY_REVERSED", "Payment has already been REVERSED."
        if payment.status == "PENDING":
            return False, "PAYMENT_PENDING_CHEQUE", "Pending uncleared cheque payment cannot be reversed."
        if payment.status == "BOUNCED":
            return False, "PAYMENT_BOUNCED", "Bounced cheque payment cannot be reversed."
        if payment.status == "FAILED":
            return False, "PAYMENT_FAILED", "Failed payment cannot be reversed."
        if payment.status in ("PARTIALLY_REFUNDED", "REFUNDED") or payment.refunded_amount > ZERO:
            return (
                False,
                "PAYMENT_HAS_REFUNDS",
                "Payment has already been partially or fully refunded and cannot be reversed.",
            )
        if payment.status != "COMPLETED":
            return (
                False,
                "PAYMENT_NOT_REVERSIBLE",
                f"Only COMPLETED payments may be reversed; current status is '{payment.status}'.",
            )

        if (
            refund_deps.requested_count > 0
            or refund_deps.approved_count > 0
            or refund_deps.processed_count > 0
            or refund_deps.active_or_processed_sum > ZERO
        ):
            return (
                False,
                "PAYMENT_HAS_ACTIVE_OR_PROCESSED_REFUNDS",
                "Cannot reverse payment while REQUESTED, APPROVED, or PROCESSED refunds exist.",
            )

        alloc_sum = to_money(sum((a.allocated_amount for a in allocations), ZERO))
        if alloc_sum != payment.allocated_amount or to_money(alloc_sum + payment.advance_amount) != payment.total_amount:
            return (
                False,
                "PAYMENT_ALLOCATION_INCONSISTENT",
                "Payment allocation and advance split totals do not reconcile with payment.total_amount.",
            )

        for alloc in allocations:
            inv = invoices_by_id.get(alloc.invoice_id)
            if inv is None:
                return False, "INVOICE_NOT_FOUND", f"Allocated invoice '{alloc.invoice_no}' could not be found."
            if inv.student_id != alloc.student_id:
                return (
                    False,
                    "ALLOCATION_STUDENT_MISMATCH",
                    f"Invoice '{inv.invoice_no}' ownership does not match allocation student.",
                )
            if inv.status in ("DRAFT", "VOID"):
                return (
                    False,
                    "INVOICE_INVALID_STATUS",
                    f"Cannot reverse allocation against {inv.status} invoice '{inv.invoice_no}'.",
                )
            if inv.paid_amount < alloc.allocated_amount:
                return (
                    False,
                    "INVOICE_PAID_BELOW_ALLOCATION",
                    f"Invoice '{inv.invoice_no}' paid_amount {money_str(inv.paid_amount)} is less than allocated {money_str(alloc.allocated_amount)}.",
                )

        if payment.advance_amount > ZERO:
            if credit is None:
                return (
                    False,
                    "ADVANCE_CREDIT_NOT_FOUND",
                    "Linked student_advance_credits record was not found for advance-bearing payment.",
                )
            if credit.student_id != payment.advance_student_id:
                return (
                    False,
                    "ADVANCE_STUDENT_MISMATCH",
                    "Linked advance credit student_id does not match payment.advance_student_id.",
                )
            if credit.utilized_amount > ZERO:
                return (
                    False,
                    "ADVANCE_CREDIT_ALREADY_UTILIZED",
                    "Advance credit created by this payment has already been utilized against invoices; payment reversal is blocked.",
                )
            if credit.refunded_amount > ZERO or credit.reversed_amount > ZERO or credit.status != "AVAILABLE":
                return (
                    False,
                    "ADVANCE_CREDIT_NOT_REVERSIBLE",
                    f"Advance credit status '{credit.status}' with refunded/reversed balances cannot be reversed.",
                )
            if credit.original_amount != payment.advance_amount:
                return (
                    False,
                    "ADVANCE_AMOUNT_INCONSISTENT",
                    "Advance credit original_amount does not match payment.advance_amount.",
                )

        if receipt is not None and receipt.status == "VOID":
            return False, "RECEIPT_ALREADY_VOID", "Linked receipt is already VOID."

        return True, None, None

    def get_reversal_eligibility(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        payment_id: str,
    ) -> dict[str, Any]:
        """Return authoritative read-only reversal eligibility and impact preview."""
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = self._ensure_admin_role(actor_role)
        norm_payment = parse_uuid(payment_id, "payment_id")

        try:
            with self._db.connection() as conn:
                with conn.cursor() as cur:
                    self._require_active_actor(cur, norm_school, norm_actor, norm_role)
                    server_now = self._repo.get_server_timestamp(cur)
                    payment = self._repo.get_payment_for_reversal(cur, norm_school, norm_payment, for_update=False)
                    if not payment:
                        raise NotFoundError("Payment was not found for this school.", error_code="PAYMENT_NOT_FOUND")

                    allocations = self._repo.list_payment_allocations(cur, norm_school, norm_payment)
                    invoices = self._repo.get_invoices_by_ids(
                        cur, norm_school, [a.invoice_id for a in allocations], for_update=False
                    )
                    invoices_by_id = {inv.id: inv for inv in invoices}
                    credit = (
                        self._repo.get_advance_credit_for_payment(cur, norm_school, norm_payment, for_update=False)
                        if payment.advance_amount > ZERO
                        else None
                    )
                    refund_deps = self._repo.get_refund_dependencies(cur, norm_school, norm_payment)
                    receipt = self._repo.get_receipt_for_payment(cur, norm_school, norm_payment, for_update=False)
        except (ValidationError, ForbiddenError, NotFoundError):
            raise
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        is_eligible, ineligible_code, ineligible_reason = self._evaluate_eligibility(
            payment=payment,
            allocations=allocations,
            invoices_by_id=invoices_by_id,
            credit=credit,
            refund_deps=refund_deps,
            receipt=receipt,
        )

        as_of_date = server_now.date()
        alloc_previews: list[dict[str, Any]] = []
        for a in allocations:
            inv = invoices_by_id.get(a.invoice_id)
            if inv and inv.paid_amount >= a.allocated_amount:
                new_paid = to_money(inv.paid_amount - a.allocated_amount)
                new_rem, new_status = _compute_invoice_status_after_reversal(
                    total_amount=inv.total_amount,
                    new_paid_amount=new_paid,
                    adjusted_amount=inv.adjusted_amount,
                    due_date=inv.due_date,
                    as_of_date=as_of_date,
                )
            else:
                new_paid = inv.paid_amount if inv else ZERO
                new_rem = max(ZERO, to_money(inv.total_amount - inv.paid_amount - inv.adjusted_amount)) if inv else ZERO
                new_status = inv.status if inv else "UNKNOWN"
            alloc_previews.append(
                {
                    "student_id": a.student_id,
                    "student_code": a.student_code,
                    "student_name": a.student_name,
                    "invoice_id": a.invoice_id,
                    "invoice_no": a.invoice_no,
                    "academic_year_id": a.academic_year_id,
                    "academic_year_code": a.academic_year_code,
                    "allocated_amount": money_str(a.allocated_amount),
                    "invoice_paid_before": money_str(inv.paid_amount) if inv else None,
                    "invoice_paid_after_reversal": money_str(new_paid) if inv else None,
                    "invoice_remaining_after_reversal": money_str(new_rem) if inv else None,
                    "invoice_status_before": inv.status if inv else None,
                    "invoice_status_after_reversal": new_status if inv else None,
                }
            )

        adv_preview = (
            {
                "credit_id": credit.id if credit else None,
                "student_id": payment.advance_student_id,
                "student_code": credit.student_code if credit else None,
                "student_name": credit.student_name if credit else None,
                "original_amount": money_str(payment.advance_amount),
                "utilized_amount": money_str(credit.utilized_amount) if credit else None,
                "refunded_amount": money_str(credit.refunded_amount) if credit else None,
                "reversed_amount": money_str(credit.reversed_amount) if credit else None,
                "status": credit.status if credit else "MISSING",
                "status_after_reversal": "REVERSED" if is_eligible else (credit.status if credit else "MISSING"),
            }
            if payment.advance_amount > ZERO
            else None
        )

        return {
            "payment": {
                "id": payment.id,
                "payment_no": payment.payment_no,
                "payment_mode": payment.payment_mode,
                "status": payment.status,
                "is_family_payment": payment.is_family_payment,
                "total_amount": money_str(payment.total_amount),
                "allocated_amount": money_str(payment.allocated_amount),
                "advance_amount": money_str(payment.advance_amount),
                "refunded_amount": money_str(payment.refunded_amount),
                "net_settled_amount": (
                    "0.00"
                    if payment.status in ("REVERSED", "PENDING", "FAILED", "BOUNCED")
                    else money_str(max(ZERO, to_money(payment.total_amount - payment.refunded_amount)))
                ),
                "paid_at": _iso_dt(payment.paid_at),
            },
            "receipt": (
                {
                    "receipt_id": receipt.id,
                    "receipt_no": receipt.receipt_no,
                    "status": receipt.status,
                    "status_after_reversal": "VOID" if is_eligible else receipt.status,
                    "original_total_amount": money_str(receipt.total_amount),
                    "issued_at": _iso_dt(receipt.issued_at),
                }
                if receipt
                else None
            ),
            "is_eligible": is_eligible,
            "ineligible_code": ineligible_code,
            "ineligible_reason": ineligible_reason,
            "blocking_dependencies": {
                "requested_refund_count": refund_deps.requested_count,
                "approved_refund_count": refund_deps.approved_count,
                "processed_refund_count": refund_deps.processed_count,
                "active_or_processed_refund_sum": money_str(refund_deps.active_or_processed_sum),
                "utilized_advance_amount": money_str(credit.utilized_amount) if credit else "0.00",
                "cheque_is_pending_or_bounced": payment.payment_mode == "CHEQUE" and payment.status in ("PENDING", "BOUNCED"),
            },
            "allocations": alloc_previews,
            "advance": adv_preview,
            "cheque_bounce_note": _CLEARED_CHEQUE_NOTE if payment.payment_mode == "CHEQUE" else None,
        }

    def reverse_payment(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        payment_id: str,
        payload: dict[str, Any],
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Atomically reverse an entire COMPLETED payment (COMPLETED -> REVERSED) and void its receipt."""
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = self._ensure_admin_role(actor_role)
        norm_payment = parse_uuid(payment_id, "payment_id")

        _validate_request_keys(payload, ALLOWED_REVERSE_PAYMENT_FIELDS, "payment reversal payload")
        _validate_reversal_confirmation(payload)
        reason = _clean_reversal_reason(payload.get("reason"))
        idempotency_key = _validate_idempotency_key(payload.get("idempotency_key"))

        idem_digest = hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()
        db_idem_key = f"__PAYMENT_REVERSAL__:{idem_digest}"
        request_hash = hashlib.sha256(
            json.dumps(
                {
                    "operation": "PAYMENT_REVERSAL",
                    "school_id": norm_school,
                    "payment_id": norm_payment,
                    "reason": reason,
                    "confirmed": True,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    actor_name, db_actor_code = self._require_active_actor(cur, norm_school, norm_actor, norm_role)
                    eff_actor_code = db_actor_code or actor_code
                    server_now = self._repo.get_server_timestamp(cur)

                    # 1. Durable school & operation-scoped idempotency reservation
                    idem_row_id = self._repo.reserve_idempotency_key(
                        cur,
                        school_id=norm_school,
                        idempotency_key=db_idem_key,
                        request_hash=request_hash,
                        expires_at=server_now + timedelta(days=3650),
                    )
                    if idem_row_id is None:
                        existing_idem = self._repo.get_idempotency_key(
                            cur, norm_school, db_idem_key, for_update=True
                        )
                        if existing_idem is None:
                            raise ConflictError(
                                "Idempotency state changed concurrently; retry.",
                                error_code="IDEMPOTENCY_KEY_CONFLICT",
                            )
                        if existing_idem.response_body is not None:
                            rev_by = (existing_idem.response_body.get("payment") or {}).get("reversed_by") or {}
                            if rev_by.get("id") and rev_by.get("id") != norm_actor:
                                raise ForbiddenError(
                                    "Reversal idempotency key belongs to another administrator.",
                                    error_code="IDEMPOTENCY_ACTOR_MISMATCH",
                                )
                        if existing_idem.request_hash != request_hash:
                            raise ConflictError(
                                "idempotency_key was already used with a different reversal payload.",
                                error_code="IDEMPOTENCY_KEY_CONFLICT",
                            )
                        if existing_idem.response_status == 200 and existing_idem.response_body is not None:
                            replay_body = copy.deepcopy(existing_idem.response_body)
                            replay_body["idempotent_replay"] = True
                            return replay_body
                        raise ConflictError(
                            "Existing reversal idempotency key cannot be replayed; generate a new idempotency_key.",
                            error_code="IDEMPOTENCY_KEY_CONFLICT",
                        )

                    # 2. Unlocked preview to collect all affected students/invoices cleanly
                    pay_preview = self._repo.get_payment_for_reversal(cur, norm_school, norm_payment, for_update=False)
                    if not pay_preview:
                        raise NotFoundError("Payment was not found for this school.", error_code="PAYMENT_NOT_FOUND")
                    alloc_preview = self._repo.list_payment_allocations(cur, norm_school, norm_payment)

                    student_lock_ids = sorted(
                        {
                            sid
                            for sid in (
                                pay_preview.primary_student_id,
                                pay_preview.advance_student_id,
                                *(a.student_id for a in alloc_preview),
                            )
                            if sid
                        }
                    )

                    # 3. Canonical deterministic lock order:
                    # students (FOR UPDATE asc) -> payments (FOR UPDATE) ->
                    # student_advance_credits (FOR UPDATE) -> fee_invoices (FOR UPDATE asc) ->
                    # refunds check -> receipts (FOR UPDATE)
                    self._repo.lock_students_for_update(cur, norm_school, student_lock_ids)
                    payment = self._repo.get_payment_for_reversal(cur, norm_school, norm_payment, for_update=True)
                    if not payment:
                        raise NotFoundError("Payment was not found for this school.", error_code="PAYMENT_NOT_FOUND")

                    allocations = self._repo.list_payment_allocations(cur, norm_school, norm_payment)
                    credit = (
                        self._repo.get_advance_credit_for_payment(cur, norm_school, norm_payment, for_update=True)
                        if payment.advance_amount > ZERO
                        else None
                    )
                    invoice_ids = sorted({a.invoice_id for a in allocations})
                    invoices = self._repo.get_invoices_by_ids(cur, norm_school, invoice_ids, for_update=True)
                    invoices_by_id = {inv.id: inv for inv in invoices}
                    refund_deps = self._repo.get_refund_dependencies(cur, norm_school, norm_payment)
                    receipt = self._repo.get_receipt_for_payment(cur, norm_school, norm_payment, for_update=True)

                    is_eligible, ineligible_code, ineligible_reason = self._evaluate_eligibility(
                        payment=payment,
                        allocations=allocations,
                        invoices_by_id=invoices_by_id,
                        credit=credit,
                        refund_deps=refund_deps,
                        receipt=receipt,
                    )
                    if not is_eligible:
                        raise ConflictError(
                            ineligible_reason or "Payment is not eligible for reversal.",
                            error_code=ineligible_code or "PAYMENT_NOT_REVERSIBLE",
                        )

                    # 4. Compute & apply atomic invoice, advance, ledger, payment, and receipt mutations
                    as_of_date = server_now.date()
                    running_balances: dict[str, Decimal] = {}
                    for sid in student_lock_ids:
                        running_balances[sid] = self._repo.get_latest_student_ledger_balance(cur, norm_school, sid)

                    reversed_invoices: list[dict[str, Any]] = []
                    ledger_entries: list[dict[str, Any]] = []
                    total_ledger_reversed = ZERO

                    for idx, alloc in enumerate(allocations):
                        inv = invoices_by_id[alloc.invoice_id]
                        rem_before = max(ZERO, to_money(inv.total_amount - inv.paid_amount - inv.adjusted_amount))
                        new_paid = to_money(inv.paid_amount - alloc.allocated_amount)
                        new_rem, new_status = _compute_invoice_status_after_reversal(
                            total_amount=inv.total_amount,
                            new_paid_amount=new_paid,
                            adjusted_amount=inv.adjusted_amount,
                            due_date=inv.due_date,
                            as_of_date=as_of_date,
                        )
                        self._repo.update_invoice_reversal_balance(
                            cur,
                            school_id=norm_school,
                            invoice_id=inv.id,
                            new_paid_amount=new_paid,
                            new_status=new_status,
                        )

                        bal_before = running_balances.get(
                            alloc.student_id,
                            self._repo.get_latest_student_ledger_balance(cur, norm_school, alloc.student_id),
                        )
                        bal_after = to_money(bal_before + alloc.allocated_amount)
                        running_balances[alloc.student_id] = bal_after
                        total_ledger_reversed = to_money(total_ledger_reversed + alloc.allocated_amount)

                        self._repo.append_reversal_ledger_entry(
                            cur,
                            school_id=norm_school,
                            student_id=alloc.student_id,
                            academic_year_id=inv.academic_year_id,
                            amount=alloc.allocated_amount,
                            balance_after=bal_after,
                            payment_id=payment.id,
                            payment_no=payment.payment_no,
                            description=f"Payment reversal {payment.payment_no}: restored invoice {inv.invoice_no} ({reason})",
                            posted_by=norm_actor,
                            posted_at=server_now + timedelta(microseconds=idx),
                        )
                        reversed_invoices.append(
                            {
                                "student_id": alloc.student_id,
                                "student_code": alloc.student_code,
                                "student_name": alloc.student_name,
                                "invoice_id": inv.id,
                                "invoice_no": inv.invoice_no,
                                "academic_year_id": inv.academic_year_id,
                                "total_amount": money_str(inv.total_amount),
                                "adjusted_amount": money_str(inv.adjusted_amount),
                                "paid_before": money_str(inv.paid_amount),
                                "reversed_allocated_amount": money_str(alloc.allocated_amount),
                                "paid_after": money_str(new_paid),
                                "remaining_before": money_str(rem_before),
                                "remaining_after": money_str(new_rem),
                                "status_before": inv.status,
                                "status_after": new_status,
                            }
                        )
                        ledger_entries.append(
                            {
                                "student_id": alloc.student_id,
                                "academic_year_id": inv.academic_year_id,
                                "entry_type": "REVERSAL",
                                "direction": "DEBIT",
                                "amount": money_str(alloc.allocated_amount),
                                "balance_before": money_str(bal_before),
                                "balance_after": money_str(bal_after),
                                "reference_type": "PAYMENT",
                                "reference_id": payment.id,
                                "reference_code": payment.payment_no,
                            }
                        )

                    reversed_advance_block: dict[str, Any] | None = None
                    if payment.advance_amount > ZERO and credit is not None:
                        adv_year_id = (
                            self._repo.get_origin_credit_ledger_academic_year_id(cur, norm_school, credit.id)
                            or credit.academic_year_id
                            or payment.academic_year_id
                            or self._repo.get_fallback_academic_year_id(cur, norm_school)
                        )
                        if not adv_year_id:
                            raise ConflictError(
                                "No academic_year_id available for advance reversal ledger attribution.",
                                error_code="ACADEMIC_YEAR_REQUIRED_FOR_LEDGER",
                            )
                        self._repo.reverse_advance_credit(
                            cur,
                            school_id=norm_school,
                            credit_id=credit.id,
                            reversed_amount=credit.original_amount,
                        )
                        adv_bal_before = running_balances.get(
                            credit.student_id,
                            self._repo.get_latest_student_ledger_balance(cur, norm_school, credit.student_id),
                        )
                        adv_bal_after = to_money(adv_bal_before + credit.original_amount)
                        running_balances[credit.student_id] = adv_bal_after
                        total_ledger_reversed = to_money(total_ledger_reversed + credit.original_amount)

                        self._repo.append_reversal_ledger_entry(
                            cur,
                            school_id=norm_school,
                            student_id=credit.student_id,
                            academic_year_id=adv_year_id,
                            amount=credit.original_amount,
                            balance_after=adv_bal_after,
                            payment_id=payment.id,
                            payment_no=payment.payment_no,
                            description=f"Payment reversal {payment.payment_no}: reversed unused advance credit ({reason})",
                            posted_by=norm_actor,
                            posted_at=server_now + timedelta(microseconds=len(allocations)),
                        )
                        reversed_advance_block = {
                            "credit_id": credit.id,
                            "student_id": credit.student_id,
                            "academic_year_id": adv_year_id,
                            "original_amount": money_str(credit.original_amount),
                            "reversed_amount": money_str(credit.original_amount),
                            "available_before": money_str(credit.original_amount),
                            "available_after": "0.00",
                            "status_before": credit.status,
                            "status_after": "REVERSED",
                        }
                        ledger_entries.append(
                            {
                                "student_id": credit.student_id,
                                "academic_year_id": adv_year_id,
                                "entry_type": "REVERSAL",
                                "direction": "DEBIT",
                                "amount": money_str(credit.original_amount),
                                "balance_before": money_str(adv_bal_before),
                                "balance_after": money_str(adv_bal_after),
                                "reference_type": "PAYMENT",
                                "reference_id": payment.id,
                                "reference_code": payment.payment_no,
                            }
                        )

                    if total_ledger_reversed != payment.total_amount:
                        raise ConflictError(
                            "Reversal ledger total did not equal original payment.total_amount.",
                            error_code="REVERSAL_RECONCILIATION_MISMATCH",
                        )

                    pay_marked = self._repo.mark_payment_reversed(
                        cur,
                        school_id=norm_school,
                        payment_id=payment.id,
                        reversed_at=server_now,
                        reversed_by=norm_actor,
                        reversal_reason=reason,
                        reversal_idempotency_key=idempotency_key,
                    )
                    if not pay_marked:
                        raise ConflictError(
                            "Payment could not be marked REVERSED because its status changed concurrently.",
                            error_code="PAYMENT_NOT_REVERSIBLE",
                        )

                    void_reason = f"Payment reversed: {reason}"
                    receipt_block: dict[str, Any] | None = None
                    if receipt is not None:
                        voided = self._repo.void_receipt(
                            cur,
                            school_id=norm_school,
                            receipt_id=receipt.id,
                            void_reason=void_reason,
                            voided_by=norm_actor,
                            voided_at=server_now,
                        )
                        if not voided:
                            raise ConflictError(
                                "Linked receipt could not be transitioned ACTIVE -> VOID.",
                                error_code="RECEIPT_VOID_CONFLICT",
                            )
                        receipt_block = {
                            "receipt_id": receipt.id,
                            "receipt_no": receipt.receipt_no,
                            "status": "VOID",
                            "is_active_payment_confirmation": False,
                            "watermark_label": "VOID RECEIPT",
                            "original_total_amount": money_str(receipt.total_amount),
                            "issued_at": _iso_dt(receipt.issued_at),
                            "void_reason": void_reason,
                            "voided_by": {
                                "id": norm_actor,
                                "name": actor_name,
                                "code": eff_actor_code,
                            },
                            "voided_at": _iso_dt(server_now),
                        }

                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=eff_actor_code,
                        actor_role=norm_role,
                        action="PAYMENT_REVERSED",
                        category="PAYMENTS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="PAYMENT",
                        entity_id=payment.id,
                        entity_code=payment.payment_no,
                        details={
                            "payment_no": payment.payment_no,
                            "total_amount": money_str(payment.total_amount),
                            "allocated_amount": money_str(payment.allocated_amount),
                            "advance_amount": money_str(payment.advance_amount),
                            "receipt_id": receipt.id if receipt else None,
                            "receipt_no": receipt.receipt_no if receipt else None,
                            "reason": reason,
                            "actor_name": actor_name,
                            "idempotency_key": idempotency_key,
                            "invoice_count": len(reversed_invoices),
                        },
                        ip_address=ip_address,
                        request_id=request_id,
                    )

                    response_payload: dict[str, Any] = {
                        "payment": {
                            "id": payment.id,
                            "payment_id": payment.id,
                            "payment_no": payment.payment_no,
                            "payment_mode": payment.payment_mode,
                            "status": "REVERSED",
                            "is_family_payment": payment.is_family_payment,
                            "original_received_amount": money_str(payment.total_amount),
                            "total_amount": money_str(payment.total_amount),
                            "allocated_amount": money_str(payment.allocated_amount),
                            "advance_amount": money_str(payment.advance_amount),
                            "refunded_amount": money_str(payment.refunded_amount),
                            "net_settled_amount": "0.00",
                            "reversed_at": _iso_dt(server_now),
                            "reversed_by": {
                                "id": norm_actor,
                                "name": actor_name,
                                "code": eff_actor_code,
                            },
                            "reversal_reason": reason,
                        },
                        "receipt": receipt_block,
                        "restored_invoices": reversed_invoices,
                        "reversed_advance_credit": reversed_advance_block,
                        "ledger_entries": ledger_entries,
                        "total_compensated_amount": money_str(total_ledger_reversed),
                        "policy_notice": _MANUAL_REVERSAL_NOTICE,
                        "idempotent_replay": False,
                    }

                    self._repo.save_idempotency_response(
                        cur,
                        school_id=norm_school,
                        idempotency_row_id=idem_row_id,
                        payment_id=payment.id,
                        response_status=200,
                        response_body=response_payload,
                    )
                    return response_payload
        except (ValidationError, ForbiddenError, NotFoundError, ConflictError):
            raise
        except psycopg2.IntegrityError as exc:
            raise self._map_db_error(exc) from exc
        except psycopg2.Error as exc:
            raise self._map_db_error(exc) from exc

    @staticmethod
    def _map_db_error(exc: psycopg2.Error) -> Exception:
        msg = str(exc)
        for prefix in (
            "PAYMENT_REVERSAL_REFUND_OVERLAP",
            "PAYMENT_STATUS_TRANSITION_INVALID",
            "PAYMENT_STATUS_GUARD",
            "RECEIPT_ALREADY_VOID",
            "RECEIPT_STATUS_TRANSITION_INVALID",
            "RECEIPT_FIELD_IMMUTABLE",
        ):
            if prefix in msg:
                return ConflictError(msg.split("\n")[0], error_code=prefix)
        return sanitize_db_error(exc)
