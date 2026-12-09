"""Validation checks for Migration 016: comprehensive student profile, medical table, CI roll numbers & rollback."""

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


def run_migration_016_tests(base_url: str, primary_scratch_url: str) -> tuple[list[dict], dict]:
    rec = TestSuiteRecorder("migration_016")
    telemetry: dict = {"conflict_scratch_db": None, "bad_bg_scratch_db": None, "upgrade_scratch_db": None, "dropped": []}

    # 1. Fresh 001..016 schema inspection
    def check_fresh_016_schema() -> str:
        with connect_db(primary_scratch_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT COUNT(*) FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = 'students'
                      AND column_name IN (
                          'nationality', 'identification_mark', 'current_address_line1', 'permanent_address_line1',
                          'same_as_current_address', 'tc_number', 'pen_number', 'apaar_id', 'admission_type',
                          'transport_required', 'hostel_required'
                      );
                    """
                )
                assert cur.fetchone()[0] == 11
                cur.execute(
                    """
                    SELECT COUNT(*) FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = 'student_medical_profiles';
                    """
                )
                assert cur.fetchone()[0] >= 12
                cur.execute(
                    """
                    SELECT COUNT(*) FROM pg_indexes
                    WHERE schemaname = 'public'
                      AND indexname IN ('uq_enrollments_section_roll_no_ci', 'uq_enrollments_class_roll_no_ci');
                    """
                )
                assert cur.fetchone()[0] == 2
                cur.execute(
                    """
                    SELECT COUNT(*) FROM pg_indexes
                    WHERE schemaname = 'public'
                      AND indexname IN ('uq_enrollments_section_roll_no', 'uq_enrollments_class_roll_no');
                    """
                )
                assert cur.fetchone()[0] == 0
        return "fresh 001..016 columns, student_medical_profiles & CI roll indexes verified"

    rec.check("fresh_install_016_schema_objects", check_fresh_016_schema)

    # 2. Pre-migration conflict detection aborts cleanly on case-insensitive roll duplicate ('A01' vs 'a01')
    conflict_db = make_scratch_db_name()
    telemetry["conflict_scratch_db"] = conflict_db
    conflict_url = build_db_url(base_url, conflict_db)
    create_scratch_database(base_url, conflict_db)
    try:
        for i in range(1, 16):
            fname = next(Path(MIGRATIONS_DIR).glob(f"{i:03d}_*.sql")).name
            execute_sql_file(conflict_url, Path(MIGRATIONS_DIR) / fname)
        with connect_db(conflict_url) as conn:
            with conn.cursor() as cur:
                sch, ay, cls, s1, s2 = (str(uuid.uuid4()) for _ in range(5))
                cur.execute(
                    """
                    INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
                    VALUES (%s, 'CONF16-1', 'Conflict 16 School', 'ACTIVE', 'APPROVED', TRUE);
                    INSERT INTO academic_years (id, school_id, year_code, name, start_date, end_date, is_current, status)
                    VALUES (%s, %s, 'AY26', '2026-27', '2026-04-01', '2027-03-31', TRUE, 'ACTIVE');
                    INSERT INTO classes (id, school_id, class_code, name, numeric_order)
                    VALUES (%s, %s, 'C1', 'Class 1', 1);
                    INSERT INTO students (id, school_id, student_code, first_name, full_name)
                    VALUES (%s, %s, 'CONF16-1-S-0001', 'A', 'Student A'),
                           (%s, %s, 'CONF16-1-S-0002', 'B', 'Student B');
                    INSERT INTO student_enrollments (school_id, student_id, academic_year_id, class_id, roll_no)
                    VALUES (%s, %s, %s, %s, 'A01'), (%s, %s, %s, %s, 'a01');
                    """,
                    (sch, ay, sch, cls, sch, s1, sch, s2, sch, sch, s1, ay, cls, sch, s2, ay, cls),
                )
            conn.commit()

        def check_ci_roll_conflict_aborts() -> str:
            try:
                execute_sql_file(conflict_url, Path(MIGRATIONS_DIR) / "016_comprehensive_student_profile.sql")
                raise AssertionError("Migration 016 should abort on normalized duplicate roll_no ('A01' vs 'a01')")
            except psycopg2.Error as exc:
                assert "duplicate" in str(exc).lower()
            with connect_db(conflict_url) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT COUNT(*) FROM student_enrollments WHERE LOWER(roll_no) = 'a01';")
                    assert cur.fetchone()[0] == 2
            return "Migration 016 aborted cleanly on case-insensitive duplicate roll_no without renumbering"

        rec.check("conflict_detection_ci_roll_duplicates", check_ci_roll_conflict_aborts)
    finally:
        telemetry["dropped"].append((conflict_db, drop_scratch_database(base_url, conflict_db)))

    # 3. Invalid pre-existing blood_group aborts cleanly without inventing medical values
    bad_bg_db = make_scratch_db_name()
    telemetry["bad_bg_scratch_db"] = bad_bg_db
    bad_bg_url = build_db_url(base_url, bad_bg_db)
    create_scratch_database(base_url, bad_bg_db)
    try:
        for i in range(1, 16):
            fname = next(Path(MIGRATIONS_DIR).glob(f"{i:03d}_*.sql")).name
            execute_sql_file(bad_bg_url, Path(MIGRATIONS_DIR) / fname)
        with connect_db(bad_bg_url) as conn:
            with conn.cursor() as cur:
                sch, s1 = str(uuid.uuid4()), str(uuid.uuid4())
                cur.execute(
                    """
                    INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
                    VALUES (%s, 'BG16-1', 'Bad BG School', 'ACTIVE', 'APPROVED', TRUE);
                    INSERT INTO students (id, school_id, student_code, first_name, full_name, blood_group)
                    VALUES (%s, %s, 'BG16-1-S-0001', 'Bad', 'Bad BG Student', 'X+');
                    """,
                    (sch, s1, sch),
                )
            conn.commit()

        def check_invalid_blood_group_aborts() -> str:
            try:
                execute_sql_file(bad_bg_url, Path(MIGRATIONS_DIR) / "016_comprehensive_student_profile.sql")
                raise AssertionError("Migration 016 should abort on invalid existing blood_group 'X+'")
            except psycopg2.Error as exc:
                assert "blood_group" in str(exc).lower()
            with connect_db(bad_bg_url) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT blood_group FROM students WHERE id = %s;", (s1,))
                    assert cur.fetchone()[0] == "X+"
            return "Migration 016 aborted safely on invalid blood_group without modifying or inventing values"

        rec.check("conflict_detection_invalid_blood_group", check_invalid_blood_group_aborts)
    finally:
        telemetry["dropped"].append((bad_bg_db, drop_scratch_database(base_url, bad_bg_db)))

    # 4. Full 001..015 -> 016 upgrade preservation, normalized BG, CI roll concurrency, GUARDIAN files & guarded rollback
    upg_db = make_scratch_db_name()
    telemetry["upgrade_scratch_db"] = upg_db
    upg_url = build_db_url(base_url, upg_db)
    create_scratch_database(base_url, upg_db)
    try:
        for i in range(1, 16):
            fname = next(Path(MIGRATIONS_DIR).glob(f"{i:03d}_*.sql")).name
            execute_sql_file(upg_url, Path(MIGRATIONS_DIR) / fname)
        execute_sql_file(upg_url, SEED_FILE)

        sch_id = str(uuid.uuid4())
        ay_id = str(uuid.uuid4())
        cls_id = str(uuid.uuid4())
        sec_id = str(uuid.uuid4())
        stu_a = str(uuid.uuid4())
        stu_b = str(uuid.uuid4())
        stu_c = str(uuid.uuid4())
        g_id = str(uuid.uuid4())
        file_g_id = str(uuid.uuid4())

        with connect_db(upg_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
                    VALUES (%s, 'UP16-1001', 'Upgrade 16 School', 'ACTIVE', 'APPROVED', TRUE);
                    INSERT INTO academic_years (id, school_id, year_code, name, start_date, end_date, is_current, status)
                    VALUES (%s, %s, 'AY26', '2026-27', '2026-04-01', '2027-03-31', TRUE, 'ACTIVE');
                    INSERT INTO classes (id, school_id, class_code, name, numeric_order)
                    VALUES (%s, %s, 'G1', 'Grade 1', 1);
                    INSERT INTO sections (id, school_id, class_id, name, capacity)
                    VALUES (%s, %s, %s, 'A', 40);
                    INSERT INTO students (
                        id, school_id, student_code, admission_no, first_name, full_name,
                        blood_group, address, city, state, pincode
                    ) VALUES (
                        %s, %s, 'UP16-1001-S-0001', 'ADM-16-1', 'Aarav', 'Aarav Rao',
                        ' Unknown ', '12 MG Road', 'Pune', 'Maharashtra', '411001'
                    ), (
                        %s, %s, 'UP16-1001-S-0002', 'ADM-16-2', 'Bella', 'Bella Rao',
                        'b+', NULL, NULL, NULL, NULL
                    ), (
                        %s, %s, 'UP16-1001-S-0003', 'ADM-16-3', 'Cara', 'Cara Rao',
                        NULL, NULL, NULL, NULL, NULL
                    );
                    INSERT INTO guardians (id, school_id, full_name, mobile)
                    VALUES (%s, %s, 'Parent 16', '9800000016');
                    """,
                    (
                        sch_id, ay_id, sch_id, cls_id, sch_id, sec_id, sch_id, cls_id,
                        stu_a, sch_id, stu_b, sch_id, stu_c, sch_id, g_id, sch_id,
                    ),
                )
            conn.commit()

        def verify_upgrade_and_address_preservation() -> str:
            execute_sql_file(upg_url, Path(MIGRATIONS_DIR) / "016_comprehensive_student_profile.sql")
            with connect_db(upg_url) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT blood_group, address, city, state, pincode,
                               current_address_line1, current_district, current_country,
                               permanent_address_line1, admission_type, transport_required, hostel_required
                        FROM students WHERE id = %s;
                        """,
                        (stu_a,),
                    )
                    r = cur.fetchone()
                    assert r[0] == "UNKNOWN" and r[1] == "12 MG Road" and r[2] == "Pune" and r[3] == "Maharashtra" and r[4] == "411001"
                    assert r[5] == "12 MG Road"
                    assert r[6] is None and r[7] is None and r[8] is None
                    assert r[9] == "NEW" and r[10] is False and r[11] is False
                    cur.execute("SELECT blood_group FROM students WHERE id = %s;", (stu_b,))
                    assert cur.fetchone()[0] == "B+"
            return "015->016 upgrade normalized BG safely, seeded current_address_line1, preserved permanent=NULL & defaults"

        rec.check("upgrade_015_to_016_and_address_preservation", verify_upgrade_and_address_preservation)

        def verify_ci_roll_uniqueness_and_concurrency() -> str:
            with connect_db(upg_url) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO student_enrollments (school_id, student_id, academic_year_id, class_id, section_id, roll_no)
                        VALUES (%s, %s, %s, %s, %s, 'A01');
                        """,
                        (sch_id, stu_a, ay_id, cls_id, sec_id),
                    )
                conn.commit()
                # Exact duplicate case-variant or whitespace in same section fails
                try:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO student_enrollments (school_id, student_id, academic_year_id, class_id, section_id, roll_no)
                            VALUES (%s, %s, %s, %s, %s, 'a01');
                            """,
                            (sch_id, stu_b, ay_id, cls_id, sec_id),
                        )
                    conn.commit()
                    raise AssertionError("'a01' must collide with 'A01'")
                except psycopg2.Error:
                    conn.rollback()

            # Concurrent race WITHOUT section using 'r05' vs 'R05' -> strictly 1 succeeds
            barrier = threading.Barrier(2)

            def _try_ci(stu_x: str, val: str) -> bool:
                with connect_db(upg_url) as c:
                    barrier.wait(timeout=10)
                    try:
                        with c.cursor() as cur:
                            cur.execute(
                                """
                                INSERT INTO student_enrollments (school_id, student_id, academic_year_id, class_id, section_id, roll_no)
                                VALUES (%s, %s, %s, %s, NULL, %s);
                                """,
                                (sch_id, stu_x, ay_id, cls_id, val),
                            )
                        c.commit()
                        return True
                    except psycopg2.Error:
                        c.rollback()
                        return False

            with ThreadPoolExecutor(max_workers=2) as pool:
                res = list(pool.map(lambda p: _try_ci(*p), [(stu_b, "r05"), (stu_c, "R05")]))
            assert sorted(res) == [False, True], f"Expected single CI roll winner: {res}"
            return "case-insensitive roll uniqueness enforced for both sectioned and unsectioned enrollments"

        rec.check("ci_roll_uniqueness_and_concurrency", verify_ci_roll_uniqueness_and_concurrency)

        def verify_medical_files_and_016_rollback_guard() -> str:
            with connect_db(upg_url) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO files (
                            id, school_id, owner_entity_type, owner_entity_id, category,
                            original_filename, storage_provider, storage_key, mime_type, file_size_bytes, uploaded_by
                        ) VALUES (%s, %s, 'GUARDIAN', %s, 'PHOTO', 'g.jpg', 'LOCAL', %s, 'image/jpeg', 123, %s);
                        UPDATE guardians SET photo_file_id = %s WHERE id = %s;
                        INSERT INTO student_medical_profiles (school_id, student_id, allergies)
                        VALUES (%s, %s, 'Peanuts');
                        """,
                        (file_g_id, sch_id, g_id, f"{sch_id}/guardian/test.jpg", sch_id, file_g_id, g_id, sch_id, stu_a),
                    )
                conn.commit()

            try:
                execute_sql_file(upg_url, Path(ROLLBACKS_DIR) / "016_comprehensive_student_profile_rollback.sql")
                raise AssertionError("Populated 016 rollback should have failed safely")
            except psycopg2.Error:
                pass

            with connect_db(upg_url) as conn:
                with conn.cursor() as cur:
                    cur.execute("UPDATE guardians SET photo_file_id = NULL WHERE school_id = %s;", (sch_id,))
                    cur.execute("DELETE FROM files WHERE school_id = %s AND owner_entity_type = 'GUARDIAN';", (sch_id,))
                    cur.execute("SET LOCAL erp.allow_destructive_016_rollback = 'YES';")
                    cur.execute(Path(ROLLBACKS_DIR, "016_comprehensive_student_profile_rollback.sql").read_text(encoding="utf-8"))
                conn.commit()
            execute_sql_file(upg_url, Path(MIGRATIONS_DIR) / "016_comprehensive_student_profile.sql")
            return "student_medical_profiles, GUARDIAN photo constraint, guarded rollback & reapply verified"

        rec.check("medical_guardian_files_and_rollback_guard", verify_medical_files_and_016_rollback_guard)
    finally:
        telemetry["dropped"].append((upg_db, drop_scratch_database(base_url, upg_db)))

    return rec.results, telemetry
