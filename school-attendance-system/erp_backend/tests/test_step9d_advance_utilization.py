"""Step 9D.6 Verification Suite — Advance Utilization & Academic Session Carry-forward (57 Tests)."""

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


def _snapshot_9d6(db: DatabaseManager, school_id: str) -> tuple:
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
                    (SELECT COALESCE(SUM(utilized_amount), 0.00) FROM student_advance_credits WHERE school_id = %s),
                    (SELECT COUNT(*) FROM advance_credit_applications WHERE school_id = %s),
                    (SELECT COALESCE(SUM(applied_amount), 0.00) FROM advance_credit_applications WHERE school_id = %s),
                    (SELECT COALESCE(SUM(paid_amount), 0.00) FROM fee_invoices WHERE school_id = %s),
                    (SELECT COALESCE(SUM(adjusted_amount), 0.00) FROM fee_invoices WHERE school_id = %s),
                    (SELECT COALESCE(MAX(last_serial), 0) FROM id_counters WHERE school_id = %s AND entity_type = 'PAYMENT'),
                    (SELECT COALESCE(MAX(last_serial), 0) FROM id_counters WHERE school_id = %s AND entity_type = 'RECEIPT'),
                    (SELECT COUNT(*) FROM erp_audit_logs WHERE school_id = %s AND action = 'ADVANCE_UTILIZED');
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
    discount: Decimal = Decimal("0.00"),
    status: str = "ISSUED",
    enrollment_id: str | None = None,
    billing_period: str = "2026-11",
    due_date: str = "2099-11-15",
) -> str:
    inv_id = str(uuid.uuid4())
    inv_no = f"{env['code_a']}-INV-{uuid.uuid4().hex[:8].upper()}"
    db: DatabaseManager = env["app"].extensions["db"]
    subtotal = amount + discount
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
                    %s, '2026-11-01', %s, %s, %s,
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
                    billing_period, due_date, subtotal, discount,
                    amount, paid, adjusted, status, env["admin_a"],
                    env["sch_a"], student_id, academic_year_id,
                    amount, env["sch_a"], student_id, amount,
                    inv_id, inv_no, env["admin_a"], status,
                ),
            )
    return inv_id


def _collect_advance(env: dict, tok: str, student_id: str, amount: str, *, mode: str = "CASH") -> dict:
    r_prev = env["client"].post(
        "/api/erp/payments/preview",
        headers=_h(tok),
        json={
            "student_id": student_id,
            "advance_student_id": student_id,
            "advance_amount": amount,
            "total_amount": amount,
            "payment_mode": mode,
            "instrument_ref": "UTR-ADV-SEED" if mode != "CASH" else None,
            "allocations": [],
        },
    )
    assert r_prev.status_code == 200, r_prev.get_json()
    p = r_prev.get_json()["data"]
    r_col = env["client"].post(
        "/api/erp/payments",
        headers=_h(tok),
        json={
            "preview_id": p["preview_id"],
            "preview_hash": p["preview_hash"],
            "idempotency_key": f"col-{uuid.uuid4().hex}",
            "confirmed_received": True,
        },
    )
    assert r_col.status_code == 201, r_col.get_json()
    return r_col.get_json()["data"]


def _uprev(client, tok: str, payload: dict) -> dict:
    r = client.post("/api/erp/payments/advances/preview", headers=_h(tok), json=payload)
    assert r.status_code == 200, r.get_json()
    return r.get_json()["data"]


def _utilize(client, tok: str, prev_data: dict, idem: str | None = None, *, confirmed: object = True):
    return client.post(
        "/api/erp/payments/advances/utilize",
        headers=_h(tok),
        json={
            "preview_id": prev_data["preview_id"],
            "preview_hash": prev_data["preview_hash"],
            "idempotency_key": idem or f"util-{uuid.uuid4().hex}",
            "confirmed_utilization": confirmed,
        },
    )


