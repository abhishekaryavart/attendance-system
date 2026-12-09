"""Financial integrity tests: billing, family payments, deferred triggers, advance, ledger immutability."""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import psycopg2

from db_helpers import TestSuiteRecorder, connect_db


def run_financial_tests(db_url: str) -> tuple[list[dict], dict]:
    rec = TestSuiteRecorder("financial_integrity")
    telemetry: dict = {}

    sch = str(uuid.uuid4())
    staff_id = str(uuid.uuid4())
    cashier_id = str(uuid.uuid4())
    ay_id = str(uuid.uuid4())
    cls_id = str(uuid.uuid4())
    fh_tuition = str(uuid.uuid4())
    fh_exam = str(uuid.uuid4())
    guardian_id = str(uuid.uuid4())
    sib1 = str(uuid.uuid4())
    sib2 = str(uuid.uuid4())
    sib3 = str(uuid.uuid4())

    with connect_db(db_url, autocommit=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO school_registry (id, school_code, school_name, status, approval_status)
                VALUES (%s, 'FIN-1009', 'Financial Test School', 'ACTIVE', 'APPROVED');

                INSERT INTO staff_registry (id, school_id, staff_code, source_table, full_name, role)
                VALUES (%s, %s, 'FIN-1009', 'admin_users', 'Principal Fin', 'TEACHER_ADMIN');

                INSERT INTO erp_users (id, school_id, user_code, username, full_name, mobile, password_hash, role)
                VALUES (%s, %s, 'FIN-1009-C-001', 'FIN-1009-C-001', 'Cashier One', '9876543210', 'pbkdf2:sha256:600000$salt$hash', 'CASHIER');

                INSERT INTO academic_years (id, school_id, year_code, name, start_date, end_date, is_current, status)
                VALUES (%s, %s, 'AY-2026-27', '2026-27', '2026-04-01', '2027-03-31', TRUE, 'ACTIVE');

                INSERT INTO classes (id, school_id, class_code, name, numeric_order)
                VALUES (%s, %s, 'CLS-5', 'Class 5', 5);

                INSERT INTO fee_heads (id, school_id, head_code, name, category)
                VALUES
                    (%s, %s, 'TUI', 'Tuition Fee', 'TUITION'),
                    (%s, %s, 'EXM', 'Exam Fee', 'EXAM');

                INSERT INTO guardians (id, school_id, full_name, mobile)
                VALUES (%s, %s, 'Parent Family Three', '9811122233');

                INSERT INTO students (id, school_id, student_code, first_name, full_name)
                VALUES
                    (%s, %s, 'FIN-1009-S-0001', 'Sibling1', 'Sibling One'),
                    (%s, %s, 'FIN-1009-S-0002', 'Sibling2', 'Sibling Two'),
                    (%s, %s, 'FIN-1009-S-0003', 'Sibling3', 'Sibling Three');

                INSERT INTO student_guardians (school_id, student_id, guardian_id, relationship, is_primary_contact, is_fee_payer)
                VALUES
                    (%s, %s, %s, 'FATHER', TRUE, TRUE),
                    (%s, %s, %s, 'FATHER', TRUE, TRUE),
                    (%s, %s, %s, 'FATHER', TRUE, TRUE);
                """,
                (
                    sch,
                    staff_id, sch,
                    cashier_id, sch,
                    ay_id, sch,
                    cls_id, sch,
                    fh_tuition, sch, fh_exam, sch,
                    guardian_id, sch,
                    sib1, sch, sib2, sch, sib3, sch,
                    sch, sib1, guardian_id, sch, sib2, guardian_id, sch, sib3, guardian_id,
                ),
            )
        conn.commit()

    # 1. Verify all financial columns use NUMERIC (zero floating point)
    def verify_numeric_types() -> str:
        with connect_db(db_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT c.table_name, c.column_name, c.data_type, c.numeric_precision, c.numeric_scale
                    FROM information_schema.columns c
                    JOIN pg_tables t
                      ON t.schemaname = c.table_schema
                     AND t.tablename = c.table_name
                    WHERE c.table_schema = 'public'
                      AND (
                          c.column_name LIKE '%%amount%%'
                          OR c.column_name LIKE '%%monthly_fee%%'
                          OR c.column_name LIKE '%%late_fee%%'
                          OR c.column_name = 'balance_after'
                          OR c.column_name = 'discount_value'
                      )
                    ORDER BY c.table_name, c.column_name;
                    """
                )
                cols = cur.fetchall()
        non_numeric = [c for c in cols if c[2] != "numeric"]
        assert not non_numeric, f"Non-NUMERIC financial columns: {non_numeric}"
        return f"All {len(cols)} monetary/marks columns use NUMERIC"

    rec.check("all_financial_columns_numeric", verify_numeric_types)

    # 2. Opening balance + single student invoice + full payment
    inv_single = str(uuid.uuid4())
    pay_full = str(uuid.uuid4())

    def test_single_invoice_full_payment() -> str:
        with connect_db(db_url, autocommit=False) as conn:
            with conn.cursor() as cur:
                # Opening balance entry
                cur.execute(
                    """
                    INSERT INTO student_fee_ledger (
                        school_id, student_id, academic_year_id, entry_type, direction,
                        amount, balance_after, reference_type, reference_id, reference_code, description, posted_by
                    ) VALUES (
                        %s, %s, %s, 'ADJUSTMENT_DEBIT', 'DEBIT',
                        500.00, 500.00, 'OPENING', %s, 'OPEN-2026', 'Opening balance brought forward', %s
                    );
                    """,
                    (sch, sib1, ay_id, sib1, staff_id),
                )
                # Invoice
                cur.execute(
                    """
                    INSERT INTO fee_invoices (
                        id, school_id, invoice_no, student_id, academic_year_id, billing_period,
                        issue_date, due_date, subtotal_amount, discount_amount, fine_amount, total_amount,
                        paid_amount, status, created_by
                    ) VALUES (
                        %s, %s, 'FIN-1009-INV-000001', %s, %s, '2026-12',
                        '2026-12-01', '2026-12-10', 2000.00, 200.00, 0.00, 1800.00,
                        1800.00, 'PAID', %s
                    );
                    INSERT INTO fee_invoice_items (school_id, invoice_id, fee_head_id, description, quantity, unit_amount, discount_amount, net_amount)
                    VALUES (%s, %s, %s, 'Dec Tuition', 1, 2000.00, 200.00, 1800.00);

                    INSERT INTO payments (
                        id, school_id, payment_no, primary_student_id, is_family_payment,
                        total_amount, allocated_amount, advance_amount, payment_mode,
                        status, idempotency_key, collected_by, collected_by_role
                    ) VALUES (
                        %s, %s, 'FIN-1009-PAY-000001', %s, FALSE,
                        1800.00, 1800.00, 0.00, 'CASH',
                        'COMPLETED', 'idem-full-1', %s, 'CASHIER'
                    );
                    INSERT INTO payment_allocations (school_id, payment_id, student_id, invoice_id, allocated_amount)
                    VALUES (%s, %s, %s, %s, 1800.00);

                    INSERT INTO receipts (school_id, receipt_no, payment_id, payer_name, total_amount, allocation_snapshot, payment_snapshot, issued_by)
                    VALUES (%s, 'FIN-1009-RCP-000001', %s, 'Sibling One', 1800.00, '[{"invoice_no":"FIN-1009-INV-000001","amount":"1800.00"}]'::jsonb, '{"payment_no":"FIN-1009-PAY-000001","payment_mode":"CASH","total_amount":"1800.00","allocated_amount":"1800.00","advance_amount":"0.00","status":"COMPLETED"}'::jsonb, %s);

                    INSERT INTO student_fee_ledger (
                        school_id, student_id, academic_year_id, entry_type, direction,
                        amount, balance_after, reference_type, reference_id, reference_code, posted_by
                    ) VALUES (
                        %s, %s, %s, 'PAYMENT', 'CREDIT',
                        1800.00, 500.00, 'PAYMENT', %s, 'FIN-1009-PAY-000001', %s
                    );
                    """,
                    (
                        inv_single, sch, sib1, ay_id, staff_id,
                        sch, inv_single, fh_tuition,
                        pay_full, sch, sib1, cashier_id,
                        sch, pay_full, sib1, inv_single,
                        sch, pay_full, cashier_id,
                        sch, sib1, ay_id, pay_full, cashier_id,
                    ),
                )
            conn.commit()
        return "Opening balance + single invoice + full payment + allocation + receipt + ledger committed"

    rec.check("opening_balance_single_invoice_full_payment", test_single_invoice_full_payment)

    # 3. Partial payment + Family payment covering 3 siblings + 1 consolidated receipt
    inv_s1_b = str(uuid.uuid4())
    inv_s2 = str(uuid.uuid4())
    inv_s3 = str(uuid.uuid4())
    pay_partial = str(uuid.uuid4())
    pay_family = str(uuid.uuid4())

    def test_partial_and_family_3_siblings() -> str:
        with connect_db(db_url, autocommit=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO fee_invoices (
                        id, school_id, invoice_no, student_id, academic_year_id, billing_period,
                        issue_date, due_date, subtotal_amount, total_amount, paid_amount, status, created_by
                    ) VALUES
                        (%s, %s, 'FIN-1009-INV-000002', %s, %s, '2027-01', '2027-01-01', '2027-01-10', 1000.00, 1000.00, 400.00, 'PARTIAL', %s),
                        (%s, %s, 'FIN-1009-INV-000003', %s, %s, '2027-01', '2027-01-01', '2027-01-10', 1500.00, 1500.00, 1500.00, 'PAID', %s),
                        (%s, %s, 'FIN-1009-INV-000004', %s, %s, '2027-01', '2027-01-01', '2027-01-10', 1200.00, 1200.00, 1200.00, 'PAID', %s);
                    """,
                    (inv_s1_b, sch, sib1, ay_id, staff_id, inv_s2, sch, sib2, ay_id, staff_id, inv_s3, sch, sib3, ay_id, staff_id),
                )
                # Partial payment of 400 on inv_s1_b
                cur.execute(
                    """
                    INSERT INTO payments (
                        id, school_id, payment_no, primary_student_id, total_amount, allocated_amount, advance_amount,
                        payment_mode, status, collected_by, collected_by_role
                    ) VALUES (%s, %s, 'FIN-1009-PAY-000002', %s, 400.00, 400.00, 0.00, 'UPI', 'COMPLETED', %s, 'CASHIER');
                    INSERT INTO payment_allocations (school_id, payment_id, student_id, invoice_id, allocated_amount)
                    VALUES (%s, %s, %s, %s, 400.00);
                    """,
                    (pay_partial, sch, sib1, cashier_id, sch, pay_partial, sib1, inv_s1_b),
                )
                # Settle remaining 600 on sib1 + 1500 on sib2 + 1200 on sib3 in ONE family payment = 3300.00
                cur.execute(
                    """
                    UPDATE fee_invoices SET paid_amount = 1000.00, status = 'PAID' WHERE id = %s;
                    INSERT INTO payments (
                        id, school_id, payment_no, payer_guardian_id, is_family_payment,
                        total_amount, allocated_amount, advance_amount, payment_mode,
                        status, collected_by, collected_by_role
                    ) VALUES (%s, %s, 'FIN-1009-PAY-000003', %s, TRUE, 3300.00, 3300.00, 0.00, 'BANK_TRANSFER', 'COMPLETED', %s, 'CASHIER');

                    INSERT INTO payment_allocations (school_id, payment_id, student_id, invoice_id, allocated_amount)
                    VALUES
                        (%s, %s, %s, %s, 600.00),
                        (%s, %s, %s, %s, 1500.00),
                        (%s, %s, %s, %s, 1200.00);

                    INSERT INTO receipts (school_id, receipt_no, payment_id, payer_name, total_amount, allocation_snapshot, payment_snapshot, issued_by)
                    VALUES (%s, 'FIN-1009-RCP-000002', %s, 'Parent Family Three', 3300.00, '[{"student":"S1","amt":600},{"student":"S2","amt":1500},{"student":"S3","amt":1200}]'::jsonb, '{"payment_no":"FIN-1009-PAY-000003","payment_mode":"BANK_TRANSFER","is_family_payment":true,"total_amount":"3300.00","allocated_amount":"3300.00","advance_amount":"0.00","status":"COMPLETED"}'::jsonb, %s);
                    """,
                    (
                        inv_s1_b,
                        pay_family, sch, guardian_id, cashier_id,
                        sch, pay_family, sib1, inv_s1_b,
                        sch, pay_family, sib2, inv_s2,
                        sch, pay_family, sib3, inv_s3,
                        sch, pay_family, cashier_id,
                    ),
                )
            conn.commit()
        return "Partial payment + 3-sibling family payment (3 allocations) + 1 consolidated receipt committed"

    rec.check("partial_and_family_payment_3_students_consolidated_receipt", test_partial_and_family_3_siblings)

    # Reject second receipt for same payment
    def reject_second_receipt() -> str:
        with connect_db(db_url, autocommit=False) as conn:
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO receipts (school_id, receipt_no, payment_id, payer_name, total_amount, payment_snapshot, issued_by)
                        VALUES (%s, 'FIN-1009-RCP-000099', %s, 'Dup', 3300.00, '{"payment_no":"FIN-1009-PAY-000003","payment_mode":"BANK_TRANSFER","is_family_payment":true,"total_amount":"3300.00","allocated_amount":"3300.00","advance_amount":"0.00","status":"COMPLETED"}'::jsonb, %s);
                        """,
                        (sch, pay_family, cashier_id),
                    )
                conn.commit()
            except psycopg2.IntegrityError as exc:
                conn.rollback()
                return f"Rejected duplicate receipt per payment: {exc.diag.constraint_name}"
        raise AssertionError("Duplicate receipt for same payment was not rejected!")

    rec.check("one_consolidated_receipt_per_payment_enforced", reject_second_receipt)

    # 4. Invalid allocation sum rejection at transaction COMMIT (deferred constraint trigger)
    def reject_invalid_allocation_sum_at_commit() -> str:
        bad_pay = str(uuid.uuid4())
        with connect_db(db_url, autocommit=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO payments (
                        id, school_id, payment_no, primary_student_id, total_amount, allocated_amount, advance_amount,
                        payment_mode, status, collected_by, collected_by_role
                    ) VALUES (%s, %s, 'FIN-1009-PAY-BAD1', %s, 1000.00, 1000.00, 0.00, 'CASH', 'COMPLETED', %s, 'CASHIER');
                    INSERT INTO payment_allocations (school_id, payment_id, student_id, invoice_id, allocated_amount)
                    VALUES (%s, %s, %s, %s, 700.00);
                    """,
                    (bad_pay, sch, sib1, cashier_id, sch, bad_pay, sib1, inv_s1_b),
                )
            try:
                conn.commit()
            except psycopg2.DatabaseError as exc:
                conn.rollback()
                assert "allocation sum mismatch" in str(exc)
                return f"Deferred trigger rejected mismatched allocation sum at COMMIT: {str(exc).splitlines()[0]}"
        raise AssertionError("Mismatched allocation sum was committed!")

    rec.check("reject_invalid_allocation_sum_at_commit", reject_invalid_allocation_sum_at_commit)

    # 5. Duplicate payment idempotency key rejection
    def reject_duplicate_idempotency() -> str:
        with connect_db(db_url, autocommit=False) as conn:
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO payments (
                            school_id, payment_no, primary_student_id, total_amount, allocated_amount, advance_amount,
                            payment_mode, status, idempotency_key, collected_by, collected_by_role
                        ) VALUES (%s, 'FIN-1009-PAY-DUPIDEM', %s, 100.00, 100.00, 0.00, 'CASH', 'COMPLETED', 'idem-full-1', %s, 'CASHIER');
                        """,
                        (sch, sib1, cashier_id),
                    )
                conn.commit()
            except psycopg2.IntegrityError as exc:
                conn.rollback()
                return f"Rejected duplicate payment idempotency_key: {exc.diag.constraint_name}"
        raise AssertionError("Duplicate idempotency_key on payments was allowed!")

    rec.check("reject_duplicate_payment_idempotency_key", reject_duplicate_idempotency)

    # 6. Advance payment credit + advance adjustment against future invoice
    def test_advance_credit_and_future_application() -> str:
        inv_adv_target = str(uuid.uuid4())
        pay_adv = str(uuid.uuid4())
        with connect_db(db_url, autocommit=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO payments (
                        id, school_id, payment_no, primary_student_id, advance_student_id,
                        total_amount, allocated_amount, advance_amount, payment_mode,
                        status, collected_by, collected_by_role
                    ) VALUES (%s, %s, 'FIN-1009-PAY-000004', %s, %s, 500.00, 0.00, 500.00, 'UPI', 'COMPLETED', %s, 'CASHIER');

                    INSERT INTO student_fee_ledger (
                        school_id, student_id, academic_year_id, entry_type, direction,
                        amount, balance_after, reference_type, reference_id, reference_code, posted_by
                    ) VALUES (%s, %s, %s, 'ADVANCE_CREDIT', 'CREDIT', 500.00, -500.00, 'ADVANCE', %s, 'FIN-1009-PAY-000004', %s);

                    INSERT INTO fee_invoices (
                        id, school_id, invoice_no, student_id, academic_year_id, billing_period,
                        issue_date, due_date, subtotal_amount, total_amount, paid_amount, adjusted_amount, status, created_by
                    ) VALUES (
                        %s, %s, 'FIN-1009-INV-000005', %s, %s, '2027-02',
                        '2027-02-01', '2027-02-10', 800.00, 800.00, 0.00, 500.00, 'PARTIAL', %s
                    );

                    INSERT INTO student_fee_ledger (
                        school_id, student_id, academic_year_id, entry_type, direction,
                        amount, balance_after, reference_type, reference_id, reference_code, posted_by
                    ) VALUES (%s, %s, %s, 'ADVANCE_APPLIED', 'DEBIT', 500.00, 300.00, 'INVOICE', %s, 'FIN-1009-INV-000005', %s);
                    """,
                    (
                        pay_adv, sch, sib2, sib2, cashier_id,
                        sch, sib2, ay_id, pay_adv, cashier_id,
                        inv_adv_target, sch, sib2, ay_id, staff_id,
                        sch, sib2, ay_id, inv_adv_target, cashier_id,
                    ),
                )
            conn.commit()
        return "Advance credit (500.00) and future invoice advance application (500.00) recorded in ledger and invoice"

    rec.check("advance_payment_credit_and_future_invoice_adjustment", test_advance_credit_and_future_application)

    rec.pending(
        "prevent_duplicate_advance_utilization_business_guard",
        "Preventing double-spend of available advance credit across multiple invoices requires transactional backend advance-balance service.",
    )

    # 7. Discount & late fine constraints
    def test_discount_and_fine_constraints() -> str:
        with connect_db(db_url, autocommit=False) as conn:
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO student_fee_discounts (
                            school_id, student_id, academic_year_id, discount_type, discount_value, reason, approved_by
                        ) VALUES (%s, %s, %s, 'PERCENTAGE', 120.00, 'Invalid over 100 pct', %s);
                        """,
                        (sch, sib1, ay_id, staff_id),
                    )
                conn.commit()
                raise AssertionError("Discount >100% succeeded!")
            except psycopg2.IntegrityError:
                conn.rollback()

            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO fee_structures (school_id, academic_year_id, class_id, fee_head_id, amount, late_fee_per_day)
                        VALUES (%s, %s, %s, %s, 1000.00, -10.00);
                        """,
                        (sch, ay_id, cls_id, fh_tuition),
                    )
                conn.commit()
                raise AssertionError("Negative late_fee_per_day succeeded!")
            except psycopg2.IntegrityError:
                conn.rollback()
        return "Rejected percentage discount >100% (chk_discount_pct) and negative late_fee_per_day"

    rec.check("discount_and_late_fine_constraints", test_discount_and_fine_constraints)

    # 8. Refund & fee adjustment integrity
    def test_refund_and_adjustment() -> str:
        with connect_db(db_url, autocommit=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO refunds (
                        school_id, refund_no, payment_id, student_id, invoice_id, amount,
                        refund_mode, reason, status, requested_by, approved_by
                    ) VALUES (
                        %s, 'FIN-1009-REF-000001', %s, %s, %s, 200.00,
                        'BANK_TRANSFER', 'Fee concession refund', 'PROCESSED', %s, %s
                    );
                    INSERT INTO fee_adjustments (
                        school_id, adjustment_no, student_id, invoice_id, adjustment_type,
                        direction, amount, reason, status, created_by, approved_by
                    ) VALUES (
                        %s, 'FIN-1009-ADJ-000001', %s, %s, 'WAIVER',
                        'CREDIT', 100.00, 'Principal waiver', 'APPLIED', %s, %s
                    );
                    """,
                    (
                        sch, pay_full, sib1, inv_single, cashier_id, staff_id,
                        sch, sib1, inv_single, cashier_id, staff_id,
                    ),
                )
            conn.commit()
        return "Refund and fee_adjustment records validated and committed"

    rec.check("refund_and_fee_adjustment_records", test_refund_and_adjustment)

    rec.pending(
        "refund_cap_against_payment_total",
        "Validating cumulative refunds <= payment.total_amount and adjusting invoice paid_amount on refund/reversal requires backend service.",
    )

    # 9. Concurrent payments against same invoice & overpayment prevention
    def test_concurrent_payments_prevent_overpayment() -> str:
        inv_conc = str(uuid.uuid4())
        with connect_db(db_url, autocommit=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO fee_invoices (
                        id, school_id, invoice_no, student_id, academic_year_id, billing_period,
                        issue_date, due_date, subtotal_amount, total_amount, paid_amount, status, created_by
                    ) VALUES (
                        %s, %s, 'FIN-1009-INV-CONC1', %s, %s, '2027-03',
                        '2027-03-01', '2027-03-10', 1000.00, 1000.00, 0.00, 'ISSUED', %s
                    );
                    """,
                    (inv_conc, sch, sib3, ay_id, staff_id),
                )
            conn.commit()

        barrier = threading.Barrier(2)

        def pay_full_worker(idx: int) -> str:
            pid = str(uuid.uuid4())
            with connect_db(db_url, autocommit=False) as wconn:
                barrier.wait(timeout=10)
                try:
                    with wconn.cursor() as cur:
                        # Lock invoice row (FOR UPDATE) before verifying remaining balance, then update paid_amount
                        cur.execute(
                            "SELECT total_amount, paid_amount, adjusted_amount FROM fee_invoices WHERE id = %s FOR UPDATE;",
                            (inv_conc,),
                        )
                        tot, paid, adj = cur.fetchone()
                        if paid + adj + Decimal("1000.00") > tot:
                            wconn.rollback()
                            return "BLOCKED_BY_BALANCE_CHECK"
                        cur.execute(
                            "UPDATE fee_invoices SET paid_amount = paid_amount + 1000.00, status = 'PAID' WHERE id = %s;",
                            (inv_conc,),
                        )
                        cur.execute(
                            """
                            INSERT INTO payments (
                                id, school_id, payment_no, primary_student_id, total_amount, allocated_amount, advance_amount,
                                payment_mode, status, collected_by, collected_by_role
                            ) VALUES (%s, %s, %s, %s, 1000.00, 1000.00, 0.00, 'CASH', 'COMPLETED', %s, 'CASHIER');
                            INSERT INTO payment_allocations (school_id, payment_id, student_id, invoice_id, allocated_amount)
                            VALUES (%s, %s, %s, %s, 1000.00);
                            """,
                            (pid, sch, f"FIN-1009-PAY-CONC{idx}", sib3, cashier_id, sch, pid, sib3, inv_conc),
                        )
                    wconn.commit()
                    return "COMMITTED"
                except psycopg2.IntegrityError:
                    wconn.rollback()
                    return "REJECTED_BY_CHECK"

        with ThreadPoolExecutor(max_workers=2) as pool:
            res = [f.result() for f in (pool.submit(pay_full_worker, 1), pool.submit(pay_full_worker, 2))]

        assert sorted(res) == ["BLOCKED_BY_BALANCE_CHECK", "COMMITTED"], f"Unexpected concurrent outcomes: {res}"

        # Also directly verify DB-level CHECK constraint chk_invoice_paid_cap rejects overpayment
        with connect_db(db_url, autocommit=False) as conn:
            try:
                with conn.cursor() as cur:
                    cur.execute("UPDATE fee_invoices SET paid_amount = paid_amount + 1.00 WHERE id = %s;", (inv_conc,))
                conn.commit()
                raise AssertionError("DB allowed paid_amount > total_amount!")
            except psycopg2.IntegrityError as exc:
                conn.rollback()
                assert exc.diag.constraint_name == "chk_invoice_paid_cap"

        return f"Concurrent workers outcome={res}; DB chk_invoice_paid_cap strictly blocks overpayment"

    rec.check("concurrent_payments_and_overpayment_prevention", test_concurrent_payments_prevent_overpayment)

    # 10. Invalid negative/zero financial amounts
    def test_negative_amounts_rejected() -> str:
        checks = [
            ("fee_invoices_neg", "INSERT INTO fee_invoices (school_id, invoice_no, student_id, academic_year_id, billing_period, due_date, total_amount, created_by) VALUES (%s, 'NEG-INV', %s, %s, '2027-04', '2027-04-10', -1.00, %s);", (sch, sib1, ay_id, staff_id)),
            ("payments_zero", "INSERT INTO payments (school_id, payment_no, primary_student_id, total_amount, allocated_amount, advance_amount, payment_mode, collected_by, collected_by_role) VALUES (%s, 'NEG-PAY', %s, 0.00, 0.00, 0.00, 'CASH', %s, 'CASHIER');", (sch, sib1, cashier_id)),
            ("ledger_neg", "INSERT INTO student_fee_ledger (school_id, student_id, academic_year_id, entry_type, direction, amount, balance_after, reference_type, reference_id, posted_by) VALUES (%s, %s, %s, 'PAYMENT', 'CREDIT', -10.00, 0.00, 'PAYMENT', %s, %s);", (sch, sib1, ay_id, pay_full, cashier_id)),
            ("refund_zero", "INSERT INTO refunds (school_id, refund_no, payment_id, student_id, invoice_id, amount, refund_mode, reason, requested_by) VALUES (%s, 'NEG-REF', %s, %s, %s, 0.00, 'CASH', 'x', %s);", (sch, pay_full, sib1, inv_single, cashier_id)),
            ("adjustment_neg", "INSERT INTO fee_adjustments (school_id, adjustment_no, student_id, invoice_id, adjustment_type, direction, amount, reason, created_by) VALUES (%s, 'NEG-ADJ', %s, %s, 'WAIVER', 'CREDIT', -50.00, 'x', %s);", (sch, sib1, inv_single, cashier_id)),
        ]
        for label, sql_stmt, params in checks:
            with connect_db(db_url, autocommit=False) as conn:
                try:
                    with conn.cursor() as cur:
                        cur.execute(sql_stmt, params)
                    conn.commit()
                    raise AssertionError(f"Negative/zero check {label} succeeded!")
                except psycopg2.IntegrityError as exc:
                    conn.rollback()
                    if label == "refund_zero":
                        assert exc.pgcode == "23514", f"Expected CHECK violation 23514 for refund_zero, got {exc.pgcode}: {exc}"
                        assert exc.diag.constraint_name == "refunds_amount_check", f"Unexpected constraint: {exc.diag.constraint_name}"
        return f"All {len(checks)} invalid negative/zero financial inserts rejected by CHECK constraints"

    rec.check("reject_invalid_negative_and_zero_amounts", test_negative_amounts_rejected)

    # 11. Ledger & payment_allocations append-only immutability (UPDATE & DELETE blocked)
    def test_immutability() -> str:
        mutations = [
            ("ledger_update", "UPDATE student_fee_ledger SET amount = 999.00 WHERE school_id = %s;"),
            ("ledger_delete", "DELETE FROM student_fee_ledger WHERE school_id = %s;"),
            ("alloc_update", "UPDATE payment_allocations SET allocated_amount = 999.00 WHERE school_id = %s;"),
            ("alloc_delete", "DELETE FROM payment_allocations WHERE school_id = %s;"),
        ]
        for label, sql_stmt in mutations:
            with connect_db(db_url, autocommit=False) as conn:
                try:
                    with conn.cursor() as cur:
                        cur.execute(sql_stmt, (sch,))
                    conn.commit()
                    raise AssertionError(f"Mutation {label} was NOT blocked!")
                except psycopg2.errors.RaiseException as exc:
                    conn.rollback()
                    assert "Append-only ledger table" in str(exc)
        return "Blocked UPDATE and DELETE on both student_fee_ledger and payment_allocations via erp_prevent_ledger_mutation()"

    rec.check("ledger_and_payment_allocation_immutability", test_immutability)

    telemetry["financial_summary"] = "Verified NUMERIC types, family payment, deferred allocation sum, idempotency, advance, concurrency, and immutability."
    return rec.results, telemetry
