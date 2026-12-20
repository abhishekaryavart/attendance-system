"""Step 14.4G.4 offline verification: centralized ERP URL config, tunnel error recovery, Reconnect ERP & launcher."""

from __future__ import annotations

import os
import sys
from unittest.mock import patch

import pytest
import requests

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from desktop_app.config import DesktopConfig  # noqa: E402
from desktop_app.erp_cache import ERPCentralCache  # noqa: E402
from desktop_app.erp_client import erp_client  # noqa: E402
from desktop_app.main import app as desktop_app  # noqa: E402

SCHOOL_A = "11111111-1111-4111-8111-111111111111"
USER_ADMIN = "22222222-2222-4222-8222-222222222221"
USER_CASHIER = "22222222-2222-4222-8222-222222222222"


class _FakeResp:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload
        self.headers = {"Content-Type": "application/json"}

    def json(self):
        return self._payload


def _ok(data: dict, status_code: int = 200) -> _FakeResp:
    return _FakeResp(status_code, {"success": True, "data": data, "message": "OK"})


def _make_access() -> dict:
    return {
        "school_id": SCHOOL_A,
        "subscriptions": {"ATTENDANCE": {"is_valid": True}, "ERP": {"is_valid": True, "effective_status": "ACTIVE"}},
        "modules": {
            "SCHOOL": {"effective_enabled": True, "subscription_scope": "SHARED", "domain_availability": {"ERP": True}},
            "STUDENTS": {"effective_enabled": True, "subscription_scope": "ERP"},
            "BILLING": {"effective_enabled": True, "subscription_scope": "ERP"},
            "PAYMENTS": {"effective_enabled": True, "subscription_scope": "ERP"},
        },
    }


@pytest.fixture(autouse=True)
def _clean_env_and_cache(monkeypatch):
    monkeypatch.delenv("INDICPRO_ERP_API_URL", raising=False)
    monkeypatch.delenv("ERP_API_BASE_URL", raising=False)
    monkeypatch.delenv("INDICPRO_DESKTOP_ENV", raising=False)
    monkeypatch.delenv("ERP_ENV", raising=False)
    monkeypatch.delenv("INDICPRO_REQUIRE_HTTPS", raising=False)
    monkeypatch.setattr(DesktopConfig, "ERP_PRELOAD_STAGE1_DELAY_SECONDS", 0.0)
    monkeypatch.setattr(DesktopConfig, "ERP_PRELOAD_STAGE2_DELAY_SECONDS", 0.0)
    ERPCentralCache.clear_scope()
    yield
    ERPCentralCache.clear_scope()


# ---------------------------------------------------------------------------
# 1. Centralized ERP URL Resolution & No Public :5001 Silent Fallback
# ---------------------------------------------------------------------------

def test_erp_url_defaults_to_staging_tunnel_and_never_falls_back_to_public_5001(monkeypatch):
    assert DesktopConfig.ERP_API_BASE_URL == "http://127.0.0.1:15001"
    assert "118.139.164.30:5001" not in DesktopConfig.DEFAULT_STAGING_ERP_API_URL
    assert DesktopConfig.get_erp_api_url() == "http://127.0.0.1:15001"

    monkeypatch.setenv("INDICPRO_DESKTOP_ENV", "staging")
    assert DesktopConfig.get_erp_api_url() == "http://127.0.0.1:15001"

    monkeypatch.setenv("ERP_API_BASE_URL", "http://127.0.0.1:25001/")
    assert DesktopConfig.get_erp_api_url() == "http://127.0.0.1:25001"

    monkeypatch.setenv("INDICPRO_ERP_API_URL", "http://localhost:15002")
    assert DesktopConfig.get_erp_api_url() == "http://localhost:15002"


def test_erp_url_production_fails_closed_without_explicit_https(monkeypatch):
    monkeypatch.setenv("INDICPRO_DESKTOP_ENV", "production")

    # No explicit ERP URL in unfrozen production -> fail closed with ERP_URL_NOT_CONFIGURED
    url, err = erp_client.resolve_erp_base_url()
    assert url is None
    assert err is not None
    assert err["error"]["code"] == "ERP_URL_NOT_CONFIGURED"

    # Non-HTTPS URL in production -> fail closed with HTTPS_REQUIRED_IN_PRODUCTION
    monkeypatch.setenv("INDICPRO_ERP_API_URL", "http://118.139.164.30:5001")
    url, err = erp_client.resolve_erp_base_url()
    assert url is None
    assert err is not None
    assert err["error"]["code"] == "HTTPS_REQUIRED_IN_PRODUCTION"

    # Explicit HTTPS URL in production -> accepted
    monkeypatch.setenv("INDICPRO_ERP_API_URL", "https://erp.indicpro.com")
    url, err = erp_client.resolve_erp_base_url()
    assert err is None
    assert url == "https://erp.indicpro.com"

    # Frozen production release EXE defaults both ERP & Legacy URLs to https://erp.indicpro.com & blocks cleartext
    monkeypatch.delenv("INDICPRO_ERP_API_URL", raising=False)
    monkeypatch.delenv("INDICPRO_DESKTOP_ENV", raising=False)
    import sys as _sys
    monkeypatch.setattr(_sys, "frozen", True, raising=False)
    assert DesktopConfig.get_desktop_env() == "production"
    assert DesktopConfig.is_https_required() is True
    assert DesktopConfig.get_erp_api_url() == "https://erp.indicpro.com"
    assert DesktopConfig.get_legacy_api_url() == "https://erp.indicpro.com"
    monkeypatch.setenv("INDICPRO_API_URL", "http://118.139.164.30:5000")
    leg_url, leg_err = erp_client.resolve_legacy_base_url()
    assert leg_url is None and leg_err is not None and leg_err["error"]["code"] == "HTTPS_REQUIRED_IN_PRODUCTION"


