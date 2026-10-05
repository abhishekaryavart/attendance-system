import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'backend'))

# Assuming create_app is available
try:
    from app import create_app
except ImportError:
    # Handle if factory pattern is not used
    sys.exit("Could not import app. Run tests explicitly or adjust path.")

class PasswordChangeTests(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch
        self.patcher = patch('services.auth_service.get_supabase_client', return_value=None)
        self.patcher.start()
        
        self.app = create_app().test_client()
        from services.auth_service import reset_mock_teachers
        reset_mock_teachers()
        
        # Admin login
        resp = self.app.post('/api/admin/login', json={
            "username": "teacher_admin_ngas",
            "password": "DevTestAdmin123!"
        })
        self.assertEqual(resp.status_code, 200, f"Login failed: {resp.data}")
        self.admin_token = resp.json['token']
        self.admin_headers = {"Authorization": f"Bearer {self.admin_token}"}
        
    def tearDown(self):
        self.patcher.stop()
        from services.auth_service import reset_mock_teachers
        reset_mock_teachers()

    def test_1_change_password_success(self):
        resp = self.app.post('/api/auth/change-password', json={
            "current_password": "DevTestAdmin123!",
            "new_password": "NewStrongPassword123!"
        }, headers=self.admin_headers)
        self.assertEqual(resp.status_code, 200, f"Change password failed: {resp.data}")
        self.assertEqual(resp.json['message'], "Password updated successfully.")

        # Let's try loging back in to verify
        resp2 = self.app.post('/api/admin/login', json={
            "username": "teacher_admin_ngas",
            "password": "NewStrongPassword123!"
        })
        self.assertEqual(resp2.status_code, 200, "Should login with new password")
        
        resp3 = self.app.post('/api/admin/login', json={
            "username": "teacher_admin_ngas",
            "password": "DevTestAdmin123!"
        })
        self.assertEqual(resp3.status_code, 401, "Old password should fail")
        
    def test_2_incorrect_current(self):
        resp = self.app.post('/api/auth/change-password', json={
            "current_password": "WrongPassword123",
            "new_password": "NewStrongPassword123!"
        }, headers=self.admin_headers)
        self.assertEqual(resp.status_code, 401)

    def test_3_short_password(self):
        resp = self.app.post('/api/auth/change-password', json={
            "current_password": "DevTestAdmin123!",
            "new_password": "short"
        }, headers=self.admin_headers)
        self.assertEqual(resp.status_code, 400)

if __name__ == '__main__':
    unittest.main()