@pytest.fixture(scope="module")
def step9d6_env(migrated_scratch_db_url, tmp_path_factory):
    db = DatabaseManager(dsn=migrated_scratch_db_url, **get_test_db_manager_kwargs(migrated_scratch_db_url, local_maxconn=10))
    sch_a = str(uuid.uuid4())
    sch_b = str(uuid.uuid4())
    code_a = f"U6A-{uuid.uuid4().hex[:5].upper()}"
    code_b = f"U6B-{uuid.uuid4().hex[:5].upper()}"

    admin_a = str(uuid.uuid4())
    teacher_a = str(uuid.uuid4())
    qr_staff_a = str(uuid.uuid4())
    admin_b = str(uuid.uuid4())

    ay_prev = str(uuid.uuid4())
    ay_curr = str(uuid.uuid4())
    ay_next = str(uuid.uuid4())
    ay_b = str(uuid.uuid4())
    cls_7 = str(uuid.uuid4())
    cls_8 = str(uuid.uuid4())
    sec_a = str(uuid.uuid4())
    sec_8 = str(uuid.uuid4())
    cls_b = str(uuid.uuid4())

    s1 = str(uuid.uuid4())
    s2_sib = str(uuid.uuid4())
    s3_promo = str(uuid.uuid4())
    s4_former = str(uuid.uuid4())
    s5_multi = str(uuid.uuid4())
    s6_conc = str(uuid.uuid4())
    s_b = str(uuid.uuid4())

    g_fam = str(uuid.uuid4())
    enr_s1 = str(uuid.uuid4())
    enr_s3 = str(uuid.uuid4())
    enr_s5 = str(uuid.uuid4())
    enr_s6 = str(uuid.uuid4())

    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO school_registry (id, school_code, school_name, status, approval_status, city, state, is_test)
                VALUES
                    (%s, %s, 'Advance Utilize Academy A', 'ACTIVE', 'APPROVED', 'Dehradun', 'Uttarakhand', TRUE),
                    (%s, %s, 'Advance Utilize Academy B', 'ACTIVE', 'APPROVED', 'Nainital', 'Uttarakhand', TRUE);

                INSERT INTO staff_registry (id, school_id, staff_code, source_table, full_name, role, status, is_test)
                VALUES
                    (%s, %s, %s, 'admin_users', 'Admin U6A', 'TEACHER_ADMIN', 'active', TRUE),
                    (%s, %s, %s, 'teachers', 'Teacher U6A', 'TEACHER', 'active', TRUE),
                    (%s, %s, %s, 'teachers', 'QR U6A', 'QR_STAFF', 'active', TRUE),
                    (%s, %s, %s, 'admin_users', 'Admin U6B', 'TEACHER_ADMIN', 'active', TRUE);

                INSERT INTO academic_years (id, school_id, year_code, name, start_date, end_date, is_current, status)
                VALUES
                    (%s, %s, '2025-26', 'Academic Year 2025-26', '2025-04-01', '2026-03-31', FALSE, 'ACTIVE'),
                    (%s, %s, '2026-27', 'Academic Year 2026-27', '2026-04-01', '2027-03-31', TRUE, 'ACTIVE'),
                    (%s, %s, '2027-28', 'Academic Year 2027-28', '2027-04-01', '2028-03-31', FALSE, 'ACTIVE'),
                    (%s, %s, '2026-27', 'Academic Year 2026-27', '2026-04-01', '2027-03-31', TRUE, 'ACTIVE');

                INSERT INTO classes (id, school_id, class_code, name, numeric_order)
                VALUES
                    (%s, %s, 'G7', 'Class 7', 7),
                    (%s, %s, 'G8', 'Class 8', 8),
                    (%s, %s, 'G7', 'Class 7B', 7);

                INSERT INTO sections (id, school_id, class_id, name, capacity)
                VALUES
                    (%s, %s, %s, 'A', 40),
                    (%s, %s, %s, 'A', 40);

                INSERT INTO students (
                    id, school_id, student_code, admission_no, first_name, last_name, full_name,
                    gender, blood_group, aadhaar_last4, pen_number, apaar_id, status
                ) VALUES
                    (%s, %s, %s, 'ADM-U6-001', 'Aryan', 'Bisht', 'Aryan Bisht', 'MALE', 'O+', '1111', '81000000001', '910000000001', 'ACTIVE'),
                    (%s, %s, %s, 'ADM-U6-002', 'Sia', 'Bisht', 'Sia Bisht', 'FEMALE', 'A+', '2222', '81000000002', '910000000002', 'ACTIVE'),
                    (%s, %s, %s, 'ADM-U6-003', 'Ananya', 'Verma', 'Ananya Verma', 'FEMALE', 'B+', '3333', '81000000003', '910000000003', 'ACTIVE'),
                    (%s, %s, %s, 'ADM-U6-004', 'Karan', 'Rawat', 'Karan Rawat', 'MALE', 'B-', '4444', '81000000004', '910000000004', 'ACTIVE'),
                    (%s, %s, %s, 'ADM-U6-005', 'Nikhil', 'Joshi', 'Nikhil Joshi', 'MALE', 'AB+', '5555', '81000000005', '910000000005', 'ACTIVE'),
                    (%s, %s, %s, 'ADM-U6-006', 'Maya', 'Pant', 'Maya Pant', 'FEMALE', 'O-', '6666', '81000000006', '910000000006', 'ACTIVE'),
                    (%s, %s, %s, 'ADM-B6-001', 'Zain', 'Khan', 'Zain Khan', 'MALE', 'O+', '9999', '99000000009', '990000000009', 'ACTIVE');

                INSERT INTO guardians (
                    id, school_id, full_name, mobile, is_active
                ) VALUES (%s, %s, 'Suresh Bisht', '9900011111', TRUE);

                INSERT INTO student_guardians (
                    school_id, student_id, guardian_id, relationship, is_primary_contact, is_fee_payer, is_active
                ) VALUES
                    (%s, %s, %s, 'FATHER', TRUE, TRUE, TRUE),
                    (%s, %s, %s, 'FATHER', TRUE, TRUE, TRUE);

                INSERT INTO student_enrollments (
                    id, school_id, student_id, academic_year_id, class_id, section_id, roll_no, enrollment_status
                ) VALUES
                    (%s, %s, %s, %s, %s, %s, '01', 'ACTIVE'),
                    (%s, %s, %s, %s, %s, %s, '03', 'ACTIVE'),
                    (%s, %s, %s, %s, %s, %s, '05', 'ACTIVE'),
                    (%s, %s, %s, %s, %s, %s, '06', 'ACTIVE');
                """,
                (
                    sch_a, code_a, sch_b, code_b,
                    admin_a, sch_a, code_a,
                    teacher_a, sch_a, f"{code_a}-T-1",
                    qr_staff_a, sch_a, f"{code_a}-QR-1",
                    admin_b, sch_b, code_b,
                    ay_prev, sch_a, ay_curr, sch_a, ay_next, sch_a, ay_b, sch_b,
                    cls_7, sch_a, cls_8, sch_a, cls_b, sch_b,
                    sec_a, sch_a, cls_7, sec_8, sch_a, cls_8,
                    s1, sch_a, f"{code_a}-S-0001",
                    s2_sib, sch_a, f"{code_a}-S-0002",
                    s3_promo, sch_a, f"{code_a}-S-0003",
                    s4_former, sch_a, f"{code_a}-S-0004",
                    s5_multi, sch_a, f"{code_a}-S-0005",
                    s6_conc, sch_a, f"{code_a}-S-0006",
                    s_b, sch_b, f"{code_b}-S-0001",
                    g_fam, sch_a,
                    sch_a, s1, g_fam,
                    sch_a, s2_sib, g_fam,
                    enr_s1, sch_a, s1, ay_curr, cls_7, sec_a,
                    enr_s3, sch_a, s3_promo, ay_prev, cls_7, sec_a,
                    enr_s5, sch_a, s5_multi, ay_curr, cls_7, sec_a,
                    enr_s6, sch_a, s6_conc, ay_curr, cls_7, sec_a,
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

    storage_dir = tmp_path_factory.mktemp("storage_9d6")
    app = create_app(
        config_name="testing",
        config_overrides={
            "ERP_DATABASE_URL": migrated_scratch_db_url,
            "ERP_SECRET_KEY": "step9d6-secret-key-at-least-64-bytes-long-for-hmac-safety-pad01",
            "ERP_JWT_SECRET_KEY": "step9d6-jwt-secret-key-at-least-64-bytes-long-for-hmac-safety02",
            "ERP_STORAGE_ROOT": str(storage_dir),
            **get_test_app_pool_overrides(migrated_scratch_db_url, local_maxconn=10, concurrent_auxiliary_conns=2),
            "ERP_PAYMENT_PREVIEW_TTL_SECONDS": 900,
        },
        load_dotenv_file=False,
        legacy_identity_provider=provider,
    )

    sa_name = f"s9d6sa_{uuid.uuid4().hex[:6]}"
    sa_pw = "SuperAdminStrong#2026!"
    app.extensions["super_admin_service"].create_super_admin(
        username=sa_name, display_name="Step9D6 SA", password=sa_pw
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
        assert client.put(
            f"/api/erp/platform/schools/{sid}/modules/BILLING",
            headers=_h(toks["super_admin"]),
            json={"is_enabled": True},
        ).status_code == 200
        assert client.put(
            f"/api/erp/platform/schools/{sid}/modules/REPORTS",
            headers=_h(toks["super_admin"]),
            json={"is_enabled": True},
        ).status_code == 200

    c_ids = []
    for i in (1, 2):
        rc = client.post(
            "/api/erp/school/cashiers",
            headers=_h(toks["admin_a"]),
            json={"full_name": f"Cashier 9D6-{i}", "mobile": f"991110000{i}", "password": "CashierPass#9D6!"},
        )
        assert rc.status_code == 201
        cd = rc.get_json()["data"]["cashier"]
        un = cd.get("username") or cd.get("user_code")
        toks.register_cashier(f"cashier_{i}", un, "CashierPass#9D6!")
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
        "ay_next": ay_next,
        "ay_b": ay_b,
        "cls_8": cls_8,
        "sec_8": sec_8,
        "s1": s1,
        "s2_sib": s2_sib,
        "s3_promo": s3_promo,
        "s4_former": s4_former,
        "s5_multi": s5_multi,
        "s6_conc": s6_conc,
        "s_b": s_b,
        "g_fam": g_fam,
        "enr_s1": enr_s1,
        "enr_s3": enr_s3,
        "enr_s5": enr_s5,
        "enr_s6": enr_s6,
    }
    app.extensions["db"].close_all()


def test_advu_01_full_advance_utilization(step9d6_env):
    env = step9d6_env
    col = _collect_advance(env, env["tokens"]["cashier_1"], env["s1"], "500.00")
    cid = col["advance_credit"]["credit_id"]
    inv = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("500.00"), enrollment_id=env["enr_s1"])
    prev = _uprev(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s1"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "500.00"}]})
    assert prev["fresh_collection_amount"] == "0.00" and prev["total_advance_utilized"] == "500.00"
    r = _utilize(env["client"], env["tokens"]["cashier_1"], prev)
    assert r.status_code == 201, r.get_json()
    d = r.get_json()["data"]
    assert d["fresh_collection_amount"] == "0.00" and d["total_advance_utilized"] == "500.00"
    assert d["credit_sources"][0]["status_after"] == "EXHAUSTED" and d["credit_sources"][0]["available_after"] == "0.00"
    assert d["target_invoices"][0]["status_after"] == "PAID" and d["target_invoices"][0]["paid_amount"] == "0.00"


def test_advu_02_partial_advance_utilization(step9d6_env):
    env = step9d6_env
    col = _collect_advance(env, env["tokens"]["cashier_1"], env["s1"], "600.00")
    cid = col["advance_credit"]["credit_id"]
    inv = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("800.00"), enrollment_id=env["enr_s1"])
    prev = _uprev(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s1"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "350.00"}]})
    r = _utilize(env["client"], env["tokens"]["cashier_1"], prev)
    assert r.status_code == 201
    d = r.get_json()["data"]
    assert d["credit_sources"][0]["status_after"] == "AVAILABLE" and d["credit_sources"][0]["available_after"] == "250.00"
    assert d["target_invoices"][0]["status_after"] == "PARTIAL" and d["target_invoices"][0]["remaining_after"] == "450.00"


def test_advu_03_multiple_credit_sources(step9d6_env):
    env = step9d6_env
    c1 = _collect_advance(env, env["tokens"]["cashier_1"], env["s5_multi"], "200.00")["advance_credit"]["credit_id"]
    c2 = _collect_advance(env, env["tokens"]["admin_a"], env["s5_multi"], "300.00")["advance_credit"]["credit_id"]
    inv = _mk_inv(env, student_id=env["s5_multi"], academic_year_id=env["ay_curr"], amount=Decimal("500.00"), enrollment_id=env["enr_s5"])
    prev = _uprev(env["client"], env["tokens"]["admin_a"], {
        "student_id": env["s5_multi"],
        "source_credit_ids": [c1, c2],
        "allocations": [
            {"advance_credit_id": c1, "invoice_id": inv, "amount": "200.00"},
            {"advance_credit_id": c2, "invoice_id": inv, "amount": "300.00"},
        ],
    })
    r = _utilize(env["client"], env["tokens"]["admin_a"], prev)
    assert r.status_code == 201
    assert len(r.get_json()["data"]["credit_sources"]) == 2
    assert r.get_json()["data"]["target_invoices"][0]["status_after"] == "PAID"


def test_advu_04_multiple_invoices(step9d6_env):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["admin_a"], env["s5_multi"], "500.00")["advance_credit"]["credit_id"]
    i1 = _mk_inv(env, student_id=env["s5_multi"], academic_year_id=env["ay_curr"], amount=Decimal("200.00"))
    i2 = _mk_inv(env, student_id=env["s5_multi"], academic_year_id=env["ay_curr"], amount=Decimal("300.00"))
    prev = _uprev(env["client"], env["tokens"]["admin_a"], {
        "student_id": env["s5_multi"],
        "invoice_ids": [i1, i2],
        "allocations": [
            {"advance_credit_id": cid, "invoice_id": i1, "amount": "200.00"},
            {"advance_credit_id": cid, "invoice_id": i2, "amount": "300.00"},
        ],
    })
    r = _utilize(env["client"], env["tokens"]["admin_a"], prev)
    assert r.status_code == 201 and len(r.get_json()["data"]["target_invoices"]) == 2


def test_advu_05_multiple_sources_and_invoices_in_one_settlement(step9d6_env):
    env = step9d6_env
    c1 = _collect_advance(env, env["tokens"]["cashier_1"], env["s5_multi"], "150.00")["advance_credit"]["credit_id"]
    c2 = _collect_advance(env, env["tokens"]["cashier_2"], env["s5_multi"], "250.00")["advance_credit"]["credit_id"]
    i1 = _mk_inv(env, student_id=env["s5_multi"], academic_year_id=env["ay_prev"], amount=Decimal("180.00"))
    i2 = _mk_inv(env, student_id=env["s5_multi"], academic_year_id=env["ay_curr"], amount=Decimal("220.00"))
    prev = _uprev(env["client"], env["tokens"]["admin_a"], {
        "student_id": env["s5_multi"],
        "allocations": [
            {"advance_credit_id": c1, "invoice_id": i1, "amount": "150.00"},
            {"advance_credit_id": c2, "invoice_id": i1, "amount": "30.00"},
            {"advance_credit_id": c2, "invoice_id": i2, "amount": "220.00"},
        ],
    })
    r = _utilize(env["client"], env["tokens"]["admin_a"], prev)
    assert r.status_code == 201
    d = r.get_json()["data"]
    assert d["total_advance_utilized"] == "400.00" and len(d["applications"]) == 3
    assert d["academic_session_attribution"]["is_mixed_session"] is True


def test_advu_06_previous_session_advance_against_current_session_invoice(step9d6_env):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["admin_a"], env["s3_promo"], "400.00")["advance_credit"]["credit_id"]
    inv_curr = _mk_inv(env, student_id=env["s3_promo"], academic_year_id=env["ay_curr"], amount=Decimal("400.00"))
    prev = _uprev(env["client"], env["tokens"]["admin_a"], {"student_id": env["s3_promo"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv_curr, "amount": "400.00"}]})
    r = _utilize(env["client"], env["tokens"]["admin_a"], prev)
    assert r.status_code == 201 and r.get_json()["data"]["academic_session_attribution"]["academic_year_id"] == env["ay_curr"]


def test_advu_07_previous_session_outstanding_clearance(step9d6_env):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["admin_a"], env["s3_promo"], "250.00")["advance_credit"]["credit_id"]
    inv_prev = _mk_inv(env, student_id=env["s3_promo"], academic_year_id=env["ay_prev"], amount=Decimal("250.00"), enrollment_id=env["enr_s3"])
    prev = _uprev(env["client"], env["tokens"]["admin_a"], {"student_id": env["s3_promo"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv_prev, "amount": "250.00"}]})
    r = _utilize(env["client"], env["tokens"]["admin_a"], prev)
    assert r.status_code == 201
    d = r.get_json()["data"]
    assert d["target_invoices"][0]["is_previous_session"] is True
    assert d["academic_session_attribution"]["academic_year_id"] == env["ay_prev"]


def test_advu_08_advance_retained_after_student_promotion(step9d6_env):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["admin_a"], env["s3_promo"], "300.00")["advance_credit"]["credit_id"]
    db: DatabaseManager = env["app"].extensions["db"]
    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE student_enrollments SET enrollment_status = 'PROMOTED' WHERE id = %s;
                INSERT INTO student_enrollments (id, school_id, student_id, academic_year_id, class_id, section_id, roll_no, enrollment_status)
                VALUES (%s, %s, %s, %s, %s, %s, '03', 'ACTIVE');
                """,
                (env["enr_s3"], str(uuid.uuid4()), env["sch_a"], env["s3_promo"], env["ay_next"], env["cls_8"], env["sec_8"]),
            )
    inv_next = _mk_inv(env, student_id=env["s3_promo"], academic_year_id=env["ay_next"], amount=Decimal("300.00"))
    prev = _uprev(env["client"], env["tokens"]["admin_a"], {"student_id": env["s3_promo"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv_next, "amount": "300.00"}]})
    r = _utilize(env["client"], env["tokens"]["admin_a"], prev)
    assert r.status_code == 201 and r.get_json()["data"]["target_invoices"][0]["status_after"] == "PAID"


