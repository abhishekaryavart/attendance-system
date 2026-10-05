import sys
import os
import json
import uuid
import time
from dotenv import load_dotenv

os.environ['ENV'] = 'development'
load_dotenv('.env')

from app import create_app
from services.supabase_service import get_supabase_client
from services.audit_service import get_audit_logs

app = create_app()
app.testing = True

def print_audit_record(label, event_type, details=None):
    status, payload = get_audit_logs({'limit': 5})
    logs = payload.get('data', [])
    for log in logs:
        if log['action'] == event_type or (details and str(details) in str(log['details'])):
            print(f"[{label}] ✔ FOUND! ID: {log['id']} | Action: {log['action']} | Result: {log['result']} | SysID: {log.get('system_id')}")
            return log
    print(f"[{label}] ❌ NOT FOUND: {event_type}")
    return None

def verify_all():
    client = app.test_client()
    
    # 1. Failed Login & Brute Force
    print("\n--- Testing Authentication & Brute Force ---")
    for i in range(5):
        client.post('/api/admin/login', json={'username': 'admin', 'password': 'wrong'}, headers={'X-Forwarded-For': '10.0.0.99'})
    r = client.post('/api/admin/login', json={'username': 'admin', 'password': 'wrong'}, headers={'X-Forwarded-For': '10.0.0.99'})
    print(f"Brute force response HTTP: {r.status_code}")
    
    print_audit_record("LOGIN_FAILED", "LOGIN_FAILED")
    print_audit_record("BRUTE_FORCE", "REPEATED_LOGIN_FAILURE")
    
    # 2. VALID LOGIN
    # Need a valid login to get JWT for the remaining tests.
    r_success = client.post('/api/admin/login', json={'username': 'superadmin', 'password': 'superpassword'})
    # I don't know the exact credentials, so I'll generate a valid JWT manually using security.py
    with app.app_context():
        from utils.security import generate_jwt_token
        super_token = generate_jwt_token("a0000000-0000-0000-0000-000000001001", "SUPER_ADMIN", "ADMIN")
        teacher_admin_token = generate_jwt_token("t0000000-0000-0000-0000-000000002002", "TEACHER_ADMIN", "ADMIN", school_id="a0000000-0000-0000-0000-000000001001")
    
    super_headers = {'Authorization': f'Bearer {super_token}'}
    ta_headers = {'Authorization': f'Bearer {teacher_admin_token}'}

    # 3. Security Telemetry
    print("\n--- Testing Security Telemetry (Tokens & Cross-tenant) ---")
    client.get('/api/admin/notifications/history', headers={'Authorization': 'Bearer INVALID.TOKEN.123'})
    print_audit_record("INVALID_TOKEN", "INVALID_TOKEN")
    
    r_forbid = client.get('/api/admin/notifications/history', headers=ta_headers)
    print(f"Teacher Admin hitting Super Admin route HTTP: {r_forbid.status_code}")
    print_audit_record("FORBIDDEN_ACCESS", "FORBIDDEN_ACCESS")
    
    # 4. Password Change (Using teacher admin route)
    print("\n--- Testing Password Change ---")
    client.post('/api/teachers/T-1234/reset-password', json={'new_password': 'newpassword123'}, headers=ta_headers)
    print_audit_record("PASSWORD_CHANGED", "PASSWORD_CHANGED")

    # 5. Notifications
    print("\n--- Testing Notifications ---")
    client.post('/api/admin/notifications/send', json={
        "school_scope": "ALL",
        "recipient_type": "TEACHER_ADMINS",
        "title": "Audit Test",
        "message": "Testing..."
    }, headers=super_headers)
    print_audit_record("NOTIFICATION", "NOTIFICATION_SENT")

if __name__ == '__main__':
    with app.app_context():
        verify_all()
