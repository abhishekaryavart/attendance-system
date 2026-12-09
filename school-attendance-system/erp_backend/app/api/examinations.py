"""Step 10 Examinations, Admit Cards, Marks & Report Cards API Blueprint."""

from __future__ import annotations

from flask import Blueprint, current_app, g, make_response, request

from app.api._request_helpers import actor_context_kwargs, parse_api_pagination
from app.auth.decorators import require_entitlement, require_permissions
from app.services.receipt_service import _parse_optional_bool_filter
from app.utils.exceptions import ValidationError
from app.utils.responses import success_response
from app.utils.validators import validate_json_body
from app.version import API_PREFIX

exams_bp = Blueprint("erp_exams", __name__, url_prefix=f"{API_PREFIX}/exams")


def _no_store_response(data: dict, message: str, *, status_code: int = 200):
    resp = make_response(success_response(data=data, message=message, status_code=status_code))
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


def _read_body() -> dict:
    return validate_json_body(request.get_json(silent=True))


# ---------------------------------------------------------------------------
# 1. Grading Scales
# ---------------------------------------------------------------------------

@exams_bp.route("/grading-scales", methods=["GET"])
@require_permissions("exams:read", scope="school")
@require_entitlement("EXAMS", domain_scope="ERP")
def list_grading_scales():
    svc = current_app.extensions["exam_service"]
    data = svc.list_grading_scales(school_id=g.erp_identity.school_id, scale_name=request.args.get("scale_name"))
    return _no_store_response(data, "Grading scale retrieved")


@exams_bp.route("/grading-scales", methods=["PUT"])
@require_permissions("exams:grading:manage", scope="school")
@require_entitlement("EXAMS", domain_scope="ERP")
def replace_grading_scale():
    body = _read_body()
    ctx = actor_context_kwargs()
    svc = current_app.extensions["exam_service"]
    data = svc.replace_grading_scale(**ctx, payload=body)
    return _no_store_response(data, "Grading scale updated")


# ---------------------------------------------------------------------------
# 2. Eligibility Rules (Optional Fee Gate Config)
# ---------------------------------------------------------------------------

@exams_bp.route("/eligibility-rules", methods=["GET"])
@require_permissions("admit_cards:read", scope="school")
@require_entitlement("ADMIT_CARDS", domain_scope="ERP")
def list_eligibility_rules():
    svc = current_app.extensions["exam_service"]
    data = svc.list_eligibility_rules(school_id=g.erp_identity.school_id)
    return _no_store_response(data, "Eligibility rules retrieved")


@exams_bp.route("/eligibility-rules", methods=["POST"])
@require_permissions("admit_cards:issue", scope="school")
@require_entitlement("ADMIT_CARDS", domain_scope="ERP")
def create_eligibility_rule():
    body = _read_body()
    ident = g.erp_identity
    svc = current_app.extensions["exam_service"]
    data = svc.create_eligibility_rule(school_id=ident.school_id, actor_id=ident.user_id, actor_role=ident.role, payload=body)
    return _no_store_response(data, "Eligibility rule created", status_code=201)


# ---------------------------------------------------------------------------
# 3. Examinations & Schedules
# ---------------------------------------------------------------------------

@exams_bp.route("", methods=["GET"])
@require_permissions("exams:read", scope="school")
@require_entitlement("EXAMS", domain_scope="ERP")
def list_exams():
    limit, offset = parse_api_pagination()
    svc = current_app.extensions["exam_service"]
    data = svc.list_exams(
        school_id=g.erp_identity.school_id,
        academic_year_id=request.args.get("academic_year_id"),
        status=request.args.get("status"),
        limit=limit,
        offset=offset,
    )
    return _no_store_response(data, "Examinations retrieved")


@exams_bp.route("", methods=["POST"])
@require_permissions("exams:manage", scope="school")
@require_entitlement("EXAMS", domain_scope="ERP")
def create_exam():
    body = _read_body()
    ctx = actor_context_kwargs()
    svc = current_app.extensions["exam_service"]
    data = svc.create_exam(**ctx, payload=body)
    return _no_store_response(data, "Examination created", status_code=201)


@exams_bp.route("/<exam_id>", methods=["GET"])
@require_permissions("exams:read", scope="school")
@require_entitlement("EXAMS", domain_scope="ERP")
def get_exam_detail(exam_id: str):
    ident = g.erp_identity
    svc = current_app.extensions["exam_service"]
    data = svc.get_exam_detail(school_id=ident.school_id, actor_id=ident.user_id, actor_role=ident.role, exam_id=exam_id)
    return _no_store_response(data, "Examination detail retrieved")


