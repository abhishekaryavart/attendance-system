"""Centralized ID entity configuration and 20-connection concurrency tests."""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

from db_helpers import TestSuiteRecorder, connect_db, is_online_tunnel_url

EXPECTED_ID_ENTITIES = {
    "STUDENT": ("S", 4),
    "CASHIER": ("C", 3),
    "INVOICE": ("INV", 6),
    "PAYMENT": ("PAY", 6),
    "RECEIPT": ("RCP", 6),
    "ADMIT_CARD": ("ADM", 6),
    "REFUND": ("REF", 6),
    "ADJUSTMENT": ("ADJ", 6),
    "APPLICATION": ("APP", 6),
    "EXAM": ("EXM", 4),
    "VEHICLE": ("VEH", 3),
    "ROUTE": ("RTE", 3),
}

EXPECTED_FORMAT_EXAMPLES = {
    "STUDENT": "DSVV-1009-S-0001",
    "CASHIER": "DSVV-1009-C-001",
    "INVOICE": "DSVV-1009-INV-000001",
    "PAYMENT": "DSVV-1009-PAY-000001",
    "RECEIPT": "DSVV-1009-RCP-000001",
}


def format_business_id(prefix: str, pad_length: int, serial: int) -> str:
    return f"{prefix}{str(serial).zfill(pad_length)}"


def next_atomic_serial(cur, school_id: str, school_code: str, entity_type: str) -> tuple[str, int]:
    cur.execute(
        """
        SELECT default_prefix_code, default_pad_length
        FROM id_entity_types
        WHERE entity_type = %s AND is_active = TRUE;
        """,
        (entity_type,),
    )
    row = cur.fetchone()
    if not row:
        raise RuntimeError(f"Unknown id_entity_type: {entity_type}")
    prefix_code, pad_len = row
    prefix = f"{school_code}-{prefix_code}-"

    cur.execute(
        """
        INSERT INTO id_counters (school_id, entity_type, prefix, pad_length, last_serial)
        VALUES (%s, %s, %s, %s, 1)
        ON CONFLICT (school_id, entity_type)
        DO UPDATE SET last_serial = id_counters.last_serial + 1
        RETURNING prefix, pad_length, last_serial;
        """,
        (school_id, entity_type, prefix, pad_len),
    )
    ret_prefix, ret_pad, serial = cur.fetchone()
    return format_business_id(ret_prefix, ret_pad, serial), serial


