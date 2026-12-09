"""Step 8 & 8H Targeted Verification Suite — Billing, Concessions, Invoices, Late Fees, Document-Data & RBAC."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app import create_app
from app.legacy.identity_provider import VerifiedLegacyIdentity
from app.utils.exceptions import UnauthorizedError
from tests.conftest import get_test_app_pool_overrides, get_test_db_manager_kwargs


class _MockProvider:
    def __init__(self, mapping: dict[str, VerifiedLegacyIdentity]) -> None:
        self._m = mapping

    def verify_legacy_token(self, t: str) -> VerifiedLegacyIdentity:
        if t not in self._m:
            raise UnauthorizedError("Invalid token.", error_code="INVALID_LEGACY_CREDENTIAL")
        return self._m[t]


def _h(tok: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {tok}"}


def _admit_student(
    client,
    headers: dict[str, str],
    *,
    ay_id: str,
    class_id: str,
    section_id: str,
    student_name: str,
    guardian_name: str,
    guardian_phone: str,
    admission_no: str,
    roll_no: str,
    transport_required: bool = False,
    hostel_required: bool = False,
    pen_number: str | None = None,
    apaar_id: str | None = None,
    medical_allergies: str | None = None,
) -> tuple[str, str]:
    payload = {
        "academic_year_id": ay_id,
        "applied_class_id": class_id,
        "student_name": student_name,
        "date_of_birth": "2015-05-10",
        "gender": "FEMALE",
        "guardian_name": guardian_name,
        "guardian_phone": guardian_phone,
        "transport_required": transport_required,
        "hostel_required": hostel_required,
    }
    if pen_number:
        payload["pen_number"] = pen_number
    if apaar_id:
        payload["apaar_id"] = apaar_id
    r_app = client.post("/api/erp/admissions/applications", headers=headers, json=payload)
    assert r_app.status_code == 201, r_app.get_json()
    app_id = r_app.get_json()["data"]["application"]["id"]

    if medical_allergies:
        r_med = client.put(
            f"/api/erp/admissions/applications/{app_id}/medical-profile",
            headers=headers,
            json={"blood_group": "O+", "allergies": medical_allergies},
        )
        assert r_med.status_code == 200, r_med.get_json()

    assert client.post(f"/api/erp/admissions/applications/{app_id}/approve", headers=headers).status_code == 200
    r_conv = client.post(
        f"/api/erp/admissions/applications/{app_id}/convert",
        headers=headers,
        json={"admission_no": admission_no, "section_id": section_id, "roll_no": roll_no},
    )
    assert r_conv.status_code == 201, r_conv.get_json()
    d = r_conv.get_json()["data"]
    return d["student_id"], d["guardian_id"]


@pytest.fixture()
def step8_env(migrated_scratch_db_url, tmp_path):
    from app.auth.password_service import PasswordService
    from app.database.pool import DatabaseManager

    db = DatabaseManager(dsn=migrated_scratch_db_url, **get_test_db_manager_kwargs(migrated_scratch_db_url, local_maxconn=6))
    sch_a = str(uuid.uuid4())
    sch_b = str(uuid.uuid4())
    code_a = f"S8A-{uuid.uuid4().hex[:5].upper()}"
    code_b = f"S8B-{uuid.uuid4().hex[:5].upper()}"

    admin_a = str(uuid.uuid4())
    teacher_a = str(uuid.uuid4())
    qr_staff_a = str(uuid.uuid4())
    cashier_a = str(uuid.uuid4())
    inactive_staff_a = str(uuid.uuid4())
    admin_b = str(uuid.uuid4())

    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO school_registry (id, school_code, school_name, status, approval_status, city, state, is_test)
                VALUES
                    (%s, %s, 'Step8 Academy Alpha', 'ACTIVE', 'APPROVED', 'Pune', 'Maharashtra', TRUE),
                    (%s, %s, 'Step8 Academy Beta', 'ACTIVE', 'APPROVED', 'Jaipur', 'Rajasthan', TRUE);

                INSERT INTO staff_registry
                    (id, school_id, staff_code, source_table, full_name, role, status, is_test)
                VALUES
                    (%s, %s, %s, 'admin_users', 'Admin 8A', 'TEACHER_ADMIN', 'active', TRUE),
                    (%s, %s, %s, 'teachers', 'Teacher 8A', 'TEACHER', 'active', TRUE),
                    (%s, %s, %s, 'teachers', 'QR 8A', 'QR_STAFF', 'active', TRUE),
                    (%s, %s, %s, 'teachers', 'Inactive Staff 8A', 'TEACHER', 'inactive', TRUE),
                    (%s, %s, %s, 'admin_users', 'Admin 8B', 'TEACHER_ADMIN', 'active', TRUE);

                INSERT INTO erp_users
                    (id, school_id, user_code, username, full_name, mobile, password_hash, role, status)
                VALUES
                    (%s, %s, %s, %s, 'Cashier 8A', '9822223333', %s, 'CASHIER', 'active');
                """,
                (
                    sch_a, code_a,
                    sch_b, code_b,
                    admin_a, sch_a, code_a,
                    teacher_a, sch_a, f"{code_a}-T-001",
                    qr_staff_a, sch_a, f"{code_a}-QR-001",
                    inactive_staff_a, sch_a, f"{code_a}-T-002",
                    admin_b, sch_b, code_b,
                    cashier_a, sch_a, f"{code_a}-C-001", f"{code_a}-C-001",
                    PasswordService.hash_password("CashierPass#8!"),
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

    storage_dir = tmp_path / "storage_step8"
    app = create_app(
        config_name="testing",
        config_overrides={
            "ERP_DATABASE_URL": migrated_scratch_db_url,
            "ERP_SECRET_KEY": "step8-secret-key-at-least-64-bytes-long-for-hmac-safety-pad0001",
            "ERP_JWT_SECRET_KEY": "step8-jwt-secret-key-at-least-64-bytes-long-for-hmac-safety-pad0002",
            "ERP_STORAGE_ROOT": str(storage_dir),
            **get_test_app_pool_overrides(migrated_scratch_db_url, local_maxconn=14),
        },
        load_dotenv_file=False,
        legacy_identity_provider=provider,
    )

    sa_name = f"s8sa_{uuid.uuid4().hex[:6]}"
    app.extensions["super_admin_service"].create_super_admin(
        username=sa_name,
        display_name="Step8 SA",
        password="SuperAdminStrong#2026!",
    )

    client = app.test_client()
    sa_r = client.post(
        "/api/erp/auth/super-admin/login",
        json={"username": sa_name, "password": "SuperAdminStrong#2026!"},
    )
    assert sa_r.status_code == 200

    def xch(tok: str) -> str:
        r = client.post("/api/erp/auth/exchange", json={"legacy_token": tok})
        assert r.status_code == 200
        return r.get_json()["data"]["access_token"]

    toks = {
        "super_admin": sa_r.get_json()["data"]["access_token"],
        "admin_a": xch("tok-admin-a"),
        "teacher_a": xch("tok-teacher-a"),
        "qr_staff_a": xch("tok-qr-a"),
        "admin_b": xch("tok-admin-b"),
    }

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
            f"/api/erp/platform/schools/{sid}/modules/BILLING",
            headers=_h(toks["super_admin"]),
            json={"is_enabled": True},
        )
        assert r_mod.status_code == 200

    c_login = client.post(
        "/api/erp/auth/cashier/login",
        json={"username": f"{code_a}-C-001", "password": "CashierPass#8!"},
    )
    assert c_login.status_code == 200
    toks["cashier_a"] = c_login.get_json()["data"]["access_token"]

    # Non-April custom academic year for School A (June 2026 - May 2027) + AY 2 (June 2027 - May 2028)
    ay_1 = client.post(
        "/api/erp/academics/sessions",
        headers=_h(toks["admin_a"]),
        json={"year_code": "2026-27", "name": "AY 2026-27 (Jun-May)", "start_date": "2026-06-01", "end_date": "2027-05-31"},
    ).get_json()["data"]["session"]["id"]
    assert client.post(f"/api/erp/academics/sessions/{ay_1}/activate", headers=_h(toks["admin_a"])).status_code == 200

    ay_2 = client.post(
        "/api/erp/academics/sessions",
        headers=_h(toks["admin_a"]),
        json={"year_code": "2027-28", "name": "AY 2027-28 (Jun-May)", "start_date": "2027-06-01", "end_date": "2028-05-31"},
    ).get_json()["data"]["session"]["id"]

    cls_1 = client.post(
        "/api/erp/academics/classes",
        headers=_h(toks["admin_a"]),
        json={"class_code": "STD-1", "name": "Grade 1", "numeric_order": 1},
    ).get_json()["data"]["class"]["id"]
    cls_2 = client.post(
        "/api/erp/academics/classes",
        headers=_h(toks["admin_a"]),
        json={"class_code": "STD-2", "name": "Grade 2", "numeric_order": 2},
    ).get_json()["data"]["class"]["id"]
    assert (
        client.patch(
            f"/api/erp/academics/classes/{cls_1}",
            headers=_h(toks["admin_a"]),
            json={"next_class_id": cls_2},
        ).status_code
        == 200
    )

    sec_1a = client.post(
        "/api/erp/academics/sections",
        headers=_h(toks["admin_a"]),
        json={"class_id": cls_1, "name": "A", "capacity": 40},
    ).get_json()["data"]["section"]["id"]
    sec_2a = client.post(
        "/api/erp/academics/sections",
        headers=_h(toks["admin_a"]),
        json={"class_id": cls_2, "name": "A", "capacity": 40},
    ).get_json()["data"]["section"]["id"]

    stu_1, guar_1 = _admit_student(
        client,
        _h(toks["admin_a"]),
        ay_id=ay_1,
        class_id=cls_1,
        section_id=sec_1a,
        student_name="Aarav Joshi",
        guardian_name="Neha Joshi",
        guardian_phone="9820000001",
        admission_no="ADM-8-001",
        roll_no="01",
        transport_required=True,
        hostel_required=True,
        pen_number="00123456789",
        apaar_id="000987654321",
        medical_allergies="Severe Peanut Allergy SecretPHI",
    )
    stu_2, guar_2 = _admit_student(
        client,
        _h(toks["admin_a"]),
        ay_id=ay_1,
        class_id=cls_1,
        section_id=sec_1a,
        student_name="Diya Joshi",
        guardian_name="Suresh Joshi",
        guardian_phone="9820000002",
        admission_no="ADM-8-002",
        roll_no="02",
    )
    stu_3, _ = _admit_student(
        client,
        _h(toks["admin_a"]),
        ay_id=ay_1,
        class_id=cls_1,
        section_id=sec_1a,
        student_name="Kabir Rao",
        guardian_name="Meena Rao",
        guardian_phone="9820000003",
        admission_no="ADM-8-003",
        roll_no="03",
    )

    r_link = client.post(
        f"/api/erp/students/{stu_2}/guardians",
        headers=_h(toks["admin_a"]),
        json={
            "guardian_id": guar_1,
            "relationship": "MOTHER",
            "is_primary_contact": False,
            "is_fee_payer": True,
            "confirm_existing_guardian": True,
        },
    )
    assert r_link.status_code == 201, r_link.get_json()

    try:
        yield {
            "app": app,
            "client": client,
            "sch_a": sch_a,
            "sch_b": sch_b,
            "tokens": toks,
            "ay_1": ay_1,
            "ay_2": ay_2,
            "cls_1": cls_1,
            "cls_2": cls_2,
            "sec_1a": sec_1a,
            "sec_2a": sec_2a,
            "stu_1": stu_1,
            "stu_2": stu_2,
            "stu_3": stu_3,
            "guar_1": guar_1,
            "guar_2": guar_2,
            "teacher_a_id": teacher_a,
            "inactive_staff_id": inactive_staff_a,
            "storage_dir": storage_dir,
        }
    finally:
        app.extensions["db"].close_all()


