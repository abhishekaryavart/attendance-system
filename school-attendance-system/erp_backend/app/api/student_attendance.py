"""Step 11 Mobile-First Student Attendance & Read-Only Reports API Blueprint."""

from __future__ import annotations

from flask import Blueprint, current_app, g, make_response, request

from app.api._request_helpers import actor_context_kwargs, parse_api_pagination
from app.auth.decorators import require_entitlement, require_mobile_attendance_session, require_permissions
from app.utils.exceptions import ValidationError
from app.utils.responses import success_response
from app.utils.validators import validate_json_body
from app.version import API_PREFIX

student_attendance_bp = Blueprint(
    "erp_student_attendance",
    __name__,
    url_prefix=f"{API_PREFIX}/student-attendance",
)


def _no_store_response(data: dict, message: str, *, status_code: int = 200):
    resp = make_response(success_response(data=data, message=message, status_code=status_code))
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@student_attendance_bp.route("/authorized-classes", methods=["GET"])
@require_permissions("attendance:student:read", scope="school")
@require_entitlement("STUDENT_ATTENDANCE", domain_scope="ERP")
def list_authorized_classes():
    ident = g.erp_identity
    svc = current_app.extensions["student_attendance_service"]
    data = svc.get_authorized_classes(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        academic_year_id=request.args.get("academic_year_id"),
    )
    return _no_store_response(data, "Authorized attendance classes retrieved")


@student_attendance_bp.route("/roster", methods=["GET"])
@require_permissions("attendance:student:read", scope="school")
@require_entitlement("STUDENT_ATTENDANCE", domain_scope="ERP")
def get_class_roster():
    class_id = request.args.get("class_id")
    if not class_id:
        raise ValidationError("Query parameter 'class_id' is required.")
    ident = g.erp_identity
    svc = current_app.extensions["student_attendance_service"]
    data = svc.get_class_roster(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        academic_year_id=request.args.get("academic_year_id"),
        class_id=class_id,
        section_id=request.args.get("section_id"),
        attendance_date=request.args.get("attendance_date"),
    )
    return _no_store_response(data, "Student attendance roster retrieved")


@student_attendance_bp.route("/mark", methods=["POST"])
@require_permissions("attendance:student:mark", scope="school")
@require_entitlement("STUDENT_ATTENDANCE", domain_scope="ERP")
@require_mobile_attendance_session
def mark_bulk_attendance():
    body = validate_json_body(required_fields=["class_id", "records"])
    svc = current_app.extensions["student_attendance_service"]
    data = svc.mark_bulk_attendance(**actor_context_kwargs(), payload=body)
    return _no_store_response(data, "Student attendance marked", status_code=201)


@student_attendance_bp.route("/correct", methods=["POST"])
@require_permissions("attendance:student:correct", scope="school")
@require_entitlement("STUDENT_ATTENDANCE", domain_scope="ERP")
@require_mobile_attendance_session
def correct_attendance():
    body = validate_json_body(required_fields=["status", "reason"])
    svc = current_app.extensions["student_attendance_service"]
    data = svc.correct_attendance(**actor_context_kwargs(), payload=body)
    return _no_store_response(data, "Student attendance corrected")


@student_attendance_bp.route("/history", methods=["GET"])
@require_permissions("attendance:student:read", scope="school")
@require_entitlement("STUDENT_ATTENDANCE", domain_scope="ERP")
def get_attendance_history():
    limit, offset = parse_api_pagination()
    ident = g.erp_identity
    svc = current_app.extensions["student_attendance_service"]
    data = svc.get_history(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        academic_year_id=request.args.get("academic_year_id"),
        class_id=request.args.get("class_id"),
        section_id=request.args.get("section_id"),
        student_id=request.args.get("student_id"),
        start_date=request.args.get("start_date"),
        end_date=request.args.get("end_date"),
        status=request.args.get("status"),
        limit=limit,
        offset=offset,
    )
    return _no_store_response(data, "Student attendance history retrieved")


@student_attendance_bp.route("/reports/<report_name>", methods=["GET"])
@require_permissions("attendance:student:reports:read", scope="school")
@require_entitlement("STUDENT_ATTENDANCE", domain_scope="ERP")
def get_attendance_report(report_name: str):
    limit, offset = parse_api_pagination()
    ident = g.erp_identity
    svc = current_app.extensions["student_attendance_service"]
    data = svc.get_report(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        report_name=report_name,
        academic_year_id=request.args.get("academic_year_id"),
        class_id=request.args.get("class_id"),
        section_id=request.args.get("section_id"),
        student_id=request.args.get("student_id"),
        start_date=request.args.get("start_date"),
        end_date=request.args.get("end_date"),
        limit=limit,
        offset=offset,
    )
    return _no_store_response(data, "Student attendance report retrieved")
