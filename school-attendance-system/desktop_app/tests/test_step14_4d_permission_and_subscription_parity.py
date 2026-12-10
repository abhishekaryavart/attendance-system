"""Step 14.4D offline parity & regression tests: desktop permissions & platform subscription/refresh flow."""

from __future__ import annotations

import importlib.util
import os
import sys
import types
from unittest.mock import patch

import pytest

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
ERP_BACKEND_DIR = os.path.join(ROOT_DIR, "erp_backend")
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)


def _load_backend_role_permissions() -> dict[str, frozenset[str]]:
    """Load erp_backend/app/auth/permissions.py directly without importing DB/psycopg2 runtime."""
    app_pkg = types.ModuleType("app")
    app_pkg.__path__ = [os.path.join(ERP_BACKEND_DIR, "app")]
    utils_pkg = types.ModuleType("app.utils")
    utils_pkg.__path__ = [os.path.join(ERP_BACKEND_DIR, "app", "utils")]
    auth_pkg = types.ModuleType("app.auth")
    auth_pkg.__path__ = [os.path.join(ERP_BACKEND_DIR, "app", "auth")]

    def _exec(mod_name: str, rel_path: str):
        spec = importlib.util.spec_from_file_location(mod_name, os.path.join(ERP_BACKEND_DIR, rel_path))
        mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
        sys.modules[mod_name] = mod
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        return mod

    saved = {k: sys.modules.get(k) for k in ("app", "app.utils", "app.utils.exceptions", "app.auth", "app.auth.permissions")}
    try:
        sys.modules["app"] = app_pkg
        sys.modules["app.utils"] = utils_pkg
        sys.modules["app.auth"] = auth_pkg
        _exec("app.utils.exceptions", os.path.join("app", "utils", "exceptions.py"))
        perm_mod = _exec("app.auth.permissions", os.path.join("app", "auth", "permissions.py"))
        return dict(perm_mod.ROLE_PERMISSIONS)
    finally:
        for k, orig in saved.items():
            if orig is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = orig


ROLE_PERMISSIONS = _load_backend_role_permissions()
from desktop_app.erp_client import (  # noqa: E402
    ACTIVE_ERP_WORKSPACES,
    MOBILE_ONLY_DESKTOP_EXCLUDED,
    ROLE_DESKTOP_PERMISSIONS,
)
from desktop_app.main import app as desktop_app  # noqa: E402

SCHOOL_ID = "22222222-2222-2222-2222-222222222222"


@pytest.fixture()
def client():
    desktop_app.config["TESTING"] = True
    with desktop_app.test_client() as c:
        yield c


def _make_access(*, erp_valid: bool = True) -> dict:
    return {
        "school": {"id": SCHOOL_ID, "school_code": "ES5-1002", "school_name": "Staging ES5-1002", "status": "ACTIVE"},
        "subscriptions": {
            "ATTENDANCE": {"is_valid": True, "effective_status": "ACTIVE"},
            "ERP": {"is_valid": erp_valid, "effective_status": "ACTIVE" if erp_valid else "NOT_STARTED", "plan_name": "Std"},
        },
        "modules": {
            mk: {
                "module_key": mk,
                "subscription_scope": "SHARED" if mk in ("SCHOOL", "STAFF", "FILES") else "ERP",
                "domain_availability": {"ATTENDANCE": True, "ERP": erp_valid},
                "effective_enabled": erp_valid,
            }
            for mk in ("SCHOOL", "STAFF", "ADMISSION", "STUDENTS", "BILLING", "PAYMENTS", "EXAMS", "ADMIT_CARDS", "TRANSPORT", "COMMUNICATION", "REPORTS", "STUDENT_ATTENDANCE")
        },
        "features": {},
    }


