"""Thread-safe psycopg2 connection pool, transaction manager, and sanitized DB errors."""

from __future__ import annotations

import logging
import threading
import time
from contextlib import contextmanager
from typing import Iterator

import psycopg2
from psycopg2 import extensions as pg_ext
from psycopg2.pool import ThreadedConnectionPool

from app.utils.exceptions import ConflictError, DatabaseError, ValidationError
from app.utils.logging import sanitize_log_text

logger = logging.getLogger("erp_backend.database.pool")


def sanitize_db_error(exc: Exception) -> DatabaseError:
    """Convert raw psycopg2 errors into safe, non-leaking DatabaseError/ConflictError/ValidationError."""
    if isinstance(exc, (DatabaseError, ConflictError, ValidationError)):
        return exc

    pgcode = getattr(exc, "pgcode", None)
    diag = getattr(exc, "diag", None)
    constraint = getattr(diag, "constraint_name", None) if diag else None

    if pgcode == "23505":
        if constraint == "uq_school_active_subscription_scope":
            return ConflictError(
                "An active subscription already exists for this school and scope. Please edit or cancel the existing subscription instead.",
                error_code="DUPLICATE_RECORD",
            )
        return ConflictError("A conflicting record already exists.", error_code="DUPLICATE_RECORD")
    if pgcode == "23503":
        return ValidationError("Referenced record does not exist or violates scope.", error_code="FOREIGN_KEY_VIOLATION")
    if pgcode == "23502":
        return ValidationError("A required database column cannot be null.", error_code="NOT_NULL_VIOLATION")
    if pgcode == "23514":
        return ValidationError("Input violates a database validation rule.", error_code="CHECK_VIOLATION")
    if pgcode == "P0001":
        msg = sanitize_log_text(str(exc)).splitlines()[0]
        return ConflictError(msg or "Database business rule rejected operation.", error_code="DB_RULE_VIOLATION")
    if pgcode and (pgcode.startswith("08") or pgcode in ("57P03", "53300")):
        return DatabaseError("Database connection is temporarily unavailable.", error_code="DATABASE_UNAVAILABLE")
    if isinstance(exc, psycopg2.OperationalError):
        return DatabaseError("Database connection is temporarily unavailable.", error_code="DATABASE_UNAVAILABLE")

    return DatabaseError("Database operation failed.", error_code="DATABASE_ERROR")


