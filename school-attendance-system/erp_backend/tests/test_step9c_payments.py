"""Step 9C.2–9C.4 Verification Suite — Outstanding Dues, Preview & Atomic Confirmation."""

from __future__ import annotations

import json
import re
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app import create_app
from app.auth.permissions import FUTURE_PERMISSION_NAMESPACES, SCHOOL_ACTIVE_PERMISSIONS
from app.database.pool import DatabaseManager
from app.legacy.identity_provider import VerifiedLegacyIdentity
from app.utils.exceptions import UnauthorizedError
from tests.conftest import FreshEnvDict, build_step9_token_store, get_test_app_pool_overrides, get_test_db_manager_kwargs


class _MockProvider:
    def __init__(self, mapping: dict[str, VerifiedLegacyIdentity]) -> None:
        self._m = mapping

    def verify_legacy_token(self, token: str) -> VerifiedLegacyIdentity:
        if token not in self._m:
            raise UnauthorizedError("Invalid token.", error_code="INVALID_LEGACY_CREDENTIAL")
        return self._m[token]


def _h(tok: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(scope="module")
def step9c_env(migrated_scratch_db_url, tmp_path_factory):
    db = DatabaseManager(dsn=migrated_scratch_db_url, **get_test_db_manager_kwargs(migrated_scratch_db_url, local_maxconn=6))
    sch_a = str(uuid.uuid4())
    sch_b = str(uuid.uuid4())
    code_a = f"P9A-{uuid.uuid4().hex[:5].upper()}"
    code_b = f"P9B-{uuid.uuid4().hex[:5].upper()}"

    admin_a = str(uuid.uuid4())
    teacher_a = str(uuid.uuid4())
    qr_staff_a = str(uuid.uuid4())
    admin_b = str(uuid.uuid4())

    ay_prev = str(uuid.uuid4())
    ay_curr = str(uuid.uuid4())
    ay_b_curr = str(uuid.uuid4())
    cls_id = str(uuid.uuid4())
    sec_id = str(uuid.uuid4())
    cls_b = str(uuid.uuid4())
    sec_b = str(uuid.uuid4())

    stu_active = str(uuid.uuid4())
    stu_inactive_enr = str(uuid.uuid4())
    stu_zero = str(uuid.uuid4())
    stu_b = str(uuid.uuid4())

    enr_prev = str(uuid.uuid4())
    enr_curr = str(uuid.uuid4())
    enr_completed = str(uuid.uuid4())
    enr_zero = str(uuid.uuid4())
    enr_b = str(uuid.uuid4())

    inv_prev_1 = str(uuid.uuid4())
    inv_curr_partial = str(uuid.uuid4())
    inv_curr_2 = str(uuid.uuid4())
    inv_paid = str(uuid.uuid4())
    inv_draft = str(uuid.uuid4())
    inv_void = str(uuid.uuid4())
    inv_s2_prev = str(uuid.uuid4())
    inv_s3_paid = str(uuid.uuid4())
    inv_b1 = str(uuid.uuid4())

    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO school_registry (id, school_code, school_name, status, approval_status, city, state, is_test)
                VALUES
                    (%s, %s, 'Step9C Academy Alpha', 'ACTIVE', 'APPROVED', 'Dehradun', 'Uttarakhand', TRUE),
                    (%s, %s, 'Step9C Academy Beta', 'ACTIVE', 'APPROVED', 'Nainital', 'Uttarakhand', TRUE);

                INSERT INTO staff_registry (id, school_id, staff_code, source_table, full_name, role, status, is_test)
                VALUES
                    (%s, %s, %s, 'admin_users', 'Admin 9A', 'TEACHER_ADMIN', 'active', TRUE),
                    (%s, %s, %s, 'teachers', 'Teacher 9A', 'TEACHER', 'active', TRUE),
                    (%s, %s, %s, 'teachers', 'QR 9A', 'QR_STAFF', 'active', TRUE),
                    (%s, %s, %s, 'admin_users', 'Admin 9B', 'TEACHER_ADMIN', 'active', TRUE);

                INSERT INTO academic_years (id, school_id, year_code, name, start_date, end_date, is_current, status)
                VALUES
                    (%s, %s, '2025-26', 'Academic Year 2025-26', '2025-04-01', '2026-03-31', FALSE, 'ACTIVE'),
                    (%s, %s, '2026-27', 'Academic Year 2026-27', '2026-04-01', '2027-03-31', TRUE, 'ACTIVE'),
                    (%s, %s, '2026-27', 'Academic Year 2026-27', '2026-04-01', '2027-03-31', TRUE, 'ACTIVE');

                INSERT INTO classes (id, school_id, class_code, name, numeric_order)
                VALUES
                    (%s, %s, 'G5', 'Class 5', 5),
                    (%s, %s, 'G5', 'Class 5B', 5);

                INSERT INTO sections (id, school_id, class_id, name, capacity)
                VALUES
                    (%s, %s, %s, 'A', 40),
                    (%s, %s, %s, 'A', 40);

                INSERT INTO students (
                    id, school_id, student_code, admission_no, first_name, full_name,
                    date_of_birth, gender, blood_group, aadhaar_last4,
                    pen_number, apaar_id, permanent_address_line1, status
                ) VALUES
                    (
                        %s, %s, %s, 'ADM-9C-001', 'Aanya', 'Aanya Sharma',
                        '2015-04-12', 'FEMALE', 'O+', '7890',
                        '09876543211', '112233445566', 'Secret Home Street 99', 'ACTIVE'
                    ),
                    (
                        %s, %s, %s, 'ADM-9C-002', 'Kabir', 'Kabir Verma',
                        '2014-08-20', 'MALE', 'B+', '4321',
                        '12345098765', '998877665544', 'Old Campus Lane 12', 'ACTIVE'
                    ),
                    (
                        %s, %s, %s, 'ADM-9C-003', 'Meera', 'Meera Joshi',
                        '2015-01-10', 'FEMALE', 'A+', '1111',
                        '55555666667', '444455556666', 'Quiet Lane 7', 'ACTIVE'
                    ),
                    (
                        %s, %s, %s, 'ADM-9B-001', 'Rohan', 'Rohan Rawat',
                        '2015-06-15', 'MALE', 'AB+', '2222',
                        '88888999990', '777766665555', 'Other School Rd', 'ACTIVE'
                    );

                INSERT INTO student_medical_profiles (school_id, student_id, allergies, existing_medical_conditions, emergency_contact_number)
                VALUES (%s, %s, 'Peanut allergy sensitive PHI', 'Asthma confidential', '9999000011');

                INSERT INTO student_enrollments (
                    id, school_id, student_id, academic_year_id, class_id, section_id, roll_no, enrollment_status
                ) VALUES
                    (%s, %s, %s, %s, %s, %s, '01', 'PROMOTED'),
                    (%s, %s, %s, %s, %s, %s, '05', 'ACTIVE'),
                    (%s, %s, %s, %s, %s, %s, '09', 'COMPLETED'),
                    (%s, %s, %s, %s, %s, %s, '11', 'ACTIVE'),
                    (%s, %s, %s, %s, %s, %s, '01', 'ACTIVE');

                INSERT INTO fee_invoices (
                    id, school_id, invoice_no, student_id, academic_year_id, enrollment_id,
                    billing_period, issue_date, due_date, subtotal_amount, discount_amount,
                    fine_amount, total_amount, paid_amount, adjusted_amount, status, created_by
                ) VALUES
                    -- Student 1 eligible 1: previous session unpaid (overdue) -> 800.00 remaining
                    (%s, %s, %s, %s, %s, %s, 'ANNUAL-2025', '2025-04-10', '2025-05-10', 800.00, 0.00, 0.00, 800.00, 0.00, 0.00, 'ISSUED', %s),
                    -- Student 1 eligible 2: current session PARTIAL -> 1200.00 - 350.50 - 100.00 = 749.50 remaining
                    (%s, %s, %s, %s, %s, %s, '2026-10', '2026-10-01', '2099-10-15', 1200.00, 0.00, 0.00, 1200.00, 350.50, 100.00, 'PARTIAL', %s),
                    -- Student 1 eligible 3: current session ISSUED -> 500.25 remaining
                    (%s, %s, %s, %s, %s, %s, '2026-11', '2026-11-01', '2099-11-15', 500.25, 0.00, 0.00, 500.25, 0.00, 0.00, 'ISSUED', %s),
                    -- Excluded: PAID
                    (%s, %s, %s, %s, %s, %s, '2026-09', '2026-09-01', '2026-09-15', 1000.00, 0.00, 0.00, 1000.00, 1000.00, 0.00, 'PAID', %s),
                    -- Excluded: DRAFT
                    (%s, %s, %s, %s, %s, %s, '2026-12', '2026-12-01', '2099-12-15', 400.00, 0.00, 0.00, 400.00, 0.00, 0.00, 'DRAFT', %s),
                    -- Excluded: VOID
                    (%s, %s, %s, %s, %s, %s, '2026-08', '2026-08-01', '2026-08-15', 300.00, 0.00, 0.00, 300.00, 0.00, 0.00, 'VOID', %s),
                    -- Student 2 (no active enrollment) eligible previous session -> 650.00 remaining
                    (%s, %s, %s, %s, %s, %s, 'ANNUAL-2025', '2025-05-01', '2025-06-01', 650.00, 0.00, 0.00, 650.00, 0.00, 0.00, 'ISSUED', %s),
                    -- Student 3 zero dues (PAID)
                    (%s, %s, %s, %s, %s, %s, '2026-09', '2026-09-01', '2026-09-15', 500.00, 0.00, 0.00, 500.00, 500.00, 0.00, 'PAID', %s),
                    -- School B student invoice -> 900.00 remaining
                    (%s, %s, %s, %s, %s, %s, '2026-10', '2026-10-01', '2099-10-15', 900.00, 0.00, 0.00, 900.00, 0.00, 0.00, 'ISSUED', %s);
                """,
                (
                    sch_a, code_a,
                    sch_b, code_b,
                    admin_a, sch_a, code_a,
                    teacher_a, sch_a, f"{code_a}-T-1",
                    qr_staff_a, sch_a, f"{code_a}-QR-1",
                    admin_b, sch_b, code_b,
                    ay_prev, sch_a,
                    ay_curr, sch_a,
                    ay_b_curr, sch_b,
                    cls_id, sch_a,
                    cls_b, sch_b,
                    sec_id, sch_a, cls_id,
                    sec_b, sch_b, cls_b,
                    stu_active, sch_a, f"{code_a}-S-0001",
                    stu_inactive_enr, sch_a, f"{code_a}-S-0002",
                    stu_zero, sch_a, f"{code_a}-S-0003",
                    stu_b, sch_b, f"{code_b}-S-0001",
                    sch_a, stu_active,
                    enr_prev, sch_a, stu_active, ay_prev, cls_id, sec_id,
                    enr_curr, sch_a, stu_active, ay_curr, cls_id, sec_id,
                    enr_completed, sch_a, stu_inactive_enr, ay_prev, cls_id, sec_id,
                    enr_zero, sch_a, stu_zero, ay_curr, cls_id, sec_id,
                    enr_b, sch_b, stu_b, ay_b_curr, cls_b, sec_b,
                    inv_prev_1, sch_a, f"{code_a}-INV-000001", stu_active, ay_prev, enr_prev, admin_a,
                    inv_curr_partial, sch_a, f"{code_a}-INV-000002", stu_active, ay_curr, enr_curr, admin_a,
                    inv_curr_2, sch_a, f"{code_a}-INV-000003", stu_active, ay_curr, enr_curr, admin_a,
                    inv_paid, sch_a, f"{code_a}-INV-000004", stu_active, ay_curr, enr_curr, admin_a,
                    inv_draft, sch_a, f"{code_a}-INV-000005", stu_active, ay_curr, enr_curr, admin_a,
                    inv_void, sch_a, f"{code_a}-INV-000006", stu_active, ay_curr, enr_curr, admin_a,
                    inv_s2_prev, sch_a, f"{code_a}-INV-000007", stu_inactive_enr, ay_prev, enr_completed, admin_a,
                    inv_s3_paid, sch_a, f"{code_a}-INV-000008", stu_zero, ay_curr, enr_zero, admin_a,
                    inv_b1, sch_b, f"{code_b}-INV-000001", stu_b, ay_b_curr, enr_b, admin_b,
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

    storage_dir = tmp_path_factory.mktemp("storage_9c")
    app = create_app(
        config_name="testing",
        config_overrides={
            "ERP_DATABASE_URL": migrated_scratch_db_url,
            "ERP_SECRET_KEY": "step9c-secret-key-at-least-64-bytes-long-for-hmac-safety-pad001",
            "ERP_JWT_SECRET_KEY": "step9c-jwt-secret-key-at-least-64-bytes-long-for-hmac-safety-pad02",
            "ERP_STORAGE_ROOT": str(storage_dir),
            **get_test_app_pool_overrides(migrated_scratch_db_url, local_maxconn=8, concurrent_auxiliary_conns=2),
            "ERP_PAYMENT_PREVIEW_TTL_SECONDS": 900,
        },
        load_dotenv_file=False,
        legacy_identity_provider=provider,
    )

    sa_name = f"s9csa_{uuid.uuid4().hex[:6]}"
    sa_pw = "SuperAdminStrong#2026!"
    app.extensions["super_admin_service"].create_super_admin(
        username=sa_name,
        display_name="Step9C SA",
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
            "admin_b": "tok-admin-b",
        },
    )

    now = datetime.now(timezone.utc)
    for sid in (sch_a, sch_b):
        for scope in ("ERP", "ATTENDANCE"):
            r_sub = client.post(
                f"/api/erp/platform/schools/{sid}/subscriptions",
                headers=_h(toks["super_admin"]),
                json={
                    "subscription_scope": scope,
                    "plan_code": f"{scope}-PRO",
                    "plan_name": f"{scope} Pro",
                    "status": "ACTIVE",
                    "starts_at": (now - timedelta(days=1)).isoformat(),
                    "ends_at": (now + timedelta(days=365)).isoformat(),
                },
            )
            assert r_sub.status_code == 201
        r_mod = client.put(
            f"/api/erp/platform/schools/{sid}/modules/PAYMENTS",
            headers=_h(toks["super_admin"]),
            json={"is_enabled": True},
        )
        assert r_mod.status_code == 200

    r_cashier = client.post(
        "/api/erp/school/cashiers",
        headers=_h(toks["admin_a"]),
        json={"full_name": "Cashier 9C", "mobile": "9811199887", "password": "CashierPass#9C!"},
    )
    assert r_cashier.status_code == 201, r_cashier.get_json()
    cashier_data = r_cashier.get_json()["data"]["cashier"]
    cashier_id = cashier_data["id"]
    cashier_username = cashier_data.get("username") or cashier_data.get("user_code")
    toks.register_cashier("cashier_a", cashier_username, "CashierPass#9C!")

    yield {
        "app": app,
        "client": client,
        "tokens": toks,
        "sch_a": sch_a,
        "sch_b": sch_b,
        "code_a": code_a,
        "admin_a": admin_a,
        "cashier_id": cashier_id,
        "ay_prev": ay_prev,
        "ay_curr": ay_curr,
        "enr_curr": enr_curr,
        "stu_active": stu_active,
        "stu_inactive_enr": stu_inactive_enr,
        "stu_zero": stu_zero,
        "stu_b": stu_b,
        "inv_prev_1": inv_prev_1,
        "inv_curr_partial": inv_curr_partial,
        "inv_curr_2": inv_curr_2,
        "inv_paid": inv_paid,
        "inv_draft": inv_draft,
        "inv_void": inv_void,
        "inv_s2_prev": inv_s2_prev,
        "inv_b1": inv_b1,
    }
    app.extensions["db"].close_all()


def _snapshot_financial_state(db: DatabaseManager, school_id: str) -> tuple:
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM payments WHERE school_id = %s),
                    (SELECT COUNT(*) FROM payment_allocations WHERE school_id = %s),
                    (SELECT COUNT(*) FROM receipts WHERE school_id = %s),
                    (SELECT COUNT(*) FROM student_fee_ledger WHERE school_id = %s),
                    (SELECT COUNT(*) FROM student_advance_credits WHERE school_id = %s),
                    (SELECT COUNT(*) FROM advance_credit_applications WHERE school_id = %s),
                    (SELECT COALESCE(SUM(paid_amount), 0.00) FROM fee_invoices WHERE school_id = %s),
                    (SELECT COALESCE(SUM(total_amount), 0.00) FROM fee_invoices WHERE school_id = %s),
                    (SELECT COUNT(*) FROM fee_invoices WHERE school_id = %s),
                    (SELECT COALESCE(MAX(last_serial), 0) FROM id_counters WHERE school_id = %s AND entity_type IN ('PAYMENT', 'RECEIPT'));
                """,
                (school_id,) * 10,
            )
            return cur.fetchone()


