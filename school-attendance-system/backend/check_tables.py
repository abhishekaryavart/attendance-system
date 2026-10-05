import os
import psycopg2
from dotenv import load_dotenv

load_dotenv()
raw_url = os.getenv("DATABASE_URL")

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

db_url = fix_db_url(raw_url)

try:
    conn = psycopg2.connect(db_url, connect_timeout=60)
    cur = conn.cursor()
    cur.execute("""
        SELECT table_name 
        FROM information_schema.tables 
        WHERE table_schema = 'public'
    """)
    tables = [r[0] for r in cur.fetchall()]
    print(f"Tables in public schema: {tables}")
except Exception as e:
    print(f"Error: {e}")
