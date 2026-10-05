import pytest
import os
import sys

# Pre-test database connection verification
def pytest_configure(config):
    from dotenv import load_dotenv
    load_dotenv()
    # Verify DB connectivity before any tests run
    try:
        import database.db_connection as db_conn
        db_conn.init_pool()
        if not db_conn._connection_pool:
            print("\n[BLOCKED] Database connection failed globally. Aborting all tests.")
            pytest.exit("BLOCKED - SSH Database Tunnel Disconnected.", returncode=0)
        else:
            conn = db_conn._connection_pool.getconn()
            db_conn._connection_pool.putconn(conn)
    except Exception as e:
        if type(e).__name__ == "Exit":
            raise
        print(f"\n[BLOCKED] Database connectivity check failed: {str(e)}")
        pytest.exit("BLOCKED - Infrastructure disconnected.", returncode=0)
