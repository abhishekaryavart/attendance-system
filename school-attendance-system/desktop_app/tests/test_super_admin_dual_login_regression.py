"""Regression tests restoring the unified Attendance + ERP Super Admin dual-login workflow."""

from __future__ import annotations

import os
import sys
import time
from unittest.mock import patch

import pytest

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from desktop_app.main import app as desktop_app  # noqa: E402

SCHOOL_UUID = "99999999-9999-4999-8999-999999991021"
LEGACY_SA_JWT = "legacy-superadmin-jwt-secret"
ERP_SA_JWT = "erp-platform-superadmin-jwt-secret"

ATTENDANCE_SA_NAV_LABELS = (
    "Dashboard",
    "School Management",
    "ERP Platform Console",
    "QR Code Display",
    "Teachers Directory",
    "Attendance Reports",
    "Notifications",
    "Audit",
    "System Settings",
    "Change Password",
)


class _FakeResp:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


def _erp_ok(data: dict, status_code: int = 200) -> _FakeResp:
    return _FakeResp(status_code, {"success": True, "data": data, "message": "OK", "error": None})


@pytest.fixture()
def client():
    desktop_app.config["TESTING"] = True
    with desktop_app.test_client() as c:
        yield c


def _make_fake_http():
    revoked_tokens: list[str] = []

    def fake_post(url: str, **kwargs):
        body = kwargs.get("json") or {}
        if url.endswith("/api/admin/login"):
            if body.get("username") == "prod_attendance_sa" and body.get("password") == "ValidAttPass!":
                return _FakeResp(
                    200,
                    {
                        "token": LEGACY_SA_JWT,
                        "user": {
                            "id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                            "username": "prod_attendance_sa",
                            "full_name": "Attendance Super Admin",
                            "role": "SUPER_ADMIN",
                            "school_id": None,
                        },
                    },
                )
            if body.get("username") == "school_ta":
                return _FakeResp(
                    200,
                    {
                        "token": "ta-jwt",
                        "user": {
                            "id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
                            "username": "school_ta",
                            "full_name": "Teacher Admin",
                            "role": "TEACHER_ADMIN",
                            "school_id": SCHOOL_UUID,
                        },
                    },
                )
            return _FakeResp(401, {"error": "invalid_credentials", "message": "Invalid username or password."})

        if url.endswith("/api/erp/auth/cashier/login"):
            return _FakeResp(
                401,
                {
                    "success": False,
                    "data": None,
                    "error": {"code": "INVALID_CREDENTIALS", "message": "Not a cashier account."},
                },
            )

        if url.endswith("/api/erp/auth/super-admin/login"):
            if body.get("username") == "erp_admin" and body.get("password") == "ValidErpPass!":
                return _erp_ok(
                    {
                        "access_token": ERP_SA_JWT,
                        "token_type": "Bearer",
                        "expires_in": 900,
                        "identity": {
                            "user_id": "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
                            "user_code": "erp_admin",
                            "full_name": "IndicPro ERP Platform Admin",
                            "identity_type": "PLATFORM_SUPER_ADMIN",
                            "role": "SUPER_ADMIN",
                            "school_id": None,
                        },
                    }
                )
            return _FakeResp(
                401,
                {
                    "success": False,
                    "data": None,
                    "error": {"code": "INVALID_CREDENTIALS", "message": "Invalid ERP platform credentials."},
                },
            )

        if url.endswith("/api/erp/auth/logout"):
            auth_hdr = (kwargs.get("headers") or {}).get("Authorization", "")
            revoked_tokens.append(auth_hdr)
            return _erp_ok({"revoked": True})

        if url.endswith(f"/api/erp/platform/schools/{SCHOOL_UUID}/onboard"):
            return _erp_ok(
                {
                    "school": {"id": SCHOOL_UUID, "school_code": "ISCH-1021", "school_name": "Indic School 1021"},
                    "staff_sync": {"inserted": 3, "updated": 0},
                },
                status_code=201,
            )

        raise AssertionError(f"Unexpected POST {url}")

    def fake_get(url: str, **kwargs):
        if url.endswith("/api/erp/ready"):
            return _erp_ok({"status": "ready", "applied_migrations": 21})
        if "/api/schools" in url:
            return _FakeResp(
                200,
                {
                    "schools": [
                        {
                            "id": SCHOOL_UUID,
                            "school_name": "Indic School 1021",
                            "school_code": "ISCH-1021",
                            "status": "ACTIVE",
                        }
                    ]
                },
            )
        if "/api/admin/attendance/summary" in url:
            return _FakeResp(200, {"summary": {"total_teachers": 12, "present": 10, "late_in": 1, "absent": 1}})
        if "/api/reports/daily" in url:
            return _FakeResp(200, {"records": []})
        if url.endswith("/api/erp/platform/summary"):
            return _erp_ok(
                {
                    "active_schools": 1,
                    "total_non_test_schools": 1,
                    "active_students": 120,
                    "active_staff": 14,
                    "excluded_test_schools_count": 7,
                }
            )
        if url.endswith("/api/erp/platform/catalog"):
            return _erp_ok({"modules": [], "features": []})
        if "/api/erp/platform/audit-logs" in url:
            return _erp_ok({"logs": []})
        raise AssertionError(f"Unexpected GET {url}")

    return fake_post, fake_get, revoked_tokens


