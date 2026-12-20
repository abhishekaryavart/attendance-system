"""Centralized entitlement evaluation and effective-access computation (ATTENDANCE vs ERP)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.database.pool import DatabaseManager
from app.repositories.module_control_repository import ModuleControlRepository
from app.repositories.school_registry_repository import SchoolRegistryRepository
from app.repositories.subscription_repository import SubscriptionRepository, SubscriptionRow
from app.services.subscription_service import classify_subscription_plan
from app.utils.exceptions import ForbiddenError, NotFoundError, ValidationError
from app.utils.timezone import (
    DEFAULT_SCHOOL_TIMEZONE,
    compute_subscription_timing,
    format_local_iso,
    resolve_school_tz,
)
from app.utils.validators import parse_uuid

_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _evaluate_scope_subscription(
    scope: str,
    live_sub: SubscriptionRow | None,
    latest_sub: SubscriptionRow | None,
    now: datetime,
    *,
    tz_name: str = DEFAULT_SCHOOL_TIMEZONE,
) -> dict[str, Any]:
    resolved_tz, _ = resolve_school_tz(tz_name)
    ref_now = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    if live_sub is None:
        if latest_sub is None:
            return {
                "scope": scope,
                "subscription_id": None,
                "is_valid": False,
                "effective_status": "MISSING",
                "effective_state_label": "MISSING",
                "server_time_utc": ref_now.astimezone(timezone.utc).isoformat(),
                "server_time_local": format_local_iso(ref_now, resolved_tz),
                "school_timezone": resolved_tz,
                "timezone": resolved_tz,
                "grace_policy": None,
                "plan_code": None,
                "plan_name": None,
                "plan_classification": None,
                "billing_cycle": None,
                "amount": None,
                "currency": None,
                "starts_at": None,
                "ends_at": None,
                "activation_at": None,
                "expires_at": None,
                "grace_ends_at": None,
                "starts_at_local": None,
                "ends_at_local": None,
                "activation_at_local": None,
                "expires_at_local": None,
                "grace_ends_at_local": None,
                "total_duration_seconds": 0,
                "total_duration_days": 0,
                "remaining_seconds": 0,
                "remaining_days": 0,
                "grace_remaining_seconds": 0,
                "grace_remaining_days": 0,
                "validity_progress_percent": 0.0,
                "expiry_reminder_days": None,
                "blocked_reason": f"MISSING_{scope}_SUBSCRIPTION",
            }
        timing = compute_subscription_timing(
            status=latest_sub.status,
            starts_at=latest_sub.starts_at,
            ends_at=latest_sub.ends_at,
            grace_ends_at=latest_sub.grace_ends_at,
            grace_policy=latest_sub.grace_policy,
            tz_name=resolved_tz,
            now=ref_now,
        )
        return {
            "scope": scope,
            "subscription_id": latest_sub.id,
            "is_valid": False,
            "effective_status": latest_sub.status,
            "effective_state_label": timing["effective_state"],
            "server_time_utc": timing["server_time_utc"],
            "server_time_local": timing["server_time_local"],
            "school_timezone": resolved_tz,
            "timezone": resolved_tz,
            "grace_policy": latest_sub.grace_policy,
            "grace_days": latest_sub.grace_days,
            "plan_code": latest_sub.plan_code,
            "plan_name": latest_sub.plan_name,
            "plan_classification": classify_subscription_plan(latest_sub.plan_code, latest_sub.status),
            "billing_cycle": latest_sub.billing_cycle,
            "amount": f"{latest_sub.amount:.2f}",
            "currency": latest_sub.currency,
            "auto_renew": latest_sub.auto_renew,
            "notes": latest_sub.notes,
            "starts_at": latest_sub.starts_at.isoformat(),
            "ends_at": latest_sub.ends_at.isoformat(),
            "activation_at": timing["activation_at"],
            "expires_at": timing["expires_at"],
            "grace_ends_at": latest_sub.grace_ends_at.isoformat() if latest_sub.grace_ends_at else None,
            "starts_at_local": format_local_iso(latest_sub.starts_at, resolved_tz),
            "ends_at_local": format_local_iso(latest_sub.ends_at, resolved_tz),
            "activation_at_local": timing["activation_at_local"],
            "expires_at_local": timing["expires_at_local"],
            "grace_ends_at_local": format_local_iso(latest_sub.grace_ends_at, resolved_tz),
            "total_duration_seconds": timing["total_duration_seconds"],
            "total_duration_days": timing["total_duration_days"],
            "remaining_seconds": 0,
            "remaining_days": 0,
            "grace_remaining_seconds": 0,
            "grace_remaining_days": 0,
            "validity_progress_percent": timing["validity_progress_percent"],
            "expiry_reminder_days": None,
            "blocked_reason": f"{scope}_SUBSCRIPTION_{timing['internal_status']}",
        }

    timing = compute_subscription_timing(
        status=live_sub.status,
        starts_at=live_sub.starts_at,
        ends_at=live_sub.ends_at,
        grace_ends_at=live_sub.grace_ends_at,
        grace_policy=live_sub.grace_policy,
        tz_name=resolved_tz,
        now=ref_now,
    )
    is_valid = timing["is_currently_valid"]
    internal_status = timing["internal_status"]
    display_label = timing["effective_state"]
    blocked_reason = None
    if not is_valid:
        blocked_reason = f"{scope}_SUBSCRIPTION_{internal_status}"
    return {
        "scope": scope,
        "subscription_id": live_sub.id,
        "is_valid": is_valid,
        "effective_status": internal_status,
        "effective_state_label": display_label,
        "server_time_utc": timing["server_time_utc"],
        "server_time_local": timing["server_time_local"],
        "school_timezone": resolved_tz,
        "remaining_days": timing["remaining_days"],
        "remaining_seconds": timing["remaining_seconds"],
        "grace_remaining_days": timing["grace_remaining_days"],
        "grace_remaining_seconds": timing["grace_remaining_seconds"],
        "total_duration_seconds": timing["total_duration_seconds"],
        "total_duration_days": timing["total_duration_days"],
        "validity_progress_percent": timing["validity_progress_percent"],
        "expiry_reminder_days": timing["expiry_reminder_days"],
        "timezone": resolved_tz,
        "grace_policy": live_sub.grace_policy,
        "grace_days": live_sub.grace_days,
        "plan_code": live_sub.plan_code,
        "plan_name": live_sub.plan_name,
        "plan_classification": classify_subscription_plan(live_sub.plan_code, live_sub.status),
        "billing_cycle": live_sub.billing_cycle,
        "amount": f"{live_sub.amount:.2f}",
        "currency": live_sub.currency,
        "auto_renew": live_sub.auto_renew,
        "notes": live_sub.notes,
        "starts_at": live_sub.starts_at.isoformat(),
        "ends_at": live_sub.ends_at.isoformat(),
        "activation_at": timing["activation_at"],
        "expires_at": timing["expires_at"],
        "grace_ends_at": live_sub.grace_ends_at.isoformat() if live_sub.grace_ends_at else None,
        "starts_at_local": format_local_iso(live_sub.starts_at, resolved_tz),
        "ends_at_local": format_local_iso(live_sub.ends_at, resolved_tz),
        "activation_at_local": timing["activation_at_local"],
        "expires_at_local": timing["expires_at_local"],
        "grace_ends_at_local": format_local_iso(live_sub.grace_ends_at, resolved_tz),
        "blocked_reason": blocked_reason,
    }


class EntitlementService:
    """Computes effective access and enforces school/subscription/module/feature gates."""

    def __init__(
        self,
        db: DatabaseManager,
        *,
        school_repo: SchoolRegistryRepository | None = None,
        mc_repo: ModuleControlRepository | None = None,
        sub_repo: SubscriptionRepository | None = None,
        default_timezone: str = DEFAULT_SCHOOL_TIMEZONE,
    ) -> None:
        self._db = db
        self._school_repo = school_repo or SchoolRegistryRepository()
        self._mc_repo = mc_repo or ModuleControlRepository()
        self._sub_repo = sub_repo or SubscriptionRepository()
        self._default_timezone, _ = resolve_school_tz(default_timezone)

    def get_effective_access(self, school_id: str, *, now: datetime | None = None) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        ref_now = now or datetime.now(timezone.utc)

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                school = self._school_repo.get_by_id(cur, norm_school)
                if school is None:
                    raise NotFoundError("School not found in school_registry.")

                att_subs = self._sub_repo.list_for_school(cur, norm_school, scope="ATTENDANCE")
                erp_subs = self._sub_repo.list_for_school(cur, norm_school, scope="ERP")
                live_att = next((s for s in att_subs if s.status in ("TRIAL", "ACTIVE", "GRACE")), None)
                live_erp = next((s for s in erp_subs if s.status in ("TRIAL", "ACTIVE", "GRACE")), None)

                all_mods = self._mc_repo.list_modules(cur, include_inactive=True)
                all_feats = self._mc_repo.list_features(cur, include_inactive=False)
                school_mods = self._mc_repo.list_school_modules(cur, norm_school)
                school_feats = self._mc_repo.list_school_features(cur, norm_school)

        sub_states = {
            "ATTENDANCE": _evaluate_scope_subscription(
                "ATTENDANCE", live_att, att_subs[0] if att_subs else None, ref_now, tz_name=self._default_timezone
            ),
            "ERP": _evaluate_scope_subscription(
                "ERP", live_erp, erp_subs[0] if erp_subs else None, ref_now, tz_name=self._default_timezone
            ),
        }
        school_active = school.status == "ACTIVE"

        modules_out: dict[str, dict[str, Any]] = {}
        deprecated_out: list[str] = []

        for mod in all_mods:
            if not mod.is_active:
                deprecated_out.append(mod.module_key)
                continue

            ov = school_mods.get(mod.module_key)
            configured_enabled = ov.is_enabled if ov is not None else mod.default_enabled
            scope = mod.subscription_scope

            if scope == "SHARED":
                att_ok = school_active and configured_enabled and sub_states["ATTENDANCE"]["is_valid"]
                erp_ok = school_active and configured_enabled and sub_states["ERP"]["is_valid"]
                sub_valid = sub_states["ATTENDANCE"]["is_valid"] or sub_states["ERP"]["is_valid"]
                effective_enabled = att_ok or erp_ok
                blocked_reason = None
                if not school_active:
                    blocked_reason = "SCHOOL_INACTIVE"
                elif not configured_enabled:
                    blocked_reason = "MODULE_DISABLED"
                elif not sub_valid:
                    blocked_reason = "NO_ACTIVE_SUBSCRIPTION"

                modules_out[mod.module_key] = {
                    "module_key": mod.module_key,
                    "name": mod.name,
                    "subscription_scope": scope,
                    "is_core": mod.is_core,
                    "default_enabled": mod.default_enabled,
                    "school_override": ov.is_enabled if ov is not None else None,
                    "configured_enabled": configured_enabled,
                    "subscription_valid": sub_valid,
                    "domain_availability": {
                        "ATTENDANCE": att_ok,
                        "ERP": erp_ok,
                    },
                    "effective_enabled": effective_enabled,
                    "blocked_reason": blocked_reason,
                }
            else:
                sub_state = sub_states[scope]
                sub_valid = sub_state["is_valid"]
                effective_enabled = school_active and configured_enabled and sub_valid
                blocked_reason = None
                if not school_active:
                    blocked_reason = "SCHOOL_INACTIVE"
                elif not configured_enabled:
                    blocked_reason = "MODULE_DISABLED"
                elif not sub_valid:
                    blocked_reason = sub_state["blocked_reason"]

                modules_out[mod.module_key] = {
                    "module_key": mod.module_key,
                    "name": mod.name,
                    "subscription_scope": scope,
                    "is_core": mod.is_core,
                    "default_enabled": mod.default_enabled,
                    "school_override": ov.is_enabled if ov is not None else None,
                    "configured_enabled": configured_enabled,
                    "subscription_valid": sub_valid,
                    "effective_enabled": effective_enabled,
                    "blocked_reason": blocked_reason,
                }

        features_out: dict[str, dict[str, Any]] = {}
        for feat in all_feats:
            parent_key = feat.module_key
            parent_info = modules_out.get(parent_key) if parent_key else None
            fov = school_feats.get(feat.feature_key)
            configured_enabled = fov.is_enabled if fov is not None else feat.default_enabled

            parent_configured = bool(parent_info and parent_info["configured_enabled"])
            parent_effective = bool(parent_info and parent_info["effective_enabled"])
            parent_scope = parent_info["subscription_scope"] if parent_info else "ERP"
            sub_valid = bool(parent_info and parent_info["subscription_valid"])

            effective_enabled = parent_effective and configured_enabled
            blocked_reason = None
            if not school_active:
                blocked_reason = "SCHOOL_INACTIVE"
            elif parent_info and not parent_configured:
                blocked_reason = f"PARENT_MODULE_DISABLED:{parent_key}"
            elif parent_info and not sub_valid:
                blocked_reason = parent_info["blocked_reason"]
            elif not configured_enabled:
                blocked_reason = "FEATURE_DISABLED"

            features_out[feat.feature_key] = {
                "feature_key": feat.feature_key,
                "name": feat.name,
                "module_key": parent_key,
                "subscription_scope": parent_scope,
                "default_enabled": feat.default_enabled,
                "school_override": fov.is_enabled if fov is not None else None,
                "configured_enabled": configured_enabled,
                "parent_module_enabled": parent_configured,
                "subscription_valid": sub_valid,
                "effective_enabled": effective_enabled,
                "config": fov.config if fov is not None else {},
                "blocked_reason": blocked_reason,
            }

        return {
            "server_time_utc": ref_now.astimezone(timezone.utc).isoformat(),
            "server_time_local": format_local_iso(ref_now, self._default_timezone),
            "school_timezone": self._default_timezone,
            "school": {
                "id": school.id,
                "school_code": school.school_code,
                "school_name": school.school_name,
                "status": school.status,
                "is_test": school.is_test,
            },
            "subscriptions": sub_states,
            "modules": modules_out,
            "features": features_out,
            "deprecated_modules": deprecated_out,
        }

    def assert_access(
        self,
        *,
        school_id: str,
        module_key: str,
        feature_key: str | None = None,
        domain_scope: str | None = None,
        http_method: str = "GET",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Enforce full school + subscription scope + grace policy + module + feature gates."""
        eff = self.get_effective_access(school_id, now=now)
        if eff["school"]["status"] != "ACTIVE":
            raise ForbiddenError("School is inactive.", error_code="SCHOOL_INACTIVE")

        clean_mod = module_key.strip().upper()
        mod = eff["modules"].get(clean_mod)
        if mod is None:
            raise ForbiddenError(f"Module '{clean_mod}' is unavailable or deprecated.", error_code="MODULE_UNAVAILABLE")

        if not mod["configured_enabled"]:
            raise ForbiddenError(f"Module '{clean_mod}' is disabled for this school.", error_code="MODULE_DISABLED")

        mod_scope = mod["subscription_scope"]
        if mod_scope == "SHARED":
            scope_arg = (domain_scope or "").strip().upper()
            if scope_arg == "ANY":
                if clean_mod not in ("SCHOOL", "FILES"):
                    raise ValidationError(
                        f"domain_scope='ANY' is restricted to approved shared settings modules ('SCHOOL', 'FILES'), not '{clean_mod}'."
                    )
                erp_sub = eff["subscriptions"]["ERP"]
                att_sub = eff["subscriptions"]["ATTENDANCE"]
                if erp_sub["is_valid"] and erp_sub["effective_status"] != "GRACE":
                    required_scope = "ERP"
                    sub_state = erp_sub
                elif att_sub["is_valid"] and att_sub["effective_status"] != "GRACE":
                    required_scope = "ATTENDANCE"
                    sub_state = att_sub
                elif erp_sub["is_valid"]:
                    required_scope = "ERP"
                    sub_state = erp_sub
                elif att_sub["is_valid"]:
                    required_scope = "ATTENDANCE"
                    sub_state = att_sub
                else:
                    raise ForbiddenError(
                        "Active ATTENDANCE or ERP subscription is required for shared module "
                        f"'{clean_mod}' (ATTENDANCE={att_sub['effective_status']}, "
                        f"ERP={erp_sub['effective_status']}).",
                        error_code="SUBSCRIPTION_INACTIVE",
                    )
            elif scope_arg in ("ATTENDANCE", "ERP"):
                required_scope = scope_arg
                sub_state = eff["subscriptions"][required_scope]
            else:
                raise ValidationError(
                    f"Shared module '{clean_mod}' requires explicit domain_scope ('ATTENDANCE', 'ERP', or 'ANY')."
                )
        else:
            if domain_scope and domain_scope.strip().upper() == "ANY":
                raise ValidationError(
                    f"domain_scope='ANY' is only valid for SHARED modules, not '{clean_mod}'."
                )
            required_scope = mod_scope
            sub_state = eff["subscriptions"][required_scope]

        if not sub_state["is_valid"]:
            raise ForbiddenError(
                f"Active {required_scope} subscription is required ({sub_state['effective_status']}).",
                error_code="SUBSCRIPTION_INACTIVE",
            )

        if sub_state["effective_status"] == "GRACE":
            gp = sub_state["grace_policy"]
            if gp == "READ_ONLY" and http_method.upper() in _WRITE_METHODS:
                raise ForbiddenError(
                    f"{required_scope} subscription is in READ_ONLY grace mode.",
                    error_code="SUBSCRIPTION_GRACE_READ_ONLY",
                )
            if gp == "BLOCK_BILLING" and clean_mod in ("BILLING", "PAYMENTS") and http_method.upper() in _WRITE_METHODS:
                raise ForbiddenError(
                    "Billing and payment writes are blocked during grace period.",
                    error_code="SUBSCRIPTION_GRACE_BILLING_BLOCKED",
                )

        if feature_key is not None:
            clean_feat = feature_key.strip().upper()
            feat = eff["features"].get(clean_feat)
            if feat is None:
                raise ForbiddenError(f"Feature '{clean_feat}' is unavailable.", error_code="FEATURE_UNAVAILABLE")
            if feat["module_key"] != clean_mod:
                raise ForbiddenError(
                    f"Feature '{clean_feat}' does not belong to parent module '{clean_mod}'.",
                    error_code="PARENT_MODULE_MISMATCH",
                )
            if not feat["effective_enabled"]:
                raise ForbiddenError(
                    f"Feature '{clean_feat}' is disabled for this school.",
                    error_code="FEATURE_DISABLED",
                )

        return eff

