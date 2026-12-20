"""Step 14.4G.2 offline verification: Non-blocking progressive preload, older-backend compatibility & timing logs."""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from unittest.mock import patch

import pytest

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from desktop_app.config import DesktopConfig  # noqa: E402
from desktop_app.erp_cache import ERPCentralCache  # noqa: E402
from desktop_app.erp_client import ERPApiClient, erp_client  # noqa: E402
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
def _clean_cache_and_env(monkeypatch):
    monkeypatch.setenv("INDICPRO_ERP_API_URL", "http://127.0.0.1:15001")
    monkeypatch.setenv("INDICPRO_ERP_PRELOAD_STAGE1_DELAY", "0")
    monkeypatch.setenv("INDICPRO_ERP_PRELOAD_STAGE2_DELAY", "0")
    monkeypatch.setattr(DesktopConfig, "ERP_PRELOAD_STAGE1_DELAY_SECONDS", 0.0)
    monkeypatch.setattr(DesktopConfig, "ERP_PRELOAD_STAGE2_DELAY_SECONDS", 0.0)
    ERPCentralCache.clear_scope()
    yield
    ERPCentralCache.clear_scope()


@pytest.fixture()
def client():
    desktop_app.config["TESTING"] = True
    desktop_app.config["SECRET_KEY"] = "step144g2-secret"
    with desktop_app.test_client() as c:
        yield c


def test_login_does_not_block_on_slow_cache_and_avoids_duplicate_effective_access(client, caplog):
    """When preload_central_cache runs async_stage1=True (live runtime), POST /login returns
    immediately without blocking on slow Stage 1 / Stage 2 endpoints, logs sanitized timing,
    and avoids duplicate effective-access calls on login + /erp/workspace redirect."""
    caplog.set_level(logging.INFO, logger="indicpro.erp")

    slow_gate = threading.Event()
    stage2_done = threading.Event()
    calls: list[str] = []

    def fake_session_request(self_sess, method, url, **kw):
        calls.append(f"{method} {url}")
        if url.endswith("/api/erp/auth/exchange"):
            return _ok(
                {
                    "access_token": "SUPER-SECRET-ERP-JWT-VALUE",
                    "expires_in": 900,
                    "identity": {
                        "identity_type": "LEGACY_STAFF",
                        "session_channel": "STANDARD",
                        "role": "TEACHER_ADMIN",
                        "school_id": SCHOOL_A,
                        "user_id": USER_ADMIN,
                        "school_code": "ES5-1002",
                    },
                }
            )
        if url.endswith("/api/erp/school/effective-access"):
            return _ok(_make_access())
        if url.endswith("/api/erp/ready"):
            return _ok({"status": "ready", "applied_migrations": 19})
        if url.endswith("/api/erp/academics/sessions"):
            # Simulate slow SSH tunnel response that WOULD have blocked login before Step 14.4G.2
            slow_gate.wait(timeout=3.0)
            return _ok({"sessions": [{"id": "ay-1", "year_code": "2026-27", "status": "ACTIVE"}]})
        if url.endswith("/api/erp/students"):
            return _ok({"students": [{"id": "s-1", "student_code": "S1", "full_name": "Aarav"}]})
        if url.endswith("/api/erp/guardians"):
            return _ok({"guardians": []})
        if url.endswith("/api/erp/guardians/links"):
            stage2_done.set()
            return _FakeResp(400, {"success": False, "error": {"code": "VALIDATION_ERROR", "message": "Invalid guardian_id"}})
        if url.endswith("/api/erp/billing/fee-structures"):
            stage2_done.set()
            return _ok({"fee_structures": []})
        return _ok({})

    def fake_legacy_post(url, **kw):
        if url.endswith("/api/admin/login"):
            calls.append(f"POST {url}")
            return _FakeResp(
                200,
                {
                    "token": "SUPER-SECRET-LEGACY-JWT-VALUE",
                    "user": {"id": USER_ADMIN, "username": "es5_admin", "role": "TEACHER_ADMIN", "school_id": SCHOOL_A},
                },
            )
        return fake_session_request(None, "POST", url, **kw)

    with (
        patch("requests.post", side_effect=fake_legacy_post),
        patch("requests.Session.request", new=fake_session_request),
    ):
        t0 = time.monotonic()
        res = client.post("/login", data={"username": "es5_admin", "password": "secret-password-99"})
        elapsed_login = time.monotonic() - t0
        assert res.status_code == 302
        # Login completed immediately while Stage 1 was still blocked on slow_gate!
        assert elapsed_login < 1.0, f"Login blocked too long: {elapsed_login:.2f}s"

        # Immediate redirect to /erp/workspace MUST reuse fresh session["erp_access"] (no 2nd effective-access GET!)
        ws = client.get("/erp/workspace")
        assert ws.status_code == 200

        eff_calls = [c for c in calls if c.endswith("/api/erp/school/effective-access")]
        assert len(eff_calls) == 1, f"Expected 1 effective-access call, saw: {eff_calls}"

        # Release slow Stage 1 call and wait cleanly for background preload to finish before closing mocks
        slow_gate.set()
        scope = (SCHOOL_A, USER_ADMIN, "TEACHER_ADMIN")
        deadline = time.time() + 3.0
        while time.time() < deadline:
            st = ERPCentralCache.get_status(scope)
            if st.get("stage1_ready") and st.get("stage2_ready"):
                break
            time.sleep(0.02)

    final_st = ERPCentralCache.get_status((SCHOOL_A, USER_ADMIN, "TEACHER_ADMIN"))
    assert final_st["stage1_ready"] is True
    assert final_st["stage2_ready"] is True
    assert final_st["offline_mode"] is False

    # Verify sanitized timing + base URL logs (no JWTs, no passwords)
    log_text = caplog.text
    assert "http://127.0.0.1:15001" in log_text
    assert "[ERP_TIMING] POST http://127.0.0.1:15001/api/erp/auth/exchange status=200 elapsed_ms=" in log_text
    assert "SUPER-SECRET-ERP-JWT-VALUE" not in log_text
    assert "SUPER-SECRET-LEGACY-JWT-VALUE" not in log_text
    assert "secret-password-99" not in log_text


