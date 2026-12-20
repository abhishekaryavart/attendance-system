"""Platform Super Admin API endpoints for subscriptions, modules, features, and audit logs."""

from __future__ import annotations

from datetime import datetime, timezone

from flask import Blueprint, current_app, g, request

from app.auth.decorators import require_permissions
from app.repositories.school_registry_repository import SchoolRegistryRepository
from app.services.subscription_service import SUBSCRIPTION_PLAN_CATALOG
from app.utils.exceptions import ForbiddenError, ValidationError
from app.utils.responses import get_request_id, success_response
from app.utils.validators import parse_positive_int, parse_uuid, validate_json_body
from app.version import API_PREFIX

platform_bp = Blueprint("erp_platform", __name__, url_prefix=f"{API_PREFIX}/platform")


@platform_bp.before_request
def _enforce_staging_platform_school_scope():
    cfg = current_app.extensions.get("erp_config")
    if cfg is None or cfg.ERP_ENV != "staging":
        return None
    view_args = request.view_args or {}
    raw_school_id = view_args.get("school_id")
    if not raw_school_id:
        return None
    school_id = parse_uuid(raw_school_id, "school_id")
    allowed = {c.strip().upper() for c in cfg.ERP_CONFIRMED_TEST_SCHOOL_CODES}
    db = current_app.extensions["db"]
    with db.connection() as conn:
        with conn.cursor() as cur:
            school = SchoolRegistryRepository().get_by_id(cur, school_id)
    if school is not None and school.school_code.strip().upper() not in allowed:
        raise ForbiddenError(
            "This school account is not authorized for staging access.",
            error_code="STAGING_REAL_SCHOOL_BLOCKED",
        )
    return None


@platform_bp.route("/catalog", methods=["GET"])
@require_permissions("platform:modules:read", "platform:features:read", scope="platform")
def get_module_feature_catalog():
    include_dep = request.args.get("include_deprecated", "false").lower() == "true"
    svc = current_app.extensions["module_control_service"]
    return success_response(
        data=svc.get_catalog(include_deprecated=include_dep),
        message="ERP module and feature catalog",
        status_code=200,
    )


def _ensure_platform_school_onboarded(school_id: str) -> str:
    """Resolve and on-demand onboard eligible legacy schools on POST/PUT provisioning actions."""
    onboarding_svc = current_app.extensions.get("school_onboarding_service")
    if onboarding_svc is None:
        return school_id
    res = onboarding_svc.ensure_school_onboarded(
        school_id=school_id,
        actor_id=g.erp_identity.user_id,
        actor_role=g.erp_identity.role,
        force_resync=False,
        ip_address=request.remote_addr,
        request_id=get_request_id(),
    )
    return res["erp_school_id"]


def _verify_platform_school_readonly(school_id: str) -> str:
    """Strictly read-only guard for GET endpoints: enforces allowlist without mutating DB or audit logs."""
    onboarding_svc = current_app.extensions.get("school_onboarding_service")
    if onboarding_svc is None:
        return school_id
    return onboarding_svc.assert_school_present_readonly(school_id=school_id)


@platform_bp.route("/schools/onboard", methods=["POST"])
@require_permissions("platform:subscriptions:write", scope="platform")
def onboard_school_by_payload():
    data = validate_json_body()
    school_id = data.get("school_id")
    school_code = data.get("school_code")
    force_resync = bool(data.get("force_resync", False))
    onboarding_svc = current_app.extensions["school_onboarding_service"]
    res = onboarding_svc.ensure_school_onboarded(
        school_id=school_id,
        school_code=school_code,
        actor_id=g.erp_identity.user_id,
        actor_role=g.erp_identity.role,
        force_resync=force_resync,
        ip_address=request.remote_addr,
        request_id=get_request_id(),
    )
    status_code = 200 if res.get("already_onboarded") else 201
    return success_response(
        data=res,
        message=f"School onboarding status: {res['sync_status']}",
        status_code=status_code,
    )


