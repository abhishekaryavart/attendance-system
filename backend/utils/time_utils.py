from datetime import datetime, timezone, timedelta
import logging

logger = logging.getLogger('school_attendance')


def get_current_utc_timestamp() -> datetime:
    """Returns current server time as timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def get_attendance_date(tz_name: str = 'Asia/Kolkata') -> str:
    """
    Computes today's attendance date string ('YYYY-MM-DD') based on the school's configured timezone.
    Defaults to 'Asia/Kolkata' if tz_name is invalid or missing.
    """
    now_utc = datetime.now(timezone.utc)
    if not tz_name or not isinstance(tz_name, str):
        tz_name = 'Asia/Kolkata'

    try:
        from zoneinfo import ZoneInfo
        return now_utc.astimezone(ZoneInfo(tz_name.strip())).strftime('%Y-%m-%d')
    except Exception:
        # Graceful fallback for Asia/Kolkata UTC+05:30
        tz_offset = timezone(timedelta(hours=5, minutes=30))
        return now_utc.astimezone(tz_offset).strftime('%Y-%m-%d')


def validate_date_string(date_str: str) -> bool:
    """Validates date format strictly as YYYY-MM-DD."""
    if not date_str or not isinstance(date_str, str):
        return False
    parts = date_str.strip().split('-')
    if len(parts) != 3 or len(parts[0]) != 4 or len(parts[1]) != 2 or len(parts[2]) != 2:
        return False
    try:
        datetime.strptime(date_str.strip(), '%Y-%m-%d')
        return True
    except ValueError:
        return False


def validate_month_string(month_str: str) -> bool:
    """Validates month format strictly as YYYY-MM."""
    if not month_str or not isinstance(month_str, str):
        return False
    parts = month_str.strip().split('-')
    if len(parts) != 2 or len(parts[0]) != 4 or len(parts[1]) != 2:
        return False
    try:
        datetime.strptime(month_str.strip(), '%Y-%m')
        return True
    except ValueError:
        return False
