from __future__ import annotations

import sys
import uuid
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
    build_db_url,
    connect_db,
    create_scratch_database,
    drop_scratch_database,
    load_test_database_url,
    make_scratch_db_name,
    verify_local_postgres,
)

MIGRATION_019 = MIGRATIONS_DIR / "019_payment_and_financial_extensions.sql"
ROLLBACK_019 = ROLLBACKS_DIR / "019_payment_and_financial_extensions_rollback.sql"


def run_sql_file(db_url: str, path: Path, override_flag: bool = False) -> None:
    sql_text = path.read_text(encoding="utf-8")
    with connect_db(db_url, autocommit=False) as conn:
        try:
            with conn.cursor() as cur:
                if override_flag:
                    cur.execute("SET erp.allow_destructive_019_rollback = 'YES';")
                    conn.commit()
                cur.execute(sql_text)
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def assert_rollback_refused(db_url: str, label: str, expected_msg_part: str) -> None:
    try:
        run_sql_file(db_url, ROLLBACK_019, override_flag=True)
    except psycopg2.Error as exc:
        msg = str(exc).strip().splitlines()[0]
        if expected_msg_part not in msg:
            raise AssertionError(f"[{label}] Expected '{expected_msg_part}' in error, got: {exc}") from exc
        with connect_db(db_url, autocommit=True) as conn:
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
                cnt = cur.fetchone()[0]
                if cnt != 4:
                    raise AssertionError(f"[{label}] Expected all 4 tables intact, found {cnt}")
        print(f"PASS_REFUSAL: {label} -> {msg}")
        return
    raise AssertionError(f"[{label}] Rollback unexpectedly SUCCEEDED despite populated 019 data!")