def test_nested_dual_login_preserves_attendance_menus_and_school_dropdown(client):
    fake_post, fake_get, revoked_tokens = _make_fake_http()

    with patch("requests.post", side_effect=fake_post), patch("requests.get", side_effect=fake_get):
        # Step 1 & 2: Genuine Attendance SUPER_ADMIN login
        login_res = client.post(
            "/login",
            data={"username": "prod_attendance_sa", "password": "ValidAttPass!"},
            follow_redirects=False,
        )
        assert login_res.status_code == 302
        assert login_res.headers["Location"] == "/schools"

        with client.session_transaction() as sess:
            assert sess["admin_jwt"] == LEGACY_SA_JWT
            assert sess["role"] == "SUPER_ADMIN"
            assert sess.get("school_id") is None
            assert "erp_platform_jwt" not in sess

        # Step 3: Full Attendance Super Admin dashboard & School Management render all menus
        schools_res = client.get("/schools")
        assert schools_res.status_code == 200
        schools_html = schools_res.get_data(as_text=True)
        for label in ATTENDANCE_SA_NAV_LABELS:
            assert label in schools_html
        assert "Indic School 1021" in schools_html

        dash_res = client.get("/")
        assert dash_res.status_code == 200
        dash_html = dash_res.get_data(as_text=True)
        assert "ERP Platform Console" in dash_html

        # Step 4: Open /erp/platform -> nested ERP Platform auth card shown WITHOUT losing Attendance menus
        plat_locked = client.get("/erp/platform")
        assert plat_locked.status_code == 200
        plat_locked_html = plat_locked.get_data(as_text=True)
        assert "Authenticate ERP Platform Session" in plat_locked_html
        assert 'value="prod_attendance_sa"' not in plat_locked_html
        for label in ATTENDANCE_SA_NAV_LABELS:
            assert label in plat_locked_html

        with client.session_transaction() as sess:
            csrf_token = sess["_desktop_csrf_token"]

        # Step 5: Authenticate separate erp_admin inside /erp/platform/auth
        unlock_res = client.post(
            "/erp/platform/auth",
            data={"username": "erp_admin", "password": "ValidErpPass!", "_csrf_token": csrf_token},
            follow_redirects=False,
        )
        assert unlock_res.status_code == 302
        assert unlock_res.headers["Location"] == "/erp/platform"

        with client.session_transaction() as sess:
            assert sess["admin_jwt"] == LEGACY_SA_JWT
            assert sess["erp_platform_jwt"] == ERP_SA_JWT
            assert sess["erp_platform_identity"]["full_name"] == "IndicPro ERP Platform Admin"

        # Step 6: Full Attendance menus + verified ERP identity + School Registry dropdown (no visible manual UUID)
        plat_open = client.get("/erp/platform")
        assert plat_open.status_code == 200
        plat_open_html = plat_open.get_data(as_text=True)
        for label in ATTENDANCE_SA_NAV_LABELS:
            assert label in plat_open_html
        assert "Verified ERP Admin: IndicPro ERP Platform Admin (erp_admin)" in plat_open_html
        assert 'id="plat_school_select"' in plat_open_html
        assert "Indic School 1021 (ISCH-1021 · ACTIVE)" in plat_open_html
        assert '<input type="hidden" id="plat_school_id"' in plat_open_html
        assert "Target School UUID" not in plat_open_html
        assert "Sync &amp; Onboard School to ERP" in plat_open_html

        # Onboard selected school via dropdown UUID proxy
        onb_res = client.post(
            f"/api/desktop/erp/platform/schools/{SCHOOL_UUID}/onboard",
            json={},
            headers={"X-CSRF-Token": csrf_token},
        )
        assert onb_res.status_code == 201
        assert onb_res.get_json()["data"]["school"]["school_code"] == "ISCH-1021"

        # Step 7: ERP Platform sign-out preserves Attendance Super Admin session & menus
        erp_logout_res = client.post(
            "/erp/platform/logout",
            data={"_csrf_token": csrf_token},
            follow_redirects=False,
        )
        assert erp_logout_res.status_code == 302
        assert erp_logout_res.headers["Location"] == "/erp/platform"
        assert f"Bearer {ERP_SA_JWT}" in revoked_tokens

        with client.session_transaction() as sess:
            assert "erp_platform_jwt" not in sess
            assert sess["admin_jwt"] == LEGACY_SA_JWT
            assert sess["role"] == "SUPER_ADMIN"

        assert client.get("/schools").status_code == 200

        # Step 8: Main desktop /logout clears both sessions
        full_logout = client.get("/logout", follow_redirects=False)
        assert full_logout.status_code == 302
        assert full_logout.headers["Location"] == "/login"
        with client.session_transaction() as sess:
            assert "admin_jwt" not in sess
            assert "erp_platform_jwt" not in sess


