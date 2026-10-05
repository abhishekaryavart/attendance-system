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

try:
    conn = psycopg2.connect(db_url, connect_timeout=60)
    conn.autocommit = True
    cur = conn.cursor()
except Exception as e:
    print(f"Connection failed: {e}"); sys.exit(1)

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

def run_sql_file(filepath):
    print(f"\n--- Applying {os.path.basename(filepath)} ---")
    sql_full = open(filepath, encoding='utf-8').read()
    statements = split_sql(sql_full)
    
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
    
    if errors:
        print(f"!!! Error applying {os.path.basename(filepath)}. Stopping.")
        sys.exit(1)
    return ok, len(errors)

base_dir = os.path.normpath(os.path.join(os.path.dirname(__file__), '..', 'database'))

# 1. Run schema.sql
run_sql_file(os.path.join(base_dir, 'schema.sql'))

# 2. Run migrations
migrations_dir = os.path.join(base_dir, 'migrations')
files = sorted([f for f in os.listdir(migrations_dir) if f.endswith('.sql')])

for mfile in files:
    run_sql_file(os.path.join(migrations_dir, mfile))

cur.close(); conn.close()
print(f"\nAll migrations applied successfully!")
