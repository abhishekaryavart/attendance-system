"""Step 11H Mobile Attendance Device Registration API Blueprint under /api/erp/mobile-devices."""

from __future__ import annotations

from flask import Blueprint, current_app, g, make_response, request

from app.api._request_helpers import actor_context_kwargs, parse_api_pagination
from app.auth.decorators import require_entitlement, require_permissions
from app.utils.responses import success_response
from app.utils.validators import validate_json_body
from app.version import API_PREFIX

mobile_devices_bp = Blueprint(
    "erp_mobile_devices",
    __name__,
    url_prefix=f"{API_PREFIX}/mobile-devices",
)


def _no_store_response(data: dict, message: str, *, status_code: int = 200):
    resp = make_response(success_response(data=data, message=message, status_code=status_code))
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@mobile_devices_bp.route("/register", methods=["POST"])
@require_permissions("attendance:mobile_devices:register", scope="school")
@require_entitlement("STUDENT_ATTENDANCE", domain_scope="ERP")
def register_mobile_device():
    body = validate_json_body(required_fields=["registration_nonce"])
    svc = current_app.extensions["mobile_device_service"]
    data = svc.register_device(**actor_context_kwargs(), payload=body)
    return _no_store_response(data, "Mobile device registration submitted for approval", status_code=201)


@mobile_devices_bp.route("", methods=["GET"])
@require_permissions("attendance:mobile_devices:manage", scope="school")
@require_entitlement("STUDENT_ATTENDANCE", domain_scope="ERP")
def list_mobile_devices():
    limit, offset = parse_api_pagination()
    svc = current_app.extensions["mobile_device_service"]
    data = svc.list_devices(
        school_id=g.erp_identity.school_id,
        status=request.args.get("status"),
        staff_id=request.args.get("staff_id"),
        limit=limit,
        offset=offset,
    )
    return _no_store_response(data, "Mobile devices retrieved")


@mobile_devices_bp.route("/<device_id>/approve", methods=["POST"])
@require_permissions("attendance:mobile_devices:manage", scope="school")
@require_entitlement("STUDENT_ATTENDANCE", domain_scope="ERP")
def approve_mobile_device(device_id: str):
    svc = current_app.extensions["mobile_device_service"]
    claims = g.erp_token_claims
    data = svc.approve_device(
        **actor_context_kwargs(),
        session_channel=claims.session_channel,
        device_id=device_id,
    )
    return _no_store_response(data, "Mobile device approved")


@mobile_devices_bp.route("/<device_id>/claim-credential", methods=["POST"])
@require_permissions("attendance:mobile_devices:register", scope="school")
@require_entitlement("STUDENT_ATTENDANCE", domain_scope="ERP")
def claim_mobile_device_credential(device_id: str):
    body = validate_json_body(required_fields=["claim_token", "claim_nonce"])
    svc = current_app.extensions["mobile_device_service"]
    data = svc.claim_credential(**actor_context_kwargs(), device_id=device_id, payload=body)
    return _no_store_response(data, "Mobile device credential issued")


@mobile_devices_bp.route("/<device_id>/revoke", methods=["POST"])
@require_permissions("attendance:mobile_devices:manage", scope="school")
@require_entitlement("STUDENT_ATTENDANCE", domain_scope="ERP")
def revoke_mobile_device(device_id: str):
    body = validate_json_body(required_fields=["reason"])
    svc = current_app.extensions["mobile_device_service"]
    claims = g.erp_token_claims
    data = svc.revoke_device(
        **actor_context_kwargs(),
        session_channel=claims.session_channel,
        device_id=device_id,
        payload=body,
    )
    return _no_store_response(data, "Mobile device revoked")
