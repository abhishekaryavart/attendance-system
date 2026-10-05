import sys
import os
import json
from dotenv import load_dotenv

os.environ['ENV'] = 'development'
load_dotenv('.env')

from app import create_app
from services.supabase_service import get_supabase_client
from services.audit_service import get_audit_logs

app = create_app()
app.testing = True
client = app.test_client()

def test_audit():
    print("--- 1. Login Failure / Brute Force Test ---")
    for i in range(6):
        r = client.post('/api/admin/login', json={'username': 'admin', 'password': 'wrongpassword'}, headers={'X-Forwarded-For': '192.168.1.100'})
        print(f"Attempt {i+1} : HTTP {r.status_code} | {r.json}")

    print("\n--- 2. Fetch Audit Logs using Supabase DB (Fallback mock bypass) ---")
    status, res = get_audit_logs({})
    logs = res.get('data', [])
    print(f"Found {len(logs)} audit records.")
    
    events = [log['action'] for log in logs]
    print(f"Recent events: {events[:10]}")

    print("\n--- 3. Check specific events ---")
    for event_type in ['LOGIN_FAILED', 'REPEATED_LOGIN_FAILURE', 'INVALID_TOKEN']:
        count = sum(1 for x in logs if x.get('action') == event_type or x.get('event_type') == event_type)
        print(f"{event_type}: {count}")
        
    print("\n--- 4. Verify Password not exposed ---")
    passwords_found = 0
    for log in logs:
        d = log.get('details', {})
        if str(d).find('wrongpassword') != -1 or 'password' in d or 'password_hash' in d:
            passwords_found += 1
    print(f"Password exposures found: {passwords_found}")

if __name__ == '__main__':
    with app.app_context():
        test_audit()
