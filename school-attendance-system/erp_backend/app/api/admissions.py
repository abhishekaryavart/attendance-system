"""Student Admission Applications API endpoints under /api/erp/admissions/."""

from __future__ import annotations

from flask import Blueprint, current_app, g, request

from app.api._request_helpers import (
    actor_context_kwargs,
    parse_api_pagination,
    read_multipart_upload,
)
from app.auth.decorators import require_entitlement, require_permissions
from app.auth.permissions import get_permissions_for_role
from app.utils.exceptions import ForbiddenError
from app.utils.responses import success_response
from app.utils.validators import validate_json_body
from app.version import API_PREFIX

admissions_bp = Blueprint("erp_admissions", __name__, url_prefix=f"{API_PREFIX}/admissions")


@admissions_bp.route("/applications", methods=["GET"])
@require_permissions("admissions:read", scope="school")
@require_entitlement("ADMISSION", domain_scope="ERP")
def list_admission_applications():
    limit, offset = parse_api_pagination()
    svc = current_app.extensions["admission_service"]
    rows = svc.list_applications(
        g.erp_identity.school_id,
        status=request.args.get("status"),
        academic_year_id=request.args.get("academic_year_id"),
        applied_class_id=request.args.get("applied_class_id"),
        search=request.args.get("search"),
        limit=limit,
        offset=offset,
    )
    return success_response(
        data={"applications": rows, "limit": limit, "offset": offset},
        message="Admission applications retrieved",
        status_code=200,
    )


@admissions_bp.route("/applications", methods=["POST"])
@require_permissions("admissions:create", scope="school")
@require_entitlement("ADMISSION", domain_scope="ERP")
def create_admission_application():
    data = validate_json_body(
        required_fields=[
            "academic_year_id",
            "applied_class_id",
            "student_name",
            "guardian_name",
            "guardian_phone",
        ]
    )
    role_perms = get_permissions_for_role(g.erp_identity.role)
    can_direct = False
    if data.get("direct_admit"):
        if "admissions:approve" not in role_perms or "students:enrollments:manage" not in role_perms:
            raise ForbiddenError(
                "Direct admission requires admissions:approve and students:enrollments:manage permissions.",
                error_code="INSUFFICIENT_PERMISSION",
            )
        current_app.extensions["entitlement_service"].assert_access(
            school_id=g.erp_identity.school_id,
            module_key="STUDENTS",
            domain_scope="ERP",
            http_method=request.method,
        )
        can_direct = True

    svc = current_app.extensions["admission_service"]
    result = svc.create_application(
        payload=data,
        can_approve_direct=can_direct,
        can_manage_identifiers=("students:identifiers:manage" in role_perms),
        **actor_context_kwargs(),
    )
    return success_response(data=result, message="Admission application created", status_code=201)


@admissions_bp.route("/applications/<application_id>", methods=["GET"])
@require_permissions("admissions:read", scope="school")
@require_entitlement("ADMISSION", domain_scope="ERP")
def get_admission_application(application_id: str):
    svc = current_app.extensions["admission_service"]
    row = svc.get_application(school_id=g.erp_identity.school_id, application_id=application_id)
    return success_response(data={"application": row}, message="Admission application retrieved", status_code=200)


@admissions_bp.route("/applications/<application_id>", methods=["PATCH"])
@require_permissions("admissions:review", scope="school")
@require_entitlement("ADMISSION", domain_scope="ERP")
def update_admission_application(application_id: str):
    data = validate_json_body()
    role_perms = get_permissions_for_role(g.erp_identity.role)
    svc = current_app.extensions["admission_service"]
    updated = svc.update_application(
        application_id=application_id,
        payload=data,
        can_manage_identifiers=("students:identifiers:manage" in role_perms),
        **actor_context_kwargs(),
    )
    return success_response(data={"application": updated}, message="Admission application updated", status_code=200)


def _transition_admission(application_id: str, target_status: str, message: str):
    data = request.get_json(silent=True) if request.is_json else {}
    reason = data.get("reason") if isinstance(data, dict) else None
    svc = current_app.extensions["admission_service"]
    updated = svc.transition_status(
        application_id=application_id,
        target_status=target_status,
        reason=reason,
        **actor_context_kwargs(),
    )
    return success_response(data={"application": updated}, message=message, status_code=200)


@admissions_bp.route("/applications/<application_id>/submit", methods=["POST"])
@require_permissions("admissions:create", scope="school")
@require_entitlement("ADMISSION", domain_scope="ERP")
def submit_admission_application(application_id: str):
    return _transition_admission(application_id, "APPLIED", "Admission application submitted")


@admissions_bp.route("/applications/<application_id>/verify-documents", methods=["POST"])
@require_permissions("admissions:review", scope="school")
@require_entitlement("ADMISSION", domain_scope="ERP")
def verify_admission_documents(application_id: str):
    return _transition_admission(application_id, "DOCUMENTS_VERIFIED", "Admission documents marked verified")


@admissions_bp.route("/applications/<application_id>/approve", methods=["POST"])
@require_permissions("admissions:approve", scope="school")
@require_entitlement("ADMISSION", domain_scope="ERP")
def approve_admission_application(application_id: str):
    return _transition_admission(application_id, "APPROVED", "Admission application approved")


