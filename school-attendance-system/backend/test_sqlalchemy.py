import os
import urllib.parse
from dotenv import load_dotenv
from sqlalchemy import create_engine

load_dotenv()

db_url = os.getenv("DATABASE_URL")

try:
    print("Testing SQLAlchemy connection...")
    engine = create_engine(db_url)
    with engine.connect() as conn:
        result = conn.execute("SELECT version();").scalar()
    print("SUCCESS: SQLAlchemy connected to PostgreSQL!")
except Exception as e:
    print(f"FAILED to connect:")
    print(str(e))
