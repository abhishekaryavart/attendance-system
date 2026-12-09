"""Flask authentication, RBAC, tenant-isolation, and module/feature entitlement decorators."""

from __future__ import annotations

from functools import wraps

from flask import current_app, g, request

from app.auth.permissions import authorize_permissions
from app.utils.exceptions import ForbiddenError, UnauthorizedError
from app.utils.responses import get_request_id


def require_erp_auth(fn):
    """Require a valid ERP access token (`Authorization: Bearer <token>`)."""

    @wraps(fn)
    def wrapper(*args, **kwargs):
        auth_header = request.headers.get("Authorization", "").strip()
        if not auth_header:
            raise UnauthorizedError("Authorization header is required.", error_code="AUTHENTICATION_REQUIRED")

        parts = auth_header.split()
        if len(parts) != 2 or parts[0].lower() != "bearer":
            raise UnauthorizedError("Invalid Authorization header format.", error_code="INVALID_TOKEN")

        token_service = current_app.extensions["token_service"]
        auth_service = current_app.extensions["auth_service"]

        claims = token_service.verify_access_token(parts[1])
        identity = auth_service.verify_active_erp_identity(claims)
        g.erp_token_claims = claims
        g.erp_identity = identity
        return fn(*args, **kwargs)

    return wrapper


def require_super_admin(fn):
    """Restrict endpoint strictly to authenticated Platform Super Admins."""

    @wraps(fn)
    @require_erp_auth
    def wrapper(*args, **kwargs):
        identity = g.erp_identity
        if identity.identity_type != "PLATFORM_SUPER_ADMIN" or identity.role != "SUPER_ADMIN" or identity.school_id is not None:
            raise ForbiddenError("Platform Super Admin privileges required.", error_code="PLATFORM_ACCESS_DENIED")
        return fn(*args, **kwargs)

    return wrapper


def _record_school_auth_denial(identity, *, action: str, details: dict) -> None:
    if not getattr(identity, "school_id", None):
        return
    db = current_app.extensions.get("db")
    audit_repo = current_app.extensions.get("audit_repo")
    if not (db and audit_repo):
        return
    try:
        with db.transaction() as conn:
            with conn.cursor() as cur:
                audit_repo.insert_erp_audit(
                    cur,
                    school_id=identity.school_id,
                    actor_user_id=identity.user_id,
                    actor_user_code=identity.user_code,
                    actor_role=identity.role,
                    action=action,
                    category="AUTHORIZATION",
                    result="BLOCKED",
                    severity="HIGH",
                    details=details,
                    ip_address=request.remote_addr,
                    request_id=get_request_id(),
                )
    except Exception:  # noqa: BLE001
        pass


def require_permissions(*permissions: str, scope: str = "school"):
    """Enforce default-deny role & granular permission verification for platform or school scope."""

    def decorator(fn):
        @wraps(fn)
        @require_erp_auth
        def wrapper(*args, **kwargs):
            identity = g.erp_identity
            try:
                if scope.strip().lower() == "school":
                    enforce_tenant_school_scope(identity)
                authorize_permissions(identity, permissions, scope=scope)
            except ForbiddenError as exc:
                _record_school_auth_denial(
                    identity,
                    action="AUTHORIZATION_DENIED",
                    details={"error_code": exc.error_code, "path": request.path, "method": request.method},
                )
                raise
            return fn(*args, **kwargs)

        return wrapper

    return decorator


def enforce_tenant_school_scope(identity) -> str:
    """Ensure caller has a school-scoped identity and reject cross-tenant school_id spoofing."""
    if not identity.school_id or identity.identity_type == "PLATFORM_SUPER_ADMIN":
        raise ForbiddenError("School-scoped ERP identity is required.")

    candidate_school_ids: list[str] = []
    if request.view_args and "school_id" in request.view_args and request.view_args["school_id"]:
        candidate_school_ids.append(str(request.view_args["school_id"]).strip())
    if "school_id" in request.args and request.args.get("school_id"):
        candidate_school_ids.append(str(request.args.get("school_id")).strip())
    if request.is_json:
        body = request.get_json(silent=True)
        if isinstance(body, dict) and body.get("school_id"):
            candidate_school_ids.append(str(body["school_id"]).strip())

    for supplied in candidate_school_ids:
        if supplied != identity.school_id:
            _record_school_auth_denial(
                identity,
                action="CROSS_TENANT_ACCESS_BLOCKED",
                details={"attempted_school_id": supplied, "path": request.path},
            )
            raise ForbiddenError("Cross-tenant school access is forbidden.", error_code="CROSS_TENANT_FORBIDDEN")

    return identity.school_id