def main() -> int:
    base_url, _ = load_test_database_url()
    verify_local_postgres(base_url)
    scratch_db = make_scratch_db_name()
    print(f"SCRATCH_DB: {scratch_db}")
    dropped = False

    try:
        create_scratch_database(base_url, scratch_db)
        db_url = build_db_url(base_url, scratch_db)

        for fname in MIGRATION_FILES:
            run_sql_file(db_url, MIGRATIONS_DIR / fname)
        run_sql_file(db_url, SEED_FILE)
        if MIGRATION_019.name not in MIGRATION_FILES:
            run_sql_file(db_url, MIGRATION_019)
        print("PASS: Applied 001-019 + seed.sql")

        # 1. Verify empty rollback restores exact 007 constraints, function, triggers
        run_sql_file(db_url, ROLLBACK_019, override_flag=False)
        with connect_db(db_url, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT conname FROM pg_constraint
                    WHERE conname IN (
                        'payments_payment_mode_check',
                        'payments_status_check',
                        'refunds_refund_mode_check'
                    )
                    ORDER BY conname;
                    """
                )
                cons = [r[0] for r in cur.fetchall()]
                assert cons == [
                    "payments_payment_mode_check",
                    "payments_status_check",
                    "refunds_refund_mode_check",
                ], f"Missing restored 007 constraints: {cons}"

                cur.execute(
                    """
                    SELECT tgname FROM pg_trigger
                    WHERE tgname IN (
                        'trg_verify_payment_sum_on_alloc',
                        'trg_verify_payment_sum_on_payment'
                    )
                      AND NOT tgisinternal
                    ORDER BY tgname;
                    """
                )
                trgs = [r[0] for r in cur.fetchall()]
                assert trgs == [
                    "trg_verify_payment_sum_on_alloc",
                    "trg_verify_payment_sum_on_payment",
                ], f"Missing restored 007 triggers: {trgs}"

                cur.execute(
                    "SELECT pg_get_functiondef('erp_verify_payment_allocation_sum()'::regprocedure);"
                )
                fn_def = cur.fetchone()[0]
                assert "BOUNCED" not in fn_def, "019 BOUNCED check leaked into restored 007 function"
        print("PASS: Empty rollback restored exact 007 constraints, function, and triggers")

        # Reapply 019 for populated financial history refusal tests
        run_sql_file(db_url, MIGRATION_019)

        with connect_db(db_url, autocommit=True) as conn:
            with conn.cursor() as cur:
                school_id = str(uuid.uuid4())
                cur.execute(
                    "INSERT INTO school_registry (id, school_code, school_name) VALUES (%s, %s, %s);",
                    (school_id, "TST001", "Test School"),
                )
                ay_id = str(uuid.uuid4())
                cur.execute(
                    """
                    INSERT INTO academic_years (id, school_id, year_code, name, start_date, end_date, is_current)
                    VALUES (%s, %s, '2026-27', 'Academic Year 2026-27', '2026-04-01', '2027-03-31', TRUE);
                    """,
                    (ay_id, school_id),
                )
                student_id = str(uuid.uuid4())
                cur.execute(
                    """
                    INSERT INTO students (id, school_id, student_code, first_name, full_name, date_of_birth, gender)
                    VALUES (%s, %s, 'TST001-S-0001', 'Test', 'Test Student', '2015-01-01', 'MALE');
                    """,
                    (student_id, school_id),
                )
                actor_id = str(uuid.uuid4())
                cur.execute(
                    """
                    INSERT INTO staff_registry (id, school_id, staff_code, source_table, full_name, role, status)
                    VALUES (%s, %s, 'TST001', 'admin_users', 'Principal Test', 'TEACHER_ADMIN', 'active');
                    """,
                    (actor_id, school_id),
                )

        # Case 1: payment_preview_batches (non-EXECUTED status = 'PREVIEWED')
        ppb_id = str(uuid.uuid4())
        with connect_db(db_url, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO payment_preview_batches (
                        id, school_id, created_by, created_by_role, payment_mode,
                        total_amount, allocated_amount, advance_amount,
                        preview_hash, state_fingerprint, preview_expires_at, status
                    ) VALUES (
                        %s, %s, %s, 'TEACHER_ADMIN', 'CASH',
                        500.00, 500.00, 0.00,
                        'hash1', 'fp1', NOW() + interval '15 minutes', 'PREVIEWED'
                    );
                    """,
                    (ppb_id, school_id, actor_id),
                )
        assert_rollback_refused(db_url, "payment_preview_batches(PREVIEWED) + override=YES", "blocked: 1 Migration 019")
        with connect_db(db_url, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM payment_preview_batches WHERE id = %s;", (ppb_id,))

        # Case 2: id_counters (CASHIER_CLOSING)
        with connect_db(db_url, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO id_counters (school_id, entity_type, prefix, pad_length, last_serial)
                    VALUES (%s, 'CASHIER_CLOSING', 'TST001-CLS-', 6, 1);
                    """,
                    (school_id,),
                )
        assert_rollback_refused(db_url, "id_counters(CASHIER_CLOSING) + override=YES", "blocked: 1 Migration 019")
        with connect_db(db_url, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM id_counters WHERE school_id = %s AND entity_type = 'CASHIER_CLOSING';",
                    (school_id,),
                )

        # Case 3: payments with populated 019 metadata (PENDING CHEQUE with deposit_date & pending_allocation_plan)
        pay_id = str(uuid.uuid4())
        with connect_db(db_url, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO payments (
                        id, school_id, payment_no, primary_student_id, advance_student_id, is_family_payment,
                        total_amount, allocated_amount, advance_amount, payment_mode,
                        status, collected_by, collected_by_role,
                        academic_year_id, deposit_date, pending_allocation_plan
                    ) VALUES (
                        %s, %s, 'TST001-PAY-000001', %s, %s, FALSE,
                        1000.00, 0.00, 1000.00, 'CHEQUE',
                        'PENDING', %s, 'TEACHER_ADMIN',
                        %s, CURRENT_DATE, '{"items":[]}'::jsonb
                    );
                    """,
                    (pay_id, school_id, student_id, student_id, actor_id, ay_id),
                )
        assert_rollback_refused(
            db_url,
            "payments(academic_year_id/deposit_date/pending_allocation_plan) + override=YES",
            "blocked: 1 Migration 019",
        )

        # Clear 019 fields on that payment, verify refunded_amount <> 0 triggers guard
        with connect_db(db_url, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE payments
                    SET academic_year_id = NULL,
                        deposit_date = NULL,
                        pending_allocation_plan = NULL,
                        refunded_amount = 50.00
                    WHERE id = %s;
                    """,
                    (pay_id,),
                )
        assert_rollback_refused(db_url, "payments(refunded_amount=50.00) + override=YES", "blocked: 1 Migration 019")

        # Case 4: payments with 019-only payment_mode = 'NEFT'
        with connect_db(db_url, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE payments
                    SET refunded_amount = 0.00,
                        payment_mode = 'NEFT'
                    WHERE id = %s;
                    """,
                    (pay_id,),
                )
        assert_rollback_refused(db_url, "payments(payment_mode='NEFT') + override=YES", "blocked: 1 Migration 019")

        # Case 5-8: Create one baseline COMPLETED CASH payment allocated to an invoice
        # (pure 007 baseline data, 0 Migration 019 records/columns populated),
        # then test receipts.payment_snapshot, refunds.idempotency_key,
        # fee_adjustments.idempotency_key, and cashier_daily_closings.
        inv_id = str(uuid.uuid4())
        pay2_id = str(uuid.uuid4())
        rec_id = str(uuid.uuid4())
        ref_id = str(uuid.uuid4())
        adj_id = str(uuid.uuid4())
        with connect_db(db_url, autocommit=False) as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE payments SET payment_mode = 'CHEQUE' WHERE id = %s;", (pay_id,))
                cur.execute(
                    """
                    INSERT INTO fee_invoices (
                        id, school_id, invoice_no, student_id, academic_year_id, billing_period,
                        issue_date, due_date, subtotal_amount, discount_amount, fine_amount, total_amount,
                        paid_amount, status, created_by
                    ) VALUES (
                        %s, %s, 'TST001-INV-000001', %s, %s, '2026-12',
                        CURRENT_DATE, CURRENT_DATE + 10, 1000.00, 0.00, 0.00, 1000.00,
                        1000.00, 'PAID', %s
                    );
                    INSERT INTO payments (
                        id, school_id, payment_no, primary_student_id, is_family_payment,
                        total_amount, allocated_amount, advance_amount, payment_mode,
                        status, collected_by, collected_by_role
                    ) VALUES (
                        %s, %s, 'TST001-PAY-000002', %s, FALSE,
                        1000.00, 1000.00, 0.00, 'CASH',
                        'COMPLETED', %s, 'TEACHER_ADMIN'
                    );
                    INSERT INTO payment_allocations (
                        school_id, payment_id, student_id, invoice_id, allocated_amount
                    ) VALUES (%s, %s, %s, %s, 1000.00);
                    """,
                    (
                        inv_id, school_id, student_id, ay_id, actor_id,
                        pay2_id, school_id, student_id, actor_id,
                        school_id, pay2_id, student_id, inv_id,
                    ),
                )
            conn.commit()

        with connect_db(db_url, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO receipts (
                        id, school_id, receipt_no, payment_id, payer_name,
                        total_amount, issued_by, payment_snapshot
                    ) VALUES (
                        %s, %s, 'TST001-RCP-000001', %s, 'Parent One',
                        1000.00, %s, '{"mode":"CASH"}'::jsonb
                    );
                    """,
                    (rec_id, school_id, pay2_id, actor_id),
                )
        assert_rollback_refused(db_url, "receipts(payment_snapshot) + override=YES", "blocked: 1 Migration 019")

        with connect_db(db_url, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO refunds (
                        id, school_id, refund_no, payment_id, student_id, invoice_id,
                        amount, refund_mode, reason, requested_by, idempotency_key
                    ) VALUES (
                        %s, %s, 'TST001-REF-000001', %s, %s, %s,
                        100.00, 'CASH', 'Guard check', %s, 'ref-idem-019'
                    );
                    """,
                    (ref_id, school_id, pay2_id, student_id, inv_id, actor_id),
                )
        assert_rollback_refused(db_url, "refunds(idempotency_key) + override=YES", "blocked: 2 Migration 019")

        with connect_db(db_url, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO fee_adjustments (
                        id, school_id, adjustment_no, student_id, invoice_id,
                        adjustment_type, direction, amount, reason, created_by, idempotency_key
                    ) VALUES (
                        %s, %s, 'TST001-ADJ-000001', %s, %s,
                        'WAIVER', 'CREDIT', 50.00, 'Guard check', %s, 'adj-idem-019'
                    );
                    """,
                    (adj_id, school_id, student_id, inv_id, actor_id),
                )
        assert_rollback_refused(db_url, "fee_adjustments(idempotency_key) + override=YES", "blocked: 3 Migration 019")

        # Case 8: cashier_daily_closings row (cumulative count = 4)
        cdc_id = str(uuid.uuid4())
        with connect_db(db_url, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO cashier_daily_closings (
                        id, school_id, closing_no, cashier_id, cashier_role,
                        business_date, actual_counted_cash
                    ) VALUES (
                        %s, %s, 'CLS-TEST-001', %s, 'TEACHER_ADMIN',
                        CURRENT_DATE, 100.00
                    );
                    """,
                    (cdc_id, school_id, actor_id),
                )
                cur.execute("SELECT COUNT(*) FROM cashier_daily_closings WHERE id = %s;", (cdc_id,))
                assert cur.fetchone()[0] == 1, "Cashier closing row was not inserted before rollback test"
        assert_rollback_refused(db_url, "cashier_daily_closings + override=YES", "blocked: 4 Migration 019")
        with connect_db(db_url, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM cashier_daily_closings WHERE id = %s;", (cdc_id,))
                assert cur.fetchone()[0] == 1, "Cashier closing record was lost after refused rollback"

        print("ALL_UNCONDITIONAL_GUARD_TESTS=PASS")
        return 0
    finally:
        dropped = drop_scratch_database(base_url, scratch_db)
        print(f"SCRATCH_DROPPED={dropped}")


if __name__ == "__main__":
    raise SystemExit(main())
