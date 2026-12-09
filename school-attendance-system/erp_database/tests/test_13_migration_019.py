"""Financial integrity & security validation suite for Migration 019."""

from __future__ import annotations

import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path

import psycopg2

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from db_helpers import (  # noqa: E402
    MIGRATION_FILES,
    MIGRATIONS_DIR,
    ROLLBACKS_DIR,
    SEED_FILE,
    TestSuiteRecorder,
    build_db_url,
    connect_db,
    create_scratch_database,
    drop_scratch_database,
    execute_sql_file,
    load_test_database_url,
    make_scratch_db_name,
    verify_local_postgres,
)

MIGRATION_019 = MIGRATIONS_DIR / "019_payment_and_financial_extensions.sql"
ROLLBACK_019 = ROLLBACKS_DIR / "019_payment_and_financial_extensions_rollback.sql"


def _exec_sql(db_url: str, sql_text: str, params: tuple = ()) -> None:
    with connect_db(db_url, autocommit=False) as conn:
        with conn.cursor() as cur:
            cur.execute(sql_text, params)
        conn.commit()


def _assert_raises(db_url: str, sql_text: str, params: tuple, expected_fragment: str, label: str) -> str:
    with connect_db(db_url, autocommit=False) as conn:
        try:
            with conn.cursor() as cur:
                cur.execute(sql_text, params)
            conn.commit()
        except psycopg2.Error as exc:
            conn.rollback()
            msg = str(exc)
            if expected_fragment and expected_fragment not in msg:
                raise AssertionError(
                    f"[{label}] Expected '{expected_fragment}' in error, got: {msg.strip()}"
                ) from exc
            return f"Rejected ({label}): {msg.strip().splitlines()[0]}"
        raise AssertionError(f"[{label}] Expected DB rejection ({expected_fragment}), but statement succeeded!")


