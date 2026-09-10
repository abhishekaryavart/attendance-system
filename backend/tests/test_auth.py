import os
import time
import pytest
import jwt
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch
from app import create_app
from config import TestingConfig
from utils.security import hash_password, generate_jwt_token
from services.supabase_service import reset_supabase_client


@pytest.fixture
def client():
    """Create test client fixture."""
    reset_supabase_client()
    app = create_app(config_object=TestingConfig)
    with app.test_client() as client:
        yield client


# --- Test Accounts Fixtures ---

TEST_TEACHER_HASH = hash_password("DevTeacherPass123!")
TEST_ADMIN_HASH = hash_password("DevAdminPass123!")

MOCK_TEACHER_ACTIVE = {
    "id": "22222222-2222-2222-2222-222222222222",
    "teacher_code": "TCH-1001",
    "name": "Robert Smith",
    "mobile": "9876543210",
    "email": "robert.smith@school.local",
    "password_hash": TEST_TEACHER_HASH,
    "department": "Mathematics",
    "designation": "Senior Teacher",
    "status": "active"
}

MOCK_TEACHER_INACTIVE = {
    "id": "33333333-3333-3333-3333-333333333333",
    "teacher_code": "TCH-9999",
    "name": "Inactive Teacher",
    "mobile": "9876543299",
    "password_hash": TEST_TEACHER_HASH,
    "department": "Science",
    "designation": "Teacher",
    "status": "inactive"
}

MOCK_ADMIN_ACTIVE = {
    "id": "11111111-1111-1111-1111-111111111111",
    "username": "admin_dev",
    "email": "admin.dev@school.local",
    "password_hash": TEST_ADMIN_HASH,
    "full_name": "System Administrator",
    "role": "super_admin",
    "status": "active"
}

MOCK_ADMIN_INACTIVE = {
    "id": "44444444-4444-4444-4444-444444444444",
    "username": "admin_inactive",
    "email": "inactive@school.local",
    "password_hash": TEST_ADMIN_HASH,
    "full_name": "Inactive Administrator",
    "role": "admin",
    "status": "inactive"
}


# --- A & B: Successful Logins ---

@patch('services.auth_service.get_supabase_client')
def test_successful_teacher_login(mock_get_supabase, client):
    """Test A: Successful teacher login returns 200 and valid JWT token."""
    mock_supabase = MagicMock()
    mock_supabase.table.return_value.select.return_value.eq.return_value.execute.return_value = MagicMock(data=[MOCK_TEACHER_ACTIVE])
    mock_get_supabase.return_value = mock_supabase

    response = client.post('/api/auth/login', json={
        "teacher_code": "TCH-1001",
        "password": "DevTeacherPass123!"
    })

    assert response.status_code == 200
    json_data = response.get_json()
    assert "token" in json_data
    assert json_data["user"]["teacher_code"] == "TCH-1001"
    assert json_data["user"]["role"] == "teacher"

    # O & P: Confirm password_hash and secrets are NOT returned
    response_str = str(json_data)
    assert "password_hash" not in response_str
    assert "secret" not in response_str.lower()


@patch('services.auth_service.get_supabase_client')
def test_successful_admin_login(mock_get_supabase, client):
    """Test B: Successful admin login returns 200 and valid JWT token."""
    mock_supabase = MagicMock()
    mock_supabase.table.return_value.select.return_value.eq.return_value.execute.return_value = MagicMock(data=[MOCK_ADMIN_ACTIVE])
    mock_get_supabase.return_value = mock_supabase

    response = client.post('/api/admin/login', json={
        "username": "admin_dev",
        "password": "DevAdminPass123!"
    })

    assert response.status_code == 200
    json_data = response.get_json()
    assert "token" in json_data
    assert json_data["user"]["username"] == "admin_dev"
    assert json_data["user"]["role"] == "super_admin"

    # O & P: Confirm password_hash and secrets are NOT returned
    response_str = str(json_data)
    assert "password_hash" not in response_str


# --- C & D: Wrong Passwords ---

@patch('services.auth_service.get_supabase_client')
def test_wrong_teacher_password(mock_get_supabase, client):
    """Test C: Wrong teacher password returns 401 invalid_credentials."""
    mock_supabase = MagicMock()
    mock_supabase.table.return_value.select.return_value.eq.return_value.execute.return_value = MagicMock(data=[MOCK_TEACHER_ACTIVE])
    mock_get_supabase.return_value = mock_supabase

    response = client.post('/api/auth/login', json={
        "teacher_code": "TCH-1001",
        "password": "WrongPassword999!"
    })

    assert response.status_code == 401
    json_data = response.get_json()
    assert json_data["error"] == "invalid_credentials"


@patch('services.auth_service.get_supabase_client')
def test_wrong_admin_password(mock_get_supabase, client):
    """Test D: Wrong admin password returns 401 invalid_credentials."""
    mock_supabase = MagicMock()
    mock_supabase.table.return_value.select.return_value.eq.return_value.execute.return_value = MagicMock(data=[MOCK_ADMIN_ACTIVE])
    mock_get_supabase.return_value = mock_supabase

    response = client.post('/api/admin/login', json={
        "username": "admin_dev",
        "password": "WrongPassword999!"
    })

    assert response.status_code == 401
    json_data = response.get_json()
    assert json_data["error"] == "invalid_credentials"


