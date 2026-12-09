"""Server-side legacy attendance credential verification providers."""

from __future__ import annotations

import json
import ssl
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Protocol

from app.utils.exceptions import AppError, UnauthorizedError
from app.utils.validators import parse_uuid

_MAX_INTROSPECT_BYTES = 65536


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Fail-closed redirect blocker preventing Authorization header forwarding."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        raise AppError(
            "Legacy authentication service returned an unexpected redirect.",
            error_code="LEGACY_AUTH_UNAVAILABLE",
            status_code=503,
        )


@dataclass(frozen=True)
class VerifiedLegacyIdentity:
    user_id: str
    school_id: str | None
    role: str
    user_type: str
    verification_source: str


class LegacyIdentityProvider(Protocol):
    """Verifies a legacy attendance credential and returns a trusted server-verified identity."""

    def verify_legacy_token(self, legacy_token: str) -> VerifiedLegacyIdentity:
        ...


class UnconfiguredLegacyIdentityProvider:
    """Fail-closed default when ERP_LEGACY_AUTH_INTROSPECT_URL is not configured."""

    def verify_legacy_token(self, legacy_token: str) -> VerifiedLegacyIdentity:
        raise AppError(
            "Legacy authentication introspection is not configured on the ERP backend.",
            error_code="LEGACY_AUTH_NOT_CONFIGURED",
            status_code=503,
        )


class LegacyAuthIntrospectionProvider:
    """Verifies legacy JWTs by calling legacy backend's GET /api/auth/me endpoint.

    This avoids sharing the legacy HS256 SECRET_KEY or modifying backend/.
    """

    def __init__(self, introspect_url: str, timeout_seconds: int = 3) -> None:
        parsed = urllib.parse.urlparse((introspect_url or "").strip())
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("Legacy introspection URL must be a fixed valid http(s) URL.")
        self._url = (introspect_url or "").strip()
        self._timeout = max(1, int(timeout_seconds))
        self._ssl_context = ssl.create_default_context()
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPHandler(),
            urllib.request.HTTPSHandler(context=self._ssl_context),
            _NoRedirectHandler(),
        )

    def verify_legacy_token(self, legacy_token: str) -> VerifiedLegacyIdentity:
        token = (legacy_token or "").strip()
        if not token:
            raise UnauthorizedError("Legacy credential token is required.", error_code="INVALID_LEGACY_CREDENTIAL")

        req = urllib.request.Request(
            self._url,
            method="GET",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
            },
        )
        try:
            with self._opener.open(req, timeout=self._timeout) as resp:
                status = resp.status
                raw_bytes = resp.read(_MAX_INTROSPECT_BYTES + 1)
                if len(raw_bytes) > _MAX_INTROSPECT_BYTES:
                    raise AppError(
                        "Legacy authentication service response exceeded maximum size.",
                        error_code="LEGACY_AUTH_INVALID_RESPONSE",
                        status_code=503,
                    )
                raw_body = raw_bytes.decode("utf-8", errors="strict")
        except AppError:
            raise
        except urllib.error.HTTPError as err:
            if err.code in (401, 403):
                raise UnauthorizedError(
                    "Legacy credential verification failed.",
                    error_code="INVALID_LEGACY_CREDENTIAL",
                ) from err
            raise AppError(
                "Legacy authentication service returned an error.",
                error_code="LEGACY_AUTH_UNAVAILABLE",
                status_code=503,
            ) from err
        except (urllib.error.URLError, TimeoutError, UnicodeDecodeError, OSError) as err:
            raise AppError(
                "Legacy authentication service is unavailable.",
                error_code="LEGACY_AUTH_UNAVAILABLE",
                status_code=503,
            ) from err

        if status != 200:
            raise UnauthorizedError("Legacy credential verification failed.", error_code="INVALID_LEGACY_CREDENTIAL")

        try:
            payload = json.loads(raw_body)
        except ValueError as err:
            raise AppError(
                "Invalid response from legacy authentication service.",
                error_code="LEGACY_AUTH_INVALID_RESPONSE",
                status_code=503,
            ) from err

        user = payload.get("user") if isinstance(payload, dict) else None
        if not isinstance(payload, dict) or payload.get("success") is not True or not isinstance(user, dict):
            raise UnauthorizedError("Legacy credential verification failed.", error_code="INVALID_LEGACY_CREDENTIAL")

        raw_user_id = user.get("id")
        if not raw_user_id:
            raise UnauthorizedError("Legacy credential missing user identity.", error_code="INVALID_LEGACY_CREDENTIAL")

        try:
            user_id = parse_uuid(raw_user_id, "user.id")
        except AppError as err:
            raise UnauthorizedError("Legacy credential returned invalid user identity.", error_code="INVALID_LEGACY_CREDENTIAL") from err

        claims = user.get("claims") if isinstance(user.get("claims"), dict) else {}
        raw_school_id = claims.get("school_id")
        school_id: str | None = None
        if raw_school_id:
            try:
                school_id = parse_uuid(raw_school_id, "claims.school_id")
            except AppError as err:
                raise UnauthorizedError(
                    "Legacy credential returned invalid school scope.",
                    error_code="INVALID_LEGACY_CREDENTIAL",
                ) from err

        role = user.get("role")
        user_type = user.get("user_type")
        if not isinstance(role, str) or not role.strip() or not isinstance(user_type, str) or not user_type.strip():
            raise AppError(
                "Invalid user fields returned by legacy authentication service.",
                error_code="LEGACY_AUTH_INVALID_RESPONSE",
                status_code=503,
            )

        return VerifiedLegacyIdentity(
            user_id=user_id,
            school_id=school_id,
            role=role.strip().upper(),
            user_type=user_type.strip().upper(),
            verification_source="legacy_http_introspection",
        )

