import pytest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from app import create_app
from config import TestingConfig
from utils.security import generate_jwt_token, hash_token
from services.qr_service import (
    generate_qr_session,
    reset_mock_qr_sessions,
    _mock_qr_sessions
)
from services.attendance_service import (
    reset_mock_attendance_records,
    _mock_attendance_records
)
from services.auth_service import (
    _mock_schools,
    _mock_teachers,
    _mock_admin_users,
    reset_mock_teachers
)
from services.supabase_service import reset_supabase_client

SCHOOL_A_ID = "a0000000-0000-0000-0000-000000001001"
SCHOOL_B_ID = "b0000000-0000-0000-0000-000000002002"

OPERATOR_A_ID = "11111111-1111-1111-1111-333333333333"
OPERATOR_B_ID = "11111111-1111-1111-1111-444444444444"

TEACHER_A_ID = "22222222-2222-2222-2222-222222222222"
TEACHER_B_ID = "22222222-2222-2222-2222-444444444444"


@pytest.fixture
def client():
    """Create test client fixture with multi-tenant mock schools and users."""
    reset_supabase_client()
    reset_mock_qr_sessions()
    reset_mock_attendance_records()
    reset_mock_teachers()

    # Set up School A in mock store
    for s in _mock_schools:
        if s.get('id') == SCHOOL_A_ID:
            s['status'] = 'ACTIVE'

    # Add School B to mock store if not present
    if not any(s.get('id') == SCHOOL_B_ID for s in _mock_schools):
        _mock_schools.append({
            "id": SCHOOL_B_ID,
            "school_code": "MPS-2002",
            "school_name": "Modern Public School",
            "status": "ACTIVE"
        })
    else:
        for s in _mock_schools:
            if s.get('id') == SCHOOL_B_ID:
                s['status'] = 'ACTIVE'

    # Add Operator B to mock store if not present
    if not any(a.get('id') == OPERATOR_B_ID for a in _mock_admin_users):
        _mock_admin_users.append({
            "id": OPERATOR_B_ID,
            "school_id": SCHOOL_B_ID,
            "username": "qr_operator_b",
            "role": "QR_OPERATOR",
            "status": "active"
        })

    # Add Teacher B to mock store if not present
    if not any(t.get('id') == TEACHER_B_ID for t in _mock_teachers):
        _mock_teachers.append({
            "id": TEACHER_B_ID,
            "school_id": SCHOOL_B_ID,
            "teacher_code": "TCH-B001",
            "name": "Teacher B",
            "status": "active"
        })

    app = create_app(config_object=TestingConfig)
    with app.test_client() as client:
        yield client


def get_headers(client, user_id, role, user_type, school_id):
    """Helper to generate JWT header for a user."""
    with client.application.app_context():
        token = generate_jwt_token(
            user_id=user_id,
            role=role,
            user_type=user_type,
            school_id=school_id
        )
    return {"Authorization": f"Bearer {token}"}


# 1. Same-school QR success
def test_same_school_qr_success(client):
    headers_op_a = get_headers(client, OPERATOR_A_ID, "QR_OPERATOR", "ADMIN", SCHOOL_A_ID)
    headers_tch_a = get_headers(client, TEACHER_A_ID, "TEACHER", "TEACHER", SCHOOL_A_ID)

    qr_res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=headers_op_a).get_json()
    token = qr_res["token"]

    scan_res = client.post('/api/attendance/scan', json={"token": token}, headers=headers_tch_a)
    assert scan_res.status_code == 200
    assert scan_res.get_json()["status"] == "success"


# 2. Cross-school QR rejection
def test_cross_school_qr_rejection(client):
    headers_op_a = get_headers(client, OPERATOR_A_ID, "QR_OPERATOR", "ADMIN", SCHOOL_A_ID)
    headers_tch_b = get_headers(client, TEACHER_B_ID, "TEACHER", "TEACHER", SCHOOL_B_ID)

    qr_res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=headers_op_a).get_json()
    token = qr_res["token"]

    scan_res = client.post('/api/attendance/scan', json={"token": token}, headers=headers_tch_b)
    assert scan_res.status_code == 403
    assert len(_mock_attendance_records) == 0


# 3. Teacher school mismatch
def test_teacher_school_mismatch(client):
    headers_op_b = get_headers(client, OPERATOR_B_ID, "QR_OPERATOR", "ADMIN", SCHOOL_B_ID)
    headers_tch_a = get_headers(client, TEACHER_A_ID, "TEACHER", "TEACHER", SCHOOL_A_ID)

    qr_res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=headers_op_b).get_json()
    token = qr_res["token"]

    scan_res = client.post('/api/attendance/scan', json={"token": token}, headers=headers_tch_a)
    assert scan_res.status_code == 403


