"""Read-only PostgreSQL connection manager for legacy attendance_db synchronization."""

from __future__ import annotations

import logging
import re
import threading
from contextlib import contextmanager
from typing import Any, Iterator

import psycopg2
from psycopg2 import extensions as pg_ext
from psycopg2.pool import ThreadedConnectionPool

from app.database.pool import sanitize_db_error
from app.utils.exceptions import ConfigurationError, DatabaseError, SyncError

logger = logging.getLogger("erp_backend.legacy.connection")

_FORBIDDEN_WRITE_SQL_RE = re.compile(
    r"\b(INSERT|UPDATE|DELETE|TRUNCATE|ALTER|DROP|CREATE|GRANT|REVOKE|MERGE|CALL|DO)\b",
    re.IGNORECASE,
)


def assert_read_only_select(query: str) -> None:
    """Defense-in-depth SQL guard ensuring legacy queries are strictly SELECT statements."""
    stripped = query.strip().lstrip("(")
    if not stripped.upper().startswith("SELECT"):
        raise SyncError("Only SELECT queries are permitted against the legacy database.")
    if _FORBIDDEN_WRITE_SQL_RE.search(stripped):
        raise SyncError("Write or DDL keywords are forbidden against the legacy database.")


class LegacyDatabaseManager:
    """Lazy, strictly read-only psycopg2 pool for LEGACY_DB_READONLY_URL.

    Never falls back to ERP_DATABASE_URL or DATABASE_URL.
    Never initialized automatically during web application startup.
    """

    def __init__(
        self,
        dsn: str | None,
        minconn: int = 1,
        maxconn: int = 2,
        connect_timeout: int = 5,
        statement_timeout_ms: int = 5000,
    ) -> None:
        if not dsn or not dsn.strip():
            raise ConfigurationError("LEGACY_DB_READONLY_URL is not configured.")
        self._dsn = dsn.strip()
        self._minconn = minconn
        self._maxconn = maxconn
        self._connect_timeout = connect_timeout
        self._statement_timeout_ms = statement_timeout_ms
        self._pool: ThreadedConnectionPool | None = None
        self._lock = threading.Lock()
        self._semaphore = threading.BoundedSemaphore(maxconn)

    @property
    def is_initialized(self) -> bool:
        return self._pool is not None

    def _ensure_pool(self) -> ThreadedConnectionPool:
        if self._pool is None:
            with self._lock:
                if self._pool is None:
                    pg_options = f"-c default_transaction_read_only=on -c statement_timeout={self._statement_timeout_ms}"
                    self._pool = ThreadedConnectionPool(
                        minconn=self._minconn,
                        maxconn=self._maxconn,
                        dsn=self._dsn,
                        connect_timeout=self._connect_timeout,
                        options=pg_options,
                    )
                    logger.info(
                        "Initialized read-only legacy PostgreSQL pool",
                        extra={"minconn": self._minconn, "maxconn": self._maxconn},
                    )
        return self._pool

    @contextmanager
    def read_only_connection(self) -> Iterator[psycopg2.extensions.connection]:
        """Borrow a strictly read-only connection (never commits writes)."""
        if not self._semaphore.acquire(timeout=float(self._connect_timeout)):
            raise DatabaseError(
                "Legacy read-only database pool is busy; timed out waiting for a connection.",
                error_code="LEGACY_POOL_TIMEOUT",
            )
        conn = None
        pool = None
        broken = False
        try:
            pool = self._ensure_pool()
            conn = pool.getconn()
            if conn.closed:
                pool.putconn(conn, close=True)
                conn = pool.getconn()
            if conn.info.transaction_status != pg_ext.TRANSACTION_STATUS_IDLE:
                conn.rollback()
            with conn.cursor() as cur:
                cur.execute("SET TRANSACTION READ ONLY;")
            yield conn
            if conn.info.transaction_status != pg_ext.TRANSACTION_STATUS_IDLE:
                conn.rollback()
        except psycopg2.Error as exc:
            broken = bool(conn and conn.closed)
            if conn is not None and not broken:
                try:
                    conn.rollback()
                except psycopg2.Error:
                    broken = True
            raise sanitize_db_error(exc) from exc
        except Exception:
            broken = bool(conn and conn.closed)
            if conn is not None and not broken:
                try:
                    conn.rollback()
                except psycopg2.Error:
                    broken = True
            raise
        finally:
            if conn is not None and pool is not None:
                try:
                    pool.putconn(conn, close=broken)
                except Exception:  # noqa: BLE001
                    pass
            self._semaphore.release()

    def fetch_all(self, query: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        """Execute a validated read-only SELECT query and return all rows."""
        assert_read_only_select(query)
        with self.read_only_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(query, params)
                return cur.fetchall()

    def close_all(self) -> None:
        with self._lock:
            if self._pool is not None:
                self._pool.closeall()
                self._pool = None
                logger.info("Closed read-only legacy PostgreSQL pool")

