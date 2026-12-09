"""Step 9D.4 Verification Suite — Atomic Combined Sibling Payment Confirmation (37 Tests)."""

from __future__ import annotations

import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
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


def _snapshot_9d4(db: DatabaseManager, school_id: str) -> tuple:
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
                    (SELECT COUNT(*) FROM payment_idempotency_keys WHERE school_id = %s),
                    (SELECT COUNT(*) FROM student_advance_credits WHERE school_id = %s),
                    (SELECT COUNT(*) FROM advance_credit_applications WHERE school_id = %s),
                    (SELECT COALESCE(SUM(paid_amount), 0.00) FROM fee_invoices WHERE school_id = %s),
                    (SELECT COALESCE(SUM(adjusted_amount), 0.00) FROM fee_invoices WHERE school_id = %s),
                    (SELECT COALESCE(MAX(last_serial), 0) FROM id_counters WHERE school_id = %s AND entity_type = 'PAYMENT'),
                    (SELECT COALESCE(MAX(last_serial), 0) FROM id_counters WHERE school_id = %s AND entity_type = 'RECEIPT'),
                    (SELECT COUNT(*) FROM erp_audit_logs WHERE school_id = %s AND action IN ('PAYMENT_COLLECTED', 'RECEIPT_ISSUED'));
                """,
                tuple([school_id] * 13),
            )
            return cur.fetchone()


def _mk_inv(
    env: dict,
    *,
    student_id: str,
    academic_year_id: str,
    amount: Decimal,
    paid: Decimal = Decimal("0.00"),
    adjusted: Decimal = Decimal("0.00"),
    status: str = "ISSUED",
    enrollment_id: str | None = None,
    billing_period: str = "2026-10",
    due_date: str = "2099-10-15",
) -> str:
    inv_id = str(uuid.uuid4())
    inv_no = f"{env['code_a']}-INV-{uuid.uuid4().hex[:8].upper()}"
    db: DatabaseManager = env["app"].extensions["db"]
    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO fee_invoices (
                    id, school_id, invoice_no, student_id, academic_year_id, enrollment_id,
                    billing_period, issue_date, due_date, subtotal_amount, discount_amount,
                    fine_amount, total_amount, paid_amount, adjusted_amount, status, created_by
                ) VALUES (
                    %s, %s, %s, %s, %s, %s,
                    %s, '2026-10-01', %s, %s, 0.00,
                    0.00, %s, %s, %s, %s, %s
                );
                INSERT INTO student_fee_ledger (
                    school_id, student_id, academic_year_id, entry_type, direction,
                    amount, balance_after, reference_type, reference_id, reference_code,
                    description, posted_by
                )
                SELECT %s, %s, %s, 'INVOICE_CHARGE', 'DEBIT',
                       %s,
                       COALESCE((
                           SELECT balance_after FROM student_fee_ledger
                           WHERE school_id = %s AND student_id = %s
                           ORDER BY posted_at DESC, created_at DESC, id DESC LIMIT 1
                       ), 0.00) + %s,
                       'INVOICE', %s, %s, 'Invoice charge', %s
                WHERE %s NOT IN ('DRAFT', 'VOID');
                """,
                (
                    inv_id, env["sch_a"], inv_no, student_id, academic_year_id, enrollment_id,
                    billing_period, due_date, amount,
                    amount, paid, adjusted, status, env["admin_a"],
                    env["sch_a"], student_id, academic_year_id,
                    amount, env["sch_a"], student_id, amount,
                    inv_id, inv_no, env["admin_a"], status,
                ),
            )
    return inv_id


def _preview_family(env: dict, tok: str, payload: dict) -> dict:
    r = env["client"].post("/api/erp/payments/preview", headers=_h(tok), json=payload)
    assert r.status_code == 200, r.get_json()
    return r.get_json()["data"]


def _confirm(client, tok: str, preview_data: dict, idem: str | None = None, *, confirmed: object = True):
    return client.post(
        "/api/erp/payments",
        headers=_h(tok),
        json={
            "preview_id": preview_data["preview_id"],
            "preview_hash": preview_data["preview_hash"],
            "idempotency_key": idem or f"idem-{uuid.uuid4().hex}",
            "confirmed_received": confirmed,
        },
    )


