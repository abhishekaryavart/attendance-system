"""Step 9D.2 Verification Suite — Verified Sibling Relationships & Family Outstanding APIs."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app import create_app
from app.database.pool import DatabaseManager
from app.legacy.identity_provider import VerifiedLegacyIdentity
from app.utils.exceptions import UnauthorizedError
from tests.conftest import build_step9_token_store, get_test_app_pool_overrides, get_test_db_manager_kwargs


class _MockProvider:
    def __init__(self, mapping: dict[str, VerifiedLegacyIdentity]) -> None:
        self._m = mapping

    def verify_legacy_token(self, token: str) -> VerifiedLegacyIdentity:
        if token not in self._m:
            raise UnauthorizedError("Invalid token.", error_code="INVALID_LEGACY_CREDENTIAL")
        return self._m[token]


def _h(tok: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {tok}"}


def _snapshot_db_state(db: DatabaseManager, school_id: str) -> tuple:
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM payments WHERE school_id = %s),
                    (SELECT COALESCE(SUM(total_amount), 0.00) FROM payments WHERE school_id = %s),
                    (SELECT COUNT(*) FROM payment_allocations WHERE school_id = %s),
                    (SELECT COUNT(*) FROM receipts WHERE school_id = %s),
                    (SELECT COUNT(*) FROM student_fee_ledger WHERE school_id = %s),
                    (SELECT COUNT(*) FROM payment_preview_batches WHERE school_id = %s),
                    (SELECT COUNT(*) FROM student_advance_credits WHERE school_id = %s),
                    (SELECT COALESCE(SUM(total_amount), 0.00) FROM fee_invoices WHERE school_id = %s),
                    (SELECT COALESCE(SUM(paid_amount), 0.00) FROM fee_invoices WHERE school_id = %s),
                    (SELECT COALESCE(SUM(adjusted_amount), 0.00) FROM fee_invoices WHERE school_id = %s),
                    (SELECT COUNT(*) FROM fee_invoices WHERE school_id = %s),
                    (SELECT COUNT(*) FROM guardians WHERE school_id = %s),
                    (SELECT COUNT(*) FROM student_guardians WHERE school_id = %s),
                    (SELECT COALESCE(SUM(last_serial), 0) FROM id_counters WHERE school_id = %s);
                """,
                tuple([school_id] * 14),
            )
            return cur.fetchone()