@exams_bp.route("/<exam_id>", methods=["PATCH"])
@require_permissions("exams:manage", scope="school")
@require_entitlement("EXAMS", domain_scope="ERP")
def update_exam(exam_id: str):
    body = _read_body()
    ctx = actor_context_kwargs()
    svc = current_app.extensions["exam_service"]
    data = svc.update_exam(**ctx, exam_id=exam_id, payload=body)
    return _no_store_response(data, "Examination updated")


@exams_bp.route("/<exam_id>/schedules", methods=["GET"])
@require_permissions("exams:schedules:read", scope="school")
@require_entitlement("EXAMS", domain_scope="ERP")
def list_exam_schedules(exam_id: str):
    ident = g.erp_identity
    svc = current_app.extensions["exam_service"]
    data = svc.list_schedules(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        exam_id=exam_id,
        class_id=request.args.get("class_id"),
    )
    return _no_store_response(data, "Examination schedules retrieved")


@exams_bp.route("/<exam_id>/schedules", methods=["POST"])
@require_permissions("exams:schedules:write", scope="school")
@require_entitlement("EXAMS", domain_scope="ERP")
def create_exam_schedule(exam_id: str):
    body = _read_body()
    ctx = actor_context_kwargs()
    svc = current_app.extensions["exam_service"]
    data = svc.create_schedule(**ctx, exam_id=exam_id, payload=body)
    return _no_store_response(data, "Examination schedule created", status_code=201)


@exams_bp.route("/<exam_id>/schedules/<schedule_id>", methods=["PATCH"])
@require_permissions("exams:schedules:write", scope="school")
@require_entitlement("EXAMS", domain_scope="ERP")
def update_exam_schedule(exam_id: str, schedule_id: str):
    body = _read_body()
    ctx = actor_context_kwargs()
    svc = current_app.extensions["exam_service"]
    data = svc.update_schedule(**ctx, exam_id=exam_id, schedule_id=schedule_id, payload=body)
    return _no_store_response(data, "Examination schedule updated")


# ---------------------------------------------------------------------------
# 4. Admit Cards (Module: ADMIT_CARDS)
# ---------------------------------------------------------------------------

@exams_bp.route("/<exam_id>/admit-cards/eligibility", methods=["GET"])
@require_permissions("admit_cards:read", scope="school")
@require_entitlement("ADMIT_CARDS", domain_scope="ERP")
def check_admit_card_eligibility(exam_id: str):
    svc = current_app.extensions["exam_service"]
    data = svc.check_admit_card_eligibility(
        school_id=g.erp_identity.school_id,
        exam_id=exam_id,
        student_id=request.args.get("student_id"),
        class_id=request.args.get("class_id"),
        section_id=request.args.get("section_id"),
    )
    return _no_store_response(data, "Admit card eligibility evaluated")


@exams_bp.route("/<exam_id>/admit-cards/issue", methods=["POST"])
@require_permissions("admit_cards:issue", scope="school")
@require_entitlement("ADMIT_CARDS", domain_scope="ERP")
def issue_admit_cards(exam_id: str):
    body = _read_body()
    ctx = actor_context_kwargs()
    svc = current_app.extensions["exam_service"]
    data = svc.issue_admit_cards(**ctx, exam_id=exam_id, payload=body)
    code = 201 if data.get("issued_count", 0) > 0 else 200
    return _no_store_response(data, "Admit card issuance processed", status_code=code)


@exams_bp.route("/<exam_id>/admit-cards", methods=["GET"])
@require_permissions("admit_cards:read", scope="school")
@require_entitlement("ADMIT_CARDS", domain_scope="ERP")
def list_admit_cards(exam_id: str):
    limit, offset = parse_api_pagination()
    svc = current_app.extensions["exam_service"]
    data = svc.list_admit_cards(
        school_id=g.erp_identity.school_id,
        exam_id=exam_id,
        class_id=request.args.get("class_id"),
        section_id=request.args.get("section_id"),
        status=request.args.get("status"),
        limit=limit,
        offset=offset,
    )
    return _no_store_response(data, "Admit cards retrieved")


@exams_bp.route("/<exam_id>/admit-cards/<admit_card_id>/revoke", methods=["POST"])
@require_permissions("admit_cards:issue", scope="school")
@require_entitlement("ADMIT_CARDS", domain_scope="ERP")
def revoke_admit_card(exam_id: str, admit_card_id: str):
    body = _read_body()
    ctx = actor_context_kwargs()
    svc = current_app.extensions["exam_service"]
    data = svc.revoke_admit_card(**ctx, exam_id=exam_id, admit_card_id=admit_card_id, reason=body.get("reason"))
    return _no_store_response(data, "Admit card revoked")


