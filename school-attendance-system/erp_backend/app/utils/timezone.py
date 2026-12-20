"""Shared timezone normalization and subscription validity state evaluation helpers."""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.utils.exceptions import ValidationError

DEFAULT_SCHOOL_TIMEZONE = "Asia/Kolkata"
_IST_FALLBACK_TZ = timezone(timedelta(hours=5, minutes=30), name="IST")
_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def resolve_school_tz(tz_name: str | None = None) -> tuple[str, tzinfo]:
    """Resolve an IANA timezone name, falling back cleanly on minimal Windows hosts."""
    clean = (tz_name or DEFAULT_SCHOOL_TIMEZONE).strip()
    if not clean:
        clean = DEFAULT_SCHOOL_TIMEZONE
    if clean.upper() in ("UTC", "ETC/UTC"):
        return clean, timezone.utc
    try:
        return clean, ZoneInfo(clean)
    except ZoneInfoNotFoundError as exc:
        if clean == "Asia/Kolkata":
            return clean, _IST_FALLBACK_TZ
        raise ValidationError(f"Unsupported school timezone '{clean}'.") from exc


def school_today_date(
    tz_name: str = DEFAULT_SCHOOL_TIMEZONE,
    *,
    now: datetime | None = None,
) -> date:
    """Return the current calendar date in the configured school-local timezone."""
    _, school_tz = resolve_school_tz(tz_name)
    ref_now = (now or datetime.now(timezone.utc))
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=timezone.utc)
    return ref_now.astimezone(school_tz).date()


def parse_school_datetime(
    value: Any,
    field_name: str,
    *,
    tz_name: str = DEFAULT_SCHOOL_TIMEZONE,
    end_of_day: bool = False,
) -> datetime:
    """Parse ISO date or datetime into UTC using school-local timezone when date-only or naive."""
    _, school_tz = resolve_school_tz(tz_name)
    if isinstance(value, datetime):
        dt = value
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=school_tz)
        return dt.astimezone(timezone.utc)

    if isinstance(value, date):
        boundary = time(23, 59, 59) if end_of_day else time(0, 0, 0)
        return datetime.combine(value, boundary, tzinfo=school_tz).astimezone(timezone.utc)

    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"Field '{field_name}' must be an ISO-8601 date or datetime string.")

    raw = value.strip()
    if _DATE_ONLY_RE.match(raw):
        try:
            d = date.fromisoformat(raw)
        except ValueError as exc:
            raise ValidationError(f"Invalid calendar date for '{field_name}'.") from exc
        boundary = time(23, 59, 59) if end_of_day else time(0, 0, 0)
        return datetime.combine(d, boundary, tzinfo=school_tz).astimezone(timezone.utc)

    iso_str = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        dt = datetime.fromisoformat(iso_str)
    except ValueError as exc:
        raise ValidationError(f"Invalid ISO-8601 datetime for '{field_name}'.") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=school_tz)
    return dt.astimezone(timezone.utc)


def format_local_iso(dt: datetime | None, tz_name: str = DEFAULT_SCHOOL_TIMEZONE) -> str | None:
    """Format a timezone-aware UTC datetime into school-local ISO-8601 string."""
    if dt is None:
        return None
    _, school_tz = resolve_school_tz(tz_name)
    aware = dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    return aware.astimezone(school_tz).isoformat()


def format_local_date(dt: datetime | None, tz_name: str = DEFAULT_SCHOOL_TIMEZONE) -> str | None:
    """Format a UTC datetime into YYYY-MM-DD calendar date in school timezone."""
    if dt is None:
        return None
    _, school_tz = resolve_school_tz(tz_name)
    aware = dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    return aware.astimezone(school_tz).date().isoformat()


