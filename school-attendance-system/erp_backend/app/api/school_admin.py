"""School-scoped API endpoints for effective access, cashier management, and school audit logs."""

from __future__ import annotations

from flask import Blueprint, current_app, g, make_response, request, send_file

from app.auth.decorators import (
    enforce_tenant_school_scope,
    require_entitlement,
    require_permissions,
)
from app.services.school_settings_service import normalize_signatory_asset_category
from app.utils.exceptions import ForbiddenError, ValidationError
from app.utils.responses import get_request_id, success_response
from app.utils.validators import parse_positive_int, validate_json_body
from app.version import API_PREFIX

school_bp = Blueprint("erp_school", __name__, url_prefix=f"{API_PREFIX}/school")


@school_bp.route("/effective-access", methods=["GET"])
@require_permissions("school:access:read", scope="school")
def get_my_effective_access():
    """Return effective access (both ATTENDANCE & ERP scopes, modules, and features) for caller's school."""
    school_id = enforce_tenant_school_scope(g.erp_identity)
    svc = current_app.extensions["entitlement_service"]
    return success_response(
        data=svc.get_effective_access(school_id),
        message="Effective school access retrieved",
        status_code=200,
    )


@school_bp.route("/subscription", methods=["GET"])
@require_permissions("school:access:read", scope="school")
def get_my_subscription():
    """Read-only server-authoritative subscription details for the caller's own school (Teacher Admin only)."""
    school_id = enforce_tenant_school_scope(g.erp_identity)
    if str(getattr(g.erp_identity, "role", "") or "").upper() != "TEACHER_ADMIN":
        raise ForbiddenError(
            "Only Teacher Admin users may view school subscription and certificate details.",
            error_code="INSUFFICIENT_PERMISSION",
        )
    ent_svc = current_app.extensions["entitlement_service"]
    eff = ent_svc.get_effective_access(school_id)
    return success_response(
        data={
            "read_only": True,
            "server_time_utc": eff["server_time_utc"],
            "server_time_local": eff["server_time_local"],
            "school_timezone": eff["school_timezone"],
            "school": eff["school"],
            "subscriptions": eff["subscriptions"],
            "modules": eff["modules"],
            "features": eff["features"],
        },
        message="School subscription retrieved",
        status_code=200,
    )


@school_bp.route("/cashiers", methods=["GET"])
@require_permissions("school:cashiers:read", scope="school")
@require_entitlement("STAFF", domain_scope="ERP")
def list_school_cashiers():
    cashier_svc = current_app.extensions["cashier_service"]
    rows = cashier_svc.list_cashiers(g.erp_identity.school_id)
    return success_response(
        data={"cashiers": rows},
        message="School cashiers retrieved",
        status_code=200,
    )


@school_bp.route("/cashiers/<cashier_id>", methods=["GET"])
@require_permissions("school:cashiers:read", scope="school")
@require_entitlement("STAFF", domain_scope="ERP")
def get_school_cashier(cashier_id: str):
    cashier_svc = current_app.extensions["cashier_service"]
    row = cashier_svc.get_cashier(school_id=g.erp_identity.school_id, cashier_id=cashier_id)
    return success_response(
        data={"cashier": row},
        message="Cashier account retrieved",
        status_code=200,
    )


@school_bp.route("/cashiers", methods=["POST"])
@require_permissions("school:cashiers:create", scope="school")
@require_entitlement("STAFF", domain_scope="ERP")
def create_school_cashier():
    data = validate_json_body(required_fields=["full_name", "mobile", "password"])
    if not isinstance(data["password"], str):
        raise ValidationError("Field 'password' must be a string.")
    cashier_svc = current_app.extensions["cashier_service"]
    created = cashier_svc.create_cashier(
        school_id=g.erp_identity.school_id,
        full_name=data["full_name"],
        mobile=data["mobile"],
        password=data["password"],
        email=data.get("email"),
        created_by=g.erp_identity.user_id,
        actor_role=g.erp_identity.role,
        request_id=get_request_id(),
    )
    return success_response(
        data={
            "cashier": {
                "id": created.id,
                "school_id": created.school_id,
                "user_code": created.user_code,
                "username": created.username,
                "full_name": created.full_name,
                "mobile": created.mobile,
                "email": created.email,
                "role": created.role,
                "status": created.status,
            }
        },
        message="Cashier account created",
        status_code=201,
    )


