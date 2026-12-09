"""Tests for centralized IDGenerator service (Step 3E)."""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.database.pool import DatabaseManager
from app.services.id_generator import IDGenerator
from app.utils.exceptions import IDGenerationError, IDOverflowError


def _insert_school(db: DatabaseManager, code: str, status: str = "ACTIVE") -> str:
    school_id = str(uuid.uuid4())
    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
                VALUES (%s, %s, %s, %s, 'APPROVED', TRUE);
                """,
                (school_id, code, f"Test School {code}", status),
            )
    return school_id


def test_all_12_entities_and_expected_formats(migrated_scratch_db_url: str):
    db = DatabaseManager(dsn=migrated_scratch_db_url, minconn=1, maxconn=2, connect_timeout=5)
    try:
        school_id = _insert_school(db, "DSVV-1009")
        gen = IDGenerator(db=db)

        expected = {
            "STUDENT": "DSVV-1009-S-0001",
            "CASHIER": "DSVV-1009-C-001",
            "INVOICE": "DSVV-1009-INV-000001",
            "PAYMENT": "DSVV-1009-PAY-000001",
            "RECEIPT": "DSVV-1009-RCP-000001",
            "ADMIT_CARD": "DSVV-1009-ADM-000001",
            "REFUND": "DSVV-1009-REF-000001",
            "ADJUSTMENT": "DSVV-1009-ADJ-000001",
            "APPLICATION": "DSVV-1009-APP-000001",
            "EXAM": "DSVV-1009-EXM-0001",
            "VEHICLE": "DSVV-1009-VEH-001",
            "ROUTE": "DSVV-1009-RTE-001",
        }
        for etype, exp_id in expected.items():
            res = gen.generate(school_id, etype)
            assert res.business_id == exp_id
            assert res.serial == 1
            assert res.school_code == "DSVV-1009"
    finally:
        db.close_all()


def test_independent_school_and_entity_counters(migrated_scratch_db_url: str):
    db = DatabaseManager(dsn=migrated_scratch_db_url, minconn=1, maxconn=2, connect_timeout=5)
    try:
        code_a = f"SA-{uuid.uuid4().hex[:5].upper()}"
        code_b = f"SB-{uuid.uuid4().hex[:5].upper()}"
        sch_a = _insert_school(db, code_a)
        sch_b = _insert_school(db, code_b)
        gen = IDGenerator(db=db)

        assert gen.generate(sch_a, "STUDENT").business_id == f"{code_a}-S-0001"
        assert gen.generate(sch_a, "STUDENT").business_id == f"{code_a}-S-0002"
        assert gen.generate(sch_a, "INVOICE").business_id == f"{code_a}-INV-000001"
        assert gen.generate(sch_b, "STUDENT").business_id == f"{code_b}-S-0001"
        assert gen.generate(sch_a, "STUDENT").business_id == f"{code_a}-S-0003"
        assert gen.generate(sch_b, "INVOICE").business_id == f"{code_b}-INV-000001"
    finally:
        db.close_all()


def test_caller_transaction_participation_and_rollback(migrated_scratch_db_url: str):
    db = DatabaseManager(dsn=migrated_scratch_db_url, minconn=1, maxconn=2, connect_timeout=5)
    try:
        school_id = _insert_school(db, f"TX-{uuid.uuid4().hex[:6].upper()}")
        gen = IDGenerator(db=db)

        # Caller transaction commits serial 1
        with db.transaction() as conn:
            with conn.cursor() as cur:
                r1 = gen.next_id(cur, school_id, "PAYMENT")
                assert r1.serial == 1

        # Caller transaction generates serial 2 then fails & rolls back (IDGenerator must NOT commit independently)
        with pytest.raises(RuntimeError):
            with db.transaction() as conn:
                with conn.cursor() as cur:
                    r_tmp = gen.next_id(cur, school_id, "PAYMENT")
                    assert r_tmp.serial == 2
                raise RuntimeError("Rollback caller transaction")

        # Next committed transaction gets serial 2 (serial 1 was never reused)
        r2 = gen.generate(school_id, "PAYMENT")
        assert r2.serial == 2
    finally:
        db.close_all()


def test_20_threads_with_default_pool(migrated_scratch_db_url: str):
    # Verify default resource-efficient pool (min=1, max=3) serves 20 concurrent threads cleanly
    db = DatabaseManager(dsn=migrated_scratch_db_url, minconn=1, maxconn=3, connect_timeout=10)
    try:
        sch_a = _insert_school(db, f"DP-{uuid.uuid4().hex[:5].upper()}")
        gen = IDGenerator(db=db)

        num_threads = 20
        per_thread = 5
        barrier = threading.Barrier(num_threads)

        def worker() -> list[str]:
            out: list[str] = []
            barrier.wait(timeout=10)
            for _ in range(per_thread):
                out.append(gen.generate(sch_a, "STUDENT").business_id)
            return out

        with ThreadPoolExecutor(max_workers=num_threads) as pool:
            results = [f.result() for f in [pool.submit(worker) for _ in range(num_threads)]]

        all_ids = [x for sub in results for x in sub]
        assert len(all_ids) == 100 and len(set(all_ids)) == 100
    finally:
        db.close_all()


def test_20_parallel_connections_400_ids_dedicated_test_pool(migrated_scratch_db_url: str):
    # Dedicated test pool with 20 parallel connections generating 400 identifiers (>= 300)
    db = DatabaseManager(dsn=migrated_scratch_db_url, minconn=20, maxconn=20, connect_timeout=15)
    try:
        code_a = f"CA-{uuid.uuid4().hex[:5].upper()}"
        code_b = f"CB-{uuid.uuid4().hex[:5].upper()}"
        sch_a = _insert_school(db, code_a)
        sch_b = _insert_school(db, code_b)
        gen = IDGenerator(db=db)

        num_threads = 20
        per_thread = 10
        barrier = threading.Barrier(num_threads)

        def worker() -> tuple[list[tuple[str, int]], list[tuple[str, int]]]:
            a_items: list[tuple[str, int]] = []
            b_items: list[tuple[str, int]] = []
            barrier.wait(timeout=10)
            for _ in range(per_thread):
                ra = gen.generate(sch_a, "STUDENT")
                rb = gen.generate(sch_b, "INVOICE")
                a_items.append((ra.business_id, ra.serial))
                b_items.append((rb.business_id, rb.serial))
            return a_items, b_items

        with ThreadPoolExecutor(max_workers=num_threads) as pool:
            results = [f.result() for f in [pool.submit(worker) for _ in range(num_threads)]]

        all_a = [item for a_list, _ in results for item in a_list]
        all_b = [item for _, b_list in results for item in b_list]
        assert len(all_a) == 200 and len({x[0] for x in all_a}) == 200
        assert sorted(x[1] for x in all_a) == list(range(1, 201))
        assert len(all_b) == 200 and len({x[0] for x in all_b}) == 200
        assert sorted(x[1] for x in all_b) == list(range(1, 201))
    finally:
        db.close_all()


def test_no_truncation_overflow_and_legacy_rejection(migrated_scratch_db_url: str):
    # Serial exceeding min pad_length is never truncated
    assert IDGenerator.format_identifier("DSVV-1009-S-", 4, 10000) == "DSVV-1009-S-10000"

    # Length exceeding VARCHAR(40) raises IDOverflowError cleanly
    with pytest.raises(IDOverflowError):
        IDGenerator.format_identifier("A" * 35 + "-", 6, 1)

    db = DatabaseManager(dsn=migrated_scratch_db_url, minconn=1, maxconn=2, connect_timeout=5)
    try:
        sch_active = _insert_school(db, f"LG-{uuid.uuid4().hex[:5].upper()}", status="ACTIVE")
        sch_deact = _insert_school(db, f"DC-{uuid.uuid4().hex[:5].upper()}", status="DEACTIVATED")
        gen = IDGenerator(db=db)

        for legacy in ("SCHOOL", "TEACHER", "QR_STAFF", "ADMIN_USER"):
            with pytest.raises(IDGenerationError):
                gen.generate(sch_active, legacy)

        with pytest.raises(IDGenerationError):
            gen.generate(sch_deact, "STUDENT")

        with pytest.raises(IDGenerationError):
            gen.generate(str(uuid.uuid4()), "STUDENT")
    finally:
        db.close_all()
