"""Step 5I Tests: Migration 013 Super Admin CLI/Auth, Legacy SA Escalation Removal, Token Versioning & Logout."""

from __future__ import annotations

import logging
import os
import uuid
from datetime import datetime, timedelta, timezone

import jwt
import pytest

from app import create_app
from app.database.migrations import MigrationManager
from app.database.pool import DatabaseManager
from app.legacy.identity_provider import VerifiedLegacyIdentity
from app.repositories.revoked_token_repository import RevokedTokenRepository
from app.utils.exceptions import UnauthorizedError
from scripts.create_super_admin import build_parser as create_sa_parser, run_interactive_create
from scripts.manage_super_admin import run_manage
from scripts.purge_revoked_tokens import run_purge
from tests.conftest import create_scratch_db, drop_scratch_db


class _MockLegacyProvider:
    def __init__(self, mapping: dict[str, VerifiedLegacyIdentity]) -> None:
        self._mapping = mapping

    def verify_legacy_token(self, legacy_token: str) -> VerifiedLegacyIdentity:
        if legacy_token not in self._mapping:
            raise UnauthorizedError("Invalid legacy credential.", error_code="INVALID_LEGACY_CREDENTIAL")
        return self._mapping[legacy_token]


@pytest.fixture()
def step5i_env(migrated_scratch_db_url):
    from app.database.pool import DatabaseManager

    db = DatabaseManager(dsn=migrated_scratch_db_url, minconn=1, maxconn=2, connect_timeout=5)
    sch_id = str(uuid.uuid4())
    admin_id = str(uuid.uuid4())
    teacher_id = str(uuid.uuid4())
    legacy_sa_id = str(uuid.uuid4())
    sch_code = f"S5I-{uuid.uuid4().hex[:5].upper()}"

    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
                VALUES (%s, %s, 'Step 5I School', 'ACTIVE', 'APPROVED', TRUE);

                INSERT INTO staff_registry (id, school_id, staff_code, source_table, full_name, role, status, is_test)
                VALUES
                    (%s, %s, %s, 'admin_users', '5I School Admin', 'TEACHER_ADMIN', 'active', TRUE),
                    (%s, %s, %s, 'teachers', '5I Teacher', 'TEACHER', 'active', TRUE);
                """,
                (sch_id, sch_code, admin_id, sch_id, sch_code, teacher_id, sch_id, f"{sch_code}-1001"),
            )
    db.close_all()

    provider = _MockLegacyProvider(
        {
            "legacy-sa-tok": VerifiedLegacyIdentity(legacy_sa_id, None, "SUPER_ADMIN", "ADMIN", "mock"),
            "legacy-null-school": VerifiedLegacyIdentity(admin_id, None, "TEACHER_ADMIN", "ADMIN", "mock"),
            "school-admin-tok": VerifiedLegacyIdentity(admin_id, sch_id, "TEACHER_ADMIN", "ADMIN", "mock"),
            "teacher-tok": VerifiedLegacyIdentity(teacher_id, sch_id, "TEACHER", "TEACHER", "mock"),
        }
    )

    app = create_app(
        config_name="testing",
        config_overrides={
            "ERP_DATABASE_URL": migrated_scratch_db_url,
            "ERP_SECRET_KEY": "step5i-test-app-secret-key-at-least-64-bytes-long-for-hmac-safety-001",
            "ERP_JWT_SECRET_KEY": "step5i-test-jwt-secret-key-at-least-64-bytes-long-for-hmac-safety-002",
            "ERP_AUTH_RATE_LIMIT_WINDOW_SECONDS": 60,
            "ERP_AUTH_RATE_LIMIT_IP_MAX": 30,
            "ERP_AUTH_RATE_LIMIT_ACCOUNT_MAX": 4,
        },
        load_dotenv_file=False,
        legacy_identity_provider=provider,
    )

    try:
        yield {
            "app": app,
            "client": app.test_client(),
            "db_url": migrated_scratch_db_url,
            "sch_id": sch_id,
            "sch_code": sch_code,
            "admin_id": admin_id,
            "teacher_id": teacher_id,
            "legacy_sa_id": legacy_sa_id,
        }
    finally:
        app.extensions["db"].close_all()


def _h(tok: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {tok}"}


def test_super_admin_cli_provisioning_management_and_last_admin_guard(base_test_db_url, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="erp_backend")
    db_name, scratch_url = create_scratch_db(base_test_db_url)
    db_init = DatabaseManager(dsn=scratch_url, minconn=1, maxconn=2, connect_timeout=5)
    try:
        MigrationManager(db_init).apply_all()
        db_init.close_all()

        monkeypatch.setenv("ERP_ENV", "testing")
        monkeypatch.setenv("ERP_DATABASE_URL", scratch_url)
        monkeypatch.setenv("ERP_SECRET_KEY", "cli-test-app-secret-key-at-least-64-bytes-long-for-hmac-safety-001")
        monkeypatch.setenv("ERP_JWT_SECRET_KEY", "cli-test-jwt-secret-key-at-least-64-bytes-long-for-hmac-safety-002")

        # CLI must never accept plaintext --password flag
        with pytest.raises(SystemExit):
            create_sa_parser().parse_args(["--username", "x", "--password", "Plain123!"])

        # Password mismatch rejected via getpass without creating user
        inputs = iter(["RootOperator", "Platform Root", "root@indicpro.test"])
        passwords_mismatch = iter(["StrongRootPass#123", "DifferentPass#123"])
        rc_mis, out_mis = run_interactive_create(
            [],
            input_fn=lambda _p: next(inputs),
            getpass_fn=lambda _p: next(passwords_mismatch),
        )
        assert rc_mis == 1 and "do not match" in out_mis["error"].lower()

        # Weak password rejected
        passwords_weak = iter(["weakpass", "weakpass"])
        rc_weak, out_weak = run_interactive_create(
            ["--username", "RootOperator", "--display-name", "Platform Root"],
            getpass_fn=lambda _p: next(passwords_weak),
        )
        assert rc_weak == 1 and "12 characters" in out_weak["error"]

        # Strong interactive creation succeeds; output contains NO password or password_hash
        sa_pw1 = "StrongPlatformRoot#2026!"
        passwords_ok = iter([sa_pw1, sa_pw1])
        rc_ok, out_ok = run_interactive_create(
            ["--username", "RootOperator", "--display-name", "Platform Root", "--email", "Root@IndicPro.Test"],
            getpass_fn=lambda _p: next(passwords_ok),
        )
        assert rc_ok == 0 and out_ok["success"] is True
        sa_data = out_ok["super_admin"]
        assert sa_data["username"] == "rootoperator"  # case-normalized
        assert sa_data["token_version"] == 1
        assert "password_hash" not in str(out_ok).lower() and sa_pw1 not in str(out_ok)

        # Case-insensitive duplicate username rejected
        passwords_dup = iter([sa_pw1, sa_pw1])
        rc_dup, out_dup = run_interactive_create(
            ["--username", "rootoperator", "--display-name", "Dup Root"],
            getpass_fn=lambda _p: next(passwords_dup),
        )
        assert rc_dup == 1 and out_dup["code"] == "DUPLICATE_SUPER_ADMIN"

        # Prevent deactivating/suspending the FINAL active platform Super Admin
        rc_last, out_last = run_manage(["deactivate", "--username", "rootoperator"])
        assert rc_last == 1 and out_last["code"] == "LAST_ACTIVE_SUPER_ADMIN"

        # Provision a second Super Admin -> first can now be deactivated, and never blocked when 2 exist
        sa2_pw = "SecondSuperAdmin#2026!"
        rc_2, _ = run_interactive_create(
            ["--username", "secoperator", "--display-name", "Second Admin"],
            getpass_fn=lambda _p: sa2_pw,
        )
        assert rc_2 == 0
        rc_deact, out_deact = run_manage(["deactivate", "--username", "rootoperator"])
        assert rc_deact == 0 and out_deact["super_admin"]["status"] == "inactive"
        assert out_deact["super_admin"]["token_version"] == 2

        # Reactivate rootoperator & reset password via getpass
        rc_act, out_act = run_manage(["activate", "--username", "rootoperator"])
        assert rc_act == 0 and out_act["super_admin"]["token_version"] == 3
        sa_pw2 = "RotatedPlatformRoot#2026!"
        pw_rst = iter([sa_pw2, sa_pw2])
        rc_rst, out_rst = run_manage(["reset-password", "--username", "rootoperator"], getpass_fn=lambda _p: next(pw_rst))
        assert rc_rst == 0 and out_rst["super_admin"]["token_version"] == 4

        rc_list, out_list = run_manage(["list"])
        assert rc_list == 0 and len(out_list["super_admins"]) == 2
        assert "password_hash" not in str(out_list).lower()

        log_txt = "\n".join(r.getMessage() for r in caplog.records)
        assert sa_pw1 not in log_txt and sa_pw2 not in log_txt
    finally:
        db_init.close_all()
        drop_scratch_db(base_test_db_url, db_name)


def test_independent_super_admin_login_token_version_and_legacy_escalation_blocked(step5i_env):
    app = step5i_env["app"]
    client = step5i_env["client"]
    sa_svc = app.extensions["super_admin_service"]
    sa_pw1 = "PlatformAuthStrong#2026!"
    sa_pw2 = "PlatformAuthRotated#2026!"

    created = sa_svc.create_super_admin(
        username="PlatformLead",
        display_name="Platform Lead",
        password=sa_pw1,
    )
    assert created["username"] == "platformlead"

    # 1. Legacy token exchange CANNOT grant PLATFORM_SUPER_ADMIN anymore (403 PLATFORM_LOGIN_REQUIRED)
    esc1 = client.post("/api/erp/auth/exchange", json={"legacy_token": "legacy-sa-tok"})
    assert esc1.status_code == 403
    assert esc1.get_json()["error"]["code"] == "PLATFORM_LOGIN_REQUIRED"

    esc2 = client.post("/api/erp/auth/exchange", json={"legacy_token": "legacy-null-school"})
    assert esc2.status_code == 403

    # 2. Old/manual Super Admin JWT missing token_version or pointing to unknown DB admin fails closed (401)
    cfg = app.extensions["erp_config"]
    now = datetime.now(timezone.utc)
    legacy_sa_jwt = jwt.encode(
        {
            "iss": cfg.ERP_JWT_ISSUER,
            "aud": cfg.ERP_JWT_AUDIENCE,
            "jti": str(uuid.uuid4()),
            "sub": created["id"],
            "school_id": None,
            "identity_type": "PLATFORM_SUPER_ADMIN",
            "role": "SUPER_ADMIN",
            "token_use": "erp_access",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=15)).timestamp()),
        },
        cfg.ERP_JWT_SECRET_KEY,
        algorithm="HS256",
    )
    assert client.get("/api/erp/platform/catalog", headers=_h(legacy_sa_jwt)).status_code == 401

    ghost_sa_jwt = jwt.encode(
        {
            "iss": cfg.ERP_JWT_ISSUER,
            "aud": cfg.ERP_JWT_AUDIENCE,
            "jti": str(uuid.uuid4()),
            "sub": str(uuid.uuid4()),
            "school_id": None,
            "identity_type": "PLATFORM_SUPER_ADMIN",
            "role": "SUPER_ADMIN",
            "token_use": "erp_access",
            "tv": 1,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=15)).timestamp()),
        },
        cfg.ERP_JWT_SECRET_KEY,
        algorithm="HS256",
    )
    assert client.get("/api/erp/platform/catalog", headers=_h(ghost_sa_jwt)).status_code == 401

    # 3. School users cannot authenticate on Super Admin login endpoint
    admin_on_sa = client.post(
        "/api/erp/auth/super-admin/login",
        json={"username": step5i_env["sch_code"], "password": sa_pw1},
    )
    assert admin_on_sa.status_code == 401
    assert admin_on_sa.get_json()["error"]["code"] == "INVALID_CREDENTIALS"

    # 4. Generic 401 on wrong password & unknown username
    bad_pw = client.post("/api/erp/auth/super-admin/login", json={"username": "platformlead", "password": "WrongPassword!99"})
    bad_user = client.post("/api/erp/auth/super-admin/login", json={"username": "no_such_admin", "password": "WrongPassword!99"})
    assert bad_pw.status_code == 401 and bad_user.status_code == 401
    assert bad_pw.get_json()["error"] == bad_user.get_json()["error"]

    # 5. Valid case-normalized Super Admin login -> 200, no school_id, token_version=1, /auth/me & /platform/catalog succeed
    login1 = client.post("/api/erp/auth/super-admin/login", json={"username": "PlatformLead", "password": sa_pw1})
    assert login1.status_code == 200
    d1 = login1.get_json()["data"]
    assert d1["identity"]["school_id"] is None
    assert d1["identity"]["identity_type"] == "PLATFORM_SUPER_ADMIN"
    assert d1["identity"]["token_version"] == 1
    tok1 = d1["access_token"]

    me1 = client.get("/api/erp/auth/me", headers=_h(tok1))
    assert me1.status_code == 200 and me1.get_json()["data"]["identity"]["user_code"] == "platformlead"
    assert client.get("/api/erp/platform/catalog", headers=_h(tok1)).status_code == 200

    # Platform Super Admin still cannot access school business endpoints
    assert client.get("/api/erp/school/effective-access", headers=_h(tok1)).status_code == 403

    # 6. Password reset atomically bumps token_version -> tok1 immediately rejected (401), tok2 works
    sa_svc.reset_password(username="platformlead", new_password=sa_pw2)
    r_stale = client.get("/api/erp/platform/catalog", headers=_h(tok1))
    assert r_stale.status_code == 401 and r_stale.get_json()["error"]["code"] == "TOKEN_VERSION_MISMATCH"
    assert client.post("/api/erp/auth/super-admin/login", json={"username": "platformlead", "password": sa_pw1}).status_code == 401
    login2 = client.post("/api/erp/auth/super-admin/login", json={"username": "platformlead", "password": sa_pw2})
    assert login2.status_code == 200 and login2.get_json()["data"]["identity"]["token_version"] == 2
    tok2 = login2.get_json()["data"]["access_token"]

    # 7. Deactivated secondary Super Admin cannot log in and existing JWT rejected immediately
    sa2 = sa_svc.create_super_admin(username="backup_sa", display_name="Backup SA", password=sa_pw1)
    tok_b = client.post("/api/erp/auth/super-admin/login", json={"username": "backup_sa", "password": sa_pw1}).get_json()["data"]["access_token"]
    sa_svc.set_status(username="backup_sa", status="inactive")
    assert client.get("/api/erp/auth/me", headers=_h(tok_b)).status_code == 401
    inact_login = client.post("/api/erp/auth/super-admin/login", json={"username": "backup_sa", "password": sa_pw1})
    assert inact_login.status_code == 401 and inact_login.get_json()["error"] == bad_user.get_json()["error"]

    # Verify audit logs captured escalation block, failures, and successes
    aud = client.get("/api/erp/platform/audit-logs?limit=50", headers=_h(tok2))
    assert aud.status_code == 200
    actions = {row["action"] for row in aud.get_json()["data"]["logs"]}
    assert "LEGACY_PLATFORM_ESCALATION_BLOCKED" in actions
    assert "PLATFORM_LOGIN_FAILED" in actions
    assert "PLATFORM_LOGIN_BLOCKED" in actions
    assert "PLATFORM_LOGIN_SUCCESS" in actions
    assert "PLATFORM_SUPER_ADMIN_PASSWORD_RESET" in actions

    # 8. Super Admin login rate limit (account max=4 per IP) returns 429 + Retry-After
    statuses = []
    for _ in range(5):
        r_rl = client.post(
            "/api/erp/auth/super-admin/login",
            json={"username": "brute_target_sa", "password": "BadPassword#99"},
        )
        statuses.append((r_rl.status_code, "Retry-After" in r_rl.headers))
    assert [s for s, _ in statuses[:4]] == [401, 401, 401, 401]
    assert statuses[4] == (429, True)


def test_individual_logout_logout_all_and_revoked_token_cleanup(step5i_env, monkeypatch):
    app = step5i_env["app"]
    client = step5i_env["client"]
    sa_svc = app.extensions["super_admin_service"]
    cashier_svc = app.extensions["cashier_service"]
    db = app.extensions["db"]

    sa_pw = "LogoutSuperAdmin#2026!"
    sa_svc.create_super_admin(username="logout_sa", display_name="Logout SA", password=sa_pw)
    c_pw = "LogoutCashier#2026!"
    cashier = cashier_svc.create_cashier(
        school_id=step5i_env["sch_id"],
        full_name="Logout Cashier",
        mobile="9911223344",
        password=c_pw,
    )

    # Issue TWO independent sessions for Super Admin, Cashier, and Legacy Teacher
    sa_t1 = client.post("/api/erp/auth/super-admin/login", json={"username": "logout_sa", "password": sa_pw}).get_json()["data"]["access_token"]
    sa_t2 = client.post("/api/erp/auth/super-admin/login", json={"username": "logout_sa", "password": sa_pw}).get_json()["data"]["access_token"]

    c_t1 = client.post("/api/erp/auth/cashier/login", json={"username": cashier.username, "password": c_pw}).get_json()["data"]["access_token"]
    c_t2 = client.post("/api/erp/auth/cashier/login", json={"username": cashier.username, "password": c_pw}).get_json()["data"]["access_token"]

    l_t1 = client.post("/api/erp/auth/exchange", json={"legacy_token": "teacher-tok"}).get_json()["data"]["access_token"]
    l_t2 = client.post("/api/erp/auth/exchange", json={"legacy_token": "teacher-tok"}).get_json()["data"]["access_token"]

    # Normal POST /logout revokes ONLY the presented token; session 2 stays valid across all 3 identity types
    for tok1, tok2 in ((sa_t1, sa_t2), (c_t1, c_t2), (l_t1, l_t2)):
        out = client.post("/api/erp/auth/logout", headers=_h(tok1))
        assert out.status_code == 200 and out.get_json()["data"]["scope"] == "CURRENT_SESSION_ONLY"
        # Presented token rejected cleanly everywhere (including repeated logout)
        r_me1 = client.get("/api/erp/auth/me", headers=_h(tok1))
        assert r_me1.status_code == 401 and r_me1.get_json()["error"]["code"] == "TOKEN_REVOKED"
        assert client.post("/api/erp/auth/logout", headers=_h(tok1)).status_code == 401
        # Independent session 2 STILL WORKS
        assert client.get("/api/erp/auth/me", headers=_h(tok2)).status_code == 200

    # Verify DB stores jti digests/UUIDs, NEVER full JWT strings
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT jti FROM erp_revoked_tokens;")
            stored_jtis = [r[0] for r in cur.fetchall()]
    assert len(stored_jtis) == 3
    for j in stored_jtis:
        assert "." not in j and len(j) == 36

    # logout-all works for Super Admin and Cashier via token_version; rejected cleanly for LEGACY_STAFF
    assert client.post("/api/erp/auth/logout-all", headers=_h(l_t2)).status_code == 400
    assert client.get("/api/erp/auth/me", headers=_h(l_t2)).status_code == 200  # legacy staff unaffected

    assert client.post("/api/erp/auth/logout-all", headers=_h(sa_t2)).status_code == 200
    assert client.get("/api/erp/auth/me", headers=_h(sa_t2)).status_code == 401

    assert client.post("/api/erp/auth/logout-all", headers=_h(c_t2)).status_code == 200
    assert client.get("/api/erp/auth/me", headers=_h(c_t2)).status_code == 401

    # Bounded expired token revocation cleanup preserves non-expired/clock-tolerance records and deletes stale ones
    monkeypatch.setenv("ERP_ENV", "testing")
    monkeypatch.setenv("ERP_DATABASE_URL", step5i_env["db_url"])
    monkeypatch.setenv("ERP_SECRET_KEY", "purge-test-app-secret-key-at-least-64-bytes-long-for-hmac-safety-01")
    monkeypatch.setenv("ERP_JWT_SECRET_KEY", "purge-test-jwt-secret-key-at-least-64-bytes-long-for-hmac-safety-02")

    now = datetime.now(timezone.utc)
    rev_repo = RevokedTokenRepository()
    with db.transaction() as conn:
        with conn.cursor() as cur:
            rev_repo.revoke_token(
                cur,
                jti=str(uuid.uuid4()),
                subject_id=step5i_env["teacher_id"],
                identity_type="LEGACY_STAFF",
                expires_at=now - timedelta(minutes=10),
                revoked_by=step5i_env["teacher_id"],
                reason="EXPIRED_TEST",
            )
            rev_repo.revoke_token(
                cur,
                jti=str(uuid.uuid4()),
                subject_id=step5i_env["teacher_id"],
                identity_type="LEGACY_STAFF",
                expires_at=now - timedelta(seconds=20),  # inside 60s clock tolerance -> kept
                revoked_by=step5i_env["teacher_id"],
                reason="WITHIN_LEEWAY",
            )

    purge_res = run_purge(batch_size=500, clock_tolerance_seconds=60)
    assert purge_res["deleted"] == 1
    assert purge_res["remaining"] == 4  # 3 recent logout JTIs + 1 within 60s clock tolerance