# 4. School ID injection rejection
def test_school_id_injection_rejection(client):
    headers_op_a = get_headers(client, OPERATOR_A_ID, "QR_OPERATOR", "ADMIN", SCHOOL_A_ID)
    headers_tch_a = get_headers(client, TEACHER_A_ID, "TEACHER", "TEACHER", SCHOOL_A_ID)

    qr_res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=headers_op_a).get_json()
    token = qr_res["token"]

    # Teacher A attempts to pass School B school_id in body
    scan_res = client.post('/api/attendance/scan', json={"token": token, "school_id": SCHOOL_B_ID}, headers=headers_tch_a)
    assert scan_res.status_code == 403


# 5. Teacher ID injection rejection
def test_teacher_id_injection_rejection(client):
    headers_op_a = get_headers(client, OPERATOR_A_ID, "QR_OPERATOR", "ADMIN", SCHOOL_A_ID)
    headers_tch_a = get_headers(client, TEACHER_A_ID, "TEACHER", "TEACHER", SCHOOL_A_ID)

    qr_res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=headers_op_a).get_json()
    token = qr_res["token"]

    # Teacher A attempts to specify Teacher B teacher_id in body
    scan_res = client.post('/api/attendance/scan', json={"token": token, "teacher_id": TEACHER_B_ID}, headers=headers_tch_a)
    assert scan_res.status_code == 200
    # Verified attendance is assigned to Teacher A, not Teacher B
    assert _mock_attendance_records[0]["teacher_id"] == TEACHER_A_ID


# 6. QR operator school injection rejection
def test_qr_operator_school_injection_rejection(client):
    headers_op_a = get_headers(client, OPERATOR_A_ID, "QR_OPERATOR", "ADMIN", SCHOOL_A_ID)

    # Operator A attempts to generate QR for School B
    res = client.post('/api/qr/generate', json={"mode": "IN", "school_id": SCHOOL_B_ID}, headers=headers_op_a)
    assert res.status_code == 403


# 7. Inactive school scan rejection
def test_inactive_school_scan_rejection(client):
    headers_op_a = get_headers(client, OPERATOR_A_ID, "QR_OPERATOR", "ADMIN", SCHOOL_A_ID)
    headers_tch_a = get_headers(client, TEACHER_A_ID, "TEACHER", "TEACHER", SCHOOL_A_ID)

    qr_res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=headers_op_a).get_json()
    token = qr_res["token"]

    # Deactivate School A
    for s in _mock_schools:
        if s.get('id') == SCHOOL_A_ID:
            s['status'] = 'INACTIVE'

    scan_res = client.post('/api/attendance/scan', json={"token": token}, headers=headers_tch_a)
    assert scan_res.status_code == 403
    assert scan_res.get_json()["error"] == "school_inactive"


# 8. Inactive school QR generation rejection
def test_inactive_school_qr_generation_rejection(client):
    headers_op_a = get_headers(client, OPERATOR_A_ID, "QR_OPERATOR", "ADMIN", SCHOOL_A_ID)

    # Deactivate School A
    for s in _mock_schools:
        if s.get('id') == SCHOOL_A_ID:
            s['status'] = 'INACTIVE'

    res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=headers_op_a)
    assert res.status_code == 403
    assert res.get_json()["error"] == "school_inactive"


# 9. Reactivation success
def test_reactivation_success(client):
    headers_op_a = get_headers(client, OPERATOR_A_ID, "QR_OPERATOR", "ADMIN", SCHOOL_A_ID)
    headers_tch_a = get_headers(client, TEACHER_A_ID, "TEACHER", "TEACHER", SCHOOL_A_ID)

    # Deactivate
    for s in _mock_schools:
        if s.get('id') == SCHOOL_A_ID:
            s['status'] = 'INACTIVE'

    assert client.post('/api/qr/generate', json={"mode": "IN"}, headers=headers_op_a).status_code == 403

    # Reactivate
    for s in _mock_schools:
        if s.get('id') == SCHOOL_A_ID:
            s['status'] = 'ACTIVE'

    qr_res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=headers_op_a).get_json()
    scan_res = client.post('/api/attendance/scan', json={"token": qr_res["token"]}, headers=headers_tch_a)
    assert scan_res.status_code == 200