def run_migration_019_tests(base_url: str, primary_scratch_url: str) -> tuple[list[dict], dict]:
    rec = TestSuiteRecorder("migration_019")
    telemetry: dict = {"upgrade_scratch_dbs": [], "dropped": []}

    # Seed isolated School A & School B baseline data on primary_scratch_url
    sch_a = str(uuid.uuid4())
    sch_b = str(uuid.uuid4())
    staff_a = str(uuid.uuid4())
    staff_b = str(uuid.uuid4())
    cashier_a = str(uuid.uuid4())
    cashier_a2 = str(uuid.uuid4())
    cashier_b = str(uuid.uuid4())
    ay_a = str(uuid.uuid4())
    ay_b = str(uuid.uuid4())
    guardian_a = str(uuid.uuid4())
    sib1 = str(uuid.uuid4())
    sib2 = str(uuid.uuid4())
    stu_b = str(uuid.uuid4())

    with connect_db(primary_scratch_url, autocommit=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
                VALUES
                    (%s, 'M19-A', 'Migration 019 School A', 'ACTIVE', 'APPROVED', TRUE),
                    (%s, 'M19-B', 'Migration 019 School B', 'ACTIVE', 'APPROVED', TRUE);

                INSERT INTO staff_registry (id, school_id, staff_code, source_table, full_name, role)
                VALUES
                    (%s, %s, 'M19-A', 'admin_users', 'Admin A', 'TEACHER_ADMIN'),
                    (%s, %s, 'M19-B', 'admin_users', 'Admin B', 'TEACHER_ADMIN');

                INSERT INTO erp_users (id, school_id, user_code, username, full_name, mobile, password_hash, role)
                VALUES
                    (%s, %s, 'M19-A-C-001', 'm19_a_c1', 'Cashier A1', '9800000001', 'pbkdf2:sha256:600000$s$h', 'CASHIER'),
                    (%s, %s, 'M19-A-C-002', 'm19_a_c2', 'Cashier A2', '9800000002', 'pbkdf2:sha256:600000$s$h', 'CASHIER'),
                    (%s, %s, 'M19-B-C-001', 'm19_b_c1', 'Cashier B1', '9800000003', 'pbkdf2:sha256:600000$s$h', 'CASHIER');

                INSERT INTO academic_years (id, school_id, year_code, name, start_date, end_date, is_current, status)
                VALUES
                    (%s, %s, 'AY-2026-27', '2026-27', '2026-04-01', '2027-03-31', TRUE, 'ACTIVE'),
                    (%s, %s, 'AY-2026-27', '2026-27', '2026-04-01', '2027-03-31', TRUE, 'ACTIVE');

                INSERT INTO guardians (id, school_id, full_name, mobile)
                VALUES (%s, %s, 'Family Guardian A', '9811111111');

                INSERT INTO students (id, school_id, student_code, first_name, full_name)
                VALUES
                    (%s, %s, 'M19-A-S-0001', 'SibOne', 'Sibling One'),
                    (%s, %s, 'M19-A-S-0002', 'SibTwo', 'Sibling Two'),
                    (%s, %s, 'M19-B-S-0001', 'StuB', 'Student B');

                INSERT INTO student_guardians (school_id, student_id, guardian_id, relationship, is_primary_contact, is_fee_payer)
                VALUES
                    (%s, %s, %s, 'FATHER', TRUE, TRUE),
                    (%s, %s, %s, 'FATHER', TRUE, TRUE);
                """,
                (
                    sch_a, sch_b,
                    staff_a, sch_a, staff_b, sch_b,
                    cashier_a, sch_a, cashier_a2, sch_a, cashier_b, sch_b,
                    ay_a, sch_a, ay_b, sch_b,
                    guardian_a, sch_a,
                    sib1, sch_a, sib2, sch_a, stu_b, sch_b,
                    sch_a, sib1, guardian_a, sch_a, sib2, guardian_a,
                ),
            )
        conn.commit()

    def make_invoice(school: str, ay: str, student: str, actor: str, inv_no: str, amount: Decimal, status: str = "ISSUED") -> str:
        iid = str(uuid.uuid4())
        _exec_sql(
            primary_scratch_url,
            """
            INSERT INTO fee_invoices (
                id, school_id, invoice_no, student_id, academic_year_id, billing_period,
                issue_date, due_date, subtotal_amount, total_amount, paid_amount, status, created_by
            ) VALUES (%s, %s, %s, %s, %s, '2026-12', '2026-12-01', '2026-12-10', %s, %s, 0.00, %s, %s);
            """,
            (iid, school, inv_no, student, ay, amount, amount, status, actor),
        )
        return iid

    inv_a1 = make_invoice(sch_a, ay_a, sib1, staff_a, "M19-A-INV-000001", Decimal("1000.00"))
    inv_a2 = make_invoice(sch_a, ay_a, sib1, staff_a, "M19-A-INV-000002", Decimal("800.00"))
    inv_a3 = make_invoice(sch_a, ay_a, sib1, staff_a, "M19-A-INV-000003", Decimal("700.00"))
    inv_sib2 = make_invoice(sch_a, ay_a, sib2, staff_a, "M19-A-INV-000004", Decimal("900.00"))
    inv_draft = make_invoice(sch_a, ay_a, sib1, staff_a, "M19-A-INV-000005", Decimal("500.00"), status="DRAFT")
    inv_void = make_invoice(sch_a, ay_a, sib1, staff_a, "M19-A-INV-000006", Decimal("500.00"), status="VOID")
    inv_b1 = make_invoice(sch_b, ay_b, stu_b, staff_b, "M19-B-INV-000001", Decimal("1200.00"))

    # =========================================================================
    # A. Payment collection integrity
    # =========================================================================

    def test_a1_full_and_partial_payment() -> str:
        p_full = str(uuid.uuid4())
        p_part = str(uuid.uuid4())
        with connect_db(primary_scratch_url, autocommit=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO payments (
                        id, school_id, payment_no, primary_student_id, total_amount, allocated_amount, advance_amount,
                        payment_mode, status, collected_by, collected_by_role, academic_year_id
                    ) VALUES (%s, %s, 'M19-A-PAY-A1F', %s, 1000.00, 1000.00, 0.00, 'CASH', 'COMPLETED', %s, 'CASHIER', %s);
                    INSERT INTO payment_allocations (school_id, payment_id, student_id, invoice_id, allocated_amount)
                    VALUES (%s, %s, %s, %s, 1000.00);
                    UPDATE fee_invoices SET paid_amount = 1000.00, status = 'PAID' WHERE id = %s;

                    INSERT INTO payments (
                        id, school_id, payment_no, primary_student_id, total_amount, allocated_amount, advance_amount,
                        payment_mode, status, collected_by, collected_by_role, academic_year_id
                    ) VALUES (%s, %s, 'M19-A-PAY-A1P', %s, 300.00, 300.00, 0.00, 'NEFT', 'COMPLETED', %s, 'CASHIER', %s);
                    INSERT INTO payment_allocations (school_id, payment_id, student_id, invoice_id, allocated_amount)
                    VALUES (%s, %s, %s, %s, 300.00);
                    UPDATE fee_invoices SET paid_amount = 300.00, status = 'PARTIAL' WHERE id = %s;
                    """,
                    (
                        p_full, sch_a, sib1, cashier_a, ay_a, sch_a, p_full, sib1, inv_a1, inv_a1,
                        p_part, sch_a, sib1, cashier_a, ay_a, sch_a, p_part, sib1, inv_a2, inv_a2,
                    ),
                )
            conn.commit()
        return "Full (PAID) and partial (PARTIAL/NEFT) payments committed and verified"

    def test_a2_multiple_invoice_allocations() -> str:
        p_multi = str(uuid.uuid4())
        with connect_db(primary_scratch_url, autocommit=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO payments (
                        id, school_id, payment_no, primary_student_id, total_amount, allocated_amount, advance_amount,
                        payment_mode, status, collected_by, collected_by_role
                    ) VALUES (%s, %s, 'M19-A-PAY-A2', %s, 700.00, 700.00, 0.00, 'RTGS', 'COMPLETED', %s, 'CASHIER');
                    INSERT INTO payment_allocations (school_id, payment_id, student_id, invoice_id, allocated_amount)
                    VALUES
                        (%s, %s, %s, %s, 200.00),
                        (%s, %s, %s, %s, 500.00);
                    UPDATE fee_invoices SET paid_amount = paid_amount + 200.00 WHERE id = %s;
                    UPDATE fee_invoices SET paid_amount = paid_amount + 500.00, status = 'PARTIAL' WHERE id = %s;
                    """,
                    (
                        p_multi, sch_a, sib1, cashier_a,
                        sch_a, p_multi, sib1, inv_a2,
                        sch_a, p_multi, sib1, inv_a3,
                        inv_a2, inv_a3,
                    ),
                )
            conn.commit()
        return "Single RTGS payment allocated cleanly across two invoices (200 + 500 = 700)"

    def test_a3_multiple_siblings_in_one_payment() -> str:
        p_fam = str(uuid.uuid4())
        with connect_db(primary_scratch_url, autocommit=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO payments (
                        id, school_id, payment_no, payer_guardian_id, primary_student_id, is_family_payment,
                        total_amount, allocated_amount, advance_amount, payment_mode, status, collected_by, collected_by_role
                    ) VALUES (%s, %s, 'M19-A-PAY-A3', %s, %s, TRUE, 500.00, 500.00, 0.00, 'IMPS', 'COMPLETED', %s, 'CASHIER');
                    INSERT INTO payment_allocations (school_id, payment_id, student_id, invoice_id, allocated_amount)
                    VALUES
                        (%s, %s, %s, %s, 100.00),
                        (%s, %s, %s, %s, 400.00);
                    """,
                    (
                        p_fam, sch_a, guardian_a, sib1, cashier_a,
                        sch_a, p_fam, sib1, inv_a3,
                        sch_a, p_fam, sib2, inv_sib2,
                    ),
                )
            conn.commit()
        return "Multi-sibling family IMPS payment split across sib1 and sib2"

    def test_a4_cross_school_allocation_rejection() -> str:
        p_x = str(uuid.uuid4())
        with connect_db(primary_scratch_url, autocommit=False) as conn:
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO payments (
                            id, school_id, payment_no, primary_student_id, total_amount, allocated_amount, advance_amount,
                            payment_mode, status, collected_by, collected_by_role
                        ) VALUES (%s, %s, 'M19-A-PAY-A4', %s, 200.00, 200.00, 0.00, 'CASH', 'COMPLETED', %s, 'CASHIER');
                        INSERT INTO payment_allocations (school_id, payment_id, student_id, invoice_id, allocated_amount)
                        VALUES (%s, %s, %s, %s, 200.00);
                        """,
                        (p_x, sch_a, sib1, cashier_a, sch_a, p_x, stu_b, inv_b1),
                    )
                conn.commit()
                raise AssertionError("Cross-school allocation succeeded unexpectedly")
            except psycopg2.Error:
                conn.rollback()
        return "Cross-school payment allocation rejected"

    def test_a5_student_invoice_ownership_mismatch_rejection() -> str:
        p_mis = str(uuid.uuid4())
        with connect_db(primary_scratch_url, autocommit=False) as conn:
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO payments (
                            id, school_id, payment_no, primary_student_id, total_amount, allocated_amount, advance_amount,
                            payment_mode, status, collected_by, collected_by_role
                        ) VALUES (%s, %s, 'M19-A-PAY-A5', %s, 100.00, 100.00, 0.00, 'CASH', 'COMPLETED', %s, 'CASHIER');
                        INSERT INTO payment_allocations (school_id, payment_id, student_id, invoice_id, allocated_amount)
                        VALUES (%s, %s, %s, %s, 100.00);
                        """,
                        (p_mis, sch_a, sib2, cashier_a, sch_a, p_mis, sib2, inv_a1),
                    )
                conn.commit()
                raise AssertionError("Student/invoice ownership mismatch succeeded unexpectedly")
            except psycopg2.Error as exc:
                conn.rollback()
                assert "ALLOCATION_STUDENT_MISMATCH" in str(exc), f"Unexpected error: {exc}"
        return "Rejected student/invoice ownership mismatch via ALLOCATION_STUDENT_MISMATCH"

    def test_a6_draft_or_void_invoice_allocation_rejection() -> str:
        for label, bad_inv, pay_no in (
            ("DRAFT", inv_draft, "M19-A-PAY-A6D"),
            ("VOID", inv_void, "M19-A-PAY-A6V"),
        ):
            pid = str(uuid.uuid4())
            with connect_db(primary_scratch_url, autocommit=False) as conn:
                try:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO payments (
                                id, school_id, payment_no, primary_student_id, total_amount, allocated_amount, advance_amount,
                                payment_mode, status, collected_by, collected_by_role
                            ) VALUES (%s, %s, %s, %s, 100.00, 100.00, 0.00, 'CASH', 'COMPLETED', %s, 'CASHIER');
                            INSERT INTO payment_allocations (school_id, payment_id, student_id, invoice_id, allocated_amount)
                            VALUES (%s, %s, %s, %s, 100.00);
                            """,
                            (pid, sch_a, pay_no, sib1, cashier_a, sch_a, pid, sib1, bad_inv),
                        )
                    conn.commit()
                    raise AssertionError(f"Allocation against {label} invoice succeeded!")
                except psycopg2.Error as exc:
                    conn.rollback()
                    assert "ALLOCATION_INVALID_INVOICE_STATUS" in str(exc), f"Unexpected error: {exc}"
        return "Rejected allocations to both DRAFT and VOID invoices via ALLOCATION_INVALID_INVOICE_STATUS"

    def test_a7_deferred_allocation_sum_at_commit() -> str:
        p_def = str(uuid.uuid4())
        # Mismatch mid-tx fails at COMMIT
        with connect_db(primary_scratch_url, autocommit=False) as conn:
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO payments (
                            id, school_id, payment_no, primary_student_id, total_amount, allocated_amount, advance_amount,
                            payment_mode, status, collected_by, collected_by_role
                        ) VALUES (%s, %s, 'M19-A-PAY-A7BAD', %s, 500.00, 500.00, 0.00, 'CASH', 'COMPLETED', %s, 'CASHIER');
                        INSERT INTO payment_allocations (school_id, payment_id, student_id, invoice_id, allocated_amount)
                        VALUES (%s, %s, %s, %s, 400.00);
                        """,
                        (p_def, sch_a, sib1, cashier_a, sch_a, p_def, sib1, inv_a2),
                    )
                conn.commit()
                raise AssertionError("Mismatched allocation sum committed unexpectedly!")
            except psycopg2.Error as exc:
                conn.rollback()
                assert "allocation sum mismatch" in str(exc).lower(), f"Unexpected error: {exc}"

        # Mid-transaction zero allocations -> added before COMMIT succeeds
        p_ok = str(uuid.uuid4())
        with connect_db(primary_scratch_url, autocommit=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO payments (
                        id, school_id, payment_no, primary_student_id, total_amount, allocated_amount, advance_amount,
                        payment_mode, status, collected_by, collected_by_role
                    ) VALUES (%s, %s, 'M19-A-PAY-A7OK', %s, 100.00, 100.00, 0.00, 'OTHER', 'COMPLETED', %s, 'CASHIER');
                    """,
                    (p_ok, sch_a, sib1, cashier_a),
                )
                cur.execute(
                    """
                    INSERT INTO payment_allocations (school_id, payment_id, student_id, invoice_id, allocated_amount)
                    VALUES (%s, %s, %s, %s, 100.00);
                    """,
                    (sch_a, p_ok, sib1, inv_a2),
                )
            conn.commit()
        return "Deferred constraint trigger allows mid-tx build and rejects mismatched sum at COMMIT"

    def test_a8_payment_idempotency_and_duplicate_protection() -> str:
        p1 = str(uuid.uuid4())
        _exec_sql(
            primary_scratch_url,
            """
            INSERT INTO payments (
                id, school_id, payment_no, primary_student_id, total_amount, allocated_amount, advance_amount,
                payment_mode, status, idempotency_key, collected_by, collected_by_role
            ) VALUES (%s, %s, 'M19-A-PAY-IDEM1', %s, 100.00, 100.00, 0.00, 'CASH', 'COMPLETED', 'pay-idem-1', %s, 'CASHIER');
            INSERT INTO payment_allocations (school_id, payment_id, student_id, invoice_id, allocated_amount)
            VALUES (%s, %s, %s, %s, 100.00);
            """,
            (p1, sch_a, sib2, cashier_a, sch_a, p1, sib2, inv_sib2),
        )
        # Duplicate idempotency_key in same school rejected
        _assert_raises(
            primary_scratch_url,
            """
            INSERT INTO payments (
                school_id, payment_no, primary_student_id, advance_student_id, total_amount, allocated_amount, advance_amount,
                payment_mode, status, idempotency_key, collected_by, collected_by_role
            ) VALUES (%s, 'M19-A-PAY-IDEM2', %s, %s, 100.00, 0.00, 100.00, 'CASH', 'PENDING', 'pay-idem-1', %s, 'CASHIER');
            """,
            (sch_a, sib2, sib2, cashier_a),
            "uq_payments_school_idemp",
            "duplicate payment idempotency_key",
        )
        # Duplicate payment_no rejected
        _assert_raises(
            primary_scratch_url,
            """
            INSERT INTO payments (
                school_id, payment_no, primary_student_id, advance_student_id, total_amount, allocated_amount, advance_amount,
                payment_mode, status, idempotency_key, collected_by, collected_by_role
            ) VALUES (%s, 'M19-A-PAY-IDEM1', %s, %s, 100.00, 0.00, 100.00, 'CASH', 'PENDING', 'pay-idem-2', %s, 'CASHIER');
            """,
            (sch_a, sib2, sib2, cashier_a),
            "payment_no",
            "duplicate payment_no",
        )
        # Same idempotency_key allowed in School B
        p_b = str(uuid.uuid4())
        _exec_sql(
            primary_scratch_url,
            """
            INSERT INTO payments (
                id, school_id, payment_no, primary_student_id, total_amount, allocated_amount, advance_amount,
                payment_mode, status, idempotency_key, collected_by, collected_by_role
            ) VALUES (%s, %s, 'M19-B-PAY-IDEM1', %s, 200.00, 200.00, 0.00, 'CASH', 'COMPLETED', 'pay-idem-1', %s, 'CASHIER');
            INSERT INTO payment_allocations (school_id, payment_id, student_id, invoice_id, allocated_amount)
            VALUES (%s, %s, %s, %s, 200.00);
            """,
            (p_b, sch_b, stu_b, cashier_b, sch_b, p_b, stu_b, inv_b1),
        )
        return "Payment idempotency key and payment_no uniqueness enforced per school"

    def test_a9_new_online_gateway_payment_rejection() -> str:
        _assert_raises(
            primary_scratch_url,
            """
            INSERT INTO payments (
                school_id, payment_no, primary_student_id, total_amount, allocated_amount, advance_amount,
                payment_mode, status, collected_by, collected_by_role
            ) VALUES (%s, 'M19-A-PAY-GW1', %s, 100.00, 0.00, 100.00, 'ONLINE_GATEWAY', 'PENDING', %s, 'CASHIER');
            """,
            (sch_a, sib1, cashier_a),
            "PAYMENT_MODE_GATEWAY_PROHIBITED",
            "INSERT ONLINE_GATEWAY",
        )
        p_cash = str(uuid.uuid4())
        _exec_sql(
            primary_scratch_url,
            """
            INSERT INTO payments (
                id, school_id, payment_no, primary_student_id, advance_student_id, total_amount, allocated_amount, advance_amount,
                payment_mode, status, collected_by, collected_by_role
            ) VALUES (%s, %s, 'M19-A-PAY-GW2', %s, %s, 100.00, 0.00, 100.00, 'CASH', 'PENDING', %s, 'CASHIER');
            """,
            (p_cash, sch_a, sib1, sib1, cashier_a),
        )
        _assert_raises(
            primary_scratch_url,
            "UPDATE payments SET payment_mode = 'ONLINE_GATEWAY' WHERE id = %s;",
            (p_cash,),
            "PAYMENT_MODE_GATEWAY_PROHIBITED",
            "UPDATE to ONLINE_GATEWAY",
        )
        return "New ONLINE_GATEWAY INSERT and mode UPDATE blocked by trg_reject_new_online_gateway"

    rec.check("A1_full_and_partial_payment", test_a1_full_and_partial_payment)
    rec.check("A2_multiple_invoice_allocations", test_a2_multiple_invoice_allocations)
    rec.check("A3_multiple_siblings_in_one_payment", test_a3_multiple_siblings_in_one_payment)
    rec.check("A4_cross_school_allocation_rejection", test_a4_cross_school_allocation_rejection)
    rec.check("A5_student_invoice_ownership_mismatch_rejection", test_a5_student_invoice_ownership_mismatch_rejection)
    rec.check("A6_draft_or_void_invoice_allocation_rejection", test_a6_draft_or_void_invoice_allocation_rejection)
    rec.check("A7_deferred_allocation_sum_at_commit", test_a7_deferred_allocation_sum_at_commit)
    rec.check("A8_payment_idempotency_and_duplicate_protection", test_a8_payment_idempotency_and_duplicate_protection)
    rec.check("A9_new_online_gateway_payment_rejection", test_a9_new_online_gateway_payment_rejection)

    # =========================================================================
    # B. Advance fee integrity
    # =========================================================================
    p_adv1 = str(uuid.uuid4())
    sac_1 = str(uuid.uuid4())
    aca_1 = str(uuid.uuid4())
    p_no_adv = str(uuid.uuid4())

    def test_b1_valid_student_advance_credit_creation() -> str:
        with connect_db(primary_scratch_url, autocommit=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO payments (
                        id, school_id, payment_no, primary_student_id, advance_student_id,
                        total_amount, allocated_amount, advance_amount, payment_mode,
                        status, collected_by, collected_by_role, academic_year_id
                    ) VALUES (%s, %s, 'M19-A-PAY-ADV1', %s, %s, 1000.00, 0.00, 1000.00, 'UPI', 'COMPLETED', %s, 'CASHIER', %s);

                    INSERT INTO student_advance_credits (
                        id, school_id, student_id, source_payment_id, academic_year_id,
                        original_amount, created_by
                    ) VALUES (%s, %s, %s, %s, %s, 1000.00, %s);

                    INSERT INTO advance_credit_applications (
                        id, school_id, advance_credit_id, student_id, invoice_id,
                        applied_amount, idempotency_key, applied_by
                    ) VALUES (%s, %s, %s, %s, %s, 200.00, 'aca-idem-1', %s);

                    UPDATE student_advance_credits
                    SET utilized_amount = 200.00
                    WHERE id = %s;
                    """,
                    (
                        p_adv1, sch_a, sib1, sib1, cashier_a, ay_a,
                        sac_1, sch_a, sib1, p_adv1, ay_a, cashier_a,
                        aca_1, sch_a, sac_1, sib1, inv_a2, cashier_a,
                        sac_1,
                    ),
                )
            conn.commit()
        return "Created advance credit (1000.00) and applied 200.00 against sib1 invoice"

    def test_b2_invalid_source_payment_ownership_rejection() -> str:
        # Wrong student vs payment.advance_student_id
        _assert_raises(
            primary_scratch_url,
            """
            INSERT INTO student_advance_credits (school_id, student_id, source_payment_id, original_amount, created_by)
            VALUES (%s, %s, %s, 50.00, %s);
            """,
            (sch_a, sib2, p_adv1, cashier_a),
            "ADVANCE_CREDIT_STUDENT_MISMATCH",
            "wrong advance_student_id",
        )
        # Zero-advance payment
        _exec_sql(
            primary_scratch_url,
            """
            INSERT INTO payments (
                id, school_id, payment_no, primary_student_id, total_amount, allocated_amount, advance_amount,
                payment_mode, status, collected_by, collected_by_role
            ) VALUES (%s, %s, 'M19-A-PAY-NOADV', %s, 100.00, 100.00, 0.00, 'CASH', 'COMPLETED', %s, 'CASHIER');
            INSERT INTO payment_allocations (school_id, payment_id, student_id, invoice_id, allocated_amount)
            VALUES (%s, %s, %s, %s, 100.00);
            """,
            (p_no_adv, sch_a, sib1, cashier_a, sch_a, p_no_adv, sib1, inv_a3),
        )
        _assert_raises(
            primary_scratch_url,
            """
            INSERT INTO student_advance_credits (school_id, student_id, source_payment_id, original_amount, created_by)
            VALUES (%s, %s, %s, 50.00, %s);
            """,
            (sch_a, sib1, p_no_adv, cashier_a),
            "ADVANCE_CREDIT_STUDENT_MISMATCH",
            "zero-advance payment ownership",
        )
        # Cross-school source payment
        _assert_raises(
            primary_scratch_url,
            """
            INSERT INTO student_advance_credits (school_id, student_id, source_payment_id, original_amount, created_by)
            VALUES (%s, %s, %s, 50.00, %s);
            """,
            (sch_b, stu_b, p_adv1, cashier_b),
            "ADVANCE_CREDIT_SOURCE_NOT_FOUND",
            "cross-school source_payment_id",
        )
        return "Invalid source payment ownership (wrong student, zero-advance, cross-school) rejected"

    def test_b3_advance_application_other_student_invoice_rejection() -> str:
        # Applying sib1 credit using student_id = sib2
        _assert_raises(
            primary_scratch_url,
            """
            INSERT INTO advance_credit_applications (school_id, advance_credit_id, student_id, invoice_id, applied_amount, applied_by)
            VALUES (%s, %s, %s, %s, 50.00, %s);
            """,
            (sch_a, sac_1, sib2, inv_sib2, cashier_a),
            "ADVANCE_CREDIT_STUDENT_MISMATCH",
            "credit student mismatch",
        )
        # Applying sib1 credit with student_id = sib1 to sib2's invoice
        _assert_raises(
            primary_scratch_url,
            """
            INSERT INTO advance_credit_applications (school_id, advance_credit_id, student_id, invoice_id, applied_amount, applied_by)
            VALUES (%s, %s, %s, %s, 50.00, %s);
            """,
            (sch_a, sac_1, sib1, inv_sib2, cashier_a),
            "INVOICE_STUDENT_MISMATCH",
            "invoice student mismatch",
        )
        return "Cross-student advance credit and invoice application rejected"

    def test_b4_cross_school_advance_application_rejection() -> str:
        _assert_raises(
            primary_scratch_url,
            """
            INSERT INTO advance_credit_applications (school_id, advance_credit_id, student_id, invoice_id, applied_amount, applied_by)
            VALUES (%s, %s, %s, %s, 50.00, %s);
            """,
            (sch_a, sac_1, sib1, inv_b1, cashier_a),
            "INVOICE_NOT_FOUND",
            "cross-school invoice on advance_credit_applications",
        )
        _assert_raises(
            primary_scratch_url,
            """
            INSERT INTO advance_credit_applications (school_id, advance_credit_id, student_id, invoice_id, applied_amount, applied_by)
            VALUES (%s, %s, %s, %s, 50.00, %s);
            """,
            (sch_b, sac_1, stu_b, inv_b1, cashier_b),
            "ADVANCE_CREDIT_NOT_FOUND",
            "cross-school credit on advance_credit_applications",
        )
        return "Cross-school advance credit applications rejected"

    def test_b5_cumulative_advance_overutilization_rejection() -> str:
        # Available is 800.00 (1000 - 200). Trying 801.00 fails.
        _assert_raises(
            primary_scratch_url,
            """
            INSERT INTO advance_credit_applications (school_id, advance_credit_id, student_id, invoice_id, applied_amount, applied_by)
            VALUES (%s, %s, %s, %s, 801.00, %s);
            """,
            (sch_a, sac_1, sib1, inv_a2, cashier_a),
            "ADVANCE_CREDIT_INSUFFICIENT_BALANCE",
            "overutilize via application insert",
        )
        _assert_raises(
            primary_scratch_url,
            "UPDATE student_advance_credits SET utilized_amount = 1001.00 WHERE id = %s;",
            (sac_1,),
            "ADVANCE_CREDIT_BALANCE_OVERFLOW",
            "overutilize via counter update",
        )
        return "Cumulative advance overutilization blocked by triggers and balance cap check"

    def test_b6_advance_application_sum_vs_utilized_amount_consistency() -> str:
        # Create an isolated advance credit and verify DB enforces SUM(applied_amount) == utilized_amount at COMMIT.
        p_b6 = str(uuid.uuid4())
        sac_b6 = str(uuid.uuid4())
        _exec_sql(
            primary_scratch_url,
            """
            INSERT INTO payments (
                id, school_id, payment_no, primary_student_id, advance_student_id,
                total_amount, allocated_amount, advance_amount, payment_mode,
                status, collected_by, collected_by_role
            ) VALUES (%s, %s, 'M19-A-PAY-B6', %s, %s, 500.00, 0.00, 500.00, 'CASH', 'COMPLETED', %s, 'CASHIER');
            INSERT INTO student_advance_credits (id, school_id, student_id, source_payment_id, original_amount, created_by)
            VALUES (%s, %s, %s, %s, 500.00, %s);
            """,
            (p_b6, sch_a, sib1, sib1, cashier_a, sac_b6, sch_a, sib1, p_b6, cashier_a),
        )
        # Insert application of 150.00 WITHOUT updating utilized_amount -> DB should reject at COMMIT
        with connect_db(primary_scratch_url, autocommit=False) as conn:
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO advance_credit_applications (school_id, advance_credit_id, student_id, invoice_id, applied_amount, applied_by)
                        VALUES (%s, %s, %s, %s, 150.00, %s);
                        """,
                        (sch_a, sac_b6, sib1, inv_a2, cashier_a),
                    )
                conn.commit()
                raise AssertionError(
                    "MISSING_DB_SAFEGUARD: Committed advance_credit_applications (150.00) while "
                    "student_advance_credits.utilized_amount stayed 0.00 (no deferred sum consistency trigger)."
                )
            except psycopg2.Error:
                conn.rollback()
        return "Deferred consistency between advance_credit_applications sum and utilized_amount enforced"

    def test_b7_concurrent_advance_double_spending_prevention() -> str:
        p_conc = str(uuid.uuid4())
        sac_conc = str(uuid.uuid4())
        _exec_sql(
            primary_scratch_url,
            """
            INSERT INTO payments (
                id, school_id, payment_no, primary_student_id, advance_student_id,
                total_amount, allocated_amount, advance_amount, payment_mode,
                status, collected_by, collected_by_role
            ) VALUES (%s, %s, 'M19-A-PAY-B7', %s, %s, 500.00, 0.00, 500.00, 'CASH', 'COMPLETED', %s, 'CASHIER');
            INSERT INTO student_advance_credits (id, school_id, student_id, source_payment_id, original_amount, created_by)
            VALUES (%s, %s, %s, %s, 500.00, %s);
            """,
            (p_conc, sch_a, sib1, sib1, cashier_a, sac_conc, sch_a, sib1, p_conc, cashier_a),
        )

        barrier = threading.Barrier(2)

        def apply_worker(tag: str) -> str:
            with connect_db(primary_scratch_url, autocommit=False) as wconn:
                barrier.wait(timeout=10)
                try:
                    with wconn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO advance_credit_applications (
                                school_id, advance_credit_id, student_id, invoice_id,
                                applied_amount, idempotency_key, applied_by
                            ) VALUES (%s, %s, %s, %s, 400.00, %s, %s);
                            UPDATE student_advance_credits
                            SET utilized_amount = utilized_amount + 400.00
                            WHERE id = %s;
                            """,
                            (sch_a, sac_conc, sib1, inv_a3, tag, cashier_a, sac_conc),
                        )
                    wconn.commit()
                    return "COMMITTED"
                except psycopg2.Error as exc:
                    wconn.rollback()
                    return f"REJECTED:{str(exc).splitlines()[0]}"

        with ThreadPoolExecutor(max_workers=2) as pool:
            res = [f.result() for f in (pool.submit(apply_worker, "b7-w1"), pool.submit(apply_worker, "b7-w2"))]

        committed = [r for r in res if r == "COMMITTED"]
        rejected = [r for r in res if r.startswith("REJECTED:")]
        assert len(committed) == 1 and len(rejected) == 1, f"Unexpected concurrent outcomes: {res}"
        return f"Concurrent double-spend serialized cleanly: {res}"

    def test_b8_immutable_advance_application_history() -> str:
        _assert_raises(
            primary_scratch_url,
            "UPDATE advance_credit_applications SET applied_amount = 10.00 WHERE id = %s;",
            (aca_1,),
            "Append-only ledger table",
            "UPDATE advance_credit_applications",
        )
        _assert_raises(
            primary_scratch_url,
            "DELETE FROM advance_credit_applications WHERE id = %s;",
            (aca_1,),
            "Append-only ledger table",
            "DELETE advance_credit_applications",
        )
        return "advance_credit_applications UPDATE and DELETE blocked by trg_advance_credit_applications_immutable"

    def test_b9_source_payment_identity_immutability() -> str:
        _assert_raises(
            primary_scratch_url,
            "UPDATE student_advance_credits SET source_payment_id = %s WHERE id = %s;",
            (p_no_adv, sac_1),
            "ADVANCE_CREDIT_SOURCE_IMMUTABLE",
            "UPDATE source_payment_id",
        )
        _assert_raises(
            primary_scratch_url,
            "UPDATE student_advance_credits SET student_id = %s WHERE id = %s;",
            (sib2, sac_1),
            "ADVANCE_CREDIT_STUDENT_IMMUTABLE",
            "UPDATE student_id",
        )
        _assert_raises(
            primary_scratch_url,
            "UPDATE student_advance_credits SET original_amount = 2000.00 WHERE id = %s;",
            (sac_1,),
            "ADVANCE_CREDIT_AMOUNT_IMMUTABLE",
            "UPDATE original_amount",
        )
        return "student_advance_credits source_payment_id, student_id, and original_amount are immutable"

    rec.check("B1_valid_student_advance_credit_creation", test_b1_valid_student_advance_credit_creation)
    rec.check("B2_invalid_source_payment_ownership_rejection", test_b2_invalid_source_payment_ownership_rejection)
    rec.check("B3_advance_application_other_student_invoice_rejection", test_b3_advance_application_other_student_invoice_rejection)
    rec.check("B4_cross_school_advance_application_rejection", test_b4_cross_school_advance_application_rejection)
    rec.check("B5_cumulative_advance_overutilization_rejection", test_b5_cumulative_advance_overutilization_rejection)
    rec.check("B6_advance_application_sum_vs_utilized_amount_consistency", test_b6_advance_application_sum_vs_utilized_amount_consistency)
    rec.check("B7_concurrent_advance_double_spending_prevention", test_b7_concurrent_advance_double_spending_prevention)
    rec.check("B8_immutable_advance_application_history", test_b8_immutable_advance_application_history)
    rec.check("B9_source_payment_identity_immutability", test_b9_source_payment_identity_immutability)

    # =========================================================================
    # C. Receipt integrity
    # =========================================================================
    rcp_1 = str(uuid.uuid4())

    def test_c1_one_receipt_per_payment() -> str:
        _exec_sql(
            primary_scratch_url,
            """
            INSERT INTO receipts (
                id, school_id, receipt_no, payment_id, payer_name, total_amount,
                issued_by, payment_snapshot, branding_snapshot
            ) VALUES (
                %s, %s, 'M19-A-RCP-000001', %s, 'Parent A', 1000.00,
                %s, '{"payment_no":"M19-A-PAY-ADV1","mode":"UPI"}'::jsonb, '{"school_name":"School A"}'::jsonb
            );
            """,
            (rcp_1, sch_a, p_adv1, cashier_a),
        )
        _assert_raises(
            primary_scratch_url,
            """
            INSERT INTO receipts (
                school_id, receipt_no, payment_id, payer_name, total_amount,
                issued_by, payment_snapshot
            ) VALUES (%s, 'M19-A-RCP-000002', %s, 'Parent A', 1000.00, %s, '{"mode":"UPI"}'::jsonb);
            """,
            (sch_a, p_adv1, cashier_a),
            "uq_receipts_one_per_payment",
            "second receipt for same payment",
        )
        return "uq_receipts_one_per_payment enforces one receipt per payment"

    def test_c2_valid_immutable_payment_snapshot() -> str:
        _assert_raises(
            primary_scratch_url,
            """
            INSERT INTO receipts (
                school_id, receipt_no, payment_id, payer_name, total_amount,
                issued_by, payment_snapshot
            ) VALUES (%s, 'M19-A-RCP-EMPTY', %s, 'Parent A', 100.00, %s, '{}'::jsonb);
            """,
            (sch_a, p_no_adv, cashier_a),
            "RECEIPT_PAYMENT_SNAPSHOT_REQUIRED",
            "empty payment_snapshot on INSERT",
        )
        _assert_raises(
            primary_scratch_url,
            "UPDATE receipts SET payment_snapshot = '{\"tampered\":true}'::jsonb WHERE id = %s;",
            (rcp_1,),
            "RECEIPT_PAYMENT_SNAPSHOT_IMMUTABLE",
            "mutate payment_snapshot",
        )
        return "payment_snapshot required on INSERT and immutable on UPDATE"

    def test_c3_receipt_amount_and_payment_identity_immutability() -> str:
        for col, sql_stmt, params in (
            ("total_amount", "UPDATE receipts SET total_amount = 9999.00 WHERE id = %s;", (rcp_1,)),
            ("payment_id", "UPDATE receipts SET payment_id = %s WHERE id = %s;", (p_no_adv, rcp_1)),
            ("receipt_no", "UPDATE receipts SET receipt_no = 'M19-A-RCP-TAMPER' WHERE id = %s;", (rcp_1,)),
            ("school_id", "UPDATE receipts SET school_id = %s WHERE id = %s;", (sch_b, rcp_1)),
        ):
            _assert_raises(
                primary_scratch_url,
                sql_stmt,
                params,
                "RECEIPT_FIELD_IMMUTABLE",
                f"mutate receipt.{col}",
            )
        return "Receipt amount, payment_id, receipt_no, and school_id are immutable"

    def test_c4_branding_snapshot_immutability() -> str:
        _assert_raises(
            primary_scratch_url,
            "UPDATE receipts SET branding_snapshot = '{\"school_name\":\"Tampered\"}'::jsonb WHERE id = %s;",
            (rcp_1,),
            "RECEIPT_BRANDING_SNAPSHOT_IMMUTABLE",
            "mutate non-empty branding_snapshot",
        )
        return "Non-empty branding_snapshot is immutable"

    def test_c5_historical_empty_snapshot_modification_rejection() -> str:
        # A receipt with empty branding_snapshot '{}' (as left by pre-019 migration or permitted by L478)
        # must NEVER allow post-issuance backfill/fabrication of branding_snapshot.
        rcp_empty_brand = str(uuid.uuid4())
        _exec_sql(
            primary_scratch_url,
            """
            INSERT INTO receipts (
                id, school_id, receipt_no, payment_id, payer_name, total_amount,
                issued_by, payment_snapshot, branding_snapshot
            ) VALUES (%s, %s, 'M19-A-RCP-NOBRAND', %s, 'Parent A', 100.00, %s, '{"mode":"CASH"}'::jsonb, '{}'::jsonb);
            """,
            (rcp_empty_brand, sch_a, p_no_adv, cashier_a),
        )
        with connect_db(primary_scratch_url, autocommit=False) as conn:
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE receipts SET branding_snapshot = '{\"fabricated\":\"late\"}'::jsonb WHERE id = %s;",
                        (rcp_empty_brand,),
                    )
                conn.commit()
                raise AssertionError(
                    "MISSING_DB_SAFEGUARD: erp_protect_receipt_immutability() allowed modifying empty '{}' "
                    "branding_snapshot because guard checks OLD.branding_snapshot <> '{}'::jsonb."
                )
            except psycopg2.Error:
                conn.rollback()
        return "Historical empty branding_snapshot modification rejected"

    def test_c6_receipt_deletion_rejection() -> str:
        return _assert_raises(
            primary_scratch_url,
            "DELETE FROM receipts WHERE id = %s;",
            (rcp_1,),
            "RECEIPT_DELETE_PROHIBITED",
            "DELETE receipt",
        )

    def test_c7_cross_school_receipt_rejection() -> str:
        return _assert_raises(
            primary_scratch_url,
            """
            INSERT INTO receipts (
                school_id, receipt_no, payment_id, payer_name, total_amount,
                issued_by, payment_snapshot
            ) VALUES (%s, 'M19-B-RCP-X', %s, 'Cross', 1000.00, %s, '{"mode":"UPI"}'::jsonb);
            """,
            (sch_b, p_adv1, cashier_b),
            "fk_receipts_payment",
            "cross-school receipt",
        )

    rec.check("C1_one_receipt_per_payment", test_c1_one_receipt_per_payment)
    rec.check("C2_valid_immutable_payment_snapshot", test_c2_valid_immutable_payment_snapshot)
    rec.check("C3_receipt_amount_and_payment_identity_immutability", test_c3_receipt_amount_and_payment_identity_immutability)
    rec.check("C4_branding_snapshot_immutability", test_c4_branding_snapshot_immutability)
    rec.check("C5_historical_empty_snapshot_modification_rejection", test_c5_historical_empty_snapshot_modification_rejection)
    rec.check("C6_receipt_deletion_rejection", test_c6_receipt_deletion_rejection)
    rec.check("C7_cross_school_receipt_rejection", test_c7_cross_school_receipt_rejection)

    # =========================================================================
    # D. Refund and reversal integrity
    # =========================================================================
    inv_d1 = make_invoice(sch_a, ay_a, sib1, staff_a, "M19-A-INV-D1", Decimal("600.00"))
    inv_d2 = make_invoice(sch_a, ay_a, sib1, staff_a, "M19-A-INV-D2", Decimal("400.00"))
    pay_d = str(uuid.uuid4())
    ref_d1 = str(uuid.uuid4())

    with connect_db(primary_scratch_url, autocommit=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO payments (
                    id, school_id, payment_no, primary_student_id, total_amount, allocated_amount, advance_amount,
                    payment_mode, status, collected_by, collected_by_role, academic_year_id
                ) VALUES (%s, %s, 'M19-A-PAY-D1', %s, 1000.00, 1000.00, 0.00, 'CASH', 'COMPLETED', %s, 'CASHIER', %s);
                INSERT INTO payment_allocations (school_id, payment_id, student_id, invoice_id, allocated_amount)
                VALUES
                    (%s, %s, %s, %s, 600.00),
                    (%s, %s, %s, %s, 400.00);
                UPDATE fee_invoices SET paid_amount = 600.00, status = 'PAID' WHERE id = %s;
                UPDATE fee_invoices SET paid_amount = 400.00, status = 'PAID' WHERE id = %s;
                INSERT INTO student_fee_ledger (
                    school_id, student_id, academic_year_id, entry_type, direction,
                    amount, balance_after, reference_type, reference_id, reference_code, posted_by
                ) VALUES (
                    %s, %s, %s, 'PAYMENT', 'CREDIT', 1000.00, 0.00, 'PAYMENT', %s, 'M19-A-PAY-D1', %s
                );
                """,
                (
                    pay_d, sch_a, sib1, cashier_a, ay_a,
                    sch_a, pay_d, sib1, inv_d1,
                    sch_a, pay_d, sib1, inv_d2,
                    inv_d1, inv_d2,
                    sch_a, sib1, ay_a, pay_d, cashier_a,
                ),
            )
        conn.commit()

    def test_d1_valid_partial_refund() -> str:
        with connect_db(primary_scratch_url, autocommit=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO refunds (
                        id, school_id, refund_no, payment_id, student_id, invoice_id, amount,
                        refund_mode, reason, status, requested_by, idempotency_key
                    ) VALUES (
                        %s, %s, 'M19-A-REF-000001', %s, %s, %s, 250.00,
                        'NEFT', 'Partial fee refund', 'REQUESTED', %s, 'ref-idem-d1'
                    );
                    UPDATE refunds SET status = 'APPROVED', approved_by = %s WHERE id = %s;
                    UPDATE refunds SET status = 'PROCESSED', completed_by = %s, processed_at = CURRENT_TIMESTAMP WHERE id = %s;
                    UPDATE payments SET refunded_amount = 250.00, status = 'PARTIALLY_REFUNDED' WHERE id = %s;
                    """,
                    (ref_d1, sch_a, pay_d, sib1, inv_d1, cashier_a, staff_a, ref_d1, cashier_a, ref_d1, pay_d),
                )
            conn.commit()
        return "Partial NEFT refund (250.00 / 1000.00) REQUESTED -> APPROVED -> PROCESSED"

    def test_d2_cumulative_refund_exceeding_payment_rejection() -> str:
        # Remaining payment total = 1000 - 250 = 750; trying 800 across inv_d1/d2 or overall exceeds 1000
        return _assert_raises(
            primary_scratch_url,
            """
            INSERT INTO refunds (
                school_id, refund_no, payment_id, student_id, invoice_id, amount,
                refund_mode, reason, requested_by
            ) VALUES (%s, 'M19-A-REF-EXCPAY', %s, %s, %s, 751.00, 'CASH', 'Too much', %s);
            """,
            (sch_a, pay_d, sib1, None, cashier_a),
            "REFUND_EXCEEDS_PAYMENT",
            "cumulative refund exceeding payment total",
        )

    def test_d3_refund_exceeding_invoice_allocation_rejection() -> str:
        # inv_d2 allocated 400.00; trying 401.00 must fail REFUND_EXCEEDS_INVOICE_ALLOCATION
        _assert_raises(
            primary_scratch_url,
            """
            INSERT INTO refunds (
                school_id, refund_no, payment_id, student_id, invoice_id, amount,
                refund_mode, reason, requested_by
            ) VALUES (%s, 'M19-A-REF-EXCINV', %s, %s, %s, 401.00, 'CASH', 'Over invoice alloc', %s);
            """,
            (sch_a, pay_d, sib1, inv_d2, cashier_a),
            "REFUND_EXCEEDS_INVOICE_ALLOCATION",
            "refund exceeding individual invoice allocation",
        )
        # Wrong student on invoice-linked refund
        _assert_raises(
            primary_scratch_url,
            """
            INSERT INTO refunds (
                school_id, refund_no, payment_id, student_id, invoice_id, amount,
                refund_mode, reason, requested_by
            ) VALUES (%s, 'M19-A-REF-MISM', %s, %s, %s, 50.00, 'CASH', 'Wrong stu', %s);
            """,
            (sch_a, pay_d, sib2, inv_d2, cashier_a),
            "REFUND_ALLOCATION_MISMATCH",
            "wrong student for invoice-linked refund",
        )
        return "Invoice allocation cap and ownership mismatch enforced on refunds"

    def test_d4_advance_only_refund_ownership_and_available_balance_validation() -> str:
        # Case A: pay_d has advance_amount = 0.00; invoice_id IS NULL refund for unrelated student sib2 must be rejected.
        # Case B: p_adv1 has 200.00 utilized on sac_1 (800.00 available); refund of 850.00 (even though <= 1000.00 total) must be rejected.
        with connect_db(primary_scratch_url, autocommit=False) as conn:
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO refunds (
                            school_id, refund_no, payment_id, student_id, invoice_id, amount,
                            refund_mode, reason, requested_by
                        ) VALUES (%s, 'M19-A-REF-ADVMIS', %s, %s, NULL, 50.00, 'CASH', 'Cross student adv refund', %s);
                        """,
                        (sch_a, pay_d, sib2, cashier_a),
                    )
                conn.commit()
                raise AssertionError(
                    "MISSING_DB_SAFEGUARD: erp_validate_refund_integrity() allowed invoice_id IS NULL refund "
                    "for unrelated student sib2 on invoice-only payment (advance_amount=0.00) without ownership/balance check."
                )
            except psycopg2.Error:
                conn.rollback()

        with connect_db(primary_scratch_url, autocommit=False) as conn:
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO refunds (
                            school_id, refund_no, payment_id, student_id, invoice_id, amount,
                            refund_mode, reason, requested_by
                        ) VALUES (%s, 'M19-A-REF-ADVOVER', %s, %s, NULL, 850.00, 'CASH', 'Exceeds unutilized advance', %s);
                        """,
                        (sch_a, p_adv1, sib1, cashier_a),
                    )
                conn.commit()
                raise AssertionError(
                    "MISSING_DB_SAFEGUARD: erp_validate_refund_integrity() allowed 850.00 advance-only refund "
                    "when student_advance_credits available balance was only 800.00."
                )
            except psycopg2.Error:
                conn.rollback()
        return "Advance-only refund student ownership and available balance validated"

    def test_d5_concurrent_excessive_refund_rejection() -> str:
        # Remaining available on pay_d = 1000 - 250 = 750.
        # Two concurrent workers try 500 each -> at most one can commit (500 <= 750; 500+500=1000 > 750).
        barrier = threading.Barrier(2)

        def refund_worker(idx: int) -> str:
            with connect_db(primary_scratch_url, autocommit=False) as wconn:
                barrier.wait(timeout=10)
                try:
                    with wconn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO refunds (
                                school_id, refund_no, payment_id, student_id, invoice_id, amount,
                                refund_mode, reason, requested_by
                            ) VALUES (%s, %s, %s, %s, %s, 400.00, 'CASH', 'Concurrent refund', %s);
                            """,
                            (
                                sch_a,
                                f"M19-A-REF-CONC{idx}",
                                pay_d,
                                sib1,
                                inv_d2 if idx == 1 else inv_d1,
                                cashier_a,
                            ),
                        )
                    wconn.commit()
                    return "COMMITTED"
                except psycopg2.Error as exc:
                    wconn.rollback()
                    return f"REJECTED:{str(exc).splitlines()[0]}"

        # First refund inv_d2 (400) vs inv_d1 (350 left on inv_d1? wait inv_d1 has 600-250=350 left!).
        # So let's use a fresh clean 1000.00 payment for clean 600 vs 600 concurrent race!
        inv_c = make_invoice(sch_a, ay_a, sib1, staff_a, "M19-A-INV-DC", Decimal("1000.00"))
        pay_dc = str(uuid.uuid4())
        _exec_sql(
            primary_scratch_url,
            """
            INSERT INTO payments (
                id, school_id, payment_no, primary_student_id, total_amount, allocated_amount, advance_amount,
                payment_mode, status, collected_by, collected_by_role
            ) VALUES (%s, %s, 'M19-A-PAY-DC', %s, 1000.00, 1000.00, 0.00, 'CASH', 'COMPLETED', %s, 'CASHIER');
            INSERT INTO payment_allocations (school_id, payment_id, student_id, invoice_id, allocated_amount)
            VALUES (%s, %s, %s, %s, 1000.00);
            """,
            (pay_dc, sch_a, sib1, cashier_a, sch_a, pay_dc, sib1, inv_c),
        )

        barrier2 = threading.Barrier(2)

        def refund_dc_worker(idx: int) -> str:
            with connect_db(primary_scratch_url, autocommit=False) as wconn:
                barrier2.wait(timeout=10)
                try:
                    with wconn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO refunds (
                                school_id, refund_no, payment_id, student_id, invoice_id, amount,
                                refund_mode, reason, requested_by
                            ) VALUES (%s, %s, %s, %s, %s, 600.00, 'CASH', 'Concurrent 600 refund', %s);
                            """,
                            (sch_a, f"M19-A-REF-DC{idx}", pay_dc, sib1, inv_c, cashier_a),
                        )
                    wconn.commit()
                    return "COMMITTED"
                except psycopg2.Error as exc:
                    wconn.rollback()
                    return f"REJECTED:{str(exc).splitlines()[0]}"

        with ThreadPoolExecutor(max_workers=2) as pool:
            res = [f.result() for f in (pool.submit(refund_dc_worker, 1), pool.submit(refund_dc_worker, 2))]

        committed = [r for r in res if r == "COMMITTED"]
        rejected = [r for r in res if r.startswith("REJECTED:") and "REFUND_EXCEEDS_" in r]
        assert len(committed) == 1 and len(rejected) == 1, f"Unexpected concurrent refund outcomes: {res}"
        return f"Concurrent excessive refund blocked via payments FOR UPDATE lock: {res}"

    def test_d6_refund_identity_and_amount_immutability() -> str:
        ref_mut = str(uuid.uuid4())
        _exec_sql(
            primary_scratch_url,
            """
            INSERT INTO refunds (
                id, school_id, refund_no, payment_id, student_id, invoice_id, amount,
                refund_mode, reason, requested_by
            ) VALUES (%s, %s, 'M19-A-REF-IMM', %s, %s, %s, 50.00, 'CASH', 'Test immutability', %s);
            """,
            (ref_mut, sch_a, pay_d, sib1, inv_d1, cashier_a),
        )
        for sql_stmt, params, frag, label in (
            ("UPDATE refunds SET payment_id = %s WHERE id = %s;", (p_no_adv, ref_mut), "REFUND_PAYMENT_IMMUTABLE", "payment_id"),
            ("UPDATE refunds SET student_id = %s WHERE id = %s;", (sib2, ref_mut), "REFUND_STUDENT_IMMUTABLE", "student_id"),
            ("UPDATE refunds SET amount = 60.00 WHERE id = %s;", (ref_mut,), "REFUND_AMOUNT_IMMUTABLE", "amount"),
            ("UPDATE refunds SET invoice_id = %s WHERE id = %s;", (inv_d2, ref_mut), "REFUND_INVOICE_IMMUTABLE", "invoice_id"),
        ):
            _assert_raises(primary_scratch_url, sql_stmt, params, frag, f"mutate refund.{label}")
        return "Refund payment_id, student_id, amount, and invoice_id immutability enforced"

    def test_d7_invalid_refund_status_transition_rejection() -> str:
        ref_t = str(uuid.uuid4())
        _exec_sql(
            primary_scratch_url,
            """
            INSERT INTO refunds (
                id, school_id, refund_no, payment_id, student_id, invoice_id, amount,
                refund_mode, reason, requested_by
            ) VALUES (%s, %s, 'M19-A-REF-TR1', %s, %s, %s, 40.00, 'CASH', 'Transition check', %s);
            """,
            (ref_t, sch_a, pay_d, sib1, inv_d1, cashier_a),
        )
        # REQUESTED -> PROCESSED invalid
        _assert_raises(
            primary_scratch_url,
            "UPDATE refunds SET status = 'PROCESSED' WHERE id = %s;",
            (ref_t,),
            "REFUND_INVALID_TRANSITION",
            "REQUESTED -> PROCESSED",
        )
        # REQUESTED -> APPROVED ok; APPROVED -> REQUESTED invalid
        _exec_sql(primary_scratch_url, "UPDATE refunds SET status = 'APPROVED', approved_by = %s WHERE id = %s;", (staff_a, ref_t))
        _assert_raises(
            primary_scratch_url,
            "UPDATE refunds SET status = 'REQUESTED' WHERE id = %s;",
            (ref_t,),
            "REFUND_INVALID_TRANSITION",
            "APPROVED -> REQUESTED",
        )
        # Terminal REJECTED cannot transition
        _exec_sql(
            primary_scratch_url,
            "UPDATE refunds SET status = 'REJECTED', rejected_by = %s, rejected_at = CURRENT_TIMESTAMP, rejection_reason = 'No' WHERE id = %s;",
            (staff_a, ref_t),
        )
        _assert_raises(
            primary_scratch_url,
            "UPDATE refunds SET status = 'APPROVED' WHERE id = %s;",
            (ref_t,),
            "REFUND_TERMINAL_STATE",
            "REJECTED -> APPROVED",
        )
        # Terminal PROCESSED cannot transition
        _assert_raises(
            primary_scratch_url,
            "UPDATE refunds SET status = 'REJECTED' WHERE id = %s;",
            (ref_d1,),
            "REFUND_TERMINAL_STATE",
            "PROCESSED -> REJECTED",
        )
        return "Invalid refund status transitions and terminal-state mutations rejected"

    def test_d8_duplicate_refund_idempotency_rejection() -> str:
        return _assert_raises(
            primary_scratch_url,
            """
            INSERT INTO refunds (
                school_id, refund_no, payment_id, student_id, invoice_id, amount,
                refund_mode, reason, requested_by, idempotency_key
            ) VALUES (%s, 'M19-A-REF-IDEMDUP', %s, %s, %s, 10.00, 'CASH', 'Dup', %s, 'ref-idem-d1');
            """,
            (sch_a, pay_d, sib1, inv_d1, cashier_a),
            "uq_refunds_school_idemp",
            "duplicate refund idempotency_key",
        )

    def test_d9_refund_reversal_overlap_prevention() -> str:
        # 1. REVERSED payment cannot receive refunds
        inv_rev = make_invoice(sch_a, ay_a, sib1, staff_a, "M19-A-INV-REV1", Decimal("300.00"))
        pay_rev = str(uuid.uuid4())
        _exec_sql(
            primary_scratch_url,
            """
            INSERT INTO payments (
                id, school_id, payment_no, primary_student_id, total_amount, allocated_amount, advance_amount,
                payment_mode, status, collected_by, collected_by_role
            ) VALUES (%s, %s, 'M19-A-PAY-REV1', %s, 300.00, 300.00, 0.00, 'CASH', 'COMPLETED', %s, 'CASHIER');
            INSERT INTO payment_allocations (school_id, payment_id, student_id, invoice_id, allocated_amount)
            VALUES (%s, %s, %s, %s, 300.00);
            UPDATE payments
            SET status = 'REVERSED',
                reversed_at = CURRENT_TIMESTAMP,
                reversed_by = %s,
                reversal_reason = 'Wrong entry',
                reversal_idempotency_key = 'rev-idem-1'
            WHERE id = %s;
            """,
            (pay_rev, sch_a, sib1, cashier_a, sch_a, pay_rev, sib1, inv_rev, staff_a, pay_rev),
        )
        _assert_raises(
            primary_scratch_url,
            """
            INSERT INTO refunds (
                school_id, refund_no, payment_id, student_id, invoice_id, amount,
                refund_mode, reason, requested_by
            ) VALUES (%s, 'M19-A-REF-ONREV', %s, %s, %s, 50.00, 'CASH', 'On reversed', %s);
            """,
            (sch_a, pay_rev, sib1, inv_rev, cashier_a),
            "REFUND_INVALID_PAYMENT_STATUS",
            "refund on REVERSED payment",
        )
        # 2. Payment with refunded_amount > 0 cannot become REVERSED
        _assert_raises(
            primary_scratch_url,
            "UPDATE payments SET status = 'REVERSED' WHERE id = %s;",
            (pay_d,),
            "chk_payments_refund_reversal_exclusive",
            "REVERSED payment with refunded_amount > 0",
        )
        # 3. Payment with active REQUESTED refund (while refunded_amount is still 0.00) must also not become REVERSED
        inv_ov = make_invoice(sch_a, ay_a, sib1, staff_a, "M19-A-INV-OV1", Decimal("300.00"))
        pay_ov = str(uuid.uuid4())
        _exec_sql(
            primary_scratch_url,
            """
            INSERT INTO payments (
                id, school_id, payment_no, primary_student_id, total_amount, allocated_amount, advance_amount,
                payment_mode, status, collected_by, collected_by_role
            ) VALUES (%s, %s, 'M19-A-PAY-OV1', %s, 300.00, 300.00, 0.00, 'CASH', 'COMPLETED', %s, 'CASHIER');
            INSERT INTO payment_allocations (school_id, payment_id, student_id, invoice_id, allocated_amount)
            VALUES (%s, %s, %s, %s, 300.00);
            INSERT INTO refunds (
                school_id, refund_no, payment_id, student_id, invoice_id, amount,
                refund_mode, reason, status, requested_by
            ) VALUES (%s, %s, %s, %s, %s, 100.00, 'CASH', 'Pending refund', 'REQUESTED', %s);
            """,
            (pay_ov, sch_a, sib1, cashier_a, sch_a, pay_ov, sib1, inv_ov, sch_a, "M19-A-REF-OV1", pay_ov, sib1, inv_ov, cashier_a),
        )
        with connect_db(primary_scratch_url, autocommit=False) as conn:
            try:
                with conn.cursor() as cur:
                    cur.execute("UPDATE payments SET status = 'REVERSED' WHERE id = %s;", (pay_ov,))
                conn.commit()
                raise AssertionError(
                    "MISSING_DB_SAFEGUARD: Payment updated to REVERSED despite having an active REQUESTED refund "
                    "(chk_payments_refund_reversal_exclusive only checks refunded_amount = 0.00)."
                )
            except psycopg2.Error:
                conn.rollback()
        return "Refund and reversal overlap blocked in all directions"

    def test_d10_original_payment_allocation_and_ledger_preservation() -> str:
        with connect_db(primary_scratch_url) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*), SUM(allocated_amount) FROM payment_allocations WHERE payment_id = %s;", (pay_d,))
                cnt, tot = cur.fetchone()
                assert cnt == 2 and tot == Decimal("1000.00"), f"Original allocations altered: {cnt}, {tot}"
                cur.execute("SELECT COUNT(*) FROM student_fee_ledger WHERE reference_id = %s;", (pay_d,))
                assert cur.fetchone()[0] == 1
        _assert_raises(
            primary_scratch_url,
            "DELETE FROM payment_allocations WHERE payment_id = %s;",
            (pay_d,),
            "Append-only ledger table",
            "delete allocation after refund",
        )
        return "Original payment_allocations (1000.00) and student_fee_ledger rows preserved cleanly"

    rec.check("D1_valid_partial_refund", test_d1_valid_partial_refund)
    rec.check("D2_cumulative_refund_exceeding_payment_rejection", test_d2_cumulative_refund_exceeding_payment_rejection)
    rec.check("D3_refund_exceeding_invoice_allocation_rejection", test_d3_refund_exceeding_invoice_allocation_rejection)
    rec.check("D4_advance_only_refund_ownership_and_available_balance_validation", test_d4_advance_only_refund_ownership_and_available_balance_validation)
    rec.check("D5_concurrent_excessive_refund_rejection", test_d5_concurrent_excessive_refund_rejection)
    rec.check("D6_refund_identity_and_amount_immutability", test_d6_refund_identity_and_amount_immutability)
    rec.check("D7_invalid_refund_status_transition_rejection", test_d7_invalid_refund_status_transition_rejection)
    rec.check("D8_duplicate_refund_idempotency_rejection", test_d8_duplicate_refund_idempotency_rejection)
    rec.check("D9_refund_reversal_overlap_prevention", test_d9_refund_reversal_overlap_prevention)
    rec.check("D10_original_payment_allocation_and_ledger_preservation", test_d10_original_payment_allocation_and_ledger_preservation)

    # =========================================================================
    # E. Cheque lifecycle
    # =========================================================================
    inv_chq = make_invoice(sch_a, ay_a, sib1, staff_a, "M19-A-INV-CHQ", Decimal("1500.00"))
    pay_chq_pend = str(uuid.uuid4())
    pay_chq_fail = str(uuid.uuid4())

    def test_e1_pending_cheque_blocks_confirmed_records() -> str:
        _exec_sql(
            primary_scratch_url,
            """
            INSERT INTO payments (
                id, school_id, payment_no, primary_student_id, advance_student_id,
                total_amount, allocated_amount, advance_amount, payment_mode, instrument_ref,
                status, deposit_date, pending_allocation_plan, collected_by, collected_by_role
            ) VALUES (
                %s, %s, 'M19-A-PAY-CHQP', %s, %s, 1500.00, 1500.00, 0.00, 'CHEQUE', 'CHQ-1001',
                'PENDING', '2026-12-01', '{"allocations":[{"invoice":"inv_chq","amount":"1500.00"}]}'::jsonb,
                %s, 'CASHIER'
            );
            """,
            (pay_chq_pend, sch_a, sib1, sib1, cashier_a),
        )
        _assert_raises(
            primary_scratch_url,
            "INSERT INTO payment_allocations (school_id, payment_id, student_id, invoice_id, allocated_amount) VALUES (%s, %s, %s, %s, 1500.00);",
            (sch_a, pay_chq_pend, sib1, inv_chq),
            "CHEQUE_STATE_GUARD",
            "alloc on PENDING cheque",
        )
        _assert_raises(
            primary_scratch_url,
            """
            INSERT INTO receipts (school_id, receipt_no, payment_id, payer_name, total_amount, issued_by, payment_snapshot)
            VALUES (%s, 'M19-A-RCP-CHQP', %s, 'Parent', 1500.00, %s, '{"mode":"CHEQUE"}'::jsonb);
            """,
            (sch_a, pay_chq_pend, cashier_a),
            "CHEQUE_STATE_GUARD",
            "receipt on PENDING cheque",
        )
        _assert_raises(
            primary_scratch_url,
            """
            INSERT INTO student_advance_credits (school_id, student_id, source_payment_id, original_amount, created_by)
            VALUES (%s, %s, %s, 100.00, %s);
            """,
            (sch_a, sib1, pay_chq_pend, cashier_a),
            "CHEQUE_STATE_GUARD",
            "advance credit on PENDING cheque",
        )
        return "PENDING cheque commits with 0 child rows and rejects allocations, receipt, and advance credit"

    def test_e2_failed_cheque_blocks_confirmed_records() -> str:
        _exec_sql(
            primary_scratch_url,
            """
            INSERT INTO payments (
                id, school_id, payment_no, primary_student_id, total_amount, allocated_amount, advance_amount,
                payment_mode, instrument_ref, status, collected_by, collected_by_role
            ) VALUES (%s, %s, 'M19-A-PAY-CHQF', %s, 500.00, 500.00, 0.00, 'CHEQUE', 'CHQ-FAIL', 'FAILED', %s, 'CASHIER');
            """,
            (pay_chq_fail, sch_a, sib1, cashier_a),
        )
        for stmt, params, label in (
            ("INSERT INTO payment_allocations (school_id, payment_id, student_id, invoice_id, allocated_amount) VALUES (%s, %s, %s, %s, 500.00);", (sch_a, pay_chq_fail, sib1, inv_chq), "alloc on FAILED"),
            ("INSERT INTO receipts (school_id, receipt_no, payment_id, payer_name, total_amount, issued_by, payment_snapshot) VALUES (%s, 'M19-A-RCP-CHQF', %s, 'Parent', 500.00, %s, '{\"mode\":\"CHEQUE\"}'::jsonb);", (sch_a, pay_chq_fail, cashier_a), "receipt on FAILED"),
            ("INSERT INTO student_advance_credits (school_id, student_id, source_payment_id, original_amount, created_by) VALUES (%s, %s, %s, 500.00, %s);", (sch_a, sib1, pay_chq_fail, cashier_a), "advance on FAILED"),
        ):
            _assert_raises(primary_scratch_url, stmt, params, "CHEQUE_STATE_GUARD", label)
        return "FAILED payment rejects payment_allocations, receipts, and student_advance_credits"

    def test_e3_valid_cleared_cheque_allocation() -> str:
        with connect_db(primary_scratch_url, autocommit=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE payments
                    SET status = 'COMPLETED',
                        cleared_date = '2026-12-03',
                        cleared_at = CURRENT_TIMESTAMP,
                        cleared_by = %s,
                        clearance_idempotency_key = 'clr-idem-1'
                    WHERE id = %s;

                    INSERT INTO payment_allocations (school_id, payment_id, student_id, invoice_id, allocated_amount)
                    VALUES (%s, %s, %s, %s, 1500.00);

                    INSERT INTO receipts (
                        school_id, receipt_no, payment_id, payer_name, total_amount,
                        issued_by, payment_snapshot, branding_snapshot
                    ) VALUES (
                        %s, 'M19-A-RCP-CHQC', %s, 'Parent', 1500.00,
                        %s, '{"mode":"CHEQUE","instrument_ref":"CHQ-1001"}'::jsonb, '{"school_name":"School A"}'::jsonb
                    );
                    """,
                    (staff_a, pay_chq_pend, sch_a, pay_chq_pend, sib1, inv_chq, sch_a, pay_chq_pend, cashier_a),
                )
            conn.commit()
        return "PENDING cheque cleared to COMPLETED with allocation and receipt committed"

    def test_e4_pre_clearance_bounce_no_confirmed_records() -> str:
        pay_pre_bnc = str(uuid.uuid4())
        _exec_sql(
            primary_scratch_url,
            """
            INSERT INTO payments (
                id, school_id, payment_no, primary_student_id, total_amount, allocated_amount, advance_amount,
                payment_mode, instrument_ref, status, deposit_date, collected_by, collected_by_role
            ) VALUES (%s, %s, 'M19-A-PAY-BNC1', %s, 700.00, 700.00, 0.00, 'CHEQUE', 'CHQ-BNC1', 'PENDING', '2026-12-01', %s, 'CASHIER');
            UPDATE payments
            SET status = 'BOUNCED',
                bounced_date = '2026-12-03',
                bounced_at = CURRENT_TIMESTAMP,
                bounced_by = %s,
                bounce_reason = 'Insufficient funds',
                bounce_idempotency_key = 'bnc-idem-1'
            WHERE id = %s;
            """,
            (pay_pre_bnc, sch_a, sib1, cashier_a, staff_a, pay_pre_bnc),
        )
        for stmt, params, label in (
            ("INSERT INTO payment_allocations (school_id, payment_id, student_id, invoice_id, allocated_amount) VALUES (%s, %s, %s, %s, 700.00);", (sch_a, pay_pre_bnc, sib1, inv_chq), "alloc on pre-clearance BOUNCED"),
            ("INSERT INTO receipts (school_id, receipt_no, payment_id, payer_name, total_amount, issued_by, payment_snapshot) VALUES (%s, 'M19-A-RCP-BNC1', %s, 'Parent', 700.00, %s, '{\"mode\":\"CHEQUE\"}'::jsonb);", (sch_a, pay_pre_bnc, cashier_a), "receipt on pre-clearance BOUNCED"),
            ("INSERT INTO student_advance_credits (school_id, student_id, source_payment_id, original_amount, created_by) VALUES (%s, %s, %s, 700.00, %s);", (sch_a, sib1, pay_pre_bnc, cashier_a), "advance on pre-clearance BOUNCED"),
        ):
            _assert_raises(primary_scratch_url, stmt, params, "CHEQUE_STATE_GUARD", label)
        return "Pre-clearance BOUNCED cheque commits with 0 child rows and blocks allocations/receipt/advance"

    def test_e5_post_clearance_bounce_preserves_historical_records() -> str:
        _exec_sql(
            primary_scratch_url,
            """
            UPDATE payments
            SET status = 'BOUNCED',
                bounced_date = '2026-12-05',
                bounced_at = CURRENT_TIMESTAMP,
                bounced_by = %s,
                bounce_reason = 'Post-clearance return memo',
                bounce_idempotency_key = 'bnc-idem-post1'
            WHERE id = %s;
            """,
            (staff_a, pay_chq_pend),
        )
        with connect_db(primary_scratch_url) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM payment_allocations WHERE payment_id = %s;", (pay_chq_pend,))
                alloc_cnt = cur.fetchone()[0]
                cur.execute("SELECT COUNT(*) FROM receipts WHERE payment_id = %s;", (pay_chq_pend,))
                rcp_cnt = cur.fetchone()[0]
                assert alloc_cnt == 1 and rcp_cnt == 1
        return "Post-clearance BOUNCED transition preserves existing allocations and receipt"

    def test_e6_invalid_payment_status_transition_rejection() -> str:
        # 1. Existing guard blocks COMPLETED -> PENDING/FAILED when allocations or receipts exist
        _assert_raises(
            primary_scratch_url,
            "UPDATE payments SET status = 'PENDING' WHERE id = %s;",
            (pay_d,),
            "PAYMENT_STATUS_GUARD",
            "COMPLETED -> PENDING with allocations",
        )
        # 2. Terminal BOUNCED (post-clearance with valid allocations) reactivation back to COMPLETED
        #    must ALSO be rejected by the DB status transition guard (not masked by allocation sum mismatch).
        with connect_db(primary_scratch_url, autocommit=False) as conn:
            try:
                with conn.cursor() as cur:
                    cur.execute("UPDATE payments SET status = 'COMPLETED' WHERE id = %s;", (pay_chq_pend,))
                conn.commit()
                raise AssertionError(
                    "MISSING_DB_SAFEGUARD: erp_guard_cheque_state() allowed invalid terminal transition "
                    "BOUNCED -> COMPLETED (no state transition matrix enforced on payments.status)."
                )
            except psycopg2.Error:
                conn.rollback()
        return "Invalid payment status transitions rejected"

    def test_e7_duplicate_clearance_and_bounce_idempotency() -> str:
        _assert_raises(
            primary_scratch_url,
            "UPDATE payments SET clearance_idempotency_key = 'clr-idem-1' WHERE id = %s;",
            (pay_chq_fail,),
            "uq_payments_clearance_idemp",
            "duplicate clearance_idempotency_key",
        )
        _assert_raises(
            primary_scratch_url,
            "UPDATE payments SET bounce_idempotency_key = 'bnc-idem-1' WHERE id = %s;",
            (pay_chq_fail,),
            "uq_payments_bounce_idemp",
            "duplicate bounce_idempotency_key",
        )
        return "Duplicate clearance_idempotency_key and bounce_idempotency_key rejected per school"

    rec.check("E1_pending_cheque_blocks_confirmed_records", test_e1_pending_cheque_blocks_confirmed_records)
    rec.check("E2_failed_cheque_blocks_confirmed_records", test_e2_failed_cheque_blocks_confirmed_records)
    rec.check("E3_valid_cleared_cheque_allocation", test_e3_valid_cleared_cheque_allocation)
    rec.check("E4_pre_clearance_bounce_no_confirmed_records", test_e4_pre_clearance_bounce_no_confirmed_records)
    rec.check("E5_post_clearance_bounce_preserves_historical_records", test_e5_post_clearance_bounce_preserves_historical_records)
    rec.check("E6_invalid_payment_status_transition_rejection", test_e6_invalid_payment_status_transition_rejection)
    rec.check("E7_duplicate_clearance_and_bounce_idempotency", test_e7_duplicate_clearance_and_bounce_idempotency)

    # =========================================================================
    # F. Cashier daily closing
    # =========================================================================
    cdc_1 = str(uuid.uuid4())

    def test_f1_valid_physical_cash_reconciliation() -> str:
        _exec_sql(
            primary_scratch_url,
            """
            INSERT INTO cashier_daily_closings (
                id, school_id, closing_no, cashier_id, cashier_role, business_date,
                opening_cash_amount, confirmed_cash_collections, cash_refunds_outflow,
                authorized_cash_corrections, correction_reason, correction_authorized_by,
                expected_closing_cash, actual_counted_cash, difference_amount,
                non_cash_summary_snapshot, status, idempotency_key
            ) VALUES (
                %s, %s, 'M19-A-CLS-000001', %s, 'CASHIER', '2026-12-01',
                1000.00, 2500.00, 200.00, -100.00, 'Approved petty cash', %s,
                3200.00, 3190.00, -10.00,
                '{"UPI":1500.00,"NEFT":700.00}'::jsonb, 'SUBMITTED', 'cls-idem-1'
            );
            """,
            (cdc_1, sch_a, cashier_a, staff_a),
        )
        return "Valid physical cash closing (expected=3200, actual=3190, diff=-10) committed with informational non-cash snapshot"

    def test_f2_unknown_opening_cash_not_zero() -> str:
        # Unknown opening_cash_amount NULL -> expected & difference MUST be NULL
        cdc_null = str(uuid.uuid4())
        _exec_sql(
            primary_scratch_url,
            """
            INSERT INTO cashier_daily_closings (
                id, school_id, closing_no, cashier_id, cashier_role, business_date,
                opening_cash_amount, confirmed_cash_collections, cash_refunds_outflow,
                expected_closing_cash, actual_counted_cash, difference_amount, status
            ) VALUES (
                %s, %s, 'M19-A-CLS-NULLOK', %s, 'CASHIER', '2026-12-02',
                NULL, 500.00, 0.00, NULL, 500.00, NULL, 'SUBMITTED'
            );
            """,
            (cdc_null, sch_a, cashier_a),
        )
        # Fabricating 0.00 expected_closing_cash when opening_cash_amount is NULL must fail
        _assert_raises(
            primary_scratch_url,
            """
            INSERT INTO cashier_daily_closings (
                school_id, closing_no, cashier_id, cashier_role, business_date,
                opening_cash_amount, confirmed_cash_collections, cash_refunds_outflow,
                expected_closing_cash, actual_counted_cash, difference_amount
            ) VALUES (%s, 'M19-A-CLS-NULLBAD1', %s, 'CASHIER', '2026-12-03', NULL, 500.00, 0.00, 500.00, 500.00, 0.00);
            """,
            (sch_a, cashier_a),
            "CASHIER_CLOSING_NULL_INCONSISTENCY",
            "NULL opening with non-NULL expected_closing_cash",
        )
        # Known opening with NULL expected must fail
        _assert_raises(
            primary_scratch_url,
            """
            INSERT INTO cashier_daily_closings (
                school_id, closing_no, cashier_id, cashier_role, business_date,
                opening_cash_amount, confirmed_cash_collections, cash_refunds_outflow,
                expected_closing_cash, actual_counted_cash, difference_amount
            ) VALUES (%s, 'M19-A-CLS-NULLBAD2', %s, 'CASHIER', '2026-12-04', 0.00, 500.00, 0.00, NULL, 500.00, NULL);
            """,
            (sch_a, cashier_a),
            "CASHIER_CLOSING_EXPECTED_REQUIRED",
            "Known opening with NULL expected_closing_cash",
        )
        return "Unknown opening cash preserves NULL expected/difference and rejects fabricated zero assumptions"

    def test_f3_incorrect_expected_cash_or_difference_rejection() -> str:
        _assert_raises(
            primary_scratch_url,
            """
            INSERT INTO cashier_daily_closings (
                school_id, closing_no, cashier_id, cashier_role, business_date,
                opening_cash_amount, confirmed_cash_collections, cash_refunds_outflow,
                expected_closing_cash, actual_counted_cash, difference_amount
            ) VALUES (%s, 'M19-A-CLS-MATH1', %s, 'CASHIER', '2026-12-05', 100.00, 500.00, 50.00, 551.00, 550.00, -1.00);
            """,
            (sch_a, cashier_a),
            "chk_cdc_expected_math",
            "wrong expected_closing_cash",
        )
        _assert_raises(
            primary_scratch_url,
            """
            INSERT INTO cashier_daily_closings (
                school_id, closing_no, cashier_id, cashier_role, business_date,
                opening_cash_amount, confirmed_cash_collections, cash_refunds_outflow,
                expected_closing_cash, actual_counted_cash, difference_amount
            ) VALUES (%s, 'M19-A-CLS-MATH2', %s, 'CASHIER', '2026-12-06', 100.00, 500.00, 50.00, 550.00, 540.00, 0.00);
            """,
            (sch_a, cashier_a),
            "chk_cdc_diff_math",
            "wrong difference_amount",
        )
        return "Incorrect expected_closing_cash and difference_amount rejected by CHECK constraints"

    def test_f4_duplicate_cashier_date_closing_rejection() -> str:
        _assert_raises(
            primary_scratch_url,
            """
            INSERT INTO cashier_daily_closings (
                school_id, closing_no, cashier_id, cashier_role, business_date,
                actual_counted_cash
            ) VALUES (%s, 'M19-A-CLS-DUP1', %s, 'CASHIER', '2026-12-01', 100.00);
            """,
            (sch_a, cashier_a),
            "uq_cdc_school_cashier_date",
            "duplicate (school_id, cashier_id, business_date)",
        )
        _assert_raises(
            primary_scratch_url,
            """
            INSERT INTO cashier_daily_closings (
                school_id, closing_no, cashier_id, cashier_role, business_date,
                actual_counted_cash, idempotency_key
            ) VALUES (%s, 'M19-A-CLS-DUPIDEM', %s, 'CASHIER', '2026-12-07', 100.00, 'cls-idem-1');
            """,
            (sch_a, cashier_a2),
            "uq_cdc_school_idemp",
            "duplicate closing idempotency_key",
        )
        return "Duplicate cashier/date closing and idempotency_key rejected"

    def test_f5_direct_approved_insertion_rejection() -> str:
        with connect_db(primary_scratch_url, autocommit=False) as conn:
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO cashier_daily_closings (
                            school_id, closing_no, cashier_id, cashier_role, business_date,
                            actual_counted_cash, status
                        ) VALUES (%s, 'M19-A-CLS-DIRAPP', %s, 'CASHIER', '2026-12-08', 100.00, 'APPROVED');
                        """,
                        (sch_a, cashier_a2),
                    )
                conn.commit()
                raise AssertionError(
                    "MISSING_DB_SAFEGUARD: erp_protect_cashier_daily_closing() allowed direct INSERT with "
                    "status='APPROVED' (even with approved_by IS NULL / approved_at IS NULL)."
                )
            except psycopg2.Error:
                conn.rollback()
        return "Direct APPROVED closing insertion rejected"

    def test_f6_valid_submitted_to_approved_transition() -> str:
        _assert_raises(
            primary_scratch_url,
            "UPDATE cashier_daily_closings SET status = 'APPROVED' WHERE id = %s;",
            (cdc_1,),
            "CASHIER_CLOSING_APPROVER_REQUIRED",
            "approve without approved_by",
        )
        _exec_sql(
            primary_scratch_url,
            """
            UPDATE cashier_daily_closings
            SET status = 'APPROVED',
                approved_by = %s,
                approved_at = CURRENT_TIMESTAMP,
                approval_remarks = 'Verified cash drawer'
            WHERE id = %s;
            """,
            (staff_a, cdc_1),
        )
        return "SUBMITTED -> APPROVED requires approved_by/approved_at and commits cleanly"

    def test_f7_approved_closing_immutability() -> str:
        _assert_raises(
            primary_scratch_url,
            "UPDATE cashier_daily_closings SET approval_remarks = 'Tampered' WHERE id = %s;",
            (cdc_1,),
            "CASHIER_CLOSING_APPROVED_IMMUTABLE",
            "UPDATE APPROVED closing",
        )
        _assert_raises(
            primary_scratch_url,
            "DELETE FROM cashier_daily_closings WHERE id = %s;",
            (cdc_1,),
            "CASHIER_CLOSING_DELETE_PROHIBITED",
            "DELETE closing",
        )
        return "APPROVED closing UPDATE and any closing DELETE blocked"

    def test_f8_cross_school_closing_rejection() -> str:
        # 1. Invalid school_id and UPDATE school_id are blocked
        _assert_raises(
            primary_scratch_url,
            """
            INSERT INTO cashier_daily_closings (
                school_id, closing_no, cashier_id, cashier_role, business_date, actual_counted_cash
            ) VALUES (%s, 'M19-BAD-CLS', %s, 'CASHIER', '2026-12-09', 100.00);
            """,
            (str(uuid.uuid4()), cashier_a),
            "cashier_daily_closings_school_id_fkey",
            "invalid school_id FK",
        )
        # 2. Cross-school actor ownership: School A inserting a closing using School B's cashier_id
        with connect_db(primary_scratch_url, autocommit=False) as conn:
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO cashier_daily_closings (
                            school_id, closing_no, cashier_id, cashier_role, business_date, actual_counted_cash
                        ) VALUES (%s, 'M19-A-CLS-XACTOR', %s, 'CASHIER', '2026-12-09', 100.00);
                        """,
                        (sch_a, cashier_b),
                    )
                conn.commit()
                raise AssertionError(
                    "MISSING_DB_SAFEGUARD: School A accepted a cashier_daily_closings row referencing School B's "
                    "cashier_id (erp_protect_cashier_daily_closing does not verify (school_id, cashier_id) ownership)."
                )
            except psycopg2.Error:
                conn.rollback()
        return "Cross-school closing rejected"

    rec.check("F1_valid_physical_cash_reconciliation", test_f1_valid_physical_cash_reconciliation)
    rec.check("F2_unknown_opening_cash_not_zero", test_f2_unknown_opening_cash_not_zero)
    rec.check("F3_incorrect_expected_cash_or_difference_rejection", test_f3_incorrect_expected_cash_or_difference_rejection)
    rec.check("F4_duplicate_cashier_date_closing_rejection", test_f4_duplicate_cashier_date_closing_rejection)
    rec.check("F5_direct_approved_insertion_rejection", test_f5_direct_approved_insertion_rejection)
    rec.check("F6_valid_submitted_to_approved_transition", test_f6_valid_submitted_to_approved_transition)
    rec.check("F7_approved_closing_immutability", test_f7_approved_closing_immutability)
    rec.check("F8_cross_school_closing_rejection", test_f8_cross_school_closing_rejection)

    # =========================================================================
    # G. Rollback and upgrade safety (isolated scratch databases)
    # =========================================================================

    def test_g1_rollback_guard_coverage_on_populated_db() -> str:
        # On primary_scratch_url (which has populated 019 records across all categories),
        # rollback MUST fail unconditionally even when erp.allow_destructive_019_rollback = 'YES'.
        sql_rb = ROLLBACK_019.read_text(encoding="utf-8")
        with connect_db(primary_scratch_url, autocommit=False) as conn:
            try:
                with conn.cursor() as cur:
                    cur.execute("SET erp.allow_destructive_019_rollback = 'YES';")
                    conn.commit()
                    cur.execute(sql_rb)
                conn.commit()
                raise AssertionError("Rollback 019 unexpectedly succeeded on populated financial database!")
            except psycopg2.Error as exc:
                conn.rollback()
                assert "Rollback 019 unconditionally blocked" in str(exc), f"Unexpected rollback error: {exc}"
        return "Unconditional rollback refusal verified on populated Migration 019 DB with override='YES'"

    def test_g2_fresh_migration_execution() -> str:
        with connect_db(primary_scratch_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT COUNT(*) FROM information_schema.tables
                    WHERE table_schema = 'public'
                      AND table_name IN (
                          'payment_preview_batches',
                          'student_advance_credits',
                          'advance_credit_applications',
                          'cashier_daily_closings'
                      );
                    """
                )
                assert cur.fetchone()[0] == 4
                cur.execute("SELECT COUNT(*) FROM id_entity_types WHERE entity_type = 'CASHIER_CLOSING';")
                assert cur.fetchone()[0] == 1
        return "All 4 Migration 019 tables and CASHIER_CLOSING entity type verified"

    rec.check("G1_unconditional_rollback_refusal_on_populated_db", test_g1_rollback_guard_coverage_on_populated_db)
    rec.check("G2_fresh_migration_execution", test_g2_fresh_migration_execution)

    # Isolated 018 -> rollback -> reapply & 018 -> 019 upgrade preservation DB
    upg_db = make_scratch_db_name()
    telemetry["upgrade_scratch_dbs"].append(upg_db)
    upg_url = build_db_url(base_url, upg_db)
    create_scratch_database(base_url, upg_db)
    try:
        for fname in [f for f in MIGRATION_FILES if f != MIGRATION_019.name]:
            execute_sql_file(upg_url, MIGRATIONS_DIR / fname)
        execute_sql_file(upg_url, SEED_FILE)

        # Pre-019 historical records (including legacy ONLINE_GATEWAY payment permitted in 007)
        u_sch = str(uuid.uuid4())
        u_stu = str(uuid.uuid4())
        u_ay = str(uuid.uuid4())
        u_act = str(uuid.uuid4())
        u_inv = str(uuid.uuid4())
        u_pay_cash = str(uuid.uuid4())
        u_pay_gw = str(uuid.uuid4())
        u_rcp = str(uuid.uuid4())
        _exec_sql(
            upg_url,
            """
            INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
            VALUES (%s, 'UPG19', 'Upgrade 019 School', 'ACTIVE', 'APPROVED', TRUE);
            INSERT INTO academic_years (id, school_id, year_code, name, start_date, end_date, is_current, status)
            VALUES (%s, %s, '2026-27', '2026-27', '2026-04-01', '2027-03-31', TRUE, 'ACTIVE');
            INSERT INTO students (id, school_id, student_code, first_name, full_name)
            VALUES (%s, %s, 'UPG19-S-0001', 'Hist', 'Historical Student');
            INSERT INTO fee_invoices (
                id, school_id, invoice_no, student_id, academic_year_id, billing_period,
                issue_date, due_date, subtotal_amount, total_amount, paid_amount, status, created_by
            ) VALUES (%s, %s, 'UPG19-INV-1', %s, %s, '2026-12', '2026-12-01', '2026-12-10', 1000.00, 1000.00, 1000.00, 'PAID', %s);

            INSERT INTO payments (
                id, school_id, payment_no, primary_student_id, total_amount, allocated_amount, advance_amount,
                payment_mode, status, collected_by, collected_by_role
            ) VALUES
                (%s, %s, 'UPG19-PAY-1', %s, 600.00, 600.00, 0.00, 'CASH', 'COMPLETED', %s, 'CASHIER'),
                (%s, %s, 'UPG19-PAY-GW0', %s, 400.00, 400.00, 0.00, 'ONLINE_GATEWAY', 'COMPLETED', %s, 'CASHIER');

            INSERT INTO payment_allocations (school_id, payment_id, student_id, invoice_id, allocated_amount)
            VALUES
                (%s, %s, %s, %s, 600.00),
                (%s, %s, %s, %s, 400.00);

            INSERT INTO receipts (id, school_id, receipt_no, payment_id, payer_name, total_amount, issued_by)
            VALUES (%s, %s, 'UPG19-RCP-1', %s, 'Hist Parent', 600.00, %s);
            """,
            (
                u_sch, u_ay, u_sch, u_stu, u_sch, u_inv, u_sch, u_stu, u_ay, u_act,
                u_pay_cash, u_sch, u_stu, u_act,
                u_pay_gw, u_sch, u_stu, u_act,
                u_sch, u_pay_cash, u_stu, u_inv,
                u_sch, u_pay_gw, u_stu, u_inv,
                u_rcp, u_sch, u_pay_cash, u_act,
            ),
        )

        # Apply Migration 019 upgrade
        execute_sql_file(upg_url, MIGRATION_019)

        def test_g3_clean_rollback_and_reapply() -> str:
            # Clean DB can roll back and reapply cleanly (even with pre-019 historical records!)
            execute_sql_file(upg_url, ROLLBACK_019)
            with connect_db(upg_url) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT COUNT(*) FROM information_schema.tables
                        WHERE table_schema = 'public'
                          AND table_name IN (
                              'payment_preview_batches',
                              'student_advance_credits',
                              'advance_credit_applications',
                              'cashier_daily_closings'
                          );
                        """
                    )
                    assert cur.fetchone()[0] == 0
                    cur.execute(
                        """
                        SELECT COUNT(*) FROM pg_constraint
                        WHERE conname IN ('payments_payment_mode_check', 'payments_status_check', 'refunds_refund_mode_check');
                        """
                    )
                    assert cur.fetchone()[0] == 3
            execute_sql_file(upg_url, MIGRATION_019)
            return "Clean rollback (restoring 007 objects) and Migration 019 reapply succeeded"

        def test_g4_existing_financial_records_preserved_during_upgrade() -> str:
            with connect_db(upg_url) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT payment_mode, refunded_amount, status FROM payments WHERE id = %s;",
                        (u_pay_gw,),
                    )
                    mode, ref_amt, st = cur.fetchone()
                    assert mode == "ONLINE_GATEWAY" and ref_amt == Decimal("0.00") and st == "COMPLETED"
                    cur.execute("SELECT payment_snapshot, branding_snapshot FROM receipts WHERE id = %s;", (u_rcp,))
                    psnap, bsnap = cur.fetchone()
                    assert psnap == {} and bsnap == {}
            return "Pre-019 payments (incl. legacy ONLINE_GATEWAY) and receipts preserved across 018->019->rollback->019"

        def test_g5_unconditional_rollback_refusal_with_protected_history() -> str:
            _exec_sql(
                upg_url,
                """
                INSERT INTO payment_preview_batches (
                    school_id, created_by, created_by_role, payment_mode,
                    total_amount, allocated_amount, advance_amount,
                    preview_hash, state_fingerprint, preview_expires_at, status
                ) VALUES (%s, %s, 'CASHIER', 'CASH', 100.00, 100.00, 0.00, 'h', 'f', NOW() + interval '10 min', 'PREVIEWED');
                """,
                (u_sch, u_act),
            )
            sql_rb = ROLLBACK_019.read_text(encoding="utf-8")
            with connect_db(upg_url, autocommit=False) as conn:
                try:
                    with conn.cursor() as cur:
                        cur.execute("SET erp.allow_destructive_019_rollback = 'YES';")
                        conn.commit()
                        cur.execute(sql_rb)
                    conn.commit()
                    raise AssertionError("Rollback unexpectedly succeeded with populated payment_preview_batches!")
                except psycopg2.Error as exc:
                    conn.rollback()
                    assert "Rollback 019 unconditionally blocked" in str(exc)
            return "Unconditional rollback refused on upgraded DB with non-executed payment_preview_batches + override=YES"

        rec.check("G3_clean_rollback_and_reapply", test_g3_clean_rollback_and_reapply)
        rec.check("G4_existing_financial_records_preserved_during_upgrade", test_g4_existing_financial_records_preserved_during_upgrade)
        rec.check("G5_unconditional_rollback_refusal_with_protected_history", test_g5_unconditional_rollback_refusal_with_protected_history)
    finally:
        telemetry["dropped"].append((upg_db, drop_scratch_database(base_url, upg_db)))

    telemetry["migration_019_summary"] = f"Executed {len(rec.results)} Migration 019 financial integrity tests."
    return rec.results, telemetry


def main() -> int:
    base_url, _ = load_test_database_url()
    verify_local_postgres(base_url)

    primary_db = make_scratch_db_name()
    primary_url = build_db_url(base_url, primary_db)
    dropped_primary = False
    telemetry: dict = {}
    results: list[dict] = []

    create_scratch_database(base_url, primary_db)
    try:
        for fname in MIGRATION_FILES:
            execute_sql_file(primary_url, MIGRATIONS_DIR / fname)
        execute_sql_file(primary_url, SEED_FILE)
        if MIGRATION_019.name not in MIGRATION_FILES:
            execute_sql_file(primary_url, MIGRATION_019)

        results, telemetry = run_migration_019_tests(base_url, primary_url)
    finally:
        dropped_primary = drop_scratch_database(base_url, primary_db)

    counts = {"PASS": 0, "FAIL": 0, "PENDING": 0, "SKIPPED": 0}
    for row in results:
        counts[row["status"]] += 1
        print(f"[{row['status']}] {row['test']}: {row['detail']}")

    print(
        f"SUMMARY: PASS={counts['PASS']} FAIL={counts['FAIL']} "
        f"PENDING={counts['PENDING']} SKIPPED={counts['SKIPPED']} TOTAL={len(results)}"
    )
    print(f"PRIMARY_SCRATCH_DROPPED={dropped_primary} NAME={primary_db}")
    for upg_name, upg_dropped in telemetry.get("dropped", []):
        print(f"UPGRADE_SCRATCH_DROPPED={upg_dropped} NAME={upg_name}")

    return 0 if counts["FAIL"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
