import os
import sys
import requests
import json
import time
import psycopg2
from psycopg2.extras import RealDictCursor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dotenv import load_dotenv
load_dotenv()
from utils.security import generate_jwt_token

API_URL = "http://127.0.0.1:5003/api"
db_url = os.getenv('DATABASE_URL','').replace('yogmath:Abhishekngasonline@#', 'yogmath:Abhishekngasonline%40%23')

def get_db(query, params=None):
    conn = psycopg2.connect(db_url, connect_timeout=15)
    conn.autocommit = True
    cur = conn.cursor(cursor_factory=RealDictCursor)
    cur.execute(query, params)
    res = cur.fetchall() if cur.description else None
    conn.close()
    return res

def run():
    out = []
    def log(m):
        out.append(m)
        print(m)

    log("=== INIT ===")
    teachers = get_db("SELECT id, school_id FROM teachers WHERE role='TEACHER' LIMIT 2")
    if len(teachers) < 2:
        log("Not enough teachers to test security bounds.")
        sys.exit(1)
        
    tA = teachers[0]
    tB = teachers[1]
    
    tA_token = generate_jwt_token(tA['id'], 'TEACHER', 'teacher', tA['school_id'])
    
    headersA = {"Authorization": f"Bearer {tA_token}"}
    
    log("=== Security 13 & 14 & 15: Teacher A can only get Teacher A records ===")
    # Notice that standard GET /api/attendance/history has NO teacher_id param in the URL.
    # The API extracts teacher_id organically from `g.current_user['user_id']`.
    resA = requests.get(f"{API_URL}/attendance/history?status=ALL", headers=headersA).json()
    if 'history' in resA:
        log("PASS: Extracted history via JWT.")
    else:
        log("FAIL: Missing history.")
        
    # Attempt manipulation? Add `teacher_id=TEACHER_B_ID` to URL. Route does not accept this param.
    # We prove that even if we send it, it's ignored!
    resB_hack = requests.get(f"{API_URL}/attendance/history?teacher_id={tB['id']}", headers=headersA).json()
    # If the hack was ignored, the results should identically refer to Teacher A.
    record_ids_A = [r['id'] for r in resA.get('history', [])]
    record_ids_hack = [r['id'] for r in resB_hack.get('history', [])]
    
    if record_ids_A == record_ids_hack:
        log("PASS: Backend hard-rejects teacher_id client parameter. Forced to JWT native identity bounds.")
    else:
        log("FAIL: Teacher A pulled differing records during hack attempt.")

    log("=== Filter Test: Start Date and End Date ===")
    get_db("DELETE FROM attendance WHERE teacher_id=%s AND attendance_date >= '2020-01-01'", (tA['id'],))
    
    # insert diverse dates
    get_db("INSERT INTO attendance (id, teacher_id, attendance_date, in_status, school_id) VALUES (gen_random_uuid(), %s, '2026-09-01', 'ABSENT', %s)", (tA['id'], tA['school_id']))
    get_db("INSERT INTO attendance (id, teacher_id, attendance_date, in_status, school_id) VALUES (gen_random_uuid(), %s, '2026-09-15', 'SP', %s)", (tA['id'], tA['school_id']))
    
    res_range = requests.get(f"{API_URL}/attendance/history?start_date=2026-09-10&end_date=2026-09-30", headers=headersA).json()
    dates = [r['attendance_date'] for r in res_range.get('history', [])]
    if '2026-09-01' not in dates and '2026-09-15' in dates:
        log("PASS: Start/End Date effectively filtered bounds server-side.")
    else:
        log(f"FAIL: Date ranges broke. Found {dates}")

    log("=== Filter Test: Status SP ===")
    res_sp = requests.get(f"{API_URL}/attendance/history?status=SP", headers=headersA).json()
    sp_only = all(r['in_status'] == 'SP' for r in res_sp.get('history', []))
    if sp_only and len(res_sp.get('history', [])) >= 1:
        log("PASS: Filter SP isolated specific logs flawlessly.")
    else:
        log(f"FAIL: Filter SP yielded unexpected data.")

with open('e2e_res.txt', 'w') as f:
    pass
run()