@pytest.fixture(scope="module")
def step9d2_env(migrated_scratch_db_url, tmp_path_factory):
    db = DatabaseManager(dsn=migrated_scratch_db_url, **get_test_db_manager_kwargs(migrated_scratch_db_url, local_maxconn=6))
    sch_a = str(uuid.uuid4())
    sch_b = str(uuid.uuid4())
    code_a = f"F9A-{uuid.uuid4().hex[:5].upper()}"
    code_b = f"F9B-{uuid.uuid4().hex[:5].upper()}"

    admin_a = str(uuid.uuid4())
    teacher_a = str(uuid.uuid4())
    qr_staff_a = str(uuid.uuid4())
    qr_op_a = str(uuid.uuid4())
    admin_b = str(uuid.uuid4())

    ay_prev = str(uuid.uuid4())
    ay_curr = str(uuid.uuid4())
    ay_b_curr = str(uuid.uuid4())
    cls_a = str(uuid.uuid4())
    sec_a = str(uuid.uuid4())
    cls_b = str(uuid.uuid4())
    sec_b = str(uuid.uuid4())

    # Students in School A:
    # 1-2: Two siblings under g_two (Active s1 + Active s2, also under g_other_group with s3)
    # 3-5: Three siblings under g_three (s3 ACTIVE, s4 PASSED_OUT graduated no current enrollment, s5 TC_ISSUED/INACTIVE no current enrollment)
    # 6: Same surname ("Sharma") + identical phone guardian g_unrelated_phone (NOT shared guardian!)
    # 7: Solo student s_solo under active g_solo (1 student only, no siblings)
    # 8-9: Zero-outstanding two siblings z1, z2 under g_zero
    # 10: Student with inactive guardian + soft-ended link (s_inactive_links under g_inactive & soft-ended g_two)
    s1 = str(uuid.uuid4())
    s2 = str(uuid.uuid4())
    s3 = str(uuid.uuid4())
    s4_grad = str(uuid.uuid4())
    s5_tc = str(uuid.uuid4())
    s6_unrel = str(uuid.uuid4())
    s_solo = str(uuid.uuid4())
    z1 = str(uuid.uuid4())
    z2 = str(uuid.uuid4())
    s_b = str(uuid.uuid4())

    g_two = str(uuid.uuid4())
    g_three = str(uuid.uuid4())
    g_multi_mother = str(uuid.uuid4())
    g_inactive = str(uuid.uuid4())
    g_unrel_same_phone = str(uuid.uuid4())
    g_solo = str(uuid.uuid4())
    g_zero = str(uuid.uuid4())
    g_b = str(uuid.uuid4())

    enr_s1 = str(uuid.uuid4())
    enr_s2 = str(uuid.uuid4())
    enr_s3 = str(uuid.uuid4())
    enr_s4_old = str(uuid.uuid4())
    enr_b = str(uuid.uuid4())

    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO school_registry (id, school_code, school_name, status, approval_status, city, state, is_test)
                VALUES
                    (%s, %s, 'Family Test Academy A', 'ACTIVE', 'APPROVED', 'Dehradun', 'Uttarakhand', TRUE),
                    (%s, %s, 'Family Test Academy B', 'ACTIVE', 'APPROVED', 'Haldwani', 'Uttarakhand', TRUE);

                INSERT INTO staff_registry (id, school_id, staff_code, source_table, full_name, role, status, is_test)
                VALUES
                    (%s, %s, %s, 'admin_users', 'Admin F9A', 'TEACHER_ADMIN', 'active', TRUE),
                    (%s, %s, %s, 'teachers', 'Teacher F9A', 'TEACHER', 'active', TRUE),
                    (%s, %s, %s, 'teachers', 'QR Staff F9A', 'QR_STAFF', 'active', TRUE),
                    (%s, %s, %s, 'admin_users', 'QR Op F9A', 'QR_OPERATOR', 'active', TRUE),
                    (%s, %s, %s, 'admin_users', 'Admin F9B', 'TEACHER_ADMIN', 'active', TRUE);

                INSERT INTO academic_years (id, school_id, year_code, name, start_date, end_date, is_current, status)
                VALUES
                    (%s, %s, '2025-26', 'Academic Year 2025-26', '2025-04-01', '2026-03-31', FALSE, 'ACTIVE'),
                    (%s, %s, '2026-27', 'Academic Year 2026-27', '2026-04-01', '2027-03-31', TRUE, 'ACTIVE'),
                    (%s, %s, '2026-27', 'Academic Year 2026-27', '2026-04-01', '2027-03-31', TRUE, 'ACTIVE');

                INSERT INTO classes (id, school_id, class_code, name, numeric_order)
                VALUES
                    (%s, %s, 'G6', 'Class 6', 6),
                    (%s, %s, 'G6', 'Class 6B', 6);

                INSERT INTO sections (id, school_id, class_id, name, capacity)
                VALUES
                    (%s, %s, %s, 'A', 40),
                    (%s, %s, %s, 'A', 40);

                INSERT INTO students (
                    id, school_id, student_code, admission_no, first_name, last_name, full_name,
                    gender, blood_group, aadhaar_last4, pen_number, apaar_id, status
                ) VALUES
                    (%s, %s, %s, 'ADM-F-001', 'Aarav', 'Sharma', 'Aarav Sharma', 'MALE', 'O+', '1111', '10000000001', '200000000001', 'ACTIVE'),
                    (%s, %s, %s, 'ADM-F-002', 'Ananya', 'Sharma', 'Ananya Sharma', 'FEMALE', 'A+', '2222', '10000000002', '200000000002', 'ACTIVE'),
                    (%s, %s, %s, 'ADM-F-003', 'Vihaan', 'Verma', 'Vihaan Verma', 'MALE', 'B+', '3333', '10000000003', '200000000003', 'ACTIVE'),
                    (%s, %s, %s, 'ADM-F-004', 'Diya', 'Verma', 'Diya Verma', 'FEMALE', 'B-', '4444', '10000000004', '200000000004', 'PASSED_OUT'),
                    (%s, %s, %s, 'ADM-F-005', 'Kabir', 'Verma', 'Kabir Verma', 'MALE', 'AB+', '5555', '10000000005', '200000000005', 'TC_ISSUED'),
                    (%s, %s, %s, 'ADM-F-006', 'Riya', 'Sharma', 'Riya Sharma', 'FEMALE', 'O-', '6666', '10000000006', '200000000006', 'ACTIVE'),
                    (%s, %s, %s, 'ADM-F-007', 'Solo', 'Bisht', 'Solo Bisht', 'MALE', 'A-', '7777', '10000000007', '200000000007', 'ACTIVE'),
                    (%s, %s, %s, 'ADM-F-008', 'ZeroOne', 'Pant', 'ZeroOne Pant', 'FEMALE', 'O+', '8888', '10000000008', '200000000008', 'ACTIVE'),
                    (%s, %s, %s, 'ADM-F-009', 'ZeroTwo', 'Pant', 'ZeroTwo Pant', 'MALE', 'O+', '9999', '10000000009', '200000000009', 'INACTIVE'),
                    (%s, %s, %s, 'ADM-B-001', 'Dev', 'Sharma', 'Dev Sharma', 'MALE', 'O+', '0000', '90000000001', '800000000001', 'ACTIVE');

                INSERT INTO student_medical_profiles (school_id, student_id, allergies, existing_medical_conditions, emergency_contact_number)
                VALUES (%s, %s, 'Confidential Dust Allergy PHI', 'Sensitive Asthma Condition', '9998887771');

                INSERT INTO guardians (
                    id, school_id, full_name, mobile, alternate_mobile, email, occupation, address, is_active
                ) VALUES
                    (%s, %s, 'Rajesh Sharma', '9800011111', '9800099999', 'secret.rajesh@example.com', 'EngineerPrivate', 'Private Street 12', TRUE),
                    (%s, %s, 'Suresh Verma', '9800022222', NULL, 'suresh.private@example.com', 'DoctorPrivate', 'Private Villa 8', TRUE),
                    (%s, %s, 'Meenakshi Sharma', '9800033333', NULL, 'meenakshi@example.com', 'TeacherPrivate', 'Mother Home 5', TRUE),
                    (%s, %s, 'Inactive Guardian', '9800044444', NULL, 'inactive@example.com', 'SecretOcc', 'SecretAddr', FALSE),
                    (%s, %s, 'Unrelated SamePhone Sharma', '9800011111', NULL, 'other.sharma@example.com', 'Business', 'Other Street 44', TRUE),
                    (%s, %s, 'Solo Parent Bisht', '9800055555', NULL, 'solo@example.com', 'Owner', 'Solo Home', TRUE),
                    (%s, %s, 'Zero Dues Guardian Pant', '9800066666', NULL, 'zero@example.com', 'Service', 'Pant Nagar', TRUE),
                    (%s, %s, 'Other School Guardian B', '9800077777', NULL, 'schoolb@example.com', 'Service', 'Nainital', TRUE);

                INSERT INTO student_enrollments (
                    id, school_id, student_id, academic_year_id, class_id, section_id, roll_no, enrollment_status
                ) VALUES
                    (%s, %s, %s, %s, %s, %s, '01', 'ACTIVE'),
                    (%s, %s, %s, %s, %s, %s, '02', 'ACTIVE'),
                    (%s, %s, %s, %s, %s, %s, '03', 'ACTIVE'),
                    (%s, %s, %s, %s, %s, %s, '04', 'COMPLETED'),
                    (%s, %s, %s, %s, %s, %s, '01', 'ACTIVE');

                -- Active verified student_guardians links
                INSERT INTO student_guardians (
                    school_id, student_id, guardian_id, relationship, is_primary_contact, is_fee_payer, is_active
                ) VALUES
                    -- g_two -> s1, s2 (2 siblings)
                    (%s, %s, %s, 'FATHER', TRUE, TRUE, TRUE),
                    (%s, %s, %s, 'FATHER', TRUE, TRUE, TRUE),
                    -- g_three -> s3, s4_grad, s5_tc (3 siblings including graduated + TC former students)
                    (%s, %s, %s, 'FATHER', TRUE, TRUE, TRUE),
                    (%s, %s, %s, 'FATHER', TRUE, TRUE, TRUE),
                    (%s, %s, %s, 'FATHER', TRUE, TRUE, TRUE),
                    -- g_multi_mother -> s1 + s6_unrel (separate mother group linking s1 with s6, NOT merging with s2!)
                    (%s, %s, %s, 'MOTHER', FALSE, TRUE, TRUE),
                    (%s, %s, %s, 'MOTHER', TRUE, TRUE, TRUE),
                    -- g_inactive linked to s1 (must be excluded because g_inactive.is_active=FALSE)
                    (%s, %s, %s, 'GUARDIAN', FALSE, FALSE, TRUE),
                    -- g_unrel_same_phone linked only to s6_unrel (identical mobile & surname to Rajesh Sharma, still separate!)
                    (%s, %s, %s, 'FATHER', TRUE, TRUE, TRUE),
                    -- g_solo linked only to s_solo (no siblings)
                    (%s, %s, %s, 'FATHER', TRUE, TRUE, TRUE),
                    -- g_zero linked to z1, z2 (zero outstanding family)
                    (%s, %s, %s, 'FATHER', TRUE, TRUE, TRUE),
                    (%s, %s, %s, 'FATHER', TRUE, TRUE, TRUE),
                    -- School B link
                    (%s, %s, %s, 'FATHER', TRUE, TRUE, TRUE);

                -- Soft-ended historical link: s6_unrel previously linked to g_two, ended!
                INSERT INTO student_guardians (
                    school_id, student_id, guardian_id, relationship,
                    is_primary_contact, is_fee_payer, is_active, ended_at, ended_by, end_reason
                ) VALUES (
                    %s, %s, %s, 'GUARDIAN',
                    FALSE, FALSE, FALSE, CURRENT_TIMESTAMP, %s, 'Custody updated'
                );
                """,
                (
                    sch_a, code_a, sch_b, code_b,
                    admin_a, sch_a, code_a,
                    teacher_a, sch_a, f"{code_a}-T-1",
                    qr_staff_a, sch_a, f"{code_a}-QR-1",
                    qr_op_a, sch_a, f"{code_a}-QRO-1",
                    admin_b, sch_b, code_b,
                    ay_prev, sch_a, ay_curr, sch_a, ay_b_curr, sch_b,
                    cls_a, sch_a, cls_b, sch_b,
                    sec_a, sch_a, cls_a, sec_b, sch_b, cls_b,
                    s1, sch_a, f"{code_a}-S-0001",
                    s2, sch_a, f"{code_a}-S-0002",
                    s3, sch_a, f"{code_a}-S-0003",
                    s4_grad, sch_a, f"{code_a}-S-0004",
                    s5_tc, sch_a, f"{code_a}-S-0005",
                    s6_unrel, sch_a, f"{code_a}-S-0006",
                    s_solo, sch_a, f"{code_a}-S-0007",
                    z1, sch_a, f"{code_a}-S-0008",
                    z2, sch_a, f"{code_a}-S-0009",
                    s_b, sch_b, f"{code_b}-S-0001",
                    sch_a, s1,
                    g_two, sch_a,
                    g_three, sch_a,
                    g_multi_mother, sch_a,
                    g_inactive, sch_a,
                    g_unrel_same_phone, sch_a,
                    g_solo, sch_a,
                    g_zero, sch_a,
                    g_b, sch_b,
                    enr_s1, sch_a, s1, ay_curr, cls_a, sec_a,
                    enr_s2, sch_a, s2, ay_curr, cls_a, sec_a,
                    enr_s3, sch_a, s3, ay_curr, cls_a, sec_a,
                    enr_s4_old, sch_a, s4_grad, ay_prev, cls_a, sec_a,
                    enr_b, sch_b, s_b, ay_b_curr, cls_b, sec_b,
                    sch_a, s1, g_two,
                    sch_a, s2, g_two,
                    sch_a, s3, g_three,
                    sch_a, s4_grad, g_three,
                    sch_a, s5_tc, g_three,
                    sch_a, s1, g_multi_mother,
                    sch_a, s6_unrel, g_multi_mother,
                    sch_a, s1, g_inactive,
                    sch_a, s6_unrel, g_unrel_same_phone,
                    sch_a, s_solo, g_solo,
                    sch_a, z1, g_zero,
                    sch_a, z2, g_zero,
                    sch_b, s_b, g_b,
                    sch_a, s6_unrel, g_two, admin_a,
                ),
            )

            # Seed invoices cleanly with deterministic billing periods & due dates
            invs = [
                # s1: prev 400.00 + curr PARTIAL 550.25 (total 800, paid 200, adj 49.75) + excluded PAID/DRAFT/VOID
                (str(uuid.uuid4()), sch_a, f"{code_a}-INV-000001", s1, ay_prev, None, "2025-11", "2025-11-01", "2025-11-10", Decimal("400.00"), Decimal("0.00"), Decimal("0.00"), "OVERDUE"),
                (str(uuid.uuid4()), sch_a, f"{code_a}-INV-000002", s1, ay_curr, enr_s1, "2026-10", "2026-10-01", "2099-10-15", Decimal("800.00"), Decimal("200.00"), Decimal("49.75"), "PARTIAL"),
                (str(uuid.uuid4()), sch_a, f"{code_a}-INV-000003", s1, ay_curr, enr_s1, "2026-09", "2026-09-01", "2026-09-10", Decimal("300.00"), Decimal("300.00"), Decimal("0.00"), "PAID"),
                (str(uuid.uuid4()), sch_a, f"{code_a}-INV-000004", s1, ay_curr, enr_s1, "2026-12", "2026-12-01", "2099-12-15", Decimal("500.00"), Decimal("0.00"), Decimal("0.00"), "DRAFT"),
                (str(uuid.uuid4()), sch_a, f"{code_a}-INV-000005", s1, ay_curr, enr_s1, "2026-08", "2026-08-01", "2026-08-15", Decimal("250.00"), Decimal("0.00"), Decimal("0.00"), "VOID"),
                # s2: curr ISSUED 300.50 + curr ISSUED 200.00 -> 500.50 remaining
                (str(uuid.uuid4()), sch_a, f"{code_a}-INV-000006", s2, ay_curr, enr_s2, "2026-10", "2026-10-01", "2099-10-20", Decimal("300.50"), Decimal("0.00"), Decimal("0.00"), "ISSUED"),
                (str(uuid.uuid4()), sch_a, f"{code_a}-INV-000007", s2, ay_curr, enr_s2, "2026-11", "2026-11-01", "2099-11-20", Decimal("200.00"), Decimal("0.00"), Decimal("0.00"), "ISSUED"),
                # s3 (3-sibling group): curr 700.00
                (str(uuid.uuid4()), sch_a, f"{code_a}-INV-000008", s3, ay_curr, enr_s3, "2026-10", "2026-10-01", "2099-10-10", Decimal("700.00"), Decimal("0.00"), Decimal("0.00"), "ISSUED"),
                # s4_grad (PASSED_OUT, no active enrollment): prev 350.00
                (str(uuid.uuid4()), sch_a, f"{code_a}-INV-000009", s4_grad, ay_prev, enr_s4_old, "ANNUAL-2025", "2025-05-01", "2025-05-15", Decimal("350.00"), Decimal("0.00"), Decimal("0.00"), "ISSUED"),
                # s5_tc (TC_ISSUED, never enrolled in 2026-27): prev 150.25
                (str(uuid.uuid4()), sch_a, f"{code_a}-INV-000010", s5_tc, ay_prev, None, "2025-12", "2025-12-01", "2025-12-10", Decimal("150.25"), Decimal("0.00"), Decimal("0.00"), "OVERDUE"),
                # s6_unrel: curr 999.00 (never part of g_two!)
                (str(uuid.uuid4()), sch_a, f"{code_a}-INV-000011", s6_unrel, ay_curr, None, "2026-10", "2026-10-01", "2099-10-10", Decimal("999.00"), Decimal("0.00"), Decimal("0.00"), "ISSUED"),
                # Zero family: z1 PAID, z2 DRAFT/VOID only
                (str(uuid.uuid4()), sch_a, f"{code_a}-INV-000012", z1, ay_curr, None, "2026-09", "2026-09-01", "2026-09-10", Decimal("100.00"), Decimal("100.00"), Decimal("0.00"), "PAID"),
                (str(uuid.uuid4()), sch_a, f"{code_a}-INV-000013", z2, ay_curr, None, "2026-09", "2026-09-01", "2026-09-10", Decimal("100.00"), Decimal("0.00"), Decimal("0.00"), "DRAFT"),
                # School B
                (str(uuid.uuid4()), sch_b, f"{code_b}-INV-000001", s_b, ay_b_curr, enr_b, "2026-10", "2026-10-01", "2099-10-10", Decimal("450.00"), Decimal("0.00"), Decimal("0.00"), "ISSUED"),
            ]
            for row in invs:
                iid, sc, ino, sid, ayid, eid, bp, isd, dud, tot, paid, adj, st = row
                cur.execute(
                    """
                    INSERT INTO fee_invoices (
                        id, school_id, invoice_no, student_id, academic_year_id, enrollment_id,
                        billing_period, issue_date, due_date, subtotal_amount, discount_amount,
                        fine_amount, total_amount, paid_amount, adjusted_amount, status, created_by
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 0.00, 0.00, %s, %s, %s, %s, %s);
                    """,
                    (iid, sc, ino, sid, ayid, eid, bp, isd, dud, tot, tot, paid, adj, st, admin_a if sc == sch_a else admin_b),
                )
    db.close_all()

    provider = _MockProvider(
        {
            "tok-admin-a": VerifiedLegacyIdentity(admin_a, sch_a, "TEACHER_ADMIN", "ADMIN", "mock"),
            "tok-teacher-a": VerifiedLegacyIdentity(teacher_a, sch_a, "TEACHER", "TEACHER", "mock"),
            "tok-qr-a": VerifiedLegacyIdentity(qr_staff_a, sch_a, "QR_STAFF", "STAFF", "mock"),
            "tok-qrop-a": VerifiedLegacyIdentity(qr_op_a, sch_a, "QR_OPERATOR", "OPERATOR", "mock"),
            "tok-admin-b": VerifiedLegacyIdentity(admin_b, sch_b, "TEACHER_ADMIN", "ADMIN", "mock"),
        }
    )

    storage_dir = tmp_path_factory.mktemp("storage_9d2")
    app = create_app(
        config_name="testing",
        config_overrides={
            "ERP_DATABASE_URL": migrated_scratch_db_url,
            "ERP_SECRET_KEY": "step9d2-secret-key-at-least-64-bytes-long-for-hmac-safety-pad01",
            "ERP_JWT_SECRET_KEY": "step9d2-jwt-secret-key-at-least-64-bytes-long-for-hmac-safety02",
            "ERP_STORAGE_ROOT": str(storage_dir),
            **get_test_app_pool_overrides(migrated_scratch_db_url, local_maxconn=8, concurrent_auxiliary_conns=2),
        },
        load_dotenv_file=False,
        legacy_identity_provider=provider,
    )

    sa_name = f"s9d2sa_{uuid.uuid4().hex[:6]}"
    sa_pw = "SuperAdminStrong#2026!"
    app.extensions["super_admin_service"].create_super_admin(
        username=sa_name,
        display_name="Step9D2 SA",
        password=sa_pw,
    )

    client = app.test_client()
    toks = build_step9_token_store(
        client,
        super_admin_creds=(sa_name, sa_pw),
        legacy_tokens={
            "admin_a": "tok-admin-a",
            "teacher_a": "tok-teacher-a",
            "qr_staff_a": "tok-qr-a",
            "qr_op_a": "tok-qrop-a",
            "admin_b": "tok-admin-b",
        },
    )

    now = datetime.now(timezone.utc)
    sub_ids = {}
    for sid in (sch_a, sch_b):
        r_sub = client.post(
            f"/api/erp/platform/schools/{sid}/subscriptions",
            headers=_h(toks["super_admin"]),
            json={
                "subscription_scope": "ERP",
                "plan_code": "ERP-PRO",
                "plan_name": "ERP Pro",
                "status": "ACTIVE",
                "starts_at": (now - timedelta(days=1)).isoformat(),
                "ends_at": (now + timedelta(days=365)).isoformat(),
            },
        )
        assert r_sub.status_code == 201
        sub_ids[sid] = r_sub.get_json()["data"]["subscription"]["id"]
        r_mod = client.put(
            f"/api/erp/platform/schools/{sid}/modules/PAYMENTS",
            headers=_h(toks["super_admin"]),
            json={"is_enabled": True},
        )
        assert r_mod.status_code == 200

    # Create two cashiers in School A so we can verify neither receives other cashier data on family APIs
    cashiers = []
    for idx in (1, 2):
        rc = client.post(
            "/api/erp/school/cashiers",
            headers=_h(toks["admin_a"]),
            json={"full_name": f"Cashier 9D-{idx}", "mobile": f"981110000{idx}", "password": "CashierPass#9D!"},
        )
        assert rc.status_code == 201
        cdata = rc.get_json()["data"]["cashier"]
        uname = cdata.get("username") or cdata.get("user_code")
        tok_c = toks.register_cashier(f"cashier_{idx}", uname, "CashierPass#9D!")
        cashiers.append((cdata["id"], tok_c))

    # Have cashier_2 collect a payment on s1-inv-curr or z1 (using seed existing payment row directly is enough to test no leak)
    inv_z1_paid_id = invs[11][0]
    with app.extensions["db"].transaction() as conn:
        with conn.cursor() as cur:
            p2 = str(uuid.uuid4())
            r2 = str(uuid.uuid4())
            cur.execute(
                """
                INSERT INTO payments (
                    id, school_id, payment_no, primary_student_id, total_amount, allocated_amount,
                    advance_amount, payment_mode, instrument_ref, status, collected_by, collected_by_role, academic_year_id
                ) VALUES (%s, %s, %s, %s, 100.00, 100.00, 0.00, 'UPI', 'SECRET-C2-UTR', 'COMPLETED', %s, 'CASHIER', %s);
                INSERT INTO payment_allocations (
                    school_id, payment_id, student_id, invoice_id, allocated_amount
                ) VALUES (%s, %s, %s, %s, 100.00);
                INSERT INTO receipts (
                    id, school_id, receipt_no, payment_id, payer_name, total_amount,
                    issued_by, payment_snapshot, branding_snapshot
                ) VALUES (%s, %s, %s, %s, 'Secret Payer C2', 100.00, %s, '{"payment_mode":"UPI"}'::jsonb, '{}'::jsonb);
                """,
                (
                    p2, sch_a, f"{code_a}-PAY-000999", z1, cashiers[1][0], ay_curr,
                    sch_a, p2, z1, inv_z1_paid_id,
                    r2, sch_a, f"{code_a}-RCP-000999", p2, cashiers[1][0],
                ),
            )

    yield {
        "app": app,
        "client": client,
        "tokens": toks,
        "sch_a": sch_a,
        "sch_b": sch_b,
        "sub_id_a": sub_ids[sch_a],
        "s1": s1,
        "s2": s2,
        "s3": s3,
        "s4_grad": s4_grad,
        "s5_tc": s5_tc,
        "s6_unrel": s6_unrel,
        "s_solo": s_solo,
        "z1": z1,
        "z2": z2,
        "s_b": s_b,
        "g_two": g_two,
        "g_three": g_three,
        "g_multi_mother": g_multi_mother,
        "g_inactive": g_inactive,
        "g_unrel_same_phone": g_unrel_same_phone,
        "g_solo": g_solo,
        "g_zero": g_zero,
        "g_b": g_b,
        "code_a": code_a,
        "admin_a": admin_a,
        "ay_prev": ay_prev,
        "ay_curr": ay_curr,
        "cashier_1_id": cashiers[0][0],
        "cashier_2_id": cashiers[1][0],
        "inv": {
            "s1_prev": invs[0][0],
            "s1_curr_partial": invs[1][0],
            "s1_paid": invs[2][0],
            "s1_draft": invs[3][0],
            "s1_void": invs[4][0],
            "s2_curr_1": invs[5][0],
            "s2_curr_2": invs[6][0],
            "s3_curr": invs[7][0],
            "s4_grad_prev": invs[8][0],
            "s5_tc_prev": invs[9][0],
            "s6_unrel_curr": invs[10][0],
            "z1_paid": invs[11][0],
            "z2_draft": invs[12][0],
            "s_b_curr": invs[13][0],
        },
    }
    app.extensions["db"].close_all()


def test_family_01_two_siblings_three_siblings_and_multi_guardian_separation(step9d2_env):
    """Covers scenarios 1, 2, 3, 4, 5, 6, 7, 10, 27, 29, 30."""
    c = step9d2_env["client"]
    db = step9d2_env["app"].extensions["db"]
    snap_before = _snapshot_db_state(db, step9d2_env["sch_a"])

    # 1 & 3 & 6 & 7: s1 has active g_two (s1, s2; s6 soft-ended excluded!), active g_multi_mother (s1, s6_unrel), and inactive g_inactive (excluded!)
    resp_s1 = c.get(f"/api/erp/payments/students/{step9d2_env['s1']}/family", headers=_h(step9d2_env["tokens"]["admin_a"]))
    assert resp_s1.status_code == 200
    d1 = resp_s1.get_json()["data"]
    assert d1["individual_payment_eligible"] is True
    assert d1["has_eligible_family_payment"] is True
    assert d1["guardian_group_count"] == 2
    groups_by_id = {g["guardian"]["guardian_id"]: g for g in d1["guardian_groups"]}
    assert step9d2_env["g_inactive"] not in groups_by_id

    # g_two keeps s1 + s2 only (soft-ended s6_unrel excluded, no merge with g_multi_mother)
    gt = groups_by_id[step9d2_env["g_two"]]
    assert gt["family_payment_eligible"] is True
    assert gt["eligible_student_count"] == 2
    assert gt["sibling_count"] == 1
    assert [m["student_id"] for m in gt["linked_students"]] == [step9d2_env["s1"], step9d2_env["s2"]]

    # g_multi_mother keeps its separate group [s1, s6_unrel]
    gm = groups_by_id[step9d2_env["g_multi_mother"]]
    assert gm["eligible_student_count"] == 2
    assert {m["student_id"] for m in gm["linked_students"]} == {step9d2_env["s1"], step9d2_env["s6_unrel"]}

    # 27: Sensitive info exclusion (no mobile, email, occupation, address, PHI, PEN/APAAR, or other cashier receipts)
    dump_text = json.dumps(d1)
    for forbidden in (
        "9800011111", "secret.rajesh", "EngineerPrivate", "Private Street", "Confidential Dust",
        "10000000001", "200000000001", "SECRET-C2-UTR", "RCP-000999",
    ):
        assert forbidden not in dump_text

    # 2: Three siblings under g_three (s3 ACTIVE, s4 PASSED_OUT, s5 TC_ISSUED)
    resp_s3 = c.get(f"/api/erp/payments/students/{step9d2_env['s3']}/family", headers=_h(step9d2_env["tokens"]["cashier_1"]))
    assert resp_s3.status_code == 200
    d3 = resp_s3.get_json()["data"]
    assert d3["guardian_group_count"] == 1
    g3 = d3["guardian_groups"][0]
    assert g3["eligible_student_count"] == 3
    assert g3["sibling_count"] == 2
    status_map = {m["student_id"]: m for m in g3["linked_students"]}
    assert status_map[step9d2_env["s3"]]["student_status"] == "ACTIVE"
    assert status_map[step9d2_env["s4_grad"]]["student_status"] == "PASSED_OUT"
    assert status_map[step9d2_env["s4_grad"]]["current_enrollment"] is None
    assert status_map[step9d2_env["s5_tc"]]["student_status"] == "TC_ISSUED"
    assert status_map[step9d2_env["s5_tc"]]["advance_collection_eligible"] is False

    # 4 & 5: Unrelated student s6_unrel with identical surname "Sharma" and guardian mobile "9800011111" is NOT linked to g_two / s2
    resp_s6 = c.get(f"/api/erp/payments/students/{step9d2_env['s6_unrel']}/family", headers=_h(step9d2_env["tokens"]["admin_a"]))
    assert resp_s6.status_code == 200
    d6 = resp_s6.get_json()["data"]
    s6_group_gids = {g["guardian"]["guardian_id"] for g in d6["guardian_groups"]}
    assert step9d2_env["g_two"] not in s6_group_gids
    g_phone_group = [g for g in d6["guardian_groups"] if g["guardian"]["guardian_id"] == step9d2_env["g_unrel_same_phone"]][0]
    assert g_phone_group["eligible_student_count"] == 1
    assert g_phone_group["family_payment_eligible"] is False

    # 10: Solo student with no sibling remains eligible for individual payment
    resp_solo = c.get(f"/api/erp/payments/students/{step9d2_env['s_solo']}/family", headers=_h(step9d2_env["tokens"]["admin_a"]))
    assert resp_solo.status_code == 200
    dsolo = resp_solo.get_json()["data"]
    assert dsolo["individual_payment_eligible"] is True
    assert dsolo["has_eligible_family_payment"] is False
    assert dsolo["guardian_groups"][0]["eligible_student_count"] == 1

    # 30: Zero DB mutation
    assert _snapshot_db_state(db, step9d2_env["sch_a"]) == snap_before


def test_family_02_outstanding_aggregates_former_students_and_pagination(step9d2_env):
    """Covers scenarios 6, 7, 11, 12, 13, 14, 15, 16, 17, 18, 25, 26, 27, 29, 30."""
    c = step9d2_env["client"]
    db = step9d2_env["app"].extensions["db"]
    snap_before = _snapshot_db_state(db, step9d2_env["sch_a"])

    # g_two full family outstanding:
    # s1: prev 400.00 + curr PARTIAL 550.25 = 950.25 (excludes PAID/DRAFT/VOID)
    # s2: curr 300.50 + 200.00 = 500.50
    # Combined = 1450.75 (curr = 1050.75, prev = 400.00, 4 invoices; soft-ended s6_unrel excluded!)
    r_full = c.get(f"/api/erp/payments/guardians/{step9d2_env['g_two']}/outstanding", headers=_h(step9d2_env["tokens"]["cashier_1"]))
    assert r_full.status_code == 200
    df = r_full.get_json()["data"]
    assert df["family_total_outstanding"] == "1450.75"
    def classification_summary(invoices):
        totals = {key: Decimal('0.00') for key in ('PREVIOUS_DUES', 'CURRENT_MONTH', 'UPCOMING', 'UNKNOWN')}
        for invoice in invoices:
            totals[invoice['period_bucket']] += Decimal(invoice['remaining_amount'])
        return {
            'previous_dues_outstanding': f"{totals['PREVIOUS_DUES']:.2f}",
            'current_month_outstanding': f"{totals['CURRENT_MONTH']:.2f}",
            'total_payable_outstanding': f"{totals['PREVIOUS_DUES'] + totals['CURRENT_MONTH']:.2f}",
            'upcoming_outstanding': f"{totals['UPCOMING']:.2f}",
            'unclassified_outstanding': f"{totals['UNKNOWN']:.2f}",
            'classification_complete': totals['UNKNOWN'] == 0,
        }
    assert df["family_summary"] == {
        "is_complete_family_total": True,
        "eligible_student_count": 2,
        "total_collectible_invoice_count": 4,
        "total_outstanding": "1450.75",
        "current_session_outstanding": "1050.75",
        "previous_session_outstanding": "400.00",
        **classification_summary([inv for student in df['students'] for inv in student['invoices']]),
    }
    assert len(df["students"]) == 2
    stu_by_id = {s["student_id"]: s for s in df["students"]}
    assert stu_by_id[step9d2_env["s1"]]["summary"] == {
        "collectible_invoice_count": 2,
        "total_outstanding": "950.25",
        "current_session_outstanding": "550.25",
        "previous_session_outstanding": "400.00",
        **classification_summary(stu_by_id[step9d2_env['s1']]['invoices']),
    }
    assert stu_by_id[step9d2_env["s2"]]["summary"]["total_outstanding"] == "500.50"
    returned_inv_nos = {inv["invoice_no"] for s in df["students"] for inv in s["invoices"]}
    assert len(returned_inv_nos) == 4
    for excluded_suffix in ("-INV-000003", "-INV-000004", "-INV-000005", "-INV-000011"):
        assert all(not no.endswith(excluded_suffix) for no in returned_inv_nos)

    # 25 & 26: Paginating students (?limit=1&offset=1) + invoices (?invoice_limit=1&invoice_offset=0)
    # Complete family_summary MUST stay 1450.75 / 4 invoices even when page_summary holds 1 student / 1 invoice!
    r_page = c.get(
        f"/api/erp/payments/guardians/{step9d2_env['g_two']}/outstanding?limit=1&offset=0&invoice_limit=1&invoice_offset=0",
        headers=_h(step9d2_env["tokens"]["admin_a"]),
    )
    assert r_page.status_code == 200
    dp = r_page.get_json()["data"]
    assert dp["family_summary"]["total_outstanding"] == "1450.75"
    assert dp["family_summary"]["eligible_student_count"] == 2
    assert dp["page_summary"] == {
        "is_complete_family_total": False,
        "returned_student_count": 1,
        "page_students_collectible_invoice_count": 2,
        "page_students_total_outstanding": "950.25",
        "returned_invoice_count": 1,
        "returned_invoices_outstanding": "400.00",
    }
    assert dp["pagination"] == {"limit": 1, "offset": 0, "total_count": 2, "returned_count": 1, "has_more": True}
    assert dp["students"][0]["invoices"][0]["academic_year_code"] == "2025-26"
    assert dp["students"][0]["invoice_pagination"]["has_more"] is True
    assert dp["invoice_pagination_config"]["any_student_has_more_invoices"] is True

    # Page 2 student offset=1 returns s2 deterministically
    r_p2 = c.get(
        f"/api/erp/payments/guardians/{step9d2_env['g_two']}/outstanding?limit=1&offset=1",
        headers=_h(step9d2_env["tokens"]["admin_a"]),
    )
    assert r_p2.status_code == 200
    assert r_p2.get_json()["data"]["students"][0]["student_id"] == step9d2_env["s2"]
    assert r_p2.get_json()["data"]["family_summary"]["total_outstanding"] == "1450.75"

    # 14, 15, 16: Former graduated (PASSED_OUT) + TC_ISSUED students with unpaid historical dues & NO fabricated enrollment
    r_g3 = c.get(f"/api/erp/payments/guardians/{step9d2_env['g_three']}/outstanding", headers=_h(step9d2_env["tokens"]["cashier_1"]))
    assert r_g3.status_code == 200
    d3 = r_g3.get_json()["data"]
    assert d3["family_summary"]["eligible_student_count"] == 3
    assert d3["family_summary"]["total_outstanding"] == "1200.25"
    assert d3["family_summary"]["current_session_outstanding"] == "700.00"
    assert d3["family_summary"]["previous_session_outstanding"] == "500.25"
    s3_map = {s["student_id"]: s for s in d3["students"]}
    assert s3_map[step9d2_env["s4_grad"]]["current_enrollment"] is None
    assert s3_map[step9d2_env["s4_grad"]]["summary"]["total_outstanding"] == "350.00"
    assert s3_map[step9d2_env["s5_tc"]]["current_enrollment"] is None
    assert s3_map[step9d2_env["s5_tc"]]["summary"]["total_outstanding"] == "150.25"

    # 6: Inactive guardian rejected 404
    r_inact = c.get(f"/api/erp/payments/guardians/{step9d2_env['g_inactive']}/outstanding", headers=_h(step9d2_env["tokens"]["admin_a"]))
    assert r_inact.status_code == 404
    assert r_inact.get_json()["error"]["code"] == "GUARDIAN_INACTIVE"

    # 18: Zero outstanding family
    r_zero = c.get(f"/api/erp/payments/guardians/{step9d2_env['g_zero']}/outstanding", headers=_h(step9d2_env["tokens"]["cashier_1"]))
    assert r_zero.status_code == 200
    dz = r_zero.get_json()["data"]
    assert dz["family_summary"]["total_outstanding"] == "0.00"
    assert dz["family_summary"]["total_collectible_invoice_count"] == 0
    assert len(dz["students"]) == 2
    assert "RCP-000999" not in json.dumps(dz)
    assert "SECRET-C2-UTR" not in json.dumps(dz)

    assert _snapshot_db_state(db, step9d2_env["sch_a"]) == snap_before


def test_family_03_rbac_cross_school_subscriptions_and_sqli(step9d2_env):
    """Covers scenarios 8, 9, 19, 20, 21, 22, 23, 24, 28, 30."""
    c = step9d2_env["client"]
    t = step9d2_env["tokens"]
    db = step9d2_env["app"].extensions["db"]
    snap_before = _snapshot_db_state(db, step9d2_env["sch_a"])

    fam_url = f"/api/erp/payments/students/{step9d2_env['s1']}/family"
    out_url = f"/api/erp/payments/guardians/{step9d2_env['g_two']}/outstanding"

    # 19 & 20: Admin + Cashier succeed
    for role_tok in ("admin_a", "cashier_1", "cashier_2"):
        assert c.get(fam_url, headers=_h(t[role_tok])).status_code == 200
        assert c.get(out_url, headers=_h(t[role_tok])).status_code == 200

    # 21: Unauthorized roles denied 403
    for bad_tok in ("teacher_a", "qr_staff_a", "qr_op_a", "super_admin"):
        assert c.get(fam_url, headers=_h(t[bad_tok])).status_code == 403
        assert c.get(out_url, headers=_h(t[bad_tok])).status_code == 403

    # 8 & 9: Cross-school student and guardian rejected 404 safely
    assert c.get(f"/api/erp/payments/students/{step9d2_env['s_b']}/family", headers=_h(t["admin_a"])).status_code == 404
    assert c.get(f"/api/erp/payments/guardians/{step9d2_env['g_b']}/outstanding", headers=_h(t["admin_a"])).status_code == 404
    assert c.get(fam_url, headers=_h(t["admin_b"])).status_code == 404
    assert c.get(out_url, headers=_h(t["admin_b"])).status_code == 404

    # 28: SQL injection strings cleanly rejected with 400
    assert c.get("/api/erp/payments/students/' OR 1=1--/family", headers=_h(t["admin_a"])).status_code == 400
    assert c.get("/api/erp/payments/guardians/not-a-uuid' OR 1=1/outstanding", headers=_h(t["admin_a"])).status_code == 400
    assert c.get(f"{out_url}?invoice_limit=1;DROP TABLE payments", headers=_h(t["admin_a"])).status_code == 400

    # 22 & 23: Module disabled -> 403; Subscription GRACE_READ_ONLY -> 200; EXPIRED/LOCKED -> 403; restore ACTIVE
    try:
        assert c.put(
            f"/api/erp/platform/schools/{step9d2_env['sch_a']}/modules/PAYMENTS",
            headers=_h(t["super_admin"]),
            json={"is_enabled": False},
        ).status_code == 200
        assert c.get(fam_url, headers=_h(t["admin_a"])).status_code == 403
        assert c.get(out_url, headers=_h(t["cashier_1"])).status_code == 403

        assert c.put(
            f"/api/erp/platform/schools/{step9d2_env['sch_a']}/modules/PAYMENTS",
            headers=_h(t["super_admin"]),
            json={"is_enabled": True},
        ).status_code == 200

        now_dt = datetime.now(timezone.utc)
        for gp, expected_code in (("READ_ONLY", 200), ("BLOCK_BILLING", 200), ("LOCKED", 403)):
            with db.transaction() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE school_subscriptions SET status = 'GRACE', grace_policy = %s, ends_at = %s, grace_ends_at = %s WHERE id = %s;",
                        (gp, now_dt - timedelta(hours=1), now_dt + timedelta(days=2), step9d2_env["sub_id_a"]),
                    )
            assert c.get(fam_url, headers=_h(t["cashier_1"])).status_code == expected_code
            assert c.get(out_url, headers=_h(t["admin_a"])).status_code == expected_code

        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE school_subscriptions SET status = 'EXPIRED', grace_ends_at = NULL WHERE id = %s;",
                    (step9d2_env["sub_id_a"],),
                )
        r_exp_adm = c.get(fam_url, headers=_h(t["admin_a"]))
        assert r_exp_adm.status_code == 403 and r_exp_adm.get_json()["error"]["code"] == "SUBSCRIPTION_INACTIVE"
        r_exp_csh = c.get(out_url, headers=_h(t["cashier_1"]))
        assert r_exp_csh.status_code == 403 and r_exp_csh.get_json()["error"]["code"] == "SUBSCRIPTION_INACTIVE"
    finally:
        future_end = datetime.now(timezone.utc) + timedelta(days=365)
        c.put(
            f"/api/erp/platform/schools/{step9d2_env['sch_a']}/modules/PAYMENTS",
            headers=_h(t["super_admin"]),
            json={"is_enabled": True},
        )
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE school_subscriptions SET status = 'ACTIVE', ends_at = %s, grace_ends_at = NULL WHERE id = %s;",
                    (future_end, step9d2_env["sub_id_a"]),
                )

    # 24: Inactive cashier actor rejected 401 (use cashier_2 so cashier_1 token version remains valid)
    tok_c2 = t["cashier_2"]
    try:
        assert c.post(
            f"/api/erp/school/cashiers/{step9d2_env['cashier_2_id']}/deactivate",
            headers=_h(t["admin_a"]),
            json={"reason": "Shift end check"},
        ).status_code == 200
        assert c.get(fam_url, headers=_h(tok_c2)).status_code == 401
        assert c.get(out_url, headers=_h(tok_c2)).status_code == 401
    finally:
        c.post(
            f"/api/erp/school/cashiers/{step9d2_env['cashier_2_id']}/activate",
            headers=_h(t["admin_a"]),
            json={},
        )

    assert _snapshot_db_state(db, step9d2_env["sch_a"]) == snap_before


# ===========================================================================
# Step 9D.3 — Combined Sibling Payment Preview Verification (31 Tests)
# ===========================================================================


def _fprev_post(client, tok: str, payload: dict):
    return client.post("/api/erp/payments/preview", headers=_h(tok), json=payload)


def test_fprev_01_two_student_family_preview(step9d2_env):
    env = step9d2_env
    r = _fprev_post(
        env["client"],
        env["tokens"]["cashier_1"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_two"],
            "payment_mode": "UPI",
            "instrument_ref": "UTR-9D3-0001",
            "payer_name": "Rajesh Sharma",
            "total_amount": "700.50",
            "allocations": [
                {"student_id": env["s1"], "invoice_id": env["inv"]["s1_prev"], "amount": "400.00"},
                {"student_id": env["s2"], "invoice_id": env["inv"]["s2_curr_1"], "amount": "300.50"},
            ],
        },
    )
    assert r.status_code == 200, r.get_json()
    d = r.get_json()["data"]
    assert d["is_family_payment"] is True
    assert d["selected_student_count"] == 2
    assert d["total_received_amount"] == "700.50"
    assert d["total_selected_allocation"] == "700.50"
    assert d["advance_amount"] == "0.00"
    assert d["guardian"]["guardian_id"] == env["g_two"]
    assert d["is_estimate"] is True and d["manual_confirmation"]["required"] is True


def test_fprev_02_three_student_family_preview(step9d2_env):
    env = step9d2_env
    r = _fprev_post(
        env["client"],
        env["tokens"]["admin_a"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_three"],
            "payment_mode": "CASH",
            "total_amount": "1200.25",
            "allocations": [
                {"student_id": env["s3"], "invoice_id": env["inv"]["s3_curr"], "amount": "700.00"},
                {"student_id": env["s4_grad"], "invoice_id": env["inv"]["s4_grad_prev"], "amount": "350.00"},
                {"student_id": env["s5_tc"], "invoice_id": env["inv"]["s5_tc_prev"], "amount": "150.25"},
            ],
        },
    )
    assert r.status_code == 200, r.get_json()
    d = r.get_json()["data"]
    assert d["selected_student_count"] == 3
    assert d["family_summary"]["outstanding_before"] == "1200.25"
    assert d["family_summary"]["projected_outstanding_after"] == "0.00"


def test_fprev_03_full_invoice_settlement(step9d2_env):
    env = step9d2_env
    r = _fprev_post(
        env["client"],
        env["tokens"]["cashier_1"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_two"],
            "payment_mode": "NEFT",
            "instrument_ref": "NEFT998811",
            "total_amount": "900.50",
            "allocations": [
                {"student_id": env["s1"], "invoice_id": env["inv"]["s1_prev"], "amount": "400.00"},
                {"student_id": env["s2"], "invoice_id": env["inv"]["s2_curr_1"], "amount": "300.50"},
                {"student_id": env["s2"], "invoice_id": env["inv"]["s2_curr_2"], "amount": "200.00"},
            ],
        },
    )
    assert r.status_code == 200
    allocs = r.get_json()["data"]["allocations"]
    assert all(a["projected_status_after"] == "PAID" and a["projected_remaining_after"] == "0.00" for a in allocs)


def test_fprev_04_partial_invoice_settlement(step9d2_env):
    env = step9d2_env
    r = _fprev_post(
        env["client"],
        env["tokens"]["cashier_1"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_two"],
            "payment_mode": "CASH",
            "total_amount": "350.25",
            "allocations": [
                {"student_id": env["s1"], "invoice_id": env["inv"]["s1_curr_partial"], "amount": "250.25"},
                {"student_id": env["s2"], "invoice_id": env["inv"]["s2_curr_1"], "amount": "100.00"},
            ],
        },
    )
    assert r.status_code == 200
    d = r.get_json()["data"]
    assert d["allocations"][0]["projected_status_after"] == "PARTIAL"
    assert d["allocations"][0]["projected_remaining_after"] == "300.00"
    assert d["allocations"][1]["projected_status_after"] == "PARTIAL"
    assert d["allocations"][1]["projected_remaining_after"] == "200.50"


def test_fprev_05_multiple_invoices_per_student(step9d2_env):
    env = step9d2_env
    r = _fprev_post(
        env["client"],
        env["tokens"]["admin_a"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_two"],
            "payment_mode": "CASH",
            "total_amount": "1450.75",
            "allocations": [
                {"student_id": env["s1"], "invoice_id": env["inv"]["s1_prev"], "amount": "400.00"},
                {"student_id": env["s1"], "invoice_id": env["inv"]["s1_curr_partial"], "amount": "550.25"},
                {"student_id": env["s2"], "invoice_id": env["inv"]["s2_curr_1"], "amount": "300.50"},
                {"student_id": env["s2"], "invoice_id": env["inv"]["s2_curr_2"], "amount": "200.00"},
            ],
        },
    )
    assert r.status_code == 200
    d = r.get_json()["data"]
    assert len(d["allocations"]) == 4
    by_s = {s["student_id"]: s for s in d["students"]}
    assert len(by_s[env["s1"]]["invoices"]) == 2
    assert len(by_s[env["s2"]]["invoices"]) == 2


def test_fprev_06_mixed_academic_sessions(step9d2_env):
    env = step9d2_env
    r = _fprev_post(
        env["client"],
        env["tokens"]["cashier_1"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_two"],
            "payment_mode": "CASH",
            "total_amount": "700.50",
            "allocations": [
                {"student_id": env["s1"], "invoice_id": env["inv"]["s1_prev"], "amount": "400.00"},
                {"student_id": env["s2"], "invoice_id": env["inv"]["s2_curr_1"], "amount": "300.50"},
            ],
        },
    )
    assert r.status_code == 200
    attr = r.get_json()["data"]["academic_session_attribution"]
    assert attr["academic_year_id"] is None
    assert attr["is_mixed_session"] is True
    assert len(attr["distinct_sessions"]) == 2


def test_fprev_07_correct_student_wise_totals(step9d2_env):
    env = step9d2_env
    r = _fprev_post(
        env["client"],
        env["tokens"]["cashier_1"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_two"],
            "payment_mode": "CASH",
            "total_amount": "500.00",
            "allocations": [
                {"student_id": env["s1"], "invoice_id": env["inv"]["s1_prev"], "amount": "300.00"},
                {"student_id": env["s2"], "invoice_id": env["inv"]["s2_curr_2"], "amount": "200.00"},
            ],
        },
    )
    assert r.status_code == 200
    by_s = {s["student_id"]: s for s in r.get_json()["data"]["students"]}
    assert by_s[env["s1"]]["outstanding_before"] == "950.25"
    assert by_s[env["s1"]]["allocated_total"] == "300.00"
    assert by_s[env["s1"]]["projected_outstanding_after"] == "650.25"
    assert by_s[env["s2"]]["outstanding_before"] == "500.50"
    assert by_s[env["s2"]]["allocated_total"] == "200.00"
    assert by_s[env["s2"]]["projected_outstanding_after"] == "300.50"


def test_fprev_08_correct_complete_family_totals_distinguished_from_selected(step9d2_env):
    """Under g_three (3 students, total 1200.25), selecting 2 students separates selected vs complete family totals."""
    env = step9d2_env
    r = _fprev_post(
        env["client"],
        env["tokens"]["admin_a"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_three"],
            "payment_mode": "CASH",
            "total_amount": "300.00",
            "allocations": [
                {"student_id": env["s3"], "invoice_id": env["inv"]["s3_curr"], "amount": "200.00"},
                {"student_id": env["s4_grad"], "invoice_id": env["inv"]["s4_grad_prev"], "amount": "100.00"},
            ],
        },
    )
    assert r.status_code == 200
    d = r.get_json()["data"]
    assert d["selected_summary"]["is_complete_family_total"] is False
    assert d["selected_summary"]["selected_student_count"] == 2
    assert d["selected_summary"]["outstanding_before"] == "1050.00"
    assert d["selected_summary"]["projected_outstanding_after"] == "750.00"
    assert d["family_summary"]["is_complete_family_total"] is True
    assert d["family_summary"]["eligible_student_count"] == 3
    assert d["family_summary"]["outstanding_before"] == "1200.25"
    assert d["family_summary"]["projected_outstanding_after"] == "900.25"


def test_fprev_09_former_student_historical_dues_no_fabricated_enrollment(step9d2_env):
    env = step9d2_env
    r = _fprev_post(
        env["client"],
        env["tokens"]["cashier_1"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_three"],
            "payment_mode": "IMPS",
            "instrument_ref": "IMPS-887766",
            "total_amount": "500.25",
            "allocations": [
                {"student_id": env["s4_grad"], "invoice_id": env["inv"]["s4_grad_prev"], "amount": "350.00"},
                {"student_id": env["s5_tc"], "invoice_id": env["inv"]["s5_tc_prev"], "amount": "150.25"},
            ],
        },
    )
    assert r.status_code == 200
    students = r.get_json()["data"]["students"]
    assert all(s["current_enrollment"] is None for s in students)
    assert {s["student_status"] for s in students} == {"PASSED_OUT", "TC_ISSUED"}


def test_fprev_10_inactive_guardian_rejection(step9d2_env):
    env = step9d2_env
    r = _fprev_post(
        env["client"],
        env["tokens"]["admin_a"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_inactive"],
            "payment_mode": "CASH",
            "total_amount": "700.50",
            "allocations": [
                {"student_id": env["s1"], "invoice_id": env["inv"]["s1_prev"], "amount": "400.00"},
                {"student_id": env["s2"], "invoice_id": env["inv"]["s2_curr_1"], "amount": "300.50"},
            ],
        },
    )
    assert r.status_code == 404 and r.get_json()["error"]["code"] == "GUARDIAN_INACTIVE"


def test_fprev_11_soft_ended_relationship_rejection(step9d2_env):
    env = step9d2_env
    r = _fprev_post(
        env["client"],
        env["tokens"]["admin_a"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_two"],
            "payment_mode": "CASH",
            "total_amount": "500.00",
            "allocations": [
                {"student_id": env["s1"], "invoice_id": env["inv"]["s1_prev"], "amount": "400.00"},
                {"student_id": env["s6_unrel"], "invoice_id": env["inv"]["s6_unrel_curr"], "amount": "100.00"},
            ],
        },
    )
    assert r.status_code == 400 and r.get_json()["error"]["code"] == "GUARDIAN_STUDENT_MISMATCH"


def test_fprev_12_unrelated_student_rejection(step9d2_env):
    env = step9d2_env
    r = _fprev_post(
        env["client"],
        env["tokens"]["cashier_1"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_two"],
            "payment_mode": "CASH",
            "total_amount": "500.00",
            "allocations": [
                {"student_id": env["s1"], "invoice_id": env["inv"]["s1_prev"], "amount": "400.00"},
                {"student_id": env["s3"], "invoice_id": env["inv"]["s3_curr"], "amount": "100.00"},
            ],
        },
    )
    assert r.status_code == 400 and r.get_json()["error"]["code"] == "GUARDIAN_STUDENT_MISMATCH"


def test_fprev_13_cross_school_guardian_rejection(step9d2_env):
    env = step9d2_env
    r = _fprev_post(
        env["client"],
        env["tokens"]["admin_a"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_b"],
            "payment_mode": "CASH",
            "total_amount": "700.50",
            "allocations": [
                {"student_id": env["s1"], "invoice_id": env["inv"]["s1_prev"], "amount": "400.00"},
                {"student_id": env["s2"], "invoice_id": env["inv"]["s2_curr_1"], "amount": "300.50"},
            ],
        },
    )
    assert r.status_code == 404 and r.get_json()["error"]["code"] == "GUARDIAN_NOT_FOUND"


def test_fprev_14_cross_school_student_rejection(step9d2_env):
    env = step9d2_env
    r = _fprev_post(
        env["client"],
        env["tokens"]["admin_a"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_two"],
            "payment_mode": "CASH",
            "total_amount": "500.00",
            "allocations": [
                {"student_id": env["s1"], "invoice_id": env["inv"]["s1_prev"], "amount": "400.00"},
                {"student_id": env["s_b"], "invoice_id": env["inv"]["s2_curr_1"], "amount": "100.00"},
            ],
        },
    )
    assert r.status_code == 404 and r.get_json()["error"]["code"] == "STUDENT_NOT_FOUND"


def test_fprev_15_cross_school_invoice_rejection(step9d2_env):
    env = step9d2_env
    r = _fprev_post(
        env["client"],
        env["tokens"]["admin_a"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_two"],
            "payment_mode": "CASH",
            "total_amount": "500.00",
            "allocations": [
                {"student_id": env["s1"], "invoice_id": env["inv"]["s1_prev"], "amount": "400.00"},
                {"student_id": env["s2"], "invoice_id": env["inv"]["s_b_curr"], "amount": "100.00"},
            ],
        },
    )
    assert r.status_code == 404 and r.get_json()["error"]["code"] == "INVOICE_NOT_FOUND"


def test_fprev_16_invoice_student_mismatch_rejection(step9d2_env):
    env = step9d2_env
    r = _fprev_post(
        env["client"],
        env["tokens"]["admin_a"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_two"],
            "payment_mode": "CASH",
            "total_amount": "500.00",
            "allocations": [
                {"student_id": env["s1"], "invoice_id": env["inv"]["s2_curr_1"], "amount": "300.00"},
                {"student_id": env["s2"], "invoice_id": env["inv"]["s2_curr_2"], "amount": "200.00"},
            ],
        },
    )
    assert r.status_code == 400 and r.get_json()["error"]["code"] == "INVOICE_STUDENT_MISMATCH"


def test_fprev_17_duplicate_invoice_rejection(step9d2_env):
    env = step9d2_env
    r = _fprev_post(
        env["client"],
        env["tokens"]["admin_a"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_two"],
            "payment_mode": "CASH",
            "total_amount": "400.00",
            "allocations": [
                {"student_id": env["s1"], "invoice_id": env["inv"]["s1_prev"], "amount": "150.00"},
                {"student_id": env["s2"], "invoice_id": env["inv"]["s2_curr_2"], "amount": "150.00"},
                {"student_id": env["s1"], "invoice_id": env["inv"]["s1_prev"], "amount": "100.00"},
            ],
        },
    )
    assert r.status_code == 400 and r.get_json()["error"]["code"] == "DUPLICATE_INVOICE_ID"


def test_fprev_18_overpayment_rejection(step9d2_env):
    env = step9d2_env
    r = _fprev_post(
        env["client"],
        env["tokens"]["admin_a"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_two"],
            "payment_mode": "CASH",
            "total_amount": "601.00",
            "allocations": [
                {"student_id": env["s1"], "invoice_id": env["inv"]["s1_prev"], "amount": "401.00"},
                {"student_id": env["s2"], "invoice_id": env["inv"]["s2_curr_2"], "amount": "200.00"},
            ],
        },
    )
    assert r.status_code == 400 and r.get_json()["error"]["code"] == "ALLOCATION_EXCEEDS_BALANCE"


def test_fprev_19_total_allocation_mismatch_rejection(step9d2_env):
    env = step9d2_env
    r = _fprev_post(
        env["client"],
        env["tokens"]["admin_a"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_two"],
            "payment_mode": "CASH",
            "total_amount": "650.00",
            "allocations": [
                {"student_id": env["s1"], "invoice_id": env["inv"]["s1_prev"], "amount": "400.00"},
                {"student_id": env["s2"], "invoice_id": env["inv"]["s2_curr_2"], "amount": "200.00"},
            ],
        },
    )
    assert r.status_code == 400 and r.get_json()["error"]["code"] == "ALLOCATION_TOTAL_MISMATCH"


def test_fprev_20_invalid_decimal_precision_rejection(step9d2_env):
    env = step9d2_env
    for bad_amt, exp_code in (("100.123", "INVALID_MONETARY_PRECISION"), (100.5, "INVALID_MONETARY_AMOUNT")):
        r = _fprev_post(
            env["client"],
            env["tokens"]["admin_a"],
            {
                "is_family_payment": True,
                "payer_guardian_id": env["g_two"],
                "payment_mode": "CASH",
                "total_amount": "300.00",
                "allocations": [
                    {"student_id": env["s1"], "invoice_id": env["inv"]["s1_prev"], "amount": bad_amt},
                    {"student_id": env["s2"], "invoice_id": env["inv"]["s2_curr_2"], "amount": "100.00"},
                ],
            },
        )
        assert r.status_code == 400 and r.get_json()["error"]["code"] == exp_code


def test_fprev_21_invalid_or_unsupported_payment_mode_rejection(step9d2_env):
    env = step9d2_env
    for bad_mode, exp_code in (
        ("ONLINE_GATEWAY", "ONLINE_GATEWAY_PROHIBITED"),
        ("CHEQUE", "PAYMENT_MODE_UNAVAILABLE"),
        ("BITCOIN", "INVALID_PAYMENT_MODE"),
    ):
        r = _fprev_post(
            env["client"],
            env["tokens"]["admin_a"],
            {
                "is_family_payment": True,
                "payer_guardian_id": env["g_two"],
                "payment_mode": bad_mode,
                "total_amount": "300.00",
                "allocations": [
                    {"student_id": env["s1"], "invoice_id": env["inv"]["s1_prev"], "amount": "150.00"},
                    {"student_id": env["s2"], "invoice_id": env["inv"]["s2_curr_2"], "amount": "150.00"},
                ],
            },
        )
        assert r.status_code == 400 and r.get_json()["error"]["code"] == exp_code


def test_fprev_22_advance_amount_missing_recipient_and_mismatch_rejected(step9d2_env):
    env = step9d2_env
    # Step 9D.5 enabled advance collection; explicit advance_student_id and exact total split are still enforced.
    r = _fprev_post(
        env["client"],
        env["tokens"]["cashier_1"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_two"],
            "payment_mode": "CASH",
            "total_amount": "300.00",
            "advance_amount": "50.00",
            "allocations": [
                {"student_id": env["s1"], "invoice_id": env["inv"]["s1_prev"], "amount": "150.00"},
                {"student_id": env["s2"], "invoice_id": env["inv"]["s2_curr_2"], "amount": "150.00"},
            ],
        },
    )
    assert r.status_code == 400 and r.get_json()["error"]["code"] == "MISSING_ADVANCE_STUDENT"


def test_fprev_23_unauthorized_role_rejection(step9d2_env):
    env = step9d2_env
    payload = {
        "is_family_payment": True,
        "payer_guardian_id": env["g_two"],
        "payment_mode": "CASH",
        "total_amount": "300.00",
        "allocations": [
            {"student_id": env["s1"], "invoice_id": env["inv"]["s1_prev"], "amount": "150.00"},
            {"student_id": env["s2"], "invoice_id": env["inv"]["s2_curr_2"], "amount": "150.00"},
        ],
    }
    for bad_role in ("teacher_a", "qr_staff_a", "qr_op_a", "super_admin"):
        assert _fprev_post(env["client"], env["tokens"][bad_role], payload).status_code == 403


def test_fprev_24_disabled_payments_module_rejection(step9d2_env):
    env = step9d2_env
    c = env["client"]
    sa = env["tokens"]["super_admin"]
    payload = {
        "is_family_payment": True,
        "payer_guardian_id": env["g_two"],
        "payment_mode": "CASH",
        "total_amount": "300.00",
        "allocations": [
            {"student_id": env["s1"], "invoice_id": env["inv"]["s1_prev"], "amount": "150.00"},
            {"student_id": env["s2"], "invoice_id": env["inv"]["s2_curr_2"], "amount": "150.00"},
        ],
    }
    try:
        assert c.put(
            f"/api/erp/platform/schools/{env['sch_a']}/modules/PAYMENTS",
            headers=_h(sa),
            json={"is_enabled": False},
        ).status_code == 200
        r = _fprev_post(c, env["tokens"]["admin_a"], payload)
        assert r.status_code == 403 and r.get_json()["error"]["code"] == "MODULE_DISABLED"
    finally:
        c.put(
            f"/api/erp/platform/schools/{env['sch_a']}/modules/PAYMENTS",
            headers=_h(sa),
            json={"is_enabled": True},
        )


def test_fprev_25_subscription_write_restrictions(step9d2_env):
    env = step9d2_env
    c = env["client"]
    db = env["app"].extensions["db"]
    payload = {
        "is_family_payment": True,
        "payer_guardian_id": env["g_two"],
        "payment_mode": "CASH",
        "total_amount": "300.00",
        "allocations": [
            {"student_id": env["s1"], "invoice_id": env["inv"]["s1_prev"], "amount": "150.00"},
            {"student_id": env["s2"], "invoice_id": env["inv"]["s2_curr_2"], "amount": "150.00"},
        ],
    }
    now_dt = datetime.now(timezone.utc)
    try:
        for gp, exp_code in (
            ("READ_ONLY", "SUBSCRIPTION_GRACE_READ_ONLY"),
            ("BLOCK_BILLING", "SUBSCRIPTION_GRACE_BILLING_BLOCKED"),
            ("LOCKED", "SUBSCRIPTION_INACTIVE"),
        ):
            with db.transaction() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE school_subscriptions SET status = 'GRACE', grace_policy = %s, ends_at = %s, grace_ends_at = %s WHERE id = %s;",
                        (gp, now_dt - timedelta(hours=1), now_dt + timedelta(days=2), env["sub_id_a"]),
                    )
            r = _fprev_post(c, env["tokens"]["cashier_1"], payload)
            assert r.status_code == 403 and r.get_json()["error"]["code"] == exp_code
    finally:
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE school_subscriptions SET status = 'ACTIVE', grace_policy = 'READ_ONLY', ends_at = %s, grace_ends_at = NULL WHERE id = %s;",
                    (now_dt + timedelta(days=365), env["sub_id_a"]),
                )


def test_fprev_26_actor_and_school_preview_binding(step9d2_env):
    env = step9d2_env
    r = _fprev_post(
        env["client"],
        env["tokens"]["cashier_1"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_two"],
            "payment_mode": "CASH",
            "total_amount": "300.00",
            "allocations": [
                {"student_id": env["s1"], "invoice_id": env["inv"]["s1_prev"], "amount": "150.00"},
                {"student_id": env["s2"], "invoice_id": env["inv"]["s2_curr_2"], "amount": "150.00"},
            ],
        },
    )
    assert r.status_code == 200
    pid = r.get_json()["data"]["preview_id"]
    with env["app"].extensions["db"].connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT school_id::text, created_by::text, created_by_role, payer_guardian_id::text,
                       primary_student_id, is_family_payment, status
                FROM payment_preview_batches
                WHERE id = %s;
                """,
                (pid,),
            )
            row = cur.fetchone()
    assert row == (env["sch_a"], env["cashier_1_id"], "CASHIER", env["g_two"], None, True, "PREVIEWED")


