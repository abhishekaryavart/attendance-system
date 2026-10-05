import os
import time
import pytest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch
from app import create_app
from config import TestingConfig
from utils.security import generate_jwt_token, hash_token
from services.qr_service import (
    generate_qr_session,
    get_current_qr_session,
    validate_qr_token,
    reset_mock_qr_sessions,
    _mock_qr_sessions
)
from services.supabase_service import reset_supabase_client

SCHOOL_A_ID = "a0000000-0000-0000-0000-000000001001"


@pytest.fixture
def client():
    """Create test client fixture."""
    reset_supabase_client()
    reset_mock_qr_sessions()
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
            user_type="ADMIN",
            school_id=SCHOOL_A_ID
        )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def teacher_headers(client):
    """Fixture providing headers for an authenticated Teacher."""
    with client.application.app_context():
        token = generate_jwt_token(
            user_id="22222222-2222-2222-2222-222222222222",
            role="teacher",
            user_type="TEACHER",
            school_id=SCHOOL_A_ID
        )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def qr_staff_headers(client):
    """Fixture providing headers for an authenticated QR_STAFF."""
    with client.application.app_context():
        token = generate_jwt_token(
            user_id="33333333-3333-3333-3333-333333333333",
            role="qr_staff",
            user_type="ADMIN",
            school_id=SCHOOL_A_ID
        )
    return {"Authorization": f"Bearer {token}"}


# --- A & B: Admin/Staff Can Generate IN / OUT QR ---

def test_admin_generate_in_qr(client, admin_headers):
    """Test A: Admin can generate IN QR session."""
    response = client.post('/api/qr/generate', json={"mode": "IN"}, headers=admin_headers)
    assert response.status_code == 200
    json_data = response.get_json()
    assert json_data["mode"] == "IN"
    assert "token" in json_data
    assert json_data["expires_in"] == 60
    assert "session_id" in json_data

    # S: Confirm secrets/passwords are NOT in response
    resp_str = str(json_data)
    assert "password_hash" not in resp_str
    assert "service_role" not in resp_str.lower()


def test_admin_generate_out_qr(client, admin_headers):
    """Test B: Admin can generate OUT QR session."""
    response = client.post('/api/qr/generate', json={"mode": "OUT"}, headers=admin_headers)
    assert response.status_code == 200
    json_data = response.get_json()
    assert json_data["mode"] == "OUT"
    assert "token" in json_data
    assert json_data["expires_in"] == 60


# --- A2 & B2: QR Staff Can Generate IN / OUT QR ---

def test_qr_staff_generate_in_qr(client, qr_staff_headers):
    """Test A2: QR Staff can generate IN QR session."""
    response = client.post('/api/qr/generate', json={"mode": "IN"}, headers=qr_staff_headers)
    assert response.status_code == 200
    json_data = response.get_json()
    assert json_data["mode"] == "IN"
    assert "token" in json_data


def test_qr_staff_generate_out_qr(client, qr_staff_headers):
    """Test B2: QR Staff can generate OUT QR session."""
    response = client.post('/api/qr/generate', json={"mode": "OUT"}, headers=qr_staff_headers)
    assert response.status_code == 200
    json_data = response.get_json()
    assert json_data["mode"] == "OUT"
    assert "token" in json_data


# --- C & D: Authorization Enforcement ---

def test_teacher_cannot_generate_qr(client, teacher_headers):
    """Test C: Teacher cannot generate QR session (403 Forbidden)."""
    response = client.post('/api/qr/generate', json={"mode": "IN"}, headers=teacher_headers)
    assert response.status_code == 403
    json_data = response.get_json()
    assert json_data["error"] == "forbidden"


def test_unauthenticated_user_cannot_generate_qr(client):
    """Test D: Unauthenticated user cannot generate QR (401 Unauthorized)."""
    response = client.post('/api/qr/generate', json={"mode": "IN"})
    assert response.status_code == 401


# --- E & F: Input Validation ---

def test_invalid_mode_rejected(client, admin_headers):
    """Test E: Invalid mode rejected with 400 Bad Request."""
    response = client.post('/api/qr/generate', json={"mode": "INVALID"}, headers=admin_headers)
    assert response.status_code == 400
    json_data = response.get_json()
    assert json_data["error"] == "invalid_mode"


def test_missing_mode_rejected(client, admin_headers):
    """Test F: Missing mode rejected with 400 Bad Request."""
    response = client.post('/api/qr/generate', json={}, headers=admin_headers)
    assert response.status_code == 400
    json_data = response.get_json()
    assert json_data["error"] == "invalid_mode"


# --- G, H, I: Cryptographic Token Hashing & Randomness ---

def test_token_randomness_and_hashing(client, admin_headers):
    """Tests G, H, I: Tokens are random, raw tokens not stored in DB, SHA-256 hash stored."""
    res1 = client.post('/api/qr/generate', json={"mode": "IN"}, headers=admin_headers).get_json()
    res2 = client.post('/api/qr/generate', json={"mode": "IN"}, headers=admin_headers).get_json()

    raw_token1 = res1["token"]
    raw_token2 = res2["token"]

    # G: Tokens must be distinct
    assert raw_token1 != raw_token2

    # H & I: Verify stored session contains hash, not raw token
    expected_hash1 = hash_token(raw_token1)
    matching_sessions = [s for s in _mock_qr_sessions if s['token_hash'] == expected_hash1]
    assert len(matching_sessions) == 1

    stored_session = matching_sessions[0]
    assert stored_session["token_hash"] == expected_hash1
    assert raw_token1 not in str(stored_session)


