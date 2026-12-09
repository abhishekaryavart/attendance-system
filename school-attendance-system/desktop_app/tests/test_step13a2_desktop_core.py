"""Focused offline verification tests for Step 13A.2: Desktop Core Integration."""

from __future__ import annotations

import io
import os
import pathlib
import sys
import time
from typing import Any
from unittest.mock import patch

import pytest
import requests

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from desktop_app.config import DesktopConfig, validate_service_base_url  # noqa: E402
from desktop_app.erp_client import erp_client  # noqa: E402
from desktop_app.image_utils import optimize_branding_image  # noqa: E402
from desktop_app.main import app as desktop_app  # noqa: E402

SCHOOL_A = "00000000-0000-0000-0000-000000000001"
SCHOOL_B = "00000000-0000-0000-0000-000000000099"
SECRET_LEGACY_JWT = "RAW-SECRET-LEGACY-JWT-TOKEN-9911"
SECRET_ERP_JWT = "RAW-SECRET-SCHOOL-ERP-JWT-TOKEN-8822"
SECRET_ERP_JWT_RENEWED = "RAW-SECRET-SCHOOL-ERP-JWT-RENEWED-7733"
SECRET_PLATFORM_JWT = "RAW-SECRET-PLATFORM-ERP-JWT-TOKEN-6644"


