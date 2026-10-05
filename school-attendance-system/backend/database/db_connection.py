import os
import logging
from psycopg2 import pool
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger('school_attendance')

_connection_pool = None

def get_db_url():
    raw_url = os.getenv('DATABASE_URL', '').strip()
    if not raw_url:
        return None
    try:
        scheme_end = raw_url.index('://') + 3
        at_rindex = raw_url.rindex('@')
        userinfo = raw_url[scheme_end:at_rindex]
        rest = raw_url[at_rindex:]
        colon_idx = userinfo.index(':')
        user = userinfo[:colon_idx]
        password = userinfo[colon_idx+1:].replace('@', '%40')
        return raw_url[:scheme_end] + user + ':' + password + rest
    except Exception:
        return raw_url

def init_pool():
    global _connection_pool
    if _connection_pool is None:
        db_url = get_db_url()
        if db_url:
            try:
                _connection_pool = pool.ThreadedConnectionPool(1, 10, db_url, connect_timeout=15)
                logger.info("PostgreSQL ThreadedConnectionPool initialized.")
            except Exception as e:
                logger.error(f"Failed to initialize PostgreSQL pool: {e}")

def get_db_connection():
    global _connection_pool
    if _connection_pool is None:
        init_pool()
    if _connection_pool:
        # Wrap connection in a context manager for easy put_conn
        class ConnectionContext:
            def __init__(self, pool):
                self.pool = pool
                self.conn = None
            def __enter__(self):
                self.conn = self.pool.getconn()
                self.conn.autocommit = True
                return self.conn
            def __exit__(self, exc_type, exc_val, exc_tb):
                if self.conn:
                    self.pool.putconn(self.conn)
        return ConnectionContext(_connection_pool)
    return None

def get_transaction():
    global _connection_pool
    if _connection_pool is None:
        init_pool()
    if _connection_pool:
        class TransactionContext:
            def __init__(self, pool):
                self.pool = pool
                self.conn = None
            def __enter__(self):
                self.conn = self.pool.getconn()
                self.conn.autocommit = False
                return self.conn
            def __exit__(self, exc_type, exc_val, exc_tb):
                if self.conn:
                    if exc_type:
                        self.conn.rollback()
                    else:
                        self.conn.commit()
                    self.pool.putconn(self.conn)
        return TransactionContext(_connection_pool)
    return None

def fetch_all(query, params=None):
    with get_db_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(query, params or ())
            return [dict(r) for r in cur.fetchall()]

def fetch_one(query, params=None):
    with get_db_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(query, params or ())
            res = cur.fetchone()
            return dict(res) if res else None

def execute_query(query, params=None):
    with get_db_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(query, params or ())
            if cur.description:
                return [dict(r) for r in cur.fetchall()]
            return []
