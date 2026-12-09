"""Step 5H Security Hardening Tests: RBAC, Grace Boundaries, Cashier Lifecycle, Rate Limits & Introspection."""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from flask import g

from app import create_app
from app.auth.decorators import require_entitlement, require_permissions
from app.auth.password_service import PasswordService
from app.auth.permissions import FUTURE_PERMISSION_NAMESPACES, ROLE_PERMISSIONS, authorize_permissions
from app.auth.rate_limiter import BoundedAuthRateLimiter, resolve_client_ip
from app.legacy.identity_provider import LegacyAuthIntrospectionProvider, VerifiedLegacyIdentity
from app.utils.exceptions import AppError, ForbiddenError, UnauthorizedError
from app.utils.responses import success_response


class _MockLegacyProvider:
    def __init__(self, mapping: dict[str, VerifiedLegacyIdentity]) -> None:
        self._mapping = mapping

    def verify_legacy_token(self, legacy_token: str) -> VerifiedLegacyIdentity:
        if legacy_token not in self._mapping:
            raise UnauthorizedError("Invalid legacy credential.", error_code="INVALID_LEGACY_CREDENTIAL")
        return self._mapping[legacy_token]


@pytest.fixture()
def step5h_env(migrated_scratch_db_url):
    from app.database.pool import DatabaseManager

    db = DatabaseManager(dsn=migrated_scratch_db_url, minconn=1, maxconn=2, connect_timeout=5)
    sch_a = str(uuid.uuid4())
    sch_b = str(uuid.uuid4())
    code_a = f"H5A-{uuid.uuid4().hex[:5].upper()}"
    code_b = f"H5B-{uuid.uuid4().hex[:5].upper()}"

    sa_id = str(uuid.uuid4())
    admin_a = str(uuid.uuid4())
    teacher_a = str(uuid.uuid4())
    admin_b = str(uuid.uuid4())
    acct_a = str(uuid.uuid4())

    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
                VALUES
                    (%s, %s, '5H School A', 'ACTIVE', 'APPROVED', TRUE),
                    (%s, %s, '5H School B', 'ACTIVE', 'APPROVED', TRUE);

                INSERT INTO staff_registry (id, school_id, staff_code, source_table, full_name, role, status, is_test)
                VALUES
                    (%s, %s, %s, 'admin_users', 'Admin A', 'TEACHER_ADMIN', 'active', TRUE),
                    (%s, %s, %s, 'teachers', 'Teacher A', 'TEACHER', 'active', TRUE),
                    (%s, %s, %s, 'admin_users', 'Admin B', 'TEACHER_ADMIN', 'active', TRUE);

                INSERT INTO erp_users (
                    id, school_id, user_code, username, full_name, mobile, email, password_hash, role, status
                ) VALUES (
                    %s, %s, %s, %s, 'Accountant A', '9800000001', NULL, %s, 'ACCOUNTANT', 'active'
                );
                """,
                (
                    sch_a, code_a, sch_b, code_b,
                    admin_a, sch_a, code_a,
                    teacher_a, sch_a, f"{code_a}-1001",
                    admin_b, sch_b, code_b,
                    acct_a, sch_a, f"{code_a}-ACC-1", f"{code_a}-ACC-1",
                    PasswordService.hash_password("AcctStrong#2026"),
                ),
            )
    db.close_all()

    provider = _MockLegacyProvider(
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
            "ERP_SECRET_KEY": "step5h-test-app-secret-key-at-least-64-bytes-long-for-hmac-safety-001",
            "ERP_JWT_SECRET_KEY": "step5h-test-jwt-secret-key-at-least-64-bytes-long-for-hmac-safety-002",
            "ERP_AUTH_RATE_LIMIT_IP_MAX": 50,
            "ERP_AUTH_RATE_LIMIT_ACCOUNT_MAX": 20,
        },
        load_dotenv_file=False,
        legacy_identity_provider=provider,
    )

    sa_uname = f"step5h_sa_{uuid.uuid4().hex[:6]}"
    app.extensions["super_admin_service"].create_super_admin(
        username=sa_uname,
        display_name="Step 5H Super Admin",
        password="SuperAdminStrong#2026!",
    )

    # Register test-only protected routes to verify READ_ONLY / BLOCK_BILLING / LOCKED grace enforcement via HTTP
    @app.route("/api/erp/_test/students", methods=["GET", "POST"])
    @require_permissions("school:access:read", scope="school")
    @require_entitlement("STUDENTS")
    def _test_students():
        return success_response(data={"ok": True}, status_code=200)

    @app.route("/api/erp/_test/billing", methods=["GET", "POST"])
    @require_permissions("school:access:read", scope="school")
    @require_entitlement("BILLING")
    def _test_billing():
        return success_response(data={"ok": True}, status_code=200)

    @app.route("/api/erp/_test/reports-att", methods=["GET"])
    @require_permissions("school:access:read", scope="school")
    @require_entitlement("REPORTS", domain_scope="ATTENDANCE")
    def _test_reports_att():
        return success_response(data={"ok": True}, status_code=200)

    client = app.test_client()

    sa_r = client.post(
        "/api/erp/auth/super-admin/login",
        json={"username": sa_uname, "password": "SuperAdminStrong#2026!"},
    )
    assert sa_r.status_code == 200, sa_r.get_json()

    def exch(tok: str) -> str:
        r = client.post("/api/erp/auth/exchange", json={"legacy_token": tok})
        assert r.status_code == 200, r.get_json()
        return r.get_json()["data"]["access_token"]

    acct_tok, _ = app.extensions["token_service"].issue_access_token(
        user_id=acct_a,
        school_id=sch_a,
        identity_type="ERP_CASHIER",
        role="ACCOUNTANT",
        token_version=1,
    )

    tokens = {
        "super_admin": sa_r.get_json()["data"]["access_token"],
        "admin_a": exch("adm-a-tok"),
        "teacher_a": exch("tch-a-tok"),
        "admin_b": exch("adm-b-tok"),
        "accountant_a": acct_tok,
    }

    try:
        yield {
            "app": app,
            "client": client,
            "sch_a": sch_a,
            "sch_b": sch_b,
            "code_a": code_a,
            "code_b": code_b,
            "tokens": tokens,
            "db_url": migrated_scratch_db_url,
        }
    finally:
        app.extensions["db"].close_all()


def _h(tok: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {tok}"}


def test_rbac_matrix_granular_permissions_and_default_deny(step5h_env):
    app = step5h_env["app"]
    client = step5h_env["client"]
    toks = step5h_env["tokens"]
    sch_a = step5h_env["sch_a"]

    assert "SUPER_ADMIN" in ROLE_PERMISSIONS
    assert "TEACHER_ADMIN" in ROLE_PERMISSIONS
    assert "academics:sessions:read" in ROLE_PERMISSIONS["TEACHER_ADMIN"]
    assert "students:read" in ROLE_PERMISSIONS["TEACHER_ADMIN"]
    assert "files:read" in ROLE_PERMISSIONS["TEACHER_ADMIN"]
    for ns in ("student_attendance", "exams", "admit_cards", "fees", "billing", "payments", "accounts", "transport", "library", "reports"):
        assert ns in FUTURE_PERMISSION_NAMESPACES and len(FUTURE_PERMISSION_NAMESPACES[ns]) >= 2

    # Unknown role & unknown permission fail closed
    class _FakeIdent:
        def __init__(self, role, itype, sid):
            self.role = role
            self.identity_type = itype
            self.school_id = sid

    with pytest.raises(ForbiddenError) as exc_role:
        authorize_permissions(_FakeIdent("HACKER_ADMIN", "ERP_CASHIER", sch_a), ["school:access:read"], scope="school")
    assert exc_role.value.error_code == "UNKNOWN_ROLE"

    with pytest.raises(ForbiddenError) as exc_perm:
        authorize_permissions(_FakeIdent("TEACHER_ADMIN", "LEGACY_STAFF", sch_a), ["nonexistent:perm"], scope="school")
    assert exc_perm.value.error_code == "UNKNOWN_PERMISSION"

    # Platform identity has NO automatic business-data access on school endpoints
    assert client.get("/api/erp/school/effective-access", headers=_h(toks["super_admin"])).status_code == 403
    assert client.get("/api/erp/school/cashiers", headers=_h(toks["super_admin"])).status_code == 403

    # Future ACCOUNTANT role can view effective access (with DB-verified identity) but is denied cashier/audit endpoints
    assert client.get("/api/erp/school/effective-access", headers=_h(toks["accountant_a"])).status_code == 200
    assert client.get("/api/erp/school/cashiers", headers=_h(toks["accountant_a"])).status_code == 403
    assert client.get("/api/erp/school/audit-logs", headers=_h(toks["accountant_a"])).status_code == 403

    # Client-forged escalation claims inside JWT (role="TEACHER_ADMIN") overridden by DB (role="TEACHER")
    forged_tok, _ = app.extensions["token_service"].issue_access_token(
        user_id=app.extensions["token_service"].verify_access_token(toks["teacher_a"]).sub,
        school_id=sch_a,
        identity_type="LEGACY_STAFF",
        role="TEACHER_ADMIN",
    )
    assert client.get("/api/erp/school/audit-logs", headers=_h(forged_tok)).status_code == 403


def test_subscription_boundaries_grace_policies_and_domain_routes(step5h_env):
    app = step5h_env["app"]
    client = step5h_env["client"]
    toks = step5h_env["tokens"]
    sch_a = step5h_env["sch_a"]
    ent_svc = app.extensions["entitlement_service"]
    base_now = datetime.now(timezone.utc)

    # Exact starts_at & ends_at & grace_ends_at boundaries evaluated deterministically
    future_start = base_now + timedelta(days=2)
    future_end = base_now + timedelta(days=10)
    r_fut = client.post(
        f"/api/erp/platform/schools/{sch_a}/subscriptions",
        headers=_h(toks["super_admin"]),
        json={
            "subscription_scope": "ATTENDANCE",
            "plan_code": "ATT-BOUND",
            "plan_name": "Boundary Test",
            "status": "ACTIVE",
            "starts_at": future_start.isoformat(),
            "ends_at": future_end.isoformat(),
            "grace_days": 3,
            "grace_policy": "READ_ONLY",
        },
    )
    assert r_fut.status_code == 201
    att_id = r_fut.get_json()["data"]["subscription"]["id"]
    att_grace_end = datetime.fromisoformat(r_fut.get_json()["data"]["subscription"]["grace_ends_at"])

    # 1s before start -> blocked; exact starts_at -> allowed; exact ends_at -> allowed; +1s -> GRACE
    with pytest.raises(ForbiddenError, match="NOT_STARTED"):
        ent_svc.assert_access(school_id=sch_a, module_key="STAFF_ATTENDANCE", now=future_start - timedelta(seconds=1))
    ent_svc.assert_access(school_id=sch_a, module_key="STAFF_ATTENDANCE", now=future_start)
    ent_svc.assert_access(school_id=sch_a, module_key="STAFF_ATTENDANCE", now=future_end)
    with pytest.raises(ForbiddenError, match="READ_ONLY"):
        ent_svc.assert_access(school_id=sch_a, module_key="STAFF_ATTENDANCE", http_method="POST", now=future_end + timedelta(seconds=1))
    with pytest.raises(ForbiddenError, match="EXPIRED"):
        ent_svc.assert_access(school_id=sch_a, module_key="STAFF_ATTENDANCE", now=att_grace_end + timedelta(seconds=1))

    # Cancel future sub and activate ATTENDANCE from now-5d; verify REPORTS under ATTENDANCE & ERP missing
    client.patch(
        f"/api/erp/platform/schools/{sch_a}/subscriptions/{att_id}",
        headers=_h(toks["super_admin"]),
        json={"status": "CANCELLED"},
    )
    assert client.post(
        f"/api/erp/platform/schools/{sch_a}/subscriptions",
        headers=_h(toks["super_admin"]),
        json={
            "subscription_scope": "ATTENDANCE",
            "plan_code": "ATT-LIVE",
            "plan_name": "Attendance Live",
            "status": "ACTIVE",
            "starts_at": (base_now - timedelta(days=5)).isoformat(),
            "ends_at": (base_now + timedelta(days=30)).isoformat(),
        },
    ).status_code == 201
    assert client.get("/api/erp/_test/reports-att", headers=_h(toks["admin_a"])).status_code == 200
    assert client.get("/api/erp/_test/students", headers=_h(toks["admin_a"])).status_code == 403  # No ERP sub

    # Create ERP sub in GRACE (READ_ONLY)
    r_erp = client.post(
        f"/api/erp/platform/schools/{sch_a}/subscriptions",
        headers=_h(toks["super_admin"]),
        json={
            "subscription_scope": "ERP",
            "plan_code": "ERP-G",
            "plan_name": "ERP Grace",
            "status": "GRACE",
            "starts_at": (base_now - timedelta(days=30)).isoformat(),
            "ends_at": (base_now - timedelta(days=1)).isoformat(),
            "grace_ends_at": (base_now + timedelta(days=5)).isoformat(),
            "grace_policy": "READ_ONLY",
        },
    )
    assert r_erp.status_code == 201
    erp_id = r_erp.get_json()["data"]["subscription"]["id"]

    # Enable BILLING module for school A (default_enabled is FALSE in seed)
    assert client.put(
        f"/api/erp/platform/schools/{sch_a}/modules/BILLING",
        headers=_h(toks["super_admin"]),
        json={"is_enabled": True},
    ).status_code == 200

    # READ_ONLY: GET 200, POST 403
    assert client.get("/api/erp/_test/students", headers=_h(toks["admin_a"])).status_code == 200
    assert client.post("/api/erp/_test/students", headers=_h(toks["admin_a"])).status_code == 403
    assert client.post("/api/erp/_test/billing", headers=_h(toks["admin_a"])).status_code == 403

    # BLOCK_BILLING: STUDENTS POST 200, BILLING GET 200, BILLING POST 403
    client.patch(
        f"/api/erp/platform/schools/{sch_a}/subscriptions/{erp_id}",
        headers=_h(toks["super_admin"]),
        json={"grace_policy": "BLOCK_BILLING"},
    )
    assert client.post("/api/erp/_test/students", headers=_h(toks["admin_a"])).status_code == 200
    assert client.get("/api/erp/_test/billing", headers=_h(toks["admin_a"])).status_code == 200
    assert client.post("/api/erp/_test/billing", headers=_h(toks["admin_a"])).status_code == 403

    # LOCKED: even GET 403, while ATTENDANCE scope still works!
    client.patch(
        f"/api/erp/platform/schools/{sch_a}/subscriptions/{erp_id}",
        headers=_h(toks["super_admin"]),
        json={"grace_policy": "LOCKED"},
    )
    assert client.get("/api/erp/_test/students", headers=_h(toks["admin_a"])).status_code == 403
    assert client.get("/api/erp/_test/reports-att", headers=_h(toks["admin_a"])).status_code == 200

    # Globally inactive deprecated module blocked
    with pytest.raises(ForbiddenError) as exc_dep:
        ent_svc.assert_access(school_id=sch_a, module_key="QR_ATTENDANCE")
    assert exc_dep.value.error_code == "MODULE_UNAVAILABLE"


def test_cashier_full_lifecycle_security_and_password_reset(step5h_env, caplog):
    client = step5h_env["client"]
    app = step5h_env["app"]
    toks = step5h_env["tokens"]
    sch_a = step5h_env["sch_a"]
    sch_b = step5h_env["sch_b"]
    caplog.set_level(logging.INFO, logger="erp_backend")
    now = datetime.now(timezone.utc)

    for sid in (sch_a, sch_b):
        client.post(
            f"/api/erp/platform/schools/{sid}/subscriptions",
            headers=_h(toks["super_admin"]),
            json={
                "subscription_scope": "ERP",
                "plan_code": "ERP-PRO",
                "plan_name": "ERP Pro",
                "status": "ACTIVE",
                "starts_at": (now - timedelta(days=1)).isoformat(),
                "ends_at": (now + timedelta(days=30)).isoformat(),
            },
        )

    pw1 = "InitialStrongPass#1"
    pw2 = "RotatedStrongPass#2"

    c1 = client.post(
        "/api/erp/school/cashiers",
        headers=_h(toks["admin_a"]),
        json={"full_name": "Cashier One", "mobile": "9911001100", "password": pw1, "email": "c1@schoola.test"},
    )
    assert c1.status_code == 201
    cashier = c1.get_json()["data"]["cashier"]
    cid = cashier["id"]

    # Duplicate mobile in same school rejected (409); same mobile in School B allowed
    dup_c = client.post(
        "/api/erp/school/cashiers",
        headers=_h(toks["admin_a"]),
        json={"full_name": "Cashier Dup", "mobile": "9911001100", "password": pw1},
    )
    assert dup_c.status_code == 409
    b_c = client.post(
        "/api/erp/school/cashiers",
        headers=_h(toks["admin_b"]),
        json={"full_name": "Cashier B", "mobile": "9911001100", "password": pw1},
    )
    assert b_c.status_code == 201

    # Retrieve single cashier (Admin A ok, Admin B -> 404)
    got = client.get(f"/api/erp/school/cashiers/{cid}", headers=_h(toks["admin_a"]))
    assert got.status_code == 200 and got.get_json()["data"]["cashier"]["username"] == cashier["username"]
    assert "password" not in json.dumps(got.get_json()).lower()
    assert client.get(f"/api/erp/school/cashiers/{cid}", headers=_h(toks["admin_b"])).status_code == 404

    # Profile update: allowed fields succeed; escalation fields (role/status/school_id) rejected (400)
    assert client.patch(
        f"/api/erp/school/cashiers/{cid}",
        headers=_h(toks["admin_a"]),
        json={"role": "TEACHER_ADMIN"},
    ).status_code == 400
    upd = client.patch(
        f"/api/erp/school/cashiers/{cid}",
        headers=_h(toks["admin_a"]),
        json={"full_name": "Cashier One Updated", "email": "c1.upd@schoola.test"},
    )
    assert upd.status_code == 200 and upd.get_json()["data"]["cashier"]["full_name"] == "Cashier One Updated"
    assert client.patch(
        f"/api/erp/school/cashiers/{cid}",
        headers=_h(toks["admin_b"]),
        json={"full_name": "Hijacked"},
    ).status_code == 404

    # Unauthorized password reset by TEACHER & cross-school Admin B rejected
    assert client.post(
        f"/api/erp/school/cashiers/{cid}/reset-password",
        headers=_h(toks["teacher_a"]),
        json={"new_password": pw2},
    ).status_code == 403
    assert client.post(
        f"/api/erp/school/cashiers/{cid}/reset-password",
        headers=_h(toks["admin_b"]),
        json={"new_password": pw2},
    ).status_code == 404

    # Pre-reset active login token -> must immediately become invalid once password is reset (token_version incremented)
    login_pre = client.post("/api/erp/auth/cashier/login", json={"username": cashier["username"], "password": pw1})
    assert login_pre.status_code == 200
    c_tok_pre = login_pre.get_json()["data"]["access_token"]

    # Authorized password reset -> old password fails (401), pre-reset JWT immediately fails (401), new password succeeds (200)
    rst = client.post(
        f"/api/erp/school/cashiers/{cid}/reset-password",
        headers=_h(toks["admin_a"]),
        json={"new_password": pw2},
    )
    assert rst.status_code == 200
    assert "password_hash" not in json.dumps(rst.get_json()).lower()
    pre_after_reset = client.get("/api/erp/auth/me", headers=_h(c_tok_pre))
    assert pre_after_reset.status_code == 401
    assert pre_after_reset.get_json()["error"]["code"] == "TOKEN_VERSION_MISMATCH"
    assert client.post("/api/erp/auth/cashier/login", json={"username": cashier["username"], "password": pw1}).status_code == 401
    login2 = client.post("/api/erp/auth/cashier/login", json={"username": cashier["username"], "password": pw2})
    assert login2.status_code == 200
    c_tok = login2.get_json()["data"]["access_token"]

    # Deactivate & Activate endpoints + token_version bump stays rejected even after reactivation
    assert client.post(f"/api/erp/school/cashiers/{cid}/deactivate", headers=_h(toks["admin_a"])).status_code == 200
    assert client.get("/api/erp/auth/me", headers=_h(c_tok)).status_code == 401
    assert client.post(f"/api/erp/school/cashiers/{cid}/activate", headers=_h(toks["admin_a"])).status_code == 200
    assert client.get("/api/erp/auth/me", headers=_h(c_tok)).status_code == 401
    assert client.post("/api/erp/auth/cashier/login", json={"username": cashier["username"], "password": pw2}).status_code == 200

    # Verify DB stores only PBKDF2 hash and logs contain zero plaintext/hashes
    with app.extensions["db"].connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT password_hash FROM erp_users WHERE id = %s;", (cid,))
            pw_hash = cur.fetchone()[0]
    assert pw_hash.startswith("pbkdf2:sha256:600000$")
    log_text = "\n".join(r.getMessage() for r in caplog.records)
    assert pw1 not in log_text and pw2 not in log_text and pw_hash not in log_text


def test_auth_rate_limiting_and_trusted_proxy_handling(migrated_scratch_db_url):
    # Direct unit test of bounded LRU memory cap
    limiter = BoundedAuthRateLimiter(window_seconds=60, ip_max_requests=5, account_max_requests=3, max_keys=24)
    for i in range(100):
        limiter.check_and_record(action="cashier_login", client_ip=f"192.0.2.{i}", now=100.0)
    assert limiter.tracked_bucket_count() <= 24

    # Trusted proxy resolution safety
    assert resolve_client_ip("10.0.0.5", "198.51.100.9, 10.0.0.1", trusted_proxy_hops=0) == "10.0.0.5"
    assert resolve_client_ip("127.0.0.1", "203.0.113.1, 198.51.100.9", trusted_proxy_hops=1) == "198.51.100.9"

    # Integration test via Flask app
    app = create_app(
        config_name="testing",
        config_overrides={
            "ERP_DATABASE_URL": migrated_scratch_db_url,
            "ERP_SECRET_KEY": "rate-limit-app-secret-key-minimum-64-bytes-long-for-hmac-safety-01",
            "ERP_JWT_SECRET_KEY": "rate-limit-jwt-secret-key-minimum-64-bytes-long-for-hmac-safety-02",
            "ERP_AUTH_RATE_LIMIT_WINDOW_SECONDS": 60,
            "ERP_AUTH_RATE_LIMIT_IP_MAX": 5,
            "ERP_AUTH_RATE_LIMIT_ACCOUNT_MAX": 3,
            "ERP_TRUST_PROXY_HOPS": 0,
        },
        load_dotenv_file=False,
    )
    try:
        client = app.test_client()
        # Spoofed X-Forwarded-For cannot bypass IP limit when ERP_TRUST_PROXY_HOPS=0
        for idx in range(5):
            r = client.post(
                "/api/erp/auth/cashier/login",
                headers={"X-Forwarded-For": f"203.0.113.{idx + 10}"},
                json={"username": f"NONEXISTENT-{idx}", "password": "BadPassword!1"},
            )
            assert r.status_code == 401
        r_429 = client.post(
            "/api/erp/auth/cashier/login",
            headers={"X-Forwarded-For": "203.0.113.99"},
            json={"username": "NONEXISTENT-99", "password": "BadPassword!1"},
        )
        assert r_429.status_code == 429
        assert r_429.get_json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
        assert "Retry-After" in r_429.headers

        # Separate rate limit bucket on /exchange also enforces 429
        for _ in range(5):
            r_ex = client.post("/api/erp/auth/exchange", json={"legacy_token": "tok"})
            assert r_ex.status_code == 503  # unconfigured legacy provider
        assert client.post("/api/erp/auth/exchange", json={"legacy_token": "tok"}).status_code == 429
    finally:
        app.extensions["db"].close_all()

    # Verify attacker on IP-A hitting account threshold does NOT lock out IP-B for same username
    app2 = create_app(
        config_name="testing",
        config_overrides={
            "ERP_DATABASE_URL": migrated_scratch_db_url,
            "ERP_SECRET_KEY": "rate-limit-proxy-app-secret-key-min-64-bytes-long-hmac-safety-001",
            "ERP_JWT_SECRET_KEY": "rate-limit-proxy-jwt-secret-key-min-64-bytes-long-hmac-safety-002",
            "ERP_AUTH_RATE_LIMIT_IP_MAX": 10,
            "ERP_AUTH_RATE_LIMIT_ACCOUNT_MAX": 2,
            "ERP_TRUST_PROXY_HOPS": 1,
        },
        load_dotenv_file=False,
    )
    try:
        c2 = app2.test_client()
        for _ in range(2):
            assert c2.post(
                "/api/erp/auth/cashier/login",
                headers={"X-Forwarded-For": "198.51.100.1"},
                json={"username": "TARGET-C-001", "password": "BadPassword!1"},
            ).status_code == 401
        assert c2.post(
            "/api/erp/auth/cashier/login",
            headers={"X-Forwarded-For": "198.51.100.1"},
            json={"username": "TARGET-C-001", "password": "BadPassword!1"},
        ).status_code == 429
        # Different client IP still gets normal auth check (401, NOT locked out)
        assert c2.post(
            "/api/erp/auth/cashier/login",
            headers={"X-Forwarded-For": "198.51.100.2"},
            json={"username": "TARGET-C-001", "password": "BadPassword!1"},
        ).status_code == 401
    finally:
        app2.extensions["db"].close_all()


def test_legacy_introspection_hardening_no_redirects_or_leakage(caplog):
    caplog.set_level(logging.INFO, logger="erp_backend")
    secret_legacy_tok = "super-sensitive-legacy-jwt-token-must-not-leak"

    class _HardeningHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            pass

        def do_GET(self):  # noqa: N802
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1:9/leak")
                self.end_headers()
            elif self.path == "/oversized":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"data":"' + (b"x" * 70000) + b'"}')
            elif self.path == "/badshape":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"success": True, "user": {"id": str(uuid.uuid4())}}).encode())
            elif self.path == "/slow":
                time.sleep(1.5)
                self.send_response(200)
                self.end_headers()

    server = HTTPServer(("127.0.0.1", 0), _HardeningHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        # Redirect blocked (fail closed 503)
        p_redir = LegacyAuthIntrospectionProvider(f"http://127.0.0.1:{port}/redirect", timeout_seconds=2)
        with pytest.raises(AppError) as e_redir:
            p_redir.verify_legacy_token(secret_legacy_tok)
        assert e_redir.value.status_code == 503 and e_redir.value.error_code == "LEGACY_AUTH_UNAVAILABLE"

        # Oversized payload rejected
        p_big = LegacyAuthIntrospectionProvider(f"http://127.0.0.1:{port}/oversized", timeout_seconds=2)
        with pytest.raises(AppError) as e_big:
            p_big.verify_legacy_token(secret_legacy_tok)
        assert e_big.value.status_code == 503 and e_big.value.error_code == "LEGACY_AUTH_INVALID_RESPONSE"

        # Malformed user fields rejected
        p_bad = LegacyAuthIntrospectionProvider(f"http://127.0.0.1:{port}/badshape", timeout_seconds=2)
        with pytest.raises(AppError) as e_bad:
            p_bad.verify_legacy_token(secret_legacy_tok)
        assert e_bad.value.status_code == 503 and e_bad.value.error_code == "LEGACY_AUTH_INVALID_RESPONSE"

        # Timeout bounded & fail closed
        p_slow = LegacyAuthIntrospectionProvider(f"http://127.0.0.1:{port}/slow", timeout_seconds=1)
        with pytest.raises(AppError) as e_slow:
            p_slow.verify_legacy_token(secret_legacy_tok)
        assert e_slow.value.status_code == 503

        # Reject invalid constructor URL
        with pytest.raises(ValueError):
            LegacyAuthIntrospectionProvider("ftp://invalid-scheme/me")

        assert secret_legacy_tok not in "\n".join(r.getMessage() for r in caplog.records)
    finally:
        server.shutdown()
        server.server_close()


def test_migration_012_repeated_seed_preserves_entitlements(migrated_scratch_db_url):
    from app.database.migrations import MigrationManager
    from app.database.pool import DatabaseManager
    from app.services.module_control_service import ModuleControlService

    db = DatabaseManager(dsn=migrated_scratch_db_url, minconn=1, maxconn=2, connect_timeout=5)
    try:
        sch_id = str(uuid.uuid4())
        actor_id = str(uuid.uuid4())
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test) VALUES (%s, %s, 'Seed Preserve', 'ACTIVE', 'APPROVED', TRUE);",
                    (sch_id, f"SPR-{uuid.uuid4().hex[:5].upper()}"),
                )

        mc = ModuleControlService(db)
        mc.set_school_module(school_id=sch_id, module_key="STAFF_ATTENDANCE", is_enabled=False, actor_id=actor_id)
        mc.set_school_feature(school_id=sch_id, feature_key="FACE_RECOGNITION_ATTENDANCE", is_enabled=False, actor_id=actor_id)

        # Re-run seed.sql -> must preserve existing custom overrides and all catalog rows
        MigrationManager(db).run_seed()

        with db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT sm.is_enabled FROM school_modules sm
                    JOIN modules m ON m.id = sm.module_id
                    WHERE sm.school_id = %s AND m.module_key = 'STAFF_ATTENDANCE';
                    """,
                    (sch_id,),
                )
                assert cur.fetchone()[0] is False
                cur.execute(
                    "SELECT is_enabled FROM school_features WHERE school_id = %s AND feature_key = 'FACE_RECOGNITION_ATTENDANCE';",
                    (sch_id,),
                )
                assert cur.fetchone()[0] is False
    finally:
        db.close_all()
