import os
import sys
from dotenv import load_dotenv
import psycopg2

sys.path.insert(0, os.path.dirname(__file__))
load_dotenv(os.path.join(os.path.dirname(__file__), '.env'))

raw_url = os.getenv('DATABASE_URL', '').strip()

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

print(f"Connecting to database to verify schema...")
try:
    conn = psycopg2.connect(db_url, connect_timeout=60)
    cur = conn.cursor()
    
    cur.execute("""
        SELECT table_name 
        FROM information_schema.tables 
        WHERE table_schema = 'public'
    """)
    tables = [r[0] for r in cur.fetchall()]
    print("\n--- Tables ---")
    for t in tables:
        print(f" - {t}")
        
    print("\n--- Indexes ---")
    cur.execute("""
        SELECT indexname, indexdef 
        FROM pg_indexes 
        WHERE schemaname = 'public'
    """)
    for r in cur.fetchall():
        print(f" - {r[0]}: {r[1][:50]}...")
        
    print("\n--- Constraints (Check/Foreign) ---")
    cur.execute("""
        SELECT conname, pg_get_constraintdef(c.oid)
        FROM pg_constraint c
        JOIN pg_namespace n ON n.oid = c.connamespace
        WHERE n.nspname = 'public'
    """)
    for r in cur.fetchall():
        print(f" - {r[0]}: {r[1][:50]}...")

    conn.close()
    
    print("\nSchema verification complete.")
except Exception as e:
    print(f"Connection failed: {e}"); sys.exit(1)
