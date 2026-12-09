"""Refund Eligibility, Request, Approval, Rejection, Cancellation & Completion Service (Steps 9F.2–9F.3)."""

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
from app.repositories.refund_repository import (
    RefundAdvanceCreditRow,
    RefundAllocationTargetRow,
    RefundPaymentContextRow,
    RefundRecordRow,
    RefundRepository,
)
from app.services.academic_helpers import parse_iso_date
from app.services.billing_math import ZERO, money_str, to_money
from app.services.id_generator import IDGenerator
from app.services.payment_service import (
    _CARD_PAN_LIKE_RE,
    _SAFE_REF_RE,
    _clean_optional_filter_str,
    _clean_optional_text,
    _parse_strict_positive_money,
    _validate_request_keys,
)
from app.utils.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.utils.validators import parse_positive_int, parse_uuid, require_non_empty_str

VALID_REFUND_REQUEST_MODES = frozenset(
    {"CASH", "BANK_TRANSFER", "NEFT", "RTGS", "IMPS", "UPI", "OTHER"}
)
VALID_REFUND_STATUSES = frozenset({"REQUESTED", "APPROVED", "PROCESSED", "REJECTED"})
ELIGIBLE_PAYMENT_STATUSES = frozenset({"COMPLETED", "PARTIALLY_REFUNDED"})

ALLOWED_CREATE_REFUND_FIELDS = frozenset(
    {
        "payment_id",
        "student_id",
        "invoice_id",
        "amount",
        "refund_mode",
        "reference_no",
        "reason",
        "idempotency_key",
    }
)
ALLOWED_APPROVE_REFUND_FIELDS = frozenset({"remarks"})
ALLOWED_REJECT_REFUND_FIELDS = frozenset({"reason"})
ALLOWED_CANCEL_REFUND_FIELDS = frozenset({"reason"})
ALLOWED_COMPLETE_REFUND_FIELDS = frozenset(
    {
        "refund_mode",
        "reference_no",
        "confirmed_refund_paid",
        "confirmed_returned",
        "confirmed",
        "idempotency_key",
        "remarks",
    }
)
NON_CASH_REFUND_REFERENCE_REQUIRED_MODES = frozenset(
    {"BANK_TRANSFER", "NEFT", "RTGS", "IMPS", "UPI", "OTHER"}
)

_MULTI_TARGET_REFUND_KEYS = frozenset({"allocations", "targets", "invoice_ids", "student_ids", "items"})

_NO_FINANCIAL_MUTATION_NOTE = (
    "Step 9F.2 states (REQUESTED/APPROVED/REJECTED/CANCELLED) make zero mutations to "
    "payments.refunded_amount, fee_invoices.paid_amount, student_advance_credits, "
    "student_fee_ledger, payment_allocations, or receipts. Financial settlement occurs "
    "only in Step 9F.3 completion (APPROVED -> PROCESSED)."
)
_PROCESSED_SETTLEMENT_NOTE = (
    "Manual refund recording confirmed by authorized administrator. Original payment_allocations, "
    "payments.total_amount, and historical receipt snapshots remain immutable. "
    "Manual ERP recording does not initiate or verify external bank or UPI transfers."
)
_CANCEL_REASON_PREFIX = "CANCELLED_BY_REQUESTER: "


