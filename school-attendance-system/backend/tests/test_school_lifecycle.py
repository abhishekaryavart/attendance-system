import pytest
import uuid
from app import create_app
from config import TestingConfig
from utils.security import generate_jwt_token
from services.auth_service import reset_mock_teachers, _mock_teachers, _mock_schools
from services.attendance_service import reset_mock_attendance_records
from services.qr_service import reset_mock_qr_sessions
from services.supabase_service import reset_supabase_client

SCHOOL_A = "a0000000-0000-0000-0000-000000001001"


@pytest.fixture
def app():
    reset_supabase_client()
    reset_mock_teachers()
    reset_mock_attendance_records()
    reset_mock_qr_sessions()
    app = create_app(config_object=TestingConfig)
    return app


@pytest.fixture
def client(app):
    """Clean Flask test client fixture."""
    with app.test_client() as client:
        yield client


@pytest.fixture
def super_admin_headers(app):
    """JWT headers for platform SUPER_ADMIN."""
    with app.app_context():
        token = generate_jwt_token(
            user_id="11111111-1111-1111-1111-111111111111",
            role="SUPER_ADMIN",
            user_type="ADMIN",
            school_id=None
        )
        return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def teacher_admin_headers(app):
    """JWT headers for NGAS TEACHER_ADMIN."""
    with app.app_context():
        token = generate_jwt_token(
            user_id="11111111-1111-1111-1111-222222222222",
            role="TEACHER_ADMIN",
            user_type="ADMIN",
            school_id=SCHOOL_A
        )
        return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def qr_operator_headers(app):
    """JWT headers for QR_OPERATOR."""
    with app.app_context():
        token = generate_jwt_token(
            user_id="11111111-1111-1111-1111-333333333333",
            role="QR_OPERATOR",
            user_type="ADMIN",
            school_id=SCHOOL_A
        )
        return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def teacher_headers(app):
    """JWT headers for TEACHER."""
    with app.app_context():
        token = generate_jwt_token(
            user_id="22222222-2222-2222-2222-222222222222",
            role="TEACHER",
            user_type="TEACHER",
            school_id=SCHOOL_A
        )
        return {"Authorization": f"Bearer {token}"}


# --- 1. SUPER_ADMIN School Management Capabilities ---

def test_super_admin_can_list_all_schools(client, super_admin_headers):
    response = client.get('/api/schools', headers=super_admin_headers)
    assert response.status_code == 200
    json_data = response.get_json()
    assert json_data["status"] == "success"
    assert "schools" in json_data
    assert json_data["count"] >= 1


def test_super_admin_can_get_school_details(client, super_admin_headers):
    response = client.get(f'/api/schools/{SCHOOL_A}', headers=super_admin_headers)
    assert response.status_code == 200
    json_data = response.get_json()
    assert json_data["status"] == "success"
    assert json_data["school"]["id"] == SCHOOL_A
    assert json_data["school"]["school_code"] == "NGAS-1001"


def test_super_admin_get_nonexistent_school_returns_404(client, super_admin_headers):
    fake_id = str(uuid.uuid4())
    response = client.get(f'/api/schools/{fake_id}', headers=super_admin_headers)
    assert response.status_code == 404


def test_super_admin_invalid_uuid_format_returns_400(client, super_admin_headers):
    response = client.get('/api/schools/not-a-valid-uuid', headers=super_admin_headers)
    assert response.status_code == 400


# --- 2. Role Restrictions (Only SUPER_ADMIN Allowed) ---

def test_teacher_admin_cannot_list_schools(client, teacher_admin_headers):
    res = client.get('/api/schools', headers=teacher_admin_headers)
    assert res.status_code == 403


def test_teacher_admin_cannot_approve_school(client, teacher_admin_headers):
    fake_id = str(uuid.uuid4())
    res = client.post(f'/api/schools/{fake_id}/approve', headers=teacher_admin_headers)
    assert res.status_code == 403


def test_teacher_admin_cannot_reject_school(client, teacher_admin_headers):
    fake_id = str(uuid.uuid4())
    res = client.post(f'/api/schools/{fake_id}/reject', headers=teacher_admin_headers)
    assert res.status_code == 403


def test_teacher_admin_cannot_deactivate_school(client, teacher_admin_headers):
    res = client.post(f'/api/schools/{SCHOOL_A}/deactivate', headers=teacher_admin_headers)
    assert res.status_code == 403


def test_teacher_admin_cannot_reactivate_school(client, teacher_admin_headers):
    res = client.post(f'/api/schools/{SCHOOL_A}/reactivate', headers=teacher_admin_headers)
    assert res.status_code == 403


def test_qr_operator_cannot_manage_lifecycle(client, qr_operator_headers):
    res = client.post(f'/api/schools/{SCHOOL_A}/deactivate', headers=qr_operator_headers)
    assert res.status_code == 403


def test_teacher_cannot_manage_lifecycle(client, teacher_headers):
    res = client.post(f'/api/schools/{SCHOOL_A}/deactivate', headers=teacher_headers)
    assert res.status_code == 403


# --- 3. Full Lifecycle Flow: Registration -> Approval -> Deactivation -> Reactivation ---