def test_fprev_27_deterministic_fingerprint_and_hash(step9d2_env):
    env = step9d2_env
    payload = {
        "is_family_payment": True,
        "payer_guardian_id": env["g_two"],
        "payment_mode": "UPI",
        "instrument_ref": "UTR-DET-1234",
        "total_amount": "300.00",
        "allocations": [
            {"student_id": env["s1"], "invoice_id": env["inv"]["s1_prev"], "amount": "150.00"},
            {"student_id": env["s2"], "invoice_id": env["inv"]["s2_curr_2"], "amount": "150.00"},
        ],
    }
    r1 = _fprev_post(env["client"], env["tokens"]["admin_a"], payload)
    r2 = _fprev_post(env["client"], env["tokens"]["admin_a"], payload)
    assert r1.status_code == 200 and r2.status_code == 200
    d1, d2 = r1.get_json()["data"], r2.get_json()["data"]
    assert d1["state_fingerprint"] == d2["state_fingerprint"]
    assert d1["preview_hash"] == d2["preview_hash"]

    db = env["app"].extensions["db"]
    try:
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE student_guardians SET relationship = 'GUARDIAN' WHERE school_id = %s AND guardian_id = %s AND student_id = %s;",
                    (env["sch_a"], env["g_two"], env["s2"]),
                )
        r3 = _fprev_post(env["client"], env["tokens"]["admin_a"], payload)
        assert r3.status_code == 200
        d3 = r3.get_json()["data"]
        assert d3["state_fingerprint"] != d1["state_fingerprint"]
        assert d3["preview_hash"] != d1["preview_hash"]
    finally:
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE student_guardians SET relationship = 'FATHER' WHERE school_id = %s AND guardian_id = %s AND student_id = %s;",
                    (env["sch_a"], env["g_two"], env["s2"]),
                )


