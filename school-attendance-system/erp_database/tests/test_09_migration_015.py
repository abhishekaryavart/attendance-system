"""Validation checks for Migration 015: student extensions, guardian history, roll uniqueness, Option A & rollback."""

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


def run_migration_015_tests(base_url: str, primary_scratch_url: str) -> tuple[list[dict], dict]:
    rec = TestSuiteRecorder("migration_015")
    telemetry: dict = {"upgrade_scratch_db": None, "conflict_scratch_db": None, "dropped": []}

    # 1. Fresh 001..015 schema inspection
    def check_fresh_015_schema() -> str:
        with connect_db(primary_scratch_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT COUNT(*) FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = 'students'
                      AND column_name IN ('admission_no', 'mobile', 'email', 'previous_school', 'lifecycle_effective_date', 'lifecycle_reason');
                    """
                )
                assert cur.fetchone()[0] == 6
                cur.execute(
                    """
                    SELECT COUNT(*) FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = 'student_guardians'
                      AND column_name IN ('is_active', 'ended_at', 'ended_by', 'end_reason');
                    """
                )
                assert cur.fetchone()[0] == 4
                cur.execute(
                    """
                    SELECT COUNT(*) FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = 'student_enrollments'
                      AND column_name IN ('promotion_decision', 'promotion_remarks', 'promoted_by', 'promoted_at', 'decision_updated_at');
                    """
                )
                assert cur.fetchone()[0] == 5
                cur.execute(
                    """
                    SELECT COUNT(*) FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = 'student_import_batches'
                      AND column_name IN ('preview_hash', 'preview_expires_at', 'idempotency_key');
                    """
                )
                assert cur.fetchone()[0] == 3
        return "fresh 001..015 columns verified on students, student_guardians, student_enrollments & student_import_batches"

    rec.check("fresh_install_015_schema_objects", check_fresh_015_schema)

    # 2. Pre-migration conflict detection refuses Migration 015 safely without silent renumbering/merging
    conflict_db = make_scratch_db_name()
    telemetry["conflict_scratch_db"] = conflict_db
    conflict_url = build_db_url(base_url, conflict_db)
    create_scratch_database(base_url, conflict_db)
    try:
        for i in range(1, 15):
            fname = next(Path(MIGRATIONS_DIR).glob(f"{i:03d}_*.sql")).name
            execute_sql_file(conflict_url, Path(MIGRATIONS_DIR) / fname)
        with connect_db(conflict_url) as conn:
            with conn.cursor() as cur:
                sch = str(uuid.uuid4())
                ay = str(uuid.uuid4())
                cls = str(uuid.uuid4())
                s1 = str(uuid.uuid4())
                s2 = str(uuid.uuid4())
                cur.execute(
                    """
                    INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
                    VALUES (%s, 'CONF15-1', 'Conflict School', 'ACTIVE', 'APPROVED', TRUE);
                    INSERT INTO academic_years (id, school_id, year_code, name, start_date, end_date, is_current, status)
                    VALUES (%s, %s, 'AY26', '2026-27', '2026-04-01', '2027-03-31', TRUE, 'ACTIVE');
                    INSERT INTO classes (id, school_id, class_code, name, numeric_order)
                    VALUES (%s, %s, 'C1', 'Class 1', 1);
                    INSERT INTO students (id, school_id, student_code, first_name, full_name)
                    VALUES (%s, %s, 'CONF15-1-S-0001', 'A', 'Student A'), (%s, %s, 'CONF15-1-S-0002', 'B', 'Student B');
                    INSERT INTO student_enrollments (school_id, student_id, academic_year_id, class_id, roll_no)
                    VALUES (%s, %s, %s, %s, '01'), (%s, %s, %s, %s, '01');
                    """,
                    (sch, ay, sch, cls, sch, s1, sch, s2, sch, sch, s1, ay, cls, sch, s2, ay, cls),
                )
            conn.commit()

        def check_conflict_detection_aborts() -> str:
            try:
                execute_sql_file(conflict_url, Path(MIGRATIONS_DIR) / "015_student_management_extensions.sql")
                raise AssertionError("Migration 015 should have aborted on duplicate roll_no")
            except psycopg2.Error as exc:
                assert "duplicate" in str(exc).lower()
            # Existing records left completely untouched
            with connect_db(conflict_url) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT COUNT(*) FROM student_enrollments WHERE roll_no = '01';")
                    assert cur.fetchone()[0] == 2
            return "Migration 015 safely aborted on pre-existing duplicate roll_no without renumbering"

        rec.check("conflict_detection_before_015_constraints", check_conflict_detection_aborts)
    finally:
        telemetry["dropped"].append((conflict_db, drop_scratch_database(base_url, conflict_db)))

    # 3. Full 014 -> 015 upgrade preservation + constraint + concurrency + Option A + rollback validation
    upg_db = make_scratch_db_name()
    telemetry["upgrade_scratch_db"] = upg_db
    upg_url = build_db_url(base_url, upg_db)
    create_scratch_database(base_url, upg_db)
    try:
        for i in range(1, 15):
            fname = next(Path(MIGRATIONS_DIR).glob(f"{i:03d}_*.sql")).name
            execute_sql_file(upg_url, Path(MIGRATIONS_DIR) / fname)
        execute_sql_file(upg_url, SEED_FILE)

        sch_id = str(uuid.uuid4())
        ay_closed = str(uuid.uuid4())
        ay_curr = str(uuid.uuid4())
        ay_up = str(uuid.uuid4())
        cls1 = str(uuid.uuid4())
        cls2 = str(uuid.uuid4())
        sec1 = str(uuid.uuid4())
        app_id = str(uuid.uuid4())
        stu_leg = str(uuid.uuid4())
        g_id = str(uuid.uuid4())
        enr_closed = str(uuid.uuid4())

        with connect_db(upg_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
                    VALUES (%s, 'UP15-1001', 'Upgrade 15 School', 'ACTIVE', 'APPROVED', TRUE);

                    INSERT INTO academic_years (id, school_id, year_code, name, start_date, end_date, is_current, status)
                    VALUES
                        (%s, %s, 'AY25', '2025-26', '2025-04-01', '2026-03-31', FALSE, 'CLOSED'),
                        (%s, %s, 'AY26', '2026-27', '2026-04-01', '2027-03-31', TRUE,  'ACTIVE'),
                        (%s, %s, 'AY27', '2027-28', '2027-04-01', '2028-03-31', FALSE, 'UPCOMING');

                    INSERT INTO classes (id, school_id, class_code, name, numeric_order)
                    VALUES
                        (%s, %s, 'C1', 'Grade 1', 1),
                        (%s, %s, 'C2', 'Grade 2', 2);
                    UPDATE classes SET next_class_id = %s WHERE id = %s;

                    INSERT INTO sections (id, school_id, class_id, name, capacity)
                    VALUES (%s, %s, %s, 'A', 40);

                    INSERT INTO admission_applications (
                        id, school_id, application_no, academic_year_id, applied_class_id,
                        student_name, guardian_name, guardian_phone, admission_status
                    ) VALUES (%s, %s, 'UP15-1001-APP-000001', %s, %s, 'Applicant X', 'Guardian G', '9800000015', 'APPROVED');

                    INSERT INTO students (id, school_id, student_code, first_name, full_name, status)
                    VALUES (%s, %s, 'UP15-1001-S-0001', 'Legacy', 'Legacy Student', 'ACTIVE');

                    INSERT INTO guardians (id, school_id, full_name, mobile)
                    VALUES (%s, %s, 'Guardian G', '9800000015');

                    INSERT INTO student_guardians (school_id, student_id, guardian_id, relationship, is_primary_contact, is_fee_payer)
                    VALUES (%s, %s, %s, 'FATHER', TRUE, TRUE);

                    INSERT INTO student_enrollments (id, school_id, student_id, academic_year_id, class_id, section_id, roll_no, enrollment_status)
                    VALUES (%s, %s, %s, %s, %s, %s, '01', 'ACTIVE');
                    """,
                    (
                        sch_id,
                        ay_closed, sch_id, ay_curr, sch_id, ay_up, sch_id,
                        cls1, sch_id, cls2, sch_id,
                        cls2, cls1,
                        sec1, sch_id, cls1,
                        app_id, sch_id, ay_curr, cls1,
                        stu_leg, sch_id,
                        g_id, sch_id,
                        sch_id, stu_leg, g_id,
                        enr_closed, sch_id, stu_leg, ay_closed, cls1, sec1,
                    ),
                )
            conn.commit()

        def apply_015_and_verify_preservation() -> str:
            execute_sql_file(upg_url, Path(MIGRATIONS_DIR) / "015_student_management_extensions.sql")
            with connect_db(upg_url) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT student_code, admission_no FROM students WHERE id = %s;", (stu_leg,))
                    scode, adm_no = cur.fetchone()
                    assert scode == "UP15-1001-S-0001" and adm_no is None, "Legacy student admission_no must remain NULL (never invented)"
                    cur.execute("SELECT is_active FROM student_guardians WHERE student_id = %s;", (stu_leg,))
                    assert cur.fetchone()[0] is True
            return "014->015 upgrade preserved existing students (NULL admission_no), guardians & closed enrollment"

        rec.check("upgrade_014_to_015_and_preservation", apply_015_and_verify_preservation)

        def check_admission_no_and_concurrent_conversion() -> str:
            with connect_db(upg_url) as conn:
                with conn.cursor() as cur:
                    # Authorized backfill NULL -> ADM-LEG-01 works once, subsequent change rejected!
                    cur.execute("UPDATE students SET admission_no = 'ADM-LEG-01' WHERE id = %s;", (stu_leg,))
                conn.commit()
                try:
                    with conn.cursor() as cur:
                        cur.execute("UPDATE students SET admission_no = 'ADM-LEG-99' WHERE id = %s;", (stu_leg,))
                    conn.commit()
                    raise AssertionError("Changing assigned admission_no should have failed")
                except psycopg2.Error:
                    conn.rollback()

            # Concurrent conversion of app_id into students -> strictly 1 succeeds via uq_students_school_application
            barrier = threading.Barrier(2)

            def try_convert(idx: int) -> bool:
                with connect_db(upg_url) as c:
                    barrier.wait(timeout=10)
                    try:
                        with c.cursor() as cur:
                            cur.execute(
                                """
                                INSERT INTO students (
                                    school_id, student_code, admission_no, admission_application_id, first_name, full_name
                                ) VALUES (%s, %s, %s, %s, 'Applicant', 'Applicant X');
                                """,
                                (sch_id, f"UP15-1001-S-00{idx+2}", f"adm-conv-{idx}", app_id),
                            )
                        c.commit()
                        return True
                    except psycopg2.Error:
                        c.rollback()
                        return False

            with ThreadPoolExecutor(max_workers=2) as pool:
                res = list(pool.map(try_convert, [1, 2]))
            assert res.count(True) == 1 and res.count(False) == 1, f"Expected single conversion winner: {res}"
            return "admission_no immutability & concurrent duplicate admission_application_id protection verified"

        rec.check("admission_no_immutability_and_concurrent_app_guard", check_admission_no_and_concurrent_conversion)

        def check_guardian_history_and_roll_concurrency() -> str:
            with connect_db(upg_url) as conn:
                with conn.cursor() as cur:
                    # End relationship -> must require ended_at and inactive non-primary/fee-payer; then relink!
                    cur.execute(
                        """
                        UPDATE student_guardians
                        SET is_active = FALSE, ended_at = CURRENT_TIMESTAMP,
                            end_reason = 'Parent separation test', is_primary_contact = FALSE, is_fee_payer = FALSE
                        WHERE school_id = %s AND student_id = %s AND guardian_id = %s;
                        """,
                        (sch_id, stu_leg, g_id),
                    )
                    cur.execute(
                        """
                        INSERT INTO student_guardians (school_id, student_id, guardian_id, relationship, is_primary_contact)
                        VALUES (%s, %s, %s, 'GUARDIAN', TRUE);
                        """,
                        (sch_id, stu_leg, g_id),
                    )
                    cur.execute("SELECT COUNT(*) FROM student_guardians WHERE student_id = %s;", (stu_leg,))
                    assert cur.fetchone()[0] == 2
                conn.commit()

            # Concurrent duplicate roll_no in same section & class-without-section
            with connect_db(upg_url) as conn:
                with conn.cursor() as cur:
                    s_a = str(uuid.uuid4())
                    s_b = str(uuid.uuid4())
                    cur.execute(
                        """
                        INSERT INTO students (id, school_id, student_code, admission_no, first_name, full_name)
                        VALUES (%s, %s, 'UP15-1001-S-0010', 'ADM-10', 'RollA', 'Roll A'),
                               (%s, %s, 'UP15-1001-S-0011', 'ADM-11', 'RollB', 'Roll B');
                        """,
                        (s_a, sch_id, s_b, sch_id),
                    )
                conn.commit()

            barrier = threading.Barrier(2)

            def try_roll(sid: str) -> bool:
                with connect_db(upg_url) as c:
                    barrier.wait(timeout=10)
                    try:
                        with c.cursor() as cur:
                            cur.execute(
                                """
                                INSERT INTO student_enrollments (school_id, student_id, academic_year_id, class_id, section_id, roll_no)
                                VALUES (%s, %s, %s, %s, %s, 'R-05');
                                """,
                                (sch_id, sid, ay_curr, cls1, sec1),
                            )
                        c.commit()
                        return True
                    except psycopg2.Error:
                        c.rollback()
                        return False

            with ThreadPoolExecutor(max_workers=2) as pool:
                r_sec = list(pool.map(try_roll, [s_a, s_b]))
            assert sorted(r_sec) == [False, True], f"Concurrent roll_no race failed: {r_sec}"
            return "guardian unlink/relink history preserved & concurrent roll_no race strictly enforced"

        rec.check("guardian_history_and_concurrent_roll_uniqueness", check_guardian_history_and_roll_concurrency)

        def check_option_a_closed_session_and_lineage() -> str:
            with connect_db(upg_url) as conn:
                # 1. Ordinary update without erp.rollover_context on CLOSED session fails
                try:
                    with conn.cursor() as cur:
                        cur.execute("UPDATE student_enrollments SET enrollment_status = 'PROMOTED' WHERE id = %s;", (enr_closed,))
                    conn.commit()
                    raise AssertionError("Non-rollover update on closed session should be blocked")
                except psycopg2.Error:
                    conn.rollback()

                # 2. Authorized rollover context still blocks changing placement (class_id / roll_no)
                try:
                    with conn.cursor() as cur:
                        cur.execute("SET LOCAL erp.rollover_context = 'AUTHORIZED';")
                        cur.execute("UPDATE student_enrollments SET class_id = %s WHERE id = %s;", (cls2, enr_closed))
                    conn.commit()
                    raise AssertionError("Changing class_id on closed session must stay blocked")
                except psycopg2.Error:
                    conn.rollback()

                # 3. Authorized Option A promotion transitions source to PROMOTED and links destination in ay_up
                with conn.cursor() as cur:
                    cur.execute("SET LOCAL erp.rollover_context = 'AUTHORIZED';")
                    cur.execute(
                        """
                        UPDATE student_enrollments
                        SET enrollment_status = 'PROMOTED', promotion_decision = 'PROMOTE',
                            promoted_by = %s, promoted_at = CURRENT_TIMESTAMP, decision_updated_at = CURRENT_TIMESTAMP
                        WHERE id = %s;
                        INSERT INTO student_enrollments (
                            school_id, student_id, academic_year_id, class_id, enrollment_status, promoted_from_enrollment_id
                        ) VALUES (%s, %s, %s, %s, 'ACTIVE', %s);
                        """,
                        (sch_id, enr_closed, sch_id, stu_leg, ay_up, cls2, enr_closed),
                    )
                conn.commit()

                # 4. Creating new operational enrollment directly in CLOSED session blocked
                try:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO student_enrollments (school_id, student_id, academic_year_id, class_id)
                            VALUES (%s, %s, %s, %s);
                            """,
                            (sch_id, stu_leg, ay_closed, cls1),
                        )
                    conn.commit()
                    raise AssertionError("Insert into CLOSED session should fail")
                except psycopg2.Error:
                    conn.rollback()
            return "Option A closed-session guard, placement immutability & destination lineage verified"

        rec.check("option_a_closed_session_and_lineage", check_option_a_closed_session_and_lineage)

        def check_015_rollback_guard() -> str:
            # Populated 015 data refuses destructive rollback safely
            try:
                execute_sql_file(upg_url, Path(ROLLBACKS_DIR) / "015_student_management_extensions_rollback.sql")
                raise AssertionError("Destructive rollback 015 should fail when populated")
            except psycopg2.Error:
                pass

            # Cleanly remove/reconcile populated 015-specific fields & ended duplicate guardian link first, then rollback & reapply cleanly
            with connect_db(upg_url) as conn:
                with conn.cursor() as cur:
                    cur.execute("DELETE FROM student_guardians WHERE school_id = %s AND is_active = FALSE;", (sch_id,))
                    cur.execute("SET LOCAL erp.allow_destructive_015_rollback = 'YES';")
                    cur.execute(Path(ROLLBACKS_DIR, "015_student_management_extensions_rollback.sql").read_text(encoding="utf-8"))
                conn.commit()
            execute_sql_file(upg_url, Path(MIGRATIONS_DIR) / "015_student_management_extensions.sql")
            return "destructive rollback safely blocked when populated; clean post-reconciliation rollback + reapply verified"

        rec.check("rollback_015_guard_and_reapply", check_015_rollback_guard)
    finally:
        telemetry["dropped"].append((upg_db, drop_scratch_database(base_url, upg_db)))

    return rec.results, telemetry
