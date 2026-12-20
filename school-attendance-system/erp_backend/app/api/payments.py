"""Payments, Outstanding Dues, Preview, Atomic Confirmation & History API Blueprint (Steps 9C.2–9C.5)."""

from __future__ import annotations

from flask import Blueprint, current_app, g, make_response, request

from app.api._request_helpers import actor_context_kwargs, parse_api_pagination
from app.auth.decorators import require_entitlement, require_permissions
from app.services.receipt_service import _parse_optional_bool_filter
from app.utils.exceptions import ValidationError
from app.utils.responses import success_response
from app.utils.validators import parse_positive_int, validate_json_body
from app.version import API_PREFIX

payments_bp = Blueprint("erp_payments", __name__, url_prefix=f"{API_PREFIX}/payments")

_MAX_PREVIEW_JSON_BYTES = 65536
_HISTORY_FILTER_KEYS = (
    "payment_no",
    "receipt_no",
    "student_id",
    "student_code",
    "admission_no",
    "payment_mode",
    "status",
    "payment_status",
    "academic_year_id",
    "from_date",
    "to_date",
    "cashier_id",
)


_RECEIPT_FILTER_KEYS = (
    *_HISTORY_FILTER_KEYS,
    "receipt_status",
    "is_family_payment",
    "is_advance_only",
)
_REFUND_FILTER_KEYS = (
    "payment_id",
    "student_id",
    "invoice_id",
    "status",
    "refund_mode",
    "refund_no",
    "requested_by",
    "from_date",
    "to_date",
)
_CHEQUE_FILTER_KEYS = (
    "status",
    "student_id",
    "cheque_number",
    "from_date",
    "to_date",
)
_REPORT_FILTER_KEYS = (
    "from_date",
    "to_date",
    "academic_year_id",
    "class_id",
    "student_id",
    "cashier_id",
    "overdue_only",
)
_CLOSING_FILTER_KEYS = (
    "cashier_id",
    "status",
    "from_date",
    "to_date",
)


def _extract_history_filters() -> dict[str, str]:
    return {
        k: request.args.get(k)
        for k in _HISTORY_FILTER_KEYS
        if request.args.get(k) is not None
    }


def _extract_receipt_filters() -> dict[str, str]:
    return {
        k: request.args.get(k)
        for k in _RECEIPT_FILTER_KEYS
        if request.args.get(k) is not None
    }


def _extract_cheque_filters() -> dict[str, str]:
    return {
        k: request.args.get(k)
        for k in _CHEQUE_FILTER_KEYS
        if request.args.get(k) is not None
    }


def _extract_report_filters() -> dict[str, str]:
    return {
        k: request.args.get(k)
        for k in _REPORT_FILTER_KEYS
        if request.args.get(k) is not None
    }


def _extract_closing_filters() -> dict[str, str]:
    return {
        k: request.args.get(k)
        for k in _CLOSING_FILTER_KEYS
        if request.args.get(k) is not None
    }


def _extract_refund_filters() -> dict[str, str]:
    return {
        k: request.args.get(k)
        for k in _REFUND_FILTER_KEYS
        if request.args.get(k) is not None
    }


def _no_store_receipt_response(data: dict, message: str, *, status_code: int = 200):
    resp = make_response(success_response(data=data, message=message, status_code=status_code))
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


def _read_optional_bounded_json_body() -> dict:
    raw_bytes = request.get_data(cache=True)
    if len(raw_bytes) > _MAX_PREVIEW_JSON_BYTES:
        raise ValidationError(
            "Request payload exceeds maximum allowed size of 64 KB.",
            error_code="PAYLOAD_TOO_LARGE",
        )
    if not raw_bytes.strip():
        return {}
    return validate_json_body()


