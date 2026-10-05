import pytest
from services.timing_service import (
    update_school_timing,
    update_teacher_timing,
    reset_teacher_timing,
    get_timing_history,
    _mock_timing_history
)
from services.attendance_rules import _mock_teacher_timings

MOCK_SCHOOL_ID = "a0000000-0000-0000-0000-000000001001"
MOCK_TEACHER_ID = "22222222-2222-2222-2222-222222222222"
MOCK_ADMIN_ID = "11111111-1111-1111-1111-111111111111"

@pytest.fixture(autouse=True)
def setup_mocks():
    _mock_timing_history.clear()
    _mock_teacher_timings.clear()

def test_update_school_timing():
    data = {
        "early_in_before": "07:30:00",
        "school_start_time": "08:00:00",
        "late_after": "08:15:00"
    }
    status, result = update_school_timing(MOCK_ADMIN_ID, MOCK_SCHOOL_ID, data)
    assert status == 200
    
    status, history_res = get_timing_history(MOCK_SCHOOL_ID)
    assert status == 200
    assert len(history_res["history"]) == 1
    
    latest_hist = history_res["history"][0]
    assert latest_hist["setting_type"] == "SCHOOL_DEFAULT"
    assert latest_hist["action"] == "UPDATED"
    assert latest_hist["changed_by"] == MOCK_ADMIN_ID
    assert latest_hist["new_values"]["school_start_time"] == "08:00:00"

def test_update_teacher_timing():
    data = {
        "late_after": "09:30:00"
    }
    status, result = update_teacher_timing(MOCK_ADMIN_ID, MOCK_SCHOOL_ID, MOCK_TEACHER_ID, data)
    assert status == 200
    
    # Check that settings were stored in mock
    assert MOCK_TEACHER_ID in _mock_teacher_timings
    assert _mock_teacher_timings[MOCK_TEACHER_ID]["late_after"] == "09:30:00"
    
    # Check history
    status, history_res = get_timing_history(MOCK_SCHOOL_ID, teacher_id=MOCK_TEACHER_ID)
    assert status == 200
    assert len(history_res["history"]) == 1
    assert history_res["history"][0]["action"] == "CREATED"  # First time

def test_reset_teacher_timing():
    # Make sure we have a timing to reset
    update_teacher_timing(MOCK_ADMIN_ID, MOCK_SCHOOL_ID, MOCK_TEACHER_ID, {"late_after": "09:30:00"})
    
    status, result = reset_teacher_timing(MOCK_ADMIN_ID, MOCK_SCHOOL_ID, MOCK_TEACHER_ID)
    assert status == 200
    
    assert MOCK_TEACHER_ID not in _mock_teacher_timings
    
    status, history_res = get_timing_history(MOCK_SCHOOL_ID, teacher_id=MOCK_TEACHER_ID)
    assert status == 200
    # Two histories: CREATE then RESET
    assert len(history_res["history"]) == 2
    assert history_res["history"][0]["action"] == "RESET"

def test_invalid_timing_boundaries():
    # late_after earlier than early_in_before is invalid
    data = {
        "early_in_before": "09:30:00",
        "late_after": "09:00:00"
    }
    status, result = update_school_timing(MOCK_ADMIN_ID, MOCK_SCHOOL_ID, data)
    assert status == 400
    assert "error" in result