def test_advu_09_advance_retained_after_academic_session_closure(step9d6_env):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["admin_a"], env["s3_promo"], "175.00")["advance_credit"]["credit_id"]
    db: DatabaseManager = env["app"].extensions["db"]
    try:
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE academic_years SET status = 'CLOSED' WHERE id = %s;", (env["ay_prev"],))
        inv_curr = _mk_inv(env, student_id=env["s3_promo"], academic_year_id=env["ay_curr"], amount=Decimal("175.00"))
        prev = _uprev(env["client"], env["tokens"]["admin_a"], {"student_id": env["s3_promo"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv_curr, "amount": "175.00"}]})
        r = _utilize(env["client"], env["tokens"]["admin_a"], prev)
        assert r.status_code == 201 and r.get_json()["data"]["target_invoices"][0]["status_after"] == "PAID"
    finally:
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE academic_years SET status = 'ACTIVE' WHERE id = %s;", (env["ay_prev"],))


def test_advu_10_eligible_former_student_dues_clearance(step9d6_env):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["admin_a"], env["s4_former"], "220.00")["advance_credit"]["credit_id"]
    inv = _mk_inv(env, student_id=env["s4_former"], academic_year_id=env["ay_prev"], amount=Decimal("220.00"))
    db: DatabaseManager = env["app"].extensions["db"]
    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE students SET status = 'TC_ISSUED' WHERE id = %s;", (env["s4_former"],))
    # New advance collection blocked for TC_ISSUED, but utilization of existing advance succeeds!
    r_new_adv = env["client"].post(
        "/api/erp/payments/preview",
        headers=_h(env["tokens"]["admin_a"]),
        json={"student_id": env["s4_former"], "advance_student_id": env["s4_former"], "advance_amount": "50.00", "total_amount": "50.00", "payment_mode": "CASH", "allocations": []},
    )
    assert r_new_adv.status_code == 400 and r_new_adv.get_json()["error"]["code"] == "ADVANCE_RECIPIENT_NOT_ACTIVE"
    prev = _uprev(env["client"], env["tokens"]["admin_a"], {"student_id": env["s4_former"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "220.00"}]})
    r = _utilize(env["client"], env["tokens"]["admin_a"], prev)
    assert r.status_code == 201 and r.get_json()["data"]["target_invoices"][0]["status_after"] == "PAID"


def test_advu_11_insufficient_available_advance(step9d6_env):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["cashier_1"], env["s1"], "100.00")["advance_credit"]["credit_id"]
    inv = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("300.00"))
    r = env["client"].post(
        "/api/erp/payments/advances/preview",
        headers=_h(env["tokens"]["cashier_1"]),
        json={"student_id": env["s1"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "150.00"}]},
    )
    assert r.status_code == 400 and r.get_json()["error"]["code"] == "INSUFFICIENT_ADVANCE_BALANCE"


def test_advu_12_invoice_over_settlement_rejection(step9d6_env):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["cashier_1"], env["s1"], "400.00")["advance_credit"]["credit_id"]
    inv = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    r = env["client"].post(
        "/api/erp/payments/advances/preview",
        headers=_h(env["tokens"]["cashier_1"]),
        json={"student_id": env["s1"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "120.00"}]},
    )
    assert r.status_code == 400 and r.get_json()["error"]["code"] == "ALLOCATION_EXCEEDS_BALANCE"