def _restore_active_entitlements(app, client, sa_tok: str, school_id: str) -> None:
    db = app.extensions["db"]
    now = datetime.now(timezone.utc)
    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE school_registry SET status = 'ACTIVE' WHERE id = %s;
                UPDATE school_subscriptions
                SET status = 'ACTIVE', grace_policy = 'READ_ONLY',
                    ends_at = %s, grace_ends_at = NULL
                WHERE school_id = %s AND subscription_scope = 'ERP';
                """,
                (school_id, now + timedelta(days=365), school_id),
            )
    client.put(
        f"/api/erp/platform/schools/{school_id}/modules/PAYMENTS",
        headers=_h(sa_tok),
        json={"is_enabled": True},
    )


def _preview_post(client, tok: str, payload: dict):
    return client.post("/api/erp/payments/preview", headers=_h(tok), json=payload)


# ===========================================================================
# Step 9C.2 Verification Tests
# ===========================================================================


def test_student_outstanding_sessions_balances_exclusions_and_privacy(step9c_env):
    client = step9c_env["client"]
    toks = step9c_env["tokens"]
    stu_active = step9c_env["stu_active"]
    stu_inactive_enr = step9c_env["stu_inactive_enr"]
    stu_zero = step9c_env["stu_zero"]
    code_a = step9c_env["code_a"]
    db = step9c_env["app"].extensions["db"]

    before_fin = _snapshot_financial_state(db, step9c_env["sch_a"])

    resp = client.get(
        f"/api/erp/payments/students/{stu_active}/outstanding",
        headers=_h(toks["admin_a"]),
    )
    assert resp.status_code == 200, resp.get_json()
    body = resp.get_json()
    assert body["success"] is True
    data = body["data"]

    assert data["student"]["student_id"] == stu_active
    assert data["student"]["student_code"] == f"{code_a}-S-0001"
    assert data["student"]["admission_no"] == "ADM-9C-001"
    assert data["student"]["current_class"]["class_code"] == "G5"
    assert data["student"]["current_section"]["name"] == "A"
    assert data["student"]["current_academic_session"]["year_code"] == "2026-27"

    assert data["total_outstanding"] == "2049.75"
    assert data["summary"]["previous_session_outstanding"] == "800.00"
    assert data["summary"]["current_session_outstanding"] == "1249.75"
    assert data["pagination"] == {
        "limit": 50,
        "offset": 0,
        "total_count": 3,
        "returned_count": 3,
        "has_more": False,
    }

    invs = data["invoices"]
    assert [i["invoice_no"] for i in invs] == [
        f"{code_a}-INV-000001",
        f"{code_a}-INV-000002",
        f"{code_a}-INV-000003",
    ]
    assert invs[0]["is_previous_session"] is True
    assert invs[0]["is_overdue"] is True
    assert invs[0]["remaining_amount"] == "800.00"
    assert invs[1]["status"] == "PARTIAL"
    assert invs[1]["remaining_amount"] == "749.50"
    assert invs[2]["remaining_amount"] == "500.25"

    serialized = json.dumps(data)
    for forbidden in (
        "09876543211", "112233445566", "7890", "O+",
        "Peanut", "Asthma", "Secret Home Street", "9999000011",
        "pen_number", "apaar_id", "aadhaar", "blood_group", "medical",
    ):
        assert forbidden not in serialized

    resp_c = client.get(
        f"/api/erp/payments/students/{stu_active}/outstanding",
        headers=_h(toks["cashier_a"]),
    )
    assert resp_c.status_code == 200 and resp_c.get_json()["data"]["total_outstanding"] == "2049.75"

    p1 = client.get(
        f"/api/erp/payments/students/{stu_active}/outstanding?limit=1&offset=0",
        headers=_h(toks["cashier_a"]),
    )
    p2 = client.get(
        f"/api/erp/payments/students/{stu_active}/outstanding?limit=1&offset=1",
        headers=_h(toks["cashier_a"]),
    )
    assert p1.status_code == 200 and p2.status_code == 200
    d1, d2 = p1.get_json()["data"], p2.get_json()["data"]
    assert d1["total_outstanding"] == "2049.75" and d2["total_outstanding"] == "2049.75"
    assert d1["pagination"]["total_count"] == 3 and d1["pagination"]["has_more"] is True
    assert d1["invoices"][0]["invoice_no"] == f"{code_a}-INV-000001"
    assert d2["invoices"][0]["invoice_no"] == f"{code_a}-INV-000002"

    for bad_q in ("limit=0", "limit=101", "limit=abc", "offset=-1"):
        assert client.get(
            f"/api/erp/payments/students/{stu_active}/outstanding?{bad_q}",
            headers=_h(toks["admin_a"]),
        ).status_code == 400

    resp_s2 = client.get(
        f"/api/erp/payments/students/{stu_inactive_enr}/outstanding",
        headers=_h(toks["cashier_a"]),
    )
    assert resp_s2.status_code == 200
    d_s2 = resp_s2.get_json()["data"]
    assert d_s2["student"]["current_class"] is None
    assert d_s2["student"]["current_section"] is None
    assert d_s2["total_outstanding"] == "650.00"

    # Student with zero remaining dues
    resp_s3 = client.get(
        f"/api/erp/payments/students/{stu_zero}/outstanding",
        headers=_h(toks["cashier_a"]),
    )
    assert resp_s3.status_code == 200
    d_s3 = resp_s3.get_json()["data"]
    assert d_s3["total_outstanding"] == "0.00"
    assert d_s3["invoices"] == []
    assert d_s3["pagination"]["total_count"] == 0 and d_s3["pagination"]["has_more"] is False

    assert _snapshot_financial_state(db, step9c_env["sch_a"]) == before_fin


def test_student_outstanding_rbac_isolation_entitlements_and_subscriptions(step9c_env):
    client = step9c_env["client"]
    toks = step9c_env["tokens"]
    stu_active = step9c_env["stu_active"]
    sch_a = step9c_env["sch_a"]
    app = step9c_env["app"]
    db = app.extensions["db"]

    assert client.get(f"/api/erp/payments/students/{stu_active}/outstanding").status_code == 401
    for role_key in ("teacher_a", "qr_staff_a", "super_admin"):
        assert client.get(
            f"/api/erp/payments/students/{stu_active}/outstanding",
            headers=_h(toks[role_key]),
        ).status_code == 403

    r_unk = client.get(f"/api/erp/payments/students/{uuid.uuid4()}/outstanding", headers=_h(toks["admin_a"]))
    assert r_unk.status_code == 404 and r_unk.get_json()["error"]["code"] == "STUDENT_NOT_FOUND"

    r_cross = client.get(f"/api/erp/payments/students/{stu_active}/outstanding", headers=_h(toks["admin_b"]))
    assert r_cross.status_code == 404 and r_cross.get_json()["error"]["code"] == "STUDENT_NOT_FOUND"

    assert client.get("/api/erp/payments/students/not-a-uuid/outstanding", headers=_h(toks["admin_a"])).status_code == 400

    try:
        assert client.put(
            f"/api/erp/platform/schools/{sch_a}/modules/PAYMENTS",
            headers=_h(toks["super_admin"]),
            json={"is_enabled": False},
        ).status_code == 200
        r_mod_off = client.get(f"/api/erp/payments/students/{stu_active}/outstanding", headers=_h(toks["admin_a"]))
        assert r_mod_off.status_code == 403 and r_mod_off.get_json()["error"]["code"] == "MODULE_DISABLED"

        _restore_active_entitlements(app, client, toks["super_admin"], sch_a)
        now = datetime.now(timezone.utc)
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE school_subscriptions SET status = 'GRACE', grace_policy = 'READ_ONLY', ends_at = %s, grace_ends_at = %s WHERE school_id = %s AND subscription_scope = 'ERP';",
                    (now - timedelta(hours=1), now + timedelta(days=3), sch_a),
                )
        assert client.get(f"/api/erp/payments/students/{stu_active}/outstanding", headers=_h(toks["cashier_a"])).status_code == 200

        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE school_subscriptions SET grace_policy = 'BLOCK_BILLING' WHERE school_id = %s AND subscription_scope = 'ERP';", (sch_a,))
        assert client.get(f"/api/erp/payments/students/{stu_active}/outstanding", headers=_h(toks["cashier_a"])).status_code == 200

        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE school_subscriptions SET grace_policy = 'LOCKED' WHERE school_id = %s AND subscription_scope = 'ERP';", (sch_a,))
        r_lock = client.get(f"/api/erp/payments/students/{stu_active}/outstanding", headers=_h(toks["cashier_a"]))
        assert r_lock.status_code == 403 and r_lock.get_json()["error"]["code"] == "SUBSCRIPTION_INACTIVE"

        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE school_subscriptions SET status = 'EXPIRED', grace_ends_at = NULL WHERE school_id = %s AND subscription_scope = 'ERP';", (sch_a,))
        r_exp = client.get(f"/api/erp/payments/students/{stu_active}/outstanding", headers=_h(toks["admin_a"]))
        assert r_exp.status_code == 403 and r_exp.get_json()["error"]["code"] == "SUBSCRIPTION_INACTIVE"
    finally:
        _restore_active_entitlements(app, client, toks["super_admin"], sch_a)

    # Step 9F.2 refund route is registered: validates payload for TEACHER_ADMIN and enforces RBAC
    assert client.post("/api/erp/payments/refunds", headers=_h(toks["admin_a"]), json={}).status_code == 400
    assert client.post("/api/erp/payments/refunds", headers=_h(toks["teacher_a"]), json={}).status_code == 403
    assert client.post(f"/api/erp/payments/refunds/{uuid.uuid4()}/approve", headers=_h(toks["cashier_a"]), json={}).status_code == 403


# ===========================================================================
# Step 9C.3 Tests — Payment Preview API (All 22 Required Scenarios)
# ===========================================================================


def test_preview_01_full_payment(step9c_env):
    client = step9c_env["client"]
    tok = step9c_env["tokens"]["cashier_a"]
    r = _preview_post(
        client,
        tok,
        {
            "student_id": step9c_env["stu_active"],
            "payment_mode": "CASH",
            "total_amount": "500.25",
            "payer_name": "Parent Sharma",
            "allocations": [{"invoice_id": step9c_env["inv_curr_2"], "amount": "500.25"}],
        },
    )
    assert r.status_code == 200, r.get_json()
    d = r.get_json()["data"]
    assert d["status"] == "PREVIEWED"
    assert d["payment_mode"] == "CASH"
    assert d["is_estimate"] is True and d["balances_are_estimates"] is True
    assert d["manual_confirmation"]["required"] is True and d["manual_confirmation"]["confirmed"] is False
    assert d["total_payment_amount"] == "500.25"
    assert d["total_outstanding_before"] == "2049.75"
    assert d["projected_outstanding_after"] == "1549.50"
    alloc = d["allocations"][0]
    assert alloc["remaining_before"] == "500.25"
    assert alloc["allocated_amount"] == "500.25"
    assert alloc["projected_remaining_after"] == "0.00"
    assert alloc["projected_status_after"] == "PAID"


def test_preview_02_partial_payment(step9c_env):
    client = step9c_env["client"]
    tok = step9c_env["tokens"]["admin_a"]
    r = _preview_post(
        client,
        tok,
        {
            "student_id": step9c_env["stu_active"],
            "payment_mode": "CASH",
            "total_amount": "249.50",
            "allocations": [{"invoice_id": step9c_env["inv_curr_partial"], "amount": "249.50"}],
        },
    )
    assert r.status_code == 200, r.get_json()
    d = r.get_json()["data"]
    alloc = d["allocations"][0]
    assert alloc["status_before"] == "PARTIAL"
    assert alloc["paid_before"] == "350.50"
    assert alloc["adjusted_before"] == "100.00"
    assert alloc["remaining_before"] == "749.50"
    assert alloc["projected_paid_after"] == "600.00"
    assert alloc["projected_remaining_after"] == "500.00"
    assert alloc["projected_status_after"] == "PARTIAL"


def test_preview_03_multiple_invoices(step9c_env):
    client = step9c_env["client"]
    tok = step9c_env["tokens"]["cashier_a"]
    r = _preview_post(
        client,
        tok,
        {
            "student_id": step9c_env["stu_active"],
            "payment_mode": "CASH",
            "total_amount": "800.00",
            "allocations": [
                {"invoice_id": step9c_env["inv_curr_partial"], "amount": "500.00"},
                {"invoice_id": step9c_env["inv_curr_2"], "amount": "300.00"},
            ],
        },
    )
    assert r.status_code == 200, r.get_json()
    d = r.get_json()["data"]
    assert len(d["allocations"]) == 2
    assert d["total_payment_amount"] == "800.00"
    assert d["projected_outstanding_after"] == "1249.75"
    sess = d["academic_session_attribution"]
    assert sess["is_mixed_session"] is False
    assert sess["academic_year_id"] == step9c_env["ay_curr"]
    assert sess["includes_previous_session"] is False


def test_preview_04_mixed_academic_session_allocation(step9c_env):
    client = step9c_env["client"]
    tok = step9c_env["tokens"]["cashier_a"]
    r = _preview_post(
        client,
        tok,
        {
            "student_id": step9c_env["stu_active"],
            "payment_mode": "CASH",
            "total_amount": "1000.00",
            "payer_name": "Student Guardian",
            "allocations": [
                {"invoice_id": step9c_env["inv_prev_1"], "amount": "700.00"},
                {"invoice_id": step9c_env["inv_curr_partial"], "amount": "300.00"},
            ],
        },
    )
    assert r.status_code == 200, r.get_json()
    d = r.get_json()["data"]
    sess = d["academic_session_attribution"]
    assert sess["is_mixed_session"] is True
    assert sess["academic_year_id"] is None
    assert sess["academic_year_code"] is None
    assert sess["includes_previous_session"] is True
    assert [s["year_code"] for s in sess["distinct_sessions"]] == ["2025-26", "2026-27"]
    assert d["summary"]["projected_previous_session_outstanding_after"] == "100.00"
    assert d["summary"]["projected_current_session_outstanding_after"] == "949.75"


def test_preview_05_invalid_zero_and_negative_amounts(step9c_env):
    client = step9c_env["client"]
    tok = step9c_env["tokens"]["admin_a"]
    for bad in ("0", "0.00", "-10.00", True, "abc", ""):
        r = _preview_post(
            client,
            tok,
            {
                "student_id": step9c_env["stu_active"],
                "payment_mode": "CASH",
                "total_amount": bad,
                "allocations": [{"invoice_id": step9c_env["inv_curr_2"], "amount": bad}],
            },
        )
        assert r.status_code == 400, (bad, r.get_json())


def test_preview_06_nan_infinity_overflow_and_excessive_precision(step9c_env):
    client = step9c_env["client"]
    tok = step9c_env["tokens"]["admin_a"]
    for bad_amt, expected_code in (
        ("NaN", "INVALID_MONETARY_AMOUNT"),
        ("Infinity", "INVALID_MONETARY_AMOUNT"),
        ("-Infinity", "INVALID_MONETARY_AMOUNT"),
        (100.5, "INVALID_MONETARY_AMOUNT"),
        ("100.123", "INVALID_MONETARY_PRECISION"),
        ("100.120", "INVALID_MONETARY_PRECISION"),
        ("1e-3", "INVALID_MONETARY_PRECISION"),
        ("10000000000.00", "MONETARY_OVERFLOW"),
    ):
        r = _preview_post(
            client,
            tok,
            {
                "student_id": step9c_env["stu_active"],
                "payment_mode": "CASH",
                "total_amount": bad_amt,
                "allocations": [{"invoice_id": step9c_env["inv_curr_2"], "amount": bad_amt}],
            },
        )
        assert r.status_code == 400 and r.get_json()["error"]["code"] == expected_code, (bad_amt, r.get_json())


def test_preview_07_allocation_total_mismatch_and_bounds(step9c_env):
    client = step9c_env["client"]
    tok = step9c_env["tokens"]["admin_a"]
    # Mismatch
    r_mis = _preview_post(
        client,
        tok,
        {
            "student_id": step9c_env["stu_active"],
            "payment_mode": "CASH",
            "total_amount": "500.00",
            "allocations": [{"invoice_id": step9c_env["inv_curr_2"], "amount": "499.99"}],
        },
    )
    assert r_mis.status_code == 400 and r_mis.get_json()["error"]["code"] == "ALLOCATION_TOTAL_MISMATCH"

    # Empty allocations
    r_empty = _preview_post(
        client,
        tok,
        {
            "student_id": step9c_env["stu_active"],
            "payment_mode": "CASH",
            "total_amount": "100.00",
            "allocations": [],
        },
    )
    assert r_empty.status_code == 400 and r_empty.get_json()["error"]["code"] == "EMPTY_ALLOCATIONS"

    # Too many allocations (>100)
    r_many = _preview_post(
        client,
        tok,
        {
            "student_id": step9c_env["stu_active"],
            "payment_mode": "CASH",
            "total_amount": "101.00",
            "allocations": [{"invoice_id": str(uuid.uuid4()), "amount": "1.00"} for _ in range(101)],
        },
    )
    assert r_many.status_code == 400 and r_many.get_json()["error"]["code"] == "TOO_MANY_ALLOCATIONS"


def test_preview_08_duplicate_invoice_ids(step9c_env):
    client = step9c_env["client"]
    tok = step9c_env["tokens"]["cashier_a"]
    r = _preview_post(
        client,
        tok,
        {
            "student_id": step9c_env["stu_active"],
            "payment_mode": "CASH",
            "total_amount": "200.00",
            "allocations": [
                {"invoice_id": step9c_env["inv_curr_2"], "amount": "100.00"},
                {"invoice_id": step9c_env["inv_curr_2"], "amount": "100.00"},
            ],
        },
    )
    assert r.status_code == 400 and r.get_json()["error"]["code"] == "DUPLICATE_INVOICE_ID"


def test_preview_09_allocation_exceeding_outstanding_balance(step9c_env):
    client = step9c_env["client"]
    tok = step9c_env["tokens"]["cashier_a"]
    r = _preview_post(
        client,
        tok,
        {
            "student_id": step9c_env["stu_active"],
            "payment_mode": "CASH",
            "total_amount": "500.26",
            "allocations": [{"invoice_id": step9c_env["inv_curr_2"], "amount": "500.26"}],
        },
    )
    assert r.status_code == 400 and r.get_json()["error"]["code"] == "ALLOCATION_EXCEEDS_BALANCE"


def test_preview_10_draft_void_and_settled_invoice_rejection(step9c_env):
    client = step9c_env["client"]
    tok = step9c_env["tokens"]["admin_a"]
    for inv_key, code in (
        ("inv_draft", "INVOICE_NOT_COLLECTIBLE"),
        ("inv_void", "INVOICE_NOT_COLLECTIBLE"),
        ("inv_paid", "INVOICE_ALREADY_SETTLED"),
    ):
        r = _preview_post(
            client,
            tok,
            {
                "student_id": step9c_env["stu_active"],
                "payment_mode": "CASH",
                "total_amount": "10.00",
                "allocations": [{"invoice_id": step9c_env[inv_key], "amount": "10.00"}],
            },
        )
        assert r.status_code == 400 and r.get_json()["error"]["code"] == code, (inv_key, r.get_json())


def test_preview_11_cross_school_invoice_and_student_rejection(step9c_env):
    client = step9c_env["client"]
    tok_a = step9c_env["tokens"]["admin_a"]
    tok_b = step9c_env["tokens"]["admin_b"]

    # Admin A + School B student -> 404
    r1 = _preview_post(
        client,
        tok_a,
        {
            "student_id": step9c_env["stu_b"],
            "payment_mode": "CASH",
            "total_amount": "100.00",
            "allocations": [{"invoice_id": step9c_env["inv_b1"], "amount": "100.00"}],
        },
    )
    assert r1.status_code == 404 and r1.get_json()["error"]["code"] == "STUDENT_NOT_FOUND"

    # Admin A + School A student + School B invoice -> 404 INVOICE_NOT_FOUND
    r2 = _preview_post(
        client,
        tok_a,
        {
            "student_id": step9c_env["stu_active"],
            "payment_mode": "CASH",
            "total_amount": "100.00",
            "allocations": [{"invoice_id": step9c_env["inv_b1"], "amount": "100.00"}],
        },
    )
    assert r2.status_code == 404 and r2.get_json()["error"]["code"] == "INVOICE_NOT_FOUND"

    # Admin B + School A student -> 404
    r3 = _preview_post(
        client,
        tok_b,
        {
            "student_id": step9c_env["stu_active"],
            "payment_mode": "CASH",
            "total_amount": "100.00",
            "allocations": [{"invoice_id": step9c_env["inv_curr_2"], "amount": "100.00"}],
        },
    )
    assert r3.status_code == 404 and r3.get_json()["error"]["code"] == "STUDENT_NOT_FOUND"


def test_preview_12_different_student_invoice_rejection(step9c_env):
    client = step9c_env["client"]
    tok = step9c_env["tokens"]["cashier_a"]
    r = _preview_post(
        client,
        tok,
        {
            "student_id": step9c_env["stu_active"],
            "payment_mode": "CASH",
            "total_amount": "100.00",
            "allocations": [{"invoice_id": step9c_env["inv_s2_prev"], "amount": "100.00"}],
        },
    )
    assert r.status_code == 400 and r.get_json()["error"]["code"] == "INVOICE_STUDENT_MISMATCH"


def test_preview_13_manual_payment_reference_validation(step9c_env):
    client = step9c_env["client"]
    tok = step9c_env["tokens"]["cashier_a"]

    # Non-cash modes succeed with safe manual refs; OTHER requires meaningful description
    for mode, extra in (
        ("UPI", {"instrument_ref": "UTR429018273612", "instrument_date": "2026-10-05"}),
        ("BANK_TRANSFER", {"instrument_ref": "BNK-TRF-998811", "bank_name": "SBI Dehradun"}),
        ("NEFT", {"instrument_ref": "NEFT261005991"}),
        ("RTGS", {"instrument_ref": "RTGS261005992"}),
        ("IMPS", {"instrument_ref": "IMPS261005993"}),
        ("CARD", {"instrument_ref": "POS-SLIP-77881"}),
        ("OTHER", {"instrument_ref": "DD-445566", "other_mode_description": "Bank Demand Draft"}),
    ):
        r = _preview_post(
            client,
            tok,
            {
                "student_id": step9c_env["stu_active"],
                "payment_mode": mode,
                "total_amount": "100.00",
                "allocations": [{"invoice_id": step9c_env["inv_curr_2"], "amount": "100.00"}],
                **extra,
            },
        )
        assert r.status_code == 200, (mode, r.get_json())
        d = r.get_json()["data"]
        assert d["payment_mode"] == mode
        assert d["manual_confirmation"]["confirmed"] is False

        # Missing instrument_ref fails for all non-cash modes
        r_noref = _preview_post(
            client,
            tok,
            {
                "student_id": step9c_env["stu_active"],
                "payment_mode": mode,
                "total_amount": "100.00",
                "allocations": [{"invoice_id": step9c_env["inv_curr_2"], "amount": "100.00"}],
                **({k: v for k, v in extra.items() if k != "instrument_ref"}),
            },
        )
        assert r_noref.status_code == 400 and r_noref.get_json()["error"]["code"] == "MISSING_PAYMENT_REFERENCE"

    # CARD rejects raw 16-digit PAN in instrument_ref
    r_pan = _preview_post(
        client,
        tok,
        {
            "student_id": step9c_env["stu_active"],
            "payment_mode": "CARD",
            "total_amount": "100.00",
            "instrument_ref": "4111-2222-3333-4444",
            "allocations": [{"invoice_id": step9c_env["inv_curr_2"], "amount": "100.00"}],
        },
    )
    assert r_pan.status_code == 400 and r_pan.get_json()["error"]["code"] == "SENSITIVE_PAYMENT_DATA_REJECTED"

    # OTHER rejects missing or meaningless description
    for bad_desc in (None, "na", "---"):
        payload = {
            "student_id": step9c_env["stu_active"],
            "payment_mode": "OTHER",
            "total_amount": "100.00",
            "instrument_ref": "DD-445566",
            "allocations": [{"invoice_id": step9c_env["inv_curr_2"], "amount": "100.00"}],
        }
        if bad_desc is not None:
            payload["other_mode_description"] = bad_desc
        r_bad = _preview_post(client, tok, payload)
        assert r_bad.status_code == 400 and r_bad.get_json()["error"]["code"] == "MISSING_OTHER_MODE_DESCRIPTION"


def test_preview_14_gateway_and_cheque_rejection(step9c_env):
    client = step9c_env["client"]
    tok = step9c_env["tokens"]["cashier_a"]
    for mode, expected_code in (
        ("ONLINE_GATEWAY", "ONLINE_GATEWAY_PROHIBITED"),
        ("CHEQUE", "PAYMENT_MODE_UNAVAILABLE"),
        ("CRYPTO", "INVALID_PAYMENT_MODE"),
    ):
        r = _preview_post(
            client,
            tok,
            {
                "student_id": step9c_env["stu_active"],
                "payment_mode": mode,
                "total_amount": "100.00",
                "instrument_ref": "REF-12345",
                "allocations": [{"invoice_id": step9c_env["inv_curr_2"], "amount": "100.00"}],
            },
        )
        assert r.status_code == 400 and r.get_json()["error"]["code"] == expected_code


def test_preview_15_sensitive_and_unsupported_field_rejection(step9c_env):
    client = step9c_env["client"]
    tok = step9c_env["tokens"]["admin_a"]
    for field_name in ("card_number", "pan", "cvv", "pin", "upi_pin", "otp", "bank_password", "banking_credentials"):
        r = _preview_post(
            client,
            tok,
            {
                "student_id": step9c_env["stu_active"],
                "payment_mode": "CARD",
                "total_amount": "100.00",
                "instrument_ref": "POS-99881",
                field_name: "9999",
                "allocations": [{"invoice_id": step9c_env["inv_curr_2"], "amount": "100.00"}],
            },
        )
        assert r.status_code == 400 and r.get_json()["error"]["code"] == "SENSITIVE_PAYMENT_DATA_REJECTED"

    # Nested sensitive field inside allocation rejected
    r_nested = _preview_post(
        client,
        tok,
        {
            "student_id": step9c_env["stu_active"],
            "payment_mode": "CARD",
            "total_amount": "100.00",
            "instrument_ref": "POS-99881",
            "allocations": [{"invoice_id": step9c_env["inv_curr_2"], "amount": "100.00", "cvv": "123"}],
        },
    )
    assert r_nested.status_code == 400 and r_nested.get_json()["error"]["code"] == "SENSITIVE_PAYMENT_DATA_REJECTED"

    # Unsupported advance / auto allocation fields rejected
    for extra in ({"advance_amount": "50.00"}, {"auto_allocate": True}):
        r_dis = _preview_post(
            client,
            tok,
            {
                "student_id": step9c_env["stu_active"],
                "payment_mode": "CASH",
                "total_amount": "100.00",
                "allocations": [{"invoice_id": step9c_env["inv_curr_2"], "amount": "100.00"}],
                **extra,
            },
        )
        assert r_dis.status_code == 400 and r_dis.get_json()["error"]["code"] == "DISALLOWED_FIELD"


def test_preview_16_unauthorized_role_rejection(step9c_env):
    client = step9c_env["client"]
    toks = step9c_env["tokens"]
    payload = {
        "student_id": step9c_env["stu_active"],
        "payment_mode": "CASH",
        "total_amount": "100.00",
        "allocations": [{"invoice_id": step9c_env["inv_curr_2"], "amount": "100.00"}],
    }
    assert client.post("/api/erp/payments/preview", json=payload).status_code == 401
    for rk in ("teacher_a", "qr_staff_a", "super_admin"):
        assert _preview_post(client, toks[rk], payload).status_code == 403

    assert "payments:preview" in SCHOOL_ACTIVE_PERMISSIONS
    assert "payments:collect" in SCHOOL_ACTIVE_PERMISSIONS
    assert "payments:refunds:create" in FUTURE_PERMISSION_NAMESPACES["payments"]


def test_preview_17_disabled_module_and_restricted_subscriptions(step9c_env):
    app = step9c_env["app"]
    client = step9c_env["client"]
    toks = step9c_env["tokens"]
    sch_a = step9c_env["sch_a"]
    db = app.extensions["db"]
    payload = {
        "student_id": step9c_env["stu_active"],
        "payment_mode": "CASH",
        "total_amount": "100.00",
        "allocations": [{"invoice_id": step9c_env["inv_curr_2"], "amount": "100.00"}],
    }

    try:
        assert client.put(
            f"/api/erp/platform/schools/{sch_a}/modules/PAYMENTS",
            headers=_h(toks["super_admin"]),
            json={"is_enabled": False},
        ).status_code == 200
        r_mod = _preview_post(client, toks["admin_a"], payload)
        assert r_mod.status_code == 403 and r_mod.get_json()["error"]["code"] == "MODULE_DISABLED"

        _restore_active_entitlements(app, client, toks["super_admin"], sch_a)
        now = datetime.now(timezone.utc)

        for gp, code in (
            ("READ_ONLY", "SUBSCRIPTION_GRACE_READ_ONLY"),
            ("BLOCK_BILLING", "SUBSCRIPTION_GRACE_BILLING_BLOCKED"),
            ("LOCKED", "SUBSCRIPTION_INACTIVE"),
        ):
            with db.transaction() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE school_subscriptions SET status = 'GRACE', grace_policy = %s, ends_at = %s, grace_ends_at = %s WHERE school_id = %s AND subscription_scope = 'ERP';",
                        (gp, now - timedelta(hours=1), now + timedelta(days=2), sch_a),
                    )
            r_gp = _preview_post(client, toks["cashier_a"], payload)
            assert r_gp.status_code == 403 and r_gp.get_json()["error"]["code"] == code, (gp, r_gp.get_json())

        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE school_subscriptions SET status = 'EXPIRED', grace_ends_at = NULL WHERE school_id = %s AND subscription_scope = 'ERP';", (sch_a,))
        r_exp = _preview_post(client, toks["admin_a"], payload)
        assert r_exp.status_code == 403 and r_exp.get_json()["error"]["code"] == "SUBSCRIPTION_INACTIVE"

        # Inactive school rejected at active-identity check (401/403)
        _restore_active_entitlements(app, client, toks["super_admin"], sch_a)
        tok_inact = toks["admin_a"]
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE school_registry SET status = 'INACTIVE' WHERE id = %s;", (sch_a,))
        r_inact = _preview_post(client, tok_inact, payload)
        assert r_inact.status_code in (401, 403)
    finally:
        _restore_active_entitlements(app, client, toks["super_admin"], sch_a)


def test_preview_18_hash_determinism(step9c_env):
    client = step9c_env["client"]
    tok = step9c_env["tokens"]["cashier_a"]
    p1 = {
        "student_id": step9c_env["stu_active"],
        "payment_mode": "UPI",
        "total_amount": "1000.00",
        "instrument_ref": "UTR889900112233",
        "allocations": [
            {"invoice_id": step9c_env["inv_prev_1"], "amount": "700.00"},
            {"invoice_id": step9c_env["inv_curr_partial"], "amount": "300.00"},
        ],
    }
    p2 = {
        "student_id": step9c_env["stu_active"],
        "payment_mode": "UPI",
        "total_amount": "1000.00",
        "instrument_ref": "UTR889900112233",
        "allocations": [
            {"invoice_id": step9c_env["inv_curr_partial"], "amount": "300.00"},
            {"invoice_id": step9c_env["inv_prev_1"], "amount": "700.00"},
        ],
    }
    d1 = _preview_post(client, tok, p1).get_json()["data"]
    d2 = _preview_post(client, tok, p2).get_json()["data"]
    assert len(d1["preview_hash"]) == 64 and len(d1["state_fingerprint"]) == 64
    assert d1["preview_id"] != d2["preview_id"]
    assert d1["preview_hash"] == d2["preview_hash"]
    assert d1["state_fingerprint"] == d2["state_fingerprint"]


def test_preview_19_state_fingerprint_sensitivity(step9c_env):
    app = step9c_env["app"]
    client = step9c_env["client"]
    tok = step9c_env["tokens"]["cashier_a"]
    db = app.extensions["db"]
    payload = {
        "student_id": step9c_env["stu_active"],
        "payment_mode": "CASH",
        "total_amount": "100.00",
        "allocations": [{"invoice_id": step9c_env["inv_curr_2"], "amount": "100.00"}],
    }
    base_d = _preview_post(client, tok, payload).get_json()["data"]

    try:
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE fee_invoices SET paid_amount = 50.00, status = 'PARTIAL' WHERE id = %s;",
                    (step9c_env["inv_curr_2"],),
                )
        changed_d = _preview_post(client, tok, payload).get_json()["data"]
        assert changed_d["state_fingerprint"] != base_d["state_fingerprint"]
        assert changed_d["preview_hash"] != base_d["preview_hash"]
        assert changed_d["allocations"][0]["remaining_before"] == "450.25"
    finally:
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE fee_invoices SET paid_amount = 0.00, status = 'ISSUED' WHERE id = %s;",
                    (step9c_env["inv_curr_2"],),
                )


def test_preview_20_preview_expiry_and_bounded_cleanup(step9c_env):
    app = step9c_env["app"]
    client = step9c_env["client"]
    tok = step9c_env["tokens"]["admin_a"]
    sch_a = step9c_env["sch_a"]
    db = app.extensions["db"]

    r = _preview_post(
        client,
        tok,
        {
            "student_id": step9c_env["stu_active"],
            "payment_mode": "CASH",
            "total_amount": "100.00",
            "allocations": [{"invoice_id": step9c_env["inv_curr_2"], "amount": "100.00"}],
        },
    )
    assert r.status_code == 200
    d = r.get_json()["data"]
    exp_dt = datetime.fromisoformat(d["expires_at"])
    ttl_delta = (exp_dt - datetime.now(timezone.utc)).total_seconds()
    assert 800 <= ttl_delta <= 920 and d["preview_ttl_seconds"] == 900

    # Insert one expired PREVIEWED row and one old EXECUTED row; trigger cleanup via new preview
    stale_id = str(uuid.uuid4())
    exec_id = str(uuid.uuid4())
    past = datetime.now(timezone.utc) - timedelta(hours=2)
    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO payment_preview_batches (
                    id, school_id, created_by, created_by_role, primary_student_id,
                    payment_mode, total_amount, allocated_amount, advance_amount,
                    preview_hash, state_fingerprint, preview_payload, preview_expires_at, status
                ) VALUES
                    (%s, %s, %s, 'TEACHER_ADMIN', %s, 'CASH', 50.00, 50.00, 0.00, %s, %s, '{}'::jsonb, %s, 'PREVIEWED'),
                    (%s, %s, %s, 'TEACHER_ADMIN', %s, 'CASH', 60.00, 60.00, 0.00, %s, %s, '{}'::jsonb, %s, 'EXECUTED');
                """,
                (
                    stale_id, sch_a, step9c_env["admin_a"], step9c_env["stu_active"], "a" * 64, "b" * 64, past,
                    exec_id, sch_a, step9c_env["admin_a"], step9c_env["stu_active"], "c" * 64, "d" * 64, past,
                ),
            )

    r2 = _preview_post(
        client,
        tok,
        {
            "student_id": step9c_env["stu_active"],
            "payment_mode": "CASH",
            "total_amount": "100.00",
            "allocations": [{"invoice_id": step9c_env["inv_curr_2"], "amount": "100.00"}],
        },
    )
    assert r2.status_code == 200
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id::text, status FROM payment_preview_batches WHERE id = ANY(%s::uuid[]);",
                ([stale_id, exec_id],),
            )
            statuses = dict(cur.fetchall())
    assert statuses[stale_id] == "EXPIRED"
    assert statuses[exec_id] == "EXECUTED"


