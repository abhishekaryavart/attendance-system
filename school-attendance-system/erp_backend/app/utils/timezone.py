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
    """Resolve an IANA timezone name, falling back to fixed UTC+05:30 on minimal Windows hosts."""
    clean = (tz_name or DEFAULT_SCHOOL_TIMEZONE).strip()
    if not clean:
        clean = DEFAULT_SCHOOL_TIMEZONE
    try:
        return clean, ZoneInfo(clean)
    except ZoneInfoNotFoundError as exc:
        if clean == "Asia/Kolkata":
            return clean, _IST_FALLBACK_TZ
        raise ValidationError(f"Unsupported school timezone '{clean}'.") from exc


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
