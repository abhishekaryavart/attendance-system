"""Fee Configuration, Concessions, Billing Policies, Invoices, Late Fees & Reports API (Step 8)."""

from __future__ import annotations

from flask import Blueprint, current_app, g, request

from app.api._request_helpers import (
    actor_context_kwargs,
    parse_api_pagination,
    parse_optional_bool_param,
)
from app.auth.decorators import require_entitlement, require_permissions
from app.auth.permissions import get_permissions_for_role
from app.utils.exceptions import ValidationError
from app.utils.responses import success_response
from app.utils.validators import require_non_empty_str, validate_json_body
from app.version import API_PREFIX

billing_bp = Blueprint("erp_billing", __name__, url_prefix=f"{API_PREFIX}/billing")


def _optional_json_dict() -> dict:
    raw = request.get_data(cache=True, as_text=True) or ""
    if not raw.strip():
        return {}
    return validate_json_body(request.get_json(silent=True))


# ---------------------------------------------------------------------------
# 1. Fee Heads
# ---------------------------------------------------------------------------
@billing_bp.route("/fee-heads", methods=["GET"])
@require_permissions("fees:heads:read", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def list_fee_heads():
    limit, offset = parse_api_pagination()
    is_active = parse_optional_bool_param(request.args.get("is_active"), "is_active")
    svc = current_app.extensions["fee_configuration_service"]
    rows = svc.list_fee_heads(
        g.erp_identity.school_id,
        category=request.args.get("category"),
        frequency=request.args.get("frequency"),
        is_active=is_active,
        limit=limit,
        offset=offset,
    )
    return success_response(data={"fee_heads": rows, "limit": limit, "offset": offset}, message="Fee heads retrieved")


@billing_bp.route("/fee-heads", methods=["POST"])
@require_permissions("fees:heads:write", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def create_fee_head():
    body = validate_json_body(request.get_json(silent=True))
    svc = current_app.extensions["fee_configuration_service"]
    row = svc.create_fee_head(payload=body, **actor_context_kwargs())
    return success_response(data={"fee_head": row}, message="Fee head created", status_code=201)


@billing_bp.route("/fee-heads/<head_id>", methods=["GET"])
@require_permissions("fees:heads:read", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def get_fee_head(head_id: str):
    svc = current_app.extensions["fee_configuration_service"]
    row = svc.get_fee_head(school_id=g.erp_identity.school_id, head_id=head_id)
    return success_response(data={"fee_head": row}, message="Fee head retrieved")


@billing_bp.route("/fee-heads/<head_id>", methods=["PATCH"])
@require_permissions("fees:heads:write", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def update_fee_head(head_id: str):
    body = validate_json_body(request.get_json(silent=True))
    svc = current_app.extensions["fee_configuration_service"]
    row = svc.update_fee_head(head_id=head_id, payload=body, **actor_context_kwargs())
    return success_response(data={"fee_head": row}, message="Fee head updated")


# ---------------------------------------------------------------------------
# 2. School Billing Policy & Billing Periods
# ---------------------------------------------------------------------------
@billing_bp.route("/policy", methods=["GET"])
@require_permissions("fees:policies:read", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def get_billing_policy():
    svc = current_app.extensions["fee_configuration_service"]
    row = svc.get_billing_policy(g.erp_identity.school_id)
    return success_response(data={"policy": row}, message="Billing policy retrieved")


@billing_bp.route("/policy", methods=["PUT"])
@require_permissions("fees:policies:write", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def upsert_billing_policy():
    body = validate_json_body(request.get_json(silent=True))
    svc = current_app.extensions["fee_configuration_service"]
    row = svc.upsert_billing_policy(payload=body, **actor_context_kwargs())
    return success_response(data={"policy": row}, message="Billing policy saved")


@billing_bp.route("/billing-periods", methods=["GET"])
@require_permissions("billing:periods:read", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def list_billing_periods():
    limit, offset = parse_api_pagination()
    is_active = parse_optional_bool_param(request.args.get("is_active"), "is_active")
    svc = current_app.extensions["fee_configuration_service"]
    rows = svc.list_billing_periods(
        g.erp_identity.school_id,
        academic_year_id=request.args.get("academic_year_id"),
        period_type=request.args.get("period_type"),
        is_active=is_active,
        limit=limit,
        offset=offset,
    )
    return success_response(
        data={"billing_periods": rows, "limit": limit, "offset": offset},
        message="Billing periods retrieved",
    )


@billing_bp.route("/billing-periods", methods=["POST"])
@require_permissions("billing:periods:write", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def create_billing_period():
    body = validate_json_body(request.get_json(silent=True))
    svc = current_app.extensions["fee_configuration_service"]
    row = svc.create_billing_period(payload=body, **actor_context_kwargs())
    return success_response(data={"billing_period": row}, message="Billing period created", status_code=201)


# ---------------------------------------------------------------------------
# 3. Versioned Fee Structures
# ---------------------------------------------------------------------------
@billing_bp.route("/fee-structures", methods=["GET"])
@require_permissions("fees:structures:read", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def list_fee_structures():
    limit, offset = parse_api_pagination()
    include_items = parse_optional_bool_param(request.args.get("include_items"), "include_items") or False
    svc = current_app.extensions["fee_configuration_service"]
    rows = svc.list_fee_structures(
        g.erp_identity.school_id,
        academic_year_id=request.args.get("academic_year_id"),
        class_id=request.args.get("class_id"),
        status=request.args.get("status"),
        include_items=include_items,
        limit=limit,
        offset=offset,
    )
    return success_response(
        data={"fee_structures": rows, "limit": limit, "offset": offset},
        message="Fee structures retrieved",
    )


@billing_bp.route("/fee-structures", methods=["POST"])
@require_permissions("fees:structures:write", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def create_fee_structure():
    body = validate_json_body(request.get_json(silent=True))
    svc = current_app.extensions["fee_configuration_service"]
    row = svc.create_fee_structure(payload=body, **actor_context_kwargs())
    return success_response(data={"fee_structure": row}, message="Fee structure draft created", status_code=201)


@billing_bp.route("/fee-structures/<structure_id>", methods=["GET"])
@require_permissions("fees:structures:read", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def get_fee_structure(structure_id: str):
    svc = current_app.extensions["fee_configuration_service"]
    row = svc.get_fee_structure(school_id=g.erp_identity.school_id, structure_id=structure_id)
    return success_response(data={"fee_structure": row}, message="Fee structure retrieved")


@billing_bp.route("/fee-structures/<structure_id>", methods=["PATCH"])
@require_permissions("fees:structures:write", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def update_draft_fee_structure(structure_id: str):
    body = validate_json_body(request.get_json(silent=True))
    svc = current_app.extensions["fee_configuration_service"]
    row = svc.update_draft_structure(structure_id=structure_id, payload=body, **actor_context_kwargs())
    return success_response(data={"fee_structure": row}, message="Draft fee structure updated")


@billing_bp.route("/fee-structures/<structure_id>/revisions", methods=["POST"])
@require_permissions("fees:structures:write", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def create_fee_structure_revision(structure_id: str):
    body = _optional_json_dict()
    svc = current_app.extensions["fee_configuration_service"]
    row = svc.create_revision(structure_id=structure_id, payload=body, **actor_context_kwargs())
    return success_response(data={"fee_structure": row}, message="Fee structure revision created", status_code=201)


@billing_bp.route("/fee-structures/<structure_id>/activate", methods=["POST"])
@require_permissions("fees:structures:write", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def activate_fee_structure(structure_id: str):
    body = _optional_json_dict()
    archive_overlapping = bool(body.get("archive_overlapping", False))
    svc = current_app.extensions["fee_configuration_service"]
    row = svc.transition_structure_status(
        structure_id=structure_id,
        target_status="ACTIVE",
        archive_overlapping=archive_overlapping,
        **actor_context_kwargs(),
    )
    return success_response(data={"fee_structure": row}, message="Fee structure activated")


@billing_bp.route("/fee-structures/<structure_id>/finalize", methods=["POST"])
@require_permissions("fees:structures:write", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def finalize_fee_structure(structure_id: str):
    body = _optional_json_dict()
    archive_overlapping = bool(body.get("archive_overlapping", False))
    svc = current_app.extensions["fee_configuration_service"]
    row = svc.transition_structure_status(
        structure_id=structure_id,
        target_status="FINALIZED",
        archive_overlapping=archive_overlapping,
        **actor_context_kwargs(),
    )
    return success_response(data={"fee_structure": row}, message="Fee structure finalized")


@billing_bp.route("/fee-structures/<structure_id>/archive", methods=["POST"])
@require_permissions("fees:structures:write", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def archive_fee_structure(structure_id: str):
    svc = current_app.extensions["fee_configuration_service"]
    row = svc.transition_structure_status(
        structure_id=structure_id,
        target_status="ARCHIVED",
        **actor_context_kwargs(),
    )
    return success_response(data={"fee_structure": row}, message="Fee structure archived")


# ---------------------------------------------------------------------------
# 4. Individual Student Fee Assignments & Concessions
# ---------------------------------------------------------------------------
@billing_bp.route("/student-fee-assignments", methods=["GET"])
@require_permissions("fees:assignments:read", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def list_student_fee_assignments():
    limit, offset = parse_api_pagination()
    include_history = parse_optional_bool_param(request.args.get("include_history"), "include_history")
    svc = current_app.extensions["concession_assignment_service"]
    rows = svc.list_assignments(
        g.erp_identity.school_id,
        student_id=request.args.get("student_id"),
        academic_year_id=request.args.get("academic_year_id"),
        fee_head_id=request.args.get("fee_head_id"),
        include_history=bool(include_history),
        limit=limit,
        offset=offset,
    )
    return success_response(
        data={"assignments": rows, "limit": limit, "offset": offset},
        message="Student fee assignments retrieved",
    )


@billing_bp.route("/student-fee-assignments", methods=["POST"])
@require_permissions("fees:assignments:write", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def create_student_fee_assignment():
    body = validate_json_body(request.get_json(silent=True))
    svc = current_app.extensions["concession_assignment_service"]
    row = svc.create_assignment(payload=body, **actor_context_kwargs())
    return success_response(data={"assignment": row}, message="Student fee assignment created", status_code=201)


@billing_bp.route("/student-fee-assignments/<assignment_id>/deactivate", methods=["POST"])
@require_permissions("fees:assignments:write", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def deactivate_student_fee_assignment(assignment_id: str):
    svc = current_app.extensions["concession_assignment_service"]
    row = svc.deactivate_assignment(assignment_id=assignment_id, **actor_context_kwargs())
    return success_response(data={"assignment": row}, message="Student fee assignment deactivated")


@billing_bp.route("/concessions", methods=["GET"])
@require_permissions("fees:concessions:read", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def list_concessions():
    limit, offset = parse_api_pagination()
    svc = current_app.extensions["concession_assignment_service"]
    rows = svc.list_concessions(
        g.erp_identity.school_id,
        student_id=request.args.get("student_id"),
        academic_year_id=request.args.get("academic_year_id"),
        status=request.args.get("status"),
        category=request.args.get("category"),
        limit=limit,
        offset=offset,
    )
    return success_response(data={"concessions": rows, "limit": limit, "offset": offset}, message="Concessions retrieved")


@billing_bp.route("/concessions", methods=["POST"])
@require_permissions("fees:concessions:write", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def create_concession():
    body = validate_json_body(request.get_json(silent=True))
    can_approve = "fees:concessions:approve" in get_permissions_for_role(g.erp_identity.role)
    svc = current_app.extensions["concession_assignment_service"]
    row = svc.create_concession(payload=body, can_approve=can_approve, **actor_context_kwargs())
    return success_response(data={"concession": row}, message="Concession recorded", status_code=201)


@billing_bp.route("/concessions/<concession_id>/approve", methods=["POST"])
@require_permissions("fees:concessions:approve", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def approve_concession(concession_id: str):
    body = _optional_json_dict()
    svc = current_app.extensions["concession_assignment_service"]
    row = svc.transition_concession(
        concession_id=concession_id,
        target_status="APPROVED",
        reason=body.get("reason"),
        **actor_context_kwargs(),
    )
    return success_response(data={"concession": row}, message="Concession approved")


@billing_bp.route("/concessions/<concession_id>/reject", methods=["POST"])
@require_permissions("fees:concessions:approve", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def reject_concession(concession_id: str):
    body = validate_json_body(request.get_json(silent=True))
    svc = current_app.extensions["concession_assignment_service"]
    row = svc.transition_concession(
        concession_id=concession_id,
        target_status="REJECTED",
        reason=body.get("reason"),
        **actor_context_kwargs(),
    )
    return success_response(data={"concession": row}, message="Concession rejected")


@billing_bp.route("/concessions/<concession_id>/revoke", methods=["POST"])
@require_permissions("fees:concessions:approve", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def revoke_concession(concession_id: str):
    body = validate_json_body(request.get_json(silent=True))
    svc = current_app.extensions["concession_assignment_service"]
    row = svc.transition_concession(
        concession_id=concession_id,
        target_status="REVOKED",
        reason=body.get("reason"),
        **actor_context_kwargs(),
    )
    return success_response(data={"concession": row}, message="Concession revoked")


# ---------------------------------------------------------------------------
# 5. Late Fee Rules & Supplementary Application
# ---------------------------------------------------------------------------
@billing_bp.route("/late-fee-rules", methods=["GET"])
@require_permissions("billing:late_fees:read", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def list_late_fee_rules():
    limit, offset = parse_api_pagination()
    is_active = parse_optional_bool_param(request.args.get("is_active"), "is_active")
    svc = current_app.extensions["late_fee_service"]
    rows = svc.list_rules(
        g.erp_identity.school_id,
        academic_year_id=request.args.get("academic_year_id"),
        is_active=is_active,
        limit=limit,
        offset=offset,
    )
    return success_response(
        data={"late_fee_rules": rows, "limit": limit, "offset": offset},
        message="Late fee rules retrieved",
    )


@billing_bp.route("/late-fee-rules", methods=["POST"])
@require_permissions("billing:late_fees:write", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def create_late_fee_rule():
    body = validate_json_body(request.get_json(silent=True))
    svc = current_app.extensions["late_fee_service"]
    row = svc.create_rule(payload=body, **actor_context_kwargs())
    return success_response(data={"late_fee_rule": row}, message="Late fee rule created", status_code=201)


@billing_bp.route("/late-fee-rules/<rule_id>", methods=["PATCH"])
@require_permissions("billing:late_fees:write", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def update_late_fee_rule(rule_id: str):
    body = validate_json_body(request.get_json(silent=True))
    svc = current_app.extensions["late_fee_service"]
    row = svc.update_rule(rule_id=rule_id, payload=body, **actor_context_kwargs())
    return success_response(data={"late_fee_rule": row}, message="Late fee rule updated")


@billing_bp.route("/invoices/<invoice_id>/apply-late-fee", methods=["POST"])
@require_permissions("billing:late_fees:apply", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def apply_late_fee(invoice_id: str):
    body = validate_json_body(request.get_json(silent=True))
    svc = current_app.extensions["late_fee_service"]
    res = svc.apply_late_fee(invoice_id=invoice_id, payload=body, **actor_context_kwargs())
    return success_response(data=res, message="Supplementary late fee invoice processed", status_code=201)


# ---------------------------------------------------------------------------
# 6. Invoice Preview, Generation, Voiding, Statement & PDF
# ---------------------------------------------------------------------------
@billing_bp.route("/invoices", methods=["GET"])
@require_permissions("billing:invoices:read", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def list_invoices():
    limit, offset = parse_api_pagination()
    svc = current_app.extensions["invoice_service"]
    rows = svc.list_invoices(
        g.erp_identity.school_id,
        student_id=request.args.get("student_id"),
        academic_year_id=request.args.get("academic_year_id"),
        status=request.args.get("status"),
        billing_period=request.args.get("billing_period"),
        limit=limit,
        offset=offset,
    )
    return success_response(data={"invoices": rows, "limit": limit, "offset": offset}, message="Invoices retrieved")


@billing_bp.route("/invoices/<invoice_id>", methods=["GET"])
@require_permissions("billing:invoices:read", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def get_invoice(invoice_id: str):
    svc = current_app.extensions["invoice_service"]
    row = svc.get_invoice(school_id=g.erp_identity.school_id, invoice_id=invoice_id)
    return success_response(data={"invoice": row}, message="Invoice retrieved")


@billing_bp.route("/prerequisites", methods=["GET"])
@require_permissions("billing:invoices:preview", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def check_billing_prerequisites():
    svc = current_app.extensions["invoice_service"]
    res = svc.check_billing_prerequisites(
        school_id=g.erp_identity.school_id,
        academic_year_id=request.args.get("academic_year_id"),
        class_id=request.args.get("class_id") or None,
        section_id=request.args.get("section_id") or None,
        billing_period_id=request.args.get("billing_period_id") or None,
        as_of_date=request.args.get("as_of_date") or None,
    )
    return success_response(data=res, message="Billing prerequisites inspected")


@billing_bp.route("/invoices/preview", methods=["POST"])
@require_permissions("billing:invoices:preview", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def preview_single_invoice():
    body = validate_json_body(request.get_json(silent=True))
    svc = current_app.extensions["invoice_service"]
    res = svc.preview_single(payload=body, **actor_context_kwargs())
    return success_response(data=res, message="Invoice preview computed")


@billing_bp.route("/invoices/generate", methods=["POST"])
@require_permissions("billing:invoices:generate", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def generate_single_invoice():
    body = validate_json_body(request.get_json(silent=True))
    svc = current_app.extensions["invoice_service"]
    res = svc.execute_generation(payload=body, is_bulk=False, **actor_context_kwargs())
    return success_response(data=res, message="Invoice generated", status_code=201)


@billing_bp.route("/invoices/supplementary/preview", methods=["POST"])
@require_permissions("billing:supplementary_charges:preview", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def preview_supplementary_invoice():
    body = validate_json_body(request.get_json(silent=True))
    svc = current_app.extensions["invoice_service"]
    res = svc.preview_supplementary_charge(payload=body, **actor_context_kwargs())
    return success_response(data=res, message="Supplementary charge preview computed")


@billing_bp.route("/invoices/supplementary/generate", methods=["POST"])
@require_permissions("billing:supplementary_charges:create", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def generate_supplementary_invoice():
    body = validate_json_body(request.get_json(silent=True))
    svc = current_app.extensions["invoice_service"]
    res = svc.execute_supplementary_charge(payload=body, **actor_context_kwargs())
    return success_response(data=res, message="Supplementary charge invoice generated", status_code=201)


@billing_bp.route("/invoices/bulk-preview", methods=["POST"])
@require_permissions("billing:invoices:bulk_generate", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def preview_bulk_invoices():
    body = validate_json_body(request.get_json(silent=True))
    svc = current_app.extensions["invoice_service"]
    res = svc.preview_bulk(payload=body, **actor_context_kwargs())
    return success_response(data=res, message="Bulk invoice preview computed")


@billing_bp.route("/invoices/bulk-generate", methods=["POST"])
@require_permissions("billing:invoices:bulk_generate", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def generate_bulk_invoices():
    body = validate_json_body(request.get_json(silent=True))
    svc = current_app.extensions["invoice_service"]
    res = svc.execute_generation(payload=body, is_bulk=True, **actor_context_kwargs())
    return success_response(data=res, message="Bulk invoices generated", status_code=201)


@billing_bp.route("/invoices/<invoice_id>/void", methods=["POST"])
@require_permissions("billing:invoices:void", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def void_invoice(invoice_id: str):
    body = validate_json_body(request.get_json(silent=True))
    reason = require_non_empty_str(body.get("reason"), "reason", 500)
    svc = current_app.extensions["invoice_service"]
    res = svc.void_unpaid_invoice(invoice_id=invoice_id, reason=reason, **actor_context_kwargs())
    return success_response(data={"invoice": res}, message="Unpaid invoice voided and reversed in ledger")


@billing_bp.route("/invoices/<invoice_id>/document-data", methods=["GET"])
@require_permissions("billing:invoices:pdf", scope="school")
@require_entitlement("BILLING", feature_key="PDF_INVOICE", domain_scope="ERP")
def get_invoice_document_data(invoice_id: str):
    doc_svc = current_app.extensions["invoice_document_service"]
    res = doc_svc.get_invoice_document_data(
        g.erp_identity.school_id,
        invoice_id,
        actor_id=g.erp_identity.user_id,
        actor_role=g.erp_identity.role,
        actor_code=g.erp_identity.user_code,
        ip_address=request.remote_addr,
        request_id=actor_context_kwargs().get("request_id"),
    )
    return success_response(data=res, message="Authorized invoice document data retrieved")


@billing_bp.route("/students/<student_id>/statement", methods=["GET"])
@require_permissions("billing:invoices:read", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
def get_student_statement(student_id: str):
    svc = current_app.extensions["invoice_service"]
    minimal = g.erp_identity.role.upper() == "CASHIER"
    all_sessions = str(request.args.get("all_sessions") or "").strip().lower() in ("true", "1", "yes")
    include_items = str(request.args.get("include_items") or "").strip().lower() in ("true", "1", "yes")
    res = svc.get_student_statement(
        school_id=g.erp_identity.school_id,
        student_id=student_id,
        academic_year_id=request.args.get("academic_year_id"),
        minimal=minimal,
        all_sessions=all_sessions,
        from_date=request.args.get("from_date"),
        to_date=request.args.get("to_date"),
        include_items=include_items,
    )
    return success_response(data=res, message="Student billing statement retrieved")


# ---------------------------------------------------------------------------
# 7. School-Scoped Billing Reports
# ---------------------------------------------------------------------------
@billing_bp.route("/reports/<report_name>", methods=["GET"])
@require_permissions("reports:finance:read", scope="school")
@require_entitlement("BILLING", domain_scope="ERP")
@require_entitlement("REPORTS", domain_scope="ERP")
def get_billing_report(report_name: str):
    limit, offset = parse_api_pagination()
    only_with_dues = bool(parse_optional_bool_param(request.args.get("only_with_dues"), "only_with_dues"))
    svc = current_app.extensions["billing_report_service"]
    res = svc.generate_report(
        g.erp_identity.school_id,
        report_name,
        academic_year_id=request.args.get("academic_year_id"),
        class_id=request.args.get("class_id"),
        student_id=request.args.get("student_id"),
        status=request.args.get("status"),
        only_with_dues=only_with_dues,
        limit=limit,
        offset=offset,
    )
    return success_response(data=res, message="Billing report retrieved")
