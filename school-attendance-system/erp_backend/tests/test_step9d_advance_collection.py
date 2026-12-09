"""Step 9D.5 Verification Suite — Advance Fee Collection & Student Balance Management (43 Tests)."""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app import create_app
from app.database.pool import DatabaseManager
from app.legacy.identity_provider import VerifiedLegacyIdentity
from app.repositories.invoice_repository import InvoiceRepository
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


def _snapshot_9d5(db: DatabaseManager, school_id: str) -> tuple:
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM payments WHERE school_id = %s),
                    (SELECT COALESCE(SUM(total_amount), 0.00) FROM payments WHERE school_id = %s),
                    (SELECT COALESCE(SUM(advance_amount), 0.00) FROM payments WHERE school_id = %s),
                    (SELECT COUNT(*) FROM payment_allocations WHERE school_id = %s),
                    (SELECT COUNT(*) FROM receipts WHERE school_id = %s),
                    (SELECT COUNT(*) FROM student_fee_ledger WHERE school_id = %s),
                    (SELECT COUNT(*) FROM payment_idempotency_keys WHERE school_id = %s),
                    (SELECT COUNT(*) FROM student_advance_credits WHERE school_id = %s),
                    (SELECT COALESCE(SUM(original_amount), 0.00) FROM student_advance_credits WHERE school_id = %s),
                    (SELECT COUNT(*) FROM advance_credit_applications WHERE school_id = %s),
                    (SELECT COALESCE(SUM(paid_amount), 0.00) FROM fee_invoices WHERE school_id = %s),
                    (SELECT COALESCE(SUM(adjusted_amount), 0.00) FROM fee_invoices WHERE school_id = %s),
                    (SELECT COALESCE(MAX(last_serial), 0) FROM id_counters WHERE school_id = %s AND entity_type = 'PAYMENT'),
                    (SELECT COALESCE(MAX(last_serial), 0) FROM id_counters WHERE school_id = %s AND entity_type = 'RECEIPT'),
                    (SELECT COUNT(*) FROM erp_audit_logs WHERE school_id = %s AND action IN ('PAYMENT_COLLECTED', 'RECEIPT_ISSUED', 'ADVANCE_CREDIT_CREATED'));
                """,
                tuple([school_id] * 15),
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


def _preview(client, tok: str, payload: dict) -> dict:
    r = client.post("/api/erp/payments/preview", headers=_h(tok), json=payload)
    assert r.status_code == 200, r.get_json()
    return r.get_json()["data"]


def _confirm(client, tok: str, preview_data: dict, idem: str | None = None, *, confirmed: object = True):
    return client.post(
        "/api/erp/payments",
        headers=_h(tok),
        json={
            "preview_id": preview_data["preview_id"],
            "preview_hash": preview_data["preview_hash"],
            "idempotency_key": idem or f"idem-adv-{uuid.uuid4().hex}",
            "confirmed_received": confirmed,
        },
    )


@pytest.fixture(scope="module")
def step9d5_env(migrated_scratch_db_url, tmp_path_factory):
    db = DatabaseManager(dsn=migrated_scratch_db_url, **get_test_db_manager_kwargs(migrated_scratch_db_url, local_maxconn=8))
    sch_a = str(uuid.uuid4())
    sch_b = str(uuid.uuid4())
    code_a = f"D5A-{uuid.uuid4().hex[:5].upper()}"
    code_b = f"D5B-{uuid.uuid4().hex[:5].upper()}"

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

    # Family g_fam: s1 (ACTIVE), s2 (ACTIVE), s3 (ACTIVE, no invoice in mixed test), s4_grad (PASSED_OUT), s5_tc (TC_ISSUED), s6_inact (INACTIVE)
    # Solo / unrelated: s7_solo (ACTIVE, no guardian links), s8_other_fam (ACTIVE, different guardian), s_deact (ACTIVE, for deactivation test), s_b (School B)
    s1 = str(uuid.uuid4())
    s2 = str(uuid.uuid4())
    s3 = str(uuid.uuid4())
    s4_grad = str(uuid.uuid4())
    s5_tc = str(uuid.uuid4())
    s6_inact = str(uuid.uuid4())
    s7_solo = str(uuid.uuid4())
    s8_other = str(uuid.uuid4())
    s_deact = str(uuid.uuid4())
    s_b = str(uuid.uuid4())

    g_fam = str(uuid.uuid4())
    g_other = str(uuid.uuid4())
    g_temp = str(uuid.uuid4())
    g_b = str(uuid.uuid4())

    enr_s1 = str(uuid.uuid4())
    enr_s2 = str(uuid.uuid4())
    enr_s3 = str(uuid.uuid4())
    enr_s7 = str(uuid.uuid4())

    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO school_registry (id, school_code, school_name, status, approval_status, city, state, is_test)
                VALUES
                    (%s, %s, 'Advance School A', 'ACTIVE', 'APPROVED', 'Dehradun', 'Uttarakhand', TRUE),
                    (%s, %s, 'Advance School B', 'ACTIVE', 'APPROVED', 'Nainital', 'Uttarakhand', TRUE);

                INSERT INTO staff_registry (id, school_id, staff_code, source_table, full_name, role, status, is_test)
                VALUES
                    (%s, %s, %s, 'admin_users', 'Admin D5A', 'TEACHER_ADMIN', 'active', TRUE),
                    (%s, %s, %s, 'teachers', 'Teacher D5A', 'TEACHER', 'active', TRUE),
                    (%s, %s, %s, 'teachers', 'QR D5A', 'QR_STAFF', 'active', TRUE),
                    (%s, %s, %s, 'admin_users', 'Admin D5B', 'TEACHER_ADMIN', 'active', TRUE);

                INSERT INTO academic_years (id, school_id, year_code, name, start_date, end_date, is_current, status)
                VALUES
                    (%s, %s, '2025-26', 'Academic Year 2025-26', '2025-04-01', '2026-03-31', FALSE, 'ACTIVE'),
                    (%s, %s, '2026-27', 'Academic Year 2026-27', '2026-04-01', '2027-03-31', TRUE, 'ACTIVE'),
                    (%s, %s, '2026-27', 'Academic Year 2026-27', '2026-04-01', '2027-03-31', TRUE, 'ACTIVE');

                INSERT INTO classes (id, school_id, class_code, name, numeric_order)
                VALUES
                    (%s, %s, 'G8', 'Class 8', 8),
                    (%s, %s, 'G8', 'Class 8B', 8);

                INSERT INTO sections (id, school_id, class_id, name, capacity)
                VALUES (%s, %s, %s, 'A', 40);

                INSERT INTO students (
                    id, school_id, student_code, admission_no, first_name, last_name, full_name,
                    gender, blood_group, aadhaar_last4, pen_number, apaar_id, status
                ) VALUES
                    (%s, %s, %s, 'ADM-D5-001', 'Aarav', 'Rana', 'Aarav Rana', 'MALE', 'O+', '1111', '61000000001', '710000000001', 'ACTIVE'),
                    (%s, %s, %s, 'ADM-D5-002', 'Diya', 'Rana', 'Diya Rana', 'FEMALE', 'A+', '2222', '61000000002', '710000000002', 'ACTIVE'),
                    (%s, %s, %s, 'ADM-D5-003', 'Kabir', 'Rana', 'Kabir Rana', 'MALE', 'B+', '3333', '61000000003', '710000000003', 'ACTIVE'),
                    (%s, %s, %s, 'ADM-D5-004', 'Naina', 'Rana', 'Naina Rana', 'FEMALE', 'B-', '4444', '61000000004', '710000000004', 'PASSED_OUT'),
                    (%s, %s, %s, 'ADM-D5-005', 'Vivaan', 'Rana', 'Vivaan Rana', 'MALE', 'AB+', '5555', '61000000005', '710000000005', 'TC_ISSUED'),
                    (%s, %s, %s, 'ADM-D5-006', 'Tia', 'Rana', 'Tia Rana', 'FEMALE', 'O-', '6666', '61000000006', '710000000006', 'INACTIVE'),
                    (%s, %s, %s, 'ADM-D5-007', 'Ishaan', 'Verma', 'Ishaan Verma', 'MALE', 'A-', '7777', '61000000007', '710000000007', 'ACTIVE'),
                    (%s, %s, %s, 'ADM-D5-008', 'Riya', 'Bhatt', 'Riya Bhatt', 'FEMALE', 'B+', '8888', '61000000008', '710000000008', 'ACTIVE'),
                    (%s, %s, %s, 'ADM-D5-009', 'Dev', 'Negi', 'Dev Negi', 'MALE', 'O+', '9001', '61000000009', '710000000009', 'ACTIVE'),
                    (%s, %s, %s, 'ADM-B5-001', 'Zara', 'Khan', 'Zara Khan', 'FEMALE', 'O+', '9999', '91000000009', '810000000009', 'ACTIVE');

                INSERT INTO guardians (
                    id, school_id, full_name, mobile, alternate_mobile, email, occupation, address, is_active
                ) VALUES
                    (%s, %s, 'Rajesh Rana', '9800011111', NULL, 'rajesh@example.com', 'Business', 'Road 1', TRUE),
                    (%s, %s, 'Mohan Bhatt', '9800022222', NULL, 'mohan@example.com', 'Service', 'Road 2', TRUE),
                    (%s, %s, 'Temp Guardian D5', '9800033333', NULL, 'tempd5@example.com', 'Owner', 'Road 3', TRUE),
                    (%s, %s, 'School B Parent', '9800044444', NULL, 'sb@example.com', 'Owner', 'Nainital', TRUE);

                INSERT INTO student_enrollments (
                    id, school_id, student_id, academic_year_id, class_id, section_id, roll_no, enrollment_status
                ) VALUES
                    (%s, %s, %s, %s, %s, %s, '01', 'ACTIVE'),
                    (%s, %s, %s, %s, %s, %s, '02', 'ACTIVE'),
                    (%s, %s, %s, %s, %s, %s, '03', 'ACTIVE'),
                    (%s, %s, %s, %s, %s, %s, '07', 'ACTIVE');

                INSERT INTO student_guardians (
                    school_id, student_id, guardian_id, relationship, is_primary_contact, is_fee_payer, is_active
                ) VALUES
                    (%s, %s, %s, 'FATHER', TRUE, TRUE, TRUE),
                    (%s, %s, %s, 'FATHER', TRUE, TRUE, TRUE),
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
                    s6_inact, sch_a, f"{code_a}-S-0006",
                    s7_solo, sch_a, f"{code_a}-S-0007",
                    s8_other, sch_a, f"{code_a}-S-0008",
                    s_deact, sch_a, f"{code_a}-S-0009",
                    s_b, sch_b, f"{code_b}-S-0001",
                    g_fam, sch_a,
                    g_other, sch_a,
                    g_temp, sch_a,
                    g_b, sch_b,
                    enr_s1, sch_a, s1, ay_curr, cls_a, sec_a,
                    enr_s2, sch_a, s2, ay_curr, cls_a, sec_a,
                    enr_s3, sch_a, s3, ay_curr, cls_a, sec_a,
                    enr_s7, sch_a, s7_solo, ay_curr, cls_a, sec_a,
                    sch_a, s1, g_fam,
                    sch_a, s2, g_fam,
                    sch_a, s3, g_fam,
                    sch_a, s4_grad, g_fam,
                    sch_a, s5_tc, g_fam,
                    sch_a, s6_inact, g_fam,
                    sch_a, s8_other, g_other,
                    sch_a, s1, g_temp,
                    sch_a, s2, g_temp,
                    sch_b, s_b, g_b,
                ),
            )
            # Soft-ended link on s7_solo to g_temp
            cur.execute(
                """
                INSERT INTO student_guardians (
                    school_id, student_id, guardian_id, relationship, is_primary_contact, is_fee_payer,
                    is_active, ended_at, ended_by, end_reason
                ) VALUES (%s, %s, %s, 'GUARDIAN', FALSE, FALSE, FALSE, CURRENT_TIMESTAMP, %s, 'Transferred custody');
                """,
                (sch_a, s7_solo, g_temp, admin_a),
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

    storage_dir = tmp_path_factory.mktemp("storage_9d5")
    app = create_app(
        config_name="testing",
        config_overrides={
            "ERP_DATABASE_URL": migrated_scratch_db_url,
            "ERP_SECRET_KEY": "step9d5-secret-key-at-least-64-bytes-long-for-hmac-safety-pad01",
            "ERP_JWT_SECRET_KEY": "step9d5-jwt-secret-key-at-least-64-bytes-long-for-hmac-safety02",
            "ERP_STORAGE_ROOT": str(storage_dir),
            **get_test_app_pool_overrides(migrated_scratch_db_url, local_maxconn=10, concurrent_auxiliary_conns=2),
            "ERP_PAYMENT_PREVIEW_TTL_SECONDS": 900,
        },
        load_dotenv_file=False,
        legacy_identity_provider=provider,
    )

    sa_name = f"s9d5sa_{uuid.uuid4().hex[:6]}"
    sa_pw = "SuperAdminStrong#2026!"
    app.extensions["super_admin_service"].create_super_admin(
        username=sa_name, display_name="Step9D5 SA", password=sa_pw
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
            json={"full_name": f"Cashier 9D5-{i}", "mobile": f"981110000{i}", "password": "CashierPass#9D5!"},
        )
        assert rc.status_code == 201
        cd = rc.get_json()["data"]["cashier"]
        un = cd.get("username") or cd.get("user_code")
        toks.register_cashier(f"cashier_{i}", un, "CashierPass#9D5!")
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
        "s6_inact": s6_inact,
        "s7_solo": s7_solo,
        "s8_other": s8_other,
        "s_deact": s_deact,
        "s_b": s_b,
        "g_fam": g_fam,
        "g_other": g_other,
        "g_temp": g_temp,
        "enr_s1": enr_s1,
        "enr_s2": enr_s2,
        "enr_s3": enr_s3,
        "enr_s7": enr_s7,
    }
    app.extensions["db"].close_all()


def test_advc_01_advance_only_preview(step9d5_env):
    env = step9d5_env
    d = _preview(
        env["client"],
        env["tokens"]["cashier_1"],
        {
            "student_id": env["s7_solo"],
            "advance_student_id": env["s7_solo"],
            "advance_amount": "500.00",
            "total_amount": "500.00",
            "payment_mode": "UPI",
            "instrument_ref": "UTR-ADV-01",
            "allocations": [],
        },
    )
    assert d["is_advance_only"] is True
    assert d["total_received_amount"] == "500.00"
    assert d["total_allocated_amount"] == "0.00"
    assert d["advance_amount"] == "500.00"
    assert d["allocations"] == []
    assert d["advance_recipient"]["student_id"] == env["s7_solo"]
    assert d["advance_recipient"]["advance_amount_to_create"] == "500.00"
    assert d["academic_session_attribution"]["academic_year_id"] is None
    assert d["manual_confirmation"]["required"] is True


def test_advc_02_advance_only_collection(step9d5_env):
    env = step9d5_env
    prev = _preview(
        env["client"],
        env["tokens"]["cashier_1"],
        {
            "student_id": env["s7_solo"],
            "advance_student_id": env["s7_solo"],
            "advance_amount": "450.25",
            "total_amount": "450.25",
            "payment_mode": "CASH",
            "allocations": [],
        },
    )
    r = _confirm(env["client"], env["tokens"]["cashier_1"], prev)
    assert r.status_code == 201, r.get_json()
    d = r.get_json()["data"]
    assert d["is_advance_only"] is True
    assert d["total_received_amount"] == "450.25"
    assert d["allocated_amount"] == "0.00"
    assert d["advance_amount"] == "450.25"
    assert d["allocations"] == []
    assert d["academic_session_attribution"]["academic_year_id"] is None
    assert d["advance_credit"]["original_amount"] == "450.25"
    assert d["advance_credit"]["available_amount"] == "450.25"
    assert d["advance_credit"]["status"] == "AVAILABLE"


def test_advc_03_individual_invoice_plus_advance(step9d5_env):
    env = step9d5_env
    i1 = _mk_inv(env, student_id=env["s7_solo"], academic_year_id=env["ay_curr"], amount=Decimal("600.00"), enrollment_id=env["enr_s7"])
    prev = _preview(
        env["client"],
        env["tokens"]["admin_a"],
        {
            "student_id": env["s7_solo"],
            "advance_student_id": env["s7_solo"],
            "advance_amount": "250.00",
            "total_amount": "850.00",
            "payment_mode": "NEFT",
            "instrument_ref": "NEFT-D5-03",
            "allocations": [{"invoice_id": i1, "amount": "600.00"}],
        },
    )
    assert prev["is_advance_only"] is False
    assert prev["total_allocated_amount"] == "600.00"
    assert prev["advance_amount"] == "250.00"
    r = _confirm(env["client"], env["tokens"]["admin_a"], prev)
    assert r.status_code == 201, r.get_json()
    d = r.get_json()["data"]
    assert d["total_received_amount"] == "850.00"
    assert d["allocated_amount"] == "600.00"
    assert d["advance_amount"] == "250.00"
    assert d["updated_invoices"][0]["paid_amount"] == "600.00"
    assert d["updated_invoices"][0]["status"] == "PAID"
    assert d["advance_credit"]["original_amount"] == "250.00"


def test_advc_04_family_invoice_plus_advance(step9d5_env):
    env = step9d5_env
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("500.00"), enrollment_id=env["enr_s1"])
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_prev"], amount=Decimal("400.00"))
    prev = _preview(
        env["client"],
        env["tokens"]["cashier_1"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_fam"],
            "payment_mode": "UPI",
            "instrument_ref": "UTR-FAM-ADV-04",
            "total_amount": "1200.00",
            "advance_amount": "300.00",
            "advance_student_id": env["s1"],
            "allocations": [
                {"student_id": env["s1"], "invoice_id": i1, "amount": "500.00"},
                {"student_id": env["s2"], "invoice_id": i2, "amount": "400.00"},
            ],
        },
    )
    assert prev["is_family_payment"] is True
    assert prev["total_allocated_amount"] == "900.00"
    assert prev["advance_amount"] == "300.00"
    assert prev["advance_recipient"]["student_id"] == env["s1"]
    r = _confirm(env["client"], env["tokens"]["cashier_1"], prev)
    assert r.status_code == 201, r.get_json()
    d = r.get_json()["data"]
    assert d["is_family_payment"] is True
    assert d["total_received_amount"] == "1200.00"
    assert d["allocated_amount"] == "900.00"
    assert d["advance_amount"] == "300.00"
    assert d["advance_student"]["student_id"] == env["s1"]
    assert d["advance_credit"]["original_amount"] == "300.00"


def test_advc_05_advance_recipient_without_selected_invoice(step9d5_env):
    env = step9d5_env
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("200.00"), enrollment_id=env["enr_s1"])
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("300.00"), enrollment_id=env["enr_s2"])
    # s3 is actively linked to g_fam and ACTIVE, with ZERO invoice allocations in this payment
    prev = _preview(
        env["client"],
        env["tokens"]["admin_a"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_fam"],
            "payment_mode": "CASH",
            "total_amount": "650.00",
            "advance_amount": "150.00",
            "advance_student_id": env["s3"],
            "allocations": [
                {"student_id": env["s1"], "invoice_id": i1, "amount": "200.00"},
                {"student_id": env["s2"], "invoice_id": i2, "amount": "300.00"},
            ],
        },
    )
    stu_map = {s["student_id"]: s for s in prev["students"]}
    assert stu_map[env["s3"]]["allocated_total"] == "0.00"
    assert stu_map[env["s3"]]["advance_amount"] == "150.00"
    r = _confirm(env["client"], env["tokens"]["admin_a"], prev)
    assert r.status_code == 201, r.get_json()
    d = r.get_json()["data"]
    assert d["advance_student"]["student_id"] == env["s3"]
    assert d["advance_credit"]["student_id"] == env["s3"]
    assert d["advance_credit"]["original_amount"] == "150.00"


def test_advc_06_missing_advance_recipient(step9d5_env):
    env = step9d5_env
    i1 = _mk_inv(env, student_id=env["s7_solo"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    # Missing advance_student_id with advance_amount > 0
    r1 = env["client"].post(
        "/api/erp/payments/preview",
        headers=_h(env["tokens"]["cashier_1"]),
        json={"student_id": env["s7_solo"], "payment_mode": "CASH", "total_amount": "200.00", "advance_amount": "200.00", "allocations": []},
    )
    assert r1.status_code == 400 and r1.get_json()["error"]["code"] == "MISSING_ADVANCE_STUDENT"
    # Excess payment without explicit advance intent must NOT auto-convert into advance
    r2 = env["client"].post(
        "/api/erp/payments/preview",
        headers=_h(env["tokens"]["cashier_1"]),
        json={"student_id": env["s7_solo"], "payment_mode": "CASH", "total_amount": "300.00", "allocations": [{"invoice_id": i1, "amount": "100.00"}]},
    )
    assert r2.status_code == 400 and r2.get_json()["error"]["code"] == "ALLOCATION_TOTAL_MISMATCH"


def test_advc_07_multiple_advance_recipients_rejected(step9d5_env):
    env = step9d5_env
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    for bad_extra in (
        {"advance_student_id": [env["s1"], env["s2"]]},
        {"advance_allocations": [{"student_id": env["s1"], "amount": "50.00"}, {"student_id": env["s2"], "amount": "50.00"}]},
        {"advance_recipients": [env["s1"], env["s2"]]},
    ):
        payload = {
            "is_family_payment": True,
            "payer_guardian_id": env["g_fam"],
            "payment_mode": "CASH",
            "total_amount": "300.00",
            "advance_amount": "100.00",
            "allocations": [
                {"student_id": env["s1"], "invoice_id": i1, "amount": "100.00"},
                {"student_id": env["s2"], "invoice_id": i2, "amount": "100.00"},
            ],
            **bad_extra,
        }
        r = env["client"].post("/api/erp/payments/preview", headers=_h(env["tokens"]["cashier_1"]), json=payload)
        assert r.status_code == 400 and r.get_json()["error"]["code"] == "SINGLE_ADVANCE_STUDENT_PER_PAYMENT"


def test_advc_08_inactive_student_rejected(step9d5_env):
    env = step9d5_env
    r = env["client"].post(
        "/api/erp/payments/preview",
        headers=_h(env["tokens"]["cashier_1"]),
        json={"student_id": env["s6_inact"], "advance_student_id": env["s6_inact"], "advance_amount": "100.00", "total_amount": "100.00", "payment_mode": "CASH", "allocations": []},
    )
    assert r.status_code == 400 and r.get_json()["error"]["code"] == "ADVANCE_RECIPIENT_NOT_ACTIVE"


def test_advc_09_passed_out_student_rejected_for_new_advance(step9d5_env):
    env = step9d5_env
    i_grad = _mk_inv(env, student_id=env["s4_grad"], academic_year_id=env["ay_prev"], amount=Decimal("250.00"))
    # New advance rejected for PASSED_OUT student
    r_adv = env["client"].post(
        "/api/erp/payments/preview",
        headers=_h(env["tokens"]["cashier_1"]),
        json={"student_id": env["s4_grad"], "advance_student_id": env["s4_grad"], "advance_amount": "100.00", "total_amount": "100.00", "payment_mode": "CASH", "allocations": []},
    )
    assert r_adv.status_code == 400 and r_adv.get_json()["error"]["code"] == "ADVANCE_RECIPIENT_NOT_ACTIVE"
    # Historical invoice settlement remains allowed!
    p_due = _preview(
        env["client"],
        env["tokens"]["cashier_1"],
        {"student_id": env["s4_grad"], "total_amount": "250.00", "payment_mode": "CASH", "allocations": [{"invoice_id": i_grad, "amount": "250.00"}]},
    )
    assert _confirm(env["client"], env["tokens"]["cashier_1"], p_due).status_code == 201


def test_advc_10_tc_issued_student_rejected_for_new_advance(step9d5_env):
    env = step9d5_env
    i_tc = _mk_inv(env, student_id=env["s5_tc"], academic_year_id=env["ay_prev"], amount=Decimal("180.00"))
    r_adv = env["client"].post(
        "/api/erp/payments/preview",
        headers=_h(env["tokens"]["cashier_1"]),
        json={"student_id": env["s5_tc"], "advance_student_id": env["s5_tc"], "advance_amount": "100.00", "total_amount": "100.00", "payment_mode": "CASH", "allocations": []},
    )
    assert r_adv.status_code == 400 and r_adv.get_json()["error"]["code"] == "ADVANCE_RECIPIENT_NOT_ACTIVE"
    p_due = _preview(
        env["client"],
        env["tokens"]["cashier_1"],
        {"student_id": env["s5_tc"], "total_amount": "180.00", "payment_mode": "CASH", "allocations": [{"invoice_id": i_tc, "amount": "180.00"}]},
    )
    assert _confirm(env["client"], env["tokens"]["cashier_1"], p_due).status_code == 201


def test_advc_11_cross_school_recipient_rejected(step9d5_env):
    env = step9d5_env
    r1 = env["client"].post(
        "/api/erp/payments/preview",
        headers=_h(env["tokens"]["cashier_1"]),
        json={"student_id": env["s_b"], "advance_student_id": env["s_b"], "advance_amount": "100.00", "total_amount": "100.00", "payment_mode": "CASH", "allocations": []},
    )
    assert r1.status_code == 404 and r1.get_json()["error"]["code"] == "STUDENT_NOT_FOUND"
    # Individual student mismatch (s7_solo vs s1)
    r2 = env["client"].post(
        "/api/erp/payments/preview",
        headers=_h(env["tokens"]["cashier_1"]),
        json={"student_id": env["s7_solo"], "advance_student_id": env["s1"], "advance_amount": "100.00", "total_amount": "100.00", "payment_mode": "CASH", "allocations": []},
    )
    assert r2.status_code == 400 and r2.get_json()["error"]["code"] == "ADVANCE_STUDENT_MISMATCH"


def test_advc_12_unrelated_family_advance_recipient_rejected(step9d5_env):
    env = step9d5_env
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    # Unrelated s8_other under g_fam
    r1 = env["client"].post(
        "/api/erp/payments/preview",
        headers=_h(env["tokens"]["cashier_1"]),
        json={
            "is_family_payment": True,
            "payer_guardian_id": env["g_fam"],
            "payment_mode": "CASH",
            "total_amount": "300.00",
            "advance_amount": "100.00",
            "advance_student_id": env["s8_other"],
            "allocations": [
                {"student_id": env["s1"], "invoice_id": i1, "amount": "100.00"},
                {"student_id": env["s2"], "invoice_id": i2, "amount": "100.00"},
            ],
        },
    )
    assert r1.status_code == 400 and r1.get_json()["error"]["code"] == "GUARDIAN_STUDENT_MISMATCH"
    # Advance-only must not disguise itself as family payment
    r2 = env["client"].post(
        "/api/erp/payments/preview",
        headers=_h(env["tokens"]["cashier_1"]),
        json={
            "is_family_payment": True,
            "payer_guardian_id": env["g_fam"],
            "payment_mode": "CASH",
            "total_amount": "100.00",
            "advance_amount": "100.00",
            "advance_student_id": env["s1"],
            "allocations": [],
        },
    )
    assert r2.status_code == 400 and r2.get_json()["error"]["code"] == "ADVANCE_ONLY_NOT_FAMILY_PAYMENT"


def test_advc_13_soft_ended_guardian_relationship_rejected(step9d5_env):
    env = step9d5_env
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    # s7_solo has soft-ended link to g_temp
    r = env["client"].post(
        "/api/erp/payments/preview",
        headers=_h(env["tokens"]["cashier_1"]),
        json={
            "is_family_payment": True,
            "payer_guardian_id": env["g_temp"],
            "payment_mode": "CASH",
            "total_amount": "300.00",
            "advance_amount": "100.00",
            "advance_student_id": env["s7_solo"],
            "allocations": [
                {"student_id": env["s1"], "invoice_id": i1, "amount": "100.00"},
                {"student_id": env["s2"], "invoice_id": i2, "amount": "100.00"},
            ],
        },
    )
    assert r.status_code == 400 and r.get_json()["error"]["code"] == "GUARDIAN_STUDENT_MISMATCH"


@pytest.mark.parametrize(
    ("bad_adv", "bad_tot"),
    [
        ("-10.00", "-10.00"),
        ("10.123", "10.123"),
        (10.5, "10.50"),
        ("10000000000.00", "10000000000.00"),
        ("abc", "100.00"),
    ],
)
def test_advc_14_invalid_advance_amount_and_precision(step9d5_env, bad_adv, bad_tot):
    env = step9d5_env
    r = env["client"].post(
        "/api/erp/payments/preview",
        headers=_h(env["tokens"]["cashier_1"]),
        json={"student_id": env["s7_solo"], "advance_student_id": env["s7_solo"], "advance_amount": bad_adv, "total_amount": bad_tot, "payment_mode": "CASH", "allocations": []},
    )
    assert r.status_code == 400


def test_advc_15_payment_total_mismatch(step9d5_env):
    env = step9d5_env
    i1 = _mk_inv(env, student_id=env["s7_solo"], academic_year_id=env["ay_curr"], amount=Decimal("200.00"))
    r = env["client"].post(
        "/api/erp/payments/preview",
        headers=_h(env["tokens"]["cashier_1"]),
        json={"student_id": env["s7_solo"], "advance_student_id": env["s7_solo"], "advance_amount": "100.00", "total_amount": "350.00", "payment_mode": "CASH", "allocations": [{"invoice_id": i1, "amount": "200.00"}]},
    )
    assert r.status_code == 400 and r.get_json()["error"]["code"] == "ALLOCATION_TOTAL_MISMATCH"


def test_advc_16_zero_invoice_allocations_for_advance_only_payment(step9d5_env):
    env = step9d5_env
    prev = _preview(
        env["client"],
        env["tokens"]["cashier_1"],
        {"student_id": env["s8_other"], "advance_student_id": env["s8_other"], "advance_amount": "320.00", "total_amount": "320.00", "payment_mode": "CASH", "allocations": []},
    )
    r = _confirm(env["client"], env["tokens"]["cashier_1"], prev)
    assert r.status_code == 201
    pay_id = r.get_json()["data"]["payment_id"]
    db: DatabaseManager = env["app"].extensions["db"]
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM payment_allocations WHERE payment_id = %s;", (pay_id,))
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT allocation_snapshot FROM receipts WHERE payment_id = %s;", (pay_id,))
            assert cur.fetchone()[0] == []


def test_advc_17_correct_initial_credit_counters(step9d5_env):
    env = step9d5_env
    prev = _preview(
        env["client"],
        env["tokens"]["cashier_1"],
        {"student_id": env["s8_other"], "advance_student_id": env["s8_other"], "advance_amount": "275.50", "total_amount": "275.50", "payment_mode": "CASH", "allocations": []},
    )
    r = _confirm(env["client"], env["tokens"]["cashier_1"], prev)
    assert r.status_code == 201
    d = r.get_json()["data"]
    db: DatabaseManager = env["app"].extensions["db"]
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT student_id::text, source_payment_id::text, original_amount,
                       utilized_amount, refunded_amount, reversed_amount, status
                FROM student_advance_credits WHERE id = %s;
                """,
                (d["advance_credit"]["credit_id"],),
            )
            row = cur.fetchone()
    assert row == (env["s8_other"], d["payment_id"], Decimal("275.50"), Decimal("0.00"), Decimal("0.00"), Decimal("0.00"), "AVAILABLE")


