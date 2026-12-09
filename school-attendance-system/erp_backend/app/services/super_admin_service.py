"""Operator-controlled service for independent platform_super_admins management."""

from __future__ import annotations

import re
from typing import Any

import psycopg2

from app.auth.password_service import PasswordService
from app.database.pool import DatabaseManager, sanitize_db_error
from app.repositories.audit_repository import AuditRepository
from app.repositories.super_admin_repository import SuperAdminRepository, SuperAdminRow
from app.utils.exceptions import ConflictError, NotFoundError, ValidationError
from app.utils.validators import parse_uuid, require_non_empty_str

SYSTEM_OPERATOR_UUID = "00000000-0000-0000-0000-000000000002"
VALID_SUPER_ADMIN_STATUSES = frozenset({"active", "inactive", "suspended"})
_USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{2,39}$")


def serialize_super_admin(row: SuperAdminRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "username": row.username,
        "display_name": row.display_name,
        "email": row.email,
        "role": row.role,
        "status": row.status,
        "token_version": row.token_version,
        "last_login_at": row.last_login_at.isoformat() if row.last_login_at else None,
        "password_changed_at": row.password_changed_at.isoformat() if row.password_changed_at else None,
    }


class SuperAdminService:
    """Manages independent platform Super Admin accounts (CLI / operator controlled only)."""

    def __init__(
        self,
        db: DatabaseManager,
        *,
        admin_repo: SuperAdminRepository | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._repo = admin_repo or SuperAdminRepository()
        self._audit_repo = audit_repo or AuditRepository()

    @staticmethod
    def normalize_username(username: str) -> str:
        clean = require_non_empty_str(username, "username", max_length=40).lower()
        if not _USERNAME_RE.match(clean):
            raise ValidationError(
                "Username must be 3-40 lowercase alphanumeric characters (plus '.', '_', '-')."
            )
        return clean

    def create_super_admin(
        self,
        *,
        username: str,
        display_name: str,
        password: str,
        email: str | None = None,
        actor_id: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_username = self.normalize_username(username)
        clean_name = require_non_empty_str(display_name, "display_name", max_length=100)
        clean_email = email.strip().lower()[:255] if email and email.strip() else None
        if clean_email and "@" not in clean_email:
            raise ValidationError("Invalid email format.")
        pw_hash = PasswordService.hash_super_admin_password(password)
        norm_actor = parse_uuid(actor_id, "actor_id") if actor_id else SYSTEM_OPERATOR_UUID

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    existing = self._repo.get_by_username(cur, norm_username)
                    if existing is not None:
                        raise ConflictError(
                            f"Platform Super Admin '{norm_username}' already exists.",
                            error_code="DUPLICATE_SUPER_ADMIN",
                        )
                    created = self._repo.create_admin(
                        cur,
                        username=norm_username,
                        display_name=clean_name,
                        password_hash=pw_hash,
                        email=clean_email,
                        status="active",
                        created_by=norm_actor,
                    )
                    self._audit_repo.insert_platform_audit(
                        cur,
                        actor_user_id=norm_actor,
                        actor_user_code=created.username,
                        actor_role="SUPER_ADMIN",
                        action="PLATFORM_SUPER_ADMIN_CREATED",
                        category="PLATFORM_IDENTITY",
                        result="SUCCESS",
                        severity="HIGH",
                        target_type="SUPER_ADMIN",
                        target_id=created.id,
                        target_code=created.username,
                        details={"display_name": created.display_name, "status": created.status},
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        return serialize_super_admin(created)

    def reset_password(
        self,
        *,
        username: str,
        new_password: str,
        actor_id: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_username = self.normalize_username(username)
        pw_hash = PasswordService.hash_super_admin_password(new_password)
        norm_actor = parse_uuid(actor_id, "actor_id") if actor_id else SYSTEM_OPERATOR_UUID

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                existing = self._repo.get_by_username(cur, norm_username)
                if existing is None:
                    raise NotFoundError(f"Platform Super Admin '{norm_username}' not found.")
                updated = self._repo.update_password(cur, admin_id=existing.id, password_hash=pw_hash)
                self._audit_repo.insert_platform_audit(
                    cur,
                    actor_user_id=norm_actor,
                    actor_user_code=updated.username,
                    actor_role="SUPER_ADMIN",
                    action="PLATFORM_SUPER_ADMIN_PASSWORD_RESET",
                    category="SECURITY",
                    result="SUCCESS",
                    severity="HIGH",
                    target_type="SUPER_ADMIN",
                    target_id=updated.id,
                    target_code=updated.username,
                    details={"token_version": updated.token_version},
                    request_id=request_id,
                )
        return serialize_super_admin(updated)

    def set_status(
        self,
        *,
        username: str,
        status: str,
        actor_id: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_username = self.normalize_username(username)
        clean_status = require_non_empty_str(status, "status", max_length=20).lower()
        if clean_status not in VALID_SUPER_ADMIN_STATUSES:
            raise ValidationError("Status must be one of: active, inactive, suspended.")
        norm_actor = parse_uuid(actor_id, "actor_id") if actor_id else SYSTEM_OPERATOR_UUID

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                existing = self._repo.get_by_username(cur, norm_username)
                if existing is None:
                    raise NotFoundError(f"Platform Super Admin '{norm_username}' not found.")

                if existing.status == "active" and clean_status != "active":
                    other_active = self._repo.count_active(cur, exclude_admin_id=existing.id)
                    if other_active < 1:
                        raise ConflictError(
                            "Cannot deactivate or suspend the final active platform Super Admin account.",
                            error_code="LAST_ACTIVE_SUPER_ADMIN",
                        )

                updated = self._repo.update_status(cur, admin_id=existing.id, status=clean_status)
                self._audit_repo.insert_platform_audit(
                    cur,
                    actor_user_id=norm_actor,
                    actor_user_code=updated.username,
                    actor_role="SUPER_ADMIN",
                    action="PLATFORM_SUPER_ADMIN_STATUS_UPDATED",
                    category="PLATFORM_IDENTITY",
                    result="SUCCESS",
                    severity="HIGH",
                    target_type="SUPER_ADMIN",
                    target_id=updated.id,
                    target_code=updated.username,
                    details={
                        "old_status": existing.status,
                        "new_status": clean_status,
                        "token_version": updated.token_version,
                    },
                    request_id=request_id,
                )
        return serialize_super_admin(updated)

    def list_super_admins(self) -> list[dict[str, Any]]:
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                rows = self._repo.list_admins(cur)
        return [serialize_super_admin(r) for r in rows]