def test_fprev_28_sensitive_data_exclusion(step9d2_env):
    env = step9d2_env
    r_bad = _fprev_post(
        env["client"],
        env["tokens"]["cashier_1"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_two"],
            "payment_mode": "CARD",
            "instrument_ref": "4111222233334444",
            "total_amount": "300.00",
            "allocations": [
                {"student_id": env["s1"], "invoice_id": env["inv"]["s1_prev"], "amount": "150.00"},
                {"student_id": env["s2"], "invoice_id": env["inv"]["s2_curr_2"], "amount": "150.00"},
            ],
        },
    )
    assert r_bad.status_code == 400 and r_bad.get_json()["error"]["code"] == "SENSITIVE_PAYMENT_DATA_REJECTED"

    r_ok = _fprev_post(
        env["client"],
        env["tokens"]["cashier_1"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_two"],
            "payment_mode": "CASH",
            "total_amount": "300.00",
            "allocations": [
                {"student_id": env["s1"], "invoice_id": env["inv"]["s1_prev"], "amount": "150.00"},
                {"student_id": env["s2"], "invoice_id": env["inv"]["s2_curr_2"], "amount": "150.00"},
            ],
        },
    )
    assert r_ok.status_code == 200
    dumped = json.dumps(r_ok.get_json()["data"])
    for secret in ("9800011111", "secret.rajesh", "EngineerPrivate", "Confidential Dust", "10000000001", "200000000001", "SECRET-C2-UTR", "RCP-000999"):
        assert secret not in dumped


