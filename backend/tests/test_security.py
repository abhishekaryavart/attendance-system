import os
import pytest
import jwt
from unittest.mock import patch, MagicMock
from app import create_app
from config import TestingConfig
from utils.security import generate_jwt_token, hash_password, get_secret_key
from services.auth_service import reset_mock_teachers, _mock_teachers
from services.attendance_service import reset_mock_attendance_records, _mock_attendance_records
from services.qr_service import reset_mock_qr_sessions, _mock_qr_sessions, generate_qr_session
from services.supabase_service import reset_supabase_client


@pytest.fixture
def client():
    """Fixture providing clean app test client."""
    reset_supabase_client()
    reset_mock_teachers()
    reset_mock_attendance_records()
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
            user_type="ADMIN"
        )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def teacher_headers(client):
    """Fixture providing headers for an active Teacher."""
    with client.application.app_context():
        token = generate_jwt_token(
            user_id="22222222-2222-2222-2222-222222222222",
            role="teacher",
            user_type="TEACHER"
        )
    return {"Authorization": f"Bearer {token}"}


# 1. Missing JWT Header
def test_missing_jwt_header_returns_401(client):
    response = client.get('/api/teachers')
    assert response.status_code == 401
    assert response.get_json()["error"] == "authentication_required"


# 2. Expired JWT Token
def test_expired_jwt_token_returns_401(client):
    with client.application.app_context():
        expired_token = generate_jwt_token(
            user_id="22222222-2222-2222-2222-222222222222",
            role="teacher",
            user_type="TEACHER",
            expires_in_hours=-1
        )

    response = client.get('/api/auth/me', headers={"Authorization": f"Bearer {expired_token}"})
    assert response.status_code == 401
    assert response.get_json()["error"] == "invalid_or_expired_token"


# 3. Malformed JWT Token
def test_malformed_jwt_token_returns_401(client):
    response = client.get('/api/auth/me', headers={"Authorization": "Bearer not-a-valid-jwt-token"})
    assert response.status_code == 401
    assert response.get_json()["error"] == "invalid_or_expired_token"


# 4. Forged JWT Signature
def test_forged_jwt_signature_returns_401(client):
    with client.application.app_context():
        forged_token = jwt.encode(
            {"sub": "22222222-2222-2222-2222-222222222222", "role": "admin", "user_type": "ADMIN"},
            "wrong-secret-key",
            algorithm="HS256"
        )

    response = client.get('/api/teachers', headers={"Authorization": f"Bearer {forged_token}"})
    assert response.status_code == 401
    assert response.get_json()["error"] == "invalid_or_expired_token"


# 5. Wrong JWT Algorithm (e.g. 'none')
def test_wrong_jwt_algorithm_rejected(client):
    with client.application.app_context():
        # Unsigned/none algorithm token
        token = jwt.encode(
            {"sub": "11111111-1111-1111-1111-111111111111", "role": "admin", "user_type": "ADMIN"},
            key="",
            algorithm="none"
        )

    response = client.get('/api/teachers', headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


# 6. Missing Claims in JWT Token
def test_missing_jwt_required_claims_rejected(client):
    with client.application.app_context():
        secret = get_secret_key()
        incomplete_token = jwt.encode({"user_id": "22222222-2222-2222-2222-222222222222"}, secret, algorithm="HS256")

    response = client.get('/api/teachers', headers={"Authorization": f"Bearer {incomplete_token}"})
    assert response.status_code == 401


# 7. Teacher -> Admin Forbidden (403)
def test_teacher_accessing_admin_endpoint_forbidden(client, teacher_headers):
    response = client.get('/api/teachers', headers=teacher_headers)
    assert response.status_code == 403
    assert response.get_json()["error"] == "forbidden"


# 8. Admin -> Admin Success (200)
def test_admin_accessing_admin_endpoint_success(client, admin_headers):
    response = client.get('/api/teachers', headers=admin_headers)
    assert response.status_code == 200


# 9. Expired QR Token
def test_expired_qr_token_rejected(client, teacher_headers, admin_headers):
    # Generate QR session
    gen_res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=admin_headers)
    token = gen_res.get_json()["token"]

    # Manually expire QR session in mock store
    _mock_qr_sessions[0]['expires_at'] = "2020-01-01T00:00:00+00:00"

    scan_res = client.post('/api/attendance/scan', json={"token": token}, headers=teacher_headers)
    assert scan_res.status_code == 400
    assert scan_res.get_json()["error"] == "qr_expired"


# 10. Invalid QR Token
def test_invalid_qr_token_rejected(client, teacher_headers):
    response = client.post('/api/attendance/scan', json={"token": "invalid-qr-token-123"}, headers=teacher_headers)
    assert response.status_code == 400
    assert response.get_json()["error"] == "qr_invalid"


# 11. QR Replay Protection
def test_qr_replay_rejected(client, teacher_headers, admin_headers):
    # Generate IN QR
    gen_res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=admin_headers)
    token = gen_res.get_json()["token"]

    # First scan succeeds
    scan1 = client.post('/api/attendance/scan', json={"token": token}, headers=teacher_headers)
    assert scan1.status_code == 200

    # Second scan (replay) returns 409 conflict
    scan2 = client.post('/api/attendance/scan', json={"token": token}, headers=teacher_headers)
    assert scan2.status_code == 409
    assert scan2.get_json()["error"] == "already_checked_in"


# 12. QR Mode Mismatch (OUT scan without check-in)
def test_qr_mode_mismatch_rejected(client, teacher_headers, admin_headers):
    gen_res = client.post('/api/qr/generate', json={"mode": "OUT"}, headers=admin_headers)
    token = gen_res.get_json()["token"]

    # Scanning OUT without previous check-in returns 409
    scan_res = client.post('/api/attendance/scan', json={"token": token}, headers=teacher_headers)
    assert scan_res.status_code == 409
    assert scan_res.get_json()["error"] == "check_in_required"