def run_id_counter_tests(db_url: str) -> tuple[list[dict], dict]:
    rec = TestSuiteRecorder("id_counters")
    telemetry: dict = {}

    school_a_id = str(uuid.uuid4())
    school_b_id = str(uuid.uuid4())
    school_a_code = "DSVV-1009"
    school_b_code = "ALPH-2001"

    with connect_db(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
                VALUES
                    (%s, %s, 'DSVV Primary Test School', 'ACTIVE', 'APPROVED', FALSE),
                    (%s, %s, 'Alpha Secondary School', 'ACTIVE', 'APPROVED', TRUE)
                ON CONFLICT (school_code) DO NOTHING;
                """,
                (school_a_id, school_a_code, school_b_id, school_b_code),
            )
            cur.execute("SELECT id FROM school_registry WHERE school_code = %s;", (school_a_code,))
            school_a_id = str(cur.fetchone()[0])
            cur.execute("SELECT id FROM school_registry WHERE school_code = %s;", (school_b_code,))
            school_b_id = str(cur.fetchone()[0])
        conn.commit()

    def test_entity_config() -> str:
        with connect_db(db_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT entity_type, default_prefix_code, default_pad_length, is_active
                    FROM id_entity_types;
                    """
                )
                rows = {r[0]: (r[1], r[2], r[3]) for r in cur.fetchall()}

        for etype, (exp_prefix, exp_digits) in EXPECTED_ID_ENTITIES.items():
            assert etype in rows, f"Missing entity_type {etype}"
            p_code, p_len, is_active = rows[etype]
            assert is_active is True, f"{etype} not active"
            assert (p_code, p_len) == (exp_prefix, exp_digits), (
                f"{etype}: got {(p_code, p_len)}, expected {(exp_prefix, exp_digits)}"
            )
            if etype in EXPECTED_FORMAT_EXAMPLES:
                sample = format_business_id(f"{school_a_code}-{p_code}-", p_len, 1)
                assert sample == EXPECTED_FORMAT_EXAMPLES[etype], f"Got {sample}"
        return f"Verified all {len(EXPECTED_ID_ENTITIES)} ID entity types and format patterns"

    rec.check("id_entity_types_configuration_and_examples", test_entity_config)

    def test_20_parallel_connections() -> str:
        num_threads = 20
        increments_per_thread = 5
        barrier = threading.Barrier(num_threads)

        def worker(worker_idx: int) -> dict:
            out: dict[tuple[str, str], list[tuple[str, int]]] = {
                (school_a_code, "STUDENT"): [],
                (school_a_code, "INVOICE"): [],
                (school_b_code, "STUDENT"): [],
            }
            with connect_db(db_url, autocommit=False) as wconn:
                barrier.wait(timeout=10)
                for _ in range(increments_per_thread):
                    with wconn.cursor() as cur:
                        bid, ser = next_atomic_serial(cur, school_a_id, school_a_code, "STUDENT")
                        out[(school_a_code, "STUDENT")].append((bid, ser))
                    wconn.commit()

                    with wconn.cursor() as cur:
                        bid, ser = next_atomic_serial(cur, school_a_id, school_a_code, "INVOICE")
                        out[(school_a_code, "INVOICE")].append((bid, ser))
                    wconn.commit()

                    with wconn.cursor() as cur:
                        bid, ser = next_atomic_serial(cur, school_b_id, school_b_code, "STUDENT")
                        out[(school_b_code, "STUDENT")].append((bid, ser))
                    wconn.commit()
            return out

        with ThreadPoolExecutor(max_workers=num_threads) as pool:
            futures = [pool.submit(worker, i) for i in range(num_threads)]
            worker_results = [f.result() for f in futures]

        expected_total = num_threads * increments_per_thread
        summary = {}
        for key in ((school_a_code, "STUDENT"), (school_a_code, "INVOICE"), (school_b_code, "STUDENT")):
            all_items = [item for wr in worker_results for item in wr[key]]
            ids = [x[0] for x in all_items]
            serials = [x[1] for x in all_items]
            assert len(ids) == expected_total, f"{key}: count {len(ids)} != {expected_total}"
            assert len(set(ids)) == expected_total, f"{key}: duplicate IDs detected!"
            assert sorted(serials) == list(range(1, expected_total + 1)), f"{key}: non-contiguous serials!"
            summary[f"{key[0]}:{key[1]}"] = {
                "count": len(ids),
                "min": min(ids),
                "max": max(ids),
            }

        telemetry["concurrency_20_threads"] = summary
        return (
            f"20 parallel connections generated {expected_total} unique contiguous IDs per counter "
            f"(300 total atomic increments, 0 duplicates, 0 gaps)"
        )

    if is_online_tunnel_url(db_url):
        rec.record(
            "id_counter_20_parallel_connections",
            "SKIPPED",
            "Deferred under online rolconnlimit=5 (20-connection barrier exceeds VPS 5-connection role limit)",
        )
    else:
        rec.check("id_counter_20_parallel_connections", test_20_parallel_connections)

    def test_rollback_and_monotonic_commit() -> str:
        # 1) Increment in a rolled-back transaction (first ever PAYMENT for School A)
        with connect_db(db_url, autocommit=False) as conn:
            with conn.cursor() as cur:
                bid_rb, ser_rb = next_atomic_serial(cur, school_a_id, school_a_code, "PAYMENT")
                assert ser_rb == 1 and bid_rb == "DSVV-1009-PAY-000001"
            conn.rollback()

        # Verify counter row was rolled back and not committed
        with connect_db(db_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT last_serial FROM id_counters WHERE school_id = %s AND entity_type = 'PAYMENT';",
                    (school_a_id,),
                )
                assert cur.fetchone() is None

        # 2) Commit serial 1, then roll back serial 2, then commit next (gets 2, never reuses 1)
        with connect_db(db_url, autocommit=False) as conn:
            with conn.cursor() as cur:
                bid1, ser1 = next_atomic_serial(cur, school_a_id, school_a_code, "PAYMENT")
                assert bid1 == "DSVV-1009-PAY-000001" and ser1 == 1
            conn.commit()

        with connect_db(db_url, autocommit=False) as conn:
            with conn.cursor() as cur:
                bid_tmp, ser_tmp = next_atomic_serial(cur, school_a_id, school_a_code, "PAYMENT")
                assert ser_tmp == 2 and bid_tmp == "DSVV-1009-PAY-000002"
            conn.rollback()

        with connect_db(db_url, autocommit=False) as conn:
            with conn.cursor() as cur:
                bid2, ser2 = next_atomic_serial(cur, school_a_id, school_a_code, "PAYMENT")
                assert bid2 == "DSVV-1009-PAY-000002" and ser2 == 2
            conn.commit()

        # Verify committed CASHIER counter is completely independent
        with connect_db(db_url, autocommit=False) as conn:
            with conn.cursor() as cur:
                cid1, cser1 = next_atomic_serial(cur, school_a_id, school_a_code, "CASHIER")
                assert cid1 == "DSVV-1009-C-001" and cser1 == 1
            conn.commit()

        telemetry["rollback_test"] = {
            "committed_pay_1": bid1,
            "committed_pay_2_after_rollback": bid2,
            "independent_cashier_1": cid1,
        }
        return "Committed IDs preserved monotonically (PAY-000001 -> rolled-back 2 -> committed PAY-000002); CASHIER independent (C-001)"

    rec.check("id_counter_rollback_and_independence", test_rollback_and_monotonic_commit)

    rec.pending(
        "python_id_generator_service",
        "Python IDGenerator service class will be implemented in erp_backend/ during Step 3.",
    )

    return rec.results, telemetry

