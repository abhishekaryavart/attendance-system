"""Step 5 authorization tests: Super Admin, RBAC, Attendance & ERP scopes, module/feature gates, cashiers, audit."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app import create_app
from app.legacy.identity_provider import VerifiedLegacyIdentity
from app.utils.exceptions import ForbiddenError, UnauthorizedError, ValidationError


class _Step5MockLegacyProvider:
    """Test-only mock provider supporting Super Admin and school-scoped staff tokens."""

    def __init__(self, mapping: dict[str, VerifiedLegacyIdentity]) -> None:
        self._mapping = mapping

    def verify_legacy_token(self, legacy_token: str) -> VerifiedLegacyIdentity:
        if legacy_token not in self._mapping:
            raise UnauthorizedError("Mock legacy token invalid.", error_code="INVALID_LEGACY_CREDENTIAL")
        return self._mapping[legacy_token]


@pytest.fixture()
def step5_env(migrated_scratch_db_url):
    from app.database.pool import DatabaseManager

    db = DatabaseManager(dsn=migrated_scratch_db_url, minconn=1, maxconn=2, connect_timeout=5)
    sch_a = str(uuid.uuid4())
    sch_b = str(uuid.uuid4())
    code_a = f"S5A-{uuid.uuid4().hex[:5].upper()}"
    code_b = f"S5B-{uuid.uuid4().hex[:5].upper()}"

    super_admin_id = str(uuid.uuid4())
    admin_a = str(uuid.uuid4())
    teacher_a = str(uuid.uuid4())
    admin_b = str(uuid.uuid4())

    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
                VALUES
                    (%s, %s, 'Step5 School A', 'ACTIVE', 'APPROVED', TRUE),
                    (%s, %s, 'Step5 School B', 'ACTIVE', 'APPROVED', TRUE);

                INSERT INTO staff_registry (id, school_id, staff_code, source_table, full_name, role, status, is_test)
                VALUES
                    (%s, %s, %s, 'admin_users', 'Admin A', 'TEACHER_ADMIN', 'active', TRUE),
                    (%s, %s, %s, 'teachers', 'Teacher A', 'TEACHER', 'active', TRUE),
                    (%s, %s, %s, 'admin_users', 'Admin B', 'TEACHER_ADMIN', 'active', TRUE);
                """,
                (
                    sch_a, code_a, sch_b, code_b,
                    admin_a, sch_a, code_a,
                    teacher_a, sch_a, f"{code_a}-1001",
                    admin_b, sch_b, code_b,
                ),
            )
    db.close_all()

    provider = _Step5MockLegacyProvider(
        {
            "adm-a-tok": VerifiedLegacyIdentity(admin_a, sch_a, "TEACHER_ADMIN", "ADMIN", "mock"),
            "tch-a-tok": VerifiedLegacyIdentity(teacher_a, sch_a, "TEACHER", "TEACHER", "mock"),
            "adm-b-tok": VerifiedLegacyIdentity(admin_b, sch_b, "TEACHER_ADMIN", "ADMIN", "mock"),
        }
    )

    app = create_app(
        config_name="testing",
        config_overrides={
            "ERP_DATABASE_URL": migrated_scratch_db_url,
            "ERP_SECRET_KEY": "step5-test-secret-key-at-least-64-bytes-long-for-hmac-safety-001",
            "ERP_JWT_SECRET_KEY": "step5-test-jwt-secret-key-at-least-64-bytes-long-for-hmac-safety-002",
        },
        load_dotenv_file=False,
        legacy_identity_provider=provider,
    )

    sa_uname = f"step5_sa_{uuid.uuid4().hex[:6]}"
    app.extensions["super_admin_service"].create_super_admin(
        username=sa_uname,
        display_name="Step 5 Super Admin",
        password="SuperAdminStrong#2026!",
    )

    client = app.test_client()

    def sa_login() -> str:
        r = client.post(
            "/api/erp/auth/super-admin/login",
            json={"username": sa_uname, "password": "SuperAdminStrong#2026!"},
        )
        assert r.status_code == 200, r.get_json()
        return r.get_json()["data"]["access_token"]

    def exchange(tok: str) -> str:
        r = client.post("/api/erp/auth/exchange", json={"legacy_token": tok})
        assert r.status_code == 200, r.get_json()
        return r.get_json()["data"]["access_token"]

    tokens = {
        "super_admin": sa_login(),
        "admin_a": exchange("adm-a-tok"),
        "teacher_a": exchange("tch-a-tok"),
        "admin_b": exchange("adm-b-tok"),
    }

    try:
        yield {
            "app": app,
            "client": client,
            "sch_a": sch_a,
            "code_a": code_a,
            "sch_b": sch_b,
            "code_b": code_b,
            "tokens": tokens,
        }
    finally:
        app.extensions["db"].close_all()