def test_complete_school_lifecycle(client, super_admin_headers):
    # Step A: Register new school (Starts as INACTIVE)
    reg_payload = {
        "school_name": "Delhi Public School Test",
        "contact_person_name": "Principal Malhotra",
        "official_email": "info@dps-test.local",
        "official_phone": "9876543210",
        "address": "Mathura Road",
        "city": "Delhi",
        "state": "Delhi",
        "pincode": "110003",
        "admin_password": "Password123!",
        "confirm_admin_password": "Password123!"
    }

    reg_res = client.post('/api/schools/register', json=reg_payload)
    assert reg_res.status_code == 201
    school_id = reg_res.get_json()["school"]["id"]
    assert reg_res.get_json()["school"]["status"] == "INACTIVE"

    # Step B: Log in as newly registered admin -> LOGIN = ALLOWED
    login_res = client.post('/api/admin/login', json={
        "username": reg_res.get_json()["school"]["school_code"], "password": "Password123!"
    })
    assert login_res.status_code == 200
    dps_admin_token = login_res.get_json()["token"]
    dps_headers = {"Authorization": f"Bearer {dps_admin_token}"}

    # Operational API is BLOCKED while INACTIVE
    dash_res = client.get('/api/admin/dashboard-stats', headers=dps_headers)
    assert dash_res.status_code == 403
    assert dash_res.get_json()["error"] == "school_inactive"

    # Step C: SUPER_ADMIN Approves School (INACTIVE -> ACTIVE)
    appr_res = client.post(f'/api/schools/{school_id}/approve', headers=super_admin_headers)
    assert appr_res.status_code == 200
    assert appr_res.get_json()["school"]["status"] == "ACTIVE"

    # Operational API works AFTER APPROVAL!
    dash_res2 = client.get('/api/admin/dashboard-stats', headers=dps_headers)
    assert dash_res2.status_code == 200

    # Step D: Attempting to Approve an already ACTIVE school fails (409 Conflict)
    appr_again = client.post(f'/api/schools/{school_id}/approve', headers=super_admin_headers)
    assert appr_again.status_code == 409
    assert appr_again.get_json()["error"] == "conflict"

    # Step E: SUPER_ADMIN Deactivates School (ACTIVE -> DEACTIVATED)
    deact_res = client.post(f'/api/schools/{school_id}/deactivate', json={"reason": "Summer break compliance review"}, headers=super_admin_headers)
    assert deact_res.status_code == 200
    assert deact_res.get_json()["school"]["status"] == "DEACTIVATED"
    assert deact_res.get_json()["school"]["deactivation_reason"] == "Summer break compliance review"

    # Operational API IMMEDIATELY REVOKED
    dash_res3 = client.get('/api/admin/dashboard-stats', headers=dps_headers)
    assert dash_res3.status_code == 403
    assert dash_res3.get_json()["error"] == "school_inactive"

    # Step F: Attempting to Deactivate an already INACTIVE school fails (409 Conflict)
    deact_again = client.post(f'/api/schools/{school_id}/deactivate', headers=super_admin_headers)
    assert deact_again.status_code == 409

    # Step G: SUPER_ADMIN Reactivates School (DEACTIVATED -> ACTIVE)
    react_res = client.post(f'/api/schools/{school_id}/reactivate', headers=super_admin_headers)
    assert react_res.status_code == 200
    assert react_res.get_json()["school"]["status"] == "ACTIVE"
    assert react_res.get_json()["school"]["deactivation_reason"] is None

    # Operational API works AGAIN
    dash_res4 = client.get('/api/admin/dashboard-stats', headers=dps_headers)
    assert dash_res4.status_code == 200

    # Step H: Attempting to Reactivate an already ACTIVE school fails (409 Conflict)
    react_again = client.post(f'/api/schools/{school_id}/reactivate', headers=super_admin_headers)
    assert react_again.status_code == 409


# --- 4. Teacher Status Independence Verification ---

def test_teacher_statuses_remain_independent_during_school_lifecycle(client, super_admin_headers):
    # Verify mock teachers statuses
    teacher_active = None
    teacher_inactive = None
    for t in _mock_teachers:
        if t.get('status') == 'active':
            teacher_active = t
            break

    # Add an inactive teacher mock for testing
    inactive_teacher_id = str(uuid.uuid4())
    _mock_teachers.append({
        "id": inactive_teacher_id,
        "school_id": SCHOOL_A,
        "teacher_code": "TCH-INACTIVE",
        "name": "Inactive Teacher",
        "mobile": "9999999999",
        "status": "inactive"
    })

    # Deactivate NGAS School
    deact_res = client.post(f'/api/schools/{SCHOOL_A}/deactivate', headers=super_admin_headers)
    assert deact_res.status_code == 200

    # Verify teacher statuses in store were NOT modified
    active_found = False
    inactive_found = False
    for t in _mock_teachers:
        if t.get('id') == teacher_active['id']:
            assert t.get('status') == 'active'  # Active teacher remains ACTIVE
            active_found = True
        if t.get('id') == inactive_teacher_id:
            assert t.get('status') == 'inactive'  # Inactive teacher remains INACTIVE
            inactive_found = True
    assert active_found and inactive_found

    # Reactivate NGAS School
    react_res = client.post(f'/api/schools/{SCHOOL_A}/reactivate', headers=super_admin_headers)
    assert react_res.status_code == 200

    # Verify teacher statuses are still unchanged
    for t in _mock_teachers:
        if t.get('id') == teacher_active['id']:
            assert t.get('status') == 'active'
        if t.get('id') == inactive_teacher_id:
            assert t.get('status') == 'inactive'


# --- 5. Multi-Tenant Scoping & Parameter Manipulation Rejection ---

def test_tenant_admin_cannot_manipulate_target_school(client, teacher_admin_headers):
    fake_school_id = str(uuid.uuid4())
    # TEACHER_ADMIN attempting to deactivate another school
    res = client.post(f'/api/schools/{fake_school_id}/deactivate', headers=teacher_admin_headers)
    assert res.status_code == 403
