import psycopg2
from dotenv import load_dotenv
import os

load_dotenv()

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

conn = psycopg2.connect(db_url)
cur = conn.cursor()

def q(text):
    cur.execute(text)
    return cur.fetchone()[0]

print(f"VERSION: {q('SELECT version()')}")
print(f"DB_NAME: {q('SELECT current_database()')}")
print(f"USER: {q('SELECT current_user')}")
print(f"SERVER_ADDR: {q('SELECT inet_server_addr()')}")
print(f"SERVER_PORT: {q('SELECT inet_server_port()')}")
