import os
import sys
import psycopg2
from dotenv import load_dotenv

load_dotenv()
db_url = os.getenv('DATABASE_URL', '')

if not db_url:
    print("Diagnostic Error: DATABASE_URL not found in .env")
    sys.exit(1)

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

print("Attempting to connect to PostgreSQL...")
try:
    conn = psycopg2.connect(db_url, connect_timeout=15)
    print("SUCCESS: Connection to PostgreSQL is established.")
    conn.close()
    sys.exit(0)
except Exception as e:
    err = str(e).strip()
    print("--------------------------------------------------")
    print("DIAGNOSTIC ERROR: CONNECTION BLOCKED")
    print(f"Exception: {err}")
    if "translate host name" in err and "Name or service not known" in err:
        print("\nReason: DNS resolution failed for the Supabase database host.")
        print("This is typically caused by Supabase deprecating IPv4 addresses for direct DB connections (port 5432).")
        print("The direct db.*.supabase.co host now only resolves to an IPv6 address (AAAA record).")
        print("Since the current environment does not route IPv6 or lacks an IPv6 global address, psycopg2 cannot translate the hostname.")
    else:
        print("\nReason: Network connectivity or authentication issue.")
    print("--------------------------------------------------")
    sys.exit(1)
