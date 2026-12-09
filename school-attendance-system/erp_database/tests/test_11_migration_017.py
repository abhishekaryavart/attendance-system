"""Validation checks for Migration 017: billing extensions, revisions, assignments, concurrency & guarded rollback."""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg2

from db_helpers import (
    MIGRATIONS_DIR,
    ROLLBACKS_DIR,
    SEED_FILE,
    TestSuiteRecorder,
    build_db_url,
    connect_db,
    create_scratch_database,
    drop_scratch_database,
    execute_sql_file,
    make_scratch_db_name,
)


def run_migration_017_tests(base_url: str, primary_scratch_url: str) -> tuple[list[dict], dict]:
    rec = TestSuiteRecorder("migration_017")
    telemetry: dict = {"conflict_scratch_db": None, "upgrade_scratch_db": None, "dropped": []}

    # 1. Fresh 001..017 schema inspection
    def check_fresh_017_schema() -> str:
        with connect_db(primary_scratch_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT COUNT(*) FROM pg_tables WHERE schemaname = 'public'
                      AND tablename IN (
                          'school_billing_policies', 'billing_periods', 'fee_structure_sets',
                          'student_fee_assignments', 'late_fee_rules', 'invoice_late_fee_applications',
                          'invoice_generation_batches'
                      );
                    """
                )
                assert cur.fetchone()[0] == 7
                cur.execute(
                    """
                    SELECT COUNT(*) FROM pg_indexes WHERE schemaname = 'public'
                      AND indexname IN (
                          'uq_fee_structures_set_head', 'uq_fee_structures_legacy_unique',
                          'uq_fee_invoices_school_idemp', 'uq_fii_active_obligation',
                          'uq_fii_active_one_time_head', 'uq_igb_school_idemp'
                      );
                    """
                )
                assert cur.fetchone()[0] == 6
        return "Fresh 001..017 billing tables and partial unique indexes verified"

    rec.check("fresh_install_017_schema_objects", check_fresh_017_schema)

    # 2. Pre-migration conflict detection stops safely on invalid blank fee_heads.head_code
    conf_db = make_scratch_db_name()
    telemetry["conflict_scratch_db"] = conf_db
    conf_url = build_db_url(base_url, conf_db)
    create_scratch_database(base_url, conf_db)
    try:
        for i in range(1, 17):
            fname = next(Path(MIGRATIONS_DIR).glob(f"{i:03d}_*.sql")).name
            execute_sql_file(conf_url, Path(MIGRATIONS_DIR) / fname)
        sch_c = str(uuid.uuid4())
        with connect_db(conf_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
                    VALUES (%s, 'CNF17-1', 'Conflict 17 School', 'ACTIVE', 'APPROVED', TRUE);
                    INSERT INTO fee_heads (school_id, head_code, name)
                    VALUES (%s, '   ', 'Blank Code Fee');
                    """,
                    (sch_c, sch_c),
                )
            conn.commit()

        def check_pre_migration_abort() -> str:
            try:
                execute_sql_file(conf_url, Path(MIGRATIONS_DIR) / "017_billing_and_fee_extensions.sql")
                raise AssertionError("Migration 017 should abort cleanly on blank head_code")
            except psycopg2.Error as exc:
                assert "blank fee_heads" in str(exc).lower()
            with connect_db(conf_url) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT COUNT(*) FROM fee_heads WHERE school_id = %s;", (sch_c,))
                    assert cur.fetchone()[0] == 1
            return "Migration 017 aborted safely on conflict without mutating/deleting rows"

        rec.check("pre_migration_conflict_abort", check_pre_migration_abort)
    finally:
        telemetry["dropped"].append((conf_db, drop_scratch_database(base_url, conf_db)))

    # 3. Full 001..016 -> 017 upgrade + backfill + billing periods + concurrency + void + guarded rollback
    upg_db = make_scratch_db_name()
    telemetry["upgrade_scratch_db"] = upg_db
    upg_url = build_db_url(base_url, upg_db)
    create_scratch_database(base_url, upg_db)
    try:
        for i in range(1, 17):
            fname = next(Path(MIGRATIONS_DIR).glob(f"{i:03d}_*.sql")).name
            execute_sql_file(upg_url, Path(MIGRATIONS_DIR) / fname)
        execute_sql_file(upg_url, SEED_FILE)

        sch, ay1, ay2, cls1, cls2 = (str(uuid.uuid4()) for _ in range(5))
        s1, s2 = str(uuid.uuid4()), str(uuid.uuid4())
        fh_adm, fh_tui, fh_exm, fh_comp = (str(uuid.uuid4()) for _ in range(4))
        inv_old = str(uuid.uuid4())

        with connect_db(upg_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
                    VALUES (%s, 'UP17-1001', 'Upgrade 17 School', 'ACTIVE', 'APPROVED', TRUE);

                    INSERT INTO academic_years (id, school_id, year_code, name, start_date, end_date, is_current, status)
                    VALUES
                        (%s, %s, '2026-27', 'AY 2026-27', '2026-06-01', '2027-05-31', TRUE, 'ACTIVE'),
                        (%s, %s, '2027-28', 'AY 2027-28', '2027-06-01', '2028-05-31', FALSE, 'UPCOMING');

                    INSERT INTO classes (id, school_id, class_code, name, numeric_order)
                    VALUES
                        (%s, %s, 'CLS-1', 'Grade 1', 1),
                        (%s, %s, 'CLS-2', 'Grade 2', 2);

                    INSERT INTO students (id, school_id, student_code, first_name, full_name)
                    VALUES
                        (%s, %s, 'UP17-1001-S-0001', 'Asha', 'Asha Patel'),
                        (%s, %s, 'UP17-1001-S-0002', 'Bala', 'Bala Patel');

                    INSERT INTO fee_heads (id, school_id, head_code, name, category, frequency)
                    VALUES
                        (%s, %s, 'ADM', 'Admission Fee', 'ADMISSION', 'ONE_TIME'),
                        (%s, %s, 'TUI', 'Tuition Fee', 'TUITION', 'MONTHLY'),
                        (%s, %s, 'EXM', 'Exam Fee', 'EXAM', 'ANNUAL'),
                        (%s, %s, 'COMP', 'Computer Lab', 'LAB', 'MONTHLY');

                    -- Class 1 unambiguous active rows -> backfills fee_structure_sets
                    INSERT INTO fee_structures (school_id, academic_year_id, class_id, fee_head_id, amount, is_active)
                    VALUES
                        (%s, %s, %s, %s, 2000.00, TRUE),
                        (%s, %s, %s, %s, 500.00, TRUE);

                    -- Class 2 mixed active/inactive rows -> ambiguous, must stay structure_set_id IS NULL
                    INSERT INTO fee_structures (school_id, academic_year_id, class_id, fee_head_id, amount, is_active)
                    VALUES
                        (%s, %s, %s, %s, 2200.00, TRUE),
                        (%s, %s, %s, %s, 400.00, FALSE);

                    -- Pre-existing invoice & item
                    INSERT INTO fee_invoices (id, school_id, invoice_no, student_id, academic_year_id, billing_period, issue_date, due_date, subtotal_amount, total_amount, paid_amount, status, created_by)
                    VALUES (%s, %s, 'UP17-1001-INV-000001', %s, %s, '2026-06', '2026-06-01', '2026-06-15', 2000.00, 2000.00, 500.00, 'PARTIAL', %s);
                    INSERT INTO fee_invoice_items (school_id, invoice_id, fee_head_id, description, quantity, unit_amount, discount_amount, net_amount)
                    VALUES (%s, %s, %s, 'June Tuition', 1, 2000.00, 0.00, 2000.00);
                    """,
                    (
                        sch,
                        ay1, sch, ay2, sch,
                        cls1, sch, cls2, sch,
                        s1, sch, s2, sch,
                        fh_adm, sch, fh_tui, sch, fh_exm, sch, fh_comp, sch,
                        sch, ay1, cls1, fh_tui, sch, ay1, cls1, fh_comp,
                        sch, ay1, cls2, fh_tui, sch, ay1, cls2, fh_comp,
                        inv_old, sch, s1, ay1, sch,
                        sch, inv_old, fh_tui,
                    ),
                )
            conn.commit()

        def verify_upgrade_and_backfill() -> str:
            execute_sql_file(upg_url, Path(MIGRATIONS_DIR) / "017_billing_and_fee_extensions.sql")
            with connect_db(upg_url) as conn:
                with conn.cursor() as cur:
                    # Unambiguous CLS-1 backfilled cleanly with NULL dates
                    cur.execute(
                        "SELECT status, effective_from, effective_to FROM fee_structure_sets WHERE school_id = %s AND class_id = %s;",
                        (sch, cls1),
                    )
                    r1 = cur.fetchone()
                    assert r1 is not None and r1[0] == "ACTIVE" and r1[1] is None and r1[2] is None
                    # Ambiguous CLS-2 kept unlinked
                    cur.execute(
                        "SELECT COUNT(*) FROM fee_structures WHERE school_id = %s AND class_id = %s AND structure_set_id IS NULL;",
                        (sch, cls2),
                    )
                    assert cur.fetchone()[0] == 2
                    # Pre-existing invoice items synced cleanly
                    cur.execute(
                        "SELECT student_id::text, academic_year_id::text, is_active_charge FROM fee_invoice_items WHERE invoice_id = %s;",
                        (inv_old,),
                    )
                    r_item = cur.fetchone()
                    assert r_item == (s1, ay1, True)
            return "016->017 upgrade backfilled unambiguous sets without inventing dates, preserved ambiguous sets & existing invoices"

        rec.check("upgrade_016_to_017_and_backfill", verify_upgrade_and_backfill)

        def verify_periods_revisions_assignments_late_fees() -> str:
            fh_new = str(uuid.uuid4())
            bp_mon = str(uuid.uuid4())
            bp_ann = str(uuid.uuid4())
            lfr_id = str(uuid.uuid4())
            lf_inv1 = str(uuid.uuid4())
            lf_inv2 = str(uuid.uuid4())
            with connect_db(upg_url) as conn:
                with conn.cursor() as cur:
                    # Extended categories & frequencies
                    cur.execute(
                        """
                        INSERT INTO fee_heads (id, school_id, head_code, name, category, frequency)
                        VALUES (%s, %s, 'SPORTS', 'Sports Fee', 'SPORTS', 'EXAM_SPECIFIC');
                        """,
                        (fh_new, sch),
                    )
                    # Out-of-session period fails cleanly
                    conn.commit()

                try:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO billing_periods (school_id, academic_year_id, period_code, name, period_type, start_date, end_date, due_date, created_by)
                            VALUES (%s, %s, 'BAD-OUT', 'Bad', 'MONTHLY', '2026-04-01', '2026-04-30', '2026-04-10', %s);
                            """,
                            (sch, ay1, sch),
                        )
                    conn.commit()
                    raise AssertionError("Out-of-session billing period succeeded")
                except psycopg2.Error:
                    conn.rollback()

                # Coexisting June Monthly + Annual billing period succeed; overlapping second June Monthly rejected
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO billing_periods (id, school_id, academic_year_id, period_code, name, period_type, start_date, end_date, due_date, created_by)
                        VALUES
                            (%s, %s, %s, '2026-06', 'June 2026', 'MONTHLY', '2026-06-01', '2026-06-30', '2026-06-15', %s),
                            (%s, %s, %s, 'ANN-2026', 'Annual 2026-27', 'ANNUAL', '2026-06-01', '2027-05-31', '2026-07-10', %s);
                        """,
                        (bp_mon, sch, ay1, sch, bp_ann, sch, ay1, sch),
                    )
                conn.commit()

                try:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO billing_periods (school_id, academic_year_id, period_code, name, period_type, start_date, end_date, due_date, created_by)
                            VALUES (%s, %s, '2026-06-DUP', 'June Overlap', 'MONTHLY', '2026-06-15', '2026-07-10', '2026-07-05', %s);
                            """,
                            (sch, ay1, sch),
                        )
                    conn.commit()
                    raise AssertionError("Overlapping same-type MONTHLY period succeeded")
                except psycopg2.Error:
                    conn.rollback()

                # Student fee assignment overlap prevention & late fee window check
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO student_fee_assignments (school_id, student_id, academic_year_id, fee_head_id, assignment_type, override_amount, effective_from, effective_to, approved_by)
                        VALUES (%s, %s, %s, %s, 'OVERRIDE', 1500.00, '2026-06-01', '2026-09-30', %s);
                        """,
                        (sch, s1, ay1, fh_tui, sch),
                    )
                conn.commit()

                try:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO student_fee_assignments (school_id, student_id, academic_year_id, fee_head_id, assignment_type, override_amount, effective_from, effective_to, approved_by)
                            VALUES (%s, %s, %s, %s, 'OVERRIDE', 1200.00, '2026-09-01', '2026-12-31', %s);
                            """,
                            (sch, s1, ay1, fh_tui, sch),
                        )
                    conn.commit()
                    raise AssertionError("Overlapping student_fee_assignments succeeded")
                except psycopg2.Error:
                    conn.rollback()

                # Late fee rule & overlap rejection
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO late_fee_rules (id, school_id, rule_code, name, calculation_type, rate_value, grace_days, created_by)
                        VALUES (%s, %s, 'LFR-1', 'Late Fee 10/day', 'PER_DAY', 10.00, 5, %s);
                        INSERT INTO fee_invoices (id, school_id, invoice_no, student_id, academic_year_id, billing_period, issue_date, due_date, subtotal_amount, total_amount, status, created_by)
                        VALUES
                            (%s, %s, 'UP17-1001-INV-LF1', %s, %s, 'LF-1', '2026-06-25', '2026-06-30', 50.00, 50.00, 'ISSUED', %s),
                            (%s, %s, 'UP17-1001-INV-LF2', %s, %s, 'LF-2', '2026-06-28', '2026-06-30', 50.00, 50.00, 'ISSUED', %s);
                        INSERT INTO invoice_late_fee_applications (school_id, source_invoice_id, fine_invoice_id, fine_rule_id, application_period_key, charge_start_date, charge_end_date, overdue_days, base_amount, fine_amount, applied_by)
                        VALUES (%s, %s, %s, %s, '2026-06-21..2026-06-25', '2026-06-21', '2026-06-25', 5, 2000.00, 50.00, %s);
                        """,
                        (
                            lfr_id, sch, sch,
                            lf_inv1, sch, s1, ay1, sch,
                            lf_inv2, sch, s1, ay1, sch,
                            sch, inv_old, lf_inv1, lfr_id, sch,
                        ),
                    )
                conn.commit()

                try:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO invoice_late_fee_applications (school_id, source_invoice_id, fine_invoice_id, fine_rule_id, application_period_key, charge_start_date, charge_end_date, overdue_days, base_amount, fine_amount, applied_by)
                            VALUES (%s, %s, %s, %s, '2026-06-24..2026-06-28', '2026-06-24', '2026-06-28', 5, 2000.00, 50.00, %s);
                            """,
                            (sch, inv_old, lf_inv2, lfr_id, sch),
                        )
                    conn.commit()
                    raise AssertionError("Overlapping overdue-day late fee application succeeded")
                except psycopg2.Error:
                    conn.rollback()

            return "Periods, coexisting schedules, assignment overlap & late fee window checks enforced"

        rec.check("periods_assignments_late_fee_constraints", verify_periods_revisions_assignments_late_fees)

        def verify_concurrent_obligation_void_and_paid_guard() -> str:
            barrier = threading.Barrier(2)

            def _create_obl(idx: int) -> bool:
                inv_id = str(uuid.uuid4())
                with connect_db(upg_url, autocommit=False) as c:
                    barrier.wait(timeout=10)
                    try:
                        with c.cursor() as cur:
                            cur.execute(
                                """
                                INSERT INTO fee_invoices (id, school_id, invoice_no, student_id, academic_year_id, billing_period, issue_date, due_date, subtotal_amount, total_amount, status, created_by)
                                VALUES (%s, %s, %s, %s, %s, '2026-07', '2026-07-01', '2026-07-10', 2000.00, 2000.00, 'ISSUED', %s);
                                INSERT INTO fee_invoice_items (school_id, invoice_id, fee_head_id, description, quantity, unit_amount, discount_amount, net_amount, billing_obligation_key)
                                VALUES (%s, %s, %s, 'July Tuition', 1, 2000.00, 0.00, 2000.00, 'MONTHLY:2026-07');
                                """,
                                (inv_id, sch, f"UP17-CONC-{idx}", s2, ay1, sch, sch, inv_id, fh_tui),
                            )
                        c.commit()
                        return True
                    except psycopg2.Error:
                        c.rollback()
                        return False

            with ThreadPoolExecutor(max_workers=2) as pool:
                res = list(pool.map(_create_obl, [1, 2]))
            assert sorted(res) == [False, True], f"Expected single concurrent charge winner: {res}"

            # One-time admission charge blocked across second academic year, until unpaid invoice is VOIDed
            inv_one = str(uuid.uuid4())
            inv_one_2 = str(uuid.uuid4())
            with connect_db(upg_url) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO fee_invoices (id, school_id, invoice_no, student_id, academic_year_id, billing_period, issue_date, due_date, subtotal_amount, total_amount, status, created_by)
                        VALUES (%s, %s, 'UP17-ADM-1', %s, %s, 'ONE_TIME-2026', '2026-06-01', '2026-06-15', 5000.00, 5000.00, 'ISSUED', %s);
                        INSERT INTO fee_invoice_items (school_id, invoice_id, fee_head_id, description, quantity, unit_amount, discount_amount, net_amount, billing_obligation_key, is_one_time_charge)
                        VALUES (%s, %s, %s, 'Admission Fee', 1, 5000.00, 0.00, 5000.00, 'ONE_TIME', TRUE);
                        """,
                        (inv_one, sch, s2, ay1, sch, sch, inv_one, fh_adm),
                    )
                conn.commit()

                try:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO fee_invoices (id, school_id, invoice_no, student_id, academic_year_id, billing_period, issue_date, due_date, subtotal_amount, total_amount, status, created_by)
                            VALUES (%s, %s, 'UP17-ADM-2', %s, %s, 'ONE_TIME-2027', '2027-06-01', '2027-06-15', 5000.00, 5000.00, 'ISSUED', %s);
                            INSERT INTO fee_invoice_items (school_id, invoice_id, fee_head_id, description, quantity, unit_amount, discount_amount, net_amount, billing_obligation_key, is_one_time_charge)
                            VALUES (%s, %s, %s, 'Admission Fee Repeat', 1, 5000.00, 0.00, 5000.00, 'ONE_TIME:2027', TRUE);
                            """,
                            (inv_one_2, sch, s2, ay2, sch, sch, inv_one_2, fh_adm),
                        )
                    conn.commit()
                    raise AssertionError("Duplicate ONE_TIME admission charge across sessions succeeded")
                except psycopg2.IntegrityError:
                    conn.rollback()

                # VOID unpaid inv_one -> allows re-issue cleanly
                with conn.cursor() as cur:
                    cur.execute("UPDATE fee_invoices SET status = 'VOID' WHERE id = %s;", (inv_one,))
                    cur.execute(
                        """
                        INSERT INTO fee_invoices (id, school_id, invoice_no, student_id, academic_year_id, billing_period, issue_date, due_date, subtotal_amount, total_amount, status, created_by)
                        VALUES (%s, %s, 'UP17-ADM-REISSUE', %s, %s, 'ONE_TIME-2026-R', '2026-06-02', '2026-06-15', 5000.00, 5000.00, 'ISSUED', %s);
                        INSERT INTO fee_invoice_items (school_id, invoice_id, fee_head_id, description, quantity, unit_amount, discount_amount, net_amount, billing_obligation_key, is_one_time_charge)
                        VALUES (%s, %s, %s, 'Admission Reissue', 1, 5000.00, 0.00, 5000.00, 'ONE_TIME:R', TRUE);
                        """,
                        (inv_one_2, sch, s2, ay1, sch, sch, inv_one_2, fh_adm),
                    )
                conn.commit()

                # Paid inv_old cannot be VOIDed or edited
                try:
                    with conn.cursor() as cur:
                        cur.execute("UPDATE fee_invoices SET status = 'VOID' WHERE id = %s;", (inv_old,))
                    conn.commit()
                    raise AssertionError("Paid invoice VOID should fail cleanly")
                except psycopg2.Error as exc:
                    conn.rollback()
                    assert "REQUIRES_STEP9_PAYMENT_REVERSAL" in str(exc)

            return "Concurrent duplicate obligation, cross-year ONE_TIME block, VOID reissue & paid-invoice protection verified"

        rec.check("concurrent_obligation_one_time_and_void_guard", verify_concurrent_obligation_void_and_paid_guard)

        def verify_guarded_rollback_017() -> str:
            try:
                execute_sql_file(upg_url, Path(ROLLBACKS_DIR) / "017_billing_and_fee_extensions_rollback.sql")
                raise AssertionError("Populated 017 rollback should refuse by default")
            except psycopg2.Error as exc:
                assert "Rollback 017 blocked" in str(exc)

            with connect_db(upg_url) as conn:
                with conn.cursor() as cur:
                    cur.execute("SET LOCAL erp.allow_destructive_017_rollback = 'YES';")
                    cur.execute(Path(ROLLBACKS_DIR, "017_billing_and_fee_extensions_rollback.sql").read_text(encoding="utf-8"))
                conn.commit()
            execute_sql_file(upg_url, Path(MIGRATIONS_DIR) / "017_billing_and_fee_extensions.sql")
            return "Guarded 017 rollback blocked when populated, ran under explicit override, and reapplied cleanly"

        rec.check("guarded_rollback_017_and_reapply", verify_guarded_rollback_017)
    finally:
        telemetry["dropped"].append((upg_db, drop_scratch_database(base_url, upg_db)))

    return rec.results, telemetry
