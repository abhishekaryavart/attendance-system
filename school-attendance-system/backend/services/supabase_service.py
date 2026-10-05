import os
import logging
from psycopg2 import pool
from psycopg2.extras import RealDictCursor, Json
from flask import current_app
import json
from datetime import time, date, datetime

def _json_default(obj):
    if isinstance(obj, (time, date, datetime)):
        return obj.isoformat()
    raise TypeError(f"Type {type(obj)} not serializable")

def CustomJson(obj):
    return Json(obj, dumps=lambda o: json.dumps(o, default=_json_default))


logger = logging.getLogger('school_attendance')

_connection_pool = None

def get_db_url():
    raw_url = os.getenv('DATABASE_URL', '').strip()
    if not raw_url:
        if current_app:
            raw_url = current_app.config.get('DATABASE_URL', '')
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

def _is_pool_alive() -> bool:
    """Check if the current pool can actually hand out a connection."""
    global _connection_pool
    if _connection_pool is None or _connection_pool.closed:
        return False
    try:
        conn = _connection_pool.getconn()
        _connection_pool.putconn(conn)
        return True
    except Exception:
        return False

def init_pool(force_recreate: bool = False):
    global _connection_pool
    # Recreate if forced, closed, or broken
    if force_recreate or _connection_pool is None or not _is_pool_alive():
        if _connection_pool is not None:
            try:
                _connection_pool.closeall()
            except Exception:
                pass
            _connection_pool = None
        db_url = get_db_url()
        if db_url:
            try:
                _connection_pool = pool.ThreadedConnectionPool(1, 10, db_url, connect_timeout=15)
                logger.info("PostgreSQL connection pool (re)created successfully.")
            except Exception as e:
                logger.error(f"PostgreSQL init failed: {e}")

class DictObj(dict):
    """Wrapper to make dict accept attribute access for compatibility."""
    def __getattr__(self, name):
        if name in self:
            return self[name]
        raise AttributeError(name)

class PostgrestResponse:
    def __init__(self, data=None, count=None):
        # Data is a list of DictObj
        self.data = [DictObj(d) for d in data] if data is not None else []
        self.count = count

