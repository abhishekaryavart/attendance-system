import os
import sys
import pytest
from unittest.mock import patch, MagicMock

# Add root directory to sys.path to allow importing desktop_app package
ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from desktop_app.main import app as desktop_app
from desktop_app.config import DesktopConfig


@pytest.fixture
def desktop_client():
    desktop_app.config['TESTING'] = True
    desktop_app.config['SECRET_KEY'] = 'test-desktop-secret-key'
    with desktop_app.test_client() as client:
        yield client


class MockResponse:
    def __init__(self, status_code, json_data, text=""):
        self.status_code = status_code
        self._json_data = json_data
        self.text = text or str(json_data)

    def json(self):
        return self._json_data


def test_desktop_login_super_admin(desktop_client):
    """Verify SUPER_ADMIN login routes to /schools without role dropdown."""
    mock_payload = {
        "status": "success",
        "token": "mock-super-admin-jwt",
        "user": {
            "id": "11111111-1111-1111-1111-111111111111",
            "username": "superadmin",
            "full_name": "Platform Super Admin",
            "role": "SUPER_ADMIN",
            "school_id": None
        }
    }

    with patch('requests.post', return_value=MockResponse(200, mock_payload)):
        res = desktop_client.post('/login', data={'username': 'superadmin', 'password': 'password123'})
        assert res.status_code == 302
        assert res.headers['Location'] == '/schools'

    # Check session
    with desktop_client.session_transaction() as sess:
        assert sess['role'] == 'SUPER_ADMIN'
        assert sess['admin_jwt'] == 'mock-super-admin-jwt'


def test_desktop_login_teacher_admin(desktop_client):
    """Verify TEACHER_ADMIN login routes to / (Dashboard)."""
    mock_payload = {
        "status": "success",
        "token": "mock-teacher-admin-jwt",
        "user": {
            "id": "22222222-2222-2222-2222-222222222222",
            "username": "ngas_admin",
            "full_name": "NGAS Admin",
            "role": "TEACHER_ADMIN",
            "school_id": "00000000-0000-0000-0000-000000000001"
        }
    }

    with patch('requests.post', return_value=MockResponse(200, mock_payload)):
        res = desktop_client.post('/login', data={'username': 'ngas_admin', 'password': 'password123'})
        assert res.status_code == 302
        assert res.headers['Location'] == '/'

    with desktop_client.session_transaction() as sess:
        assert sess['role'] == 'TEACHER_ADMIN'
        assert sess['school_id'] == "00000000-0000-0000-0000-000000000001"


def test_desktop_login_qr_operator(desktop_client):
    """Verify QR_OPERATOR login routes strictly to /qr (QR Display)."""
    mock_payload = {
        "status": "success",
        "token": "mock-qr-operator-jwt",
        "user": {
            "id": "33333333-3333-3333-3333-333333333333",
            "username": "qr_op",
            "full_name": "QR Operator",
            "role": "QR_OPERATOR",
            "school_id": "00000000-0000-0000-0000-000000000001"
        }
    }

    with patch('requests.post', return_value=MockResponse(200, mock_payload)):
        res = desktop_client.post('/login', data={'username': 'qr_op', 'password': 'password123'})
        assert res.status_code == 302
        assert res.headers['Location'] == '/qr'

    with desktop_client.session_transaction() as sess:
        assert sess['role'] == 'QR_OPERATOR'


def test_desktop_login_inactive_school_handling(desktop_client):
    """Verify inactive school login error handling displays exact required message."""
    mock_payload = {
        "error": "school_inactive",
        "message": "Your school account is currently inactive. Please contact the IndicPro administrator."
    }

    with patch('requests.post', return_value=MockResponse(403, mock_payload)):
        res = desktop_client.post('/login', data={'username': 'inactive_admin', 'password': 'password123'})
        assert res.status_code == 200
        assert b"Your school account is currently inactive. Please contact the IndicPro administrator." in res.data


