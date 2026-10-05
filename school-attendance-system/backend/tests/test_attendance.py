import os
import pytest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch
from app import create_app
from config import TestingConfig
from utils.security import generate_jwt_token, hash_token
from services.qr_service import (
    generate_qr_session,
    reset_mock_qr_sessions
)
from services.attendance_service import (
    reset_mock_attendance_records
)
from services.supabase_service import reset_supabase_client, get_supabase_client

SCHOOL_A_ID = "a0000000-0000-0000-0000-000000001001"
TEACHER_ID = "22222222-2222-2222-2222-222222222222"


@pytest.fixture
def client():
    """Create test client fixture."""
    reset_supabase_client()
    reset_mock_qr_sessions()
    reset_mock_attendance_records()
    app = create_app(config_object=TestingConfig)
    
    with app.app_context():
        db = get_supabase_client()
        if db:
            db.table("attendance").delete().eq("teacher_id", TEACHER_ID).execute()
            
    with app.test_client() as client:
        yield client

@pytest.fixture
def teacher_headers(client):
    """Fixture providing headers for an active authenticated Teacher."""
    with client.application.app_context():
        token = generate_jwt_token(
            user_id="22222222-2222-2222-2222-222222222222",
            role="teacher",
            user_type="TEACHER",
            school_id=SCHOOL_A_ID
        )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def admin_headers(client):
    """Fixture providing headers for an authenticated Admin."""
    with client.application.app_context():
        token = generate_jwt_token(
            user_id="11111111-1111-1111-1111-111111111111",
            role="super_admin",
            user_type="ADMIN",
            school_id=SCHOOL_A_ID
        )
    return {"Authorization": f"Bearer {token}"}


# --- 1-6: Authentication Tests ---

def test_teacher_valid_jwt(client, teacher_headers, admin_headers):
    """Test 1: Valid Teacher JWT allowed to submit scan request."""
    qr_res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=admin_headers).get_json()
    response = client.post('/api/attendance/scan', json={"token": qr_res["token"]}, headers=teacher_headers)
    assert response.status_code == 200


def test_missing_jwt(client):
    """Test 2: Missing JWT returns 401 authentication_required."""
    response = client.post('/api/attendance/scan', json={"token": "some-token"})
    assert response.status_code == 401
    assert response.get_json()["error"] == "authentication_required"


def test_invalid_jwt(client):
    """Test 3: Invalid JWT returns 401 invalid_or_expired_token."""
    response = client.post('/api/attendance/scan', json={"token": "some-token"}, headers={"Authorization": "Bearer invalid.jwt.token"})
    assert response.status_code == 401
    assert response.get_json()["error"] == "invalid_or_expired_token"


def test_expired_jwt(client):
    """Test 4: Expired JWT returns 401 invalid_or_expired_token."""
    with client.application.app_context():
        expired_token = generate_jwt_token("22222222-2222-2222-2222-222222222222", "teacher", "TEACHER", school_id=SCHOOL_A_ID, expires_in_hours=-1)
    response = client.post('/api/attendance/scan', json={"token": "some-token"}, headers={"Authorization": f"Bearer {expired_token}"})
    assert response.status_code == 401
    assert response.get_json()["error"] == "invalid_or_expired_token"


def test_admin_jwt_rejected(client, admin_headers):
    """Test 5: Admin JWT accessing teacher scan endpoint returns 403 forbidden."""
    response = client.post('/api/attendance/scan', json={"token": "some-token"}, headers=admin_headers)
    assert response.status_code == 403
    assert response.get_json()["error"] == "forbidden"


@patch('services.attendance_service.verify_active_user')
def test_inactive_teacher(mock_verify, client, teacher_headers):
    """Test 6: Inactive teacher returns 401 account_inactive."""
    mock_verify.return_value = False
    response = client.post('/api/attendance/scan', json={"token": "some-token"}, headers=teacher_headers)
    assert response.status_code == 401
    assert response.get_json()["error"] == "account_inactive"


# --- 7-9: Request Validation Tests ---

def test_missing_token_field(client, teacher_headers):
    """Test 7: Missing token field returns 400 invalid_request."""
    response = client.post('/api/attendance/scan', json={}, headers=teacher_headers)
    assert response.status_code == 400
    assert response.get_json()["error"] == "invalid_request"


def test_empty_token_field(client, teacher_headers):
    """Test 8: Empty token string returns 400 invalid_request."""
    response = client.post('/api/attendance/scan', json={"token": "   "}, headers=teacher_headers)
    assert response.status_code == 400
    assert response.get_json()["error"] == "invalid_request"


