"""Guardian Directory API endpoints under /api/erp/guardians/."""

from __future__ import annotations

from flask import Blueprint, current_app, g, request

from app.api._request_helpers import (
    actor_context_kwargs,
    parse_api_pagination,
    parse_optional_bool_param,
    read_multipart_upload,
)
from app.auth.decorators import require_entitlement, require_permissions
from app.utils.responses import success_response
from app.utils.validators import validate_json_body
from app.version import API_PREFIX

guardians_bp = Blueprint("erp_guardians", __name__, url_prefix=f"{API_PREFIX}/guardians")


@guardians_bp.route("", methods=["GET"])
@require_permissions("students:guardians:read", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def list_guardians():
    limit, offset = parse_api_pagination()
    is_active = parse_optional_bool_param(request.args.get("is_active"), "is_active")
    svc = current_app.extensions["guardian_service"]
    rows = svc.list_guardians(
        g.erp_identity.school_id,
        search=request.args.get("search"),
        is_active=is_active,
        actor_role=g.erp_identity.role,
        limit=limit,
        offset=offset,
    )
    return success_response(
        data={"guardians": rows, "limit": limit, "offset": offset},
        message="Guardians retrieved",
        status_code=200,
    )


@guardians_bp.route("/links", methods=["GET"])
@require_permissions("students:guardians:read", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def list_school_guardian_links():
    limit, offset = parse_api_pagination()
    is_active = parse_optional_bool_param(request.args.get("is_active"), "is_active")
    if is_active is None:
        is_active = True
    svc = current_app.extensions["guardian_service"]
    rows = svc.list_guardian_links(
        g.erp_identity.school_id,
        is_active=is_active,
        actor_role=g.erp_identity.role,
        limit=limit,
        offset=offset,
    )
    return success_response(
        data={"links": rows, "limit": limit, "offset": offset},
        message="Student guardian links retrieved",
        status_code=200,
    )


@guardians_bp.route("", methods=["POST"])
@require_permissions("students:guardians:manage", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def create_guardian():
    data = validate_json_body(required_fields=["full_name", "mobile"])
    svc = current_app.extensions["guardian_service"]
    created = svc.create_guardian(payload=data, **actor_context_kwargs())
    return success_response(data={"guardian": created}, message="Guardian created", status_code=201)


@guardians_bp.route("/<guardian_id>", methods=["GET"])
@require_permissions("students:guardians:read", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def get_guardian(guardian_id: str):
    svc = current_app.extensions["guardian_service"]
    row = svc.get_guardian(
        school_id=g.erp_identity.school_id,
        guardian_id=guardian_id,
        actor_role=g.erp_identity.role,
    )
    return success_response(data={"guardian": row}, message="Guardian retrieved", status_code=200)


@guardians_bp.route("/<guardian_id>", methods=["PATCH"])
@require_permissions("students:guardians:manage", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def update_guardian(guardian_id: str):
    data = validate_json_body()
    svc = current_app.extensions["guardian_service"]
    updated = svc.update_guardian(
        guardian_id=guardian_id,
        payload=data,
        **actor_context_kwargs(),
    )
    return success_response(data={"guardian": updated}, message="Guardian updated", status_code=200)


@guardians_bp.route("/<guardian_id>/documents", methods=["GET"])
@require_permissions("files:read", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
@require_entitlement("FILES", domain_scope="ERP")
def list_guardian_documents(guardian_id: str):
    limit, offset = parse_api_pagination()
    file_svc = current_app.extensions["file_storage_service"]
    rows = file_svc.list_owner_files(
        school_id=g.erp_identity.school_id,
        owner_entity_type="GUARDIAN",
        owner_entity_id=guardian_id,
        category=request.args.get("category"),
        limit=limit,
        offset=offset,
    )
    return success_response(
        data={"documents": rows, "limit": limit, "offset": offset},
        message="Guardian documents retrieved",
        status_code=200,
    )


@guardians_bp.route("/<guardian_id>/photo", methods=["POST"])
@require_permissions("students:guardians:manage", "files:upload", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
@require_entitlement("FILES", domain_scope="ERP")
def upload_guardian_photo(guardian_id: str):
    cfg = current_app.extensions["erp_config"]
    orig_name, raw_bytes = read_multipart_upload("file", max_bytes=cfg.ERP_PHOTO_MAX_BYTES)
    file_svc = current_app.extensions["file_storage_service"]
    uploaded = file_svc.upload_student_file(
        owner_entity_type="GUARDIAN",
        owner_entity_id=guardian_id,
        category="PHOTO",
        original_filename=orig_name,
        raw_bytes=raw_bytes,
        set_as_student_photo=False,
        **actor_context_kwargs(),
    )
    return success_response(data={"document": uploaded}, message="Guardian photo uploaded", status_code=201)
