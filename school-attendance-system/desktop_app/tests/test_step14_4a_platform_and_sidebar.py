"""Step 14.4A targeted desktop tests: subscription edit/toast/sanitization & Teacher Admin sidebar visibility."""

from __future__ import annotations

import os
import sys
import uuid
from unittest.mock import patch

import pytest

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from desktop_app.main import app as desktop_app  # noqa: E402
from desktop_app.erp_client import sanitize_client_error_message  # noqa: E402

SCHOOL_ID = "22222222-2222-2222-2222-222222222222"


@pytest.fixture()
def client():
    desktop_app.config["TESTING"] = True
    with desktop_app.test_client() as c:
        yield c


def _effective_access(*, erp_valid: bool, billing_on: bool = True) -> dict:
    return {
        "school": {"id": SCHOOL_ID, "school_code": "ES5-1002", "school_name": "Staging ES5-1002", "status": "ACTIVE"},
        "subscriptions": {
            "ATTENDANCE": {"is_valid": True, "effective_status": "ACTIVE"},
            "ERP": {
                "is_valid": erp_valid,
                "effective_status": "ACTIVE" if erp_valid else "NOT_STARTED",
                "effective_state_label": "ACTIVE" if erp_valid else "NOT YET STARTED",
                "plan_name": "Phase 1 Standard",
            },
        },
        "modules": {
            "SCHOOL": {"module_key": "SCHOOL", "subscription_scope": "SHARED", "domain_availability": {"ATTENDANCE": True, "ERP": erp_valid}, "effective_enabled": True},
            "STAFF": {"module_key": "STAFF", "subscription_scope": "SHARED", "domain_availability": {"ATTENDANCE": True, "ERP": erp_valid}, "effective_enabled": True},
            "BILLING": {"module_key": "BILLING", "subscription_scope": "ERP", "effective_enabled": erp_valid and billing_on},
            "PAYMENTS": {"module_key": "PAYMENTS", "subscription_scope": "ERP", "effective_enabled": erp_valid},
        },
        "features": {},
    }


def test_teacher_admin_login_refreshes_effective_access_and_renders_sidebar_modules(client):
    user = {"id": "33333333-3333-3333-3333-333333333333", "role": "TEACHER_ADMIN", "school_id": SCHOOL_ID, "full_name": "Admin ES5-1002"}

    def fake_request(method, url, **kwargs):
        class _Resp:
            def __init__(self, status, payload):
                self.status_code = status
                self._payload = payload
                self.headers = {}

            def json(self):
                return self._payload

        if url.endswith("/api/admin/login"):
            return _Resp(200, {"token": "legacy-tok", "user": user})
        if url.endswith("/api/erp/auth/exchange"):
            return _Resp(
                200,
                {
                    "success": True,
                    "data": {
                        "access_token": "erp-jwt-1",
                        "expires_in": 900,
                        "identity": {
                            "user_id": user["id"],
                            "school_id": SCHOOL_ID,
                            "school_code": "ES5-1002",
                            "identity_type": "LEGACY_STAFF",
                            "role": "TEACHER_ADMIN",
                            "session_channel": "STANDARD",
                        },
                    },
                },
            )
        if url.endswith("/api/erp/school/effective-access"):
            return _Resp(200, {"success": True, "data": _effective_access(erp_valid=True, billing_on=True)})
        if url.endswith("/api/erp/ready"):
            return _Resp(200, {"success": True, "data": {"status": "ready", "applied_migrations": 19}})
        if "/api/admin/attendance/summary" in url:
            return _Resp(200, {"summary": {"total_teachers": 5, "present": 4, "absent": 1}})
        if "/api/reports/daily" in url:
            return _Resp(200, {"records": []})
        if url.endswith("/api/erp/school/dashboard"):
            return _Resp(200, {"success": True, "data": {"widgets": {}, "school_code": "ES5-1002"}})
        return _Resp(404, {})

    with patch("desktop_app.main.requests.post", side_effect=lambda u, **kw: fake_request("POST", u, **kw)), patch(
        "desktop_app.main.requests.get", side_effect=lambda u, **kw: fake_request("GET", u, **kw)
    ), patch("desktop_app.erp_client.requests.post", side_effect=lambda u, **kw: fake_request("POST", u, **kw)), patch(
        "desktop_app.erp_client.requests.get", side_effect=lambda u, **kw: fake_request("GET", u, **kw)
    ):
        resp = client.post("/login", data={"username": "ES5-1002-ADM", "password": "pw"}, follow_redirects=True)
        html = resp.get_data(as_text=True)
        assert resp.status_code == 200
        assert "/erp/academics" in html
        assert "/erp/billing" in html
        assert "/erp/payments" in html
        assert "Teachers Directory" in html


def test_platform_proxy_patch_and_error_sanitization(client):
    with client.session_transaction() as sess:
        sess["role"] = "SUPER_ADMIN"
        sess["school_id"] = None
        sess["admin_jwt"] = "legacy-sa"
        sess["erp_platform_jwt"] = "plat-jwt"
        sess["erp_platform_exp"] = 9999999999.0
        sess["_desktop_csrf_token"] = "csrf-144a"

    sub_id = str(uuid.uuid4())
    with patch(
        "desktop_app.erp_routes.erp_client.request",
        return_value={
            "ok": False,
            "status_code": 409,
            "data": None,
            "error": {"code": "DUPLICATE_RECORD", "message": "Duplicate resource violates unique constraint (uq_school_active_subscription_scope)."},
        },
    ):
        res = client.post(
            f"/api/desktop/erp/platform/schools/{SCHOOL_ID}/subscriptions",
            json={"subscription_scope": "ERP"},
            headers={"X-CSRF-Token": "csrf-144a"},
        )
        assert res.status_code == 409
        err_msg = res.get_json()["error"]["message"]
        assert "uq_school_active_subscription_scope" not in err_msg
        assert "active subscription already exists" in err_msg.lower()

    assert "uq_school_active_subscription_scope" not in sanitize_client_error_message(
        "violates unique constraint (uq_school_active_subscription_scope)"
    )

    with patch(
        "desktop_app.erp_routes.erp_client.request",
        return_value={"ok": True, "status_code": 200, "data": {"subscription": {"id": sub_id}}, "message": "Updated"},
    ):
        patch_res = client.patch(
            f"/api/desktop/erp/platform/schools/{SCHOOL_ID}/subscriptions/{sub_id}",
            json={"starts_at": "2026-12-10", "timezone": "Asia/Kolkata"},
            headers={"X-CSRF-Token": "csrf-144a"},
        )
        assert patch_res.status_code == 200
        assert patch_res.get_json()["success"] is True


def test_platform_template_and_main_js_contain_toast_edit_and_ist_date_helpers():
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    with open(os.path.join(root, "templates", "erp_platform.html"), encoding="utf-8") as f:
        plat_html = f.read()
    with open(os.path.join(root, "static", "js", "main.js"), encoding="utf-8") as f:
        main_js = f.read()

    assert "startEditSubscription" in plat_html
    assert "Edit / Manage" in plat_html
    assert "Asia/Kolkata" in plat_html
    assert "NOT YET STARTED" in plat_html
    assert "GRACE PERIOD" in plat_html
    assert "T00:00:00Z" not in plat_html

    assert "window.showToast" in main_js
    assert "4000" in main_js
    assert "indicpro-toast-success" in main_js
    assert "indicpro-toast-error" in main_js
    assert "window.showConfirmDialog" in main_js
    assert "window.sanitizeUiErrorMessage" in main_js