def test_invalid_token_type(client, teacher_headers):
    """Test 9: Non-string token returns 400 invalid_request."""
    response = client.post('/api/attendance/scan', json={"token": 12345}, headers=teacher_headers)
    assert response.status_code == 400
    assert response.get_json()["error"] == "invalid_request"


# --- 10-15: QR Validation Tests ---

def test_valid_in_qr_scan(client, teacher_headers, admin_headers):
    """Test 10: Valid active IN QR creates check-in attendance."""
    qr_res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=admin_headers).get_json()
    response = client.post('/api/attendance/scan', json={"token": qr_res["token"]}, headers=teacher_headers)
    assert response.status_code == 200

    json_data = response.get_json()
    assert json_data["status"] == "success"
    assert json_data["attendance"]["in_time"] is not None
    assert json_data["attendance"]["in_status"] in ("EARLY_IN", "ON_TIME", "LATE_IN")
    assert json_data["attendance"]["out_time"] is None


def test_valid_out_qr_scan(client, teacher_headers, admin_headers):
    """Test 11 & 21: Valid active OUT QR records check-out after check-in."""
    qr_in = client.post('/api/qr/generate', json={"mode": "IN"}, headers=admin_headers).get_json()
    client.post('/api/attendance/scan', json={"token": qr_in["token"]}, headers=teacher_headers)

    qr_out = client.post('/api/qr/generate', json={"mode": "OUT"}, headers=admin_headers).get_json()
    response = client.post('/api/attendance/scan', json={"token": qr_out["token"]}, headers=teacher_headers)
    assert response.status_code == 200

    json_data = response.get_json()
    assert json_data["status"] == "success"
    assert json_data["attendance"]["in_time"] is not None
    assert json_data["attendance"]["out_time"] is not None
    assert json_data["attendance"]["in_status"] in ("EARLY_IN", "ON_TIME", "LATE_IN")
    assert json_data["attendance"]["out_status"] in ("EARLY_OUT", "ON_TIME_OUT", "LATE_OUT")


def test_invalid_qr_token(client, teacher_headers):
    """Test 12: Invalid QR token returns 400 qr_invalid."""
    response = client.post('/api/attendance/scan', json={"token": "InvalidRandomToken123"}, headers=teacher_headers)
    assert response.status_code == 400
    assert response.get_json()["error"] == "qr_invalid"


def test_expired_qr_token(client, teacher_headers, admin_headers):
    """Test 13: Expired QR token returns 400 qr_expired."""
    qr_res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=admin_headers).get_json()
    raw_token = qr_res["token"]

    token_h = hash_token(raw_token)
    
    with client.application.app_context():
        db = get_supabase_client()
        expired_time = (datetime.now(timezone.utc) - timedelta(seconds=120)).isoformat()
        db.table("qr_sessions").update({"expires_at": expired_time}).eq("token_hash", token_h).execute()

    response = client.post('/api/attendance/scan', json={"token": raw_token}, headers=teacher_headers)
    assert response.status_code == 400
    assert response.get_json()["error"] == "qr_expired"


def test_inactive_qr_session(client, teacher_headers, admin_headers):
    """Test 14: Inactive QR session returns 400 qr_invalid."""
    qr_res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=admin_headers).get_json()
    raw_token = qr_res["token"]

    token_h = hash_token(raw_token)
    with client.application.app_context():
        db = get_supabase_client()
        db.table("qr_sessions").update({"is_active": False}).eq("token_hash", token_h).execute()

    response = client.post('/api/attendance/scan', json={"token": raw_token}, headers=teacher_headers)
    assert response.status_code == 400
    assert response.get_json()["error"] == "qr_invalid"


# --- 16-20: IN Scan Behavior & Duplicate Protection ---

def test_duplicate_in_scan_rejected(client, teacher_headers, admin_headers):
    """Tests 19 & 20: Duplicate IN scan returns 409 already_checked_in and does not overwrite in_time."""
    qr_in1 = client.post('/api/qr/generate', json={"mode": "IN"}, headers=admin_headers).get_json()
    res1 = client.post('/api/attendance/scan', json={"token": qr_in1["token"]}, headers=teacher_headers).get_json()
    original_in_time = res1["attendance"]["in_time"]

    qr_in2 = client.post('/api/qr/generate', json={"mode": "IN"}, headers=admin_headers).get_json()
    res2 = client.post('/api/attendance/scan', json={"token": qr_in2["token"]}, headers=teacher_headers)

    assert res2.status_code == 409
    assert res2.get_json()["error"] == "already_checked_in"

    with client.application.app_context():
        db = get_supabase_client()
        res = db.table("attendance").select("*").eq("teacher_id", TEACHER_ID).execute()
        record = res.data[0]
        assert record["in_time"] == original_in_time


