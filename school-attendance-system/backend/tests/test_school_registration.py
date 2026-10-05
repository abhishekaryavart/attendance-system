import pytest
from app import create_app
from config import TestingConfig
from services.auth_service import reset_mock_teachers, _mock_admin_users, _mock_schools
from services.attendance_service import reset_mock_attendance_records
from services.qr_service import reset_mock_qr_sessions
from services.supabase_service import reset_supabase_client

SCHOOL_A = "a0000000-0000-0000-0000-000000001001"


@pytest.fixture
def client():
    """Clean Flask test client fixture."""
    reset_supabase_client()
    reset_mock_teachers()
    reset_mock_attendance_records()
    reset_mock_qr_sessions()

    app = create_app(config_object=TestingConfig)
    with app.test_client() as client:
        yield client


# --- 1. Successful School Registration ---

def test_successful_school_registration(client):
    payload = {
        "school_name": "St. Xavier Public School",
        "contact_person_name": "Father Joseph",
        "official_email": "info@stxavier.local",
        "official_phone": "9876543210",
        "address": "123 Church Road",
        "city": "Shimla",
        "state": "Himachal Pradesh",
        "pincode": "171001",
        "admin_password": "SecurePassword123!"
    }

    response = client.post('/api/schools/register', json=payload)
    assert response.status_code == 201

    json_data = response.get_json()
    assert json_data["status"] == "success"
    assert "school" in json_data
    assert json_data["school"]["school_name"] == "St. Xavier Public School"
    assert json_data["school"]["status"] == "INACTIVE"
    assert json_data["school"]["school_code"] == "SXPS-1002"
    assert json_data["school"]["approval_status"] == "PENDING"
    assert json_data["admin"]["role"] == "TEACHER_ADMIN"
    assert json_data["admin"]["email"] == "info@stxavier.local"
    assert json_data["admin"]["username"] == json_data["school"]["school_code"]

    # Ensure sensitive credentials are NOT returned
    res_str = str(json_data)
    assert "password_hash" not in res_str
    assert "SecurePassword123!" not in res_str


# --- 2. Client Cannot Force ACTIVE Status ---

def test_registration_client_cannot_force_active_status(client):
    payload = {
        "school_name": "Malicious Active School",
        "contact_person_name": "Bad Actor",
        "official_email": "badactor@school.local",
        "official_phone": "9876543211",
        "address": "456 Hack Street",
        "city": "Mumbai",
        "state": "Maharashtra",
        "pincode": "400001",
        "admin_password": "SecurePassword123!",
        "status": "ACTIVE"  # Malicious attempt to force active status
    }

    response = client.post('/api/schools/register', json=payload)
    assert response.status_code == 201

    json_data = response.get_json()
    # Server FORCES status to INACTIVE regardless of client request
    assert json_data["school"]["status"] == "INACTIVE"


# --- 3. Client Cannot Select Elevated Roles ---

def test_registration_client_cannot_select_super_admin_role(client):
    payload = {
        "school_name": "Hacker School",
        "contact_person_name": "Hacker",
        "official_email": "hacker@school.local",
        "official_phone": "9876543212",
        "address": "789 Dark Web Lane",
        "city": "Pune",
        "state": "Maharashtra",
        "pincode": "411001",
        "admin_password": "SecurePassword123!",
        "role": "SUPER_ADMIN"  # Malicious attempt to create SUPER_ADMIN
    }

    response = client.post('/api/schools/register', json=payload)
    assert response.status_code == 403
    assert response.get_json()["error"] == "forbidden"


def test_registration_client_cannot_select_qr_operator_role(client):
    payload = {
        "school_name": "Operator School",
        "contact_person_name": "Operator",
        "official_email": "op@school.local",
        "official_phone": "9876543213",
        "address": "789 Dark Web Lane",
        "city": "Pune",
        "state": "Maharashtra",
        "pincode": "411001",
        "admin_password": "SecurePassword123!",
        "role": "QR_OPERATOR"
    }

    response = client.post('/api/schools/register', json=payload)
    assert response.status_code == 403


# --- 4. Client Cannot Inject Foreign school_id ---