def _setup_school_billing_baseline(step8_env, *, allow_stacking: bool = True, max_disc_pct: str = "50.00") -> dict[str, str]:
    c = step8_env["client"]
    ha = _h(step8_env["tokens"]["admin_a"])
    ay_1 = step8_env["ay_1"]
    ay_2 = step8_env["ay_2"]
    cls_1 = step8_env["cls_1"]
    cls_2 = step8_env["cls_2"]

    assert (
        c.put(
            "/api/erp/billing/policy",
            headers=ha,
            json={
                "mid_session_policy": "FULL_PERIOD",
                "allow_discount_stacking": allow_stacking,
                "discount_stacking_mode": "SEQUENTIAL_HEAD_FIRST" if allow_stacking else "HIGHEST_ONLY",
                "rounding_mode": "HALF_UP",
                "allow_fine_compounding": False,
                "max_total_discount_percent": max_disc_pct,
                "default_grace_days": 5,
            },
        ).status_code
        == 200
    )

    heads = {}
    for code, name, cat, freq, opt in [
        ("TUITION", "Tuition Fee", "TUITION", "MONTHLY", False),
        ("ADM_REG", "Admission Registration", "ADMISSION", "ONE_TIME", False),
        ("BUS_OPT", "Bus Transport", "TRANSPORT", "MONTHLY", True),
        ("HOSTEL_OPT", "Hostel Fee", "HOSTEL", "MONTHLY", True),
        ("EXAM_FEE", "Term Exam Fee", "EXAM", "EXAM_SPECIFIC", False),
        ("LATE_FIN", "Late Payment Fine", "LATE_FEE", "CUSTOM", False),
    ]:
        heads[code] = c.post(
            "/api/erp/billing/fee-heads",
            headers=ha,
            json={"head_code": code, "name": name, "category": cat, "frequency": freq, "is_optional": opt},
        ).get_json()["data"]["fee_head"]["id"]

    for pcode, pname, ptype, sdate, edate, ddate, target_ay in [
        ("JUN-2026", "June 2026", "MONTHLY", "2026-06-01", "2026-06-30", "2026-06-10", ay_1),
        ("JUL-2026", "July 2026", "MONTHLY", "2026-07-01", "2026-07-31", "2026-07-10", ay_1),
        ("AUG-2026", "August 2026", "MONTHLY", "2026-08-01", "2026-08-31", "2026-08-10", ay_1),
        ("Q1-2026", "Quarter 1", "QUARTERLY", "2026-06-01", "2026-08-31", "2026-06-15", ay_1),
        ("ANNUAL-2026", "Annual 2026-27", "ANNUAL", "2026-06-01", "2027-05-31", "2026-06-15", ay_1),
        ("JUN-2027", "June 2027", "MONTHLY", "2027-06-01", "2027-06-30", "2027-06-10", ay_2),
    ]:
        assert (
            c.post(
                "/api/erp/billing/billing-periods",
                headers=ha,
                json={
                    "academic_year_id": target_ay,
                    "period_code": pcode,
                    "name": pname,
                    "period_type": ptype,
                    "start_date": sdate,
                    "end_date": edate,
                    "due_date": ddate,
                },
            ).status_code
            == 201
        )

    for scode, cid, ay, tui_amt in [("G1-AY1", cls_1, ay_1, "3000.00"), ("G2-AY2", cls_2, ay_2, "3500.00")]:
        fs_id = c.post(
            "/api/erp/billing/fee-structures",
            headers=ha,
            json={
                "structure_code": scode,
                "name": f"Structure {scode}",
                "academic_year_id": ay,
                "class_id": cid,
                "effective_from": "2026-06-01" if ay == ay_1 else "2027-06-01",
                "effective_to": "2027-05-31" if ay == ay_1 else "2028-05-31",
                "items": [
                    {"fee_head_id": heads["TUITION"], "amount": tui_amt},
                    {"fee_head_id": heads["ADM_REG"], "amount": "5000.00"},
                    {"fee_head_id": heads["BUS_OPT"], "amount": "1200.00", "is_optional": True},
                    {"fee_head_id": heads["HOSTEL_OPT"], "amount": "4500.00", "is_optional": True},
                ],
            },
        ).get_json()["data"]["fee_structure"]["id"]
        assert c.post(f"/api/erp/billing/fee-structures/{fs_id}/activate", headers=ha).status_code == 200
    return heads