# --- 21-26: OUT Scan Behavior & Duplicate Protection ---

def test_out_before_in_rejected(client, teacher_headers, admin_headers):
    """Test 24: OUT scan before IN returns 409 check_in_required."""
    qr_out = client.post('/api/qr/generate', json={"mode": "OUT"}, headers=admin_headers).get_json()
    response = client.post('/api/attendance/scan', json={"token": qr_out["token"]}, headers=teacher_headers)
    assert response.status_code == 409
    assert response.get_json()["error"] == "check_in_required"


def test_duplicate_out_scan_rejected(client, teacher_headers, admin_headers):
    """Tests 25 & 26: Duplicate OUT scan returns 409 already_checked_out and does not overwrite out_time."""
    qr_in = client.post('/api/qr/generate', json={"mode": "IN"}, headers=admin_headers).get_json()
    client.post('/api/attendance/scan', json={"token": qr_in["token"]}, headers=teacher_headers)

    qr_out1 = client.post('/api/qr/generate', json={"mode": "OUT"}, headers=admin_headers).get_json()
    res1 = client.post('/api/attendance/scan', json={"token": qr_out1["token"]}, headers=teacher_headers).get_json()
    original_out_time = res1["attendance"]["out_time"]

    qr_out2 = client.post('/api/qr/generate', json={"mode": "OUT"}, headers=admin_headers).get_json()
    res2 = client.post('/api/attendance/scan', json={"token": qr_out2["token"]}, headers=teacher_headers)

    assert res2.status_code == 409
    assert res2.get_json()["error"] == "already_checked_out"

    with client.application.app_context():
        db = get_supabase_client()
        res = db.table("attendance").select("*").eq("teacher_id", TEACHER_ID).execute()
        record = res.data[0]
        assert record["out_time"] == original_out_time

# --- 27-32: Security & Parameter Injection Prevention ---

def test_client_cannot_inject_parameters(client, teacher_headers, admin_headers):
    """Tests 27-32: Client payload injections are ignored."""
    qr_in = client.post('/api/qr/generate', json={"mode": "IN"}, headers=admin_headers).get_json()

    malicious_payload = {
        "token": qr_in["token"],
        "teacher_id": "00000000-0000-0000-0000-000000000000",
        "attendance_date": "1999-01-01",
        "mode": "OUT"
    }

    response = client.post('/api/attendance/scan', json=malicious_payload, headers=teacher_headers)
    assert response.status_code == 200

    with client.application.app_context():
        db = get_supabase_client()
        res = db.table("attendance").select("*").eq("teacher_id", TEACHER_ID).execute()
        record = res.data[0]
        
        assert record["teacher_id"] == TEACHER_ID
        assert record["attendance_date"] != "1999-01-01"
        assert record["in_time"] is not None
        assert record["out_time"] is None

        rec_str = str(record)
        assert qr_in["token"] not in rec_str


# --- 33-35: Database Integrity & Attendance History ---

def test_one_attendance_record_per_teacher_per_day(client, teacher_headers, admin_headers):
    """Tests 33 & 34: One attendance record per teacher per day."""
    qr_in1 = client.post('/api/qr/generate', json={"mode": "IN"}, headers=admin_headers).get_json()
    client.post('/api/attendance/scan', json={"token": qr_in1["token"]}, headers=teacher_headers)

    with client.application.app_context():
        db = get_supabase_client()
        res1 = db.table("attendance").select("*").eq("teacher_id", TEACHER_ID).execute()
        assert len(res1.data) == 1

    qr_in2 = client.post('/api/qr/generate', json={"mode": "IN"}, headers=admin_headers).get_json()
    client.post('/api/attendance/scan', json={"token": qr_in2["token"]}, headers=teacher_headers)

    with client.application.app_context():
        db = get_supabase_client()
        res2 = db.table("attendance").select("*").eq("teacher_id", TEACHER_ID).execute()
        assert len(res2.data) == 1


def test_get_attendance_history_endpoint(client, teacher_headers, admin_headers):
    """Test attendance history endpoint GET /api/attendance/history."""
    # Step 1: Scan IN
    qr_in = client.post('/api/qr/generate', json={"mode": "IN"}, headers=admin_headers).get_json()
    client.post('/api/attendance/scan', json={"token": qr_in["token"]}, headers=teacher_headers)

    # Step 2: Query history
    res = client.get('/api/attendance/history?page=1&limit=10', headers=teacher_headers)
    assert res.status_code == 200

    data = res.get_json()
    assert data["status"] == "success"
    assert "history" in data
    assert len(data["history"]) == 1
    assert data["pagination"]["total"] == 1
    assert data["history"][0]["in_status"] in ("EARLY_IN", "ON_TIME", "LATE_IN")
