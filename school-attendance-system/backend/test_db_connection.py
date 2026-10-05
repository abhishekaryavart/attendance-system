import os
from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError

# Load environment variables
load_dotenv()

# Get database URL safely (without logging it)
db_url = os.getenv("DATABASE_URL")

if not db_url:
    print("Error: DATABASE_URL not found in environment.")
    exit(1)

try:
    print("Testing connection to PostgreSQL...")
    print(f"Host: {os.getenv('DB_HOST')}, Port: {os.getenv('DB_PORT')}, DB: {os.getenv('DB_NAME')}, User: {os.getenv('DB_USER')}")
    # Engine without echo to avoid printing passwords
    engine = create_engine(db_url)
    connection = engine.connect()
    
    # Run a simple query
    result = connection.execute("SELECT version();").scalar()
    print("Successfully connected to the database!")
    print(f"PostgreSQL version: {result}")
    
    connection.close()
    exit(0)
except OperationalError as e:
    print("Failed to connect to the database.")
    # Log just the error type, avoiding exposing connection string with passwords
    print(f"Error: {e.__class__.__name__} - Could not establish connection.")
    exit(1)
except Exception as e:
    print(f"An unexpected error occurred: {e.__class__.__name__}")
    exit(1)