def require_school_roles(*allowed_roles: str):
    """Restrict endpoint to school-scoped ERP users matching one of `allowed_roles`."""
    normalized_allowed = frozenset(r.strip().upper() for r in allowed_roles if r and r.strip())

    def decorator(fn):
        @wraps(fn)
        @require_erp_auth
        def wrapper(*args, **kwargs):
            identity = g.erp_identity
            enforce_tenant_school_scope(identity)
            if identity.role.upper() not in normalized_allowed:
                raise ForbiddenError(
                    "Insufficient role permissions for this operation.",
                    error_code="INSUFFICIENT_ROLE",
                )
            return fn(*args, **kwargs)

        return wrapper

    return decorator


def require_entitlement(
    module_key: str,
    *,
    feature_key: str | None = None,
    domain_scope: str | None = None,
):
    """Enforce school status + subscription scope + grace policy + module/feature gates."""

    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            identity = getattr(g, "erp_identity", None)
            if identity is None or not identity.school_id:
                raise ForbiddenError("School-scoped ERP identity is required.")
            entitlement_service = current_app.extensions["entitlement_service"]
            try:
                entitlement_service.assert_access(
                    school_id=identity.school_id,
                    module_key=module_key,
                    feature_key=feature_key,
                    domain_scope=domain_scope,
                    http_method=request.method,
                )
            except ForbiddenError as exc:
                _record_school_auth_denial(
                    identity,
                    action="ENTITLEMENT_DENIED",
                    details={
                        "module_key": module_key,
                        "feature_key": feature_key,
                        "domain_scope": domain_scope,
                        "error_code": exc.error_code,
                        "path": request.path,
                        "method": request.method,
                    },
                )
                raise
            return fn(*args, **kwargs)

        return wrapper

    return decorator


def require_mobile_attendance_session(fn):
    """Restrict student attendance write operations to approved device-bound MOBILE ERP sessions.

    Verifies both signed JWT device binding (`ch == 'MOBILE'` + `did`) and live DB
    device status (`APPROVED`, matching school_id & staff_id) on every write call so
    revoked devices lose attendance write access immediately.
    """

    @wraps(fn)
    def wrapper(*args, **kwargs):
        claims = getattr(g, "erp_token_claims", None)
        identity = getattr(g, "erp_identity", None)
        if claims is None or identity is None:
            raise UnauthorizedError("Authentication token is required.", error_code="AUTHENTICATION_REQUIRED")
        channel = (getattr(claims, "session_channel", "") or "").upper()
        device_id = getattr(claims, "device_id", None)
        if (
            identity.identity_type != "LEGACY_STAFF"
            or identity.role.upper() not in ("TEACHER", "TEACHER_ADMIN")
            or channel != "MOBILE"
            or not device_id
        ):
            _record_school_auth_denial(
                identity,
                action="DESKTOP_ATTENDANCE_WRITE_BLOCKED",
                details={
                    "session_channel": channel or "STANDARD",
                    "has_device_id": bool(device_id),
                    "identity_type": identity.identity_type,
                    "path": request.path,
                    "method": request.method,
                },
            )
            raise ForbiddenError(
                "Student attendance marking and correction are restricted to approved mobile device sessions.",
                error_code="MOBILE_ATTENDANCE_SESSION_REQUIRED",
            )

        mobile_device_service = current_app.extensions["mobile_device_service"]
        try:
            mobile_device_service.assert_active_approved_device(
                school_id=identity.school_id,
                staff_id=identity.user_id,
                device_id=device_id,
            )
        except ForbiddenError as exc:
            _record_school_auth_denial(
                identity,
                action="REVOKED_MOBILE_DEVICE_WRITE_BLOCKED",
                details={
                    "device_id": device_id,
                    "error_code": exc.error_code,
                    "path": request.path,
                    "method": request.method,
                },
            )
            raise
        return fn(*args, **kwargs)

    return wrapper
