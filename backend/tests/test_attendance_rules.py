import pytest
from datetime import datetime, timezone, timedelta
from services.attendance_rules import (
    DEFAULT_SCHOOL_SETTINGS,
    validate_school_settings,
    calculate_in_status,
    calculate_out_status,
    finalize_daily_attendance
)
from services.attendance_service import reset_mock_attendance_records, _mock_attendance_records
from services.supabase_service import reset_supabase_client


@pytest.fixture(autouse=True)
def setup_test_env():
    reset_supabase_client()
    reset_mock_attendance_records()


# --- 1. IN Status Boundary Tests ---

def test_in_status_early_in_boundaries():
    """Test 08:45 and 08:49 return EARLY_IN."""
    dt_845 = datetime(2026, 9, 4, 3, 15, 0, tzinfo=timezone.utc)  # 08:45 IST
    dt_849 = datetime(2026, 9, 4, 3, 19, 59, tzinfo=timezone.utc)  # 08:49:59 IST

    assert calculate_in_status(dt_845, DEFAULT_SCHOOL_SETTINGS) == "EARLY_IN"
    assert calculate_in_status(dt_849, DEFAULT_SCHOOL_SETTINGS) == "EARLY_IN"


def test_in_status_on_time_boundaries():
    """Test 08:50, 08:51, 08:55, 08:59, 09:00, 09:01, 09:05, 09:09, 09:10 return ON_TIME."""
    test_times_ist = [
        (3, 20, 0),   # 08:50 IST
        (3, 21, 0),   # 08:51 IST
        (3, 25, 0),   # 08:55 IST
        (3, 29, 0),   # 08:59 IST
        (3, 30, 0),   # 09:00 IST
        (3, 31, 0),   # 09:01 IST
        (3, 35, 0),   # 09:05 IST
        (3, 39, 0),   # 09:09 IST
        (3, 40, 0),   # 09:10 IST
    ]

    for h_utc, m_utc, s_utc in test_times_ist:
        dt = datetime(2026, 9, 4, h_utc, m_utc, s_utc, tzinfo=timezone.utc)
        assert calculate_in_status(dt, DEFAULT_SCHOOL_SETTINGS) == "ON_TIME"


def test_in_status_late_in_boundaries():
    """Test 09:11 and 09:15 return LATE_IN."""
    dt_911 = datetime(2026, 9, 4, 3, 41, 0, tzinfo=timezone.utc)  # 09:11 IST
    dt_915 = datetime(2026, 9, 4, 3, 45, 0, tzinfo=timezone.utc)  # 09:15 IST

    assert calculate_in_status(dt_911, DEFAULT_SCHOOL_SETTINGS) == "LATE_IN"
    assert calculate_in_status(dt_915, DEFAULT_SCHOOL_SETTINGS) == "LATE_IN"


# --- 2. OUT Status Boundary Tests ---

def test_out_status_early_out_boundaries():
    """Test 15:30 and 15:49 return EARLY_OUT."""
    dt_1530 = datetime(2026, 9, 4, 10, 0, 0, tzinfo=timezone.utc)   # 15:30 IST
    dt_1549 = datetime(2026, 9, 4, 10, 19, 59, tzinfo=timezone.utc) # 15:49:59 IST

    assert calculate_out_status(dt_1530, DEFAULT_SCHOOL_SETTINGS) == "EARLY_OUT"
    assert calculate_out_status(dt_1549, DEFAULT_SCHOOL_SETTINGS) == "EARLY_OUT"


def test_out_status_on_time_out_boundaries():
    """Test 15:50, 15:51, 15:59, 16:00 return ON_TIME_OUT."""
    test_times_ist = [
        (10, 20, 0),  # 15:50 IST
        (10, 21, 0),  # 15:51 IST
        (10, 29, 0),  # 15:59 IST
        (10, 30, 0),  # 16:00 IST
    ]

    for h_utc, m_utc, s_utc in test_times_ist:
        dt = datetime(2026, 9, 4, h_utc, m_utc, s_utc, tzinfo=timezone.utc)
        assert calculate_out_status(dt, DEFAULT_SCHOOL_SETTINGS) == "ON_TIME_OUT"


