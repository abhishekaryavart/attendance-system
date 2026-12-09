"""Migration 012 (Step 5A-DB) validation: upgrade 011->012, entitlement preservation, scopes, and safe rollback."""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg2

from db_helpers import (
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
    make_scratch_db_name,
)


def run_migration_012_tests(base_url: str, primary_scratch_url: str) -> tuple[list[dict], dict]:
    rec = TestSuiteRecorder("migration_012")
    telemetry: dict = {}

    # ------------------------------------------------------------------
    # Part A: Verify fresh 001-012 catalog & subscription scopes on primary scratch DB
    # ------------------------------------------------------------------
    def verify_fresh_catalog_and_scopes() -> str:
        with connect_db(primary_scratch_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT module_key, is_core, default_enabled, is_active, subscription_scope FROM modules;"
                )
                mods = {r[0]: r[1:] for r in cur.fetchall()}
                assert mods["STAFF_ATTENDANCE"] == (True, True, True, "ATTENDANCE"), f"Got {mods['STAFF_ATTENDANCE']}"
                assert mods["STUDENT_ATTENDANCE"][3] == "ERP", f"Got {mods['STUDENT_ATTENDANCE']}"
                assert mods["QR_ATTENDANCE"][2] is False and mods["QR_ATTENDANCE"][3] == "ATTENDANCE", f"Got {mods['QR_ATTENDANCE']}"
                assert mods["FACE_ATTENDANCE"][2] is False and mods["FACE_ATTENDANCE"][3] == "ATTENDANCE", f"Got {mods['FACE_ATTENDANCE']}"
                assert mods["REPORTS"][3] == "SHARED", f"Got {mods['REPORTS']}"

                cur.execute(
                    """
                    SELECT f.feature_key, m.module_key, f.default_enabled
                    FROM features f
                    JOIN modules m ON m.id = f.module_id
                    WHERE m.module_key = 'STAFF_ATTENDANCE';
                    """
                )
                feats = {r[0]: (r[1], r[2]) for r in cur.fetchall()}
                expected = {
                    "DYNAMIC_QR_ATTENDANCE": ("STAFF_ATTENDANCE", True),
                    "FACE_RECOGNITION_ATTENDANCE": ("STAFF_ATTENDANCE", False),
                    "ATTENDANCE_HISTORY": ("STAFF_ATTENDANCE", True),
                    "ATTENDANCE_REPORTS": ("STAFF_ATTENDANCE", True),
                    "ATTENDANCE_EXPORT": ("STAFF_ATTENDANCE", True),
                    "ATTENDANCE_SETTINGS": ("STAFF_ATTENDANCE", True),
                }
                assert feats == expected, f"Got {feats}"
        return "Verified STAFF_ATTENDANCE module, 6 attendance features, deprecated QR/FACE flags, and DB-backed scopes"

    rec.check("fresh_012_catalog_and_scope_mapping", verify_fresh_catalog_and_scopes)

    # ------------------------------------------------------------------
    # Part B: Upgrade 011 -> 012 with realistic legacy QR/Face entitlements & rollback tests
    # ------------------------------------------------------------------
    upg_db = make_scratch_db_name()
    upg_url = build_db_url(base_url, upg_db)
    create_scratch_database(base_url, upg_db)
    telemetry["upgrade_scratch_db"] = upg_db

    try:
        # 1. Apply 001..011 only (pre-012 state)
        for fname in MIGRATION_FILES[:11]:
            execute_sql_file(upg_url, Path(MIGRATIONS_DIR) / fname)

        sch_qr_only = str(uuid.uuid4())
        sch_qr_face = str(uuid.uuid4())
        sch_both_off = str(uuid.uuid4())
        sch_conflict = str(uuid.uuid4())
        admin_actor = str(uuid.uuid4())
        now = datetime.now(timezone.utc)

        with connect_db(upg_url, autocommit=False) as conn:
            with conn.cursor() as cur:
                # Seed pre-012 modules (QR_ATTENDANCE & FACE_ATTENDANCE active, STAFF_ATTENDANCE also pre-existing for conflict test)
                cur.execute(
                    """
                    INSERT INTO modules (module_key, name, description, is_core, default_enabled, sort_order, is_active)
                    VALUES
                        ('QR_ATTENDANCE',   'QR Staff Attendance',   'Legacy QR',   TRUE,  TRUE,  50, TRUE),
                        ('FACE_ATTENDANCE', 'Face Staff Attendance', 'Legacy Face', FALSE, FALSE, 60, TRUE),
                        ('STAFF_ATTENDANCE','Teacher & Staff Attendance', 'Pre-existing', TRUE, TRUE, 50, TRUE);
                    INSERT INTO school_registry (id, school_code, school_name, status, approval_status)
                    VALUES
                        (%s, 'UPG-1001', 'QR Only School', 'ACTIVE', 'APPROVED'),
                        (%s, 'UPG-1002', 'QR + Face School', 'ACTIVE', 'APPROVED'),
                        (%s, 'UPG-1003', 'Disabled Attendance School', 'ACTIVE', 'APPROVED'),
                        (%s, 'UPG-1004', 'Conflict Review School', 'ACTIVE', 'APPROVED');
                    """,
                    (sch_qr_only, sch_qr_face, sch_both_off, sch_conflict),
                )
                cur.execute("SELECT module_key, id FROM modules;")
                m_ids = dict(cur.fetchall())

                # School 1: QR=TRUE
                cur.execute(
                    "INSERT INTO school_modules (school_id, module_id, is_enabled, enabled_at, updated_by) VALUES (%s, %s, TRUE, CURRENT_TIMESTAMP, %s);",
                    (sch_qr_only, m_ids["QR_ATTENDANCE"], admin_actor),
                )
                # School 2: QR=TRUE, FACE=TRUE (must NOT become FALSE!)
                cur.execute(
                    """
                    INSERT INTO school_modules (school_id, module_id, is_enabled, enabled_at, updated_by) VALUES
                        (%s, %s, TRUE, CURRENT_TIMESTAMP, %s),
                        (%s, %s, TRUE, CURRENT_TIMESTAMP, %s);
                    """,
                    (sch_qr_face, m_ids["QR_ATTENDANCE"], admin_actor, sch_qr_face, m_ids["FACE_ATTENDANCE"], admin_actor),
                )
                # School 3: QR=FALSE, FACE=FALSE
                cur.execute(
                    """
                    INSERT INTO school_modules (school_id, module_id, is_enabled, disabled_at, updated_by) VALUES
                        (%s, %s, FALSE, CURRENT_TIMESTAMP, %s),
                        (%s, %s, FALSE, CURRENT_TIMESTAMP, %s);
                    """,
                    (sch_both_off, m_ids["QR_ATTENDANCE"], admin_actor, sch_both_off, m_ids["FACE_ATTENDANCE"], admin_actor),
                )
                # School 4: STAFF_ATTENDANCE=FALSE conflicting with QR_ATTENDANCE=TRUE
                cur.execute(
                    """
                    INSERT INTO school_modules (school_id, module_id, is_enabled, updated_by) VALUES
                        (%s, %s, FALSE, %s),
                        (%s, %s, TRUE, %s);
                    """,
                    (sch_conflict, m_ids["STAFF_ATTENDANCE"], admin_actor, sch_conflict, m_ids["QR_ATTENDANCE"], admin_actor),
                )
                # Historical expired + active subscription before 012
                cur.execute(
                    """
                    INSERT INTO school_subscriptions (school_id, plan_code, plan_name, status, starts_at, ends_at)
                    VALUES
                        (%s, 'PLAN-OLD', 'Old ERP', 'EXPIRED', %s, %s),
                        (%s, 'PLAN-PRO', 'Current ERP', 'ACTIVE', %s, %s);
                    """,
                    (
                        sch_qr_only, now - timedelta(days=400), now - timedelta(days=35),
                        sch_qr_only, now - timedelta(days=10), now + timedelta(days=355),
                    ),
                )
            conn.commit()

        # 2. Apply Migration 012 + re-run seed.sql to verify non-reactivation & preservation
        def test_upgrade_011_to_012() -> str:
            execute_sql_file(upg_url, Path(MIGRATIONS_DIR) / "012_attendance_module_control.sql")
            execute_sql_file(upg_url, SEED_FILE)
            execute_sql_file(upg_url, Path(MIGRATIONS_DIR) / "012_attendance_module_control.sql")

            with connect_db(upg_url) as conn:
                with conn.cursor() as cur:
                    # Deprecated modules remain in DB with is_active=FALSE (not deleted, not reactivated by seed)
                    cur.execute("SELECT module_key, is_active FROM modules WHERE module_key IN ('QR_ATTENDANCE', 'FACE_ATTENDANCE');")
                    dep = dict(cur.fetchall())
                    assert dep == {"QR_ATTENDANCE": False, "FACE_ATTENDANCE": False}, f"Got {dep}"

                    # Parent STAFF_ATTENDANCE entitlements
                    cur.execute(
                        """
                        SELECT sm.school_id::text, sm.is_enabled
                        FROM school_modules sm
                        JOIN modules m ON m.id = sm.module_id
                        WHERE m.module_key = 'STAFF_ATTENDANCE';
                        """
                    )
                    parents = dict(cur.fetchall())
                    assert parents[sch_qr_only] is True, f"parents={parents}"
                    assert parents[sch_qr_face] is True, f"parents={parents}"
                    assert parents[sch_both_off] is False, f"parents={parents}"
                    assert parents[sch_conflict] is False, f"parents={parents}"

                    # Child features (especially FACE_RECOGNITION_ATTENDANCE=TRUE preserved!)
                    cur.execute(
                        "SELECT school_id::text, feature_key, is_enabled FROM school_features;"
                    )
                    fmap = {(r[0], r[1]): r[2] for r in cur.fetchall()}
                    assert fmap[(sch_qr_only, "DYNAMIC_QR_ATTENDANCE")] is True, f"fmap={fmap}"
                    assert (sch_qr_only, "FACE_RECOGNITION_ATTENDANCE") not in fmap, f"fmap={fmap}"
                    assert fmap[(sch_qr_face, "DYNAMIC_QR_ATTENDANCE")] is True, f"fmap={fmap}"
                    assert fmap[(sch_qr_face, "FACE_RECOGNITION_ATTENDANCE")] is True, f"fmap={fmap}"
                    assert fmap[(sch_both_off, "DYNAMIC_QR_ATTENDANCE")] is False, f"fmap={fmap}"
                    assert fmap[(sch_both_off, "FACE_RECOGNITION_ATTENDANCE")] is False, f"fmap={fmap}"

                    # Conflict logged to platform_audit_logs
                    cur.execute(
                        "SELECT COUNT(*) FROM platform_audit_logs WHERE action = 'MIGRATION_012_ENTITLEMENT_CONFLICT' AND target_id = %s;",
                        (sch_conflict,),
                    )
                    cnt = cur.fetchone()[0]
                    assert cnt == 1, f"conflict count={cnt}"

                    # Historical expired subscription preserved
                    cur.execute(
                        "SELECT status, subscription_scope FROM school_subscriptions WHERE school_id = %s ORDER BY starts_at;",
                        (sch_qr_only,),
                    )
                    subs = cur.fetchall()
                    assert subs == [("EXPIRED", "ERP"), ("ACTIVE", "ERP")], f"subs={subs}"
            return "Upgrade 011->012 preserved QR/Face entitlements, detected conflict, kept deprecated rows inactive, and preserved subscriptions"

        rec.check("upgrade_011_to_012_entitlement_preservation", test_upgrade_011_to_012)

        # 3. Compatible rollback test (only 1 live subscription per school so rollback 012 must succeed!)
        def test_compatible_rollback_012() -> str:
            execute_sql_file(upg_url, Path(ROLLBACKS_DIR) / "012_attendance_module_control_rollback.sql")
            with connect_db(upg_url) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT indexname FROM pg_indexes WHERE tablename = 'school_subscriptions';")
                    idxs = {r[0] for r in cur.fetchall()}
                    assert "uq_school_active_subscription" in idxs
                    assert "uq_school_active_subscription_scope" not in idxs
                    cur.execute("SELECT is_active FROM modules WHERE module_key = 'QR_ATTENDANCE';")
                    assert cur.fetchone()[0] is True
            # Reapply 012 for incompatible-data & concurrency tests
            execute_sql_file(upg_url, Path(MIGRATIONS_DIR) / "012_attendance_module_control.sql")
            return "Compatible rollback 012 restored uq_school_active_subscription and reapplied cleanly"

        rec.check("rollback_012_compatible_data", test_compatible_rollback_012)

        # 4. Independent subscription scopes + concurrent subscription creation + safe rollback rejection
        def test_independent_scopes_and_incompatible_rollback() -> str:
            # Allow adding a live ATTENDANCE subscription alongside existing live ERP subscription for sch_qr_only
            with connect_db(upg_url, autocommit=False) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO school_subscriptions (
                            school_id, plan_code, plan_name, status, starts_at, ends_at, subscription_scope
                        ) VALUES (%s, 'PLAN-ATT', 'Attendance Pro', 'ACTIVE', %s, %s, 'ATTENDANCE');
                        """,
                        (sch_qr_only, now, now + timedelta(days=365)),
                    )
                conn.commit()

            # Concurrent duplicate ATTENDANCE subscription creation on sch_qr_face -> exactly 1 succeeds, 1 fails
            barrier = threading.Barrier(2)

            def insert_att_sub() -> str:
                with connect_db(upg_url, autocommit=False) as wconn:
                    barrier.wait(timeout=5)
                    try:
                        with wconn.cursor() as cur:
                            cur.execute(
                                """
                                INSERT INTO school_subscriptions (
                                    school_id, plan_code, plan_name, status, starts_at, ends_at, subscription_scope
                                ) VALUES (%s, 'PLAN-ATT', 'Attendance Pro', 'ACTIVE', %s, %s, 'ATTENDANCE');
                                """,
                                (sch_qr_face, now, now + timedelta(days=365)),
                            )
                        wconn.commit()
                        return "INSERTED"
                    except psycopg2.IntegrityError:
                        wconn.rollback()
                        return "REJECTED"

            with ThreadPoolExecutor(max_workers=2) as pool:
                outcomes = sorted(f.result() for f in [pool.submit(insert_att_sub), pool.submit(insert_att_sub)])
            assert outcomes == ["INSERTED", "REJECTED"], f"Got {outcomes}"

            # Now sch_qr_only has 2 live scopes (ERP + ATTENDANCE) -> rollback 012 MUST fail safely without deleting rows!
            try:
                execute_sql_file(upg_url, Path(ROLLBACKS_DIR) / "012_attendance_module_control_rollback.sql")
                raise AssertionError("Rollback 012 succeeded despite incompatible multi-scope live subscriptions!")
            except psycopg2.errors.RaiseException as exc:
                assert "Rollback 012 blocked" in str(exc)

            with connect_db(upg_url) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT COUNT(*) FROM school_subscriptions WHERE school_id = %s AND status = 'ACTIVE';",
                        (sch_qr_only,),
                    )
                    assert cur.fetchone()[0] == 2  # Preserved both rows!
            return "Concurrent scope uniqueness enforced; rollback 012 safely blocked when multi-scope live subscriptions exist"

        rec.check("independent_scopes_concurrency_and_safe_rollback_block", test_independent_scopes_and_incompatible_rollback)
    finally:
        telemetry["upgrade_scratch_dropped"] = drop_scratch_database(base_url, upg_db)

    return rec.results, telemetry

