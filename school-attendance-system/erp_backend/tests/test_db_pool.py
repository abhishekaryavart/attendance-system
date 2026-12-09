"""Tests for thread-safe PostgreSQL connection pool and transactions (Step 3C)."""

from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import psycopg2
import pytest

from app.database.pool import DatabaseManager, sanitize_db_error
from app.utils.exceptions import ConflictError, DatabaseError, ValidationError
from tests.conftest import _DB_HELPERS


def test_lazy_pool_initialization_and_health_check(migrated_scratch_db_url: str):
    _, _, connect_timeout = _DB_HELPERS.get_recommended_test_pool_bounds(migrated_scratch_db_url)
    db = DatabaseManager(dsn=migrated_scratch_db_url, minconn=1, maxconn=2, connect_timeout=connect_timeout)
    try:
        assert db.is_initialized is False
        health = db.health_check()
        assert db.is_initialized is True
        assert health["database"] == "connected"
        assert health["latency_ms"] >= 0
    finally:
        db.close_all()
        assert db.is_initialized is False


def test_transaction_commit_persistence_and_rollback_isolation(migrated_scratch_db_url: str):
    _, _, connect_timeout = _DB_HELPERS.get_recommended_test_pool_bounds(migrated_scratch_db_url)
    db = DatabaseManager(dsn=migrated_scratch_db_url, minconn=1, maxconn=1, connect_timeout=connect_timeout)
    committed_id = str(uuid.uuid4())
    committed_code = f"CMT-{uuid.uuid4().hex[:6]}"
    rb_id = str(uuid.uuid4())
    rb_code = f"RBK-{uuid.uuid4().hex[:6]}"
    try:
        # 1. Successful transaction commit persists row
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
                    VALUES (%s, %s, 'Committed School', 'ACTIVE', 'APPROVED', TRUE);
                    """,
                    (committed_id, committed_code),
                )

        with db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT school_code FROM school_registry WHERE id = %s;", (committed_id,))
                assert cur.fetchone()[0] == committed_code

        # 2. Failed transaction rolls back and does NOT contaminate the single pooled connection
        with pytest.raises(RuntimeError):
            with db.transaction() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
                        VALUES (%s, %s, 'Rolled Back School', 'ACTIVE', 'APPROVED', TRUE);
                        """,
                        (rb_id, rb_code),
                    )
                raise RuntimeError("Simulated mid-transaction failure")

        with db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM school_registry WHERE id = %s;", (rb_id,))
                assert cur.fetchone() is None

        # 3. Failed SQL statement inside transaction also recovers cleanly
        with pytest.raises(psycopg2.Error):
            with db.transaction() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT * FROM non_existent_table_xyz;")

        assert db.health_check()["database"] == "connected"
    finally:
        db.close_all()


def test_pool_exhaustion_bounded_wait_and_timeout(migrated_scratch_db_url: str):
    _, _, connect_timeout = _DB_HELPERS.get_recommended_test_pool_bounds(migrated_scratch_db_url)
    db = DatabaseManager(
        dsn=migrated_scratch_db_url,
        minconn=1,
        maxconn=1,
        connect_timeout=connect_timeout,
        pool_acquire_timeout=1.0,
    )
    try:
        # 1. Holding the sole connection past pool_acquire_timeout triggers bounded POOL_TIMEOUT
        with db.connection():
            with pytest.raises(DatabaseError) as exc_info:
                with db.connection():
                    pass
            assert exc_info.value.error_code == "POOL_TIMEOUT"

        # 2. Releasing within pool_acquire_timeout allows waiting thread to acquire cleanly
        holder_acquired = threading.Event()

        def holder():
            with db.connection():
                holder_acquired.set()
                time.sleep(0.3)

        t = threading.Thread(target=holder)
        t.start()
        assert holder_acquired.wait(timeout=5)
        with db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1;")
                assert cur.fetchone()[0] == 1
        t.join(timeout=5)
    finally:
        db.close_all()


def test_concurrent_connection_handling_and_broken_connection_cleanup(migrated_scratch_db_url: str):
    _, _, connect_timeout = _DB_HELPERS.get_recommended_test_pool_bounds(migrated_scratch_db_url)
    db = DatabaseManager(dsn=migrated_scratch_db_url, minconn=1, maxconn=3, connect_timeout=connect_timeout)
    try:
        # 1. Broken connection inside block is discarded cleanly and next acquire recovers
        with pytest.raises(psycopg2.InterfaceError):
            with db.connection() as conn:
                conn.close()
                with conn.cursor() as cur:
                    cur.execute("SELECT 1;")

        assert db.health_check()["database"] == "connected"

        # 2. 12 concurrent threads sharing pool(max=3) all succeed cleanly
        def worker(i: int) -> int:
            with db.connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT %s::int;", (i,))
                    return cur.fetchone()[0]

        with ThreadPoolExecutor(max_workers=12) as pool:
            vals = list(pool.map(worker, range(12)))
        assert vals == list(range(12))
    finally:
        db.close_all()


def test_sanitize_db_error_masks_internals():
    class FakeDiag:
        constraint_name = "uq_test_key"

    class FakeUniqueErr(Exception):
        pgcode = "23505"
        diag = FakeDiag()

    err = sanitize_db_error(FakeUniqueErr("DETAIL: Key (x)=(secret) already exists"))
    assert isinstance(err, ConflictError)
    assert err.error_code == "DUPLICATE_RECORD"
    assert "secret" not in err.message

    class FakeUnavailErr(Exception):
        pgcode = "08006"
        diag = None

    err2 = sanitize_db_error(FakeUnavailErr("postgresql://user:supersecret@host/db failed"))
    assert isinstance(err2, DatabaseError)
    assert "supersecret" not in err2.message

    class FakeNullErr(Exception):
        pgcode = "23502"
        diag = None

    assert isinstance(sanitize_db_error(FakeNullErr()), ValidationError)