def test_out_status_late_out_boundaries():
    """Test 16:01 and 16:20 return LATE_OUT."""
    dt_1601 = datetime(2026, 9, 4, 10, 31, 0, tzinfo=timezone.utc) # 16:01 IST
    dt_1620 = datetime(2026, 9, 4, 10, 50, 0, tzinfo=timezone.utc) # 16:20 IST

    assert calculate_out_status(dt_1601, DEFAULT_SCHOOL_SETTINGS) == "LATE_OUT"
    assert calculate_out_status(dt_1620, DEFAULT_SCHOOL_SETTINGS) == "LATE_OUT"


# --- 3. Settings Validation Tests ---

def test_valid_school_settings():
    """Test valid settings configuration parses and validates cleanly."""
    is_valid, err = validate_school_settings(DEFAULT_SCHOOL_SETTINGS)
    assert is_valid is True
    assert err is None


def test_invalid_settings_missing_field():
    """Test missing required setting key is rejected."""
    bad_settings = DEFAULT_SCHOOL_SETTINGS.copy()
    del bad_settings["early_in_before"]

    is_valid, err = validate_school_settings(bad_settings)
    assert is_valid is False
    assert "early_in_before" in err


def test_invalid_settings_time_format():
    """Test invalid time string is rejected."""
    bad_settings = DEFAULT_SCHOOL_SETTINGS.copy()
    bad_settings["late_after"] = "invalid_time_str"

    is_valid, err = validate_school_settings(bad_settings)
    assert is_valid is False


def test_invalid_settings_boundary_order():
    """Test early_in_before > late_after is rejected."""
    bad_settings = DEFAULT_SCHOOL_SETTINGS.copy()
    bad_settings["early_in_before"] = "09:30:00"
    bad_settings["late_after"] = "09:10:00"

    is_valid, err = validate_school_settings(bad_settings)
    assert is_valid is False
    assert "early_in_before" in err


# --- 4. ABSENT & MISSING_OUT Tests ---

def test_absent_finalization():
    """Test teacher with no check-in is marked ABSENT when day is finalized."""
    date_str = "2026-09-04"
    res = finalize_daily_attendance(date_str)
    assert res["status"] == "success"
    assert res["absent_count"] > 0

    # Verify absent record exists in mock store
    absent_recs = [r for r in _mock_attendance_records if r['attendance_date'] == date_str and r['in_status'] == 'ABSENT']
    assert len(absent_recs) > 0


def test_missing_out_finalization():
    """Test teacher with IN time but no OUT time is marked MISSING_OUT when day is finalized."""
    date_str = "2026-09-04"
    teacher_id = "22222222-2222-2222-2222-222222222222"

    # Add active IN record
    _mock_attendance_records.append({
        "id": "test-att-1",
        "teacher_id": teacher_id,
        "attendance_date": date_str,
        "in_time": "2026-09-04T03:30:00+00:00",  # 09:00 IST
        "out_time": None,
        "in_status": "ON_TIME",
        "out_status": None,
        "in_qr_session_id": "qr-1",
        "out_qr_session_id": None
    })

    # Prior to finalization: NOT MISSING_OUT
    assert _mock_attendance_records[0]["out_status"] is None

    # Run finalization
    res = finalize_daily_attendance(date_str)
    assert res["missing_out_count"] == 1
    assert _mock_attendance_records[0]["out_status"] == "MISSING_OUT"


# --- 5. Idempotency & Status Recalculation ---

def test_idempotent_recalculation():
    """Test running status calculation multiple times produces identical results and no duplicates."""
    dt = datetime(2026, 9, 4, 3, 30, 0, tzinfo=timezone.utc)
    res1 = calculate_in_status(dt, DEFAULT_SCHOOL_SETTINGS)
    res2 = calculate_in_status(dt, DEFAULT_SCHOOL_SETTINGS)
    assert res1 == res2 == "ON_TIME"

    date_str = "2026-09-04"
    f1 = finalize_daily_attendance(date_str)
    count_after_f1 = len(_mock_attendance_records)

    f2 = finalize_daily_attendance(date_str)
    count_after_f2 = len(_mock_attendance_records)

    assert count_after_f1 == count_after_f2