@school_bp.route("/cashiers/<cashier_id>", methods=["PATCH"])
@require_permissions("school:cashiers:update", scope="school")
@require_entitlement("STAFF", domain_scope="ERP")
def update_school_cashier_profile(cashier_id: str):
    data = validate_json_body()
    cashier_svc = current_app.extensions["cashier_service"]
    updated = cashier_svc.update_cashier_profile(
        school_id=g.erp_identity.school_id,
        cashier_id=cashier_id,
        payload=data,
        actor_id=g.erp_identity.user_id,
        actor_role=g.erp_identity.role,
        request_id=get_request_id(),
    )
    return success_response(
        data={"cashier": updated},
        message="Cashier profile updated",
        status_code=200,
    )


@school_bp.route("/cashiers/<cashier_id>/status", methods=["PATCH"])
@require_permissions("school:cashiers:status", scope="school")
@require_entitlement("STAFF", domain_scope="ERP")
def update_school_cashier_status(cashier_id: str):
    data = validate_json_body(required_fields=["status"])
    cashier_svc = current_app.extensions["cashier_service"]
    updated = cashier_svc.update_cashier_status(
        school_id=g.erp_identity.school_id,
        cashier_id=cashier_id,
        status=data["status"],
        actor_id=g.erp_identity.user_id,
        actor_role=g.erp_identity.role,
        request_id=get_request_id(),
    )
    return success_response(
        data={"cashier": updated},
        message="Cashier status updated",
        status_code=200,
    )


@school_bp.route("/cashiers/<cashier_id>/activate", methods=["POST"])
@require_permissions("school:cashiers:status", scope="school")
@require_entitlement("STAFF", domain_scope="ERP")
def activate_school_cashier(cashier_id: str):
    cashier_svc = current_app.extensions["cashier_service"]
    updated = cashier_svc.update_cashier_status(
        school_id=g.erp_identity.school_id,
        cashier_id=cashier_id,
        status="active",
        actor_id=g.erp_identity.user_id,
        actor_role=g.erp_identity.role,
        request_id=get_request_id(),
    )
    return success_response(
        data={"cashier": updated},
        message="Cashier account activated",
        status_code=200,
    )


@school_bp.route("/cashiers/<cashier_id>/deactivate", methods=["POST"])
@require_permissions("school:cashiers:status", scope="school")
@require_entitlement("STAFF", domain_scope="ERP")
def deactivate_school_cashier(cashier_id: str):
    cashier_svc = current_app.extensions["cashier_service"]
    updated = cashier_svc.update_cashier_status(
        school_id=g.erp_identity.school_id,
        cashier_id=cashier_id,
        status="inactive",
        actor_id=g.erp_identity.user_id,
        actor_role=g.erp_identity.role,
        request_id=get_request_id(),
    )
    return success_response(
        data={"cashier": updated},
        message="Cashier account deactivated",
        status_code=200,
    )


@school_bp.route("/cashiers/<cashier_id>/reset-password", methods=["POST"])
@require_permissions("school:cashiers:password_reset", scope="school")
@require_entitlement("STAFF", domain_scope="ERP")
def reset_school_cashier_password(cashier_id: str):
    data = validate_json_body(required_fields=["new_password"])
    if not isinstance(data["new_password"], str):
        raise ValidationError("Field 'new_password' must be a string.")
    cashier_svc = current_app.extensions["cashier_service"]
    updated = cashier_svc.reset_cashier_password(
        school_id=g.erp_identity.school_id,
        cashier_id=cashier_id,
        new_password=data["new_password"],
        actor_id=g.erp_identity.user_id,
        actor_role=g.erp_identity.role,
        request_id=get_request_id(),
    )
    return success_response(
        data={
            "cashier": updated,
            "note": "Password reset complete; previous access tokens invalidated via token_version increment.",
        },
        message="Cashier password reset",
        status_code=200,
    )


