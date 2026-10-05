"""Apply migration 004 via direct psycopg2 connection."""
import os, sys, re
sys.path.insert(0, os.path.dirname(__file__))
from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(__file__), '.env'))

raw_url = os.getenv('DATABASE_URL', '').strip()
if not raw_url or 'your-' in raw_url:
    print("ERROR: DATABASE_URL not configured."); sys.exit(1)

def fix_db_url(url):
    scheme_end = url.index('://') + 3
    at_rindex = url.rindex('@')
    userinfo = url[scheme_end:at_rindex]
    rest = url[at_rindex:]
    colon_idx = userinfo.index(':')
    user = userinfo[:colon_idx]
    password = userinfo[colon_idx+1:].replace('@', '%40')
    return url[:scheme_end] + user + ':' + password + rest

db_url = fix_db_url(raw_url)

MIGRATION_FILE = os.path.normpath(os.path.join(
    os.path.dirname(__file__), '..', 'database', 'migrations', '004_teachers_school_tenant.sql'
))

sql_full = open(MIGRATION_FILE, encoding='utf-8').read()

import psycopg2

try:
    conn = psycopg2.connect(db_url, connect_timeout=60)
    conn.autocommit = True
    cur = conn.cursor()
    print("Connected to Supabase PostgreSQL.")
except Exception as e:
    print(f"Connection failed: {e}"); sys.exit(1)

# Split into statements preserving DO $$ blocks
def split_sql(text):
    stmts, current, in_dollar = [], [], False
    for line in text.splitlines():
        s = line.strip()
        if s.startswith('--'): continue
        if '$$' in s: in_dollar = not in_dollar
        current.append(line)
        if not in_dollar and s.endswith(';'):
            stmt = '\n'.join(current).strip().rstrip(';')
            if stmt: stmts.append(stmt)
            current = []
    if current:
        stmt = '\n'.join(current).strip().rstrip(';')
        if stmt: stmts.append(stmt)
    return stmts

statements = split_sql(sql_full)
print(f"Applying {len(statements)} statement(s)...\n")

ok, errors = 0, []
for i, stmt in enumerate(statements, 1):
    preview = stmt.replace('\n', ' ')[:90]
    try:
        cur.execute(stmt)
        print(f"  [{i:02d}] OK  — {preview}")
        ok += 1
    except Exception as e:
        err = str(e).strip().replace('\n', ' ')
        if 'already exists' in err.lower() or '42701' in err or '42P07' in err or '42710' in err or '42P16' in err:
            print(f"  [{i:02d}] Already exists (OK) — {preview}")
            ok += 1
        else:
            print(f"  [{i:02d}] FAILED — {preview}\n         {err[:160]}")
            errors.append((i, preview, err))
        try: conn.rollback(); conn.autocommit = True
        except: pass

cur.close(); conn.close()
print(f"\n{'='*60}")
print(f"Result: {ok}/{len(statements)} OK, {len(errors)} failed.")
if not errors:
    print("Migration 004 applied successfully!")
else:
    print("Some statements failed — review above.")
sys.exit(0 if not errors else 1)
