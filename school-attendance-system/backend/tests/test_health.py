import os
import pytest
from unittest.mock import MagicMock, patch
from app import create_app
from config import ProductionConfig, DevelopmentConfig, TestingConfig
from services.supabase_service import reset_supabase_client


@pytest.fixture
def client():
    """Create test client fixture."""
    reset_supabase_client()
    app = create_app(config_object=TestingConfig)
    with app.test_client() as client:
        yield client


def test_health_check_endpoint(client):
    """Test GET /api/health returns 200 OK and standardized JSON structure."""
    response = client.get('/api/health')
    assert response.status_code == 200

    json_data = response.get_json()
    assert json_data is not None
    assert json_data['success'] is True
    assert json_data['message'] == "Backend is running successfully"
    assert json_data['data']['status'] == "healthy"
    assert json_data['data']['service'] == "School Teacher Attendance System Backend API"
    assert 'timestamp' in json_data


def test_404_error_handler(client):
    """Test standard 404 handler returns formatted JSON error."""
    response = client.get('/api/non-existent-route')
    assert response.status_code == 404

    json_data = response.get_json()
    assert json_data is not None
    assert json_data['success'] is False
    assert json_data['error']['code'] == 404
    assert json_data['error']['type'] == "NotFound"
    assert 'timestamp' in json_data


def test_db_health_unconfigured(client):
    """Test GET /api/db/health when Supabase credentials are missing or placeholders."""
    reset_supabase_client()
    original_env = dict(os.environ)
    try:
        os.environ['SUPABASE_URL'] = ''
        os.environ['SUPABASE_SERVICE_ROLE_KEY'] = ''
        app = create_app(TestingConfig)
        app.config['SUPABASE_URL'] = ''
        app.config['SUPABASE_SERVICE_ROLE_KEY'] = ''

        with app.test_client() as test_client:
            response = test_client.get('/api/db/health')
            assert response.status_code == 503

            json_data = response.get_json()
            assert json_data is not None
            assert json_data['status'] == "error"
            assert json_data['database'] == "not_configured"

            # Confirm secrets are not exposed in response
            response_str = str(json_data)
            assert 'service_role' not in response_str.lower()
            assert 'password' not in response_str.lower()
    finally:
        os.environ.clear()
        os.environ.update(original_env)
        reset_supabase_client()


@patch('services.supabase_service.create_client')
def test_db_health_connected(mock_create_client):
    """Test GET /api/db/health when valid Supabase connection succeeds."""
    reset_supabase_client()

    # Mock Supabase response
    mock_supabase = MagicMock()
    mock_query = MagicMock()
    mock_query.select.return_value.limit.return_value.execute.return_value = MagicMock(data=[{'id': 1}])
    mock_supabase.table.return_value = mock_query
    mock_create_client.return_value = mock_supabase

    original_env = dict(os.environ)
    try:
        os.environ['SUPABASE_URL'] = 'https://validproject.supabase.co'
        os.environ['SUPABASE_SERVICE_ROLE_KEY'] = 'valid-service-role-key-12345'

        app = create_app(TestingConfig)
        app.config['SUPABASE_URL'] = 'https://validproject.supabase.co'
        app.config['SUPABASE_SERVICE_ROLE_KEY'] = 'valid-service-role-key-12345'

        with app.test_client() as test_client:
            response = test_client.get('/api/db/health')
            assert response.status_code == 200
            json_data = response.get_json()
            assert json_data['status'] == "ok"
            assert json_data['database'] == "connected"
    finally:
        os.environ.clear()
        os.environ.update(original_env)
        reset_supabase_client()