def test_older_staging_backend_missing_guardian_links_and_optional_errors_do_not_mark_erp_offline(client):
    """Older staging backend returning 400/404 on /api/erp/guardians/links and 500 on report-branding
    must degrade gracefully while keeping stage1_ready=True, stage2_ready=True, and offline_mode=False."""
    scope = (SCHOOL_A, USER_ADMIN, "TEACHER_ADMIN")
    links_calls = 0

    def fake_get(url, **kw):
        nonlocal links_calls
        if url.endswith("/school/settings"):
            return _ok({"settings": {"school_id": SCHOOL_A, "school_name": "ES5 School"}})
        if url.endswith("/school/settings/report-branding"):
            return _FakeResp(500, {"error": {"message": "Optional branding error"}})
        if url.endswith("/academics/sessions"):
            return _ok({"sessions": [{"id": "ay-1", "year_code": "2026-27", "status": "ACTIVE"}]})
        if url.endswith("/academics/classes"):
            return _ok({"classes": [{"id": "c-1", "name": "Class 1"}]})
        if url.endswith("/academics/sections"):
            return _ok({"sections": [{"id": "sec-1", "class_id": "c-1", "name": "A"}]})
        if url.endswith("/billing/fee-heads"):
            return _ok({"fee_heads": [{"id": "fh-1", "head_code": "TUITION", "name": "Tuition"}]})
        if url.endswith("/billing/billing-periods"):
            return _FakeResp(404, {"error": {"code": "NOT_FOUND", "message": "Not deployed"}})
        if url.endswith("/api/erp/students"):
            return _ok({"students": [{"id": "stu-1", "student_code": "ES5-001", "full_name": "Aarav"}]})
        if url.endswith("/api/erp/guardians"):
            return _ok({"guardians": [{"id": "grd-1", "full_name": "Ramesh", "mobile": "9876543210"}]})
        if url.endswith("/api/erp/guardians/links"):
            links_calls += 1
            # Older @guardians_bp.route("/<guardian_id>") rejects "links" as invalid UUID with 400
            return _FakeResp(400, {"success": False, "error": {"code": "VALIDATION_ERROR", "message": "Invalid guardian_id"}})
        if url.endswith("/billing/fee-structures"):
            return _FakeResp(503, {"error": {"code": "TEMP_BUSY", "message": "Timeout"}})
        raise AssertionError(f"Unexpected URL: {url}")

    with client.application.test_request_context(), patch("requests.get", side_effect=fake_get):
        from flask import session

        session["school_id"] = SCHOOL_A
        session["role"] = "TEACHER_ADMIN"
        session["erp_jwt"] = "mock-jwt"
        session["admin_user"] = {"id": USER_ADMIN, "role": "TEACHER_ADMIN"}
        st = erp_client.preload_central_cache(force=True, access=_make_access(), background=False)

    assert links_calls == 1
    assert st["stage1_ready"] is True
    assert st["stage2_ready"] is True
    assert st["offline_mode"] is False
    assert "/api/erp/guardians/links" in st["unsupported_endpoints"]
    assert st["counts"]["students"] == 1
    assert st["counts"]["guardians"] == 1

    # Subsequent refresh skips already-known unsupported /api/erp/guardians/links cleanly
    with client.application.test_request_context(), patch("requests.get", side_effect=fake_get):
        from flask import session

        session["school_id"] = SCHOOL_A
        session["role"] = "TEACHER_ADMIN"
        session["erp_jwt"] = "mock-jwt"
        session["admin_user"] = {"id": USER_ADMIN, "role": "TEACHER_ADMIN"}
        erp_client.preload_central_cache(force=True, access=_make_access(), background=False)
    assert links_calls == 1  # Not repeated!