def test_registration_client_cannot_inject_ngas_school_id(client):
    payload = {
        "school_name": "Tenant Hijack School",
        "contact_person_name": "Hijacker",
        "official_email": "hijack@school.local",
        "official_phone": "9876543214",
        "address": "789 Dark Web Lane",
        "city": "Delhi",
        "state": "Delhi",
        "pincode": "110001",
        "admin_password": "SecurePassword123!",
        "school_id": SCHOOL_A  # Attempt to attach to NGAS school_id
    }

    response = client.post('/api/schools/register', json=payload)
    assert response.status_code == 201

    json_data = response.get_json()
    new_school_id = json_data["school"]["id"]
    # Verify server generated a brand-new school_id and ignored client NGAS UUID
    assert new_school_id != SCHOOL_A


# --- 5. Duplicate Registration Prevention ---

def test_client_supplied_school_code_is_ignored_and_generated_username_is_unique(client):
    payload1 = {
        "school_name": "School One",
        "school_code": "DUP-1001",  # Must not be accepted from the client.
        "contact_person_name": "Contact One",
        "official_email": "dup1@school.local",
        "official_phone": "9876543215",
        "address": "Address One",
        "city": "City One",
        "state": "State One",
        "pincode": "110001",
        "admin_password": "SecurePassword123!"
    }
    res1 = client.post('/api/schools/register', json=payload1)
    assert res1.status_code == 201

    payload2 = {
        "school_name": "School One",
        "school_code": "DUP-1001",  # Same forged value is still ignored.
        "contact_person_name": "Contact Two",
        "official_email": "dup2@school.local",
        "official_phone": "9876543216",
        "address": "Address Two",
        "city": "City Two",
        "state": "State Two",
        "pincode": "110002",
        "admin_password": "SecurePassword123!"
    }
    res2 = client.post('/api/schools/register', json=payload2)
    assert res2.status_code == 201
    first_username = res1.get_json()["school"]["school_code"]
    second_username = res2.get_json()["school"]["school_code"]
    assert first_username == "SO-1002"
    assert second_username == "SO-1003"
    assert first_username != "DUP-1001"
    assert second_username != "DUP-1001"


def test_short_code_generation_rules(client):
    from services.school_service import generate_school_short_code

    assert generate_school_short_code("NEW GURU ASHRAM SCHOOL") == "NGAS"
    assert generate_school_short_code("DELHI PUBLIC SCHOOL") == "DPS"
    assert generate_school_short_code("ST. XAVIER'S SCHOOL") == "SXS"
    assert generate_school_short_code("KENDRIYA VIDYALAYA HARIDWAR") == "KVH"


def test_password_confirmation_mismatch_is_rejected(client):
    payload = {
        "school_name": "Password Confirmation School", "contact_person_name": "Principal Test",
        "official_email": "password-confirm@example.test", "official_phone": "9876543229",
        "address": "School Road", "city": "Delhi", "state": "Delhi", "pincode": "110001",
        "admin_password": "Password123!", "confirm_admin_password": "DifferentPassword123!"
    }
    response = client.post('/api/schools/register', json=payload)
    assert response.status_code == 400
    assert "confirmation" in response.get_json()["message"].lower()


def test_duplicate_official_email_rejected(client):
    payload1 = {
        "school_name": "School Alpha",
        "contact_person_name": "Alpha Contact",
        "official_email": "same.email@school.local",
        "official_phone": "9876543217",
        "address": "Address Alpha",
        "city": "City Alpha",
        "state": "State Alpha",
        "pincode": "110001",
        "admin_password": "SecurePassword123!"
    }
    res1 = client.post('/api/schools/register', json=payload1)
    assert res1.status_code == 201

    payload2 = {
        "school_name": "School Beta",
        "contact_person_name": "Beta Contact",
        "official_email": "same.email@school.local",  # Duplicate email
        "official_phone": "9876543218",
        "address": "Address Beta",
        "city": "City Beta",
        "state": "State Beta",
        "pincode": "110002",
        "admin_password": "SecurePassword123!"
    }
    res2 = client.post('/api/schools/register', json=payload2)
    assert res2.status_code == 409
    assert res2.get_json()["error"] == "conflict"


