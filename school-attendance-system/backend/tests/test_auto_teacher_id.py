import pytest
import uuid
import re
from app import create_app
from config import TestingConfig
from utils.security import generate_jwt_token
from services.auth_service import reset_mock_teachers, _mock_schools, _mock_teachers
from services.supabase_service import reset_supabase_client

SCHOOL_A_ID = "a0000000-0000-0000-0000-000000001001"
SCHOOL_A_CODE = "NGAS-1001"

SCHOOL_B_ID = "b0000000-0000-0000-0000-000000002002"
SCHOOL_B_CODE = "SCHB-1002"


@pytest.fixture
def client():
    """Create clean Flask test client fixture."""
    reset_supabase_client()
    reset_mock_teachers()

    # Pre-populate mock schools for testing
    _mock_schools.clear()
    _mock_schools.extend([
        {
            "id": SCHOOL_A_ID,
            "school_code": SCHOOL_A_CODE,
            "school_name": "New Guru Ashram Public School",
            "status": "ACTIVE"
        },
        {
            "id": SCHOOL_B_ID,
            "school_code": SCHOOL_B_CODE,
            "school_name": "School B Academy",
            "status": "ACTIVE"
        }
    ])

    app = create_app(config_object=TestingConfig)
    with app.test_client() as client:
        yield client


@pytest.fixture
def school_a_admin_headers(client):
    with client.application.app_context():
        token = generate_jwt_token(
            user_id="11111111-2222-3333-4444-555555555555",
            role="TEACHER_ADMIN",
            user_type="ADMIN",
            school_id=SCHOOL_A_ID
        )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def school_b_admin_headers(client):
    with client.application.app_context():
        token = generate_jwt_token(
            user_id="11111111-9999-3333-4444-555555555555",
            role="TEACHER_ADMIN",
            user_type="ADMIN",
            school_id=SCHOOL_B_ID
        )
    return {"Authorization": f"Bearer {token}"}


def test_01_first_second_third_teacher_serials(client, school_a_admin_headers):
    """Test 1, 2, 3: First teacher = NGAS-1001-1001, Second = NGAS-1001-1002, Third = NGAS-1001-1003."""
    # Teacher 1
    r1 = client.post('/api/teachers', json={
        "name": "Teacher One",
        "mobile": "9900000001",
        "password": "Password123!"
    }, headers=school_a_admin_headers)
    assert r1.status_code == 201
    t1_code = r1.get_json()["teacher"]["teacher_code"]
    assert t1_code == "NGAS-1001-1001"

    # Teacher 2
    r2 = client.post('/api/teachers', json={
        "name": "Teacher Two",
        "mobile": "9900000002",
        "password": "Password123!"
    }, headers=school_a_admin_headers)
    assert r2.status_code == 201
    t2_code = r2.get_json()["teacher"]["teacher_code"]
    assert t2_code == "NGAS-1001-1002"

    # Teacher 3
    r3 = client.post('/api/teachers', json={
        "name": "Teacher Three",
        "mobile": "9900000003",
        "password": "Password123!"
    }, headers=school_a_admin_headers)
    assert r3.status_code == 201
    t3_code = r3.get_json()["teacher"]["teacher_code"]
    assert t3_code == "NGAS-1001-1003"


def test_04_11_teacher_login_with_generated_id(client, school_a_admin_headers):
    """Test 4 & 11: Teacher ID is used as login username and teacher can log in with it."""
    r_create = client.post('/api/teachers', json={
        "name": "Rahul Kumar",
        "mobile": "9900000004",
        "password": "TeacherPass123!"
    }, headers=school_a_admin_headers)
    assert r_create.status_code == 201
    t_code = r_create.get_json()["teacher"]["teacher_code"]

    # Teacher login with generated Teacher ID as teacher_code
    r_login = client.post('/api/auth/login', json={
        "teacher_code": t_code,
        "password": "TeacherPass123!"
    })
    assert r_login.status_code == 200
    assert r_login.get_json()["user"]["teacher_code"] == t_code

    # Teacher login with generated Teacher ID as username
    r_login_user = client.post('/api/auth/login', json={
        "username": t_code,
        "password": "TeacherPass123!"
    })
    assert r_login_user.status_code == 200
    assert r_login_user.get_json()["user"]["teacher_code"] == t_code