def test_desktop_and_backend_permission_parity_and_mobile_write_exclusion():
    expected_roles = ("TEACHER_ADMIN", "TEACHER", "CASHIER", "QR_OPERATOR", "QR_STAFF")
    assert tuple(ROLE_DESKTOP_PERMISSIONS.keys()) == expected_roles

    for role in expected_roles:
        expected = ROLE_PERMISSIONS[role] - MOBILE_ONLY_DESKTOP_EXCLUDED
        assert ROLE_DESKTOP_PERMISSIONS[role] == expected, f"Permission drift for role={role}"

    # Mobile-only attendance marking/correction MUST NEVER be granted to desktop roles
    for role, perms in ROLE_DESKTOP_PERMISSIONS.items():
        assert "attendance:student:mark" not in perms
        assert "attendance:student:correct" not in perms
        assert "attendance:mobile_devices:register" not in perms

    # Unsupported non-desktop roles are never in ROLE_DESKTOP_PERMISSIONS
    for unsupported in ("TRANSPORT_MANAGER", "ACCOUNTANT", "LIBRARIAN", "SUPER_ADMIN"):
        assert unsupported not in ROLE_DESKTOP_PERMISSIONS

    # Every nav permission string is a real backend TEACHER_ADMIN permission
    for meta in ACTIVE_ERP_WORKSPACES.values():
        assert any(p in ROLE_PERMISSIONS["TEACHER_ADMIN"] for p in meta["required_any_perm"])


def test_teacher_admin_sees_admissions_guardians_import_promotion_billing_and_payments(client):
    with client.session_transaction() as sess:
        sess["admin_jwt"] = "legacy-adm"
        sess["erp_jwt"] = "erp-adm"
        sess["erp_exp"] = 9999999999.0
        sess["auth_source"] = "LEGACY_EXCHANGE"
        sess["role"] = "TEACHER_ADMIN"
        sess["school_id"] = SCHOOL_ID
        sess["admin_user"] = {"full_name": "Admin User", "role": "TEACHER_ADMIN"}
        sess["erp_access"] = _make_access(erp_valid=True)
        sess["erp_access_fetched_at"] = 9999999999.0

    with patch("desktop_app.erp_routes.erp_client.fetch_readiness", return_value={"ready": True, "applied_migrations": 19, "migration_020_applied": True, "migration_021_applied": False}):
        stu_html = client.get("/erp/students").get_data(as_text=True)
        assert "New Admission Application" in stu_html
        assert "Guardians" in stu_html
        assert "Bulk Import" in stu_html
        assert "Annual Promotion" in stu_html

        bill_html = client.get("/erp/billing").get_data(as_text=True)
        assert '"heads_write": true' in bill_html
        assert '"invoices_bulk": true' in bill_html
        assert '"invoices_void": true' in bill_html

        pay_html = client.get("/erp/payments").get_data(as_text=True)
        assert '"collect": true' in pay_html
        assert '"refund_approve": true' in pay_html
        assert '"reversal_manage": true' in pay_html


