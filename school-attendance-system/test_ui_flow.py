import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'desktop_app'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'backend'))

# We use the backend app client for /api/admin/login and /api/auth/change-password
from backend.app import create_app as create_backend_app
# We use the desktop app client for /change-password, /api/desktop/change-password
from desktop_app.main import app as desktop_app
from backend.services.auth_service import reset_mock_teachers
from unittest.mock import patch

class UIFlowTests(unittest.TestCase):
    def setUp(self):
        self.patcher = patch('backend.services.auth_service.get_supabase_client', return_value=None)
        self.patcher.start()
        
        self.backend = create_backend_app().test_client()
        self.desktop = desktop_app.test_client()
        
        desktop_app.config['TESTING'] = True
        desktop_app.secret_key = 'test-secret'
        # Set API_BASE_URL internally somehow?
        # The desktop app uses API_BASE_URL to call the backend via requests.
        # So calling /api/desktop/change-password internally might fail since it will make an HTTP request over the network.
        # Instead, I'll mock `requests.post` specifically in desktop_app.main to pass it to the backend test_client.
        
        reset_mock_teachers()

    def tearDown(self):
        self.patcher.stop()
        reset_mock_teachers()

    @patch('desktop_app.main.requests.post')
    def test_ui_flow(self, mock_post):
        # We need to simulate the login flow
        # Teacher Admin Login
        class MockResp:
            def __init__(self, json_data, status_code):
                self.json_data = json_data
                self.status_code = status_code
            def json(self):
                return self.json_data

        # 1. Login
        login_res_data = self.backend.post('/api/admin/login', json={
            "username": "teacher_admin_ngas",
            "password": "DevTestAdmin123!"
        }).json
        
        mock_post.return_value = MockResp(login_res_data, 200)

        res = self.desktop.post('/login', data={
            "username": "teacher_admin_ngas",
            "password": "DevTestAdmin123!"
        }, follow_redirects=True)
        self.assertIn(b"Dashboard", res.data)
        self.assertIn(b"Change Password", res.data)

        # 2. Access Change Password Page
        res2 = self.desktop.get('/change-password')
        self.assertEqual(res2.status_code, 200)
        self.assertIn(b"Update Password", res2.data)
        
        # 3. Submit New Password
        # Adjust mock_post to pass the request to the real backend test_client
        def side_effect(url, json=None, headers=None, **kwargs):
            if 'admin/login' in url:
                return MockResp(self.backend.post(url.replace("http://127.0.0.1:5000", ""), json=json).json, 200)
            elif 'change-password' in url:
                bk_resp = self.backend.post('/api/auth/change-password', json=json, headers=headers)
                return MockResp(bk_resp.json, bk_resp.status_code)
            return MockResp({}, 200)

        mock_post.side_effect = side_effect

        with self.desktop.session_transaction() as sess:
            self.assertIn('admin_jwt', sess, "Session JWT missing")

        res3 = self.desktop.post('/api/desktop/change-password', json={
            "current_password": "DevTestAdmin123!",
            "new_password": "NewUiPassword123!"
        })
        self.assertEqual(res3.status_code, 200)
        self.assertEqual(res3.json['message'], "Password updated successfully.")

        # 4. Old password rejected
        bk_fail = self.backend.post('/api/admin/login', json={
             "username": "teacher_admin_ngas",
            "password": "DevTestAdmin123!"
        })
        self.assertEqual(bk_fail.status_code, 401)
        
        # 5. New password accepted
        bk_succ = self.backend.post('/api/admin/login', json={
             "username": "teacher_admin_ngas",
            "password": "NewUiPassword123!"
        })
        self.assertEqual(bk_succ.status_code, 200)
        
    @patch('desktop_app.main.requests.post')
    def test_negative_cases(self, mock_post):
        # Setup login
        bk_resp = self.backend.post('/api/admin/login', json={
            "username": "teacher_admin_ngas",
            "password": "DevTestAdmin123!"
        })
        token = bk_resp.json['token']
        
        def side_effect(url, json=None, headers=None, **kwargs):
            if 'change-password' in url:
                b_resp = self.backend.post('/api/auth/change-password', json=json, headers=headers)
                class MockResp:
                    def __init__(self, d, s):
                        self._d = d
                        self.status_code = s
                    def json(self): return self._d
                return MockResp(b_resp.json, b_resp.status_code)
            
        mock_post.side_effect = side_effect
        
        # Inject cookie
        with self.desktop.session_transaction() as sess:
            sess['admin_jwt'] = token
            
        # Wrong current password
        res = self.desktop.post('/api/desktop/change-password', json={
            "current_password": "WrongPassword!",
            "new_password": "NewUiPassword123!"
        })
        self.assertEqual(res.status_code, 401)
        
        # Too short
        res2 = self.desktop.post('/api/desktop/change-password', json={
            "current_password": "DevTestAdmin123!",
            "new_password": "too"
        })
        self.assertEqual(res2.status_code, 400)
        
        
if __name__ == '__main__':
    unittest.main()
