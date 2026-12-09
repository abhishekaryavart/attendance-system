"""ERP access token issuance and strict verification using PyJWT (with token_version support)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import jwt

from app.utils.exceptions import UnauthorizedError

ALLOWED_JWT_ALGORITHMS = ("HS256",)
ERP_ACCESS_TOKEN_USE = "erp_access"
VALID_IDENTITY_TYPES = frozenset({"LEGACY_STAFF", "ERP_CASHIER", "PLATFORM_SUPER_ADMIN"})
VERSIONED_IDENTITY_TYPES = frozenset({"ERP_CASHIER", "PLATFORM_SUPER_ADMIN"})
VALID_SESSION_CHANNELS = frozenset({"STANDARD", "MOBILE"})


@dataclass(frozen=True)
class ERPTokenClaims:
    jti: str
    sub: str
    school_id: str | None
    identity_type: str
    role: str
    token_use: str
    exp: int
    iat: int
    token_version: int | None = None
    session_channel: str = "STANDARD"
    device_id: str | None = None

    @property
    def expires_at(self) -> datetime:
        return datetime.fromtimestamp(self.exp, tz=timezone.utc)


class ERPTokenService:
    """Issues and validates short-lived ERP-scoped JWT access tokens."""

    def __init__(
        self,
        *,
        secret_key: str,
        issuer: str,
        audience: str,
        algorithm: str = "HS256",
        ttl_seconds: int = 900,
    ) -> None:
        if algorithm not in ALLOWED_JWT_ALGORITHMS:
            raise ValueError(f"Unsupported JWT algorithm '{algorithm}'.")
        self._secret_key = secret_key
        self._issuer = issuer
        self._audience = audience
        self._algorithm = algorithm
        self._ttl_seconds = ttl_seconds

    def issue_access_token(
        self,
        *,
        user_id: str,
        school_id: str | None,
        identity_type: str,
        role: str,
        token_version: int | None = None,
        session_channel: str = "STANDARD",
        device_id: str | None = None,
    ) -> tuple[str, int]:
        clean_channel = str(session_channel or "STANDARD").strip().upper()
        if clean_channel not in VALID_SESSION_CHANNELS:
            raise ValueError(f"Invalid ERP session_channel: {session_channel}")
        clean_device_id: str | None = None
        if clean_channel == "MOBILE":
            if not device_id:
                raise ValueError("device_id is required for MOBILE session tokens.")
            clean_device_id = str(uuid.UUID(str(device_id).strip()))
        elif device_id is not None:
            raise ValueError("device_id must not be set on STANDARD session tokens.")
        if identity_type not in VALID_IDENTITY_TYPES:
            raise ValueError(f"Invalid ERP identity_type: {identity_type}")
        if identity_type == "PLATFORM_SUPER_ADMIN":
            if school_id is not None:
                raise ValueError("Platform Super Admin token must not carry a school_id.")
        elif not school_id:
            raise ValueError("school_id is required for school-scoped ERP tokens.")

        if identity_type in VERSIONED_IDENTITY_TYPES:
            if not isinstance(token_version, int) or isinstance(token_version, bool) or token_version < 1:
                raise ValueError(f"token_version >= 1 is required for identity_type '{identity_type}'.")

        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(seconds=self._ttl_seconds)
        payload: dict[str, object] = {
            "iss": self._issuer,
            "aud": self._audience,
            "jti": str(uuid.uuid4()),
            "sub": str(user_id),
            "school_id": str(school_id) if school_id else None,
            "identity_type": identity_type,
            "role": str(role).upper(),
            "token_use": ERP_ACCESS_TOKEN_USE,
            "ch": clean_channel,
            "iat": int(now.timestamp()),
            "exp": int(expires_at.timestamp()),
        }
        if identity_type in VERSIONED_IDENTITY_TYPES:
            payload["tv"] = int(token_version)
        if clean_device_id is not None:
            payload["did"] = clean_device_id

        token = jwt.encode(payload, self._secret_key, algorithm=self._algorithm)
        return token, self._ttl_seconds

    def verify_access_token(self, token: str) -> ERPTokenClaims:
        raw = (token or "").strip()
        if not raw:
            raise UnauthorizedError("Authentication token is required.", error_code="AUTHENTICATION_REQUIRED")
        try:
            payload = jwt.decode(
                raw,
                self._secret_key,
                algorithms=list(ALLOWED_JWT_ALGORITHMS),
                issuer=self._issuer,
                audience=self._audience,
                options={
                    "verify_signature": True,
                    "verify_exp": True,
                    "verify_iss": True,
                    "verify_aud": True,
                    "require": [
                        "iss",
                        "aud",
                        "jti",
                        "sub",
                        "identity_type",
                        "role",
                        "token_use",
                        "iat",
                        "exp",
                    ],
                },
            )
        except jwt.ExpiredSignatureError as exc:
            raise UnauthorizedError("ERP access token has expired.", error_code="TOKEN_EXPIRED") from exc
        except jwt.InvalidTokenError as exc:
            raise UnauthorizedError("Invalid ERP access token.", error_code="INVALID_TOKEN") from exc

        if payload.get("token_use") != ERP_ACCESS_TOKEN_USE:
            raise UnauthorizedError("Invalid token purpose.", error_code="INVALID_TOKEN")

        identity_type = payload.get("identity_type")
        if identity_type not in VALID_IDENTITY_TYPES:
            raise UnauthorizedError("Invalid token identity type.", error_code="INVALID_TOKEN")

        try:
            jti_val = str(uuid.UUID(str(payload["jti"])))
            sub_val = str(uuid.UUID(str(payload["sub"])))
        except (ValueError, TypeError) as exc:
            raise UnauthorizedError("Invalid token identifiers.", error_code="INVALID_TOKEN") from exc

        raw_school_id = payload.get("school_id")
        if identity_type == "PLATFORM_SUPER_ADMIN":
            if raw_school_id is not None:
                raise UnauthorizedError("Platform Super Admin token cannot carry a school scope.", error_code="INVALID_TOKEN")
            school_val = None
        else:
            if not raw_school_id:
                raise UnauthorizedError("Token missing required school scope.", error_code="INVALID_TOKEN")
            try:
                school_val = str(uuid.UUID(str(raw_school_id)))
            except (ValueError, TypeError) as exc:
                raise UnauthorizedError("Invalid token school scope.", error_code="INVALID_TOKEN") from exc

        tv: int | None = None
        if identity_type in VERSIONED_IDENTITY_TYPES:
            raw_tv = payload.get("tv")
            if not isinstance(raw_tv, int) or isinstance(raw_tv, bool) or raw_tv < 1:
                raise UnauthorizedError(
                    "Token missing required token_version claim.",
                    error_code="TOKEN_VERSION_REQUIRED",
                )
            tv = raw_tv

        raw_ch = payload.get("ch", "STANDARD")
        if not isinstance(raw_ch, str) or raw_ch.strip().upper() not in VALID_SESSION_CHANNELS:
            raise UnauthorizedError("Invalid token session channel.", error_code="INVALID_TOKEN")
        clean_ch = raw_ch.strip().upper()

        raw_did = payload.get("did")
        did_val: str | None = None
        if clean_ch == "MOBILE":
            if not raw_did:
                raise UnauthorizedError("Mobile token missing required device binding.", error_code="INVALID_TOKEN")
            try:
                did_val = str(uuid.UUID(str(raw_did)))
            except (ValueError, TypeError) as exc:
                raise UnauthorizedError("Invalid mobile token device binding.", error_code="INVALID_TOKEN") from exc
        elif raw_did is not None:
            raise UnauthorizedError("Standard token cannot carry a mobile device binding.", error_code="INVALID_TOKEN")

        return ERPTokenClaims(
            jti=jti_val,
            sub=sub_val,
            school_id=school_val,
            identity_type=str(identity_type),
            role=str(payload["role"]),
            token_use=str(payload["token_use"]),
            exp=int(payload["exp"]),
            iat=int(payload["iat"]),
            token_version=tv,
            session_channel=clean_ch,
            device_id=did_val,
        )