# 1. Fee head creation, deactivation & isolation
def test_fee_head_creation_update_deactivation_and_isolation(step8_env):
    c = step8_env["client"]
    ha = _h(step8_env["tokens"]["admin_a"])
    hb = _h(step8_env["tokens"]["admin_b"])

    created = {}
    for code, name, cat, freq, opt in [
        ("TUITION", "Monthly Tuition Fee", "TUITION", "MONTHLY", False),
        ("COMP_LAB", "Computer Laboratory", "COMPUTER", "QUARTERLY", False),
        ("BUS_OPT", "Optional Bus Route", "TRANSPORT", "MONTHLY", True),
        ("EXAM_TERM", "Term Assessment", "EXAM", "EXAM_SPECIFIC", False),
        ("MISC_CUST", "Custom Activity", "OTHER", "CUSTOM", False),
    ]:
        r = c.post(
            "/api/erp/billing/fee-heads",
            headers=ha,
            json={"head_code": code, "name": name, "category": cat, "frequency": freq, "is_optional": opt},
        )
        assert r.status_code == 201, r.get_json()
        created[code] = r.get_json()["data"]["fee_head"]["id"]

    # Duplicate head code rejected; School B completely isolated
    assert (
        c.post(
            "/api/erp/billing/fee-heads",
            headers=ha,
            json={"head_code": "TUITION", "name": "Dup", "category": "TUITION", "frequency": "MONTHLY"},
        ).status_code
        == 409
    )
    assert len(c.get("/api/erp/billing/fee-heads", headers=hb).get_json()["data"]["fee_heads"]) == 0
    assert c.get(f"/api/erp/billing/fee-heads/{created['TUITION']}", headers=hb).status_code == 404

    # Deactivate head and verify active filter & structure reference rejection
    r_deact = c.patch(
        f"/api/erp/billing/fee-heads/{created['MISC_CUST']}",
        headers=ha,
        json={"name": "Retired Activity", "is_active": False},
    )
    assert r_deact.status_code == 200
    assert r_deact.get_json()["data"]["fee_head"]["is_active"] is False
    active_list = c.get("/api/erp/billing/fee-heads?is_active=true", headers=ha).get_json()["data"]["fee_heads"]
    assert len(active_list) == 4
    assert all(h["id"] != created["MISC_CUST"] for h in active_list)

    r_inact_fs = c.post(
        "/api/erp/billing/fee-structures",
        headers=ha,
        json={
            "structure_code": "BAD-INACT",
            "name": "Inactive Head Structure",
            "academic_year_id": step8_env["ay_1"],
            "class_id": step8_env["cls_1"],
            "items": [{"fee_head_id": created["MISC_CUST"], "amount": "500.00"}],
        },
    )
    assert r_inact_fs.status_code == 400


# 2. Fee structure revision lifecycle & overlap protection
def test_fee_structure_revision_lifecycle_and_overlap_protection(step8_env):
    c = step8_env["client"]
    ha = _h(step8_env["tokens"]["admin_a"])
    heads = _setup_school_billing_baseline(step8_env)
    ay_1 = step8_env["ay_1"]
    cls_1 = step8_env["cls_1"]

    # Retrieve active G1-AY1 structure from baseline -> test revision + overlap + archive + finalize
    live_sets = c.get(f"/api/erp/billing/fee-structures?academic_year_id={ay_1}&class_id={cls_1}", headers=ha).get_json()["data"]["fee_structures"]
    fs1_id = live_sets[0]["id"]
    assert live_sets[0]["status"] == "ACTIVE"

    # Active structure rejects direct edits
    assert c.patch(f"/api/erp/billing/fee-structures/{fs1_id}", headers=ha, json={"name": "Direct Edit"}).status_code == 409

    # Clone into Editable DRAFT revision v2, edit it cleanly
    r_rev = c.post(f"/api/erp/billing/fee-structures/{fs1_id}/revisions", headers=ha, json={"name": "Grade 1 Revised v2"})
    assert r_rev.status_code == 201, r_rev.get_json()
    fs2_id = r_rev.get_json()["data"]["fee_structure"]["id"]
    assert r_rev.get_json()["data"]["fee_structure"]["version_no"] == 2
    assert r_rev.get_json()["data"]["fee_structure"]["status"] == "DRAFT"

    assert (
        c.patch(
            f"/api/erp/billing/fee-structures/{fs2_id}",
            headers=ha,
            json={"items": [{"fee_head_id": heads["TUITION"], "amount": "3400.00"}]},
        ).status_code
        == 200
    )

    # Activating overlapping v2 without archive_overlapping fails 409
    r_ovl = c.post(f"/api/erp/billing/fee-structures/{fs2_id}/activate", headers=ha)
    assert r_ovl.status_code == 409
    assert r_ovl.get_json()["error"]["code"] == "OVERLAPPING_ACTIVE_FEE_STRUCTURE"

    # Activating with archive_overlapping=True archives v1 & activates v2 -> then finalize makes v2 permanently immutable
    assert c.post(f"/api/erp/billing/fee-structures/{fs2_id}/activate", headers=ha, json={"archive_overlapping": True}).status_code == 200
    assert c.get(f"/api/erp/billing/fee-structures/{fs1_id}", headers=ha).get_json()["data"]["fee_structure"]["status"] == "ARCHIVED"
    assert c.post(f"/api/erp/billing/fee-structures/{fs2_id}/finalize", headers=ha).status_code == 200
    assert c.patch(f"/api/erp/billing/fee-structures/{fs2_id}", headers=ha, json={"name": "Locked"}).status_code == 409


# 3. Custom non-April billing periods & mandatory explicit policy
def test_custom_billing_periods_non_april_session_and_explicit_policy(step8_env):
    c = step8_env["client"]
    ha = _h(step8_env["tokens"]["admin_a"])
    ay_1 = step8_env["ay_1"]

    # Before policy is configured, preview & late-fee are explicitly blocked
    r_no_pol = c.post(
        "/api/erp/billing/invoices/preview",
        headers=ha,
        json={"student_id": step8_env["stu_1"], "academic_year_id": ay_1, "billing_period": "JUN-2026"},
    )
    assert r_no_pol.status_code == 400
    assert r_no_pol.get_json()["error"]["code"] == "BILLING_POLICY_NOT_CONFIGURED"

    # Out-of-session period date rejected against June-May academic year
    r_bad_per = c.post(
        "/api/erp/billing/billing-periods",
        headers=ha,
        json={
            "academic_year_id": ay_1,
            "period_code": "APR-2026",
            "name": "April Out-of-Bounds",
            "period_type": "MONTHLY",
            "start_date": "2026-04-01",
            "end_date": "2026-04-30",
        },
    )
    assert r_bad_per.status_code == 400

    # Coexisting monthly + quarterly + annual schedules inside June-May session succeed
    for code, ptype, sd, ed, dd in [
        ("JUN-2026", "MONTHLY", "2026-06-01", "2026-06-30", "2026-06-10"),
        ("Q1-2026", "QUARTERLY", "2026-06-01", "2026-08-31", "2026-06-15"),
        ("ANN-2026", "ANNUAL", "2026-06-01", "2027-05-31", "2026-06-20"),
    ]:
        r_ok = c.post(
            "/api/erp/billing/billing-periods",
            headers=ha,
            json={"academic_year_id": ay_1, "period_code": code, "name": code, "period_type": ptype, "start_date": sd, "end_date": ed, "due_date": dd},
        )
        assert r_ok.status_code == 201


