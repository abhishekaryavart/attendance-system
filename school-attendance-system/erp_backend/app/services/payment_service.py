"""Student Outstanding Dues, Manual Payment Preview & Atomic Confirmation Service (Steps 9C.2–9C.4)."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

import psycopg2

from app.database.pool import DatabaseManager, sanitize_db_error
from app.repositories.audit_repository import AuditRepository
from app.repositories.payment_repository import (
    AdvanceCreditApplicationDetailRow,
    CurrentAcademicSessionRow,
    CurrentStudentEnrollmentRow,
    OutstandingInvoiceRow,
    PaymentAllocationDetailRow,
    PaymentAllocationMetaRow,
    PaymentHistoryRecordRow,
    PaymentRepository,
    StudentAdvanceCreditRow,
    StudentAdvanceSummaryRow,
    StudentPaymentIdentityRow,
    VerifiedFamilyGuardianRow,
    VerifiedFamilyMemberRow,
)
from app.services.academic_helpers import parse_iso_date
from app.utils.timezone import school_today_date
from app.services.billing_math import (
    TWOPLACES,
    ZERO,
    classify_invoice_period,
    money_str,
    summarize_classified_invoices,
    to_money,
)
from app.services.id_generator import IDGenerator
from app.services.school_branding_service import SchoolBrandingService
from app.utils.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.utils.timezone import school_today_date
from app.utils.validators import parse_positive_int, parse_uuid, require_non_empty_str

MAX_MONEY = Decimal("9999999999.99")

SUPPORTED_MANUAL_PREVIEW_MODES = frozenset(
    {"CASH", "UPI", "BANK_TRANSFER", "NEFT", "RTGS", "IMPS", "CARD", "OTHER"}
)
NON_CASH_REFERENCE_REQUIRED_MODES = frozenset(
    {"UPI", "BANK_TRANSFER", "NEFT", "RTGS", "IMPS", "CARD", "OTHER"}
)
ALLOWED_PREVIEW_FIELDS = frozenset(
    {
        "student_id",
        "payment_mode",
        "total_amount",
        "allocations",
        "payer_name",
        "instrument_ref",
        "instrument_date",
        "bank_name",
        "other_mode_description",
        "remarks",
        "advance_amount",
        "advance_student_id",
        "rebate_entries",
    }
)
ALLOWED_ALLOCATION_FIELDS = frozenset({"invoice_id", "amount"})
ALLOWED_FAMILY_PREVIEW_FIELDS = frozenset(
    {
        "is_family_payment",
        "payer_guardian_id",
        "payment_mode",
        "total_amount",
        "allocations",
        "payer_name",
        "instrument_ref",
        "instrument_date",
        "bank_name",
        "other_mode_description",
        "remarks",
        "advance_amount",
        "advance_student_id",
        "rebate_entries",
    }
)
_MULTI_ADVANCE_SPLIT_KEYS = frozenset(
    {
        "advance_allocations",
        "advance_splits",
        "advance_recipients",
        "advance_students",
        "advance_student_ids",
    }
)
ALLOWED_FAMILY_ALLOCATION_FIELDS = frozenset({"student_id", "invoice_id", "amount"})
ALLOWED_REBATE_FIELDS = frozenset({"invoice_id", "amount", "reason"})
ALLOWED_COLLECT_FIELDS = frozenset({"preview_id", "preview_hash", "idempotency_key", "confirmed_received"})
ALLOWED_ADVANCE_UTIL_PREVIEW_FIELDS = frozenset(
    {"student_id", "allocations", "source_credit_ids", "invoice_ids", "remarks"}
)
ALLOWED_ADVANCE_UTIL_ALLOCATION_FIELDS = frozenset(
    {"advance_credit_id", "credit_id", "invoice_id", "amount"}
)
ALLOWED_ADVANCE_UTILIZE_FIELDS = frozenset(
    {"preview_id", "preview_hash", "idempotency_key", "confirmed_utilization", "confirm_utilization", "confirmed"}
)
_ZERO_CASH_UTILIZATION_NOTICE = (
    "Advance credit utilization applied against outstanding invoices with zero fresh money collected "
    "(fresh_collection_amount = 0.00). No new cash payment or receipt was issued."
)

ALL_HISTORICAL_PAYMENT_MODES = frozenset(
    {"CASH", "UPI", "CARD", "BANK_TRANSFER", "NEFT", "RTGS", "IMPS", "CHEQUE", "OTHER", "ONLINE_GATEWAY"}
)
ALL_PAYMENT_STATUSES = frozenset(
    {"COMPLETED", "PENDING", "FAILED", "REVERSED", "REFUNDED", "PARTIALLY_REFUNDED", "BOUNCED"}
)

_MANUAL_VERIFICATION_DECLARATION = (
    "Manual payment confirmation recorded by authorized school staff. "
    "Manually entered transaction references do not independently verify settlement through a payment gateway or bank API."
)

_FORBIDDEN_SENSITIVE_FIELDS = frozenset(
    {
        "card_number",
        "card_pan",
        "pan",
        "card_no",
        "cvv",
        "cvc",
        "cvv2",
        "pin",
        "mpin",
        "upi_pin",
        "atm_pin",
        "account_pin",
        "otp",
        "password",
        "bank_password",
        "netbanking_password",
        "netbanking_pin",
        "banking_credentials",
        "credentials",
        "secret",
        "secret_key",
        "merchant_key",
        "gateway_token",
        "card_expiry",
        "expiry_month",
        "expiry_year",
    }
)
_SENSITIVE_KEY_TOKENS = frozenset(
    {
        "pan",
        "cvv",
        "cvc",
        "cvv2",
        "pin",
        "mpin",
        "otp",
        "password",
        "credential",
        "credentials",
        "secret",
        "cardnumber",
        "cardpan",
    }
)

_SAFE_REF_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._:/ -]{2,98}[A-Za-z0-9])?$")
_CARD_PAN_LIKE_RE = re.compile(r"^(?:\d[ -]*){13,19}$")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_ALNUM_RE = re.compile(r"[A-Za-z0-9]")


def _is_sensitive_key(key: str) -> bool:
    low = key.strip().lower()
    normalized = low.replace("-", "_")
    if normalized in _FORBIDDEN_SENSITIVE_FIELDS:
        return True
    tokens = {t for t in normalized.split("_") if t}
    if tokens & _SENSITIVE_KEY_TOKENS:
        return True
    return False


def _validate_request_keys(mapping: dict[str, Any], allowed: frozenset[str], context_label: str) -> None:
    if not isinstance(mapping, dict) or not mapping:
        raise ValidationError(f"{context_label} must be a non-empty JSON object.")
    for key in sorted(mapping.keys()):
        if not isinstance(key, str) or _is_sensitive_key(key):
            raise ValidationError(
                f"Sensitive or prohibited payment field '{key}' is not allowed.",
                error_code="SENSITIVE_PAYMENT_DATA_REJECTED",
            )
        if isinstance(mapping[key], dict):
            for nested_key in mapping[key].keys():
                if not isinstance(nested_key, str) or _is_sensitive_key(nested_key):
                    raise ValidationError(
                        f"Sensitive or prohibited payment field '{nested_key}' is not allowed.",
                        error_code="SENSITIVE_PAYMENT_DATA_REJECTED",
                    )
    disallowed = sorted(set(mapping.keys()) - allowed)
    if disallowed:
        raise ValidationError(
            f"Unsupported fields for {context_label}: {', '.join(disallowed)}.",
            error_code="DISALLOWED_FIELD",
        )


def _parse_strict_positive_money(raw: Any, field_name: str) -> Decimal:
    """Parse finite positive NUMERIC(12,2) Decimal, rejecting floats and excess precision."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raise ValidationError(f"Field '{field_name}' is required.", error_code="MISSING_FIELD")
    if isinstance(raw, (bool, float, dict, list, tuple, set)):
        raise ValidationError(
            f"Field '{field_name}' must be passed as a finite decimal string or integer (float prohibited).",
            error_code="INVALID_MONETARY_AMOUNT",
        )
    if not isinstance(raw, (str, int, Decimal)):
        raise ValidationError(
            f"Field '{field_name}' must be a valid monetary decimal.",
            error_code="INVALID_MONETARY_AMOUNT",
        )
    raw_str = str(raw).strip() if not isinstance(raw, Decimal) else str(raw)
    try:
        dec = Decimal(raw_str)
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError(
            f"Field '{field_name}' must be a valid finite decimal amount.",
            error_code="INVALID_MONETARY_AMOUNT",
        ) from exc

    if not dec.is_finite():
        raise ValidationError(
            f"Field '{field_name}' must be a finite decimal amount.",
            error_code="INVALID_MONETARY_AMOUNT",
        )
    exp = dec.as_tuple().exponent
    if isinstance(exp, int) and exp < -2:
        raise ValidationError(
            f"Field '{field_name}' accepts at most 2 decimal places (precision beyond 2 decimals is rejected without rounding).",
            error_code="INVALID_MONETARY_PRECISION",
        )
    if dec <= ZERO:
        raise ValidationError(
            f"Field '{field_name}' must be strictly greater than zero.",
            error_code="NON_POSITIVE_AMOUNT",
        )
    if dec > MAX_MONEY:
        raise ValidationError(
            f"Field '{field_name}' exceeds maximum NUMERIC(12,2) amount 9999999999.99.",
            error_code="MONETARY_OVERFLOW",
        )
    return dec.quantize(TWOPLACES)