@platform_bp.route("/schools/<school_id>/onboard", methods=["POST"])
@require_permissions("platform:subscriptions:write", scope="platform")
def onboard_school_by_id(school_id: str):
    data = request.get_json(silent=True)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ValidationError("Request body must be a JSON object.")
    force_resync = bool(data.get("force_resync", False))
    onboarding_svc = current_app.extensions["school_onboarding_service"]
    res = onboarding_svc.ensure_school_onboarded(
        school_id=school_id,
        actor_id=g.erp_identity.user_id,
        actor_role=g.erp_identity.role,
        force_resync=force_resync,
        ip_address=request.remote_addr,
        request_id=get_request_id(),
    )
    status_code = 200 if res.get("already_onboarded") else 201
    return success_response(
        data=res,
        message=f"School onboarding status: {res['sync_status']}",
        status_code=status_code,
    )


@platform_bp.route("/schools/<school_id>/subscriptions", methods=["GET"])
@require_permissions("platform:subscriptions:read", scope="platform")
def list_school_subscriptions(school_id: str):
    target_school_id = _verify_platform_school_readonly(school_id)
    scope = request.args.get("scope")
    svc = current_app.extensions["subscription_service"]
    subs = svc.list_school_subscriptions(target_school_id, scope=scope)
    return success_response(
        data={
            "school_id": target_school_id,
            "server_time_utc": datetime.now(timezone.utc).isoformat(),
            "subscriptions": subs,
            "plan_catalog": SUBSCRIPTION_PLAN_CATALOG,
        },
        message="School subscriptions retrieved",
        status_code=200,
    )


@platform_bp.route("/schools/<school_id>/subscriptions", methods=["POST"])
@require_permissions("platform:subscriptions:write", scope="platform")
def create_school_subscription(school_id: str):
    data = validate_json_body(
        required_fields=["subscription_scope", "plan_code", "plan_name", "starts_at", "ends_at"]
    )
    target_school_id = _ensure_platform_school_onboarded(school_id)
    svc = current_app.extensions["subscription_service"]
    created = svc.create_subscription(
        school_id=target_school_id,
        payload=data,
        actor_id=g.erp_identity.user_id,
        ip_address=request.remote_addr,
        request_id=get_request_id(),
    )
    return success_response(
        data={"subscription": created},
        message="School subscription created",
        status_code=201,
    )


@platform_bp.route("/schools/<school_id>/subscriptions/<subscription_id>", methods=["PATCH"])
@require_permissions("platform:subscriptions:write", scope="platform")
def update_school_subscription(school_id: str, subscription_id: str):
    data = validate_json_body()
    svc = current_app.extensions["subscription_service"]
    updated = svc.update_subscription(
        school_id=school_id,
        subscription_id=subscription_id,
        payload=data,
        actor_id=g.erp_identity.user_id,
        ip_address=request.remote_addr,
        request_id=get_request_id(),
    )
    return success_response(
        data={"subscription": updated},
        message="School subscription updated",
        status_code=200,
    )


@platform_bp.route("/schools/<school_id>/subscriptions/<subscription_id>/<action>", methods=["POST"])
@require_permissions("platform:subscriptions:write", scope="platform")
def lifecycle_school_subscription(school_id: str, subscription_id: str, action: str):
    data = request.get_json(silent=True)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ValidationError("Request body must be a JSON object.")
    svc = current_app.extensions["subscription_service"]
    updated = svc.perform_lifecycle_action(
        school_id=school_id,
        subscription_id=subscription_id,
        action=action,
        payload=data,
        actor_id=g.erp_identity.user_id,
        ip_address=request.remote_addr,
        request_id=get_request_id(),
    )
    return success_response(
        data={"subscription": updated},
        message=f"School subscription {action} completed",
        status_code=200,
    )


@platform_bp.route("/schools/<school_id>/subscription-history", methods=["GET"])
@require_permissions("platform:subscriptions:read", scope="platform")
def get_school_subscription_history(school_id: str):
    target_school_id = _verify_platform_school_readonly(school_id)
    limit = parse_positive_int(request.args.get("limit", 50), "limit", minimum=1, maximum=200)
    svc = current_app.extensions["subscription_service"]
    data = svc.get_school_subscription_history(target_school_id, limit=limit)
    return success_response(
        data=data,
        message="School subscription history retrieved",
        status_code=200,
    )


