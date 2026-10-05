import sys, os
from psycopg2 import pool
from dotenv import load_dotenv

load_dotenv()
db_url = os.getenv('DATABASE_URL')
try:
    scheme_end = db_url.index('://') + 3
    at_rindex = db_url.rindex('@')
    userinfo = db_url[scheme_end:at_rindex]
    rest = db_url[at_rindex:]
    colon_idx = userinfo.index(':')
    user = userinfo[:colon_idx]
    password = userinfo[colon_idx+1:].replace('@', '%40')
    db_url = db_url[:scheme_end] + user + ':' + password + rest
except: pass

print(f"URL: {db_url}")
try:
    p = pool.ThreadedConnectionPool(1, 10, db_url, connect_timeout=15)
    print("Pool connected!")
except Exception as e:
    print(f"Pool failed: {e}")