# 4. Historical invoice snapshot preservation on structure revision & concession revocation
def test_historical_invoice_preserved_on_revision_and_concession_revoke(step8_env):
    c = step8_env["client"]
    ha = _h(step8_env["tokens"]["admin_a"])
    heads = _setup_school_billing_baseline(step8_env)
    ay_1 = step8_env["ay_1"]
    stu_1 = step8_env["stu_1"]

    conc_id = c.post(
        "/api/erp/billing/concessions",
        headers=ha,
        json={
            "student_id": stu_1,
            "academic_year_id": ay_1,
            "fee_head_id": heads["TUITION"],
            "concession_category": "SCHOLARSHIP",
            "discount_type": "FIXED",
            "discount_value": "500.00",
            "approve_immediately": True,
            "reason": "Term 1 scholarship",
        },
    ).get_json()["data"]["concession"]["id"]

    p1 = c.post(
        "/api/erp/billing/invoices/preview",
        headers=ha,
        json={"student_id": stu_1, "academic_year_id": ay_1, "billing_period": "JUN-2026", "issue_date": "2026-06-01", "include_frequencies": ["MONTHLY"]},
    ).get_json()["data"]
    inv1_id = c.post(
        "/api/erp/billing/invoices/generate",
        headers=ha,
        json={"preview_id": p1["preview_id"], "preview_hash": p1["preview_hash"]},
    ).get_json()["data"]["invoices"][0]["id"]

    # Revise Grade 1 Tuition upward to 4200.00 AND revoke the concession afterwards
    fs1_id = c.get(f"/api/erp/billing/fee-structures?academic_year_id={ay_1}&class_id={step8_env['cls_1']}", headers=ha).get_json()["data"]["fee_structures"][0]["id"]
    fs2_id = c.post(
        f"/api/erp/billing/fee-structures/{fs1_id}/revisions",
        headers=ha,
        json={"items": [{"fee_head_id": heads["TUITION"], "amount": "4200.00"}]},
    ).get_json()["data"]["fee_structure"]["id"]
    assert c.post(f"/api/erp/billing/fee-structures/{fs2_id}/activate", headers=ha, json={"archive_overlapping": True}).status_code == 200
    assert c.post(f"/api/erp/billing/concessions/{conc_id}/revoke", headers=ha, json={"reason": "Term 2 revoked"}).status_code == 200

    # Historical inv1 stays strictly at original 3000 - 500 = 2500.00; new JUL-2026 bills 4200 - 0 = 4200.00
    inv1_after = c.get(f"/api/erp/billing/invoices/{inv1_id}", headers=ha).get_json()["data"]["invoice"]
    assert inv1_after["subtotal_amount"] == "3000.00"
    assert inv1_after["discount_amount"] == "500.00"
    assert inv1_after["total_amount"] == "2500.00"

    p_jul = c.post(
        "/api/erp/billing/invoices/preview",
        headers=ha,
        json={"student_id": stu_1, "academic_year_id": ay_1, "billing_period": "JUL-2026", "issue_date": "2026-07-01", "include_frequencies": ["MONTHLY"]},
    ).get_json()["data"]
    assert p_jul["candidates"][0]["total_amount"] == "4200.00"


# 5. Concessions: fixed, percentage, pending/reject, stacking restriction vs sequential cap, sibling & staff-child eligibility
def test_concessions_fixed_percentage_stacking_and_eligibility(step8_env):
    c = step8_env["client"]
    ha = _h(step8_env["tokens"]["admin_a"])
    heads = _setup_school_billing_baseline(step8_env, allow_stacking=False, max_disc_pct="50.00")
    ay_1 = step8_env["ay_1"]
    stu_1 = step8_env["stu_1"]
    stu_2 = step8_env["stu_2"]
    stu_3 = step8_env["stu_3"]

    # Explicit Sibling & Staff-Child eligibility validation (never auto-granted)
    assert (
        c.post(
            "/api/erp/billing/concessions",
            headers=ha,
            json={
                "student_id": stu_1,
                "academic_year_id": ay_1,
                "fee_head_id": heads["TUITION"],
                "concession_category": "SIBLING",
                "discount_type": "PERCENTAGE",
                "discount_value": "25.00",
                "sibling_student_id": stu_3,
                "linked_guardian_id": step8_env["guar_1"],
                "reason": "Unrelated guardian check",
            },
        ).status_code
        == 409
    )
    assert (
        c.post(
            "/api/erp/billing/concessions",
            headers=ha,
            json={
                "student_id": stu_2,
                "academic_year_id": ay_1,
                "concession_category": "STAFF_CHILD",
                "discount_type": "FIXED",
                "discount_value": "300.00",
                "linked_staff_id": step8_env["inactive_staff_id"],
                "reason": "Inactive staff blocked",
            },
        ).status_code
        == 409
    )

    c_sib = c.post(
        "/api/erp/billing/concessions",
        headers=ha,
        json={
            "student_id": stu_1,
            "academic_year_id": ay_1,
            "fee_head_id": heads["TUITION"],
            "concession_category": "SIBLING",
            "discount_type": "PERCENTAGE",
            "discount_value": "33.33",  # 33.33% of 3000 = 999.90
            "sibling_student_id": stu_2,
            "linked_guardian_id": step8_env["guar_1"],
            "stacking_order": 10,
            "reason": "Verified sibling",
        },
    ).get_json()["data"]["concession"]["id"]
    c_fix = c.post(
        "/api/erp/billing/concessions",
        headers=ha,
        json={
            "student_id": stu_1,
            "academic_year_id": ay_1,
            "fee_head_id": heads["TUITION"],
            "concession_category": "SCHOLARSHIP",
            "discount_type": "FIXED",
            "discount_value": "1000.00",
            "stacking_order": 20,
            "reason": "Merit scholarship",
        },
    ).get_json()["data"]["concession"]["id"]

    # Pending concessions yield zero discount; rejected also stays zero
    p_pend = c.post(
        "/api/erp/billing/invoices/preview",
        headers=ha,
        json={"student_id": stu_1, "academic_year_id": ay_1, "billing_period": "JUN-2026", "issue_date": "2026-06-01", "include_frequencies": ["MONTHLY"]},
    ).get_json()["data"]
    assert p_pend["candidates"][0]["discount_amount"] == "0.00"

    assert c.post(f"/api/erp/billing/concessions/{c_sib}/approve", headers=ha).status_code == 200
    assert c.post(f"/api/erp/billing/concessions/{c_fix}/approve", headers=ha).status_code == 200

    # When allow_discount_stacking=False (HIGHEST_ONLY), max(999.90, 1000.00) = 1000.00 applies ONLY; sibling stu_2 gets 0!
    p_no_stack = c.post(
        "/api/erp/billing/invoices/preview",
        headers=ha,
        json={"student_id": stu_1, "academic_year_id": ay_1, "billing_period": "JUN-2026", "issue_date": "2026-06-01", "include_frequencies": ["MONTHLY"]},
    ).get_json()["data"]
    assert p_no_stack["candidates"][0]["discount_amount"] == "1000.00"
    p_sib_ungranted = c.post(
        "/api/erp/billing/invoices/preview",
        headers=ha,
        json={"student_id": stu_2, "academic_year_id": ay_1, "billing_period": "JUN-2026", "issue_date": "2026-06-01", "include_frequencies": ["MONTHLY"]},
    ).get_json()["data"]
    assert p_sib_ungranted["candidates"][0]["discount_amount"] == "0.00"

    # Enable SEQUENTIAL_HEAD_FIRST + 50% ceiling cap -> 999.90 + 1000 = 1999.90 capped at 1500.00 (50% of 3000)
    assert (
        c.put(
            "/api/erp/billing/policy",
            headers=ha,
            json={"allow_discount_stacking": True, "discount_stacking_mode": "SEQUENTIAL_HEAD_FIRST", "max_total_discount_percent": "50.00"},
        ).status_code
        == 200
    )
    p_stack = c.post(
        "/api/erp/billing/invoices/preview",
        headers=ha,
        json={"student_id": stu_1, "academic_year_id": ay_1, "billing_period": "JUN-2026", "issue_date": "2026-06-01", "include_frequencies": ["MONTHLY"]},
    ).get_json()["data"]
    assert p_stack["candidates"][0]["discount_amount"] == "1500.00"
    assert p_stack["candidates"][0]["total_amount"] == "1500.00"