# --- 6. Input Validation Tests ---

def test_invalid_email_format_rejected(client):
    payload = {
        "school_name": "Invalid Email School",
        "contact_person_name": "Contact",
        "official_email": "not-an-email-address",
        "official_phone": "9876543219",
        "address": "Address",
        "city": "City",
        "state": "State",
        "pincode": "110001",
        "admin_password": "SecurePassword123!"
    }
    res = client.post('/api/schools/register', json=payload)
    assert res.status_code == 400
    assert res.get_json()["error"] == "invalid_request"


def test_invalid_pincode_rejected(client):
    payload = {
        "school_name": "Invalid Pincode School",
        "contact_person_name": "Contact",
        "official_email": "pincode@school.local",
        "official_phone": "9876543220",
        "address": "Address",
        "city": "City",
        "state": "State",
        "pincode": "ABC123",  # Non-numeric pincode
        "admin_password": "SecurePassword123!"
    }
    res = client.post('/api/schools/register', json=payload)
    assert res.status_code == 400


def test_short_password_rejected(client):
    payload = {
        "school_name": "Short Pass School",
        "contact_person_name": "Contact",
        "official_email": "pass@school.local",
        "official_phone": "9876543221",
        "address": "Address",
        "city": "City",
        "state": "State",
        "pincode": "110001",
        "admin_password": "short"  # Under 8 chars
    }
    res = client.post('/api/schools/register', json=payload)
    assert res.status_code == 400


# --- 7. Inactive School Admin Login & Operational Access Block ---

def test_inactive_school_admin_login_and_operational_block(client):
    # Step A: Register new school
    reg_payload = {
        "school_name": "Inactive Operational School",
        "contact_person_name": "Principal Sharma",
        "official_email": "sharma@inactive.local",
        "official_phone": "9876543222",
        "address": "School Road",
        "city": "Jaipur",
        "state": "Rajasthan",
        "pincode": "302001",
        "admin_password": "Password123!",
        "confirm_admin_password": "Password123!"
    }

    reg_res = client.post('/api/schools/register', json=reg_payload)
    assert reg_res.status_code == 201
    reg_data = reg_res.get_json()
    assert reg_data["school"]["status"] == "INACTIVE"

    # Step B: Inactive school admin logs in with the generated school username -> LOGIN = ALLOWED
    login_res = client.post('/api/admin/login', json={
        "username": reg_data["school"]["school_code"],
        "password": "Password123!"
    })
    assert login_res.status_code == 200
    token = login_res.get_json()["token"]

    headers = {"Authorization": f"Bearer {token}"}

    # Step C: Profile fetch succeeds
    me_res = client.get('/api/auth/me', headers=headers)
    assert me_res.status_code == 200

    # Step D: Operational access -> BLOCKED (403 Forbidden with school_inactive error)
    dash_res = client.get('/api/admin/dashboard-stats', headers=headers)
    assert dash_res.status_code == 403
    assert dash_res.get_json()["error"] == "school_inactive"
    assert "currently inactive" in dash_res.get_json()["message"]

    teacher_list_res = client.get('/api/teachers', headers=headers)
    assert teacher_list_res.status_code == 403

    qr_gen_res = client.post('/api/qr/generate', json={"mode": "IN"}, headers=headers)
    assert qr_gen_res.status_code == 403

    report_res = client.get('/api/reports/daily?date=2026-09-11', headers=headers)
    assert report_res.status_code == 403


# --- 8. Existing NGAS Functionality Non-Regression ---

def test_ngas_active_school_login_and_operational_access_works(client):
    # Log in as NGAS Teacher Admin
    login_res = client.post('/api/admin/login', json={
        "username": "teacher_admin_ngas",
        "password": "DevTestAdmin123!"
    })
    assert login_res.status_code == 200
    token = login_res.get_json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    # Operational route succeeds for ACTIVE school NGAS-1001
    dash_res = client.get('/api/admin/dashboard-stats', headers=headers)
    assert dash_res.status_code == 200

    teacher_res = client.get('/api/teachers', headers=headers)
    assert teacher_res.status_code == 200