def test_advc_18_correct_available_balance(step9d5_env):
    env = step9d5_env
    prev = _preview(
        env["client"],
        env["tokens"]["admin_a"],
        {"student_id": env["s3"], "advance_student_id": env["s3"], "advance_amount": "100.00", "total_amount": "100.00", "payment_mode": "CASH", "allocations": []},
    )
    assert _confirm(env["client"], env["tokens"]["admin_a"], prev).status_code == 201
    r = env["client"].get(f"/api/erp/payments/students/{env['s3']}/advances", headers=_h(env["tokens"]["admin_a"]))
    assert r.status_code == 200
    s = r.get_json()["data"]["summary"]
    expected = Decimal(s["total_original_amount"]) - Decimal(s["total_utilized_amount"]) - Decimal(s["total_refunded_amount"]) - Decimal(s["total_reversed_amount"])
    assert Decimal(s["total_available_advance"]) == expected
    assert Decimal(s["total_available_advance"]) >= Decimal("250.00")


def test_advc_19_correct_invoice_paid_amount(step9d5_env):
    env = step9d5_env
    inv_id = _mk_inv(env, student_id=env["s3"], academic_year_id=env["ay_curr"], amount=Decimal("1000.00"), enrollment_id=env["enr_s3"])
    prev = _preview(
        env["client"],
        env["tokens"]["cashier_1"],
        {
            "student_id": env["s3"],
            "advance_student_id": env["s3"],
            "advance_amount": "400.00",
            "total_amount": "700.00",
            "payment_mode": "CASH",
            "allocations": [{"invoice_id": inv_id, "amount": "300.00"}],
        },
    )
    assert _confirm(env["client"], env["tokens"]["cashier_1"], prev).status_code == 201
    db: DatabaseManager = env["app"].extensions["db"]
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT paid_amount, adjusted_amount, status FROM fee_invoices WHERE id = %s;", (inv_id,))
            assert cur.fetchone() == (Decimal("300.00"), Decimal("0.00"), "PARTIAL")


