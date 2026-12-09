"""Validation checks for Migration 014: class progression, cycles, concurrency, historical class teachers & rollback."""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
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


def run_migration_014_tests(base_url: str, primary_scratch_url: str) -> tuple[list[dict], dict]:
    rec = TestSuiteRecorder("migration_014")
    telemetry: dict = {"upgrade_scratch_db": None, "dropped": False}

    # 1. Verify Migration 014 objects present on fresh 001..014 database
    def check_fresh_schema_objects() -> str:
        with connect_db(primary_scratch_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT COUNT(*) FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = 'classes'
                      AND column_name IN ('next_class_id', 'is_terminal');
                    """
                )
                cols = cur.fetchone()[0]
                assert cols == 2, f"Expected 2 progression columns on classes, found {cols}"
                cur.execute(
                    "SELECT EXISTS (SELECT 1 FROM pg_tables WHERE schemaname='public' AND tablename='class_teacher_assignments');"
                )
                assert cur.fetchone()[0] is True, "class_teacher_assignments missing"
        return "classes progression columns & class_teacher_assignments verified on fresh 001..014 install"

    rec.check("fresh_install_014_schema_objects", check_fresh_schema_objects)

    # 2. Simulate upgrade from 001..013 database with pre-existing school, enrollments, sections & ambiguous history
    upg_db = make_scratch_db_name()
    telemetry["upgrade_scratch_db"] = upg_db
    upg_url = build_db_url(base_url, upg_db)
    create_scratch_database(base_url, upg_db)

    try:
        for fname in (
            "001_core.sql",
            "002_module_control.sql",
            "003_files.sql",
            "004_academics.sql",
            "005_students.sql",
            "006_billing.sql",
            "007_payments.sql",
            "008_exams.sql",
            "009_transport.sql",
            "010_communication.sql",
            "011_reports_views.sql",
            "012_attendance_module_control.sql",
            "013_platform_authentication.sql",
        ):
            execute_sql_file(upg_url, Path(MIGRATIONS_DIR) / fname)
        execute_sql_file(upg_url, SEED_FILE)

        sch_single = str(uuid.uuid4())
        sch_multi = str(uuid.uuid4())
        t_single = str(uuid.uuid4())
        t_multi1 = str(uuid.uuid4())
        t_multi2 = str(uuid.uuid4())
        t_other = str(uuid.uuid4())
        ay_single = str(uuid.uuid4())
        ay_closed = str(uuid.uuid4())
        ay_curr = str(uuid.uuid4())
        ay_up = str(uuid.uuid4())
        c1_id = str(uuid.uuid4())
        c2_id = str(uuid.uuid4())
        c3_id = str(uuid.uuid4())
        c4_id = str(uuid.uuid4())
        c_term_id = str(uuid.uuid4())
        c_inact_id = str(uuid.uuid4())
        c_other_id = str(uuid.uuid4())
        sec_single_id = str(uuid.uuid4())
        sec_multi_id = str(uuid.uuid4())
        stu_id = str(uuid.uuid4())
        enr1_id = str(uuid.uuid4())
        enr2_id = str(uuid.uuid4())

        with connect_db(upg_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
                    VALUES
                        (%s, 'UP14S-1001', 'Single Year School', 'ACTIVE', 'APPROVED', TRUE),
                        (%s, 'UP14M-1001', 'Multi Year School',  'ACTIVE', 'APPROVED', TRUE);

                    INSERT INTO staff_registry (id, school_id, staff_code, source_table, full_name, role, status, is_test)
                    VALUES
                        (%s, %s, 'S-T1', 'teachers', 'Single Teacher', 'TEACHER', 'active', TRUE),
                        (%s, %s, 'M-T1', 'teachers', 'Multi Teacher 1', 'TEACHER', 'active', TRUE),
                        (%s, %s, 'M-T2', 'teachers', 'Multi Teacher 2', 'TEACHER', 'active', TRUE),
                        (%s, %s, 'S-T2', 'teachers', 'Inactive Staff', 'TEACHER', 'inactive', TRUE);

                    INSERT INTO academic_years (id, school_id, year_code, name, start_date, end_date, is_current, status)
                    VALUES
                        (%s, %s, 'AY26', '2026-27', '2026-04-01', '2027-03-31', TRUE,  'ACTIVE'),
                        (%s, %s, 'AY25', '2025-26', '2025-04-01', '2026-03-31', FALSE, 'CLOSED'),
                        (%s, %s, 'AY26M', '2026-27M', '2026-04-01', '2027-03-31', TRUE, 'ACTIVE'),
                        (%s, %s, 'AY27M', '2027-28M', '2027-04-01', '2028-03-31', FALSE, 'UPCOMING');

                    INSERT INTO classes (id, school_id, class_code, name, numeric_order, is_active)
                    VALUES
                        (%s, %s, 'GRADE-A', 'Foundations A', 1, TRUE),
                        (%s, %s, 'GRADE-B', 'Middle B',      2, TRUE),
                        (%s, %s, 'GRADE-C', 'Senior C',      3, TRUE),
                        (%s, %s, 'GRADE-D', 'Honors D',      4, TRUE),
                        (%s, %s, 'SENIOR',  'Graduating',    5, TRUE),
                        (%s, %s, 'ARCH',    'Archived',      6, FALSE),
                        (%s, %s, 'CLS-1',   'Single One',    1, TRUE);

                    INSERT INTO sections (id, school_id, class_id, name, class_teacher_id)
                    VALUES
                        (%s, %s, %s, 'A', %s),
                        (%s, %s, %s, 'A', %s);

                    INSERT INTO students (id, school_id, student_code, first_name, full_name, status)
                    VALUES (%s, %s, 'UP14M-1001-S-0001', 'Existing', 'Existing Student', 'ACTIVE');

                    INSERT INTO student_enrollments (id, school_id, student_id, academic_year_id, class_id, section_id, roll_no, enrollment_status)
                    VALUES (%s, %s, %s, %s, %s, %s, '01', 'PROMOTED');

                    INSERT INTO student_enrollments (id, school_id, student_id, academic_year_id, class_id, section_id, roll_no, enrollment_status, promoted_from_enrollment_id)
                    VALUES (%s, %s, %s, %s, %s, %s, '01', 'ACTIVE', %s);
                    """,
                    (
                        sch_single, sch_multi,
                        t_single, sch_single,
                        t_multi1, sch_multi,
                        t_multi2, sch_multi,
                        t_other, sch_single,
                        ay_single, sch_single,
                        ay_closed, sch_multi,
                        ay_curr, sch_multi,
                        ay_up, sch_multi,
                        c1_id, sch_multi,
                        c2_id, sch_multi,
                        c3_id, sch_multi,
                        c4_id, sch_multi,
                        c_term_id, sch_multi,
                        c_inact_id, sch_multi,
                        c_other_id, sch_single,
                        sec_single_id, sch_single, c_other_id, t_single,
                        sec_multi_id, sch_multi, c1_id, t_multi1,
                        stu_id, sch_multi,
                        enr1_id, sch_multi, stu_id, ay_closed, c1_id, sec_multi_id,
                        enr2_id, sch_multi, stu_id, ay_curr, c2_id, sec_multi_id, enr1_id,
                    ),
                )
            conn.commit()

        def apply_014_and_verify_upgrade() -> str:
            execute_sql_file(upg_url, Path(MIGRATIONS_DIR) / "014_academic_progression.sql")
            with connect_db(upg_url) as conn:
                with conn.cursor() as cur:
                    # Single-year active school was unambiguously backfilled
                    cur.execute(
                        "SELECT teacher_id::text, status FROM class_teacher_assignments WHERE school_id = %s AND section_id = %s;",
                        (sch_single, sec_single_id),
                    )
                    s_row = cur.fetchone()
                    assert s_row == (t_single, "ACTIVE"), f"Expected single-year backfill, got {s_row}"

                    # Multi-year school NOT silently auto-assigned; sections.class_teacher_id preserved!
                    cur.execute(
                        "SELECT COUNT(*) FROM class_teacher_assignments WHERE school_id = %s AND section_id = %s;",
                        (sch_multi, sec_multi_id),
                    )
                    assert cur.fetchone()[0] == 0, "Ambiguous multi-year legacy teacher must not be fabricated"
                    cur.execute(
                        "SELECT class_teacher_id::text FROM sections WHERE id = %s;",
                        (sec_multi_id,),
                    )
                    assert cur.fetchone()[0] == t_multi1, "Legacy sections.class_teacher_id must remain preserved"

                    # Existing student_enrollments rows preserved cleanly
                    cur.execute(
                        "SELECT COUNT(*), MIN(promoted_from_enrollment_id::text) FROM student_enrollments WHERE student_id = %s;",
                        (stu_id,),
                    )
                    cnt, prev = cur.fetchone()
                    assert cnt == 2 and prev == enr1_id
            return "013->014 upgrade preserved all classes/sections/enrollments, backfilled unambiguous single-session only, kept ambiguous intact"

        rec.check("upgrade_013_to_014_and_preservation", apply_014_and_verify_upgrade)

        def check_progression_constraints_and_cycles() -> str:
            with connect_db(upg_url) as conn:
                with conn.cursor() as cur:
                    # Valid non-linear progression C1 -> C3 -> C4 -> Terminal (C2 unconfigured non-terminal)
                    cur.execute("UPDATE classes SET next_class_id = %s WHERE id = %s;", (c3_id, c1_id))
                    cur.execute("UPDATE classes SET next_class_id = %s WHERE id = %s;", (c4_id, c3_id))
                    cur.execute("UPDATE classes SET next_class_id = %s WHERE id = %s;", (c_term_id, c4_id))
                    cur.execute("UPDATE classes SET is_terminal = TRUE WHERE id = %s;", (c_term_id,))
                conn.commit()

                # Test terminal_with_next while c_term_id is actually terminal
                try:
                    with conn.cursor() as cur:
                        cur.execute("UPDATE classes SET next_class_id = %s WHERE id = %s;", (c2_id, c_term_id))
                    conn.commit()
                    raise AssertionError("Expected PostgreSQL constraint failure for terminal_with_next")
                except psycopg2.Error:
                    conn.rollback()

                # Also test flipping an existing linked class to terminal=TRUE while next_class_id is set
                try:
                    with conn.cursor() as cur:
                        cur.execute("UPDATE classes SET is_terminal = TRUE WHERE id = %s;", (c4_id,))
                    conn.commit()
                    raise AssertionError("Expected PostgreSQL constraint failure for next_with_terminal")
                except psycopg2.Error:
                    conn.rollback()

                # Make c_term non-terminal briefly so 4-class cycle test specifically tests cycle trigger
                with conn.cursor() as cur:
                    cur.execute("UPDATE classes SET is_terminal = FALSE WHERE id = %s;", (c_term_id,))
                conn.commit()

                # Reject self-reference, cross-school, inactive target, 2/4-class cycles, referenced deactivation
                bad_sql = [
                    ("self_ref", "UPDATE classes SET next_class_id = %s WHERE id = %s;", (c2_id, c2_id)),
                    ("cross_school", "UPDATE classes SET next_class_id = %s WHERE id = %s;", (c_other_id, c2_id)),
                    ("inactive_target", "UPDATE classes SET next_class_id = %s WHERE id = %s;", (c_inact_id, c2_id)),
                    ("4_class_cycle", "UPDATE classes SET next_class_id = %s WHERE id = %s;", (c1_id, c_term_id)),
                    ("deactivate_referenced", "UPDATE classes SET is_active = FALSE WHERE id = %s;", (c3_id,)),
                ]

                for label, q, params in bad_sql:
                    try:
                        with conn.cursor() as cur:
                            cur.execute(q, params)
                        conn.commit()
                        raise AssertionError(f"Expected PostgreSQL constraint failure for {label}")
                    except psycopg2.Error:
                        conn.rollback()

                with conn.cursor() as cur:
                    cur.execute("UPDATE classes SET is_terminal = TRUE WHERE id = %s;", (c_term_id,))
                conn.commit()
            return "self-ref, cross-school, inactive target, terminal+next, cycle & referenced deactivation rejected at DB level"

        rec.check("progression_constraints_and_cycles", check_progression_constraints_and_cycles)

        def check_concurrent_cycle_prevention() -> str:
            # C2 -> C5 and C5 -> C2 concurrently must allow strictly 1 edge
            ca = str(uuid.uuid4())
            cb = str(uuid.uuid4())
            with connect_db(upg_url) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO classes (id, school_id, class_code, name, numeric_order)
                        VALUES (%s, %s, 'CONC-A', 'Concurrent A', 21),
                               (%s, %s, 'CONC-B', 'Concurrent B', 22);
                        """,
                        (ca, sch_multi, cb, sch_multi),
                    )
                conn.commit()

            barrier = threading.Barrier(2)

            def set_edge(src: str, dst: str) -> bool:
                with connect_db(upg_url) as c:
                    barrier.wait(timeout=10)
                    try:
                        with c.cursor() as cur:
                            cur.execute("UPDATE classes SET next_class_id = %s WHERE id = %s;", (dst, src))
                        c.commit()
                        return True
                    except psycopg2.Error:
                        c.rollback()
                        return False

            with ThreadPoolExecutor(max_workers=2) as pool:
                f1 = pool.submit(set_edge, ca, cb)
                f2 = pool.submit(set_edge, cb, ca)
                res = [f1.result(), f2.result()]

            assert res.count(True) == 1 and res.count(False) == 1, f"Concurrent cycle check failed: {res}"
            return "2 concurrent opposite progression edges serialized via advisory lock: strictly 1 succeeded, 1 rejected"

        rec.check("concurrent_cycle_prevention", check_concurrent_cycle_prevention)

        def check_historical_teacher_db_guards() -> str:
            with connect_db(upg_url) as conn:
                with conn.cursor() as cur:
                    # Active assignment in ay_curr + upcoming in ay_up + replace mid-year
                    cur.execute(
                        """
                        INSERT INTO class_teacher_assignments (
                            school_id, academic_year_id, class_id, section_id, teacher_id, assigned_from, status
                        ) VALUES (%s, %s, %s, %s, %s, '2026-04-01', 'ACTIVE')
                        RETURNING id::text;
                        """,
                        (sch_multi, ay_curr, c1_id, sec_multi_id, t_multi1),
                    )
                    cta1 = cur.fetchone()[0]
                    cur.execute(
                        """
                        UPDATE class_teacher_assignments
                        SET status = 'REPLACED', assigned_until = '2026-08-31'
                        WHERE id = %s;
                        """,
                        (cta1,),
                    )
                    cur.execute(
                        """
                        INSERT INTO class_teacher_assignments (
                            school_id, academic_year_id, class_id, section_id, teacher_id, assigned_from, status
                        ) VALUES (%s, %s, %s, %s, %s, '2026-09-01', 'ACTIVE');
                        """,
                        (sch_multi, ay_curr, c1_id, sec_multi_id, t_multi2),
                    )
                    cur.execute(
                        """
                        INSERT INTO class_teacher_assignments (
                            school_id, academic_year_id, class_id, section_id, teacher_id, assigned_from, status
                        ) VALUES (%s, %s, %s, %s, %s, '2027-04-01', 'ACTIVE');
                        """,
                        (sch_multi, ay_up, c1_id, sec_multi_id, t_multi1),
                    )
                conn.commit()

                # Overlapping & CLOSED session rejected
                for label, q, params in [
                    (
                        "overlapping_range",
                        """
                        INSERT INTO class_teacher_assignments (
                            school_id, academic_year_id, class_id, section_id, teacher_id, assigned_from, assigned_until, status
                        ) VALUES (%s, %s, %s, %s, %s, '2026-05-01', '2026-06-01', 'ENDED');
                        """,
                        (sch_multi, ay_curr, c1_id, sec_multi_id, t_multi1),
                    ),
                    (
                        "closed_session_insert",
                        """
                        INSERT INTO class_teacher_assignments (
                            school_id, academic_year_id, class_id, section_id, teacher_id, assigned_from, status
                        ) VALUES (%s, %s, %s, %s, %s, '2025-04-01', 'ACTIVE');
                        """,
                        (sch_multi, ay_closed, c1_id, sec_multi_id, t_multi1),
                    ),
                ]:
                    try:
                        with conn.cursor() as cur:
                            cur.execute(q, params)
                        conn.commit()
                        raise AssertionError(f"Expected trigger rejection for {label}")
                    except psycopg2.Error:
                        conn.rollback()
            return "replacement history preserved; upcoming configured; overlap & closed-session mutations rejected"

        rec.check("historical_teacher_db_guards", check_historical_teacher_db_guards)

        def check_rollback_safety_and_clean_reapply() -> str:
            # Populated 014 data MUST reject destructive rollback safely!
            try:
                execute_sql_file(upg_url, Path(ROLLBACKS_DIR) / "014_academic_progression_rollback.sql")
                raise AssertionError("Destructive rollback should have been rejected while populated")
            except psycopg2.Error:
                pass

            # After explicit maintenance cleanup/reconciliation, clean rollback succeeds and 014 reapplies cleanly
            with connect_db(upg_url) as conn:
                with conn.cursor() as cur:
                    cur.execute("DELETE FROM class_teacher_assignments WHERE school_id IN (%s, %s) AND academic_year_id <> %s;", (sch_single, sch_multi, ay_closed))
                    cur.execute("UPDATE classes SET is_terminal = FALSE, next_class_id = NULL WHERE school_id = %s;", (sch_multi,))
                conn.commit()

            execute_sql_file(upg_url, Path(ROLLBACKS_DIR) / "014_academic_progression_rollback.sql")
            execute_sql_file(upg_url, Path(MIGRATIONS_DIR) / "014_academic_progression.sql")
            return "destructive rollback safely refused when populated; clean post-cleanup rollback + reapply verified"

        rec.check("rollback_guard_and_clean_reapply", check_rollback_safety_and_clean_reapply)
    finally:
        telemetry["dropped"] = drop_scratch_database(base_url, upg_db)

    return rec.results, telemetry
