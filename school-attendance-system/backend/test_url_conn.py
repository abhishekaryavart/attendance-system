import os
import psycopg2
from dotenv import load_dotenv

load_dotenv()
db_url = os.getenv("DATABASE_URL")
print(f"DATABASE_URL len: {len(db_url)}")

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

fixed_url = fix_db_url(db_url)
print(f"Fixed URL parsed as: {fixed_url.replace('yogmath', '***')[:40]}...") # Masked

try:
    conn = psycopg2.connect(fixed_url, connect_timeout=5)
    print("SUCCESS")
except Exception as e:
    print(f"Failed with URL connect: {str(e)}")
