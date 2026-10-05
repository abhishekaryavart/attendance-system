import pytest
from app import create_app
from config import TestingConfig
from utils.security import (
    generate_jwt_token,
    normalize_role,
    validate_school_access
)
from services.auth_service import reset_mock_teachers, _mock_teachers
from services.attendance_service import reset_mock_attendance_records, _mock_attendance_records
from services.qr_service import reset_mock_qr_sessions, generate_qr_session
from services.supabase_service import reset_supabase_client

SCHOOL_A = "a0000000-0000-0000-0000-000000001001"
SCHOOL_B = "b0000000-0000-0000-0000-000000002002"


@pytest.fixture
def client():
    """Clean Flask test client fixture."""
    reset_supabase_client()
    reset_mock_teachers()
    reset_mock_attendance_records()
    reset_mock_qr_sessions()

    # Pre-populate mock teachers across two tenants
    _mock_teachers.clear()
    _mock_teachers.extend([
        {
            "id": "22222222-2222-2222-2222-222222222222",
            "school_id": SCHOOL_A,
            "teacher_code": "TCH-A101",
            "name": "Alice Admin School A",
            "mobile": "9876543210",
            "email": "alice@schoola.local",
            "password_hash": "hash_a",
            "department": "Mathematics",
            "designation": "Senior Teacher",
            "status": "active"
        },
        {
            "id": "33333333-3333-3333-3333-333333333333",
            "school_id": SCHOOL_B,
            "teacher_code": "TCH-B101",
            "name": "Bob Teacher School B",
            "mobile": "9876543211",
            "email": "bob@schoolb.local",
            "password_hash": "hash_b",
            "department": "Science",
            "designation": "Teacher",
            "status": "active"
        }
    ])

    app = create_app(config_object=TestingConfig)
    with app.test_client() as client:
        yield client


@pytest.fixture
def super_admin_headers(client):
    with client.application.app_context():
        token = generate_jwt_token(
            user_id="11111111-1111-1111-1111-111111111111",
            role="SUPER_ADMIN",
            user_type="ADMIN",
            school_id=SCHOOL_A
        )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def teacher_admin_school_a_headers(client):
    with client.application.app_context():
        token = generate_jwt_token(
            user_id="11111111-2222-3333-4444-555555555555",
            role="TEACHER_ADMIN",
            user_type="ADMIN",
            school_id=SCHOOL_A
        )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def qr_operator_school_a_headers(client):
    with client.application.app_context():
        token = generate_jwt_token(
            user_id="11111111-3333-3333-3333-555555555555",
            role="QR_OPERATOR",
            user_type="ADMIN",
            school_id=SCHOOL_A
        )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def teacher_school_a_headers(client):
    with client.application.app_context():
        token = generate_jwt_token(
            user_id="22222222-2222-2222-2222-222222222222",
            role="TEACHER",
            user_type="TEACHER",
            school_id=SCHOOL_A
        )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def teacher_school_b_headers(client):
    with client.application.app_context():
        token = generate_jwt_token(
            user_id="33333333-3333-3333-3333-333333333333",
            role="TEACHER",
            user_type="TEACHER",
            school_id=SCHOOL_B
        )
    return {"Authorization": f"Bearer {token}"}


# --- 1. Role Normalization Tests ---

def test_role_normalization():
    assert normalize_role("super_admin") == "SUPER_ADMIN"
    assert normalize_role("SUPERADMIN") == "SUPER_ADMIN"
    assert normalize_role("admin") == "TEACHER_ADMIN"
    assert normalize_role("teacheradmin") == "TEACHER_ADMIN"
    assert normalize_role("qr_operator") == "QR_OPERATOR"
    assert normalize_role("staff") == "QR_OPERATOR"
    assert normalize_role("teacher") == "TEACHER"


# --- 2. RBAC Hierarchy Enforcement Tests ---

def test_rbac_hierarchy_super_admin_access(client, super_admin_headers):
    # SUPER_ADMIN can access TEACHER_ADMIN and QR_OPERATOR routes
    res1 = client.get('/api/admin/dashboard-stats', headers=super_admin_headers)
    assert res1.status_code == 200

    res2 = client.get('/api/qr/current?mode=IN', headers=super_admin_headers)
    assert res2.status_code == 200