def test_preview_21_creator_and_school_binding(step9c_env):
    app = step9c_env["app"]
    client = step9c_env["client"]
    toks = step9c_env["tokens"]
    db = app.extensions["db"]

    payload = {
        "student_id": step9c_env["stu_active"],
        "payment_mode": "CASH",
        "total_amount": "150.00",
        "allocations": [{"invoice_id": step9c_env["inv_curr_2"], "amount": "150.00"}],
    }
    d_cashier = _preview_post(client, toks["cashier_a"], payload).get_json()["data"]
    d_admin = _preview_post(client, toks["admin_a"], payload).get_json()["data"]

    assert d_cashier["created_by"] == step9c_env["cashier_id"]
    assert d_cashier["created_by_role"] == "CASHIER"
    assert d_admin["created_by"] == step9c_env["admin_a"]
    assert d_admin["created_by_role"] == "TEACHER_ADMIN"
    assert d_cashier["preview_hash"] != d_admin["preview_hash"]

    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT school_id::text, created_by::text, created_by_role, status FROM payment_preview_batches WHERE id = %s;",
                (d_cashier["preview_id"],),
            )
            row = cur.fetchone()
    assert row == (step9c_env["sch_a"], step9c_env["cashier_id"], "CASHIER", "PREVIEWED")


