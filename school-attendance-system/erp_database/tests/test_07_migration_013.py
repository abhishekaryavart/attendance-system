"""Validation checks for Migration 013: 012->013 upgrade, preservation, constraints, rollback."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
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


def run_migration_013_tests(base_url: str, _primary_scratch_url: str) -> tuple[list[dict], dict]:
    rec = TestSuiteRecorder("migration_013")
    telemetry: dict = {"upgrade_scratch_db": None, "dropped": False}

    upg_db = make_scratch_db_name()
    telemetry["upgrade_scratch_db"] = upg_db
    upg_url = build_db_url(base_url, upg_db)
    create_scratch_database(base_url, upg_db)

    try:
        # 1. Simulate existing 001..012 database with school, staff, cashier, subscriptions, and STAFF_ATTENDANCE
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
        ):
            execute_sql_file(upg_url, Path(MIGRATIONS_DIR) / fname)
        execute_sql_file(upg_url, SEED_FILE)

        sch_id = str(uuid.uuid4())
        staff_id = str(uuid.uuid4())
        cashier_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc)

        with connect_db(upg_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
                    VALUES (%s, 'UPG13-1001', 'Upgrade 013 School', 'ACTIVE', 'APPROVED', TRUE);

                    INSERT INTO staff_registry (id, school_id, staff_code, source_table, full_name, role, status, is_test)
                    VALUES (%s, %s, 'UPG13-1001', 'admin_users', 'Admin 013', 'TEACHER_ADMIN', 'active', TRUE);

                    INSERT INTO erp_users (
                        id, school_id, user_code, username, full_name, mobile, email, password_hash, role, status
                    ) VALUES (
                        %s, %s, 'UPG13-1001-C-001', 'UPG13-1001-C-001', 'Pre-013 Cashier',
                        '9900000013', NULL, 'pbkdf2:sha256:600000$placeholder$hash', 'CASHIER', 'active'
                    );

                    INSERT INTO school_subscriptions (
                        school_id, subscription_scope, plan_code, plan_name, status, starts_at, ends_at
                    ) VALUES
                        (%s, 'ATTENDANCE', 'ATT', 'Attendance', 'ACTIVE', %s, %s),
                        (%s, 'ERP', 'ERP', 'ERP', 'ACTIVE', %s, %s);

                    INSERT INTO school_modules (school_id, module_id, is_enabled)
                    SELECT %s, id, TRUE FROM modules WHERE module_key = 'STAFF_ATTENDANCE';
                    """,
                    (
                        sch_id, staff_id, sch_id, cashier_id, sch_id,
                        sch_id, now - timedelta(days=1), now + timedelta(days=30),
                        sch_id, now - timedelta(days=1), now + timedelta(days=30),
                        sch_id,
                    ),
                )
            conn.commit()

        # 2. Apply Migration 013 upgrade
        def apply_013_and_verify_preservation() -> str:
            execute_sql_file(upg_url, Path(MIGRATIONS_DIR) / "013_platform_authentication.sql")
            with connect_db(upg_url) as conn:
                with conn.cursor() as cur:
                    # Existing cashier preserved with token_version = 1
                    cur.execute("SELECT username, token_version, password_changed_at FROM erp_users WHERE id = %s;", (cashier_id,))
                    uname, tv, pw_at = cur.fetchone()
                    assert uname == "UPG13-1001-C-001" and tv == 1 and pw_at is not None

                    # Existing school, staff, subscriptions, and STAFF_ATTENDANCE preserved
                    cur.execute("SELECT COUNT(*) FROM school_subscriptions WHERE school_id = %s;", (sch_id,))
                    assert cur.fetchone()[0] == 2
                    cur.execute(
                        """
                        SELECT sm.is_enabled FROM school_modules sm
                        JOIN modules m ON m.id = sm.module_id
                        WHERE sm.school_id = %s AND m.module_key = 'STAFF_ATTENDANCE';
                        """,
                        (sch_id,),
                    )
                    assert cur.fetchone()[0] is True

                    # platform_super_admins has zero school_id column & starts empty
                    cur.execute(
                        """
                        SELECT column_name FROM information_schema.columns
                        WHERE table_schema = 'public' AND table_name = 'platform_super_admins';
                        """
                    )
                    cols = {r[0] for r in cur.fetchall()}
                    assert "school_id" not in cols
                    assert {"id", "username", "display_name", "password_hash", "status", "token_version"}.issubset(cols)
                    cur.execute("SELECT COUNT(*) FROM platform_super_admins;")
                    assert cur.fetchone()[0] == 0
            return "Upgrade 012->013 preserved existing users, registries, subscriptions, and attendance entitlements"

        rec.check("upgrade_012_to_013_preservation", apply_013_and_verify_preservation)

        # 3. Verify platform_super_admins constraints, monotonic token_version, and erp_revoked_tokens
        def verify_constraints_and_triggers() -> str:
            with connect_db(upg_url) as conn:
                with conn.cursor() as cur:
                    # Uppercase username violates chk_platform_super_admins_username_norm
                    failed_upper = False
                    try:
                        cur.execute(
                            "INSERT INTO platform_super_admins (username, display_name, password_hash) VALUES ('RootAdmin', 'Root', 'hash');"
                        )
                    except psycopg2.Error:
                        failed_upper = True
                        conn.rollback()
                    assert failed_upper, "Uppercase username should violate check constraint"

                    cur.execute(
                        """
                        INSERT INTO platform_super_admins (username, display_name, email, password_hash)
                        VALUES ('rootadmin', 'Platform Root', 'root@indicpro.test', 'pbkdf2:sha256:600000$x$y')
                        RETURNING id::text;
                        """
                    )
                    sa_id = cur.fetchone()[0]
                    conn.commit()

                    # Increment token_version works; decrement raises trigger exception
                    cur.execute("UPDATE platform_super_admins SET token_version = token_version + 1 WHERE id = %s;", (sa_id,))
                    cur.execute("UPDATE erp_users SET token_version = token_version + 1 WHERE id = %s;", (cashier_id,))
                    conn.commit()

                    dec_sa = False
                    try:
                        cur.execute("UPDATE platform_super_admins SET token_version = 1 WHERE id = %s;", (sa_id,))
                    except psycopg2.Error:
                        dec_sa = True
                        conn.rollback()
                    assert dec_sa, "Decrementing platform_super_admins.token_version must fail"

                    dec_user = False
                    try:
                        cur.execute("UPDATE erp_users SET token_version = 1 WHERE id = %s;", (cashier_id,))
                    except psycopg2.Error:
                        dec_user = True
                        conn.rollback()
                    assert dec_user, "Decrementing erp_users.token_version must fail"

                    # erp_revoked_tokens uniqueness + idempotency
                    jti = str(uuid.uuid4())
                    cur.execute(
                        """
                        INSERT INTO erp_revoked_tokens (jti, subject_id, identity_type, expires_at, reason)
                        VALUES (%s, %s, 'PLATFORM_SUPER_ADMIN', %s, 'LOGOUT')
                        ON CONFLICT (jti) DO NOTHING;
                        """,
                        (jti, sa_id, now + timedelta(minutes=15)),
                    )
                    cur.execute(
                        """
                        INSERT INTO erp_revoked_tokens (jti, subject_id, identity_type, expires_at, reason)
                        VALUES (%s, %s, 'PLATFORM_SUPER_ADMIN', %s, 'LOGOUT')
                        ON CONFLICT (jti) DO NOTHING;
                        """,
                        (jti, sa_id, now + timedelta(minutes=15)),
                    )
                    cur.execute("SELECT COUNT(*) FROM erp_revoked_tokens WHERE jti = %s;", (jti,))
                    assert cur.fetchone()[0] == 1
                    conn.commit()
            return "Case-normalized username, monotonic token_version triggers, and idempotent revocation verified"

        rec.check("verify_013_constraints_and_monotonic_tv", verify_constraints_and_triggers)

        # 4. Rollback 013 cleanly without harming 001..012 rows
        def rollback_013_cleanly() -> str:
            execute_sql_file(upg_url, Path(ROLLBACKS_DIR) / "013_platform_authentication_rollback.sql")
            with connect_db(upg_url) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT to_regclass('public.platform_super_admins'), to_regclass('public.erp_revoked_tokens');")
                    assert cur.fetchone() == (None, None)
                    cur.execute("SELECT username FROM erp_users WHERE id = %s;", (cashier_id,))
                    assert cur.fetchone()[0] == "UPG13-1001-C-001"
            return "Rollback 013 cleanly removed new objects while preserving pre-existing erp_users"

        rec.check("verify_rollback_013_clean", rollback_013_cleanly)
    finally:
        telemetry["dropped"] = drop_scratch_database(base_url, upg_db)

    return rec.results, telemetry