# --- E & F: Non-Existent Users ---

@patch('services.auth_service.get_supabase_client')
def test_non_existent_teacher(mock_get_supabase, client):
    """Test E: Non-existent teacher returns 401 invalid_credentials."""
    mock_supabase = MagicMock()
    mock_supabase.table.return_value.select.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
    mock_get_supabase.return_value = mock_supabase

    response = client.post('/api/auth/login', json={
        "teacher_code": "TCH-DOES-NOT-EXIST",
        "password": "DevTeacherPass123!"
    })

    assert response.status_code == 401
    json_data = response.get_json()
    assert json_data["error"] == "invalid_credentials"


@patch('services.auth_service.get_supabase_client')
def test_non_existent_admin(mock_get_supabase, client):
    """Test F: Non-existent admin returns 401 invalid_credentials."""
    mock_supabase = MagicMock()
    mock_supabase.table.return_value.select.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
    mock_get_supabase.return_value = mock_supabase

    response = client.post('/api/admin/login', json={
        "username": "admin_does_not_exist",
        "password": "DevAdminPass123!"
    })

    assert response.status_code == 401
    json_data = response.get_json()
    assert json_data["error"] == "invalid_credentials"


# --- G & H: Inactive Users ---

@patch('services.auth_service.get_supabase_client')
def test_inactive_teacher(mock_get_supabase, client):
    """Test G: Inactive teacher login returns 401 account_inactive."""
    mock_supabase = MagicMock()
    mock_supabase.table.return_value.select.return_value.eq.return_value.execute.return_value = MagicMock(data=[MOCK_TEACHER_INACTIVE])
    mock_get_supabase.return_value = mock_supabase

    response = client.post('/api/auth/login', json={
        "teacher_code": "TCH-9999",
        "password": "DevTeacherPass123!"
    })

    assert response.status_code == 401
    json_data = response.get_json()
    assert json_data["error"] == "account_inactive"


@patch('services.auth_service.get_supabase_client')
def test_inactive_admin(mock_get_supabase, client):
    """Test H: Inactive admin login returns 401 account_inactive."""
    mock_supabase = MagicMock()
    mock_supabase.table.return_value.select.return_value.eq.return_value.execute.return_value = MagicMock(data=[MOCK_ADMIN_INACTIVE])
    mock_get_supabase.return_value = mock_supabase

    response = client.post('/api/admin/login', json={
        "username": "admin_inactive",
        "password": "DevAdminPass123!"
    })

    assert response.status_code == 401
    json_data = response.get_json()
    assert json_data["error"] == "account_inactive"


# --- I: Missing Credentials ---

def test_missing_credentials(client):
    """Test I: Missing username/teacher_code or password returns 401."""
    res1 = client.post('/api/auth/login', json={"teacher_code": ""})
    assert res1.status_code == 401

    res2 = client.post('/api/admin/login', json={"password": ""})
    assert res2.status_code == 401


# --- J, K, L: Token Security & Validation ---

def test_invalid_token(client):
    """Test J: Invalid JWT token returns 401 invalid_or_expired_token."""
    response = client.get('/api/auth/me', headers={
        "Authorization": "Bearer InvalidSecretToken12345"
    })
    assert response.status_code == 401
    json_data = response.get_json()
    assert json_data["error"] == "invalid_or_expired_token"


def test_expired_token(client):
    """Test K: Expired JWT token returns 401 invalid_or_expired_token."""
    with client.application.app_context():
        expired_token = generate_jwt_token(
            user_id="22222222-2222-2222-2222-222222222222",
            role="teacher",
            user_type="TEACHER",
            expires_in_hours=-1
        )

    response = client.get('/api/auth/me', headers={
        "Authorization": f"Bearer {expired_token}"
    })
    assert response.status_code == 401
    json_data = response.get_json()
    assert json_data["error"] == "invalid_or_expired_token"


def test_malformed_token_header(client):
    """Test L: Malformed authorization header format returns 401."""
    response = client.get('/api/auth/me', headers={
        "Authorization": "NotBearer invalidtokenformat"
    })
    assert response.status_code == 401
    json_data = response.get_json()
    assert json_data["error"] == "invalid_or_expired_token"


# --- M & N: Role-Based Authorization Enforcement ---

def test_teacher_accessing_admin_endpoint(client):
    """Test M: Teacher token accessing admin-protected endpoint returns 403 Forbidden."""
    with client.application.app_context():
        teacher_token = generate_jwt_token(
            user_id="22222222-2222-2222-2222-222222222222",
            role="teacher",
            user_type="TEACHER"
        )

    response = client.get('/api/admin/dashboard-stats', headers={
        "Authorization": f"Bearer {teacher_token}"
    })

    assert response.status_code == 403
    json_data = response.get_json()
    assert json_data["error"] == "forbidden"


def test_admin_accessing_teacher_only_endpoint(client):
    """Test N: Admin token accessing teacher-only endpoint returns 403 Forbidden."""
    with client.application.app_context():
        admin_token = generate_jwt_token(
            user_id="11111111-1111-1111-1111-111111111111",
            role="super_admin",
            user_type="ADMIN"
        )

    response = client.get('/api/auth/teacher-only-test', headers={
        "Authorization": f"Bearer {admin_token}"
    })

    assert response.status_code == 403
    json_data = response.get_json()
    assert json_data["error"] == "forbidden"