@school_bp.route("/audit-logs", methods=["GET"])
@require_permissions("school:audit:read", scope="school")
def list_school_audit_logs():
    limit = parse_positive_int(request.args.get("limit", 50), "limit", minimum=1, maximum=200)
    offset = parse_positive_int(request.args.get("offset", 0), "offset", minimum=0, maximum=100000)
    db = current_app.extensions["db"]
    audit_repo = current_app.extensions["audit_repo"]
    with db.connection() as conn:
        with conn.cursor() as cur:
            logs = audit_repo.list_erp_audit_logs(
                cur,
                school_id=g.erp_identity.school_id,
                limit=limit,
                offset=offset,
            )
    return success_response(
        data={"logs": logs, "limit": limit, "offset": offset},
        message="School audit logs retrieved",
        status_code=200,
    )


def _actor_kwargs() -> dict[str, str | None]:
    return {
        "school_id": g.erp_identity.school_id,
        "actor_id": g.erp_identity.user_id,
        "actor_role": g.erp_identity.role,
        "actor_code": getattr(g.erp_identity, "user_code", None),
        "ip_address": request.remote_addr,
        "request_id": get_request_id(),
    }


def _send_private_asset(row, abs_path):
    resp = make_response(
        send_file(
            abs_path,
            mimetype=row.mime_type,
            as_attachment=True,
            download_name=row.original_filename,
            max_age=0,
        )
    )
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Cache-Control"] = "private, no-store"
    return resp


@school_bp.route("/settings", methods=["GET"])
@require_permissions("school:settings:read", scope="school")
@require_entitlement("SCHOOL", domain_scope="ANY")
def get_school_settings():
    svc = current_app.extensions["school_settings_service"]
    data = svc.get_settings(school_id=g.erp_identity.school_id)
    return success_response(data={"settings": data}, message="School settings retrieved", status_code=200)


@school_bp.route("/settings", methods=["PATCH"])
@require_permissions("school:settings:write", scope="school")
@require_entitlement("SCHOOL", domain_scope="ANY")
def update_school_settings():
    payload = validate_json_body()
    svc = current_app.extensions["school_settings_service"]
    data = svc.update_settings(payload=payload, **_actor_kwargs())
    return success_response(data={"settings": data}, message="School settings updated", status_code=200)


@school_bp.route("/settings/reset-legacy", methods=["POST"])
@require_permissions("school:settings:write", scope="school")
@require_entitlement("SCHOOL", domain_scope="ANY")
def reset_school_settings_to_legacy():
    payload = request.get_json(silent=True)
    fields = None
    if isinstance(payload, dict) and "fields" in payload:
        fields = payload["fields"]
    svc = current_app.extensions["school_settings_service"]
    data = svc.reset_overridden_fields_from_legacy(fields=fields, **_actor_kwargs())
    return success_response(data={"settings": data}, message="School fields reset from legacy registry", status_code=200)


@school_bp.route("/settings/report-branding", methods=["GET"])
@require_permissions("school:branding:read", scope="school")
@require_entitlement("SCHOOL", domain_scope="ANY")
def get_school_report_branding():
    svc = current_app.extensions["school_settings_service"]
    data = svc.get_report_branding(school_id=g.erp_identity.school_id)
    return success_response(data={"report_branding": data}, message="School report branding retrieved", status_code=200)


@school_bp.route("/settings/report-branding", methods=["PATCH"])
@require_permissions("school:branding:write", scope="school")
@require_entitlement("SCHOOL", domain_scope="ANY")
def update_school_report_branding():
    payload = validate_json_body()
    svc = current_app.extensions["school_settings_service"]
    data = svc.update_report_branding(payload=payload, **_actor_kwargs())
    return success_response(data={"report_branding": data}, message="School report branding updated", status_code=200)


@school_bp.route("/settings/logo", methods=["POST"])
@require_permissions("school:branding:write", scope="school")
@require_entitlement("SCHOOL", domain_scope="ANY")
@require_entitlement("FILES", domain_scope="ANY")
def upload_school_logo():
    if "file" not in request.files:
        raise ValidationError("Multipart form field 'file' is required.")
    uploaded = request.files["file"]
    svc = current_app.extensions["school_settings_service"]
    file_meta, branding = svc.upload_logo(
        original_filename=uploaded.filename,
        raw_bytes=uploaded.read(),
        **_actor_kwargs(),
    )
    return success_response(
        data={"file": file_meta, "report_branding": branding},
        message="School logo uploaded",
        status_code=201,
    )