# --- J, K, L: Expiration & Validation ---

def test_qr_expiration_and_validation(client, admin_headers):
    """Tests J, K, L: 60s expiration, expired and inactive tokens rejected."""
    res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=admin_headers).get_json()
    raw_token = res["token"]

    # J: Expiration is approx 60 seconds
    assert res["expires_in"] == 60

    # Valid token initially
    with client.application.app_context():
        is_valid, error, session = validate_qr_token(raw_token, expected_mode="IN", expected_school_id=SCHOOL_A_ID)
        assert is_valid is True
        assert error == "valid"

    # K: Expired token test (artificially set expires_at in past)
    expected_hash = hash_token(raw_token)
    for s in _mock_qr_sessions:
        if s['token_hash'] == expected_hash:
            s['expires_at'] = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()

    with client.application.app_context():
        is_valid, error, session = validate_qr_token(raw_token, expected_mode="IN", expected_school_id=SCHOOL_A_ID)
        assert is_valid is False
        assert error == "expired_token"

    # L: Inactive session test
    for s in _mock_qr_sessions:
        if s['token_hash'] == expected_hash:
            s['expires_at'] = (datetime.now(timezone.utc) + timedelta(seconds=60)).isoformat()
            s['is_active'] = False

    with client.application.app_context():
        is_valid, error, session = validate_qr_token(raw_token, expected_mode="IN", expected_school_id=SCHOOL_A_ID)
        assert is_valid is False
        assert error == "inactive_session"


# --- M, N, O: Single Active Session Per Mode ---

def test_session_deactivation_rules(client, admin_headers):
    """Tests M, N, O: Generation deactivates previous session per mode independently."""
    # Generate IN session 1
    res_in1 = client.post('/api/qr/generate', json={"mode": "IN"}, headers=admin_headers).get_json()
    # Generate OUT session 1
    res_out1 = client.post('/api/qr/generate', json={"mode": "OUT"}, headers=admin_headers).get_json()

    # O: Generating OUT does not deactivate IN
    with client.application.app_context():
        is_valid_in1, _, _ = validate_qr_token(res_in1["token"], expected_mode="IN", expected_school_id=SCHOOL_A_ID)
        is_valid_out1, _, _ = validate_qr_token(res_out1["token"], expected_mode="OUT", expected_school_id=SCHOOL_A_ID)
        assert is_valid_in1 is True
        assert is_valid_out1 is True

    # M: Generating IN session 2 deactivates IN session 1
    res_in2 = client.post('/api/qr/generate', json={"mode": "IN"}, headers=admin_headers).get_json()
    with client.application.app_context():
        is_valid_in1, err_in1, _ = validate_qr_token(res_in1["token"], expected_mode="IN", expected_school_id=SCHOOL_A_ID)
        is_valid_in2, _, _ = validate_qr_token(res_in2["token"], expected_mode="IN", expected_school_id=SCHOOL_A_ID)
        is_valid_out1, _, _ = validate_qr_token(res_out1["token"], expected_mode="OUT", expected_school_id=SCHOOL_A_ID)

        assert is_valid_in1 is False
        assert err_in1 == "inactive_session"
        assert is_valid_in2 is True
        assert is_valid_out1 is True  # OUT remains active!

    # N: Generating OUT session 2 deactivates OUT session 1
    res_out2 = client.post('/api/qr/generate', json={"mode": "OUT"}, headers=admin_headers).get_json()
    with client.application.app_context():
        is_valid_out1, err_out1, _ = validate_qr_token(res_out1["token"], expected_mode="OUT", expected_school_id=SCHOOL_A_ID)
        is_valid_out2, _, _ = validate_qr_token(res_out2["token"], expected_mode="OUT", expected_school_id=SCHOOL_A_ID)

        assert is_valid_out1 is False
        assert err_out1 == "inactive_session"
        assert is_valid_out2 is True


# --- P & Q: GET Current QR Endpoint ---

def test_get_current_qr_endpoint(client, admin_headers, teacher_headers):
    """Tests P & Q: Admin can access current QR; Teacher cannot."""
    # Generate IN session
    client.post('/api/qr/generate', json={"mode": "IN"}, headers=admin_headers)

    # P: Admin can read current QR session
    res_admin = client.get('/api/qr/current?mode=IN', headers=admin_headers)
    assert res_admin.status_code == 200
    json_data = res_admin.get_json()
    assert json_data["active"] is True
    assert json_data["mode"] == "IN"
    assert "token_hash" not in str(json_data)
    assert "token" not in json_data

    # Q: Teacher receives 403 Forbidden
    res_teacher = client.get('/api/qr/current?mode=IN', headers=teacher_headers)
    assert res_teacher.status_code == 403
