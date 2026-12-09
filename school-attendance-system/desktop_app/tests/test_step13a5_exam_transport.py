"""Focused offline verification tests for Step 13A.5: Desktop Examination and Transport Management."""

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
TEST_CSRF = "step13a5-csrf-token-7744"
CSRF_HDRS = {"X-CSRF-Token": TEST_CSRF, "Origin": "http://127.0.0.1:5050"}


class FakeResp:
    def __init__(self, status_code: int, json_data: Any = None, headers: dict[str, str] | None = None):
        self.status_code = status_code
        self._json = json_data
        self.headers = headers or {"Content-Type": "application/json"}
        self.content = b""
        self.text = str(json_data) if json_data is not None else ""

    def json(self):
        return self._json


def _ok(data: Any, status_code: int = 200) -> FakeResp:
    return FakeResp(status_code, {"success": True, "data": data, "message": "OK"})


def _set_role_session(client, role: str, *, applied_migrations: int = 19):
    mods = (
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
        sess["auth_source"] = "ERP_CASHIER" if role == "CASHIER" else "LEGACY_EXCHANGE"
        sess["role"] = role
        sess["school_id"] = SCHOOL_A
        sess["admin_user"] = {"id": UUID_1, "username": role.lower(), "full_name": f"{role} User", "role": role}
        sess["_desktop_csrf_token"] = TEST_CSRF
        sess["erp_readiness"] = {
            "reachable": True,
            "ready": True,
            "applied_migrations": applied_migrations,
            "migration_020_applied": applied_migrations >= 20,
            "migration_021_applied": applied_migrations >= 21,
        }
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
    desktop_app.config["SECRET_KEY"] = "step13a5-test-secret"
    with desktop_app.test_client() as c:
        yield c


def test_exam_setup_schedules_grading_and_lifecycle(client):
    _set_role_session(client, "TEACHER_ADMIN")
    page = client.get("/erp/exams")
    assert page.status_code == 200
    assert b"Examinations, Admit Cards &amp; Report Cards" in page.data

    def fake_post(url: str, **kw):
        if url.endswith("/api/erp/exams"):
            return _ok({"exam": {"id": UUID_1, "exam_code": "NGAS-EX-001", "status": "DRAFT"}}, 201)
        if url.endswith(f"/api/erp/exams/{UUID_1}/schedules"):
            return _ok({"schedule": {"id": UUID_2, "max_marks": "100.00", "pass_marks": "33.00"}}, 201)
        raise AssertionError(f"Unexpected POST {url}")

    with patch("requests.post", side_effect=fake_post), patch("requests.put", return_value=_ok({"bands": [{"grade": "A+"}]})), patch(
        "requests.patch", return_value=_ok({"exam": {"id": UUID_1, "status": "SCHEDULED"}})
    ):
        assert client.put("/api/desktop/erp/exams/grading-scales", json={"scale_name": "DEFAULT", "bands": []}, headers=CSRF_HDRS).status_code == 200
        assert client.post("/api/desktop/erp/exams", json={"academic_year_id": UUID_1, "name": "Half Yearly", "start_date": "2026-10-01", "end_date": "2026-10-15"}, headers=CSRF_HDRS).status_code == 201
        assert client.patch(f"/api/desktop/erp/exams/{UUID_1}", json={"status": "SCHEDULED"}, headers=CSRF_HDRS).status_code == 200
        assert client.post(f"/api/desktop/erp/exams/{UUID_1}/schedules", json={"class_id": UUID_2, "subject_id": UUID_3, "exam_date": "2026-10-02", "max_marks": "100.00", "pass_marks": "33.00"}, headers=CSRF_HDRS).status_code == 201
        assert client.patch(f"/api/desktop/erp/exams/{UUID_1}/schedules/{UUID_2}", json={"room_no": "R-201"}, headers=CSRF_HDRS).status_code == 200

    # CASHIER has zero access to examinations
    _set_role_session(client, "CASHIER")
    assert client.get("/erp/exams").status_code == 403
    assert client.get("/api/desktop/erp/exams").status_code == 403
    assert client.get("/api/desktop/erp/reports/exam_results_summary").status_code == 403


def test_admit_card_eligibility_fee_gate_and_reprint_document_data(client):
    _set_role_session(client, "TEACHER_ADMIN")

    with patch("requests.get", return_value=_ok({"students": [{"student_id": UUID_2, "eligible": True, "fee_blocked": False}]})):
        el = client.get(f"/api/desktop/erp/exams/{UUID_1}/admit-cards/eligibility?class_id={UUID_3}")
        assert el.status_code == 200
        assert el.get_json()["data"]["students"][0]["eligible"] is True

    with patch("requests.post", return_value=_ok({"issued_count": 1, "skipped_count": 0, "admit_cards": [{"id": UUID_2, "admit_card_no": "NGAS-AC-001", "status": "ISSUED"}]}, 201)):
        iss = client.post(
            f"/api/desktop/erp/exams/{UUID_1}/admit-cards/issue",
            json={"class_id": UUID_3, "fee_override": True, "fee_override_reason": "Principal clearance"},
            headers=CSRF_HDRS,
        )
        assert iss.status_code == 201
        assert iss.get_json()["data"]["admit_cards"][0]["admit_card_no"] == "NGAS-AC-001"

    doc_payload = {
        "document_metadata": {"document_type": "EXAM_ADMIT_CARD", "presentation_mode": "REPRINT", "watermark_label": None},
        "school": {"school_name": "Sunrise Public School"},
        "exam": {"id": UUID_1, "exam_code": "NGAS-EX-001", "name": "Half Yearly"},
        "admit_card": {"id": UUID_2, "admit_card_no": "NGAS-AC-001", "status": "ISSUED", "student_name": "Aarav"},
        "schedule": [{"subject_name": "Mathematics", "exam_date": "2026-10-02"}],
        "instructions": ["Carry school ID"],
    }
    with patch("requests.get", return_value=_ok(doc_payload)):
        doc = client.get(f"/api/desktop/erp/exams/{UUID_1}/admit-cards/{UUID_2}/document-data?reprint=true")
        assert doc.status_code == 200
        assert doc.get_json()["data"]["admit_card"]["admit_card_no"] == "NGAS-AC-001"
        assert doc.get_json()["data"]["document_metadata"]["presentation_mode"] == "REPRINT"

    with patch("requests.post", return_value=_ok({"status": "REVOKED"})):
        assert client.post(f"/api/desktop/erp/exams/{UUID_1}/admit-cards/{UUID_2}/revoke", json={"reason": "Withdrawn"}, headers=CSRF_HDRS).status_code == 200


def test_teacher_marks_restrictions_no_write_retry_and_report_cards(client):
    # TEACHER: may read exams/schedules, read/write marks, download scoped report cards, and view exam_results_summary.
    # TEACHER: strictly 403 on exam management, schedule creation, grading rules, admit cards, and result publication!
    _set_role_session(client, "TEACHER")
    t_page = client.get("/erp/exams")
    assert t_page.status_code == 200
    assert b'id="tab-admit"' not in t_page.data
    assert b"switchExTab('admit'" not in t_page.data
    assert b"Publish Results" not in t_page.data

    assert client.post("/api/desktop/erp/exams", json={}, headers=CSRF_HDRS).status_code == 403
    assert client.put("/api/desktop/erp/exams/grading-scales", json={}, headers=CSRF_HDRS).status_code == 403
    assert client.post(f"/api/desktop/erp/exams/{UUID_1}/schedules", json={}, headers=CSRF_HDRS).status_code == 403
    assert client.get(f"/api/desktop/erp/exams/{UUID_1}/admit-cards").status_code == 403
    assert client.post(f"/api/desktop/erp/exams/{UUID_1}/admit-cards/issue", json={}, headers=CSRF_HDRS).status_code == 403
    assert client.post(f"/api/desktop/erp/exams/{UUID_1}/publish", json={}, headers=CSRF_HDRS).status_code == 403

    with patch("requests.get", return_value=_ok({"students": [{"student_id": UUID_2, "marks_obtained": "88.00", "is_absent": False}]})), patch(
        "requests.post", return_value=_ok({"saved_count": 1})
    ):
        assert client.get(f"/api/desktop/erp/exams/{UUID_1}/schedules/{UUID_2}/marks").status_code == 200
        assert client.post(f"/api/desktop/erp/exams/{UUID_1}/schedules/{UUID_2}/marks", json={"entries": [{"student_id": UUID_2, "marks_obtained": "88.00"}]}, headers=CSRF_HDRS).status_code == 200

    # Reactive 401 on marks POST must NEVER duplicate writes -> 409 AUTH_RENEWED_PLEASE_RETRY after 1 attempt
    attempts = {"count": 0}

    def post_401_then_exchange(url: str, **kw):
        if url.endswith("/marks"):
            attempts["count"] += 1
            return FakeResp(401, {"success": False, "error": {"code": "TOKEN_EXPIRED", "message": "Expired"}})
        if url.endswith("/api/erp/auth/exchange"):
            return _ok(
                {
                    "access_token": "NEW-ERP-JWT",
                    "token_type": "Bearer",
                    "expires_in": 900,
                    "identity": {"user_id": UUID_1, "school_id": SCHOOL_A, "identity_type": "LEGACY_STAFF", "role": "TEACHER", "session_channel": "STANDARD"},
                }
            )
        raise AssertionError(f"Unexpected POST {url}")

    with patch("requests.post", side_effect=post_401_then_exchange):
        r_retry = client.post(f"/api/desktop/erp/exams/{UUID_1}/schedules/{UUID_2}/marks", json={"entries": []}, headers=CSRF_HDRS)
    assert attempts["count"] == 1
    assert r_retry.status_code == 409
    assert r_retry.get_json()["error"]["code"] == "AUTH_RENEWED_PLEASE_RETRY"

    # Draft vs Published report cards & exam summary report
    with patch("requests.get", return_value=_ok({"document_metadata": {"is_published": False, "watermark_label": "DRAFT (MARKS_LOCKED)"}, "report_card": {"summary": {"percentage": "88.00"}}})):
        rc = client.get(f"/api/desktop/erp/exams/{UUID_1}/report-cards/students/{UUID_2}/document-data")
        assert rc.status_code == 200
        assert rc.get_json()["data"]["document_metadata"]["watermark_label"] == "DRAFT (MARKS_LOCKED)"

    _set_role_session(client, "TEACHER_ADMIN")
    with patch("requests.post", return_value=_ok({"exam": {"id": UUID_1, "status": "PUBLISHED"}})):
        assert client.post(f"/api/desktop/erp/exams/{UUID_1}/publish", json={}, headers=CSRF_HDRS).status_code == 200

    with patch("requests.get", return_value=_ok({"document_metadata": {"is_published": True, "watermark_label": None}, "report_cards": [{"student": {"id": UUID_2}}]})):
        cls_rc = client.get(f"/api/desktop/erp/exams/{UUID_1}/report-cards/document-data?class_id={UUID_3}")
        assert cls_rc.status_code == 200
        assert cls_rc.get_json()["data"]["document_metadata"]["is_published"] is True

    # Shared PDF helpers & XSS escaping verified in templates/docs JS
    docs_js = open(os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_documents.js"), encoding="utf-8").read()
    assert "exportAdmitCardPDF" in docs_js
    assert "exportReportCardPDF" in docs_js
    for tpl_name in ("erp_exams.html", "erp_transport.html", "erp_reports.html"):
        assert "escHtml" in open(os.path.join(ROOT_DIR, "desktop_app", "templates", tpl_name), encoding="utf-8").read()


def test_transport_vehicles_routes_stops_and_migration_021_gate(client):
    # Default schema has applied_migrations=19 -> Migration 021 NOT applied!
    _set_role_session(client, "TEACHER_ADMIN", applied_migrations=19)
    tr_page = client.get("/erp/transport")
    assert tr_page.status_code == 200
    assert b"Pending Staged Migration 021" in tr_page.data
    assert b"Save Assignment" not in tr_page.data

    # Vehicles, routes, stops & transport_route_occupancy report work normally on 001-019
    def fake_post(url: str, **kw):
        if url.endswith("/api/erp/transport/vehicles"):
            return _ok({"vehicle": {"id": UUID_1, "vehicle_code": "NGAS-V-001"}}, 201)
        if url.endswith("/api/erp/transport/routes"):
            return _ok({"route": {"id": UUID_2, "route_code": "NGAS-R-001"}}, 201)
        if url.endswith(f"/api/erp/transport/routes/{UUID_2}/stops"):
            return _ok({"stop": {"id": UUID_3, "stop_name": "Main Gate"}}, 201)
        raise AssertionError(f"Unexpected POST {url}")

    with patch("requests.post", side_effect=fake_post), patch("requests.get", return_value=_ok({"vehicles": [], "routes": [], "items": [{"route_code": "NGAS-R-001"}]})), patch(
        "requests.delete", return_value=_ok({"deleted": True})
    ):
        assert client.post("/api/desktop/erp/transport/vehicles", json={"registration_no": "MH12AA1111", "capacity": 40}, headers=CSRF_HDRS).status_code == 201
        assert client.post("/api/desktop/erp/transport/routes", json={"route_name": "North Route"}, headers=CSRF_HDRS).status_code == 201
        assert client.post(f"/api/desktop/erp/transport/routes/{UUID_2}/stops", json={"stop_name": "Main Gate", "stop_order": 1}, headers=CSRF_HDRS).status_code == 201
        assert client.delete(f"/api/desktop/erp/transport/routes/{UUID_2}/stops/{UUID_3}", headers=CSRF_HDRS).status_code == 200
        rep = client.get("/api/desktop/erp/reports/transport_route_occupancy")
        assert rep.status_code == 200

    # Student transport assignments MUST reject with 409 MIGRATION_021_REQUIRED and ZERO outbound calls when migration 021 is unapplied
    with patch("requests.get", side_effect=AssertionError("Must not call backend GET assignments before Migration 021")), patch(
        "requests.post", side_effect=AssertionError("Must not call backend POST assignments before Migration 021")
    ), patch("requests.patch", side_effect=AssertionError("Must not call backend PATCH assignments before Migration 021")):
        g_blk = client.get("/api/desktop/erp/transport/assignments")
        assert g_blk.status_code == 409
        assert g_blk.get_json()["error"]["code"] == "MIGRATION_021_REQUIRED"
        p_blk = client.post("/api/desktop/erp/transport/assignments", json={"student_id": UUID_1}, headers=CSRF_HDRS)
        assert p_blk.status_code == 409
        assert p_blk.get_json()["error"]["code"] == "MIGRATION_021_REQUIRED"
        u_blk = client.patch(f"/api/desktop/erp/transport/assignments/{UUID_1}", json={"status": "PAUSED"}, headers=CSRF_HDRS)
        assert u_blk.status_code == 409

    # Once Migration 021 IS active, assignment proxy forwards cleanly
    _set_role_session(client, "TEACHER_ADMIN", applied_migrations=21)
    tr_page_ready = client.get("/erp/transport")
    assert tr_page_ready.status_code == 200
    assert b"Save Assignment" in tr_page_ready.data
    with patch("requests.post", return_value=_ok({"assignment": {"id": UUID_1, "status": "ACTIVE"}, "billing_sync": {"synced": True}}, 201)):
        ok_ass = client.post("/api/desktop/erp/transport/assignments", json={"student_id": UUID_1, "academic_year_id": UUID_2, "route_id": UUID_3}, headers=CSRF_HDRS)
        assert ok_ass.status_code == 201
        assert ok_ass.get_json()["data"]["billing_sync"]["synced"] is True


def test_step13a5_transport_permissions_csrf_and_uuid_guards(client):
    # CASHIER & TEACHER denied transport workspace, transport APIs, and transport_route_occupancy report
    for role in ("CASHIER", "TEACHER"):
        _set_role_session(client, role)
        assert client.get("/erp/transport").status_code == 403
        assert client.get("/api/desktop/erp/transport/vehicles").status_code == 403
        assert client.get("/api/desktop/erp/reports/transport_route_occupancy").status_code == 403

    _set_role_session(client, "TEACHER_ADMIN")
    # Missing CSRF token rejected
    r_csrf = client.post("/api/desktop/erp/exams", json={"name": "Unit"}, headers={"Origin": "http://127.0.0.1:5050"})
    assert r_csrf.status_code == 403
    assert r_csrf.get_json()["error"]["code"] == "CSRF_VALIDATION_FAILED"

    # Malformed UUID rejected before outbound HTTP call
    bad = client.get("/api/desktop/erp/exams/not-a-valid-uuid")
    assert bad.status_code == 400
    assert bad.get_json()["error"]["code"] == "INVALID_IDENTIFIER"