@school_bp.route("/settings/logo", methods=["DELETE"])
@require_permissions("school:branding:write", scope="school")
@require_entitlement("SCHOOL", domain_scope="ANY")
@require_entitlement("FILES", domain_scope="ANY")
def delete_school_logo():
    svc = current_app.extensions["school_settings_service"]
    branding = svc.delete_logo(**_actor_kwargs())
    return success_response(data={"report_branding": branding}, message="School logo removed", status_code=200)


@school_bp.route("/settings/logo/download", methods=["GET"])
@require_permissions("school:branding:read", scope="school")
@require_entitlement("SCHOOL", domain_scope="ANY")
@require_entitlement("FILES", domain_scope="ANY")
def download_school_logo():
    svc = current_app.extensions["school_settings_service"]
    row, abs_path = svc.get_branding_asset_for_download(category="LOGO", **_actor_kwargs())
    return _send_private_asset(row, abs_path)


@school_bp.route("/settings/branding-assets/<asset_type>", methods=["GET"])
@require_permissions("school:signatories:manage", scope="school")
@require_entitlement("SCHOOL", domain_scope="ANY")
def get_school_signatory_asset(asset_type: str):
    svc = current_app.extensions["school_settings_service"]
    data = svc.get_signatory_asset_metadata(school_id=g.erp_identity.school_id, asset_type=asset_type)
    return success_response(data=data, message="Signatory branding asset metadata retrieved", status_code=200)


@school_bp.route("/settings/branding-assets/<asset_type>", methods=["POST"])
@require_permissions("school:signatories:manage", scope="school")
@require_entitlement("SCHOOL", domain_scope="ANY")
@require_entitlement("FILES", domain_scope="ANY")
def upload_school_signatory_asset(asset_type: str):
    if "file" not in request.files:
        raise ValidationError("Multipart form field 'file' is required.")
    uploaded = request.files["file"]
    svc = current_app.extensions["school_settings_service"]
    file_meta, branding = svc.upload_signatory_asset(
        asset_type=asset_type,
        original_filename=uploaded.filename,
        raw_bytes=uploaded.read(),
        **_actor_kwargs(),
    )
    return success_response(
        data={"file": file_meta, "report_branding": branding},
        message="School signatory branding asset uploaded",
        status_code=201,
    )


@school_bp.route("/settings/branding-assets/<asset_type>", methods=["DELETE"])
@require_permissions("school:signatories:manage", scope="school")
@require_entitlement("SCHOOL", domain_scope="ANY")
@require_entitlement("FILES", domain_scope="ANY")
def delete_school_signatory_asset(asset_type: str):
    svc = current_app.extensions["school_settings_service"]
    branding = svc.delete_signatory_asset(asset_type=asset_type, **_actor_kwargs())
    return success_response(
        data={"report_branding": branding},
        message="School signatory branding asset removed",
        status_code=200,
    )


@school_bp.route("/settings/branding-assets/<asset_type>/download", methods=["GET"])
@require_permissions("school:signatories:manage", scope="school")
@require_entitlement("SCHOOL", domain_scope="ANY")
@require_entitlement("FILES", domain_scope="ANY")
def download_school_signatory_asset(asset_type: str):
    cat = normalize_signatory_asset_category(asset_type)
    svc = current_app.extensions["school_settings_service"]
    row, abs_path = svc.get_branding_asset_for_download(category=cat, **_actor_kwargs())
    return _send_private_asset(row, abs_path)


@school_bp.route("/dashboard", methods=["GET"])
@require_permissions("school:dashboard:read", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def get_school_admin_dashboard():
    ident = g.erp_identity
    svc = current_app.extensions["centralized_report_service"]
    data = svc.get_school_dashboard(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
    )
    resp = make_response(success_response(data=data, message="School dashboard retrieved", status_code=200))
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