# 6. Optional assignments, overrides, exemptions & NO auto-charge from transport/hostel preference flags
def test_student_overrides_opt_in_exempt_and_no_transport_hostel_autocharge(step8_env):
    c = step8_env["client"]
    ha = _h(step8_env["tokens"]["admin_a"])
    heads = _setup_school_billing_baseline(step8_env)
    ay_1 = step8_env["ay_1"]
    stu_1 = step8_env["stu_1"]  # admitted with transport_required=True & hostel_required=True!
    stu_2 = step8_env["stu_2"]
    stu_3 = step8_env["stu_3"]

    # Without explicit OPT_IN, transport & hostel are NOT charged
    p0 = c.post(
        "/api/erp/billing/invoices/preview",
        headers=ha,
        json={"student_id": stu_1, "academic_year_id": ay_1, "billing_period": "JUN-2026", "issue_date": "2026-06-01", "include_frequencies": ["MONTHLY"]},
    ).get_json()["data"]
    head_ids_0 = {it["fee_head_id"] for it in p0["candidates"][0]["items"]}
    assert heads["TUITION"] in head_ids_0
    assert heads["BUS_OPT"] not in head_ids_0 and heads["HOSTEL_OPT"] not in head_ids_0

    # Explicit OPT_IN BUS_OPT for stu_1, OVERRIDE TUITION 2400 for stu_2, EXEMPT TUITION for stu_3
    assert c.post(
        "/api/erp/billing/student-fee-assignments",
        headers=ha,
        json={"student_id": stu_1, "academic_year_id": ay_1, "fee_head_id": heads["BUS_OPT"], "assignment_type": "OPT_IN"},
    ).status_code == 201
    assert c.post(
        "/api/erp/billing/student-fee-assignments",
        headers=ha,
        json={"student_id": stu_2, "academic_year_id": ay_1, "fee_head_id": heads["TUITION"], "assignment_type": "OVERRIDE", "override_amount": "2400.00"},
    ).status_code == 201
    asg_ex = c.post(
        "/api/erp/billing/student-fee-assignments",
        headers=ha,
        json={"student_id": stu_3, "academic_year_id": ay_1, "fee_head_id": heads["TUITION"], "assignment_type": "EXEMPT"},
    ).get_json()["data"]["assignment"]["id"]

    bp = c.post(
        "/api/erp/billing/invoices/bulk-preview",
        headers=ha,
        json={"academic_year_id": ay_1, "class_id": step8_env["cls_1"], "billing_period": "JUN-2026", "issue_date": "2026-06-01", "include_frequencies": ["MONTHLY"]},
    ).get_json()["data"]
    by_stu = {cand["student_id"]: cand for cand in bp["candidates"]}
    assert by_stu[stu_1]["total_amount"] == "4200.00"  # 3000 + 1200 bus
    assert by_stu[stu_2]["total_amount"] == "2400.00"
    assert stu_3 not in by_stu and bp["skipped_count"] == 1

    # Deactivating EXEMPT re-enables tuition billing cleanly
    assert c.post(f"/api/erp/billing/student-fee-assignments/{asg_ex}/deactivate", headers=ha).status_code == 200
    p3 = c.post(
        "/api/erp/billing/invoices/preview",
        headers=ha,
        json={"student_id": stu_3, "academic_year_id": ay_1, "billing_period": "JUN-2026", "issue_date": "2026-06-01", "include_frequencies": ["MONTHLY"]},
    ).get_json()["data"]
    assert p3["candidates"][0]["total_amount"] == "3000.00"


# 7. Preview non-mutation, hash tampering, stale preview, expiry & zero-total PAID invoice edge case
def test_preview_non_mutation_stale_expiry_and_zero_invoice_paid(step8_env):
    c = step8_env["client"]
    ha = _h(step8_env["tokens"]["admin_a"])
    heads = _setup_school_billing_baseline(step8_env, max_disc_pct="100.00")
    ay_1 = step8_env["ay_1"]
    stu_1 = step8_env["stu_1"]
    stu_2 = step8_env["stu_2"]
    db = step8_env["app"].extensions["db"]

    p1 = c.post(
        "/api/erp/billing/invoices/preview",
        headers=ha,
        json={"student_id": stu_1, "academic_year_id": ay_1, "billing_period": "JUN-2026", "issue_date": "2026-06-01", "include_frequencies": ["MONTHLY"]},
    ).get_json()["data"]
    assert len(c.get(f"/api/erp/billing/invoices?student_id={stu_1}", headers=ha).get_json()["data"]["invoices"]) == 0

    # Tampered hash rejected
    assert (
        c.post("/api/erp/billing/invoices/generate", headers=ha, json={"preview_id": p1["preview_id"], "preview_hash": "f" * 64}).status_code
        == 409
    )

    # Concession approved after preview makes p1 stale (409 STALE_BILLING_PREVIEW)
    assert (
        c.post(
            "/api/erp/billing/concessions",
            headers=ha,
            json={
                "student_id": stu_1,
                "academic_year_id": ay_1,
                "fee_head_id": heads["TUITION"],
                "concession_category": "SCHOLARSHIP",
                "discount_type": "PERCENTAGE",
                "discount_value": "100.00",
                "approve_immediately": True,
                "reason": "100% Tuition Grant",
            },
        ).status_code
        == 201
    )
    r_stale = c.post(
        "/api/erp/billing/invoices/generate",
        headers=ha,
        json={"preview_id": p1["preview_id"], "preview_hash": p1["preview_hash"]},
    )
    assert r_stale.status_code == 409 and r_stale.get_json()["error"]["code"] == "STALE_BILLING_PREVIEW"

    # Fresh preview & generate for 100% discounted 0.00 invoice -> auto PAID without student_fee_ledger check error!
    p1_zero = c.post(
        "/api/erp/billing/invoices/preview",
        headers=ha,
        json={"student_id": stu_1, "academic_year_id": ay_1, "billing_period": "JUN-2026", "issue_date": "2026-06-01", "include_frequencies": ["MONTHLY"]},
    ).get_json()["data"]
    inv_zero = c.post(
        "/api/erp/billing/invoices/generate",
        headers=ha,
        json={"preview_id": p1_zero["preview_id"], "preview_hash": p1_zero["preview_hash"]},
    ).get_json()["data"]["invoices"][0]
    assert inv_zero["total_amount"] == "0.00" and inv_zero["status"] == "PAID"

    # Expired preview rejected (409 EXPIRED_BILLING_PREVIEW)
    p_exp = c.post(
        "/api/erp/billing/invoices/preview",
        headers=ha,
        json={"student_id": stu_2, "academic_year_id": ay_1, "billing_period": "JUN-2026", "issue_date": "2026-06-01", "include_frequencies": ["MONTHLY"]},
    ).get_json()["data"]
    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE invoice_generation_batches SET preview_expires_at = NOW() - INTERVAL '5 minutes' WHERE id = %s;", (p_exp["preview_id"],))
    r_exp = c.post("/api/erp/billing/invoices/generate", headers=ha, json={"preview_id": p_exp["preview_id"], "preview_hash": p_exp["preview_hash"]})
    assert r_exp.status_code == 409 and r_exp.get_json()["error"]["code"] == "EXPIRED_BILLING_PREVIEW"