# ---------------------------------------------------------------------------
# 2. Friendly Tunnel Connection Refused (WinError 10061) & Reconnect Recovery
# ---------------------------------------------------------------------------

def test_winerror_10061_formats_clear_tunnel_message_without_raw_socket_trace(monkeypatch):
    monkeypatch.setenv("INDICPRO_DESKTOP_ENV", "staging")
    exc = requests.ConnectionError(
        "HTTPConnectionPool(host='127.0.0.1', port=15001): Max retries exceeded with url: /api/erp/ready "
        "(Caused by NewConnectionError('[WinError 10061] No connection could be made because the target machine actively refused it'))"
    )
    with desktop_app.test_request_context("/"):
        with patch("desktop_app.erp_client.requests.Session.request", side_effect=exc):
            res = erp_client.exchange_legacy_token(
                legacy_token="leg-tok-1",
                expected_role="TEACHER_ADMIN",
                expected_school_id=SCHOOL_A,
            )
    assert res["ok"] is False
    assert res["status_code"] == 503
    assert res["error"]["code"] == "ERP_BACKEND_UNAVAILABLE"
    assert "127.0.0.1:15001" in res["error"]["message"]
    assert "Reconnect ERP" in res["error"]["message"]
    assert "WinError 10061" not in res["error"]["message"]
    assert res["error"].get("recovery_hint")


def test_reconnect_route_enforces_auth_and_csrf_and_recovers_without_logout():
    client = desktop_app.test_client()

    # Unauthenticated -> 401
    unauth = client.post("/api/desktop/erp/reconnect")
    assert unauth.status_code == 401

    # Seed an active legacy attendance session whose ERP connection failed on login
    with client.session_transaction() as sess:
        sess["admin_jwt"] = "legacy-jwt-active"
        sess["role"] = "TEACHER_ADMIN"
        sess["school_id"] = SCHOOL_A
        sess["admin_user"] = {"id": USER_ADMIN, "username": "adm", "full_name": "Admin", "role": "TEACHER_ADMIN"}
        sess["erp_state"] = "UNAVAILABLE"
        sess["erp_last_error"] = {"code": "ERP_BACKEND_UNAVAILABLE", "message": "Tunnel down"}
        sess["_desktop_csrf_token"] = "csrf-tok-1"

    # Missing CSRF header -> 403
    no_csrf = client.post("/api/desktop/erp/reconnect")
    assert no_csrf.status_code == 403

    # Step 2a: Reconnect while tunnel still offline -> 503, legacy attendance session stays intact
    refused = requests.ConnectionError("ConnectionRefusedError: [WinError 10061] actively refused")
    with patch("desktop_app.erp_client.requests.Session.request", side_effect=refused):
        still_down = client.post("/api/desktop/erp/reconnect", headers={"X-CSRF-Token": "csrf-tok-1"})
    assert still_down.status_code == 503
    down_body = still_down.get_json()
    assert down_body["success"] is False
    assert down_body["error"]["code"] == "ERP_BACKEND_UNAVAILABLE"
    with client.session_transaction() as sess:
        assert sess.get("admin_jwt") == "legacy-jwt-active"

    # Step 2b: Tunnel comes up -> Reconnect restores ERP session + effective access without restarting desktop
    def _mock_request(self_sess, method, url, **kwargs):
        if url.endswith("/api/erp/ready"):
            return _ok({"status": "ready", "applied_migrations": 19, "active_id_entity_types": 10})
        if url.endswith("/api/erp/auth/exchange"):
            return _ok(
                {
                    "access_token": "fresh-erp-jwt",
                    "expires_in": 900,
                    "identity": {
                        "identity_type": "LEGACY_STAFF",
                        "session_channel": "STANDARD",
                        "user_id": USER_ADMIN,
                        "role": "TEACHER_ADMIN",
                        "school_id": SCHOOL_A,
                        "full_name": "School Admin",
                        "user_code": "TA-01",
                    },
                }
            )
        if url.endswith("/api/erp/school/effective-access"):
            return _ok(_make_access())
        if "/api/erp/" in url:
            return _ok({"items": []})
        raise AssertionError(f"Unexpected URL: {url}")

    with patch("desktop_app.erp_client.requests.Session.request", _mock_request):
        reconn = client.post("/api/desktop/erp/reconnect", headers={"X-CSRF-Token": "csrf-tok-1"})

    assert reconn.status_code == 200
    body = reconn.get_json()
    assert body["success"] is True
    assert body["data"]["erp_state"] == "READY"
    assert body["data"]["erp_subscription_valid"] is True
    with client.session_transaction() as sess:
        assert sess.get("admin_jwt") == "legacy-jwt-active"
        assert sess.get("erp_jwt") == "fresh-erp-jwt"
        assert sess.get("erp_state") == "READY"
        assert "erp_last_error" not in sess