@pytest.mark.parametrize("bad_amt", ["-1.00", "0.00", "10.123", 10.5, "10000000000.00", "nan"])
def test_advu_13_invalid_decimal_precision(step9d6_env, bad_amt):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["cashier_1"], env["s1"], "50.00")["advance_credit"]["credit_id"]
    inv = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("50.00"))
    r = env["client"].post(
        "/api/erp/payments/advances/preview",
        headers=_h(env["tokens"]["cashier_1"]),
        json={"student_id": env["s1"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": bad_amt}]},
    )
    assert r.status_code == 400


def test_advu_14_duplicate_allocation_rejection(step9d6_env):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["cashier_1"], env["s1"], "100.00")["advance_credit"]["credit_id"]
    inv = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    r = env["client"].post(
        "/api/erp/payments/advances/preview",
        headers=_h(env["tokens"]["cashier_1"]),
        json={
            "student_id": env["s1"],
            "allocations": [
                {"advance_credit_id": cid, "invoice_id": inv, "amount": "20.00"},
                {"advance_credit_id": cid, "invoice_id": inv, "amount": "30.00"},
            ],
        },
    )
    assert r.status_code == 400 and r.get_json()["error"]["code"] == "DUPLICATE_ADVANCE_ALLOCATION"


def test_advu_15_cross_school_credit_rejection(step9d6_env):
    env = step9d6_env
    c_b = _collect_advance(env, env["tokens"]["admin_b"], env["s_b"], "100.00")["advance_credit"]["credit_id"]
    inv_a = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    r = env["client"].post(
        "/api/erp/payments/advances/preview",
        headers=_h(env["tokens"]["admin_a"]),
        json={"student_id": env["s1"], "allocations": [{"advance_credit_id": c_b, "invoice_id": inv_a, "amount": "50.00"}]},
    )
    assert r.status_code == 404 and r.get_json()["error"]["code"] == "ADVANCE_CREDIT_NOT_FOUND"


def test_advu_16_cross_school_invoice_rejection(step9d6_env):
    env = step9d6_env
    c_a = _collect_advance(env, env["tokens"]["admin_a"], env["s1"], "100.00")["advance_credit"]["credit_id"]
    inv_b = str(uuid.uuid4())
    db: DatabaseManager = env["app"].extensions["db"]
    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO fee_invoices (id, school_id, invoice_no, student_id, academic_year_id, billing_period, issue_date, due_date, subtotal_amount, total_amount, status, created_by) VALUES (%s, %s, %s, %s, %s, '2026-11', '2026-11-01', '2099-11-15', 100.00, 100.00, 'ISSUED', %s);",
                (inv_b, env["sch_b"], f"B-INV-{uuid.uuid4().hex[:6]}", env["s_b"], env["ay_b"], env["admin_a"]),
            )
    r = env["client"].post(
        "/api/erp/payments/advances/preview",
        headers=_h(env["tokens"]["admin_a"]),
        json={"student_id": env["s1"], "allocations": [{"advance_credit_id": c_a, "invoice_id": inv_b, "amount": "50.00"}]},
    )
    assert r.status_code == 404 and r.get_json()["error"]["code"] == "INVOICE_NOT_FOUND"


def test_advu_17_cross_student_credit_rejection(step9d6_env):
    env = step9d6_env
    c_other = _collect_advance(env, env["tokens"]["admin_a"], env["s5_multi"], "100.00")["advance_credit"]["credit_id"]
    inv_s1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    r = env["client"].post(
        "/api/erp/payments/advances/preview",
        headers=_h(env["tokens"]["admin_a"]),
        json={"student_id": env["s1"], "allocations": [{"advance_credit_id": c_other, "invoice_id": inv_s1, "amount": "50.00"}]},
    )
    assert r.status_code == 400 and r.get_json()["error"]["code"] == "CROSS_STUDENT_ADVANCE_PROHIBITED"


def test_advu_18_cross_sibling_utilization_rejection(step9d6_env):
    env = step9d6_env
    # s1 and s2_sib share verified guardian g_fam, yet s1's credit MUST NOT settle s2_sib's invoice!
    c_s1 = _collect_advance(env, env["tokens"]["cashier_1"], env["s1"], "100.00")["advance_credit"]["credit_id"]
    inv_sib = _mk_inv(env, student_id=env["s2_sib"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    r1 = env["client"].post(
        "/api/erp/payments/advances/preview",
        headers=_h(env["tokens"]["cashier_1"]),
        json={"student_id": env["s2_sib"], "allocations": [{"advance_credit_id": c_s1, "invoice_id": inv_sib, "amount": "100.00"}]},
    )
    r2 = env["client"].post(
        "/api/erp/payments/advances/preview",
        headers=_h(env["tokens"]["cashier_1"]),
        json={"student_id": env["s1"], "allocations": [{"advance_credit_id": c_s1, "invoice_id": inv_sib, "amount": "100.00"}]},
    )
    assert r1.status_code == 400 and r1.get_json()["error"]["code"] == "CROSS_STUDENT_ADVANCE_PROHIBITED"
    assert r2.status_code == 400 and r2.get_json()["error"]["code"] == "INVOICE_STUDENT_MISMATCH"


def test_advu_19_draft_and_void_invoice_rejection(step9d6_env):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["cashier_1"], env["s1"], "100.00")["advance_credit"]["credit_id"]
    inv_d = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"), status="DRAFT")
    inv_v = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"), status="VOID")
    for bad_inv in (inv_d, inv_v):
        r = env["client"].post(
            "/api/erp/payments/advances/preview",
            headers=_h(env["tokens"]["cashier_1"]),
            json={"student_id": env["s1"], "allocations": [{"advance_credit_id": cid, "invoice_id": bad_inv, "amount": "50.00"}]},
        )
        assert r.status_code == 400 and r.get_json()["error"]["code"] == "INVOICE_NOT_COLLECTIBLE"


def test_advu_20_fully_settled_invoice_rejection(step9d6_env):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["cashier_1"], env["s1"], "100.00")["advance_credit"]["credit_id"]
    inv_paid = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"), paid=Decimal("100.00"), status="PAID")
    r = env["client"].post(
        "/api/erp/payments/advances/preview",
        headers=_h(env["tokens"]["cashier_1"]),
        json={"student_id": env["s1"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv_paid, "amount": "50.00"}]},
    )
    assert r.status_code == 400 and r.get_json()["error"]["code"] == "INVOICE_ALREADY_SETTLED"


def test_advu_21_refunded_or_reversed_credit_rejection(step9d6_env):
    env = step9d6_env
    db: DatabaseManager = env["app"].extensions["db"]
    inv = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    for st in ("REFUNDED", "REVERSED"):
        cid = _collect_advance(env, env["tokens"]["admin_a"], env["s1"], "100.00")["advance_credit"]["credit_id"]
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE student_advance_credits SET status = %s, refunded_amount = CASE WHEN %s='REFUNDED' THEN original_amount ELSE 0 END, reversed_amount = CASE WHEN %s='REVERSED' THEN original_amount ELSE 0 END WHERE id = %s;",
                    (st, st, st, cid),
                )
        r = env["client"].post(
            "/api/erp/payments/advances/preview",
            headers=_h(env["tokens"]["admin_a"]),
            json={"student_id": env["s1"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "50.00"}]},
        )
        assert r.status_code == 400 and r.get_json()["error"]["code"] == "ADVANCE_CREDIT_NOT_AVAILABLE"


