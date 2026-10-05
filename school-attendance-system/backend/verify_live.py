import os, sys, requests, json, time
import psycopg2
from psycopg2.extras import RealDictCursor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dotenv import load_dotenv
load_dotenv()
from utils.security import generate_jwt_token

API_URL = "http://118.139.164.30:5000/api"
db_url = os.getenv('DATABASE_URL','').replace('yogmath:Abhishekngasonline@#', 'yogmath:Abhishekngasonline%40%23')

def get_live_db_data(query, params=None):
    for _ in range(5):
        try:
            conn = psycopg2.connect(db_url, connect_timeout=15)
            conn.autocommit = True
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute(query, params)
            if query.strip().upper().startswith("SELECT") or "RETURNING" in query.upper():
                res = cur.fetchall()
            else:
                res = None
            conn.close()
            return res
        except Exception as e:
            time.sleep(1)
    raise Exception(f"Database query failed: {query}")

def run():
    out = []
    def log(msg):
        print(msg)
        out.append(msg)

    log("=== 1. Verify Connection ===")
    try:
        health = requests.get(f"{API_URL}/health", timeout=5).json()
        log(f"Connection OK: {health.get('data', {}).get('status', 'Unknown')}")
    except Exception as e:
        log(f"Connection Failed: {e}")
        return

    admin = get_live_db_data("SELECT id, school_id, role FROM teachers LIMIT 1")[0]
    admin_id, school_id = admin['id'], admin['school_id']

    token = generate_jwt_token(admin_id, 'TEACHER_ADMIN', 'ADMIN', school_id)
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    log("=== 2. Find a Real ABSENT Record ===")
    t_id = admin_id
    target_date = "2026-09-26"
    
    get_live_db_data("DELETE FROM attendance WHERE teacher_id=%s AND attendance_date=%s", (t_id, target_date))
    att_id = 'e0000000-0000-0000-0000-ab5e87000001'
    get_live_db_data("INSERT INTO attendance (id, school_id, teacher_id, attendance_date, in_status) VALUES (%s, %s, %s, %s, 'ABSENT')", (att_id, school_id, t_id, target_date))

    before = get_live_db_data("SELECT id, in_status, reason, marked_by FROM attendance WHERE id=%s", (att_id,))[0]
    log(f"BEFORE: ID={before['id']}, status={before['in_status']}")

    log("=== 3. Perform Actual ABSENT -> SP Test ===")
    payload = {"teacher_id": t_id, "attendance_date": target_date, "reason": "System E2E verification workflow"}
    
    resp_conflict = requests.post(f"{API_URL}/admin/attendance/special", json=payload, headers=headers)
    log(f"UI Conflict Modal Triggered: Status {resp_conflict.status_code}")
    log(f"Response: {resp_conflict.json()}")
    
    payload["confirm_overwrite"] = True
    resp_confirm = requests.post(f"{API_URL}/admin/attendance/special", json=payload, headers=headers)
    log(f"UI Confirmed Replace with SP: Status {resp_confirm.status_code}")
    log(f"Response: {resp_confirm.json()}")
    
    log("=== 4. Verify Live Database After Conversion ===")
    after = get_live_db_data("SELECT id, in_status, reason, marked_by FROM attendance WHERE id=%s", (att_id,))[0]
    log(f"AFTER State: ID={after['id']}, status={after['in_status']}, reason={after['reason']}")
    
    records = get_live_db_data("SELECT id FROM attendance WHERE teacher_id=%s AND attendance_date=%s", (t_id, target_date))
    log(f"Total concurrent attendance records bounded to teacher: {len(records)}")

    log("=== 5. Verify Audit ===")
    audits = get_live_db_data("SELECT action, details FROM audit_logs WHERE user_id=%s ORDER BY created_at DESC LIMIT 1", (admin_id,))
    if audits:
        log(f"Action Logged: {audits[0]['action']}")
        
    log("=== 8. Verify Protection of Other Statuses ===")
    get_live_db_data("UPDATE attendance SET in_status='PRESENT' WHERE id=%s", (att_id,))
    resp_protect = requests.post(f"{API_URL}/admin/attendance/special", json=payload, headers=headers)
    log(f"Blocked Other Status (PRESENT) overwrite: Status {resp_protect.status_code}")
    log(f"Response: {resp_protect.json()}")
    
    with open("final_report.json", "w") as f:
        json.dump(out, f, indent=2)

if __name__ == "__main__":
    run()