def test_preview_22_zero_financial_mutations(step9c_env):
    app = step9c_env["app"]
    client = step9c_env["client"]
    tok = step9c_env["tokens"]["cashier_a"]
    sch_a = step9c_env["sch_a"]
    db = app.extensions["db"]

    before = _snapshot_financial_state(db, sch_a)
    r_ok = _preview_post(
        client,
        tok,
        {
            "student_id": step9c_env["stu_active"],
            "payment_mode": "UPI",
            "total_amount": "800.00",
            "instrument_ref": "UTR998877665544",
            "allocations": [{"invoice_id": step9c_env["inv_prev_1"], "amount": "800.00"}],
        },
    )
    assert r_ok.status_code == 200
    after = _snapshot_financial_state(db, sch_a)
    assert after == before, f"Financial state changed during preview: before={before}, after={after}"


# ===========================================================================
# Step 9C.4 Helpers & 30 Mandatory Atomic Payment Confirmation Tests
# ===========================================================================


def _provision_9c4_school(step9c_env, *, with_sibling: bool = False, seed_ledger: bool = False) -> dict:
    app = step9c_env["app"]
    client = step9c_env["client"]
    sa_tok = step9c_env["tokens"]["super_admin"]
    db = app.extensions["db"]

    sch_id = str(uuid.uuid4())
    code = f"C94{uuid.uuid4().hex[:5].upper()}"
    admin_id = str(uuid.uuid4())
    ay_prev = str(uuid.uuid4())
    ay_curr = str(uuid.uuid4())
    cls_id = str(uuid.uuid4())
    sec_id = str(uuid.uuid4())
    stu_1 = str(uuid.uuid4())
    stu_sib = str(uuid.uuid4())
    enr_prev = str(uuid.uuid4())
    enr_curr = str(uuid.uuid4())
    enr_sib = str(uuid.uuid4())

    inv_prev_1 = str(uuid.uuid4())       # 800.00 due (2025-26 ISSUED)
    inv_curr_partial = str(uuid.uuid4())  # 1200.00 total, 350.50 paid, 100.00 adj -> 749.50 due (2026-27 PARTIAL)
    inv_curr_2 = str(uuid.uuid4())       # 500.25 due (2026-27 ISSUED)
    inv_sib = str(uuid.uuid4())          # 450.00 due (sibling)

    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO school_registry (
                    id, school_code, school_name, status, approval_status,
                    address_line1, city, state, pincode, country, is_test
                ) VALUES (
                    %s, %s, 'Step9C4 Modern School', 'ACTIVE', 'APPROVED',
                    '10 Rajpur Road', 'Dehradun', 'Uttarakhand', '248001', 'India', TRUE
                );

                INSERT INTO staff_registry (id, school_id, staff_code, source_table, full_name, role, status, is_test)
                VALUES (%s, %s, %s, 'admin_users', 'Admin Collector 9C4', 'TEACHER_ADMIN', 'active', TRUE);

                INSERT INTO academic_years (id, school_id, year_code, name, start_date, end_date, is_current, status)
                VALUES
                    (%s, %s, '2025-26', 'Academic Year 2025-26', '2025-04-01', '2026-03-31', FALSE, 'ACTIVE'),
                    (%s, %s, '2026-27', 'Academic Year 2026-27', '2026-04-01', '2027-03-31', TRUE, 'ACTIVE');

                INSERT INTO classes (id, school_id, class_code, name, numeric_order)
                VALUES (%s, %s, 'G6', 'Class 6', 6);

                INSERT INTO sections (id, school_id, class_id, name, capacity)
                VALUES (%s, %s, %s, 'B', 35);

                INSERT INTO students (
                    id, school_id, student_code, admission_no, first_name, full_name,
                    date_of_birth, gender, blood_group, aadhaar_last4,
                    pen_number, apaar_id, permanent_address_line1, status
                ) VALUES (
                    %s, %s, %s, 'ADM-9C4-001', 'Vihaan', 'Vihaan Rawat',
                    '2014-05-10', 'MALE', 'A+', '9123',
                    '11122233344', '999888777666', 'Hidden Residential Street', 'ACTIVE'
                );

                INSERT INTO student_medical_profiles (school_id, student_id, allergies, existing_medical_conditions, emergency_contact_number)
                VALUES (%s, %s, 'Confidential Dust Allergy', 'Private Asthma Note', '9800001122');

                INSERT INTO student_enrollments (
                    id, school_id, student_id, academic_year_id, class_id, section_id, roll_no, enrollment_status
                ) VALUES
                    (%s, %s, %s, %s, %s, %s, '03', 'PROMOTED'),
                    (%s, %s, %s, %s, %s, %s, '08', 'ACTIVE');

                INSERT INTO fee_invoices (
                    id, school_id, invoice_no, student_id, academic_year_id, enrollment_id,
                    billing_period, issue_date, due_date, subtotal_amount, discount_amount,
                    fine_amount, total_amount, paid_amount, adjusted_amount, status, created_by
                ) VALUES
                    (%s, %s, %s, %s, %s, %s, 'ANNUAL-2025', '2025-04-10', '2025-05-10', 800.00, 0.00, 0.00, 800.00, 0.00, 0.00, 'ISSUED', %s),
                    (%s, %s, %s, %s, %s, %s, '2026-10', '2026-10-01', '2099-10-15', 1200.00, 0.00, 0.00, 1200.00, 350.50, 100.00, 'PARTIAL', %s),
                    (%s, %s, %s, %s, %s, %s, '2026-11', '2026-11-01', '2099-11-15', 500.25, 0.00, 0.00, 500.25, 0.00, 0.00, 'ISSUED', %s);
                """,
                (
                    sch_id, code,
                    admin_id, sch_id, f"{code}-ADM-1",
                    ay_prev, sch_id,
                    ay_curr, sch_id,
                    cls_id, sch_id,
                    sec_id, sch_id, cls_id,
                    stu_1, sch_id, f"{code}-S-0001",
                    sch_id, stu_1,
                    enr_prev, sch_id, stu_1, ay_prev, cls_id, sec_id,
                    enr_curr, sch_id, stu_1, ay_curr, cls_id, sec_id,
                    inv_prev_1, sch_id, f"{code}-INV-000001", stu_1, ay_prev, enr_prev, admin_id,
                    inv_curr_partial, sch_id, f"{code}-INV-000002", stu_1, ay_curr, enr_curr, admin_id,
                    inv_curr_2, sch_id, f"{code}-INV-000003", stu_1, ay_curr, enr_curr, admin_id,
                ),
            )

            if seed_ledger:
                # Opening debit/credit charges matching the three invoices so net ledger balance == 2049.75
                cur.execute(
                    """
                    INSERT INTO student_fee_ledger (
                        school_id, student_id, academic_year_id, entry_type, direction,
                        amount, balance_after, reference_type, reference_id, reference_code,
                        description, posted_by, posted_at
                    ) VALUES
                        (%s, %s, %s, 'INVOICE_CHARGE', 'DEBIT', 800.00, 800.00, 'INVOICE', %s, %s, 'Prev session charge', %s, CURRENT_TIMESTAMP - INTERVAL '5 days'),
                        (%s, %s, %s, 'INVOICE_CHARGE', 'DEBIT', 1200.00, 2000.00, 'INVOICE', %s, %s, 'Oct charge', %s, CURRENT_TIMESTAMP - INTERVAL '4 days'),
                        (%s, %s, %s, 'PAYMENT', 'CREDIT', 350.50, 1649.50, 'PAYMENT', %s, 'PRIOR-PAY', 'Prior partial payment', %s, CURRENT_TIMESTAMP - INTERVAL '3 days'),
                        (%s, %s, %s, 'WAIVER', 'CREDIT', 100.00, 1549.50, 'ADJUSTMENT', %s, 'PRIOR-WAIVER', 'Prior waiver', %s, CURRENT_TIMESTAMP - INTERVAL '2 days'),
                        (%s, %s, %s, 'INVOICE_CHARGE', 'DEBIT', 500.25, 2049.75, 'INVOICE', %s, %s, 'Nov charge', %s, CURRENT_TIMESTAMP - INTERVAL '1 day');
                    """,
                    (
                        sch_id, stu_1, ay_prev, inv_prev_1, f"{code}-INV-000001", admin_id,
                        sch_id, stu_1, ay_curr, inv_curr_partial, f"{code}-INV-000002", admin_id,
                        sch_id, stu_1, ay_curr, str(uuid.uuid4()), admin_id,
                        sch_id, stu_1, ay_curr, str(uuid.uuid4()), admin_id,
                        sch_id, stu_1, ay_curr, inv_curr_2, f"{code}-INV-000003", admin_id,
                    ),
                )

            if with_sibling:
                guard_id = str(uuid.uuid4())
                cur.execute(
                    """
                    INSERT INTO guardians (id, school_id, full_name, mobile)
                    VALUES (%s, %s, 'Vikram Rawat', '9811223344');

                    INSERT INTO students (
                        id, school_id, student_code, admission_no, first_name, full_name, status
                    ) VALUES (%s, %s, %s, 'ADM-9C4-002', 'Ananya', 'Ananya Rawat', 'ACTIVE');

                    INSERT INTO student_guardians (school_id, student_id, guardian_id, relationship, is_primary_contact)
                    VALUES
                        (%s, %s, %s, 'FATHER', TRUE),
                        (%s, %s, %s, 'FATHER', TRUE);

                    INSERT INTO student_enrollments (
                        id, school_id, student_id, academic_year_id, class_id, section_id, roll_no, enrollment_status
                    ) VALUES (%s, %s, %s, %s, %s, %s, '14', 'ACTIVE');

                    INSERT INTO fee_invoices (
                        id, school_id, invoice_no, student_id, academic_year_id, enrollment_id,
                        billing_period, issue_date, due_date, subtotal_amount, discount_amount,
                        fine_amount, total_amount, paid_amount, adjusted_amount, status, created_by
                    ) VALUES
                        (%s, %s, %s, %s, %s, %s, '2026-11', '2026-11-01', '2099-11-15', 450.00, 0.00, 0.00, 450.00, 0.00, 0.00, 'ISSUED', %s);
                    """,
                    (
                        guard_id, sch_id,
                        stu_sib, sch_id, f"{code}-S-0002",
                        sch_id, stu_1, guard_id,
                        sch_id, stu_sib, guard_id,
                        enr_sib, sch_id, stu_sib, ay_curr, cls_id, sec_id,
                        inv_sib, sch_id, f"{code}-INV-SIB-1", stu_sib, ay_curr, enr_sib, admin_id,
                    ),
                )

    now = datetime.now(timezone.utc)
    for scope in ("ERP", "ATTENDANCE"):
        assert client.post(
            f"/api/erp/platform/schools/{sch_id}/subscriptions",
            headers=_h(sa_tok),
            json={
                "subscription_scope": scope,
                "plan_code": f"{scope}-PRO",
                "plan_name": f"{scope} Pro",
                "status": "ACTIVE",
                "starts_at": (now - timedelta(days=1)).isoformat(),
                "ends_at": (now + timedelta(days=365)).isoformat(),
            },
        ).status_code == 201
    assert client.put(
        f"/api/erp/platform/schools/{sch_id}/modules/PAYMENTS",
        headers=_h(sa_tok),
        json={"is_enabled": True},
    ).status_code == 200

    def _mint_admin() -> str:
        tok, _ = app.extensions["token_service"].issue_access_token(
            user_id=admin_id,
            school_id=sch_id,
            identity_type="LEGACY_STAFF",
            role="TEACHER_ADMIN",
        )
        return tok

    r_c = client.post(
        "/api/erp/school/cashiers",
        headers=_h(_mint_admin()),
        json={"full_name": "Cashier 9C4", "mobile": f"98{uuid.uuid4().int % 10**8:08d}", "password": "CashierPass#9C4!"},
    )
    assert r_c.status_code == 201, r_c.get_json()
    c_data = r_c.get_json()["data"]["cashier"]
    cashier_id = c_data["id"]
    cashier_username = c_data.get("username") or c_data.get("user_code")

    def _mint_cashier() -> str:
        rl = client.post(
            "/api/erp/auth/cashier/login",
            json={"username": cashier_username, "password": "CashierPass#9C4!"},
        )
        assert rl.status_code == 200, rl.get_json()
        return rl.get_json()["data"]["access_token"]

    return FreshEnvDict(
        {
            "sch_id": sch_id,
            "code": code,
            "admin_id": admin_id,
            "cashier_id": cashier_id,
            "cashier_username": cashier_username,
            "stu_1": stu_1,
            "stu_sib": stu_sib,
            "ay_prev": ay_prev,
            "ay_curr": ay_curr,
            "inv_prev_1": inv_prev_1,
            "inv_curr_partial": inv_curr_partial,
            "inv_curr_2": inv_curr_2,
            "inv_sib": inv_sib,
        },
        token_factories={
            "tok_admin": _mint_admin,
            "tok_cashier": _mint_cashier,
        },
    )


def _create_preview(client, tok: str, payload: dict) -> dict:
    r = client.post("/api/erp/payments/preview", headers=_h(tok), json=payload)
    assert r.status_code == 200, r.get_json()
    return r.get_json()["data"]


def _confirm_post(client, tok: str, preview: dict, *, idempotency_key: str | None = None, confirmed_received=True, extra: dict | None = None):
    body = {
        "preview_id": preview["preview_id"],
        "preview_hash": preview["preview_hash"],
        "idempotency_key": idempotency_key or f"idem-{uuid.uuid4().hex}",
        "confirmed_received": confirmed_received,
    }
    if extra:
        body.update(extra)
    return client.post("/api/erp/payments", headers=_h(tok), json=body)


def test_collect_01_full_payment(step9c_env):
    s = _provision_9c4_school(step9c_env)
    client = step9c_env["client"]
    db = step9c_env["app"].extensions["db"]
    prev = _create_preview(
        client, s["tok_cashier"],
        {
            "student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "500.25",
            "allocations": [{"invoice_id": s["inv_curr_2"], "amount": "500.25"}],
        },
    )
    r = _confirm_post(client, s["tok_cashier"], prev, idempotency_key="k-full-1")
    assert r.status_code == 201, r.get_json()
    d = r.get_json()["data"]
    assert d["status"] == "COMPLETED"
    assert d["total_received_amount"] == "500.25"
    assert d["idempotent_replay"] is False
    assert d["updated_invoices"][0]["status"] == "PAID"
    assert d["updated_invoices"][0]["remaining_amount"] == "0.00"
    assert d["updated_student_outstanding"]["total_outstanding"] == "1549.50"

    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT paid_amount, status FROM fee_invoices WHERE id = %s;", (s["inv_curr_2"],))
            assert cur.fetchone() == (Decimal("500.25"), "PAID")


def test_collect_02_partial_payment(step9c_env):
    s = _provision_9c4_school(step9c_env)
    client = step9c_env["client"]
    prev = _create_preview(
        client, s["tok_admin"],
        {
            "student_id": s["stu_1"], "payment_mode": "UPI", "instrument_ref": "UTR20261206001",
            "total_amount": "249.50",
            "allocations": [{"invoice_id": s["inv_curr_partial"], "amount": "249.50"}],
        },
    )
    r = _confirm_post(client, s["tok_admin"], prev, idempotency_key="k-partial-1")
    assert r.status_code == 201, r.get_json()
    d = r.get_json()["data"]
    assert d["updated_invoices"][0]["status"] == "PARTIAL"
    assert d["updated_invoices"][0]["paid_amount"] == "600.00"
    assert d["updated_invoices"][0]["remaining_amount"] == "500.00"
    assert d["updated_student_outstanding"]["total_outstanding"] == "1800.25"


def test_collect_03_multiple_invoices(step9c_env):
    s = _provision_9c4_school(step9c_env)
    client = step9c_env["client"]
    db = step9c_env["app"].extensions["db"]
    prev = _create_preview(
        client, s["tok_cashier"],
        {
            "student_id": s["stu_1"], "payment_mode": "NEFT", "instrument_ref": "NEFT998811",
            "total_amount": "800.00",
            "allocations": [
                {"invoice_id": s["inv_curr_partial"], "amount": "500.00"},
                {"invoice_id": s["inv_curr_2"], "amount": "300.00"},
            ],
        },
    )
    r = _confirm_post(client, s["tok_cashier"], prev, idempotency_key="k-multi-1")
    assert r.status_code == 201
    d = r.get_json()["data"]
    assert len(d["allocations"]) == 2
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*), SUM(allocated_amount) FROM payment_allocations WHERE payment_id = %s;", (d["payment_id"],))
            assert cur.fetchone() == (2, Decimal("800.00"))


def test_collect_04_mixed_session_payment(step9c_env):
    s = _provision_9c4_school(step9c_env)
    client = step9c_env["client"]
    prev = _create_preview(
        client, s["tok_cashier"],
        {
            "student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "1000.00",
            "allocations": [
                {"invoice_id": s["inv_prev_1"], "amount": "700.00"},
                {"invoice_id": s["inv_curr_partial"], "amount": "300.00"},
            ],
        },
    )
    r = _confirm_post(client, s["tok_cashier"], prev)
    assert r.status_code == 201
    d = r.get_json()["data"]
    assert d["updated_student_outstanding"]["previous_session_outstanding"] == "100.00"
    assert d["updated_student_outstanding"]["current_session_outstanding"] == "949.75"
    assert d["updated_student_outstanding"]["total_outstanding"] == "1049.75"


def test_collect_05_previous_session_ledger_attribution(step9c_env):
    s = _provision_9c4_school(step9c_env, seed_ledger=True)
    client = step9c_env["client"]
    db = step9c_env["app"].extensions["db"]
    prev = _create_preview(
        client, s["tok_cashier"],
        {
            "student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "1000.00",
            "allocations": [
                {"invoice_id": s["inv_prev_1"], "amount": "700.00"},
                {"invoice_id": s["inv_curr_partial"], "amount": "300.00"},
            ],
        },
    )
    r = _confirm_post(client, s["tok_cashier"], prev)
    assert r.status_code == 201
    d = r.get_json()["data"]
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT academic_year_id::text, entry_type, direction, amount, balance_after, reference_type, reference_id::text, reference_code
                FROM student_fee_ledger
                WHERE school_id = %s AND reference_id = %s
                ORDER BY posted_at ASC, created_at ASC, id ASC;
                """,
                (s["sch_id"], d["payment_id"]),
            )
            rows = cur.fetchall()
    assert len(rows) == 2
    assert rows[0] == (s["ay_prev"], "PAYMENT", "CREDIT", Decimal("700.00"), Decimal("1349.75"), "PAYMENT", d["payment_id"], d["payment_no"])
    assert rows[1] == (s["ay_curr"], "PAYMENT", "CREDIT", Decimal("300.00"), Decimal("1049.75"), "PAYMENT", d["payment_id"], d["payment_no"])


