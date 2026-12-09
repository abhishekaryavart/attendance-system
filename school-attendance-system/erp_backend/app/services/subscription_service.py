"""Super Admin subscription management service supporting independent ATTENDANCE and ERP scopes."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import psycopg2

from app.database.pool import DatabaseManager, sanitize_db_error
from app.repositories.audit_repository import AuditRepository
from app.repositories.school_registry_repository import SchoolRegistryRepository
from app.repositories.subscription_repository import SubscriptionRepository, SubscriptionRow
from app.utils.exceptions import NotFoundError, ValidationError
from app.utils.validators import parse_decimal_amount, parse_positive_int, parse_uuid, require_non_empty_str

VALID_SUBSCRIPTION_SCOPES = frozenset({"ATTENDANCE", "ERP"})
VALID_SUBSCRIPTION_STATUSES = frozenset({"TRIAL", "ACTIVE", "GRACE", "SUSPENDED", "EXPIRED", "CANCELLED"})
VALID_BILLING_CYCLES = frozenset({"MONTHLY", "QUARTERLY", "YEARLY", "CUSTOM"})
VALID_GRACE_POLICIES = frozenset({"FULL_ACCESS", "READ_ONLY", "BLOCK_BILLING", "LOCKED"})


def _parse_iso_datetime(value: Any, field_name: str) -> datetime:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str) and value.strip():
        raw = value.strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError as exc:
            raise ValidationError(f"Invalid ISO-8601 datetime for '{field_name}'.") from exc
    else:
        raise ValidationError(f"Field '{field_name}' must be an ISO-8601 datetime string.")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def serialize_subscription(sub: SubscriptionRow) -> dict[str, Any]:
    return {
        "id": sub.id,
        "school_id": sub.school_id,
        "subscription_scope": sub.subscription_scope,
        "plan_code": sub.plan_code,
        "plan_name": sub.plan_name,
        "status": sub.status,
        "billing_cycle": sub.billing_cycle,
        "amount": f"{sub.amount:.2f}",
        "currency": sub.currency,
        "starts_at": sub.starts_at.isoformat(),
        "ends_at": sub.ends_at.isoformat(),
        "grace_days": sub.grace_days,
        "grace_ends_at": sub.grace_ends_at.isoformat() if sub.grace_ends_at else None,
        "grace_policy": sub.grace_policy,
        "auto_renew": sub.auto_renew,
        "notes": sub.notes,
    }


class SubscriptionService:
    """Manages independent ATTENDANCE and ERP subscriptions per school."""

    def __init__(
        self,
        db: DatabaseManager,
        *,
        sub_repo: SubscriptionRepository | None = None,
        school_repo: SchoolRegistryRepository | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._sub_repo = sub_repo or SubscriptionRepository()
        self._school_repo = school_repo or SchoolRegistryRepository()
        self._audit_repo = audit_repo or AuditRepository()

    def list_school_subscriptions(self, school_id: str, *, scope: str | None = None) -> list[dict[str, Any]]:
        norm_school = parse_uuid(school_id, "school_id")
        clean_scope = scope.strip().upper() if scope else None
        if clean_scope and clean_scope not in VALID_SUBSCRIPTION_SCOPES:
            raise ValidationError("subscription_scope must be 'ATTENDANCE' or 'ERP'.")

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                if self._school_repo.get_by_id(cur, norm_school) is None:
                    raise NotFoundError("School not found in school_registry.")
                rows = self._sub_repo.list_for_school(cur, norm_school, scope=clean_scope)
        return [serialize_subscription(r) for r in rows]

    def create_subscription(
        self,
        *,
        school_id: str,
        payload: dict[str, Any],
        actor_id: str,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")

        scope = require_non_empty_str(payload.get("subscription_scope"), "subscription_scope", 20).upper()
        if scope not in VALID_SUBSCRIPTION_SCOPES:
            raise ValidationError("subscription_scope must be 'ATTENDANCE' or 'ERP'.")

        plan_code = require_non_empty_str(payload.get("plan_code"), "plan_code", 40)
        plan_name = require_non_empty_str(payload.get("plan_name"), "plan_name", 100)
        status = str(payload.get("status") or "ACTIVE").strip().upper()
        if status not in VALID_SUBSCRIPTION_STATUSES:
            raise ValidationError("Invalid subscription status.")

        billing_cycle = str(payload.get("billing_cycle") or "YEARLY").strip().upper()
        if billing_cycle not in VALID_BILLING_CYCLES:
            raise ValidationError("Invalid billing_cycle.")

        amount = parse_decimal_amount(payload.get("amount", "0.00"), "amount", allow_zero=True)
        currency = str(payload.get("currency") or "INR").strip().upper()[:10]
        starts_at = _parse_iso_datetime(payload.get("starts_at"), "starts_at")
        ends_at = _parse_iso_datetime(payload.get("ends_at"), "ends_at")
        if ends_at < starts_at:
            raise ValidationError("ends_at must be >= starts_at.")

        grace_days = parse_positive_int(payload.get("grace_days", 7), "grace_days", minimum=0, maximum=365)
        raw_grace_ends = payload.get("grace_ends_at")
        if raw_grace_ends is not None:
            grace_ends_at = _parse_iso_datetime(raw_grace_ends, "grace_ends_at")
        else:
            grace_ends_at = ends_at + timedelta(days=grace_days)
        if grace_ends_at < ends_at:
            raise ValidationError("grace_ends_at must be >= ends_at.")

        grace_policy = str(payload.get("grace_policy") or "READ_ONLY").strip().upper()
        if grace_policy not in VALID_GRACE_POLICIES:
            raise ValidationError("Invalid grace_policy.")

        auto_renew = bool(payload.get("auto_renew", False))
        notes = str(payload["notes"]).strip() if payload.get("notes") is not None else None

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    school = self._school_repo.get_by_id(cur, norm_school)
                    if school is None:
                        raise NotFoundError("School not found in school_registry.")

                    created = self._sub_repo.create_subscription(
                        cur,
                        school_id=norm_school,
                        subscription_scope=scope,
                        plan_code=plan_code,
                        plan_name=plan_name,
                        status=status,
                        billing_cycle=billing_cycle,
                        amount=amount,
                        currency=currency,
                        starts_at=starts_at,
                        ends_at=ends_at,
                        grace_days=grace_days,
                        grace_ends_at=grace_ends_at,
                        grace_policy=grace_policy,
                        auto_renew=auto_renew,
                        notes=notes,
                        created_by=norm_actor,
                    )
                    self._audit_repo.insert_platform_audit(
                        cur,
                        actor_user_id=norm_actor,
                        actor_role="SUPER_ADMIN",
                        action="SUBSCRIPTION_CREATED",
                        category="SUBSCRIPTION",
                        result="SUCCESS",
                        severity="INFO",
                        target_type="SUBSCRIPTION",
                        target_id=created.id,
                        target_code=created.plan_code,
                        details={
                            "school_id": norm_school,
                            "school_code": school.school_code,
                            "subscription_scope": scope,
                            "status": status,
                        },
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        return serialize_subscription(created)

    def update_subscription(
        self,
        *,
        school_id: str,
        subscription_id: str,
        payload: dict[str, Any],
        actor_id: str,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_sub_id = parse_uuid(subscription_id, "subscription_id")
        norm_actor = parse_uuid(actor_id, "actor_id")

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    existing = self._sub_repo.get_by_id(cur, norm_school, norm_sub_id)
                    if existing is None:
                        raise NotFoundError("Subscription not found for school.")

                    new_status = str(payload.get("status") or existing.status).strip().upper()
                    if new_status not in VALID_SUBSCRIPTION_STATUSES:
                        raise ValidationError("Invalid subscription status.")

                    new_grace_policy = str(payload.get("grace_policy") or existing.grace_policy).strip().upper()
                    if new_grace_policy not in VALID_GRACE_POLICIES:
                        raise ValidationError("Invalid grace_policy.")

                    new_ends_at = (
                        _parse_iso_datetime(payload["ends_at"], "ends_at")
                        if payload.get("ends_at") is not None
                        else existing.ends_at
                    )
                    if new_ends_at < existing.starts_at:
                        raise ValidationError("ends_at must be >= starts_at.")

                    new_grace_ends = (
                        _parse_iso_datetime(payload["grace_ends_at"], "grace_ends_at")
                        if payload.get("grace_ends_at") is not None
                        else existing.grace_ends_at
                    )
                    if new_grace_ends is not None and new_grace_ends < new_ends_at:
                        raise ValidationError("grace_ends_at must be >= ends_at.")

                    notes = str(payload["notes"]).strip() if payload.get("notes") is not None else None

                    updated = self._sub_repo.update_subscription(
                        cur,
                        school_id=norm_school,
                        subscription_id=norm_sub_id,
                        status=new_status,
                        grace_policy=new_grace_policy,
                        ends_at=new_ends_at,
                        grace_ends_at=new_grace_ends,
                        notes=notes,
                    )
                    self._audit_repo.insert_platform_audit(
                        cur,
                        actor_user_id=norm_actor,
                        actor_role="SUPER_ADMIN",
                        action="SUBSCRIPTION_UPDATED",
                        category="SUBSCRIPTION",
                        result="SUCCESS",
                        severity="INFO",
                        target_type="SUBSCRIPTION",
                        target_id=norm_sub_id,
                        target_code=existing.plan_code,
                        details={
                            "school_id": norm_school,
                            "subscription_scope": existing.subscription_scope,
                            "old_status": existing.status,
                            "new_status": new_status,
                        },
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        return serialize_subscription(updated)

