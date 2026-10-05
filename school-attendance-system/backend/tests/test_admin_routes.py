import pytest
from app import create_app
from config import TestingConfig
from utils.security import generate_jwt_token
from services.auth_service import reset_mock_teachers
from services.supabase_service import reset_supabase_client


@pytest.fixture
def client():
    """Create test client fixture."""
    reset_supabase_client()
    reset_mock_teachers()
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
            school_id="a0000000-0000-0000-0000-000000001001"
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


# --- 1. Authorization Tests ---

def test_admin_routes_no_jwt(client):
    """Test unauthenticated request returns 401."""
    response = client.get('/api/teachers')
    assert response.status_code == 401
    assert response.get_json()["error"] == "authentication_required"


def test_admin_routes_teacher_jwt_forbidden(client, teacher_headers):
    """Test teacher JWT accessing admin teacher API returns 403 forbidden."""
    response = client.get('/api/teachers', headers=teacher_headers)
    assert response.status_code == 403
    assert response.get_json()["error"] == "forbidden"


# --- 2. Teacher Directory & Pagination Tests ---

def test_list_teachers_success(client, admin_headers):
    """Test admin list teachers endpoint returns paginated teacher list."""
    response = client.get('/api/teachers?page=1&limit=10', headers=admin_headers)
    assert response.status_code == 200

    data = response.get_json()
    assert "data" in data
    assert "pagination" in data
    assert len(data["data"]) > 0
    assert data["pagination"]["page"] == 1

    # Verify password_hash is omitted
    for teacher in data["data"]:
        assert "password_hash" not in teacher
        assert "password" not in teacher


def test_get_single_teacher_success(client, admin_headers):
    """Test getting single teacher details."""
    response = client.get('/api/teachers/22222222-2222-2222-2222-222222222222', headers=admin_headers)
    assert response.status_code == 200

    teacher = response.get_json()["teacher"]
    assert teacher["teacher_code"] == "TCH-1001"
    assert "password_hash" not in teacher


def test_get_single_teacher_not_found(client, admin_headers):
    """Test non-existent teacher returns 404."""
    response = client.get('/api/teachers/99999999-9999-9999-9999-999999999999', headers=admin_headers)
    assert response.status_code == 404
    assert response.get_json()["error"] == "not_found"


# --- 3. Teacher CRUD Tests ---

def test_create_teacher_success(client, admin_headers):
    """Test creating a new teacher account."""
    new_teacher_payload = {
        "name": "Sarah Connor",
        "mobile": "9876549999",
        "password": "TempPass123!",
        "department": "Computer Science",
        "designation": "Lecturer"
    }

    response = client.post('/api/teachers', json=new_teacher_payload, headers=admin_headers)
    assert response.status_code == 201

    res_data = response.get_json()
    assert res_data["status"] == "success"
    teacher = res_data["teacher"]
    assert teacher["teacher_code"].startswith("NGAS-1001-")
    assert "password_hash" not in teacher


def test_create_duplicate_teacher_mobile_rejected(client, admin_headers):
    """Test duplicate mobile number returns 409 conflict."""
    duplicate_payload = {
        "name": "Duplicate Test",
        "mobile": "9876543210",  # Already exists in mock seed
        "password": "TempPass123!",
        "department": "Science",
        "designation": "Teacher"
    }

    response = client.post('/api/teachers', json=duplicate_payload, headers=admin_headers)
    assert response.status_code == 409
    assert response.get_json()["error"] == "conflict"


def test_update_teacher_success(client, admin_headers):
    """Test updating existing teacher profile."""
    update_payload = {
        "name": "Robert Smith (Updated)",
        "department": "Advanced Mathematics"
    }

    response = client.put('/api/teachers/22222222-2222-2222-2222-222222222222', json=update_payload, headers=admin_headers)
    assert response.status_code == 200

    teacher = response.get_json()["teacher"]
    assert teacher["name"] == "Robert Smith (Updated)"
    assert teacher["department"] == "Advanced Mathematics"
    assert "password_hash" not in teacher


# --- 4. Admin Dashboard Summary Endpoint Test ---

def test_admin_attendance_summary_endpoint(client, admin_headers):
    """Test admin attendance summary endpoint."""
    response = client.get('/api/admin/attendance/summary', headers=admin_headers)
    assert response.status_code == 200

    res_data = response.get_json()
    assert "date" in res_data
    assert "summary" in res_data
    assert "total_teachers" in res_data["summary"]
