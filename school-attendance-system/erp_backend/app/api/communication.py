"""Step 12 School Notice Communication API Blueprint under /api/erp/communication."""

from __future__ import annotations

from flask import Blueprint, current_app, g, make_response, request

from app.api._request_helpers import actor_context_kwargs, parse_api_pagination
from app.auth.decorators import require_entitlement, require_permissions
from app.utils.responses import success_response
from app.utils.validators import validate_json_body
from app.version import API_PREFIX

communication_bp = Blueprint(
    "erp_communication",
    __name__,
    url_prefix=f"{API_PREFIX}/communication",
)


def _no_store_response(data: dict, message: str, *, status_code: int = 200):
    resp = make_response(success_response(data=data, message=message, status_code=status_code))
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@communication_bp.route("/notices", methods=["GET"])
@require_permissions("communication:notices:read", scope="school")
@require_entitlement("COMMUNICATION", domain_scope="ERP")
def list_notices():
    limit, offset = parse_api_pagination()
    ident = g.erp_identity
    svc = current_app.extensions["communication_service"]
    data = svc.list_notices(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        state=request.args.get("state"),
        category=request.args.get("category"),
        class_id=request.args.get("class_id"),
        section_id=request.args.get("section_id"),
        limit=limit,
        offset=offset,
    )
    return _no_store_response(data, "School notices retrieved")


@communication_bp.route("/notices/<notice_id>", methods=["GET"])
@require_permissions("communication:notices:read", scope="school")
@require_entitlement("COMMUNICATION", domain_scope="ERP")
def get_notice_detail(notice_id: str):
    ident = g.erp_identity
    svc = current_app.extensions["communication_service"]
    data = svc.get_notice_detail(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        notice_id=notice_id,
    )
    return _no_store_response(data, "School notice retrieved")


@communication_bp.route("/notices", methods=["POST"])
@require_permissions("communication:notices:manage", scope="school")
@require_entitlement("COMMUNICATION", feature_key="MANUAL_SEND", domain_scope="ERP")
def create_notice():
    body = validate_json_body(required_fields=["body"])
    svc = current_app.extensions["communication_service"]
    data = svc.create_notice(**actor_context_kwargs(), payload=body)
    return _no_store_response(data, "School notice created", status_code=201)


@communication_bp.route("/notices/<notice_id>", methods=["PATCH"])
@require_permissions("communication:notices:manage", scope="school")
@require_entitlement("COMMUNICATION", feature_key="MANUAL_SEND", domain_scope="ERP")
def update_draft_notice(notice_id: str):
    body = validate_json_body()
    svc = current_app.extensions["communication_service"]
    data = svc.update_draft_notice(**actor_context_kwargs(), notice_id=notice_id, payload=body)
    return _no_store_response(data, "Draft school notice updated")


@communication_bp.route("/notices/<notice_id>/publish", methods=["POST"])
@require_permissions("communication:notices:manage", scope="school")
@require_entitlement("COMMUNICATION", feature_key="MANUAL_SEND", domain_scope="ERP")
def publish_notice(notice_id: str):
    svc = current_app.extensions["communication_service"]
    data = svc.publish_notice(**actor_context_kwargs(), notice_id=notice_id)
    return _no_store_response(data, "School notice published")


@communication_bp.route("/notices/<notice_id>/archive", methods=["POST"])
@require_permissions("communication:notices:manage", scope="school")
@require_entitlement("COMMUNICATION", feature_key="MANUAL_SEND", domain_scope="ERP")
def archive_notice(notice_id: str):
    svc = current_app.extensions["communication_service"]
    data = svc.archive_notice(**actor_context_kwargs(), notice_id=notice_id)
    return _no_store_response(data, "School notice archived")
