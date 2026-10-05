import sys
import psycopg2
from dotenv import load_dotenv
import os

load_dotenv()
db_url = os.getenv('DATABASE_URL', '')

def fix_db_url(url):
    try:
        scheme_end = url.index('://') + 3
        at_rindex = url.rindex('@')
        userinfo = url[scheme_end:at_rindex]
        rest = url[at_rindex:]
        colon_idx = userinfo.index(':')
        user = userinfo[:colon_idx]
        password = userinfo[colon_idx+1:].replace('@', '%40')
        return url[:scheme_end] + user + ':' + password + rest
    except Exception:
        return url

db_url = fix_db_url(db_url)
conn = psycopg2.connect(db_url)
cur = conn.cursor()

cur.execute("""
    SELECT a.id, a.teacher_id, t.name, a.attendance_date, a.in_status, a.reason, a.marked_by
    FROM attendance a
    JOIN teachers t ON a.teacher_id = t.id
    WHERE a.in_status = 'ABSENT'
    LIMIT 1;
""")
res = cur.fetchone()
if res:
    print(f"FOUND: ID={res[0]}, TeacherID={res[1]}, Name={res[2]}, Date={res[3]}, Status={res[4]}, Reason={res[5]}, MarkedBy={res[6]}")
    
    # Also verify exactly ONE record for this teacher/date
    cur.execute("SELECT count(*) FROM attendance WHERE teacher_id=%s AND attendance_date=%s", (res[1], res[3]))
    count = cur.fetchone()[0]
    print(f"Total records for this teacher/date: {count}")
else:
    print("NOT FOUND")
conn.close()
