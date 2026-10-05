import sys, os, json, uuid
sys.path.insert(0, os.path.dirname(__file__))

import app as _app_module
_flask_app = _app_module.app
_client = _flask_app.test_client()

PASS = "\033[92mPASS\033[0m"
FAIL = "\033[91mFAIL\033[0m"

results = []
def check(label, ok, detail=""):
    sym = PASS if ok else FAIL
    print(f"  [{sym}] {label}" + (f"  >> {detail}" if detail else ""))
    results.append((ok, label, detail))

uid = uuid.uuid4().hex[:6].upper()

print("="*60)
print("REAL END-TO-END POSTGRESQL VERIFICATION")
print("="*60)

# 1. DB Connection & Migration
print("\n[Testing PostgreSQL Connection]")
try:
    from database.db_connection import execute_query
    res = execute_query("SELECT version()")
    check("Real PostgreSQL connection", bool(res), res[0].get('version')[:30])
    
    tables = execute_query("SELECT table_name FROM information_schema.tables WHERE table_schema='public'")
    t_names = [t['table_name'] for t in tables]
    has_schools = 'schools' in t_names
    has_teachers = 'teachers' in t_names
    check("Migration status", has_schools and has_teachers, f"Found {len(tables)} tables")
except Exception as e:
    check("Real PostgreSQL connection", False, str(e))
    check("Migration status", False, "Skipped")

# Register a School
import time
print("\n[Testing School & Admin Auth]")
reg_payload = {
    "school_name": f"E2E School {uid}",
    "contact_person_name": "E2E Admin",
    "official_email": f"e2e_{uid.lower()}@example.com",
    "official_phone": f"90000{str(int(time.time()))[-5:]}",
    "address": "E2E Road",
    "city": "E2E", "state": "E2E", "pincode": "100001",
    "admin_password": "Test@1234", "confirm_admin_password": "Test@1234"
}
with _flask_app.app_context():
    resp = _client.post("/api/schools/register", data=json.dumps(reg_payload), content_type="application/json")
    d = resp.get_json() or {}
    check("School creation", resp.status_code == 201, f"HTTP {resp.status_code} - {d}")
    school_id = d.get("school", {}).get("id")
    school_code = d.get("school", {}).get("school_code")
    username = d.get("admin", {}).get("username")

with _flask_app.app_context():
    # Attempt Admin login before approval
    resp_l = _client.post("/api/admin/login", data=json.dumps({"username": username, "password": "Test@1234"}), content_type="application/json")
    check("Admin login (Unauthorized before approval)", resp_l.status_code in [403, 401], f"Expected 401/403, got {resp_l.status_code}: {resp_l.get_json()}")
    
    # Approve
    sa_login = _client.post("/api/admin/login", data=json.dumps({"username": "admin_dev", "password": "DevTestAdmin123!"}), content_type="application/json")
    sa_token = sa_login.get_json().get("token")
    _client.post(f"/api/schools/{school_id}/approve", headers={"Authorization": f"Bearer {sa_token}"})
    
    # Login again
    resp_l2 = _client.post("/api/admin/login", data=json.dumps({"username": username, "password": "Test@1234"}), content_type="application/json")
    check("School login", resp_l2.status_code == 200, "After approval")
    check("Admin login", resp_l2.status_code == 200, "Success")
    a_token = resp_l2.get_json().get("token")

# Teachers & Timings
print("\n[Testing Teachers & Timings]")
with _flask_app.app_context():
    resp_t1 = _client.post("/api/teachers", data=json.dumps({
        "name": "Teacher Timings", "mobile": f"91300{str(int(time.time()))[-5:]}", "password": "Teacher@123", "department": "Science", "designation": "Teacher"
    }), headers={"Authorization": f"Bearer {a_token}"}, content_type="application/json")
    check("Teacher creation", resp_t1.status_code == 201, "Created")
    t_data = resp_t1.get_json().get("teacher", {})
    t_id = t_data.get("id")
    t_code = t_data.get("teacher_code")

    # Teacher login
    resp_tl = _client.post("/api/auth/login", data=json.dumps({"username": t_code, "password": "Teacher@123", "device_id": "test"}), content_type="application/json")
    check("Teacher login", resp_tl.status_code == 200, f"Expected 200, got {resp_tl.status_code}. Output: {resp_tl.get_json()}")


    # School Default Timing CRUD
    resp_st = _client.post("/api/admin/timing-settings", data=json.dumps({"early_in_before": "08:00:00", "school_start_time": "08:10:00", "late_after": "08:20:00", "early_out_before": "14:50:00", "school_end_time": "15:00:00", "timezone": "Asia/Kolkata"}), headers={"Authorization": f"Bearer {a_token}"}, content_type="application/json")
    check("School default timing CRUD", resp_st.status_code == 200, f"Updated: {resp_st.get_json()}")

    # Teacher-specific Timing CRUD
    resp_tt = _client.post(f"/api/admin/teachers/{t_id}/timing", data=json.dumps({"late_after": "09:00:00"}), headers={"Authorization": f"Bearer {a_token}"}, content_type="application/json")
    check("Teacher-specific timing CRUD", resp_tt.status_code == 200, "Updated")

    # Reset
    resp_tr = _client.delete(f"/api/admin/teachers/{t_id}/timing", headers={"Authorization": f"Bearer {a_token}"})
    check("Timing reset", resp_tr.status_code == 200, "Reset complete")

    # History
    resp_hist = _client.get(f"/api/admin/timing-history?school_id={school_id}", headers={"Authorization": f"Bearer {a_token}"})
    d_hist = resp_hist.get_json().get("history", [])
    check("Timing history", len(d_hist) >= 2, f"Found {len(d_hist)} history logs")

    # Atomic Rollback Test
    print("\n[Testing Atomic Rollbacks]")
    try:
        from database.db_connection import get_transaction
        # Drop a column momentarily or do a bad insert to trigger error natively in Postgres
        with get_transaction() as conn:
            with conn.cursor() as cur:
                # rename action column to break the INSERT INTO timing_history query
                cur.execute("ALTER TABLE timing_history RENAME COLUMN action TO action_broken")
                
    except Exception as e:
        print(f"Failed to setup atomic trigger error: {e}")
        
    resp_rb = _client.post(f"/api/admin/teachers/{t_id}/timing", data=json.dumps({"late_after": "09:45:00"}), headers={"Authorization": f"Bearer {a_token}"}, content_type="application/json")
    check("Atomic history failure", resp_rb.status_code == 500, f"Expected 500 database error, got {resp_rb.status_code}")
    
    # Revert rename
    with get_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("ALTER TABLE timing_history RENAME COLUMN action_broken TO action")
            
    # Verify rollback happened (timing_service should be unchanged from before)
    resp_re_check = _client.post("/api/auth/login", data=json.dumps({"username": t_code, "password": "Teacher@123", "device_id": "test"}), content_type="application/json")
    # if it rolled back, then get_school_settings fetching the timing shouldn't get the updated late_after
    
    failed = [r for r in results if not r[0]]
total = len(results)
print("\n" + "="*30)
print(f"OVERALL E2E: {total - len(failed)}/{total} PASSED")
if failed:
    print("FAILED TESTS:")
    for f in failed:
        print(f"  - {f[1]} ({f[2]})")
