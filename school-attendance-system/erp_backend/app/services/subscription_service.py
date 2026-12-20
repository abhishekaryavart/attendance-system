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
    compute_subscription_timing,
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

SUBSCRIPTION_PLAN_CATALOG: dict[str, dict[str, str]] = {
    "TESTING": {
        "classification": "TESTING",
        "default_plan_code": "PLAN_TESTING",
        "default_plan_name": "Testing Plan",
        "default_status": "TRIAL",
    },
    "ATTENDANCE": {
        "classification": "ATTENDANCE",
        "default_plan_code": "PLAN_ATTENDANCE",
        "default_plan_name": "Attendance Plan",
        "default_status": "ACTIVE",
    },
    "PROFESSIONAL": {
        "classification": "PROFESSIONAL",
        "default_plan_code": "PLAN_PROFESSIONAL",
        "default_plan_name": "Professional Plan",
        "default_status": "ACTIVE",
    },
    "CUSTOM": {
        "classification": "CUSTOM",
        "default_plan_code": "PLAN_CUSTOM",
        "default_plan_name": "Custom Plan",
        "default_status": "ACTIVE",
    },
}


def classify_subscription_plan(plan_code: str | None, status: str | None = None) -> str:
    """Explicit plan classification derived strictly from plan_code/status, never from is_test or amount."""
    code = str(plan_code or "").strip().upper()
    st = str(status or "").strip().upper()
    if "TESTING" in code or "TRIAL" in code or code.startswith("TEST_") or code.startswith("PLAN-TEST") or st == "TRIAL":
        return "TESTING"
    if "ATTENDANCE" in code:
        return "ATTENDANCE"
    if "PROFESSIONAL" in code or code in ("PLAN_PRO", "PLAN-PRO", "PLAN-ERP-PRO") or "_PRO" in code:
        return "PROFESSIONAL"
    return "CUSTOM"


