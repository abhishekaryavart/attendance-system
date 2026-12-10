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
from app.utils.exceptions import ConflictError, NotFoundError, ValidationError
from app.utils.timezone import (
    DEFAULT_SCHOOL_TIMEZONE,
    compute_remaining_days,
    evaluate_subscription_validity,
    format_local_date,
    format_local_iso,
    parse_school_datetime,
    resolve_school_tz,
)
from app.utils.validators import parse_decimal_amount, parse_positive_int, parse_uuid, require_non_empty_str

VALID_SUBSCRIPTION_SCOPES = frozenset({"ATTENDANCE", "ERP"})
VALID_SUBSCRIPTION_STATUSES = frozenset({"TRIAL", "ACTIVE", "GRACE", "SUSPENDED", "EXPIRED", "CANCELLED"})
_LIVE_SUBSCRIPTION_STATUSES = frozenset({"TRIAL", "ACTIVE", "GRACE"})
VALID_BILLING_CYCLES = frozenset({"MONTHLY", "QUARTERLY", "YEARLY", "CUSTOM"})
VALID_GRACE_POLICIES = frozenset({"FULL_ACCESS", "READ_ONLY", "BLOCK_BILLING", "LOCKED"})


def serialize_subscription(
    sub: SubscriptionRow,
    *,
    tz_name: str = DEFAULT_SCHOOL_TIMEZONE,
    now: datetime | None = None,
) -> dict[str, Any]:
    resolved_tz, _ = resolve_school_tz(tz_name)
    is_valid, _, display_state = evaluate_subscription_validity(
        status=sub.status,
        starts_at=sub.starts_at,
        ends_at=sub.ends_at,
        grace_ends_at=sub.grace_ends_at,
        grace_policy=sub.grace_policy,
        now=now,
    )
    rem_days, grace_rem_days = compute_remaining_days(
        starts_at=sub.starts_at,
        ends_at=sub.ends_at,
        grace_ends_at=sub.grace_ends_at,
        now=now,
    )
    return {
        "id": sub.id,
        "school_id": sub.school_id,
        "subscription_scope": sub.subscription_scope,
        "plan_code": sub.plan_code,
        "plan_name": sub.plan_name,
        "status": sub.status,
        "effective_state": display_state,
        "is_currently_valid": is_valid,
        "remaining_days": rem_days if display_state in ("ACTIVE", "NOT YET STARTED") else 0,
        "grace_remaining_days": grace_rem_days if display_state == "GRACE PERIOD" else 0,
        "timezone": resolved_tz,
        "billing_cycle": sub.billing_cycle,
        "amount": f"{sub.amount:.2f}",
        "currency": sub.currency,
        "starts_at": sub.starts_at.isoformat(),
        "ends_at": sub.ends_at.isoformat(),
        "grace_days": sub.grace_days,
        "grace_ends_at": sub.grace_ends_at.isoformat() if sub.grace_ends_at else None,
        "starts_at_local": format_local_iso(sub.starts_at, resolved_tz),
        "ends_at_local": format_local_iso(sub.ends_at, resolved_tz),
        "grace_ends_at_local": format_local_iso(sub.grace_ends_at, resolved_tz),
        "starts_at_local_date": format_local_date(sub.starts_at, resolved_tz),
        "ends_at_local_date": format_local_date(sub.ends_at, resolved_tz),
        "grace_ends_at_local_date": format_local_date(sub.grace_ends_at, resolved_tz),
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
        default_timezone: str = DEFAULT_SCHOOL_TIMEZONE,
    ) -> None:
        self._db = db
        self._sub_repo = sub_repo or SubscriptionRepository()
        self._school_repo = school_repo or SchoolRegistryRepository()
        self._audit_repo = audit_repo or AuditRepository()
        self._default_timezone, _ = resolve_school_tz(default_timezone)

    def list_school_subscriptions(
        self,
        school_id: str,
        *,
        scope: str | None = None,
        tz_name: str | None = None,
    ) -> list[dict[str, Any]]:
        norm_school = parse_uuid(school_id, "school_id")
        clean_scope = scope.strip().upper() if scope else None
        if clean_scope and clean_scope not in VALID_SUBSCRIPTION_SCOPES:
            raise ValidationError("subscription_scope must be 'ATTENDANCE' or 'ERP'.")
        resolved_tz, _ = resolve_school_tz(tz_name or self._default_timezone)

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                if self._school_repo.get_by_id(cur, norm_school) is None:
                    raise NotFoundError("School not found in school_registry.")
                rows = self._sub_repo.list_for_school(cur, norm_school, scope=clean_scope)
        return [serialize_subscription(r, tz_name=resolved_tz) for r in rows]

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

        tz_name, _ = resolve_school_tz(payload.get("timezone") or self._default_timezone)
        amount = parse_decimal_amount(payload.get("amount", "0.00"), "amount", allow_zero=True)
        currency = str(payload.get("currency") or "INR").strip().upper()[:10]
        starts_at = parse_school_datetime(payload.get("starts_at"), "starts_at", tz_name=tz_name, end_of_day=False)
        ends_at = parse_school_datetime(payload.get("ends_at"), "ends_at", tz_name=tz_name, end_of_day=True)
        if ends_at < starts_at:
            raise ValidationError("ends_at must be >= starts_at.")

        grace_days = parse_positive_int(payload.get("grace_days", 7), "grace_days", minimum=0, maximum=365)
        raw_grace_ends = payload.get("grace_ends_at")
        if raw_grace_ends is not None:
            grace_ends_at = parse_school_datetime(raw_grace_ends, "grace_ends_at", tz_name=tz_name, end_of_day=True)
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

                    if status in _LIVE_SUBSCRIPTION_STATUSES:
                        existing_live = self._sub_repo.get_live_for_scope(cur, norm_school, scope)
                        if existing_live is not None:
                            raise ConflictError(
                                f"An active {scope} subscription already exists for this school ({existing_live.plan_name}). Please edit or cancel the existing subscription instead.",
                                error_code="DUPLICATE_ACTIVE_SUBSCRIPTION",
                            )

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

        return serialize_subscription(created, tz_name=tz_name)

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
        tz_name, _ = resolve_school_tz(payload.get("timezone") or self._default_timezone)

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    existing = self._sub_repo.get_by_id(cur, norm_school, norm_sub_id)
                    if existing is None:
                        raise NotFoundError("Subscription not found for school.")

                    requested_scope = payload.get("subscription_scope")
                    if requested_scope and str(requested_scope).strip().upper() != existing.subscription_scope:
                        raise ValidationError("subscription_scope cannot be changed on an existing subscription.")

                    new_status = str(payload.get("status") or existing.status).strip().upper()
                    if new_status not in VALID_SUBSCRIPTION_STATUSES:
                        raise ValidationError("Invalid subscription status.")

                    if new_status in _LIVE_SUBSCRIPTION_STATUSES:
                        live_conflict = self._sub_repo.get_live_for_scope(cur, norm_school, existing.subscription_scope)
                        if live_conflict is not None and live_conflict.id != norm_sub_id:
                            raise ConflictError(
                                f"Another active {existing.subscription_scope} subscription already exists for this school. Please cancel or expire it first.",
                                error_code="DUPLICATE_ACTIVE_SUBSCRIPTION",
                            )

                    new_grace_policy = str(payload.get("grace_policy") or existing.grace_policy).strip().upper()
                    if new_grace_policy not in VALID_GRACE_POLICIES:
                        raise ValidationError("Invalid grace_policy.")

                    new_plan_code = (
                        require_non_empty_str(payload["plan_code"], "plan_code", 40)
                        if payload.get("plan_code") is not None
                        else existing.plan_code
                    )
                    new_plan_name = (
                        require_non_empty_str(payload["plan_name"], "plan_name", 100)
                        if payload.get("plan_name") is not None
                        else existing.plan_name
                    )
                    new_billing_cycle = (
                        str(payload["billing_cycle"]).strip().upper()
                        if payload.get("billing_cycle") is not None
                        else existing.billing_cycle
                    )
                    if new_billing_cycle not in VALID_BILLING_CYCLES:
                        raise ValidationError("Invalid billing_cycle.")

                    new_amount = (
                        parse_decimal_amount(payload["amount"], "amount", allow_zero=True)
                        if payload.get("amount") is not None
                        else existing.amount
                    )
                    new_currency = (
                        str(payload["currency"]).strip().upper()[:10]
                        if payload.get("currency") is not None
                        else existing.currency
                    )
                    new_starts_at = (
                        parse_school_datetime(payload["starts_at"], "starts_at", tz_name=tz_name, end_of_day=False)
                        if payload.get("starts_at") is not None
                        else existing.starts_at
                    )
                    new_ends_at = (
                        parse_school_datetime(payload["ends_at"], "ends_at", tz_name=tz_name, end_of_day=True)
                        if payload.get("ends_at") is not None
                        else existing.ends_at
                    )
                    if new_ends_at < new_starts_at:
                        raise ValidationError("ends_at must be >= starts_at.")

                    new_grace_days = (
                        parse_positive_int(payload["grace_days"], "grace_days", minimum=0, maximum=365)
                        if payload.get("grace_days") is not None
                        else existing.grace_days
                    )
                    if payload.get("grace_ends_at") is not None:
                        new_grace_ends = parse_school_datetime(
                            payload["grace_ends_at"], "grace_ends_at", tz_name=tz_name, end_of_day=True
                        )
                    elif payload.get("grace_days") is not None or payload.get("ends_at") is not None:
                        new_grace_ends = new_ends_at + timedelta(days=new_grace_days)
                    else:
                        new_grace_ends = existing.grace_ends_at
                    if new_grace_ends is not None and new_grace_ends < new_ends_at:
                        raise ValidationError("grace_ends_at must be >= ends_at.")

                    new_auto_renew = (
                        bool(payload["auto_renew"])
                        if payload.get("auto_renew") is not None
                        else existing.auto_renew
                    )
                    if "notes" in payload:
                        notes = str(payload["notes"]).strip() or None if payload["notes"] is not None else None
                    else:
                        notes = existing.notes

                    updated = self._sub_repo.update_subscription(
                        cur,
                        school_id=norm_school,
                        subscription_id=norm_sub_id,
                        status=new_status,
                        grace_policy=new_grace_policy,
                        ends_at=new_ends_at,
                        grace_ends_at=new_grace_ends,
                        notes=notes,
                        plan_code=new_plan_code,
                        plan_name=new_plan_name,
                        billing_cycle=new_billing_cycle,
                        amount=new_amount,
                        currency=new_currency,
                        starts_at=new_starts_at,
                        grace_days=new_grace_days,
                        auto_renew=new_auto_renew,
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
                        target_code=new_plan_code,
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

        return serialize_subscription(updated, tz_name=tz_name)