@platform_bp.route("/schools/<school_id>/modules", methods=["GET"])
@require_permissions("platform:modules:read", scope="platform")
def list_school_modules(school_id: str):
    target_school_id = _verify_platform_school_readonly(school_id)
    svc = current_app.extensions["module_control_service"]
    return success_response(
        data={"school_id": target_school_id, "modules": svc.list_school_modules(target_school_id)},
        message="School module configuration retrieved",
        status_code=200,
    )


@platform_bp.route("/schools/<school_id>/modules/<module_key>", methods=["PUT"])
@require_permissions("platform:modules:write", scope="platform")
def set_school_module(school_id: str, module_key: str):
    data = validate_json_body(required_fields=["is_enabled"])
    if not isinstance(data["is_enabled"], bool):
        raise ValidationError("Field 'is_enabled' must be a boolean.")
    target_school_id = _ensure_platform_school_onboarded(school_id)
    svc = current_app.extensions["module_control_service"]
    updated = svc.set_school_module(
        school_id=target_school_id,
        module_key=module_key,
        is_enabled=data["is_enabled"],
        actor_id=g.erp_identity.user_id,
        ip_address=request.remote_addr,
        request_id=get_request_id(),
    )
    return success_response(
        data={"module": updated},
        message="School module updated",
        status_code=200,
    )


@platform_bp.route("/schools/<school_id>/features/<feature_key>", methods=["PUT"])
@require_permissions("platform:features:write", scope="platform")
def set_school_feature(school_id: str, feature_key: str):
    data = validate_json_body(required_fields=["is_enabled"])
    if not isinstance(data["is_enabled"], bool):
        raise ValidationError("Field 'is_enabled' must be a boolean.")
    target_school_id = _ensure_platform_school_onboarded(school_id)
    svc = current_app.extensions["module_control_service"]
    updated = svc.set_school_feature(
        school_id=target_school_id,
        feature_key=feature_key,
        is_enabled=data["is_enabled"],
        config=data.get("config"),
        actor_id=g.erp_identity.user_id,
        ip_address=request.remote_addr,
        request_id=get_request_id(),
    )
    return success_response(
        data={"feature": updated},
        message="School feature updated",
        status_code=200,
    )


@platform_bp.route("/schools/<school_id>/effective-access", methods=["GET"])
@require_permissions("platform:access:read", scope="platform")
def get_school_effective_access_as_admin(school_id: str):
    target_school_id = _verify_platform_school_readonly(school_id)
    svc = current_app.extensions["entitlement_service"]
    return success_response(
        data=svc.get_effective_access(target_school_id),
        message="Effective school access retrieved",
        status_code=200,
    )


@platform_bp.route("/audit-logs", methods=["GET"])
@require_permissions("platform:audit:read", scope="platform")
def list_platform_audit_logs():
    limit = parse_positive_int(request.args.get("limit", 50), "limit", minimum=1, maximum=200)
    offset = parse_positive_int(request.args.get("offset", 0), "offset", minimum=0, maximum=100000)
    db = current_app.extensions["db"]
    audit_repo = current_app.extensions["audit_repo"]
    with db.connection() as conn:
        with conn.cursor() as cur:
            logs = audit_repo.list_platform_audit_logs(cur, limit=limit, offset=offset)
    return success_response(
        data={"logs": logs, "limit": limit, "offset": offset},
        message="Platform audit logs retrieved",
        status_code=200,
    )


@platform_bp.route("/summary", methods=["GET"])
@require_permissions("platform:schools:read", scope="platform")
def get_platform_business_summary():
    """Return platform-wide active business aggregates excluding confirmed test schools."""
    cfg = current_app.extensions["erp_config"]
    svc = current_app.extensions["centralized_report_service"]
    data = svc.get_platform_business_summary(
        excluded_test_school_codes=tuple(cfg.ERP_CONFIRMED_TEST_SCHOOL_CODES),
    )
    return success_response(
        data=data,
        message="Platform business summary retrieved",
        status_code=200,
    )