class DatabaseManager:
    """Centralized lazy thread-safe psycopg2 connection pool and transaction owner.

    The pool is initialized lazily on first connection acquisition so Gunicorn
    pre-fork master processes never share open sockets across forked workers.
    """

    def __init__(
        self,
        dsn: str,
        minconn: int = 1,
        maxconn: int = 3,
        connect_timeout: int = 5,
        pool_acquire_timeout: float | None = None,
    ) -> None:
        self._dsn = dsn
        self._minconn = minconn
        self._maxconn = maxconn
        self._connect_timeout = connect_timeout
        acquire_timeout = float(connect_timeout if pool_acquire_timeout is None else pool_acquire_timeout)
        if acquire_timeout <= 0:
            raise ValueError("pool_acquire_timeout must be > 0.")
        self._pool_acquire_timeout = acquire_timeout
        self._pool: ThreadedConnectionPool | None = None
        self._lock = threading.Lock()
        self._semaphore = threading.BoundedSemaphore(maxconn)

    def _ensure_pool(self) -> ThreadedConnectionPool:
        if self._pool is None:
            with self._lock:
                if self._pool is None:
                    self._pool = ThreadedConnectionPool(
                        minconn=self._minconn,
                        maxconn=self._maxconn,
                        dsn=self._dsn,
                        connect_timeout=self._connect_timeout,
                        keepalives=1,
                        keepalives_idle=30,
                        keepalives_interval=10,
                        keepalives_count=3,
                    )
                    logger.info(
                        "Initialized PostgreSQL connection pool",
                        extra={"minconn": self._minconn, "maxconn": self._maxconn},
                    )
        return self._pool

    @property
    def is_initialized(self) -> bool:
        return self._pool is not None

    def acquire(self) -> psycopg2.extensions.connection:
        """Acquire a healthy connection from the pool, waiting up to pool_acquire_timeout if busy."""
        acquired_slot = self._semaphore.acquire(timeout=self._pool_acquire_timeout)
        if not acquired_slot:
            raise DatabaseError(
                "Database connection pool is busy; timed out waiting for a connection.",
                error_code="POOL_TIMEOUT",
            )

        conn = None
        pool = None
        try:
            pool = self._ensure_pool()
            conn = pool.getconn()
            if conn.closed:
                pool.putconn(conn, close=True)
                conn = pool.getconn()
            if conn.info.transaction_status != pg_ext.TRANSACTION_STATUS_IDLE:
                conn.rollback()
            with conn.cursor() as cur:
                cur.execute("SELECT 1;")
            # Ensure connection is returned to IDLE (no lingering open read transaction)
            if conn.info.transaction_status != pg_ext.TRANSACTION_STATUS_IDLE:
                conn.rollback()
            return conn
        except psycopg2.Error as exc:
            if conn is not None and pool is not None:
                try:
                    pool.putconn(conn, close=True)
                except Exception:  # noqa: BLE001
                    pass
            self._semaphore.release()
            raise sanitize_db_error(exc) from exc
        except Exception:
            if conn is not None and pool is not None:
                try:
                    pool.putconn(conn, close=True)
                except Exception:  # noqa: BLE001
                    pass
            self._semaphore.release()
            raise

    def release(self, conn: psycopg2.extensions.connection | None, broken: bool = False) -> None:
        """Return a connection cleanly to the pool, rolling back any uncommitted state."""
        if conn is None:
            return
        try:
            if self._pool is not None:
                discard = broken or bool(conn.closed)
                if not discard:
                    try:
                        if conn.info.transaction_status != pg_ext.TRANSACTION_STATUS_IDLE:
                            conn.rollback()
                    except psycopg2.Error:
                        discard = True
                try:
                    self._pool.putconn(conn, close=discard)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Failed to return connection to pool: %s", sanitize_log_text(str(exc)))
        finally:
            self._semaphore.release()

    @contextmanager
    def connection(self) -> Iterator[psycopg2.extensions.connection]:
        """Borrow a connection (read-only / manual control). Automatically rolls back uncommitted work."""
        conn = self.acquire()
        broken = False
        try:
            yield conn
            if conn.info.transaction_status != pg_ext.TRANSACTION_STATUS_IDLE:
                conn.rollback()
        except Exception:
            broken = bool(conn.closed)
            if not broken:
                try:
                    conn.rollback()
                except psycopg2.Error:
                    broken = True
            raise
        finally:
            self.release(conn, broken=broken)

    @contextmanager
    def transaction(self) -> Iterator[psycopg2.extensions.connection]:
        """Explicit transaction boundary: commits on normal exit, rolls back on any exception."""
        conn = self.acquire()
        broken = False
        try:
            yield conn
            conn.commit()
        except Exception:
            broken = bool(conn.closed)
            if not broken:
                try:
                    conn.rollback()
                except psycopg2.Error:
                    broken = True
            raise
        finally:
            self.release(conn, broken=broken)

    def health_check(self) -> dict:
        """Verify live PostgreSQL connectivity safely."""
        start = time.perf_counter()
        with self.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1;")
                row = cur.fetchone()
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        return {
            "database": "connected" if row and row[0] == 1 else "unexpected",
            "latency_ms": latency_ms,
        }

    def close_all(self) -> None:
        """Close all pooled connections cleanly."""
        with self._lock:
            if self._pool is not None:
                self._pool.closeall()
                self._pool = None
                logger.info("Closed PostgreSQL connection pool")