def test_fprev_29_zero_financial_mutations(step9d2_env):
    env = step9d2_env
    db = env["app"].extensions["db"]
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM payment_idempotency_keys WHERE school_id = %s;", (env["sch_a"],))
            idem_before = cur.fetchone()[0]
    snap_before = _snapshot_db_state(db, env["sch_a"])

    r = _fprev_post(
        env["client"],
        env["tokens"]["cashier_1"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_two"],
            "payment_mode": "CASH",
            "total_amount": "300.00",
            "allocations": [
                {"student_id": env["s1"], "invoice_id": env["inv"]["s1_prev"], "amount": "150.00"},
                {"student_id": env["s2"], "invoice_id": env["inv"]["s2_curr_2"], "amount": "150.00"},
            ],
        },
    )
    assert r.status_code == 200

    snap_after = _snapshot_db_state(db, env["sch_a"])
    assert snap_after[:5] == snap_before[:5]
    assert snap_after[6:] == snap_before[6:]
    assert snap_after[5] == snap_before[5] + 1
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM payment_idempotency_keys WHERE school_id = %s;", (env["sch_a"],))
            assert cur.fetchone()[0] == idem_before


def test_fprev_30_unconfirmed_family_preview_rejected_without_side_effects(step9d2_env):
    env = step9d2_env
    db = env["app"].extensions["db"]
    r_p = _fprev_post(
        env["client"],
        env["tokens"]["cashier_1"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_two"],
            "payment_mode": "CASH",
            "total_amount": "300.00",
            "allocations": [
                {"student_id": env["s1"], "invoice_id": env["inv"]["s1_prev"], "amount": "150.00"},
                {"student_id": env["s2"], "invoice_id": env["inv"]["s2_curr_2"], "amount": "150.00"},
            ],
        },
    )
    assert r_p.status_code == 200
    p_data = r_p.get_json()["data"]

    snap_before = _snapshot_db_state(db, env["sch_a"])
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM payment_idempotency_keys WHERE school_id = %s;", (env["sch_a"],))
            idem_before = cur.fetchone()[0]

    r_conf = env["client"].post(
        "/api/erp/payments",
        headers=_h(env["tokens"]["cashier_1"]),
        json={
            "preview_id": p_data["preview_id"],
            "preview_hash": p_data["preview_hash"],
            "idempotency_key": f"fam-unconf-{uuid.uuid4().hex}",
            "confirmed_received": False,
        },
    )
    assert r_conf.status_code == 400
    assert r_conf.get_json()["error"]["code"] == "CONFIRMATION_REQUIRED"

    assert _snapshot_db_state(db, env["sch_a"]) == snap_before
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM payment_idempotency_keys WHERE school_id = %s;", (env["sch_a"],))
            assert cur.fetchone()[0] == idem_before
            cur.execute("SELECT status FROM payment_preview_batches WHERE id = %s;", (p_data["preview_id"],))
            assert cur.fetchone()[0] == "PREVIEWED"