@exams_bp.route("/<exam_id>/admit-cards/<admit_card_id>/document-data", methods=["GET"])
@require_permissions("admit_cards:read", scope="school")
@require_entitlement("ADMIT_CARDS", domain_scope="ERP")
def get_admit_card_document_data(exam_id: str, admit_card_id: str):
    is_reprint = bool(_parse_optional_bool_filter(request.args.get("reprint"), "reprint"))
    svc = current_app.extensions["exam_service"]
    data = svc.get_admit_card_document_data(
        school_id=g.erp_identity.school_id, exam_id=exam_id, admit_card_id=admit_card_id, reprint=is_reprint
    )
    return _no_store_response(data, "Admit card document data retrieved")


@exams_bp.route("/<exam_id>/admit-cards/bulk-document-data", methods=["GET"])
@require_permissions("admit_cards:read", scope="school")
@require_entitlement("ADMIT_CARDS", domain_scope="ERP")
def get_bulk_admit_cards_document_data(exam_id: str):
    limit, offset = parse_api_pagination()
    svc = current_app.extensions["exam_service"]
    data = svc.get_bulk_admit_cards_document_data(
        school_id=g.erp_identity.school_id,
        exam_id=exam_id,
        class_id=request.args.get("class_id"),
        section_id=request.args.get("section_id"),
        limit=limit,
        offset=offset,
    )
    return _no_store_response(data, "Bulk admit card document data retrieved")


# ---------------------------------------------------------------------------
# 5. Marks Entry, Publication & Report Cards (Module: EXAMS)
# ---------------------------------------------------------------------------

@exams_bp.route("/<exam_id>/schedules/<schedule_id>/marks", methods=["GET"])
@require_permissions("exams:marks:read", scope="school")
@require_entitlement("EXAMS", domain_scope="ERP")
def get_schedule_marks(exam_id: str, schedule_id: str):
    ident = g.erp_identity
    svc = current_app.extensions["exam_service"]
    data = svc.get_schedule_marks(
        school_id=ident.school_id, actor_id=ident.user_id, actor_role=ident.role, exam_id=exam_id, schedule_id=schedule_id
    )
    return _no_store_response(data, "Examination marks retrieved")


@exams_bp.route("/<exam_id>/schedules/<schedule_id>/marks", methods=["POST"])
@require_permissions("exams:marks:write", scope="school")
@require_entitlement("EXAMS", domain_scope="ERP")
def submit_schedule_marks(exam_id: str, schedule_id: str):
    body = _read_body()
    ctx = actor_context_kwargs()
    svc = current_app.extensions["exam_service"]
    data = svc.submit_schedule_marks(**ctx, exam_id=exam_id, schedule_id=schedule_id, payload=body)
    return _no_store_response(data, "Examination marks saved")


@exams_bp.route("/<exam_id>/publish", methods=["POST"])
@require_permissions("exams:results:publish", scope="school")
@require_entitlement("EXAMS", domain_scope="ERP")
def publish_exam_results(exam_id: str):
    raw = request.get_json(silent=True)
    body = {} if raw is None else validate_json_body(raw)
    ctx = actor_context_kwargs()
    svc = current_app.extensions["exam_service"]
    data = svc.publish_exam_results(**ctx, exam_id=exam_id, payload=body)
    return _no_store_response(data, "Examination results published")


@exams_bp.route("/<exam_id>/report-cards/students/<student_id>/document-data", methods=["GET"])
@require_permissions("exams:results:read", scope="school")
@require_entitlement("EXAMS", domain_scope="ERP")
def get_student_report_card_document_data(exam_id: str, student_id: str):
    ident = g.erp_identity
    svc = current_app.extensions["exam_service"]
    data = svc.get_student_report_card_document_data(
        school_id=ident.school_id, actor_id=ident.user_id, actor_role=ident.role, exam_id=exam_id, student_id=student_id
    )
    return _no_store_response(data, "Student report card document data retrieved")


@exams_bp.route("/<exam_id>/report-cards/document-data", methods=["GET"])
@require_permissions("exams:results:read", scope="school")
@require_entitlement("EXAMS", domain_scope="ERP")
def get_class_report_cards_document_data(exam_id: str):
    limit, offset = parse_api_pagination()
    class_id = request.args.get("class_id")
    if not class_id:
        raise ValidationError("Query parameter 'class_id' is required for class-wise report cards.", error_code="MISSING_CLASS_ID")
    ident = g.erp_identity
    svc = current_app.extensions["exam_service"]
    data = svc.get_class_report_cards_document_data(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        exam_id=exam_id,
        class_id=class_id,
        section_id=request.args.get("section_id"),
        limit=limit,
        offset=offset,
    )
    return _no_store_response(data, "Class report cards document data retrieved")