def compute_remaining_days(
    *,
    starts_at: datetime,
    ends_at: datetime,
    grace_ends_at: datetime | None,
    now: datetime | None = None,
) -> tuple[int, int]:
    """Return (primary_remaining_days, grace_remaining_days) clamped to >= 0."""
    ref_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    primary = 0
    if ref_now <= ends_at:
        secs = (ends_at - ref_now).total_seconds()
        primary = max(0, int((secs + 86399) // 86400))
    grace = 0
    if grace_ends_at is not None and ends_at < ref_now <= grace_ends_at:
        g_secs = (grace_ends_at - ref_now).total_seconds()
        grace = max(0, int((g_secs + 86399) // 86400))
    return primary, grace


def compute_subscription_timing(
    *,
    status: str,
    starts_at: datetime,
    ends_at: datetime,
    grace_ends_at: datetime | None,
    grace_policy: str,
    tz_name: str = DEFAULT_SCHOOL_TIMEZONE,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Compute server-authoritative UTC timing, remaining duration, progress, and expiry reminder."""
    resolved_tz, _ = resolve_school_tz(tz_name)
    ref_now = (now or datetime.now(timezone.utc))
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=timezone.utc)
    else:
        ref_now = ref_now.astimezone(timezone.utc)

    aware_start = starts_at if starts_at.tzinfo is not None else starts_at.replace(tzinfo=timezone.utc)
    aware_end = ends_at if ends_at.tzinfo is not None else ends_at.replace(tzinfo=timezone.utc)
    aware_grace = (
        (grace_ends_at if grace_ends_at.tzinfo is not None else grace_ends_at.replace(tzinfo=timezone.utc))
        if grace_ends_at is not None
        else None
    )

    is_valid, internal_status, display_state = evaluate_subscription_validity(
        status=status,
        starts_at=aware_start,
        ends_at=aware_end,
        grace_ends_at=aware_grace,
        grace_policy=grace_policy,
        now=ref_now,
    )
    rem_days, grace_rem_days = compute_remaining_days(
        starts_at=aware_start,
        ends_at=aware_end,
        grace_ends_at=aware_grace,
        now=ref_now,
    )

    total_seconds = max(0, int((aware_end - aware_start).total_seconds()))
    total_days = max(1, int((total_seconds + 86399) // 86400)) if total_seconds > 0 else 0

    if display_state == "ACTIVE":
        remaining_seconds = max(0, int((aware_end - ref_now).total_seconds()))
    elif display_state == "NOT YET STARTED":
        remaining_seconds = total_seconds
    else:
        remaining_seconds = 0

    if display_state == "GRACE PERIOD" and aware_grace is not None:
        grace_remaining_seconds = max(0, int((aware_grace - ref_now).total_seconds()))
    else:
        grace_remaining_seconds = 0

    if total_seconds > 0:
        if ref_now <= aware_start:
            elapsed_pct = 0.0
        elif ref_now >= aware_end:
            elapsed_pct = 100.0
        else:
            elapsed_pct = round(min(100.0, max(0.0, ((ref_now - aware_start).total_seconds() / total_seconds) * 100.0)), 1)
    else:
        elapsed_pct = 100.0 if ref_now >= aware_end else 0.0

    reminder_days: int | None = None
    if is_valid and display_state == "ACTIVE":
        for threshold in (1, 7, 15, 30):
            if rem_days <= threshold:
                reminder_days = threshold
                break

    return {
        "server_time_utc": ref_now.isoformat(),
        "server_time_local": format_local_iso(ref_now, resolved_tz),
        "school_timezone": resolved_tz,
        "activation_at": aware_start.astimezone(timezone.utc).isoformat(),
        "expires_at": aware_end.astimezone(timezone.utc).isoformat(),
        "activation_at_local": format_local_iso(aware_start, resolved_tz),
        "expires_at_local": format_local_iso(aware_end, resolved_tz),
        "total_duration_seconds": total_seconds,
        "total_duration_days": total_days,
        "remaining_seconds": remaining_seconds,
        "remaining_days": rem_days if display_state in ("ACTIVE", "NOT YET STARTED") else 0,
        "grace_remaining_seconds": grace_remaining_seconds,
        "grace_remaining_days": grace_rem_days if display_state == "GRACE PERIOD" else 0,
        "validity_progress_percent": elapsed_pct,
        "expiry_reminder_days": reminder_days,
        "is_currently_valid": is_valid,
        "internal_status": internal_status,
        "effective_state": display_state,
    }


def evaluate_subscription_validity(
    *,
    status: str,
    starts_at: datetime,
    ends_at: datetime,
    grace_ends_at: datetime | None,
    grace_policy: str,
    now: datetime | None = None,
) -> tuple[bool, str, str]:
    """Return (is_valid, internal_effective_status, display_state_label)."""
    ref_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    clean_status = (status or "").strip().upper()
    clean_policy = (grace_policy or "READ_ONLY").strip().upper()

    if clean_status not in ("TRIAL", "ACTIVE", "GRACE"):
        return False, clean_status or "UNKNOWN", clean_status or "UNKNOWN"

    in_primary_window = starts_at <= ref_now <= ends_at
    in_grace_window = grace_ends_at is not None and ends_at < ref_now <= grace_ends_at

    if clean_status in ("TRIAL", "ACTIVE") and in_primary_window:
        return True, clean_status, "ACTIVE"

    if (clean_status == "GRACE" and (grace_ends_at is None or ref_now <= grace_ends_at)) or in_grace_window:
        if clean_policy == "LOCKED":
            return False, "GRACE_LOCKED", "GRACE PERIOD"
        return True, "GRACE", "GRACE PERIOD"

    if ref_now < starts_at:
        return False, "NOT_STARTED", "NOT YET STARTED"

    return False, "EXPIRED", "EXPIRED"
