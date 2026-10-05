import psycopg2
from services.supabase_service import get_db_url
db_url = get_db_url()
conn = psycopg2.connect(db_url)
conn.autocommit = True
cur = conn.cursor()
try:
    cur.execute("ALTER TABLE schools ADD COLUMN deactivation_reason TEXT;")
    print("Added deactivation_reason")
except Exception as e:
    print(e)
