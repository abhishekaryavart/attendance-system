import os
import sys
import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
load_dotenv()

from app import app
from services.supabase_service import reset_supabase_client

db_url = os.getenv('DATABASE_URL','').replace('yogmath:Abhishekngasonline@#', 'yogmath:Abhishekngasonline%40%23')

def execute_sql(query, params=None, fetch=False, retries=5):
    import time
    last_err = None
    for _ in range(retries):
        try:
            conn = psycopg2.connect(db_url, connect_timeout=15)
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute(query, params)
            data = None
            if fetch:
                data = cur.fetchall()
            conn.commit()
            conn.close()
            return data
        except Exception as e:
            last_err = e
            time.sleep(1)
    raise last_err

def run_test():
    with open("results.txt", "w") as out:
        def log(msg):
            print(msg)
            out.write(str(msg) + "\n")
            out.flush()
            
        try:
            teachers = execute_sql("SELECT id, school_id FROM teachers LIMIT 1", fetch=True)
            t_id, s_id = teachers[0]['id'], teachers[0]['school_id']
            target_date = "2026-09-26"
            
            # Ensure 1 ABSENT record
            execute_sql("DELETE FROM attendance WHERE teacher_id=%s AND attendance_date=%s", (t_id, target_date))
            att_id = 'e0000000-0000-0000-0000-ab5e87000001'
            execute_sql("INSERT INTO attendance (id, school_id, teacher_id, attendance_date, in_status) VALUES (%s, %s, %s, %s, 'ABSENT')", (att_id, s_id, t_id, target_date))
            
            before = execute_sql("SELECT id, in_status, reason, marked_by FROM attendance WHERE id=%s", (att_id,), True)[0]
            log(f"BEFORE: ID={before['id']}, status={before['in_status']}, reason={before['reason']}")
            
            with app.test_client() as client:
                with client.session_transaction() as sess:
                    sess['admin_jwt'] = "fake_jwt"
                    sess['role'] = "SUPER_ADMIN"
                    sess['admin_user'] = {"user_id": "a0000000-0000-0000-0000-000000000001"}
                    sess['school_id'] = s_id
                    
                reset_supabase_client()
                resp1 = client.post("/api/admin/attendance/special", json={
                    "teacher_id": t_id, "attendance_date": target_date, "reason": "Sunday Duty"
                })
                log(f"CONFLICT EXPECTED: {resp1.status_code} - {resp1.get_json()}")
                
                reset_supabase_client()
                resp2 = client.post("/api/admin/attendance/special", json={
                    "teacher_id": t_id, "attendance_date": target_date, "reason": "Sunday Duty", "confirm_overwrite": True
                })
                log(f"CONFIRMED EXPECTED: {resp2.status_code} - {resp2.get_json()}")
                
                # Protect PRESENT
                execute_sql("UPDATE attendance SET in_status='PRESENT' WHERE id=%s", (att_id,))
                reset_supabase_client()
                resp3 = client.post("/api/admin/attendance/special", json={
                    "teacher_id": t_id, "attendance_date": target_date, "reason": "Test", "confirm_overwrite": True
                })
                log(f"PRESENT PROTECTED: {resp3.status_code} - {resp3.get_json()}")
                
                after = execute_sql("SELECT id, in_status, reason, marked_by FROM attendance WHERE id=%s", (att_id,), True)[0]
                log(f"AFTER: {after}")
                
                all_recs = execute_sql("SELECT id FROM attendance WHERE teacher_id=%s AND attendance_date=%s", (t_id, target_date), True)
                log(f"TOTAL RECORDS: {len(all_recs)}")
                
                audit = execute_sql("SELECT action, details FROM audit_logs WHERE user_id='a0000000-0000-0000-0000-000000000001' ORDER BY created_at DESC LIMIT 1", fetch=True)
                if audit:
                    log(f"AUDIT LOG: {audit[0]['action']}")
                    
        except Exception as e:
            log(f"ERROR: {e}")

if __name__ == "__main__":
    run_test()