def _iso_dt(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt is not None else None


def _clean_reason(raw: Any, field_name: str = "reason", *, min_length: int = 3, max_length: int = 500) -> str:
    cleaned = require_non_empty_str(raw, field_name, max_length)
    if len(cleaned) < min_length:
        raise ValidationError(
            f"Field '{field_name}' must be at least {min_length} characters.",
            error_code="INVALID_REFUND_REASON",
        )
    if _CARD_PAN_LIKE_RE.fullmatch(cleaned):
        raise ValidationError(
            f"Sensitive card data must not be placed in '{field_name}'.",
            error_code="SENSITIVE_PAYMENT_DATA_REJECTED",
        )
    return cleaned


def _validate_refund_mode_and_ref(payload: dict[str, Any]) -> tuple[str, str | None]:
    mode = require_non_empty_str(payload.get("refund_mode"), "refund_mode", 30).upper()
    if mode == "ONLINE_GATEWAY":
        raise ValidationError(
            "ONLINE_GATEWAY is prohibited; refunds are tracked manually without payment gateway APIs.",
            error_code="ONLINE_GATEWAY_PROHIBITED",
        )
    if mode == "CHEQUE_REVERSAL":
        raise ValidationError(
            "CHEQUE_REVERSAL is reserved for cheque bounce/reversal workflows (Step 9F.5).",
            error_code="INVALID_REFUND_MODE",
        )
    if mode not in VALID_REFUND_REQUEST_MODES:
        raise ValidationError(
            f"Unsupported refund_mode '{mode}'. Allowed: {', '.join(sorted(VALID_REFUND_REQUEST_MODES))}.",
            error_code="INVALID_REFUND_MODE",
        )

    ref_no = _clean_optional_text(payload.get("reference_no"), "reference_no", max_length=100)
    if ref_no is not None:
        if len(ref_no) < 3 or not _SAFE_REF_RE.fullmatch(ref_no):
            raise ValidationError(
                "Field 'reference_no' must be 3-100 safe alphanumeric/reference characters.",
                error_code="INVALID_REFUND_REFERENCE",
            )
        if _CARD_PAN_LIKE_RE.fullmatch(ref_no):
            raise ValidationError(
                "Full card numbers (PAN) must not be stored in reference_no.",
                error_code="SENSITIVE_PAYMENT_DATA_REJECTED",
            )
    return mode, ref_no


def _validate_idempotency_key(raw: Any) -> str:
    key = require_non_empty_str(raw, "idempotency_key", 120)
    if not _SAFE_REF_RE.fullmatch(key):
        raise ValidationError(
            "Field 'idempotency_key' contains unsupported characters.",
            error_code="INVALID_IDEMPOTENCY_KEY",
        )
    return key


def _compute_invoice_status_after_refund(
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


def _validate_completion_confirmation(payload: dict[str, Any]) -> None:
    flags = [
        payload.get(k)
        for k in ("confirmed_refund_paid", "confirmed_returned", "confirmed")
        if k in payload and payload.get(k) is not None
    ]
    if not flags or any(v is not True for v in flags):
        raise ValidationError(
            "Explicit manual confirmation that the refund amount was returned outside ERP "
            "(confirmed_refund_paid: true or confirmed_returned: true) is required.",
            error_code="CONFIRMATION_REQUIRED",
        )


class RefundService:
    """Authoritative Step 9F.2 refund eligibility, request, approval, rejection, and cancel workflows."""

    def __init__(
        self,
        *,
        db: DatabaseManager,
        id_generator: IDGenerator,
        repository: RefundRepository | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._id_gen = id_generator
        self._repo = repository or RefundRepository()
        self._audit_repo = audit_repo or AuditRepository()

    @staticmethod
    def _ensure_allowed_actor_role(actor_role: str) -> str:
        role = (actor_role or "").strip().upper()
        if role not in {"TEACHER_ADMIN", "CASHIER"}:
            raise ForbiddenError(
                "Only TEACHER_ADMIN or CASHIER may access school refund workflows.",
                error_code="FORBIDDEN_ROLE",
            )
        return role

    @staticmethod
    def _ensure_admin_role(actor_role: str) -> str:
        role = (actor_role or "").strip().upper()
        if role != "TEACHER_ADMIN":
            raise ForbiddenError(
                "Only TEACHER_ADMIN may approve or reject refunds.",
                error_code="REFUND_APPROVAL_ADMIN_ONLY",
            )
        return role

    def _require_active_actor(
        self,
        cur,
        school_id: str,
        actor_id: str,
        actor_role: str,
    ) -> tuple[str, str]:
        info = self._repo.verify_active_actor(cur, school_id, actor_id, actor_role)
        if not info:
            raise ForbiddenError(
                "Authenticated user is inactive or lacks valid school authorization.",
                error_code="INACTIVE_OR_UNKNOWN_ACTOR",
            )
        return info

    @staticmethod
    def _ensure_payment_access(
        payment: RefundPaymentContextRow,
        *,
        actor_id: str,
        actor_role: str,
    ) -> None:
        if actor_role == "CASHIER" and payment.collected_by != actor_id:
            raise ForbiddenError(
                "Cashiers may only view eligibility or request refunds for payments they collected.",
                error_code="CASHIER_PAYMENT_SCOPE_VIOLATION",
            )

    @staticmethod
    def _ensure_refund_read_access(
        refund: RefundRecordRow,
        *,
        actor_id: str,
        actor_role: str,
    ) -> None:
        if actor_role == "CASHIER" and refund.requested_by != actor_id:
            raise ForbiddenError(
                "Cashiers may only view refunds they requested.",
                error_code="CASHIER_REFUND_SCOPE_VIOLATION",
            )

    @staticmethod
    def _serialize_refund(
        row: RefundRecordRow,
        *,
        idempotent_replay: bool | None = None,
    ) -> dict[str, Any]:
        is_cancelled = (
            row.status == "REJECTED"
            and row.rejection_reason is not None
            and row.rejection_reason.startswith(_CANCEL_REASON_PREFIX)
        )
        display_status = "CANCELLED" if is_cancelled else row.status
        out: dict[str, Any] = {
            "id": row.id,
            "refund_id": row.id,
            "refund_no": row.refund_no,
            "school_id": row.school_id,
            "payment_id": row.payment_id,
            "payment_no": row.payment_no,
            "payment_mode": row.payment_mode,
            "payment_status": row.payment_status,
            "payment_total_amount": money_str(row.payment_total_amount),
            "target_type": "INVOICE_ALLOCATION" if row.invoice_id else "ADVANCE_CREDIT",
            "student_id": row.student_id,
            "student_code": row.student_code,
            "student_admission_no": row.student_admission_no,
            "student_name": row.student_name,
            "invoice_id": row.invoice_id,
            "invoice_no": row.invoice_no,
            "amount": money_str(row.amount),
            "refund_mode": row.refund_mode,
            "reference_no": row.reference_no,
            "reason": row.reason,
            "status": row.status,
            "workflow_outcome": display_status,
            "is_cancelled": is_cancelled,
            "reserved_against_balance": row.status in ("REQUESTED", "APPROVED"),
            "requested_by": {
                "id": row.requested_by,
                "name": row.requested_by_name,
                "code": row.requested_by_code,
            },
            "approved_by": (
                {
                    "id": row.approved_by,
                    "name": row.approved_by_name,
                    "code": row.approved_by_code,
                }
                if row.approved_by
                else None
            ),
            "rejected_by": (
                {
                    "id": row.rejected_by,
                    "name": row.rejected_by_name,
                    "code": row.rejected_by_code,
                }
                if row.rejected_by
                else None
            ),
            "rejected_at": _iso_dt(row.rejected_at),
            "rejection_reason": row.rejection_reason,
            "completed_by": (
                {
                    "id": row.completed_by,
                    "name": row.completed_by_name,
                    "code": row.completed_by_code,
                }
                if row.completed_by
                else None
            ),
            "processed_at": _iso_dt(row.processed_at),
            "created_at": _iso_dt(row.created_at),
            "updated_at": _iso_dt(row.updated_at),
            "financial_mutation_applied": row.status == "PROCESSED",
            "policy_notice": _PROCESSED_SETTLEMENT_NOTE if row.status == "PROCESSED" else _NO_FINANCIAL_MUTATION_NOTE,
        }
        if idempotent_replay is not None:
            out["idempotent_replay"] = idempotent_replay
        return out

    @staticmethod
    def _payment_ineligibility_reason(payment: RefundPaymentContextRow) -> tuple[str, str] | None:
        if payment.status == "PENDING":
            return (
                "PAYMENT_PENDING_CHEQUE",
                "Payment is still PENDING (uncleared) and cannot be refunded.",
            )
        if payment.status == "FAILED":
            return ("PAYMENT_FAILED", "Failed payments cannot be refunded.")
        if payment.status == "REVERSED":
            return ("PAYMENT_ALREADY_REVERSED", "Reversed payments cannot be refunded.")
        if payment.status == "BOUNCED":
            return ("PAYMENT_BOUNCED", "Bounced payments cannot be refunded.")
        if payment.status == "REFUNDED":
            return ("PAYMENT_ALREADY_REFUNDED", "Payment is already fully REFUNDED.")
        if payment.status not in ELIGIBLE_PAYMENT_STATUSES:
            return (
                "PAYMENT_NOT_REFUNDABLE",
                f"Payment status '{payment.status}' is not eligible for refund.",
            )
        return None

    @staticmethod
    def _compute_eligibility_targets(
        *,
        payment: RefundPaymentContextRow,
        allocations: list[RefundAllocationTargetRow],
        credit: RefundAdvanceCreditRow | None,
        breakdown: dict[str, Any],
    ) -> dict[str, Any]:
        total_active: Decimal = breakdown["total_active"]
        invoice_reserved: dict[str, Decimal] = breakdown["invoice_reserved"]
        invoice_processed: dict[str, Decimal] = breakdown["invoice_processed"]
        advance_pending: Decimal = breakdown["advance_pending"]
        advance_processed: Decimal = breakdown["advance_processed"]

        ineligible = RefundService._payment_ineligibility_reason(payment)
        payment_remaining_cap = (
            ZERO
            if ineligible is not None
            else max(ZERO, to_money(payment.total_amount - total_active))
        )

        allocation_targets: list[dict[str, Any]] = []
        alloc_rem_by_key: dict[tuple[str, str], Decimal] = {}
        for alloc in allocations:
            res = invoice_reserved.get(alloc.invoice_id, ZERO)
            proc = invoice_processed.get(alloc.invoice_id, ZERO)
            if ineligible is not None:
                rem = ZERO
            else:
                alloc_side = max(ZERO, to_money(alloc.allocated_amount - res - proc))
                invoice_side = max(ZERO, to_money(alloc.invoice_paid_amount - res))
                rem = min(alloc_side, invoice_side, payment_remaining_cap)
            alloc_rem_by_key[(alloc.student_id, alloc.invoice_id)] = rem
            allocation_targets.append(
                {
                    "student_id": alloc.student_id,
                    "student_code": alloc.student_code,
                    "student_admission_no": alloc.admission_no,
                    "student_name": alloc.student_name,
                    "invoice_id": alloc.invoice_id,
                    "invoice_no": alloc.invoice_no,
                    "academic_year_id": alloc.academic_year_id,
                    "academic_year_code": alloc.academic_year_code,
                    "allocated_amount": money_str(alloc.allocated_amount),
                    "reserved_refund_amount": money_str(res),
                    "processed_refund_amount": money_str(proc),
                    "invoice_paid_amount": money_str(alloc.invoice_paid_amount),
                    "invoice_status": alloc.invoice_status,
                    "remaining_refundable_amount": money_str(rem),
                    "is_refundable": rem > ZERO,
                }
            )

        advance_target: dict[str, Any] | None = None
        advance_remaining = ZERO
        if payment.advance_amount > ZERO and payment.advance_student_id:
            if credit is not None:
                utilized = credit.utilized_amount
                reversed_amt = credit.reversed_amount
                proc_used = max(credit.refunded_amount, advance_processed)
                raw_avail = max(
                    ZERO,
                    to_money(credit.original_amount - utilized - reversed_amt - proc_used - advance_pending),
                )
                credit_blocked = credit.status == "REVERSED"
                adv_rem = ZERO if (ineligible is not None or credit_blocked) else min(raw_avail, payment_remaining_cap)
                advance_remaining = adv_rem
                advance_target = {
                    "credit_id": credit.id,
                    "student_id": credit.student_id,
                    "student_code": credit.student_code,
                    "student_name": credit.student_name,
                    "credit_status": credit.status,
                    "original_amount": money_str(credit.original_amount),
                    "utilized_amount": money_str(utilized),
                    "reversed_amount": money_str(reversed_amt),
                    "processed_refund_amount": money_str(proc_used),
                    "reserved_refund_amount": money_str(advance_pending),
                    "remaining_refundable_amount": money_str(adv_rem),
                    "is_refundable": adv_rem > ZERO,
                }
            else:
                raw_avail = max(ZERO, to_money(payment.advance_amount - advance_pending - advance_processed))
                adv_rem = ZERO if ineligible is not None else min(raw_avail, payment_remaining_cap)
                advance_remaining = adv_rem
                advance_target = {
                    "credit_id": None,
                    "student_id": payment.advance_student_id,
                    "student_code": payment.advance_student_code,
                    "student_name": payment.advance_student_name,
                    "credit_status": "AVAILABLE" if adv_rem > ZERO else "EXHAUSTED",
                    "original_amount": money_str(payment.advance_amount),
                    "utilized_amount": money_str(ZERO),
                    "reversed_amount": money_str(ZERO),
                    "processed_refund_amount": money_str(advance_processed),
                    "reserved_refund_amount": money_str(advance_pending),
                    "remaining_refundable_amount": money_str(adv_rem),
                    "is_refundable": adv_rem > ZERO,
                }

        sum_targets = to_money(sum(alloc_rem_by_key.values(), ZERO) + advance_remaining)
        total_refundable_remaining = min(payment_remaining_cap, sum_targets) if ineligible is None else ZERO
        is_eligible = ineligible is None and total_refundable_remaining > ZERO
        ineligible_code = (
            ineligible[0]
            if ineligible is not None
            else (None if is_eligible else "NO_REFUNDABLE_BALANCE")
        )
        ineligible_reason = (
            ineligible[1]
            if ineligible is not None
            else (
                None
                if is_eligible
                else "No remaining refundable balance remains after processed refunds, pending refund reservations, or utilized advance credits."
            )
        )

        return {
            "is_eligible": is_eligible,
            "ineligible_code": ineligible_code,
            "ineligible_reason": ineligible_reason,
            "payment_remaining_cap": money_str(payment_remaining_cap),
            "total_active_refund_amount": money_str(total_active),
            "total_refundable_remaining": money_str(total_refundable_remaining),
            "allocations": allocation_targets,
            "advance": advance_target,
            "alloc_rem_by_key": alloc_rem_by_key,
            "advance_remaining": advance_remaining,
        }

    def _validate_refund_target_against_state(
        self,
        *,
        payment: RefundPaymentContextRow,
        allocations: list[RefundAllocationTargetRow],
        credit: RefundAdvanceCreditRow | None,
        breakdown: dict[str, Any],
        student_id: str,
        invoice_id: str | None,
        amount: Decimal,
    ) -> dict[str, Any]:
        ineligible = self._payment_ineligibility_reason(payment)
        if ineligible is not None:
            raise ConflictError(ineligible[1], error_code=ineligible[0])

        computed = self._compute_eligibility_targets(
            payment=payment,
            allocations=allocations,
            credit=credit,
            breakdown=breakdown,
        )
        payment_remaining_cap = to_money(Decimal(computed["payment_remaining_cap"]))

        if invoice_id is not None:
            key = (student_id, invoice_id)
            matching_alloc = next(
                (a for a in allocations if a.student_id == student_id and a.invoice_id == invoice_id),
                None,
            )
            if matching_alloc is None:
                raise ValidationError(
                    "Requested (student_id, invoice_id) did not receive an allocation in this payment. "
                    "Family/mixed payment refunds require exact student_id and invoice_id attribution.",
                    error_code="REFUND_ALLOCATION_MISMATCH",
                )
            target_remaining = computed["alloc_rem_by_key"][key]
            if amount > payment_remaining_cap or amount > target_remaining:
                raise ConflictError(
                    f"Requested refund {money_str(amount)} exceeds remaining refundable balance "
                    f"{money_str(target_remaining)} for invoice '{matching_alloc.invoice_no}'.",
                    error_code="REFUND_EXCEEDS_REFUNDABLE_BALANCE",
                )
        else:
            if payment.advance_amount <= ZERO or payment.advance_student_id is None:
                raise ValidationError(
                    "Payment has no advance amount to refund; specify invoice_id for an allocated invoice refund.",
                    error_code="REFUND_NO_ADVANCE_BALANCE",
                )
            if payment.advance_student_id != student_id:
                raise ValidationError(
                    "Requested student_id does not own the advance credit created by this payment.",
                    error_code="REFUND_ADVANCE_STUDENT_MISMATCH",
                )
            if credit is not None:
                if credit.student_id != student_id:
                    raise ValidationError(
                        "Advance credit belongs to a different student.",
                        error_code="REFUND_ADVANCE_STUDENT_MISMATCH",
                    )
                if credit.status == "REVERSED":
                    raise ConflictError(
                        "Advance credit is REVERSED and cannot be refunded.",
                        error_code="REFUND_ADVANCE_REVERSED",
                    )
            target_remaining = computed["advance_remaining"]
            if amount > payment_remaining_cap or amount > target_remaining:
                raise ConflictError(
                    f"Requested advance refund {money_str(amount)} exceeds remaining unused/unreserved "
                    f"advance balance {money_str(target_remaining)}.",
                    error_code="REFUND_EXCEEDS_AVAILABLE_ADVANCE",
                )

        return computed

    def get_payment_refund_eligibility(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        payment_id: str,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = self._ensure_allowed_actor_role(actor_role)
        norm_payment = parse_uuid(payment_id, "payment_id")

        try:
            with self._db.connection() as conn:
                with conn.cursor() as cur:
                    self._require_active_actor(cur, norm_school, norm_actor, norm_role)
                    payment = self._repo.get_payment_for_refund(cur, norm_school, norm_payment, for_update=False)
                    if not payment:
                        raise NotFoundError("Payment was not found for this school.", error_code="PAYMENT_NOT_FOUND")
                    self._ensure_payment_access(payment, actor_id=norm_actor, actor_role=norm_role)

                    allocations = self._repo.list_payment_allocation_targets(cur, norm_school, norm_payment)
                    credit = (
                        self._repo.get_advance_credit_for_payment(cur, norm_school, norm_payment, for_update=False)
                        if payment.advance_amount > ZERO
                        else None
                    )
                    breakdown = self._repo.get_active_refund_breakdown(cur, norm_school, norm_payment)
                    existing = self._repo.list_payment_refund_summaries(cur, norm_school, norm_payment)
        except (ValidationError, ForbiddenError, NotFoundError, ConflictError):
            raise
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        computed = self._compute_eligibility_targets(
            payment=payment,
            allocations=allocations,
            credit=credit,
            breakdown=breakdown,
        )

        visible_refunds = [
            {
                "id": r["id"],
                "refund_no": r["refund_no"],
                "student_id": r["student_id"],
                "invoice_id": r["invoice_id"],
                "amount": money_str(r["amount"]),
                "refund_mode": r["refund_mode"],
                "status": r["status"],
                "created_at": _iso_dt(r["created_at"]),
                "processed_at": _iso_dt(r["processed_at"]),
            }
            for r in existing
        ]

        return {
            "payment": {
                "id": payment.id,
                "payment_no": payment.payment_no,
                "payment_mode": payment.payment_mode,
                "status": payment.status,
                "is_family_payment": payment.is_family_payment,
                "primary_student_id": payment.primary_student_id,
                "primary_student_code": payment.primary_student_code,
                "primary_student_name": payment.primary_student_name,
                "advance_student_id": payment.advance_student_id,
                "total_amount": money_str(payment.total_amount),
                "allocated_amount": money_str(payment.allocated_amount),
                "advance_amount": money_str(payment.advance_amount),
                "refunded_amount": money_str(payment.refunded_amount),
                "paid_at": _iso_dt(payment.paid_at),
            },
            "is_eligible": computed["is_eligible"],
            "ineligible_code": computed["ineligible_code"],
            "ineligible_reason": computed["ineligible_reason"],
            "total_active_refund_amount": computed["total_active_refund_amount"],
            "total_refundable_remaining": computed["total_refundable_remaining"],
            "allocations": computed["allocations"],
            "advance": computed["advance"],
            "existing_refunds": visible_refunds,
            "allowed_refund_modes": sorted(VALID_REFUND_REQUEST_MODES),
            "requires_explicit_target": True,
        }

    @staticmethod
    def _validate_idempotent_match(
        *,
        existing: RefundRecordRow,
        actor_id: str,
        actor_role: str,
        payment_id: str,
        student_id: str,
        invoice_id: str | None,
        amount: Decimal,
        refund_mode: str,
        reason: str,
        reference_no: str | None,
    ) -> None:
        if actor_role == "CASHIER" and existing.requested_by != actor_id:
            raise ForbiddenError(
                "Idempotency key belongs to another requester.",
                error_code="CASHIER_REFUND_SCOPE_VIOLATION",
            )
        matches = (
            existing.payment_id == payment_id
            and existing.student_id == student_id
            and existing.invoice_id == invoice_id
            and existing.amount == amount
            and existing.refund_mode == refund_mode
            and existing.reason == reason
            and existing.reference_no == reference_no
        )
        if not matches:
            raise ConflictError(
                "idempotency_key was already used with a different refund payload.",
                error_code="IDEMPOTENCY_KEY_CONFLICT",
            )

    def create_refund_request(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        payload: dict[str, Any],
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Create a pending refund request (REQUESTED) with zero financial mutation.

        Returns ``(serialized_refund, created)`` where ``created`` is ``False`` on idempotent replay.
        """
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = self._ensure_allowed_actor_role(actor_role)

        if isinstance(payload, dict):
            for mk in _MULTI_TARGET_REFUND_KEYS:
                if mk in payload and payload[mk] is not None:
                    raise ValidationError(
                        "One refund request targets one (student_id, invoice_id) or one unused advance portion; "
                        "submit separate explicit requests for multiple targets.",
                        error_code="SINGLE_REFUND_TARGET_REQUIRED",
                    )

        _validate_request_keys(payload, ALLOWED_CREATE_REFUND_FIELDS, "refund request payload")
        norm_payment = parse_uuid(payload.get("payment_id"), "payment_id")
        norm_student = parse_uuid(payload.get("student_id"), "student_id")
        raw_inv = payload.get("invoice_id")
        norm_invoice = (
            parse_uuid(raw_inv, "invoice_id")
            if raw_inv is not None and not (isinstance(raw_inv, str) and not raw_inv.strip())
            else None
        )
        amount = _parse_strict_positive_money(payload.get("amount"), "amount")
        refund_mode, reference_no = _validate_refund_mode_and_ref(payload)
        reason = _clean_reason(payload.get("reason"), "reason")
        idempotency_key = _validate_idempotency_key(payload.get("idempotency_key"))

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    actor_name, actor_code = self._require_active_actor(cur, norm_school, norm_actor, norm_role)

                    existing_idem = self._repo.get_refund_by_idempotency_key(cur, norm_school, idempotency_key)
                    if existing_idem is not None:
                        self._validate_idempotent_match(
                            existing=existing_idem,
                            actor_id=norm_actor,
                            actor_role=norm_role,
                            payment_id=norm_payment,
                            student_id=norm_student,
                            invoice_id=norm_invoice,
                            amount=amount,
                            refund_mode=refund_mode,
                            reason=reason,
                            reference_no=reference_no,
                        )
                        return self._serialize_refund(existing_idem, idempotent_replay=True), False

                    pay_preview = self._repo.get_payment_for_refund(cur, norm_school, norm_payment, for_update=False)
                    if not pay_preview:
                        raise NotFoundError("Payment was not found for this school.", error_code="PAYMENT_NOT_FOUND")
                    self._ensure_payment_access(pay_preview, actor_id=norm_actor, actor_role=norm_role)

                    # Canonical lock order compatible with Step 9D.6 (utilize_advance_credits) & 019 trigger:
                    # 1. students (FOR SHARE) -> 2. payments (FOR UPDATE) -> 3. student_advance_credits (FOR UPDATE)
                    student_lock_ids = sorted(
                        {
                            sid
                            for sid in (norm_student, pay_preview.primary_student_id, pay_preview.advance_student_id)
                            if sid
                        }
                    )
                    self._repo.lock_students_for_share(cur, norm_school, student_lock_ids)

                    payment = self._repo.get_payment_for_refund(cur, norm_school, norm_payment, for_update=True)
                    if not payment:
                        raise NotFoundError("Payment was not found for this school.", error_code="PAYMENT_NOT_FOUND")
                    self._ensure_payment_access(payment, actor_id=norm_actor, actor_role=norm_role)

                    credit = (
                        self._repo.get_advance_credit_for_payment(cur, norm_school, norm_payment, for_update=True)
                        if norm_invoice is None
                        else None
                    )
                    allocations = self._repo.list_payment_allocation_targets(cur, norm_school, norm_payment)
                    breakdown = self._repo.get_active_refund_breakdown(cur, norm_school, norm_payment)

                    self._validate_refund_target_against_state(
                        payment=payment,
                        allocations=allocations,
                        credit=credit,
                        breakdown=breakdown,
                        student_id=norm_student,
                        invoice_id=norm_invoice,
                        amount=amount,
                    )

                    # 4. Lock id_counters LAST only after all financial checks succeed
                    generated = self._id_gen.next_id(cur, norm_school, "REFUND", require_active_school=True)
                    refund_id = self._repo.create_refund_record(
                        cur,
                        school_id=norm_school,
                        refund_no=generated.business_id,
                        payment_id=norm_payment,
                        student_id=norm_student,
                        invoice_id=norm_invoice,
                        amount=amount,
                        refund_mode=refund_mode,
                        reference_no=reference_no,
                        reason=reason,
                        requested_by=norm_actor,
                        idempotency_key=idempotency_key,
                    )

                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=norm_role,
                        action="REFUND_REQUESTED",
                        category="PAYMENTS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="REFUND",
                        entity_id=refund_id,
                        entity_code=generated.business_id,
                        details={
                            "refund_no": generated.business_id,
                            "payment_id": norm_payment,
                            "payment_no": payment.payment_no,
                            "student_id": norm_student,
                            "invoice_id": norm_invoice,
                            "amount": money_str(amount),
                            "refund_mode": refund_mode,
                            "actor_name": actor_name,
                            "idempotency_key": idempotency_key,
                        },
                        ip_address=ip_address,
                        request_id=request_id,
                    )
                    created_row = self._repo.get_refund_detail(cur, norm_school, refund_id, for_update=False)
                    if not created_row:
                        raise RuntimeError("Newly created refund could not be reloaded.")
                    return self._serialize_refund(created_row, idempotent_replay=False), True

        except psycopg2.IntegrityError as exc:
            pgcode = getattr(exc, "pgcode", None)
            msg = str(exc)
            if pgcode == "23505" and "uq_refunds_school_idemp" in msg:
                with self._db.connection() as conn:
                    with conn.cursor() as cur:
                        existing_idem = self._repo.get_refund_by_idempotency_key(cur, norm_school, idempotency_key)
                if existing_idem is not None:
                    self._validate_idempotent_match(
                        existing=existing_idem,
                        actor_id=norm_actor,
                        actor_role=norm_role,
                        payment_id=norm_payment,
                        student_id=norm_student,
                        invoice_id=norm_invoice,
                        amount=amount,
                        refund_mode=refund_mode,
                        reason=reason,
                        reference_no=reference_no,
                    )
                    return self._serialize_refund(existing_idem, idempotent_replay=True), False
            raise self._map_trigger_or_db_error(exc) from exc
        except (ValidationError, ForbiddenError, NotFoundError, ConflictError):
            raise
        except psycopg2.Error as exc:
            raise self._map_trigger_or_db_error(exc) from exc

    def list_refunds(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        filters: dict[str, Any] | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = self._ensure_allowed_actor_role(actor_role)
        safe_limit = parse_positive_int(limit, "limit", minimum=1, maximum=100)
        safe_offset = parse_positive_int(offset, "offset", minimum=0, maximum=100000)
        raw_filters = filters or {}

        payment_id = (
            parse_uuid(raw_filters["payment_id"], "payment_id")
            if raw_filters.get("payment_id")
            else None
        )
        student_id = (
            parse_uuid(raw_filters["student_id"], "student_id")
            if raw_filters.get("student_id")
            else None
        )
        invoice_id = (
            parse_uuid(raw_filters["invoice_id"], "invoice_id")
            if raw_filters.get("invoice_id")
            else None
        )
        status = _clean_optional_filter_str(raw_filters.get("status"), "status", max_length=20)
        if status is not None:
            status = status.upper()
            if status not in VALID_REFUND_STATUSES:
                raise ValidationError(
                    f"Invalid refund status '{status}'. Allowed: {', '.join(sorted(VALID_REFUND_STATUSES))}.",
                    error_code="INVALID_REFUND_STATUS",
                )
        refund_mode = _clean_optional_filter_str(raw_filters.get("refund_mode"), "refund_mode", max_length=30)
        if refund_mode is not None:
            refund_mode = refund_mode.upper()
            if refund_mode not in VALID_REFUND_REQUEST_MODES | {"CHEQUE_REVERSAL"}:
                raise ValidationError(
                    f"Invalid refund_mode '{refund_mode}'.",
                    error_code="INVALID_REFUND_MODE",
                )
        refund_no = _clean_optional_filter_str(raw_filters.get("refund_no"), "refund_no", max_length=40)
        requested_by = (
            parse_uuid(raw_filters["requested_by"], "requested_by")
            if raw_filters.get("requested_by")
            else None
        )
        if norm_role == "CASHIER":
            if requested_by is not None and requested_by != norm_actor:
                raise ForbiddenError(
                    "Cashiers may only query refunds they requested.",
                    error_code="CASHIER_REFUND_SCOPE_VIOLATION",
                )
            requested_by = norm_actor

        from_date = parse_iso_date(raw_filters["from_date"], "from_date") if raw_filters.get("from_date") else None
        to_date = parse_iso_date(raw_filters["to_date"], "to_date") if raw_filters.get("to_date") else None
        if from_date and to_date and from_date > to_date:
            raise ValidationError("from_date cannot be after to_date.", error_code="INVALID_DATE_RANGE")

        filter_kwargs = {
            "payment_id": payment_id,
            "student_id": student_id,
            "invoice_id": invoice_id,
            "status": status,
            "refund_mode": refund_mode,
            "refund_no": refund_no,
            "requested_by": requested_by,
            "from_date": from_date,
            "to_date": to_date,
        }

        try:
            with self._db.connection() as conn:
                with conn.cursor() as cur:
                    self._require_active_actor(cur, norm_school, norm_actor, norm_role)
                    total = self._repo.count_refunds(cur, norm_school, **filter_kwargs)
                    rows = self._repo.list_refunds(
                        cur,
                        norm_school,
                        limit=safe_limit,
                        offset=safe_offset,
                        **filter_kwargs,
                    )
        except (ValidationError, ForbiddenError, NotFoundError):
            raise
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        serialized = [self._serialize_refund(r) for r in rows]
        return {
            "scope": "OWN_REQUESTS_ONLY" if norm_role == "CASHIER" else "SCHOOL_WIDE",
            "refunds": serialized,
            "pagination": {
                "limit": safe_limit,
                "offset": safe_offset,
                "total_count": total,
                "returned_count": len(serialized),
                "has_more": (safe_offset + len(serialized)) < total,
            },
        }

    def get_refund_detail(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        refund_id: str,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = self._ensure_allowed_actor_role(actor_role)
        norm_refund = parse_uuid(refund_id, "refund_id")

        try:
            with self._db.connection() as conn:
                with conn.cursor() as cur:
                    self._require_active_actor(cur, norm_school, norm_actor, norm_role)
                    refund = self._repo.get_refund_detail(cur, norm_school, norm_refund, for_update=False)
                    if not refund:
                        raise NotFoundError("Refund record was not found for this school.", error_code="REFUND_NOT_FOUND")
                    self._ensure_refund_read_access(refund, actor_id=norm_actor, actor_role=norm_role)
        except (ValidationError, ForbiddenError, NotFoundError):
            raise
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        return self._serialize_refund(refund)

    def approve_refund(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        refund_id: str,
        payload: dict[str, Any] | None = None,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = self._ensure_admin_role(actor_role)
        norm_refund = parse_uuid(refund_id, "refund_id")

        clean_remarks: str | None = None
        if payload is not None and not (isinstance(payload, dict) and payload == {}):
            _validate_request_keys(payload, ALLOWED_APPROVE_REFUND_FIELDS, "refund approval payload")
            clean_remarks = _clean_optional_text(payload.get("remarks"), "remarks", max_length=500)

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    actor_name, actor_code = self._require_active_actor(cur, norm_school, norm_actor, norm_role)
                    preview = self._repo.get_refund_detail(cur, norm_school, norm_refund, for_update=False)
                    if not preview:
                        raise NotFoundError("Refund record was not found for this school.", error_code="REFUND_NOT_FOUND")

                    self._repo.lock_students_for_share(cur, norm_school, [preview.student_id])
                    payment = self._repo.get_payment_for_refund(cur, norm_school, preview.payment_id, for_update=True)
                    if not payment:
                        raise NotFoundError("Parent payment was not found for this refund.", error_code="PAYMENT_NOT_FOUND")

                    credit = (
                        self._repo.get_advance_credit_for_payment(cur, norm_school, preview.payment_id, for_update=True)
                        if preview.invoice_id is None
                        else None
                    )
                    refund = self._repo.get_refund_detail(cur, norm_school, norm_refund, for_update=True)
                    if not refund:
                        raise NotFoundError("Refund record was not found for this school.", error_code="REFUND_NOT_FOUND")

                    if refund.status != "REQUESTED":
                        raise ConflictError(
                            f"Only REQUESTED refunds can be approved; current status is '{refund.status}'.",
                            error_code="INVALID_REFUND_TRANSITION",
                        )

                    allocations = self._repo.list_payment_allocation_targets(cur, norm_school, refund.payment_id)
                    breakdown = self._repo.get_active_refund_breakdown(
                        cur, norm_school, refund.payment_id, exclude_refund_id=refund.id
                    )
                    self._validate_refund_target_against_state(
                        payment=payment,
                        allocations=allocations,
                        credit=credit,
                        breakdown=breakdown,
                        student_id=refund.student_id,
                        invoice_id=refund.invoice_id,
                        amount=refund.amount,
                    )

                    updated = self._repo.approve_refund_record(
                        cur,
                        school_id=norm_school,
                        refund_id=norm_refund,
                        approved_by=norm_actor,
                    )
                    if not updated:
                        raise ConflictError(
                            "Refund could not be approved because its status changed concurrently.",
                            error_code="INVALID_REFUND_TRANSITION",
                        )

                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=norm_role,
                        action="REFUND_APPROVED",
                        category="PAYMENTS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="REFUND",
                        entity_id=refund.id,
                        entity_code=refund.refund_no,
                        details={
                            "refund_no": refund.refund_no,
                            "payment_id": refund.payment_id,
                            "amount": money_str(refund.amount),
                            "remarks": clean_remarks,
                            "actor_name": actor_name,
                        },
                        ip_address=ip_address,
                        request_id=request_id,
                    )
                    reloaded = self._repo.get_refund_detail(cur, norm_school, norm_refund, for_update=False)
                    if not reloaded:
                        raise RuntimeError("Approved refund could not be reloaded.")
                    return self._serialize_refund(reloaded)
        except (ValidationError, ForbiddenError, NotFoundError, ConflictError):
            raise
        except psycopg2.Error as exc:
            raise self._map_trigger_or_db_error(exc) from exc

    def reject_refund(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        refund_id: str,
        payload: dict[str, Any],
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = self._ensure_admin_role(actor_role)
        norm_refund = parse_uuid(refund_id, "refund_id")

        _validate_request_keys(payload, ALLOWED_REJECT_REFUND_FIELDS, "refund rejection payload")
        reason = _clean_reason(payload.get("reason"), "reason")

        return self._transition_to_rejected(
            school_id=norm_school,
            actor_id=norm_actor,
            actor_role=norm_role,
            refund_id=norm_refund,
            stored_reason=reason,
            audit_action="REFUND_REJECTED",
            is_cancel=False,
            actor_code=actor_code,
            ip_address=ip_address,
            request_id=request_id,
        )

    def cancel_refund(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        refund_id: str,
        payload: dict[str, Any] | None = None,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = self._ensure_allowed_actor_role(actor_role)
        norm_refund = parse_uuid(refund_id, "refund_id")

        reason_text = "Cancelled by requester before processing"
        if payload is not None and not (isinstance(payload, dict) and payload == {}):
            _validate_request_keys(payload, ALLOWED_CANCEL_REFUND_FIELDS, "refund cancellation payload")
            if "reason" in payload and payload.get("reason") is not None:
                reason_text = _clean_reason(payload.get("reason"), "reason")

        return self._transition_to_rejected(
            school_id=norm_school,
            actor_id=norm_actor,
            actor_role=norm_role,
            refund_id=norm_refund,
            stored_reason=f"{_CANCEL_REASON_PREFIX}{reason_text}",
            audit_action="REFUND_CANCELLED",
            is_cancel=True,
            actor_code=actor_code,
            ip_address=ip_address,
            request_id=request_id,
        )

    def _transition_to_rejected(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        refund_id: str,
        stored_reason: str,
        audit_action: str,
        is_cancel: bool,
        actor_code: str | None,
        ip_address: str | None,
        request_id: str | None,
    ) -> dict[str, Any]:
        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    actor_name, actor_code = self._require_active_actor(cur, school_id, actor_id, actor_role)
                    preview = self._repo.get_refund_detail(cur, school_id, refund_id, for_update=False)
                    if not preview:
                        raise NotFoundError("Refund record was not found for this school.", error_code="REFUND_NOT_FOUND")

                    if is_cancel and actor_role == "CASHIER":
                        if preview.requested_by != actor_id:
                            raise ForbiddenError(
                                "Cashiers may only cancel refund requests they created.",
                                error_code="CASHIER_REFUND_SCOPE_VIOLATION",
                            )

                    self._repo.lock_students_for_share(cur, school_id, [preview.student_id])
                    payment = self._repo.get_payment_for_refund(cur, school_id, preview.payment_id, for_update=True)
                    if not payment:
                        raise NotFoundError("Parent payment was not found for this refund.", error_code="PAYMENT_NOT_FOUND")
                    if preview.invoice_id is None:
                        self._repo.get_advance_credit_for_payment(cur, school_id, preview.payment_id, for_update=True)

                    refund = self._repo.get_refund_detail(cur, school_id, refund_id, for_update=True)
                    if not refund:
                        raise NotFoundError("Refund record was not found for this school.", error_code="REFUND_NOT_FOUND")

                    if is_cancel and actor_role == "CASHIER":
                        if refund.requested_by != actor_id:
                            raise ForbiddenError(
                                "Cashiers may only cancel refund requests they created.",
                                error_code="CASHIER_REFUND_SCOPE_VIOLATION",
                            )
                        if refund.status == "APPROVED":
                            raise ForbiddenError(
                                "Cashiers cannot cancel an already APPROVED refund; contact a TEACHER_ADMIN.",
                                error_code="REFUND_APPROVED_CANCEL_ADMIN_ONLY",
                            )

                    if refund.status not in ("REQUESTED", "APPROVED"):
                        raise ConflictError(
                            f"Refund in terminal status '{refund.status}' cannot be modified.",
                            error_code="REFUND_TERMINAL_STATE",
                        )

                    updated = self._repo.reject_refund_record(
                        cur,
                        school_id=school_id,
                        refund_id=refund_id,
                        rejected_by=actor_id,
                        rejection_reason=stored_reason,
                    )
                    if not updated:
                        raise ConflictError(
                            "Refund could not be rejected/cancelled because its status changed concurrently.",
                            error_code="REFUND_TERMINAL_STATE",
                        )

                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=school_id,
                        actor_user_id=actor_id,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action=audit_action,
                        category="PAYMENTS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="REFUND",
                        entity_id=refund.id,
                        entity_code=refund.refund_no,
                        details={
                            "refund_no": refund.refund_no,
                            "payment_id": refund.payment_id,
                            "previous_status": refund.status,
                            "new_status": "REJECTED",
                            "reason": stored_reason,
                            "actor_name": actor_name,
                        },
                        ip_address=ip_address,
                        request_id=request_id,
                    )
                    reloaded = self._repo.get_refund_detail(cur, school_id, refund_id, for_update=False)
                    if not reloaded:
                        raise RuntimeError("Updated refund could not be reloaded.")
                    return self._serialize_refund(reloaded)
        except (ValidationError, ForbiddenError, NotFoundError, ConflictError):
            raise
        except psycopg2.Error as exc:
            raise self._map_trigger_or_db_error(exc) from exc

    def complete_refund(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        refund_id: str,
        payload: dict[str, Any],
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Atomically settle an APPROVED refund (APPROVED -> PROCESSED) with zero schema changes."""
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = (actor_role or "").strip().upper()
        if norm_role != "TEACHER_ADMIN":
            raise ForbiddenError(
                "Only TEACHER_ADMIN may complete manual refund settlement.",
                error_code="REFUND_COMPLETION_ADMIN_ONLY",
            )
        norm_refund = parse_uuid(refund_id, "refund_id")

        _validate_request_keys(payload, ALLOWED_COMPLETE_REFUND_FIELDS, "refund completion payload")
        _validate_completion_confirmation(payload)
        idempotency_key = _validate_idempotency_key(payload.get("idempotency_key"))

        supplied_mode: str | None = None
        if payload.get("refund_mode") is not None:
            supplied_mode, supplied_ref = _validate_refund_mode_and_ref(payload)
        else:
            supplied_ref = _clean_optional_text(payload.get("reference_no"), "reference_no", max_length=100)
            if supplied_ref is not None:
                if len(supplied_ref) < 3 or not _SAFE_REF_RE.fullmatch(supplied_ref):
                    raise ValidationError(
                        "Field 'reference_no' must be 3-100 safe alphanumeric/reference characters.",
                        error_code="INVALID_REFUND_REFERENCE",
                    )
                if _CARD_PAN_LIKE_RE.fullmatch(supplied_ref):
                    raise ValidationError(
                        "Full card numbers (PAN) must not be stored in reference_no.",
                        error_code="SENSITIVE_PAYMENT_DATA_REJECTED",
                    )

        clean_remarks = _clean_optional_text(payload.get("remarks"), "remarks", max_length=500)
        idem_digest = hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()
        db_idem_key = f"__REFUND_COMPLETE__:{idem_digest}"
        request_hash = hashlib.sha256(
            json.dumps(
                {
                    "operation": "REFUND_COMPLETE",
                    "school_id": norm_school,
                    "refund_id": norm_refund,
                    "refund_mode": supplied_mode,
                    "reference_no": supplied_ref,
                    "confirmed": True,
                    "remarks": clean_remarks,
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

                    # 1. Durable school & operation-scoped completion idempotency
                    idem_row_id = self._repo.reserve_completion_idempotency_key(
                        cur,
                        school_id=norm_school,
                        idempotency_key=db_idem_key,
                        request_hash=request_hash,
                        expires_at=server_now + timedelta(days=3650),
                    )
                    if idem_row_id is None:
                        existing_idem = self._repo.get_completion_idempotency_key(
                            cur, norm_school, db_idem_key, for_update=True
                        )
                        if existing_idem is None:
                            raise ConflictError(
                                "Idempotency state changed concurrently; retry.",
                                error_code="IDEMPOTENCY_KEY_CONFLICT",
                            )
                        if existing_idem.response_body is not None:
                            comp = (existing_idem.response_body.get("refund") or {}).get("completed_by") or {}
                            if comp.get("id") and comp.get("id") != norm_actor:
                                raise ForbiddenError(
                                    "Completion idempotency key belongs to another administrator.",
                                    error_code="IDEMPOTENCY_ACTOR_MISMATCH",
                                )
                        if existing_idem.request_hash != request_hash:
                            raise ConflictError(
                                "idempotency_key was already used with a different refund completion payload.",
                                error_code="IDEMPOTENCY_KEY_CONFLICT",
                            )
                        if existing_idem.response_status == 200 and existing_idem.response_body is not None:
                            replay_body = copy.deepcopy(existing_idem.response_body)
                            replay_body["idempotent_replay"] = True
                            if isinstance(replay_body.get("refund"), dict):
                                replay_body["refund"]["idempotent_replay"] = True
                            return replay_body
                        raise ConflictError(
                            "Existing completion idempotency key cannot be replayed; generate a new idempotency_key.",
                            error_code="IDEMPOTENCY_KEY_CONFLICT",
                        )

                    # 2. Preview & deterministic canonical lock acquisition
                    preview = self._repo.get_refund_detail(cur, norm_school, norm_refund, for_update=False)
                    if not preview:
                        raise NotFoundError("Refund record was not found for this school.", error_code="REFUND_NOT_FOUND")

                    # Lock target student FOR UPDATE to serialize student_fee_ledger running balances
                    self._repo.lock_students_for_update(cur, norm_school, [preview.student_id])
                    payment = self._repo.get_payment_for_refund(cur, norm_school, preview.payment_id, for_update=True)
                    if not payment:
                        raise NotFoundError("Parent payment was not found for this refund.", error_code="PAYMENT_NOT_FOUND")

                    credit = (
                        self._repo.get_advance_credit_for_payment(cur, norm_school, preview.payment_id, for_update=True)
                        if preview.invoice_id is None
                        else None
                    )
                    locked_invoice = (
                        self._repo.lock_invoice_for_refund(cur, norm_school, preview.invoice_id)
                        if preview.invoice_id is not None
                        else None
                    )
                    refund = self._repo.get_refund_detail(cur, norm_school, norm_refund, for_update=True)
                    if not refund:
                        raise NotFoundError("Refund record was not found for this school.", error_code="REFUND_NOT_FOUND")
                    receipt = self._repo.get_receipt_summary_for_payment(
                        cur, norm_school, preview.payment_id, for_share=True
                    )

                    if refund.status != "APPROVED":
                        raise ConflictError(
                            f"Only APPROVED refunds can be completed; current status is '{refund.status}'.",
                            error_code="INVALID_REFUND_TRANSITION",
                        )

                    eff_mode = supplied_mode or refund.refund_mode
                    eff_ref = supplied_ref if "reference_no" in payload and payload.get("reference_no") is not None else refund.reference_no
                    if eff_mode in NON_CASH_REFUND_REFERENCE_REQUIRED_MODES and not eff_ref:
                        raise ValidationError(
                            f"Field 'reference_no' is required to complete a manual {eff_mode} refund.",
                            error_code="MISSING_REFUND_REFERENCE",
                        )

                    # 3. Full balance, ownership, and cap revalidation
                    allocations = self._repo.list_payment_allocation_targets(cur, norm_school, refund.payment_id)
                    breakdown = self._repo.get_active_refund_breakdown(
                        cur, norm_school, refund.payment_id, exclude_refund_id=refund.id
                    )
                    self._validate_refund_target_against_state(
                        payment=payment,
                        allocations=allocations,
                        credit=credit,
                        breakdown=breakdown,
                        student_id=refund.student_id,
                        invoice_id=refund.invoice_id,
                        amount=refund.amount,
                    )

                    new_pay_refunded = to_money(payment.refunded_amount + refund.amount)
                    if new_pay_refunded > payment.total_amount:
                        raise ConflictError(
                            "Cumulative processed refunds would exceed payment total_amount.",
                            error_code="REFUND_EXCEEDS_PAYMENT",
                        )
                    new_pay_status = "REFUNDED" if new_pay_refunded == payment.total_amount else "PARTIALLY_REFUNDED"
                    net_settled = max(ZERO, to_money(payment.total_amount - new_pay_refunded))

                    # 4. Target pre-checks before any write
                    if refund.invoice_id is not None:
                        if locked_invoice is None:
                            raise NotFoundError("Target invoice was not found for refund completion.", error_code="INVOICE_NOT_FOUND")
                        if locked_invoice.student_id != refund.student_id:
                            raise ValidationError(
                                "Target invoice does not belong to refund student_id.",
                                error_code="REFUND_ALLOCATION_MISMATCH",
                            )
                        if locked_invoice.status in ("DRAFT", "VOID"):
                            raise ConflictError(
                                f"Cannot complete refund against {locked_invoice.status} invoice '{locked_invoice.invoice_no}'.",
                                error_code="INVOICE_INVALID_STATUS",
                            )
                        if locked_invoice.paid_amount < refund.amount:
                            raise ConflictError(
                                f"Invoice '{locked_invoice.invoice_no}' paid_amount {money_str(locked_invoice.paid_amount)} "
                                f"is lower than refund amount {money_str(refund.amount)}.",
                                error_code="REFUND_EXCEEDS_INVOICE_PAID_AMOUNT",
                            )
                        new_inv_paid = to_money(locked_invoice.paid_amount - refund.amount)
                        new_inv_rem, new_inv_status = _compute_invoice_status_after_refund(
                            total_amount=locked_invoice.total_amount,
                            new_paid_amount=new_inv_paid,
                            adjusted_amount=locked_invoice.adjusted_amount,
                            due_date=locked_invoice.due_date,
                            as_of_date=server_now.date(),
                        )
                        ledger_year_id = locked_invoice.academic_year_id
                        matching_alloc = next(a for a in allocations if a.invoice_id == locked_invoice.id)
                    else:
                        if credit is None:
                            raise ConflictError(
                                "Source student_advance_credits record was not found; cannot complete advance refund.",
                                error_code="ADVANCE_CREDIT_NOT_FOUND",
                            )
                        if credit.student_id != refund.student_id:
                            raise ValidationError(
                                "Advance credit belongs to a different student.",
                                error_code="REFUND_ADVANCE_STUDENT_MISMATCH",
                            )
                        if credit.status == "REVERSED":
                            raise ConflictError(
                                "Advance credit is REVERSED and cannot be refunded.",
                                error_code="REFUND_ADVANCE_REVERSED",
                            )
                        new_adv_refunded = to_money(credit.refunded_amount + refund.amount)
                        used_after = to_money(credit.utilized_amount + new_adv_refunded + credit.reversed_amount)
                        if used_after > credit.original_amount:
                            raise ConflictError(
                                "Refund exceeds remaining unutilized/unreversed advance credit balance.",
                                error_code="REFUND_EXCEEDS_AVAILABLE_ADVANCE",
                            )
                        new_adv_avail = to_money(credit.original_amount - used_after)
                        adv_avail_before = to_money(
                            credit.original_amount - credit.utilized_amount - credit.refunded_amount - credit.reversed_amount
                        )
                        if new_adv_avail > ZERO:
                            new_adv_status = "AVAILABLE"
                        elif credit.utilized_amount == ZERO and credit.reversed_amount == ZERO:
                            new_adv_status = "REFUNDED"
                        else:
                            new_adv_status = "EXHAUSTED"
                        ledger_year_id = (
                            self._repo.get_origin_credit_ledger_academic_year_id(cur, norm_school, credit.id)
                            or credit.academic_year_id
                            or payment.academic_year_id
                            or self._repo.get_fallback_academic_year_id(cur, norm_school)
                        )
                        if not ledger_year_id:
                            raise ConflictError(
                                "No academic_year_id available for advance refund ledger attribution.",
                                error_code="ACADEMIC_YEAR_REQUIRED_FOR_LEDGER",
                            )

                    # 5. Atomic mutations in trigger-safe order:
                    # Update refunds APPROVED -> PROCESSED BEFORE incrementing advance/payment balances
                    completed = self._repo.complete_refund_record(
                        cur,
                        school_id=norm_school,
                        refund_id=norm_refund,
                        refund_mode=eff_mode,
                        reference_no=eff_ref,
                        completed_by=norm_actor,
                        processed_at=server_now,
                    )
                    if not completed:
                        raise ConflictError(
                            "Refund could not be completed because its status changed concurrently.",
                            error_code="INVALID_REFUND_TRANSITION",
                        )

                    pay_updated = self._repo.update_payment_refund_totals(
                        cur,
                        school_id=norm_school,
                        payment_id=payment.id,
                        new_refunded_amount=new_pay_refunded,
                        new_status=new_pay_status,
                    )
                    if not pay_updated:
                        raise ConflictError(
                            "Payment status changed concurrently and could not be updated.",
                            error_code="PAYMENT_NOT_REFUNDABLE",
                        )

                    bal_before = self._repo.get_latest_student_ledger_balance(cur, norm_school, refund.student_id)
                    bal_after = to_money(bal_before + refund.amount)

                    if refund.invoice_id is not None and locked_invoice is not None:
                        self._repo.update_invoice_refund_balance(
                            cur,
                            school_id=norm_school,
                            invoice_id=locked_invoice.id,
                            new_paid_amount=new_inv_paid,
                            new_status=new_inv_status,
                        )
                        inv_rem_before = max(
                            ZERO,
                            to_money(locked_invoice.total_amount - locked_invoice.paid_amount - locked_invoice.adjusted_amount),
                        )
                        ledger_desc = (
                            f"Refund {refund.refund_no} ({eff_mode}) for payment {payment.payment_no} "
                            f"on invoice {locked_invoice.invoice_no}"
                        )
                        adjustment_block: dict[str, Any] = {
                            "adjustment_target": "INVOICE_ALLOCATION",
                            "invoice": {
                                "invoice_id": locked_invoice.id,
                                "invoice_no": locked_invoice.invoice_no,
                                "student_id": locked_invoice.student_id,
                                "academic_year_id": locked_invoice.academic_year_id,
                                "total_amount": money_str(locked_invoice.total_amount),
                                "adjusted_amount": money_str(locked_invoice.adjusted_amount),
                                "paid_before": money_str(locked_invoice.paid_amount),
                                "paid_after": money_str(new_inv_paid),
                                "remaining_before": money_str(inv_rem_before),
                                "remaining_after": money_str(new_inv_rem),
                                "status_before": locked_invoice.status,
                                "status_after": new_inv_status,
                                "original_payment_allocated_amount": money_str(matching_alloc.allocated_amount),
                            },
                            "advance_credit": None,
                        }
                    else:
                        assert credit is not None
                        self._repo.update_advance_credit_refund_balance(
                            cur,
                            school_id=norm_school,
                            credit_id=credit.id,
                            new_refunded_amount=new_adv_refunded,
                            new_status=new_adv_status,
                        )
                        ledger_desc = (
                            f"Unused advance refund {refund.refund_no} ({eff_mode}) for payment {payment.payment_no}"
                        )
                        adjustment_block = {
                            "adjustment_target": "ADVANCE_CREDIT",
                            "invoice": None,
                            "advance_credit": {
                                "credit_id": credit.id,
                                "student_id": credit.student_id,
                                "academic_year_id": ledger_year_id,
                                "original_amount": money_str(credit.original_amount),
                                "utilized_amount": money_str(credit.utilized_amount),
                                "reversed_amount": money_str(credit.reversed_amount),
                                "refunded_before": money_str(credit.refunded_amount),
                                "refunded_after": money_str(new_adv_refunded),
                                "available_before": money_str(adv_avail_before),
                                "available_after": money_str(new_adv_avail),
                                "status_before": credit.status,
                                "status_after": new_adv_status,
                            },
                        }

                    self._repo.append_refund_ledger_entry(
                        cur,
                        school_id=norm_school,
                        student_id=refund.student_id,
                        academic_year_id=ledger_year_id,
                        amount=refund.amount,
                        balance_after=bal_after,
                        refund_id=refund.id,
                        refund_no=refund.refund_no,
                        description=ledger_desc,
                        posted_by=norm_actor,
                        posted_at=server_now,
                    )
                    adjustment_block["ledger_entry"] = {
                        "entry_type": "REFUND",
                        "direction": "DEBIT",
                        "amount": money_str(refund.amount),
                        "academic_year_id": ledger_year_id,
                        "balance_before": money_str(bal_before),
                        "balance_after": money_str(bal_after),
                        "reference_type": "REFUND",
                        "reference_id": refund.id,
                        "reference_code": refund.refund_no,
                    }

                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=eff_actor_code,
                        actor_role=norm_role,
                        action="REFUND_COMPLETED",
                        category="PAYMENTS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="REFUND",
                        entity_id=refund.id,
                        entity_code=refund.refund_no,
                        details={
                            "refund_no": refund.refund_no,
                            "payment_id": payment.id,
                            "payment_no": payment.payment_no,
                            "student_id": refund.student_id,
                            "invoice_id": refund.invoice_id,
                            "amount": money_str(refund.amount),
                            "refund_mode": eff_mode,
                            "reference_no": eff_ref,
                            "payment_status_after": new_pay_status,
                            "payment_refunded_amount_after": money_str(new_pay_refunded),
                            "remarks": clean_remarks,
                            "actor_name": actor_name,
                            "idempotency_key": idempotency_key,
                        },
                        ip_address=ip_address,
                        request_id=request_id,
                    )

                    reloaded = self._repo.get_refund_detail(cur, norm_school, norm_refund, for_update=False)
                    if not reloaded:
                        raise RuntimeError("Completed refund could not be reloaded.")
                    post_breakdown = self._repo.get_active_refund_breakdown(cur, norm_school, payment.id)
                    remaining_refundable_after = (
                        ZERO
                        if new_pay_status == "REFUNDED"
                        else max(ZERO, to_money(payment.total_amount - post_breakdown["total_active"]))
                    )
                    receipt_block = (
                        {
                            "receipt_id": receipt.id,
                            "receipt_no": receipt.receipt_no,
                            "status": receipt.status,
                            "is_active_payment_confirmation": (
                                receipt.status == "ACTIVE" and new_pay_status != "REFUNDED"
                            ),
                            "original_total_amount": money_str(receipt.total_amount),
                            "issued_at": _iso_dt(receipt.issued_at),
                            "preservation_note": (
                                "Original receipt number, issued_at, and snapshots remain immutable; "
                                "refund settlement does not void or reissue receipts."
                            ),
                        }
                        if receipt
                        else None
                    )

                    response_payload: dict[str, Any] = {
                        "refund": self._serialize_refund(reloaded, idempotent_replay=False),
                        "payment": {
                            "id": payment.id,
                            "payment_id": payment.id,
                            "payment_no": payment.payment_no,
                            "status": new_pay_status,
                            "original_received_amount": money_str(payment.total_amount),
                            "total_amount": money_str(payment.total_amount),
                            "allocated_amount": money_str(payment.allocated_amount),
                            "advance_amount": money_str(payment.advance_amount),
                            "cumulative_refunded_amount": money_str(new_pay_refunded),
                            "refunded_amount": money_str(new_pay_refunded),
                            "net_settled_amount": money_str(net_settled),
                            "remaining_refundable_amount": money_str(remaining_refundable_after),
                        },
                        "receipt": receipt_block,
                        "financial_adjustment": adjustment_block,
                        "idempotent_replay": False,
                    }
                    self._repo.save_completion_idempotency_response(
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
        except psycopg2.Error as exc:
            raise self._map_trigger_or_db_error(exc) from exc

    @staticmethod
    def _map_trigger_or_db_error(exc: psycopg2.Error) -> Exception:
        msg = str(exc)
        for prefix in (
            "REFUND_EXCEEDS_PAYMENT",
            "REFUND_EXCEEDS_INVOICE_ALLOCATION",
            "REFUND_EXCEEDS_AVAILABLE_ADVANCE",
            "REFUND_INVALID_PAYMENT_STATUS",
            "REFUND_TERMINAL_STATE",
            "REFUND_INVALID_TRANSITION",
            "REFUND_ADVANCE_REVERSED",
        ):
            if prefix in msg:
                return ConflictError(msg.split("\n")[0], error_code=prefix)
        for prefix in (
            "REFUND_ALLOCATION_MISMATCH",
            "REFUND_NO_ADVANCE_BALANCE",
            "REFUND_ADVANCE_STUDENT_MISMATCH",
        ):
            if prefix in msg:
                return ValidationError(msg.split("\n")[0], error_code=prefix)
        return sanitize_db_error(exc)