def test_reconnect_cashier_with_expired_token_fails_closed():
    client = desktop_app.test_client()
    with client.session_transaction() as sess:
        sess["role"] = "CASHIER"
        sess["school_id"] = SCHOOL_A
        sess["auth_source"] = "ERP_CASHIER"
        sess["erp_jwt"] = "expired-cashier-jwt"
        sess["erp_exp"] = 100.0  # long expired
        sess["_desktop_csrf_token"] = "csrf-cashier"

    with patch(
        "desktop_app.erp_client.requests.Session.request",
        return_value=_ok({"status": "ready", "applied_migrations": 19}),
    ):
        res = client.post("/api/desktop/erp/reconnect", headers={"X-CSRF-Token": "csrf-cashier"})
    assert res.status_code == 401
    assert res.get_json()["error"]["code"] == "CASHIER_REAUTH_REQUIRED"


# ---------------------------------------------------------------------------
# 3. Dashboard Error Banner UI & Staging Launcher Verification
# ---------------------------------------------------------------------------

def test_dashboard_error_banner_renders_reconnect_button_and_request_id():
    client = desktop_app.test_client()
    with client.session_transaction() as sess:
        sess["admin_jwt"] = "legacy-jwt-active"
        sess["role"] = "TEACHER_ADMIN"
        sess["school_id"] = SCHOOL_A
        sess["erp_jwt"] = "erp-jwt-1"
        sess["erp_exp"] = 9999999999.0
        sess["erp_state"] = "READY"
        sess["erp_identity"] = {"user_id": USER_ADMIN, "role": "TEACHER_ADMIN", "school_id": SCHOOL_A}
        sess["admin_user"] = {"id": USER_ADMIN, "username": "adm", "full_name": "Admin", "role": "TEACHER_ADMIN"}
        sess["_desktop_csrf_token"] = "csrf-ui-1"

    def _mock_requests_get(url, **kwargs):
        if "/api/admin/attendance/summary" in url:
            return _ok({"summary": {"total_teachers": 5, "present_count": 4, "late_count": 0, "absent_count": 1}})
        if "/api/reports/daily" in url:
            return _ok({"records": []})
        if url.endswith("/api/erp/school/effective-access"):
            return _ok(_make_access())
        if url.endswith("/api/erp/school/dashboard"):
            return _FakeResp(
                500,
                {
                    "success": False,
                    "error": {"code": "INTERNAL_SERVER_ERROR", "message": "An internal server error occurred."},
                    "request_id": "1fcb8fec09ef4a88ab0e83e2f70dcd53",
                },
            )
        return _ok({})

    with patch("desktop_app.main.requests.get", side_effect=_mock_requests_get):
        resp = client.get("/")

    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "ERP Dashboard Status (INTERNAL_SERVER_ERROR)" in html
    assert "1fcb8fec09ef4a88ab0e83e2f70dcd53" in html
    assert "dashboard_reconnect_erp_btn" in html
    assert "reconnectErpSession" in html


def test_staging_launcher_files_exist_with_tunnel_check():
    ps1_path = os.path.join(ROOT_DIR, "start_staging_desktop.ps1")
    bat_path = os.path.join(ROOT_DIR, "start_staging_desktop.bat")
    assert os.path.isfile(ps1_path)
    assert os.path.isfile(bat_path)

    with open(ps1_path, "r", encoding="utf-8") as fh:
        ps1 = fh.read()
    with open(bat_path, "r", encoding="utf-8") as fh:
        bat = fh.read()

    assert "127.0.0.1" in ps1
    assert "15001" in ps1
    assert "/api/erp/ready" in ps1
    assert "INDICPRO_DESKTOP_ENV" in ps1
    assert "INDICPRO_ERP_API_URL" in ps1
    assert "run_desktop.py" in ps1
    assert "start_staging_desktop.ps1" in bat