def _parse_strict_non_negative_money(raw: Any, field_name: str) -> Decimal:
    """Parse finite non-negative NUMERIC(12,2) Decimal, rejecting floats, negatives, and >2dp."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raise ValidationError(f"Field '{field_name}' cannot be blank when provided.", error_code="INVALID_MONETARY_AMOUNT")
    if isinstance(raw, (bool, float, dict, list, tuple, set)):
        raise ValidationError(
            f"Field '{field_name}' must be passed as a finite decimal string or integer (float prohibited).",
            error_code="INVALID_MONETARY_AMOUNT",
        )
    if not isinstance(raw, (str, int, Decimal)):
        raise ValidationError(
            f"Field '{field_name}' must be a valid monetary decimal.",
            error_code="INVALID_MONETARY_AMOUNT",
        )
    raw_str = str(raw).strip() if not isinstance(raw, Decimal) else str(raw)
    try:
        dec = Decimal(raw_str)
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError(
            f"Field '{field_name}' must be a valid finite decimal amount.",
            error_code="INVALID_MONETARY_AMOUNT",
        ) from exc

    if not dec.is_finite():
        raise ValidationError(
            f"Field '{field_name}' must be a finite decimal amount.",
            error_code="INVALID_MONETARY_AMOUNT",
        )
    exp = dec.as_tuple().exponent
    if isinstance(exp, int) and exp < -2:
        raise ValidationError(
            f"Field '{field_name}' accepts at most 2 decimal places (precision beyond 2 decimals is rejected without rounding).",
            error_code="INVALID_MONETARY_PRECISION",
        )
    if dec < ZERO:
        raise ValidationError(
            f"Field '{field_name}' cannot be negative.",
            error_code="NEGATIVE_AMOUNT",
        )
    if dec > MAX_MONEY:
        raise ValidationError(
            f"Field '{field_name}' exceeds maximum NUMERIC(12,2) amount 9999999999.99.",
            error_code="MONETARY_OVERFLOW",
        )
    return dec.quantize(TWOPLACES)


def _reject_multi_advance_split(payload: Any) -> None:
    if not isinstance(payload, dict):
        return
    for split_key in _MULTI_ADVANCE_SPLIT_KEYS:
        if split_key in payload and payload[split_key] is not None:
            raise ValidationError(
                "Only one advance_student_id is permitted per payment; splitting advance across multiple students is prohibited.",
                error_code="SINGLE_ADVANCE_STUDENT_PER_PAYMENT",
            )
    if isinstance(payload.get("advance_student_id"), list):
        raise ValidationError(
            "Only one advance_student_id is permitted per payment; splitting advance across multiple students is prohibited.",
            error_code="SINGLE_ADVANCE_STUDENT_PER_PAYMENT",
        )


def _validate_and_extract_advance_request(
    payload: dict[str, Any],
    *,
    is_family: bool,
    primary_student_id: str | None,
) -> tuple[Decimal, str | None]:
    _reject_multi_advance_split(payload)
    if "advance_amount" in payload and payload.get("advance_amount") is not None:
        advance_amount = _parse_strict_non_negative_money(payload.get("advance_amount"), "advance_amount")
    else:
        advance_amount = ZERO

    raw_adv_stu = payload.get("advance_student_id")
    if advance_amount > ZERO:
        if raw_adv_stu is None or (isinstance(raw_adv_stu, str) and not raw_adv_stu.strip()):
            raise ValidationError(
                "Field 'advance_student_id' is explicitly required when advance_amount > 0.",
                error_code="MISSING_ADVANCE_STUDENT",
            )
        norm_adv_stu = parse_uuid(raw_adv_stu, "advance_student_id")
        if not is_family and primary_student_id is not None and norm_adv_stu != primary_student_id:
            raise ValidationError(
                "For individual payments, advance_student_id must match student_id.",
                error_code="ADVANCE_STUDENT_MISMATCH",
            )
        return advance_amount, norm_adv_stu

    if raw_adv_stu is not None and not (isinstance(raw_adv_stu, str) and not raw_adv_stu.strip()):
        raise ValidationError(
            "Field 'advance_student_id' requires advance_amount > 0.",
            error_code="INVALID_ADVANCE_TARGET",
        )
    return ZERO, None


def _clean_optional_text(raw: Any, field_name: str, *, max_length: int) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValidationError(f"Field '{field_name}' must be a string.")
    if _CONTROL_CHARS_RE.search(raw):
        raise ValidationError(f"Field '{field_name}' contains invalid control characters.")
    cleaned = raw.strip()
    if not cleaned:
        raise ValidationError(f"Field '{field_name}' cannot be empty whitespace when provided.")
    if len(cleaned) > max_length:
        raise ValidationError(f"Field '{field_name}' exceeds maximum length of {max_length}.")
    return cleaned


def _parse_rebate_entries(raw_entries: Any, *, actor_role: str, allocation_invoice_ids: set[str]) -> list[dict[str, Any]]:
    if raw_entries is None:
        return []
    if actor_role.upper() != "TEACHER_ADMIN":
        raise ForbiddenError("Only a Teacher Admin may authorize invoice rebates.", error_code="INSUFFICIENT_PERMISSION")
    if not isinstance(raw_entries, list) or not raw_entries:
        raise ValidationError("Field 'rebate_entries' must be a non-empty list when provided.", error_code="INVALID_REBATE_ENTRIES")
    parsed: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, item in enumerate(raw_entries):
        _validate_request_keys(item, ALLOWED_REBATE_FIELDS, f"rebate_entries[{idx}]")
        invoice_id = parse_uuid(item.get("invoice_id"), f"rebate_entries[{idx}].invoice_id")
        if invoice_id in seen:
            raise ValidationError("Use one combined rebate_entries amount per invoice.", error_code="DUPLICATE_REBATE_INVOICE")
        if invoice_id not in allocation_invoice_ids:
            raise ValidationError("Each rebate must reference an explicitly selected invoice allocation.", error_code="REBATE_INVOICE_NOT_SELECTED")
        amount = _parse_strict_positive_money(item.get("amount"), f"rebate_entries[{idx}].amount")
        reason = _clean_optional_text(item.get("reason"), f"rebate_entries[{idx}].reason", max_length=500)
        if reason is None:
            raise ValidationError("A reason is required for each rebate.", error_code="REBATE_REASON_REQUIRED")
        seen.add(invoice_id)
        parsed.append({"invoice_id": invoice_id, "amount": amount, "reason": reason})
    return sorted(parsed, key=lambda item: item["invoice_id"])


def _validate_manual_mode_and_references(
    payload: dict[str, Any],
) -> tuple[str, str | None, date | None, str | None, str | None]:
    mode = require_non_empty_str(payload.get("payment_mode"), "payment_mode", 30).upper()
    if mode == "ONLINE_GATEWAY":
        raise ValidationError(
            "ONLINE_GATEWAY is prohibited; IndicPro ERP supports manual payment recording only.",
            error_code="ONLINE_GATEWAY_PROHIBITED",
        )
    if mode == "CHEQUE":
        raise ValidationError(
            "CHEQUE payment preview/recording is not enabled yet (deferred to Step 9F).",
            error_code="PAYMENT_MODE_UNAVAILABLE",
        )
    if mode not in SUPPORTED_MANUAL_PREVIEW_MODES:
        raise ValidationError(
            f"Unsupported payment_mode '{mode}'. Allowed: {', '.join(sorted(SUPPORTED_MANUAL_PREVIEW_MODES))}.",
            error_code="INVALID_PAYMENT_MODE",
        )

    instrument_ref = _clean_optional_text(payload.get("instrument_ref"), "instrument_ref", max_length=100)
    bank_name = _clean_optional_text(payload.get("bank_name"), "bank_name", max_length=100)
    other_desc = _clean_optional_text(payload.get("other_mode_description"), "other_mode_description", max_length=120)

    inst_date: date | None = None
    if payload.get("instrument_date") is not None:
        inst_date = parse_iso_date(payload.get("instrument_date"), "instrument_date")
        if inst_date.year < 2000 or inst_date > (school_today_date() + timedelta(days=1)):
            raise ValidationError(
                "Field 'instrument_date' must be a realistic historical/current payment date.",
                error_code="INVALID_INSTRUMENT_DATE",
            )

    if mode in NON_CASH_REFERENCE_REQUIRED_MODES:
        if not instrument_ref:
            raise ValidationError(
                f"Field 'instrument_ref' is required for manual {mode} payment recording.",
                error_code="MISSING_PAYMENT_REFERENCE",
            )
        if len(instrument_ref) < 4 or not _SAFE_REF_RE.fullmatch(instrument_ref):
            raise ValidationError(
                "Field 'instrument_ref' must be 4-100 safe alphanumeric/reference characters.",
                error_code="INVALID_PAYMENT_REFERENCE",
            )
        if mode == "CARD" and _CARD_PAN_LIKE_RE.fullmatch(instrument_ref):
            raise ValidationError(
                "Full card numbers (PAN) must not be stored in instrument_ref; enter masked slip/RRN reference only.",
                error_code="SENSITIVE_PAYMENT_DATA_REJECTED",
            )
    elif instrument_ref is not None:
        if len(instrument_ref) < 3 or not _SAFE_REF_RE.fullmatch(instrument_ref):
            raise ValidationError(
                "Field 'instrument_ref' must contain safe alphanumeric/reference characters.",
                error_code="INVALID_PAYMENT_REFERENCE",
            )

    if mode == "OTHER":
        if not other_desc or len(_ALNUM_RE.findall(other_desc)) < 3:
            raise ValidationError(
                "Field 'other_mode_description' is required with a meaningful description for payment_mode 'OTHER'.",
                error_code="MISSING_OTHER_MODE_DESCRIPTION",
            )
    elif other_desc is not None:
        raise ValidationError(
            "Field 'other_mode_description' is only allowed when payment_mode is 'OTHER'.",
            error_code="DISALLOWED_FIELD",
        )

    return mode, instrument_ref, inst_date, bank_name, other_desc


def _build_student_summary(
    student: StudentPaymentIdentityRow,
    current_session: CurrentAcademicSessionRow | None,
    enrollment: CurrentStudentEnrollmentRow | None,
) -> dict[str, Any]:
    if current_session is not None:
        session_block = {
            "id": current_session.id,
            "year_code": current_session.year_code,
            "name": current_session.name,
        }
    elif enrollment is not None:
        session_block = {
            "id": enrollment.academic_year_id,
            "year_code": enrollment.academic_year_code,
            "name": enrollment.academic_year_name,
        }
    else:
        session_block = None

    return {
        "student_id": student.id,
        "student_code": student.student_code,
        "admission_no": student.admission_no,
        "student_name": student.full_name,
        "current_class": (
            {
                "id": enrollment.class_id,
                "class_code": enrollment.class_code,
                "name": enrollment.class_name,
            }
            if enrollment is not None
            else None
        ),
        "current_section": (
            {
                "id": enrollment.section_id,
                "name": enrollment.section_name,
            }
            if enrollment is not None and enrollment.section_id is not None
            else None
        ),
        "current_academic_session": session_block,
    }


def _build_session_attribution(
    distinct_sessions: dict[str, dict[str, str]],
    *,
    current_year_id: str | None,
) -> dict[str, Any]:
    if not distinct_sessions:
        return {
            "academic_year_id": None,
            "academic_year_code": None,
            "academic_year_name": None,
            "is_mixed_session": False,
            "includes_previous_session": False,
            "distinct_sessions": [],
            "note": (
                "Advance-only collection has no invoice session attribution; "
                "available advance carries forward across academic sessions."
            ),
        }
    is_mixed_session = len(distinct_sessions) > 1
    sorted_sessions = sorted(distinct_sessions.values(), key=lambda s: (s["year_code"], s["id"]))
    if is_mixed_session:
        return {
            "academic_year_id": None,
            "academic_year_code": None,
            "academic_year_name": None,
            "is_mixed_session": True,
            "includes_previous_session": True,
            "distinct_sessions": sorted_sessions,
            "note": (
                "Mixed-session allocations are stored with NULL academic_year_id on payment "
                "records to avoid false current-session attribution."
            ),
        }
    only_sess = sorted_sessions[0]
    only_is_prev = bool(current_year_id is not None and only_sess["id"] != current_year_id)
    return {
        "academic_year_id": only_sess["id"],
        "academic_year_code": only_sess["year_code"],
        "academic_year_name": only_sess["name"],
        "is_mixed_session": False,
        "includes_previous_session": only_is_prev,
        "distinct_sessions": sorted_sessions,
        "note": "All selected allocations belong to a single academic session.",
    }


def _compute_state_fingerprint(
    *,
    school_id: str,
    student_id: str,
    current_year_id: str | None,
    outstanding_invoice_count: int,
    total_outstanding_before: Decimal,
    inv_rows: list[OutstandingInvoiceRow],
    advance_student_id: str | None = None,
    advance_student_status: str | None = None,
    advance_amount: Decimal = ZERO,
    existing_available_advance: Decimal = ZERO,
    advance_credit_count: int = 0,
) -> str:
    fingerprint_invoices = []
    for inv in sorted(inv_rows, key=lambda r: r.id):
        rem_inv = max(ZERO, to_money(inv.total_amount - inv.paid_amount - inv.adjusted_amount))
        fingerprint_invoices.append(
            {
                "invoice_id": inv.id,
                "student_id": inv.student_id,
                "academic_year_id": inv.academic_year_id,
                "status": inv.status,
                "total_amount": money_str(inv.total_amount),
                "paid_amount": money_str(inv.paid_amount),
                "adjusted_amount": money_str(inv.adjusted_amount),
                "remaining_amount": money_str(rem_inv),
                "updated_at": inv.updated_at.astimezone(timezone.utc).isoformat(),
            }
        )
    fp_obj: dict[str, Any] = {
        "school_id": school_id,
        "student_id": student_id,
        "current_academic_year_id": current_year_id,
        "outstanding_invoice_count": outstanding_invoice_count,
        "total_outstanding_before": money_str(total_outstanding_before),
        "invoices": fingerprint_invoices,
    }
    if advance_amount > ZERO:
        fp_obj["advance_student_id"] = advance_student_id
        fp_obj["advance_student_status"] = advance_student_status
        fp_obj["existing_available_advance"] = money_str(existing_available_advance)
        fp_obj["advance_credit_count"] = advance_credit_count
    return hashlib.sha256(
        json.dumps(fp_obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _compute_preview_hash(
    *,
    school_id: str,
    created_by: str,
    created_by_role: str,
    student_id: str,
    payment_mode: str,
    total_amount: Decimal,
    allocated_amount: Decimal | None = None,
    advance_amount: Decimal = ZERO,
    advance_student_id: str | None = None,
    payer_name: str | None,
    instrument_ref: str | None,
    instrument_date: date | None,
    bank_name: str | None,
    other_mode_description: str | None,
    remarks: str | None,
    requested_allocs: list[tuple[str, Decimal]],
    inv_by_id: dict[str, OutstandingInvoiceRow],
    session_attribution: dict[str, Any],
    state_fingerprint: str,
    rebate_entries: list[dict[str, Any]] | None = None,
) -> str:
    eff_alloc = total_amount if allocated_amount is None else allocated_amount
    alloc_by_id = dict(requested_allocs)
    canonical_allocs = []
    for inv_id in sorted(alloc_by_id.keys()):
        inv = inv_by_id[inv_id]
        rem_b = max(ZERO, to_money(inv.total_amount - inv.paid_amount - inv.adjusted_amount))
        amt = alloc_by_id[inv_id]
        canonical_allocs.append(
            {
                "invoice_id": inv_id,
                "allocated_amount": money_str(amt),
                "remaining_before": money_str(rem_b),
                "projected_remaining_after": money_str(to_money(rem_b - amt)),
            }
        )
    preview_hash_obj: dict[str, Any] = {
        "school_id": school_id,
        "created_by": created_by,
        "created_by_role": created_by_role,
        "student_id": student_id,
        "payment_mode": payment_mode,
        "total_amount": money_str(total_amount),
        "allocated_amount": money_str(eff_alloc),
        "advance_amount": money_str(advance_amount),
        "is_family_payment": False,
        "payer_name": payer_name,
        "instrument_ref": instrument_ref,
        "instrument_date": instrument_date.isoformat() if instrument_date else None,
        "bank_name": bank_name,
        "other_mode_description": other_mode_description,
        "remarks": remarks,
        "allocations": canonical_allocs,
        "academic_session_id": session_attribution["academic_year_id"],
        "is_mixed_session": session_attribution["is_mixed_session"],
        "state_fingerprint": state_fingerprint,
    }
    if advance_amount > ZERO:
        preview_hash_obj["advance_student_id"] = advance_student_id
    if rebate_entries:
        preview_hash_obj["rebate_entries"] = sorted(
            [
                {
                    "invoice_id": str(item["invoice_id"]),
                    "amount": money_str(Decimal(str(item["amount"]))),
                    "reason": str(item["reason"]),
                }
                for item in rebate_entries
            ],
            key=lambda item: item["invoice_id"],
        )
    return hashlib.sha256(
        json.dumps(preview_hash_obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _compute_family_state_fingerprint(
    *,
    school_id: str,
    guardian: VerifiedFamilyGuardianRow,
    family_members: list[VerifiedFamilyMemberRow],
    selected_student_ids: list[str],
    current_year_id: str | None,
    family_inv_count: int,
    family_total_out: Decimal,
    inv_rows: list[OutstandingInvoiceRow],
    advance_student_id: str | None = None,
    advance_student_status: str | None = None,
    advance_amount: Decimal = ZERO,
    existing_available_advance: Decimal = ZERO,
    advance_credit_count: int = 0,
) -> str:
    member_links = [
        {
            "student_id": m.student_id,
            "student_status": m.student_status,
            "relationship": m.relationship,
            "is_primary_contact": m.is_primary_contact,
            "is_fee_payer": m.is_fee_payer,
        }
        for m in sorted(family_members, key=lambda x: x.student_id)
    ]
    fingerprint_invoices = []
    for inv in sorted(inv_rows, key=lambda r: r.id):
        rem_inv = max(ZERO, to_money(inv.total_amount - inv.paid_amount - inv.adjusted_amount))
        fingerprint_invoices.append(
            {
                "invoice_id": inv.id,
                "student_id": inv.student_id,
                "academic_year_id": inv.academic_year_id,
                "status": inv.status,
                "total_amount": money_str(inv.total_amount),
                "paid_amount": money_str(inv.paid_amount),
                "adjusted_amount": money_str(inv.adjusted_amount),
                "remaining_amount": money_str(rem_inv),
                "updated_at": inv.updated_at.astimezone(timezone.utc).isoformat(),
            }
        )
    fp_obj: dict[str, Any] = {
        "school_id": school_id,
        "is_family_payment": True,
        "guardian_id": guardian.id,
        "guardian_is_active": guardian.is_active,
        "linked_members": member_links,
        "selected_student_ids": sorted(selected_student_ids),
        "current_academic_year_id": current_year_id,
        "family_outstanding_invoice_count": family_inv_count,
        "family_total_outstanding_before": money_str(family_total_out),
        "invoices": fingerprint_invoices,
    }
    if advance_amount > ZERO:
        fp_obj["advance_student_id"] = advance_student_id
        fp_obj["advance_student_status"] = advance_student_status
        fp_obj["existing_available_advance"] = money_str(existing_available_advance)
        fp_obj["advance_credit_count"] = advance_credit_count
    return hashlib.sha256(
        json.dumps(fp_obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _compute_family_preview_hash(
    *,
    school_id: str,
    created_by: str,
    created_by_role: str,
    payer_guardian_id: str,
    payment_mode: str,
    total_amount: Decimal,
    allocated_amount: Decimal | None = None,
    advance_amount: Decimal = ZERO,
    advance_student_id: str | None = None,
    payer_name: str | None,
    instrument_ref: str | None,
    instrument_date: date | None,
    bank_name: str | None,
    other_mode_description: str | None,
    remarks: str | None,
    requested_allocs: list[tuple[str, str, Decimal]],
    inv_by_id: dict[str, OutstandingInvoiceRow],
    session_attribution: dict[str, Any],
    state_fingerprint: str,
    rebate_entries: list[dict[str, Any]] | None = None,
) -> str:
    eff_alloc = total_amount if allocated_amount is None else allocated_amount
    alloc_map = {inv_id: (stu_id, amt) for stu_id, inv_id, amt in requested_allocs}
    canonical_allocs = []
    for inv_id in sorted(alloc_map.keys()):
        stu_id, amt = alloc_map[inv_id]
        inv = inv_by_id[inv_id]
        rem_b = max(ZERO, to_money(inv.total_amount - inv.paid_amount - inv.adjusted_amount))
        canonical_allocs.append(
            {
                "student_id": stu_id,
                "invoice_id": inv_id,
                "allocated_amount": money_str(amt),
                "remaining_before": money_str(rem_b),
                "projected_remaining_after": money_str(to_money(rem_b - amt)),
            }
        )
    preview_hash_obj: dict[str, Any] = {
        "school_id": school_id,
        "created_by": created_by,
        "created_by_role": created_by_role,
        "is_family_payment": True,
        "payer_guardian_id": payer_guardian_id,
        "payment_mode": payment_mode,
        "total_amount": money_str(total_amount),
        "allocated_amount": money_str(eff_alloc),
        "advance_amount": money_str(advance_amount),
        "payer_name": payer_name,
        "instrument_ref": instrument_ref,
        "instrument_date": instrument_date.isoformat() if instrument_date else None,
        "bank_name": bank_name,
        "other_mode_description": other_mode_description,
        "remarks": remarks,
        "allocations": canonical_allocs,
        "academic_session_id": session_attribution["academic_year_id"],
        "is_mixed_session": session_attribution["is_mixed_session"],
        "state_fingerprint": state_fingerprint,
    }
    if advance_amount > ZERO:
        preview_hash_obj["advance_student_id"] = advance_student_id
    if rebate_entries:
        preview_hash_obj["rebate_entries"] = sorted(
            [
                {
                    "invoice_id": str(item["invoice_id"]),
                    "amount": money_str(Decimal(str(item["amount"]))),
                    "reason": str(item["reason"]),
                }
                for item in rebate_entries
            ],
            key=lambda item: item["invoice_id"],
        )
    return hashlib.sha256(
        json.dumps(preview_hash_obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _serialize_outstanding_invoice(
    row: OutstandingInvoiceRow,
    *,
    current_year_id: str | None,
    as_of_date: date,
    current_year_start_date: date | None = None,
) -> dict[str, Any]:
    remaining = max(ZERO, to_money(row.total_amount - row.paid_amount - row.adjusted_amount))
    is_overdue = remaining > ZERO and (row.status == "OVERDUE" or row.due_date < as_of_date)
    is_prev = bool(current_year_id is not None and row.academic_year_id != current_year_id)
    bp_start = getattr(row, "billing_period_start_date", None)
    bp_end = getattr(row, "billing_period_end_date", None)
    cls_info = classify_invoice_period(
        as_of_date=as_of_date,
        academic_year_id=row.academic_year_id,
        current_year_id=current_year_id,
        current_year_start_date=current_year_start_date,
        academic_year_start_date=getattr(row, "academic_year_start_date", None),
        academic_year_end_date=getattr(row, "academic_year_end_date", None),
        academic_year_status=getattr(row, "academic_year_status", None),
        is_previous_session=is_prev,
        billing_period=row.billing_period,
        period_start_date=bp_start,
        period_end_date=bp_end,
    )
    eff_bp_start = cls_info["effective_period_start"]
    eff_bp_end = cls_info["effective_period_end"]
    return {
        "invoice_id": row.id,
        "invoice_no": row.invoice_no,
        "academic_year_id": row.academic_year_id,
        "academic_year_code": row.academic_year_code,
        "academic_year_name": row.academic_year_name,
        "is_previous_session": is_prev,
        "billing_period": row.billing_period,
        "billing_period_id": getattr(row, "billing_period_id", None),
        "billing_period_name": getattr(row, "billing_period_name", None),
        "billing_period_type": getattr(row, "billing_period_type", None),
        "billing_period_start_date": eff_bp_start.isoformat() if eff_bp_start else None,
        "billing_period_end_date": eff_bp_end.isoformat() if eff_bp_end else None,
        "period_bucket": cls_info["period_bucket"],
        "is_previous_dues": cls_info["is_previous_dues"],
        "is_current_month": cls_info["is_current_month"],
        "is_upcoming": cls_info["is_upcoming"],
        "classification_metadata_complete": cls_info["metadata_complete"],
        "issue_date": row.issue_date.isoformat(),
        "due_date": row.due_date.isoformat(),
        "total_amount": money_str(row.total_amount),
        "paid_amount": money_str(row.paid_amount),
        "adjusted_amount": money_str(row.adjusted_amount),
        "total_settled_amount": money_str(to_money(row.paid_amount + row.adjusted_amount)),
        "remaining_amount": money_str(remaining),
        "status": row.status,
        "is_overdue": is_overdue,
    }


def _outstanding_row_to_classification_item(row: OutstandingInvoiceRow) -> dict[str, Any]:
    return {
        "student_id": row.student_id,
        "academic_year_id": row.academic_year_id,
        "academic_year_start_date": getattr(row, "academic_year_start_date", None),
        "academic_year_end_date": getattr(row, "academic_year_end_date", None),
        "academic_year_status": getattr(row, "academic_year_status", None),
        "billing_period": row.billing_period,
        "period_start_date": getattr(row, "billing_period_start_date", None),
        "period_end_date": getattr(row, "billing_period_end_date", None),
        "period_type": getattr(row, "billing_period_type", None),
        "remaining_amount": max(ZERO, to_money(row.total_amount - row.paid_amount - row.adjusted_amount)),
    }


def _clean_optional_filter_str(raw: str | None, field_name: str, *, max_length: int = 80) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValidationError(f"Filter '{field_name}' must be a string.")
    if _CONTROL_CHARS_RE.search(raw):
        raise ValidationError(f"Filter '{field_name}' contains invalid control characters.")
    cleaned = raw.strip()
    if not cleaned:
        return None
    if len(cleaned) > max_length:
        raise ValidationError(f"Filter '{field_name}' exceeds maximum length of {max_length}.")
    return cleaned


def _serialize_payment_record(
    row: PaymentHistoryRecordRow,
    meta_rows: list[PaymentAllocationMetaRow],
    *,
    filter_student_id: str | None = None,
) -> dict[str, Any]:
    sessions_map: dict[str, dict[str, str]] = {}
    student_ids: set[str] = set()
    by_student_alloc: dict[str, tuple[Decimal, int]] = {}
    alloc_sum = ZERO
    for m in meta_rows:
        sessions_map[m.academic_year_id] = {
            "id": m.academic_year_id,
            "year_code": m.academic_year_code,
            "name": m.academic_year_name,
        }
        student_ids.add(m.student_id)
        prev_amt, prev_cnt = by_student_alloc.get(m.student_id, (ZERO, 0))
        by_student_alloc[m.student_id] = (to_money(prev_amt + m.allocated_amount), prev_cnt + 1)
        alloc_sum = to_money(alloc_sum + m.allocated_amount)

    distinct_sessions = sorted(sessions_map.values(), key=lambda s: (s["year_code"], s["id"]))
    if row.academic_year_id is not None:
        session_attr = {
            "academic_year_id": row.academic_year_id,
            "academic_year_code": row.academic_year_code,
            "academic_year_name": row.academic_year_name,
            "is_mixed_session": False,
            "distinct_sessions": distinct_sessions or (
                [{"id": row.academic_year_id, "year_code": row.academic_year_code or "", "name": row.academic_year_name or ""}]
            ),
        }
    else:
        session_attr = {
            "academic_year_id": None,
            "academic_year_code": None,
            "academic_year_name": None,
            "is_mixed_session": len(distinct_sessions) > 1,
            "distinct_sessions": distinct_sessions,
        }

    if row.status in ("REVERSED", "FAILED", "PENDING", "BOUNCED"):
        net_settled = ZERO
    else:
        net_settled = max(ZERO, to_money(row.total_amount - row.refunded_amount))

    paid_iso = row.paid_at.astimezone(timezone.utc).isoformat()
    rev_iso = row.reversed_at.astimezone(timezone.utc).isoformat() if row.reversed_at else None

    return {
        "payment_id": row.id,
        "payment_no": row.payment_no,
        "status": row.status,
        "payment_mode": row.payment_mode,
        "total_amount": money_str(row.total_amount),
        "total_received_amount": money_str(row.total_amount),
        "allocated_amount": money_str(row.allocated_amount),
        "advance_amount": money_str(row.advance_amount),
        "student_name": row.student_name or row.advance_student_name,
        "is_advance_only": bool(row.allocated_amount == ZERO and row.advance_amount > ZERO),
        "refunded_amount": money_str(row.refunded_amount),
        "net_settled_amount": money_str(net_settled),
        "original_amounts": {
            "total_received_amount": money_str(row.total_amount),
            "allocated_amount": money_str(row.allocated_amount),
            "advance_amount": money_str(row.advance_amount),
        },
        "current_financial_state": {
            "payment_status": row.status,
            "refunded_amount": money_str(row.refunded_amount),
            "net_settled_amount": money_str(net_settled),
            "reversed_at": rev_iso,
            "reversal_reason": row.reversal_reason,
        },
        "paid_at": paid_iso,
        "confirmed_at": paid_iso,
        "is_family_payment": row.is_family_payment,
        "payer_guardian": (
            {"guardian_id": row.payer_guardian_id, "full_name": row.guardian_name}
            if row.payer_guardian_id is not None
            else None
        ),
        "student": (
            {
                "student_id": row.primary_student_id,
                "student_code": row.student_code,
                "admission_no": row.student_admission_no,
                "student_name": row.student_name,
            }
            if row.primary_student_id is not None
            else None
        ),
        "advance_student": (
            {
                "student_id": row.advance_student_id,
                "student_code": row.advance_student_code,
                "admission_no": row.advance_student_admission_no,
                "student_name": row.advance_student_name,
            }
            if row.advance_student_id is not None
            else None
        ),
        "advance_credit": (
            {
                "credit_id": row.advance_credit_id,
                "student_id": row.advance_student_id,
                "original_amount": money_str(row.advance_amount),
                "utilized_amount": money_str(row.advance_credit_utilized_amount or ZERO),
                "refunded_amount": money_str(row.advance_credit_refunded_amount or ZERO),
                "reversed_amount": money_str(row.advance_credit_reversed_amount or ZERO),
                "available_amount": money_str(
                    max(
                        ZERO,
                        to_money(
                            row.advance_amount
                            - (row.advance_credit_utilized_amount or ZERO)
                            - (row.advance_credit_refunded_amount or ZERO)
                            - (row.advance_credit_reversed_amount or ZERO)
                        ),
                    )
                    if row.advance_credit_status == "AVAILABLE"
                    else ZERO
                ),
                "status": row.advance_credit_status,
            }
            if row.advance_credit_id is not None
            else None
        ),
        "admission_no": row.student_admission_no,
        "payer_name": row.receipt_payer_name or row.guardian_name or row.student_name,
        "reference_summary": {
            "instrument_ref": row.instrument_ref,
            "instrument_date": row.instrument_date.isoformat() if row.instrument_date else None,
            "bank_name": row.bank_name,
            "remarks": row.remarks,
        },
        "collected_by": {
            "actor_id": row.collected_by,
            "actor_code": row.collector_code,
            "actor_name": row.collector_name,
            "actor_role": row.collected_by_role,
        },
        "academic_session_attribution": session_attr,
        "receipt_id": row.receipt_id,
        "receipt_no": row.receipt_no,
        "receipt_status": row.receipt_status,
        "is_advance_only": bool(row.allocated_amount == ZERO and row.advance_amount > ZERO),
        "receipt": (
            {
                "receipt_id": row.receipt_id,
                "receipt_no": row.receipt_no,
                "status": row.receipt_status,
                "issued_at": row.receipt_issued_at.astimezone(timezone.utc).isoformat()
                if row.receipt_issued_at
                else None,
            }
            if row.receipt_id is not None
            else None
        ),
        "manual_verification_notice": (
            "Legacy ONLINE_GATEWAY historical payment record (new online gateway payments are prohibited)."
            if row.payment_mode == "ONLINE_GATEWAY"
            else _MANUAL_VERIFICATION_DECLARATION
        ),
        "allocation_summary": {
            "allocation_count": len(meta_rows),
            "total_allocated_amount": money_str(alloc_sum),
            "advance_amount": money_str(row.advance_amount),
            "distinct_student_count": len(student_ids),
            "distinct_session_count": len(distinct_sessions),
        },
        "student_allocations": [
            {
                "student_id": sid,
                "allocated_amount": money_str(amt),
                "allocation_count": cnt,
            }
            for sid, (amt, cnt) in sorted(by_student_alloc.items())
        ],
        "allocations": [
            {
                "invoice_id": m.invoice_id,
                "invoice_no": m.invoice_no,
                "student_id": m.student_id,
                "academic_year_id": m.academic_year_id,
                "academic_year_code": m.academic_year_code,
                "billing_period": m.billing_period,
                "allocated_amount": money_str(m.allocated_amount),
            }
            for m in meta_rows
            if (m.invoice_id is not None and (filter_student_id is None or m.student_id == filter_student_id))
        ],
        **(
            {
                "student_allocated_amount": money_str(by_student_alloc.get(filter_student_id, (ZERO, 0))[0]),
                "student_advance_amount": money_str(
                    row.advance_amount if row.advance_student_id == filter_student_id else ZERO
                ),
                "student_total_attributed_amount": money_str(
                    to_money(
                        by_student_alloc.get(filter_student_id, (ZERO, 0))[0]
                        + (row.advance_amount if row.advance_student_id == filter_student_id else ZERO)
                    )
                ),
                "is_shared_family_collection": bool(row.is_family_payment),
                "student_allocation_note": (
                    "Combined family payment: student_allocated_amount reflects this student's "
                    "allocated portion only and student_advance_amount reflects advance credited only to this student."
                    if row.is_family_payment
                    else "Single-student collection."
                ),
            }
            if filter_student_id is not None
            else {}
        ),
    }


def _serialize_allocation_detail(a: PaymentAllocationDetailRow) -> dict[str, Any]:
    remaining = max(
        ZERO,
        to_money(a.invoice_total_amount - a.invoice_paid_amount - a.invoice_adjusted_amount),
    )
    return {
        "allocation_id": a.id,
        "payment_id": a.payment_id,
        "invoice_id": a.invoice_id,
        "invoice_no": a.invoice_no,
        "student": {
            "student_id": a.student_id,
            "student_code": a.student_code,
            "admission_no": a.admission_no,
            "student_name": a.student_name,
        },
        "academic_year": {
            "id": a.academic_year_id,
            "year_code": a.academic_year_code,
            "name": a.academic_year_name,
        },
        "billing_period": a.billing_period,
        "issue_date": a.issue_date.isoformat(),
        "due_date": a.due_date.isoformat(),
        "original_allocated_amount": money_str(a.allocated_amount),
        "is_immutable_allocation": True,
        "invoice_current_state": {
            "total_amount": money_str(a.invoice_total_amount),
            "paid_amount": money_str(a.invoice_paid_amount),
            "adjusted_amount": money_str(a.invoice_adjusted_amount),
            "remaining_amount": money_str(remaining),
            "status": a.invoice_status,
        },
    }


class PaymentService:
    """Service layer for manual payment workflows (9C.2 outstanding + 9C.3 preview + 9C.4 atomic collection)."""

    def __init__(
        self,
        db: DatabaseManager,
        *,
        id_generator: IDGenerator | None = None,
        branding_service: SchoolBrandingService | None = None,
        preview_ttl_seconds: int = 900,
        max_allocations: int = 100,
        payment_repo: PaymentRepository | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._id_gen = id_generator or IDGenerator(db=db)
        self._branding_svc = branding_service or SchoolBrandingService(db=db)
        self._preview_ttl = max(60, min(int(preview_ttl_seconds), 86400))
        self._max_allocations = max(1, min(int(max_allocations), 500))
        self._repo = payment_repo or PaymentRepository()
        self._audit_repo = audit_repo or AuditRepository()

    def _apply_preview_rebates(
        self,
        cur,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        actor_code: str | None,
        actor_name: str,
        preview_id: str,
        rebate_entries: list[dict[str, Any]],
        invoice_by_id: dict[str, OutstandingInvoiceRow],
        students_by_id: dict[str, Any],
        ip_address: str | None,
        request_id: str | None,
    ) -> dict[str, dict[str, Any]]:
        """Create and apply approved, invoice-scoped rebate rows inside payment transaction."""
        if rebate_entries and actor_role != "TEACHER_ADMIN":
            raise ForbiddenError("Only a Teacher Admin may authorize invoice rebates.", error_code="INSUFFICIENT_PERMISSION")
        out: dict[str, dict[str, Any]] = {}
        adjusted_by_invoice: dict[str, Decimal] = {}
        for item in rebate_entries:
            invoice_id = item["invoice_id"]
            inv = invoice_by_id.get(invoice_id)
            if inv is None:
                raise NotFoundError("Rebate invoice is outside this school or preview.", error_code="INVOICE_NOT_FOUND")
            student = students_by_id.get(inv.student_id)
            if student is None:
                raise NotFoundError("Rebate student is outside this school.", error_code="STUDENT_NOT_FOUND")
            amount = item["amount"]
            reason = item["reason"]
            adjusted_before = adjusted_by_invoice.get(invoice_id, ZERO)
            remaining = max(ZERO, to_money(inv.total_amount - inv.paid_amount - inv.adjusted_amount - adjusted_before))
            if amount <= ZERO or amount > remaining:
                raise ValidationError(
                    f"Rebate {money_str(amount)} exceeds remaining balance {money_str(remaining)} for invoice '{inv.invoice_no}'.",
                    error_code="REBATE_EXCEEDS_BALANCE",
                )
            adjusted_after = to_money(adjusted_before + amount)
            adjusted_by_invoice[invoice_id] = adjusted_after
            new_adjusted = to_money(inv.adjusted_amount + adjusted_after)
            if to_money(inv.paid_amount + new_adjusted) > inv.total_amount:
                raise ValidationError("Rebate would exceed the invoice's remaining balance.", error_code="REBATE_EXCEEDS_BALANCE")

            adjustment_no = self._id_gen.next_id(cur, school_id, "ADJUSTMENT", require_active_school=True)
            cur.execute(
                """
                INSERT INTO fee_adjustments (
                    school_id, adjustment_no, student_id, invoice_id, adjustment_type,
                    direction, amount, reason, status, created_by, approved_by,
                    applied_at, idempotency_key
                ) VALUES (%s, %s, %s, %s, 'DISCOUNT', 'CREDIT', %s, %s, 'APPLIED', %s, %s,
                          CURRENT_TIMESTAMP, %s)
                RETURNING id::text, applied_at;
                """,
                (
                    school_id, adjustment_no.business_id, inv.student_id, invoice_id,
                    amount, reason, actor_id, actor_id, f"rebate:{preview_id}:{invoice_id}",
                ),
            )
            adjustment_id, applied_at = cur.fetchone()
            due_after_rebate = max(ZERO, to_money(inv.total_amount - inv.paid_amount - new_adjusted))
            running_balance = self._repo.get_latest_student_ledger_balance(cur, school_id, inv.student_id)
            ledger_after = to_money(running_balance - amount)
            self._repo.append_adjustment_credit_ledger_entry(
                cur,
                school_id=school_id,
                student_id=inv.student_id,
                academic_year_id=inv.academic_year_id,
                amount=amount,
                balance_after=ledger_after,
                adjustment_id=adjustment_id,
                adjustment_no=adjustment_no.business_id,
                description=f"Authorized rebate {adjustment_no.business_id} applied to invoice {inv.invoice_no}: {reason}",
                posted_by=actor_id,
                posted_at=applied_at,
            )
            block = {
                "adjustment_id": adjustment_id,
                "adjustment_no": adjustment_no.business_id,
                "invoice_id": invoice_id,
                "invoice_no": inv.invoice_no,
                "student_id": inv.student_id,
                "student_code": getattr(student, "student_code", None),
                "student_name": getattr(student, "full_name", None),
                "amount": money_str(amount),
                "reason": reason,
                "authorized_by": {"actor_id": actor_id, "actor_code": actor_code, "actor_name": actor_name, "actor_role": actor_role},
                "applied_at": applied_at.astimezone(timezone.utc).isoformat() if applied_at else None,
                "initial_concession_amount": money_str(inv.discount_amount if hasattr(inv, "discount_amount") else ZERO),
                "previously_paid_amount": money_str(inv.paid_amount),
                "previous_adjusted_amount": money_str(inv.adjusted_amount),
                "adjusted_amount_after": money_str(new_adjusted),
                "remaining_after_rebate": money_str(due_after_rebate),
            }
            out[invoice_id] = block
            self._audit_repo.insert_erp_audit(
                cur,
                school_id=school_id,
                actor_user_id=actor_id,
                actor_user_code=actor_code,
                actor_role=actor_role,
                action="FEE_REBATE_APPLIED",
                category="BILLING",
                result="SUCCESS",
                severity="INFO",
                entity_type="ADJUSTMENT",
                entity_id=adjustment_id,
                entity_code=adjustment_no.business_id,
                details={
                    "adjustment_id": adjustment_id,
                    "invoice_id": invoice_id,
                    "invoice_no": inv.invoice_no,
                    "student_id": inv.student_id,
                    "amount": money_str(amount),
                    "reason": reason,
                    "authorized_actor_id": actor_id,
                    "authorized_actor_role": actor_role,
                    "applied_at": block["applied_at"],
                    "preview_id": preview_id,
                },
                ip_address=ip_address,
                request_id=request_id,
            )
        return out

    def get_student_outstanding_invoices(
        self,
        *,
        school_id: str,
        student_id: str,
        limit: int = 50,
        offset: int = 0,
        as_of_date: date | None = None,
    ) -> dict[str, Any]:
        """Fetch paginated unpaid invoices across current & previous sessions with full totals."""
        norm_school = parse_uuid(school_id, "school_id")
        norm_student = parse_uuid(student_id, "student_id")
        safe_limit = parse_positive_int(limit, "limit", minimum=1, maximum=100)
        safe_offset = parse_positive_int(offset, "offset", minimum=0, maximum=100000)
        eff_date = as_of_date or school_today_date()

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                student = self._repo.get_student_payment_identity(cur, norm_school, norm_student)
                if student is None:
                    raise NotFoundError("Student not found for this school.", error_code="STUDENT_NOT_FOUND")

                current_session = self._repo.get_current_academic_session(cur, norm_school)
                current_year_id = current_session.id if current_session else None
                current_year_start = getattr(current_session, "start_date", None) if current_session else None
                enrollment = self._repo.get_current_student_enrollment(cur, norm_school, norm_student)

                total_count, total_out, current_out, prev_out = self._repo.get_student_outstanding_summary(
                    cur, norm_school, norm_student, current_year_id=current_year_id
                )
                rows = self._repo.list_student_outstanding_invoices(
                    cur, norm_school, norm_student, limit=safe_limit, offset=safe_offset
                )
                cls_loader = getattr(self._repo, "list_all_outstanding_classification_rows", None)
                if callable(cls_loader):
                    cls_rows = cls_loader(cur, norm_school, [norm_student])
                    breakdown = summarize_classified_invoices(
                        cls_rows,
                        as_of_date=eff_date,
                        current_year_id=current_year_id,
                        current_year_start_date=current_year_start,
                    )
                else:
                    fallback_rows = [_outstanding_row_to_classification_item(r) for r in rows]
                    breakdown = summarize_classified_invoices(
                        fallback_rows,
                        as_of_date=eff_date,
                        current_year_id=current_year_id,
                        current_year_start_date=current_year_start,
                    )
                    if (safe_offset + len(rows)) < total_count:
                        breakdown["classification_complete"] = False
                items_by_inv = (
                    self._repo.list_invoice_items_by_invoice_ids(cur, norm_school, [r.id for r in rows])
                    if rows
                    else {}
                )

        invoices = [
            {
                **_serialize_outstanding_invoice(
                    r,
                    current_year_id=current_year_id,
                    as_of_date=eff_date,
                    current_year_start_date=current_year_start,
                ),
                **({"items": items_by_inv[r.id]} if r.id in items_by_inv else {}),
            }
            for r in rows
        ]

        return {
            "student": _build_student_summary(student, current_session, enrollment),
            "as_of_date": eff_date.isoformat(),
            "total_outstanding": money_str(total_out),
            "summary": {
                "total_outstanding": money_str(total_out),
                "current_session_outstanding": money_str(current_out),
                "previous_session_outstanding": money_str(prev_out),
                "previous_dues_outstanding": money_str(breakdown["previous_dues_outstanding"]),
                "current_month_outstanding": money_str(breakdown["current_month_outstanding"]),
                "total_payable_outstanding": money_str(breakdown["total_payable_outstanding"]),
                "upcoming_outstanding": money_str(breakdown["upcoming_outstanding"]),
                "unclassified_outstanding": money_str(breakdown["unclassified_outstanding"]),
                "classification_complete": bool(breakdown["classification_complete"]),
            },
            "invoices": invoices,
            "pagination": {
                "limit": safe_limit,
                "offset": safe_offset,
                "total_count": total_count,
                "returned_count": len(invoices),
                "has_more": (safe_offset + len(invoices)) < total_count,
            },
        }

    def preview_payment(
        self,
        *,
        school_id: str,
        payload: dict[str, Any],
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Validate explicit invoice allocations and/or advance collection under snapshot isolation."""
        _reject_multi_advance_split(payload)
        if isinstance(payload, dict) and ("is_family_payment" in payload or "payer_guardian_id" in payload):
            return self._preview_family_payment(
                school_id=school_id,
                payload=payload,
                actor_id=actor_id,
                actor_role=actor_role,
                actor_code=actor_code,
                ip_address=ip_address,
                request_id=request_id,
            )

        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = require_non_empty_str(actor_role, "actor_role", 30).upper()

        _validate_request_keys(payload, ALLOWED_PREVIEW_FIELDS, "payment_preview")

        raw_student_id = payload.get("student_id")
        parsed_primary_stu: str | None = None
        if raw_student_id is not None and not (isinstance(raw_student_id, str) and not raw_student_id.strip()):
            parsed_primary_stu = parse_uuid(raw_student_id, "student_id")

        if (
            "advance_amount" in payload
            and payload.get("advance_amount") is not None
            and "advance_student_id" not in payload
            and isinstance(payload.get("allocations"), list)
            and len(payload["allocations"]) > 0
        ):
            try:
                chk_adv = _parse_strict_non_negative_money(payload.get("advance_amount"), "advance_amount")
                chk_tot = _parse_strict_positive_money(payload.get("total_amount"), "total_amount")
                chk_sum = sum(
                    (_parse_strict_positive_money(a.get("amount"), "amount") for a in payload["allocations"] if isinstance(a, dict)),
                    ZERO,
                )
            except ValidationError:
                chk_adv = ZERO
                chk_tot = ZERO
                chk_sum = Decimal("-1.00")
            if chk_adv > ZERO and to_money(chk_sum) == chk_tot:
                raise ValidationError(
                    "Field 'advance_amount' without 'advance_student_id' is not allowed on a fully allocated single-student request.",
                    error_code="DISALLOWED_FIELD",
                )

        advance_amount, adv_student_opt = _validate_and_extract_advance_request(
            payload, is_family=False, primary_student_id=parsed_primary_stu
        )
        total_amount = _parse_strict_positive_money(payload.get("total_amount"), "total_amount")
        mode, instrument_ref, inst_date, bank_name, other_desc = _validate_manual_mode_and_references(payload)
        payer_name = _clean_optional_text(payload.get("payer_name"), "payer_name", max_length=120)
        remarks = _clean_optional_text(payload.get("remarks"), "remarks", max_length=500)

        if "allocations" in payload:
            raw_allocs = payload.get("allocations")
            if not isinstance(raw_allocs, list):
                raise ValidationError(
                    "Field 'allocations' must be a list of explicit invoice allocations.",
                    error_code="INVALID_ALLOCATIONS",
                )
        else:
            raw_allocs = [] if advance_amount > ZERO else None

        if raw_allocs is None or (len(raw_allocs) == 0 and advance_amount == ZERO):
            raise ValidationError(
                "Field 'allocations' must be a non-empty list of explicit invoice allocations.",
                error_code="EMPTY_ALLOCATIONS",
            )
        if parsed_primary_stu is not None:
            norm_student = parsed_primary_stu
        elif len(raw_allocs) == 0 and advance_amount > ZERO and adv_student_opt is not None:
            norm_student = adv_student_opt
        else:
            norm_student = parse_uuid(raw_student_id, "student_id")

        if len(raw_allocs) > self._max_allocations:
            raise ValidationError(
                f"Maximum {self._max_allocations} invoice allocations are allowed per payment preview.",
                error_code="TOO_MANY_ALLOCATIONS",
            )

        requested_allocs: list[tuple[str, Decimal]] = []
        seen_invoice_ids: set[str] = set()
        alloc_sum = ZERO
        for idx, item in enumerate(raw_allocs):
            _validate_request_keys(item, ALLOWED_ALLOCATION_FIELDS, f"allocations[{idx}]")
            inv_id = parse_uuid(item.get("invoice_id"), f"allocations[{idx}].invoice_id")
            if inv_id in seen_invoice_ids:
                raise ValidationError(
                    f"Duplicate invoice_id '{inv_id}' is not allowed in payment allocations.",
                    error_code="DUPLICATE_INVOICE_ID",
                )
            seen_invoice_ids.add(inv_id)
            alloc_amt = _parse_strict_positive_money(item.get("amount"), f"allocations[{idx}].amount")
            requested_allocs.append((inv_id, alloc_amt))
            alloc_sum = to_money(alloc_sum + alloc_amt)

        rebate_entries = _parse_rebate_entries(
            payload.get("rebate_entries"),
            actor_role=norm_role,
            allocation_invoice_ids=seen_invoice_ids,
        )
        rebate_by_invoice = {item["invoice_id"]: item["amount"] for item in rebate_entries}

        if to_money(alloc_sum + advance_amount) != total_amount:
            raise ValidationError(
                f"Sum of allocation amounts ({money_str(alloc_sum)}) plus advance_amount ({money_str(advance_amount)}) must exactly equal total_amount ({money_str(total_amount)}).",
                error_code="ALLOCATION_TOTAL_MISMATCH",
            )

        ordered_invoice_ids = sorted(seen_invoice_ids)

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                # Consistent snapshot for balance reads, fingerprint, and preview persistence
                cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ;")

                student = self._repo.get_student_payment_identity(cur, norm_school, norm_student)
                if student is None:
                    raise NotFoundError("Student not found for this school.", error_code="STUDENT_NOT_FOUND")
                if advance_amount > ZERO and student.status != "ACTIVE":
                    raise ValidationError(
                        f"New advance credits can only be collected for ACTIVE students (student '{student.student_code}' has status '{student.status}').",
                        error_code="ADVANCE_RECIPIENT_NOT_ACTIVE",
                    )

                current_session = self._repo.get_current_academic_session(cur, norm_school)
                current_year_id = current_session.id if current_session else None
                enrollment = self._repo.get_current_student_enrollment(cur, norm_school, norm_student)

                total_count_before, total_out_before, current_out_before, prev_out_before = (
                    self._repo.get_student_outstanding_summary(
                        cur, norm_school, norm_student, current_year_id=current_year_id
                    )
                )
                adv_summary_before = self._repo.get_student_advance_summary(cur, norm_school, norm_student)
                all_out_rows = self._repo.list_student_outstanding_invoices(
                    cur, norm_school, norm_student, limit=100, offset=0
                )

                inv_rows = (
                    self._repo.get_invoices_by_ids(cur, norm_school, ordered_invoice_ids, for_update=False)
                    if ordered_invoice_ids
                    else []
                )
                inv_by_id = {row.id: row for row in inv_rows}

                # Check existence within caller's school first, then student ownership, then financial status/cap
                for inv_id, _amt in requested_allocs:
                    if inv_id not in inv_by_id:
                        raise NotFoundError(
                            f"Invoice '{inv_id}' not found for this school.",
                            error_code="INVOICE_NOT_FOUND",
                        )

                allocation_details: list[dict[str, Any]] = []
                distinct_sessions: dict[str, dict[str, str]] = {}
                alloc_current_sum = ZERO
                alloc_previous_sum = ZERO
                alloc_by_inv_id = dict(requested_allocs)

                for inv_id, alloc_amt in requested_allocs:
                    inv = inv_by_id[inv_id]
                    if inv.student_id != norm_student:
                        raise ValidationError(
                            f"Invoice '{inv.invoice_no}' does not belong to student '{student.student_code}'.",
                            error_code="INVOICE_STUDENT_MISMATCH",
                        )
                    if inv.status in ("DRAFT", "VOID"):
                        raise ValidationError(
                            f"Invoice '{inv.invoice_no}' has status '{inv.status}' and cannot be paid.",
                            error_code="INVOICE_NOT_COLLECTIBLE",
                        )
                    remaining_before = max(ZERO, to_money(inv.total_amount - inv.paid_amount - inv.adjusted_amount))
                    if inv.status == "PAID" or remaining_before <= ZERO:
                        raise ValidationError(
                            f"Invoice '{inv.invoice_no}' is already settled with zero remaining balance.",
                            error_code="INVOICE_ALREADY_SETTLED",
                        )
                    if alloc_amt > remaining_before:
                        raise ValidationError(
                            f"Allocation {money_str(alloc_amt)} exceeds remaining balance {money_str(remaining_before)} for invoice '{inv.invoice_no}'.",
                            error_code="ALLOCATION_EXCEEDS_BALANCE",
                        )
                    rebate_amt = rebate_by_invoice.get(inv_id, ZERO)
                    if rebate_amt > remaining_before:
                        raise ValidationError(
                            f"Rebate {money_str(rebate_amt)} exceeds remaining balance {money_str(remaining_before)} for invoice '{inv.invoice_no}'.",
                            error_code="REBATE_EXCEEDS_BALANCE",
                        )
                    if alloc_amt + rebate_amt > remaining_before:
                        raise ValidationError(
                            f"Payment and rebate exceed remaining balance for invoice '{inv.invoice_no}'.",
                            error_code="ALLOCATION_AND_REBATE_EXCEED_BALANCE",
                        )

                    is_prev = bool(current_year_id is not None and inv.academic_year_id != current_year_id)
                    if is_prev:
                        alloc_previous_sum = to_money(alloc_previous_sum + alloc_amt)
                    elif current_year_id is not None and inv.academic_year_id == current_year_id:
                        alloc_current_sum = to_money(alloc_current_sum + alloc_amt)

                    distinct_sessions[inv.academic_year_id] = {
                        "id": inv.academic_year_id,
                        "year_code": inv.academic_year_code,
                        "name": inv.academic_year_name,
                    }

                    remaining_after = to_money(remaining_before - rebate_amt - alloc_amt)
                    projected_paid_after = to_money(inv.paid_amount + alloc_amt)
                    projected_status_after = "PAID" if remaining_after == ZERO else "PARTIAL"

                    allocation_details.append(
                        {
                            "invoice_id": inv.id,
                            "invoice_no": inv.invoice_no,
                            "academic_year_id": inv.academic_year_id,
                            "academic_year_code": inv.academic_year_code,
                            "academic_year_name": inv.academic_year_name,
                            "is_previous_session": is_prev,
                            "billing_period": inv.billing_period,
                            "due_date": inv.due_date.isoformat(),
                            "status_before": inv.status,
                            "projected_status_after": projected_status_after,
                            "invoice_total_amount": money_str(inv.total_amount),
                            "paid_before": money_str(inv.paid_amount),
                            "adjusted_before": money_str(inv.adjusted_amount),
                            "rebate_amount": money_str(rebate_amt),
                            "rebate_reason": next((r["reason"] for r in rebate_entries if r["invoice_id"] == inv_id), None),
                            "remaining_before": money_str(remaining_before),
                            "allocated_amount": money_str(alloc_amt),
                            "projected_paid_after": money_str(projected_paid_after),
                            "projected_remaining_after": money_str(remaining_after),
                            "initial_concession_amount": money_str(inv.discount_amount),
                            "is_estimate": True,
                        }
                    )

                remaining_outstanding_invoices: list[dict[str, Any]] = []
                for o_inv in all_out_rows:
                    rem_b = max(ZERO, to_money(o_inv.total_amount - o_inv.paid_amount - o_inv.adjusted_amount))
                    planned = alloc_by_inv_id.get(o_inv.id, ZERO)
                    rem_a = max(ZERO, to_money(rem_b - planned))
                    if rem_a > ZERO:
                        remaining_outstanding_invoices.append(
                            {
                                "invoice_id": o_inv.id,
                                "invoice_no": o_inv.invoice_no,
                                "academic_year_id": o_inv.academic_year_id,
                                "academic_year_code": o_inv.academic_year_code,
                                "remaining_before": money_str(rem_b),
                                "allocated_amount": money_str(planned),
                                "projected_remaining_after": money_str(rem_a),
                            }
                        )

                session_attribution = _build_session_attribution(distinct_sessions, current_year_id=current_year_id)
                is_mixed_session = session_attribution["is_mixed_session"]

                projected_out_after = max(ZERO, to_money(total_out_before - alloc_sum))
                projected_curr_after = max(ZERO, to_money(current_out_before - alloc_current_sum))
                projected_prev_after = max(ZERO, to_money(prev_out_before - alloc_previous_sum))
                existing_avail_adv = adv_summary_before.total_available_advance
                projected_avail_adv = to_money(existing_avail_adv + advance_amount)

                state_fingerprint = _compute_state_fingerprint(
                    school_id=norm_school,
                    student_id=norm_student,
                    current_year_id=current_year_id,
                    outstanding_invoice_count=total_count_before,
                    total_outstanding_before=total_out_before,
                    inv_rows=inv_rows,
                    advance_student_id=norm_student if advance_amount > ZERO else None,
                    advance_student_status=student.status if advance_amount > ZERO else None,
                    advance_amount=advance_amount,
                    existing_available_advance=existing_avail_adv,
                    advance_credit_count=adv_summary_before.credit_count,
                )
                preview_hash = _compute_preview_hash(
                    school_id=norm_school,
                    created_by=norm_actor,
                    created_by_role=norm_role,
                    student_id=norm_student,
                    payment_mode=mode,
                    total_amount=total_amount,
                    allocated_amount=alloc_sum,
                    advance_amount=advance_amount,
                    advance_student_id=norm_student if advance_amount > ZERO else None,
                    payer_name=payer_name,
                    instrument_ref=instrument_ref,
                    instrument_date=inst_date,
                    bank_name=bank_name,
                    other_mode_description=other_desc,
                    remarks=remarks,
                    requested_allocs=requested_allocs,
                    rebate_entries=rebate_entries,
                    inv_by_id=inv_by_id,
                    session_attribution=session_attribution,
                    state_fingerprint=state_fingerprint,
                )

                student_summary = {
                    **_build_student_summary(student, current_session, enrollment),
                    "student_status": student.status,
                }
                advance_recipient_block = (
                    {
                        "student_id": norm_student,
                        "student_code": student.student_code,
                        "admission_no": student.admission_no,
                        "student_name": student.full_name,
                        "student_status": student.status,
                        "advance_collection_eligible": student.status == "ACTIVE",
                        "advance_amount_to_create": money_str(advance_amount),
                        "existing_available_advance": money_str(existing_avail_adv),
                        "projected_available_advance": money_str(projected_avail_adv),
                    }
                    if advance_amount > ZERO
                    else None
                )

                preview_payload = {
                    "request_params": {
                        "student_id": norm_student,
                        "payment_mode": mode,
                        "total_amount": money_str(total_amount),
                        "allocated_amount": money_str(alloc_sum),
                        "advance_amount": money_str(advance_amount),
                        "advance_student_id": norm_student if advance_amount > ZERO else None,
                        "payer_name": payer_name,
                        "instrument_ref": instrument_ref,
                        "instrument_date": inst_date.isoformat() if inst_date else None,
                        "bank_name": bank_name,
                        "other_mode_description": other_desc,
                        "remarks": remarks,
                        "rebate_entries": [
                            {"invoice_id": r["invoice_id"], "amount": money_str(r["amount"]), "reason": r["reason"]}
                            for r in rebate_entries
                        ],
                    },
                    "is_estimate": True,
                    "is_advance_only": bool(alloc_sum == ZERO and advance_amount > ZERO),
                    "manual_confirmation_required": True,
                    "academic_session_attribution": session_attribution,
                    "total_outstanding_before": money_str(total_out_before),
                    "projected_outstanding_after": money_str(projected_out_after),
                    "existing_available_advance": money_str(existing_avail_adv),
                    "projected_available_advance": money_str(projected_avail_adv),
                    "allocations": allocation_details,
                    "state_fingerprint": state_fingerprint,
                }

                # Bounded opportunistic expiry cleanup without touching EXECUTED rows
                self._repo.expire_stale_previews(cur, norm_school, limit=200)

                expires_at = datetime.now(timezone.utc) + timedelta(seconds=self._preview_ttl)
                batch = self._repo.create_payment_preview_batch(
                    cur,
                    school_id=norm_school,
                    created_by=norm_actor,
                    created_by_role=norm_role,
                    primary_student_id=norm_student,
                    advance_student_id=norm_student if advance_amount > ZERO else None,
                    payment_mode=mode,
                    total_amount=total_amount,
                    allocated_amount=alloc_sum,
                    advance_amount=advance_amount,
                    preview_hash=preview_hash,
                    state_fingerprint=state_fingerprint,
                    preview_payload=preview_payload,
                    preview_expires_at=expires_at,
                )

                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=norm_school,
                    actor_user_id=norm_actor,
                    actor_user_code=actor_code,
                    actor_role=norm_role,
                    action="PAYMENT_PREVIEW_CREATED",
                    category="PAYMENTS",
                    result="SUCCESS",
                    severity="INFO",
                    entity_type="PAYMENT_PREVIEW_BATCH",
                    entity_id=batch.id,
                    entity_code=mode,
                    details={
                        "student_id": norm_student,
                        "total_amount": money_str(total_amount),
                        "allocated_amount": money_str(alloc_sum),
                        "advance_amount": money_str(advance_amount),
                        "advance_student_id": norm_student if advance_amount > ZERO else None,
                        "invoice_count": len(allocation_details),
                        "is_mixed_session": is_mixed_session,
                    },
                    ip_address=ip_address,
                    request_id=request_id,
                )

        return {
            "preview_id": batch.id,
            "preview_hash": batch.preview_hash,
            "state_fingerprint": batch.state_fingerprint,
            "expires_at": batch.preview_expires_at.astimezone(timezone.utc).isoformat(),
            "preview_ttl_seconds": self._preview_ttl,
            "status": batch.status,
            "created_by": batch.created_by,
            "created_by_role": batch.created_by_role,
            "student": student_summary,
            "payment_mode": mode,
            "is_advance_only": bool(alloc_sum == ZERO and advance_amount > ZERO),
            "reference_summary": {
                "payer_name": payer_name,
                "instrument_ref": instrument_ref,
                "instrument_date": inst_date.isoformat() if inst_date else None,
                "bank_name": bank_name,
                "other_mode_description": other_desc,
                "remarks": remarks,
            },
            "is_estimate": True,
            "balances_are_estimates": True,
            "projection_notice": "Projected balances after payment are estimates only until manual payment confirmation commits.",
            "manual_confirmation": {
                "required": True,
                "confirmed": False,
                "verification_mode": "MANUAL_STAFF_CONFIRMATION",
                "notice": (
                    "Manual payment recording only: entered references do not independently verify payment. "
                    "Authorized staff confirmation is required before recording payment."
                ),
            },
            "total_received_amount": money_str(total_amount),
            "total_payment_amount": money_str(total_amount),
            "total_allocated_amount": money_str(alloc_sum),
            "rebate_entries": [
                {"invoice_id": r["invoice_id"], "amount": money_str(r["amount"]), "reason": r["reason"]}
                for r in rebate_entries
            ],
            "total_rebate_amount": money_str(sum((r["amount"] for r in rebate_entries), ZERO)),
            "advance_amount": money_str(advance_amount),
            "advance_recipient": advance_recipient_block,
            "existing_available_advance": money_str(existing_avail_adv),
            "projected_available_advance": money_str(projected_avail_adv),
            "total_outstanding_before": money_str(total_out_before),
            "projected_outstanding_after": money_str(projected_out_after),
            "summary": {
                "is_estimate": True,
                "total_outstanding_before": money_str(total_out_before),
                "projected_outstanding_after": money_str(projected_out_after),
                "current_session_outstanding_before": money_str(current_out_before),
                "projected_current_session_outstanding_after": money_str(projected_curr_after),
                "previous_session_outstanding_before": money_str(prev_out_before),
                "projected_previous_session_outstanding_after": money_str(projected_prev_after),
                "existing_available_advance": money_str(existing_avail_adv),
                "advance_amount_to_create": money_str(advance_amount),
                "projected_available_advance": money_str(projected_avail_adv),
            },
            "academic_session_attribution": session_attribution,
            "allocations": allocation_details,
            "remaining_outstanding_invoices": remaining_outstanding_invoices,
        }

    def confirm_payment(
        self,
        *,
        school_id: str,
        payload: dict[str, Any],
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> tuple[dict[str, Any], int]:
        """Atomically execute a previously validated preview and return (response_data, http_status)."""
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = require_non_empty_str(actor_role, "actor_role", 30).upper()

        _validate_request_keys(payload, ALLOWED_COLLECT_FIELDS, "payment_confirmation")

        norm_preview_id = parse_uuid(payload.get("preview_id"), "preview_id")
        preview_hash = require_non_empty_str(payload.get("preview_hash"), "preview_hash", 64).lower()
        idem_key = require_non_empty_str(payload.get("idempotency_key"), "idempotency_key", 120)
        if _CONTROL_CHARS_RE.search(idem_key):
            raise ValidationError("Field 'idempotency_key' contains invalid control characters.")

        if payload.get("confirmed_received") is not True:
            raise ValidationError(
                "Manual payment confirmation requires 'confirmed_received' to be boolean true.",
                error_code="CONFIRMATION_REQUIRED",
            )

        request_hash = hashlib.sha256(
            json.dumps(
                {
                    "school_id": norm_school,
                    "preview_id": norm_preview_id,
                    "preview_hash": preview_hash,
                    "confirmed_received": True,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    # 1. Re-verify actor active status within caller's school inside the transaction
                    actor_info = self._repo.get_actor_display_info(cur, norm_school, norm_actor, norm_role)
                    if actor_info is None:
                        raise ForbiddenError(
                            "Authenticated actor is not active for this school.",
                            error_code="ACTOR_INACTIVE",
                        )
                    eff_actor_name, db_actor_code = actor_info
                    eff_actor_code = actor_code or db_actor_code

                    # 2. Atomic database-backed idempotency reservation / authorized replay
                    server_now = self._repo.get_server_timestamp(cur)
                    idem_row_id = self._repo.reserve_idempotency_key(
                        cur,
                        school_id=norm_school,
                        idempotency_key=idem_key,
                        request_hash=request_hash,
                        expires_at=server_now + timedelta(hours=24),
                    )
                    if idem_row_id is None:
                        existing = self._repo.get_idempotency_key(cur, norm_school, idem_key, for_update=True)
                        if existing is None:
                            raise ConflictError("Idempotency state changed concurrently; retry.", error_code="IDEMPOTENCY_CONFLICT")
                        if existing.payment_id is not None:
                            collector = self._repo.get_payment_collector(cur, norm_school, existing.payment_id)
                            if collector is None or collector != (norm_actor, norm_role):
                                raise ForbiddenError(
                                    "Idempotency key belongs to another actor; cached response access denied.",
                                    error_code="IDEMPOTENCY_ACTOR_MISMATCH",
                                )
                        if existing.request_hash != request_hash:
                            raise ConflictError(
                                "Idempotency key was already used with a different payment confirmation request.",
                                error_code="IDEMPOTENCY_CONFLICT",
                            )
                        if existing.response_status == 201 and existing.response_body is not None and existing.payment_id is not None:
                            replay_body = dict(existing.response_body)
                            replay_body["idempotent_replay"] = True
                            replay_body["replay_note"] = (
                                "Original committed payment result returned from idempotency cache; "
                                "balances reflect state at original confirmation time, not newly recalculated balances."
                            )
                            return replay_body, 200
                        raise ConflictError(
                            "Existing idempotency key cannot be replayed; generate a new idempotency_key.",
                            error_code="IDEMPOTENCY_CONFLICT",
                        )

                    # 3. Lock & revalidate persisted preview batch
                    batch = self._repo.get_preview_batch_by_id(cur, norm_school, norm_preview_id, for_update=True)
                    if batch is None:
                        raise NotFoundError("Payment preview not found for this school.", error_code="PREVIEW_NOT_FOUND")
                    if batch.created_by != norm_actor or batch.created_by_role != norm_role:
                        raise ForbiddenError(
                            "Payment preview is bound to a different authenticated creator.",
                            error_code="PREVIEW_ACTOR_MISMATCH",
                        )
                    if batch.status == "EXECUTED":
                        raise ConflictError(
                            "Payment preview has already been executed.",
                            error_code="PREVIEW_ALREADY_EXECUTED",
                        )
                    if batch.status != "PREVIEWED":
                        raise ConflictError(
                            f"Payment preview cannot be executed (status: {batch.status}).",
                            error_code="PREVIEW_EXPIRED" if batch.status == "EXPIRED" else "PREVIEW_NOT_EXECUTABLE",
                        )
                    if batch.preview_expires_at < server_now:
                        raise ConflictError(
                            "Payment preview has expired; please generate a new preview.",
                            error_code="PREVIEW_EXPIRED",
                        )
                    if batch.preview_hash.lower() != preview_hash:
                        raise ConflictError(
                            "Preview hash does not match the stored preview batch.",
                            error_code="PREVIEW_HASH_MISMATCH",
                        )
                    if batch.payment_mode == "ADVANCE_UTILIZATION":
                        raise ValidationError(
                            "Advance utilization previews must be confirmed via POST /api/erp/payments/advances/utilize.",
                            error_code="INVALID_PREVIEW_PAYLOAD",
                        )

                    if batch.is_family_payment:
                        return self._confirm_family_payment(
                            cur,
                            batch=batch,
                            norm_school=norm_school,
                            norm_actor=norm_actor,
                            norm_role=norm_role,
                            eff_actor_name=eff_actor_name,
                            eff_actor_code=eff_actor_code,
                            norm_preview_id=norm_preview_id,
                            idem_key=idem_key,
                            idem_row_id=idem_row_id,
                            ip_address=ip_address,
                            request_id=request_id,
                        )
                    if not batch.primary_student_id:
                        raise ValidationError("Preview is missing primary_student_id.")
                    if to_money(batch.allocated_amount + batch.advance_amount) != batch.total_amount:
                        raise ValidationError("Invalid preview split for single-student payment confirmation.")

                    req_p = batch.preview_payload.get("request_params")
                    stored_allocs = batch.preview_payload.get("allocations")
                    if not isinstance(req_p, dict) or not isinstance(stored_allocs, list):
                        raise ValidationError("Stored preview payload is malformed.", error_code="INVALID_PREVIEW_PAYLOAD")

                    norm_student = parse_uuid(req_p.get("student_id"), "student_id")
                    if norm_student != batch.primary_student_id:
                        raise ValidationError("Preview student binding mismatch.", error_code="INVALID_PREVIEW_PAYLOAD")

                    advance_amount = batch.advance_amount
                    allocated_amount = batch.allocated_amount
                    adv_student_id = batch.advance_student_id
                    if advance_amount > ZERO:
                        req_adv = _parse_strict_non_negative_money(req_p.get("advance_amount"), "advance_amount")
                        req_adv_stu = parse_uuid(req_p.get("advance_student_id"), "advance_student_id")
                        if req_adv != advance_amount or adv_student_id != norm_student or req_adv_stu != norm_student:
                            raise ValidationError("Preview advance binding mismatch.", error_code="INVALID_PREVIEW_PAYLOAD")
                    else:
                        if adv_student_id is not None:
                            raise ValidationError("Preview advance student mismatch.", error_code="INVALID_PREVIEW_PAYLOAD")
                        if not stored_allocs:
                            raise ValidationError("Stored preview payload is malformed or empty.", error_code="INVALID_PREVIEW_PAYLOAD")

                    mode, instrument_ref, inst_date, bank_name, other_desc = _validate_manual_mode_and_references(req_p)
                    payer_name_opt = _clean_optional_text(req_p.get("payer_name"), "payer_name", max_length=120)
                    remarks = _clean_optional_text(req_p.get("remarks"), "remarks", max_length=500)
                    total_amount = _parse_strict_positive_money(req_p.get("total_amount"), "total_amount")
                    if total_amount != batch.total_amount:
                        raise ValidationError("Stored preview total mismatch.", error_code="INVALID_PREVIEW_PAYLOAD")

                    if len(stored_allocs) > self._max_allocations:
                        raise ValidationError("Stored preview exceeds maximum allocation limit.", error_code="TOO_MANY_ALLOCATIONS")

                    requested_allocs: list[tuple[str, Decimal]] = []
                    seen_ids: set[str] = set()
                    alloc_sum = ZERO
                    for item in stored_allocs:
                        inv_id = parse_uuid(item.get("invoice_id"), "invoice_id")
                        if inv_id in seen_ids:
                            raise ValidationError("Duplicate invoice_id in persisted preview.", error_code="DUPLICATE_INVOICE_ID")
                        seen_ids.add(inv_id)
                        alloc_amt = _parse_strict_positive_money(item.get("allocated_amount"), "allocated_amount")
                        requested_allocs.append((inv_id, alloc_amt))
                        alloc_sum = to_money(alloc_sum + alloc_amt)

                    if alloc_sum != allocated_amount or to_money(alloc_sum + advance_amount) != total_amount:
                        raise ValidationError("Persisted allocation sum mismatch.", error_code="ALLOCATION_TOTAL_MISMATCH")

                    # 4. Lock target student row FIRST (serializes running ledger balance + advance state), then invoices
                    self._repo.lock_students_for_update(cur, norm_school, [norm_student])

                    student = self._repo.get_student_payment_identity(cur, norm_school, norm_student)
                    if student is None:
                        raise NotFoundError("Student not found for this school.", error_code="STUDENT_NOT_FOUND")
                    if advance_amount > ZERO and student.status != "ACTIVE":
                        raise ConflictError(
                            f"Student '{student.student_code}' is no longer ACTIVE since preview; please preview again.",
                            error_code="STALE_PAYMENT_PREVIEW",
                        )

                    ordered_ids = sorted(seen_ids)
                    inv_rows = (
                        self._repo.get_invoices_by_ids(cur, norm_school, ordered_ids, for_update=True)
                        if ordered_ids
                        else []
                    )
                    inv_by_id = {row.id: row for row in inv_rows}

                    for inv_id, _ in requested_allocs:
                        if inv_id not in inv_by_id:
                            raise NotFoundError(f"Invoice '{inv_id}' not found for this school.", error_code="INVOICE_NOT_FOUND")

                    current_session = self._repo.get_current_academic_session(cur, norm_school)
                    current_year_id = current_session.id if current_session else None
                    enrollment = self._repo.get_current_student_enrollment(cur, norm_school, norm_student)

                    total_count_before, total_out_before, _, _ = self._repo.get_student_outstanding_summary(
                        cur, norm_school, norm_student, current_year_id=current_year_id
                    )
                    adv_summary_before = self._repo.get_student_advance_summary(cur, norm_school, norm_student)

                    # 5. Authoritative recalculation & live fingerprint check
                    distinct_sessions: dict[str, dict[str, str]] = {}
                    for inv_id, alloc_amt in requested_allocs:
                        inv = inv_by_id[inv_id]
                        if inv.student_id != norm_student:
                            raise ValidationError(
                                f"Invoice '{inv.invoice_no}' does not belong to student '{student.student_code}'.",
                                error_code="INVOICE_STUDENT_MISMATCH",
                            )
                        if inv.status in ("DRAFT", "VOID", "PAID"):
                            raise ConflictError(
                                f"Invoice '{inv.invoice_no}' is in non-collectible status '{inv.status}'.",
                                error_code="STALE_PAYMENT_PREVIEW",
                            )
                        rem_before = max(ZERO, to_money(inv.total_amount - inv.paid_amount - inv.adjusted_amount))
                        if rem_before <= ZERO or alloc_amt > rem_before:
                            raise ConflictError(
                                f"Remaining balance on invoice '{inv.invoice_no}' changed ({money_str(rem_before)}).",
                                error_code="STALE_PAYMENT_PREVIEW",
                            )
                        distinct_sessions[inv.academic_year_id] = {
                            "id": inv.academic_year_id,
                            "year_code": inv.academic_year_code,
                            "name": inv.academic_year_name,
                        }

                    rebate_entries = _parse_rebate_entries(
                        req_p.get("rebate_entries") or None,
                        actor_role=norm_role,
                        allocation_invoice_ids=seen_ids,
                    )
                    rebate_by_invoice = {entry["invoice_id"]: entry["amount"] for entry in rebate_entries}
                    for inv_id, _alloc_amt in requested_allocs:
                        inv = inv_by_id[inv_id]
                        rebate_amt = rebate_by_invoice.get(inv_id, ZERO)
                        live_remaining = max(ZERO, to_money(inv.total_amount - inv.paid_amount - inv.adjusted_amount))
                        if rebate_amt > live_remaining or rebate_amt + _alloc_amt > live_remaining:
                            raise ConflictError(
                                f"Rebate and payment exceed current balance for invoice '{inv.invoice_no}'.",
                                error_code="STALE_PAYMENT_PREVIEW",
                            )

                    session_attr = _build_session_attribution(distinct_sessions, current_year_id=current_year_id)
                    live_fingerprint = _compute_state_fingerprint(
                        school_id=norm_school,
                        student_id=norm_student,
                        current_year_id=current_year_id,
                        outstanding_invoice_count=total_count_before,
                        total_outstanding_before=total_out_before,
                        inv_rows=inv_rows,
                        advance_student_id=norm_student if advance_amount > ZERO else None,
                        advance_student_status=student.status if advance_amount > ZERO else None,
                        advance_amount=advance_amount,
                        existing_available_advance=adv_summary_before.total_available_advance,
                        advance_credit_count=adv_summary_before.credit_count,
                    )
                    if live_fingerprint != batch.state_fingerprint:
                        raise ConflictError(
                            "Student advance or invoice financial state changed since preview; please preview again.",
                            error_code="STALE_PAYMENT_PREVIEW",
                        )

                    recomputed_hash = _compute_preview_hash(
                        school_id=norm_school,
                        created_by=batch.created_by,
                        created_by_role=batch.created_by_role,
                        student_id=norm_student,
                        payment_mode=mode,
                        total_amount=total_amount,
                        allocated_amount=allocated_amount,
                        advance_amount=advance_amount,
                        advance_student_id=norm_student if advance_amount > ZERO else None,
                        payer_name=payer_name_opt,
                        instrument_ref=instrument_ref,
                        instrument_date=inst_date,
                        bank_name=bank_name,
                        other_mode_description=other_desc,
                        remarks=remarks,
                        requested_allocs=requested_allocs,
                        rebate_entries=rebate_entries,
                        inv_by_id=inv_by_id,
                        session_attribution=session_attr,
                        state_fingerprint=live_fingerprint,
                    )
                    if recomputed_hash != batch.preview_hash.lower():
                        raise ConflictError(
                            "Persisted preview payload integrity verification failed.",
                            error_code="PREVIEW_HASH_MISMATCH",
                        )

                    ledger_adv_year_id: str | None = None
                    credit_origin_year_id: str | None = None
                    if advance_amount > ZERO:
                        credit_origin_year_id = (
                            enrollment.academic_year_id if enrollment else current_year_id
                        )
                        ledger_adv_year_id = (
                            current_year_id
                            or (enrollment.academic_year_id if enrollment else None)
                            or (inv_rows[0].academic_year_id if inv_rows else None)
                            or self._repo.get_fallback_school_academic_year_id(cur, norm_school)
                        )
                        if ledger_adv_year_id is None:
                            raise ConflictError(
                                "School has no configured academic year for financial ledger posting.",
                                error_code="ACADEMIC_YEAR_REQUIRED",
                            )

                    prior_rebates = self._repo.list_applied_rebate_summaries(cur, norm_school, ordered_ids)
                    rebate_by_invoice = {entry["invoice_id"]: entry for entry in rebate_entries}
                    applied_rebates = self._apply_preview_rebates(
                        cur,
                        school_id=norm_school,
                        actor_id=norm_actor,
                        actor_role=norm_role,
                        actor_code=eff_actor_code,
                        actor_name=eff_actor_name,
                        preview_id=norm_preview_id,
                        rebate_entries=rebate_entries,
                        invoice_by_id=inv_by_id,
                        students_by_id={norm_student: student},
                        ip_address=ip_address,
                        request_id=request_id,
                    )

                    # 6. Generate PAYMENT business ID
                    pay_id_res = self._id_gen.next_id(cur, norm_school, "PAYMENT", require_active_school=True)

                    # 7. Insert COMPLETED payment record (academic_year_id = NULL on advance-only or mixed sessions)
                    payment_remarks = remarks
                    if mode == "OTHER" and other_desc:
                        payment_remarks = f"[Mode: {other_desc}] {remarks}" if remarks else f"[Mode: {other_desc}]"
                    payment_id, paid_at = self._repo.create_payment_record(
                        cur,
                        school_id=norm_school,
                        payment_no=pay_id_res.business_id,
                        primary_student_id=norm_student,
                        advance_student_id=adv_student_id,
                        academic_year_id=session_attr["academic_year_id"],
                        total_amount=total_amount,
                        allocated_amount=allocated_amount,
                        advance_amount=advance_amount,
                        payment_mode=mode,
                        instrument_ref=instrument_ref,
                        instrument_date=inst_date,
                        bank_name=bank_name,
                        idempotency_key=idem_key,
                        collected_by=norm_actor,
                        collected_by_role=norm_role,
                        remarks=payment_remarks,
                    )

                    # 8. Insert append-only payment allocations (if any)
                    if requested_allocs:
                        self._repo.insert_payment_allocations(
                            cur,
                            school_id=norm_school,
                            payment_id=payment_id,
                            student_id=norm_student,
                            allocations=requested_allocs,
                        )

                    # 9 & 10. Append student_fee_ledger CREDIT entries & update invoice balances
                    running_bal = self._repo.get_latest_student_ledger_balance(cur, norm_school, norm_student)
                    confirmed_allocs: list[dict[str, Any]] = []
                    updated_invoices: list[dict[str, Any]] = []
                    ledger_offset_by_student: dict[str, int] = {}

                    for idx, (inv_id, alloc_amt) in enumerate(requested_allocs):
                        inv = inv_by_id[inv_id]
                        rebate_info = applied_rebates.get(inv_id)
                        rebate_amt = Decimal(rebate_info["amount"]) if rebate_info else ZERO
                        rem_before_rebate = max(ZERO, to_money(inv.total_amount - inv.paid_amount - inv.adjusted_amount))
                        if alloc_amt + rebate_amt > rem_before_rebate:
                            raise ConflictError("Locked invoice balance no longer covers the payment and rebate.", error_code="STALE_PAYMENT_PREVIEW")
                        new_paid = to_money(inv.paid_amount + alloc_amt)
                        adjusted_after_rebate = to_money(inv.adjusted_amount + rebate_amt)
                        new_rem = to_money(inv.total_amount - new_paid - adjusted_after_rebate)
                        if new_rem < ZERO:
                            raise ConflictError("Combined payment and rebate would create a negative invoice due.", error_code="STALE_PAYMENT_PREVIEW")
                        new_status = "PAID" if new_rem == ZERO else "PARTIAL"
                        is_prev = bool(current_year_id is not None and inv.academic_year_id != current_year_id)

                        running_bal = to_money(running_bal - alloc_amt)
                        self._repo.append_payment_ledger_entry(
                            cur,
                            school_id=norm_school,
                            student_id=norm_student,
                            academic_year_id=inv.academic_year_id,
                            amount=alloc_amt,
                            balance_after=running_bal,
                            payment_id=payment_id,
                            payment_no=pay_id_res.business_id,
                            description=f"Payment {pay_id_res.business_id} ({mode}) applied to invoice {inv.invoice_no}",
                            posted_by=norm_actor,
                            posted_at=paid_at + timedelta(microseconds=1000 + idx),
                        )
                        ledger_offset_by_student[norm_student] = ledger_offset_by_student.get(norm_student, 0) + 1

                        if rebate_amt == ZERO:
                            self._repo.update_invoice_payment_balance(
                                cur,
                                school_id=norm_school,
                                invoice_id=inv_id,
                                new_paid_amount=new_paid,
                                new_status=new_status,
                            )
                        else:
                            cur.execute(
                                "UPDATE fee_invoices SET paid_amount = %s, adjusted_amount = %s, status = %s WHERE school_id = %s AND id = %s;",
                                (new_paid, adjusted_after_rebate, new_status, norm_school, inv_id),
                            )

                        confirmed_allocs.append(
                            {
                                "invoice_id": inv.id,
                                "invoice_no": inv.invoice_no,
                                "student_id": norm_student,
                                "student_code": student.student_code,
                                "student_name": student.full_name,
                                "academic_year_id": inv.academic_year_id,
                                "academic_year_code": inv.academic_year_code,
                                "academic_year_name": inv.academic_year_name,
                                "is_previous_session": is_prev,
                                "billing_period": inv.billing_period,
                                "due_date": inv.due_date.isoformat(),
                                "invoice_total_amount": money_str(inv.total_amount),
                                "initial_concession_amount": money_str(inv.discount_amount),
                                "previous_rebates_amount": money_str(prior_rebates.get(inv_id, {}).get("amount", ZERO)),
                                "current_rebate_amount": money_str(rebate_amt),
                                "current_rebate_reason": rebate_info.get("reason") if rebate_info else None,
                                "total_concession_and_rebates": money_str(inv.discount_amount + prior_rebates.get(inv_id, {}).get("amount", ZERO) + rebate_amt),
                                "net_fee_amount": money_str(inv.total_amount - prior_rebates.get(inv_id, {}).get("amount", ZERO) - rebate_amt),
                                "paid_before": money_str(inv.paid_amount),
                                "adjusted_amount": money_str(adjusted_after_rebate),
                                "remaining_before": money_str(rem_before_rebate),
                                "remaining_before_current_rebate": money_str(rem_before_rebate),
                                "allocated_amount": money_str(alloc_amt),
                                "paid_after": money_str(new_paid),
                                "remaining_after": money_str(new_rem),
                                "total_paid_after": money_str(new_paid),
                                "previously_paid_amount": money_str(inv.paid_amount),
                                "previous_rebate_entries": prior_rebates.get(inv_id, {}).get("entries", []),
                                "current_rebate_snapshot": rebate_info,
                                "current_received_amount": money_str(alloc_amt),
                                "status_before": inv.status,
                                "status_after": new_status,
                            }
                        )
                        updated_invoices.append(
                            {
                                "invoice_id": inv.id,
                                "invoice_no": inv.invoice_no,
                                "academic_year_id": inv.academic_year_id,
                                "academic_year_code": inv.academic_year_code,
                                "total_amount": money_str(inv.total_amount),
                                "initial_concession_amount": money_str(inv.discount_amount),
                                "previous_rebates_amount": money_str(prior_rebates.get(inv_id, {}).get("amount", ZERO)),
                                "current_rebate_amount": money_str(rebate_amt),
                                "total_concession_and_rebates": money_str(inv.discount_amount + prior_rebates.get(inv_id, {}).get("amount", ZERO) + rebate_amt),
                                "net_fee_amount": money_str(inv.total_amount - prior_rebates.get(inv_id, {}).get("amount", ZERO) - rebate_amt),
                                "paid_amount": money_str(new_paid),
                                "adjusted_amount": money_str(adjusted_after_rebate),
                                "remaining_amount": money_str(new_rem),
                                "status": new_status,
                            }
                        )

                    # 10b. Create single student_advance_credits record & ADVANCE_CREDIT ledger entry if advance_amount > 0
                    advance_credit_block: dict[str, Any] | None = None
                    advance_student_block: dict[str, Any] | None = None
                    if advance_amount > ZERO and ledger_adv_year_id is not None:
                        credit_id, credit_created_at = self._repo.create_advance_credit_record(
                            cur,
                            school_id=norm_school,
                            student_id=norm_student,
                            source_payment_id=payment_id,
                            academic_year_id=credit_origin_year_id,
                            original_amount=advance_amount,
                            created_by=norm_actor,
                        )
                        running_bal = to_money(running_bal - advance_amount)
                        self._repo.append_advance_credit_ledger_entry(
                            cur,
                            school_id=norm_school,
                            student_id=norm_student,
                            academic_year_id=ledger_adv_year_id,
                            amount=advance_amount,
                            balance_after=running_bal,
                            credit_id=credit_id,
                            payment_no=pay_id_res.business_id,
                            description=f"Advance credit created from payment {pay_id_res.business_id} ({mode})",
                            posted_by=norm_actor,
                            posted_at=paid_at + timedelta(microseconds=len(requested_allocs)),
                        )
                        advance_credit_block = {
                            "credit_id": credit_id,
                            "student_id": norm_student,
                            "source_payment_id": payment_id,
                            "payment_no": pay_id_res.business_id,
                            "original_amount": money_str(advance_amount),
                            "utilized_amount": "0.00",
                            "refunded_amount": "0.00",
                            "reversed_amount": "0.00",
                            "available_amount": money_str(advance_amount),
                            "status": "AVAILABLE",
                            "created_at": credit_created_at.astimezone(timezone.utc).isoformat(),
                        }
                        advance_student_block = {
                            "student_id": norm_student,
                            "student_code": student.student_code,
                            "admission_no": student.admission_no,
                            "student_name": student.full_name,
                            "student_status": student.status,
                        }

                    # 11 & 12. Generate RECEIPT ID & insert immutable receipt record
                    rcp_id_res = self._id_gen.next_id(cur, norm_school, "RECEIPT", require_active_school=True)
                    branding_snapshot = self._branding_svc.build_invoice_snapshot_in_cursor(cur, norm_school)
                    eff_payer_name = (payer_name_opt or student.full_name)[:150]
                    student_summary = {
                        **_build_student_summary(student, current_session, enrollment),
                        "student_status": student.status,
                    }
                    confirmed_at_iso = paid_at.astimezone(timezone.utc).isoformat()
                    ref_summary = {
                        "payer_name": payer_name_opt,
                        "instrument_ref": instrument_ref,
                        "instrument_date": inst_date.isoformat() if inst_date else None,
                        "bank_name": bank_name,
                        "other_mode_description": other_desc,
                        "remarks": remarks,
                    }
                    collector_summary = {
                        "actor_id": norm_actor,
                        "actor_code": eff_actor_code,
                        "actor_name": eff_actor_name,
                        "actor_role": norm_role,
                    }
                    payment_snapshot = {
                        "school": {
                            "school_id": branding_snapshot["school_id"],
                            "school_code": branding_snapshot["school_code"],
                            "school_name": branding_snapshot["school_name"],
                            "branding_version": branding_snapshot["branding"]["branding_version"],
                        },
                        "student": student_summary,
                        "payer_name": eff_payer_name,
                        "payment_id": payment_id,
                        "payment_no": pay_id_res.business_id,
                        "receipt_no": rcp_id_res.business_id,
                        "is_advance_only": bool(allocated_amount == ZERO and advance_amount > ZERO),
                        "academic_session_attribution": session_attr,
                        "received_amount": money_str(total_amount),
                        "allocated_amount": money_str(allocated_amount),
                        "advance_amount": money_str(advance_amount),
                        "advance_student": advance_student_block,
                        "advance_credit": advance_credit_block,
                        "payment_mode": mode,
                        "reference_summary": ref_summary,
                        "collected_by": collector_summary,
                        "confirmed_at": confirmed_at_iso,
                        "manual_verification_declaration": _MANUAL_VERIFICATION_DECLARATION,
                        "rebate_entries": [applied_rebates[inv_id] for inv_id in sorted(applied_rebates)],
                        "total_rebate_amount": money_str(sum((Decimal(r["amount"]) for r in applied_rebates.values()), ZERO)),
                        "total_actual_received_amount": money_str(total_amount),
                        "allocations": confirmed_allocs,
                    }
                    receipt_id = self._repo.create_receipt_record(
                        cur,
                        school_id=norm_school,
                        receipt_no=rcp_id_res.business_id,
                        payment_id=payment_id,
                        payer_name=eff_payer_name,
                        total_amount=total_amount,
                        allocation_snapshot=confirmed_allocs,
                        branding_snapshot=branding_snapshot,
                        payment_snapshot=payment_snapshot,
                        issued_by=norm_actor,
                        issued_at=paid_at,
                    )

                    # 13. Immutable audit logs
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=eff_actor_code,
                        actor_role=norm_role,
                        action="PAYMENT_COLLECTED",
                        category="PAYMENTS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="PAYMENT",
                        entity_id=payment_id,
                        entity_code=pay_id_res.business_id,
                        details={
                            "preview_id": norm_preview_id,
                            "receipt_id": receipt_id,
                            "receipt_no": rcp_id_res.business_id,
                            "student_id": norm_student,
                            "payment_mode": mode,
                            "total_amount": money_str(total_amount),
                            "allocated_amount": money_str(allocated_amount),
                            "advance_amount": money_str(advance_amount),
                            "advance_student_id": adv_student_id,
                            "advance_credit_id": advance_credit_block["credit_id"] if advance_credit_block else None,
                            "academic_year_id": session_attr["academic_year_id"],
                            "is_mixed_session": session_attr["is_mixed_session"],
                        },
                        ip_address=ip_address,
                        request_id=request_id,
                    )
                    if advance_credit_block is not None:
                        self._audit_repo.insert_erp_audit(
                            cur,
                            school_id=norm_school,
                            actor_user_id=norm_actor,
                            actor_user_code=eff_actor_code,
                            actor_role=norm_role,
                            action="ADVANCE_CREDIT_CREATED",
                            category="PAYMENTS",
                            result="SUCCESS",
                            severity="INFO",
                            entity_type="STUDENT_ADVANCE_CREDIT",
                            entity_id=advance_credit_block["credit_id"],
                            entity_code=pay_id_res.business_id,
                            details={
                                "student_id": norm_student,
                                "source_payment_id": payment_id,
                                "original_amount": money_str(advance_amount),
                            },
                            ip_address=ip_address,
                            request_id=request_id,
                        )
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=eff_actor_code,
                        actor_role=norm_role,
                        action="RECEIPT_ISSUED",
                        category="PAYMENTS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="RECEIPT",
                        entity_id=receipt_id,
                        entity_code=rcp_id_res.business_id,
                        details={
                            "payment_id": payment_id,
                            "payment_no": pay_id_res.business_id,
                            "student_id": norm_student,
                            "total_amount": money_str(total_amount),
                            "advance_amount": money_str(advance_amount),
                        },
                        ip_address=ip_address,
                        request_id=request_id,
                    )

                    # 14. Mark preview EXECUTED
                    self._repo.mark_preview_executed(
                        cur,
                        school_id=norm_school,
                        preview_id=norm_preview_id,
                        idempotency_key=idem_key,
                        payment_id=payment_id,
                        executed_at=paid_at,
                    )

                    # 15. Recompute live student outstanding & advance balances & persist idempotency response
                    _, total_out_after, curr_out_after, prev_out_after = self._repo.get_student_outstanding_summary(
                        cur, norm_school, norm_student, current_year_id=current_year_id
                    )
                    adv_summary_after = self._repo.get_student_advance_summary(cur, norm_school, norm_student)

                    response_payload = {
                        "payment_id": payment_id,
                        "payment_no": pay_id_res.business_id,
                        "receipt_id": receipt_id,
                        "receipt_no": rcp_id_res.business_id,
                        "status": "COMPLETED",
                        "is_advance_only": bool(allocated_amount == ZERO and advance_amount > ZERO),
                        "payment_mode": mode,
                        "total_received_amount": money_str(total_amount),
                        "allocated_amount": money_str(allocated_amount),
                        "advance_amount": money_str(advance_amount),
                        "student": student_summary,
                        "advance_student": advance_student_block,
                        "advance_credit": advance_credit_block,
                        "payer_name": eff_payer_name,
                        "reference_summary": ref_summary,
                        "allocations": confirmed_allocs,
                        "updated_invoices": updated_invoices,
                        "updated_student_outstanding": {
                            "total_outstanding": money_str(total_out_after),
                            "current_session_outstanding": money_str(curr_out_after),
                            "previous_session_outstanding": money_str(prev_out_after),
                        },
                        "updated_student_advance": {
                            "student_id": norm_student,
                            "credit_count": adv_summary_after.credit_count,
                            "total_original_amount": money_str(adv_summary_after.total_original_amount),
                            "total_available_advance": money_str(adv_summary_after.total_available_advance),
                        },
                        "academic_session_attribution": session_attr,
                        "confirmed_at": confirmed_at_iso,
                        "confirmed_by": collector_summary,
                        "manual_verification_notice": _MANUAL_VERIFICATION_DECLARATION,
                        "preview_id": norm_preview_id,
                        "idempotency_key": idem_key,
                        "idempotent_replay": False,
                    }

                    self._repo.complete_idempotency_key(
                        cur,
                        school_id=norm_school,
                        idempotency_row_id=idem_row_id,
                        payment_id=payment_id,
                        response_status=201,
                        response_body=response_payload,
                    )

            # 16. Return only after COMMIT (including deferred constraint triggers) succeeds
            return response_payload, 201
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

    def _parse_history_filters(
        self,
        *,
        norm_role: str,
        norm_actor: str,
        filters: dict[str, Any] | None,
        allow_cashier_filter: bool = True,
    ) -> dict[str, Any]:
        raw = filters or {}
        cashier_actor_id = norm_actor if norm_role == "CASHIER" else None

        raw_cashier = _clean_optional_filter_str(raw.get("cashier_id"), "cashier_id", max_length=64)
        filter_cashier_id: str | None = None
        if raw_cashier is not None:
            if norm_role == "CASHIER" or not allow_cashier_filter:
                raise ForbiddenError(
                    "Filtering by cashier_id is restricted to School Administrators.",
                    error_code="INSUFFICIENT_PERMISSION",
                )
            filter_cashier_id = parse_uuid(raw_cashier, "cashier_id")

        raw_status = _clean_optional_filter_str(raw.get("status"), "status", max_length=30)
        raw_pstatus = _clean_optional_filter_str(raw.get("payment_status"), "payment_status", max_length=30)
        if raw_status and raw_pstatus and raw_status.upper() != raw_pstatus.upper():
            raise ValidationError("Conflicting 'status' and 'payment_status' filter values.")
        eff_status = (raw_status or raw_pstatus)
        if eff_status is not None:
            eff_status = eff_status.upper()
            if eff_status not in ALL_PAYMENT_STATUSES:
                raise ValidationError(
                    f"Unsupported payment status '{eff_status}'.",
                    error_code="INVALID_PAYMENT_STATUS",
                )

        raw_mode = _clean_optional_filter_str(raw.get("payment_mode"), "payment_mode", max_length=30)
        eff_mode: str | None = None
        if raw_mode is not None:
            eff_mode = raw_mode.upper()
            if eff_mode not in ALL_HISTORICAL_PAYMENT_MODES:
                raise ValidationError(
                    f"Unsupported payment_mode '{eff_mode}'.",
                    error_code="INVALID_PAYMENT_MODE",
                )

        raw_sid = _clean_optional_filter_str(raw.get("student_id"), "student_id", max_length=64)
        raw_ay = _clean_optional_filter_str(raw.get("academic_year_id"), "academic_year_id", max_length=64)
        raw_from = _clean_optional_filter_str(raw.get("from_date"), "from_date", max_length=20)
        raw_to = _clean_optional_filter_str(raw.get("to_date"), "to_date", max_length=20)

        from_dt = parse_iso_date(raw_from, "from_date") if raw_from is not None else None
        to_dt = parse_iso_date(raw_to, "to_date") if raw_to is not None else None
        if from_dt and to_dt and from_dt > to_dt:
            raise ValidationError(
                "Filter 'from_date' must be on or before 'to_date'.",
                error_code="INVALID_DATE_RANGE",
            )

        return {
            "cashier_actor_id": cashier_actor_id,
            "filter_cashier_id": filter_cashier_id,
            "payment_no": _clean_optional_filter_str(raw.get("payment_no"), "payment_no", max_length=60),
            "receipt_no": _clean_optional_filter_str(raw.get("receipt_no"), "receipt_no", max_length=60),
            "student_id": parse_uuid(raw_sid, "student_id") if raw_sid is not None else None,
            "student_code": _clean_optional_filter_str(raw.get("student_code"), "student_code", max_length=60),
            "admission_no": _clean_optional_filter_str(raw.get("admission_no"), "admission_no", max_length=60),
            "payment_mode": eff_mode,
            "payment_status": eff_status,
            "academic_year_id": parse_uuid(raw_ay, "academic_year_id") if raw_ay is not None else None,
            "from_date": from_dt,
            "to_date": to_dt,
        }

    def list_payments(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        filters: dict[str, Any] | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Return paginated school/actor-scoped payment history without N+1 queries."""
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = require_non_empty_str(actor_role, "actor_role", 30).upper()
        safe_limit = parse_positive_int(limit, "limit", minimum=1, maximum=100)
        safe_offset = parse_positive_int(offset, "offset", minimum=0, maximum=100000)

        parsed = self._parse_history_filters(norm_role=norm_role, norm_actor=norm_actor, filters=filters)

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                total_count = self._repo.count_payments(cur, school_id=norm_school, **parsed)
                rows = self._repo.list_payments(
                    cur, school_id=norm_school, limit=safe_limit, offset=safe_offset, **parsed
                )
                meta_rows = self._repo.get_allocation_metadata_for_payments(
                    cur, school_id=norm_school, payment_ids=[r.id for r in rows]
                )

        meta_by_payment: dict[str, list[PaymentAllocationMetaRow]] = {}
        for m in meta_rows:
            meta_by_payment.setdefault(m.payment_id, []).append(m)

        serialized = [
            _serialize_payment_record(r, meta_by_payment.get(r.id, []))
            for r in rows
        ]
        return {
            "scope": "OWN_COLLECTIONS_ONLY" if norm_role == "CASHIER" else "SCHOOL_WIDE",
            "payments": serialized,
            "pagination": {
                "limit": safe_limit,
                "offset": safe_offset,
                "total_count": total_count,
                "returned_count": len(serialized),
                "has_more": (safe_offset + len(serialized)) < total_count,
            },
        }

    def get_payment_detail(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        payment_id: str,
    ) -> dict[str, Any]:
        """Fetch detailed payment header, receipt summary & allocation breakdown for authorized actor."""
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = require_non_empty_str(actor_role, "actor_role", 30).upper()
        norm_payment = parse_uuid(payment_id, "payment_id")
        cashier_actor_id = norm_actor if norm_role == "CASHIER" else None

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                row = self._repo.get_payment_detail(
                    cur,
                    school_id=norm_school,
                    payment_id=norm_payment,
                    cashier_actor_id=cashier_actor_id,
                )
                if row is None:
                    raise NotFoundError("Payment record not found.", error_code="PAYMENT_NOT_FOUND")
                meta_rows = self._repo.get_allocation_metadata_for_payments(
                    cur, school_id=norm_school, payment_ids=[norm_payment]
                )
                alloc_rows = self._repo.list_payment_allocations(
                    cur, school_id=norm_school, payment_id=norm_payment, limit=100, offset=0
                )

        data = _serialize_payment_record(row, meta_rows)
        data["allocations"] = [_serialize_allocation_detail(a) for a in alloc_rows]
        return data

    def get_payment_allocations(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        payment_id: str,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Fetch paginated invoice allocations for a payment distinguishing immutable vs live balances."""
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = require_non_empty_str(actor_role, "actor_role", 30).upper()
        norm_payment = parse_uuid(payment_id, "payment_id")
        safe_limit = parse_positive_int(limit, "limit", minimum=1, maximum=100)
        safe_offset = parse_positive_int(offset, "offset", minimum=0, maximum=100000)
        cashier_actor_id = norm_actor if norm_role == "CASHIER" else None

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                row = self._repo.get_payment_detail(
                    cur,
                    school_id=norm_school,
                    payment_id=norm_payment,
                    cashier_actor_id=cashier_actor_id,
                )
                if row is None:
                    raise NotFoundError("Payment record not found.", error_code="PAYMENT_NOT_FOUND")
                total_count = self._repo.count_payment_allocations(
                    cur, school_id=norm_school, payment_id=norm_payment
                )
                alloc_rows = self._repo.list_payment_allocations(
                    cur, school_id=norm_school, payment_id=norm_payment, limit=safe_limit, offset=safe_offset
                )

        serialized = [_serialize_allocation_detail(a) for a in alloc_rows]
        return {
            "payment": {
                "payment_id": row.id,
                "payment_no": row.payment_no,
                "status": row.status,
                "payment_mode": row.payment_mode,
                "total_received_amount": money_str(row.total_amount),
                "allocated_amount": money_str(row.allocated_amount),
                "advance_amount": money_str(row.advance_amount),
                "advance_student_id": row.advance_student_id,
                "paid_at": row.paid_at.astimezone(timezone.utc).isoformat(),
                "receipt_id": row.receipt_id,
                "receipt_no": row.receipt_no,
                "receipt_status": row.receipt_status,
            },
            "allocations": serialized,
            "pagination": {
                "limit": safe_limit,
                "offset": safe_offset,
                "total_count": total_count,
                "returned_count": len(serialized),
                "has_more": (safe_offset + len(serialized)) < total_count,
            },
        }

    def get_student_payment_history(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        student_id: str,
        filters: dict[str, Any] | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Fetch student outstanding summary plus actor-isolated payment collection history."""
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = require_non_empty_str(actor_role, "actor_role", 30).upper()
        norm_student = parse_uuid(student_id, "student_id")
        safe_limit = parse_positive_int(limit, "limit", minimum=1, maximum=100)
        safe_offset = parse_positive_int(offset, "offset", minimum=0, maximum=100000)

        sanitized_filters = dict(filters or {})
        raw_sid = _clean_optional_filter_str(sanitized_filters.get("student_id"), "student_id", max_length=64)
        if raw_sid is not None and parse_uuid(raw_sid, "student_id") != norm_student:
            raise ValidationError("Query student_id conflicts with URL student_id.")
        sanitized_filters["student_id"] = norm_student

        parsed = self._parse_history_filters(
            norm_role=norm_role,
            norm_actor=norm_actor,
            filters=sanitized_filters,
            allow_cashier_filter=True,
        )

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                student = self._repo.get_student_payment_identity(cur, norm_school, norm_student)
                if student is None:
                    raise NotFoundError("Student not found for this school.", error_code="STUDENT_NOT_FOUND")
                current_session = self._repo.get_current_academic_session(cur, norm_school)
                current_year_id = current_session.id if current_session else None
                enrollment = self._repo.get_current_student_enrollment(cur, norm_school, norm_student)

                # Outstanding summary reflects authoritative dues regardless of who collected prior payments
                out_count, total_out, curr_out, prev_out = self._repo.get_student_outstanding_summary(
                    cur, norm_school, norm_student, current_year_id=current_year_id
                )

                total_count = self._repo.count_payments(cur, school_id=norm_school, **parsed)
                rows = self._repo.list_payments(
                    cur, school_id=norm_school, limit=safe_limit, offset=safe_offset, **parsed
                )
                meta_rows = self._repo.get_allocation_metadata_for_payments(
                    cur, school_id=norm_school, payment_ids=[r.id for r in rows]
                )

        meta_by_payment: dict[str, list[PaymentAllocationMetaRow]] = {}
        for m in meta_rows:
            meta_by_payment.setdefault(m.payment_id, []).append(m)

        serialized = [
            _serialize_payment_record(
                r, meta_by_payment.get(r.id, []), filter_student_id=norm_student
            )
            for r in rows
        ]
        return {
            "student": _build_student_summary(student, current_session, enrollment),
            "outstanding_summary": {
                "outstanding_invoice_count": out_count,
                "total_outstanding": money_str(total_out),
                "current_session_outstanding": money_str(curr_out),
                "previous_session_outstanding": money_str(prev_out),
            },
            "history_scope": "OWN_COLLECTIONS_ONLY" if norm_role == "CASHIER" else "SCHOOL_WIDE",
            "payments": serialized,
            "pagination": {
                "limit": safe_limit,
                "offset": safe_offset,
                "total_count": total_count,
                "returned_count": len(serialized),
                "has_more": (safe_offset + len(serialized)) < total_count,
            },
        }

    # -----------------------------------------------------------------------
    # Step 9D.2 — Read-only verified sibling discovery & family outstanding
    # -----------------------------------------------------------------------

    @staticmethod
    def _build_enrollment_summary_block(enrollment: CurrentStudentEnrollmentRow | None) -> dict[str, Any] | None:
        if enrollment is None:
            return None
        return {
            "enrollment_id": enrollment.enrollment_id,
            "academic_session": {
                "id": enrollment.academic_year_id,
                "year_code": enrollment.academic_year_code,
                "name": enrollment.academic_year_name,
                "is_current": enrollment.is_current_year,
            },
            "current_class": {
                "id": enrollment.class_id,
                "class_code": enrollment.class_code,
                "name": enrollment.class_name,
            },
            "current_section": (
                {
                    "id": enrollment.section_id,
                    "name": enrollment.section_name,
                }
                if enrollment.section_id is not None
                else None
            ),
        }

    def get_student_family(
        self,
        *,
        school_id: str,
        student_id: str,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Discover verified active guardians and linked same-school students for family payments."""
        norm_school = parse_uuid(school_id, "school_id")
        norm_student = parse_uuid(student_id, "student_id")
        safe_limit = parse_positive_int(limit, "limit", minimum=1, maximum=100)
        safe_offset = parse_positive_int(offset, "offset", minimum=0, maximum=100000)

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                student = self._repo.get_student_payment_identity(cur, norm_school, norm_student)
                if student is None:
                    raise NotFoundError("Student not found for this school.", error_code="STUDENT_NOT_FOUND")
                current_session = self._repo.get_current_academic_session(cur, norm_school)
                enrollment = self._repo.get_current_student_enrollment(cur, norm_school, norm_student)

                active_guardians = self._repo.list_active_guardians_for_student(cur, norm_school, norm_student)
                guardian_ids = [g.id for g in active_guardians]
                member_rows = self._repo.list_active_family_members_for_guardians(
                    cur, norm_school, guardian_ids
                )

                all_student_ids = sorted({m.student_id for m in member_rows})
                enrollments_map = self._repo.get_current_enrollments_for_students(
                    cur, norm_school, all_student_ids
                )

        members_by_guardian: dict[str, list[dict[str, Any]]] = {}
        seen_by_guardian: dict[str, set[str]] = {}
        for m in member_rows:
            seen_set = seen_by_guardian.setdefault(m.guardian_id, set())
            if m.student_id in seen_set:
                continue
            seen_set.add(m.student_id)
            enr = enrollments_map.get(m.student_id)
            members_by_guardian.setdefault(m.guardian_id, []).append(
                {
                    "student_id": m.student_id,
                    "student_code": m.student_code,
                    "admission_no": m.admission_no,
                    "student_name": m.student_name,
                    "student_status": m.student_status,
                    "is_selected_student": m.student_id == norm_student,
                    "relationship": m.relationship,
                    "is_primary_contact": m.is_primary_contact,
                    "is_fee_payer": m.is_fee_payer,
                    "current_enrollment": self._build_enrollment_summary_block(enr),
                    "dues_clearance_eligible": True,
                    "advance_collection_eligible": m.student_status == "ACTIVE",
                }
            )

        all_groups: list[dict[str, Any]] = []
        any_family_eligible = False
        for g_row in active_guardians:
            full_members = members_by_guardian.get(g_row.id, [])
            sibling_count = sum(1 for item in full_members if item["student_id"] != norm_student)
            group_eligible = len(full_members) >= 2
            if group_eligible:
                any_family_eligible = True
            paged_members = full_members[safe_offset : safe_offset + safe_limit]
            all_groups.append(
                {
                    "guardian": {
                        "guardian_id": g_row.id,
                        "full_name": g_row.full_name,
                        "relationship_to_selected_student": g_row.relationship,
                        "is_primary_contact": g_row.is_primary_contact,
                        "is_fee_payer": g_row.is_fee_payer,
                        "is_active": True,
                    },
                    "family_payment_eligible": group_eligible,
                    "family_eligibility_reason": (
                        "Verified active guardian links multiple same-school students."
                        if group_eligible
                        else "No other active sibling shares this verified guardian; use ordinary individual payment."
                    ),
                    "eligible_student_count": len(full_members),
                    "sibling_count": sibling_count,
                    "linked_students": paged_members,
                    "students_pagination": {
                        "limit": safe_limit,
                        "offset": safe_offset,
                        "total_count": len(full_members),
                        "returned_count": len(paged_members),
                        "has_more": (safe_offset + len(paged_members)) < len(full_members),
                    },
                }
            )

        if not active_guardians:
            overall_reason = (
                "Student has no verified active shared guardian links; remains eligible for individual fee payment."
            )
        elif any_family_eligible:
            overall_reason = (
                "Student has one or more separate verified guardian family groups eligible for combined payment."
            )
        else:
            overall_reason = (
                "Verified active guardian links only this student; ordinary individual fee payment applies."
            )

        return {
            "student": {
                **_build_student_summary(student, current_session, enrollment),
                "student_status": student.status,
            },
            "individual_payment_eligible": True,
            "has_eligible_family_payment": any_family_eligible,
            "family_eligibility_reason": overall_reason,
            "guardian_group_count": len(all_groups),
            "guardian_groups": all_groups,
        }

    def get_guardian_family_outstanding(
        self,
        *,
        school_id: str,
        guardian_id: str,
        student_limit: int = 50,
        student_offset: int = 0,
        invoice_limit: int = 50,
        invoice_offset: int = 0,
        as_of_date: date | None = None,
    ) -> dict[str, Any]:
        """Return read-only verified guardian family outstanding dues with pagination-independent totals."""
        norm_school = parse_uuid(school_id, "school_id")
        norm_guardian = parse_uuid(guardian_id, "guardian_id")
        safe_stu_limit = parse_positive_int(student_limit, "limit", minimum=1, maximum=100)
        safe_stu_offset = parse_positive_int(student_offset, "offset", minimum=0, maximum=100000)
        safe_inv_limit = parse_positive_int(invoice_limit, "invoice_limit", minimum=1, maximum=100)
        safe_inv_offset = parse_positive_int(invoice_offset, "invoice_offset", minimum=0, maximum=100000)
        eff_date = as_of_date or school_today_date()

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                g_row = self._repo.get_family_guardian_minimal(cur, norm_school, norm_guardian)
                if g_row is None:
                    raise NotFoundError("Guardian not found for this school.", error_code="GUARDIAN_NOT_FOUND")
                if not g_row.is_active:
                    raise NotFoundError("Guardian is inactive for this school.", error_code="GUARDIAN_INACTIVE")

                current_session = self._repo.get_current_academic_session(cur, norm_school)
                current_year_id = current_session.id if current_session else None
                current_year_start = getattr(current_session, "start_date", None) if current_session else None

                raw_members = self._repo.list_active_family_members_for_guardians(
                    cur, norm_school, [norm_guardian]
                )
                unique_members: list = []
                seen_stu_ids: set[str] = set()
                for m in raw_members:
                    if m.student_id not in seen_stu_ids:
                        seen_stu_ids.add(m.student_id)
                        unique_members.append(m)

                all_student_ids = [m.student_id for m in unique_members]
                paged_members = unique_members[safe_stu_offset : safe_stu_offset + safe_stu_limit]
                paged_student_ids = [m.student_id for m in paged_members]

                all_summaries = self._repo.get_outstanding_summaries_for_students(
                    cur, norm_school, all_student_ids, current_year_id=current_year_id
                )
                enrollments_map = self._repo.get_current_enrollments_for_students(
                    cur, norm_school, paged_student_ids
                )
                invoices_map = self._repo.list_partitioned_outstanding_invoices_for_students(
                    cur,
                    norm_school,
                    paged_student_ids,
                    invoice_limit=safe_inv_limit,
                    invoice_offset=safe_inv_offset,
                )
                cls_loader = getattr(self._repo, "list_all_outstanding_classification_rows", None)
                all_cls_rows: list[dict[str, Any]] = []
                using_full_cls = False
                if callable(cls_loader) and all_student_ids:
                    all_cls_rows = cls_loader(cur, norm_school, all_student_ids)
                    using_full_cls = True
                elif all_student_ids:
                    for stu_rows in invoices_map.values():
                        all_cls_rows.extend(_outstanding_row_to_classification_item(r) for r in stu_rows)
                cls_by_stu: dict[str, list[dict[str, Any]]] = {}
                for cr in all_cls_rows:
                    cls_by_stu.setdefault(cr["student_id"], []).append(cr)

                all_paged_inv_ids = [inv.id for invs in invoices_map.values() for inv in invs]
                fam_items_by_inv = (
                    self._repo.list_invoice_items_by_invoice_ids(cur, norm_school, all_paged_inv_ids)
                    if all_paged_inv_ids
                    else {}
                )

        family_inv_count = 0
        family_total_out = ZERO
        family_curr_out = ZERO
        family_prev_out = ZERO
        for sid in all_student_ids:
            cnt, tot, curr, prev = all_summaries.get(sid, (0, ZERO, ZERO, ZERO))
            family_inv_count += cnt
            family_total_out = to_money(family_total_out + tot)
            family_curr_out = to_money(family_curr_out + curr)
            family_prev_out = to_money(family_prev_out + prev)
        fam_breakdown = summarize_classified_invoices(
            all_cls_rows,
            as_of_date=eff_date,
            current_year_id=current_year_id,
            current_year_start_date=current_year_start,
        )
        if not using_full_cls and (len(paged_members) < len(all_student_ids)):
            fam_breakdown["classification_complete"] = False

        page_students_inv_count = 0
        page_students_total_out = ZERO
        page_returned_inv_count = 0
        page_returned_inv_out = ZERO
        any_student_has_more_invoices = False

        serialized_students: list[dict[str, Any]] = []
        for m in paged_members:
            cnt, s_tot, s_curr, s_prev = all_summaries.get(m.student_id, (0, ZERO, ZERO, ZERO))
            page_students_inv_count += cnt
            page_students_total_out = to_money(page_students_total_out + s_tot)

            inv_rows = invoices_map.get(m.student_id, [])
            inv_items = [
                {
                    **_serialize_outstanding_invoice(
                        inv,
                        current_year_id=current_year_id,
                        as_of_date=eff_date,
                        current_year_start_date=current_year_start,
                    ),
                    **({"items": fam_items_by_inv[inv.id]} if inv.id in fam_items_by_inv else {}),
                }
                for inv in inv_rows
            ]
            for inv in inv_rows:
                rem = max(ZERO, to_money(inv.total_amount - inv.paid_amount - inv.adjusted_amount))
                page_returned_inv_out = to_money(page_returned_inv_out + rem)
            page_returned_inv_count += len(inv_items)

            has_more_inv = (safe_inv_offset + len(inv_items)) < cnt
            if has_more_inv:
                any_student_has_more_invoices = True

            stu_breakdown = summarize_classified_invoices(
                cls_by_stu.get(m.student_id, []),
                as_of_date=eff_date,
                current_year_id=current_year_id,
                current_year_start_date=current_year_start,
            )
            if not using_full_cls and has_more_inv:
                stu_breakdown["classification_complete"] = False
            if not using_full_cls and has_more_inv:
                fam_breakdown["classification_complete"] = False

            enr = enrollments_map.get(m.student_id)
            serialized_students.append(
                {
                    "student_id": m.student_id,
                    "student_code": m.student_code,
                    "admission_no": m.admission_no,
                    "student_name": m.student_name,
                    "student_status": m.student_status,
                    "relationship": m.relationship,
                    "is_primary_contact": m.is_primary_contact,
                    "is_fee_payer": m.is_fee_payer,
                    "current_enrollment": self._build_enrollment_summary_block(enr),
                    "dues_clearance_eligible": True,
                    "advance_collection_eligible": m.student_status == "ACTIVE",
                    "summary": {
                        "collectible_invoice_count": cnt,
                        "total_outstanding": money_str(s_tot),
                        "current_session_outstanding": money_str(s_curr),
                        "previous_session_outstanding": money_str(s_prev),
                        "previous_dues_outstanding": money_str(stu_breakdown["previous_dues_outstanding"]),
                        "current_month_outstanding": money_str(stu_breakdown["current_month_outstanding"]),
                        "total_payable_outstanding": money_str(stu_breakdown["total_payable_outstanding"]),
                        "upcoming_outstanding": money_str(stu_breakdown["upcoming_outstanding"]),
                        "unclassified_outstanding": money_str(stu_breakdown["unclassified_outstanding"]),
                        "classification_complete": bool(stu_breakdown["classification_complete"]),
                    },
                    "invoices": inv_items,
                    "invoice_pagination": {
                        "limit": safe_inv_limit,
                        "offset": safe_inv_offset,
                        "total_count": cnt,
                        "returned_count": len(inv_items),
                        "has_more": has_more_inv,
                    },
                }
            )

        family_eligible = len(all_student_ids) >= 2
        return {
            "guardian": {
                "guardian_id": g_row.id,
                "full_name": g_row.full_name,
                "is_active": True,
            },
            "as_of_date": eff_date.isoformat(),
            "family_payment_eligible": family_eligible,
            "family_eligibility_reason": (
                "Verified active guardian authorizes combined family fee viewing across linked students."
                if family_eligible
                else (
                    "Guardian currently has fewer than two active linked students; individual payment applies."
                    if len(all_student_ids) == 1
                    else "Guardian has no active linked students."
                )
            ),
            "family_total_outstanding": money_str(family_total_out),
            "family_summary": {
                "is_complete_family_total": True,
                "eligible_student_count": len(all_student_ids),
                "total_collectible_invoice_count": family_inv_count,
                "total_outstanding": money_str(family_total_out),
                "current_session_outstanding": money_str(family_curr_out),
                "previous_session_outstanding": money_str(family_prev_out),
                "previous_dues_outstanding": money_str(fam_breakdown["previous_dues_outstanding"]),
                "current_month_outstanding": money_str(fam_breakdown["current_month_outstanding"]),
                "total_payable_outstanding": money_str(fam_breakdown["total_payable_outstanding"]),
                "upcoming_outstanding": money_str(fam_breakdown["upcoming_outstanding"]),
                "unclassified_outstanding": money_str(fam_breakdown["unclassified_outstanding"]),
                "classification_complete": bool(fam_breakdown["classification_complete"]),
            },
            "page_summary": {
                "is_complete_family_total": False,
                "returned_student_count": len(serialized_students),
                "page_students_collectible_invoice_count": page_students_inv_count,
                "page_students_total_outstanding": money_str(page_students_total_out),
                "returned_invoice_count": page_returned_inv_count,
                "returned_invoices_outstanding": money_str(page_returned_inv_out),
            },
            "students": serialized_students,
            "pagination": {
                "limit": safe_stu_limit,
                "offset": safe_stu_offset,
                "total_count": len(all_student_ids),
                "returned_count": len(serialized_students),
                "has_more": (safe_stu_offset + len(serialized_students)) < len(all_student_ids),
            },
            "invoice_pagination_config": {
                "invoice_limit": safe_inv_limit,
                "invoice_offset": safe_inv_offset,
                "any_student_has_more_invoices": any_student_has_more_invoices,
            },
        }

    def _preview_family_payment(
        self,
        *,
        school_id: str,
        payload: dict[str, Any],
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Validate combined multi-sibling allocations (and optional single-student advance) under snapshot isolation."""
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = require_non_empty_str(actor_role, "actor_role", 30).upper()

        _reject_multi_advance_split(payload)
        _validate_request_keys(payload, ALLOWED_FAMILY_PREVIEW_FIELDS, "family_payment_preview")

        if payload.get("is_family_payment") is not True:
            raise ValidationError(
                "Combined family preview requires 'is_family_payment' to be boolean true.",
                error_code="INVALID_FAMILY_PAYMENT_FLAG",
            )

        advance_amount, norm_adv_student = _validate_and_extract_advance_request(
            payload, is_family=True, primary_student_id=None
        )
        norm_guardian = parse_uuid(payload.get("payer_guardian_id"), "payer_guardian_id")
        total_amount = _parse_strict_positive_money(payload.get("total_amount"), "total_amount")
        mode, instrument_ref, inst_date, bank_name, other_desc = _validate_manual_mode_and_references(payload)
        payer_name = _clean_optional_text(payload.get("payer_name"), "payer_name", max_length=120)
        remarks = _clean_optional_text(payload.get("remarks"), "remarks", max_length=500)

        raw_allocs = payload.get("allocations")
        if not isinstance(raw_allocs, list) or not raw_allocs:
            if advance_amount > ZERO:
                raise ValidationError(
                    "Advance-only transactions must use individual student payment preview rather than multi-student family settlement.",
                    error_code="ADVANCE_ONLY_NOT_FAMILY_PAYMENT",
                )
            raise ValidationError(
                "Field 'allocations' must be a non-empty list of student and invoice allocations.",
                error_code="EMPTY_ALLOCATIONS",
            )
        if len(raw_allocs) > self._max_allocations:
            raise ValidationError(
                f"Maximum {self._max_allocations} invoice allocations are allowed per family payment preview.",
                error_code="TOO_MANY_ALLOCATIONS",
            )

        requested_allocs: list[tuple[str, str, Decimal]] = []
        seen_invoice_ids: set[str] = set()
        selected_student_ids_set: set[str] = set()
        alloc_sum = ZERO

        for idx, item in enumerate(raw_allocs):
            _validate_request_keys(item, ALLOWED_FAMILY_ALLOCATION_FIELDS, f"allocations[{idx}]")
            stu_id = parse_uuid(item.get("student_id"), f"allocations[{idx}].student_id")
            inv_id = parse_uuid(item.get("invoice_id"), f"allocations[{idx}].invoice_id")
            if inv_id in seen_invoice_ids:
                raise ValidationError(
                    f"Duplicate invoice_id '{inv_id}' is not allowed in payment allocations.",
                    error_code="DUPLICATE_INVOICE_ID",
                )
            seen_invoice_ids.add(inv_id)
            selected_student_ids_set.add(stu_id)
            alloc_amt = _parse_strict_positive_money(item.get("amount"), f"allocations[{idx}].amount")
            requested_allocs.append((stu_id, inv_id, alloc_amt))
            alloc_sum = to_money(alloc_sum + alloc_amt)

        rebate_entries = _parse_rebate_entries(
            payload.get("rebate_entries"),
            actor_role=norm_role,
            allocation_invoice_ids=seen_invoice_ids,
        )
        rebate_by_invoice = {item["invoice_id"]: item["amount"] for item in rebate_entries}

        if len(selected_student_ids_set) < 2:
            raise ValidationError(
                "Combined family payment preview requires allocations across at least two distinct eligible siblings.",
                error_code="INSUFFICIENT_FAMILY_STUDENTS",
            )

        if to_money(alloc_sum + advance_amount) != total_amount:
            raise ValidationError(
                f"Sum of allocation amounts ({money_str(alloc_sum)}) plus advance_amount ({money_str(advance_amount)}) must exactly equal total_amount ({money_str(total_amount)}).",
                error_code="ALLOCATION_TOTAL_MISMATCH",
            )

        ordered_invoice_ids = sorted(seen_invoice_ids)
        ordered_selected_student_ids = sorted(selected_student_ids_set)
        ordered_involved_student_ids = sorted(
            selected_student_ids_set | ({norm_adv_student} if norm_adv_student else set())
        )

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ;")

                g_row = self._repo.get_family_guardian_minimal(cur, norm_school, norm_guardian)
                if g_row is None:
                    raise NotFoundError("Guardian not found for this school.", error_code="GUARDIAN_NOT_FOUND")
                if not g_row.is_active:
                    raise NotFoundError("Guardian is inactive for this school.", error_code="GUARDIAN_INACTIVE")

                raw_members = self._repo.list_active_family_members_for_guardians(
                    cur, norm_school, [norm_guardian]
                )
                linked_by_student: dict[str, VerifiedFamilyMemberRow] = {}
                unique_family_members: list[VerifiedFamilyMemberRow] = []
                for m in raw_members:
                    if m.student_id not in linked_by_student:
                        linked_by_student[m.student_id] = m
                        unique_family_members.append(m)

                students_in_school = self._repo.get_students_payment_identities(
                    cur, norm_school, ordered_involved_student_ids
                )
                for sid in ordered_involved_student_ids:
                    if sid not in students_in_school:
                        raise NotFoundError(
                            f"Student '{sid}' not found for this school.",
                            error_code="STUDENT_NOT_FOUND",
                        )
                    if sid not in linked_by_student:
                        st_code = students_in_school[sid].student_code
                        raise ValidationError(
                            f"Student '{st_code}' does not have an active verified guardian link to '{g_row.full_name}'.",
                            error_code="GUARDIAN_STUDENT_MISMATCH",
                        )

                adv_stu_identity: StudentPaymentIdentityRow | None = None
                adv_summary_before: StudentAdvanceSummaryRow | None = None
                if advance_amount > ZERO and norm_adv_student is not None:
                    adv_stu_identity = students_in_school[norm_adv_student]
                    if adv_stu_identity.status != "ACTIVE":
                        raise ValidationError(
                            f"New advance credits can only be collected for ACTIVE students (student '{adv_stu_identity.student_code}' has status '{adv_stu_identity.status}').",
                            error_code="ADVANCE_RECIPIENT_NOT_ACTIVE",
                        )
                    adv_summary_before = self._repo.get_student_advance_summary(
                        cur, norm_school, norm_adv_student
                    )

                current_session = self._repo.get_current_academic_session(cur, norm_school)
                current_year_id = current_session.id if current_session else None

                all_family_student_ids = [m.student_id for m in unique_family_members]
                all_summaries = self._repo.get_outstanding_summaries_for_students(
                    cur, norm_school, all_family_student_ids, current_year_id=current_year_id
                )
                enrollments_map = self._repo.get_current_enrollments_for_students(
                    cur, norm_school, ordered_involved_student_ids
                )
                inv_rows = self._repo.get_invoices_by_ids(
                    cur, norm_school, ordered_invoice_ids, for_update=False
                )
                inv_by_id = {row.id: row for row in inv_rows}
                all_involved_out_map = self._repo.list_partitioned_outstanding_invoices_for_students(
                    cur, norm_school, ordered_involved_student_ids, invoice_limit=100, invoice_offset=0
                )

                for _sid, inv_id, _amt in requested_allocs:
                    if inv_id not in inv_by_id:
                        raise NotFoundError(
                            f"Invoice '{inv_id}' not found for this school.",
                            error_code="INVOICE_NOT_FOUND",
                        )

                flat_allocations: list[dict[str, Any]] = []
                allocs_by_student: dict[str, list[dict[str, Any]]] = {}
                alloc_sum_by_student: dict[str, Decimal] = {}
                alloc_curr_by_student: dict[str, Decimal] = {}
                alloc_prev_by_student: dict[str, Decimal] = {}
                distinct_sessions: dict[str, dict[str, str]] = {}
                alloc_curr_sum = ZERO
                alloc_prev_sum = ZERO
                alloc_by_inv_id: dict[str, Decimal] = {}

                for stu_id, inv_id, alloc_amt in requested_allocs:
                    inv = inv_by_id[inv_id]
                    st = students_in_school[stu_id]
                    if inv.student_id != stu_id:
                        raise ValidationError(
                            f"Invoice '{inv.invoice_no}' does not belong to student '{st.student_code}'.",
                            error_code="INVOICE_STUDENT_MISMATCH",
                        )
                    if inv.status in ("DRAFT", "VOID"):
                        raise ValidationError(
                            f"Invoice '{inv.invoice_no}' has status '{inv.status}' and cannot be paid.",
                            error_code="INVOICE_NOT_COLLECTIBLE",
                        )
                    rem_before = max(ZERO, to_money(inv.total_amount - inv.paid_amount - inv.adjusted_amount))
                    if inv.status == "PAID" or rem_before <= ZERO:
                        raise ValidationError(
                            f"Invoice '{inv.invoice_no}' is already settled with zero remaining balance.",
                            error_code="INVOICE_ALREADY_SETTLED",
                        )
                    if alloc_amt > rem_before:
                        raise ValidationError(
                            f"Allocation {money_str(alloc_amt)} exceeds remaining balance {money_str(rem_before)} for invoice '{inv.invoice_no}'.",
                            error_code="ALLOCATION_EXCEEDS_BALANCE",
                        )
                    rebate_amt = rebate_by_invoice.get(inv_id, ZERO)
                    if rebate_amt > rem_before:
                        raise ValidationError(
                            f"Rebate {money_str(rebate_amt)} exceeds remaining balance {money_str(rem_before)} for invoice '{inv.invoice_no}'.",
                            error_code="REBATE_EXCEEDS_BALANCE",
                        )
                    if alloc_amt + rebate_amt > rem_before:
                        raise ValidationError(
                            f"Payment and rebate exceed remaining balance for invoice '{inv.invoice_no}'.",
                            error_code="ALLOCATION_AND_REBATE_EXCEED_BALANCE",
                        )

                    is_prev = bool(current_year_id is not None and inv.academic_year_id != current_year_id)
                    if is_prev:
                        alloc_prev_sum = to_money(alloc_prev_sum + alloc_amt)
                        alloc_prev_by_student[stu_id] = to_money(
                            alloc_prev_by_student.get(stu_id, ZERO) + alloc_amt
                        )
                    elif current_year_id is not None and inv.academic_year_id == current_year_id:
                        alloc_curr_sum = to_money(alloc_curr_sum + alloc_amt)
                        alloc_curr_by_student[stu_id] = to_money(
                            alloc_curr_by_student.get(stu_id, ZERO) + alloc_amt
                        )

                    alloc_sum_by_student[stu_id] = to_money(
                        alloc_sum_by_student.get(stu_id, ZERO) + alloc_amt
                    )
                    alloc_by_inv_id[inv_id] = alloc_amt
                    distinct_sessions[inv.academic_year_id] = {
                        "id": inv.academic_year_id,
                        "year_code": inv.academic_year_code,
                        "name": inv.academic_year_name,
                    }

                    rem_after = to_money(rem_before - rebate_amt - alloc_amt)
                    proj_paid = to_money(inv.paid_amount + alloc_amt)
                    proj_status = "PAID" if rem_after == ZERO else "PARTIAL"

                    item_detail = {
                        "student_id": stu_id,
                        "student_code": st.student_code,
                        "admission_no": st.admission_no,
                        "student_name": st.full_name,
                        "invoice_id": inv.id,
                        "invoice_no": inv.invoice_no,
                        "academic_year_id": inv.academic_year_id,
                        "academic_year_code": inv.academic_year_code,
                        "academic_year_name": inv.academic_year_name,
                        "is_previous_session": is_prev,
                        "billing_period": inv.billing_period,
                        "due_date": inv.due_date.isoformat(),
                        "status_before": inv.status,
                        "projected_status_after": proj_status,
                        "invoice_total_amount": money_str(inv.total_amount),
                        "paid_before": money_str(inv.paid_amount),
                        "adjusted_before": money_str(inv.adjusted_amount),
                        "rebate_amount": money_str(rebate_amt),
                        "rebate_reason": next((r["reason"] for r in rebate_entries if r["invoice_id"] == inv_id), None),
                        "remaining_before": money_str(rem_before),
                        "allocated_amount": money_str(alloc_amt),
                        "projected_paid_after": money_str(proj_paid),
                        "projected_remaining_after": money_str(rem_after),
                        "is_estimate": True,
                    }
                    flat_allocations.append(item_detail)
                    allocs_by_student.setdefault(stu_id, []).append(item_detail)

                # Selected-student and complete-family outstanding calculations
                family_inv_count = 0
                family_out_before = ZERO
                family_curr_before = ZERO
                family_prev_before = ZERO
                for sid in all_family_student_ids:
                    cnt, tot, curr, prev = all_summaries.get(sid, (0, ZERO, ZERO, ZERO))
                    family_inv_count += cnt
                    family_out_before = to_money(family_out_before + tot)
                    family_curr_before = to_money(family_curr_before + curr)
                    family_prev_before = to_money(family_prev_before + prev)

                sel_out_before = ZERO
                sel_curr_before = ZERO
                sel_prev_before = ZERO
                student_blocks: list[dict[str, Any]] = []
                remaining_outstanding_invoices: list[dict[str, Any]] = []
                involved_set = set(ordered_involved_student_ids)
                involved_members_ordered = [
                    m for m in unique_family_members if m.student_id in involved_set
                ]
                for m in involved_members_ordered:
                    sid = m.student_id
                    _cnt, s_tot, s_curr, s_prev = all_summaries.get(sid, (0, ZERO, ZERO, ZERO))
                    if sid in selected_student_ids_set:
                        sel_out_before = to_money(sel_out_before + s_tot)
                        sel_curr_before = to_money(sel_curr_before + s_curr)
                        sel_prev_before = to_money(sel_prev_before + s_prev)

                    s_alloc = alloc_sum_by_student.get(sid, ZERO)
                    s_alloc_curr = alloc_curr_by_student.get(sid, ZERO)
                    s_alloc_prev = alloc_prev_by_student.get(sid, ZERO)
                    s_adv = advance_amount if (advance_amount > ZERO and sid == norm_adv_student) else ZERO

                    for o_inv in all_involved_out_map.get(sid, []):
                        rem_b = max(ZERO, to_money(o_inv.total_amount - o_inv.paid_amount - o_inv.adjusted_amount))
                        planned = alloc_by_inv_id.get(o_inv.id, ZERO)
                        rem_a = max(ZERO, to_money(rem_b - planned))
                        if rem_a > ZERO:
                            remaining_outstanding_invoices.append(
                                {
                                    "student_id": sid,
                                    "student_code": m.student_code,
                                    "invoice_id": o_inv.id,
                                    "invoice_no": o_inv.invoice_no,
                                    "academic_year_id": o_inv.academic_year_id,
                                    "academic_year_code": o_inv.academic_year_code,
                                    "remaining_before": money_str(rem_b),
                                    "allocated_amount": money_str(planned),
                                    "projected_remaining_after": money_str(rem_a),
                                }
                            )

                    student_blocks.append(
                        {
                            "student_id": sid,
                            "student_code": m.student_code,
                            "admission_no": m.admission_no,
                            "student_name": m.student_name,
                            "student_status": m.student_status,
                            "relationship": m.relationship,
                            "is_primary_contact": m.is_primary_contact,
                            "is_fee_payer": m.is_fee_payer,
                            "current_enrollment": self._build_enrollment_summary_block(enrollments_map.get(sid)),
                            "dues_clearance_eligible": True,
                            "advance_collection_eligible": m.student_status == "ACTIVE",
                            "outstanding_before": money_str(s_tot),
                            "allocated_total": money_str(s_alloc),
                            "advance_amount": money_str(s_adv),
                            "projected_outstanding_after": money_str(max(ZERO, to_money(s_tot - s_alloc))),
                            "summary": {
                                "is_estimate": True,
                                "outstanding_before": money_str(s_tot),
                                "allocated_total": money_str(s_alloc),
                                "advance_amount": money_str(s_adv),
                                "projected_outstanding_after": money_str(max(ZERO, to_money(s_tot - s_alloc))),
                                "current_session_outstanding_before": money_str(s_curr),
                                "projected_current_session_outstanding_after": money_str(
                                    max(ZERO, to_money(s_curr - s_alloc_curr))
                                ),
                                "previous_session_outstanding_before": money_str(s_prev),
                                "projected_previous_session_outstanding_after": money_str(
                                    max(ZERO, to_money(s_prev - s_alloc_prev))
                                ),
                            },
                            "invoices": allocs_by_student.get(sid, []),
                        }
                    )

                session_attribution = _build_session_attribution(distinct_sessions, current_year_id=current_year_id)
                is_mixed_session = session_attribution["is_mixed_session"]

                sel_out_after = max(ZERO, to_money(sel_out_before - alloc_sum))
                fam_out_after = max(ZERO, to_money(family_out_before - alloc_sum))
                fam_curr_after = max(ZERO, to_money(family_curr_before - alloc_curr_sum))
                fam_prev_after = max(ZERO, to_money(family_prev_before - alloc_prev_sum))
                existing_avail_adv = (
                    adv_summary_before.total_available_advance if adv_summary_before is not None else ZERO
                )
                projected_avail_adv = to_money(existing_avail_adv + advance_amount)
                adv_credit_cnt = adv_summary_before.credit_count if adv_summary_before is not None else 0

                state_fingerprint = _compute_family_state_fingerprint(
                    school_id=norm_school,
                    guardian=g_row,
                    family_members=unique_family_members,
                    selected_student_ids=ordered_selected_student_ids,
                    current_year_id=current_year_id,
                    family_inv_count=family_inv_count,
                    family_total_out=family_out_before,
                    inv_rows=inv_rows,
                    advance_student_id=norm_adv_student if advance_amount > ZERO else None,
                    advance_student_status=adv_stu_identity.status if adv_stu_identity else None,
                    advance_amount=advance_amount,
                    existing_available_advance=existing_avail_adv,
                    advance_credit_count=adv_credit_cnt,
                )
                preview_hash = _compute_family_preview_hash(
                    school_id=norm_school,
                    created_by=norm_actor,
                    created_by_role=norm_role,
                    payer_guardian_id=norm_guardian,
                    payment_mode=mode,
                    total_amount=total_amount,
                    allocated_amount=alloc_sum,
                    advance_amount=advance_amount,
                    advance_student_id=norm_adv_student if advance_amount > ZERO else None,
                    payer_name=payer_name,
                    instrument_ref=instrument_ref,
                    instrument_date=inst_date,
                    bank_name=bank_name,
                    other_mode_description=other_desc,
                    remarks=remarks,
                    requested_allocs=requested_allocs,
                    rebate_entries=rebate_entries,
                    inv_by_id=inv_by_id,
                    session_attribution=session_attribution,
                    state_fingerprint=state_fingerprint,
                )

                guardian_block = {
                    "guardian_id": g_row.id,
                    "full_name": g_row.full_name,
                    "is_active": True,
                }
                advance_recipient_block = (
                    {
                        "student_id": adv_stu_identity.id,
                        "student_code": adv_stu_identity.student_code,
                        "admission_no": adv_stu_identity.admission_no,
                        "student_name": adv_stu_identity.full_name,
                        "student_status": adv_stu_identity.status,
                        "advance_collection_eligible": adv_stu_identity.status == "ACTIVE",
                        "advance_amount_to_create": money_str(advance_amount),
                        "existing_available_advance": money_str(existing_avail_adv),
                        "projected_available_advance": money_str(projected_avail_adv),
                    }
                    if adv_stu_identity is not None and advance_amount > ZERO
                    else None
                )
                preview_payload = {
                    "request_params": {
                        "is_family_payment": True,
                        "payer_guardian_id": norm_guardian,
                        "payment_mode": mode,
                        "total_amount": money_str(total_amount),
                        "allocated_amount": money_str(alloc_sum),
                        "advance_amount": money_str(advance_amount),
                        "advance_student_id": norm_adv_student if advance_amount > ZERO else None,
                        "payer_name": payer_name,
                        "instrument_ref": instrument_ref,
                        "instrument_date": inst_date.isoformat() if inst_date else None,
                        "bank_name": bank_name,
                        "other_mode_description": other_desc,
                        "remarks": remarks,
                        "rebate_entries": [
                            {"invoice_id": r["invoice_id"], "amount": money_str(r["amount"]), "reason": r["reason"]}
                            for r in rebate_entries
                        ],
                    },
                    "is_estimate": True,
                    "is_family_payment": True,
                    "manual_confirmation_required": True,
                    "guardian": guardian_block,
                    "selected_student_ids": ordered_selected_student_ids,
                    "advance_student_id": norm_adv_student if advance_amount > ZERO else None,
                    "academic_session_attribution": session_attribution,
                    "family_outstanding_before": money_str(family_out_before),
                    "projected_family_outstanding_after": money_str(fam_out_after),
                    "selected_outstanding_before": money_str(sel_out_before),
                    "projected_selected_outstanding_after": money_str(sel_out_after),
                    "existing_available_advance": money_str(existing_avail_adv),
                    "projected_available_advance": money_str(projected_avail_adv),
                    "allocations": flat_allocations,
                    "state_fingerprint": state_fingerprint,
                }

                self._repo.expire_stale_previews(cur, norm_school, limit=200)
                expires_at = datetime.now(timezone.utc) + timedelta(seconds=self._preview_ttl)
                batch = self._repo.create_payment_preview_batch(
                    cur,
                    school_id=norm_school,
                    created_by=norm_actor,
                    created_by_role=norm_role,
                    primary_student_id=None,
                    payer_guardian_id=norm_guardian,
                    advance_student_id=norm_adv_student if advance_amount > ZERO else None,
                    is_family_payment=True,
                    payment_mode=mode,
                    total_amount=total_amount,
                    allocated_amount=alloc_sum,
                    advance_amount=advance_amount,
                    preview_hash=preview_hash,
                    state_fingerprint=state_fingerprint,
                    preview_payload=preview_payload,
                    preview_expires_at=expires_at,
                )

                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=norm_school,
                    actor_user_id=norm_actor,
                    actor_user_code=actor_code,
                    actor_role=norm_role,
                    action="PAYMENT_PREVIEW_CREATED",
                    category="PAYMENTS",
                    result="SUCCESS",
                    severity="INFO",
                    entity_type="PAYMENT_PREVIEW_BATCH",
                    entity_id=batch.id,
                    entity_code=mode,
                    details={
                        "is_family_payment": True,
                        "payer_guardian_id": norm_guardian,
                        "selected_student_count": len(selected_student_ids_set),
                        "total_amount": money_str(total_amount),
                        "allocated_amount": money_str(alloc_sum),
                        "advance_amount": money_str(advance_amount),
                        "advance_student_id": norm_adv_student if advance_amount > ZERO else None,
                        "invoice_count": len(flat_allocations),
                        "is_mixed_session": is_mixed_session,
                    },
                    ip_address=ip_address,
                    request_id=request_id,
                )

        return {
            "preview_id": batch.id,
            "preview_hash": batch.preview_hash,
            "state_fingerprint": batch.state_fingerprint,
            "expires_at": batch.preview_expires_at.astimezone(timezone.utc).isoformat(),
            "preview_ttl_seconds": self._preview_ttl,
            "status": batch.status,
            "created_by": batch.created_by,
            "created_by_role": batch.created_by_role,
            "is_family_payment": True,
            "guardian": guardian_block,
            "selected_student_count": len(selected_student_ids_set),
            "payment_mode": mode,
            "reference_summary": {
                "payer_name": payer_name,
                "instrument_ref": instrument_ref,
                "instrument_date": inst_date.isoformat() if inst_date else None,
                "bank_name": bank_name,
                "other_mode_description": other_desc,
                "remarks": remarks,
            },
            "is_estimate": True,
            "balances_are_estimates": True,
            "projection_notice": "Projected balances after family payment are estimates only until manual payment confirmation commits.",
            "manual_confirmation": {
                "required": True,
                "confirmed": False,
                "verification_mode": "MANUAL_STAFF_CONFIRMATION",
                "notice": (
                    "Manual payment recording only: entered references do not independently verify payment. "
                    "Authorized staff confirmation is required before recording payment."
                ),
            },
            "total_received_amount": money_str(total_amount),
            "total_payment_amount": money_str(total_amount),
            "total_selected_allocation": money_str(alloc_sum),
            "total_allocated_amount": money_str(alloc_sum),
            "rebate_entries": [
                {"invoice_id": r["invoice_id"], "amount": money_str(r["amount"]), "reason": r["reason"]}
                for r in rebate_entries
            ],
            "total_rebate_amount": money_str(sum((r["amount"] for r in rebate_entries), ZERO)),
            "advance_amount": money_str(advance_amount),
            "advance_recipient": advance_recipient_block,
            "existing_available_advance": money_str(existing_avail_adv),
            "projected_available_advance": money_str(projected_avail_adv),
            "selected_summary": {
                "is_estimate": True,
                "is_complete_family_total": False,
                "selected_student_count": len(selected_student_ids_set),
                "selected_invoice_count": len(flat_allocations),
                "outstanding_before": money_str(sel_out_before),
                "projected_outstanding_after": money_str(sel_out_after),
                "current_session_outstanding_before": money_str(sel_curr_before),
                "projected_current_session_outstanding_after": money_str(
                    max(ZERO, to_money(sel_curr_before - alloc_curr_sum))
                ),
                "previous_session_outstanding_before": money_str(sel_prev_before),
                "projected_previous_session_outstanding_after": money_str(
                    max(ZERO, to_money(sel_prev_before - alloc_prev_sum))
                ),
                "total_selected_allocation": money_str(alloc_sum),
                "advance_amount": money_str(advance_amount),
            },
            "family_summary": {
                "is_estimate": True,
                "is_complete_family_total": True,
                "eligible_student_count": len(all_family_student_ids),
                "total_collectible_invoice_count": family_inv_count,
                "outstanding_before": money_str(family_out_before),
                "projected_outstanding_after": money_str(fam_out_after),
                "current_session_outstanding_before": money_str(family_curr_before),
                "projected_current_session_outstanding_after": money_str(fam_curr_after),
                "previous_session_outstanding_before": money_str(family_prev_before),
                "projected_previous_session_outstanding_after": money_str(fam_prev_after),
            },
            "academic_session_attribution": session_attribution,
            "students": student_blocks,
            "allocations": flat_allocations,
            "remaining_outstanding_invoices": remaining_outstanding_invoices,
        }

    def _confirm_family_payment(
        self,
        cur,
        *,
        batch,
        norm_school: str,
        norm_actor: str,
        norm_role: str,
        eff_actor_name: str,
        eff_actor_code: str | None,
        norm_preview_id: str,
        idem_key: str,
        idem_row_id: str,
        ip_address: str | None,
        request_id: str | None,
    ) -> tuple[dict[str, Any], int]:
        """Atomically execute a validated family sibling preview (with optional single-student advance)."""
        if to_money(batch.allocated_amount + batch.advance_amount) != batch.total_amount:
            raise ValidationError("Invalid preview split for combined family payment confirmation.")
        if batch.allocated_amount <= ZERO:
            raise ValidationError("Combined family confirmation requires positive invoice allocations.")
        if not batch.payer_guardian_id or batch.primary_student_id is not None:
            raise ValidationError("Family preview is missing valid guardian binding.", error_code="INVALID_PREVIEW_PAYLOAD")

        req_p = batch.preview_payload.get("request_params")
        stored_allocs = batch.preview_payload.get("allocations")
        if not isinstance(req_p, dict) or not isinstance(stored_allocs, list) or not stored_allocs:
            raise ValidationError("Stored preview payload is malformed or empty.", error_code="INVALID_PREVIEW_PAYLOAD")
        if req_p.get("is_family_payment") is not True:
            raise ValidationError("Stored preview is not a family payment payload.", error_code="INVALID_PREVIEW_PAYLOAD")

        norm_guardian = parse_uuid(req_p.get("payer_guardian_id"), "payer_guardian_id")
        if norm_guardian != batch.payer_guardian_id:
            raise ValidationError("Preview guardian binding mismatch.", error_code="INVALID_PREVIEW_PAYLOAD")

        allocated_amount = batch.allocated_amount
        advance_amount = batch.advance_amount
        norm_adv_student = batch.advance_student_id
        if advance_amount > ZERO:
            if not norm_adv_student:
                raise ValidationError("Family advance preview is missing advance_student_id.", error_code="INVALID_PREVIEW_PAYLOAD")
            req_adv = _parse_strict_non_negative_money(req_p.get("advance_amount"), "advance_amount")
            req_adv_stu = parse_uuid(req_p.get("advance_student_id"), "advance_student_id")
            if req_adv != advance_amount or req_adv_stu != norm_adv_student:
                raise ValidationError("Preview advance binding mismatch.", error_code="INVALID_PREVIEW_PAYLOAD")
        else:
            if norm_adv_student is not None:
                raise ValidationError("Preview advance student mismatch.", error_code="INVALID_PREVIEW_PAYLOAD")

        mode, instrument_ref, inst_date, bank_name, other_desc = _validate_manual_mode_and_references(req_p)
        payer_name_opt = _clean_optional_text(req_p.get("payer_name"), "payer_name", max_length=120)
        remarks = _clean_optional_text(req_p.get("remarks"), "remarks", max_length=500)
        total_amount = _parse_strict_positive_money(req_p.get("total_amount"), "total_amount")
        if total_amount != batch.total_amount:
            raise ValidationError("Stored preview total mismatch.", error_code="INVALID_PREVIEW_PAYLOAD")
        if len(stored_allocs) > self._max_allocations:
            raise ValidationError("Stored preview exceeds maximum allocation limit.", error_code="TOO_MANY_ALLOCATIONS")

        requested_allocs: list[tuple[str, str, Decimal]] = []
        seen_ids: set[str] = set()
        selected_student_ids_set: set[str] = set()
        alloc_sum = ZERO
        for item in stored_allocs:
            stu_id = parse_uuid(item.get("student_id"), "student_id")
            inv_id = parse_uuid(item.get("invoice_id"), "invoice_id")
            if inv_id in seen_ids:
                raise ValidationError("Duplicate invoice_id in persisted preview.", error_code="DUPLICATE_INVOICE_ID")
            seen_ids.add(inv_id)
            selected_student_ids_set.add(stu_id)
            alloc_amt = _parse_strict_positive_money(item.get("allocated_amount"), "allocated_amount")
            requested_allocs.append((stu_id, inv_id, alloc_amt))
            alloc_sum = to_money(alloc_sum + alloc_amt)

        if len(selected_student_ids_set) < 2:
            raise ValidationError(
                "Combined family payment confirmation requires at least two distinct eligible siblings.",
                error_code="INSUFFICIENT_FAMILY_STUDENTS",
            )
        if alloc_sum != allocated_amount or to_money(alloc_sum + advance_amount) != total_amount:
            raise ValidationError("Persisted allocation sum mismatch.", error_code="ALLOCATION_TOTAL_MISMATCH")

        ordered_ids = sorted(seen_ids)
        ordered_selected_student_ids = sorted(selected_student_ids_set)
        ordered_involved_student_ids = sorted(
            selected_student_ids_set | ({norm_adv_student} if norm_adv_student else set())
        )

        # 4. Shared lock on guardian & active links, then ascending-UUID FOR UPDATE locks on involved students
        g_row = self._repo.lock_family_guardian_for_share(cur, norm_school, norm_guardian)
        if g_row is None:
            raise NotFoundError("Guardian not found for this school.", error_code="GUARDIAN_NOT_FOUND")
        if not g_row.is_active:
            raise ConflictError(
                "Guardian was deactivated since preview; please preview again.",
                error_code="STALE_PAYMENT_PREVIEW",
            )

        unique_family_members = self._repo.list_active_family_members_for_guardian_for_share(
            cur, norm_school, norm_guardian
        )
        linked_by_student: dict[str, VerifiedFamilyMemberRow] = {}
        dedup_family_members: list[VerifiedFamilyMemberRow] = []
        for m in unique_family_members:
            if m.student_id not in linked_by_student:
                linked_by_student[m.student_id] = m
                dedup_family_members.append(m)

        self._repo.lock_students_for_update(cur, norm_school, ordered_involved_student_ids)

        students_in_school = self._repo.get_students_payment_identities(
            cur, norm_school, ordered_involved_student_ids
        )
        for sid in ordered_involved_student_ids:
            if sid not in students_in_school:
                raise NotFoundError(f"Student '{sid}' not found for this school.", error_code="STUDENT_NOT_FOUND")
            if sid not in linked_by_student:
                raise ConflictError(
                    "Guardian relationship is no longer active since preview; please preview again.",
                    error_code="STALE_PAYMENT_PREVIEW",
                )

        adv_stu_identity: StudentPaymentIdentityRow | None = None
        adv_summary_before: StudentAdvanceSummaryRow | None = None
        if advance_amount > ZERO and norm_adv_student is not None:
            adv_stu_identity = students_in_school[norm_adv_student]
            if adv_stu_identity.status != "ACTIVE":
                raise ConflictError(
                    f"Advance recipient student '{adv_stu_identity.student_code}' is no longer ACTIVE since preview; please preview again.",
                    error_code="STALE_PAYMENT_PREVIEW",
                )
            adv_summary_before = self._repo.get_student_advance_summary(cur, norm_school, norm_adv_student)

        # 5. Deterministic ascending-UUID FOR UPDATE lock across target sibling invoices
        inv_rows = self._repo.get_invoices_by_ids(cur, norm_school, ordered_ids, for_update=True)
        inv_by_id = {row.id: row for row in inv_rows}
        for _sid, inv_id, _amt in requested_allocs:
            if inv_id not in inv_by_id:
                raise NotFoundError(f"Invoice '{inv_id}' not found for this school.", error_code="INVOICE_NOT_FOUND")

        current_session = self._repo.get_current_academic_session(cur, norm_school)
        current_year_id = current_session.id if current_session else None
        all_family_student_ids = [m.student_id for m in dedup_family_members]
        all_summaries = self._repo.get_outstanding_summaries_for_students(
            cur, norm_school, all_family_student_ids, current_year_id=current_year_id
        )
        enrollments_map = self._repo.get_current_enrollments_for_students(
            cur, norm_school, ordered_involved_student_ids
        )

        # 6. Authoritative recalculation & live family/invoice/advance fingerprint revalidation
        distinct_sessions: dict[str, dict[str, str]] = {}
        for stu_id, inv_id, alloc_amt in requested_allocs:
            inv = inv_by_id[inv_id]
            st = students_in_school[stu_id]
            if inv.student_id != stu_id:
                raise ValidationError(
                    f"Invoice '{inv.invoice_no}' does not belong to student '{st.student_code}'.",
                    error_code="INVOICE_STUDENT_MISMATCH",
                )
            if inv.status in ("DRAFT", "VOID", "PAID"):
                raise ConflictError(
                    f"Invoice '{inv.invoice_no}' is in non-collectible status '{inv.status}'.",
                    error_code="STALE_PAYMENT_PREVIEW",
                )
            rem_before = max(ZERO, to_money(inv.total_amount - inv.paid_amount - inv.adjusted_amount))
            if rem_before <= ZERO or alloc_amt > rem_before:
                raise ConflictError(
                    f"Remaining balance on invoice '{inv.invoice_no}' changed ({money_str(rem_before)}).",
                    error_code="STALE_PAYMENT_PREVIEW",
                )
            distinct_sessions[inv.academic_year_id] = {
                "id": inv.academic_year_id,
                "year_code": inv.academic_year_code,
                "name": inv.academic_year_name,
            }

        rebate_entries = _parse_rebate_entries(
            req_p.get("rebate_entries") or None,
            actor_role=norm_role,
            allocation_invoice_ids=seen_ids,
        )
        rebate_by_invoice = {entry["invoice_id"]: entry["amount"] for entry in rebate_entries}
        for stu_id, inv_id, alloc_amt in requested_allocs:
            inv = inv_by_id[inv_id]
            rebate_amt = rebate_by_invoice.get(inv_id, ZERO)
            live_remaining = max(ZERO, to_money(inv.total_amount - inv.paid_amount - inv.adjusted_amount))
            if rebate_amt > live_remaining or rebate_amt + alloc_amt > live_remaining:
                raise ConflictError(
                    f"Rebate and payment exceed current balance for invoice '{inv.invoice_no}'.",
                    error_code="STALE_PAYMENT_PREVIEW",
                )

        family_inv_count_before = 0
        family_out_before = ZERO
        for sid in all_family_student_ids:
            cnt, tot, _curr, _prev = all_summaries.get(sid, (0, ZERO, ZERO, ZERO))
            family_inv_count_before += cnt
            family_out_before = to_money(family_out_before + tot)

        session_attr = _build_session_attribution(distinct_sessions, current_year_id=current_year_id)
        existing_avail_adv = adv_summary_before.total_available_advance if adv_summary_before is not None else ZERO
        adv_credit_cnt = adv_summary_before.credit_count if adv_summary_before is not None else 0
        live_fingerprint = _compute_family_state_fingerprint(
            school_id=norm_school,
            guardian=g_row,
            family_members=dedup_family_members,
            selected_student_ids=ordered_selected_student_ids,
            current_year_id=current_year_id,
            family_inv_count=family_inv_count_before,
            family_total_out=family_out_before,
            inv_rows=inv_rows,
            advance_student_id=norm_adv_student if advance_amount > ZERO else None,
            advance_student_status=adv_stu_identity.status if adv_stu_identity else None,
            advance_amount=advance_amount,
            existing_available_advance=existing_avail_adv,
            advance_credit_count=adv_credit_cnt,
        )
        if live_fingerprint != batch.state_fingerprint:
            raise ConflictError(
                "Family relationship, advance state, or invoice financial state changed since preview; please preview again.",
                error_code="STALE_PAYMENT_PREVIEW",
            )

        recomputed_hash = _compute_family_preview_hash(
            school_id=norm_school,
            created_by=batch.created_by,
            created_by_role=batch.created_by_role,
            payer_guardian_id=norm_guardian,
            payment_mode=mode,
            total_amount=total_amount,
            allocated_amount=allocated_amount,
            advance_amount=advance_amount,
            advance_student_id=norm_adv_student if advance_amount > ZERO else None,
            payer_name=payer_name_opt,
            instrument_ref=instrument_ref,
            instrument_date=inst_date,
            bank_name=bank_name,
            other_mode_description=other_desc,
            remarks=remarks,
            requested_allocs=requested_allocs,
            rebate_entries=rebate_entries,
            inv_by_id=inv_by_id,
            session_attribution=session_attr,
            state_fingerprint=live_fingerprint,
        )
        if recomputed_hash != batch.preview_hash.lower():
            raise ConflictError(
                "Persisted family preview payload integrity verification failed.",
                error_code="PREVIEW_HASH_MISMATCH",
            )

        prior_rebates = self._repo.list_applied_rebate_summaries(cur, norm_school, sorted(seen_ids))
        involved_student_objects = {
            sid: students_in_school[sid]
            for sid in ordered_involved_student_ids
        }
        applied_rebates = self._apply_preview_rebates(
            cur,
            school_id=norm_school,
            actor_id=norm_actor,
            actor_role=norm_role,
            actor_code=eff_actor_code,
            actor_name=eff_actor_name,
            preview_id=norm_preview_id,
            rebate_entries=rebate_entries,
            invoice_by_id=inv_by_id,
            students_by_id=involved_student_objects,
            ip_address=ip_address,
            request_id=request_id,
        )

        ledger_adv_year_id: str | None = None
        credit_origin_year_id: str | None = None
        if advance_amount > ZERO and norm_adv_student is not None:
            adv_enrollment = enrollments_map.get(norm_adv_student)
            adv_first_inv_ay = next(
                (inv_by_id[inv_id].academic_year_id for sid, inv_id, _a in requested_allocs if sid == norm_adv_student),
                None,
            )
            credit_origin_year_id = adv_enrollment.academic_year_id if adv_enrollment else current_year_id
            ledger_adv_year_id = (
                current_year_id
                or (adv_enrollment.academic_year_id if adv_enrollment else None)
                or adv_first_inv_ay
                or (inv_rows[0].academic_year_id if inv_rows else None)
                or self._repo.get_fallback_school_academic_year_id(cur, norm_school)
            )
            if ledger_adv_year_id is None:
                raise ConflictError(
                    "School has no configured academic year for financial ledger posting.",
                    error_code="ACADEMIC_YEAR_REQUIRED",
                )

        # 7. Generate PAYMENT ID & insert single family payments header
        pay_id_res = self._id_gen.next_id(cur, norm_school, "PAYMENT", require_active_school=True)
        payment_remarks = remarks
        if mode == "OTHER" and other_desc:
            payment_remarks = f"[Mode: {other_desc}] {remarks}" if remarks else f"[Mode: {other_desc}]"
        payment_id, paid_at = self._repo.create_payment_record(
            cur,
            school_id=norm_school,
            payment_no=pay_id_res.business_id,
            primary_student_id=None,
            payer_guardian_id=norm_guardian,
            advance_student_id=norm_adv_student,
            is_family_payment=True,
            academic_year_id=session_attr["academic_year_id"],
            total_amount=total_amount,
            allocated_amount=allocated_amount,
            advance_amount=advance_amount,
            payment_mode=mode,
            instrument_ref=instrument_ref,
            instrument_date=inst_date,
            bank_name=bank_name,
            idempotency_key=idem_key,
            collected_by=norm_actor,
            collected_by_role=norm_role,
            remarks=payment_remarks,
        )

        # 8. Insert student-wise & invoice-wise allocations
        self._repo.insert_payment_allocations(
            cur,
            school_id=norm_school,
            payment_id=payment_id,
            student_allocations=requested_allocs,
        )

        # 9. Batch fetch starting ledger balances & update each invoice + student ledger
        running_bal_by_student = self._repo.get_latest_student_ledger_balances(
            cur, norm_school, ordered_involved_student_ids
        )
        confirmed_allocs: list[dict[str, Any]] = []
        updated_invoices: list[dict[str, Any]] = []
        alloc_sum_by_student: dict[str, Decimal] = {}
        allocs_by_student: dict[str, list[dict[str, Any]]] = {}

        for idx, (stu_id, inv_id, alloc_amt) in enumerate(requested_allocs):
            inv = inv_by_id[inv_id]
            st = students_in_school[stu_id]
            rem_before = max(ZERO, to_money(inv.total_amount - inv.paid_amount - inv.adjusted_amount))
            rebate_info = applied_rebates.get(inv_id)
            rebate_amt = Decimal(rebate_info["amount"]) if rebate_info else ZERO
            rem_before_rebate = to_money(rem_before + rebate_amt)
            new_paid = to_money(inv.paid_amount + alloc_amt)
            adjusted_after_rebate = to_money(inv.adjusted_amount + rebate_amt)
            new_rem = max(ZERO, to_money(inv.total_amount - new_paid - adjusted_after_rebate))
            new_status = "PAID" if new_rem == ZERO else "PARTIAL"
            is_prev = bool(current_year_id is not None and inv.academic_year_id != current_year_id)

            new_running = to_money(running_bal_by_student.get(stu_id, ZERO) - alloc_amt)
            running_bal_by_student[stu_id] = new_running
            self._repo.append_payment_ledger_entry(
                cur,
                school_id=norm_school,
                student_id=stu_id,
                academic_year_id=inv.academic_year_id,
                amount=alloc_amt,
                balance_after=new_running,
                payment_id=payment_id,
                payment_no=pay_id_res.business_id,
                description=f"Family payment {pay_id_res.business_id} ({mode}) applied to invoice {inv.invoice_no}",
                posted_by=norm_actor,
                posted_at=paid_at + timedelta(microseconds=1000 + idx),
            )

            if rebate_amt == ZERO:
                self._repo.update_invoice_payment_balance(
                    cur,
                    school_id=norm_school,
                    invoice_id=inv_id,
                    new_paid_amount=new_paid,
                    new_status=new_status,
                )
            else:
                cur.execute(
                    "UPDATE fee_invoices SET paid_amount = %s, adjusted_amount = %s, status = %s WHERE school_id = %s AND id = %s;",
                    (new_paid, adjusted_after_rebate, new_status, norm_school, inv_id),
                )

            alloc_sum_by_student[stu_id] = to_money(alloc_sum_by_student.get(stu_id, ZERO) + alloc_amt)
            alloc_detail = {
                "invoice_id": inv.id,
                "invoice_no": inv.invoice_no,
                "student_id": stu_id,
                "student_code": st.student_code,
                "admission_no": st.admission_no,
                "student_name": st.full_name,
                "academic_year_id": inv.academic_year_id,
                "academic_year_code": inv.academic_year_code,
                "academic_year_name": inv.academic_year_name,
                "is_previous_session": is_prev,
                "billing_period": inv.billing_period,
                "due_date": inv.due_date.isoformat(),
                "invoice_total_amount": money_str(inv.total_amount),
                "initial_concession_amount": money_str(inv.discount_amount),
                "previous_rebates_amount": money_str(prior_rebates.get(inv_id, {}).get("amount", ZERO)),
                "current_rebate_amount": money_str(rebate_amt),
                "current_rebate_reason": rebate_info.get("reason") if rebate_info else None,
                "total_concession_and_rebates": money_str(inv.discount_amount + prior_rebates.get(inv_id, {}).get("amount", ZERO) + rebate_amt),
                "net_fee_amount": money_str(inv.total_amount - prior_rebates.get(inv_id, {}).get("amount", ZERO) - rebate_amt),
                "paid_before": money_str(inv.paid_amount),
                "adjusted_amount": money_str(adjusted_after_rebate),
                "remaining_before": money_str(rem_before_rebate),
                "remaining_before_current_rebate": money_str(rem_before_rebate),
                "allocated_amount": money_str(alloc_amt),
                "paid_after": money_str(new_paid),
                "remaining_after": money_str(new_rem),
                "total_paid_after": money_str(new_paid),
                "previously_paid_amount": money_str(inv.paid_amount),
                "previous_rebate_entries": prior_rebates.get(inv_id, {}).get("entries", []),
                "current_rebate_snapshot": rebate_info,
                "current_received_amount": money_str(alloc_amt),
                "status_before": inv.status,
                "status_after": new_status,
            }
            confirmed_allocs.append(alloc_detail)
            allocs_by_student.setdefault(stu_id, []).append(alloc_detail)
            updated_invoices.append(
                {
                    "invoice_id": inv.id,
                    "invoice_no": inv.invoice_no,
                    "student_id": stu_id,
                    "academic_year_id": inv.academic_year_id,
                    "academic_year_code": inv.academic_year_code,
                    "total_amount": money_str(inv.total_amount),
                    "paid_amount": money_str(new_paid),
                    "adjusted_amount": money_str(adjusted_after_rebate),
                    "remaining_amount": money_str(new_rem),
                    "status": new_status,
                }
            )

        # 9b. Create single student_advance_credits record & ADVANCE_CREDIT ledger entry if advance_amount > 0
        advance_credit_block: dict[str, Any] | None = None
        advance_student_block: dict[str, Any] | None = None
        if advance_amount > ZERO and norm_adv_student is not None and ledger_adv_year_id is not None:
            adv_st = students_in_school[norm_adv_student]
            credit_id, credit_created_at = self._repo.create_advance_credit_record(
                cur,
                school_id=norm_school,
                student_id=norm_adv_student,
                source_payment_id=payment_id,
                academic_year_id=credit_origin_year_id,
                original_amount=advance_amount,
                created_by=norm_actor,
            )
            adv_running = to_money(running_bal_by_student.get(norm_adv_student, ZERO) - advance_amount)
            running_bal_by_student[norm_adv_student] = adv_running
            self._repo.append_advance_credit_ledger_entry(
                cur,
                school_id=norm_school,
                student_id=norm_adv_student,
                academic_year_id=ledger_adv_year_id,
                amount=advance_amount,
                balance_after=adv_running,
                credit_id=credit_id,
                payment_no=pay_id_res.business_id,
                description=f"Family payment {pay_id_res.business_id} ({mode}) advance credit for student {adv_st.student_code}",
                posted_by=norm_actor,
                posted_at=paid_at + timedelta(microseconds=len(requested_allocs)),
            )
            advance_credit_block = {
                "credit_id": credit_id,
                "student_id": norm_adv_student,
                "source_payment_id": payment_id,
                "payment_no": pay_id_res.business_id,
                "original_amount": money_str(advance_amount),
                "utilized_amount": "0.00",
                "refunded_amount": "0.00",
                "reversed_amount": "0.00",
                "available_amount": money_str(advance_amount),
                "status": "AVAILABLE",
                "created_at": credit_created_at.astimezone(timezone.utc).isoformat(),
            }
            advance_student_block = {
                "student_id": norm_adv_student,
                "student_code": adv_st.student_code,
                "admission_no": adv_st.admission_no,
                "student_name": adv_st.full_name,
                "student_status": adv_st.status,
            }

        # 10. Post-payment outstanding & advance totals & involved student blocks
        after_summaries = self._repo.get_outstanding_summaries_for_students(
            cur, norm_school, all_family_student_ids, current_year_id=current_year_id
        )
        # This query runs after the combined adjustment and payment writes, so these are authoritative.
        fam_out_after = ZERO
        fam_curr_after = ZERO
        fam_prev_after = ZERO
        for sid in all_family_student_ids:
            _c, tot, curr, prev = after_summaries.get(sid, (0, ZERO, ZERO, ZERO))
            fam_out_after = to_money(fam_out_after + tot)
            fam_curr_after = to_money(fam_curr_after + curr)
            fam_prev_after = to_money(fam_prev_after + prev)

        sel_out_after = ZERO
        sel_curr_after = ZERO
        sel_prev_after = ZERO
        involved_set = set(ordered_involved_student_ids)
        student_blocks: list[dict[str, Any]] = []
        for m in dedup_family_members:
            if m.student_id not in involved_set:
                continue
            sid = m.student_id
            _cb, before_tot, before_curr, before_prev = all_summaries.get(sid, (0, ZERO, ZERO, ZERO))
            _ca, after_tot, after_curr, after_prev = after_summaries.get(sid, (0, ZERO, ZERO, ZERO))
            if sid in selected_student_ids_set:
                sel_out_after = to_money(sel_out_after + after_tot)
                sel_curr_after = to_money(sel_curr_after + after_curr)
                sel_prev_after = to_money(sel_prev_after + after_prev)
            s_alloc = alloc_sum_by_student.get(sid, ZERO)
            s_adv = advance_amount if (advance_amount > ZERO and sid == norm_adv_student) else ZERO
            student_blocks.append(
                {
                    "student_id": sid,
                    "student_code": m.student_code,
                    "admission_no": m.admission_no,
                    "student_name": m.student_name,
                    "student_status": m.student_status,
                    "relationship": m.relationship,
                    "current_enrollment": self._build_enrollment_summary_block(enrollments_map.get(sid)),
                    "allocated_total": money_str(s_alloc),
                    "advance_amount": money_str(s_adv),
                    "outstanding_before": money_str(before_tot),
                    "remaining_outstanding": money_str(after_tot),
                    "current_session_outstanding": money_str(after_curr),
                    "previous_session_outstanding": money_str(after_prev),
                    "allocations": allocs_by_student.get(sid, []),
                }
            )

        adv_summary_after = (
            self._repo.get_student_advance_summary(cur, norm_school, norm_adv_student)
            if advance_amount > ZERO and norm_adv_student is not None
            else None
        )

        # 11. Generate single consolidated RECEIPT ID & immutable receipt snapshots
        rcp_id_res = self._id_gen.next_id(cur, norm_school, "RECEIPT", require_active_school=True)
        branding_snapshot = self._branding_svc.build_invoice_snapshot_in_cursor(cur, norm_school)
        eff_payer_name = (payer_name_opt or g_row.full_name)[:150]
        guardian_block = {
            "guardian_id": g_row.id,
            "full_name": g_row.full_name,
            "is_active": True,
        }
        confirmed_at_iso = paid_at.astimezone(timezone.utc).isoformat()
        ref_summary = {
            "payer_name": payer_name_opt,
            "instrument_ref": instrument_ref,
            "instrument_date": inst_date.isoformat() if inst_date else None,
            "bank_name": bank_name,
            "other_mode_description": other_desc,
            "remarks": remarks,
        }
        collector_summary = {
            "actor_id": norm_actor,
            "actor_code": eff_actor_code,
            "actor_name": eff_actor_name,
            "actor_role": norm_role,
        }
        payment_snapshot = {
            "school": {
                "school_id": branding_snapshot["school_id"],
                "school_code": branding_snapshot["school_code"],
                "school_name": branding_snapshot["school_name"],
                "branding_version": branding_snapshot["branding"]["branding_version"],
            },
            "is_family_payment": True,
            "guardian": guardian_block,
            "payer_name": eff_payer_name,
            "students": student_blocks,
            "payment_id": payment_id,
            "payment_no": pay_id_res.business_id,
            "receipt_no": rcp_id_res.business_id,
            "academic_session_attribution": session_attr,
            "received_amount": money_str(total_amount),
            "allocated_amount": money_str(allocated_amount),
            "advance_amount": money_str(advance_amount),
            "advance_student": advance_student_block,
            "advance_credit": advance_credit_block,
            "payment_mode": mode,
            "reference_summary": ref_summary,
            "collected_by": collector_summary,
            "confirmed_at": confirmed_at_iso,
            "manual_verification_declaration": _MANUAL_VERIFICATION_DECLARATION,
            "rebate_entries": [applied_rebates[inv_id] for inv_id in sorted(applied_rebates)],
            "total_rebate_amount": money_str(sum((Decimal(r["amount"]) for r in applied_rebates.values()), ZERO)),
            "total_actual_received_amount": money_str(total_amount),
            "allocations": confirmed_allocs,
        }
        receipt_id = self._repo.create_receipt_record(
            cur,
            school_id=norm_school,
            receipt_no=rcp_id_res.business_id,
            payment_id=payment_id,
            payer_name=eff_payer_name,
            total_amount=total_amount,
            allocation_snapshot=confirmed_allocs,
            branding_snapshot=branding_snapshot,
            payment_snapshot=payment_snapshot,
            issued_by=norm_actor,
            issued_at=paid_at,
        )

        # 12. Audit logs & preview execution update
        self._audit_repo.insert_erp_audit(
            cur,
            school_id=norm_school,
            actor_user_id=norm_actor,
            actor_user_code=eff_actor_code,
            actor_role=norm_role,
            action="PAYMENT_COLLECTED",
            category="PAYMENTS",
            result="SUCCESS",
            severity="INFO",
            entity_type="PAYMENT",
            entity_id=payment_id,
            entity_code=pay_id_res.business_id,
            details={
                "preview_id": norm_preview_id,
                "receipt_id": receipt_id,
                "receipt_no": rcp_id_res.business_id,
                "is_family_payment": True,
                "payer_guardian_id": norm_guardian,
                "selected_student_count": len(selected_student_ids_set),
                "payment_mode": mode,
                "total_amount": money_str(total_amount),
                "allocated_amount": money_str(allocated_amount),
                "advance_amount": money_str(advance_amount),
                "advance_student_id": norm_adv_student,
                "advance_credit_id": advance_credit_block["credit_id"] if advance_credit_block else None,
                "academic_year_id": session_attr["academic_year_id"],
                "is_mixed_session": session_attr["is_mixed_session"],
            },
            ip_address=ip_address,
            request_id=request_id,
        )
        if advance_credit_block is not None and norm_adv_student is not None:
            self._audit_repo.insert_erp_audit(
                cur,
                school_id=norm_school,
                actor_user_id=norm_actor,
                actor_user_code=eff_actor_code,
                actor_role=norm_role,
                action="ADVANCE_CREDIT_CREATED",
                category="PAYMENTS",
                result="SUCCESS",
                severity="INFO",
                entity_type="STUDENT_ADVANCE_CREDIT",
                entity_id=advance_credit_block["credit_id"],
                entity_code=pay_id_res.business_id,
                details={
                    "student_id": norm_adv_student,
                    "source_payment_id": payment_id,
                    "is_family_payment": True,
                    "payer_guardian_id": norm_guardian,
                    "original_amount": money_str(advance_amount),
                },
                ip_address=ip_address,
                request_id=request_id,
            )
        self._audit_repo.insert_erp_audit(
            cur,
            school_id=norm_school,
            actor_user_id=norm_actor,
            actor_user_code=eff_actor_code,
            actor_role=norm_role,
            action="RECEIPT_ISSUED",
            category="PAYMENTS",
            result="SUCCESS",
            severity="INFO",
            entity_type="RECEIPT",
            entity_id=receipt_id,
            entity_code=rcp_id_res.business_id,
            details={
                "payment_id": payment_id,
                "payment_no": pay_id_res.business_id,
                "is_family_payment": True,
                "payer_guardian_id": norm_guardian,
                "selected_student_count": len(selected_student_ids_set),
                "total_amount": money_str(total_amount),
                "advance_amount": money_str(advance_amount),
            },
            ip_address=ip_address,
            request_id=request_id,
        )

        self._repo.mark_preview_executed(
            cur,
            school_id=norm_school,
            preview_id=norm_preview_id,
            idempotency_key=idem_key,
            payment_id=payment_id,
            executed_at=paid_at,
        )

        response_payload = {
            "payment_id": payment_id,
            "payment_no": pay_id_res.business_id,
            "receipt_id": receipt_id,
            "receipt_no": rcp_id_res.business_id,
            "status": "COMPLETED",
            "is_family_payment": True,
            "guardian": guardian_block,
            "selected_student_count": len(selected_student_ids_set),
            "payment_mode": mode,
            "total_received_amount": money_str(total_amount),
            "allocated_amount": money_str(allocated_amount),
            "advance_amount": money_str(advance_amount),
            "advance_student": advance_student_block,
            "advance_credit": advance_credit_block,
            "payer_name": eff_payer_name,
            "reference_summary": ref_summary,
            "students": student_blocks,
            "allocations": confirmed_allocs,
            "updated_invoices": updated_invoices,
            "updated_selected_outstanding": {
                "total_outstanding": money_str(sel_out_after),
                "current_session_outstanding": money_str(sel_curr_after),
                "previous_session_outstanding": money_str(sel_prev_after),
            },
            "updated_family_outstanding": {
                "eligible_student_count": len(all_family_student_ids),
                "total_outstanding": money_str(fam_out_after),
                "current_session_outstanding": money_str(fam_curr_after),
                "previous_session_outstanding": money_str(fam_prev_after),
            },
            "updated_advance_student_balance": (
                {
                    "student_id": norm_adv_student,
                    "credit_count": adv_summary_after.credit_count,
                    "total_original_amount": money_str(adv_summary_after.total_original_amount),
                    "total_available_advance": money_str(adv_summary_after.total_available_advance),
                }
                if adv_summary_after is not None and norm_adv_student is not None
                else None
            ),
            "academic_session_attribution": session_attr,
            "confirmed_at": confirmed_at_iso,
            "confirmed_by": collector_summary,
            "manual_verification_notice": _MANUAL_VERIFICATION_DECLARATION,
            "preview_id": norm_preview_id,
            "idempotency_key": idem_key,
            "idempotent_replay": False,
        }

        self._repo.complete_idempotency_key(
            cur,
            school_id=norm_school,
            idempotency_row_id=idem_row_id,
            payment_id=payment_id,
            response_status=201,
            response_body=response_payload,
        )
        return response_payload, 201

    def get_student_advance_balance(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        student_id: str,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Return authoritative student_advance_credits totals, paginated credits, and utilization history."""
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = require_non_empty_str(actor_role, "actor_role", 30).upper()
        norm_student = parse_uuid(student_id, "student_id")
        safe_limit = parse_positive_int(limit, "limit", minimum=1, maximum=100)
        safe_offset = parse_positive_int(offset, "offset", minimum=0, maximum=100000)

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                student = self._repo.get_student_payment_identity(cur, norm_school, norm_student)
                if student is None:
                    raise NotFoundError("Student not found for this school.", error_code="STUDENT_NOT_FOUND")
                current_session = self._repo.get_current_academic_session(cur, norm_school)
                enrollment = self._repo.get_current_student_enrollment(cur, norm_school, norm_student)
                summary = self._repo.get_student_advance_summary(cur, norm_school, norm_student)
                rows = self._repo.list_student_advance_credits(
                    cur, norm_school, norm_student, limit=safe_limit, offset=safe_offset
                )
                credit_apps = self._repo.list_applications_for_credits(
                    cur, norm_school, [c.id for c in rows]
                )
                util_total_count = self._repo.count_student_advance_applications(
                    cur, norm_school, norm_student
                )
                util_rows = self._repo.list_student_advance_applications(
                    cur, norm_school, norm_student, limit=safe_limit, offset=safe_offset
                )

        def _serialize_app(a: AdvanceCreditApplicationDetailRow) -> dict[str, Any]:
            can_view_source_pay = (norm_role != "CASHIER") or (
                a.source_collected_by == norm_actor and a.source_collected_by_role == "CASHIER"
            )
            settlement_no = None
            clean_remarks = a.remarks
            if a.remarks and a.remarks.startswith("[") and "]" in a.remarks:
                end_idx = a.remarks.find("]")
                settlement_no = a.remarks[1:end_idx]
                rest = a.remarks[end_idx + 1 :].strip()
                clean_remarks = rest or None
            return {
                "application_id": a.id,
                "credit_id": a.advance_credit_id,
                "invoice_id": a.invoice_id,
                "invoice_no": a.invoice_no,
                "academic_year": {
                    "id": a.academic_year_id,
                    "year_code": a.academic_year_code,
                    "name": a.academic_year_name,
                },
                "applied_amount": money_str(a.applied_amount),
                "settlement_reference": settlement_no,
                "remarks": clean_remarks,
                "applied_by": a.applied_by,
                "applied_at": a.applied_at.astimezone(timezone.utc).isoformat(),
                "source_payment_restricted": not can_view_source_pay,
                "source_payment": (
                    {"payment_id": a.source_payment_id, "payment_no": a.source_payment_no}
                    if can_view_source_pay
                    else None
                ),
            }

        apps_by_credit: dict[str, list[dict[str, Any]]] = {}
        for app_row in credit_apps:
            apps_by_credit.setdefault(app_row.advance_credit_id, []).append(_serialize_app(app_row))

        credits: list[dict[str, Any]] = []
        for c in rows:
            avail = (
                max(
                    ZERO,
                    to_money(c.original_amount - c.utilized_amount - c.refunded_amount - c.reversed_amount),
                )
                if c.status == "AVAILABLE"
                else ZERO
            )
            can_view_source = (norm_role != "CASHIER") or (
                c.collected_by == norm_actor and c.collected_by_role == "CASHIER"
            )
            source_payment_block = (
                {
                    "payment_id": c.source_payment_id,
                    "payment_no": c.payment_no,
                    "receipt_id": c.receipt_id,
                    "receipt_no": c.receipt_no,
                    "payment_mode": c.payment_mode,
                    "payment_status": c.payment_status,
                    "paid_at": c.payment_paid_at.astimezone(timezone.utc).isoformat(),
                    "collected_by_role": c.collected_by_role,
                    "collector_name": c.collector_name,
                }
                if can_view_source
                else None
            )
            credits.append(
                {
                    "credit_id": c.id,
                    "student_id": c.student_id,
                    "status": c.status,
                    "original_amount": money_str(c.original_amount),
                    "utilized_amount": money_str(c.utilized_amount),
                    "refunded_amount": money_str(c.refunded_amount),
                    "reversed_amount": money_str(c.reversed_amount),
                    "available_amount": money_str(avail),
                    "academic_year": (
                        {
                            "id": c.academic_year_id,
                            "year_code": c.academic_year_code,
                            "name": c.academic_year_name,
                        }
                        if c.academic_year_id is not None
                        else None
                    ),
                    "carries_forward_across_sessions": True,
                    "created_at": c.created_at.astimezone(timezone.utc).isoformat(),
                    "source_payment_restricted": not can_view_source,
                    "source_payment": source_payment_block,
                    "applications": apps_by_credit.get(c.id, []),
                }
            )

        utilization_history = [_serialize_app(u) for u in util_rows]
        return {
            "student": {
                **_build_student_summary(student, current_session, enrollment),
                "student_status": student.status,
                "advance_collection_eligible": student.status == "ACTIVE",
            },
            "authoritative_source": "student_advance_credits",
            "history_scope": "AGGREGATE_BALANCE_ALL_OWN_DETAILS_ONLY" if norm_role == "CASHIER" else "SCHOOL_WIDE",
            "summary": {
                "is_complete_total": True,
                "credit_count": summary.credit_count,
                "available_credit_count": summary.available_credit_count,
                "total_original_amount": money_str(summary.total_original_amount),
                "total_utilized_amount": money_str(summary.total_utilized_amount),
                "total_refunded_amount": money_str(summary.total_refunded_amount),
                "total_reversed_amount": money_str(summary.total_reversed_amount),
                "total_available_advance": money_str(summary.total_available_advance),
                "available_balance": money_str(summary.total_available_advance),
            },
            "credits": credits,
            "pagination": {
                "limit": safe_limit,
                "offset": safe_offset,
                "total_count": summary.credit_count,
                "returned_count": len(credits),
                "has_more": (safe_offset + len(credits)) < summary.credit_count,
            },
            "utilization_history": utilization_history,
            "utilization_pagination": {
                "limit": safe_limit,
                "offset": safe_offset,
                "total_count": util_total_count,
                "returned_count": len(utilization_history),
                "has_more": (safe_offset + len(utilization_history)) < util_total_count,
            },
        }

    # -----------------------------------------------------------------------
    # Step 9D.6 — Advance Utilization Preview & Atomic Execution
    # -----------------------------------------------------------------------

    @staticmethod
    def _compute_utilization_state_fingerprint(
        *,
        school_id: str,
        student_id: str,
        student_status: str,
        total_available_advance: Decimal,
        total_outstanding: Decimal,
        credits: list[StudentAdvanceCreditRow],
        reserved_refunds: dict[str, Decimal],
        inv_rows: list[OutstandingInvoiceRow],
    ) -> str:
        fp_credits = []
        for c in sorted(credits, key=lambda r: r.id):
            raw_avail = max(
                ZERO,
                to_money(c.original_amount - c.utilized_amount - c.refunded_amount - c.reversed_amount),
            )
            res_ref = reserved_refunds.get(c.source_payment_id, ZERO)
            eff_avail = max(ZERO, to_money(raw_avail - res_ref))
            fp_credits.append(
                {
                    "credit_id": c.id,
                    "student_id": c.student_id,
                    "status": c.status,
                    "payment_status": c.payment_status,
                    "original_amount": money_str(c.original_amount),
                    "utilized_amount": money_str(c.utilized_amount),
                    "refunded_amount": money_str(c.refunded_amount),
                    "reversed_amount": money_str(c.reversed_amount),
                    "reserved_refund_amount": money_str(res_ref),
                    "effective_available_amount": money_str(eff_avail),
                    "updated_at": c.updated_at.astimezone(timezone.utc).isoformat() if c.updated_at else None,
                }
            )
        fp_invoices = []
        for inv in sorted(inv_rows, key=lambda r: r.id):
            rem_inv = max(ZERO, to_money(inv.total_amount - inv.paid_amount - inv.adjusted_amount))
            fp_invoices.append(
                {
                    "invoice_id": inv.id,
                    "student_id": inv.student_id,
                    "academic_year_id": inv.academic_year_id,
                    "status": inv.status,
                    "total_amount": money_str(inv.total_amount),
                    "paid_amount": money_str(inv.paid_amount),
                    "adjusted_amount": money_str(inv.adjusted_amount),
                    "remaining_amount": money_str(rem_inv),
                    "updated_at": inv.updated_at.astimezone(timezone.utc).isoformat(),
                }
            )
        fp_obj = {
            "operation": "ADVANCE_UTILIZATION",
            "school_id": school_id,
            "student_id": student_id,
            "student_status": student_status,
            "total_available_advance": money_str(total_available_advance),
            "total_outstanding": money_str(total_outstanding),
            "credits": fp_credits,
            "invoices": fp_invoices,
        }
        return hashlib.sha256(
            json.dumps(fp_obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()

    @staticmethod
    def _compute_utilization_preview_hash(
        *,
        school_id: str,
        created_by: str,
        created_by_role: str,
        student_id: str,
        remarks: str | None,
        allocations: list[tuple[str, str, Decimal]],
        total_utilized: Decimal,
        state_fingerprint: str,
    ) -> str:
        canonical_allocs = [
            {
                "advance_credit_id": cid,
                "invoice_id": iid,
                "amount": money_str(amt),
            }
            for cid, iid, amt in sorted(allocations, key=lambda x: (x[0], x[1]))
        ]
        obj = {
            "operation": "ADVANCE_UTILIZATION",
            "school_id": school_id,
            "created_by": created_by,
            "created_by_role": created_by_role,
            "student_id": student_id,
            "remarks": remarks,
            "total_advance_utilized": money_str(total_utilized),
            "allocations": canonical_allocs,
            "state_fingerprint": state_fingerprint,
        }
        return hashlib.sha256(
            json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()

    def preview_advance_utilization(
        self,
        *,
        school_id: str,
        payload: dict[str, Any],
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Validate explicit student advance credit utilization across invoices under snapshot isolation."""
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = require_non_empty_str(actor_role, "actor_role", 30).upper()

        _validate_request_keys(payload, ALLOWED_ADVANCE_UTIL_PREVIEW_FIELDS, "advance_utilization_preview")

        norm_student = parse_uuid(payload.get("student_id"), "student_id")
        remarks = _clean_optional_text(payload.get("remarks"), "remarks", max_length=500)

        raw_allocs = payload.get("allocations")
        if not isinstance(raw_allocs, list) or not raw_allocs:
            raise ValidationError(
                "Field 'allocations' must be a non-empty list of explicit credit-to-invoice allocations.",
                error_code="EMPTY_ALLOCATIONS",
            )
        if len(raw_allocs) > self._max_allocations:
            raise ValidationError(
                f"Maximum {self._max_allocations} advance credit allocations are allowed per preview.",
                error_code="TOO_MANY_ALLOCATIONS",
            )

        requested_pairs: list[tuple[str, str, Decimal]] = []
        seen_pairs: set[tuple[str, str]] = set()
        requested_by_credit: dict[str, Decimal] = {}
        requested_by_invoice: dict[str, Decimal] = {}
        total_utilized = ZERO

        for idx, item in enumerate(raw_allocs):
            _validate_request_keys(item, ALLOWED_ADVANCE_UTIL_ALLOCATION_FIELDS, f"allocations[{idx}]")
            raw_ac = item.get("advance_credit_id")
            raw_c = item.get("credit_id")
            if raw_ac is not None and raw_c is not None and str(raw_ac).strip().lower() != str(raw_c).strip().lower():
                raise ValidationError(
                    f"Conflicting 'advance_credit_id' and 'credit_id' in allocations[{idx}].",
                    error_code="CONFLICTING_CREDIT_ID",
                )
            cid = parse_uuid(raw_ac if raw_ac is not None else raw_c, f"allocations[{idx}].advance_credit_id")
            iid = parse_uuid(item.get("invoice_id"), f"allocations[{idx}].invoice_id")
            pair = (cid, iid)
            if pair in seen_pairs:
                raise ValidationError(
                    f"Duplicate (advance_credit_id, invoice_id) pair in allocations[{idx}].",
                    error_code="DUPLICATE_ADVANCE_ALLOCATION",
                )
            seen_pairs.add(pair)
            amt = _parse_strict_positive_money(item.get("amount"), f"allocations[{idx}].amount")
            requested_pairs.append((cid, iid, amt))
            requested_by_credit[cid] = to_money(requested_by_credit.get(cid, ZERO) + amt)
            requested_by_invoice[iid] = to_money(requested_by_invoice.get(iid, ZERO) + amt)
            total_utilized = to_money(total_utilized + amt)

        ordered_credit_ids = sorted(requested_by_credit.keys())
        ordered_invoice_ids = sorted(requested_by_invoice.keys())

        if "source_credit_ids" in payload and payload.get("source_credit_ids") is not None:
            raw_scids = payload.get("source_credit_ids")
            if not isinstance(raw_scids, list) or not raw_scids:
                raise ValidationError("Field 'source_credit_ids' must be a non-empty list when provided.")
            explicit_cids = sorted({parse_uuid(x, "source_credit_ids[]") for x in raw_scids})
            if explicit_cids != ordered_credit_ids:
                raise ValidationError(
                    "Field 'source_credit_ids' does not match credits referenced in 'allocations'.",
                    error_code="CREDIT_SELECTION_MISMATCH",
                )
        if "invoice_ids" in payload and payload.get("invoice_ids") is not None:
            raw_iids = payload.get("invoice_ids")
            if not isinstance(raw_iids, list) or not raw_iids:
                raise ValidationError("Field 'invoice_ids' must be a non-empty list when provided.")
            explicit_iids = sorted({parse_uuid(x, "invoice_ids[]") for x in raw_iids})
            if explicit_iids != ordered_invoice_ids:
                raise ValidationError(
                    "Field 'invoice_ids' does not match invoices referenced in 'allocations'.",
                    error_code="INVOICE_SELECTION_MISMATCH",
                )

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ;")

                student = self._repo.get_student_payment_identity(cur, norm_school, norm_student)
                if student is None:
                    raise NotFoundError("Student not found for this school.", error_code="STUDENT_NOT_FOUND")
                current_session = self._repo.get_current_academic_session(cur, norm_school)
                current_year_id = current_session.id if current_session else None
                enrollment = self._repo.get_current_student_enrollment(cur, norm_school, norm_student)

                _, total_out_before, _, _ = self._repo.get_student_outstanding_summary(
                    cur, norm_school, norm_student, current_year_id=current_year_id
                )
                adv_summary_before = self._repo.get_student_advance_summary(cur, norm_school, norm_student)

                credits = self._repo.get_advance_credits_by_ids(
                    cur, norm_school, ordered_credit_ids, for_update=False
                )
                credit_by_id = {c.id: c for c in credits}
                for cid in ordered_credit_ids:
                    if cid not in credit_by_id:
                        raise NotFoundError(
                            f"Advance credit '{cid}' not found for this school.",
                            error_code="ADVANCE_CREDIT_NOT_FOUND",
                        )

                reserved_refunds = self._repo.get_reserved_advance_refunds_by_payment(
                    cur, norm_school, [c.source_payment_id for c in credits]
                )

                credit_previews: list[dict[str, Any]] = []
                for cid in ordered_credit_ids:
                    c = credit_by_id[cid]
                    if c.student_id != norm_student:
                        raise ValidationError(
                            "Selected advance credit belongs to a different student; cross-student utilization is prohibited.",
                            error_code="CROSS_STUDENT_ADVANCE_PROHIBITED",
                        )
                    if c.status != "AVAILABLE":
                        raise ValidationError(
                            f"Advance credit '{c.id}' has status '{c.status}' and cannot be utilized.",
                            error_code="ADVANCE_CREDIT_NOT_AVAILABLE",
                        )
                    if c.payment_status not in ("COMPLETED", "PARTIALLY_REFUNDED"):
                        raise ValidationError(
                            f"Advance credit source payment has status '{c.payment_status}' and cannot be utilized.",
                            error_code="ADVANCE_CREDIT_SOURCE_INVALID",
                        )
                    raw_avail = max(
                        ZERO,
                        to_money(c.original_amount - c.utilized_amount - c.refunded_amount - c.reversed_amount),
                    )
                    res_ref = reserved_refunds.get(c.source_payment_id, ZERO)
                    eff_avail = max(ZERO, to_money(raw_avail - res_ref))
                    req_amt = requested_by_credit[cid]
                    if req_amt > eff_avail:
                        msg = (
                            f"Requested utilization {money_str(req_amt)} exceeds utilizable balance {money_str(eff_avail)} "
                            f"(after {money_str(res_ref)} reserved for pending refunds) for credit '{c.id}'."
                            if res_ref > ZERO
                            else f"Requested utilization {money_str(req_amt)} exceeds available balance {money_str(eff_avail)} for credit '{c.id}'."
                        )
                        raise ValidationError(msg, error_code="INSUFFICIENT_ADVANCE_BALANCE")
                    proj_after = to_money(eff_avail - req_amt)
                    credit_previews.append(
                        {
                            "credit_id": c.id,
                            "student_id": c.student_id,
                            "origin_academic_year": (
                                {
                                    "id": c.academic_year_id,
                                    "year_code": c.academic_year_code,
                                    "name": c.academic_year_name,
                                }
                                if c.academic_year_id is not None
                                else None
                            ),
                            "original_amount": money_str(c.original_amount),
                            "utilized_before": money_str(c.utilized_amount),
                            "reserved_for_pending_refund": money_str(res_ref),
                            "available_before": money_str(eff_avail),
                            "utilized_in_preview": money_str(req_amt),
                            "projected_available_after": money_str(proj_after),
                            "projected_status_after": "EXHAUSTED" if to_money(raw_avail - req_amt) == ZERO else "AVAILABLE",
                        }
                    )

                inv_rows = self._repo.get_invoices_by_ids(
                    cur, norm_school, ordered_invoice_ids, for_update=False
                )
                inv_by_id = {inv.id: inv for inv in inv_rows}
                for iid in ordered_invoice_ids:
                    if iid not in inv_by_id:
                        raise NotFoundError(
                            f"Invoice '{iid}' not found for this school.",
                            error_code="INVOICE_NOT_FOUND",
                        )

                distinct_sessions: dict[str, dict[str, str]] = {}
                invoice_previews: list[dict[str, Any]] = []
                for iid in ordered_invoice_ids:
                    inv = inv_by_id[iid]
                    if inv.student_id != norm_student:
                        raise ValidationError(
                            f"Invoice '{inv.invoice_no}' belongs to a different student; cross-student utilization is prohibited.",
                            error_code="INVOICE_STUDENT_MISMATCH",
                        )
                    if inv.status in ("DRAFT", "VOID"):
                        raise ValidationError(
                            f"Invoice '{inv.invoice_no}' has status '{inv.status}' and cannot receive advance application.",
                            error_code="INVOICE_NOT_COLLECTIBLE",
                        )
                    rem_before = max(ZERO, to_money(inv.total_amount - inv.paid_amount - inv.adjusted_amount))
                    if inv.status == "PAID" or rem_before <= ZERO:
                        raise ValidationError(
                            f"Invoice '{inv.invoice_no}' is already settled with zero remaining balance.",
                            error_code="INVOICE_ALREADY_SETTLED",
                        )
                    req_inv_amt = requested_by_invoice[iid]
                    if req_inv_amt > rem_before:
                        raise ValidationError(
                            f"Total advance applied ({money_str(req_inv_amt)}) exceeds remaining balance {money_str(rem_before)} for invoice '{inv.invoice_no}'.",
                            error_code="ALLOCATION_EXCEEDS_BALANCE",
                        )
                    rem_after = to_money(rem_before - req_inv_amt)
                    is_prev = bool(current_year_id is not None and inv.academic_year_id != current_year_id)
                    distinct_sessions[inv.academic_year_id] = {
                        "id": inv.academic_year_id,
                        "year_code": inv.academic_year_code,
                        "name": inv.academic_year_name,
                    }
                    invoice_previews.append(
                        {
                            "invoice_id": inv.id,
                            "invoice_no": inv.invoice_no,
                            "academic_year_id": inv.academic_year_id,
                            "academic_year_code": inv.academic_year_code,
                            "academic_year_name": inv.academic_year_name,
                            "is_previous_session": is_prev,
                            "status_before": inv.status,
                            "projected_status_after": "PAID" if rem_after == ZERO else "PARTIAL",
                            "invoice_total_amount": money_str(inv.total_amount),
                            "paid_amount": money_str(inv.paid_amount),
                            "adjusted_before": money_str(inv.adjusted_amount),
                            "projected_adjusted_after": money_str(to_money(inv.adjusted_amount + req_inv_amt)),
                            "remaining_before": money_str(rem_before),
                            "advance_applied_amount": money_str(req_inv_amt),
                            "projected_remaining_after": money_str(rem_after),
                            "is_estimate": True,
                        }
                    )

                alloc_details = [
                    {
                        "advance_credit_id": cid,
                        "invoice_id": iid,
                        "invoice_no": inv_by_id[iid].invoice_no,
                        "academic_year_id": inv_by_id[iid].academic_year_id,
                        "academic_year_code": inv_by_id[iid].academic_year_code,
                        "amount": money_str(amt),
                    }
                    for cid, iid, amt in sorted(requested_pairs, key=lambda x: (x[0], x[1]))
                ]

                session_attribution = _build_session_attribution(distinct_sessions, current_year_id=current_year_id)
                total_adv_before = adv_summary_before.total_available_advance
                proj_adv_after = max(ZERO, to_money(total_adv_before - total_utilized))
                proj_out_after = max(ZERO, to_money(total_out_before - total_utilized))

                state_fingerprint = self._compute_utilization_state_fingerprint(
                    school_id=norm_school,
                    student_id=norm_student,
                    student_status=student.status,
                    total_available_advance=total_adv_before,
                    total_outstanding=total_out_before,
                    credits=credits,
                    reserved_refunds=reserved_refunds,
                    inv_rows=inv_rows,
                )
                preview_hash = self._compute_utilization_preview_hash(
                    school_id=norm_school,
                    created_by=norm_actor,
                    created_by_role=norm_role,
                    student_id=norm_student,
                    remarks=remarks,
                    allocations=requested_pairs,
                    total_utilized=total_utilized,
                    state_fingerprint=state_fingerprint,
                )

                preview_payload = {
                    "operation": "ADVANCE_UTILIZATION",
                    "request_params": {
                        "student_id": norm_student,
                        "remarks": remarks,
                        "total_advance_utilized": money_str(total_utilized),
                    },
                    "allocations": alloc_details,
                    "academic_session_attribution": session_attribution,
                    "state_fingerprint": state_fingerprint,
                    "manual_confirmation_required": True,
                }

                self._repo.expire_stale_previews(cur, norm_school, limit=200)
                expires_at = datetime.now(timezone.utc) + timedelta(seconds=self._preview_ttl)
                batch = self._repo.create_payment_preview_batch(
                    cur,
                    school_id=norm_school,
                    created_by=norm_actor,
                    created_by_role=norm_role,
                    primary_student_id=norm_student,
                    advance_student_id=None,
                    payment_mode="ADVANCE_UTILIZATION",
                    total_amount=total_utilized,
                    allocated_amount=total_utilized,
                    advance_amount=ZERO,
                    preview_hash=preview_hash,
                    state_fingerprint=state_fingerprint,
                    preview_payload=preview_payload,
                    preview_expires_at=expires_at,
                )

                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=norm_school,
                    actor_user_id=norm_actor,
                    actor_user_code=actor_code,
                    actor_role=norm_role,
                    action="ADVANCE_UTILIZATION_PREVIEW_CREATED",
                    category="PAYMENTS",
                    result="SUCCESS",
                    severity="INFO",
                    entity_type="PAYMENT_PREVIEW_BATCH",
                    entity_id=batch.id,
                    entity_code="ADVANCE_UTILIZATION",
                    details={
                        "student_id": norm_student,
                        "total_advance_utilized": money_str(total_utilized),
                        "credit_count": len(credit_previews),
                        "invoice_count": len(invoice_previews),
                        "fresh_collection_amount": "0.00",
                    },
                    ip_address=ip_address,
                    request_id=request_id,
                )

        return {
            "preview_id": batch.id,
            "preview_hash": batch.preview_hash,
            "state_fingerprint": batch.state_fingerprint,
            "expires_at": batch.preview_expires_at.astimezone(timezone.utc).isoformat(),
            "preview_ttl_seconds": self._preview_ttl,
            "status": batch.status,
            "created_by": batch.created_by,
            "created_by_role": batch.created_by_role,
            "operation": "ADVANCE_UTILIZATION",
            "student": {
                **_build_student_summary(student, current_session, enrollment),
                "student_status": student.status,
            },
            "fresh_collection_amount": "0.00",
            "total_advance_utilized": money_str(total_utilized),
            "total_available_advance_before": money_str(total_adv_before),
            "projected_remaining_available_advance": money_str(proj_adv_after),
            "total_outstanding_before": money_str(total_out_before),
            "projected_remaining_outstanding": money_str(proj_out_after),
            "is_estimate": True,
            "manual_confirmation": {
                "required": True,
                "confirmed": False,
                "notice": _ZERO_CASH_UTILIZATION_NOTICE,
            },
            "selected_credits": credit_previews,
            "invoices": invoice_previews,
            "allocations": alloc_details,
            "academic_session_attribution": session_attribution,
            "remarks": remarks,
        }

    def utilize_advance_credits(
        self,
        *,
        school_id: str,
        payload: dict[str, Any],
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> tuple[dict[str, Any], int]:
        """Atomically utilize student advance credits without creating fake payments or cash receipts."""
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = require_non_empty_str(actor_role, "actor_role", 30).upper()

        _validate_request_keys(payload, ALLOWED_ADVANCE_UTILIZE_FIELDS, "advance_utilization_confirmation")

        norm_preview_id = parse_uuid(payload.get("preview_id"), "preview_id")
        preview_hash = require_non_empty_str(payload.get("preview_hash"), "preview_hash", 64).lower()
        idem_key = require_non_empty_str(payload.get("idempotency_key"), "idempotency_key", 120)
        if _CONTROL_CHARS_RE.search(idem_key):
            raise ValidationError("Field 'idempotency_key' contains invalid control characters.")

        conf_flags = [
            payload.get(k)
            for k in ("confirmed_utilization", "confirm_utilization", "confirmed")
            if k in payload and payload.get(k) is not None
        ]
        if not conf_flags or any(v is not True for v in conf_flags):
            raise ValidationError(
                "Explicit utilization confirmation (confirmed_utilization: true) is required.",
                error_code="CONFIRMATION_REQUIRED",
            )

        # Namespace isolation so collection & utilization idempotency keys never collide
        idem_digest = hashlib.sha256(idem_key.encode("utf-8")).hexdigest()
        db_idem_key = f"__ADV_UTIL__:{idem_digest}"
        request_hash = hashlib.sha256(
            json.dumps(
                {
                    "operation": "ADVANCE_UTILIZATION",
                    "school_id": norm_school,
                    "preview_id": norm_preview_id,
                    "preview_hash": preview_hash,
                    "confirmed_utilization": True,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    # 1. Re-verify actor active status inside caller's school
                    actor_info = self._repo.get_actor_display_info(cur, norm_school, norm_actor, norm_role)
                    if actor_info is None:
                        raise ForbiddenError(
                            "Authenticated actor is not active for this school.",
                            error_code="ACTOR_INACTIVE",
                        )
                    eff_actor_name, db_actor_code = actor_info
                    eff_actor_code = actor_code or db_actor_code

                    # 2. Namespaced atomic idempotency reservation / replay
                    server_now = self._repo.get_server_timestamp(cur)
                    idem_row_id = self._repo.reserve_idempotency_key(
                        cur,
                        school_id=norm_school,
                        idempotency_key=db_idem_key,
                        request_hash=request_hash,
                        expires_at=server_now + timedelta(hours=24),
                    )
                    if idem_row_id is None:
                        existing = self._repo.get_idempotency_key(cur, norm_school, db_idem_key, for_update=True)
                        if existing is None:
                            raise ConflictError(
                                "Idempotency state changed concurrently; retry.",
                                error_code="IDEMPOTENCY_CONFLICT",
                            )
                        if existing.response_body is not None:
                            cby = existing.response_body.get("confirmed_by") or {}
                            if (cby.get("actor_id"), cby.get("actor_role")) != (norm_actor, norm_role):
                                raise ForbiddenError(
                                    "Idempotency key belongs to another actor; cached response access denied.",
                                    error_code="IDEMPOTENCY_ACTOR_MISMATCH",
                                )
                        if existing.request_hash != request_hash:
                            raise ConflictError(
                                "Idempotency key was already used with a different advance utilization request.",
                                error_code="IDEMPOTENCY_CONFLICT",
                            )
                        if existing.response_status == 201 and existing.response_body is not None:
                            replay_body = dict(existing.response_body)
                            replay_body["idempotent_replay"] = True
                            replay_body["replay_note"] = (
                                "Original committed advance utilization settlement returned from idempotency cache."
                            )
                            return replay_body, 200
                        raise ConflictError(
                            "Existing idempotency key cannot be replayed; generate a new idempotency_key.",
                            error_code="IDEMPOTENCY_CONFLICT",
                        )

                    # 3. Lock & revalidate persisted ADVANCE_UTILIZATION preview batch
                    batch = self._repo.get_preview_batch_by_id(cur, norm_school, norm_preview_id, for_update=True)
                    if batch is None:
                        raise NotFoundError("Advance utilization preview not found for this school.", error_code="PREVIEW_NOT_FOUND")
                    if batch.payment_mode != "ADVANCE_UTILIZATION":
                        raise ValidationError(
                            "Preview batch is not an ADVANCE_UTILIZATION preview.",
                            error_code="INVALID_PREVIEW_PAYLOAD",
                        )
                    if batch.created_by != norm_actor or batch.created_by_role != norm_role:
                        raise ForbiddenError(
                            "Advance utilization preview is bound to a different authenticated creator.",
                            error_code="PREVIEW_ACTOR_MISMATCH",
                        )
                    if batch.status == "EXECUTED":
                        raise ConflictError(
                            "Advance utilization preview has already been executed.",
                            error_code="PREVIEW_ALREADY_EXECUTED",
                        )
                    if batch.status != "PREVIEWED":
                        raise ConflictError(
                            f"Advance utilization preview cannot be executed (status: {batch.status}).",
                            error_code="PREVIEW_EXPIRED" if batch.status == "EXPIRED" else "PREVIEW_NOT_EXECUTABLE",
                        )
                    if batch.preview_expires_at < server_now:
                        raise ConflictError(
                            "Advance utilization preview has expired; please generate a new preview.",
                            error_code="PREVIEW_EXPIRED",
                        )
                    if batch.preview_hash.lower() != preview_hash:
                        raise ConflictError(
                            "Preview hash does not match the stored preview batch.",
                            error_code="PREVIEW_HASH_MISMATCH",
                        )

                    req_p = batch.preview_payload.get("request_params")
                    stored_allocs = batch.preview_payload.get("allocations")
                    if not isinstance(req_p, dict) or not isinstance(stored_allocs, list) or not stored_allocs:
                        raise ValidationError("Stored utilization preview payload is malformed.", error_code="INVALID_PREVIEW_PAYLOAD")

                    norm_student = parse_uuid(req_p.get("student_id"), "student_id")
                    if norm_student != batch.primary_student_id:
                        raise ValidationError("Preview student binding mismatch.", error_code="INVALID_PREVIEW_PAYLOAD")
                    remarks = _clean_optional_text(req_p.get("remarks"), "remarks", max_length=500)
                    total_utilized = _parse_strict_positive_money(req_p.get("total_advance_utilized"), "total_advance_utilized")
                    if total_utilized != batch.total_amount:
                        raise ValidationError("Stored utilization total mismatch.", error_code="INVALID_PREVIEW_PAYLOAD")

                    requested_pairs: list[tuple[str, str, Decimal]] = []
                    seen_pairs: set[tuple[str, str]] = set()
                    requested_by_credit: dict[str, Decimal] = {}
                    requested_by_invoice: dict[str, Decimal] = {}
                    alloc_sum = ZERO
                    for item in stored_allocs:
                        cid = parse_uuid(item.get("advance_credit_id"), "advance_credit_id")
                        iid = parse_uuid(item.get("invoice_id"), "invoice_id")
                        if (cid, iid) in seen_pairs:
                            raise ValidationError("Duplicate credit/invoice pair in preview.", error_code="DUPLICATE_ADVANCE_ALLOCATION")
                        seen_pairs.add((cid, iid))
                        amt = _parse_strict_positive_money(item.get("amount"), "amount")
                        requested_pairs.append((cid, iid, amt))
                        requested_by_credit[cid] = to_money(requested_by_credit.get(cid, ZERO) + amt)
                        requested_by_invoice[iid] = to_money(requested_by_invoice.get(iid, ZERO) + amt)
                        alloc_sum = to_money(alloc_sum + amt)
                    if alloc_sum != total_utilized:
                        raise ValidationError("Stored allocation total mismatch.", error_code="INVALID_PREVIEW_PAYLOAD")

                    ordered_credit_ids = sorted(requested_by_credit.keys())
                    ordered_invoice_ids = sorted(requested_by_invoice.keys())

                    # 4-6. Deterministic deadlock-free lock order:
                    #      students (FOR UPDATE) -> source payments (FOR SHARE) -> advance credits (FOR UPDATE) -> invoices (FOR UPDATE)
                    self._repo.lock_students_for_update(cur, norm_school, [norm_student])

                    student = self._repo.get_student_payment_identity(cur, norm_school, norm_student)
                    if student is None:
                        raise NotFoundError("Student not found for this school.", error_code="STUDENT_NOT_FOUND")
                    current_session = self._repo.get_current_academic_session(cur, norm_school)
                    current_year_id = current_session.id if current_session else None
                    enrollment = self._repo.get_current_student_enrollment(cur, norm_school, norm_student)

                    credits_unlocked = self._repo.get_advance_credits_by_ids(
                        cur, norm_school, ordered_credit_ids, for_update=False
                    )
                    if len({c.id for c in credits_unlocked}) != len(ordered_credit_ids):
                        raise NotFoundError("One or more advance credits were not found.", error_code="ADVANCE_CREDIT_NOT_FOUND")
                    self._repo.lock_payments_for_share(
                        cur, norm_school, [c.source_payment_id for c in credits_unlocked]
                    )
                    credits = self._repo.get_advance_credits_by_ids(
                        cur, norm_school, ordered_credit_ids, for_update=True
                    )
                    credit_by_id = {c.id: c for c in credits}
                    reserved_refunds = self._repo.get_reserved_advance_refunds_by_payment(
                        cur, norm_school, [c.source_payment_id for c in credits]
                    )

                    inv_rows = self._repo.get_invoices_by_ids(
                        cur, norm_school, ordered_invoice_ids, for_update=True
                    )
                    inv_by_id = {inv.id: inv for inv in inv_rows}
                    if len(inv_by_id) != len(ordered_invoice_ids):
                        raise NotFoundError("One or more target invoices were not found.", error_code="INVOICE_NOT_FOUND")

                    # 7. Authoritative revalidation & live fingerprint check
                    _, total_out_before, curr_out_before, prev_out_before = self._repo.get_student_outstanding_summary(
                        cur, norm_school, norm_student, current_year_id=current_year_id
                    )
                    adv_summary_before = self._repo.get_student_advance_summary(cur, norm_school, norm_student)

                    for cid in ordered_credit_ids:
                        c = credit_by_id[cid]
                        if c.student_id != norm_student:
                            raise ValidationError("Cross-student credit detected.", error_code="CROSS_STUDENT_ADVANCE_PROHIBITED")
                        if c.status != "AVAILABLE" or c.payment_status not in ("COMPLETED", "PARTIALLY_REFUNDED"):
                            raise ConflictError(
                                f"Advance credit '{c.id}' status changed ({c.status}); please preview again.",
                                error_code="STALE_PAYMENT_PREVIEW",
                            )
                        raw_avail = max(
                            ZERO,
                            to_money(c.original_amount - c.utilized_amount - c.refunded_amount - c.reversed_amount),
                        )
                        res_ref = reserved_refunds.get(c.source_payment_id, ZERO)
                        eff_avail = max(ZERO, to_money(raw_avail - res_ref))
                        if requested_by_credit[cid] > eff_avail:
                            raise ConflictError(
                                f"Available balance on advance credit '{c.id}' changed ({money_str(eff_avail)}); please preview again.",
                                error_code="STALE_PAYMENT_PREVIEW",
                            )

                    distinct_sessions: dict[str, dict[str, str]] = {}
                    for iid in ordered_invoice_ids:
                        inv = inv_by_id[iid]
                        if inv.student_id != norm_student:
                            raise ValidationError("Invoice student mismatch.", error_code="INVOICE_STUDENT_MISMATCH")
                        if inv.status in ("DRAFT", "VOID", "PAID"):
                            raise ConflictError(
                                f"Invoice '{inv.invoice_no}' is in non-collectible status '{inv.status}'.",
                                error_code="STALE_PAYMENT_PREVIEW",
                            )
                        rem_before = max(ZERO, to_money(inv.total_amount - inv.paid_amount - inv.adjusted_amount))
                        if rem_before <= ZERO or requested_by_invoice[iid] > rem_before:
                            raise ConflictError(
                                f"Remaining balance on invoice '{inv.invoice_no}' changed ({money_str(rem_before)}).",
                                error_code="STALE_PAYMENT_PREVIEW",
                            )
                        distinct_sessions[inv.academic_year_id] = {
                            "id": inv.academic_year_id,
                            "year_code": inv.academic_year_code,
                            "name": inv.academic_year_name,
                        }

                    live_fingerprint = self._compute_utilization_state_fingerprint(
                        school_id=norm_school,
                        student_id=norm_student,
                        student_status=student.status,
                        total_available_advance=adv_summary_before.total_available_advance,
                        total_outstanding=total_out_before,
                        credits=credits,
                        reserved_refunds=reserved_refunds,
                        inv_rows=inv_rows,
                    )
                    if live_fingerprint != batch.state_fingerprint:
                        raise ConflictError(
                            "Advance credit or invoice state changed since preview; please preview again.",
                            error_code="STALE_PAYMENT_PREVIEW",
                        )
                    recomputed_hash = self._compute_utilization_preview_hash(
                        school_id=norm_school,
                        created_by=batch.created_by,
                        created_by_role=batch.created_by_role,
                        student_id=norm_student,
                        remarks=remarks,
                        allocations=requested_pairs,
                        total_utilized=total_utilized,
                        state_fingerprint=live_fingerprint,
                    )
                    if recomputed_hash != batch.preview_hash.lower():
                        raise ConflictError(
                            "Persisted utilization preview hash verification failed.",
                            error_code="PREVIEW_HASH_MISMATCH",
                        )

                    # Durable settlement acknowledgment identity (no PAYMENT or RECEIPT ID consumed)
                    settlement_id = str(uuid.uuid4())
                    branding_snapshot = self._branding_svc.build_invoice_snapshot_in_cursor(cur, norm_school)
                    school_code = branding_snapshot["school_code"]
                    settlement_no = f"{school_code}-ADVSTL-{settlement_id[:8].upper()}"
                    app_remarks_tag = f"[{settlement_no}] {remarks}" if remarks else f"[{settlement_no}]"
                    settled_at_iso = server_now.astimezone(timezone.utc).isoformat()

                    # 8. Insert append-only advance_credit_applications in canonical deterministic order
                    ordered_pairs = sorted(requested_pairs, key=lambda x: (x[0], x[1]))
                    app_rows_input = [
                        (cid, iid, amt, f"AU:{idem_digest[:48]}:{idx}", app_remarks_tag)
                        for idx, (cid, iid, amt) in enumerate(ordered_pairs)
                    ]
                    created_app_ids = self._repo.insert_advance_credit_applications(
                        cur,
                        school_id=norm_school,
                        student_id=norm_student,
                        applied_by=norm_actor,
                        applied_at=server_now,
                        applications=app_rows_input,
                    )

                    # 9. Update student_advance_credits.utilized_amount & status
                    settled_credits: list[dict[str, Any]] = []
                    for cid in ordered_credit_ids:
                        c = credit_by_id[cid]
                        delta = requested_by_credit[cid]
                        new_utilized = to_money(c.utilized_amount + delta)
                        rem_credit = max(
                            ZERO,
                            to_money(c.original_amount - new_utilized - c.refunded_amount - c.reversed_amount),
                        )
                        new_c_status = "EXHAUSTED" if rem_credit == ZERO else "AVAILABLE"
                        self._repo.update_advance_credit_utilized_balance(
                            cur,
                            school_id=norm_school,
                            credit_id=cid,
                            new_utilized_amount=new_utilized,
                            new_status=new_c_status,
                        )
                        can_view_source = (norm_role != "CASHIER") or (
                            c.collected_by == norm_actor and c.collected_by_role == "CASHIER"
                        )
                        settled_credits.append(
                            {
                                "credit_id": cid,
                                "original_amount": money_str(c.original_amount),
                                "utilized_before": money_str(c.utilized_amount),
                                "applied_in_settlement": money_str(delta),
                                "utilized_after": money_str(new_utilized),
                                "available_after": money_str(rem_credit),
                                "status_after": new_c_status,
                                "source_payment_restricted": not can_view_source,
                                "source_payment": (
                                    {"payment_id": c.source_payment_id, "payment_no": c.payment_no, "receipt_no": c.receipt_no}
                                    if can_view_source
                                    else None
                                ),
                            }
                        )

                    # 10-12. Update target invoices (adjusted_amount only; paid_amount untouched) & neutral ADVANCE_APPLIED ledger
                    latest_bal = self._repo.get_latest_student_ledger_balance(cur, norm_school, norm_student)
                    settled_invoices: list[dict[str, Any]] = []
                    for idx, iid in enumerate(ordered_invoice_ids):
                        inv = inv_by_id[iid]
                        inv_delta = requested_by_invoice[iid]
                        rem_before = max(ZERO, to_money(inv.total_amount - inv.paid_amount - inv.adjusted_amount))
                        new_adj = to_money(inv.adjusted_amount + inv_delta)
                        new_rem = max(ZERO, to_money(inv.total_amount - inv.paid_amount - new_adj))
                        new_inv_status = "PAID" if new_rem == ZERO else "PARTIAL"
                        is_prev = bool(current_year_id is not None and inv.academic_year_id != current_year_id)

                        self._repo.update_invoice_advance_adjusted_balance(
                            cur,
                            school_id=norm_school,
                            invoice_id=iid,
                            new_adjusted_amount=new_adj,
                            new_status=new_inv_status,
                        )
                        # Neutral net reclassification: net balance_after stays identical while ADVANCE_APPLIED
                        # attributes utilization to the target invoice's academic session.
                        self._repo.append_advance_applied_ledger_entry(
                            cur,
                            school_id=norm_school,
                            student_id=norm_student,
                            academic_year_id=inv.academic_year_id,
                            amount=inv_delta,
                            balance_after=latest_bal,
                            invoice_id=inv.id,
                            invoice_no=inv.invoice_no,
                            description=f"Advance settlement {settlement_no} applied to invoice {inv.invoice_no}",
                            posted_by=norm_actor,
                            posted_at=server_now + timedelta(microseconds=idx),
                        )
                        settled_invoices.append(
                            {
                                "invoice_id": inv.id,
                                "invoice_no": inv.invoice_no,
                                "academic_year_id": inv.academic_year_id,
                                "academic_year_code": inv.academic_year_code,
                                "academic_year_name": inv.academic_year_name,
                                "is_previous_session": is_prev,
                                "invoice_total_amount": money_str(inv.total_amount),
                                "paid_amount": money_str(inv.paid_amount),
                                "adjusted_before": money_str(inv.adjusted_amount),
                                "advance_applied_amount": money_str(inv_delta),
                                "adjusted_after": money_str(new_adj),
                                "remaining_before": money_str(rem_before),
                                "remaining_after": money_str(new_rem),
                                "status_before": inv.status,
                                "status_after": new_inv_status,
                            }
                        )

                    session_attr = _build_session_attribution(distinct_sessions, current_year_id=current_year_id)
                    _, total_out_after, curr_out_after, prev_out_after = self._repo.get_student_outstanding_summary(
                        cur, norm_school, norm_student, current_year_id=current_year_id
                    )
                    adv_summary_after = self._repo.get_student_advance_summary(cur, norm_school, norm_student)

                    student_summary = {
                        **_build_student_summary(student, current_session, enrollment),
                        "student_status": student.status,
                    }
                    actor_summary = {
                        "actor_id": norm_actor,
                        "actor_code": eff_actor_code,
                        "actor_name": eff_actor_name,
                        "actor_role": norm_role,
                    }
                    confirmed_applications = [
                        {
                            "application_id": app_id,
                            "advance_credit_id": cid,
                            "invoice_id": iid,
                            "invoice_no": inv_by_id[iid].invoice_no,
                            "academic_year_id": inv_by_id[iid].academic_year_id,
                            "academic_year_code": inv_by_id[iid].academic_year_code,
                            "applied_amount": money_str(amt),
                        }
                        for app_id, (cid, iid, amt) in zip(created_app_ids, ordered_pairs)
                    ]

                    settlement_ack = {
                        "acknowledgment_type": "ADVANCE_UTILIZATION_SETTLEMENT",
                        "is_immutable": True,
                        "settlement_id": settlement_id,
                        "settlement_reference": settlement_no,
                        "school": {
                            "school_id": branding_snapshot["school_id"],
                            "school_code": school_code,
                            "school_name": branding_snapshot["school_name"],
                        },
                        "student": student_summary,
                        "fresh_collection_amount": "0.00",
                        "total_advance_utilized": money_str(total_utilized),
                        "advance_balance_before": money_str(adv_summary_before.total_available_advance),
                        "advance_balance_after": money_str(adv_summary_after.total_available_advance),
                        "outstanding_balance_before": money_str(total_out_before),
                        "outstanding_balance_after": money_str(total_out_after),
                        "credit_sources": settled_credits,
                        "target_invoices": settled_invoices,
                        "applications": confirmed_applications,
                        "academic_session_attribution": session_attr,
                        "settled_by": actor_summary,
                        "settled_at": settled_at_iso,
                        "remarks": remarks,
                        "declaration": _ZERO_CASH_UTILIZATION_NOTICE,
                    }

                    # 13-14. Immutable audit log persisting settlement acknowledgment
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=eff_actor_code,
                        actor_role=norm_role,
                        action="ADVANCE_UTILIZED",
                        category="PAYMENTS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="ADVANCE_UTILIZATION",
                        entity_id=settlement_id,
                        entity_code=settlement_no,
                        details={
                            "preview_id": norm_preview_id,
                            "student_id": norm_student,
                            "total_advance_utilized": money_str(total_utilized),
                            "fresh_collection_amount": "0.00",
                            "application_ids": created_app_ids,
                            "settlement_acknowledgment": settlement_ack,
                        },
                        ip_address=ip_address,
                        request_id=request_id,
                    )

                    # 15. Mark preview EXECUTED & complete operation-namespaced idempotency
                    self._repo.mark_utilization_preview_executed(
                        cur,
                        school_id=norm_school,
                        preview_id=norm_preview_id,
                        idempotency_key=db_idem_key,
                        executed_at=server_now,
                    )

                    response_payload = {
                        "settlement_id": settlement_id,
                        "settlement_reference": settlement_no,
                        "operation": "ADVANCE_UTILIZATION",
                        "status": "UTILIZED",
                        "fresh_collection_amount": "0.00",
                        "total_advance_utilized": money_str(total_utilized),
                        "student": student_summary,
                        "credit_sources": settled_credits,
                        "target_invoices": settled_invoices,
                        "applications": confirmed_applications,
                        "updated_student_outstanding": {
                            "total_outstanding": money_str(total_out_after),
                            "current_session_outstanding": money_str(curr_out_after),
                            "previous_session_outstanding": money_str(prev_out_after),
                        },
                        "updated_student_advance": {
                            "student_id": norm_student,
                            "credit_count": adv_summary_after.credit_count,
                            "total_original_amount": money_str(adv_summary_after.total_original_amount),
                            "total_utilized_amount": money_str(adv_summary_after.total_utilized_amount),
                            "total_available_advance": money_str(adv_summary_after.total_available_advance),
                        },
                        "academic_session_attribution": session_attr,
                        "settlement_acknowledgment": settlement_ack,
                        "settled_at": settled_at_iso,
                        "confirmed_by": actor_summary,
                        "notice": _ZERO_CASH_UTILIZATION_NOTICE,
                        "preview_id": norm_preview_id,
                        "idempotency_key": idem_key,
                        "idempotent_replay": False,
                    }

                    self._repo.complete_idempotency_key(
                        cur,
                        school_id=norm_school,
                        idempotency_row_id=idem_row_id,
                        payment_id=settlement_id,
                        response_status=201,
                        response_body=response_payload,
                    )

            # 16. Return only after COMMIT (including erp_verify_advance_utilization_sum deferred trigger)
            return response_payload, 201
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc
