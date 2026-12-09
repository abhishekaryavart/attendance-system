"""Focused offline verification tests for Step 13A.4: Desktop Fee Management and Payments."""

from __future__ import annotations

import os
import sys
import time
from typing import Any
from unittest.mock import patch

import pytest

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from desktop_app.main import app as desktop_app  # noqa: E402

SCHOOL_A = "00000000-0000-0000-0000-000000000001"
UUID_1 = "11111111-1111-1111-1111-111111111111"
UUID_2 = "22222222-2222-2222-2222-222222222222"
UUID_3 = "33333333-3333-3333-3333-333333333333"
TEST_CSRF = "step13a4-csrf-token-5566"
CSRF_HDRS = {"X-CSRF-Token": TEST_CSRF, "Origin": "http://127.0.0.1:5050"}


class FakeResp:
    def __init__(self, status_code: int, json_data: Any = None, content: bytes = b"", headers: dict[str, str] | None = None):
        self.status_code = status_code
        self._json = json_data
        self.content = content
        self.headers = headers or {"Content-Type": "application/json"}
        self.text = str(json_data) if json_data is not None else ""

    def json(self):
        return self._json


def _ok(data: Any, status_code: int = 200) -> FakeResp:
    return FakeResp(status_code, {"success": True, "data": data, "message": "OK"})