# 8. Single & bulk generation, idempotency replay/conflict, concurrency race & atomic rollback
def test_generation_concurrency_idempotency_and_rollback(step8_env, monkeypatch):
    c = step8_env["client"]
    ha = _h(step8_env["tokens"]["admin_a"])
    _setup_school_billing_baseline(step8_env)
    ay_1 = step8_env["ay_1"]
    stu_1 = step8_env["stu_1"]
    stu_2 = step8_env["stu_2"]
    db = step8_env["app"].extensions["db"]

    # Simulated failure inside execute_generation rolls back invoices & ledger atomically
    p_rb = c.post(
        "/api/erp/billing/invoices/preview",
        headers=ha,
        json={"student_id": stu_1, "academic_year_id": ay_1, "billing_period": "JUN-2026", "issue_date": "2026-06-01", "include_frequencies": ["MONTHLY"]},
    ).get_json()["data"]
    inv_svc = step8_env["app"].extensions["invoice_service"]
    orig_append = inv_svc._repo.append_ledger_entry
    monkeypatch.setattr(inv_svc._repo, "append_ledger_entry", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("Simulated failure")))
    r_fail = c.post("/api/erp/billing/invoices/generate", headers=ha, json={"preview_id": p_rb["preview_id"], "preview_hash": p_rb["preview_hash"]})
    assert r_fail.status_code == 500
    monkeypatch.setattr(inv_svc._repo, "append_ledger_entry", orig_append)
    assert len(c.get(f"/api/erp/billing/invoices?student_id={stu_1}", headers=ha).get_json()["data"]["invoices"]) == 0
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM student_fee_ledger WHERE student_id = %s;", (stu_1,))
            assert cur.fetchone()[0] == 0

    # Idempotency replay & conflict
    r_gen = c.post(
        "/api/erp/billing/invoices/generate",
        headers=ha,
        json={"preview_id": p_rb["preview_id"], "preview_hash": p_rb["preview_hash"], "idempotency_key": "idem-jun-s1"},
    )
    assert r_gen.status_code == 201
    inv_id = r_gen.get_json()["data"]["invoices"][0]["id"]
    r_replay = c.post(
        "/api/erp/billing/invoices/generate",
        headers=ha,
        json={"preview_id": p_rb["preview_id"], "preview_hash": p_rb["preview_hash"], "idempotency_key": "idem-jun-s1"},
    )
    assert r_replay.status_code == 201 and r_replay.get_json()["data"]["idempotent_replay"] is True
    assert r_replay.get_json()["data"]["invoices"][0]["id"] == inv_id

    p_other = c.post(
        "/api/erp/billing/invoices/preview",
        headers=ha,
        json={"student_id": stu_2, "academic_year_id": ay_1, "billing_period": "JUN-2026", "issue_date": "2026-06-01", "include_frequencies": ["MONTHLY"]},
    ).get_json()["data"]
    assert (
        c.post(
            "/api/erp/billing/invoices/generate",
            headers=ha,
            json={"preview_id": p_other["preview_id"], "preview_hash": p_other["preview_hash"], "idempotency_key": "idem-jun-s1"},
        ).status_code
        == 409
    )

    # Concurrent duplicate generation race -> strictly 1 succeeds, 1 conflicts
    p_race_1 = c.post(
        "/api/erp/billing/invoices/preview",
        headers=ha,
        json={"student_id": stu_2, "academic_year_id": ay_1, "billing_period": "JUL-2026", "issue_date": "2026-07-01", "include_frequencies": ["MONTHLY"]},
    ).get_json()["data"]
    p_race_2 = c.post(
        "/api/erp/billing/invoices/preview",
        headers=ha,
        json={"student_id": stu_2, "academic_year_id": ay_1, "billing_period": "JUL-2026", "issue_date": "2026-07-01", "include_frequencies": ["MONTHLY"]},
    ).get_json()["data"]
    app = step8_env["app"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda pd: app.test_client().post(
                    "/api/erp/billing/invoices/generate",
                    headers=ha,
                    json={"preview_id": pd["preview_id"], "preview_hash": pd["preview_hash"]},
                ).status_code,
                [p_race_1, p_race_2],
            )
        )
    assert sorted(results) == [201, 409]

    # Bulk preview & generation across remaining students in AUG-2026
    bp = c.post(
        "/api/erp/billing/invoices/bulk-preview",
        headers=ha,
        json={"academic_year_id": ay_1, "class_id": step8_env["cls_1"], "billing_period": "AUG-2026", "issue_date": "2026-08-01", "include_frequencies": ["MONTHLY"]},
    ).get_json()["data"]
    assert bp["candidate_count"] == 3
    bg = c.post("/api/erp/billing/invoices/bulk-generate", headers=ha, json={"preview_id": bp["preview_id"], "preview_hash": bp["preview_hash"]})
    assert bg.status_code == 201 and bg.get_json()["data"]["generated_count"] == 3


# 9. One-time fees, previous dues preserved across promotion & pre-payment vs paid VOID rules
def test_one_time_fee_promotion_previous_dues_and_void_rules(step8_env):
    c = step8_env["client"]
    ha = _h(step8_env["tokens"]["admin_a"])
    heads = _setup_school_billing_baseline(step8_env)
    ay_1 = step8_env["ay_1"]
    ay_2 = step8_env["ay_2"]
    stu_1 = step8_env["stu_1"]
    db = step8_env["app"].extensions["db"]

    p1 = c.post(
        "/api/erp/billing/invoices/preview",
        headers=ha,
        json={"student_id": stu_1, "academic_year_id": ay_1, "billing_period": "JUN-2026", "issue_date": "2026-06-01", "include_frequencies": ["MONTHLY", "ONE_TIME"]},
    ).get_json()["data"]
    inv1_id = c.post("/api/erp/billing/invoices/generate", headers=ha, json={"preview_id": p1["preview_id"], "preview_hash": p1["preview_hash"]}).get_json()["data"]["invoices"][0]["id"]

    # Close AY1, activate AY2, promote stu_1 to Grade 2 -> ONE_TIME skipped across years, previous_outstanding = 8000.00!
    enr_1 = c.get(f"/api/erp/enrollments?student_id={stu_1}&academic_year_id={ay_1}", headers=ha).get_json()["data"]["enrollments"][0]["id"]
    assert c.post(f"/api/erp/academics/sessions/{ay_1}/close", headers=ha).status_code == 200
    assert c.post(f"/api/erp/academics/sessions/{ay_2}/activate", headers=ha).status_code == 200
    prom_items = [{"source_enrollment_id": enr_1, "decision": "PROMOTE", "destination_section_id": step8_env["sec_2a"], "roll_no": "01"}]
    pp = c.post("/api/erp/students/promotion/preview", headers=ha, json={"destination_academic_year_id": ay_2, "items": prom_items}).get_json()["data"]
    assert c.post("/api/erp/students/promotion/execute", headers=ha, json={"preview_token": pp["preview_token"], "destination_academic_year_id": ay_2, "items": prom_items}).status_code == 200

    p2 = c.post(
        "/api/erp/billing/invoices/preview",
        headers=ha,
        json={"student_id": stu_1, "academic_year_id": ay_2, "billing_period": "JUN-2027", "issue_date": "2027-06-01", "include_frequencies": ["MONTHLY", "ONE_TIME"]},
    ).get_json()["data"]
    assert p2["candidates"][0]["previous_outstanding"] == "8000.00"
    assert p2["candidates"][0]["total_amount"] == "3500.00"
    assert all(it["fee_head_id"] != heads["ADM_REG"] for it in p2["candidates"][0]["items"])
    inv2 = c.post("/api/erp/billing/invoices/generate", headers=ha, json={"preview_id": p2["preview_id"], "preview_hash": p2["preview_hash"]}).get_json()["data"]["invoices"][0]
    assert inv2["previous_outstanding_snapshot"] == "8000.00"

    # Unpaid inv2 VOID reverses ledger entry cleanly without deleting prior INVOICE_CHARGE row
    assert c.post(f"/api/erp/billing/invoices/{inv2['id']}/void", headers=ha, json={"reason": "Incorrect session draft"}).status_code == 200
    stmt = c.get(f"/api/erp/billing/students/{stu_1}/statement", headers=ha).get_json()["data"]
    assert stmt["summary"]["total_outstanding"] == "8000.00"
    assert {e["entry_type"] for e in stmt["ledger"]} >= {"INVOICE_CHARGE", "REVERSAL"}

    # Partially paid inv1 cannot be voided directly (REQUIRES_STEP9_PAYMENT_REVERSAL)
    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE fee_invoices SET paid_amount = 500.00, status = 'PARTIAL' WHERE id = %s;", (inv1_id,))
    r_paid_void = c.post(f"/api/erp/billing/invoices/{inv1_id}/void", headers=ha, json={"reason": "Blocked"})
    assert r_paid_void.status_code == 409 and r_paid_void.get_json()["error"]["code"] == "REQUIRES_STEP9_PAYMENT_REVERSAL"


