"""Unified ERP authentication service (Super Admin login, Cashier login, Legacy exchange, Revocation)."""

from __future__ import annotations

import hashlib
import hmac
import logging
from dataclasses import dataclass
from typing import Any

from app.auth.password_service import PasswordService
from app.auth.token_service import ERPTokenClaims, ERPTokenService, VALID_SESSION_CHANNELS
from app.database.pool import DatabaseManager
from app.legacy.identity_provider import LegacyIdentityProvider
from app.repositories.audit_repository import AuditRepository
from app.repositories.erp_user_repository import ERPUserRepository
from app.repositories.mobile_device_repository import MobileDeviceRepository
from app.repositories.revoked_token_repository import RevokedTokenRepository
from app.repositories.school_registry_repository import SchoolRegistryRepository
from app.repositories.staff_registry_repository import StaffRegistryRepository
from app.repositories.super_admin_repository import SuperAdminRepository
from app.utils.exceptions import ConflictError, ForbiddenError, UnauthorizedError, ValidationError
from app.utils.validators import parse_uuid, require_non_empty_str

logger = logging.getLogger("erp_backend.auth")
UNKNOWN_ACTOR_UUID = "00000000-0000-0000-0000-000000000000"


@dataclass(frozen=True)
class AuthenticatedERPIdentity:
    user_id: str
    school_id: str | None
    school_code: str | None
    identity_type: str
    role: str
    user_code: str
    full_name: str
    token_version: int | None = None
    session_channel: str = "STANDARD"
    device_id: str | None = None

    def to_public_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "user_id": self.user_id,
            "school_id": self.school_id,
            "school_code": self.school_code,
            "identity_type": self.identity_type,
            "role": self.role,
            "user_code": self.user_code,
            "full_name": self.full_name,
            "session_channel": self.session_channel,
        }
        if self.device_id is not None:
            payload["device_id"] = self.device_id
        if self.token_version is not None:
            payload["token_version"] = self.token_version
        return payload