# 10. IN/OUT mode validation
def test_in_out_mode_validation(client):
    headers_op_a = get_headers(client, OPERATOR_A_ID, "QR_OPERATOR", "ADMIN", SCHOOL_A_ID)
    headers_tch_a = get_headers(client, TEACHER_A_ID, "TEACHER", "TEACHER", SCHOOL_A_ID)

    qr_out = client.post('/api/qr/generate', json={"mode": "OUT"}, headers=headers_op_a).get_json()
    # Scanning OUT before IN must fail with check_in_required
    res = client.post('/api/attendance/scan', json={"token": qr_out["token"]}, headers=headers_tch_a)
    assert res.status_code == 409
    assert res.get_json()["error"] == "check_in_required"


# 11. Expired QR rejection
def test_expired_qr_rejection(client):
    headers_op_a = get_headers(client, OPERATOR_A_ID, "QR_OPERATOR", "ADMIN", SCHOOL_A_ID)
    headers_tch_a = get_headers(client, TEACHER_A_ID, "TEACHER", "TEACHER", SCHOOL_A_ID)

    qr_res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=headers_op_a).get_json()
    raw_token = qr_res["token"]

    token_h = hash_token(raw_token)
    for s in _mock_qr_sessions:
        if s['token_hash'] == token_h:
            s['expires_at'] = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()

    scan_res = client.post('/api/attendance/scan', json={"token": raw_token}, headers=headers_tch_a)
    assert scan_res.status_code == 400
    assert scan_res.get_json()["error"] == "qr_expired"


# 12. Replay protection (per teacher duplicate prevention)
def test_replay_protection(client):
    headers_op_a = get_headers(client, OPERATOR_A_ID, "QR_OPERATOR", "ADMIN", SCHOOL_A_ID)
    headers_tch_a = get_headers(client, TEACHER_A_ID, "TEACHER", "TEACHER", SCHOOL_A_ID)

    qr_res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=headers_op_a).get_json()
    token = qr_res["token"]

    # First scan succeeds
    res1 = client.post('/api/attendance/scan', json={"token": token}, headers=headers_tch_a)
    assert res1.status_code == 200

    # Second scan by same teacher fails
    res2 = client.post('/api/attendance/scan', json={"token": token}, headers=headers_tch_a)
    assert res2.status_code == 409
    assert res2.get_json()["error"] == "already_checked_in"


# 13. Duplicate attendance protection
def test_duplicate_attendance_protection(client):
    headers_op_a = get_headers(client, OPERATOR_A_ID, "QR_OPERATOR", "ADMIN", SCHOOL_A_ID)
    headers_tch_a = get_headers(client, TEACHER_A_ID, "TEACHER", "TEACHER", SCHOOL_A_ID)

    qr_in = client.post('/api/qr/generate', json={"mode": "IN"}, headers=headers_op_a).get_json()
    client.post('/api/attendance/scan', json={"token": qr_in["token"]}, headers=headers_tch_a)

    qr_out = client.post('/api/qr/generate', json={"mode": "OUT"}, headers=headers_op_a).get_json()
    client.post('/api/attendance/scan', json={"token": qr_out["token"]}, headers=headers_tch_a)

    # Attempt second check-out
    res_out2 = client.post('/api/attendance/scan', json={"token": qr_out["token"]}, headers=headers_tch_a)
    assert res_out2.status_code == 409
    assert res_out2.get_json()["error"] == "already_checked_out"


# 14. Attendance school_id correctness
def test_attendance_school_id_correctness(client):
    headers_op_a = get_headers(client, OPERATOR_A_ID, "QR_OPERATOR", "ADMIN", SCHOOL_A_ID)
    headers_tch_a = get_headers(client, TEACHER_A_ID, "TEACHER", "TEACHER", SCHOOL_A_ID)

    qr_res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=headers_op_a).get_json()
    client.post('/api/attendance/scan', json={"token": qr_res["token"]}, headers=headers_tch_a)

    assert len(_mock_attendance_records) == 1
    assert _mock_attendance_records[0]["school_id"] == SCHOOL_A_ID


# 15. QR session school_id correctness
def test_qr_session_school_id_correctness(client):
    headers_op_a = get_headers(client, OPERATOR_A_ID, "QR_OPERATOR", "ADMIN", SCHOOL_A_ID)
    qr_res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=headers_op_a).get_json()

    assert qr_res["school_id"] == SCHOOL_A_ID
    assert _mock_qr_sessions[0]["school_id"] == SCHOOL_A_ID