# 10. Late fees (FIXED, PERCENTAGE, PER_DAY), grace days, caps, duplicate prevention, non-compounding, PRORATE_BY_DAYS & NEXT_PERIOD
def test_late_fee_modes_caps_duplicates_non_compounding_and_proration(step8_env):
    c = step8_env["client"]
    ha = _h(step8_env["tokens"]["admin_a"])
    heads = _setup_school_billing_baseline(step8_env)
    ay_1 = step8_env["ay_1"]
    stu_1 = step8_env["stu_1"]
    db = step8_env["app"].extensions["db"]

    # Proration: enrolled 2026-06-16 (15/30 days)
    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE student_enrollments SET enrolled_date = '2026-06-16' WHERE student_id = %s AND academic_year_id = %s;", (stu_1, ay_1))

    assert c.put("/api/erp/billing/policy", headers=ha, json={"mid_session_policy": "NEXT_PERIOD"}).status_code == 200
    assert c.post(
        "/api/erp/billing/invoices/preview",
        headers=ha,
        json={"student_id": stu_1, "academic_year_id": ay_1, "billing_period": "JUN-2026", "issue_date": "2026-06-20", "due_date": "2026-06-22", "include_frequencies": ["MONTHLY"]},
    ).get_json()["data"]["candidate_count"] == 0

    assert c.put("/api/erp/billing/policy", headers=ha, json={"mid_session_policy": "PRORATE_BY_DAYS", "default_grace_days": 5}).status_code == 200
    p_pr = c.post(
        "/api/erp/billing/invoices/preview",
        headers=ha,
        json={"student_id": stu_1, "academic_year_id": ay_1, "billing_period": "JUN-2026", "issue_date": "2026-06-20", "due_date": "2026-06-22", "include_frequencies": ["MONTHLY"]},
    ).get_json()["data"]
    assert p_pr["candidates"][0]["total_amount"] == "1500.00"
    inv_id = c.post("/api/erp/billing/invoices/generate", headers=ha, json={"preview_id": p_pr["preview_id"], "preview_hash": p_pr["preview_hash"]}).get_json()["data"]["invoices"][0]["id"]

    r_fix = c.post("/api/erp/billing/late-fee-rules", headers=ha, json={"rule_code": "LF-F", "name": "Fixed 200", "calculation_type": "FIXED", "rate_value": "200.00", "grace_days": 5}).get_json()["data"]["late_fee_rule"]["id"]
    r_pct = c.post("/api/erp/billing/late-fee-rules", headers=ha, json={"rule_code": "LF-P", "name": "10% Cap 120", "calculation_type": "PERCENTAGE", "rate_value": "10.00", "grace_days": 5, "max_late_fee": "120.00"}).get_json()["data"]["late_fee_rule"]["id"]
    r_day = c.post("/api/erp/billing/late-fee-rules", headers=ha, json={"rule_code": "LF-D", "name": "PerDay 25 Cap 100", "fee_head_id": heads["TUITION"], "calculation_type": "PER_DAY", "rate_value": "25.00", "grace_days": 5, "max_late_fee": "100.00"}).get_json()["data"]["late_fee_rule"]["id"]

    # Grace period check (due 2026-06-22 + 5d -> effective 2026-06-28; 2026-06-27 is 400 NOT_OVERDUE_YET)
    r_grace = c.post(f"/api/erp/billing/invoices/{inv_id}/apply-late-fee", headers=ha, json={"rule_id": r_fix, "late_fee_head_id": heads["LATE_FIN"], "as_of_date": "2026-06-27"})
    assert r_grace.status_code == 400 and r_grace.get_json()["error"]["code"] == "NOT_OVERDUE_YET"

    lf1 = c.post(f"/api/erp/billing/invoices/{inv_id}/apply-late-fee", headers=ha, json={"rule_id": r_fix, "late_fee_head_id": heads["LATE_FIN"], "as_of_date": "2026-07-01"})
    assert lf1.status_code == 201 and lf1.get_json()["data"]["late_fee_invoice"]["total_amount"] == "200.00"
    fine_id = lf1.get_json()["data"]["late_fee_invoice"]["id"]

    # Duplicate FIXED rejected; non-compounding on fine_id rejected; source invoice total untouched
    assert c.post(f"/api/erp/billing/invoices/{inv_id}/apply-late-fee", headers=ha, json={"rule_id": r_fix, "late_fee_head_id": heads["LATE_FIN"], "as_of_date": "2026-07-05"}).status_code == 409
    assert c.post(f"/api/erp/billing/invoices/{fine_id}/apply-late-fee", headers=ha, json={"rule_id": r_fix, "late_fee_head_id": heads["LATE_FIN"], "as_of_date": "2026-07-10"}).get_json()["error"]["code"] == "LATE_FEE_COMPOUNDING_FORBIDDEN"
    assert c.get(f"/api/erp/billing/invoices/{inv_id}", headers=ha).get_json()["data"]["invoice"]["total_amount"] == "1500.00"

    # PERCENTAGE 10% of 1500 = 150 capped at 120.00; PER_DAY capped at 100.00 & same window rejected
    lf2 = c.post(f"/api/erp/billing/invoices/{inv_id}/apply-late-fee", headers=ha, json={"rule_id": r_pct, "late_fee_head_id": heads["LATE_FIN"], "as_of_date": "2026-07-02"})
    assert lf2.status_code == 201 and lf2.get_json()["data"]["late_fee_invoice"]["total_amount"] == "120.00"
    lf3 = c.post(f"/api/erp/billing/invoices/{inv_id}/apply-late-fee", headers=ha, json={"rule_id": r_day, "late_fee_head_id": heads["LATE_FIN"], "as_of_date": "2026-07-05"})
    assert lf3.status_code == 201 and lf3.get_json()["data"]["late_fee_invoice"]["total_amount"] == "100.00"
    assert c.post(f"/api/erp/billing/invoices/{inv_id}/apply-late-fee", headers=ha, json={"rule_id": r_day, "late_fee_head_id": heads["LATE_FIN"], "as_of_date": "2026-07-05"}).status_code == 409

    # Closed session rejects late-fee / concession / invoice creation
    assert c.post(f"/api/erp/academics/sessions/{ay_1}/close", headers=ha).status_code == 200
    assert c.post("/api/erp/billing/invoices/preview", headers=ha, json={"student_id": stu_1, "academic_year_id": ay_1, "billing_period": "JUL-2026", "issue_date": "2026-07-01"}).status_code == 409