def test_teacher_and_cashier_restrictions_enforced_in_desktop_views(client):
    # Teacher: allowed exams marks write, denied admissions/billing/payments/notice management
    with client.session_transaction() as sess:
        sess["admin_jwt"] = "legacy-tch"
        sess["erp_jwt"] = "erp-tch"
        sess["erp_exp"] = 9999999999.0
        sess["auth_source"] = "LEGACY_EXCHANGE"
        sess["role"] = "TEACHER"
        sess["school_id"] = SCHOOL_ID
        sess["erp_access"] = _make_access(erp_valid=True)
        sess["erp_access_fetched_at"] = 9999999999.0

    with patch("desktop_app.erp_routes.erp_client.fetch_readiness", return_value={"ready": True, "applied_migrations": 19}):
        assert client.get("/erp/billing").status_code == 403
        assert client.get("/erp/payments").status_code == 403
        assert client.get("/erp/platform").status_code == 403
        ex_html = client.get("/erp/exams").get_data(as_text=True)
        assert "Save Marks" in ex_html
        assert "Publish Results" not in ex_html
        assert "Issue Admit Card" not in ex_html
        comm_html = client.get("/erp/communication").get_data(as_text=True)
        assert "const CAN_MANAGE = false;" in comm_html

    # Cashier: allowed invoice generate & payment collect & refund request; denied invoice void & refund approve & reversal & admissions
    with client.session_transaction() as sess:
        sess.clear()
        sess["erp_jwt"] = "erp-csh"
        sess["erp_exp"] = 9999999999.0
        sess["auth_source"] = "ERP_CASHIER"
        sess["role"] = "CASHIER"
        sess["school_id"] = SCHOOL_ID
        sess["erp_access"] = _make_access(erp_valid=True)
        sess["erp_access_fetched_at"] = 9999999999.0

    with patch("desktop_app.erp_routes.erp_client.fetch_readiness", return_value={"ready": True, "applied_migrations": 19}):
        bill_html = client.get("/erp/billing").get_data(as_text=True)
        assert '"invoices_generate": true' in bill_html
        assert '"invoices_void": false' in bill_html
        assert '"heads_write": false' in bill_html

        pay_html = client.get("/erp/payments").get_data(as_text=True)
        assert '"collect": true' in pay_html
        assert '"refund_request": true' in pay_html
        assert '"refund_approve": false' in pay_html
        assert '"reversal_manage": false' in pay_html
        assert '"closings_submit": true' in pay_html
        assert '"closings_approve": false' in pay_html


def test_platform_uuid_validation_refresh_endpoint_and_template_controls(client):
    with client.session_transaction() as sess:
        sess["role"] = "SUPER_ADMIN"
        sess["school_id"] = None
        sess["admin_jwt"] = "legacy-sa"
        sess["erp_platform_jwt"] = "plat-jwt"
        sess["erp_platform_exp"] = 9999999999.0
        sess["_desktop_csrf_token"] = "csrf-144d"

    # Rejects invalid school_id / subscription_id cleanly before calling backend
    bad_sch = client.get("/api/desktop/erp/platform/schools/not-a-uuid/subscriptions")
    assert bad_sch.status_code == 400
    bad_sub = client.patch(
        f"/api/desktop/erp/platform/schools/{SCHOOL_ID}/subscriptions/bad-sub-id",
        json={"status": "ACTIVE"},
        headers={"X-CSRF-Token": "csrf-144d"},
    )
    assert bad_sub.status_code == 400

    # Refresh effective access endpoint clears/reloads school entitlements cleanly
    with client.session_transaction() as sess:
        sess.clear()
        sess["role"] = "TEACHER_ADMIN"
        sess["school_id"] = SCHOOL_ID
        sess["admin_jwt"] = "legacy-adm"
        sess["erp_jwt"] = "erp-adm"
        sess["erp_exp"] = 9999999999.0
        sess["auth_source"] = "LEGACY_EXCHANGE"
        sess["_desktop_csrf_token"] = "csrf-144d"

    with patch(
        "desktop_app.erp_routes.erp_client.request",
        return_value={"ok": True, "status_code": 200, "data": _make_access(erp_valid=True), "error": None},
    ) as mock_req:
        ref = client.post("/api/desktop/erp/effective-access/refresh", headers={"X-CSRF-Token": "csrf-144d"})
        assert ref.status_code == 200
        assert ref.get_json()["data"]["erp_subscription_valid"] is True
        mock_req.assert_called_once_with("GET", "/api/erp/school/effective-access", scope="school")

    # Confirm platform UI exposes Extend, Renew, Edit / Manage, Billing Cycle, Amount, Auto Renew
    plat_path = os.path.join(ROOT_DIR, "desktop_app", "templates", "erp_platform.html")
    with open(plat_path, encoding="utf-8") as f:
        plat = f.read()
    for token in ("startEditSubscription", "startRenewSubscription", "extendEndDateDays", "sub_billing_cycle", "sub_amount", "sub_auto_renew", "remaining_days"):
        assert token in plat