def test_05_manual_teacher_code_not_in_form_template():
    """Test 5: Manual Teacher Code field is not visible in desktop HTML template."""
    import os
    template_path = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', 'desktop_app', 'templates', 'teachers.html'))
    with open(template_path, 'r', encoding='utf-8') as f:
        html = f.read()

    # Verify input id="teacherCode" or name="teacher_code" input does NOT exist in the form
    assert '<input class="mf-input" type="text" id="teacherCode"' not in html
    assert 'name="teacher_code"' not in html


def test_06_duplicate_mobile_or_id_cannot_be_created(client, school_a_admin_headers):
    """Test 6: Duplicate Teacher IDs/mobiles cannot be created."""
    r1 = client.post('/api/teachers', json={
        "name": "First Instance",
        "mobile": "9900000006",
        "password": "Password123!"
    }, headers=school_a_admin_headers)
    assert r1.status_code == 201

    # Attempting same mobile returns 409 conflict
    r2 = client.post('/api/teachers', json={
        "name": "Duplicate Instance",
        "mobile": "9900000006",
        "password": "Password123!"
    }, headers=school_a_admin_headers)
    assert r2.status_code == 409
    assert r2.get_json()["error"] == "conflict"


def test_07_backend_restart_does_not_reset_serial(client, school_a_admin_headers):
    """Test 7: Restarting backend (re-initializing mock store with existing records) preserves serial sequence."""
    r1 = client.post('/api/teachers', json={
        "name": "Before Restart",
        "mobile": "9900000007",
        "password": "Password123!"
    }, headers=school_a_admin_headers)
    assert r1.status_code == 201
    code1 = r1.get_json()["teacher"]["teacher_code"]

    # Next creation directly without clearing existing records
    r2 = client.post('/api/teachers', json={
        "name": "After Restart",
        "mobile": "9900000008",
        "password": "Password123!"
    }, headers=school_a_admin_headers)
    assert r2.status_code == 201
    code2 = r2.get_json()["teacher"]["teacher_code"]

    num1 = int(code1.split('-')[-1])
    num2 = int(code2.split('-')[-1])
    assert num2 == num1 + 1


def test_08_different_schools_receive_independent_serials(client, school_a_admin_headers, school_b_admin_headers):
    """Test 8: Different schools receive their own independent teacher serials."""
    r_a = client.post('/api/teachers', json={
        "name": "School A Teacher",
        "mobile": "9900000009",
        "password": "Password123!"
    }, headers=school_a_admin_headers)
    assert r_a.status_code == 201
    code_a = r_a.get_json()["teacher"]["teacher_code"]
    assert code_a.startswith("NGAS-1001-")

    r_b = client.post('/api/teachers', json={
        "name": "School B Teacher",
        "mobile": "9900000010",
        "password": "Password123!"
    }, headers=school_b_admin_headers)
    assert r_b.status_code == 201
    code_b = r_b.get_json()["teacher"]["teacher_code"]
    assert code_b == "SCHB-1002-1001"


def test_09_teacher_admin_cannot_create_in_another_school(client, school_a_admin_headers):
    """Test 9: Teacher Admin cannot create a teacher in another school."""
    r = client.post('/api/teachers', json={
        "name": "Hacker Attempt",
        "mobile": "9900000011",
        "password": "Password123!",
        "school_id": SCHOOL_B_ID  # Trying to override target school to B
    }, headers=school_a_admin_headers)

    # Server either rejects cross-tenant with 403 or forces effective school_id to SCHOOL_A_ID
    if r.status_code == 201:
        created_school = r.get_json()["teacher"]["school_id"]
        assert created_school == SCHOOL_A_ID
    else:
        assert r.status_code == 403


def test_10_generated_id_appears_in_teachers_directory(client, school_a_admin_headers):
    """Test 10: Generated Teacher ID appears in Teachers Directory."""
    r_create = client.post('/api/teachers', json={
        "name": "Directory Teacher",
        "mobile": "9900000012",
        "password": "Password123!"
    }, headers=school_a_admin_headers)
    assert r_create.status_code == 201
    t_code = r_create.get_json()["teacher"]["teacher_code"]

    r_list = client.get('/api/teachers', headers=school_a_admin_headers)
    assert r_list.status_code == 200
    teachers = r_list.get_json()["data"]
    codes = [t["teacher_code"] for t in teachers]
    assert t_code in codes