def test_collect_06_correct_payment_and_receipt_ids(step9c_env):
    s = _provision_9c4_school(step9c_env)
    client = step9c_env["client"]
    p1 = _create_preview(
        client, s["tok_cashier"],
        {"student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "100.00", "allocations": [{"invoice_id": s["inv_curr_2"], "amount": "100.00"}]},
    )
    d1 = _confirm_post(client, s["tok_cashier"], p1).get_json()["data"]
    p2 = _create_preview(
        client, s["tok_cashier"],
        {"student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "50.00", "allocations": [{"invoice_id": s["inv_prev_1"], "amount": "50.00"}]},
    )
    d2 = _confirm_post(client, s["tok_cashier"], p2).get_json()["data"]
    assert d1["payment_no"] == f"{s['code']}-PAY-000001"
    assert d1["receipt_no"] == f"{s['code']}-RCP-000001"
    assert d2["payment_no"] == f"{s['code']}-PAY-000002"
    assert d2["receipt_no"] == f"{s['code']}-RCP-000002"


def test_collect_07_exact_ledger_and_invoice_balance_consistency(step9c_env):
    s = _provision_9c4_school(step9c_env, seed_ledger=True)
    client = step9c_env["client"]
    db = step9c_env["app"].extensions["db"]
    prev = _create_preview(
        client, s["tok_admin"],
        {
            "student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "1249.75",
            "allocations": [
                {"invoice_id": s["inv_curr_partial"], "amount": "749.50"},
                {"invoice_id": s["inv_curr_2"], "amount": "500.25"},
            ],
        },
    )
    d = _confirm_post(client, s["tok_admin"], prev).get_json()["data"]
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    COALESCE(SUM(amount) FILTER (WHERE direction = 'DEBIT'), 0.00)
                    - COALESCE(SUM(amount) FILTER (WHERE direction = 'CREDIT'), 0.00),
                    (SELECT balance_after FROM student_fee_ledger WHERE school_id = %s AND student_id = %s ORDER BY posted_at DESC, created_at DESC, id DESC LIMIT 1),
                    (SELECT SUM(total_amount - paid_amount - adjusted_amount) FROM fee_invoices WHERE school_id = %s AND student_id = %s AND status <> 'VOID')
                FROM student_fee_ledger
                WHERE school_id = %s AND student_id = %s;
                """,
                (s["sch_id"], s["stu_1"], s["sch_id"], s["stu_1"], s["sch_id"], s["stu_1"]),
            )
            net_ledger, last_bal, inv_due = cur.fetchone()
    assert net_ledger == last_bal == inv_due == Decimal(d["updated_student_outstanding"]["total_outstanding"]) == Decimal("800.00")


def test_collect_08_immutable_receipt_snapshots(step9c_env):
    s = _provision_9c4_school(step9c_env)
    client = step9c_env["client"]
    db = step9c_env["app"].extensions["db"]
    prev = _create_preview(
        client, s["tok_cashier"],
        {
            "student_id": s["stu_1"], "payment_mode": "UPI", "instrument_ref": "UTR776655443322",
            "payer_name": "Vikram Rawat Guardian", "total_amount": "500.25",
            "allocations": [{"invoice_id": s["inv_curr_2"], "amount": "500.25"}],
        },
    )
    d = _confirm_post(client, s["tok_cashier"], prev).get_json()["data"]
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT receipt_no, payer_name, total_amount, allocation_snapshot, branding_snapshot, payment_snapshot, pdf_file_id, status FROM receipts WHERE id = %s;",
                (d["receipt_id"],),
            )
            rcp_no, payer, tot, alloc_snap, brand_snap, pay_snap, pdf_id, status = cur.fetchone()

    assert rcp_no == d["receipt_no"]
    assert payer == "Vikram Rawat Guardian"
    assert tot == Decimal("500.25")
    assert pdf_id is None and status == "ACTIVE"
    assert brand_snap["school_code"] == s["code"]
    assert "branding_version" in brand_snap["branding"]
    assert pay_snap["receipt_no"] == d["receipt_no"] and pay_snap["payment_no"] == d["payment_no"]
    assert pay_snap["student"]["admission_no"] == "ADM-9C4-001"
    assert pay_snap["collected_by"]["actor_id"] == s["cashier_id"]
    assert "manual" in pay_snap["manual_verification_declaration"].lower()
    assert len(alloc_snap) == 1 and alloc_snap[0]["allocated_amount"] == "500.25"

    blob = json.dumps({"brand": brand_snap, "pay": pay_snap, "alloc": alloc_snap})
    forbidden_fields = (
        "allergies", "existing_medical_conditions", "medical_profile", "aadhaar_last4",
        "pen_number", "apaar_id", "permanent_address_line1", "permanent_address_line2",
        "emergency_contact_number", "password_hash", "signatory_assets",
        "principal_signature_file_id", "authorized_signature_file_id", "stamp_file_id",
    )
    forbidden_values = (
        "Confidential Dust Allergy", "Private Asthma Note", "9123", "11122233344",
        "999888777666", "Hidden Residential Street", "9800001122",
    )

    def assert_structured_snapshot_exclusion(value):
        if isinstance(value, dict):
            for key, nested in value.items():
                assert key not in forbidden_fields
                assert nested not in forbidden_values if isinstance(nested, str) else True
                assert_structured_snapshot_exclusion(nested)
        elif isinstance(value, list):
            for nested in value:
                assert_structured_snapshot_exclusion(nested)

    assert_structured_snapshot_exclusion({"brand": brand_snap, "pay": pay_snap, "alloc": alloc_snap})

    # Receipt immutability trigger rejects mutation
    with pytest.raises(Exception):
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE receipts SET payer_name = 'Tampered' WHERE id = %s;", (d["receipt_id"],))


def test_collect_09_successful_idempotent_replay(step9c_env):
    s1 = _provision_9c4_school(step9c_env)
    s2 = _provision_9c4_school(step9c_env)
    client = step9c_env["client"]
    shared_key = "SAME-CLIENT-KEY-1"

    p1 = _create_preview(
        client, s1["tok_cashier"],
        {"student_id": s1["stu_1"], "payment_mode": "CASH", "total_amount": "500.25", "allocations": [{"invoice_id": s1["inv_curr_2"], "amount": "500.25"}]},
    )
    r1 = _confirm_post(client, s1["tok_cashier"], p1, idempotency_key=shared_key)
    assert r1.status_code == 201 and r1.get_json()["data"]["idempotent_replay"] is False

    # Authorized replay returns HTTP 200 and identical IDs
    r1_rep = _confirm_post(client, s1["tok_cashier"], p1, idempotency_key=shared_key)
    assert r1_rep.status_code == 200
    d1, d_rep = r1.get_json()["data"], r1_rep.get_json()["data"]
    assert d_rep["idempotent_replay"] is True
    assert d_rep["payment_id"] == d1["payment_id"] and d_rep["receipt_no"] == d1["receipt_no"]

    # Different school safely uses the exact same client idempotency_key
    p2 = _create_preview(
        client, s2["tok_cashier"],
        {"student_id": s2["stu_1"], "payment_mode": "CASH", "total_amount": "500.25", "allocations": [{"invoice_id": s2["inv_curr_2"], "amount": "500.25"}]},
    )
    r2 = _confirm_post(client, s2["tok_cashier"], p2, idempotency_key=shared_key)
    assert r2.status_code == 201 and r2.get_json()["data"]["payment_id"] != d1["payment_id"]


def test_collect_10_replay_after_preview_expiry(step9c_env):
    s = _provision_9c4_school(step9c_env)
    client = step9c_env["client"]
    db = step9c_env["app"].extensions["db"]
    prev = _create_preview(
        client, s["tok_cashier"],
        {"student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "500.25", "allocations": [{"invoice_id": s["inv_curr_2"], "amount": "500.25"}]},
    )
    r1 = _confirm_post(client, s["tok_cashier"], prev, idempotency_key="k-replay-exp")
    assert r1.status_code == 201

    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE payment_preview_batches SET preview_expires_at = %s WHERE id = %s;",
                (datetime.now(timezone.utc) - timedelta(minutes=1), prev["preview_id"]),
            )
    r2 = _confirm_post(client, s["tok_cashier"], prev, idempotency_key="k-replay-exp")
    assert r2.status_code == 200 and r2.get_json()["data"]["payment_id"] == r1.get_json()["data"]["payment_id"]


def test_collect_11_conflicting_idempotency_payload(step9c_env):
    s = _provision_9c4_school(step9c_env)
    client = step9c_env["client"]
    p1 = _create_preview(
        client, s["tok_cashier"],
        {"student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "500.25", "allocations": [{"invoice_id": s["inv_curr_2"], "amount": "500.25"}]},
    )
    p2 = _create_preview(
        client, s["tok_cashier"],
        {"student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "100.00", "allocations": [{"invoice_id": s["inv_prev_1"], "amount": "100.00"}]},
    )
    assert _confirm_post(client, s["tok_cashier"], p1, idempotency_key="k-conflict").status_code == 201
    r_conf = _confirm_post(client, s["tok_cashier"], p2, idempotency_key="k-conflict")
    assert r_conf.status_code == 409 and r_conf.get_json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"


def test_collect_12_concurrent_identical_requests(step9c_env):
    s = _provision_9c4_school(step9c_env)
    app = step9c_env["app"]
    db = app.extensions["db"]
    prev = _create_preview(
        step9c_env["client"], s["tok_cashier"],
        {"student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "500.25", "allocations": [{"invoice_id": s["inv_curr_2"], "amount": "500.25"}]},
    )
    barrier = threading.Barrier(2, timeout=5)

    def _hit():
        with app.test_client() as tc:
            barrier.wait()
            resp = _confirm_post(tc, s["tok_cashier"], prev, idempotency_key="k-concurrent-same")
            return resp.status_code, resp.get_json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1, f2 = pool.submit(_hit), pool.submit(_hit)
        res = [f1.result(timeout=15), f2.result(timeout=15)]

    codes = sorted(r[0] for r in res)
    assert codes == [200, 201], res
    assert res[0][1]["data"]["payment_id"] == res[1][1]["data"]["payment_id"]
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM payments WHERE school_id = %s;", (s["sch_id"],))
            assert cur.fetchone()[0] == 1
            cur.execute("SELECT COUNT(*) FROM receipts WHERE school_id = %s;", (s["sch_id"],))
            assert cur.fetchone()[0] == 1


def test_collect_13_concurrent_different_requests_attempting_overpayment(step9c_env):
    s = _provision_9c4_school(step9c_env)
    app = step9c_env["app"]
    db = app.extensions["db"]
    p1 = _create_preview(
        step9c_env["client"], s["tok_cashier"],
        {"student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "800.00", "allocations": [{"invoice_id": s["inv_prev_1"], "amount": "800.00"}]},
    )
    p2 = _create_preview(
        step9c_env["client"], s["tok_admin"],
        {"student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "800.00", "allocations": [{"invoice_id": s["inv_prev_1"], "amount": "800.00"}]},
    )
    barrier = threading.Barrier(2, timeout=5)

    def _hit(tok, pv, key):
        with app.test_client() as tc:
            barrier.wait()
            r = _confirm_post(tc, tok, pv, idempotency_key=key)
            return r.status_code, r.get_json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_hit, s["tok_cashier"], p1, "k-over-1")
        f2 = pool.submit(_hit, s["tok_admin"], p2, "k-over-2")
        res = [f1.result(timeout=15), f2.result(timeout=15)]

    codes = sorted(r[0] for r in res)
    assert codes == [201, 409], res
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT paid_amount, total_amount, status FROM fee_invoices WHERE id = %s;", (s["inv_prev_1"],))
            assert cur.fetchone() == (Decimal("800.00"), Decimal("800.00"), "PAID")


def test_collect_14_concurrent_execution_of_same_preview(step9c_env):
    s = _provision_9c4_school(step9c_env)
    app = step9c_env["app"]
    db = app.extensions["db"]
    prev = _create_preview(
        step9c_env["client"], s["tok_cashier"],
        {"student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "500.25", "allocations": [{"invoice_id": s["inv_curr_2"], "amount": "500.25"}]},
    )
    barrier = threading.Barrier(2, timeout=5)

    def _hit(key):
        with app.test_client() as tc:
            barrier.wait()
            r = _confirm_post(tc, s["tok_cashier"], prev, idempotency_key=key)
            return r.status_code, r.get_json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_hit, "k-same-prev-1")
        f2 = pool.submit(_hit, "k-same-prev-2")
        res = [f1.result(timeout=15), f2.result(timeout=15)]
    codes = sorted(r[0] for r in res)
    assert codes == [201, 409], res
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM payments WHERE school_id = %s;", (s["sch_id"],))
            assert cur.fetchone()[0] == 1
            cur.execute("SELECT COUNT(*) FROM payment_idempotency_keys WHERE school_id = %s;", (s["sch_id"],))
            assert cur.fetchone()[0] == 1  # Failed branch rolled back its key cleanly


def test_collect_15_stale_preview_rejection(step9c_env):
    s = _provision_9c4_school(step9c_env)
    client = step9c_env["client"]
    db = step9c_env["app"].extensions["db"]
    prev = _create_preview(
        client, s["tok_cashier"],
        {"student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "500.25", "allocations": [{"invoice_id": s["inv_curr_2"], "amount": "500.25"}]},
    )
    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE fee_invoices SET paid_amount = 10.00, status = 'PARTIAL' WHERE id = %s;", (s["inv_curr_2"],))

    r = _confirm_post(client, s["tok_cashier"], prev, idempotency_key="k-stale-1")
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "STALE_PAYMENT_PREVIEW"
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM payments WHERE school_id = %s;", (s["sch_id"],))
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT COUNT(*) FROM payment_idempotency_keys WHERE school_id = %s;", (s["sch_id"],))
            assert cur.fetchone()[0] == 0


def test_collect_16_expired_preview_rejection(step9c_env):
    s = _provision_9c4_school(step9c_env)
    client = step9c_env["client"]
    db = step9c_env["app"].extensions["db"]
    prev = _create_preview(
        client, s["tok_cashier"],
        {"student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "500.25", "allocations": [{"invoice_id": s["inv_curr_2"], "amount": "500.25"}]},
    )
    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE payment_preview_batches SET preview_expires_at = %s WHERE id = %s;",
                (datetime.now(timezone.utc) - timedelta(minutes=1), prev["preview_id"]),
            )
    r = _confirm_post(client, s["tok_cashier"], prev, idempotency_key="k-exp-retry")
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "PREVIEW_EXPIRED"

    # Failed transaction did NOT keep idempotency key reserved -> reusing it on fresh preview works
    fresh_prev = _create_preview(
        client, s["tok_cashier"],
        {"student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "500.25", "allocations": [{"invoice_id": s["inv_curr_2"], "amount": "500.25"}]},
    )
    r_ok = _confirm_post(client, s["tok_cashier"], fresh_prev, idempotency_key="k-exp-retry")
    assert r_ok.status_code == 201


def test_collect_17_incorrect_preview_hash(step9c_env):
    s = _provision_9c4_school(step9c_env)
    client = step9c_env["client"]
    prev = _create_preview(
        client, s["tok_cashier"],
        {"student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "500.25", "allocations": [{"invoice_id": s["inv_curr_2"], "amount": "500.25"}]},
    )
    bad = {**prev, "preview_hash": "f" * 64}
    r = _confirm_post(client, s["tok_cashier"], bad)
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "PREVIEW_HASH_MISMATCH"


def test_collect_18_cross_school_and_cross_actor_preview_rejection(step9c_env):
    s = _provision_9c4_school(step9c_env)
    client = step9c_env["client"]
    prev_admin = _create_preview(
        client, s["tok_admin"],
        {"student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "500.25", "allocations": [{"invoice_id": s["inv_curr_2"], "amount": "500.25"}]},
    )
    # Cross-school admin -> 404 PREVIEW_NOT_FOUND
    r_cross = _confirm_post(client, step9c_env["tokens"]["admin_b"], prev_admin)
    assert r_cross.status_code == 404 and r_cross.get_json()["error"]["code"] == "PREVIEW_NOT_FOUND"
    # Same-school cashier trying to execute admin's preview -> 403 PREVIEW_ACTOR_MISMATCH
    r_actor = _confirm_post(client, s["tok_cashier"], prev_admin)
    assert r_actor.status_code == 403 and r_actor.get_json()["error"]["code"] == "PREVIEW_ACTOR_MISMATCH"
    # Tenant spoofing -> 403 CROSS_TENANT_FORBIDDEN
    r_spoof = _confirm_post(client, s["tok_admin"], prev_admin, extra={"school_id": step9c_env["sch_b"]})
    assert r_spoof.status_code == 403 and r_spoof.get_json()["error"]["code"] == "CROSS_TENANT_FORBIDDEN"


def test_collect_19_unauthorized_idempotency_replay_rejection(step9c_env):
    s = _provision_9c4_school(step9c_env)
    client = step9c_env["client"]
    prev = _create_preview(
        client, s["tok_cashier"],
        {"student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "500.25", "allocations": [{"invoice_id": s["inv_curr_2"], "amount": "500.25"}]},
    )
    assert _confirm_post(client, s["tok_cashier"], prev, idempotency_key="k-auth-replay").status_code == 201

    # Different authorized actor in same school cannot retrieve cached response -> 403 IDEMPOTENCY_ACTOR_MISMATCH
    r_other = _confirm_post(client, s["tok_admin"], prev, idempotency_key="k-auth-replay")
    assert r_other.status_code == 403 and r_other.get_json()["error"]["code"] == "IDEMPOTENCY_ACTOR_MISMATCH"

    # Cross-school or unauthorized roles cannot replay -> 403
    for bad_tok in (step9c_env["tokens"]["teacher_a"], step9c_env["tokens"]["qr_staff_a"], step9c_env["tokens"]["super_admin"]):
        assert _confirm_post(client, bad_tok, prev, idempotency_key="k-auth-replay").status_code == 403

    # Deactivating the cashier blocks replay at current authorization check
    db = step9c_env["app"].extensions["db"]
    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE erp_users SET status = 'inactive' WHERE id = %s;", (s["cashier_id"],))
    assert _confirm_post(client, s["tok_cashier"], prev, idempotency_key="k-auth-replay").status_code in (401, 403)


def test_collect_20_missing_or_invalid_manual_confirmation(step9c_env):
    s = _provision_9c4_school(step9c_env)
    client = step9c_env["client"]
    prev = _create_preview(
        client, s["tok_cashier"],
        {"student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "500.25", "allocations": [{"invoice_id": s["inv_curr_2"], "amount": "500.25"}]},
    )
    for bad_conf in (False, "true", 1, 0, None):
        r = _confirm_post(client, s["tok_cashier"], prev, confirmed_received=bad_conf)
        assert r.status_code == 400 and r.get_json()["error"]["code"] == "CONFIRMATION_REQUIRED"

    for extra_key in ({"total_amount": "1.00"}, {"payment_mode": "UPI"}, {"allocations": []}):
        r_ov = _confirm_post(client, s["tok_cashier"], prev, extra=extra_key)
        assert r_ov.status_code == 400 and r_ov.get_json()["error"]["code"] == "DISALLOWED_FIELD"


def test_collect_21_disabled_module_and_restricted_subscriptions(step9c_env):
    s = _provision_9c4_school(step9c_env)
    app = step9c_env["app"]
    client = step9c_env["client"]
    sa_tok = step9c_env["tokens"]["super_admin"]
    db = app.extensions["db"]
    prev = _create_preview(
        client, s["tok_cashier"],
        {"student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "500.25", "allocations": [{"invoice_id": s["inv_curr_2"], "amount": "500.25"}]},
    )

    assert _confirm_post(client, step9c_env["tokens"]["teacher_a"], prev).status_code == 403
    assert _confirm_post(client, step9c_env["tokens"]["qr_staff_a"], prev).status_code == 403
    assert _confirm_post(client, sa_tok, prev).status_code == 403

    assert client.put(
        f"/api/erp/platform/schools/{s['sch_id']}/modules/PAYMENTS",
        headers=_h(sa_tok), json={"is_enabled": False},
    ).status_code == 200
    assert _confirm_post(client, s["tok_cashier"], prev).get_json()["error"]["code"] == "MODULE_DISABLED"

    _restore_active_entitlements(app, client, sa_tok, s["sch_id"])
    now = datetime.now(timezone.utc)
    for gp, code in (
        ("READ_ONLY", "SUBSCRIPTION_GRACE_READ_ONLY"),
        ("BLOCK_BILLING", "SUBSCRIPTION_GRACE_BILLING_BLOCKED"),
        ("LOCKED", "SUBSCRIPTION_INACTIVE"),
    ):
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE school_subscriptions SET status = 'GRACE', grace_policy = %s, ends_at = %s, grace_ends_at = %s WHERE school_id = %s AND subscription_scope = 'ERP';",
                    (gp, now - timedelta(hours=1), now + timedelta(days=2), s["sch_id"]),
                )
        assert _confirm_post(client, s["tok_cashier"], prev).get_json()["error"]["code"] == code

    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE school_subscriptions SET status = 'EXPIRED', grace_ends_at = NULL WHERE school_id = %s AND subscription_scope = 'ERP';", (s["sch_id"],))
    assert _confirm_post(client, s["tok_cashier"], prev).get_json()["error"]["code"] == "SUBSCRIPTION_INACTIVE"


def test_collect_22_collection_without_pdf_receipt_feature(step9c_env):
    s = _provision_9c4_school(step9c_env)
    client = step9c_env["client"]
    sa_tok = step9c_env["tokens"]["super_admin"]
    r_feat = client.put(
        f"/api/erp/platform/schools/{s['sch_id']}/features/PDF_RECEIPT",
        headers=_h(sa_tok),
        json={"is_enabled": False},
    )
    assert r_feat.status_code == 200
    prev = _create_preview(
        client, s["tok_cashier"],
        {"student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "500.25", "allocations": [{"invoice_id": s["inv_curr_2"], "amount": "500.25"}]},
    )
    r = _confirm_post(client, s["tok_cashier"], prev)
    assert r.status_code == 201 and r.get_json()["data"]["receipt_no"]


def test_collect_23_gateway_and_cheque_rejection(step9c_env):
    s = _provision_9c4_school(step9c_env)
    client = step9c_env["client"]
    db = step9c_env["app"].extensions["db"]
    prev = _create_preview(
        client, s["tok_cashier"],
        {"student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "500.25", "allocations": [{"invoice_id": s["inv_curr_2"], "amount": "500.25"}]},
    )
    for bad_mode, expected in (("ONLINE_GATEWAY", "ONLINE_GATEWAY_PROHIBITED"), ("CHEQUE", "PAYMENT_MODE_UNAVAILABLE")):
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE payment_preview_batches SET payment_mode = %s, preview_payload = jsonb_set(preview_payload, '{request_params,payment_mode}', %s::jsonb) WHERE id = %s;",
                    (bad_mode, json.dumps(bad_mode), prev["preview_id"]),
                )
        r = _confirm_post(client, s["tok_cashier"], prev)
        assert r.status_code == 400 and r.get_json()["error"]["code"] == expected


def test_collect_24_mixed_session_academic_year_id_null(step9c_env):
    s = _provision_9c4_school(step9c_env)
    client = step9c_env["client"]
    db = step9c_env["app"].extensions["db"]

    p_mix = _create_preview(
        client, s["tok_cashier"],
        {
            "student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "800.00",
            "allocations": [
                {"invoice_id": s["inv_prev_1"], "amount": "500.00"},
                {"invoice_id": s["inv_curr_2"], "amount": "300.00"},
            ],
        },
    )
    d_mix = _confirm_post(client, s["tok_cashier"], p_mix).get_json()["data"]

    p_uni = _create_preview(
        client, s["tok_cashier"],
        {"student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "200.25", "allocations": [{"invoice_id": s["inv_curr_2"], "amount": "200.25"}]},
    )
    d_uni = _confirm_post(client, s["tok_cashier"], p_uni).get_json()["data"]

    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT academic_year_id::text FROM payments WHERE id = %s;", (d_mix["payment_id"],))
            assert cur.fetchone()[0] is None
            cur.execute("SELECT academic_year_id::text FROM payments WHERE id = %s;", (d_uni["payment_id"],))
            assert cur.fetchone()[0] == s["ay_curr"]


def _assert_clean_rollback_state(db, sch_id: str, preview_id: str) -> None:
    snap = _snapshot_financial_state(db, sch_id)
    # payments=0, allocations=0, receipts=0, ledger=0, adv=0, adv_app=0, paid_sum=350.50, total_sum=2500.25, inv_count=3, id_serial=0
    assert snap == (0, 0, 0, 0, 0, 0, Decimal("350.50"), Decimal("2500.25"), 3, 0), snap
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT status FROM payment_preview_batches WHERE id = %s;", (preview_id,))
            assert cur.fetchone()[0] == "PREVIEWED"
            cur.execute("SELECT COUNT(*) FROM payment_idempotency_keys WHERE school_id = %s;", (sch_id,))
            assert cur.fetchone()[0] == 0


def test_collect_25_atomic_rollback_after_payment_insertion(step9c_env, monkeypatch):
    s = _provision_9c4_school(step9c_env)
    app = step9c_env["app"]
    svc = app.extensions["payment_service"]
    prev = _create_preview(
        step9c_env["client"], s["tok_cashier"],
        {"student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "500.25", "allocations": [{"invoice_id": s["inv_curr_2"], "amount": "500.25"}]},
    )

    def _boom(*args, **kwargs):
        raise RuntimeError("injected failure after payment insert")

    monkeypatch.setattr(svc._repo, "insert_payment_allocations", _boom)
    assert _confirm_post(step9c_env["client"], s["tok_cashier"], prev, idempotency_key="k-rb-25").status_code == 500
    _assert_clean_rollback_state(app.extensions["db"], s["sch_id"], prev["preview_id"])


def test_collect_26_atomic_rollback_after_allocation_and_ledger_insertion(step9c_env, monkeypatch):
    s = _provision_9c4_school(step9c_env)
    app = step9c_env["app"]
    svc = app.extensions["payment_service"]
    prev = _create_preview(
        step9c_env["client"], s["tok_cashier"],
        {"student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "500.25", "allocations": [{"invoice_id": s["inv_curr_2"], "amount": "500.25"}]},
    )

    def _boom(*args, **kwargs):
        raise RuntimeError("injected failure after ledger insert")

    monkeypatch.setattr(svc._repo, "update_invoice_payment_balance", _boom)
    assert _confirm_post(step9c_env["client"], s["tok_cashier"], prev, idempotency_key="k-rb-26").status_code == 500
    _assert_clean_rollback_state(app.extensions["db"], s["sch_id"], prev["preview_id"])


def test_collect_27_atomic_rollback_after_receipt_insertion(step9c_env, monkeypatch):
    s = _provision_9c4_school(step9c_env)
    app = step9c_env["app"]
    svc = app.extensions["payment_service"]
    prev = _create_preview(
        step9c_env["client"], s["tok_cashier"],
        {"student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "500.25", "allocations": [{"invoice_id": s["inv_curr_2"], "amount": "500.25"}]},
    )

    def _boom(*args, **kwargs):
        raise RuntimeError("injected failure after receipt insert")

    monkeypatch.setattr(svc._repo, "mark_preview_executed", _boom)
    assert _confirm_post(step9c_env["client"], s["tok_cashier"], prev, idempotency_key="k-rb-27").status_code == 500
    _assert_clean_rollback_state(app.extensions["db"], s["sch_id"], prev["preview_id"])


def test_collect_28_deferred_constraint_failure_at_commit(step9c_env, monkeypatch):
    s = _provision_9c4_school(step9c_env)
    app = step9c_env["app"]
    svc = app.extensions["payment_service"]
    orig_insert_allocs = svc._repo.insert_payment_allocations
    prev = _create_preview(
        step9c_env["client"], s["tok_cashier"],
        {"student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "500.25", "allocations": [{"invoice_id": s["inv_curr_2"], "amount": "500.25"}]},
    )

    def _short_allocs(cur, *, school_id, payment_id, student_id, allocations):
        shortened = [(inv_id, amt - Decimal("0.01")) for inv_id, amt in allocations]
        return orig_insert_allocs(cur, school_id=school_id, payment_id=payment_id, student_id=student_id, allocations=shortened)

    monkeypatch.setattr(svc._repo, "insert_payment_allocations", _short_allocs)
    r = _confirm_post(step9c_env["client"], s["tok_cashier"], prev, idempotency_key="k-rb-28")
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "DB_RULE_VIOLATION"
    _assert_clean_rollback_state(app.extensions["db"], s["sch_id"], prev["preview_id"])


def test_collect_29_no_duplicate_financial_records_or_orphaned_receipts(step9c_env):
    s = _provision_9c4_school(step9c_env)
    client = step9c_env["client"]
    db = step9c_env["app"].extensions["db"]
    prev = _create_preview(
        client, s["tok_cashier"],
        {"student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "500.25", "allocations": [{"invoice_id": s["inv_curr_2"], "amount": "500.25"}]},
    )
    assert _confirm_post(client, s["tok_cashier"], prev, idempotency_key="k-clean-29").status_code == 201
    assert _confirm_post(client, s["tok_cashier"], prev, idempotency_key="k-clean-29").status_code == 200
    assert _confirm_post(client, s["tok_cashier"], prev, idempotency_key="k-clean-29-other").status_code == 409

    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM payments WHERE school_id = %s),
                    (SELECT COUNT(*) FROM receipts WHERE school_id = %s),
                    (SELECT COUNT(*) FROM receipts r LEFT JOIN payments p ON p.id = r.payment_id WHERE r.school_id = %s AND p.id IS NULL),
                    (SELECT COUNT(*) FROM payments p WHERE p.school_id = %s AND p.allocated_amount <> (SELECT COALESCE(SUM(allocated_amount), 0) FROM payment_allocations pa WHERE pa.payment_id = p.id));
                """,
                (s["sch_id"],) * 4,
            )
            assert cur.fetchone() == (1, 1, 0, 0)


def test_collect_30_no_advance_or_sibling_payment_side_effects(step9c_env, with_sibling=True):
    s = _provision_9c4_school(step9c_env, with_sibling=True, seed_ledger=True)
    client = step9c_env["client"]
    db = step9c_env["app"].extensions["db"]
    prev = _create_preview(
        client, s["tok_cashier"],
        {"student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "500.25", "allocations": [{"invoice_id": s["inv_curr_2"], "amount": "500.25"}]},
    )
    r = _confirm_post(client, s["tok_cashier"], prev, idempotency_key="k-nosib-30")
    assert r.status_code == 201
    d = r.get_json()["data"]
    assert d["advance_amount"] == "0.00"

    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT advance_amount, advance_student_id, is_family_payment, payer_guardian_id FROM payments WHERE id = %s;",
                (d["payment_id"],),
            )
            assert cur.fetchone() == (Decimal("0.00"), None, False, None)
            cur.execute("SELECT COUNT(*) FROM student_advance_credits WHERE school_id = %s;", (s["sch_id"],))
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT COUNT(*) FROM advance_credit_applications WHERE school_id = %s;", (s["sch_id"],))
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT paid_amount, status FROM fee_invoices WHERE id = %s;", (s["inv_sib"],))
            assert cur.fetchone() == (Decimal("0.00"), "ISSUED")
            cur.execute("SELECT COUNT(*) FROM student_fee_ledger WHERE school_id = %s AND student_id = %s;", (s["sch_id"], s["stu_sib"]))
            assert cur.fetchone()[0] == 0


# ===========================================================================
# Step 9C.5 Tests — Payment History APIs, RBAC, Cashier Isolation & Security
# ===========================================================================


@pytest.fixture(scope="module")
def history_env(step9c_env):
    """Module-scoped school dataset with multiple cashiers, admin, students, sessions & payments."""
    s = _provision_9c4_school(step9c_env, with_sibling=True, seed_ledger=True)
    app = step9c_env["app"]
    client = step9c_env["client"]
    db = app.extensions["db"]

    inv_curr_extra = str(uuid.uuid4())
    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id::text FROM student_enrollments
                WHERE school_id = %s AND student_id = %s AND enrollment_status = 'ACTIVE'
                LIMIT 1;
                """,
                (s["sch_id"], s["stu_1"]),
            )
            enr_curr = cur.fetchone()[0]
            cur.execute(
                """
                INSERT INTO fee_invoices (
                    id, school_id, invoice_no, student_id, academic_year_id, enrollment_id,
                    billing_period, issue_date, due_date, subtotal_amount, discount_amount,
                    fine_amount, total_amount, paid_amount, adjusted_amount, status, created_by
                ) VALUES (
                    %s, %s, %s, %s, %s, %s,
                    '2026-12', '2026-12-01', '2099-12-15', 400.00, 0.00, 0.00, 400.00, 0.00, 0.00, 'ISSUED', %s
                );
                """,
                (inv_curr_extra, s["sch_id"], f"{s['code']}-INV-000004", s["stu_1"], s["ay_curr"], enr_curr, s["admin_id"]),
            )

    r_c2 = client.post(
        "/api/erp/school/cashiers",
        headers=_h(s["tok_admin"]),
        json={"full_name": "Cashier Two 9C5", "mobile": f"97{uuid.uuid4().int % 10**8:08d}", "password": "CashierPass#9C5!"},
    )
    assert r_c2.status_code == 201, r_c2.get_json()
    c2_data = r_c2.get_json()["data"]["cashier"]
    cashier2_id = c2_data["id"]
    cashier2_username = c2_data.get("username") or c2_data.get("user_code")

    def _mint_cashier2() -> str:
        rl2 = client.post(
            "/api/erp/auth/cashier/login",
            json={"username": cashier2_username, "password": "CashierPass#9C5!"},
        )
        assert rl2.status_code == 200, rl2.get_json()
        return rl2.get_json()["data"]["access_token"]

    tok_cashier2 = _mint_cashier2()

    prev1 = _create_preview(
        client, s["tok_cashier"],
        {
            "student_id": s["stu_1"], "payment_mode": "CASH", "total_amount": "800.00",
            "payer_name": "Vikram Rawat",
            "allocations": [
                {"invoice_id": s["inv_prev_1"], "amount": "500.00"},
                {"invoice_id": s["inv_curr_partial"], "amount": "300.00"},
            ],
        },
    )
    p1 = _confirm_post(client, s["tok_cashier"], prev1, idempotency_key="h-p1").get_json()["data"]

    prev2 = _create_preview(
        client, s["tok_cashier"],
        {
            "student_id": s["stu_1"], "payment_mode": "UPI", "instrument_ref": "UTR9C5HISTORY002",
            "total_amount": "150.00",
            "allocations": [{"invoice_id": inv_curr_extra, "amount": "150.00"}],
        },
    )
    p2 = _confirm_post(client, s["tok_cashier"], prev2, idempotency_key="h-p2").get_json()["data"]

    prev3 = _create_preview(
        client, tok_cashier2,
        {
            "student_id": s["stu_sib"], "payment_mode": "NEFT", "instrument_ref": "NEFT9C5SIB003",
            "total_amount": "450.00",
            "allocations": [{"invoice_id": s["inv_sib"], "amount": "450.00"}],
        },
    )
    p3 = _confirm_post(client, tok_cashier2, prev3, idempotency_key="h-p3").get_json()["data"]

    prev4 = _create_preview(
        client, tok_cashier2,
        {
            "student_id": s["stu_1"], "payment_mode": "CARD", "instrument_ref": "POS-SLIP-9C5-04",
            "total_amount": "200.25",
            "allocations": [{"invoice_id": s["inv_curr_2"], "amount": "200.25"}],
        },
    )
    p4 = _confirm_post(client, tok_cashier2, prev4, idempotency_key="h-p4").get_json()["data"]

    prev5 = _create_preview(
        client, s["tok_admin"],
        {
            "student_id": s["stu_1"], "payment_mode": "BANK_TRANSFER", "instrument_ref": "BNK9C5ADMIN005",
            "total_amount": "350.00",
            "allocations": [
                {"invoice_id": s["inv_curr_partial"], "amount": "200.00"},
                {"invoice_id": inv_curr_extra, "amount": "150.00"},
            ],
        },
    )
    p5 = _confirm_post(client, s["tok_admin"], prev5, idempotency_key="h-p5").get_json()["data"]

    old_ts = datetime.now(timezone.utc) - timedelta(days=5)
    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE payments SET paid_at = %s WHERE id = %s;", (old_ts, p2["payment_id"]))
            cur.execute("SELECT CURRENT_DATE;")
            pg_today = cur.fetchone()[0]
            cur.execute("SELECT (%s)::date;", (old_ts,))
            pg_old_date = cur.fetchone()[0]

    s_other = _provision_9c4_school(step9c_env)

    return FreshEnvDict(
        {
            **s,
            "app": app,
            "client": client,
            "tokens_base": step9c_env["tokens"],
            "cashier2_id": cashier2_id,
            "inv_curr_extra": inv_curr_extra,
            "p1": p1,
            "p2": p2,
            "p3": p3,
            "p4": p4,
            "p5": p5,
            "pg_today": pg_today.isoformat(),
            "pg_old_date": pg_old_date.isoformat(),
            "other_sch": s_other,
        },
        token_factories={
            "tok_admin": lambda: s["tok_admin"],
            "tok_cashier": lambda: s["tok_cashier"],
            "tok_cashier2": _mint_cashier2,
        },
    )


def test_history_01_admin_payment_list(history_env):
    client = history_env["client"]
    r = client.get("/api/erp/payments", headers=_h(history_env["tok_admin"]))
    assert r.status_code == 200, r.get_json()
    d = r.get_json()["data"]
    assert d["scope"] == "SCHOOL_WIDE"
    assert d["pagination"]["total_count"] == 5
    nos = {p["payment_no"] for p in d["payments"]}
    assert nos == {history_env[k]["payment_no"] for k in ("p1", "p2", "p3", "p4", "p5")}

    # Admin can filter by specific cashier_id
    r_c1 = client.get(f"/api/erp/payments?cashier_id={history_env['cashier_id']}", headers=_h(history_env["tok_admin"]))
    assert r_c1.status_code == 200
    assert {p["payment_no"] for p in r_c1.get_json()["data"]["payments"]} == {
        history_env["p1"]["payment_no"],
        history_env["p2"]["payment_no"],
    }


def test_history_02_cashier_own_payment_list(history_env):
    client = history_env["client"]
    r1 = client.get("/api/erp/payments", headers=_h(history_env["tok_cashier"]))
    assert r1.status_code == 200
    d1 = r1.get_json()["data"]
    assert d1["scope"] == "OWN_COLLECTIONS_ONLY"
    assert d1["pagination"]["total_count"] == 2
    assert {p["payment_no"] for p in d1["payments"]} == {
        history_env["p1"]["payment_no"],
        history_env["p2"]["payment_no"],
    }

    r2 = client.get("/api/erp/payments", headers=_h(history_env["tok_cashier2"]))
    assert r2.status_code == 200
    d2 = r2.get_json()["data"]
    assert d2["pagination"]["total_count"] == 2
    assert {p["payment_no"] for p in d2["payments"]} == {
        history_env["p3"]["payment_no"],
        history_env["p4"]["payment_no"],
    }


def test_history_03_cashier_cannot_read_other_cashier_payment(history_env):
    client = history_env["client"]
    # Cashier 1 denied (404 no leak) on Cashier 2's payment and Admin's payment
    for other_p in (history_env["p3"], history_env["p4"], history_env["p5"]):
        r = client.get(f"/api/erp/payments/{other_p['payment_id']}", headers=_h(history_env["tok_cashier"]))
        assert r.status_code == 404 and r.get_json()["error"]["code"] == "PAYMENT_NOT_FOUND"

    # Own payment succeeds (200)
    r_own = client.get(f"/api/erp/payments/{history_env['p1']['payment_id']}", headers=_h(history_env["tok_cashier"]))
    assert r_own.status_code == 200 and r_own.get_json()["data"]["payment_id"] == history_env["p1"]["payment_id"]


def test_history_04_cashier_cannot_read_other_cashier_allocations(history_env):
    client = history_env["client"]
    for other_p in (history_env["p3"], history_env["p4"], history_env["p5"]):
        r = client.get(f"/api/erp/payments/{other_p['payment_id']}/allocations", headers=_h(history_env["tok_cashier"]))
        assert r.status_code == 404 and r.get_json()["error"]["code"] == "PAYMENT_NOT_FOUND"

    r_own = client.get(
        f"/api/erp/payments/{history_env['p1']['payment_id']}/allocations",
        headers=_h(history_env["tok_cashier"]),
    )
    assert r_own.status_code == 200
    allocs = r_own.get_json()["data"]["allocations"]
    assert len(allocs) == 2
    assert all(a["is_immutable_allocation"] is True for a in allocs)
    # P1 originally paid 300.00 onto inv_curr_partial; later P5 paid 200.00 more -> live invoice paid is 850.50 while original allocation stayed 300.00!
    partial_alloc = [a for a in allocs if a["invoice_id"] == history_env["inv_curr_partial"]][0]
    assert partial_alloc["original_allocated_amount"] == "300.00"
    assert partial_alloc["invoice_current_state"]["paid_amount"] == "850.50"
    assert partial_alloc["invoice_current_state"]["remaining_amount"] == "249.50"


def test_history_05_cashier_cannot_bypass_ownership_using_filters(history_env):
    client = history_env["client"]
    # Explicit cashier_id filter blocked for CASHIER role -> 403
    r_cid = client.get(
        f"/api/erp/payments?cashier_id={history_env['cashier2_id']}",
        headers=_h(history_env["tok_cashier"]),
    )
    assert r_cid.status_code == 403 and r_cid.get_json()["error"]["code"] == "INSUFFICIENT_PERMISSION"

    # Searching another cashier's payment no, receipt no, or sibling student returns 0 records
    for q in (
        f"payment_no={history_env['p3']['payment_no']}",
        f"receipt_no={history_env['p4']['receipt_no']}",
        f"student_id={history_env['stu_sib']}",
    ):
        r = client.get(f"/api/erp/payments?{q}", headers=_h(history_env["tok_cashier"]))
        assert r.status_code == 200
        assert r.get_json()["data"]["payments"] == []
        assert r.get_json()["data"]["pagination"]["total_count"] == 0


def test_history_06_cross_school_payment_list_isolation(history_env):
    client = history_env["client"]
    other = history_env["other_sch"]
    r = client.get("/api/erp/payments", headers=_h(other["tok_admin"]))
    assert r.status_code == 200
    assert r.get_json()["data"]["payments"] == []

    # Spoofed school_id blocked -> 403
    r_sp = client.get(f"/api/erp/payments?school_id={history_env['sch_id']}", headers=_h(other["tok_admin"]))
    assert r_sp.status_code == 403 and r_sp.get_json()["error"]["code"] == "CROSS_TENANT_FORBIDDEN"


def test_history_07_cross_school_payment_detail_rejection(history_env):
    client = history_env["client"]
    other = history_env["other_sch"]
    p1_id = history_env["p1"]["payment_id"]
    assert client.get(f"/api/erp/payments/{p1_id}", headers=_h(other["tok_admin"])).status_code == 404
    assert client.get(f"/api/erp/payments/{p1_id}/allocations", headers=_h(other["tok_admin"])).status_code == 404


def test_history_08_cross_school_student_history_rejection(history_env):
    client = history_env["client"]
    other = history_env["other_sch"]
    r = client.get(f"/api/erp/payments/students/{history_env['stu_1']}/history", headers=_h(other["tok_admin"]))
    assert r.status_code == 404 and r.get_json()["error"]["code"] == "STUDENT_NOT_FOUND"


def test_history_09_student_payment_history(history_env):
    client = history_env["client"]
    stu_1 = history_env["stu_1"]

    # Admin sees all 4 payments for stu_1 (P1, P2, P4, P5; P3 belongs to stu_sib) + live outstanding
    r_adm = client.get(f"/api/erp/payments/students/{stu_1}/history", headers=_h(history_env["tok_admin"]))
    assert r_adm.status_code == 200
    d_adm = r_adm.get_json()["data"]
    assert d_adm["history_scope"] == "SCHOOL_WIDE"
    assert d_adm["pagination"]["total_count"] == 4
    assert {p["payment_no"] for p in d_adm["payments"]} == {
        history_env[k]["payment_no"] for k in ("p1", "p2", "p4", "p5")
    }
    # Outstanding after P1(500+300), P2(150), P4(200.25), P5(200+150): 2049.75 + 400.00 - 1500.25 = 949.50
    assert d_adm["outstanding_summary"]["total_outstanding"] == "949.50"

    # Cashier 1 gets IDENTICAL authoritative student outstanding summary, while history ONLY shows Cashier 1's P1 & P2
    r_c1 = client.get(f"/api/erp/payments/students/{stu_1}/history", headers=_h(history_env["tok_cashier"]))
    assert r_c1.status_code == 200
    d_c1 = r_c1.get_json()["data"]
    assert d_c1["history_scope"] == "OWN_COLLECTIONS_ONLY"
    assert d_c1["outstanding_summary"]["total_outstanding"] == "949.50"
    assert d_c1["pagination"]["total_count"] == 2
    assert {p["payment_no"] for p in d_c1["payments"]} == {
        history_env["p1"]["payment_no"],
        history_env["p2"]["payment_no"],
    }


def test_history_10_payment_number_search(history_env):
    client = history_env["client"]
    target_no = history_env["p5"]["payment_no"]
    r = client.get(f"/api/erp/payments?payment_no={target_no}", headers=_h(history_env["tok_admin"]))
    assert r.status_code == 200
    rows = r.get_json()["data"]["payments"]
    assert len(rows) == 1 and rows[0]["payment_no"] == target_no


def test_history_11_receipt_number_search(history_env):
    client = history_env["client"]
    target_rcp = history_env["p4"]["receipt_no"]
    r = client.get(f"/api/erp/payments?receipt_no={target_rcp}", headers=_h(history_env["tok_admin"]))
    assert r.status_code == 200
    rows = r.get_json()["data"]["payments"]
    assert len(rows) == 1 and rows[0]["receipt"]["receipt_no"] == target_rcp


def test_history_12_student_code_and_admission_number_search(history_env):
    client = history_env["client"]
    r_sc = client.get(f"/api/erp/payments?student_code={history_env['code']}-S-0002", headers=_h(history_env["tok_admin"]))
    assert r_sc.status_code == 200
    rows_sc = r_sc.get_json()["data"]["payments"]
    assert len(rows_sc) == 1 and rows_sc[0]["payment_no"] == history_env["p3"]["payment_no"]

    r_adm = client.get("/api/erp/payments?admission_no=ADM-9C4-001", headers=_h(history_env["tok_admin"]))
    assert r_adm.status_code == 200
    assert {p["payment_no"] for p in r_adm.get_json()["data"]["payments"]} == {
        history_env[k]["payment_no"] for k in ("p1", "p2", "p4", "p5")
    }


def test_history_13_payment_mode_and_status_filters(history_env):
    client = history_env["client"]
    r_upi = client.get("/api/erp/payments?payment_mode=UPI&status=COMPLETED", headers=_h(history_env["tok_admin"]))
    assert r_upi.status_code == 200
    assert [p["payment_no"] for p in r_upi.get_json()["data"]["payments"]] == [history_env["p2"]["payment_no"]]

    # Historical legacy mode & status remain readable in filter validation
    for ok_mode in ("ONLINE_GATEWAY", "CHEQUE"):
        assert client.get(f"/api/erp/payments?payment_mode={ok_mode}", headers=_h(history_env["tok_admin"])).status_code == 200

    assert client.get("/api/erp/payments?payment_mode=CRYPTO", headers=_h(history_env["tok_admin"])).status_code == 400
    assert client.get("/api/erp/payments?status=BOGUS", headers=_h(history_env["tok_admin"])).status_code == 400


def test_history_14_date_range_filters(history_env):
    client = history_env["client"]
    r_today = client.get(
        f"/api/erp/payments?from_date={history_env['pg_today']}&to_date={history_env['pg_today']}",
        headers=_h(history_env["tok_admin"]),
    )
    assert r_today.status_code == 200
    assert history_env["p2"]["payment_no"] not in {p["payment_no"] for p in r_today.get_json()["data"]["payments"]}

    r_old = client.get(
        f"/api/erp/payments?from_date={history_env['pg_old_date']}&to_date={history_env['pg_old_date']}",
        headers=_h(history_env["tok_admin"]),
    )
    assert r_old.status_code == 200
    assert [p["payment_no"] for p in r_old.get_json()["data"]["payments"]] == [history_env["p2"]["payment_no"]]

    r_bad = client.get(
        f"/api/erp/payments?from_date={history_env['pg_today']}&to_date={history_env['pg_old_date']}",
        headers=_h(history_env["tok_admin"]),
    )
    assert r_bad.status_code == 400 and r_bad.get_json()["error"]["code"] == "INVALID_DATE_RANGE"


def test_history_15_academic_session_filtering(history_env):
    client = history_env["client"]
    r_prev = client.get(f"/api/erp/payments?academic_year_id={history_env['ay_prev']}", headers=_h(history_env["tok_admin"]))
    assert r_prev.status_code == 200
    assert [p["payment_no"] for p in r_prev.get_json()["data"]["payments"]] == [history_env["p1"]["payment_no"]]


def test_history_16_mixed_session_payment_filtering(history_env):
    client = history_env["client"]
    # Mixed-session P1 (payments.academic_year_id IS NULL) MUST match both ay_prev and ay_curr queries
    r_prev = client.get(f"/api/erp/payments?academic_year_id={history_env['ay_prev']}", headers=_h(history_env["tok_admin"]))
    r_curr = client.get(f"/api/erp/payments?academic_year_id={history_env['ay_curr']}", headers=_h(history_env["tok_admin"]))
    prev_map = {p["payment_no"]: p for p in r_prev.get_json()["data"]["payments"]}
    curr_map = {p["payment_no"]: p for p in r_curr.get_json()["data"]["payments"]}
    assert history_env["p1"]["payment_no"] in prev_map
    assert history_env["p1"]["payment_no"] in curr_map
    attr = curr_map[history_env["p1"]["payment_no"]]["academic_session_attribution"]
    assert attr["academic_year_id"] is None and attr["is_mixed_session"] is True


def test_history_17_no_duplicate_rows_for_multiple_allocations(history_env):
    client = history_env["client"]
    # P5 has 2 allocations both inside ay_curr -> must appear strictly ONCE with allocation_count=2
    r_curr = client.get(f"/api/erp/payments?academic_year_id={history_env['ay_curr']}", headers=_h(history_env["tok_admin"]))
    curr_list = r_curr.get_json()["data"]["payments"]
    p5_matches = [p for p in curr_list if p["payment_no"] == history_env["p5"]["payment_no"]]
    assert len(p5_matches) == 1
    assert p5_matches[0]["allocation_summary"]["allocation_count"] == 2
    assert p5_matches[0]["allocation_summary"]["total_allocated_amount"] == "350.00"


def test_history_18_pagination_limits_and_deterministic_ordering(history_env):
    client = history_env["client"]
    p1 = client.get("/api/erp/payments?limit=2&offset=0", headers=_h(history_env["tok_admin"])).get_json()["data"]
    p2 = client.get("/api/erp/payments?limit=2&offset=2", headers=_h(history_env["tok_admin"])).get_json()["data"]
    p3 = client.get("/api/erp/payments?limit=2&offset=4", headers=_h(history_env["tok_admin"])).get_json()["data"]

    ids = [r["payment_id"] for page in (p1, p2, p3) for r in page["payments"]]
    assert len(ids) == 5 and len(set(ids)) == 5
    # Verify chronological DESC ordering (and backdated P2 appears last!)
    assert p3["payments"][0]["payment_id"] == history_env["p2"]["payment_id"]
    assert p1["pagination"]["has_more"] is True and p3["pagination"]["has_more"] is False

    for bad in ("limit=0", "limit=101", "offset=-1"):
        assert client.get(f"/api/erp/payments?{bad}", headers=_h(history_env["tok_admin"])).status_code == 400


def test_history_19_monetary_precision(history_env):
    client = history_env["client"]
    d = client.get(f"/api/erp/payments/{history_env['p1']['payment_id']}", headers=_h(history_env["tok_admin"])).get_json()["data"]
    money_pat = re.compile(r"^\d+\.\d{2}$")
    for k in ("total_received_amount", "allocated_amount", "advance_amount", "refunded_amount", "net_settled_amount"):
        assert isinstance(d[k], str) and money_pat.fullmatch(d[k]), (k, d[k])
    assert d["original_amounts"]["allocated_amount"] == "800.00"
    assert d["current_financial_state"]["payment_status"] == "COMPLETED"
    for a in d["allocations"]:
        assert money_pat.fullmatch(a["original_allocated_amount"])
        assert money_pat.fullmatch(a["invoice_current_state"]["remaining_amount"])


def test_history_20_receipt_summary_correctness(history_env):
    client = history_env["client"]
    d = client.get(f"/api/erp/payments/{history_env['p5']['payment_id']}", headers=_h(history_env["tok_admin"])).get_json()["data"]
    assert d["receipt"]["receipt_id"] == history_env["p5"]["receipt_id"]
    assert d["receipt"]["receipt_no"] == history_env["p5"]["receipt_no"]
    assert d["receipt"]["status"] == "ACTIVE"
    assert "manual" in d["manual_verification_notice"].lower()


def test_history_21_unauthorized_role_rejection(history_env):
    client = history_env["client"]
    toks = history_env["tokens_base"]
    urls = (
        "/api/erp/payments",
        f"/api/erp/payments/{history_env['p1']['payment_id']}",
        f"/api/erp/payments/{history_env['p1']['payment_id']}/allocations",
        f"/api/erp/payments/students/{history_env['stu_1']}/history",
    )
    for url in urls:
        assert client.get(url).status_code == 401
        for rk in ("teacher_a", "qr_staff_a", "super_admin"):
            assert client.get(url, headers=_h(toks[rk])).status_code == 403


def test_history_22_disabled_payments_module(history_env):
    app = history_env["app"]
    client = history_env["client"]
    sa_tok = history_env["tokens_base"]["super_admin"]
    sch_id = history_env["sch_id"]
    db = app.extensions["db"]
    url = f"/api/erp/payments/students/{history_env['stu_1']}/history"
    now = datetime.now(timezone.utc)

    try:
        assert client.put(
            f"/api/erp/platform/schools/{sch_id}/modules/PAYMENTS",
            headers=_h(sa_tok), json={"is_enabled": False},
        ).status_code == 200
        for url in (
            "/api/erp/payments",
            f"/api/erp/payments/{history_env['p1']['payment_id']}",
            f"/api/erp/payments/{history_env['p1']['payment_id']}/allocations",
            f"/api/erp/payments/students/{history_env['stu_1']}/history",
        ):
            r = client.get(url, headers=_h(history_env["tok_admin"]))
            assert r.status_code == 403 and r.get_json()["error"]["code"] == "MODULE_DISABLED"
    finally:
        _restore_active_entitlements(app, client, sa_tok, sch_id)


def test_history_23_subscription_read_restrictions(history_env):
    app = history_env["app"]
    client = history_env["client"]
    sa_tok = history_env["tokens_base"]["super_admin"]
    sch_id = history_env["sch_id"]
    db = app.extensions["db"]
    url = f"/api/erp/payments/students/{history_env['stu_1']}/history"
    now = datetime.now(timezone.utc)

    try:
        for gp, code in (("READ_ONLY", 200), ("BLOCK_BILLING", 200), ("LOCKED", 403)):
            with db.transaction() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE school_subscriptions SET status = 'GRACE', grace_policy = %s, ends_at = %s, grace_ends_at = %s WHERE school_id = %s AND subscription_scope = 'ERP';",
                        (gp, now - timedelta(hours=1), now + timedelta(days=2), sch_id),
                    )
            assert client.get(url, headers=_h(history_env["tok_cashier"])).status_code == code

        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE school_subscriptions SET status = 'EXPIRED', grace_ends_at = NULL WHERE school_id = %s AND subscription_scope = 'ERP';", (sch_id,))
        r_exp = client.get(url, headers=_h(history_env["tok_admin"]))
        assert r_exp.status_code == 403 and r_exp.get_json()["error"]["code"] == "SUBSCRIPTION_INACTIVE"
    finally:
        _restore_active_entitlements(app, client, sa_tok, sch_id)


def test_history_24_inactive_actor_rejection(history_env):
    app = history_env["app"]
    client = history_env["client"]
    db = app.extensions["db"]
    c2_id = history_env["cashier2_id"]
    tok_c2 = history_env["tok_cashier2"]
    try:
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE erp_users SET status = 'inactive' WHERE id = %s;", (c2_id,))
        for url in (
            "/api/erp/payments",
            f"/api/erp/payments/{history_env['p3']['payment_id']}",
            f"/api/erp/payments/{history_env['p3']['payment_id']}/allocations",
            f"/api/erp/payments/students/{history_env['stu_1']}/history",
        ):
            assert client.get(url, headers=_h(tok_c2)).status_code in (401, 403)
    finally:
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE erp_users SET status = 'active' WHERE id = %s;", (c2_id,))


def test_history_25_sensitive_information_exclusion(history_env):
    client = history_env["client"]
    responses = [
        client.get("/api/erp/payments", headers=_h(history_env["tok_admin"])).get_json(),
        client.get(f"/api/erp/payments/{history_env['p1']['payment_id']}", headers=_h(history_env["tok_admin"])).get_json(),
        client.get(f"/api/erp/payments/{history_env['p1']['payment_id']}/allocations", headers=_h(history_env["tok_admin"])).get_json(),
        client.get(f"/api/erp/payments/students/{history_env['stu_1']}/history", headers=_h(history_env["tok_admin"])).get_json(),
    ]
    blob = json.dumps(responses)
    for forbidden in (
        "idempotency_key", "preview_payload", "preview_hash", "h-p1", "h-p2",
        "Confidential Dust Allergy", "Private Asthma Note", "9123", "11122233344",
        "999888777666", "Hidden Residential Street", "9800001122",
    ):
        assert forbidden not in blob


def test_history_26_sql_injection_resistance(history_env):
    client = history_env["client"]
    for sqli in ("' OR '1'='1", "%; DROP TABLE payments; --", "' UNION SELECT NULL --"):
        for param in ("payment_no", "receipt_no", "student_code", "admission_no"):
            r = client.get(f"/api/erp/payments?{param}={sqli}", headers=_h(history_env["tok_admin"]))
            assert r.status_code == 200 and r.get_json()["data"]["payments"] == []

    assert client.get("/api/erp/payments/' OR 1=1--", headers=_h(history_env["tok_admin"])).status_code == 400
    assert client.get("/api/erp/payments/students/' OR 1=1--/history", headers=_h(history_env["tok_admin"])).status_code == 400


def test_history_27_zero_financial_mutations_and_replay_note(history_env):
    app = history_env["app"]
    client = history_env["client"]
    db = app.extensions["db"]
    sch_id = history_env["sch_id"]

    before = _snapshot_financial_state(db, sch_id)
    assert client.get("/api/erp/payments", headers=_h(history_env["tok_admin"])).status_code == 200
    assert client.get(f"/api/erp/payments/{history_env['p1']['payment_id']}", headers=_h(history_env["tok_cashier"])).status_code == 200
    assert client.get(f"/api/erp/payments/{history_env['p1']['payment_id']}/allocations", headers=_h(history_env["tok_cashier"])).status_code == 200
    assert client.get(f"/api/erp/payments/students/{history_env['stu_1']}/history", headers=_h(history_env["tok_admin"])).status_code == 200
    after = _snapshot_financial_state(db, sch_id)
    assert after == before

    # Verify idempotency replay explicitly distinguishes cached committed result via replay_note
    other = history_env["other_sch"]
    pv = _create_preview(
        client, other["tok_cashier"],
        {"student_id": other["stu_1"], "payment_mode": "CASH", "total_amount": "100.00", "allocations": [{"invoice_id": other["inv_curr_2"], "amount": "100.00"}]},
    )
    assert _confirm_post(client, other["tok_cashier"], pv, idempotency_key="rep-note-k1").status_code == 201
    rep = _confirm_post(client, other["tok_cashier"], pv, idempotency_key="rep-note-k1")
    assert rep.status_code == 200
    rep_d = rep.get_json()["data"]
    assert rep_d["idempotent_replay"] is True
    assert "idempotency cache" in rep_d["replay_note"].lower()