def test_desktop_school_registration_stays_in_app_and_confirms_generated_username(desktop_client):
    login_page = desktop_client.get('/login')
    assert login_page.status_code == 200
    assert b'New School?' in login_page.data
    assert b'Register Your School' in login_page.data

    registration_page = desktop_client.get('/register-school')
    assert registration_page.status_code == 200
    assert b'Back to Sign In' in registration_page.data
    assert b'Requested Teacher Admin Username' not in registration_page.data
    assert b'Confirm Teacher Admin Password' in registration_page.data
    assert b'registration-body' in registration_page.data

    backend_response = MockResponse(201, {
        'school': {
            'school_name': 'New Guru Ashram School', 'school_code': 'NGAS-1001',
            'status': 'INACTIVE', 'approval_status': 'PENDING'
        },
        'admin': {'username': 'NGAS-1001'}
    })
    with patch('requests.post', return_value=backend_response):
        response = desktop_client.post('/register-school', data={
            'school_name': 'New Guru Ashram School', 'contact_person_name': 'Principal',
            'official_email': 'principal@example.test', 'official_phone': '9876543210',
            'address': 'Campus Road', 'city': 'Delhi', 'state': 'Delhi', 'pincode': '110001',
            'admin_password': 'Password123!', 'confirm_admin_password': 'Password123!'
        })

    assert response.status_code == 200
    assert b'NGAS-1001' in response.data
    assert b'Pending Approval' in response.data


def test_desktop_qr_operator_restricted_access(desktop_client):
    """Verify QR_OPERATOR cannot access /schools or /teachers."""
    with desktop_client.session_transaction() as sess:
        sess['admin_jwt'] = 'mock-qr-jwt'
        sess['role'] = 'QR_OPERATOR'

    res_schools = desktop_client.get('/schools')
    assert res_schools.status_code == 302
    assert res_schools.headers['Location'] == '/qr'

    res_teachers = desktop_client.get('/teachers')
    assert res_teachers.status_code == 302
    assert res_teachers.headers['Location'] == '/qr'


def test_desktop_school_management_is_super_admin_only(desktop_client):
    """The School Management page and its data stay out of school-scoped roles."""
    with desktop_client.session_transaction() as sess:
        sess['admin_jwt'] = 'mock-teacher-admin-jwt'
        sess['role'] = 'TEACHER_ADMIN'

    teacher_admin_response = desktop_client.get('/schools')
    assert teacher_admin_response.status_code == 302
    assert teacher_admin_response.headers['Location'] == '/'

    with desktop_client.session_transaction() as sess:
        sess['admin_jwt'] = 'mock-teacher-jwt'
        sess['role'] = 'TEACHER'

    teacher_response = desktop_client.get('/schools')
    assert teacher_response.status_code == 403


def test_desktop_super_admin_school_navigation_is_visible(desktop_client):
    """Sidebar uses the authenticated session role, not an unreliable user payload role."""
    with desktop_client.session_transaction() as sess:
        sess['admin_jwt'] = 'mock-super-jwt'
        sess['role'] = 'SUPER_ADMIN'
        sess['admin_user'] = {'full_name': 'Platform Super Admin', 'role': 'super_admin'}

    with patch('requests.get', return_value=MockResponse(200, {'schools': []})):
        response = desktop_client.get('/schools')

    assert response.status_code == 200
    assert b'School Management' in response.data
    assert b'System Settings' in response.data


def test_desktop_super_admin_proxy_approve(desktop_client):
    """Verify SUPER_ADMIN proxy endpoint for approving schools."""
    with desktop_client.session_transaction() as sess:
        sess['admin_jwt'] = 'mock-super-jwt'
        sess['role'] = 'SUPER_ADMIN'

    mock_resp = MockResponse(200, {"status": "success", "message": "School approved successfully."})
    with patch('requests.post', return_value=mock_resp):
        res = desktop_client.post('/api/desktop/schools/00000000-0000-0000-0000-000000000002/approve')
        assert res.status_code == 200
        assert res.json['message'] == "School approved successfully."


def test_desktop_logout_clears_session(desktop_client):
    """Verify logout completely clears authentication and tenant context."""
    with desktop_client.session_transaction() as sess:
        sess['admin_jwt'] = 'mock-jwt'
        sess['role'] = 'TEACHER_ADMIN'
        sess['school_id'] = '00000000-0000-0000-0000-000000000001'

    res = desktop_client.get('/logout')
    assert res.status_code == 302
    assert res.headers['Location'] == '/login'

    with desktop_client.session_transaction() as sess:
        assert 'admin_jwt' not in sess
        assert 'role' not in sess
        assert 'school_id' not in sess
