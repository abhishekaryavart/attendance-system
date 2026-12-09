"""Student Session Enrollment API endpoints under /api/erp/enrollments/."""

from __future__ import annotations

from flask import Blueprint, current_app, g, request

from app.api._request_helpers import actor_context_kwargs, parse_api_pagination
from app.auth.decorators import require_entitlement, require_permissions
from app.utils.responses import success_response
from app.utils.validators import validate_json_body
from app.version import API_PREFIX

enrollments_bp = Blueprint("erp_enrollments", __name__, url_prefix=f"{API_PREFIX}/enrollments")


@enrollments_bp.route("", methods=["GET"])
@require_permissions("students:enrollments:read", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def list_enrollments():
    limit, offset = parse_api_pagination()
    ident = g.erp_identity
    svc = current_app.extensions["enrollment_service"]
    rows = svc.list_enrollments(
        ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        academic_year_id=request.args.get("academic_year_id"),
        class_id=request.args.get("class_id"),
        section_id=request.args.get("section_id"),
        student_id=request.args.get("student_id"),
        enrollment_status=request.args.get("enrollment_status"),
        limit=limit,
        offset=offset,
    )
    return success_response(
        data={"enrollments": rows, "limit": limit, "offset": offset},
        message="Enrollments retrieved",
        status_code=200,
    )


@enrollments_bp.route("", methods=["POST"])
@require_permissions("students:enrollments:manage", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def create_enrollment():
    data = validate_json_body(required_fields=["student_id", "academic_year_id", "class_id"])
    svc = current_app.extensions["enrollment_service"]
    created = svc.create_enrollment(payload=data, **actor_context_kwargs())
    return success_response(data={"enrollment": created}, message="Enrollment created", status_code=201)


@enrollments_bp.route("/<enrollment_id>", methods=["GET"])
@require_permissions("students:enrollments:read", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def get_enrollment(enrollment_id: str):
    ident = g.erp_identity
    svc = current_app.extensions["enrollment_service"]
    row = svc.get_enrollment(
        school_id=ident.school_id,
        enrollment_id=enrollment_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
    )
    return success_response(data={"enrollment": row}, message="Enrollment retrieved", status_code=200)


@enrollments_bp.route("/<enrollment_id>", methods=["PATCH"])
@require_permissions("students:enrollments:manage", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def update_enrollment(enrollment_id: str):
    data = validate_json_body()
    svc = current_app.extensions["enrollment_service"]
    updated = svc.update_enrollment_placement(
        enrollment_id=enrollment_id,
        payload=data,
        **actor_context_kwargs(),
    )
    return success_response(data={"enrollment": updated}, message="Enrollment updated", status_code=200)
