"""Service for Step 11H Mobile Attendance Device Registration, Approval, Claim & Revocation."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Any

from app.database.pool import DatabaseManager
from app.repositories.audit_repository import AuditRepository
from app.repositories.mobile_device_repository import MobileDeviceRepository
from app.utils.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.utils.validators import parse_uuid, require_non_empty_str

VALID_DEVICE_STATUSES = frozenset({"PENDING", "APPROVED", "REVOKED"})
ALLOWED_MOBILE_ROLES = frozenset({"TEACHER", "TEACHER_ADMIN"})
DEFAULT_CLAIM_TTL_SECONDS = 24 * 3600
DEFAULT_NONCE_TTL_SECONDS = 900


def sha256_hex(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _parse_nonce(raw: Any, field_name: str) -> str:
    cleaned = require_non_empty_str(raw, field_name, max_length=128)
    if len(cleaned) < 8:
        raise ValidationError(f"Field '{field_name}' must be at least 8 characters.")
    return cleaned


class MobileDeviceService:
    """Admin-approved per-device registration replacing any global mobile client secret."""

    def __init__(
        self,
        *,
        db: DatabaseManager,
        repo: MobileDeviceRepository | None = None,
        audit_repo: AuditRepository | None = None,
        claim_ttl_seconds: int = DEFAULT_CLAIM_TTL_SECONDS,
        nonce_ttl_seconds: int = DEFAULT_NONCE_TTL_SECONDS,
    ) -> None:
        self._db = db
        self._repo = repo or MobileDeviceRepository()
        self._audit_repo = audit_repo or AuditRepository()
        self._claim_ttl_seconds = max(300, int(claim_ttl_seconds))
        self._nonce_ttl_seconds = max(60, int(nonce_ttl_seconds))

    def register_device(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        role_upper = (actor_role or "").strip().upper()
        if role_upper not in ALLOWED_MOBILE_ROLES:
            raise ForbiddenError(
                "Mobile attendance device registration is restricted to TEACHER and TEACHER_ADMIN.",
                error_code="MOBILE_ROLE_NOT_ALLOWED",
            )

        nonce = _parse_nonce(payload.get("registration_nonce"), "registration_nonce")
        raw_label = payload.get("device_label")
        device_label: str | None = None
        if raw_label is not None:
            device_label = require_non_empty_str(raw_label, "device_label", max_length=100)

        claim_token = secrets.token_urlsafe(32)
        claim_hash = sha256_hex(claim_token)

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                self._repo.lock_staff_devices(cur, school_id, actor_id)

                consumed = self._repo.consume_nonce(
                    cur,
                    school_id=school_id,
                    purpose="DEVICE_REGISTER",
                    nonce_sha256=sha256_hex(nonce),
                    staff_id=actor_id,
                    ttl_seconds=self._nonce_ttl_seconds,
                )
                if not consumed:
                    raise ConflictError(
                        "Replay detected: registration_nonce has already been used.",
                        error_code="NONCE_REPLAY_DETECTED",
                    )

                existing_approved = self._repo.get_staff_device_by_status(
                    cur,
                    school_id=school_id,
                    staff_id=actor_id,
                    status="APPROVED",
                    for_update=True,
                )
                if existing_approved is not None:
                    raise ConflictError(
                        "An active approved mobile device already exists for this staff member. Revoke it before registering a replacement.",
                        error_code="ACTIVE_DEVICE_ALREADY_EXISTS",
                    )

                superseded_id: str | None = None
                existing_pending = self._repo.get_staff_device_by_status(
                    cur,
                    school_id=school_id,
                    staff_id=actor_id,
                    status="PENDING",
                    for_update=True,
                )
                if existing_pending is not None:
                    if self._repo.is_claim_expired(cur, school_id, existing_pending.id):
                        self._repo.supersede_expired_pending(
                            cur,
                            school_id=school_id,
                            device_id=existing_pending.id,
                            actor_id=actor_id,
                        )
                        superseded_id = existing_pending.id
                    else:
                        raise ConflictError(
                            "A pending mobile device registration already exists and awaits Teacher Admin approval.",
                            error_code="PENDING_DEVICE_ALREADY_EXISTS",
                        )

                created = self._repo.create_pending(
                    cur,
                    school_id=school_id,
                    staff_id=actor_id,
                    device_label=device_label,
                    claim_token_sha256=claim_hash,
                    claim_ttl_seconds=self._claim_ttl_seconds,
                )
                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=school_id,
                    actor_user_id=actor_id,
                    actor_user_code=actor_code,
                    actor_role=role_upper,
                    action="MOBILE_DEVICE_REGISTERED_PENDING",
                    category="AUTHENTICATION",
                    result="SUCCESS",
                    severity="INFO",
                    target_type="MOBILE_DEVICE",
                    target_id=created.id,
                    details={
                        "device_label": device_label,
                        "superseded_expired_pending_id": superseded_id,
                    },
                    ip_address=ip_address,
                    request_id=request_id,
                )

        return {
            "device": created.to_public_dict(),
            "claim_token": claim_token,
            "claim_expires_at": created.claim_expires_at.isoformat() if created.claim_expires_at else None,
        }

    def list_devices(
        self,
        *,
        school_id: str,
        status: str | None = None,
        staff_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        clean_status = status.strip().upper() if status and status.strip() else None
        if clean_status and clean_status not in VALID_DEVICE_STATUSES:
            raise ValidationError("status filter must be PENDING, APPROVED, or REVOKED.")
        clean_staff_id = parse_uuid(staff_id, "staff_id") if staff_id else None

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                rows = self._repo.list_devices(
                    cur,
                    school_id=school_id,
                    status=clean_status,
                    staff_id=clean_staff_id,
                    limit=limit,
                    offset=offset,
                )
        return {"devices": [r.to_public_dict() for r in rows], "count": len(rows)}

    def approve_device(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        session_channel: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
        device_id: str,
    ) -> dict[str, Any]:
        if (actor_role or "").strip().upper() != "TEACHER_ADMIN":
            raise ForbiddenError("Only TEACHER_ADMIN can approve mobile devices.", error_code="INSUFFICIENT_PERMISSION")
        if (session_channel or "").strip().upper() != "STANDARD":
            raise ForbiddenError(
                "Mobile device approval must be performed from an authenticated desktop STANDARD session.",
                error_code="DESKTOP_STANDARD_SESSION_REQUIRED",
            )
        did = parse_uuid(device_id, "device_id")

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                target = self._repo.get_by_id(cur, school_id, did, for_update=True)
                if target is None:
                    raise NotFoundError("Mobile device registration not found in this school.")
                self._repo.lock_staff_devices(cur, school_id, target.staff_id)

                if target.status != "PENDING":
                    raise ConflictError(
                        f"Only PENDING devices can be approved (current status: {target.status}).",
                        error_code="INVALID_DEVICE_STATE",
                    )
                if (target.staff_status or "").lower() != "active" or (target.staff_role or "").upper() not in ALLOWED_MOBILE_ROLES:
                    raise ForbiddenError(
                        "Target staff member must be active with TEACHER or TEACHER_ADMIN role.",
                        error_code="STAFF_NOT_ELIGIBLE_FOR_MOBILE",
                    )
                if self._repo.is_claim_expired(cur, school_id, did):
                    raise ConflictError(
                        "Pending mobile device registration has expired; staff member must submit a fresh registration.",
                        error_code="DEVICE_REGISTRATION_EXPIRED",
                    )
                existing_approved = self._repo.get_staff_device_by_status(
                    cur,
                    school_id=school_id,
                    staff_id=target.staff_id,
                    status="APPROVED",
                    for_update=True,
                )
                if existing_approved is not None:
                    raise ConflictError(
                        "Staff member already holds an APPROVED device; revoke it before approving another.",
                        error_code="ACTIVE_DEVICE_ALREADY_EXISTS",
                    )

                approved = self._repo.approve(cur, school_id=school_id, device_id=did, approved_by=actor_id)
                if approved is None:
                    raise ConflictError(
                        "Device could not be approved (expired or concurrently modified).",
                        error_code="DEVICE_APPROVAL_CONFLICT",
                    )

                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=school_id,
                    actor_user_id=actor_id,
                    actor_user_code=actor_code,
                    actor_role="TEACHER_ADMIN",
                    action="MOBILE_DEVICE_APPROVED",
                    category="AUTHENTICATION",
                    result="SUCCESS",
                    severity="INFO",
                    target_type="MOBILE_DEVICE",
                    target_id=approved.id,
                    details={
                        "staff_id": approved.staff_id,
                        "self_approval": approved.staff_id == actor_id,
                    },
                    ip_address=ip_address,
                    request_id=request_id,
                )

        return {"device": approved.to_public_dict()}

    def claim_credential(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
        device_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        role_upper = (actor_role or "").strip().upper()
        if role_upper not in ALLOWED_MOBILE_ROLES:
            raise ForbiddenError("Insufficient role permissions.", error_code="MOBILE_ROLE_NOT_ALLOWED")

        did = parse_uuid(device_id, "device_id")
        claim_token = require_non_empty_str(payload.get("claim_token"), "claim_token", max_length=256)
        nonce = _parse_nonce(payload.get("claim_nonce"), "claim_nonce")

        device_credential = secrets.token_urlsafe(48)
        cred_hash = sha256_hex(device_credential)
        presented_claim_hash = sha256_hex(claim_token)

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                consumed = self._repo.consume_nonce(
                    cur,
                    school_id=school_id,
                    purpose="CREDENTIAL_CLAIM",
                    nonce_sha256=sha256_hex(nonce),
                    staff_id=actor_id,
                    ttl_seconds=self._nonce_ttl_seconds,
                )
                if not consumed:
                    raise ConflictError(
                        "Replay detected: claim_nonce has already been used.",
                        error_code="NONCE_REPLAY_DETECTED",
                    )

                target = self._repo.get_by_id(cur, school_id, did, for_update=True)
                if target is None or target.staff_id != actor_id:
                    raise ForbiddenError(
                        "Device does not belong to the authenticated staff member.",
                        error_code="MOBILE_DEVICE_UNAUTHORIZED",
                    )
                if target.credential_sha256 is not None or target.claim_token_used_at is not None:
                    raise ConflictError(
                        "Device credential has already been claimed; single-use claim token cannot be reused.",
                        error_code="CREDENTIAL_ALREADY_CLAIMED",
                    )
                if target.status != "APPROVED":
                    raise ForbiddenError(
                        "Device must be APPROVED by Teacher Admin before claiming its credential.",
                        error_code="MOBILE_DEVICE_NOT_APPROVED",
                    )
                if self._repo.is_claim_expired(cur, school_id, did) or not target.claim_token_sha256:
                    raise ConflictError(
                        "Device claim window has expired.",
                        error_code="DEVICE_REGISTRATION_EXPIRED",
                    )
                if not hmac.compare_digest(presented_claim_hash, target.claim_token_sha256):
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=school_id,
                        actor_user_id=actor_id,
                        actor_user_code=actor_code,
                        actor_role=role_upper,
                        action="MOBILE_DEVICE_CLAIM_FAILED",
                        category="SECURITY",
                        result="BLOCKED",
                        severity="HIGH",
                        target_type="MOBILE_DEVICE",
                        target_id=did,
                        details={"reason": "INVALID_CLAIM_TOKEN"},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
                    conn.commit()
                    raise ForbiddenError("Invalid device claim_token.", error_code="INVALID_CLAIM_TOKEN")

                claimed = self._repo.claim_credential(
                    cur,
                    school_id=school_id,
                    staff_id=actor_id,
                    device_id=did,
                    credential_sha256=cred_hash,
                )
                if claimed is None:
                    raise ConflictError(
                        "Device credential claim failed due to concurrent state change.",
                        error_code="CREDENTIAL_CLAIM_CONFLICT",
                    )

                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=school_id,
                    actor_user_id=actor_id,
                    actor_user_code=actor_code,
                    actor_role=role_upper,
                    action="MOBILE_DEVICE_CREDENTIAL_CLAIMED",
                    category="AUTHENTICATION",
                    result="SUCCESS",
                    severity="INFO",
                    target_type="MOBILE_DEVICE",
                    target_id=claimed.id,
                    details={"staff_id": actor_id},
                    ip_address=ip_address,
                    request_id=request_id,
                )

        return {"device": claimed.to_public_dict(), "device_credential": device_credential}

    def revoke_device(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        session_channel: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
        device_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        if (actor_role or "").strip().upper() != "TEACHER_ADMIN":
            raise ForbiddenError("Only TEACHER_ADMIN can revoke mobile devices.", error_code="INSUFFICIENT_PERMISSION")
        if (session_channel or "").strip().upper() != "STANDARD":
            raise ForbiddenError(
                "Mobile device revocation must be performed from an authenticated desktop STANDARD session.",
                error_code="DESKTOP_STANDARD_SESSION_REQUIRED",
            )
        did = parse_uuid(device_id, "device_id")
        reason = require_non_empty_str(payload.get("reason"), "reason", max_length=300)

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                target = self._repo.get_by_id(cur, school_id, did, for_update=True)
                if target is None:
                    raise NotFoundError("Mobile device not found in this school.")
                if target.status == "REVOKED":
                    raise ConflictError("Mobile device is already REVOKED.", error_code="DEVICE_ALREADY_REVOKED")

                revoked = self._repo.revoke(
                    cur,
                    school_id=school_id,
                    device_id=did,
                    revoked_by=actor_id,
                    revoke_reason=reason,
                )
                assert revoked is not None

                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=school_id,
                    actor_user_id=actor_id,
                    actor_user_code=actor_code,
                    actor_role="TEACHER_ADMIN",
                    action="MOBILE_DEVICE_REVOKED",
                    category="SECURITY",
                    result="SUCCESS",
                    severity="WARNING",
                    target_type="MOBILE_DEVICE",
                    target_id=revoked.id,
                    details={
                        "staff_id": revoked.staff_id,
                        "previous_status": target.status,
                        "reason": reason,
                    },
                    ip_address=ip_address,
                    request_id=request_id,
                )

        return {"device": revoked.to_public_dict()}

    def assert_active_approved_device(
        self,
        *,
        school_id: str,
        staff_id: str,
        device_id: str,
    ) -> None:
        """Per-request live DB check ensuring the device bound to a MOBILE JWT is still APPROVED."""
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                ok = self._repo.is_active_claimed_approved_device(
                    cur,
                    school_id=school_id,
                    staff_id=staff_id,
                    device_id=device_id,
                )
        if not ok:
            raise ForbiddenError(
                "Mobile device is revoked or not approved for student attendance writes.",
                error_code="MOBILE_DEVICE_REVOKED",
            )