def test_preload_fails_closed_on_401_and_marks_offline_when_all_endpoints_unreachable(client):
    """401 auth errors must never be masked as ready; full outage marks offline_mode without blocking login."""
    scope = (SCHOOL_A, USER_CASHIER, "CASHIER")

    with client.application.test_request_context(), patch(
        "requests.get", return_value=_FakeResp(401, {"error": {"code": "TOKEN_EXPIRED", "message": "Unauthorized"}})
    ):
        from flask import session

        session["school_id"] = SCHOOL_A
        session["role"] = "CASHIER"
        session["erp_jwt"] = "expired-jwt"
        session["admin_user"] = {"id": USER_CASHIER, "role": "CASHIER"}
        st_auth = erp_client.preload_central_cache(force=True, access=_make_access(), background=False)

    assert st_auth["stage1_ready"] is False
    assert st_auth["stage2_ready"] is False

    # Full outage (all preload endpoints fail with 503) -> marks offline_mode=True safely
    ERPCentralCache.clear_scope(scope)
    with client.application.test_request_context(), patch(
        "requests.get", side_effect=OSError("Connection refused")
    ):
        from flask import session

        session["school_id"] = SCHOOL_A
        session["role"] = "CASHIER"
        session["erp_jwt"] = "valid-jwt"
        session["admin_user"] = {"id": USER_CASHIER, "role": "CASHIER"}
        st_down = erp_client.preload_central_cache(force=True, access=_make_access(), background=False)

    assert st_down["stage1_ready"] is False
    assert st_down["offline_mode"] is True


def test_effective_access_timeout_returns_none_gracefully_and_logs_timing(client, caplog):
    """If ERP backend times out during request, ERPApiClient returns ERP_REQUEST_TIMEOUT cleanly and logs timing."""
    import requests as real_requests

    caplog.set_level(logging.WARNING, logger="indicpro.erp")
    with client.application.test_request_context():
        from flask import session

        session["erp_jwt"] = "tok-1"
        session["erp_exp"] = time.time() + 600
        session["role"] = "TEACHER_ADMIN"
        session["school_id"] = SCHOOL_A

        with patch("requests.Session.request", side_effect=real_requests.ReadTimeout("timed out")):
            res = erp_client.request("GET", "/api/erp/school/dashboard?secret=1", scope="school")
    assert res["ok"] is False
    assert res["status_code"] == 503
    assert res["error"]["code"] == "ERP_REQUEST_TIMEOUT"
    assert "[ERP_TIMING] GET http://127.0.0.1:15001/api/erp/school/dashboard status=ERR:ReadTimeout" in caplog.text
    assert "secret=1" not in caplog.text


def test_dashboard_surfaces_remote_internal_server_error_with_endpoint_and_request_id(client, caplog):
    """Verify remote 500 INTERNAL_SERVER_ERROR is preserved (never masked) with endpoint & request_id
    correlation in logs and dashboard banner while attendance widgets continue operating."""
    caplog.set_level(logging.WARNING, logger="indicpro.erp")

    with client.session_transaction() as sess:
        sess.clear()
        sess["admin_jwt"] = "legacy-tok"
        sess["erp_jwt"] = "erp-tok"
        sess["erp_exp"] = time.time() + 600
        sess["role"] = "TEACHER_ADMIN"
        sess["school_id"] = SCHOOL_A
        sess["admin_user"] = {"id": USER_ADMIN, "username": "es5_admin", "full_name": "ES5 Admin", "role": "TEACHER_ADMIN"}
        sess["erp_access"] = _make_access()
        sess["erp_access_fetched_at"] = time.time()

    def fake_get(url, **kw):
        if url.endswith("/api/admin/attendance/summary"):
            return _FakeResp(200, {"summary": {"total_teachers": 10, "present_count": 8, "late_count": 1, "absent_count": 1}})
        if "/api/reports/daily" in url:
            return _FakeResp(200, {"records": []})
        if url.endswith("/api/erp/school/dashboard"):
            return _FakeResp(
                500,
                {
                    "success": False,
                    "error": {"code": "INTERNAL_SERVER_ERROR", "message": "An internal server error occurred."},
                    "request_id": "req-staging-500-xyz",
                },
            )
        raise AssertionError(f"Unexpected GET {url}")

    with patch("requests.get", side_effect=fake_get):
        dash = client.get("/")

    assert dash.status_code == 200
    html = dash.get_data(as_text=True)
    assert "ERP Dashboard Status (INTERNAL_SERVER_ERROR):" in html
    assert "An internal server error occurred." in html
    assert "/api/erp/school/dashboard" in html
    assert "req-staging-500-xyz" in html
    assert "code=INTERNAL_SERVER_ERROR request_id=req-staging-500-xyz" in caplog.text