def serialize_subscription(
    sub: SubscriptionRow,
    *,
    tz_name: str = DEFAULT_SCHOOL_TIMEZONE,
    now: datetime | None = None,
) -> dict[str, Any]:
    timing = compute_subscription_timing(
        status=sub.status,
        starts_at=sub.starts_at,
        ends_at=sub.ends_at,
        grace_ends_at=sub.grace_ends_at,
        grace_policy=sub.grace_policy,
        tz_name=tz_name,
        now=now,
    )
    resolved_tz = timing["school_timezone"]
    plan_classification = classify_subscription_plan(sub.plan_code, sub.status)
    return {
        "id": sub.id,
        "subscription_id": sub.id,
        "school_id": sub.school_id,
        "subscription_scope": sub.subscription_scope,
        "plan_code": sub.plan_code,
        "plan_name": sub.plan_name,
        "plan_classification": plan_classification,
        "status": sub.status,
        "effective_status": timing["internal_status"],
        "effective_state": timing["effective_state"],
        "is_currently_valid": timing["is_currently_valid"],
        "remaining_days": timing["remaining_days"],
        "remaining_seconds": timing["remaining_seconds"],
        "grace_remaining_days": timing["grace_remaining_days"],
        "grace_remaining_seconds": timing["grace_remaining_seconds"],
        "total_duration_seconds": timing["total_duration_seconds"],
        "total_duration_days": timing["total_duration_days"],
        "validity_progress_percent": timing["validity_progress_percent"],
        "expiry_reminder_days": timing["expiry_reminder_days"],
        "server_time_utc": timing["server_time_utc"],
        "server_time_local": timing["server_time_local"],
        "school_timezone": resolved_tz,
        "timezone": resolved_tz,
        "billing_cycle": sub.billing_cycle,
        "amount": f"{sub.amount:.2f}",
        "currency": sub.currency,
        "starts_at": sub.starts_at.isoformat(),
        "ends_at": sub.ends_at.isoformat(),
        "activation_at": timing["activation_at"],
        "expires_at": timing["expires_at"],
        "activation_at_local": timing["activation_at_local"],
        "expires_at_local": timing["expires_at_local"],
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
        audit_action: str | None = None,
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
                        action=audit_action or "SUBSCRIPTION_CREATED",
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
        audit_action: str | None = None,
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
                    resolved_audit_action = audit_action or "SUBSCRIPTION_UPDATED"
                    if not audit_action:
                        if existing.status != new_status and new_status == "SUSPENDED":
                            resolved_audit_action = "SUBSCRIPTION_SUSPENDED"
                        elif existing.status == "SUSPENDED" and new_status in ("ACTIVE", "TRIAL"):
                            resolved_audit_action = "SUBSCRIPTION_REACTIVATED"
                        elif new_ends_at > existing.ends_at:
                            resolved_audit_action = "SUBSCRIPTION_EXTENDED"

                    self._audit_repo.insert_platform_audit(
                        cur,
                        actor_user_id=norm_actor,
                        actor_role="SUPER_ADMIN",
                        action=resolved_audit_action,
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
                            "old_plan_code": existing.plan_code,
                            "new_plan_code": new_plan_code,
                            "old_ends_at": existing.ends_at.isoformat(),
                            "new_ends_at": new_ends_at.isoformat(),
                            "amount": f"{new_amount:.2f}",
                            "grace_days": new_grace_days,
                            "grace_policy": new_grace_policy,
                        },
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        return serialize_subscription(updated, tz_name=tz_name)

    def perform_lifecycle_action(
        self,
        *,
        school_id: str,
        subscription_id: str,
        action: str,
        payload: dict[str, Any] | None = None,
        actor_id: str,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Execute suspend, reactivate, extend, or renew using existing school_subscriptions lifecycle."""
        clean_action = str(action or "").strip().lower()
        body = dict(payload or {})
        norm_school = parse_uuid(school_id, "school_id")
        norm_sub_id = parse_uuid(subscription_id, "subscription_id")
        tz_name, _ = resolve_school_tz(body.get("timezone") or self._default_timezone)

        if clean_action not in ("suspend", "reactivate", "extend", "renew"):
            raise ValidationError("Unsupported subscription lifecycle action.")

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                existing = self._sub_repo.get_by_id(cur, norm_school, norm_sub_id)
                if existing is None:
                    raise NotFoundError("Subscription not found for school.")

        server_now = datetime.now(timezone.utc)
        if clean_action == "suspend":
            if existing.status == "SUSPENDED":
                raise ConflictError("Subscription is already suspended.", error_code="ALREADY_SUSPENDED")
            return self.update_subscription(
                school_id=norm_school,
                subscription_id=norm_sub_id,
                payload={"status": "SUSPENDED", "timezone": tz_name, **({ "notes": body["notes"] } if "notes" in body else {})},
                actor_id=actor_id,
                ip_address=ip_address,
                request_id=request_id,
            )

        if clean_action == "reactivate":
            target_status = "TRIAL" if classify_subscription_plan(existing.plan_code, None) == "TESTING" else "ACTIVE"
            raw_ext_days = body.get("extend_days") if body.get("extend_days") is not None else body.get("days")
            if existing.ends_at < server_now and not body.get("ends_at") and raw_ext_days is None:
                raise ValidationError(
                    "Cannot reactivate an expired subscription without setting a new expiry date or extension days."
                )
            upd_payload: dict[str, Any] = {"status": str(body.get("status") or target_status).upper(), "timezone": tz_name}
            if body.get("ends_at"):
                upd_payload["ends_at"] = body["ends_at"]
            elif raw_ext_days is not None:
                days = parse_positive_int(raw_ext_days, "extend_days", minimum=1, maximum=3650)
                upd_payload["ends_at"] = (max(existing.ends_at, server_now) + timedelta(days=days)).isoformat()
            if "notes" in body:
                upd_payload["notes"] = body["notes"]
            return self.update_subscription(
                school_id=norm_school,
                subscription_id=norm_sub_id,
                payload=upd_payload,
                actor_id=actor_id,
                ip_address=ip_address,
                request_id=request_id,
            )

        if clean_action == "extend":
            if body.get("ends_at"):
                new_end_val = body["ends_at"]
            else:
                raw_days = body.get("extend_days") if body.get("extend_days") is not None else body.get("days", 30)
                days = parse_positive_int(raw_days, "extend_days", minimum=1, maximum=3650)
                base_dt = max(existing.ends_at, server_now)
                new_end_val = (base_dt + timedelta(days=days)).isoformat()
            upd_payload = {"ends_at": new_end_val, "timezone": tz_name}
            if body.get("status"):
                upd_payload["status"] = body["status"]
            if body.get("amount") is not None:
                upd_payload["amount"] = body["amount"]
            if "notes" in body:
                upd_payload["notes"] = body["notes"]
            return self.update_subscription(
                school_id=norm_school,
                subscription_id=norm_sub_id,
                payload=upd_payload,
                actor_id=actor_id,
                ip_address=ip_address,
                request_id=request_id,
                audit_action="SUBSCRIPTION_EXTENDED",
            )

        # renew: preserve expired/cancelled history via new subscription, or extend active subscription
        if existing.status in _LIVE_SUBSCRIPTION_STATUSES:
            raw_dur = body.get("duration_days") if body.get("duration_days") is not None else body.get("days", 365)
            days = parse_positive_int(raw_dur, "duration_days", minimum=1, maximum=3650)
            base_dt = max(existing.ends_at, server_now)
            upd_payload = {
                "status": "ACTIVE",
                "ends_at": body.get("ends_at") or (base_dt + timedelta(days=days)).isoformat(),
                "timezone": tz_name,
            }
            for k in ("plan_code", "plan_name", "billing_cycle", "amount", "grace_days", "grace_policy", "notes"):
                if k in body and body[k] is not None:
                    upd_payload[k] = body[k]
            return self.update_subscription(
                school_id=norm_school,
                subscription_id=norm_sub_id,
                payload=upd_payload,
                actor_id=actor_id,
                ip_address=ip_address,
                request_id=request_id,
                audit_action="SUBSCRIPTION_RENEWED",
            )

        raw_dur = body.get("duration_days") if body.get("duration_days") is not None else body.get("days", 365)
        days = parse_positive_int(raw_dur, "duration_days", minimum=1, maximum=3650)
        new_starts = body.get("starts_at") or server_now.isoformat()
        start_utc = parse_school_datetime(new_starts, "starts_at", tz_name=tz_name, end_of_day=False)
        new_ends = body.get("ends_at") or (start_utc + timedelta(days=days)).isoformat()
        return self.create_subscription(
            school_id=norm_school,
            payload={
                "subscription_scope": existing.subscription_scope,
                "plan_code": body.get("plan_code") or existing.plan_code,
                "plan_name": body.get("plan_name") or existing.plan_name,
                "status": str(body.get("status") or "ACTIVE").upper(),
                "billing_cycle": body.get("billing_cycle") or existing.billing_cycle,
                "amount": body.get("amount") if body.get("amount") is not None else f"{existing.amount:.2f}",
                "currency": existing.currency,
                "timezone": tz_name,
                "starts_at": new_starts,
                "ends_at": new_ends,
                "grace_days": body.get("grace_days") if body.get("grace_days") is not None else existing.grace_days,
                "grace_policy": body.get("grace_policy") or existing.grace_policy,
                "auto_renew": body.get("auto_renew") if body.get("auto_renew") is not None else existing.auto_renew,
                "notes": body.get("notes") if "notes" in body else f"Renewal of subscription {existing.id}",
            },
            actor_id=actor_id,
            ip_address=ip_address,
            request_id=request_id,
            audit_action="SUBSCRIPTION_RENEWED",
        )

    def get_school_subscription_history(
        self,
        school_id: str,
        *,
        limit: int = 50,
        tz_name: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        resolved_tz, _ = resolve_school_tz(tz_name or self._default_timezone)
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                if self._school_repo.get_by_id(cur, norm_school) is None:
                    raise NotFoundError("School not found in school_registry.")
                subs = self._sub_repo.list_for_school(cur, norm_school)
                audit_logs = self._audit_repo.list_platform_audit_logs(
                    cur, limit=limit, offset=0, school_id=norm_school, category="SUBSCRIPTION"
                )
        return {
            "school_id": norm_school,
            "server_time_utc": datetime.now(timezone.utc).isoformat(),
            "school_timezone": resolved_tz,
            "subscriptions": [serialize_subscription(r, tz_name=resolved_tz) for r in subs],
            "audit_logs": audit_logs,
        }