@pytest.fixture(scope="module")
def step9d4_env(migrated_scratch_db_url, tmp_path_factory):
    db = DatabaseManager(dsn=migrated_scratch_db_url, **get_test_db_manager_kwargs(migrated_scratch_db_url, local_maxconn=8))
    sch_a = str(uuid.uuid4())
    sch_b = str(uuid.uuid4())
    code_a = f"C9A-{uuid.uuid4().hex[:5].upper()}"
    code_b = f"C9B-{uuid.uuid4().hex[:5].upper()}"

    admin_a = str(uuid.uuid4())
    teacher_a = str(uuid.uuid4())
    qr_staff_a = str(uuid.uuid4())
    admin_b = str(uuid.uuid4())

    ay_prev = str(uuid.uuid4())
    ay_curr = str(uuid.uuid4())
    ay_b_curr = str(uuid.uuid4())
    cls_a = str(uuid.uuid4())
    sec_a = str(uuid.uuid4())
    cls_b = str(uuid.uuid4())

    # Students: s1, s2 (2-sib g_two), s3, s4_grad, s5_tc (3-sib g_three), s_b (School B)
    s1 = str(uuid.uuid4())
    s2 = str(uuid.uuid4())
    s3 = str(uuid.uuid4())
    s4_grad = str(uuid.uuid4())
    s5_tc = str(uuid.uuid4())
    s_b = str(uuid.uuid4())

    g_two = str(uuid.uuid4())
    g_three = str(uuid.uuid4())
    g_temp = str(uuid.uuid4())  # Dedicated guardian for deactivation/unlink race tests
    g_b = str(uuid.uuid4())

    enr_s1 = str(uuid.uuid4())
    enr_s2 = str(uuid.uuid4())
    enr_s3 = str(uuid.uuid4())

    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO school_registry (id, school_code, school_name, status, approval_status, city, state, is_test)
                VALUES
                    (%s, %s, 'Family Collect Academy A', 'ACTIVE', 'APPROVED', 'Dehradun', 'Uttarakhand', TRUE),
                    (%s, %s, 'Family Collect Academy B', 'ACTIVE', 'APPROVED', 'Nainital', 'Uttarakhand', TRUE);

                INSERT INTO staff_registry (id, school_id, staff_code, source_table, full_name, role, status, is_test)
                VALUES
                    (%s, %s, %s, 'admin_users', 'Admin C9A', 'TEACHER_ADMIN', 'active', TRUE),
                    (%s, %s, %s, 'teachers', 'Teacher C9A', 'TEACHER', 'active', TRUE),
                    (%s, %s, %s, 'teachers', 'QR C9A', 'QR_STAFF', 'active', TRUE),
                    (%s, %s, %s, 'admin_users', 'Admin C9B', 'TEACHER_ADMIN', 'active', TRUE);

                INSERT INTO academic_years (id, school_id, year_code, name, start_date, end_date, is_current, status)
                VALUES
                    (%s, %s, '2025-26', 'Academic Year 2025-26', '2025-04-01', '2026-03-31', FALSE, 'ACTIVE'),
                    (%s, %s, '2026-27', 'Academic Year 2026-27', '2026-04-01', '2027-03-31', TRUE, 'ACTIVE'),
                    (%s, %s, '2026-27', 'Academic Year 2026-27', '2026-04-01', '2027-03-31', TRUE, 'ACTIVE');

                INSERT INTO classes (id, school_id, class_code, name, numeric_order)
                VALUES
                    (%s, %s, 'G7', 'Class 7', 7),
                    (%s, %s, 'G7', 'Class 7B', 7);

                INSERT INTO sections (id, school_id, class_id, name, capacity)
                VALUES (%s, %s, %s, 'A', 40);

                INSERT INTO students (
                    id, school_id, student_code, admission_no, first_name, last_name, full_name,
                    gender, blood_group, aadhaar_last4, pen_number, apaar_id, status
                ) VALUES
                    (%s, %s, %s, 'ADM-C9-001', 'Rohan', 'Negi', 'Rohan Negi', 'MALE', 'O+', '1111', '30000000001', '400000000001', 'ACTIVE'),
                    (%s, %s, %s, 'ADM-C9-002', 'Meera', 'Negi', 'Meera Negi', 'FEMALE', 'A+', '2222', '30000000002', '400000000002', 'ACTIVE'),
                    (%s, %s, %s, 'ADM-C9-003', 'Arjun', 'Joshi', 'Arjun Joshi', 'MALE', 'B+', '3333', '30000000003', '400000000003', 'ACTIVE'),
                    (%s, %s, %s, 'ADM-C9-004', 'Kavya', 'Joshi', 'Kavya Joshi', 'FEMALE', 'B-', '4444', '30000000004', '400000000004', 'PASSED_OUT'),
                    (%s, %s, %s, 'ADM-C9-005', 'Kunal', 'Joshi', 'Kunal Joshi', 'MALE', 'AB+', '5555', '30000000005', '400000000005', 'TC_ISSUED'),
                    (%s, %s, %s, 'ADM-B9-001', 'Zoya', 'Khan', 'Zoya Khan', 'FEMALE', 'O+', '9999', '90000000009', '800000000009', 'ACTIVE');

                INSERT INTO guardians (
                    id, school_id, full_name, mobile, alternate_mobile, email, occupation, address, is_active
                ) VALUES
                    (%s, %s, 'Vikram Negi', '9700011111', NULL, 'vikram.private@example.com', 'PrivateJob', 'Hidden St 1', TRUE),
                    (%s, %s, 'Harish Joshi', '9700022222', NULL, 'harish.private@example.com', 'PrivateJob', 'Hidden St 2', TRUE),
                    (%s, %s, 'Temp Guardian Race', '9700033333', NULL, 'temp@example.com', 'Owner', 'Hidden St 3', TRUE),
                    (%s, %s, 'School B Guardian', '9700044444', NULL, 'sb@example.com', 'Owner', 'Nainital', TRUE);

                INSERT INTO student_enrollments (
                    id, school_id, student_id, academic_year_id, class_id, section_id, roll_no, enrollment_status
                ) VALUES
                    (%s, %s, %s, %s, %s, %s, '01', 'ACTIVE'),
                    (%s, %s, %s, %s, %s, %s, '02', 'ACTIVE'),
                    (%s, %s, %s, %s, %s, %s, '03', 'ACTIVE');

                INSERT INTO student_guardians (
                    school_id, student_id, guardian_id, relationship, is_primary_contact, is_fee_payer, is_active
                ) VALUES
                    (%s, %s, %s, 'FATHER', TRUE, TRUE, TRUE),
                    (%s, %s, %s, 'FATHER', TRUE, TRUE, TRUE),
                    (%s, %s, %s, 'FATHER', TRUE, TRUE, TRUE),
                    (%s, %s, %s, 'FATHER', TRUE, TRUE, TRUE),
                    (%s, %s, %s, 'FATHER', TRUE, TRUE, TRUE),
                    (%s, %s, %s, 'GUARDIAN', FALSE, TRUE, TRUE),
                    (%s, %s, %s, 'GUARDIAN', FALSE, TRUE, TRUE),
                    (%s, %s, %s, 'FATHER', TRUE, TRUE, TRUE);
                """,
                (
                    sch_a, code_a, sch_b, code_b,
                    admin_a, sch_a, code_a,
                    teacher_a, sch_a, f"{code_a}-T-1",
                    qr_staff_a, sch_a, f"{code_a}-QR-1",
                    admin_b, sch_b, code_b,
                    ay_prev, sch_a, ay_curr, sch_a, ay_b_curr, sch_b,
                    cls_a, sch_a, cls_b, sch_b,
                    sec_a, sch_a, cls_a,
                    s1, sch_a, f"{code_a}-S-0001",
                    s2, sch_a, f"{code_a}-S-0002",
                    s3, sch_a, f"{code_a}-S-0003",
                    s4_grad, sch_a, f"{code_a}-S-0004",
                    s5_tc, sch_a, f"{code_a}-S-0005",
                    s_b, sch_b, f"{code_b}-S-0001",
                    g_two, sch_a,
                    g_three, sch_a,
                    g_temp, sch_a,
                    g_b, sch_b,
                    enr_s1, sch_a, s1, ay_curr, cls_a, sec_a,
                    enr_s2, sch_a, s2, ay_curr, cls_a, sec_a,
                    enr_s3, sch_a, s3, ay_curr, cls_a, sec_a,
                    sch_a, s1, g_two,
                    sch_a, s2, g_two,
                    sch_a, s3, g_three,
                    sch_a, s4_grad, g_three,
                    sch_a, s5_tc, g_three,
                    sch_a, s1, g_temp,
                    sch_a, s2, g_temp,
                    sch_b, s_b, g_b,
                ),
            )
    db.close_all()

    provider = _MockProvider(
        {
            "tok-admin-a": VerifiedLegacyIdentity(admin_a, sch_a, "TEACHER_ADMIN", "ADMIN", "mock"),
            "tok-teacher-a": VerifiedLegacyIdentity(teacher_a, sch_a, "TEACHER", "TEACHER", "mock"),
            "tok-qr-a": VerifiedLegacyIdentity(qr_staff_a, sch_a, "QR_STAFF", "STAFF", "mock"),
            "tok-admin-b": VerifiedLegacyIdentity(admin_b, sch_b, "TEACHER_ADMIN", "ADMIN", "mock"),
        }
    )

    storage_dir = tmp_path_factory.mktemp("storage_9d4")
    app = create_app(
        config_name="testing",
        config_overrides={
            "ERP_DATABASE_URL": migrated_scratch_db_url,
            "ERP_SECRET_KEY": "step9d4-secret-key-at-least-64-bytes-long-for-hmac-safety-pad01",
            "ERP_JWT_SECRET_KEY": "step9d4-jwt-secret-key-at-least-64-bytes-long-for-hmac-safety02",
            "ERP_STORAGE_ROOT": str(storage_dir),
            **get_test_app_pool_overrides(migrated_scratch_db_url, local_maxconn=10, concurrent_auxiliary_conns=2),
            "ERP_PAYMENT_PREVIEW_TTL_SECONDS": 900,
        },
        load_dotenv_file=False,
        legacy_identity_provider=provider,
    )

    sa_name = f"s9d4sa_{uuid.uuid4().hex[:6]}"
    sa_pw = "SuperAdminStrong#2026!"
    app.extensions["super_admin_service"].create_super_admin(
        username=sa_name, display_name="Step9D4 SA", password=sa_pw
    )
    client = app.test_client()
    toks = build_step9_token_store(
        client,
        super_admin_creds=(sa_name, sa_pw),
        legacy_tokens={
            "admin_a": "tok-admin-a",
            "teacher_a": "tok-teacher-a",
            "qr_staff_a": "tok-qr-a",
            "admin_b": "tok-admin-b",
        },
    )

    now = datetime.now(timezone.utc)
    sub_ids = {}
    for sid in (sch_a, sch_b):
        rs = client.post(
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
        assert rs.status_code == 201
        sub_ids[sid] = rs.get_json()["data"]["subscription"]["id"]
        assert client.put(
            f"/api/erp/platform/schools/{sid}/modules/PAYMENTS",
            headers=_h(toks["super_admin"]),
            json={"is_enabled": True},
        ).status_code == 200

    c_ids = []
    for i in (1, 2):
        rc = client.post(
            "/api/erp/school/cashiers",
            headers=_h(toks["admin_a"]),
            json={"full_name": f"Cashier 9D4-{i}", "mobile": f"971110000{i}", "password": "CashierPass#9D4!"},
        )
        assert rc.status_code == 201
        cd = rc.get_json()["data"]["cashier"]
        un = cd.get("username") or cd.get("user_code")
        toks.register_cashier(f"cashier_{i}", un, "CashierPass#9D4!")
        c_ids.append(cd["id"])

    yield {
        "app": app,
        "client": client,
        "tokens": toks,
        "sch_a": sch_a,
        "sch_b": sch_b,
        "sub_id_a": sub_ids[sch_a],
        "code_a": code_a,
        "admin_a": admin_a,
        "cashier_1_id": c_ids[0],
        "cashier_2_id": c_ids[1],
        "ay_prev": ay_prev,
        "ay_curr": ay_curr,
        "ay_b_curr": ay_b_curr,
        "s1": s1,
        "s2": s2,
        "s3": s3,
        "s4_grad": s4_grad,
        "s5_tc": s5_tc,
        "s_b": s_b,
        "g_two": g_two,
        "g_three": g_three,
        "g_temp": g_temp,
        "enr_s1": enr_s1,
        "enr_s2": enr_s2,
        "enr_s3": enr_s3,
    }
    app.extensions["db"].close_all()


def test_fcollect_01_successful_two_sibling_payment(step9d4_env):
    env = step9d4_env
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("500.00"), enrollment_id=env["enr_s1"])
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("400.00"), enrollment_id=env["enr_s2"])
    pd = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "900.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "500.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "400.00"}],
    })
    r = _confirm(env["client"], env["tokens"]["cashier_1"], pd)
    assert r.status_code == 201, r.get_json()
    d = r.get_json()["data"]
    assert d["status"] == "COMPLETED" and d["is_family_payment"] is True
    assert d["total_received_amount"] == "900.00" and d["allocated_amount"] == "900.00" and d["advance_amount"] == "0.00"


def test_fcollect_02_successful_three_sibling_payment(step9d4_env):
    env = step9d4_env
    i3 = _mk_inv(env, student_id=env["s3"], academic_year_id=env["ay_curr"], amount=Decimal("600.00"), enrollment_id=env["enr_s3"])
    i4 = _mk_inv(env, student_id=env["s4_grad"], academic_year_id=env["ay_prev"], amount=Decimal("250.00"))
    i5 = _mk_inv(env, student_id=env["s5_tc"], academic_year_id=env["ay_prev"], amount=Decimal("150.00"))
    pd = _preview_family(env, env["tokens"]["admin_a"], {
        "is_family_payment": True, "payer_guardian_id": env["g_three"], "payment_mode": "UPI", "instrument_ref": "UTR3SIB111", "total_amount": "1000.00",
        "allocations": [
            {"student_id": env["s3"], "invoice_id": i3, "amount": "600.00"},
            {"student_id": env["s4_grad"], "invoice_id": i4, "amount": "250.00"},
            {"student_id": env["s5_tc"], "invoice_id": i5, "amount": "150.00"},
        ],
    })
    r = _confirm(env["client"], env["tokens"]["admin_a"], pd)
    assert r.status_code == 201
    assert r.get_json()["data"]["selected_student_count"] == 3


def test_fcollect_03_exactly_one_payment_and_one_receipt(step9d4_env):
    env = step9d4_env
    db = env["app"].extensions["db"]
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("200.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("300.00"))
    snap0 = _snapshot_9d4(db, env["sch_a"])
    pd = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "500.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "200.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "300.00"}],
    })
    r = _confirm(env["client"], env["tokens"]["cashier_1"], pd)
    assert r.status_code == 201
    snap1 = _snapshot_9d4(db, env["sch_a"])
    assert snap1[0] == snap0[0] + 1  # 1 payment
    assert snap1[2] == snap0[2] + 2  # 2 allocations
    assert snap1[3] == snap0[3] + 1  # 1 receipt
    assert snap1[10] == snap0[10] + 1 and snap1[11] == snap0[11] + 1  # PAY + RCP serials
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT primary_student_id, payer_guardian_id::text, is_family_payment FROM payments WHERE id = %s;", (r.get_json()["data"]["payment_id"],))
            row = cur.fetchone()
    assert row == (None, env["g_two"], True)


def test_fcollect_04_correct_student_wise_allocations(step9d4_env):
    env = step9d4_env
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("320.50"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("180.25"))
    pd = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "500.75",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "320.50"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "180.25"}],
    })
    pid = _confirm(env["client"], env["tokens"]["cashier_1"], pd).get_json()["data"]["payment_id"]
    with env["app"].extensions["db"].connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT student_id::text, invoice_id::text, allocated_amount FROM payment_allocations WHERE payment_id = %s ORDER BY invoice_id;", (pid,))
            rows = {(r[0], r[1]): r[2] for r in cur.fetchall()}
    assert rows == {(env["s1"], i1): Decimal("320.50"), (env["s2"], i2): Decimal("180.25")}


def test_fcollect_05_full_and_partial_invoice_settlement(step9d4_env):
    env = step9d4_env
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("600.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("500.00"))
    pd = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "850.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "600.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "250.00"}],
    })
    up = {u["invoice_id"]: u for u in _confirm(env["client"], env["tokens"]["cashier_1"], pd).get_json()["data"]["updated_invoices"]}
    assert up[i1]["status"] == "PAID" and up[i1]["remaining_amount"] == "0.00"
    assert up[i2]["status"] == "PARTIAL" and up[i2]["remaining_amount"] == "250.00"


def test_fcollect_06_multiple_invoices_per_student(step9d4_env):
    env = step9d4_env
    i1a = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    i1b = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("150.00"))
    i2a = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("200.00"))
    i2b = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("250.00"))
    pd = _preview_family(env, env["tokens"]["admin_a"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "700.00",
        "allocations": [
            {"student_id": env["s1"], "invoice_id": i1a, "amount": "100.00"},
            {"student_id": env["s1"], "invoice_id": i1b, "amount": "150.00"},
            {"student_id": env["s2"], "invoice_id": i2a, "amount": "200.00"},
            {"student_id": env["s2"], "invoice_id": i2b, "amount": "250.00"},
        ],
    })
    d = _confirm(env["client"], env["tokens"]["admin_a"], pd).get_json()["data"]
    assert len(d["allocations"]) == 4
    by_s = {s["student_id"]: s for s in d["students"]}
    assert by_s[env["s1"]]["allocated_total"] == "250.00"
    assert by_s[env["s2"]]["allocated_total"] == "450.00"


def test_fcollect_07_mixed_academic_sessions_null_header_per_invoice_ledger(step9d4_env):
    env = step9d4_env
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_prev"], amount=Decimal("300.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("200.00"))
    pd = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "500.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "300.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "200.00"}],
    })
    d = _confirm(env["client"], env["tokens"]["cashier_1"], pd).get_json()["data"]
    assert d["academic_session_attribution"]["academic_year_id"] is None
    assert d["academic_session_attribution"]["is_mixed_session"] is True
    with env["app"].extensions["db"].connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT academic_year_id FROM payments WHERE id = %s;", (d["payment_id"],))
            assert cur.fetchone()[0] is None
            cur.execute("SELECT student_id::text, academic_year_id::text, amount FROM student_fee_ledger WHERE reference_id = %s AND entry_type = 'PAYMENT';", (d["payment_id"],))
            led = {r[0]: (r[1], r[2]) for r in cur.fetchall()}
    assert led == {env["s1"]: (env["ay_prev"], Decimal("300.00")), env["s2"]: (env["ay_curr"], Decimal("200.00"))}


def test_fcollect_08_former_student_historical_dues(step9d4_env):
    env = step9d4_env
    ig = _mk_inv(env, student_id=env["s4_grad"], academic_year_id=env["ay_prev"], amount=Decimal("310.00"))
    itc = _mk_inv(env, student_id=env["s5_tc"], academic_year_id=env["ay_prev"], amount=Decimal("190.00"))
    pd = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_three"], "payment_mode": "NEFT", "instrument_ref": "NEFT-FORMER-1", "total_amount": "500.00",
        "allocations": [{"student_id": env["s4_grad"], "invoice_id": ig, "amount": "310.00"}, {"student_id": env["s5_tc"], "invoice_id": itc, "amount": "190.00"}],
    })
    r = _confirm(env["client"], env["tokens"]["cashier_1"], pd)
    assert r.status_code == 201
    assert all(s["current_enrollment"] is None for s in r.get_json()["data"]["students"])


def test_fcollect_09_correct_invoice_status_updates_preserve_adjusted_amount(step9d4_env):
    env = step9d4_env
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("500.00"), paid=Decimal("100.00"), adjusted=Decimal("50.00"), status="PARTIAL")
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("300.00"), adjusted=Decimal("100.00"), status="PARTIAL")
    pd = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "450.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "350.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "100.00"}],
    })
    _confirm(env["client"], env["tokens"]["cashier_1"], pd)
    with env["app"].extensions["db"].connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id::text, paid_amount, adjusted_amount, status FROM fee_invoices WHERE id = ANY(%s::uuid[]);", ([i1, i2],))
            st_map = {r[0]: r[1:] for r in cur.fetchall()}
    assert st_map[i1] == (Decimal("450.00"), Decimal("50.00"), "PAID")
    assert st_map[i2] == (Decimal("100.00"), Decimal("100.00"), "PARTIAL")


def test_fcollect_10_correct_individual_ledger_entries_running_balances(step9d4_env):
    env = step9d4_env
    db = env["app"].extensions["db"]
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT balance_after FROM student_fee_ledger WHERE school_id = %s AND student_id = %s ORDER BY posted_at DESC, created_at DESC, id DESC LIMIT 1;", (env["sch_a"], env["s1"]))
            b1_start = cur.fetchone()[0]
    i1a = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    i1b = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("200.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("150.00"))
    pd = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "450.00",
        "allocations": [
            {"student_id": env["s1"], "invoice_id": i1a, "amount": "100.00"},
            {"student_id": env["s1"], "invoice_id": i1b, "amount": "200.00"},
            {"student_id": env["s2"], "invoice_id": i2, "amount": "150.00"},
        ],
    })
    pid = _confirm(env["client"], env["tokens"]["cashier_1"], pd).get_json()["data"]["payment_id"]
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT balance_after FROM student_fee_ledger WHERE school_id = %s AND student_id = %s ORDER BY posted_at DESC, created_at DESC, id DESC LIMIT 1;", (env["sch_a"], env["s1"]))
            b1_end = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM student_fee_ledger WHERE reference_id = %s AND entry_type = 'PAYMENT' AND direction = 'CREDIT';", (pid,))
            cnt = cur.fetchone()[0]
    assert cnt == 3
    assert b1_end == b1_start  # +100 +200 charges, -100 -200 payments -> exact round-trip running balance


def test_fcollect_11_unselected_invoices_unchanged(step9d4_env):
    env = step9d4_env
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("200.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("200.00"))
    i_unrel = _mk_inv(env, student_id=env["s3"], academic_year_id=env["ay_curr"], amount=Decimal("777.00"))
    i_unsel_s2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("333.00"))
    pd = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "400.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "200.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "200.00"}],
    })
    _confirm(env["client"], env["tokens"]["cashier_1"], pd)
    with env["app"].extensions["db"].connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id::text, paid_amount, status FROM fee_invoices WHERE id = ANY(%s::uuid[]);", ([i_unrel, i_unsel_s2],))
            res = {r[0]: r[1:] for r in cur.fetchall()}
    assert res[i_unrel] == (Decimal("0.00"), "ISSUED")
    assert res[i_unsel_s2] == (Decimal("0.00"), "ISSUED")


def test_fcollect_12_immutable_combined_receipt_snapshot_pdf_null(step9d4_env):
    env = step9d4_env
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("250.00"), enrollment_id=env["enr_s1"])
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("250.00"), enrollment_id=env["enr_s2"])
    pd = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CARD", "instrument_ref": "RRN-FAM-12", "remarks": "Sibling combo", "total_amount": "500.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "250.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "250.00"}],
    })
    rid = _confirm(env["client"], env["tokens"]["cashier_1"], pd).get_json()["data"]["receipt_id"]
    with env["app"].extensions["db"].connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT pdf_file_id, payer_name, total_amount, payment_snapshot, allocation_snapshot FROM receipts WHERE id = %s;", (rid,))
            pdf_id, pname, tot, psnap, asnap = cur.fetchone()
    assert pdf_id is None and pname == "Vikram Negi" and tot == Decimal("500.00")
    assert psnap["is_family_payment"] is True and psnap["guardian"]["guardian_id"] == env["g_two"]
    assert len(psnap["students"]) == 2 and len(asnap) == 2
    assert "CONFIRMED" not in json.dumps(psnap) or "manual_verification_declaration" in psnap
    dumped = json.dumps(psnap)
    for pii in ("9700011111", "vikram.private", "Hidden St 1", "30000000001"):
        assert pii not in dumped


def test_fcollect_13_guardian_deactivated_after_preview_rejected_409(step9d4_env):
    env = step9d4_env
    db = env["app"].extensions["db"]
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    pd = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_temp"], "payment_mode": "CASH", "total_amount": "200.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "100.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "100.00"}],
    })
    snap0 = _snapshot_9d4(db, env["sch_a"])
    try:
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE guardians SET is_active = FALSE WHERE id = %s;", (env["g_temp"],))
        r = _confirm(env["client"], env["tokens"]["cashier_1"], pd)
        assert r.status_code == 409 and r.get_json()["error"]["code"] == "STALE_PAYMENT_PREVIEW"
        assert _snapshot_9d4(db, env["sch_a"]) == snap0
    finally:
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE guardians SET is_active = TRUE WHERE id = %s;", (env["g_temp"],))


def test_fcollect_14_guardian_link_soft_ended_after_preview_rejected_409(step9d4_env):
    env = step9d4_env
    db = env["app"].extensions["db"]
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    pd = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_temp"], "payment_mode": "CASH", "total_amount": "200.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "100.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "100.00"}],
    })
    snap0 = _snapshot_9d4(db, env["sch_a"])
    try:
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE student_guardians SET is_active = FALSE, is_primary_contact = FALSE, is_fee_payer = FALSE, ended_at = CURRENT_TIMESTAMP, end_reason = 'Ended mid-preview' WHERE school_id = %s AND guardian_id = %s AND student_id = %s AND is_active = TRUE;",
                    (env["sch_a"], env["g_temp"], env["s2"]),
                )
        r = _confirm(env["client"], env["tokens"]["cashier_1"], pd)
        assert r.status_code == 409 and r.get_json()["error"]["code"] == "STALE_PAYMENT_PREVIEW"
        assert _snapshot_9d4(db, env["sch_a"]) == snap0
    finally:
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE student_guardians SET is_active = TRUE, is_fee_payer = TRUE, ended_at = NULL, end_reason = NULL WHERE school_id = %s AND guardian_id = %s AND student_id = %s;",
                    (env["sch_a"], env["g_temp"], env["s2"]),
                )


def test_fcollect_15_invoice_balance_changed_after_preview_rejected_409(step9d4_env):
    env = step9d4_env
    db = env["app"].extensions["db"]
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("300.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("300.00"))
    pd = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "600.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "300.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "300.00"}],
    })
    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE fee_invoices SET paid_amount = 50.00, status = 'PARTIAL' WHERE id = %s;", (i1,))
    r = _confirm(env["client"], env["tokens"]["cashier_1"], pd)
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "STALE_PAYMENT_PREVIEW"


def test_fcollect_16_expired_preview_rejected_409(step9d4_env):
    env = step9d4_env
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    pd = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "200.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "100.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "100.00"}],
    })
    with env["app"].extensions["db"].transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE payment_preview_batches SET preview_expires_at = CURRENT_TIMESTAMP - INTERVAL '5 minutes' WHERE id = %s;", (pd["preview_id"],))
    r = _confirm(env["client"], env["tokens"]["cashier_1"], pd)
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "PREVIEW_EXPIRED"


def test_fcollect_17_invalid_preview_hash_rejected_409(step9d4_env):
    env = step9d4_env
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    pd = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "200.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "100.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "100.00"}],
    })
    tampered = dict(pd, preview_hash="0" * 64)
    r = _confirm(env["client"], env["tokens"]["cashier_1"], tampered)
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "PREVIEW_HASH_MISMATCH"


def test_fcollect_18_cross_school_preview_rejection_404(step9d4_env):
    env = step9d4_env
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    pd = _preview_family(env, env["tokens"]["admin_a"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "200.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "100.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "100.00"}],
    })
    r = _confirm(env["client"], env["tokens"]["admin_b"], pd)
    assert r.status_code == 404 and r.get_json()["error"]["code"] == "PREVIEW_NOT_FOUND"


def test_fcollect_19_cross_actor_preview_rejection_403(step9d4_env):
    env = step9d4_env
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    pd = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "200.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "100.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "100.00"}],
    })
    r = _confirm(env["client"], env["tokens"]["cashier_2"], pd)
    assert r.status_code == 403 and r.get_json()["error"]["code"] == "PREVIEW_ACTOR_MISMATCH"


def test_fcollect_20_missing_manual_receipt_confirmation_400(step9d4_env):
    env = step9d4_env
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    pd = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "200.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "100.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "100.00"}],
    })
    r = _confirm(env["client"], env["tokens"]["cashier_1"], pd, confirmed=False)
    assert r.status_code == 400 and r.get_json()["error"]["code"] == "CONFIRMATION_REQUIRED"


def test_fcollect_21_same_key_idempotent_replay_200_and_post_expiry(step9d4_env):
    env = step9d4_env
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    pd = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "200.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "100.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "100.00"}],
    })
    idem = f"fam-replay-{uuid.uuid4().hex}"
    r1 = _confirm(env["client"], env["tokens"]["cashier_1"], pd, idem=idem)
    assert r1.status_code == 201 and r1.get_json()["data"]["idempotent_replay"] is False
    # Expire preview timestamp & replay still succeeds (200) for original actor
    with env["app"].extensions["db"].transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE payment_preview_batches SET preview_expires_at = CURRENT_TIMESTAMP - INTERVAL '1 hour' WHERE id = %s;", (pd["preview_id"],))
    r2 = _confirm(env["client"], env["tokens"]["cashier_1"], pd, idem=idem)
    assert r2.status_code == 200
    d2 = r2.get_json()["data"]
    assert d2["idempotent_replay"] is True and "replay_note" in d2
    assert d2["payment_id"] == r1.get_json()["data"]["payment_id"]
    # Different actor using same idempotency key is rejected 403
    r_other = _confirm(env["client"], env["tokens"]["cashier_2"], pd, idem=idem)
    assert r_other.status_code == 403 and r_other.get_json()["error"]["code"] == "IDEMPOTENCY_ACTOR_MISMATCH"


def test_fcollect_22_same_key_conflicting_request_409(step9d4_env):
    env = step9d4_env
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    pd1 = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "200.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "100.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "100.00"}],
    })
    pd2 = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "120.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "60.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "60.00"}],
    })
    idem = f"fam-conflict-{uuid.uuid4().hex}"
    assert _confirm(env["client"], env["tokens"]["cashier_1"], pd1, idem=idem).status_code == 201
    rc = _confirm(env["client"], env["tokens"]["cashier_1"], pd2, idem=idem)
    assert rc.status_code == 409 and rc.get_json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"


def test_fcollect_23_different_key_duplicate_preview_rejected_409(step9d4_env):
    env = step9d4_env
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    pd = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "200.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "100.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "100.00"}],
    })
    assert _confirm(env["client"], env["tokens"]["cashier_1"], pd, idem=f"k1-{uuid.uuid4().hex}").status_code == 201
    r2 = _confirm(env["client"], env["tokens"]["cashier_1"], pd, idem=f"k2-{uuid.uuid4().hex}")
    assert r2.status_code == 409 and r2.get_json()["error"]["code"] == "PREVIEW_ALREADY_EXECUTED"


def test_fcollect_24_concurrent_identical_family_confirmations(step9d4_env):
    env = step9d4_env
    db = env["app"].extensions["db"]
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("250.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("250.00"))
    pd = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "500.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "250.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "250.00"}],
    })
    snap0 = _snapshot_9d4(db, env["sch_a"])
    idem = f"conc-ident-{uuid.uuid4().hex}"
    barrier = threading.Barrier(2)

    def _worker():
        c = env["app"].test_client()
        barrier.wait(timeout=10)
        return _confirm(c, env["tokens"]["cashier_1"], pd, idem=idem).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(f.result() for f in (pool.submit(_worker), pool.submit(_worker)))
    assert codes == [200, 201]
    snap1 = _snapshot_9d4(db, env["sch_a"])
    assert snap1[0] == snap0[0] + 1 and snap1[3] == snap0[3] + 1


def test_fcollect_25_concurrent_family_overpayment_attempts(step9d4_env):
    env = step9d4_env
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("300.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("300.00"))
    pd1 = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "600.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "300.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "300.00"}],
    })
    pd2 = _preview_family(env, env["tokens"]["cashier_2"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "600.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "300.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "300.00"}],
    })
    barrier = threading.Barrier(2)

    def _run(tok, pd_obj):
        c = env["app"].test_client()
        barrier.wait(timeout=10)
        return _confirm(c, tok, pd_obj).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(f.result() for f in (pool.submit(_run, env["tokens"]["cashier_1"], pd1), pool.submit(_run, env["tokens"]["cashier_2"], pd2)))
    assert codes == [201, 409]
    with env["app"].extensions["db"].connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT paid_amount, total_amount FROM fee_invoices WHERE id = ANY(%s::uuid[]);", ([i1, i2],))
            for paid, tot in cur.fetchall():
                assert paid == tot


def test_fcollect_26_concurrent_family_vs_individual_payment_same_invoice(step9d4_env):
    env = step9d4_env
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("400.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("200.00"))
    pd_fam = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "600.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "400.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "200.00"}],
    })
    pd_single = _preview_family(env, env["tokens"]["cashier_2"], {
        "student_id": env["s1"], "payment_mode": "CASH", "total_amount": "400.00",
        "allocations": [{"invoice_id": i1, "amount": "400.00"}],
    })
    barrier = threading.Barrier(2)

    def _run(tok, pd_obj):
        c = env["app"].test_client()
        barrier.wait(timeout=10)
        return _confirm(c, tok, pd_obj).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(f.result() for f in (pool.submit(_run, env["tokens"]["cashier_1"], pd_fam), pool.submit(_run, env["tokens"]["cashier_2"], pd_single)))
    assert codes == [201, 409]
    with env["app"].extensions["db"].connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT paid_amount FROM fee_invoices WHERE id = %s;", (i1,))
            assert cur.fetchone()[0] == Decimal("400.00")


def test_fcollect_27_rollback_after_payment_insertion(step9d4_env, monkeypatch):
    env = step9d4_env
    db = env["app"].extensions["db"]
    svc = env["app"].extensions["payment_service"]
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    pd = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "200.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "100.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "100.00"}],
    })
    snap0 = _snapshot_9d4(db, env["sch_a"])

    def _boom(*args, **kwargs):
        raise RuntimeError("Simulated crash after payment insert")

    monkeypatch.setattr(svc._repo, "insert_payment_allocations", _boom)
    assert _confirm(env["client"], env["tokens"]["cashier_1"], pd).status_code == 500
    assert _snapshot_9d4(db, env["sch_a"]) == snap0


def test_fcollect_28_rollback_after_partial_allocation_or_ledger_insertion(step9d4_env, monkeypatch):
    env = step9d4_env
    db = env["app"].extensions["db"]
    svc = env["app"].extensions["payment_service"]
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    pd = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "200.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "100.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "100.00"}],
    })
    snap0 = _snapshot_9d4(db, env["sch_a"])
    orig_append = svc._repo.append_payment_ledger_entry
    calls = {"n": 0}

    def _fail_second(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("Simulated crash after first sibling ledger entry")
        return orig_append(*args, **kwargs)

    monkeypatch.setattr(svc._repo, "append_payment_ledger_entry", _fail_second)
    assert _confirm(env["client"], env["tokens"]["cashier_1"], pd).status_code == 500
    assert _snapshot_9d4(db, env["sch_a"]) == snap0


def test_fcollect_29_rollback_after_receipt_insertion(step9d4_env, monkeypatch):
    env = step9d4_env
    db = env["app"].extensions["db"]
    svc = env["app"].extensions["payment_service"]
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    pd = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "200.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "100.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "100.00"}],
    })
    snap0 = _snapshot_9d4(db, env["sch_a"])

    def _boom_after_receipt(*args, **kwargs):
        raise RuntimeError("Simulated crash after receipt creation")

    monkeypatch.setattr(svc._repo, "mark_preview_executed", _boom_after_receipt)
    assert _confirm(env["client"], env["tokens"]["cashier_1"], pd).status_code == 500
    assert _snapshot_9d4(db, env["sch_a"]) == snap0


def test_fcollect_30_rollback_on_deferred_commit_constraint_failure(step9d4_env, monkeypatch):
    env = step9d4_env
    db = env["app"].extensions["db"]
    svc = env["app"].extensions["payment_service"]
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    pd = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "200.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "100.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "100.00"}],
    })
    snap0 = _snapshot_9d4(db, env["sch_a"])
    orig_insert_allocs = svc._repo.insert_payment_allocations

    def _under_allocate(cur, *, school_id, payment_id, student_allocations=None, **kwargs):
        tampered = [(student_allocations[0][0], student_allocations[0][1], Decimal("50.00"))] + list(student_allocations[1:])
        return orig_insert_allocs(cur, school_id=school_id, payment_id=payment_id, student_allocations=tampered)

    monkeypatch.setattr(svc._repo, "insert_payment_allocations", _under_allocate)
    r = _confirm(env["client"], env["tokens"]["cashier_1"], pd)
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "DB_RULE_VIOLATION"
    assert _snapshot_9d4(db, env["sch_a"]) == snap0


def test_fcollect_31_unauthorized_role_disabled_module_and_without_pdf_receipt(step9d4_env):
    env = step9d4_env
    c = env["client"]
    sa = env["tokens"]["super_admin"]
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    pd = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "200.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "100.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "100.00"}],
    })
    for role in ("teacher_a", "qr_staff_a", "super_admin"):
        assert _confirm(c, env["tokens"][role], pd).status_code == 403

    try:
        assert c.put(f"/api/erp/platform/schools/{env['sch_a']}/modules/PAYMENTS", headers=_h(sa), json={"is_enabled": False}).status_code == 200
        assert _confirm(c, env["tokens"]["admin_a"], pd).status_code == 403
        assert c.put(f"/api/erp/platform/schools/{env['sch_a']}/modules/PAYMENTS", headers=_h(sa), json={"is_enabled": True}).status_code == 200
        # Disable PDF_RECEIPT feature: family collection must STILL succeed!
        assert c.put(f"/api/erp/platform/schools/{env['sch_a']}/features/PDF_RECEIPT", headers=_h(sa), json={"is_enabled": False}).status_code == 200
        r_nopdf = _confirm(c, env["tokens"]["cashier_1"], pd)
        assert r_nopdf.status_code == 201 and r_nopdf.get_json()["data"]["receipt_no"].startswith(f"{env['code_a']}-RCP-")
    finally:
        c.put(f"/api/erp/platform/schools/{env['sch_a']}/modules/PAYMENTS", headers=_h(sa), json={"is_enabled": True})
        c.put(f"/api/erp/platform/schools/{env['sch_a']}/features/PDF_RECEIPT", headers=_h(sa), json={"is_enabled": True})


def test_fcollect_32_subscription_write_restrictions(step9d4_env):
    env = step9d4_env
    db = env["app"].extensions["db"]
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    pd = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "200.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "100.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "100.00"}],
    })
    now_dt = datetime.now(timezone.utc)
    try:
        for gp, code in (("READ_ONLY", "SUBSCRIPTION_GRACE_READ_ONLY"), ("BLOCK_BILLING", "SUBSCRIPTION_GRACE_BILLING_BLOCKED"), ("LOCKED", "SUBSCRIPTION_INACTIVE")):
            with db.transaction() as conn:
                with conn.cursor() as cur:
                    cur.execute("UPDATE school_subscriptions SET status = 'GRACE', grace_policy = %s, ends_at = %s, grace_ends_at = %s WHERE id = %s;", (gp, now_dt - timedelta(hours=1), now_dt + timedelta(days=2), env["sub_id_a"]))
            r = _confirm(env["client"], env["tokens"]["cashier_1"], pd)
            assert r.status_code == 403 and r.get_json()["error"]["code"] == code
    finally:
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE school_subscriptions SET status = 'ACTIVE', grace_policy = 'READ_ONLY', ends_at = %s, grace_ends_at = NULL WHERE id = %s;", (now_dt + timedelta(days=365), env["sub_id_a"]))


def test_fcollect_33_correct_family_payment_history(step9d4_env):
    env = step9d4_env
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_prev"], amount=Decimal("111.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("222.00"))
    pd = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "333.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "111.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "222.00"}],
    })
    col = _confirm(env["client"], env["tokens"]["cashier_1"], pd).get_json()["data"]
    pid = col["payment_id"]
    pno = col["payment_no"]

    rl = env["client"].get(f"/api/erp/payments?payment_no={pno}&academic_year_id={env['ay_prev']}", headers=_h(env["tokens"]["admin_a"]))
    assert rl.status_code == 200
    plist = rl.get_json()["data"]["payments"]
    assert len(plist) == 1
    assert plist[0]["is_family_payment"] is True
    assert plist[0]["payer_guardian"]["guardian_id"] == env["g_two"]
    assert plist[0]["receipt"]["receipt_no"] == col["receipt_no"]

    rdet = env["client"].get(f"/api/erp/payments/{pid}", headers=_h(env["tokens"]["admin_a"]))
    assert rdet.status_code == 200 and len(rdet.get_json()["data"]["allocations"]) == 2


def test_fcollect_34_correct_student_specific_payment_history(step9d4_env):
    env = step9d4_env
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("125.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("375.00"))
    pd = _preview_family(env, env["tokens"]["admin_a"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "500.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "125.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "375.00"}],
    })
    pno = _confirm(env["client"], env["tokens"]["admin_a"], pd).get_json()["data"]["payment_no"]

    rs1 = env["client"].get(f"/api/erp/payments/students/{env['s1']}/history?payment_no={pno}", headers=_h(env["tokens"]["admin_a"]))
    rs2 = env["client"].get(f"/api/erp/payments/students/{env['s2']}/history?payment_no={pno}", headers=_h(env["tokens"]["admin_a"]))
    assert rs1.status_code == 200 and rs2.status_code == 200
    p1 = rs1.get_json()["data"]["payments"][0]
    p2 = rs2.get_json()["data"]["payments"][0]
    assert p1["total_received_amount"] == "500.00" and p1["student_allocated_amount"] == "125.00" and p1["is_shared_family_collection"] is True
    assert p2["total_received_amount"] == "500.00" and p2["student_allocated_amount"] == "375.00" and p2["is_shared_family_collection"] is True


def test_fcollect_35_cashier_history_isolation(step9d4_env):
    env = step9d4_env
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    pd_c1 = _preview_family(env, env["tokens"]["cashier_1"], {
        "is_family_payment": True, "payer_guardian_id": env["g_two"], "payment_mode": "CASH", "total_amount": "200.00",
        "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "100.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "100.00"}],
    })
    c1_col = _confirm(env["client"], env["tokens"]["cashier_1"], pd_c1).get_json()["data"]
    pid1 = c1_col["payment_id"]

    # cashier_2 cannot view cashier_1's family payment detail or allocations (404) or use ?cashier_id= (403)
    assert env["client"].get(f"/api/erp/payments/{pid1}", headers=_h(env["tokens"]["cashier_2"])).status_code == 404
    assert env["client"].get(f"/api/erp/payments/{pid1}/allocations", headers=_h(env["tokens"]["cashier_2"])).status_code == 404
    assert env["client"].get(f"/api/erp/payments?cashier_id={env['cashier_1_id']}", headers=_h(env["tokens"]["cashier_2"])).status_code == 403
    assert env["client"].get(f"/api/erp/payments?payment_no={c1_col['payment_no']}", headers=_h(env["tokens"]["cashier_2"])).get_json()["data"]["payments"] == []
    assert env["client"].get(f"/api/erp/payments/{pid1}", headers=_h(env["tokens"]["admin_a"])).status_code == 200


def test_fcollect_36_zero_advance_credit_creation_or_utilization(step9d4_env):
    with step9d4_env["app"].extensions["db"].connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT (SELECT COUNT(*) FROM student_advance_credits WHERE school_id = %s), (SELECT COUNT(*) FROM advance_credit_applications WHERE school_id = %s);",
                (step9d4_env["sch_a"], step9d4_env["sch_a"]),
            )
            assert cur.fetchone() == (0, 0)


def test_fcollect_37_existing_single_student_confirmation_compatibility(step9d4_env):
    env = step9d4_env
    i_single = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("175.00"), enrollment_id=env["enr_s1"])
    pd = _preview_family(env, env["tokens"]["cashier_1"], {
        "student_id": env["s1"], "payment_mode": "CASH", "total_amount": "175.00",
        "allocations": [{"invoice_id": i_single, "amount": "175.00"}],
    })
    r = _confirm(env["client"], env["tokens"]["cashier_1"], pd)
    assert r.status_code == 201 and r.get_json()["data"]["total_received_amount"] == "175.00"