def test_rbac_hierarchy_teacher_admin_access(client, teacher_admin_school_a_headers):
    # TEACHER_ADMIN can access dashboard stats and QR routes
    res1 = client.get('/api/admin/dashboard-stats', headers=teacher_admin_school_a_headers)
    assert res1.status_code == 200

    res2 = client.get('/api/qr/current?mode=IN', headers=teacher_admin_school_a_headers)
    assert res2.status_code == 200


def test_rbac_hierarchy_qr_operator_restricted(client, qr_operator_school_a_headers):
    # QR_OPERATOR can access QR endpoints
    res1 = client.get('/api/qr/current?mode=IN', headers=qr_operator_school_a_headers)
    assert res1.status_code == 200

    # QR_OPERATOR CANNOT access TEACHER_ADMIN endpoints like /api/teachers or /api/admin/dashboard-stats
    res2 = client.get('/api/admin/dashboard-stats', headers=qr_operator_school_a_headers)
    assert res2.status_code == 403
    assert res2.get_json()["error"] == "forbidden"

    res3 = client.get('/api/teachers', headers=qr_operator_school_a_headers)
    assert res3.status_code == 403


def test_rbac_hierarchy_teacher_restricted(client, teacher_school_a_headers):
    # TEACHER CANNOT access admin, QR, or report routes
    res1 = client.get('/api/admin/dashboard-stats', headers=teacher_school_a_headers)
    assert res1.status_code == 403

    res2 = client.get('/api/qr/current?mode=IN', headers=teacher_school_a_headers)
    assert res2.status_code == 403

    res3 = client.get('/api/reports/daily?date=2026-09-10', headers=teacher_school_a_headers)
    assert res3.status_code == 403


# --- 3. Strict Multi-Tenant Scoping & Cross-Tenant Access Tests ---

def test_tenant_scoping_teacher_list(client, teacher_admin_school_a_headers):
    # Admin of School A queries teacher list -> gets only School A teachers
    res = client.get('/api/teachers', headers=teacher_admin_school_a_headers)
    assert res.status_code == 200
    teachers = res.get_json()["data"]
    assert len(teachers) == 1
    assert teachers[0]["school_id"] == SCHOOL_A
    assert teachers[0]["id"] == "22222222-2222-2222-2222-222222222222"


def test_cross_tenant_teacher_access_prevented(client, teacher_admin_school_a_headers):
    # Admin of School A tries to fetch Teacher from School B -> 403 Forbidden
    res = client.get('/api/teachers/33333333-3333-3333-3333-333333333333', headers=teacher_admin_school_a_headers)
    assert res.status_code == 403
    assert res.get_json()["error"] == "forbidden"


def test_cross_tenant_teacher_update_prevented(client, teacher_admin_school_a_headers):
    # Admin of School A tries to update Teacher from School B -> 403 Forbidden
    res = client.put(
        '/api/teachers/33333333-3333-3333-3333-333333333333',
        json={"name": "Hacked Name"},
        headers=teacher_admin_school_a_headers
    )
    assert res.status_code == 403
    assert res.get_json()["error"] == "forbidden"


def test_cross_tenant_qr_scan_rejected(client, teacher_admin_school_a_headers, teacher_school_b_headers):
    # Generate QR session for School A
    gen_res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=teacher_admin_school_a_headers)
    assert gen_res.status_code == 200
    qr_token = gen_res.get_json()["token"]
    assert gen_res.get_json()["school_id"] == SCHOOL_A

    # Teacher from School B tries to scan School A's QR token -> 403 Forbidden cross-tenant
    scan_res = client.post('/api/attendance/scan', json={"token": qr_token}, headers=teacher_school_b_headers)
    assert scan_res.status_code == 403
    assert scan_res.get_json()["error"] == "forbidden"
    assert "different school" in scan_res.get_json()["message"]


def test_valid_same_tenant_qr_scan_succeeds(client, teacher_admin_school_a_headers, teacher_school_a_headers):
    # Generate QR session for School A
    gen_res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=teacher_admin_school_a_headers)
    assert gen_res.status_code == 200
    qr_token = gen_res.get_json()["token"]

    # Teacher from School A scans School A's QR token -> 200 OK
    scan_res = client.post('/api/attendance/scan', json={"token": qr_token}, headers=teacher_school_a_headers)
    assert scan_res.status_code == 200
    assert scan_res.get_json()["status"] == "success"
    assert scan_res.get_json()["attendance"]["school_id"] == SCHOOL_A
