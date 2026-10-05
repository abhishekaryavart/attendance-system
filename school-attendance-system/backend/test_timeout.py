import os
import psycopg2
from dotenv import load_dotenv

load_dotenv()

db_host = os.getenv("DB_HOST", "127.0.0.1")
db_port = os.getenv("DB_PORT", "15432")
db_name = os.getenv("DB_NAME", "attendance_db")
db_user = os.getenv("DB_USER", "yogmath")
db_password = os.getenv("DB_PASSWORD")

try:
    print("Testing kwargs timeout=5...")
    conn = psycopg2.connect(
        host=db_host,
        port=db_port,
        dbname=db_name,
        user=db_user,
        password=db_password,
        connect_timeout=5
    )
    print("SUCCESS")
except Exception as e:
    print(f"FAILED: {str(e)}")
