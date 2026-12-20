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
    """Test GET /api/db/health when PostgreSQL DATABASE_URL is missing."""
    reset_supabase_client()
    original_env = dict(os.environ)
    try:
        os.environ['DATABASE_URL'] = ''
        os.environ['SUPABASE_URL'] = ''
        os.environ['SUPABASE_SERVICE_ROLE_KEY'] = ''
        app = create_app(TestingConfig)
        app.config['DATABASE_URL'] = ''
        app.config['SUPABASE_URL'] = ''
        app.config['SUPABASE_SERVICE_ROLE_KEY'] = ''

        with app.test_client() as test_client:
            response = test_client.get('/api/db/health')
            assert response.status_code == 503

            json_data = response.get_json()
            assert json_data is not None
            assert json_data['status'] == "error"

            response_str = str(json_data).lower()
            assert 'service_role' not in response_str
            assert 'password' not in response_str
    finally:
        os.environ.clear()
        os.environ.update(original_env)
        reset_supabase_client()


def test_db_health_connected():
    """Test GET /api/db/health when PostgreSQL connection succeeds."""
    reset_supabase_client()

    mock_cur = MagicMock()
    mock_cur.fetchone.return_value = (1,)
    mock_conn = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cur
    mock_pool = MagicMock()
    mock_pool.closed = False
    mock_pool.getconn.return_value = mock_conn

    original_env = dict(os.environ)
    try:
        os.environ['DATABASE_URL'] = 'postgresql://yogmath:secret@127.0.0.1:5432/attendance_db'
        with patch('services.supabase_service.init_pool') as mock_init, \
             patch('services.supabase_service._connection_pool', mock_pool):
            mock_init.return_value = None
            app = create_app(TestingConfig)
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


def test_db_health_unavailable():
    """Test GET /api/db/health when PostgreSQL raises a connection error."""
    reset_supabase_client()

    mock_pool = MagicMock()
    mock_pool.closed = False
    mock_pool.getconn.side_effect = Exception("Connection refused / database offline")

    original_env = dict(os.environ)
    try:
        os.environ['DATABASE_URL'] = 'postgresql://yogmath:secret@127.0.0.1:5432/attendance_db'
        with patch('services.supabase_service.init_pool', return_value=None), \
             patch('services.supabase_service._connection_pool', mock_pool):
            app = create_app(TestingConfig)
            with app.test_client() as test_client:
                response = test_client.get('/api/db/health')
                assert response.status_code == 503
                json_data = response.get_json()
                assert json_data['status'] == "error"
                assert 'postgresql://' not in str(json_data).lower()
    finally:
        os.environ.clear()
        os.environ.update(original_env)
        reset_supabase_client()


def test_production_config_missing_secret_key():
    """Test that ProductionConfig refuses to start if SECRET_KEY is missing or default."""
    original_env = dict(os.environ)

    try:
        os.environ['SECRET_KEY'] = ''
        os.environ['CORS_ORIGINS'] = 'https://erp.indicpro.com'
        os.environ['DATABASE_URL'] = 'postgresql://yogmath:secret@127.0.0.1:5432/attendance_db'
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
        os.environ['DATABASE_URL'] = 'postgresql://yogmath:secret@127.0.0.1:5432/attendance_db'
        with pytest.raises(ValueError, match="CORS_ORIGINS must be set to explicit trusted domains"):
            create_app(ProductionConfig)
    finally:
        os.environ.clear()
        os.environ.update(original_env)


def test_production_config_missing_or_invalid_database_url():
    """Test that ProductionConfig refuses to start without a valid PostgreSQL DATABASE_URL."""
    original_env = dict(os.environ)

    try:
        os.environ['SECRET_KEY'] = 'secure-prod-secret-key-999'
        os.environ['CORS_ORIGINS'] = 'https://erp.indicpro.com'
        os.environ['SUPABASE_URL'] = ''
        os.environ['SUPABASE_SERVICE_ROLE_KEY'] = ''
        os.environ['DATABASE_URL'] = ''
        with pytest.raises(ValueError, match="DATABASE_URL environment variable must be"):
            create_app(ProductionConfig)
    finally:
        os.environ.clear()
        os.environ.update(original_env)


def test_production_config_allows_postgresql_without_supabase():
    """Test that ProductionConfig supports PostgreSQL-only setup without Supabase credentials."""
    original_env = dict(os.environ)

    try:
        os.environ['SECRET_KEY'] = 'secure-prod-secret-key-999'
        os.environ['CORS_ORIGINS'] = 'https://erp.indicpro.com'
        os.environ['DATABASE_URL'] = 'postgresql://yogmath:secret@127.0.0.1:5432/attendance_db'
        os.environ['SUPABASE_URL'] = ''
        os.environ['SUPABASE_SERVICE_ROLE_KEY'] = ''
        with patch('app.get_supabase_client', return_value=object()):
            prod_app = create_app(ProductionConfig)
            assert prod_app.config['DEBUG'] is False
            assert prod_app.config['TESTING'] is False
            assert prod_app.config['DATABASE_URL'].startswith('postgresql://')
    finally:
        os.environ.clear()
        os.environ.update(original_env)


def test_development_config_permissive_cors(monkeypatch):
    """Test that DevelopmentConfig allows permissive CORS and debug settings."""
    monkeypatch.setattr(DevelopmentConfig, 'CORS_ORIGINS', '*')
    app = create_app(DevelopmentConfig)
    assert app.config['CORS_ORIGINS'] == '*'
    assert app.config['DEBUG'] is True