class FakeHTTPResponse:
    def __init__(
        self,
        status_code: int,
        json_data: Any = None,
        *,
        content: bytes = b"",
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status_code = status_code
        self._json_data = json_data
        self.content = content
        self.headers = headers or {"Content-Type": "application/json"}
        self.text = str(json_data) if json_data is not None else ""

    def json(self) -> Any:
        if self._json_data is None:
            raise ValueError("No JSON body")
        return self._json_data


TEST_CSRF_TOKEN = "desktop-csrf-test-token-13a2"
CSRF_HEADERS = {"X-CSRF-Token": TEST_CSRF_TOKEN, "Origin": "http://127.0.0.1:5050"}


def _erp_ok(data: Any, message: str = "OK", status_code: int = 200) -> FakeHTTPResponse:
    return FakeHTTPResponse(status_code, {"success": True, "data": data, "message": message})


def _erp_err(code: str, message: str, status_code: int) -> FakeHTTPResponse:
    return FakeHTTPResponse(status_code, {"success": False, "error": {"code": code, "message": message}})


def _make_effective_access(
    *,
    erp_valid: bool = True,
    erp_status: str = "ACTIVE",
    grace_policy: str = "READ_ONLY",
    enabled_modules: tuple[str, ...] = (
        "SCHOOL",
        "STAFF",
        "STUDENTS",
        "ADMISSION",
        "BILLING",
        "PAYMENTS",
        "EXAMS",
        "ADMIT_CARDS",
        "TRANSPORT",
        "STUDENT_ATTENDANCE",
        "COMMUNICATION",
        "REPORTS",
        "FILES",
    ),
) -> dict[str, Any]:
    all_keys = (
        "SCHOOL",
        "STAFF",
        "STUDENTS",
        "ADMISSION",
        "BILLING",
        "PAYMENTS",
        "EXAMS",
        "ADMIT_CARDS",
        "TRANSPORT",
        "STUDENT_ATTENDANCE",
        "COMMUNICATION",
        "REPORTS",
        "FILES",
    )
    mods = {}
    for k in all_keys:
        on = erp_valid and (k in enabled_modules)
        mods[k] = {
            "module_key": k,
            "name": k.title(),
            "subscription_scope": "SHARED" if k in ("SCHOOL", "STAFF", "FILES") else "ERP",
            "configured_enabled": k in enabled_modules,
            "subscription_valid": erp_valid,
            "domain_availability": {"ATTENDANCE": True, "ERP": on},
            "effective_enabled": on,
            "blocked_reason": None if on else ("MISSING_ERP_SUBSCRIPTION" if not erp_valid else "MODULE_DISABLED"),
        }
    return {
        "school_id": SCHOOL_A,
        "subscriptions": {
            "ATTENDANCE": {"scope": "ATTENDANCE", "is_valid": True, "effective_status": "ACTIVE"},
            "ERP": {
                "scope": "ERP",
                "is_valid": erp_valid,
                "effective_status": erp_status if erp_valid else "MISSING",
                "grace_policy": grace_policy,
                "plan_code": "ERP_STD" if erp_valid else None,
                "plan_name": "Phase 1 Standard" if erp_valid else None,
                "blocked_reason": None if erp_valid else "MISSING_ERP_SUBSCRIPTION",
            },
        },
        "modules": mods,
        "features": {},
    }


@pytest.fixture
def client():
    desktop_app.config["TESTING"] = True
    desktop_app.config["SECRET_KEY"] = "step13a2-offline-test-secret"
    with desktop_app.test_client() as c:
        yield c


# ------------------------------------------------------------------------------
# 1. URL / HTTPS / No-Direct-DB & Token Cookie Security
# ------------------------------------------------------------------------------


def test_config_forbids_db_urls_and_enforces_https_in_production(monkeypatch):
    for bad_scheme in ("postgresql://db:5432/erp", "postgres://localhost/db", "sqlite:///local.db", "file:///etc/passwd"):
        with pytest.raises(ValueError, match="never use direct database or file scheme"):
            validate_service_base_url(bad_scheme, require_https=False)

    with pytest.raises(ValueError, match="requires an https:// connection"):
        validate_service_base_url("http://erp.indicpro.in:5001", require_https=True)

    assert validate_service_base_url("https://erp.indicpro.in/", require_https=True) == "https://erp.indicpro.in"

    monkeypatch.setenv("INDICPRO_DESKTOP_ENV", "production")
    monkeypatch.setenv("INDICPRO_ERP_API_URL", "http://118.139.164.30:5001")
    url, err = erp_client.resolve_erp_base_url()
    assert url is None
    assert err is not None and err["error"]["code"] == "HTTPS_REQUIRED_IN_PRODUCTION"


def test_no_direct_database_imports_in_desktop_app():
    desktop_dir = pathlib.Path(ROOT_DIR) / "desktop_app"
    forbidden_tokens = ("import psycopg2", "from psycopg2", "import sqlalchemy", "from sqlalchemy", "import sqlite3")
    for py_file in desktop_dir.rglob("*.py"):
        if "tests" in py_file.parts or "build" in py_file.parts or "dist" in py_file.parts:
            continue
        source = py_file.read_text(encoding="utf-8", errors="replace")
        for tok in forbidden_tokens:
            assert tok not in source, f"Forbidden DB import '{tok}' found in {py_file}"

    assert desktop_app.config["SESSION_COOKIE_HTTPONLY"] is True
    assert desktop_app.config["SESSION_COOKIE_SAMESITE"] == "Strict"


# ------------------------------------------------------------------------------
# 2. Unified Login, ERP Exchange, Role Guards & ERP Fallback
# ------------------------------------------------------------------------------


def test_teacher_admin_login_exchanges_standard_erp_token_without_exposing_jwt(client):
    def fake_request(method: str, url: str, **kwargs):
        if url.endswith("/api/erp/auth/exchange"):
            body = kwargs.get("json") or {}
            assert body["session_channel"] == "STANDARD"
            assert body["legacy_token"] == SECRET_LEGACY_JWT
            return _erp_ok(
                {
                    "access_token": SECRET_ERP_JWT,
                    "token_type": "Bearer",
                    "expires_in": 900,
                    "identity": {
                        "user_id": "22222222-2222-2222-2222-222222222222",
                        "school_id": SCHOOL_A,
                        "school_code": "NGAS",
                        "identity_type": "LEGACY_STAFF",
                        "role": "TEACHER_ADMIN",
                        "user_code": "NGAS-T-001",
                        "full_name": "Principal NGAS",
                        "session_channel": "STANDARD",
                    },
                }
            )
        if url.endswith("/api/erp/school/effective-access"):
            return _erp_ok(_make_effective_access(erp_valid=True))
        if url.endswith("/api/erp/ready"):
            return _erp_ok({"status": "ready", "applied_migrations": 19, "active_id_entity_types": 23})
        if url.endswith("/api/erp/school/dashboard"):
            return _erp_ok(
                {
                    "school_id": SCHOOL_A,
                    "as_of_date": "2026-12-09",
                    "timezone": "Asia/Kolkata",
                    "widgets": {
                        "active_students": {"status": "AVAILABLE", "module_key": "STUDENTS", "data": {"total_active_students": 412}},
                        "active_teachers": {"status": "AVAILABLE", "module_key": "STAFF", "data": {"total_active_teachers": 24, "total_active_staff": 28}},
                        "classes_and_sections": {"status": "AVAILABLE", "module_key": "SCHOOL", "data": {"active_classes": 10, "active_sections": 20}},
                        "recorded_student_attendance": {"status": "UNAVAILABLE", "module_key": "STUDENT_ATTENDANCE", "reason": "MODULE_DISABLED", "data": None},
                        "current_month_fee_collection": {"status": "AVAILABLE", "module_key": "PAYMENTS", "data": {"net_collection": "125000.00", "gross_collection": "128000.00", "payment_count": 64}},
                        "outstanding_fees": {"status": "AVAILABLE", "module_key": "BILLING", "data": {"total_outstanding": "45000.00", "invoice_count": 19, "total_overdue": "12000.00"}},
                        "upcoming_examinations": {"status": "AVAILABLE", "module_key": "EXAMS", "data": {"items": [{"name": "Half Yearly", "exam_code": "NGAS-EX-001", "start_date": "2026-12-20"}]}},
                        "recent_published_notices": {"status": "AVAILABLE", "module_key": "COMMUNICATION", "data": {"items": [{"title": "Winter Timings", "category": "GENERAL"}]}},
                    },
                }
            )
        if "/api/admin/attendance/summary" in url:
            return FakeHTTPResponse(200, {"summary": {"total_teachers": 24, "present": 22, "late_in": 1, "absent": 1}})
        if "/api/reports/daily" in url:
            return FakeHTTPResponse(200, {"records": []})
        raise AssertionError(f"Unexpected URL: {method} {url}")

    def fake_legacy_post(url: str, **kwargs):
        if url.endswith("/api/admin/login"):
            return FakeHTTPResponse(
                200,
                {
                    "token": SECRET_LEGACY_JWT,
                    "user": {
                        "id": "22222222-2222-2222-2222-222222222222",
                        "username": "ngas_admin",
                        "full_name": "Principal NGAS",
                        "role": "TEACHER_ADMIN",
                        "school_id": SCHOOL_A,
                    },
                },
            )
        return fake_request("POST", url, **kwargs)

    with patch("requests.post", side_effect=fake_legacy_post), patch(
        "requests.get", side_effect=lambda url, **kw: fake_request("GET", url, **kw)
    ):
        login_res = client.post("/login", data={"username": "ngas_admin", "password": "pw"})
        assert login_res.status_code == 302
        assert login_res.headers["Location"] == "/"

        dash_res = client.get("/")
        assert dash_res.status_code == 200
        html = dash_res.data.decode("utf-8")
        # Authoritative ERP metrics rendered; unavailable module clearly marked without fabricated 0
        assert "412" in html
        assert "125000.00" in html
        assert "45000.00" in html
        assert "Half Yearly" in html
        assert "Winter Timings" in html
        assert "Unavailable (MODULE_DISABLED)" in html
        # Navigation shows ERP items & Migration 021 staged indicator
        assert "ERP Profile &amp; Branding" in html
        assert "021 Staged" in html
        # Raw tokens MUST NEVER appear in rendered HTML
        assert SECRET_LEGACY_JWT not in html
        assert SECRET_ERP_JWT not in html


def test_cross_school_or_role_escalation_in_exchange_is_blocked_and_revoked(client):
    revoked_tokens: list[str] = []

    def fake_post(url: str, **kwargs):
        if url.endswith("/api/admin/login"):
            return FakeHTTPResponse(
                200,
                {
                    "token": SECRET_LEGACY_JWT,
                    "user": {
                        "id": "22222222-2222-2222-2222-222222222222",
                        "username": "teacher1",
                        "full_name": "Teacher One",
                        "role": "TEACHER",
                        "school_id": SCHOOL_A,
                    },
                },
            )
        if url.endswith("/api/erp/auth/exchange"):
            # Malicious/mismatched response claiming SCHOOL_B and TEACHER_ADMIN
            return _erp_ok(
                {
                    "access_token": "ESCALATED-TOKEN",
                    "expires_in": 900,
                    "identity": {
                        "user_id": "22222222-2222-2222-2222-222222222222",
                        "school_id": SCHOOL_B,
                        "identity_type": "LEGACY_STAFF",
                        "role": "TEACHER_ADMIN",
                        "user_code": "T1",
                        "full_name": "Teacher One",
                        "session_channel": "STANDARD",
                    },
                }
            )
        if url.endswith("/api/erp/auth/logout"):
            revoked_tokens.append((kwargs.get("headers") or {}).get("Authorization", ""))
            return _erp_ok({"revoked": True})
        raise AssertionError(f"Unexpected POST {url}")

    with patch("requests.post", side_effect=fake_post):
        res = client.post("/login", data={"username": "teacher1", "password": "pw"})
        assert res.status_code == 302

    assert revoked_tokens == ["Bearer ESCALATED-TOKEN"]
    with client.session_transaction() as sess:
        assert "erp_jwt" not in sess
        assert sess["school_id"] == SCHOOL_A
        assert sess["role"] == "TEACHER"


def test_erp_backend_unavailable_does_not_break_staff_attendance(client):
    def fake_post(url: str, **kwargs):
        if url.endswith("/api/admin/login"):
            return FakeHTTPResponse(
                200,
                {
                    "token": SECRET_LEGACY_JWT,
                    "user": {
                        "id": "22222222-2222-2222-2222-222222222222",
                        "username": "ngas_admin",
                        "full_name": "Principal NGAS",
                        "role": "TEACHER_ADMIN",
                        "school_id": SCHOOL_A,
                    },
                },
            )
        if "/api/erp/" in url:
            raise requests.ConnectionError("ERP port 5001 unreachable")
        if url.endswith("/api/qr/generate"):
            return FakeHTTPResponse(200, {"qr_token": "LIVE-QR-60S"})
        raise AssertionError(f"Unexpected POST {url}")

    def fake_get(url: str, **kwargs):
        if "/api/erp/" in url:
            raise requests.ConnectionError("ERP port 5001 unreachable")
        if "/api/admin/attendance/summary" in url:
            return FakeHTTPResponse(200, {"summary": {"total_teachers": 15, "present": 14, "late_in": 0, "absent": 1}})
        if "/api/reports/daily" in url:
            return FakeHTTPResponse(200, {"records": []})
        raise AssertionError(f"Unexpected GET {url}")

    with patch("requests.post", side_effect=fake_post), patch("requests.get", side_effect=fake_get):
        res = client.post("/login", data={"username": "ngas_admin", "password": "pw"})
        assert res.status_code == 302
        assert res.headers["Location"] == "/"

        dash = client.get("/")
        assert dash.status_code == 200
        assert b"15" in dash.data
        assert b"ERP_BACKEND_UNAVAILABLE" in dash.data

        qr_page = client.get("/qr")
        assert qr_page.status_code == 200
        qr_gen = client.post("/api/qr/generate", json={"mode": "IN"})
        assert qr_gen.status_code == 200
        assert qr_gen.get_json()["qr_token"] == "LIVE-QR-60S"


def test_cashier_login_and_strict_rejection_of_transport_manager_via_cashier_login(client):
    cashier_calls: list[str] = []
    revoked: list[str] = []

    def fake_post(url: str, **kwargs):
        if url.endswith("/api/admin/login"):
            return FakeHTTPResponse(401, {"error": "invalid_credentials", "message": "Invalid login credentials."})
        if url.endswith("/api/erp/auth/cashier/login"):
            uname = (kwargs.get("json") or {}).get("username")
            cashier_calls.append(uname)
            if uname == "misconfigured_tm":
                # Simulate backend returning TRANSPORT_MANAGER from erp_users
                return _erp_ok(
                    {
                        "access_token": "TM-CASHIER-TOKEN",
                        "expires_in": 900,
                        "identity": {
                            "user_id": "44444444-4444-4444-4444-444444444444",
                            "school_id": SCHOOL_A,
                            "school_code": "NGAS",
                            "identity_type": "ERP_CASHIER",
                            "role": "TRANSPORT_MANAGER",
                            "user_code": "NGAS-TM-001",
                            "full_name": "Transport User",
                        },
                    }
                )
            if uname == "NGAS-C-001":
                return _erp_ok(
                    {
                        "access_token": SECRET_ERP_JWT,
                        "expires_in": 900,
                        "identity": {
                            "user_id": "55555555-5555-5555-5555-555555555555",
                            "school_id": SCHOOL_A,
                            "school_code": "NGAS",
                            "identity_type": "ERP_CASHIER",
                            "role": "CASHIER",
                            "user_code": "NGAS-C-001",
                            "full_name": "Front Desk Cashier",
                        },
                    }
                )
            return _erp_err("INVALID_CREDENTIALS", "Invalid username or password.", 401)
        if url.endswith("/api/erp/auth/logout"):
            revoked.append((kwargs.get("headers") or {}).get("Authorization", ""))
            return _erp_ok({"revoked": True})
        raise AssertionError(f"Unexpected POST {url}")

    def fake_get(url: str, **kwargs):
        if url.endswith("/api/erp/school/effective-access"):
            return _erp_ok(_make_effective_access(erp_valid=True))
        if url.endswith("/api/erp/ready"):
            return _erp_ok({"status": "ready", "applied_migrations": 19, "active_id_entity_types": 23})
        raise AssertionError(f"Unexpected GET {url}")

    with patch("requests.post", side_effect=fake_post), patch("requests.get", side_effect=fake_get):
        # 1. Explicit TRANSPORT_MANAGER code format is blocked BEFORE hitting /cashier/login
        r_pre = client.post("/login", data={"username": "NGAS-TM-001", "password": "pw"})
        assert r_pre.status_code == 200
        assert b"Unsupported ERP account role" in r_pre.data
        assert "NGAS-TM-001" not in cashier_calls

        # 2. Even if an unprefixed username returned role=TRANSPORT_MANAGER from /cashier/login, it is revoked & rejected
        r_post = client.post("/login", data={"username": "misconfigured_tm", "password": "pw"})
        assert r_post.status_code == 200
        assert b"Only authorized CASHIER accounts" in r_post.data
        assert revoked == ["Bearer TM-CASHIER-TOKEN"]

        # 3. Genuine CASHIER succeeds, lands on /erp/workspace, and is blocked (403) from admin/attendance routes
        r_ok = client.post("/login", data={"username": "NGAS-C-001", "password": "pw"})
        assert r_ok.status_code == 302
        assert r_ok.headers["Location"] == "/erp/workspace"

        ws = client.get("/erp/workspace")
        assert ws.status_code == 200
        ws_html = ws.data.decode("utf-8")
        assert "Payments &amp; Receipts" in ws_html
        assert "ERP Profile &amp; Branding" not in ws_html
        assert "Examinations" not in ws_html
        assert SECRET_ERP_JWT not in ws_html

        assert client.get("/teachers").status_code == 403
        assert client.get("/erp/settings").status_code == 403
        assert client.get("/erp/mobile-devices").status_code == 403
        assert client.get("/erp/pending/exams").status_code == 403
        assert client.get("/erp/platform").status_code == 403


# ------------------------------------------------------------------------------
# 3. Safe Token Renewal (No Duplicate Write Mutations) & Attendance-Only Nav
# ------------------------------------------------------------------------------


def test_token_expiry_renews_reads_safely_without_duplicating_non_idempotent_writes(client):
    with client.session_transaction() as sess:
        sess["admin_jwt"] = SECRET_LEGACY_JWT
        sess["erp_jwt"] = SECRET_ERP_JWT
        sess["erp_exp"] = time.time() + 600  # Not proactively expired yet
        sess["auth_source"] = "LEGACY_EXCHANGE"
        sess["role"] = "TEACHER_ADMIN"
        sess["school_id"] = SCHOOL_A
        sess["_desktop_csrf_token"] = TEST_CSRF_TOKEN

    get_attempts = 0
    patch_attempts = 0
    post_attempts = 0

    def fake_get(url: str, **kwargs):
        nonlocal get_attempts
        if url.endswith("/api/erp/school/settings"):
            get_attempts += 1
            auth = (kwargs.get("headers") or {}).get("Authorization")
            if auth == f"Bearer {SECRET_ERP_JWT}":
                return _erp_err("TOKEN_EXPIRED", "ERP access token has expired.", 401)
            assert auth == f"Bearer {SECRET_ERP_JWT_RENEWED}"
            return _erp_ok({"settings": {"school_name": "Renewed School", "school_code": "NGAS"}})
        raise AssertionError(f"Unexpected GET {url}")

    def fake_post(url: str, **kwargs):
        nonlocal post_attempts
        if url.endswith("/api/erp/auth/exchange"):
            return _erp_ok(
                {
                    "access_token": SECRET_ERP_JWT_RENEWED,
                    "expires_in": 900,
                    "identity": {
                        "user_id": "22222222-2222-2222-2222-222222222222",
                        "school_id": SCHOOL_A,
                        "identity_type": "LEGACY_STAFF",
                        "role": "TEACHER_ADMIN",
                        "user_code": "NGAS-T-001",
                        "full_name": "Admin",
                        "session_channel": "STANDARD",
                    },
                }
            )
        if url.endswith("/api/erp/school/cashiers"):
            post_attempts += 1
            return _erp_err("TOKEN_EXPIRED", "ERP access token has expired.", 401)
        raise AssertionError(f"Unexpected POST {url}")

    def fake_patch(url: str, **kwargs):
        nonlocal patch_attempts
        patch_attempts += 1
        return _erp_err("TOKEN_EXPIRED", "ERP access token has expired.", 401)

    with patch("requests.get", side_effect=fake_get), patch("requests.post", side_effect=fake_post):
        r_get = client.get("/api/desktop/erp/school/settings")
        assert r_get.status_code == 200
        assert r_get.get_json()["data"]["settings"]["school_name"] == "Renewed School"
        assert get_attempts == 2

    # Reset token to simulate 401 during a write: MUST NOT send PATCH or POST twice!
    with client.session_transaction() as sess:
        sess["erp_jwt"] = SECRET_ERP_JWT
        sess["erp_exp"] = time.time() + 600

    with patch("requests.patch", side_effect=fake_patch), patch("requests.post", side_effect=fake_post):
        r_patch = client.patch(
            "/api/desktop/erp/school/settings",
            json={"tagline": "Learn & Grow"},
            headers=CSRF_HEADERS,
        )
        assert r_patch.status_code == 409
        assert r_patch.get_json()["error"]["code"] == "AUTH_RENEWED_PLEASE_RETRY"
        assert patch_attempts == 1  # Strictly 1 write transmission — zero duplicate mutation!

        with client.session_transaction() as sess:
            sess["erp_jwt"] = SECRET_ERP_JWT
            sess["erp_exp"] = time.time() + 600

        with desktop_app.test_request_context("/"):
            from flask import session as req_sess
            req_sess["admin_jwt"] = SECRET_LEGACY_JWT
            req_sess["erp_jwt"] = SECRET_ERP_JWT
            req_sess["erp_exp"] = time.time() + 600
            req_sess["auth_source"] = "LEGACY_EXCHANGE"
            req_sess["role"] = "TEACHER_ADMIN"
            req_sess["school_id"] = SCHOOL_A
            direct_write = erp_client.request(
                "POST",
                "/api/erp/school/cashiers",
                scope="school",
                json_body={"full_name": "C1"},
                extra_headers={"Idempotency-Key": "k-123"},
            )
            assert direct_write["status_code"] == 409
            assert direct_write["error"]["code"] == "AUTH_RENEWED_PLEASE_RETRY"
            assert post_attempts == 1  # Even with Idempotency-Key, reactive 401 never auto-replays a write!


def test_attendance_only_school_keeps_clean_attendance_navigation(client):
    with client.session_transaction() as sess:
        sess["admin_jwt"] = SECRET_LEGACY_JWT
        sess["erp_jwt"] = SECRET_ERP_JWT
        sess["erp_exp"] = time.time() + 600
        sess["auth_source"] = "LEGACY_EXCHANGE"
        sess["role"] = "TEACHER_ADMIN"
        sess["school_id"] = SCHOOL_A
        sess["erp_access"] = _make_effective_access(erp_valid=False)
        sess["erp_access_fetched_at"] = time.time()

    def fake_get(url: str, **kwargs):
        if "/api/admin/attendance/summary" in url:
            return FakeHTTPResponse(200, {"summary": {"total_teachers": 10, "present": 9}})
        if "/api/reports/daily" in url:
            return FakeHTTPResponse(200, {"records": []})
        raise AssertionError(f"Unexpected ERP call for attendance-only school: {url}")

    with patch("requests.get", side_effect=fake_get):
        res = client.get("/")
        assert res.status_code == 200
        html = res.data.decode("utf-8")
        assert "QR Code Display" in html
        assert "Face Attendance" in html
        assert "ERP Profile &amp; Branding" not in html
        assert "Payments &amp; Receipts" not in html


# ------------------------------------------------------------------------------
# 4. School Settings, Migration 020 & 021 Readiness Gates, Image Optimization & Credential Scrubbing
# ------------------------------------------------------------------------------


def test_school_settings_blocks_migration_020_field_before_activation_and_optimizes_logo(client):
    import cv2
    import numpy as np

    with client.session_transaction() as sess:
        sess["admin_jwt"] = SECRET_LEGACY_JWT
        sess["erp_jwt"] = SECRET_ERP_JWT
        sess["erp_exp"] = time.time() + 600
        sess["auth_source"] = "LEGACY_EXCHANGE"
        sess["role"] = "TEACHER_ADMIN"
        sess["school_id"] = SCHOOL_A
        sess["_desktop_csrf_token"] = TEST_CSRF_TOKEN
        sess["erp_access"] = _make_effective_access(erp_valid=True)
        sess["erp_access_fetched_at"] = time.time()
        sess["erp_readiness"] = {
            "reachable": True,
            "ready": True,
            "applied_migrations": 19,
            "migration_020_applied": False,
            "migration_021_applied": False,
        }
        sess["erp_readiness_fetched_at"] = time.time()

    # 1. Migration 020 field show_website rejected while applied_migrations == 19
    r_m20 = client.patch(
        "/api/desktop/erp/school/settings/report-branding",
        json={"show_logo": True, "show_website": False},
        headers=CSRF_HEADERS,
    )
    assert r_m20.status_code == 409
    assert r_m20.get_json()["error"]["code"] == "MIGRATION_020_NOT_ACTIVATED"

    # 2. Supported 001–019 branding fields succeed
    with patch("requests.patch", return_value=_erp_ok({"report_branding": {"show_logo": True, "default_paper_size": "A4"}})):
        r_ok = client.patch(
            "/api/desktop/erp/school/settings/report-branding",
            json={"show_logo": True, "default_paper_size": "A4"},
            headers=CSRF_HEADERS,
        )
        assert r_ok.status_code == 200

    # 3. Oversized 1600x1200 image is downscaled <= 800x800 by optimize_branding_image and uploaded
    big_img = np.zeros((1200, 1600, 3), dtype=np.uint8)
    ok, enc = cv2.imencode(".png", big_img)
    assert ok
    opt_bytes, _, opt_mime = optimize_branding_image(enc.tobytes(), "logo.png", max_width=800, max_height=800)
    decoded = cv2.imdecode(np.frombuffer(opt_bytes, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    assert decoded.shape[1] <= 800 and decoded.shape[0] <= 800
    assert opt_mime == "image/png"

    with patch("requests.post", return_value=_erp_ok({"file": {"id": "f1"}, "report_branding": {"has_logo": True}}, status_code=201)):
        up_res = client.post(
            "/api/desktop/erp/school/settings/logo",
            data={"file": (io.BytesIO(enc.tobytes()), "logo.png")},
            content_type="multipart/form-data",
            headers=CSRF_HEADERS,
        )
        assert up_res.status_code == 201


def test_mobile_device_approval_respects_migration_021_readiness_and_scrubs_credentials(client):
    with client.session_transaction() as sess:
        sess["admin_jwt"] = SECRET_LEGACY_JWT
        sess["erp_jwt"] = SECRET_ERP_JWT
        sess["erp_exp"] = time.time() + 600
        sess["auth_source"] = "LEGACY_EXCHANGE"
        sess["role"] = "TEACHER_ADMIN"
        sess["school_id"] = SCHOOL_A
        sess["_desktop_csrf_token"] = TEST_CSRF_TOKEN
        sess["erp_access"] = _make_effective_access(erp_valid=True)
        sess["erp_access_fetched_at"] = time.time()
        sess["erp_readiness"] = {
            "reachable": True,
            "ready": True,
            "applied_migrations": 19,
            "migration_020_applied": False,
            "migration_021_applied": False,
        }
        sess["erp_readiness_fetched_at"] = time.time()

    # 1. Staged Migration 021 (applied_migrations == 19) -> gracefully disabled without backend crash
    page_staged = client.get("/erp/mobile-devices")
    assert page_staged.status_code == 200
    assert b"Database Migration 021 Staged" in page_staged.data
    assert client.get("/api/desktop/erp/mobile-devices").status_code == 503
    assert client.post("/api/desktop/erp/mobile-devices/dev-1/approve", headers=CSRF_HEADERS).status_code == 503

    # 2. When Migration 021 is active (applied_migrations == 21), list & approve work and strip credentials
    with client.session_transaction() as sess:
        sess["erp_readiness"] = {
            "reachable": True,
            "ready": True,
            "applied_migrations": 21,
            "migration_020_applied": True,
            "migration_021_applied": True,
        }
        sess["erp_readiness_fetched_at"] = time.time()

    leaked_payload = {
        "devices": [
            {
                "id": "dev-111",
                "staff_name": "Anita Sharma",
                "staff_code": "NGAS-T-004",
                "device_label": "Redmi Note",
                "status": "PENDING",
                "device_credential": "MUST-NEVER-APPEAR-CREDENTIAL",
                "claim_token": "MUST-NEVER-APPEAR-CLAIM",
                "credential_sha256": "deadbeef",
            }
        ]
    }
    with patch("requests.get", return_value=_erp_ok(leaked_payload)):
        list_res = client.get("/api/desktop/erp/mobile-devices")
        assert list_res.status_code == 200
        raw_text = list_res.data.decode("utf-8")
        assert "Anita Sharma" in raw_text
        assert "MUST-NEVER-APPEAR-CREDENTIAL" not in raw_text
        assert "MUST-NEVER-APPEAR-CLAIM" not in raw_text
        assert "credential_sha256" not in raw_text


# ------------------------------------------------------------------------------
# 5. Super Admin Isolation & Read-Only Desktop Student Attendance Guard
# ------------------------------------------------------------------------------


def test_super_admin_platform_isolation_and_desktop_student_attendance_read_only(client):
    # School-scoped admin cannot access /erp/platform or platform proxies
    with client.session_transaction() as sess:
        sess["admin_jwt"] = SECRET_LEGACY_JWT
        sess["erp_jwt"] = SECRET_ERP_JWT
        sess["erp_exp"] = time.time() + 600
        sess["role"] = "TEACHER_ADMIN"
        sess["school_id"] = SCHOOL_A

    assert client.get("/erp/platform").status_code == 403
    assert client.get("/api/desktop/erp/platform/summary").status_code == 403

    # Desktop Student Attendance write routes are blocked unconditionally (403)
    mark_res = client.post("/api/desktop/erp/student-attendance/mark", json={"records": []})
    assert mark_res.status_code == 403
    assert mark_res.get_json()["error"]["code"] == "DESKTOP_STUDENT_ATTENDANCE_READ_ONLY"
    corr_res = client.post("/api/desktop/erp/student-attendance/correct", json={})
    assert corr_res.status_code == 403

    # Also blocked inside ERPApiClient.request directly
    with desktop_app.test_request_context("/"):
        direct_res = erp_client.request("POST", "/api/erp/student-attendance/mark", scope="school", json_body={})
        assert direct_res["status_code"] == 403
        assert direct_res["error"]["code"] == "DESKTOP_STUDENT_ATTENDANCE_READ_ONLY"

    # Platform Super Admin session is isolated from school-scoped routes
    with client.session_transaction() as sess:
        sess.clear()
        sess["admin_jwt"] = "LEGACY-SA-TOKEN"
        sess["erp_platform_jwt"] = SECRET_PLATFORM_JWT
        sess["erp_platform_exp"] = time.time() + 600
        sess["role"] = "SUPER_ADMIN"
        sess["school_id"] = None
        sess["admin_user"] = {"username": "superadmin", "full_name": "Platform SA", "role": "SUPER_ADMIN"}

    def fake_get(url: str, **kwargs):
        if url.endswith("/api/erp/ready"):
            return _erp_ok({"status": "ready", "applied_migrations": 19, "active_id_entity_types": 23})
        if url.endswith("/api/schools"):
            return FakeHTTPResponse(200, {"schools": [{"id": SCHOOL_A, "school_name": "NGAS", "school_code": "NGAS", "status": "ACTIVE"}]})
        if url.endswith("/api/erp/platform/summary"):
            return _erp_ok({"active_schools": 12, "total_non_test_schools": 14, "active_students": 4800, "active_staff": 310, "excluded_test_schools_count": 2, "test_schools_excluded": True})
        if url.endswith("/api/erp/platform/catalog"):
            return _erp_ok({"modules": [], "features": []})
        if "/api/erp/platform/audit-logs" in url:
            return _erp_ok({"logs": []})
        raise AssertionError(f"Unexpected GET {url}")

    with patch("requests.get", side_effect=fake_get):
        plat_page = client.get("/erp/platform")
        assert plat_page.status_code == 200
        plat_html = plat_page.data.decode("utf-8")
        assert "4800" in plat_html
        assert "Confirmed Test Schools Excluded" in plat_html
        assert SECRET_PLATFORM_JWT not in plat_html

    # Platform Super Admin cannot invoke school-scoped ERP settings
    assert client.get("/erp/settings").status_code == 403
    assert client.get("/api/desktop/erp/school/settings").status_code == 403


def test_desktop_write_routes_enforce_csrf_token_and_strict_port_origin(client):
    with client.session_transaction() as sess:
        sess["admin_jwt"] = SECRET_LEGACY_JWT
        sess["erp_jwt"] = SECRET_ERP_JWT
        sess["erp_exp"] = time.time() + 600
        sess["auth_source"] = "LEGACY_EXCHANGE"
        sess["role"] = "TEACHER_ADMIN"
        sess["school_id"] = SCHOOL_A
        sess["_desktop_csrf_token"] = TEST_CSRF_TOKEN

    # 1. Missing CSRF token rejected
    r_no_csrf = client.patch(
        "/api/desktop/erp/school/settings",
        json={"tagline": "Forged"},
        headers={"Origin": "http://127.0.0.1:5050"},
    )
    assert r_no_csrf.status_code == 403
    assert r_no_csrf.get_json()["error"]["code"] == "CSRF_VALIDATION_FAILED"

    # 2. Same-host different port (e.g. malicious local app on :8080 or :80) rejected even with Origin
    for bad_origin in ("http://127.0.0.1:8080", "http://127.0.0.1", "https://evil.example", "null"):
        r_bad_origin = client.patch(
            "/api/desktop/erp/school/settings",
            json={"tagline": "Forged"},
            headers={"X-CSRF-Token": TEST_CSRF_TOKEN, "Origin": bad_origin},
        )
        assert r_bad_origin.status_code == 403
        assert r_bad_origin.get_json()["error"]["code"] == "LOOPBACK_ORIGIN_REQUIRED"

    # 3. Valid Origin + CSRF succeeds
    with patch("requests.patch", return_value=_erp_ok({"settings": {"tagline": "Clean"}})):
        r_ok = client.patch(
            "/api/desktop/erp/school/settings",
            json={"tagline": "Clean"},
            headers=CSRF_HEADERS,
        )
        assert r_ok.status_code == 200


def test_existing_face_attendance_compatibility(client):
    with client.session_transaction() as sess:
        sess["admin_jwt"] = SECRET_LEGACY_JWT
        sess["role"] = "QR_OPERATOR"
        sess["school_id"] = SCHOOL_A
        sess["admin_user"] = {"username": "qr_op", "full_name": "QR Operator", "role": "QR_OPERATOR"}

    with patch("requests.get", return_value=FakeHTTPResponse(200, {"embeddings": []})):
        res = client.get("/face")
        assert res.status_code == 200
        assert b"Face Attendance" in res.data
