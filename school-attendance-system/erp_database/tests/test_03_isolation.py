"""Multi-school isolation, composite FK, duplicate identifier, subscription, and view tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import psycopg2

from db_helpers import TestSuiteRecorder, connect_db


def _assert_integrity_error(db_url: str, sql_text: str, params: tuple, label: str) -> str:
    with connect_db(db_url, autocommit=False) as conn:
        try:
            with conn.cursor() as cur:
                cur.execute(sql_text, params)
            conn.commit()
        except psycopg2.IntegrityError as exc:
            conn.rollback()
            return f"Rejected ({label}): {exc.pgcode} {exc.diag.constraint_name or ''}".strip()
        raise AssertionError(f"Expected IntegrityError for {label}, but query succeeded!")


def run_isolation_tests(db_url: str) -> tuple[list[dict], dict]:
    rec = TestSuiteRecorder("multi_school_isolation")
    telemetry: dict = {}

    sch_a = str(uuid.uuid4())
    sch_b = str(uuid.uuid4())
    fake_sch = str(uuid.uuid4())

    staff_a = str(uuid.uuid4())
    staff_b = str(uuid.uuid4())
    ay_a = str(uuid.uuid4())
    ay_b = str(uuid.uuid4())
    cls_a = str(uuid.uuid4())
    cls_b = str(uuid.uuid4())
    sec_a = str(uuid.uuid4())
    sec_b = str(uuid.uuid4())
    sub_a = str(uuid.uuid4())
    sub_b = str(uuid.uuid4())
    stu_a = str(uuid.uuid4())
    stu_b = str(uuid.uuid4())
    gua_a = str(uuid.uuid4())
    gua_b = str(uuid.uuid4())
    enr_a = str(uuid.uuid4())
    enr_b = str(uuid.uuid4())
    fh_a = str(uuid.uuid4())
    fh_b = str(uuid.uuid4())
    inv_a = str(uuid.uuid4())
    inv_b = str(uuid.uuid4())
    pay_a = str(uuid.uuid4())
    pay_b = str(uuid.uuid4())
    exam_a = str(uuid.uuid4())
    exam_b = str(uuid.uuid4())
    veh_a = str(uuid.uuid4())
    veh_b = str(uuid.uuid4())
    rte_a = str(uuid.uuid4())
    rte_b = str(uuid.uuid4())
    stop_a = str(uuid.uuid4())
    stop_b = str(uuid.uuid4())
    tpl_a = str(uuid.uuid4())
    msg_a = str(uuid.uuid4())

    # Seed baseline valid data for School A and School B
    with connect_db(db_url, autocommit=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
                VALUES
                    (%s, 'ISO-A-1009', 'Isolation School A', 'ACTIVE', 'APPROVED', FALSE),
                    (%s, 'ISO-B-1002', 'Isolation School B (Test)', 'ACTIVE', 'APPROVED', TRUE);
                """,
                (sch_a, sch_b),
            )
            cur.execute(
                """
                INSERT INTO staff_registry (id, school_id, staff_code, source_table, full_name, role, status)
                VALUES
                    (%s, %s, 'T-001', 'teachers', 'Teacher A', 'TEACHER', 'active'),
                    (%s, %s, 'T-001', 'teachers', 'Teacher B', 'TEACHER', 'active');
                """,
                (staff_a, sch_a, staff_b, sch_b),
            )
            cur.execute(
                """
                INSERT INTO academic_years (id, school_id, year_code, name, start_date, end_date, is_current, status)
                VALUES
                    (%s, %s, 'AY-2026', '2026-27', '2026-04-01', '2027-03-31', TRUE, 'ACTIVE'),
                    (%s, %s, 'AY-2026', '2026-27', '2026-04-01', '2027-03-31', TRUE, 'ACTIVE');
                """,
                (ay_a, sch_a, ay_b, sch_b),
            )
            cur.execute(
                """
                INSERT INTO classes (id, school_id, class_code, name, numeric_order)
                VALUES
                    (%s, %s, 'CLS-1', 'Class 1', 1),
                    (%s, %s, 'CLS-1', 'Class 1', 1);
                """,
                (cls_a, sch_a, cls_b, sch_b),
            )
            cur.execute(
                """
                INSERT INTO sections (id, school_id, class_id, name, class_teacher_id)
                VALUES
                    (%s, %s, %s, 'A', %s),
                    (%s, %s, %s, 'A', %s);
                """,
                (sec_a, sch_a, cls_a, staff_a, sec_b, sch_b, cls_b, staff_b),
            )
            cur.execute(
                """
                INSERT INTO subjects (id, school_id, subject_code, name)
                VALUES
                    (%s, %s, 'MATH', 'Mathematics'),
                    (%s, %s, 'MATH', 'Mathematics');
                """,
                (sub_a, sch_a, sub_b, sch_b),
            )
            cur.execute(
                """
                INSERT INTO students (id, school_id, student_code, first_name, full_name, is_test)
                VALUES
                    (%s, %s, 'ISO-A-1009-S-0001', 'Aarav', 'Aarav Sharma', FALSE),
                    (%s, %s, 'ISO-B-1002-S-0001', 'Vihaan', 'Vihaan Verma', TRUE);
                """,
                (stu_a, sch_a, stu_b, sch_b),
            )
            cur.execute(
                """
                INSERT INTO guardians (id, school_id, full_name, mobile)
                VALUES
                    (%s, %s, 'Rajesh Sharma', '9999900001'),
                    (%s, %s, 'Suresh Verma', '9999900002');
                """,
                (gua_a, sch_a, gua_b, sch_b),
            )
            cur.execute(
                """
                INSERT INTO student_guardians (school_id, student_id, guardian_id, relationship, is_primary_contact, is_fee_payer)
                VALUES
                    (%s, %s, %s, 'FATHER', TRUE, TRUE),
                    (%s, %s, %s, 'FATHER', TRUE, TRUE);
                """,
                (sch_a, stu_a, gua_a, sch_b, stu_b, gua_b),
            )
            cur.execute(
                """
                INSERT INTO student_enrollments (id, school_id, student_id, academic_year_id, class_id, section_id, roll_no)
                VALUES
                    (%s, %s, %s, %s, %s, %s, '01'),
                    (%s, %s, %s, %s, %s, %s, '01');
                """,
                (enr_a, sch_a, stu_a, ay_a, cls_a, sec_a, enr_b, sch_b, stu_b, ay_b, cls_b, sec_b),
            )
            cur.execute(
                """
                INSERT INTO fee_heads (id, school_id, head_code, name)
                VALUES
                    (%s, %s, 'TUI', 'Tuition Fee'),
                    (%s, %s, 'TUI', 'Tuition Fee');
                """,
                (fh_a, sch_a, fh_b, sch_b),
            )
            cur.execute(
                """
                INSERT INTO fee_invoices (
                    id, school_id, invoice_no, student_id, academic_year_id, enrollment_id,
                    billing_period, issue_date, due_date, subtotal_amount, total_amount, paid_amount, status, created_by
                ) VALUES
                    (%s, %s, 'ISO-A-1009-INV-000001', %s, %s, %s, '2026-12', '2026-12-01', '2026-12-10', 2000.00, 2000.00, 1000.00, 'PARTIAL', %s),
                    (%s, %s, 'ISO-B-1002-INV-000001', %s, %s, %s, '2026-12', '2026-12-01', '2026-12-10', 3000.00, 3000.00, 1500.00, 'PARTIAL', %s);
                """,
                (inv_a, sch_a, stu_a, ay_a, enr_a, staff_a, inv_b, sch_b, stu_b, ay_b, enr_b, staff_b),
            )
            cur.execute(
                """
                INSERT INTO payments (
                    id, school_id, payment_no, primary_student_id, total_amount, allocated_amount, advance_amount,
                    payment_mode, status, collected_by, collected_by_role
                ) VALUES
                    (%s, %s, 'ISO-A-1009-PAY-000001', %s, 1000.00, 1000.00, 0.00, 'CASH', 'COMPLETED', %s, 'TEACHER_ADMIN'),
                    (%s, %s, 'ISO-B-1002-PAY-000001', %s, 1500.00, 1500.00, 0.00, 'UPI', 'COMPLETED', %s, 'TEACHER_ADMIN');
                INSERT INTO payment_allocations (school_id, payment_id, student_id, invoice_id, allocated_amount)
                VALUES
                    (%s, %s, %s, %s, 1000.00),
                    (%s, %s, %s, %s, 1500.00);
                """,
                (pay_a, sch_a, stu_a, staff_a, pay_b, sch_b, stu_b, staff_b,
                 sch_a, pay_a, stu_a, inv_a, sch_b, pay_b, stu_b, inv_b),
            )
            cur.execute(
                """
                INSERT INTO exams (id, school_id, exam_code, academic_year_id, name, start_date, end_date, status)
                VALUES
                    (%s, %s, 'ISO-A-1009-EXM-0001', %s, 'Midterm A', '2026-12-15', '2026-12-20', 'SCHEDULED'),
                    (%s, %s, 'ISO-B-1002-EXM-0001', %s, 'Midterm B', '2026-12-15', '2026-12-20', 'SCHEDULED');
                """,
                (exam_a, sch_a, ay_a, exam_b, sch_b, ay_b),
            )
            cur.execute(
                """
                INSERT INTO vehicles (id, school_id, vehicle_code, registration_no, capacity, driver_name, driver_phone)
                VALUES
                    (%s, %s, 'ISO-A-1009-VEH-001', 'UK07-AA-1001', 40, 'Driver A', '9000000001'),
                    (%s, %s, 'ISO-B-1002-VEH-001', 'UK07-BB-2001', 30, 'Driver B', '9000000002');
                """,
                (veh_a, sch_a, veh_b, sch_b),
            )
            cur.execute(
                """
                INSERT INTO transport_routes (id, school_id, route_code, route_name, vehicle_id, default_monthly_fee)
                VALUES
                    (%s, %s, 'ISO-A-1009-RTE-001', 'Route A', %s, 800.00),
                    (%s, %s, 'ISO-B-1002-RTE-001', 'Route B', %s, 900.00);
                """,
                (rte_a, sch_a, veh_a, rte_b, sch_b, veh_b),
            )
            cur.execute(
                """
                INSERT INTO route_stops (id, school_id, route_id, stop_name, stop_order, monthly_fee)
                VALUES
                    (%s, %s, %s, 'Stop A1', 1, 800.00),
                    (%s, %s, %s, 'Stop B1', 1, 900.00);
                """,
                (stop_a, sch_a, rte_a, stop_b, sch_b, rte_b),
            )
            cur.execute(
                """
                INSERT INTO message_templates (id, school_id, template_key, channel, name, body)
                VALUES (%s, %s, 'FEE_DUE', 'SMS', 'Fee Due', 'Dear parent, fee is due.');
                INSERT INTO communication_messages (id, school_id, template_id, channel, audience_type, body, created_by)
                VALUES (%s, %s, %s, 'SMS', 'ALL_PARENTS', 'Reminder', %s);
                """,
                (tpl_a, sch_a, msg_a, sch_a, tpl_a, staff_a),
            )
        conn.commit()

    # 1. NULL school_id checks across school-scoped tables
    rec.check(
        "reject_null_school_id_students",
        lambda: _assert_integrity_error(
            db_url,
            "INSERT INTO students (school_id, student_code, first_name, full_name) VALUES (NULL, 'NULL-S-0001', 'X', 'X');",
            (),
            "NULL school_id in students",
        ),
    )
    rec.check(
        "reject_null_school_id_fee_invoices",
        lambda: _assert_integrity_error(
            db_url,
            """
            INSERT INTO fee_invoices (school_id, invoice_no, student_id, academic_year_id, billing_period, due_date, created_by)
            VALUES (NULL, 'NULL-INV-1', %s, %s, '2026-12', '2026-12-30', %s);
            """,
            (stu_a, ay_a, staff_a),
            "NULL school_id in fee_invoices",
        ),
    )
    rec.check(
        "reject_null_school_id_erp_audit_logs",
        lambda: _assert_integrity_error(
            db_url,
            "INSERT INTO erp_audit_logs (school_id, actor_user_id, actor_role, action) VALUES (NULL, %s, 'CASHIER', 'TEST');",
            (staff_a,),
            "NULL school_id in erp_audit_logs",
        ),
    )

    # 2. Invalid school reference
    rec.check(
        "reject_invalid_school_id_fk",
        lambda: _assert_integrity_error(
            db_url,
            "INSERT INTO classes (school_id, class_code, name) VALUES (%s, 'CLS-BAD', 'Bad Class');",
            (fake_sch,),
            "Invalid school_id FK",
        ),
    )

    # 3. Cross-school student enrollment
    rec.check(
        "reject_cross_school_student_enrollment",
        lambda: _assert_integrity_error(
            db_url,
            """
            INSERT INTO student_enrollments (school_id, student_id, academic_year_id, class_id, section_id)
            VALUES (%s, %s, %s, %s, %s);
            """,
            (sch_a, stu_b, ay_a, cls_a, sec_a),
            "Cross-school student in student_enrollments",
        ),
    )

    # 4. Cross-school guardian relationship
    rec.check(
        "reject_cross_school_guardian_link",
        lambda: _assert_integrity_error(
            db_url,
            """
            INSERT INTO student_guardians (school_id, student_id, guardian_id, relationship)
            VALUES (%s, %s, %s, 'FATHER');
            """,
            (sch_a, stu_a, gua_b),
            "Cross-school guardian in student_guardians",
        ),
    )

    # 5. Cross-school invoices & invoice items
    rec.check(
        "reject_cross_school_invoice_student",
        lambda: _assert_integrity_error(
            db_url,
            """
            INSERT INTO fee_invoices (school_id, invoice_no, student_id, academic_year_id, billing_period, due_date, created_by)
            VALUES (%s, 'ISO-A-1009-INV-000099', %s, %s, '2026-12', '2026-12-30', %s);
            """,
            (sch_a, stu_b, ay_a, staff_a),
            "Cross-school student on fee_invoices",
        ),
    )
    rec.check(
        "reject_cross_school_invoice_item_fee_head",
        lambda: _assert_integrity_error(
            db_url,
            """
            INSERT INTO fee_invoice_items (school_id, invoice_id, fee_head_id, description, unit_amount, net_amount)
            VALUES (%s, %s, %s, 'Cross Head', 500.00, 500.00);
            """,
            (sch_a, inv_a, fh_b),
            "Cross-school fee_head on fee_invoice_items",
        ),
    )

    # 6. Cross-school payment allocations
    def _assert_cross_school_payment_allocation_rejected() -> str:
        with connect_db(db_url, autocommit=False) as conn:
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO payment_allocations (school_id, payment_id, student_id, invoice_id, allocated_amount)
                        VALUES (%s, %s, %s, %s, 100.00);
                        """,
                        (sch_a, pay_a, stu_b, inv_b),
                    )
                conn.commit()
                raise AssertionError("Cross-school payment_allocations insert unexpectedly succeeded!")
            except psycopg2.errors.RaiseException as exc:
                conn.rollback()
                assert exc.pgcode == "P0001", f"Unexpected SQLSTATE: {exc.pgcode}"
                assert "ALLOCATION_INVOICE_NOT_FOUND" in str(exc), f"Unexpected error: {exc}"

        with connect_db(db_url) as verify_conn:
            with verify_conn.cursor() as cur:
                cur.execute(
                    "SELECT COUNT(*) FROM payment_allocations WHERE payment_id = %s AND invoice_id = %s;",
                    (pay_a, inv_b),
                )
                assert cur.fetchone()[0] == 0, "Invalid cross-school allocation was committed!"
        return "Rejected (Cross-school student/invoice on payment_allocations): P0001 ALLOCATION_INVOICE_NOT_FOUND"

    rec.check(
        "reject_cross_school_payment_allocation",
        _assert_cross_school_payment_allocation_rejected,
    )

    # 7. Cross-school academic relationships
    rec.check(
        "reject_cross_school_academic_class_subjects",
        lambda: _assert_integrity_error(
            db_url,
            """
            INSERT INTO class_subjects (school_id, academic_year_id, class_id, section_id, subject_id, teacher_id)
            VALUES (%s, %s, %s, %s, %s, %s);
            """,
            (sch_a, ay_a, cls_a, sec_a, sub_b, staff_a),
            "Cross-school subject in class_subjects",
        ),
    )
    rec.check(
        "reject_cross_school_section_teacher",
        lambda: _assert_integrity_error(
            db_url,
            """
            INSERT INTO sections (school_id, class_id, name, class_teacher_id)
            VALUES (%s, %s, 'B', %s);
            """,
            (sch_a, cls_a, staff_b),
            "Cross-school class_teacher_id in sections",
        ),
    )

    # 8. Cross-school transport assignments
    rec.check(
        "reject_cross_school_transport_assignment",
        lambda: _assert_integrity_error(
            db_url,
            """
            INSERT INTO student_transport_assignments (school_id, student_id, academic_year_id, route_id, stop_id)
            VALUES (%s, %s, %s, %s, %s);
            """,
            (sch_a, stu_a, ay_a, rte_b, stop_b),
            "Cross-school route/stop in student_transport_assignments",
        ),
    )

    # 9. Cross-school exam & communication checks
    rec.check(
        "reject_cross_school_admit_card",
        lambda: _assert_integrity_error(
            db_url,
            """
            INSERT INTO admit_cards (school_id, admit_card_no, exam_id, student_id, enrollment_id, generated_by)
            VALUES (%s, 'ISO-A-1009-ADM-000001', %s, %s, %s, %s);
            """,
            (sch_a, exam_b, stu_a, enr_a, staff_a),
            "Cross-school exam in admit_cards",
        ),
    )
    rec.check(
        "reject_cross_school_communication_delivery",
        lambda: _assert_integrity_error(
            db_url,
            """
            INSERT INTO communication_deliveries (school_id, message_id, recipient_type, recipient_id, destination)
            VALUES (%s, %s, 'GUARDIAN', %s, '9999900002');
            """,
            (sch_b, msg_a, gua_b),
            "Cross-school message_id in communication_deliveries",
        ),
    )

    # 10. Duplicate school-specific identifiers
    rec.check(
        "reject_duplicate_school_code",
        lambda: _assert_integrity_error(
            db_url,
            "INSERT INTO school_registry (id, school_code, school_name) VALUES (%s, 'ISO-A-1009', 'Dup');",
            (str(uuid.uuid4()),),
            "Duplicate school_registry.school_code",
        ),
    )
    rec.check(
        "reject_duplicate_student_code",
        lambda: _assert_integrity_error(
            db_url,
            "INSERT INTO students (school_id, student_code, first_name, full_name) VALUES (%s, 'ISO-A-1009-S-0001', 'Dup', 'Dup');",
            (sch_a,),
            "Duplicate students.student_code",
        ),
    )
    rec.check(
        "reject_duplicate_class_code_same_school",
        lambda: _assert_integrity_error(
            db_url,
            "INSERT INTO classes (school_id, class_code, name) VALUES (%s, 'CLS-1', 'Class One');",
            (sch_a,),
            "Duplicate classes(school_id, class_code)",
        ),
    )

    # 11. Overlapping live subscription windows
    now = datetime.now(timezone.utc)
    with connect_db(db_url, autocommit=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO school_subscriptions (
                    school_id, plan_code, plan_name, status, billing_cycle, amount, starts_at, ends_at, grace_days, grace_ends_at
                ) VALUES (
                    %s, 'PLAN-PRO', 'ERP Pro', 'ACTIVE', 'YEARLY', 24000.00, %s, %s, 7, %s
                );
                """,
                (sch_a, now, now + timedelta(days=365), now + timedelta(days=372)),
            )
        conn.commit()

    rec.check(
        "reject_overlapping_live_subscription_same_school",
        lambda: _assert_integrity_error(
            db_url,
            """
            INSERT INTO school_subscriptions (
                school_id, plan_code, plan_name, status, billing_cycle, amount, starts_at, ends_at, subscription_scope
            ) VALUES (%s, 'PLAN-STARTER', 'Starter', 'TRIAL', 'MONTHLY', 0.00, %s, %s, 'ERP');
            """,
            (sch_a, now, now + timedelta(days=30)),
            "Second live (TRIAL/ACTIVE/GRACE) subscription in same ERP scope on same school",
        ),
    )

    # 12. Verify report views preserve school-level separation
    def verify_views_isolation() -> str:
        with connect_db(db_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO exam_schedules (id, school_id, exam_id, class_id, subject_id, exam_date, max_marks, pass_marks)
                    VALUES (%s, %s, %s, %s, %s, '2026-12-16', 100.00, 33.00);
                    """,
                    (str(uuid.uuid4()), sch_a, exam_a, cls_a, sub_a),
                )
                cur.execute(
                    "SELECT id FROM exam_schedules WHERE school_id = %s AND exam_id = %s;",
                    (sch_a, exam_a),
                )
                es_a_id = cur.fetchone()[0]
                cur.execute(
                    """
                    INSERT INTO exam_marks (school_id, exam_schedule_id, student_id, marks_obtained, entered_by)
                    VALUES (%s, %s, %s, 88.00, %s);
                    """,
                    (sch_a, es_a_id, stu_a, staff_a),
                )
                cur.execute(
                    """
                    INSERT INTO student_transport_assignments (school_id, student_id, academic_year_id, route_id, stop_id)
                    VALUES (%s, %s, %s, %s, %s);
                    """,
                    (sch_a, stu_a, ay_a, rte_a, stop_a),
                )
            conn.commit()

            view_checks = [
                ("v_student_directory", sch_a, 1, sch_b, 1),
                ("v_student_fee_summary", sch_a, 1, sch_b, 1),
                ("v_daily_collection_summary", sch_a, 1, sch_b, 1),
                ("v_class_fee_dues", sch_a, 1, sch_b, 1),
                ("v_exam_student_results", sch_a, 1, sch_b, 0),
                ("v_transport_route_occupancy", sch_a, 1, sch_b, 1),
            ]
            details = []
            with conn.cursor() as cur:
                for vname, sa, exp_a, sb, exp_b in view_checks:
                    cur.execute(f"SELECT COUNT(*) FROM {vname} WHERE school_id = %s;", (sa,))
                    ca = cur.fetchone()[0]
                    cur.execute(f"SELECT COUNT(*) FROM {vname} WHERE school_id = %s;", (sb,))
                    cb = cur.fetchone()[0]
                    assert ca == exp_a and cb == exp_b, f"{vname}: A={ca} (exp {exp_a}), B={cb} (exp {exp_b})"
                    details.append(f"{vname}(A={ca},B={cb})")
            return ", ".join(details)

    rec.check("report_views_preserve_school_separation", verify_views_isolation)

    return rec.results, telemetry

