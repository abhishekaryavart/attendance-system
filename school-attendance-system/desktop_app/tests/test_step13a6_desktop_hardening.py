"""Focused Step 13A.6 Desktop Integration & Security Hardening Verification Tests."""

from __future__ import annotations

import os
import pathlib
import re
import time
from unittest.mock import patch

import pytest

from desktop_app.main import app as desktop_app

ROOT_DIR = pathlib.Path(__file__).resolve().parents[2]
SCHOOL_A = "00000000-0000-0000-0000-000000000001"
UUID_1 = "11111111-1111-1111-1111-111111111111"
TEST_CSRF = "step13a6-csrf-token-8833"
CSRF_HDRS = {"X-CSRF-Token": TEST_CSRF, "Origin": "http://127.0.0.1:5050"}


@pytest.fixture
def client():
    desktop_app.config["TESTING"] = True
    desktop_app.config["SECRET_KEY"] = "step13a6-test-secret"
    with desktop_app.test_client() as c:
        yield c


def _set_unready_admin(client, *, readiness: dict):
    with client.session_transaction() as sess:
        sess.clear()
        sess["admin_jwt"] = "MOCK-LEGACY-JWT"
        sess["erp_jwt"] = "MOCK-ERP-JWT"
        sess["erp_exp"] = time.time() + 600
        sess["auth_source"] = "LEGACY_EXCHANGE"
        sess["role"] = "TEACHER_ADMIN"
        sess["school_id"] = SCHOOL_A
        sess["admin_user"] = {"id": UUID_1, "username": "principal", "role": "TEACHER_ADMIN"}
        sess["_desktop_csrf_token"] = TEST_CSRF
        sess["erp_readiness"] = readiness
        sess["erp_readiness_fetched_at"] = time.time()
        sess["erp_access"] = {"school_id": SCHOOL_A, "subscriptions": {"ERP": {"is_valid": True}}, "modules": {}}
        sess["erp_access_fetched_at"] = time.time()


def test_all_template_desktop_urls_match_flask_url_map_and_no_gateway_code():
    rules = []
    for r in desktop_app.url_map.iter_rules():
        pat = "^" + re.sub(r"<[^>]+>", r"[^/]+", r.rule) + "$"
        rules.append(re.compile(pat))

    for tf in sorted((ROOT_DIR / "desktop_app" / "templates").glob("*.html")):
        txt = tf.read_text(encoding="utf-8")
        # Normalize template literal expressions cleanly including encodeURIComponent(...)
        cleaned = re.sub(r"\$\{[^}]+\}", "11111111-1111-1111-1111-111111111111", txt)
        for raw_url in set(re.findall(r"(/api/desktop/erp/[A-Za-z0-9_/-]+)", cleaned)):
            norm = raw_url.rstrip("/")
            assert any(rx.match(norm) for rx in rules), f"Unmatched desktop URL {raw_url} in {tf.name}"

    forbidden_gateway = ("razorpay", "cashfree", "phonepe", "paytm", "checkout.stripe.com")
    for p in list((ROOT_DIR / "desktop_app").glob("*.py")) + list((ROOT_DIR / "desktop_app" / "templates").glob("*.html")) + [ROOT_DIR / "desktop_app" / "static" / "js" / "erp_documents.js"]:
        lowered = p.read_text(encoding="utf-8", errors="replace").lower()
        for tok in forbidden_gateway:
            assert tok not in lowered, f"Forbidden payment gateway token '{tok}' in {p.name}"


def test_migration_020_021_fail_closed_when_readiness_unavailable_or_incomplete(client):
    # Test both completely unreachable readiness and ready=False despite applied_migrations>=21
    for bad_state in (
        {"reachable": False, "ready": False, "applied_migrations": 0, "migration_020_applied": False, "migration_021_applied": False},
        {"reachable": True, "ready": False, "applied_migrations": 21, "migration_020_applied": True, "migration_021_applied": True},
    ):
        _set_unready_admin(client, readiness=bad_state)
        with patch("requests.get", side_effect=AssertionError("Must fail closed locally")), patch(
            "requests.post", side_effect=AssertionError("Must fail closed locally")
        ), patch("requests.patch", side_effect=AssertionError("Must fail closed locally")):
            r_020 = client.patch(
                "/api/desktop/erp/school/settings/report-branding",
                json={"show_website": True},
                headers=CSRF_HDRS,
            )
            assert r_020.status_code == 409
            assert r_020.get_json()["error"]["code"] == "MIGRATION_020_NOT_ACTIVATED"

            r_mob = client.get("/api/desktop/erp/mobile-devices")
            assert r_mob.status_code == 503
            assert r_mob.get_json()["error"]["code"] == "MIGRATION_021_STAGED"

            r_tr = client.post(
                "/api/desktop/erp/transport/assignments",
                json={"student_id": UUID_1},
                headers=CSRF_HDRS,
            )
            assert r_tr.status_code == 409
            assert r_tr.get_json()["error"]["code"] == "MIGRATION_021_REQUIRED"

    # Cashier UUID validation
    bad_cashier = client.patch("/api/desktop/erp/school/cashiers/not-a-uuid", json={"full_name": "X"}, headers=CSRF_HDRS)
    assert bad_cashier.status_code == 400
    assert bad_cashier.get_json()["error"]["code"] == "INVALID_IDENTIFIER"


def test_xss_escaping_and_bundle_assets_and_spec_inventory():
    main_js = (ROOT_DIR / "desktop_app" / "static" / "js" / "main.js").read_text(encoding="utf-8")
    docs_js = (ROOT_DIR / "desktop_app" / "static" / "js" / "erp_documents.js").read_text(encoding="utf-8")
    assert "window.escHtml" in main_js
    assert "_setupDesktopCsrfFetch" in main_js
    assert "exportAdmitCardPDF" in docs_js
    assert "exportReportCardPDF" in docs_js
    assert "exportInvoicePDF" in docs_js
    assert "exportReceiptPDF" in docs_js

    for tpl in (
        "erp_academics.html",
        "erp_students.html",
        "erp_student_attendance.html",
        "erp_communication.html",
        "erp_billing.html",
        "erp_payments.html",
        "erp_exams.html",
        "erp_transport.html",
        "erp_reports.html",
    ):
        txt = (ROOT_DIR / "desktop_app" / "templates" / tpl).read_text(encoding="utf-8")
        assert "escHtml" in txt, f"Expected HTML escaping helper in {tpl}"

    # Verify bundled offline JS assets required for desktop PDF/Excel/Charts exist
    for js_asset in ("jspdf.umd.min.js", "jspdf.plugin.autotable.min.js", "xlsx.full.min.js", "chart.min.js", "qrcode.min.js", "erp_documents.js", "export_helper.js", "main.js"):
        ap = ROOT_DIR / "desktop_app" / "static" / "js" / js_asset
        assert ap.exists() and ap.stat().st_size > 500

    # Verify spec contains datas tuples for templates & static & output EXE path expectation
    spec = (ROOT_DIR / "AttendanceSystem.spec").read_text(encoding="utf-8")
    assert "'desktop_app', 'templates'" in spec
    assert "'desktop_app', 'static'" in spec
    assert "name='AttendanceSystem'" in spec
