import pytest
from app import create_app
from config import TestingConfig
from utils.security import generate_jwt_token
from services.auth_service import reset_mock_teachers
from services.attendance_service import reset_mock_attendance_records, _mock_attendance_records
from services.supabase_service import reset_supabase_client


@pytest.fixture
def client():
    """Create test client fixture."""
    reset_supabase_client()
    reset_mock_teachers()
    reset_mock_attendance_records()
    app = create_app(config_object=TestingConfig)
    with app.test_client() as client:
        yield client


@pytest.fixture
def admin_headers(client):
    """Fixture providing headers for an authenticated Admin."""
    with client.application.app_context():
        token = generate_jwt_token(
            user_id="11111111-1111-1111-1111-111111111111",
            role="super_admin",
            user_type="ADMIN"
        )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def teacher_headers(client):
    """Fixture providing headers for a Teacher."""
    with client.application.app_context():
        token = generate_jwt_token(
            user_id="22222222-2222-2222-2222-222222222222",
            role="teacher",
            user_type="TEACHER"
        )
    return {"Authorization": f"Bearer {token}"}


# --- 1. Daily Attendance Report Tests ---

def test_daily_report_valid_date(client, admin_headers):
    """Test retrieving daily attendance report for valid date YYYY-MM-DD."""
    response = client.get('/api/reports/daily?date=2026-09-04', headers=admin_headers)
    assert response.status_code == 200

    data = response.get_json()
    assert data["date"] == "2026-09-04"
    assert "summary" in data
    assert "records" in data
    assert data["summary"]["total_teachers"] >= 2


def test_daily_report_invalid_date_format(client, admin_headers):
    """Test invalid date format returns 400 bad request."""
    response = client.get('/api/reports/daily?date=04-09-2026', headers=admin_headers)
    assert response.status_code == 400
    assert response.get_json()["error"] == "invalid_request"


def test_daily_report_status_filter(client, admin_headers):
    """Test filtering daily report by attendance_status."""
    # Seed mock attendance record
    _mock_attendance_records.append({
        "id": "att-seed-1",
        "teacher_id": "22222222-2222-2222-2222-222222222222",
        "attendance_date": "2026-09-04",
        "in_time": "2026-09-04T03:30:00+00:00",
        "out_time": "2026-09-04T10:30:00+00:00",
        "in_status": "ON_TIME",
        "out_status": "ON_TIME_OUT",
        "in_qr_session_id": "qr-1",
        "out_qr_session_id": "qr-2"
    })

    response = client.get('/api/reports/daily?date=2026-09-04&attendance_status=ON_TIME', headers=admin_headers)
    assert response.status_code == 200

    records = response.get_json()["records"]
    assert len(records) > 0
    for r in records:
        assert r["in_status"] == "ON_TIME" or r["out_status"] == "ON_TIME"


def test_daily_report_invalid_status_filter(client, admin_headers):
    """Test invalid attendance_status filter returns 400 bad request."""
    response = client.get('/api/reports/daily?date=2026-09-04&attendance_status=INVALID_STATUS', headers=admin_headers)
    assert response.status_code == 400
    assert response.get_json()["error"] == "invalid_request"


# --- 2. Monthly Attendance Report Tests ---

def test_monthly_report_valid_month(client, admin_headers):
    """Test retrieving monthly attendance report for valid month YYYY-MM."""
    response = client.get('/api/reports/monthly?month=2026-09', headers=admin_headers)
    assert response.status_code == 200

    data = response.get_json()
    assert data["month"] == "2026-09"
    assert "teachers" in data
    assert len(data["teachers"]) >= 2


def test_monthly_report_invalid_month_format(client, admin_headers):
    """Test invalid month format returns 400 bad request."""
    response = client.get('/api/reports/monthly?month=2026-99', headers=admin_headers)
    assert response.status_code == 400
    assert response.get_json()["error"] == "invalid_request"


def test_monthly_report_single_teacher_details(client, admin_headers):
    """Test monthly report with teacher_id parameter returns daily details."""
    response = client.get('/api/reports/monthly?month=2026-09&teacher_id=22222222-2222-2222-2222-222222222222', headers=admin_headers)
    assert response.status_code == 200

    data = response.get_json()
    assert "teachers" in data
    assert "details" in data
    assert len(data["teachers"]) == 1
    assert data["teachers"][0]["teacher_id"] == "22222222-2222-2222-2222-222222222222"