@admissions_bp.route("/applications/<application_id>/reject", methods=["POST"])
@require_permissions("admissions:reject", scope="school")
@require_entitlement("ADMISSION", domain_scope="ERP")
def reject_admission_application(application_id: str):
    data = validate_json_body(required_fields=["reason"])
    svc = current_app.extensions["admission_service"]
    updated = svc.transition_status(
        application_id=application_id,
        target_status="REJECTED",
        reason=data.get("reason"),
        **actor_context_kwargs(),
    )
    return success_response(data={"application": updated}, message="Admission application rejected", status_code=200)


@admissions_bp.route("/applications/<application_id>/withdraw", methods=["POST"])
@require_permissions("admissions:review", scope="school")
@require_entitlement("ADMISSION", domain_scope="ERP")
def withdraw_admission_application(application_id: str):
    return _transition_admission(application_id, "WITHDRAWN", "Admission application withdrawn")


@admissions_bp.route("/applications/<application_id>/convert", methods=["POST"])
@require_permissions("admissions:approve", "students:enrollments:manage", scope="school")
@require_entitlement("ADMISSION", domain_scope="ERP")
@require_entitlement("STUDENTS", domain_scope="ERP")
def convert_admission_application(application_id: str):
    data = request.get_json(silent=True) if request.is_json else {}
    if data is None:
        data = {}
    role_perms = get_permissions_for_role(g.erp_identity.role)
    svc = current_app.extensions["admission_service"]
    result = svc.convert_application(
        application_id=application_id,
        payload=data,
        can_manage_identifiers=("students:identifiers:manage" in role_perms),
        **actor_context_kwargs(),
    )
    status_code = 200 if result.get("already_converted") else 201
    return success_response(data=result, message="Admission converted to student enrollment", status_code=status_code)


@admissions_bp.route("/applications/<application_id>/identifiers", methods=["GET"])
@require_permissions("students:identifiers:read", scope="school")
@require_entitlement("ADMISSION", domain_scope="ERP")
def get_admission_identifiers(application_id: str):
    svc = current_app.extensions["admission_service"]
    result = svc.get_application_identifiers(
        application_id=application_id,
        **actor_context_kwargs(),
    )
    return success_response(data={"identifiers": result}, message="Admission identifiers retrieved", status_code=200)


@admissions_bp.route("/applications/<application_id>/medical-profile", methods=["GET"])
@require_permissions("admissions:read", "students:medical:read", scope="school")
@require_entitlement("ADMISSION", domain_scope="ERP")
def get_admission_medical_profile(application_id: str):
    med_svc = current_app.extensions["medical_profile_service"]
    result = med_svc.get_admission_medical_profile(
        application_id=application_id,
        **actor_context_kwargs(),
    )
    return success_response(data={"medical_profile": result}, message="Admission medical profile retrieved", status_code=200)


@admissions_bp.route("/applications/<application_id>/medical-profile", methods=["PUT"])
@require_permissions("admissions:review", "students:medical:manage", scope="school")
@require_entitlement("ADMISSION", domain_scope="ERP")
def upsert_admission_medical_profile(application_id: str):
    data = validate_json_body()
    med_svc = current_app.extensions["medical_profile_service"]
    result = med_svc.upsert_admission_medical_profile(
        application_id=application_id,
        payload=data,
        **actor_context_kwargs(),
    )
    return success_response(data={"medical_profile": result}, message="Admission medical profile updated", status_code=200)


@admissions_bp.route("/applications/<application_id>/documents", methods=["GET"])
@require_permissions("admissions:read", "files:read", scope="school")
@require_entitlement("ADMISSION", domain_scope="ERP")
@require_entitlement("FILES", domain_scope="ERP")
def list_admission_documents(application_id: str):
    limit, offset = parse_api_pagination()
    file_svc = current_app.extensions["file_storage_service"]
    rows = file_svc.list_owner_files(
        school_id=g.erp_identity.school_id,
        owner_entity_type="ADMISSION",
        owner_entity_id=application_id,
        category=request.args.get("category"),
        limit=limit,
        offset=offset,
    )
    return success_response(
        data={"documents": rows, "limit": limit, "offset": offset},
        message="Admission documents retrieved",
        status_code=200,
    )


@admissions_bp.route("/applications/<application_id>/documents", methods=["POST"])
@require_permissions("admissions:review", "files:upload", scope="school")
@require_entitlement("ADMISSION", domain_scope="ERP")
@require_entitlement("FILES", domain_scope="ERP")
def upload_admission_document(application_id: str):
    cfg = current_app.extensions["erp_config"]
    category = (request.form.get("category") or "DOCUMENT").strip().upper()
    max_bytes = cfg.ERP_PHOTO_MAX_BYTES if category == "PHOTO" else cfg.ERP_DOCUMENT_MAX_BYTES
    orig_name, raw_bytes = read_multipart_upload("file", max_bytes=max_bytes)

    file_svc = current_app.extensions["file_storage_service"]
    uploaded = file_svc.upload_student_file(
        owner_entity_type="ADMISSION",
        owner_entity_id=application_id,
        category=category,
        original_filename=orig_name,
        raw_bytes=raw_bytes,
        set_as_student_photo=False,
        **actor_context_kwargs(),
    )
    return success_response(data={"document": uploaded}, message="Admission document uploaded", status_code=201)