def test_erp_only_session_fails_closed_on_legacy_routes_and_allows_explicit_attendance_unlock(client):
    fake_post, fake_get, _ = _make_fake_http()

    with patch("requests.post", side_effect=fake_post), patch("requests.get", side_effect=fake_get):
        # Direct ERP-only login via /login creates strictly isolated ERP_PLATFORM session without admin_jwt
        login_res = client.post(
            "/login",
            data={"username": "erp_admin", "password": "ValidErpPass!"},
            follow_redirects=False,
        )
        assert login_res.status_code == 302
        assert login_res.headers["Location"] == "/erp/platform"

        # Legacy Attendance pages and APIs MUST reject ERP-only session with 403 (fail closed)
        for path in ("/", "/schools", "/qr", "/teachers", "/reports", "/notifications", "/audit", "/settings", "/change-password"):
            assert client.get(path).status_code == 403
        assert client.post(f"/api/desktop/schools/{SCHOOL_UUID}/approve").status_code == 403

        # Platform console informs user explicitly and offers Attendance Super Admin unlock
        plat_res = client.get("/erp/platform")
        assert plat_res.status_code == 200
        plat_html = plat_res.get_data(as_text=True)
        assert "Attendance Super Admin Session Not Active (ERP-Only Login)" in plat_html
        assert "/erp/platform/legacy-auth" in plat_html
        assert "Unlock Attendance Menus" in plat_html

        with client.session_transaction() as sess:
            csrf_token = sess["_desktop_csrf_token"]

        # School-level TEACHER_ADMIN cannot unlock platform Attendance session (rejected 403)
        non_sa_unlock = client.post(
            "/erp/platform/legacy-auth",
            data={"username": "school_ta", "password": "pw", "_csrf_token": csrf_token},
        )
        assert non_sa_unlock.status_code == 403
        with client.session_transaction() as sess:
            assert "admin_jwt" not in sess

        # Genuine Attendance SUPER_ADMIN unlocks Attendance menus + school dropdown while preserving ERP session
        sa_unlock = client.post(
            "/erp/platform/legacy-auth",
            data={"username": "prod_attendance_sa", "password": "ValidAttPass!", "_csrf_token": csrf_token},
            follow_redirects=False,
        )
        assert sa_unlock.status_code == 302
        assert sa_unlock.headers["Location"] == "/erp/platform"

        with client.session_transaction() as sess:
            assert sess["admin_jwt"] == LEGACY_SA_JWT
            assert sess["erp_platform_jwt"] == ERP_SA_JWT

        assert client.get("/schools").status_code == 200
        restored_html = client.get("/erp/platform").get_data(as_text=True)
        assert "Indic School 1021 (ISCH-1021 · ACTIVE)" in restored_html
        for label in ATTENDANCE_SA_NAV_LABELS:
            assert label in restored_html


def test_platform_endpoints_require_auth_and_csrf(client):
    assert client.get("/erp/platform", follow_redirects=False).status_code == 302
    assert client.post("/erp/platform/auth", data={"username": "erp_admin", "password": "x"}).status_code == 401
    assert client.post("/erp/platform/logout").status_code == 401
    assert client.post("/erp/platform/legacy-auth", data={"username": "sa", "password": "x"}).status_code == 401

    with client.session_transaction() as sess:
        sess["admin_jwt"] = LEGACY_SA_JWT
        sess["role"] = "SUPER_ADMIN"
        sess["school_id"] = None
        sess["_desktop_csrf_token"] = "csrf-ok"
        sess["erp_platform_jwt"] = ERP_SA_JWT
        sess["erp_platform_exp"] = time.time() + 600

    # Missing CSRF rejected 403
    assert client.post("/erp/platform/auth", data={"username": "erp_admin", "password": "x"}).status_code == 403
    assert client.post("/erp/platform/logout").status_code == 403
    assert client.post("/erp/platform/legacy-auth", data={"username": "sa", "password": "x"}).status_code == 403