def _h(tok: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {tok}"}


def test_super_admin_platform_rbac_and_catalog(step5_env):
    client = step5_env["client"]
    toks = step5_env["tokens"]

    # School-scoped roles rejected on platform endpoints
    for role_tok in (toks["admin_a"], toks["teacher_a"]):
        assert client.get("/api/erp/platform/catalog", headers=_h(role_tok)).status_code == 403
        assert client.get("/api/erp/platform/audit-logs", headers=_h(role_tok)).status_code == 403

    # Super Admin allowed
    cat = client.get("/api/erp/platform/catalog", headers=_h(toks["super_admin"]))
    assert cat.status_code == 200
    mod_keys = {m["module_key"]: m for m in cat.get_json()["data"]["modules"]}
    feat_keys = {f["feature_key"]: f for f in cat.get_json()["data"]["features"]}

    assert "STAFF_ATTENDANCE" in mod_keys
    assert mod_keys["STAFF_ATTENDANCE"]["subscription_scope"] == "ATTENDANCE"
    assert mod_keys["STUDENT_ATTENDANCE"]["subscription_scope"] == "ERP"
    assert "QR_ATTENDANCE" not in mod_keys and "FACE_ATTENDANCE" not in mod_keys
    for fk in (
        "DYNAMIC_QR_ATTENDANCE",
        "FACE_RECOGNITION_ATTENDANCE",
        "ATTENDANCE_HISTORY",
        "ATTENDANCE_REPORTS",
        "ATTENDANCE_EXPORT",
        "ATTENDANCE_SETTINGS",
    ):
        assert feat_keys[fk]["module_key"] == "STAFF_ATTENDANCE"

    # Deprecated modules cannot be enabled directly
    dep_res = client.put(
        f"/api/erp/platform/schools/{step5_env['sch_a']}/modules/QR_ATTENDANCE",
        headers=_h(toks["super_admin"]),
        json={"is_enabled": True},
    )
    assert dep_res.status_code == 400


def test_independent_attendance_and_erp_subscription_access_policies(step5_env):
    client = step5_env["client"]
    app = step5_env["app"]
    toks = step5_env["tokens"]
    sch_a = step5_env["sch_a"]
    ent_svc = app.extensions["entitlement_service"]
    now = datetime.now(timezone.utc)

    def create_sub(scope: str, status: str, start_off_days: int, end_off_days: int, grace_policy: str = "READ_ONLY"):
        r = client.post(
            f"/api/erp/platform/schools/{sch_a}/subscriptions",
            headers=_h(toks["super_admin"]),
            json={
                "subscription_scope": scope,
                "plan_code": f"PLAN-{scope}",
                "plan_name": f"{scope} Plan",
                "status": status,
                "billing_cycle": "YEARLY",
                "amount": "1200.00",
                "starts_at": (now + timedelta(days=start_off_days)).isoformat(),
                "ends_at": (now + timedelta(days=end_off_days)).isoformat(),
                "grace_days": 7,
                "grace_policy": grace_policy,
            },
        )
        assert r.status_code == 201, r.get_json()
        return r.get_json()["data"]["subscription"]

    def patch_sub(sub_id: str, status: str, **extra):
        payload = {"status": status, **extra}
        r = client.patch(
            f"/api/erp/platform/schools/{sch_a}/subscriptions/{sub_id}",
            headers=_h(toks["super_admin"]),
            json=payload,
        )
        assert r.status_code == 200, r.get_json()
        return r.get_json()["data"]["subscription"]

    # 1. Missing subscriptions -> both domains blocked
    with pytest.raises(ForbiddenError, match="ATTENDANCE subscription"):
        ent_svc.assert_access(school_id=sch_a, module_key="STAFF_ATTENDANCE", feature_key="DYNAMIC_QR_ATTENDANCE")
    assert client.get("/api/erp/school/cashiers", headers=_h(toks["admin_a"])).status_code == 403

    # 2. Active Attendance + Active ERP -> both available
    att_sub = create_sub("ATTENDANCE", "ACTIVE", -5, 360)
    erp_sub = create_sub("ERP", "ACTIVE", -5, 360)

    # Duplicate live subscription in same scope rejected (409)
    dup_att = client.post(
        f"/api/erp/platform/schools/{sch_a}/subscriptions",
        headers=_h(toks["super_admin"]),
        json={
            "subscription_scope": "ATTENDANCE",
            "plan_code": "DUP",
            "plan_name": "Dup",
            "status": "TRIAL",
            "starts_at": now.isoformat(),
            "ends_at": (now + timedelta(days=30)).isoformat(),
        },
    )
    assert dup_att.status_code == 409

    ent_svc.assert_access(school_id=sch_a, module_key="STAFF_ATTENDANCE", feature_key="DYNAMIC_QR_ATTENDANCE")
    ent_svc.assert_access(school_id=sch_a, module_key="STUDENT_ATTENDANCE")
    assert client.get("/api/erp/school/cashiers", headers=_h(toks["admin_a"])).status_code == 200

    # Shared REPORTS module requires explicit domain_scope and never bypasses domain subscription
    with pytest.raises(ValidationError):
        ent_svc.assert_access(school_id=sch_a, module_key="REPORTS")
    ent_svc.assert_access(school_id=sch_a, module_key="REPORTS", domain_scope="ATTENDANCE")
    ent_svc.assert_access(school_id=sch_a, module_key="REPORTS", domain_scope="ERP")

    # Effective access distinguishes both domains
    eff_resp = client.get("/api/erp/school/effective-access", headers=_h(toks["admin_a"]))
    assert eff_resp.status_code == 200
    eff = eff_resp.get_json()["data"]
    assert eff["subscriptions"]["ATTENDANCE"]["is_valid"] is True
    assert eff["subscriptions"]["ERP"]["is_valid"] is True

    # 3. Active Attendance + Expired ERP -> Attendance available, ERP blocked
    patch_sub(erp_sub["id"], "EXPIRED")
    ent_svc.assert_access(school_id=sch_a, module_key="STAFF_ATTENDANCE", feature_key="DYNAMIC_QR_ATTENDANCE")
    ent_svc.assert_access(school_id=sch_a, module_key="REPORTS", domain_scope="ATTENDANCE")
    assert client.get("/api/erp/school/cashiers", headers=_h(toks["admin_a"])).status_code == 403
    with pytest.raises(ForbiddenError, match="ERP subscription"):
        ent_svc.assert_access(school_id=sch_a, module_key="STUDENT_ATTENDANCE")
    with pytest.raises(ForbiddenError, match="ERP subscription"):
        ent_svc.assert_access(school_id=sch_a, module_key="REPORTS", domain_scope="ERP")

    # 4. Active Attendance + Suspended ERP -> Attendance available, ERP blocked
    patch_sub(erp_sub["id"], "SUSPENDED")
    ent_svc.assert_access(school_id=sch_a, module_key="STAFF_ATTENDANCE")
    assert client.get("/api/erp/school/cashiers", headers=_h(toks["admin_a"])).status_code == 403

    # 5. Expired Attendance + Active ERP -> Attendance blocked, ERP available
    erp_sub2 = create_sub("ERP", "ACTIVE", -1, 360)
    patch_sub(att_sub["id"], "EXPIRED")
    with pytest.raises(ForbiddenError, match="ATTENDANCE subscription"):
        ent_svc.assert_access(school_id=sch_a, module_key="STAFF_ATTENDANCE")
    assert client.get("/api/erp/school/cashiers", headers=_h(toks["admin_a"])).status_code == 200
    ent_svc.assert_access(school_id=sch_a, module_key="STUDENT_ATTENDANCE")

    # 6. Suspended Attendance + Active ERP -> Attendance blocked, ERP available
    att_sub2 = create_sub("ATTENDANCE", "ACTIVE", -1, 360)
    patch_sub(att_sub2["id"], "SUSPENDED")
    with pytest.raises(ForbiddenError, match="ATTENDANCE subscription"):
        ent_svc.assert_access(school_id=sch_a, module_key="STAFF_ATTENDANCE")
    assert client.get("/api/erp/school/cashiers", headers=_h(toks["admin_a"])).status_code == 200

    # 7. Both subscriptions expired -> both domains blocked
    patch_sub(erp_sub2["id"], "EXPIRED")
    with pytest.raises(ForbiddenError):
        ent_svc.assert_access(school_id=sch_a, module_key="STAFF_ATTENDANCE")
    with pytest.raises(ForbiddenError):
        ent_svc.assert_access(school_id=sch_a, module_key="STUDENT_ATTENDANCE")
    assert client.get("/api/erp/school/cashiers", headers=_h(toks["admin_a"])).status_code == 403


def test_attendance_module_features_parent_restriction_and_school_isolation(step5_env):
    client = step5_env["client"]
    app = step5_env["app"]
    toks = step5_env["tokens"]
    sch_a = step5_env["sch_a"]
    sch_b = step5_env["sch_b"]
    ent_svc = app.extensions["entitlement_service"]
    now = datetime.now(timezone.utc)

    # Activate ATTENDANCE for both School A (QR-only) and School B (Face-only)
    for sid in (sch_a, sch_b):
        r = client.post(
            f"/api/erp/platform/schools/{sid}/subscriptions",
            headers=_h(toks["super_admin"]),
            json={
                "subscription_scope": "ATTENDANCE",
                "plan_code": "ATT-PRO",
                "plan_name": "Attendance Pro",
                "status": "ACTIVE",
                "starts_at": (now - timedelta(days=1)).isoformat(),
                "ends_at": (now + timedelta(days=365)).isoformat(),
            },
        )
        assert r.status_code == 201

    # School A: QR=TRUE, Face=FALSE (QR-only)
    client.put(f"/api/erp/platform/schools/{sch_a}/features/DYNAMIC_QR_ATTENDANCE", headers=_h(toks["super_admin"]), json={"is_enabled": True})
    client.put(f"/api/erp/platform/schools/{sch_a}/features/FACE_RECOGNITION_ATTENDANCE", headers=_h(toks["super_admin"]), json={"is_enabled": False})

    # School B: QR=FALSE, Face=TRUE (Face-only)
    client.put(f"/api/erp/platform/schools/{sch_b}/features/DYNAMIC_QR_ATTENDANCE", headers=_h(toks["super_admin"]), json={"is_enabled": False})
    client.put(f"/api/erp/platform/schools/{sch_b}/features/FACE_RECOGNITION_ATTENDANCE", headers=_h(toks["super_admin"]), json={"is_enabled": True})

    # Verify school-wise isolation of QR & Face entitlements
    ent_svc.assert_access(school_id=sch_a, module_key="STAFF_ATTENDANCE", feature_key="DYNAMIC_QR_ATTENDANCE")
    with pytest.raises(ForbiddenError, match="FACE_RECOGNITION_ATTENDANCE"):
        ent_svc.assert_access(school_id=sch_a, module_key="STAFF_ATTENDANCE", feature_key="FACE_RECOGNITION_ATTENDANCE")

    ent_svc.assert_access(school_id=sch_b, module_key="STAFF_ATTENDANCE", feature_key="FACE_RECOGNITION_ATTENDANCE")
    with pytest.raises(ForbiddenError, match="DYNAMIC_QR_ATTENDANCE"):
        ent_svc.assert_access(school_id=sch_b, module_key="STAFF_ATTENDANCE", feature_key="DYNAMIC_QR_ATTENDANCE")

    # Parent module restriction: Super Admin disables STAFF_ATTENDANCE (even though is_core=TRUE)
    dis_res = client.put(
        f"/api/erp/platform/schools/{sch_a}/modules/STAFF_ATTENDANCE",
        headers=_h(toks["super_admin"]),
        json={"is_enabled": False},
    )
    assert dis_res.status_code == 200
    with pytest.raises(ForbiddenError, match="disabled"):
        ent_svc.assert_access(school_id=sch_a, module_key="STAFF_ATTENDANCE", feature_key="DYNAMIC_QR_ATTENDANCE")

    eff_a = client.get("/api/erp/school/effective-access", headers=_h(toks["admin_a"])).get_json()["data"]
    assert eff_a["modules"]["STAFF_ATTENDANCE"]["effective_enabled"] is False
    assert eff_a["features"]["DYNAMIC_QR_ATTENDANCE"]["effective_enabled"] is False
    assert eff_a["features"]["DYNAMIC_QR_ATTENDANCE"]["blocked_reason"] == "PARENT_MODULE_DISABLED:STAFF_ATTENDANCE"
    # School B unaffected
    ent_svc.assert_access(school_id=sch_b, module_key="STAFF_ATTENDANCE", feature_key="FACE_RECOGNITION_ATTENDANCE")


def test_school_rbac_cashier_management_cross_tenant_and_audit_logs(step5_env):
    client = step5_env["client"]
    toks = step5_env["tokens"]
    sch_a = step5_env["sch_a"]
    sch_b = step5_env["sch_b"]
    now = datetime.now(timezone.utc)

    for sid in (sch_a, sch_b):
        r = client.post(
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
        assert r.status_code == 201

    # Teacher cannot manage cashiers or view admin audit logs
    assert client.get("/api/erp/school/cashiers", headers=_h(toks["teacher_a"])).status_code == 403
    assert client.post(
        "/api/erp/school/cashiers",
        headers=_h(toks["teacher_a"]),
        json={"full_name": "X", "mobile": "9000000000", "password": "StrongPassword#1"},
    ).status_code == 403
    assert client.get("/api/erp/school/audit-logs", headers=_h(toks["teacher_a"])).status_code == 403

    # TEACHER_ADMIN A creates cashier -> gets {code_a}-C-001
    c_resp = client.post(
        "/api/erp/school/cashiers",
        headers=_h(toks["admin_a"]),
        json={"full_name": "School A Cashier", "mobile": "9811199001", "password": "CashierPass#2026"},
    )
    assert c_resp.status_code == 201, c_resp.get_json()
    cashier_a = c_resp.get_json()["data"]["cashier"]
    assert cashier_a["user_code"] == f"{step5_env['code_a']}-C-001"
    assert "password" not in str(cashier_a).lower()

    # Cross-tenant spoofing rejected (403)
    cross_eff = client.get(f"/api/erp/school/effective-access?school_id={sch_b}", headers=_h(toks["admin_a"]))
    assert cross_eff.status_code == 403
    cross_cashier = client.post(
        "/api/erp/school/cashiers",
        headers=_h(toks["admin_a"]),
        json={"school_id": sch_b, "full_name": "Spoof", "mobile": "9811199002", "password": "CashierPass#2026"},
    )
    assert cross_cashier.status_code == 403

    # Admin B cannot modify Admin A's cashier (404 school-scoped)
    b_mod = client.patch(
        f"/api/erp/school/cashiers/{cashier_a['id']}/status",
        headers=_h(toks["admin_b"]),
        json={"status": "inactive"},
    )
    assert b_mod.status_code == 404

    # Cashier login works, cannot access TEACHER_ADMIN or platform endpoints
    c_login = client.post(
        "/api/erp/auth/cashier/login",
        json={"username": cashier_a["username"], "password": "CashierPass#2026"},
    )
    assert c_login.status_code == 200
    c_tok = c_login.get_json()["data"]["access_token"]
    assert client.get("/api/erp/school/cashiers", headers=_h(c_tok)).status_code == 403
    assert client.get("/api/erp/platform/catalog", headers=_h(c_tok)).status_code == 403
    assert client.get("/api/erp/school/effective-access", headers=_h(c_tok)).status_code == 200

    # Admin A deactivates cashier -> cashier /me fails closed (401)
    deact = client.patch(
        f"/api/erp/school/cashiers/{cashier_a['id']}/status",
        headers=_h(toks["admin_a"]),
        json={"status": "inactive"},
    )
    assert deact.status_code == 200
    assert client.get("/api/erp/auth/me", headers=_h(c_tok)).status_code == 401

    # Audit logs captured both cashier management and cross-tenant attempt
    audit_resp = client.get("/api/erp/school/audit-logs", headers=_h(toks["admin_a"]))
    assert audit_resp.status_code == 200
    actions = {log["action"] for log in audit_resp.get_json()["data"]["logs"]}
    assert "CASHIER_ACCOUNT_CREATED" in actions
    assert "CASHIER_STATUS_UPDATED" in actions
    assert "CROSS_TENANT_ACCESS_BLOCKED" in actions

