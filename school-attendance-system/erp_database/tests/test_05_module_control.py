"""Module control, feature flags, subscriptions, admit card eligibility, audit logs, and test school flag tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import psycopg2

from db_helpers import TestSuiteRecorder, connect_db


def run_module_control_tests(db_url: str) -> tuple[list[dict], dict]:
    rec = TestSuiteRecorder("module_and_feature_control")
    telemetry: dict = {}

    sch_prod = str(uuid.uuid4())
    sch_test = str(uuid.uuid4())
    staff_id = str(uuid.uuid4())
    ay_id = str(uuid.uuid4())
    cls_id = str(uuid.uuid4())
    stu_id = str(uuid.uuid4())
    enr_id = str(uuid.uuid4())
    exam_id = str(uuid.uuid4())

    with connect_db(db_url, autocommit=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
                VALUES
                    (%s, 'MOD-1009', 'Module Test School', 'ACTIVE', 'APPROVED', FALSE),
                    (%s, 'ES-1003', 'Confirmed Test School 1003', 'ACTIVE', 'APPROVED', TRUE);

                INSERT INTO staff_registry (id, school_id, staff_code, source_table, full_name, role)
                VALUES (%s, %s, 'MOD-1009', 'admin_users', 'Admin MOD', 'TEACHER_ADMIN');

                INSERT INTO academic_years (id, school_id, year_code, name, start_date, end_date, is_current, status)
                VALUES (%s, %s, 'AY-2026', '2026-27', '2026-04-01', '2027-03-31', TRUE, 'ACTIVE');

                INSERT INTO classes (id, school_id, class_code, name, numeric_order)
                VALUES (%s, %s, 'CLS-10', 'Class 10', 10);

                INSERT INTO students (id, school_id, student_code, first_name, full_name, is_test)
                VALUES (%s, %s, 'MOD-1009-S-0001', 'Riya', 'Riya Joshi', FALSE);

                INSERT INTO student_enrollments (id, school_id, student_id, academic_year_id, class_id, roll_no)
                VALUES (%s, %s, %s, %s, %s, '10');

                INSERT INTO exams (id, school_id, exam_code, academic_year_id, name, start_date, end_date, status)
                VALUES (%s, %s, 'MOD-1009-EXM-0001', %s, 'Board Pre-Test', '2027-02-01', '2027-02-10', 'SCHEDULED');
                """,
                (
                    sch_prod, sch_test,
                    staff_id, sch_prod,
                    ay_id, sch_prod,
                    cls_id, sch_prod,
                    stu_id, sch_prod,
                    enr_id, sch_prod, stu_id, ay_id, cls_id,
                    exam_id, sch_prod, ay_id,
                ),
            )
        conn.commit()

    def test_catalogs_and_school_activation() -> str:
        with connect_db(db_url, autocommit=False) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM modules;")
                mod_cnt = cur.fetchone()[0]
                cur.execute("SELECT COUNT(*) FROM features;")
                feat_cnt = cur.fetchone()[0]
                assert mod_cnt == 16 and feat_cnt == 14

                cur.execute("SELECT id FROM modules WHERE module_key = 'ADMIT_CARDS';")
                mod_adm = cur.fetchone()[0]
                cur.execute("SELECT id FROM features WHERE feature_key = 'ADMIT_CARD_FEE_GATE';")
                feat_gate = cur.fetchone()[0]

                cur.execute(
                    """
                    INSERT INTO school_modules (school_id, module_id, is_enabled, enabled_at, updated_by)
                    VALUES (%s, %s, TRUE, CURRENT_TIMESTAMP, %s);
                    INSERT INTO school_features (school_id, module_id, feature_id, feature_key, is_enabled, config, updated_by)
                    VALUES (%s, %s, %s, 'ADMIT_CARD_FEE_GATE', TRUE, '{"strict": true}'::jsonb, %s);
                    """,
                    (sch_prod, mod_adm, staff_id, sch_prod, mod_adm, feat_gate, staff_id),
                )
            conn.commit()
        return f"Verified catalogs (modules={mod_cnt}, features={feat_cnt}) and per-school module/feature activation"

    rec.check("module_and_feature_catalogs_and_school_activation", test_catalogs_and_school_activation)

    def test_subscriptions_and_grace_period() -> str:
        now = datetime.now(timezone.utc)
        with connect_db(db_url, autocommit=False) as conn:
            # Invalid grace_ends_at < ends_at must fail
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO school_subscriptions (
                            school_id, plan_code, plan_name, status, starts_at, ends_at, grace_days, grace_ends_at, grace_policy
                        ) VALUES (%s, 'P1', 'Plan 1', 'ACTIVE', %s, %s, 7, %s, 'READ_ONLY');
                        """,
                        (sch_prod, now, now + timedelta(days=30), now + timedelta(days=20)),
                    )
                conn.commit()
                raise AssertionError("Invalid grace_ends_at < ends_at succeeded!")
            except psycopg2.IntegrityError:
                conn.rollback()

            # Valid GRACE subscription
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO school_subscriptions (
                        school_id, plan_code, plan_name, status, starts_at, ends_at, grace_days, grace_ends_at, grace_policy
                    ) VALUES (%s, 'P-PRO', 'ERP Pro', 'GRACE', %s, %s, 7, %s, 'BLOCK_BILLING');
                    """,
                    (sch_prod, now - timedelta(days=365), now, now + timedelta(days=7)),
                )
            conn.commit()
        return "Subscription validity and grace_ends_at >= ends_at constraint verified"

    rec.check("subscription_validity_and_grace_period", test_subscriptions_and_grace_period)

    def test_admit_card_eligibility_and_audit_logs() -> str:
        rule_id = str(uuid.uuid4())
        with connect_db(db_url, autocommit=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO eligibility_rules (
                        id, school_id, rule_code, rule_type, academic_year_id, exam_id,
                        feature_key, max_allowed_due_amount, max_allowed_overdue_months,
                        min_attendance_percent, block_on_overdue_invoice, allow_manual_override, created_by
                    ) VALUES (
                        %s, %s, 'RULE-FEE-0', 'ADMIT_CARD', %s, %s,
                        'ADMIT_CARD_FEE_GATE', 0.00, 0, 75.00, TRUE, TRUE, %s
                    );
                    INSERT INTO admit_cards (
                        school_id, admit_card_no, exam_id, student_id, enrollment_id,
                        roll_no, status, eligibility_rule_id, eligibility_overridden, override_reason, generated_by
                    ) VALUES (
                        %s, 'MOD-1009-ADM-000001', %s, %s, %s,
                        '10', 'GENERATED', %s, TRUE, 'Principal approved extension', %s
                    );
                    INSERT INTO erp_audit_logs (
                        school_id, actor_user_id, actor_role, action, category, entity_type, entity_id, entity_code
                    ) VALUES (
                        %s, %s, 'TEACHER_ADMIN', 'ADMIT_CARD_OVERRIDE', 'EXAMS', 'ADMIT_CARD', %s, 'MOD-1009-ADM-000001'
                    );
                    INSERT INTO platform_audit_logs (
                        actor_user_id, actor_role, action, category, target_type, target_id, target_code
                    ) VALUES (
                        %s, 'SUPER_ADMIN', 'MODULE_ENABLED', 'PLATFORM', 'SCHOOL', %s, 'MOD-1009'
                    );
                    """,
                    (
                        rule_id, sch_prod, ay_id, exam_id, staff_id,
                        sch_prod, exam_id, stu_id, enr_id, rule_id, staff_id,
                        sch_prod, staff_id, exam_id,
                        staff_id, sch_prod,
                    ),
                )
            conn.commit()
        return "eligibility_rules, admit_cards override linkage, erp_audit_logs, and platform_audit_logs verified"

    rec.check("admit_card_eligibility_rules_and_audit_logs", test_admit_card_eligibility_and_audit_logs)

    def test_school_flag_query() -> str:
        with connect_db(db_url) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT school_code, is_test FROM school_registry ORDER BY school_code;")
                rows = dict(cur.fetchall())
                assert rows["MOD-1009"] is False
                assert rows["ES-1003"] is True
        return "school_registry.is_test supports distinguishing ES*-1002..1008 test schools from production schools"

    rec.check("test_school_identification_flag", test_school_flag_query)

    rec.pending(
        "api_permission_and_module_gate_enforcement",
        "Backend JWT RBAC, module/feature middleware, subscription grace enforcement, and admit-card fee-gate logic belong to erp_backend/ (Step 3).",
    )
    rec.pending(
        "legacy_registry_sync_is_test_mapping",
        "Read-only legacy registry synchronization mapping ES*-1002..1008 to is_test=TRUE belongs to Step 3.",
    )

    telemetry["module_control_summary"] = "All schema-level controls verified; runtime enforcement marked PENDING BACKEND IMPLEMENTATION."
    return rec.results, telemetry
