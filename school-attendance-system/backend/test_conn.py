import os
import psycopg2
from dotenv import load_dotenv

load_dotenv()

# Build the connection string using keyword arguments instead of URL to avoid parsing issues
# with special characters in the password.

db_host = os.getenv("DB_HOST", "127.0.0.1")
db_port = os.getenv("DB_PORT", "15432")
db_name = os.getenv("DB_NAME", "attendance_db")
db_user = os.getenv("DB_USER", "yogmath")
db_password = os.getenv("DB_PASSWORD")

try:
    print(f"Testing direct connection to PostgreSQL...")
    print(f"Host: {db_host}, Port: {db_port}, DB: {db_name}, User: {db_user}")
    
    conn = psycopg2.connect(
        host=db_host,
        port=db_port,
        dbname=db_name,
        user=db_user,
        password=db_password,
        connect_timeout=10
    )
    
    cur = conn.cursor()
    cur.execute("SELECT version();")
    version = cur.fetchone()
    print("SUCCESS: Connected to PostgreSQL!")
    print(f"PostgreSQL version: {version[0]}")
    
    cur.close()
    conn.close()
except Exception as e:
    print(f"FAILED to connect:")
    print(str(e))
