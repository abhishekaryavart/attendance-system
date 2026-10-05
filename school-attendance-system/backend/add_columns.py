import psycopg2, os
from dotenv import load_dotenv
load_dotenv()
db_url = os.getenv('DATABASE_URL','').replace('yogmath:Abhishekngasonline@#', 'yogmath:Abhishekngasonline%40%23')

try:
    conn = psycopg2.connect(db_url)
    conn.autocommit = True
    cur = conn.cursor()

    cur.execute("ALTER TABLE attendance ADD COLUMN IF NOT EXISTS reason VARCHAR(255);")
    cur.execute("ALTER TABLE attendance ADD COLUMN IF NOT EXISTS marked_by VARCHAR(255);")
    print("Schema updated successfully! Added reason and marked_by to attendance table.")

    conn.close()
except Exception as e:
    print(f"Error: {e}")