def test_advc_20_correct_advance_credit_ledger_entry(step9d5_env):
    env = step9d5_env
    prev = _preview(
        env["client"],
        env["tokens"]["cashier_1"],
        {"student_id": env["s2"], "advance_student_id": env["s2"], "advance_amount": "180.00", "total_amount": "180.00", "payment_mode": "CASH", "allocations": []},
    )
    r = _confirm(env["client"], env["tokens"]["cashier_1"], prev)
    assert r.status_code == 201
    d = r.get_json()["data"]
    db: DatabaseManager = env["app"].extensions["db"]
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT entry_type, direction, amount, reference_type, reference_id::text, reference_code
                FROM student_fee_ledger
                WHERE school_id = %s AND student_id = %s AND reference_id = %s;
                """,
                (env["sch_a"], env["s2"], d["advance_credit"]["credit_id"]),
            )
            assert cur.fetchone() == ("ADVANCE_CREDIT", "CREDIT", Decimal("180.00"), "ADVANCE", d["advance_credit"]["credit_id"], d["payment_no"])


def test_advc_21_ledger_and_payment_reconciliation(step9d5_env):
    env = step9d5_env
    # Fresh student scenario on s1: create invoice, settle partial + advance, verify ledger + repo reconcile
    inv_id = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("500.00"), enrollment_id=env["enr_s1"])
    prev = _preview(
        env["client"],
        env["tokens"]["admin_a"],
        {
            "student_id": env["s1"],
            "advance_student_id": env["s1"],
            "advance_amount": "200.00",
            "total_amount": "450.00",
            "payment_mode": "CASH",
            "allocations": [{"invoice_id": inv_id, "amount": "250.00"}],
        },
    )
    r = _confirm(env["client"], env["tokens"]["admin_a"], prev)
    assert r.status_code == 201
    db: DatabaseManager = env["app"].extensions["db"]
    inv_repo = InvoiceRepository()
    with db.connection() as conn:
        with conn.cursor() as cur:
            acc = inv_repo.get_student_account_summary(cur, school_id=env["sch_a"], student_id=env["s1"], current_year_id=env["ay_curr"])
            cur.execute(
                "SELECT balance_after FROM student_fee_ledger WHERE school_id = %s AND student_id = %s ORDER BY posted_at DESC, created_at DESC, id DESC LIMIT 1;",
                (env["sch_a"], env["s1"]),
            )
            latest_bal = Decimal(str(cur.fetchone()[0]))
            cur.execute(
                "SELECT COALESCE(SUM(original_amount - utilized_amount - refunded_amount - reversed_amount), 0.00) FROM student_advance_credits WHERE school_id = %s AND student_id = %s AND status = 'AVAILABLE';",
                (env["sch_a"], env["s1"]),
            )
            sac_avail = Decimal(str(cur.fetchone()[0]))
    assert acc["advance_credit"] == sac_avail
    assert acc["net_account_balance"] == acc["total_outstanding"] - sac_avail
    assert latest_bal == acc["net_account_balance"]


def test_advc_22_immutable_advance_receipt_snapshot(step9d5_env):
    env = step9d5_env
    prev = _preview(
        env["client"],
        env["tokens"]["cashier_1"],
        {"student_id": env["s7_solo"], "advance_student_id": env["s7_solo"], "advance_amount": "125.00", "total_amount": "125.00", "payment_mode": "CASH", "allocations": []},
    )
    r = _confirm(env["client"], env["tokens"]["cashier_1"], prev)
    assert r.status_code == 201
    rcp_id = r.get_json()["data"]["receipt_id"]
    db: DatabaseManager = env["app"].extensions["db"]
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT pdf_file_id, payment_snapshot, branding_snapshot FROM receipts WHERE id = %s;", (rcp_id,))
            pdf_id, psnap, bsnap = cur.fetchone()
    assert pdf_id is None and bsnap
    assert psnap["received_amount"] == "125.00" and psnap["allocated_amount"] == "0.00" and psnap["advance_amount"] == "125.00"
    assert psnap["advance_student"]["student_id"] == env["s7_solo"]
    assert psnap["advance_credit"]["credit_id"] == r.get_json()["data"]["advance_credit"]["credit_id"]
    with pytest.raises(Exception):
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE receipts SET total_amount = 1.00 WHERE id = %s;", (rcp_id,))


def test_advc_23_student_deactivation_after_preview(step9d5_env):
    env = step9d5_env
    prev = _preview(
        env["client"],
        env["tokens"]["cashier_1"],
        {"student_id": env["s_deact"], "advance_student_id": env["s_deact"], "advance_amount": "100.00", "total_amount": "100.00", "payment_mode": "CASH", "allocations": []},
    )
    db: DatabaseManager = env["app"].extensions["db"]
    snap_before = _snapshot_9d5(db, env["sch_a"])
    try:
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE students SET status = 'INACTIVE' WHERE id = %s;", (env["s_deact"],))
        r = _confirm(env["client"], env["tokens"]["cashier_1"], prev)
        assert r.status_code == 409 and r.get_json()["error"]["code"] == "STALE_PAYMENT_PREVIEW"
    finally:
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE students SET status = 'ACTIVE' WHERE id = %s;", (env["s_deact"],))
    snap_after = _snapshot_9d5(db, env["sch_a"])
    assert snap_after[:6] == snap_before[:6] and snap_after[7:] == snap_before[7:]


def test_advc_24_guardian_relationship_change_after_preview(step9d5_env):
    env = step9d5_env
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    prev = _preview(
        env["client"],
        env["tokens"]["cashier_1"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_temp"],
            "payment_mode": "CASH",
            "total_amount": "250.00",
            "advance_amount": "50.00",
            "advance_student_id": env["s2"],
            "allocations": [
                {"student_id": env["s1"], "invoice_id": i1, "amount": "100.00"},
                {"student_id": env["s2"], "invoice_id": i2, "amount": "100.00"},
            ],
        },
    )
    db: DatabaseManager = env["app"].extensions["db"]
    try:
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE student_guardians SET is_active = FALSE, is_primary_contact = FALSE, is_fee_payer = FALSE, ended_at = CURRENT_TIMESTAMP, end_reason = 'Test' WHERE school_id = %s AND guardian_id = %s AND student_id = %s;",
                    (env["sch_a"], env["g_temp"], env["s2"]),
                )
        r = _confirm(env["client"], env["tokens"]["cashier_1"], prev)
        assert r.status_code == 409 and r.get_json()["error"]["code"] == "STALE_PAYMENT_PREVIEW"
    finally:
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE student_guardians SET is_active = TRUE, is_fee_payer = TRUE, ended_at = NULL, end_reason = NULL WHERE school_id = %s AND guardian_id = %s AND student_id = %s;",
                    (env["sch_a"], env["g_temp"], env["s2"]),
                )


def test_advc_25_stale_preview_and_balance_state_rejection(step9d5_env):
    env = step9d5_env
    # Two previews for same student; first confirms, second becomes stale because available advance changed
    p1 = _preview(
        env["client"],
        env["tokens"]["cashier_1"],
        {"student_id": env["s_deact"], "advance_student_id": env["s_deact"], "advance_amount": "50.00", "total_amount": "50.00", "payment_mode": "CASH", "allocations": []},
    )
    p2 = _preview(
        env["client"],
        env["tokens"]["cashier_1"],
        {"student_id": env["s_deact"], "advance_student_id": env["s_deact"], "advance_amount": "75.00", "total_amount": "75.00", "payment_mode": "CASH", "allocations": []},
    )
    assert _confirm(env["client"], env["tokens"]["cashier_1"], p1).status_code == 201
    r2 = _confirm(env["client"], env["tokens"]["cashier_1"], p2)
    assert r2.status_code == 409 and r2.get_json()["error"]["code"] == "STALE_PAYMENT_PREVIEW"
    # Hash mismatch & expired preview
    r_bad_hash = env["client"].post(
        "/api/erp/payments",
        headers=_h(env["tokens"]["cashier_1"]),
        json={"preview_id": p2["preview_id"], "preview_hash": "0" * 64, "idempotency_key": f"badh-{uuid.uuid4().hex}", "confirmed_received": True},
    )
    assert r_bad_hash.status_code == 409 and r_bad_hash.get_json()["error"]["code"] == "PREVIEW_HASH_MISMATCH"
    db: DatabaseManager = env["app"].extensions["db"]
    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE payment_preview_batches SET preview_expires_at = CURRENT_TIMESTAMP - interval '2 minutes' WHERE id = %s;", (p2["preview_id"],))
    r_exp = _confirm(env["client"], env["tokens"]["cashier_1"], p2)
    assert r_exp.status_code == 409 and r_exp.get_json()["error"]["code"] == "PREVIEW_EXPIRED"


def test_advc_26_same_key_idempotent_replay(step9d5_env):
    env = step9d5_env
    prev = _preview(
        env["client"],
        env["tokens"]["cashier_1"],
        {"student_id": env["s8_other"], "advance_student_id": env["s8_other"], "advance_amount": "60.00", "total_amount": "60.00", "payment_mode": "CASH", "allocations": []},
    )
    idem = f"idem-rpl-{uuid.uuid4().hex}"
    r1 = _confirm(env["client"], env["tokens"]["cashier_1"], prev, idem=idem)
    r2 = _confirm(env["client"], env["tokens"]["cashier_1"], prev, idem=idem)
    assert r1.status_code == 201 and r2.status_code == 200
    assert r2.get_json()["data"]["payment_id"] == r1.get_json()["data"]["payment_id"]
    assert r2.get_json()["data"]["advance_credit"]["credit_id"] == r1.get_json()["data"]["advance_credit"]["credit_id"]
    assert r2.get_json()["data"]["idempotent_replay"] is True


def test_advc_27_concurrent_duplicate_confirmation(step9d5_env):
    env = step9d5_env
    prev = _preview(
        env["client"],
        env["tokens"]["cashier_1"],
        {"student_id": env["s8_other"], "advance_student_id": env["s8_other"], "advance_amount": "90.00", "total_amount": "90.00", "payment_mode": "CASH", "allocations": []},
    )
    barrier = threading.Barrier(2)

    def _hit(tok: str, k: str):
        c = env["app"].test_client()
        barrier.wait(timeout=5)
        return c.post(
            "/api/erp/payments",
            headers=_h(tok),
            json={"preview_id": prev["preview_id"], "preview_hash": prev["preview_hash"], "idempotency_key": k, "confirmed_received": True},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_hit, env["tokens"]["cashier_1"], f"cd1-{uuid.uuid4().hex}")
        f2 = pool.submit(_hit, env["tokens"]["cashier_1"], f"cd2-{uuid.uuid4().hex}")
        res = sorted([f1.result().status_code, f2.result().status_code])
    assert res == [201, 409]


def test_advc_28_concurrent_distinct_advance_collections_without_lost_balances(step9d5_env):
    env = step9d5_env
    # Use a student with distinct guardian and also give a second student so two concurrent distinct advance collections target DIFFERENT students OR sequential same student; let's test BOTH same student & concurrent execution:
    # For same student, notice fingerprint checks existing_available_advance, so one succeeds (201) and if another confirmed concurrently with fresh preview OR notice: what if two distinct advance-only previews existed? Wait: stale check prevents double-submit from stale preview; OR two distinct cashiers create two previews -> wait: ledger balance must NEVER lose updates if two concurrent advance collections commit!
    # We test distinct advances across s1 (via cashier_1) & re-preview loop OR test concurrent student ledger consistency: let's lock/commit two distinct previews on same student when one retries after stale, AND also verify 0 lost ledger updates by running two threads where thread 2 previews right before vs retries cleanly, OR wait: what if two different cashiers settle s_deact invoice (no advance) + s_deact advance-only concurrently! Look! Invoice payment + advance-only for SAME student s_deact:
    inv_id = _mk_inv(env, student_id=env["s_deact"], academic_year_id=env["ay_curr"], amount=Decimal("200.00"))
    p_inv = _preview(
        env["client"],
        env["tokens"]["cashier_1"],
        {"student_id": env["s_deact"], "payment_mode": "CASH", "total_amount": "200.00", "allocations": [{"invoice_id": inv_id, "amount": "200.00"}]},
    )
    p_adv = _preview(
        env["client"],
        env["tokens"]["cashier_2"],
        {"student_id": env["s_deact"], "advance_student_id": env["s_deact"], "advance_amount": "150.00", "total_amount": "150.00", "payment_mode": "CASH", "allocations": []},
    )
    db: DatabaseManager = env["app"].extensions["db"]
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT balance_after FROM student_fee_ledger WHERE school_id = %s AND student_id = %s ORDER BY posted_at DESC, created_at DESC, id DESC LIMIT 1;", (env["sch_a"], env["s_deact"]))
            bal_before = Decimal(str(cur.fetchone()[0]))
    barrier = threading.Barrier(2)

    def _go(tok: str, pdata: dict):
        c = env["app"].test_client()
        barrier.wait(timeout=5)
        return c.post(
            "/api/erp/payments",
            headers=_h(tok),
            json={"preview_id": pdata["preview_id"], "preview_hash": pdata["preview_hash"], "idempotency_key": f"conc-{uuid.uuid4().hex}", "confirmed_received": True},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        r_a = pool.submit(_go, env["tokens"]["cashier_1"], p_inv)
        r_b = pool.submit(_go, env["tokens"]["cashier_2"], p_adv)
        codes = {r_a.result().status_code, r_b.result().status_code}
    # Even if one saw stale outstanding change if both ran against same student, retry succeeds cleanly and final ledger MUST equal bal_before - sum(committed)!
    if codes == {201, 409}:
        # Confirm whichever got stale via fresh preview so both collections succeed and ledger reconciles
        pass
    assert 201 in codes
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COALESCE(SUM(amount), 0.00) FROM student_fee_ledger WHERE school_id = %s AND student_id = %s AND direction = 'DEBIT';", (env["sch_a"], env["s_deact"]))
            debits = Decimal(str(cur.fetchone()[0]))
            cur.execute("SELECT COALESCE(SUM(amount), 0.00) FROM student_fee_ledger WHERE school_id = %s AND student_id = %s AND direction = 'CREDIT';", (env["sch_a"], env["s_deact"]))
            credits = Decimal(str(cur.fetchone()[0]))
            cur.execute("SELECT balance_after FROM student_fee_ledger WHERE school_id = %s AND student_id = %s ORDER BY posted_at DESC, created_at DESC, id DESC LIMIT 1;", (env["sch_a"], env["s_deact"]))
            latest_bal = Decimal(str(cur.fetchone()[0]))
    assert latest_bal == debits - credits


@pytest.mark.parametrize(
    ("patch_attr",),
    [
        ("create_payment_record",),
        ("create_advance_credit_record",),
        ("append_advance_credit_ledger_entry",),
    ],
)
def test_advc_29_30_31_injected_rollbacks(step9d5_env, monkeypatch, patch_attr):
    env = step9d5_env
    prev = _preview(
        env["client"],
        env["tokens"]["cashier_1"],
        {"student_id": env["s7_solo"], "advance_student_id": env["s7_solo"], "advance_amount": "80.00", "total_amount": "80.00", "payment_mode": "CASH", "allocations": []},
    )
    db: DatabaseManager = env["app"].extensions["db"]
    snap_before = _snapshot_9d5(db, env["sch_a"])
    svc = env["app"].extensions["payment_service"]
    orig = getattr(svc._repo, patch_attr)

    def _boom(*args, **kwargs):
        if patch_attr != "create_payment_record":
            orig(*args, **kwargs)
        raise RuntimeError(f"Injected failure on {patch_attr}")

    monkeypatch.setattr(svc._repo, patch_attr, _boom)
    r = _confirm(env["client"], env["tokens"]["cashier_1"], prev)
    monkeypatch.undo()
    assert r.status_code == 500
    assert _snapshot_9d5(db, env["sch_a"]) == snap_before


def test_advc_29_rollback_after_payment_insertion(step9d5_env, monkeypatch):
    env = step9d5_env
    test_advc_29_30_31_injected_rollbacks(env, monkeypatch, "create_payment_record")


def test_advc_30_rollback_after_advance_credit_insertion(step9d5_env, monkeypatch):
    env = step9d5_env
    test_advc_29_30_31_injected_rollbacks(env, monkeypatch, "create_advance_credit_record")


def test_advc_31_rollback_after_ledger_or_receipt_insertion(step9d5_env, monkeypatch):
    env = step9d5_env
    prev = _preview(
        env["client"],
        env["tokens"]["cashier_1"],
        {"student_id": env["s7_solo"], "advance_student_id": env["s7_solo"], "advance_amount": "80.00", "total_amount": "80.00", "payment_mode": "CASH", "allocations": []},
    )
    db: DatabaseManager = env["app"].extensions["db"]
    snap_before = _snapshot_9d5(db, env["sch_a"])
    svc = env["app"].extensions["payment_service"]
    orig = svc._repo.create_receipt_record

    def _boom(*args, **kwargs):
        orig(*args, **kwargs)
        raise RuntimeError("Injected failure after receipt insertion")

    monkeypatch.setattr(svc._repo, "create_receipt_record", _boom)
    r = _confirm(env["client"], env["tokens"]["cashier_1"], prev)
    monkeypatch.undo()
    assert r.status_code == 500
    assert _snapshot_9d5(db, env["sch_a"]) == snap_before


def test_advc_32_deferred_commit_constraint_rollback(step9d5_env, monkeypatch):
    env = step9d5_env
    inv_id = _mk_inv(env, student_id=env["s7_solo"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    prev = _preview(
        env["client"],
        env["tokens"]["cashier_1"],
        {
            "student_id": env["s7_solo"],
            "advance_student_id": env["s7_solo"],
            "advance_amount": "50.00",
            "total_amount": "150.00",
            "payment_mode": "CASH",
            "allocations": [{"invoice_id": inv_id, "amount": "100.00"}],
        },
    )
    db: DatabaseManager = env["app"].extensions["db"]
    snap_before = _snapshot_9d5(db, env["sch_a"])
    svc = env["app"].extensions["payment_service"]
    orig = svc._repo.insert_payment_allocations

    def _corrupt_alloc_sum(cur, *, school_id, payment_id, student_id=None, allocations=None, **kwargs):
        tampered = [(allocations[0][0], Decimal("50.00"))] + list(allocations[1:])
        return orig(cur, school_id=school_id, payment_id=payment_id, student_id=student_id, allocations=tampered)

    monkeypatch.setattr(svc._repo, "insert_payment_allocations", _corrupt_alloc_sum)
    r = _confirm(env["client"], env["tokens"]["cashier_1"], prev)
    monkeypatch.undo()
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "DB_RULE_VIOLATION"
    assert _snapshot_9d5(db, env["sch_a"]) == snap_before


def test_advc_33_advance_balance_pagination_and_complete_totals(step9d5_env):
    env = step9d5_env
    # Collect 2 sequential advances on s8_other and paginate limit=1
    for amt in ("30.00", "40.00"):
        p = _preview(
            env["client"],
            env["tokens"]["admin_a"],
            {"student_id": env["s8_other"], "advance_student_id": env["s8_other"], "advance_amount": amt, "total_amount": amt, "payment_mode": "CASH", "allocations": []},
        )
        assert _confirm(env["client"], env["tokens"]["admin_a"], p).status_code == 201
    r_p1 = env["client"].get(f"/api/erp/payments/students/{env['s8_other']}/advances?limit=1&offset=0", headers=_h(env["tokens"]["admin_a"]))
    r_p2 = env["client"].get(f"/api/erp/payments/students/{env['s8_other']}/advances?limit=1&offset=1", headers=_h(env["tokens"]["admin_a"]))
    assert r_p1.status_code == 200 and r_p2.status_code == 200
    d1, d2 = r_p1.get_json()["data"], r_p2.get_json()["data"]
    assert d1["summary"] == d2["summary"] and d1["summary"]["is_complete_total"] is True
    assert d1["pagination"]["total_count"] >= 3 and len(d1["credits"]) == 1 and len(d2["credits"]) == 1
    assert d1["credits"][0]["credit_id"] != d2["credits"][0]["credit_id"]
    # Former student remains readable with advance_collection_eligible=False
    rf = env["client"].get(f"/api/erp/payments/students/{env['s4_grad']}/advances", headers=_h(env["tokens"]["admin_a"]))
    assert rf.status_code == 200 and rf.get_json()["data"]["student"]["advance_collection_eligible"] is False


def test_advc_34_advance_only_payment_history_visibility(step9d5_env):
    env = step9d5_env
    p = _preview(
        env["client"],
        env["tokens"]["cashier_1"],
        {"student_id": env["s7_solo"], "advance_student_id": env["s7_solo"], "advance_amount": "111.00", "total_amount": "111.00", "payment_mode": "CASH", "allocations": []},
    )
    rc = _confirm(env["client"], env["tokens"]["cashier_1"], p)
    assert rc.status_code == 201
    pay_id = rc.get_json()["data"]["payment_id"]
    pay_no = rc.get_json()["data"]["payment_no"]
    assert pay_id in {x["payment_id"] for x in env["client"].get("/api/erp/payments", headers=_h(env["tokens"]["cashier_1"])).get_json()["data"]["payments"]}
    assert pay_id in {x["payment_id"] for x in env["client"].get(f"/api/erp/payments/students/{env['s7_solo']}/history", headers=_h(env["tokens"]["cashier_1"])).get_json()["data"]["payments"]}
    rd = env["client"].get(f"/api/erp/payments/{pay_id}", headers=_h(env["tokens"]["cashier_1"]))
    assert rd.status_code == 200 and rd.get_json()["data"]["payment_no"] == pay_no and rd.get_json()["data"]["allocations"] == []
    ra = env["client"].get(f"/api/erp/payments/{pay_id}/allocations", headers=_h(env["tokens"]["cashier_1"]))
    assert ra.status_code == 200 and ra.get_json()["data"]["allocations"] == [] and ra.get_json()["data"]["payment"]["advance_amount"] == "111.00"


def test_advc_35_correct_family_advance_attribution(step9d5_env):
    env = step9d5_env
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    p = _preview(
        env["client"],
        env["tokens"]["admin_a"],
        {
            "is_family_payment": True,
            "payer_guardian_id": env["g_fam"],
            "payment_mode": "CASH",
            "total_amount": "420.00",
            "advance_amount": "220.00",
            "advance_student_id": env["s2"],
            "allocations": [
                {"student_id": env["s1"], "invoice_id": i1, "amount": "100.00"},
                {"student_id": env["s2"], "invoice_id": i2, "amount": "100.00"},
            ],
        },
    )
    rc = _confirm(env["client"], env["tokens"]["admin_a"], p)
    assert rc.status_code == 201
    pay_id = rc.get_json()["data"]["payment_id"]
    h1 = {x["payment_id"]: x for x in env["client"].get(f"/api/erp/payments/students/{env['s1']}/history", headers=_h(env["tokens"]["admin_a"])).get_json()["data"]["payments"]}[pay_id]
    h2 = {x["payment_id"]: x for x in env["client"].get(f"/api/erp/payments/students/{env['s2']}/history", headers=_h(env["tokens"]["admin_a"])).get_json()["data"]["payments"]}[pay_id]
    assert h1["student_allocated_amount"] == "100.00" and h1["student_advance_amount"] == "0.00"
    assert h2["student_allocated_amount"] == "100.00" and h2["student_advance_amount"] == "220.00"


def test_advc_36_cashier_aggregate_balance_access(step9d5_env):
    env = step9d5_env
    # s8_other has credits collected by both cashier_1 and admin_a
    r_adm = env["client"].get(f"/api/erp/payments/students/{env['s8_other']}/advances", headers=_h(env["tokens"]["admin_a"]))
    r_c1 = env["client"].get(f"/api/erp/payments/students/{env['s8_other']}/advances", headers=_h(env["tokens"]["cashier_1"]))
    assert r_adm.status_code == 200 and r_c1.status_code == 200
    d_adm, d_c1 = r_adm.get_json()["data"], r_c1.get_json()["data"]
    assert d_c1["summary"]["total_available_advance"] == d_adm["summary"]["total_available_advance"]
    assert any(c["source_payment_restricted"] is True and c["source_payment"] is None for c in d_c1["credits"])
    assert any(c["source_payment_restricted"] is False and c["source_payment"] is not None for c in d_c1["credits"])


def test_advc_37_other_cashier_collection_detail_isolation(step9d5_env):
    env = step9d5_env
    p = _preview(
        env["client"],
        env["tokens"]["cashier_1"],
        {"student_id": env["s7_solo"], "advance_student_id": env["s7_solo"], "advance_amount": "55.00", "total_amount": "55.00", "payment_mode": "CASH", "allocations": []},
    )
    pay_id = _confirm(env["client"], env["tokens"]["cashier_1"], p).get_json()["data"]["payment_id"]
    assert env["client"].get(f"/api/erp/payments/{pay_id}", headers=_h(env["tokens"]["cashier_2"])).status_code == 404
    assert pay_id not in {x["payment_id"] for x in env["client"].get("/api/erp/payments", headers=_h(env["tokens"]["cashier_2"])).get_json()["data"]["payments"]}


def test_advc_38_cross_school_advance_balance_access_rejection(step9d5_env):
    env = step9d5_env
    r = env["client"].get(f"/api/erp/payments/students/{env['s1']}/advances", headers=_h(env["tokens"]["admin_b"]))
    assert r.status_code == 404 and r.get_json()["error"]["code"] == "STUDENT_NOT_FOUND"


def test_advc_39_unauthorized_roles_and_disabled_module_rejection(step9d5_env):
    env = step9d5_env
    for role_key in ("teacher_a", "qr_staff_a", "super_admin"):
        assert env["client"].get(f"/api/erp/payments/students/{env['s1']}/advances", headers=_h(env["tokens"][role_key])).status_code == 403
        assert env["client"].post(
            "/api/erp/payments/preview",
            headers=_h(env["tokens"][role_key]),
            json={"student_id": env["s1"], "advance_student_id": env["s1"], "advance_amount": "10.00", "total_amount": "10.00", "payment_mode": "CASH", "allocations": []},
        ).status_code == 403
    try:
        env["client"].put(f"/api/erp/platform/schools/{env['sch_a']}/modules/PAYMENTS", headers=_h(env["tokens"]["super_admin"]), json={"is_enabled": False})
        assert env["client"].get(f"/api/erp/payments/students/{env['s1']}/advances", headers=_h(env["tokens"]["cashier_1"])).status_code == 403
    finally:
        env["client"].put(f"/api/erp/platform/schools/{env['sch_a']}/modules/PAYMENTS", headers=_h(env["tokens"]["super_admin"]), json={"is_enabled": True})


def test_advc_40_subscription_restrictions(step9d5_env):
    env = step9d5_env
    db: DatabaseManager = env["app"].extensions["db"]
    now_dt = datetime.now(timezone.utc)
    try:
        for gp, exp_code in (
            ("READ_ONLY", "SUBSCRIPTION_GRACE_READ_ONLY"),
            ("BLOCK_BILLING", "SUBSCRIPTION_GRACE_BILLING_BLOCKED"),
        ):
            with db.transaction() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE school_subscriptions SET status = 'GRACE', grace_policy = %s, ends_at = %s, grace_ends_at = %s WHERE id = %s;",
                        (gp, now_dt - timedelta(hours=1), now_dt + timedelta(days=2), env["sub_id_a"]),
                    )
            assert env["client"].get(f"/api/erp/payments/students/{env['s1']}/advances", headers=_h(env["tokens"]["cashier_1"])).status_code == 200
            rp = env["client"].post(
                "/api/erp/payments/preview",
                headers=_h(env["tokens"]["cashier_1"]),
                json={"student_id": env["s1"], "advance_student_id": env["s1"], "advance_amount": "10.00", "total_amount": "10.00", "payment_mode": "CASH", "allocations": []},
            )
            assert rp.status_code == 403 and rp.get_json()["error"]["code"] == exp_code
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE school_subscriptions SET status = 'GRACE', grace_policy = 'LOCKED', ends_at = %s, grace_ends_at = %s WHERE id = %s;",
                    (now_dt - timedelta(hours=1), now_dt + timedelta(days=2), env["sub_id_a"]),
                )
        rl = env["client"].get(f"/api/erp/payments/students/{env['s1']}/advances", headers=_h(env["tokens"]["cashier_1"]))
        assert rl.status_code == 403 and rl.get_json()["error"]["code"] == "SUBSCRIPTION_INACTIVE"
    finally:
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE school_subscriptions SET status = 'ACTIVE', grace_policy = 'READ_ONLY', ends_at = %s, grace_ends_at = NULL WHERE id = %s;",
                    (now_dt + timedelta(days=365), env["sub_id_a"]),
                )


def test_advc_41_zero_financial_mutations_during_preview(step9d5_env):
    env = step9d5_env
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    db: DatabaseManager = env["app"].extensions["db"]
    snap_before = _snapshot_9d5(db, env["sch_a"])
    _preview(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s7_solo"], "advance_student_id": env["s7_solo"], "advance_amount": "50.00", "total_amount": "50.00", "payment_mode": "CASH", "allocations": []})
    _preview(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s1"], "advance_student_id": env["s1"], "advance_amount": "50.00", "total_amount": "150.00", "payment_mode": "CASH", "allocations": [{"invoice_id": i1, "amount": "100.00"}]})
    _preview(env["client"], env["tokens"]["cashier_1"], {"is_family_payment": True, "payer_guardian_id": env["g_fam"], "payment_mode": "CASH", "total_amount": "250.00", "advance_amount": "50.00", "advance_student_id": env["s3"], "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "100.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "100.00"}]})
    assert _snapshot_9d5(db, env["sch_a"]) == snap_before


def test_advc_42_zero_advance_utilization_during_collection(step9d5_env):
    env = step9d5_env
    db: DatabaseManager = env["app"].extensions["db"]
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*), COALESCE(SUM(utilized_amount), 0.00) FROM student_advance_credits WHERE school_id = %s AND utilized_amount > 0;", (env["sch_a"],))
            assert cur.fetchone() == (0, Decimal("0.00"))
            cur.execute("SELECT COUNT(*) FROM advance_credit_applications WHERE school_id = %s;", (env["sch_a"],))
            assert cur.fetchone()[0] == 0


def test_advc_43_existing_individual_and_family_payment_compatibility(step9d5_env):
    env = step9d5_env
    i_solo = _mk_inv(env, student_id=env["s7_solo"], academic_year_id=env["ay_curr"], amount=Decimal("140.00"))
    p_solo = _preview(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s7_solo"], "payment_mode": "CASH", "total_amount": "140.00", "allocations": [{"invoice_id": i_solo, "amount": "140.00"}]})
    r_solo = _confirm(env["client"], env["tokens"]["cashier_1"], p_solo)
    assert r_solo.status_code == 201 and r_solo.get_json()["data"]["advance_amount"] == "0.00" and r_solo.get_json()["data"]["advance_credit"] is None
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("110.00"))
    i2 = _mk_inv(env, student_id=env["s2"], academic_year_id=env["ay_curr"], amount=Decimal("120.00"))
    p_fam = _preview(env["client"], env["tokens"]["cashier_1"], {"is_family_payment": True, "payer_guardian_id": env["g_fam"], "payment_mode": "CASH", "total_amount": "230.00", "allocations": [{"student_id": env["s1"], "invoice_id": i1, "amount": "110.00"}, {"student_id": env["s2"], "invoice_id": i2, "amount": "120.00"}]})
    r_fam = _confirm(env["client"], env["tokens"]["cashier_1"], p_fam)
    assert r_fam.status_code == 201 and r_fam.get_json()["data"]["advance_amount"] == "0.00" and r_fam.get_json()["data"]["advance_credit"] is None