# 13. Attendance Payload Tampering (Malicious Client Parameter Injection)
def test_attendance_payload_tampering_ignored(client, teacher_headers, admin_headers):
    gen_res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=admin_headers)
    token = gen_res.get_json()["token"]

    # Attempt parameter injection in scan request
    malicious_payload = {
        "token": token,
        "teacher_id": "33333333-3333-3333-3333-333333333333",  # Malicious attempt to mark another teacher
        "attendance_date": "2020-01-01",
        "in_status": "EARLY_IN"
    }

    scan_res = client.post('/api/attendance/scan', json=malicious_payload, headers=teacher_headers)
    assert scan_res.status_code == 200

    # Verify attendance was recorded strictly for the authenticated teacher from JWT (22222222-2222-2222-2222-222222222222)
    assert len(_mock_attendance_records) == 1
    assert _mock_attendance_records[0]["teacher_id"] == "22222222-2222-2222-2222-222222222222"


# 14. Duplicate Attendance IN Rejected
def test_duplicate_attendance_in_rejected(client, teacher_headers, admin_headers):
    # First IN scan
    gen1 = client.post('/api/qr/generate', json={"mode": "IN"}, headers=admin_headers)
    t1 = gen1.get_json()["token"]
    client.post('/api/attendance/scan', json={"token": t1}, headers=teacher_headers)

    # Second IN scan with new QR token
    gen2 = client.post('/api/qr/generate', json={"mode": "IN"}, headers=admin_headers)
    t2 = gen2.get_json()["token"]
    res2 = client.post('/api/attendance/scan', json={"token": t2}, headers=teacher_headers)

    assert res2.status_code == 409
    assert res2.get_json()["error"] == "already_checked_in"


# 15. Invalid UUID Format Handled
def test_invalid_uuid_format_handled(client, admin_headers):
    response = client.get('/api/teachers/not-a-valid-uuid', headers=admin_headers)
    assert response.status_code == 404
    assert response.get_json()["error"] == "not_found"


# 16. Invalid Date Format Handled
def test_invalid_date_format_handled(client, admin_headers):
    response = client.get('/api/reports/daily?date=2026-99-99', headers=admin_headers)
    assert response.status_code == 400
    assert response.get_json()["error"] == "invalid_request"


# 17. Invalid Month Format Handled
def test_invalid_month_format_handled(client, admin_headers):
    response = client.get('/api/reports/monthly?month=invalid-month', headers=admin_headers)
    assert response.status_code == 400
    assert response.get_json()["error"] == "invalid_request"


# 18. Invalid Pagination Parameters Rejected
def test_invalid_pagination_parameters_rejected(client, admin_headers):
    res1 = client.get('/api/teachers?page=0', headers=admin_headers)
    assert res1.status_code == 400

    res2 = client.get('/api/teachers?limit=999', headers=admin_headers)
    assert res2.status_code == 400


# 19. Malicious Search Input (SQL Injection String Safety)
def test_malicious_sql_search_input_safe(client, admin_headers):
    malicious_search = "'; DROP TABLE teachers; -- OR 1=1"
    response = client.get(f'/api/teachers?search={malicious_search}', headers=admin_headers)

    assert response.status_code == 200
    assert "data" in response.get_json()


# 20. Sensitive Field Leakage Check in Teacher API
def test_sensitive_field_leakage_in_teacher_response(client, admin_headers):
    response = client.get('/api/teachers', headers=admin_headers)
    assert response.status_code == 200

    res_str = str(response.get_json())
    assert "password_hash" not in res_str
    assert "password" not in res_str


# 21. Secret Leakage Check in Error Responses
def test_secret_leakage_in_error_responses(client):
    response = client.get('/api/non-existent-endpoint')
    assert response.status_code == 404

    res_str = str(response.get_json())
    assert "secret" not in res_str.lower()
    assert "traceback" not in res_str.lower()


# 22. Production Secret Validation Check
def test_production_secret_validation():
    with patch.dict(os.environ, {"FLASK_ENV": "production", "SECRET_KEY": ""}):
        with pytest.raises(RuntimeError) as exc_info:
            get_secret_key()
        assert "CRITICAL SECURITY ERROR" in str(exc_info.value)


# 23. Inactive Teacher Attendance Access Denied
def test_inactive_teacher_attendance_scan_denied(client, admin_headers):
    # Deactivate teacher in mock store
    _mock_teachers[0]['status'] = 'inactive'

    with client.application.app_context():
        token = generate_jwt_token(
            user_id="22222222-2222-2222-2222-222222222222",
            role="teacher",
            user_type="TEACHER"
        )

    gen_res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=admin_headers)
    qr_token = gen_res.get_json()["token"]

    scan_res = client.post('/api/attendance/scan', json={"token": qr_token}, headers={"Authorization": f"Bearer {token}"})
    assert scan_res.status_code == 401
    assert scan_res.get_json()["error"] == "account_inactive"


# 24. Concurrent Duplicate Attendance Protection Simulation
def test_concurrent_duplicate_attendance_protection(client, teacher_headers, admin_headers):
    gen_res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=admin_headers)
    qr_token = gen_res.get_json()["token"]

    # First request creates attendance record
    res1 = client.post('/api/attendance/scan', json={"token": qr_token}, headers=teacher_headers)
    assert res1.status_code == 200

    # Second concurrent request with same token returns 409 conflict
    res2 = client.post('/api/attendance/scan', json={"token": qr_token}, headers=teacher_headers)
    assert res2.status_code == 409
    assert res2.get_json()["error"] == "already_checked_in"