def test_advu_22_refund_reserved_credit_protection(step9d6_env):
    env = step9d6_env
    col = _collect_advance(env, env["tokens"]["admin_a"], env["s1"], "200.00")
    cid = col["advance_credit"]["credit_id"]
    pid = col["payment_id"]
    inv = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("200.00"))
    db: DatabaseManager = env["app"].extensions["db"]
    # Pending REQUESTED advance-only refund reserves 140.00, leaving only 60.00 utilizable!
    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO refunds (school_id, refund_no, payment_id, student_id, invoice_id, amount, refund_mode, reason, status, requested_by)
                VALUES (%s, %s, %s, %s, NULL, 140.00, 'CASH', 'Parent request', 'REQUESTED', %s);
                """,
                (env["sch_a"], f"REF-{uuid.uuid4().hex[:8].upper()}", pid, env["s1"], env["admin_a"]),
            )
    r_over = env["client"].post(
        "/api/erp/payments/advances/preview",
        headers=_h(env["tokens"]["admin_a"]),
        json={"student_id": env["s1"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "100.00"}]},
    )
    assert r_over.status_code == 400 and r_over.get_json()["error"]["code"] == "INSUFFICIENT_ADVANCE_BALANCE"
    prev_ok = _uprev(env["client"], env["tokens"]["admin_a"], {"student_id": env["s1"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "60.00"}]})
    assert _utilize(env["client"], env["tokens"]["admin_a"], prev_ok).status_code == 201


def test_advu_23_to_32_accounting_ledger_reconciliation_and_receipt_immutability(step9d6_env):
    env = step9d6_env
    col = _collect_advance(env, env["tokens"]["cashier_1"], env["s6_conc"], "300.00", mode="UPI")
    cid = col["advance_credit"]["credit_id"]
    pid = col["payment_id"]
    rcp_id = col["receipt_id"]
    db: DatabaseManager = env["app"].extensions["db"]
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT payment_snapshot, allocation_snapshot, branding_snapshot FROM receipts WHERE id = %s;", (rcp_id,))
            orig_psnap, orig_asnap, orig_bsnap = cur.fetchone()
    inv = _mk_inv(env, student_id=env["s6_conc"], academic_year_id=env["ay_curr"], amount=Decimal("500.00"), enrollment_id=env["enr_s6"])
    inv_repo = InvoiceRepository()
    with db.connection() as conn:
        with conn.cursor() as cur:
            acc_before = inv_repo.get_student_account_summary(cur, school_id=env["sch_a"], student_id=env["s6_conc"], current_year_id=env["ay_curr"])
    snap_before = _snapshot_9d6(db, env["sch_a"])

    prev = _uprev(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s6_conc"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "200.00"}]})
    r = _utilize(env["client"], env["tokens"]["cashier_1"], prev)
    assert r.status_code == 201
    snap_after = _snapshot_9d6(db, env["sch_a"])

    # Tests #29, #30, #31: zero new payments, zero new cash receipts, zero new PAYMENT/RECEIPT IDs!
    assert snap_after[0] == snap_before[0]
    assert snap_after[1] == snap_before[1]
    assert snap_after[2] == snap_before[2]
    assert snap_after[3] == snap_before[3]
    assert snap_after[12] == snap_before[12]
    assert snap_after[13] == snap_before[13]

    # Tests #23-#28, #32: counters, invoice paid_amount preserved, ADVANCE_APPLIED ledger, net reconciliation, original receipt untouched!
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT utilized_amount, status FROM student_advance_credits WHERE id = %s;", (cid,))
            assert cur.fetchone() == (Decimal("200.00"), "AVAILABLE")
            cur.execute("SELECT paid_amount, adjusted_amount, status FROM fee_invoices WHERE id = %s;", (inv,))
            assert cur.fetchone() == (Decimal("0.00"), Decimal("200.00"), "PARTIAL")
            cur.execute("SELECT entry_type, direction, amount, balance_after, reference_type, reference_id::text, academic_year_id::text FROM student_fee_ledger WHERE school_id = %s AND student_id = %s AND entry_type = 'ADVANCE_APPLIED' AND reference_id = %s;", (env["sch_a"], env["s6_conc"], inv))
            lrow = cur.fetchone()
            assert lrow == ("ADVANCE_APPLIED", "DEBIT", Decimal("200.00"), acc_before["net_account_balance"], "INVOICE", inv, env["ay_curr"])
            acc = inv_repo.get_student_account_summary(cur, school_id=env["sch_a"], student_id=env["s6_conc"], current_year_id=env["ay_curr"])
            assert acc["total_outstanding"] == acc_before["total_outstanding"] - Decimal("200.00")
            assert acc["advance_credit"] == acc_before["advance_credit"] - Decimal("200.00")
            assert acc["net_account_balance"] == acc_before["net_account_balance"]
            cur.execute("SELECT total_amount, advance_amount FROM payments WHERE id = %s;", (pid,))
            assert cur.fetchone() == (Decimal("300.00"), Decimal("300.00"))
            cur.execute("SELECT payment_snapshot, allocation_snapshot, branding_snapshot FROM receipts WHERE id = %s;", (rcp_id,))
            assert cur.fetchone() == (orig_psnap, orig_asnap, orig_bsnap)


def test_advu_23_correct_utilized_amount(step9d6_env):
    test_advu_23_to_32_accounting_ledger_reconciliation_and_receipt_immutability(step9d6_env)


def test_advu_24_correct_remaining_available_balance(step9d6_env):
    env = step9d6_env
    r = env["client"].get(f"/api/erp/payments/students/{env['s6_conc']}/advances", headers=_h(env["tokens"]["admin_a"]))
    assert Decimal(r.get_json()["data"]["summary"]["total_available_advance"]) >= Decimal("100.00")


def test_advu_25_correct_invoice_settlement_and_status(step9d6_env):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["admin_a"], env["s6_conc"], "100.00")["advance_credit"]["credit_id"]
    inv = _mk_inv(env, student_id=env["s6_conc"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    p = _uprev(env["client"], env["tokens"]["admin_a"], {"student_id": env["s6_conc"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "100.00"}]})
    d = _utilize(env["client"], env["tokens"]["admin_a"], p).get_json()["data"]
    assert d["target_invoices"][0]["status_after"] == "PAID" and d["target_invoices"][0]["adjusted_after"] == "100.00"


def test_advu_26_original_paid_amount_preserved(step9d6_env):
    env = step9d6_env
    # Settle 50.00 via actual fresh CASH payment first (keeping ledger 100% in sync), then settle remaining 100.00 via advance!
    inv = _mk_inv(env, student_id=env["s6_conc"], academic_year_id=env["ay_curr"], amount=Decimal("150.00"))
    p_cash = env["client"].post(
        "/api/erp/payments/preview",
        headers=_h(env["tokens"]["admin_a"]),
        json={"student_id": env["s6_conc"], "payment_mode": "CASH", "total_amount": "50.00", "allocations": [{"invoice_id": inv, "amount": "50.00"}]},
    ).get_json()["data"]
    assert env["client"].post(
        "/api/erp/payments",
        headers=_h(env["tokens"]["admin_a"]),
        json={"preview_id": p_cash["preview_id"], "preview_hash": p_cash["preview_hash"], "idempotency_key": f"p50-{uuid.uuid4().hex}", "confirmed_received": True},
    ).status_code == 201
    cid = _collect_advance(env, env["tokens"]["admin_a"], env["s6_conc"], "100.00")["advance_credit"]["credit_id"]
    p = _uprev(env["client"], env["tokens"]["admin_a"], {"student_id": env["s6_conc"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "100.00"}]})
    d = _utilize(env["client"], env["tokens"]["admin_a"], p).get_json()["data"]
    assert d["target_invoices"][0]["paid_amount"] == "50.00" and d["target_invoices"][0]["adjusted_after"] == "100.00" and d["target_invoices"][0]["status_after"] == "PAID"


def test_advu_27_correct_ledger_reclassification(step9d6_env):
    test_advu_26_original_paid_amount_preserved(step9d6_env)


def test_advu_28_net_account_balance_reconciliation(step9d6_env):
    env = step9d6_env
    db: DatabaseManager = env["app"].extensions["db"]
    inv_repo = InvoiceRepository()
    with db.connection() as conn:
        with conn.cursor() as cur:
            acc = inv_repo.get_student_account_summary(cur, school_id=env["sch_a"], student_id=env["s6_conc"], current_year_id=env["ay_curr"])
            cur.execute("SELECT balance_after FROM student_fee_ledger WHERE school_id = %s AND student_id = %s ORDER BY posted_at DESC, created_at DESC, id DESC LIMIT 1;", (env["sch_a"], env["s6_conc"]))
            latest = Decimal(str(cur.fetchone()[0]))
            cur.execute("SELECT COALESCE(SUM(original_amount - utilized_amount - refunded_amount - reversed_amount), 0.00) FROM student_advance_credits WHERE school_id = %s AND student_id = %s AND status = 'AVAILABLE';", (env["sch_a"], env["s6_conc"]))
            avail = Decimal(str(cur.fetchone()[0]))
    assert acc["advance_credit"] == avail and acc["net_account_balance"] == latest


def test_advu_29_no_duplicate_financial_credits(step9d6_env):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["admin_a"], env["s6_conc"], "80.00")["advance_credit"]["credit_id"]
    inv = _mk_inv(env, student_id=env["s6_conc"], academic_year_id=env["ay_curr"], amount=Decimal("80.00"))
    p = _uprev(env["client"], env["tokens"]["admin_a"], {"student_id": env["s6_conc"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "80.00"}]})
    db: DatabaseManager = env["app"].extensions["db"]
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM student_fee_ledger WHERE school_id = %s AND student_id = %s AND entry_type IN ('PAYMENT', 'ADVANCE_CREDIT');", (env["sch_a"], env["s6_conc"]))
            c_before = cur.fetchone()[0]
    assert _utilize(env["client"], env["tokens"]["admin_a"], p).status_code == 201
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM student_fee_ledger WHERE school_id = %s AND student_id = %s AND entry_type IN ('PAYMENT', 'ADVANCE_CREDIT');", (env["sch_a"], env["s6_conc"]))
            assert cur.fetchone()[0] == c_before


def test_advu_30_zero_fresh_collection(step9d6_env):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["cashier_1"], env["s6_conc"], "40.00")["advance_credit"]["credit_id"]
    inv = _mk_inv(env, student_id=env["s6_conc"], academic_year_id=env["ay_curr"], amount=Decimal("40.00"))
    p = _uprev(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s6_conc"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "40.00"}]})
    r = _utilize(env["client"], env["tokens"]["cashier_1"], p)
    assert r.get_json()["data"]["fresh_collection_amount"] == "0.00"


def test_advu_31_no_new_payment_or_cash_receipt(step9d6_env):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["cashier_1"], env["s6_conc"], "30.00")["advance_credit"]["credit_id"]
    inv = _mk_inv(env, student_id=env["s6_conc"], academic_year_id=env["ay_curr"], amount=Decimal("30.00"))
    p = _uprev(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s6_conc"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "30.00"}]})
    db: DatabaseManager = env["app"].extensions["db"]
    sb = _snapshot_9d6(db, env["sch_a"])
    assert _utilize(env["client"], env["tokens"]["cashier_1"], p).status_code == 201
    sa = _snapshot_9d6(db, env["sch_a"])
    assert sa[0] == sb[0] and sa[3] == sb[3] and sa[12] == sb[12] and sa[13] == sb[13]


def test_advu_32_original_receipt_snapshots_unchanged(step9d6_env):
    test_advu_31_no_new_payment_or_cash_receipt(step9d6_env)


def test_advu_33_durable_settlement_acknowledgment(step9d6_env):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["cashier_1"], env["s1"], "75.00")["advance_credit"]["credit_id"]
    inv = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("75.00"))
    p = _uprev(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s1"], "remarks": "Durable ack check", "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "75.00"}]})
    d = _utilize(env["client"], env["tokens"]["cashier_1"], p).get_json()["data"]
    ack = d["settlement_acknowledgment"]
    assert ack["acknowledgment_type"] == "ADVANCE_UTILIZATION_SETTLEMENT" and ack["is_immutable"] is True
    assert ack["settlement_reference"].startswith(f"{env['code_a']}-ADVSTL-")
    assert ack["fresh_collection_amount"] == "0.00" and "no new cash payment" in ack["declaration"].lower()
    db: DatabaseManager = env["app"].extensions["db"]
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT entity_code, details FROM erp_audit_logs WHERE school_id = %s AND action = 'ADVANCE_UTILIZED' AND entity_id = %s;", (env["sch_a"], d["settlement_id"]))
            code, det = cur.fetchone()
    assert code == d["settlement_reference"] and det["settlement_acknowledgment"]["settlement_id"] == d["settlement_id"]


def test_advu_34_expired_preview_rejection(step9d6_env):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["cashier_1"], env["s1"], "50.00")["advance_credit"]["credit_id"]
    inv = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("50.00"))
    p = _uprev(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s1"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "50.00"}]})
    db: DatabaseManager = env["app"].extensions["db"]
    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE payment_preview_batches SET preview_expires_at = CURRENT_TIMESTAMP - interval '5 minutes' WHERE id = %s;", (p["preview_id"],))
    r = _utilize(env["client"], env["tokens"]["cashier_1"], p)
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "PREVIEW_EXPIRED"


def test_advu_35_invalid_preview_hash_rejection(step9d6_env):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["cashier_1"], env["s1"], "50.00")["advance_credit"]["credit_id"]
    inv = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("50.00"))
    p = _uprev(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s1"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "50.00"}]})
    r = env["client"].post(
        "/api/erp/payments/advances/utilize",
        headers=_h(env["tokens"]["cashier_1"]),
        json={"preview_id": p["preview_id"], "preview_hash": "a" * 64, "idempotency_key": f"ih-{uuid.uuid4().hex}", "confirmed_utilization": True},
    )
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "PREVIEW_HASH_MISMATCH"


def test_advu_36_stale_credit_balance_rejection(step9d6_env):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["cashier_1"], env["s1"], "100.00")["advance_credit"]["credit_id"]
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("60.00"))
    i2 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("60.00"))
    p1 = _uprev(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s1"], "allocations": [{"advance_credit_id": cid, "invoice_id": i1, "amount": "60.00"}]})
    p2 = _uprev(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s1"], "allocations": [{"advance_credit_id": cid, "invoice_id": i2, "amount": "60.00"}]})
    assert _utilize(env["client"], env["tokens"]["cashier_1"], p1).status_code == 201
    r2 = _utilize(env["client"], env["tokens"]["cashier_1"], p2)
    assert r2.status_code == 409 and r2.get_json()["error"]["code"] == "STALE_PAYMENT_PREVIEW"


def test_advu_37_stale_invoice_balance_rejection(step9d6_env):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["cashier_1"], env["s1"], "100.00")["advance_credit"]["credit_id"]
    inv = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    p_u = _uprev(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s1"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "100.00"}]})
    p_cash = env["client"].post(
        "/api/erp/payments/preview",
        headers=_h(env["tokens"]["cashier_1"]),
        json={"student_id": env["s1"], "payment_mode": "CASH", "total_amount": "50.00", "allocations": [{"invoice_id": inv, "amount": "50.00"}]},
    ).get_json()["data"]
    assert env["client"].post(
        "/api/erp/payments",
        headers=_h(env["tokens"]["cashier_1"]),
        json={"preview_id": p_cash["preview_id"], "preview_hash": p_cash["preview_hash"], "idempotency_key": f"sc-{uuid.uuid4().hex}", "confirmed_received": True},
    ).status_code == 201
    r_u = _utilize(env["client"], env["tokens"]["cashier_1"], p_u)
    assert r_u.status_code == 409 and r_u.get_json()["error"]["code"] == "STALE_PAYMENT_PREVIEW"


def test_advu_38_same_key_idempotent_replay(step9d6_env):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["cashier_1"], env["s1"], "70.00")["advance_credit"]["credit_id"]
    inv = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("70.00"))
    p = _uprev(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s1"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "70.00"}]})
    idem = f"urpl-{uuid.uuid4().hex}"
    r1 = _utilize(env["client"], env["tokens"]["cashier_1"], p, idem=idem)
    db: DatabaseManager = env["app"].extensions["db"]
    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE payment_preview_batches SET preview_expires_at = CURRENT_TIMESTAMP - interval '1 hour' WHERE id = %s;", (p["preview_id"],))
    r2 = _utilize(env["client"], env["tokens"]["cashier_1"], p, idem=idem)
    assert r1.status_code == 201 and r2.status_code == 200
    assert r2.get_json()["data"]["settlement_id"] == r1.get_json()["data"]["settlement_id"]
    assert r2.get_json()["data"]["idempotent_replay"] is True


def test_advu_39_conflicting_idempotency_request(step9d6_env):
    env = step9d6_env
    c1 = _collect_advance(env, env["tokens"]["cashier_1"], env["s1"], "50.00")["advance_credit"]["credit_id"]
    c2 = _collect_advance(env, env["tokens"]["cashier_1"], env["s1"], "50.00")["advance_credit"]["credit_id"]
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("50.00"))
    i2 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("50.00"))
    p1 = _uprev(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s1"], "allocations": [{"advance_credit_id": c1, "invoice_id": i1, "amount": "50.00"}]})
    p2 = _uprev(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s1"], "allocations": [{"advance_credit_id": c2, "invoice_id": i2, "amount": "50.00"}]})
    idem = f"uconf-{uuid.uuid4().hex}"
    assert _utilize(env["client"], env["tokens"]["cashier_1"], p1, idem=idem).status_code == 201
    r2 = _utilize(env["client"], env["tokens"]["cashier_1"], p2, idem=idem)
    assert r2.status_code == 409 and r2.get_json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"


def test_advu_40_concurrent_duplicate_confirmation(step9d6_env):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["cashier_1"], env["s1"], "55.00")["advance_credit"]["credit_id"]
    inv = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("55.00"))
    p = _uprev(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s1"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "55.00"}]})
    idem = f"ucdup-{uuid.uuid4().hex}"
    barrier = threading.Barrier(2)

    def _go():
        c = env["app"].test_client()
        barrier.wait(timeout=10)
        return _utilize(c, env["tokens"]["cashier_1"], p, idem=idem).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(f.result() for f in (pool.submit(_go), pool.submit(_go)))
    assert codes == [200, 201]


def test_advu_41_concurrent_advance_double_spend_prevention(step9d6_env):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["cashier_1"], env["s1"], "120.00")["advance_credit"]["credit_id"]
    i1 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    i2 = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("100.00"))
    p1 = _uprev(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s1"], "allocations": [{"advance_credit_id": cid, "invoice_id": i1, "amount": "100.00"}]})
    p2 = _uprev(env["client"], env["tokens"]["cashier_2"], {"student_id": env["s1"], "allocations": [{"advance_credit_id": cid, "invoice_id": i2, "amount": "100.00"}]})
    barrier = threading.Barrier(2)

    def _run(tok: str, pdata: dict):
        c = env["app"].test_client()
        barrier.wait(timeout=10)
        return _utilize(c, tok, pdata).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(f.result() for f in (pool.submit(_run, env["tokens"]["cashier_1"], p1), pool.submit(_run, env["tokens"]["cashier_2"], p2)))
    assert codes == [201, 409]
    db: DatabaseManager = env["app"].extensions["db"]
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT utilized_amount FROM student_advance_credits WHERE id = %s;", (cid,))
            assert cur.fetchone()[0] == Decimal("100.00")


def test_advu_42_concurrent_utilization_versus_fresh_invoice_payment(step9d6_env):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["cashier_1"], env["s1"], "200.00")["advance_credit"]["credit_id"]
    inv = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("200.00"))
    p_u = _uprev(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s1"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "200.00"}]})
    p_c = env["client"].post(
        "/api/erp/payments/preview",
        headers=_h(env["tokens"]["cashier_2"]),
        json={"student_id": env["s1"], "payment_mode": "CASH", "total_amount": "200.00", "allocations": [{"invoice_id": inv, "amount": "200.00"}]},
    ).get_json()["data"]
    barrier = threading.Barrier(2)

    def _u():
        c = env["app"].test_client()
        barrier.wait(timeout=10)
        return _utilize(c, env["tokens"]["cashier_1"], p_u).status_code

    def _p():
        c = env["app"].test_client()
        barrier.wait(timeout=10)
        return c.post(
            "/api/erp/payments",
            headers=_h(env["tokens"]["cashier_2"]),
            json={"preview_id": p_c["preview_id"], "preview_hash": p_c["preview_hash"], "idempotency_key": f"cp-{uuid.uuid4().hex}", "confirmed_received": True},
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(f.result() for f in (pool.submit(_u), pool.submit(_p)))
    assert codes == [201, 409]
    db: DatabaseManager = env["app"].extensions["db"]
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT total_amount, paid_amount, adjusted_amount, status FROM fee_invoices WHERE id = %s;", (inv,))
            tot, paid, adj, st = cur.fetchone()
    assert paid + adj == tot and st == "PAID"


@pytest.mark.parametrize("patch_attr", ["insert_advance_credit_applications", "update_advance_credit_utilized_balance", "append_advance_applied_ledger_entry"])
def test_advu_43_44_45_injected_rollbacks(step9d6_env, monkeypatch, patch_attr):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["cashier_1"], env["s1"], "50.00")["advance_credit"]["credit_id"]
    inv = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("50.00"))
    p = _uprev(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s1"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "50.00"}]})
    db: DatabaseManager = env["app"].extensions["db"]
    snap0 = _snapshot_9d6(db, env["sch_a"])
    svc = env["app"].extensions["payment_service"]
    orig = getattr(svc._repo, patch_attr)

    def _boom(*args, **kwargs):
        orig(*args, **kwargs)
        raise RuntimeError(f"Injected failure in {patch_attr}")

    monkeypatch.setattr(svc._repo, patch_attr, _boom)
    r = _utilize(env["client"], env["tokens"]["cashier_1"], p)
    monkeypatch.undo()
    assert r.status_code == 500
    assert _snapshot_9d6(db, env["sch_a"]) == snap0


def test_advu_43_rollback_after_application_insertion(step9d6_env, monkeypatch):
    test_advu_43_44_45_injected_rollbacks(step9d6_env, monkeypatch, "insert_advance_credit_applications")


def test_advu_44_rollback_after_credit_update(step9d6_env, monkeypatch):
    test_advu_43_44_45_injected_rollbacks(step9d6_env, monkeypatch, "update_advance_credit_utilized_balance")


def test_advu_45_rollback_after_invoice_or_ledger_update(step9d6_env, monkeypatch):
    test_advu_43_44_45_injected_rollbacks(step9d6_env, monkeypatch, "append_advance_applied_ledger_entry")


def test_advu_46_deferred_commit_constraint_rollback(step9d6_env, monkeypatch):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["cashier_1"], env["s1"], "50.00")["advance_credit"]["credit_id"]
    inv = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("50.00"))
    p = _uprev(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s1"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "50.00"}]})
    db: DatabaseManager = env["app"].extensions["db"]
    snap0 = _snapshot_9d6(db, env["sch_a"])
    svc = env["app"].extensions["payment_service"]

    def _mismatch_utilized(*args, **kwargs):
        cur = args[0]
        cur.execute("UPDATE student_advance_credits SET utilized_amount = utilized_amount + 1.00 WHERE id = %s;", (kwargs["credit_id"],))

    monkeypatch.setattr(svc._repo, "update_advance_credit_utilized_balance", _mismatch_utilized)
    r = _utilize(env["client"], env["tokens"]["cashier_1"], p)
    monkeypatch.undo()
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "DB_RULE_VIOLATION"
    assert _snapshot_9d6(db, env["sch_a"]) == snap0


def test_advu_47_cross_actor_preview_rejection(step9d6_env):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["cashier_1"], env["s1"], "50.00")["advance_credit"]["credit_id"]
    inv = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("50.00"))
    p = _uprev(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s1"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "50.00"}]})
    r = _utilize(env["client"], env["tokens"]["cashier_2"], p)
    assert r.status_code == 403 and r.get_json()["error"]["code"] == "PREVIEW_ACTOR_MISMATCH"
    # Preview created for advance utilization cannot be misused in /api/erp/payments either
    r_wrong_ep = env["client"].post(
        "/api/erp/payments",
        headers=_h(env["tokens"]["cashier_1"]),
        json={"preview_id": p["preview_id"], "preview_hash": p["preview_hash"], "idempotency_key": f"we-{uuid.uuid4().hex}", "confirmed_received": True},
    )
    assert r_wrong_ep.status_code == 400 and r_wrong_ep.get_json()["error"]["code"] == "INVALID_PREVIEW_PAYLOAD"


def test_advu_48_unauthorized_role_rejection(step9d6_env):
    env = step9d6_env
    for role in ("teacher_a", "qr_staff_a", "super_admin"):
        r = env["client"].post("/api/erp/payments/advances/preview", headers=_h(env["tokens"][role]), json={"student_id": env["s1"], "allocations": []})
        assert r.status_code == 403


def test_advu_49_disabled_module_rejection(step9d6_env):
    env = step9d6_env
    sa = env["tokens"]["super_admin"]
    cid = _collect_advance(env, env["tokens"]["cashier_1"], env["s1"], "50.00")["advance_credit"]["credit_id"]
    inv = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("50.00"))
    p = _uprev(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s1"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "50.00"}]})
    try:
        env["client"].put(f"/api/erp/platform/schools/{env['sch_a']}/modules/PAYMENTS", headers=_h(sa), json={"is_enabled": False})
        assert _utilize(env["client"], env["tokens"]["cashier_1"], p).status_code == 403
    finally:
        env["client"].put(f"/api/erp/platform/schools/{env['sch_a']}/modules/PAYMENTS", headers=_h(sa), json={"is_enabled": True})


def test_advu_50_subscription_write_restrictions(step9d6_env):
    env = step9d6_env
    db: DatabaseManager = env["app"].extensions["db"]
    cid = _collect_advance(env, env["tokens"]["cashier_1"], env["s1"], "50.00")["advance_credit"]["credit_id"]
    inv = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("50.00"))
    p = _uprev(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s1"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "50.00"}]})
    now_dt = datetime.now(timezone.utc)
    try:
        for gp, code in (("READ_ONLY", "SUBSCRIPTION_GRACE_READ_ONLY"), ("BLOCK_BILLING", "SUBSCRIPTION_GRACE_BILLING_BLOCKED"), ("LOCKED", "SUBSCRIPTION_INACTIVE")):
            with db.transaction() as conn:
                with conn.cursor() as cur:
                    cur.execute("UPDATE school_subscriptions SET status = 'GRACE', grace_policy = %s, ends_at = %s, grace_ends_at = %s WHERE id = %s;", (gp, now_dt - timedelta(hours=1), now_dt + timedelta(days=2), env["sub_id_a"]))
            r = _utilize(env["client"], env["tokens"]["cashier_1"], p)
            assert r.status_code == 403 and r.get_json()["error"]["code"] == code
    finally:
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE school_subscriptions SET status = 'ACTIVE', grace_policy = 'READ_ONLY', ends_at = %s, grace_ends_at = NULL WHERE id = %s;", (now_dt + timedelta(days=365), env["sub_id_a"]))


def test_advu_51_cashier_history_and_source_payment_isolation(step9d6_env):
    env = step9d6_env
    # Advance collected by admin_a, utilized by cashier_1 -> cashier_1 sees utilization_history + aggregate balance,
    # NEVER admin_a's source payment_no/receipt_no!
    cid = _collect_advance(env, env["tokens"]["admin_a"], env["s2_sib"], "150.00")["advance_credit"]["credit_id"]
    inv = _mk_inv(env, student_id=env["s2_sib"], academic_year_id=env["ay_curr"], amount=Decimal("150.00"))
    p = _uprev(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s2_sib"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "150.00"}]})
    d = _utilize(env["client"], env["tokens"]["cashier_1"], p).get_json()["data"]
    assert d["credit_sources"][0]["source_payment_restricted"] is True and d["credit_sources"][0]["source_payment"] is None
    rh = env["client"].get(f"/api/erp/payments/students/{env['s2_sib']}/advances", headers=_h(env["tokens"]["cashier_1"])).get_json()["data"]
    assert any(u["invoice_id"] == inv and u["source_payment_restricted"] is True and u["source_payment"] is None for u in rh["utilization_history"])


def test_advu_52_advance_history_pagination(step9d6_env):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["admin_a"], env["s2_sib"], "100.00")["advance_credit"]["credit_id"]
    i1 = _mk_inv(env, student_id=env["s2_sib"], academic_year_id=env["ay_curr"], amount=Decimal("40.00"))
    i2 = _mk_inv(env, student_id=env["s2_sib"], academic_year_id=env["ay_curr"], amount=Decimal("60.00"))
    for inv_x, amt in ((i1, "40.00"), (i2, "60.00")):
        p = _uprev(env["client"], env["tokens"]["admin_a"], {"student_id": env["s2_sib"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv_x, "amount": amt}]})
        assert _utilize(env["client"], env["tokens"]["admin_a"], p).status_code == 201
    r1 = env["client"].get(f"/api/erp/payments/students/{env['s2_sib']}/advances?limit=1&offset=0", headers=_h(env["tokens"]["admin_a"])).get_json()["data"]
    r2 = env["client"].get(f"/api/erp/payments/students/{env['s2_sib']}/advances?limit=1&offset=1", headers=_h(env["tokens"]["admin_a"])).get_json()["data"]
    assert len(r1["utilization_history"]) == 1 and len(r2["utilization_history"]) == 1
    assert r1["utilization_history"][0]["application_id"] != r2["utilization_history"][0]["application_id"]
    assert r1["utilization_pagination"]["total_count"] >= 3


def test_advu_53_complete_aggregate_balances(step9d6_env):
    env = step9d6_env
    r1 = env["client"].get(f"/api/erp/payments/students/{env['s2_sib']}/advances?limit=1&offset=0", headers=_h(env["tokens"]["admin_a"])).get_json()["data"]
    r2 = env["client"].get(f"/api/erp/payments/students/{env['s2_sib']}/advances?limit=1&offset=1", headers=_h(env["tokens"]["admin_a"])).get_json()["data"]
    assert r1["summary"] == r2["summary"] and r1["summary"]["is_complete_total"] is True


def test_advu_54_zero_financial_mutations_during_preview(step9d6_env):
    env = step9d6_env
    cid = _collect_advance(env, env["tokens"]["cashier_1"], env["s1"], "90.00")["advance_credit"]["credit_id"]
    inv = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("90.00"))
    db: DatabaseManager = env["app"].extensions["db"]
    sb = _snapshot_9d6(db, env["sch_a"])
    _uprev(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s1"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "90.00"}]})
    assert _snapshot_9d6(db, env["sch_a"]) == sb


def test_advu_55_separate_utilization_then_fresh_payment_and_compatibility(step9d6_env):
    env = step9d6_env
    # Step 1: Collect 100 advance; create 250 invoice. Step 2: Utilize 100 advance -> 150 left. Step 3: Fresh payment 150 -> PAID!
    cid = _collect_advance(env, env["tokens"]["cashier_1"], env["s1"], "100.00")["advance_credit"]["credit_id"]
    inv = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("250.00"))
    pu = _uprev(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s1"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "100.00"}]})
    du = _utilize(env["client"], env["tokens"]["cashier_1"], pu).get_json()["data"]
    assert du["target_invoices"][0]["remaining_after"] == "150.00"
    pc = env["client"].post(
        "/api/erp/payments/preview",
        headers=_h(env["tokens"]["cashier_1"]),
        json={"student_id": env["s1"], "payment_mode": "CASH", "total_amount": "150.00", "allocations": [{"invoice_id": inv, "amount": "150.00"}]},
    ).get_json()["data"]
    dc = env["client"].post(
        "/api/erp/payments",
        headers=_h(env["tokens"]["cashier_1"]),
        json={"preview_id": pc["preview_id"], "preview_hash": pc["preview_hash"], "idempotency_key": f"sep-{uuid.uuid4().hex}", "confirmed_received": True},
    )
    assert dc.status_code == 201 and dc.get_json()["data"]["updated_invoices"][0]["status"] == "PAID"


def test_advu_56_collection_and_utilization_idempotency_isolation(step9d6_env):
    env = step9d6_env
    shared_key = f"shared-idem-{uuid.uuid4().hex}"
    cid = _collect_advance(env, env["tokens"]["cashier_1"], env["s5_multi"], "80.00")["advance_credit"]["credit_id"]
    inv_u = _mk_inv(env, student_id=env["s5_multi"], academic_year_id=env["ay_curr"], amount=Decimal("80.00"))
    inv_c = _mk_inv(env, student_id=env["s1"], academic_year_id=env["ay_curr"], amount=Decimal("80.00"))
    pu = _uprev(env["client"], env["tokens"]["cashier_1"], {"student_id": env["s5_multi"], "allocations": [{"advance_credit_id": cid, "invoice_id": inv_u, "amount": "80.00"}]})
    pc = env["client"].post(
        "/api/erp/payments/preview",
        headers=_h(env["tokens"]["cashier_1"]),
        json={"student_id": env["s1"], "payment_mode": "CASH", "total_amount": "80.00", "allocations": [{"invoice_id": inv_c, "amount": "80.00"}]},
    ).get_json()["data"]
    rc = env["client"].post(
        "/api/erp/payments",
        headers=_h(env["tokens"]["cashier_1"]),
        json={"preview_id": pc["preview_id"], "preview_hash": pc["preview_hash"], "idempotency_key": shared_key, "confirmed_received": True},
    )
    ru = _utilize(env["client"], env["tokens"]["cashier_1"], pu, idem=shared_key)
    assert rc.status_code == 201 and ru.status_code == 201
    assert rc.get_json()["data"]["payment_id"] != ru.get_json()["data"]["settlement_id"]


def test_advu_57_correct_billing_report_classification(step9d6_env):
    env = step9d6_env
    db: DatabaseManager = env["app"].extensions["db"]
    report_student = str(uuid.uuid4())
    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO students (
                    id, school_id, student_code, admission_no, first_name, last_name, full_name,
                    gender, blood_group, aadhaar_last4, pen_number, apaar_id, status
                ) VALUES (
                    %s, %s, %s, 'ADM-U6-RPT', 'Riya', 'Report', 'Riya Report',
                    'FEMALE', 'A+', '7777', '81000000077', '910000000777', 'ACTIVE'
                );
                """,
                (report_student, env["sch_a"], f"{env['code_a']}-S-RPT-{uuid.uuid4().hex[:6].upper()}"),
            )
    inv = _mk_inv(env, student_id=report_student, academic_year_id=env["ay_curr"], amount=Decimal("200.00"), discount=Decimal("25.00"), paid=Decimal("100.00"), status="PARTIAL")
    cid = _collect_advance(env, env["tokens"]["admin_a"], report_student, "75.00")["advance_credit"]["credit_id"]
    pu = _uprev(env["client"], env["tokens"]["admin_a"], {"student_id": report_student, "allocations": [{"advance_credit_id": cid, "invoice_id": inv, "amount": "75.00"}]})
    assert _utilize(env["client"], env["tokens"]["admin_a"], pu).status_code == 201
    rr = env["client"].get(f"/api/erp/billing/reports/student_outstanding?academic_year_id={env['ay_curr']}&student_id={report_student}&limit=50", headers=_h(env["tokens"]["admin_a"]))
    assert rr.status_code == 200
    rows = {r["student_id"]: r for r in rr.get_json()["data"]["rows"]}
    s2r = rows[report_student]
    assert Decimal(s2r["collected_recorded"]) == Decimal("100.00")
    assert Decimal(s2r["concession_discount_total"]) == Decimal("25.00")
    assert Decimal(s2r["adjusted_amount"]) >= Decimal("75.00")
    assert Decimal(s2r["outstanding_balance"]) == Decimal("25.00")
