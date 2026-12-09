"""ERP Authentication API endpoints under /api/erp/auth/."""

from __future__ import annotations

from flask import Blueprint, current_app, g, request

from app.auth.decorators import require_erp_auth
from app.auth.rate_limiter import resolve_client_ip
from app.utils.exceptions import RateLimitError, ValidationError
from app.utils.responses import get_request_id, success_response
from app.utils.validators import validate_json_body
from app.version import API_PREFIX

auth_bp = Blueprint("erp_auth", __name__, url_prefix=f"{API_PREFIX}/auth")


def _extract_legacy_token() -> str:
    auth_header = request.headers.get("Authorization", "").strip()
    if auth_header:
        parts = auth_header.split()
        if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
            return parts[1].strip()
    if request.is_json:
        body = request.get_json(silent=True)
        if isinstance(body, dict) and isinstance(body.get("legacy_token"), str) and body["legacy_token"].strip():
            return body["legacy_token"].strip()
    raise ValidationError("Provide legacy credential via Authorization Bearer header or JSON 'legacy_token'.")


def _enforce_auth_rate_limit(action: str, client_ip: str, identifier: str | None = None) -> None:
    limiter = current_app.extensions.get("auth_rate_limiter")
    if limiter is None:
        return
    allowed, retry_after = limiter.check_and_record(
        action=action,
        client_ip=client_ip,
        identifier=identifier,
    )
    if not allowed:
        raise RateLimitError(
            "Too many authentication attempts. Please wait before trying again.",
            retry_after=retry_after,
        )


def _client_ip() -> str:
    cfg = current_app.extensions["erp_config"]
    return resolve_client_ip(
        request.remote_addr,
        request.headers.get("X-Forwarded-For"),
        trusted_proxy_hops=cfg.ERP_TRUST_PROXY_HOPS,
    )


@auth_bp.route("/super-admin/login", methods=["POST"])
def super_admin_login():
    """Authenticate an independent platform_super_admins account and issue a platform ERP token."""
    client_ip = _client_ip()
    data = validate_json_body(required_fields=["username", "password"])
    username = data["username"]
    password = data["password"]
    if not isinstance(username, str) or not isinstance(password, str):
        raise ValidationError("Both 'username' and 'password' must be strings.")

    _enforce_auth_rate_limit("super_admin_login", client_ip, identifier=username.strip().lower())
    auth_service = current_app.extensions["auth_service"]
    payload = auth_service.login_super_admin(
        username=username,
        password=password,
        ip_address=client_ip,
        request_id=get_request_id(),
    )
    return success_response(data=payload, message="Super Admin login successful", status_code=200)


@auth_bp.route("/exchange", methods=["POST"])
def exchange_legacy_credential():
    """Exchange a verified legacy attendance credential for an ERP access token."""
    client_ip = _client_ip()
    _enforce_auth_rate_limit("legacy_exchange", client_ip)
    legacy_token = _extract_legacy_token()
    body = request.get_json(silent=True) if request.is_json else None
    body_dict = body if isinstance(body, dict) else {}
    session_channel = body_dict.get("session_channel")
    device_id = body_dict.get("device_id")
    device_credential = body_dict.get("device_credential")
    exchange_nonce = body_dict.get("exchange_nonce")
    auth_service = current_app.extensions["auth_service"]
    payload = auth_service.exchange_legacy_token(
        legacy_token=legacy_token,
        session_channel=session_channel,
        device_id=device_id,
        device_credential=device_credential,
        exchange_nonce=exchange_nonce,
        ip_address=client_ip,
        request_id=get_request_id(),
    )
    return success_response(data=payload, message="ERP access token issued", status_code=200)


@auth_bp.route("/cashier/login", methods=["POST"])
def cashier_login():
    """Authenticate an ERP-native cashier account (erp_users) and issue an ERP token."""
    client_ip = _client_ip()
    data = validate_json_body(required_fields=["username", "password"])
    username = data["username"]
    password = data["password"]
    if not isinstance(username, str) or not isinstance(password, str):
        raise ValidationError("Both 'username' and 'password' must be strings.")

    _enforce_auth_rate_limit("cashier_login", client_ip, identifier=username)
    auth_service = current_app.extensions["auth_service"]
    payload = auth_service.login_cashier(
        username=username,
        password=password,
        ip_address=client_ip,
        request_id=get_request_id(),
    )
    return success_response(data=payload, message="Cashier login successful", status_code=200)


@auth_bp.route("/me", methods=["GET"])
@require_erp_auth
def get_authenticated_erp_identity():
    """Return minimal authenticated ERP identity information."""
    identity = g.erp_identity
    return success_response(
        data={"identity": identity.to_public_dict()},
        message="Authenticated ERP identity",
        status_code=200,
    )


@auth_bp.route("/logout", methods=["POST"])
@require_erp_auth
def logout_erp_session():
    """Revoke only the currently presented verified ERP access token."""
    auth_service = current_app.extensions["auth_service"]
    result = auth_service.logout_current_token(
        claims=g.erp_token_claims,
        identity=g.erp_identity,
        ip_address=_client_ip(),
        request_id=get_request_id(),
    )
    return success_response(data=result, message="ERP session logged out", status_code=200)


@auth_bp.route("/logout-all", methods=["POST"])
@require_erp_auth
def logout_all_erp_sessions():
    """Invalidate all tokens for versioned self-managed ERP accounts (Super Admin / Cashier)."""
    auth_service = current_app.extensions["auth_service"]
    result = auth_service.logout_all_sessions(
        identity=g.erp_identity,
        ip_address=_client_ip(),
        request_id=get_request_id(),
    )
    return success_response(data=result, message="All ERP sessions invalidated", status_code=200)