# 11. Authorized invoice document-data retrieval & strict NO server-side PDF file generation
def test_invoice_document_data_authorization_precision_privacy_and_no_server_pdf(step8_env):
    c = step8_env["client"]
    ha = _h(step8_env["tokens"]["admin_a"])
    hb = _h(step8_env["tokens"]["admin_b"])
    hc = _h(step8_env["tokens"]["cashier_a"])
    ht = _h(step8_env["tokens"]["teacher_a"])
    hsa = _h(step8_env["tokens"]["super_admin"])
    heads = _setup_school_billing_baseline(step8_env)
    ay_1 = step8_env["ay_1"]
    stu_1 = step8_env["stu_1"]  # carries SecretPHI medical allergies, PEN=00123456789, APAAR=000987654321
    db = step8_env["app"].extensions["db"]

    c.post(
        "/api/erp/billing/concessions",
        headers=ha,
        json={
            "student_id": stu_1,
            "academic_year_id": ay_1,
            "fee_head_id": heads["TUITION"],
            "concession_category": "SPECIAL",
            "discount_type": "PERCENTAGE",
            "discount_value": "12.50",
            "approve_immediately": True,
            "reason": "Fee relief",
        },
    )
    p = c.post(
        "/api/erp/billing/invoices/preview",
        headers=ha,
        json={"student_id": stu_1, "academic_year_id": ay_1, "billing_period": "JUN-2026", "issue_date": "2026-06-01", "include_frequencies": ["MONTHLY"]},
    ).get_json()["data"]
    inv = c.post("/api/erp/billing/invoices/generate", headers=ha, json={"preview_id": p["preview_id"], "preview_hash": p["preview_hash"]}).get_json()["data"]["invoices"][0]
    inv_id = inv["id"]

    # Issuing an invoice MUST NOT populate pdf_file_id or create any server PDF file
    assert inv["pdf_file_id"] is None

    # Old server-side PDF rendering endpoints MUST be absent (404/405)
    assert c.post(f"/api/erp/billing/invoices/{inv_id}/pdf", headers=ha, json={}).status_code in (404, 405)
    assert c.get(f"/api/erp/billing/invoices/{inv_id}/pdf", headers=ha).status_code in (404, 405)

    # Both ADMIN and CASHIER can fetch authorized document-data JSON
    for actor_h in (ha, hc):
        r_doc = c.get(f"/api/erp/billing/invoices/{inv_id}/document-data", headers=actor_h)
        assert r_doc.status_code == 200, r_doc.get_json()
        doc = r_doc.get_json()["data"]

        assert doc["document_metadata"]["render_mode"] == "DESKTOP_CLIENT"
        assert "not inherently tamper-proof" in doc["document_metadata"]["presentation_copy_notice"]
        assert doc["school"]["school_name"] == "Step8 Academy Alpha"
        assert doc["school"]["address"]["city"] == "Pune"
        assert doc["student"]["student_name"] == "Aarav Joshi"
        assert doc["student"]["admission_no"] == "ADM-8-001"
        assert doc["student"]["student_code"].endswith("-S-0001")
        assert doc["student"]["class_name"] == "Grade 1"
        assert doc["student"]["section_name"] == "A"
        assert doc["academic_session"]["year_code"] == "2026-27"

        inv_blk = doc["invoice"]
        assert inv_blk["is_immutable_snapshot"] is True
        assert inv_blk["billing_period"] == "JUN-2026"
        assert isinstance(inv_blk["original_subtotal_amount"], str) and inv_blk["original_subtotal_amount"] == "3000.00"
        assert isinstance(inv_blk["total_discount_amount"], str) and inv_blk["total_discount_amount"] == "375.00"
        assert isinstance(inv_blk["final_total_amount"], str) and inv_blk["final_total_amount"] == "2625.00"
        assert len(inv_blk["approved_concessions"]) == 1
        assert doc["current_account_summary"]["is_live_balance"] is True
        assert doc["current_account_summary"]["total_account_outstanding"] == "2625.00"

        # Strictly exclude PHI & restricted gov IDs
        raw_text = str(doc)
        assert "SecretPHI" not in raw_text
        assert "00123456789" not in raw_text
        assert "000987654321" not in raw_text

    # Confirm ZERO PDF files created on server storage & zero INVOICE records inserted in files table
    assert list(step8_env["storage_dir"].rglob("*.pdf")) == []
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM files WHERE owner_entity_type = 'INVOICE';")
            assert cur.fetchone()[0] == 0

    # Cross-school & unauthorized roles blocked; disabled PDF_INVOICE feature blocks document-data with 403!
    assert c.get(f"/api/erp/billing/invoices/{inv_id}/document-data", headers=hb).status_code == 404
    assert c.get(f"/api/erp/billing/invoices/{inv_id}/document-data", headers=ht).status_code == 403
    assert c.get(f"/api/erp/billing/invoices/{inv_id}/document-data", headers=hsa).status_code == 403

    assert c.put(f"/api/erp/platform/schools/{step8_env['sch_a']}/features/PDF_INVOICE", headers=hsa, json={"is_enabled": False}).status_code == 200
    assert c.get(f"/api/erp/billing/invoices/{inv_id}/document-data", headers=ha).status_code == 403
    assert c.get(f"/api/erp/billing/invoices/{inv_id}/document-data", headers=hc).status_code == 403


# 12. All 7 billing reports, cashier restrictions, role denials, disabled BILLING module & attendance-only subscription
def test_billing_reports_and_rbac_entitlement_isolation_matrix(step8_env):
    c = step8_env["client"]
    ha = _h(step8_env["tokens"]["admin_a"])
    hb = _h(step8_env["tokens"]["admin_b"])
    hc = _h(step8_env["tokens"]["cashier_a"])
    ht = _h(step8_env["tokens"]["teacher_a"])
    hq = _h(step8_env["tokens"]["qr_staff_a"])
    hsa = _h(step8_env["tokens"]["super_admin"])
    heads = _setup_school_billing_baseline(step8_env)
    ay_1 = step8_env["ay_1"]
    stu_1 = step8_env["stu_1"]

    p = c.post(
        "/api/erp/billing/invoices/preview",
        headers=hc,
        json={"student_id": stu_1, "academic_year_id": ay_1, "billing_period": "JUN-2026", "issue_date": "2026-06-01", "include_frequencies": ["MONTHLY"]},
    ).get_json()["data"]
    inv_id = c.post("/api/erp/billing/invoices/generate", headers=hc, json={"preview_id": p["preview_id"], "preview_hash": p["preview_hash"]}).get_json()["data"]["invoices"][0]["id"]

    for rpt in (
        "student_demand",
        "class_outstanding",
        "fee_head_demand",
        "session_outstanding",
        "student_outstanding",
        "concession_summary",
        "invoice_status_summary",
    ):
        rr = c.get(f"/api/erp/billing/reports/{rpt}", headers=ha)
        assert rr.status_code == 200, (rpt, rr.get_json())
        data = rr.get_json()["data"]
        assert "Payments (Step 9)" in data["demand_vs_collection_note"]
        assert "SecretPHI" not in str(data) and "00123456789" not in str(data)

    assert c.get("/api/erp/billing/reports/session_outstanding", headers=ha).get_json()["data"]["rows"][0]["net_billed_demand"] == "3000.00"

    # Cashier allowed read-only & minimal statement, blocked from writes/bulk/void/late-fee/reports
    r_stmt = c.get(f"/api/erp/billing/students/{stu_1}/statement", headers=hc)
    assert r_stmt.status_code == 200 and "ledger" not in r_stmt.get_json()["data"]
    for resp in [
        c.post("/api/erp/billing/fee-heads", headers=hc, json={"head_code": "X", "name": "X", "category": "OTHER", "frequency": "MONTHLY"}),
        c.put("/api/erp/billing/policy", headers=hc, json={"mid_session_policy": "FULL_PERIOD"}),
        c.post("/api/erp/billing/fee-structures", headers=hc, json={}),
        c.post("/api/erp/billing/student-fee-assignments", headers=hc, json={}),
        c.post(f"/api/erp/billing/concessions/{uuid.uuid4()}/approve", headers=hc, json={}),
        c.post("/api/erp/billing/late-fee-rules", headers=hc, json={}),
        c.post(f"/api/erp/billing/invoices/{inv_id}/apply-late-fee", headers=hc, json={"rule_id": str(uuid.uuid4()), "late_fee_head_id": heads["LATE_FIN"]}),
        c.post(f"/api/erp/billing/invoices/{inv_id}/void", headers=hc, json={"reason": "No"}),
        c.post("/api/erp/billing/invoices/bulk-preview", headers=hc, json={}),
        c.post("/api/erp/billing/invoices/bulk-generate", headers=hc, json={}),
        c.get("/api/erp/billing/reports/session_outstanding", headers=hc),
    ]:
        assert resp.status_code == 403

    # TEACHER, QR_STAFF, SUPER_ADMIN denied
    assert c.get("/api/erp/billing/fee-heads", headers=ht).status_code == 403
    assert c.get("/api/erp/billing/fee-heads", headers=hq).status_code == 403
    assert c.get("/api/erp/billing/fee-heads", headers=hsa).status_code == 403

    # Cross-tenant isolation
    assert c.get(f"/api/erp/billing/invoices/{inv_id}", headers=hb).status_code == 404
    assert c.get(f"/api/erp/billing/invoices?school_id={step8_env['sch_a']}", headers=hb).status_code == 403

    # Disabled BILLING module denied (403 MODULE_DISABLED)
    assert c.put(f"/api/erp/platform/schools/{step8_env['sch_b']}/modules/BILLING", headers=hsa, json={"is_enabled": False}).status_code == 200
    r_dis = c.get("/api/erp/billing/fee-heads", headers=hb)
    assert r_dis.status_code == 403 and r_dis.get_json()["error"]["code"] == "MODULE_DISABLED"
    assert c.put(f"/api/erp/platform/schools/{step8_env['sch_b']}/modules/BILLING", headers=hsa, json={"is_enabled": True}).status_code == 200

    # Attendance-only subscription (suspend ERP subscription) denied (403)
    sub_b = c.get(f"/api/erp/platform/schools/{step8_env['sch_b']}/subscriptions?scope=ERP", headers=hsa).get_json()["data"]["subscriptions"][0]["id"]
    assert c.patch(f"/api/erp/platform/schools/{step8_env['sch_b']}/subscriptions/{sub_b}", headers=hsa, json={"status": "SUSPENDED"}).status_code == 200
    assert c.get("/api/erp/billing/fee-heads", headers=hb).status_code == 403