# 16. Active teacher + active school success
def test_active_teacher_active_school_success(client):
    headers_op_a = get_headers(client, OPERATOR_A_ID, "QR_OPERATOR", "ADMIN", SCHOOL_A_ID)
    headers_tch_a = get_headers(client, TEACHER_A_ID, "TEACHER", "TEACHER", SCHOOL_A_ID)

    qr_res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=headers_op_a).get_json()
    res = client.post('/api/attendance/scan', json={"token": qr_res["token"]}, headers=headers_tch_a)
    assert res.status_code == 200


# 17. Inactive teacher rejection
def test_inactive_teacher_rejection(client):
    headers_op_a = get_headers(client, OPERATOR_A_ID, "QR_OPERATOR", "ADMIN", SCHOOL_A_ID)
    headers_tch_a = get_headers(client, TEACHER_A_ID, "TEACHER", "TEACHER", SCHOOL_A_ID)

    qr_res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=headers_op_a).get_json()

    for t in _mock_teachers:
        if t.get('id') == TEACHER_A_ID:
            t['status'] = 'inactive'

    scan_res = client.post('/api/attendance/scan', json={"token": qr_res["token"]}, headers=headers_tch_a)
    assert scan_res.status_code == 401
    assert scan_res.get_json()["error"] == "account_inactive"


# 18. Existing JWT cannot bypass school deactivation
def test_existing_jwt_cannot_bypass_school_deactivation(client):
    # Teacher A gets valid JWT while school is ACTIVE
    headers_tch_a = get_headers(client, TEACHER_A_ID, "TEACHER", "TEACHER", SCHOOL_A_ID)
    headers_op_a = get_headers(client, OPERATOR_A_ID, "QR_OPERATOR", "ADMIN", SCHOOL_A_ID)

    qr_res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=headers_op_a).get_json()
    token = qr_res["token"]

    # Deactivate School A
    for s in _mock_schools:
        if s.get('id') == SCHOOL_A_ID:
            s['status'] = 'INACTIVE'

    # Existing valid JWT attempt must fail
    res = client.post('/api/attendance/scan', json={"token": token}, headers=headers_tch_a)
    assert res.status_code == 403
    assert res.get_json()["error"] == "school_inactive"


# 19. Cross-school attendance cannot be created
def test_cross_school_attendance_cannot_be_created(client):
    headers_op_a = get_headers(client, OPERATOR_A_ID, "QR_OPERATOR", "ADMIN", SCHOOL_A_ID)
    headers_tch_b = get_headers(client, TEACHER_B_ID, "TEACHER", "TEACHER", SCHOOL_B_ID)

    qr_res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=headers_op_a).get_json()

    res = client.post('/api/attendance/scan', json={"token": qr_res["token"]}, headers=headers_tch_b)
    assert res.status_code == 403
    assert len(_mock_attendance_records) == 0


# 20. Full cross-school isolation matrix test
def test_full_cross_school_isolation_matrix(client):
    headers_op_a = get_headers(client, OPERATOR_A_ID, "QR_OPERATOR", "ADMIN", SCHOOL_A_ID)
    headers_op_b = get_headers(client, OPERATOR_B_ID, "QR_OPERATOR", "ADMIN", SCHOOL_B_ID)
    headers_tch_a = get_headers(client, TEACHER_A_ID, "TEACHER", "TEACHER", SCHOOL_A_ID)
    headers_tch_b = get_headers(client, TEACHER_B_ID, "TEACHER", "TEACHER", SCHOOL_B_ID)

    # 1. Operator A generates School A QR
    qr_a = client.post('/api/qr/generate', json={"mode": "IN"}, headers=headers_op_a).get_json()["token"]

    # 2. Operator B generates School B QR
    qr_b = client.post('/api/qr/generate', json={"mode": "IN"}, headers=headers_op_b).get_json()["token"]

    # 3. Teacher A scans School A QR -> SUCCESS
    res1 = client.post('/api/attendance/scan', json={"token": qr_a}, headers=headers_tch_a)
    assert res1.status_code == 200

    # 4. Teacher B scans School A QR -> REJECTED (403)
    res2 = client.post('/api/attendance/scan', json={"token": qr_a}, headers=headers_tch_b)
    assert res2.status_code == 403

    # 5. Teacher B scans School B QR -> SUCCESS
    res3 = client.post('/api/attendance/scan', json={"token": qr_b}, headers=headers_tch_b)
    assert res3.status_code == 200

    # 6. Teacher A scans School B QR -> REJECTED (403)
    res4 = client.post('/api/attendance/scan', json={"token": qr_b}, headers=headers_tch_a)
    assert res4.status_code == 403