def _read_bounded_json_body() -> dict:
    content_length = request.content_length
    if content_length is not None and content_length > _MAX_PREVIEW_JSON_BYTES:
        raise ValidationError(
            "Request payload exceeds maximum allowed size of 64 KB.",
            error_code="PAYLOAD_TOO_LARGE",
        )
    raw_bytes = request.get_data(cache=True)
    if len(raw_bytes) > _MAX_PREVIEW_JSON_BYTES:
        raise ValidationError(
            "Request payload exceeds maximum allowed size of 64 KB.",
            error_code="PAYLOAD_TOO_LARGE",
        )
    return validate_json_body()


@payments_bp.route("/students/<student_id>/outstanding", methods=["GET"])
@require_permissions("payments:read", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def get_student_outstanding_invoices(student_id: str):
    """Retrieve paginated unpaid invoices across sessions for a student."""
    limit, offset = parse_api_pagination()
    svc = current_app.extensions["payment_service"]
    data = svc.get_student_outstanding_invoices(
        school_id=g.erp_identity.school_id,
        student_id=student_id,
        limit=limit,
        offset=offset,
    )
    return success_response(data=data, message="Student outstanding invoices retrieved")


@payments_bp.route("/students/<student_id>/family", methods=["GET"])
@require_permissions("payments:read", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def get_student_verified_family(student_id: str):
    """Retrieve verified active guardian family groups and eligible linked students."""
    limit, offset = parse_api_pagination()
    svc = current_app.extensions["payment_service"]
    data = svc.get_student_family(
        school_id=g.erp_identity.school_id,
        student_id=student_id,
        limit=limit,
        offset=offset,
    )
    return success_response(data=data, message="Verified family relationships retrieved")


@payments_bp.route("/guardians/<guardian_id>/outstanding", methods=["GET"])
@require_permissions("payments:read", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def get_guardian_family_outstanding(guardian_id: str):
    """Retrieve read-only verified guardian family outstanding dues and totals."""
    student_limit, student_offset = parse_api_pagination()
    cfg = current_app.extensions["erp_config"]
    invoice_limit = parse_positive_int(
        request.args.get("invoice_limit", cfg.ERP_API_DEFAULT_LIMIT),
        "invoice_limit",
        minimum=1,
        maximum=cfg.ERP_API_MAX_LIMIT,
    )
    invoice_offset = parse_positive_int(
        request.args.get("invoice_offset", 0),
        "invoice_offset",
        minimum=0,
        maximum=100000,
    )
    svc = current_app.extensions["payment_service"]
    data = svc.get_guardian_family_outstanding(
        school_id=g.erp_identity.school_id,
        guardian_id=guardian_id,
        student_limit=student_limit,
        student_offset=student_offset,
        invoice_limit=invoice_limit,
        invoice_offset=invoice_offset,
    )
    return success_response(data=data, message="Family outstanding invoices retrieved")


@payments_bp.route("/students/<student_id>/advances", methods=["GET"])
@require_permissions("payments:read", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def get_student_advance_balance(student_id: str):
    """Retrieve authoritative student advance balance totals and authorized credit history."""
    limit, offset = parse_api_pagination()
    ident = g.erp_identity
    svc = current_app.extensions["payment_service"]
    data = svc.get_student_advance_balance(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        student_id=student_id,
        limit=limit,
        offset=offset,
    )
    return success_response(data=data, message="Student advance balance retrieved")


@payments_bp.route("/students/<student_id>/history", methods=["GET"])
@require_permissions("payments:read", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def get_student_payment_history(student_id: str):
    """Retrieve student outstanding summary and actor-isolated payment history."""
    limit, offset = parse_api_pagination()
    ident = g.erp_identity
    svc = current_app.extensions["payment_service"]
    data = svc.get_student_payment_history(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        student_id=student_id,
        filters=_extract_history_filters(),
        limit=limit,
        offset=offset,
    )
    return success_response(data=data, message="Student payment history retrieved")


@payments_bp.route("", methods=["GET"])
@require_permissions("payments:read", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def list_payments():
    """Retrieve paginated school-scoped (or cashier-own) payment records with filters."""
    limit, offset = parse_api_pagination()
    ident = g.erp_identity
    svc = current_app.extensions["payment_service"]
    data = svc.list_payments(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        filters=_extract_history_filters(),
        limit=limit,
        offset=offset,
    )
    return success_response(data=data, message="Payment records retrieved")


@payments_bp.route("/receipts", methods=["GET"])
@require_permissions("payments:receipts:read", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def list_receipts():
    """Retrieve paginated school-scoped (or cashier-own) receipt history with exact receipt_no and filters."""
    limit, offset = parse_api_pagination()
    ident = g.erp_identity
    svc = current_app.extensions["receipt_service"]
    data = svc.list_receipts(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        filters=_extract_receipt_filters(),
        limit=limit,
        offset=offset,
    )
    return _no_store_receipt_response(data, "Payment receipts retrieved")


@payments_bp.route("/receipts/<receipt_id>", methods=["GET"])
@require_permissions("payments:receipts:read", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def get_receipt_detail(receipt_id: str):
    """Retrieve immutable receipt snapshots alongside current payment status for an authorized actor."""
    ident = g.erp_identity
    svc = current_app.extensions["receipt_service"]
    data = svc.get_receipt_detail(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        receipt_id=receipt_id,
    )
    return _no_store_receipt_response(data, "Payment receipt detail retrieved")


@payments_bp.route("/receipts/<receipt_id>/document-data", methods=["GET"])
@require_permissions("payments:receipts:read", scope="school")
@require_entitlement("PAYMENTS", feature_key="PDF_RECEIPT", domain_scope="ERP")
def get_receipt_document_data(receipt_id: str):
    """Retrieve authoritative structured JSON receipt payload for desktop PDF/print rendering."""
    is_reprint = bool(_parse_optional_bool_filter(request.args.get("reprint"), "reprint"))
    ident = g.erp_identity
    svc = current_app.extensions["receipt_service"]
    data = svc.get_receipt_document_data(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        receipt_id=receipt_id,
        reprint=is_reprint,
    )
    return _no_store_receipt_response(data, "Authorized receipt document data retrieved")


@payments_bp.route("/receipts/<receipt_id>/share-contacts", methods=["GET"])
@require_permissions("payments:receipts:read", scope="school")
@require_entitlement("PAYMENTS", feature_key="PDF_RECEIPT", domain_scope="ERP")
def get_receipt_share_contacts(receipt_id: str):
    """Retrieve explicitly linked guardian contact channels for desktop receipt sharing."""
    ident = g.erp_identity
    svc = current_app.extensions["receipt_service"]
    data = svc.get_receipt_share_contacts(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        receipt_id=receipt_id,
    )
    return _no_store_receipt_response(data, "Authorized receipt guardian contacts retrieved")


@payments_bp.route("/<payment_id>/refund-eligibility", methods=["GET"])
@require_permissions("payments:refunds:read", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def get_payment_refund_eligibility(payment_id: str):
    """Retrieve refundable target breakdown and remaining caps for a payment."""
    ident = g.erp_identity
    svc = current_app.extensions["refund_service"]
    data = svc.get_payment_refund_eligibility(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        payment_id=payment_id,
    )
    return _no_store_receipt_response(data, "Payment refund eligibility retrieved")


@payments_bp.route("/refunds", methods=["GET"])
@require_permissions("payments:refunds:read", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def list_refunds():
    """Retrieve paginated school-scoped (or cashier-own) refund requests."""
    limit, offset = parse_api_pagination()
    ident = g.erp_identity
    svc = current_app.extensions["refund_service"]
    data = svc.list_refunds(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        filters=_extract_refund_filters(),
        limit=limit,
        offset=offset,
    )
    return _no_store_receipt_response(data, "Refund requests retrieved")


@payments_bp.route("/refunds", methods=["POST"])
@require_permissions("payments:refunds:request", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def create_refund_request():
    """Create an idempotent manual refund request (REQUESTED) without mutating financial balances."""
    payload = _read_bounded_json_body()
    ctx = actor_context_kwargs()
    svc = current_app.extensions["refund_service"]
    refund, created = svc.create_refund_request(
        **ctx,
        payload=payload,
    )
    return _no_store_receipt_response(
        {"refund": refund},
        "Refund request created" if created else "Idempotent refund request replayed",
        status_code=201 if created else 200,
    )


@payments_bp.route("/refunds/<refund_id>", methods=["GET"])
@require_permissions("payments:refunds:read", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def get_refund_detail(refund_id: str):
    """Retrieve single authorized refund detail record."""
    ident = g.erp_identity
    svc = current_app.extensions["refund_service"]
    refund = svc.get_refund_detail(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        refund_id=refund_id,
    )
    return _no_store_receipt_response({"refund": refund}, "Refund detail retrieved")


@payments_bp.route("/refunds/<refund_id>/approve", methods=["POST"])
@require_permissions("payments:refunds:approve", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def approve_refund(refund_id: str):
    """Approve a pending REQUESTED refund (TEACHER_ADMIN only; zero financial settlement yet)."""
    payload = _read_optional_bounded_json_body()
    ctx = actor_context_kwargs()
    svc = current_app.extensions["refund_service"]
    refund = svc.approve_refund(
        **ctx,
        refund_id=refund_id,
        payload=payload,
    )
    return _no_store_receipt_response({"refund": refund}, "Refund request approved")


@payments_bp.route("/refunds/<refund_id>/reject", methods=["POST"])
@require_permissions("payments:refunds:approve", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def reject_refund(refund_id: str):
    """Reject a pending/approved refund with mandatory reason and release its balance reservation."""
    payload = _read_bounded_json_body()
    ctx = actor_context_kwargs()
    svc = current_app.extensions["refund_service"]
    refund = svc.reject_refund(
        **ctx,
        refund_id=refund_id,
        payload=payload,
    )
    return _no_store_receipt_response({"refund": refund}, "Refund request rejected")


@payments_bp.route("/refunds/<refund_id>/cancel", methods=["POST"])
@require_permissions("payments:refunds:request", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def cancel_refund(refund_id: str):
    """Cancel an uncompleted refund request before settlement and release its reservation."""
    payload = _read_optional_bounded_json_body()
    ctx = actor_context_kwargs()
    svc = current_app.extensions["refund_service"]
    refund = svc.cancel_refund(
        **ctx,
        refund_id=refund_id,
        payload=payload,
    )
    return _no_store_receipt_response({"refund": refund}, "Refund request cancelled")


@payments_bp.route("/refunds/<refund_id>/complete", methods=["POST"])
@require_permissions("payments:refunds:complete", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def complete_refund(refund_id: str):
    """Complete manual settlement of an APPROVED refund (APPROVED -> PROCESSED)."""
    payload = _read_bounded_json_body()
    ctx = actor_context_kwargs()
    svc = current_app.extensions["refund_service"]
    result = svc.complete_refund(
        **ctx,
        refund_id=refund_id,
        payload=payload,
    )
    msg = (
        "Idempotent manual refund completion replayed"
        if result.get("idempotent_replay")
        else "Manual refund completion recorded"
    )
    return _no_store_receipt_response(result, msg)


@payments_bp.route("/<payment_id>/reversal-eligibility", methods=["GET"])
@require_permissions("payments:reversals:manage", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def get_payment_reversal_eligibility(payment_id: str):
    """Retrieve authoritative reversal eligibility and impact preview for a payment."""
    ident = g.erp_identity
    svc = current_app.extensions["payment_reversal_service"]
    data = svc.get_reversal_eligibility(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        payment_id=payment_id,
    )
    return _no_store_receipt_response(data, "Payment reversal eligibility retrieved")


@payments_bp.route("/<payment_id>/reverse", methods=["POST"])
@require_permissions("payments:reversals:manage", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def reverse_payment(payment_id: str):
    """Atomically reverse an eligible COMPLETED payment (COMPLETED -> REVERSED) and void its receipt."""
    payload = _read_bounded_json_body()
    ctx = actor_context_kwargs()
    svc = current_app.extensions["payment_reversal_service"]
    result = svc.reverse_payment(
        **ctx,
        payment_id=payment_id,
        payload=payload,
    )
    msg = (
        "Idempotent payment reversal replayed"
        if result.get("idempotent_replay")
        else "Payment reversed"
    )
    return _no_store_receipt_response(result, msg)


@payments_bp.route("/cheques", methods=["GET"])
@require_permissions("payments:cheques:read", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def list_cheques():
    """List paginated cheque payments (school-wide for admin, own collections for cashier)."""
    limit, offset = parse_api_pagination()
    ident = g.erp_identity
    svc = current_app.extensions["cheque_service"]
    data = svc.list_cheques(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        filters=_extract_cheque_filters(),
        limit=limit,
        offset=offset,
    )
    return _no_store_receipt_response(data, "Cheque records retrieved")


@payments_bp.route("/cheques", methods=["POST"])
@require_permissions("payments:cheques:collect", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def collect_cheque():
    """Record a manual PENDING cheque payment with zero immediate settlement or receipt."""
    payload = _read_bounded_json_body()
    ctx = actor_context_kwargs()
    svc = current_app.extensions["cheque_service"]
    result, created = svc.collect_cheque(
        **ctx,
        payload=payload,
    )
    return _no_store_receipt_response(
        result,
        "Pending cheque recorded" if created else "Idempotent pending cheque replayed",
        status_code=201 if created else 200,
    )


@payments_bp.route("/cheques/<payment_id>", methods=["GET"])
@require_permissions("payments:cheques:read", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def get_cheque_detail(payment_id: str):
    """Retrieve single cheque payment status, plan, and receipt linkage."""
    ident = g.erp_identity
    svc = current_app.extensions["cheque_service"]
    data = svc.get_cheque_detail(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        payment_id=payment_id,
    )
    return _no_store_receipt_response(data, "Cheque detail retrieved")


@payments_bp.route("/cheques/<payment_id>/clear", methods=["POST"])
@require_permissions("payments:cheques:manage", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def clear_cheque(payment_id: str):
    """Confirm manual cheque clearance (PENDING -> COMPLETED), settle invoices & issue receipt."""
    payload = _read_bounded_json_body()
    ctx = actor_context_kwargs()
    svc = current_app.extensions["cheque_service"]
    result = svc.clear_cheque(
        **ctx,
        payment_id=payment_id,
        payload=payload,
    )
    return _no_store_receipt_response(
        result,
        "Idempotent cheque clearance replayed" if result.get("idempotent_replay") else "Cheque clearance recorded",
    )


@payments_bp.route("/cheques/<payment_id>/bounce", methods=["POST"])
@require_permissions("payments:cheques:manage", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def bounce_cheque(payment_id: str):
    """Record manual cheque bounce before or after clearance."""
    payload = _read_bounded_json_body()
    ctx = actor_context_kwargs()
    svc = current_app.extensions["cheque_service"]
    result = svc.bounce_cheque(
        **ctx,
        payment_id=payment_id,
        payload=payload,
    )
    return _no_store_receipt_response(
        result,
        "Idempotent cheque bounce replayed" if result.get("idempotent_replay") else "Cheque bounce recorded",
    )


@payments_bp.route("/dashboard-summary", methods=["GET"])
@require_permissions("payments:reports:read", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def get_fee_dashboard_summary():
    """Retrieve single-request session/month-wise Fee Dashboard summary (Step 14.4G.19)."""
    ident = g.erp_identity
    svc = current_app.extensions["payment_reporting_service"]
    data = svc.get_fee_dashboard_summary(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        filters={
            "academic_year_id": request.args.get("academic_year_id"),
            "view_mode": request.args.get("view_mode"),
            "month": request.args.get("month"),
            "from_date": request.args.get("from_date"),
            "to_date": request.args.get("to_date"),
        },
    )
    return _no_store_receipt_response(data, "Fee dashboard summary retrieved")


@payments_bp.route("/reports/<report_name>", methods=["GET"])
@require_permissions("payments:reports:read", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def get_payment_collection_report(report_name: str):
    """Retrieve paginated school-wide or cashier-own structured JSON collection report."""
    limit, offset = parse_api_pagination()
    ident = g.erp_identity
    svc = current_app.extensions["payment_reporting_service"]
    data = svc.generate_collection_report(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        report_name=report_name,
        filters=_extract_report_filters(),
        limit=limit,
        offset=offset,
    )
    return _no_store_receipt_response(data, "Collection report retrieved")


@payments_bp.route("/cashier-closings/preview", methods=["GET"])
@require_permissions("payments:closings:submit", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def preview_cashier_daily_closing():
    """Preview authoritative physical cash figures and non-cash breakdown for a business date."""
    ident = g.erp_identity
    svc = current_app.extensions["payment_reporting_service"]
    data = svc.preview_cash_closing(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        business_date_raw=request.args.get("business_date"),
        target_cashier_id=request.args.get("cashier_id"),
    )
    return _no_store_receipt_response(data, "Cashier daily closing preview retrieved")


@payments_bp.route("/cashier-closings", methods=["GET"])
@require_permissions("payments:closings:read", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def list_cashier_daily_closings():
    """List paginated cashier daily closings (school-wide for admin, own closings for cashier)."""
    limit, offset = parse_api_pagination()
    ident = g.erp_identity
    svc = current_app.extensions["payment_reporting_service"]
    data = svc.list_closings(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        filters=_extract_closing_filters(),
        limit=limit,
        offset=offset,
    )
    return _no_store_receipt_response(data, "Cashier daily closings retrieved")


@payments_bp.route("/cashier-closings", methods=["POST"])
@require_permissions("payments:closings:submit", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def submit_cashier_daily_closing():
    """Submit a daily physical cash closing (preventing duplicate submissions and fabricated opening cash)."""
    payload = _read_bounded_json_body()
    ctx = actor_context_kwargs()
    svc = current_app.extensions["payment_reporting_service"]
    result, created = svc.submit_cash_closing(**ctx, payload=payload)
    return _no_store_receipt_response(
        result,
        "Cashier daily closing submitted" if created else "Idempotent cashier daily closing replayed",
        status_code=201 if created else 200,
    )


@payments_bp.route("/cashier-closings/<closing_id>", methods=["GET"])
@require_permissions("payments:closings:read", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def get_cashier_daily_closing_detail(closing_id: str):
    """Retrieve a single cashier daily closing record."""
    ident = g.erp_identity
    svc = current_app.extensions["payment_reporting_service"]
    data = svc.get_closing_detail(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        closing_id=closing_id,
    )
    return _no_store_receipt_response(data, "Cashier daily closing detail retrieved")


@payments_bp.route("/cashier-closings/<closing_id>/approve", methods=["POST"])
@require_permissions("payments:closings:approve", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def approve_cashier_daily_closing(closing_id: str):
    """Approve a SUBMITTED cashier daily closing (TEACHER_ADMIN only; blocks self-approval & post-approval edits)."""
    payload = _read_bounded_json_body()
    ctx = actor_context_kwargs()
    svc = current_app.extensions["payment_reporting_service"]
    result = svc.approve_cash_closing(**ctx, closing_id=closing_id, payload=payload)
    return _no_store_receipt_response(
        result,
        "Idempotent cashier daily closing approval replayed"
        if result.get("idempotent_replay")
        else "Cashier daily closing approved",
    )


@payments_bp.route("/<payment_id>", methods=["GET"])
@require_permissions("payments:read", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def get_payment_detail(payment_id: str):
    """Retrieve detailed header, receipt summary & allocations for an accessible payment."""
    ident = g.erp_identity
    svc = current_app.extensions["payment_service"]
    data = svc.get_payment_detail(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        payment_id=payment_id,
    )
    return success_response(data=data, message="Payment detail retrieved")


@payments_bp.route("/<payment_id>/allocations", methods=["GET"])
@require_permissions("payments:read", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def get_payment_allocations(payment_id: str):
    """Retrieve paginated invoice allocations distinguishing original amounts vs live invoice balances."""
    limit, offset = parse_api_pagination()
    ident = g.erp_identity
    svc = current_app.extensions["payment_service"]
    data = svc.get_payment_allocations(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        payment_id=payment_id,
        limit=limit,
        offset=offset,
    )
    return success_response(data=data, message="Payment allocations retrieved")


@payments_bp.route("/preview", methods=["POST"])
@require_permissions("payments:preview", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def preview_manual_payment():
    """Validate manual payment allocations and persist an actor-bound expiring preview."""
    body = _read_bounded_json_body()
    svc = current_app.extensions["payment_service"]
    data = svc.preview_payment(payload=body, **actor_context_kwargs())
    return success_response(data=data, message="Manual payment preview computed")


@payments_bp.route("", methods=["POST"])
@require_permissions("payments:collect", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def confirm_manual_payment():
    """Atomically confirm a validated preview batch with idempotency and snapshot checks."""
    body = _read_bounded_json_body()
    header_idem = (request.headers.get("Idempotency-Key") or "").strip()
    if header_idem:
        if "idempotency_key" in body and body["idempotency_key"] is not None:
            if str(body["idempotency_key"]).strip() != header_idem:
                raise ValidationError(
                    "Header Idempotency-Key does not match body idempotency_key.",
                    error_code="IDEMPOTENCY_KEY_MISMATCH",
                )
        else:
            body = {**body, "idempotency_key": header_idem}
    svc = current_app.extensions["payment_service"]
    data, status_code = svc.confirm_payment(payload=body, **actor_context_kwargs())
    msg = (
        "Idempotent payment replay returned"
        if status_code == 200
        else "Manual payment confirmed and receipt issued"
    )
    return success_response(data=data, message=msg, status_code=status_code)


@payments_bp.route("/advances/preview", methods=["POST"])
@require_permissions("payments:advance:utilize", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def preview_advance_utilization():
    """Validate explicit credit-to-invoice advance utilization and persist an expiring preview."""
    body = _read_bounded_json_body()
    svc = current_app.extensions["payment_service"]
    data = svc.preview_advance_utilization(payload=body, **actor_context_kwargs())
    return success_response(data=data, message="Advance utilization preview computed")


@payments_bp.route("/advances/utilize", methods=["POST"])
@require_permissions("payments:advance:utilize", scope="school")
@require_entitlement("PAYMENTS", domain_scope="ERP")
def utilize_advance_credits():
    """Atomically apply existing student advance credits to eligible invoices with zero fresh collection."""
    body = _read_bounded_json_body()
    header_idem = (request.headers.get("Idempotency-Key") or "").strip()
    if header_idem:
        if "idempotency_key" in body and body["idempotency_key"] is not None:
            if str(body["idempotency_key"]).strip() != header_idem:
                raise ValidationError(
                    "Header Idempotency-Key does not match body idempotency_key.",
                    error_code="IDEMPOTENCY_KEY_MISMATCH",
                )
        else:
            body = {**body, "idempotency_key": header_idem}
    svc = current_app.extensions["payment_service"]
    data, status_code = svc.utilize_advance_credits(payload=body, **actor_context_kwargs())
    msg = (
        "Idempotent advance utilization replay returned"
        if status_code == 200
        else "Advance credits utilized and settlement acknowledgment recorded"
    )
    return success_response(data=data, message=msg, status_code=status_code)
