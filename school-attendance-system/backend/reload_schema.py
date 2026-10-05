import psycopg2, os
from dotenv import load_dotenv
load_dotenv()
db_url = os.getenv('DATABASE_URL','').replace('yogmath:Abhishekngasonline@#', 'yogmath:Abhishekngasonline%40%23')
conn = psycopg2.connect(db_url)
conn.autocommit = True
cur = conn.cursor()
cur.execute("NOTIFY pgrst, 'reload schema'")
print('Schema reloaded!')
conn.close()
