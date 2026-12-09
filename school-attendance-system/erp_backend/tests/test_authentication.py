"""Authentication tests: legacy exchange (mock + HTTP stub), ERP JWTs, and cashier login (Step 4E-4F)."""

from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

import jwt
import pytest

from app import create_app
from app.auth.password_service import PasswordService
from app.auth.token_service import ERPTokenService
from app.legacy.identity_provider import LegacyAuthIntrospectionProvider, VerifiedLegacyIdentity
from app.utils.exceptions import UnauthorizedError


class MockLegacyIdentityProvider:
    """Explicit test-only mock legacy identity provider (NEVER used in production)."""

    def __init__(self, mapping: dict[str, VerifiedLegacyIdentity]) -> None:
        self._mapping = mapping

    def verify_legacy_token(self, legacy_token: str) -> VerifiedLegacyIdentity:
        if legacy_token not in self._mapping:
            raise UnauthorizedError("Mock legacy token invalid or expired.", error_code="INVALID_LEGACY_CREDENTIAL")
        return self._mapping[legacy_token]


@pytest.fixture()
def auth_seed(migrated_scratch_db_url):
    """Seed two isolated schools + active/inactive staff into the scratch ERP DB."""
    from app.database.pool import DatabaseManager

    db = DatabaseManager(dsn=migrated_scratch_db_url, minconn=1, maxconn=2, connect_timeout=5)
    sch_a = str(uuid.uuid4())
    sch_b = str(uuid.uuid4())
    sch_inactive = str(uuid.uuid4())

    staff_active = str(uuid.uuid4())
    staff_inactive = str(uuid.uuid4())
    staff_in_inactive_school = str(uuid.uuid4())
    staff_b = str(uuid.uuid4())

    code_a = f"AU-{uuid.uuid4().hex[:5].upper()}"
    code_b = f"BU-{uuid.uuid4().hex[:5].upper()}"
    code_inac = f"IN-{uuid.uuid4().hex[:5].upper()}"

    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
                VALUES
                    (%s, %s, 'Auth School A', 'ACTIVE', 'APPROVED', TRUE),
                    (%s, %s, 'Auth School B', 'ACTIVE', 'APPROVED', TRUE),
                    (%s, %s, 'Inactive School', 'INACTIVE', 'APPROVED', TRUE);

                INSERT INTO staff_registry (id, school_id, staff_code, source_table, full_name, role, status, is_test)
                VALUES
                    (%s, %s, %s, 'teachers', 'Active Teacher A', 'TEACHER', 'active', TRUE),
                    (%s, %s, %s, 'teachers', 'Inactive Teacher A', 'TEACHER', 'inactive', TRUE),
                    (%s, %s, %s, 'admin_users', 'Admin Inactive Sch', 'TEACHER_ADMIN', 'active', TRUE),
                    (%s, %s, %s, 'teachers', 'Active Teacher B', 'TEACHER', 'active', TRUE);
                """,
                (
                    sch_a, code_a, sch_b, code_b, sch_inactive, code_inac,
                    staff_active, sch_a, f"{code_a}-1001",
                    staff_inactive, sch_a, f"{code_a}-1002",
                    staff_in_inactive_school, sch_inactive, code_inac,
                    staff_b, sch_b, f"{code_b}-1001",
                ),
            )
    db.close_all()
    return {
        "sch_a": sch_a,
        "code_a": code_a,
        "sch_b": sch_b,
        "code_b": code_b,
        "sch_inactive": sch_inactive,
        "staff_active": staff_active,
        "staff_inactive": staff_inactive,
        "staff_in_inactive_school": staff_in_inactive_school,
        "staff_b": staff_b,
    }


def _make_auth_app(migrated_scratch_db_url: str, legacy_provider=None, extra_overrides=None):
    overrides = {
        "ERP_DATABASE_URL": migrated_scratch_db_url,
        "ERP_SECRET_KEY": "test-app-secret-key-minimum-64-bytes-long-for-hmac-safety-000123",
        "ERP_JWT_SECRET_KEY": "test-erp-jwt-secret-key-different-from-legacy-at-least-64-bytes-000456",
        "ERP_JWT_ISSUER": "indicpro-erp-backend",
        "ERP_JWT_AUDIENCE": "indicpro-erp-clients",
        "ERP_ACCESS_TOKEN_TTL_SECONDS": 900,
    }
    if extra_overrides:
        overrides.update(extra_overrides)
    return create_app(
        config_name="testing",
        config_overrides=overrides,
        load_dotenv_file=False,
        legacy_identity_provider=legacy_provider,
    )


def test_mock_provider_legacy_exchange_and_security_rejections(migrated_scratch_db_url, auth_seed):
    unknown_uid = str(uuid.uuid4())
    mock_provider = MockLegacyIdentityProvider(
        {
            "valid-legacy-tok": VerifiedLegacyIdentity(
                user_id=auth_seed["staff_active"],
                school_id=auth_seed["sch_a"],
                role="TEACHER",
                user_type="TEACHER",
                verification_source="mock_provider",
            ),
            "inactive-staff-tok": VerifiedLegacyIdentity(
                user_id=auth_seed["staff_inactive"],
                school_id=auth_seed["sch_a"],
                role="TEACHER",
                user_type="TEACHER",
                verification_source="mock_provider",
            ),
            "inactive-school-tok": VerifiedLegacyIdentity(
                user_id=auth_seed["staff_in_inactive_school"],
                school_id=auth_seed["sch_inactive"],
                role="TEACHER_ADMIN",
                user_type="ADMIN",
                verification_source="mock_provider",
            ),
            "cross-school-spoof-tok": VerifiedLegacyIdentity(
                user_id=auth_seed["staff_active"],
                school_id=auth_seed["sch_b"],  # mismatch vs staff_registry.school_id (sch_a)
                role="TEACHER",
                user_type="TEACHER",
                verification_source="mock_provider",
            ),
            "unknown-user-tok": VerifiedLegacyIdentity(
                user_id=unknown_uid,
                school_id=auth_seed["sch_a"],
                role="TEACHER",
                user_type="TEACHER",
                verification_source="mock_provider",
            ),
        }
    )

    app = _make_auth_app(migrated_scratch_db_url, legacy_provider=mock_provider)
    try:
        client = app.test_client()

        # 1. Valid exchange (mock provider) ignoring untrusted client-supplied role/school_id escalation fields
        resp = client.post(
            "/api/erp/auth/exchange",
            json={
                "legacy_token": "valid-legacy-tok",
                "school_id": auth_seed["sch_b"],
                "role": "SUPER_ADMIN",
            },
        )
        assert resp.status_code == 200
        data = resp.get_json()["data"]
        assert data["token_type"] == "Bearer"
        assert data["expires_in"] == 900
        assert data["identity"]["school_id"] == auth_seed["sch_a"]
        assert data["identity"]["role"] == "TEACHER"
        assert data["identity"]["identity_type"] == "LEGACY_STAFF"

        erp_token = data["access_token"]

        # 2. Valid ERP token works on GET /api/erp/auth/me
        me = client.get("/api/erp/auth/me", headers={"Authorization": f"Bearer {erp_token}"})
        assert me.status_code == 200
        assert me.get_json()["data"]["identity"]["user_id"] == auth_seed["staff_active"]

        # 3. Invalid / expired / inactive / spoofed / unknown tokens rejected
        assert client.post("/api/erp/auth/exchange", json={"legacy_token": "bad-tok"}).status_code == 401
        assert client.post("/api/erp/auth/exchange", json={"legacy_token": "inactive-staff-tok"}).status_code == 401
        assert client.post("/api/erp/auth/exchange", json={"legacy_token": "inactive-school-tok"}).status_code == 403
        assert client.post("/api/erp/auth/exchange", json={"legacy_token": "cross-school-spoof-tok"}).status_code == 403
        assert client.post("/api/erp/auth/exchange", json={"legacy_token": "unknown-user-tok"}).status_code == 401
    finally:
        app.extensions["db"].close_all()


def test_http_legacy_introspection_provider_and_fail_closed(migrated_scratch_db_url, auth_seed):
    # Fail-closed when unconfigured
    unconfigured_app = _make_auth_app(migrated_scratch_db_url, legacy_provider=None)
    try:
        res_unconf = unconfigured_app.test_client().post("/api/erp/auth/exchange", json={"legacy_token": "abc"})
        assert res_unconf.status_code == 503
        assert res_unconf.get_json()["error"]["code"] == "LEGACY_AUTH_NOT_CONFIGURED"
    finally:
        unconfigured_app.extensions["db"].close_all()

    # Local HTTP stub simulating legacy GET /api/auth/me
    legacy_secret = "legacy-attendance-signing-secret-different"
    now = datetime.now(timezone.utc)
    valid_legacy_jwt = jwt.encode(
        {
            "sub": auth_seed["staff_active"],
            "user_id": auth_seed["staff_active"],
            "role": "TEACHER",
            "user_type": "TEACHER",
            "school_id": auth_seed["sch_a"],
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(hours=1)).timestamp()),
        },
        legacy_secret,
        algorithm="HS256",
    )

    class StubLegacyHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            pass

        def do_GET(self):  # noqa: N802
            if self.path != "/api/auth/me":
                self.send_response(404)
                self.end_headers()
                return
            auth = self.headers.get("Authorization", "")
            tok = auth.split(" ", 1)[1] if auth.startswith("Bearer ") else ""
            try:
                claims = jwt.decode(tok, legacy_secret, algorithms=["HS256"])
                body = json.dumps(
                    {
                        "success": True,
                        "user": {
                            "id": claims["sub"],
                            "role": claims["role"],
                            "user_type": claims["user_type"],
                            "claims": claims,
                        },
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
            except jwt.InvalidTokenError:
                self.send_response(401)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"error":"invalid_or_expired_token"}')

    server = HTTPServer(("127.0.0.1", 0), StubLegacyHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()

    app = _make_auth_app(
        migrated_scratch_db_url,
        extra_overrides={"ERP_LEGACY_AUTH_INTROSPECT_URL": f"http://127.0.0.1:{port}/api/auth/me"},
    )
    try:
        client = app.test_client()
        ok = client.post("/api/erp/auth/exchange", headers={"Authorization": f"Bearer {valid_legacy_jwt}"})
        assert ok.status_code == 200
        assert ok.get_json()["data"]["identity"]["user_id"] == auth_seed["staff_active"]

        bad = client.post("/api/erp/auth/exchange", headers={"Authorization": "Bearer tampered.jwt.token"})
        assert bad.status_code == 401

        # Direct legacy token rejected against ERP-protected /api/erp/auth/me
        direct_legacy = client.get("/api/erp/auth/me", headers={"Authorization": f"Bearer {valid_legacy_jwt}"})
        assert direct_legacy.status_code == 401
    finally:
        app.extensions["db"].close_all()
        server.shutdown()
        server.server_close()


def test_erp_jwt_validation_edge_cases(migrated_scratch_db_url, auth_seed):
    app = _make_auth_app(migrated_scratch_db_url)
    try:
        client = app.test_client()
        cfg = app.extensions["erp_config"]
        now = datetime.now(timezone.utc)

        base_claims = {
            "iss": cfg.ERP_JWT_ISSUER,
            "aud": cfg.ERP_JWT_AUDIENCE,
            "jti": str(uuid.uuid4()),
            "sub": auth_seed["staff_active"],
            "school_id": auth_seed["sch_a"],
            "identity_type": "LEGACY_STAFF",
            "role": "TEACHER",
            "token_use": "erp_access",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=15)).timestamp()),
        }

        # Missing / malformed headers
        assert client.get("/api/erp/auth/me").status_code == 401
        assert client.get("/api/erp/auth/me", headers={"Authorization": "Basic abc"}).status_code == 401
        assert client.get("/api/erp/auth/me", headers={"Authorization": "Bearer not-a-jwt"}).status_code == 401

        # Expired token
        expired_tok = jwt.encode({**base_claims, "exp": int((now - timedelta(minutes=1)).timestamp())}, cfg.ERP_JWT_SECRET_KEY, algorithm="HS256")
        assert client.get("/api/erp/auth/me", headers={"Authorization": f"Bearer {expired_tok}"}).status_code == 401

        # Tampered / wrong secret signature
        wrong_sig = jwt.encode(base_claims, "completely-wrong-secret-key-1234567890", algorithm="HS256")
        assert client.get("/api/erp/auth/me", headers={"Authorization": f"Bearer {wrong_sig}"}).status_code == 401

        # Wrong issuer / wrong audience / wrong algorithm / unsigned / wrong token_use
        wrong_iss = jwt.encode({**base_claims, "iss": "other-issuer"}, cfg.ERP_JWT_SECRET_KEY, algorithm="HS256")
        wrong_aud = jwt.encode({**base_claims, "aud": "other-audience"}, cfg.ERP_JWT_SECRET_KEY, algorithm="HS256")
        wrong_alg = jwt.encode(base_claims, cfg.ERP_JWT_SECRET_KEY, algorithm="HS512")
        unsigned = jwt.encode(base_claims, "", algorithm="none")
        wrong_use = jwt.encode({**base_claims, "token_use": "refresh"}, cfg.ERP_JWT_SECRET_KEY, algorithm="HS256")

        for tok in (wrong_iss, wrong_aud, wrong_alg, unsigned, wrong_use):
            assert client.get("/api/erp/auth/me", headers={"Authorization": f"Bearer {tok}"}).status_code == 401
    finally:
        app.extensions["db"].close_all()


def test_cashier_provisioning_login_isolation_and_log_redaction(migrated_scratch_db_url, auth_seed, caplog):
    app = _make_auth_app(migrated_scratch_db_url)
    caplog.set_level(logging.INFO, logger="erp_backend")
    try:
        cashier_svc = app.extensions["cashier_service"]
        db = app.extensions["db"]
        client = app.test_client()

        raw_pw = "CashierStrongPass#2026"
        cashier_a = cashier_svc.create_cashier(
            school_id=auth_seed["sch_a"],
            full_name="Cashier Alpha",
            mobile="9811100001",
            password=raw_pw,
            email="cashier.a@example.local",
        )
        assert cashier_a.user_code == f"{auth_seed['code_a']}-C-001"
        assert cashier_a.username == cashier_a.user_code

        # Verify no plaintext password stored in erp_users
        with db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT password_hash FROM erp_users WHERE id = %s;", (cashier_a.id,))
                stored_hash = cur.fetchone()[0]
                assert stored_hash != raw_pw
                assert stored_hash.startswith("pbkdf2:sha256:600000$")
                assert PasswordService.verify_password(raw_pw, stored_hash) is True

        # Valid cashier login
        login_resp = client.post(
            "/api/erp/auth/cashier/login",
            json={"username": cashier_a.username, "password": raw_pw},
        )
        assert login_resp.status_code == 200
        ldata = login_resp.get_json()["data"]
        assert ldata["identity"]["identity_type"] == "ERP_CASHIER"
        assert ldata["identity"]["school_id"] == auth_seed["sch_a"]
        assert ldata["identity"]["role"] == "CASHIER"
        assert "password" not in json.dumps(ldata).lower()

        # Token works on /api/erp/auth/me
        me = client.get("/api/erp/auth/me", headers={"Authorization": f"Bearer {ldata['access_token']}"})
        assert me.status_code == 200
        assert me.get_json()["data"]["identity"]["user_code"] == cashier_a.user_code

        # Generic error on invalid password vs unknown user (prevent enumeration)
        bad_pw = client.post("/api/erp/auth/cashier/login", json={"username": cashier_a.username, "password": "WrongPassword!"})
        bad_usr = client.post("/api/erp/auth/cashier/login", json={"username": "NO-SUCH-USER-C-999", "password": "WrongPassword!"})
        assert bad_pw.status_code == 401 and bad_usr.status_code == 401
        assert bad_pw.get_json()["error"] == bad_usr.get_json()["error"]

        # Inactive cashier account blocked (both login and existing token re-validation on /me)
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE erp_users SET status = 'inactive' WHERE id = %s;", (cashier_a.id,))

        inactive_login = client.post("/api/erp/auth/cashier/login", json={"username": cashier_a.username, "password": raw_pw})
        assert inactive_login.status_code == 401
        assert inactive_login.get_json()["error"] == bad_usr.get_json()["error"]

        inactive_me = client.get("/api/erp/auth/me", headers={"Authorization": f"Bearer {ldata['access_token']}"})
        assert inactive_me.status_code == 401

        # Cross-school isolation: cashier from School B gets school_id=sch_b, never sch_a
        cashier_b = cashier_svc.create_cashier(
            school_id=auth_seed["sch_b"],
            full_name="Cashier Beta",
            mobile="9811100002",
            password=raw_pw,
        )
        assert cashier_b.user_code == f"{auth_seed['code_b']}-C-001"
        b_login = client.post("/api/erp/auth/cashier/login", json={"username": cashier_b.username, "password": raw_pw})
        assert b_login.status_code == 200
        assert b_login.get_json()["data"]["identity"]["school_id"] == auth_seed["sch_b"]

        # Ensure password & token secrets never appear in logs
        log_text = "\n".join(r.getMessage() for r in caplog.records)
        assert raw_pw not in log_text
        assert stored_hash not in log_text
    finally:
        app.extensions["db"].close_all()