@patch('services.supabase_service.create_client')
def test_db_health_unavailable(mock_create_client):
    """Test GET /api/db/health when Supabase returns database exception/error."""
    reset_supabase_client()

    mock_supabase = MagicMock()
    mock_supabase.table.side_effect = Exception("Connection refused / database offline")
    mock_create_client.return_value = mock_supabase

    original_env = dict(os.environ)
    try:
        os.environ['SUPABASE_URL'] = 'https://validproject.supabase.co'
        os.environ['SUPABASE_SERVICE_ROLE_KEY'] = 'valid-service-role-key-12345'

        app = create_app(TestingConfig)
        app.config['SUPABASE_URL'] = 'https://validproject.supabase.co'
        app.config['SUPABASE_SERVICE_ROLE_KEY'] = 'valid-service-role-key-12345'

        with app.test_client() as test_client:
            response = test_client.get('/api/db/health')
            assert response.status_code == 503
            json_data = response.get_json()
            assert json_data['status'] == "error"
            assert json_data['database'] == "unavailable"

            # Ensure raw exception trace is omitted from response
            assert 'Connection refused' not in str(json_data)
    finally:
        os.environ.clear()
        os.environ.update(original_env)
        reset_supabase_client()


def test_production_config_missing_secret_key():
    """Test that ProductionConfig refuses to start if SECRET_KEY is missing or default."""
    original_env = dict(os.environ)

    try:
        os.environ['SECRET_KEY'] = ''
        os.environ['CORS_ORIGINS'] = 'https://admin.school.com'
        os.environ['SUPABASE_URL'] = 'https://validproject.supabase.co'
        os.environ['SUPABASE_SERVICE_ROLE_KEY'] = 'valid-key-123'
        with pytest.raises(ValueError, match="SECRET_KEY environment variable must be"):
            create_app(ProductionConfig)
    finally:
        os.environ.clear()
        os.environ.update(original_env)


def test_production_config_wildcard_cors():
    """Test that ProductionConfig refuses to start if CORS_ORIGINS is wildcard or empty."""
    original_env = dict(os.environ)

    try:
        os.environ['SECRET_KEY'] = 'secure-prod-secret-key-999'
        os.environ['CORS_ORIGINS'] = '*'
        os.environ['SUPABASE_URL'] = 'https://validproject.supabase.co'
        os.environ['SUPABASE_SERVICE_ROLE_KEY'] = 'valid-key-123'
        with pytest.raises(ValueError, match="CORS_ORIGINS must be set to explicit trusted domains"):
            create_app(ProductionConfig)
    finally:
        os.environ.clear()
        os.environ.update(original_env)


def test_production_config_missing_supabase_url():
    """Test that ProductionConfig refuses to start if SUPABASE_URL is missing."""
    original_env = dict(os.environ)

    try:
        os.environ['SECRET_KEY'] = 'secure-prod-secret-key-999'
        os.environ['CORS_ORIGINS'] = 'https://admin.school.com'
        os.environ['SUPABASE_URL'] = ''
        os.environ['SUPABASE_SERVICE_ROLE_KEY'] = 'valid-key-123'
        with pytest.raises(ValueError, match="SUPABASE_URL environment variable must be"):
            create_app(ProductionConfig)
    finally:
        os.environ.clear()
        os.environ.update(original_env)


def test_production_config_missing_supabase_key():
    """Test that ProductionConfig refuses to start if SUPABASE_SERVICE_ROLE_KEY is missing."""
    original_env = dict(os.environ)

    try:
        os.environ['SECRET_KEY'] = 'secure-prod-secret-key-999'
        os.environ['CORS_ORIGINS'] = 'https://admin.school.com'
        os.environ['SUPABASE_URL'] = 'https://validproject.supabase.co'
        os.environ['SUPABASE_SERVICE_ROLE_KEY'] = ''
        with pytest.raises(ValueError, match="SUPABASE_SERVICE_ROLE_KEY environment variable must be"):
            create_app(ProductionConfig)
    finally:
        os.environ.clear()
        os.environ.update(original_env)


def test_development_config_permissive_cors():
    """Test that DevelopmentConfig allows permissive CORS and debug settings."""
    app = create_app(DevelopmentConfig)
    assert app.config['CORS_ORIGINS'] == '*'
    assert app.config['DEBUG'] is True
