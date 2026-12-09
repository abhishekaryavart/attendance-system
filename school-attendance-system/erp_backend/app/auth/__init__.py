"""Authentication package exports."""

from app.auth.authentication_service import AuthenticatedERPIdentity, AuthenticationService
from app.auth.decorators import (
    enforce_tenant_school_scope,
    require_entitlement,
    require_erp_auth,
    require_permissions,
    require_school_roles,
    require_super_admin,
)
from app.auth.password_service import PasswordService
from app.auth.permissions import FUTURE_PERMISSION_NAMESPACES, ROLE_PERMISSIONS, authorize_permissions
from app.auth.rate_limiter import BoundedAuthRateLimiter, resolve_client_ip
from app.auth.token_service import ERPTokenClaims, ERPTokenService

__all__ = [
    "AuthenticatedERPIdentity",
    "AuthenticationService",
    "BoundedAuthRateLimiter",
    "ERPTokenClaims",
    "ERPTokenService",
    "FUTURE_PERMISSION_NAMESPACES",
    "PasswordService",
    "ROLE_PERMISSIONS",
    "authorize_permissions",
    "enforce_tenant_school_scope",
    "require_entitlement",
    "require_erp_auth",
    "require_permissions",
    "require_school_roles",
    "require_super_admin",
    "resolve_client_ip",
]