def _set_role_session(client, role: str, *, erp_modules: tuple[str, ...] | None = None):
    mods = erp_modules or (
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
    mod_map = {
        k: {
            "module_key": k,
            "name": k,
            "subscription_scope": "SHARED" if k in ("SCHOOL", "STAFF", "FILES") else "ERP",
            "configured_enabled": True,
            "subscription_valid": True,
            "domain_availability": {"ATTENDANCE": True, "ERP": True},
            "effective_enabled": True,
            "blocked_reason": None,
        }
        for k in mods
    }
    with client.session_transaction() as sess:
        sess.clear()
        sess["admin_jwt"] = "MOCK-LEGACY-JWT"
        sess["erp_jwt"] = "MOCK-ERP-JWT"
        sess["erp_exp"] = time.time() + 600
        sess["auth_source"] = "CASHIER_NATIVE" if role == "CASHIER" else "LEGACY_EXCHANGE"
        sess["role"] = role
        sess["school_id"] = SCHOOL_A
        sess["admin_user"] = {"id": UUID_1, "username": role.lower(), "full_name": f"{role} User", "role": role}
        sess["_desktop_csrf_token"] = TEST_CSRF
        sess["erp_readiness"] = {"reachable": True, "ready": True, "applied_migrations": 19, "migration_020_applied": False, "migration_021_applied": False}
        sess["erp_readiness_fetched_at"] = time.time()
        sess["erp_access"] = {
            "school_id": SCHOOL_A,
            "subscriptions": {"ATTENDANCE": {"is_valid": True}, "ERP": {"is_valid": True, "effective_status": "ACTIVE"}},
            "modules": mod_map,
            "features": {},
        }
        sess["erp_access_fetched_at"] = time.time()


@pytest.fixture
def client():
    desktop_app.config["TESTING"] = True
    desktop_app.config["SECRET_KEY"] = "step13a4-test-secret"
    with desktop_app.test_client() as c:
        yield c


def test_fee_setup_structure_lifecycle_and_cashier_restrictions(client):
    _set_role_session(client, "TEACHER_ADMIN")
    page = client.get("/erp/billing")
    assert page.status_code == 200
    assert b"Fee Configuration &amp; Invoices" in page.data

    def fake_post(url: str, **kw):
        if url.endswith("/api/erp/billing/fee-heads"):
            return _ok({"fee_head": {"id": UUID_1, "code": "TUI", "name": "Tuition"}}, 201)
        if url.endswith("/api/erp/billing/fee-structures"):
            return _ok({"fee_structure": {"id": UUID_2, "status": "DRAFT", "version": 1}}, 201)
        if url.endswith(f"/api/erp/billing/fee-structures/{UUID_2}/activate"):
            return _ok({"fee_structure": {"id": UUID_2, "status": "ACTIVE"}})
        if url.endswith(f"/api/erp/billing/fee-structures/{UUID_2}/finalize"):
            return _ok({"fee_structure": {"id": UUID_2, "status": "FINALIZED"}})
        if url.endswith(f"/api/erp/billing/fee-structures/{UUID_2}/revisions"):
            return _ok({"fee_structure": {"id": UUID_3, "status": "DRAFT", "version": 2}}, 201)
        if url.endswith("/api/erp/billing/concessions"):
            return _ok({"concession": {"id": UUID_1, "status": "PENDING"}}, 201)
        if url.endswith(f"/api/erp/billing/concessions/{UUID_1}/approve"):
            return _ok({"concession": {"id": UUID_1, "status": "APPROVED"}})
        raise AssertionError(f"Unexpected POST {url}")

    with patch("requests.post", side_effect=fake_post), patch("requests.patch", return_value=_ok({"fee_head": {"id": UUID_1}})):
        assert client.post("/api/desktop/erp/billing/fee-heads", json={"code": "TUI", "name": "Tuition"}, headers=CSRF_HDRS).status_code == 201
        assert client.patch(f"/api/desktop/erp/billing/fee-heads/{UUID_1}", json={"name": "Tuition Revised"}, headers=CSRF_HDRS).status_code == 200
        assert client.post("/api/desktop/erp/billing/fee-structures", json={"academic_year_id": UUID_1, "class_id": UUID_2, "name": "Class 1 Fees", "items": [{"fee_head_id": UUID_1, "amount": "1500.00"}]}, headers=CSRF_HDRS).status_code == 201
        assert client.post(f"/api/desktop/erp/billing/fee-structures/{UUID_2}/activate", headers=CSRF_HDRS).status_code == 200
        assert client.post(f"/api/desktop/erp/billing/fee-structures/{UUID_2}/finalize", headers=CSRF_HDRS).status_code == 200
        assert client.post(f"/api/desktop/erp/billing/fee-structures/{UUID_2}/revisions", headers=CSRF_HDRS).status_code == 201
        assert client.post("/api/desktop/erp/billing/concessions", json={"student_id": UUID_1, "concession_type": "SIBLING"}, headers=CSRF_HDRS).status_code == 201
        assert client.post(f"/api/desktop/erp/billing/concessions/{UUID_1}/approve", headers=CSRF_HDRS).status_code == 200

    # CASHIER may read fee structures/invoices and preview/generate individual invoices,
    # but is denied all billing setup mutations, bulk generation, voids, and billing admin reports.
    _set_role_session(client, "CASHIER")
    assert client.post("/api/desktop/erp/billing/fee-heads", json={"code": "X"}, headers=CSRF_HDRS).status_code == 403
    assert client.post("/api/desktop/erp/billing/fee-structures", json={}, headers=CSRF_HDRS).status_code == 403
    assert client.post("/api/desktop/erp/billing/student-fee-assignments", json={}, headers=CSRF_HDRS).status_code == 403
    assert client.post("/api/desktop/erp/billing/concessions", json={}, headers=CSRF_HDRS).status_code == 403
    assert client.post("/api/desktop/erp/billing/invoices/bulk-generate", json={}, headers=CSRF_HDRS).status_code == 403
    assert client.post(f"/api/desktop/erp/billing/invoices/{UUID_1}/void", json={"reason": "err"}, headers=CSRF_HDRS).status_code == 403
    assert client.get("/api/desktop/erp/billing/reports/demand").status_code == 403


def test_invoice_preview_generate_bulk_document_data_and_void(client):
    _set_role_session(client, "TEACHER_ADMIN")

    with patch("requests.post", return_value=_ok({"preview": {"net_payable": "1500.00", "previous_outstanding": "500.00", "current_dues": "1000.00"}})):
        r_prev = client.post("/api/desktop/erp/billing/invoices/preview", json={"student_id": UUID_1, "billing_period_id": UUID_2}, headers=CSRF_HDRS)
        assert r_prev.status_code == 200
        assert r_prev.get_json()["data"]["preview"]["previous_outstanding"] == "500.00"

    with patch("requests.post", return_value=_ok({"invoice": {"id": UUID_3, "invoice_number": "NGAS-INV-001", "net_payable": "1000.00"}}, 201)):
        r_gen = client.post("/api/desktop/erp/billing/invoices/generate", json={"student_id": UUID_1, "billing_period_id": UUID_2}, headers=CSRF_HDRS)
        assert r_gen.status_code == 201
        assert r_gen.get_json()["data"]["invoice"]["invoice_number"] == "NGAS-INV-001"

    with patch("requests.post", return_value=_ok({"generated_count": 25})):
        assert client.post("/api/desktop/erp/billing/invoices/bulk-preview", json={"billing_period_id": UUID_2}, headers=CSRF_HDRS).status_code == 200
        assert client.post("/api/desktop/erp/billing/invoices/bulk-generate", json={"billing_period_id": UUID_2}, headers=CSRF_HDRS).status_code == 200

    with patch("requests.get", return_value=_ok({"invoice": {"invoice_number": "NGAS-INV-001"}, "school": {"school_name": "Sunrise Public School"}, "items": [{"fee_head_name": "Tuition", "net_amount": "1000.00"}]})):
        doc = client.get(f"/api/desktop/erp/billing/invoices/{UUID_3}/document-data")
        assert doc.status_code == 200
        assert doc.get_json()["data"]["invoice"]["invoice_number"] == "NGAS-INV-001"

    with patch("requests.post", return_value=_ok({"invoice": {"id": UUID_3, "status": "VOID"}})):
        assert client.post(f"/api/desktop/erp/billing/invoices/{UUID_3}/void", json={"reason": "Duplicate invoice"}, headers=CSRF_HDRS).status_code == 200


def test_manual_payment_idempotency_family_advance_and_no_write_retry(client):
    _set_role_session(client, "CASHIER")
    pay_page = client.get("/erp/payments")
    assert pay_page.status_code == 200
    assert b"Manual Fee Collection, Receipts &amp; Closing" in pay_page.data
    assert b"Generate Payment Link" not in pay_page.data

    seen_headers: list[dict[str, str]] = []

    def fake_post(url: str, **kw):
        seen_headers.append(dict(kw.get("headers") or {}))
        if url.endswith("/api/erp/payments/preview"):
            return _ok({"preview_token": "prv-tok-01", "total_amount": "1500.00"})
        if url.endswith("/api/erp/payments"):
            return _ok({"payment": {"id": UUID_2, "payment_number": "NGAS-PAY-001", "status": "COMPLETED"}, "receipt": {"id": UUID_3, "receipt_number": "NGAS-RCP-001"}}, 201)
        if url.endswith("/api/erp/payments/advances/preview"):
            return _ok({"available_advance": "800.00", "allocatable": "500.00"})
        if url.endswith("/api/erp/payments/advances/utilize"):
            return _ok({"utilized_amount": "500.00"})
        raise AssertionError(f"Unexpected POST {url}")

    with patch("requests.post", side_effect=fake_post):
        r1 = client.post("/api/desktop/erp/payments/preview", json={"student_id": UUID_1, "payment_mode": "CASH", "amount": "1500.00"}, headers=CSRF_HDRS)
        assert r1.status_code == 200
        r2 = client.post(
            "/api/desktop/erp/payments",
            json={"student_id": UUID_1, "payment_mode": "UPI", "reference_number": "UTR-99", "amount": "1500.00", "preview_token": "prv-tok-01", "idempotency_key": "idem-pay-001"},
            headers={**CSRF_HDRS, "Idempotency-Key": "idem-pay-001"},
        )
        assert r2.status_code == 201
        assert r2.get_json()["data"]["receipt"]["receipt_number"] == "NGAS-RCP-001"
        assert seen_headers[-1].get("Idempotency-Key") == "idem-pay-001"

        assert client.post("/api/desktop/erp/payments/advances/preview", json={"student_id": UUID_1}, headers=CSRF_HDRS).status_code == 200
        assert client.post(
            "/api/desktop/erp/payments/advances/utilize",
            json={"student_id": UUID_1, "allocations": [{"invoice_id": UUID_2, "amount": "500.00"}], "idempotency_key": "idem-adv-001"},
            headers={**CSRF_HDRS, "Idempotency-Key": "idem-adv-001"},
        ).status_code == 200

    with patch("requests.get", return_value=_ok({"guardian_id": UUID_1, "students": [{"student_id": UUID_2, "outstanding_total": "1000.00"}]})):
        fam = client.get(f"/api/desktop/erp/payments/guardians/{UUID_1}/outstanding")
        assert fam.status_code == 200
        assert fam.get_json()["data"]["students"][0]["outstanding_total"] == "1000.00"

    # Reactive 401 on CASHIER/ADMIN payment POST must NEVER automatically retry write requests!
    # Legacy exchange renews JWT cleanly on TEACHER_ADMIN, then stops with 409 AUTH_RENEWED_PLEASE_RETRY.
    _set_role_session(client, "TEACHER_ADMIN")
    write_attempts = {"count": 0}

    def post_401_then_renew(url: str, **kw):
        if url.endswith("/api/erp/payments"):
            write_attempts["count"] += 1
            return FakeResp(401, {"success": False, "error": {"code": "TOKEN_EXPIRED", "message": "Expired"}})
        if url.endswith("/api/erp/auth/exchange"):
            return FakeResp(
                200,
                {
                    "success": True,
                    "data": {
                        "access_token": "NEW-ERP-JWT",
                        "token_type": "Bearer",
                        "expires_in": 900,
                        "identity": {
                            "user_id": UUID_1,
                            "school_id": SCHOOL_A,
                            "identity_type": "LEGACY_STAFF",
                            "role": "TEACHER_ADMIN",
                            "session_channel": "STANDARD",
                        },
                    },
                },
            )
        raise AssertionError(f"Unexpected POST {url}")

    with patch("requests.post", side_effect=post_401_then_renew):
        retry_guard = client.post(
            "/api/desktop/erp/payments",
            json={"student_id": UUID_1, "amount": "100.00", "payment_mode": "CASH", "idempotency_key": "idem-guard-1"},
            headers=CSRF_HDRS,
        )
    assert write_attempts["count"] == 1
    assert retry_guard.status_code == 409
    assert retry_guard.get_json()["error"]["code"] == "AUTH_RENEWED_PLEASE_RETRY"


def test_receipt_snapshot_preservation_and_xss_escaping(client):
    _set_role_session(client, "CASHIER")

    missing_snapshot_payload = {
        "receipt": {"id": UUID_3, "receipt_number": "NGAS-RCP-002", "status": "VOID", "issued_at": "2026-04-10T10:00:00Z"},
        "payment": {"id": UUID_2, "status": "REVERSED", "reversal_reason": "Wrong entry"},
        "school": None,
        "has_historical_branding_snapshot": False,
        "reprint_policy": {"is_reprint": True, "watermark": "VOID"},
        "document_metadata": {"status_badge": "VOID", "watermark_text": "VOID", "is_valid_confirmation": False},
    }
    with patch("requests.get", return_value=_ok(missing_snapshot_payload)) as mock_get:
        res = client.get(f"/api/desktop/erp/payments/receipts/{UUID_3}/document-data?reprint=true")
        assert res.status_code == 200
        body = res.get_json()["data"]
        assert body["has_historical_branding_snapshot"] is False
        assert body["school"] is None
        assert body["document_metadata"]["watermark_text"] == "VOID"
        assert body["document_metadata"]["is_valid_confirmation"] is False
        assert mock_get.call_count == 1
        assert "/school/settings" not in mock_get.call_args[0][0]

    # Verify HTML escaping helper exists in shared erp_documents.js and templates use it for dynamic data
    docs_js = open(os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_documents.js"), encoding="utf-8").read()
    assert "function escHtml(" in docs_js
    assert "has_historical_branding_snapshot" in docs_js
    for tpl_name in ("erp_billing.html", "erp_payments.html", "erp_reports.html"):
        tpl_src = open(os.path.join(ROOT_DIR, "desktop_app", "templates", tpl_name), encoding="utf-8").read()
        assert "escHtml" in tpl_src


def test_refunds_reversals_cheques_closing_reports_and_csrf_guards(client):
    # CASHIER permissions: may request/cancel own refund, create pending cheque, submit closing, read payment reports.
    # Must get 403 on approve/reject/complete refunds, payment reversal, cheque clear/bounce, and closing approval.
    _set_role_session(client, "CASHIER")
    assert client.post(f"/api/desktop/erp/payments/refunds/{UUID_1}/approve", json={}, headers=CSRF_HDRS).status_code == 403
    assert client.post(f"/api/desktop/erp/payments/refunds/{UUID_1}/reject", json={"reason": "no"}, headers=CSRF_HDRS).status_code == 403
    assert client.post(f"/api/desktop/erp/payments/refunds/{UUID_1}/complete", json={"refund_mode": "CASH", "externally_returned_confirmed": True}, headers=CSRF_HDRS).status_code == 403
    assert client.get(f"/api/desktop/erp/payments/{UUID_1}/reversal-eligibility").status_code == 403
    assert client.post(f"/api/desktop/erp/payments/{UUID_1}/reverse", json={"reason": "err", "confirm_accounting_correction": True}, headers=CSRF_HDRS).status_code == 403
    assert client.post(f"/api/desktop/erp/payments/cheques/{UUID_1}/clear", json={}, headers=CSRF_HDRS).status_code == 403
    assert client.post(f"/api/desktop/erp/payments/cheques/{UUID_1}/bounce", json={"reason": "Insufficient funds"}, headers=CSRF_HDRS).status_code == 403
    assert client.post(f"/api/desktop/erp/payments/cashier-closings/{UUID_1}/approve", json={}, headers=CSRF_HDRS).status_code == 403

    def cashier_post(url: str, **kw):
        if url.endswith("/api/erp/payments/refunds"):
            return _ok({"refund": {"id": UUID_2, "status": "REQUESTED"}}, 201)
        if url.endswith(f"/api/erp/payments/refunds/{UUID_2}/cancel"):
            return _ok({"refund": {"id": UUID_2, "status": "REJECTED"}})
        if url.endswith("/api/erp/payments/cheques"):
            return _ok({"payment": {"id": UUID_3, "status": "PENDING", "payment_mode": "CHEQUE"}}, 201)
        if url.endswith("/api/erp/payments/cashier-closings"):
            return _ok({"closing": {"id": UUID_1, "status": "SUBMITTED", "difference_amount": "0.00"}}, 201)
        raise AssertionError(f"Unexpected POST {url}")

    with patch("requests.post", side_effect=cashier_post), patch("requests.get", return_value=_ok({"expected_closing_cash": "1500.00", "noncash_total": "500.00"})):
        assert client.post("/api/desktop/erp/payments/refunds", json={"payment_id": UUID_1, "requested_amount": "200.00", "reason": "Overpaid", "idempotency_key": "r-1"}, headers=CSRF_HDRS).status_code == 201
        assert client.post(f"/api/desktop/erp/payments/refunds/{UUID_2}/cancel", json={"reason": "Changed mind"}, headers=CSRF_HDRS).status_code == 200
        assert client.post("/api/desktop/erp/payments/cheques", json={"student_id": UUID_1, "amount": "2500.00", "cheque_number": "CHQ-1", "bank_name": "SBI", "cheque_date": "2026-04-12", "idempotency_key": "c-1"}, headers=CSRF_HDRS).status_code == 201
        assert client.get("/api/desktop/erp/payments/cashier-closings/preview?business_date=2026-04-12").status_code == 200
        assert client.post("/api/desktop/erp/payments/cashier-closings", json={"business_date": "2026-04-12", "actual_cash": "1500.00"}, headers=CSRF_HDRS).status_code == 201
        assert client.get("/api/desktop/erp/payments/reports/daily").status_code == 200

    # TEACHER_ADMIN can approve/complete refund, reverse payment, clear/bounce cheque, approve closing, and open Reports Hub financial reports
    _set_role_session(client, "TEACHER_ADMIN")
    with patch("requests.post", return_value=_ok({"status": "OK"})):
        assert client.post(f"/api/desktop/erp/payments/refunds/{UUID_2}/approve", json={}, headers=CSRF_HDRS).status_code == 200
        assert client.post(f"/api/desktop/erp/payments/refunds/{UUID_2}/complete", json={"refund_mode": "CASH", "externally_returned_confirmed": True, "idempotency_key": "rc-1"}, headers=CSRF_HDRS).status_code == 200
        assert client.post(f"/api/desktop/erp/payments/{UUID_1}/reverse", json={"reason": "Wrong student", "confirm_accounting_correction": True, "idempotency_key": "rev-1"}, headers=CSRF_HDRS).status_code == 200
        assert client.post(f"/api/desktop/erp/payments/cheques/{UUID_3}/clear", json={"idempotency_key": "clr-1"}, headers=CSRF_HDRS).status_code == 200
        assert client.post(f"/api/desktop/erp/payments/cheques/{UUID_3}/bounce", json={"reason": "Signature mismatch", "idempotency_key": "bnc-1"}, headers=CSRF_HDRS).status_code == 200
        assert client.post(f"/api/desktop/erp/payments/cashier-closings/{UUID_1}/approve", json={}, headers=CSRF_HDRS).status_code == 200

    with patch("requests.get", return_value=_ok({"items": [], "summary": {"net_collection": "0.00"}})):
        assert client.get("/api/desktop/erp/reports/fee_collections").status_code == 200
        assert client.get("/api/desktop/erp/reports/receipt_register").status_code == 200

    # CSRF & UUID safety on Step 13A.4 routes
    assert client.post("/api/desktop/erp/payments", json={}, headers={"Origin": "http://127.0.0.1:5050"}).status_code == 403
    bad = client.get("/api/desktop/erp/payments/not-a-uuid")
    assert bad.status_code == 400
    assert bad.get_json()["error"]["code"] == "INVALID_IDENTIFIER"