def test_fprev_31_existing_single_student_preview_and_confirmation_compatible(step9d2_env):
    env = step9d2_env
    inv_solo = str(uuid.uuid4())
    with env["app"].extensions["db"].transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO fee_invoices (
                    id, school_id, invoice_no, student_id, academic_year_id, enrollment_id,
                    billing_period, issue_date, due_date, subtotal_amount, discount_amount,
                    fine_amount, total_amount, paid_amount, adjusted_amount, status, created_by
                ) VALUES (
                    %s, %s, %s, %s, %s, NULL,
                    '2026-10', '2026-10-01', '2099-10-15', 250.00, 0.00,
                    0.00, 250.00, 0.00, 0.00, 'ISSUED', %s
                );
                """,
                (inv_solo, env["sch_a"], f"{env['code_a']}-INV-SOLO99", env["s_solo"], env["ay_curr"], env["admin_a"]),
            )

    r_prev = _fprev_post(
        env["client"],
        env["tokens"]["cashier_1"],
        {
            "student_id": env["s_solo"],
            "payment_mode": "CASH",
            "total_amount": "250.00",
            "allocations": [{"invoice_id": inv_solo, "amount": "250.00"}],
        },
    )
    assert r_prev.status_code == 200, r_prev.get_json()
    pd = r_prev.get_json()["data"]

    r_col = env["client"].post(
        "/api/erp/payments",
        headers=_h(env["tokens"]["cashier_1"]),
        json={
            "preview_id": pd["preview_id"],
            "preview_hash": pd["preview_hash"],
            "idempotency_key": f"solo-compat-{uuid.uuid4().hex}",
            "confirmed_received": True,
        },
    )
    assert r_col.status_code == 201, r_col.get_json()
    cd = r_col.get_json()["data"]
    assert cd["status"] == "COMPLETED"
    assert cd["total_received_amount"] == "250.00"
    assert cd["receipt_no"].startswith(f"{env['code_a']}-RCP-")