class AuthenticationService:
    """Fail-closed authentication service for Platform Super Admins, Cashiers, and Legacy Staff."""

    def __init__(
        self,
        *,
        db: DatabaseManager,
        token_service: ERPTokenService,
        legacy_provider: LegacyIdentityProvider,
        school_repo: SchoolRegistryRepository | None = None,
        staff_repo: StaffRegistryRepository | None = None,
        user_repo: ERPUserRepository | None = None,
        super_admin_repo: SuperAdminRepository | None = None,
        revoked_repo: RevokedTokenRepository | None = None,
        audit_repo: AuditRepository | None = None,
        mobile_device_repo: MobileDeviceRepository | None = None,
        allowed_school_codes: tuple[str, ...] | set[str] | frozenset[str] | None = None,
    ) -> None:
        self._db = db
        self._token_service = token_service
        self._legacy_provider = legacy_provider
        self._school_repo = school_repo or SchoolRegistryRepository()
        self._staff_repo = staff_repo or StaffRegistryRepository()
        self._user_repo = user_repo or ERPUserRepository()
        self._super_admin_repo = super_admin_repo or SuperAdminRepository()
        self._revoked_repo = revoked_repo or RevokedTokenRepository()
        self._audit_repo = audit_repo or AuditRepository()
        self._mobile_device_repo = mobile_device_repo or MobileDeviceRepository()
        self._allowed_school_codes: frozenset[str] | None = (
            frozenset(str(code).strip().upper() for code in allowed_school_codes if str(code).strip())
            if allowed_school_codes is not None
            else None
        )

    def _is_school_code_allowed(self, school_code: str | None) -> bool:
        if self._allowed_school_codes is None:
            return True
        if not school_code:
            return False
        return school_code.strip().upper() in self._allowed_school_codes

    def login_super_admin(
        self,
        *,
        username: str,
        password: str,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        clean_username = require_non_empty_str(username, "username", max_length=40).lower()
        if not isinstance(password, str) or not password:
            raise UnauthorizedError("Invalid username or password.", error_code="INVALID_CREDENTIALS")

        generic_err = "Invalid username or password."

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                admin = self._super_admin_repo.get_by_username(cur, clean_username)
                if admin is None:
                    PasswordService.verify_dummy(password)
                    self._audit_repo.insert_platform_audit(
                        cur,
                        actor_user_id=UNKNOWN_ACTOR_UUID,
                        actor_user_code=clean_username,
                        actor_role="SUPER_ADMIN",
                        action="PLATFORM_LOGIN_FAILED",
                        category="AUTHENTICATION",
                        result="FAILURE",
                        severity="WARNING",
                        target_type="SUPER_ADMIN",
                        target_code=clean_username,
                        details={"reason": "UNKNOWN_ACCOUNT"},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
                    conn.commit()
                    raise UnauthorizedError(generic_err, error_code="INVALID_CREDENTIALS")

                if not PasswordService.verify_password(password, admin.password_hash):
                    self._audit_repo.insert_platform_audit(
                        cur,
                        actor_user_id=admin.id,
                        actor_user_code=admin.username,
                        actor_role=admin.role,
                        action="PLATFORM_LOGIN_FAILED",
                        category="AUTHENTICATION",
                        result="FAILURE",
                        severity="WARNING",
                        target_type="SUPER_ADMIN",
                        target_id=admin.id,
                        target_code=admin.username,
                        details={"reason": "INVALID_PASSWORD"},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
                    conn.commit()
                    raise UnauthorizedError(generic_err, error_code="INVALID_CREDENTIALS")

                if admin.status != "active":
                    self._audit_repo.insert_platform_audit(
                        cur,
                        actor_user_id=admin.id,
                        actor_user_code=admin.username,
                        actor_role=admin.role,
                        action="PLATFORM_LOGIN_BLOCKED",
                        category="AUTHENTICATION",
                        result="BLOCKED",
                        severity="HIGH",
                        target_type="SUPER_ADMIN",
                        target_id=admin.id,
                        target_code=admin.username,
                        details={"reason": f"STATUS_{admin.status.upper()}"},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
                    conn.commit()
                    raise UnauthorizedError(generic_err, error_code="INVALID_CREDENTIALS")

                self._super_admin_repo.update_last_login(cur, admin.id)
                token, expires_in = self._token_service.issue_access_token(
                    user_id=admin.id,
                    school_id=None,
                    identity_type="PLATFORM_SUPER_ADMIN",
                    role=admin.role,
                    token_version=admin.token_version,
                )
                self._audit_repo.insert_platform_audit(
                    cur,
                    actor_user_id=admin.id,
                    actor_user_code=admin.username,
                    actor_role=admin.role,
                    action="PLATFORM_LOGIN_SUCCESS",
                    category="AUTHENTICATION",
                    result="SUCCESS",
                    severity="INFO",
                    target_type="SUPER_ADMIN",
                    target_id=admin.id,
                    target_code=admin.username,
                    details={"token_version": admin.token_version},
                    ip_address=ip_address,
                    request_id=request_id,
                )

                identity = AuthenticatedERPIdentity(
                    user_id=admin.id,
                    school_id=None,
                    school_code=None,
                    identity_type="PLATFORM_SUPER_ADMIN",
                    role=admin.role,
                    user_code=admin.username,
                    full_name=admin.display_name,
                    token_version=admin.token_version,
                )

        return {
            "access_token": token,
            "token_type": "Bearer",
            "expires_in": expires_in,
            "identity": identity.to_public_dict(),
        }

    def _verify_approved_mobile_device_exchange(
        self,
        cur,
        *,
        school_id: str,
        staff_id: str,
        staff_role: str,
        device_id: str | None,
        device_credential: str | None,
        exchange_nonce: str | None,
    ) -> str:
        if (staff_role or "").strip().upper() not in ("TEACHER", "TEACHER_ADMIN"):
            raise ForbiddenError(
                "Mobile attendance sessions are restricted to TEACHER and TEACHER_ADMIN roles.",
                error_code="MOBILE_ROLE_NOT_ALLOWED",
            )
        if not device_id or not device_credential or not exchange_nonce:
            raise ForbiddenError(
                "Approved device_id, device_credential, and single-use exchange_nonce are required for MOBILE session exchange.",
                error_code="MOBILE_DEVICE_CREDENTIAL_REQUIRED",
            )
        clean_did = parse_uuid(device_id, "device_id")
        clean_cred = require_non_empty_str(device_credential, "device_credential", max_length=256)
        clean_nonce = require_non_empty_str(exchange_nonce, "exchange_nonce", max_length=128)
        if len(clean_nonce) < 8:
            raise ValidationError("Field 'exchange_nonce' must be at least 8 characters.")

        nonce_hash = hashlib.sha256(clean_nonce.encode("utf-8")).hexdigest()
        if not self._mobile_device_repo.consume_nonce(
            cur,
            school_id=school_id,
            purpose="TOKEN_EXCHANGE",
            nonce_sha256=nonce_hash,
            staff_id=staff_id,
            ttl_seconds=900,
        ):
            raise ConflictError(
                "Replay detected: exchange_nonce has already been used.",
                error_code="NONCE_REPLAY_DETECTED",
            )

        dev = self._mobile_device_repo.get_by_id(cur, school_id, clean_did, for_update=True)
        if dev is None:
            raise ForbiddenError(
                "Mobile device is not registered in this school.",
                error_code="MOBILE_DEVICE_UNAUTHORIZED",
            )
        if dev.staff_id != staff_id:
            raise ForbiddenError(
                "Mobile device is bound to a different staff member.",
                error_code="MOBILE_DEVICE_STAFF_MISMATCH",
            )
        if dev.status != "APPROVED" or not dev.credential_sha256:
            raise ForbiddenError(
                "Mobile device is not in an active claimed APPROVED state.",
                error_code="MOBILE_DEVICE_NOT_APPROVED",
            )

        presented_hash = hashlib.sha256(clean_cred.encode("utf-8")).hexdigest()
        if not hmac.compare_digest(presented_hash, dev.credential_sha256):
            raise ForbiddenError(
                "Invalid mobile device credential.",
                error_code="MOBILE_DEVICE_CREDENTIAL_INVALID",
            )

        self._mobile_device_repo.touch_last_used(cur, school_id=school_id, device_id=dev.id)
        return dev.id

    def exchange_legacy_token(
        self,
        *,
        legacy_token: str,
        session_channel: str | None = None,
        device_id: str | None = None,
        device_credential: str | None = None,
        exchange_nonce: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        clean_channel = (session_channel or "STANDARD").strip().upper()
        if clean_channel not in VALID_SESSION_CHANNELS:
            raise ValidationError("session_channel must be 'STANDARD' or 'MOBILE'.")
        verified = self._legacy_provider.verify_legacy_token(legacy_token)

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                if verified.role == "SUPER_ADMIN" or verified.school_id is None:
                    self._audit_repo.insert_platform_audit(
                        cur,
                        actor_user_id=verified.user_id,
                        actor_role="SUPER_ADMIN" if verified.role == "SUPER_ADMIN" else verified.role,
                        action="LEGACY_PLATFORM_ESCALATION_BLOCKED",
                        category="SECURITY",
                        result="BLOCKED",
                        severity="HIGH",
                        details={
                            "claimed_role": verified.role,
                            "claimed_user_type": verified.user_type,
                            "has_school_id": verified.school_id is not None,
                        },
                        ip_address=ip_address,
                        request_id=request_id,
                    )
                    conn.commit()
                    raise ForbiddenError(
                        "Platform Super Admin authentication must use POST /api/erp/auth/super-admin/login.",
                        error_code="PLATFORM_LOGIN_REQUIRED",
                    )

                staff = self._staff_repo.get_by_id(cur, verified.user_id)
                if staff is None:
                    raise UnauthorizedError(
                        "Authenticated legacy user is not synchronized into ERP staff registry.",
                        error_code="UNSYNCHRONIZED_IDENTITY",
                    )

                if verified.school_id != staff.school_id:
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=staff.school_id,
                        actor_user_id=staff.id,
                        actor_user_code=staff.staff_code,
                        actor_role=staff.role,
                        action="ERP_TOKEN_EXCHANGE_BLOCKED",
                        category="SECURITY",
                        result="BLOCKED",
                        severity="HIGH",
                        details={"reason": "CROSS_SCHOOL_CLAIM_MISMATCH"},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
                    conn.commit()
                    raise ForbiddenError("Cross-school identity mismatch detected.", error_code="CROSS_SCHOOL_MISMATCH")

                school = self._school_repo.get_by_id(cur, staff.school_id)
                if school is None:
                    raise UnauthorizedError("School is not synchronized in ERP registry.", error_code="UNSYNCHRONIZED_SCHOOL")

                if staff.status != "active":
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=school.id,
                        actor_user_id=staff.id,
                        actor_user_code=staff.staff_code,
                        actor_role=staff.role,
                        action="ERP_TOKEN_EXCHANGE_FAILED",
                        category="AUTHENTICATION",
                        result="FAILURE",
                        severity="WARNING",
                        details={"reason": "STAFF_INACTIVE"},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
                    conn.commit()
                    raise UnauthorizedError("Staff account is inactive.", error_code="ACCOUNT_INACTIVE")

                if school.status != "ACTIVE":
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=school.id,
                        actor_user_id=staff.id,
                        actor_user_code=staff.staff_code,
                        actor_role=staff.role,
                        action="ERP_TOKEN_EXCHANGE_FAILED",
                        category="AUTHENTICATION",
                        result="FAILURE",
                        severity="WARNING",
                        details={"reason": "SCHOOL_INACTIVE"},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
                    conn.commit()
                    raise ForbiddenError("School is currently inactive.", error_code="SCHOOL_INACTIVE")

                if not self._is_school_code_allowed(school.school_code):
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=school.id,
                        actor_user_id=staff.id,
                        actor_user_code=staff.staff_code,
                        actor_role=staff.role,
                        action="ERP_TOKEN_EXCHANGE_BLOCKED",
                        category="SECURITY",
                        result="BLOCKED",
                        severity="HIGH",
                        details={"reason": "STAGING_REAL_SCHOOL_BLOCKED", "school_code": school.school_code},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
                    conn.commit()
                    raise ForbiddenError(
                        "This school account is not authorized for staging access.",
                        error_code="STAGING_REAL_SCHOOL_BLOCKED",
                    )

                verified_device_id: str | None = None
                if clean_channel == "MOBILE":
                    try:
                        verified_device_id = self._verify_approved_mobile_device_exchange(
                            cur,
                            school_id=school.id,
                            staff_id=staff.id,
                            staff_role=staff.role,
                            device_id=device_id,
                            device_credential=device_credential,
                            exchange_nonce=exchange_nonce,
                        )
                    except (ForbiddenError, ConflictError) as exc:
                        self._audit_repo.insert_erp_audit(
                            cur,
                            school_id=school.id,
                            actor_user_id=staff.id,
                            actor_user_code=staff.staff_code,
                            actor_role=staff.role,
                            action="ERP_MOBILE_EXCHANGE_BLOCKED",
                            category="SECURITY",
                            result="BLOCKED",
                            severity="HIGH",
                            details={"reason": exc.error_code, "device_id": device_id},
                            ip_address=ip_address,
                            request_id=request_id,
                        )
                        conn.commit()
                        raise

                token, expires_in = self._token_service.issue_access_token(
                    user_id=staff.id,
                    school_id=school.id,
                    identity_type="LEGACY_STAFF",
                    role=staff.role,
                    session_channel=clean_channel,
                    device_id=verified_device_id,
                )
                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=school.id,
                    actor_user_id=staff.id,
                    actor_user_code=staff.staff_code,
                    actor_role=staff.role,
                    action="ERP_TOKEN_EXCHANGE_SUCCESS",
                    category="AUTHENTICATION",
                    result="SUCCESS",
                    severity="INFO",
                    details={
                        "verification_source": verified.verification_source,
                        "session_channel": clean_channel,
                        "device_id": verified_device_id,
                    },
                    ip_address=ip_address,
                    request_id=request_id,
                )

                identity = AuthenticatedERPIdentity(
                    user_id=staff.id,
                    school_id=school.id,
                    school_code=school.school_code,
                    identity_type="LEGACY_STAFF",
                    role=staff.role,
                    user_code=staff.staff_code,
                    full_name=staff.full_name,
                    session_channel=clean_channel,
                    device_id=verified_device_id,
                )

        return {
            "access_token": token,
            "token_type": "Bearer",
            "expires_in": expires_in,
            "identity": identity.to_public_dict(),
        }

    def login_cashier(
        self,
        *,
        username: str,
        password: str,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        clean_username = require_non_empty_str(username, "username", max_length=40)
        if not isinstance(password, str) or not password:
            raise UnauthorizedError("Invalid username or password.", error_code="INVALID_CREDENTIALS")

        generic_err_msg = "Invalid username or password."

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                user = self._user_repo.get_by_username(cur, clean_username)
                if user is None:
                    PasswordService.verify_dummy(password)
                    logger.warning("Cashier login failed: unknown account")
                    raise UnauthorizedError(generic_err_msg, error_code="INVALID_CREDENTIALS")

                if not PasswordService.verify_password(password, user.password_hash):
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=user.school_id,
                        actor_user_id=user.id,
                        actor_user_code=user.user_code,
                        actor_role=user.role,
                        action="CASHIER_LOGIN_FAILED",
                        category="AUTHENTICATION",
                        result="FAILURE",
                        severity="WARNING",
                        details={"reason": "INVALID_PASSWORD"},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
                    conn.commit()
                    raise UnauthorizedError(generic_err_msg, error_code="INVALID_CREDENTIALS")

                school = self._school_repo.get_by_id(cur, user.school_id)
                if user.status != "active" or school is None or school.status != "ACTIVE":
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=user.school_id,
                        actor_user_id=user.id,
                        actor_user_code=user.user_code,
                        actor_role=user.role,
                        action="CASHIER_LOGIN_BLOCKED",
                        category="AUTHENTICATION",
                        result="BLOCKED",
                        severity="WARNING",
                        details={"reason": "ACCOUNT_OR_SCHOOL_INACTIVE"},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
                    conn.commit()
                    raise UnauthorizedError(generic_err_msg, error_code="INVALID_CREDENTIALS")

                if not self._is_school_code_allowed(school.school_code):
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=school.id,
                        actor_user_id=user.id,
                        actor_user_code=user.user_code,
                        actor_role=user.role,
                        action="CASHIER_LOGIN_BLOCKED",
                        category="SECURITY",
                        result="BLOCKED",
                        severity="HIGH",
                        details={"reason": "STAGING_REAL_SCHOOL_BLOCKED", "school_code": school.school_code},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
                    conn.commit()
                    raise ForbiddenError(
                        "This school account is not authorized for staging access.",
                        error_code="STAGING_REAL_SCHOOL_BLOCKED",
                    )

                self._user_repo.update_last_login(cur, user.id)
                token, expires_in = self._token_service.issue_access_token(
                    user_id=user.id,
                    school_id=school.id,
                    identity_type="ERP_CASHIER",
                    role=user.role,
                    token_version=user.token_version,
                )
                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=school.id,
                    actor_user_id=user.id,
                    actor_user_code=user.user_code,
                    actor_role=user.role,
                    action="CASHIER_LOGIN_SUCCESS",
                    category="AUTHENTICATION",
                    result="SUCCESS",
                    severity="INFO",
                    ip_address=ip_address,
                    request_id=request_id,
                )

                identity = AuthenticatedERPIdentity(
                    user_id=user.id,
                    school_id=school.id,
                    school_code=school.school_code,
                    identity_type="ERP_CASHIER",
                    role=user.role,
                    user_code=user.user_code,
                    full_name=user.full_name,
                    token_version=user.token_version,
                )

        return {
            "access_token": token,
            "token_type": "Bearer",
            "expires_in": expires_in,
            "identity": identity.to_public_dict(),
        }

    def verify_active_erp_identity(self, claims: ERPTokenClaims) -> AuthenticatedERPIdentity:
        """Centralized per-request check: revocation, live account existence, active status, token_version."""
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                if self._revoked_repo.is_revoked(cur, claims.jti):
                    raise UnauthorizedError("ERP access token has been revoked.", error_code="TOKEN_REVOKED")

                if claims.identity_type == "PLATFORM_SUPER_ADMIN":
                    if claims.school_id is not None or claims.token_version is None:
                        raise UnauthorizedError("Invalid platform super admin claims.", error_code="INVALID_TOKEN")
                    admin = self._super_admin_repo.get_by_id(cur, claims.sub)
                    if admin is None or admin.status != "active":
                        raise UnauthorizedError(
                            "Platform administrator account is inactive or invalid.",
                            error_code="ACCOUNT_INACTIVE",
                        )
                    if admin.token_version != claims.token_version:
                        raise UnauthorizedError(
                            "ERP access token version is no longer valid.",
                            error_code="TOKEN_VERSION_MISMATCH",
                        )
                    return AuthenticatedERPIdentity(
                        user_id=admin.id,
                        school_id=None,
                        school_code=None,
                        identity_type="PLATFORM_SUPER_ADMIN",
                        role=admin.role,
                        user_code=admin.username,
                        full_name=admin.display_name,
                        token_version=admin.token_version,
                    )

                if not claims.school_id:
                    raise UnauthorizedError("School scope missing from token.", error_code="INVALID_TOKEN")

                school = self._school_repo.get_by_id(cur, claims.school_id)
                if school is None or school.status != "ACTIVE":
                    raise UnauthorizedError("School account is inactive or missing.", error_code="SCHOOL_INACTIVE")
                if not self._is_school_code_allowed(school.school_code):
                    raise ForbiddenError(
                        "This school account is not authorized for staging access.",
                        error_code="STAGING_REAL_SCHOOL_BLOCKED",
                    )

                if claims.identity_type == "LEGACY_STAFF":
                    staff = self._staff_repo.get_by_id(cur, claims.sub)
                    if staff is None or staff.school_id != school.id or staff.status != "active":
                        raise UnauthorizedError("Staff account is inactive or invalid.", error_code="ACCOUNT_INACTIVE")
                    return AuthenticatedERPIdentity(
                        user_id=staff.id,
                        school_id=school.id,
                        school_code=school.school_code,
                        identity_type="LEGACY_STAFF",
                        role=staff.role,
                        user_code=staff.staff_code,
                        full_name=staff.full_name,
                        session_channel=claims.session_channel,
                        device_id=claims.device_id,
                    )

                if claims.identity_type == "ERP_CASHIER":
                    if claims.token_version is None:
                        raise UnauthorizedError("Token missing required token_version.", error_code="TOKEN_VERSION_REQUIRED")
                    user = self._user_repo.get_by_id(cur, claims.sub)
                    if user is None or user.school_id != school.id or user.status != "active":
                        raise UnauthorizedError("Cashier account is inactive or invalid.", error_code="ACCOUNT_INACTIVE")
                    if user.token_version != claims.token_version:
                        raise UnauthorizedError(
                            "ERP access token version is no longer valid.",
                            error_code="TOKEN_VERSION_MISMATCH",
                        )
                    return AuthenticatedERPIdentity(
                        user_id=user.id,
                        school_id=school.id,
                        school_code=school.school_code,
                        identity_type="ERP_CASHIER",
                        role=user.role,
                        user_code=user.user_code,
                        full_name=user.full_name,
                        token_version=user.token_version,
                    )

        raise UnauthorizedError("Invalid ERP identity type.", error_code="INVALID_TOKEN")

    def logout_current_token(
        self,
        *,
        claims: ERPTokenClaims,
        identity: AuthenticatedERPIdentity,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Revoke only the verified currently presented ERP access token."""
        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                inserted = self._revoked_repo.revoke_token(
                    cur,
                    jti=claims.jti,
                    subject_id=identity.user_id,
                    identity_type=identity.identity_type,
                    expires_at=claims.expires_at,
                    revoked_by=identity.user_id,
                    reason="LOGOUT",
                )
                if identity.identity_type == "PLATFORM_SUPER_ADMIN":
                    self._audit_repo.insert_platform_audit(
                        cur,
                        actor_user_id=identity.user_id,
                        actor_user_code=identity.user_code,
                        actor_role=identity.role,
                        action="PLATFORM_LOGOUT",
                        category="AUTHENTICATION",
                        result="SUCCESS",
                        severity="INFO",
                        target_type="TOKEN",
                        details={"newly_revoked": inserted},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
                else:
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=identity.school_id,
                        actor_user_id=identity.user_id,
                        actor_user_code=identity.user_code,
                        actor_role=identity.role,
                        action="ERP_LOGOUT",
                        category="AUTHENTICATION",
                        result="SUCCESS",
                        severity="INFO",
                        details={"newly_revoked": inserted, "identity_type": identity.identity_type},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        return {"revoked": True, "scope": "CURRENT_SESSION_ONLY"}

    def logout_all_sessions(
        self,
        *,
        identity: AuthenticatedERPIdentity,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Invalidate all sessions for self-managed versioned ERP accounts (Super Admin / Cashier)."""
        if identity.identity_type == "LEGACY_STAFF":
            raise ValidationError(
                "Account-wide logout-all is not supported for legacy-exchanged staff identities; use single-session logout.",
                error_code="LOGOUT_ALL_UNSUPPORTED_FOR_LEGACY_IDENTITY",
            )

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                if identity.identity_type == "PLATFORM_SUPER_ADMIN":
                    updated = self._super_admin_repo.increment_token_version(cur, identity.user_id)
                    if updated is None:
                        raise UnauthorizedError("Platform administrator not found.", error_code="ACCOUNT_INACTIVE")
                    new_tv = updated.token_version
                    self._audit_repo.insert_platform_audit(
                        cur,
                        actor_user_id=identity.user_id,
                        actor_user_code=identity.user_code,
                        actor_role=identity.role,
                        action="PLATFORM_LOGOUT_ALL",
                        category="SECURITY",
                        result="SUCCESS",
                        severity="INFO",
                        target_type="SUPER_ADMIN",
                        target_id=identity.user_id,
                        target_code=identity.user_code,
                        details={"new_token_version": new_tv},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
                    return {"revoked_all": True, "token_version": new_tv}

                if identity.identity_type == "ERP_CASHIER" and identity.school_id:
                    updated = self._user_repo.increment_token_version_for_school(
                        cur,
                        school_id=identity.school_id,
                        user_id=identity.user_id,
                    )
                    if updated is None:
                        raise UnauthorizedError("Cashier account not found.", error_code="ACCOUNT_INACTIVE")
                    new_tv = updated.token_version
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=identity.school_id,
                        actor_user_id=identity.user_id,
                        actor_user_code=identity.user_code,
                        actor_role=identity.role,
                        action="ERP_LOGOUT_ALL",
                        category="SECURITY",
                        result="SUCCESS",
                        severity="INFO",
                        details={"new_token_version": new_tv},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
                    return {"revoked_all": True, "token_version": new_tv}

        raise UnauthorizedError("Unsupported identity type.", error_code="INVALID_TOKEN")