class QueryBuilder:
    def __init__(self, table_name, pool):
        self.table_name = table_name
        self.pool = pool
        self.action = None
        self.select_cols = "*"
        self.where_clauses = []
        self.where_params = []
        self.order_by = None
        self.limit_val = None
        self.offset_val = None
        self.data_payload = None

    def select(self, cols="*", count=None):
        self.action = 'select'
        self.select_cols = cols
        # count logic could be exact, but we'll ignore for simple implementation or just return it length
        return self

    def insert(self, data):
        self.action = 'insert'
        self.data_payload = data
        return self

    def update(self, data):
        self.action = 'update'
        self.data_payload = data
        return self

    def delete(self):
        self.action = 'delete'
        return self

    def eq(self, column, value):
        self.where_clauses.append(f"{column} = %s")
        self.where_params.append(value)
        return self

    def gte(self, column, value):
        self.where_clauses.append(f"{column} >= %s")
        self.where_params.append(value)
        return self

    def lte(self, column, value):
        self.where_clauses.append(f"{column} <= %s")
        self.where_params.append(value)
        return self

    def in_(self, column, values):
        if not values:
            self.where_clauses.append("1=0")
        else:
            placeholders = ",".join(["%s"] * len(values))
            self.where_clauses.append(f"{column} IN ({placeholders})")
            self.where_params.extend(values)
        return self

    def order(self, column, desc=False):
        self.order_by = f"{column} {'DESC' if desc else 'ASC'}"
        return self

    def limit(self, max_rows):
        self.limit_val = max_rows
        return self

    def range(self, start, end):
        self.limit_val = end - start + 1
        self.offset_val = start
        return self

    def execute(self):
        # Generate raw SQL
        if not self.pool:
            raise Exception("No database connection pool configured.")
            
        sql = ""
        params = []
        
        if self.action == 'select':
            sql = f"SELECT {self.select_cols} FROM {self.table_name}"
            if self.where_clauses:
                sql += " WHERE " + " AND ".join(self.where_clauses)
                params.extend(self.where_params)
            if self.order_by:
                sql += f" ORDER BY {self.order_by}"
            if self.limit_val is not None:
                sql += f" LIMIT {self.limit_val}"
            if self.offset_val is not None:
                sql += f" OFFSET {self.offset_val}"
                
        elif self.action == 'insert':
            if isinstance(self.data_payload, dict):
                self.data_payload = [self.data_payload]
            if not self.data_payload:
                return PostgrestResponse(data=[])
            
            # Simple bulk insert assumes all dicts have same keys
            keys = list(self.data_payload[0].keys())
            cols = ", ".join(keys)
            vals = ", ".join(["%s"] * len(keys))
            sql = f"INSERT INTO {self.table_name} ({cols}) VALUES "
            
            val_strings = []
            for row in self.data_payload:
                val_strings.append(f"({vals})")
                for k in keys:
                    v = row.get(k)
                    params.append(CustomJson(v) if isinstance(v, dict) else v)
            sql += ", ".join(val_strings) + " RETURNING *"
            
        elif self.action == 'update':
            if not self.data_payload:
                return PostgrestResponse(data=[])
            
            keys = list(self.data_payload.keys())
            set_clause = ", ".join([f"{k} = %s" for k in keys])
            sql = f"UPDATE {self.table_name} SET {set_clause}"
            for k in keys:
                v = self.data_payload[k]
                params.append(CustomJson(v) if isinstance(v, dict) else v)
                
            if self.where_clauses:
                sql += " WHERE " + " AND ".join(self.where_clauses)
                params.extend(self.where_params)
            else:
                # Disallow unbounded updates for safety
                raise Exception("Missing WHERE clause in update operation.")
            sql += " RETURNING *"
            
        elif self.action == 'delete':
            sql = f"DELETE FROM {self.table_name}"
            if self.where_clauses:
                sql += " WHERE " + " AND ".join(self.where_clauses)
                params.extend(self.where_params)
            else:
                # Disallow unbounded deletes
                raise Exception("Missing WHERE clause in delete operation.")
            sql += " RETURNING *"
            
        else:
            raise Exception("Invalid action!")

        conn = self.pool.getconn()
        try:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(sql, params)
                data = None
                if cur.description:
                    data = [dict(r) for r in cur.fetchall()]
                conn.commit()
                # Hack for count metadata occasionally needed
                return PostgrestResponse(data=data, count=len(data) if data else 0)
        except Exception as e:
            conn.rollback()
            raise e
        finally:
            self.pool.putconn(conn)

class PostgresSupabaseAdapter:
    def __init__(self, pool):
        self.pool = pool
        if not pool:
            raise Exception("DATABASE_URL not configured or unreachable. No fallback allowed.")
    def table(self, name):
        return QueryBuilder(name, self.pool)

_adapter_instance = None

def get_supabase_client():
    """
    Returns a PostgreSQL-backed adapter for database operations.
    Auto-recovers from closed/broken connection pools.
    Returns None if the database is genuinely unreachable (callers must handle None).
    """
    global _adapter_instance, _connection_pool
    try:
        # Force health check — recreates pool if broken
        init_pool(force_recreate=False)
        if not _connection_pool:
            logger.error("CRITICAL: PostgreSQL pool unavailable. Retrying with force_recreate...")
            init_pool(force_recreate=True)

        if not _connection_pool:
            # Database is genuinely down — return None so callers can use mock/fallback
            logger.error("PostgreSQL database is unreachable. Returning None to caller.")
            _adapter_instance = None
            return None

        # If pool was recreated, reset adapter so it uses the new pool
        if _adapter_instance is None or _adapter_instance.pool is not _connection_pool:
            _adapter_instance = PostgresSupabaseAdapter(_connection_pool)

        return _adapter_instance
    except Exception as e:
        logger.error(f"get_supabase_client error: {e}")
        _adapter_instance = None
        return None

def reset_supabase_client():
    global _adapter_instance, _connection_pool
    _adapter_instance = None
    if _connection_pool:
        _connection_pool.closeall()
        _connection_pool = None

def test_database_connection():
    try:
        init_pool()
        if not _connection_pool:
            return 503, {"status": "error", "message": "Database not configured."}
        conn = _connection_pool.getconn()
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
        _connection_pool.putconn(conn)
        return 200, {"status": "ok", "database": "connected"}
    except Exception as e:
        return 503, {"status": "error", "message": str(e)}
