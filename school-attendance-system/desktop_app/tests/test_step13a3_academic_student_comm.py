"""Focused offline verification tests for Step 13A.3: Academic, Student, Attendance Reports & Communication UI."""

from __future__ import annotations

import io
import os
import sys
import time
import uuid
from typing import Any
from unittest.mock import patch

import pytest

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from desktop_app.image_utils import optimize_student_photo  # noqa: E402
from desktop_app.main import app as desktop_app  # noqa: E402

SCHOOL_A = "00000000-0000-0000-0000-000000000001"
UUID_1 = "11111111-1111-1111-1111-111111111111"
UUID_2 = "22222222-2222-2222-2222-222222222222"
UUID_3 = "33333333-3333-3333-3333-333333333333"
TEST_CSRF = "step13a3-csrf-token-9988"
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
        sess["auth_source"] = "LEGACY_EXCHANGE"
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
    desktop_app.config["SECRET_KEY"] = "step13a3-test-secret"
    with desktop_app.test_client() as c:
        yield c


def test_academic_setup_and_teacher_assignment_routes(client):
    _set_role_session(client, "TEACHER_ADMIN")

    page = client.get("/erp/academics")
    assert page.status_code == 200
    assert b"Academic Setup Checklist" in page.data
    assert b"Class Teacher &amp; Subject Teacher Assignments" in page.data

    def fake_post(url: str, **kw):
        if url.endswith("/api/erp/academics/sessions"):
            return _ok({"session": {"id": UUID_1, "year_code": "2026-27", "status": "DRAFT"}}, 201)
        if url.endswith(f"/api/erp/academics/sessions/{UUID_1}/activate"):
            return _ok({"session": {"id": UUID_1, "status": "ACTIVE"}})
        if url.endswith("/api/erp/academics/classes"):
            return _ok({"class": {"id": UUID_2, "class_code": "CLS-1", "name": "Class 1"}}, 201)
        if url.endswith("/api/erp/academics/sections"):
            return _ok({"section": {"id": UUID_3, "name": "A"}}, 201)
        if url.endswith("/api/erp/academics/teacher-assignments"):
            return _ok({"assignment": {"id": UUID_1, "assignment_type": "CLASS_TEACHER"}}, 201)
        raise AssertionError(f"Unexpected POST {url}")

    with patch("requests.post", side_effect=fake_post), patch(
        "requests.patch", return_value=_ok({"class": {"id": UUID_2, "is_terminal": True}})
    ), patch("requests.get", return_value=FakeResp(200, {"teachers": [{"id": UUID_1, "name": "Teacher One"}]})):
        assert client.post("/api/desktop/erp/academics/sessions", json={"year_code": "2026-27", "name": "2026-27", "start_date": "2026-04-01", "end_date": "2027-03-31"}, headers=CSRF_HDRS).status_code == 201
        assert client.post(f"/api/desktop/erp/academics/sessions/{UUID_1}/activate", headers=CSRF_HDRS).status_code == 200
        assert client.post("/api/desktop/erp/academics/classes", json={"class_code": "CLS-1", "name": "Class 1"}, headers=CSRF_HDRS).status_code == 201
        assert client.patch(f"/api/desktop/erp/academics/classes/{UUID_2}/progression", json={"is_terminal": True}, headers=CSRF_HDRS).status_code == 200
        assert client.post("/api/desktop/erp/academics/sections", json={"class_id": UUID_2, "name": "A"}, headers=CSRF_HDRS).status_code == 201
        assert client.post("/api/desktop/erp/academics/teacher-assignments", json={"assignment_type": "CLASS_TEACHER", "teacher_id": UUID_1}, headers=CSRF_HDRS).status_code == 201
        t_dir = client.get("/api/desktop/erp/academics/teachers-directory")
        assert t_dir.status_code == 200
        assert t_dir.get_json()["data"]["teachers"][0]["name"] == "Teacher One"


def test_student_admission_guardian_sibling_and_role_restrictions(client):
    _set_role_session(client, "TEACHER_ADMIN")
    page = client.get("/erp/students")
    assert page.status_code == 200
    assert b"Admissions &amp; Student Records" in page.data
    assert b"Guardians" in page.data
    assert b"Annual Promotion" in page.data

    with patch("requests.post", return_value=_ok({"application": {"id": UUID_1, "application_code": "NGAS-ADM-001"}}, 201)):
        r_adm = client.post(
            "/api/desktop/erp/admissions/applications",
            json={"academic_year_id": UUID_1, "applied_class_id": UUID_2, "student_name": "Aarav", "guardian_name": "Ramesh", "guardian_phone": "9800000100", "guardian_id": UUID_3, "confirm_existing_guardian": True},
            headers=CSRF_HDRS,
        )
        assert r_adm.status_code == 201
        assert r_adm.get_json()["data"]["application"]["application_code"] == "NGAS-ADM-001"

    with patch("requests.get", return_value=_ok({"siblings": [{"id": UUID_2, "student_code": "NGAS-S-002", "full_name": "Diya"}]})):
        r_sib = client.get(f"/api/desktop/erp/students/{UUID_1}/siblings")
        assert r_sib.status_code == 200
        assert r_sib.get_json()["data"]["siblings"][0]["student_code"] == "NGAS-S-002"

    # TEACHER is allowed student directory GET, but strictly forbidden from admissions write, medical, identifiers & lifecycle exits
    _set_role_session(client, "TEACHER")
    t_page = client.get("/erp/students")
    assert t_page.status_code == 200
    assert b"Bulk Import" not in t_page.data
    assert client.post("/api/desktop/erp/admissions/applications", json={}, headers=CSRF_HDRS).status_code == 403
    assert client.get(f"/api/desktop/erp/students/{UUID_1}/medical-profile").status_code == 403
    assert client.get(f"/api/desktop/erp/students/{UUID_1}/identifiers").status_code == 403
    assert client.post(f"/api/desktop/erp/students/{UUID_1}/transfer", json={"reason": "TC"}, headers=CSRF_HDRS).status_code == 403


def test_student_photo_compression_import_and_promotion(client):
    import cv2
    import numpy as np

    _set_role_session(client, "TEACHER_ADMIN")

    # Photo compression targets <= 400x400 JPEG (~30-80 KB ceiling)
    img = np.random.randint(0, 255, (900, 900, 3), dtype=np.uint8)
    ok, raw_png = cv2.imencode(".png", img)
    assert ok
    opt_bytes, opt_name, opt_mime = optimize_student_photo(raw_png.tobytes(), "student.png")
    assert opt_name.endswith(".jpg") and opt_mime == "image/jpeg"
    assert len(opt_bytes) <= 80 * 1024
    dec = cv2.imdecode(np.frombuffer(opt_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
    assert dec.shape[0] <= 400 and dec.shape[1] <= 400

    with patch("requests.post", return_value=_ok({"document": {"id": UUID_1, "category": "PHOTO"}}, 201)):
        up = client.post(
            f"/api/desktop/erp/students/{UUID_1}/photo",
            data={"file": (io.BytesIO(raw_png.tobytes()), "student.png")},
            content_type="multipart/form-data",
            headers=CSRF_HDRS,
        )
        assert up.status_code == 201

    # Private file download streams with private/no-store
    with patch("requests.get", return_value=FakeResp(200, content=b"JPEGDATA", headers={"Content-Type": "image/jpeg", "Content-Disposition": 'inline; filename="p.jpg"'})):
        dl = client.get(f"/api/desktop/erp/files/{UUID_1}/download")
        assert dl.status_code == 200
        assert dl.headers["Cache-Control"] == "private, no-store"
        assert dl.data == b"JPEGDATA"

    # Two-phase bulk student import
    with patch("requests.post", return_value=_ok({"batch_id": UUID_2, "preview_hash": "abc123", "valid_rows": 5, "error_rows": 0}, 201)):
        imp_prev = client.post(
            "/api/desktop/erp/students/import/preview",
            data={"file": (io.BytesIO(b"admission_no,full_name\nADM1,Student One\n"), "students.csv")},
            content_type="multipart/form-data",
            headers=CSRF_HDRS,
        )
        assert imp_prev.status_code == 201
        assert imp_prev.get_json()["data"]["preview_hash"] == "abc123"

    with patch("requests.post", return_value=_ok({"imported_count": 5})):
        imp_exec = client.post(
            "/api/desktop/erp/students/import/execute",
            json={"batch_id": UUID_2, "preview_hash": "abc123", "allow_partial": False},
            headers=CSRF_HDRS,
        )
        assert imp_exec.status_code == 200
        assert imp_exec.get_json()["data"]["imported_count"] == 5

    # Promotion preview & confirm
    with patch("requests.post", return_value=_ok({"preview_token": "tok-sig-1", "items": [{"source_enrollment_id": UUID_1, "decision": "PROMOTE"}]})):
        pro_prev = client.post(
            "/api/desktop/erp/students/promotion/preview",
            json={"destination_academic_year_id": UUID_2, "items": [{"source_enrollment_id": UUID_1, "decision": "PROMOTE"}]},
            headers=CSRF_HDRS,
        )
        assert pro_prev.status_code == 200
        assert pro_prev.get_json()["data"]["preview_token"] == "tok-sig-1"

    with patch("requests.post", return_value=_ok({"processed_count": 1})):
        pro_exec = client.post(
            "/api/desktop/erp/students/promotion/execute",
            json={"preview_token": "tok-sig-1", "destination_academic_year_id": UUID_2, "items": [{"source_enrollment_id": UUID_1, "decision": "PROMOTE"}]},
            headers=CSRF_HDRS,
        )
        assert pro_exec.status_code == 200


def test_student_attendance_read_only_notices_and_reports_permissions(client):
    _set_role_session(client, "TEACHER_ADMIN")
    att_page = client.get("/erp/student-attendance")
    assert att_page.status_code == 200
    assert b"Mobile-First Attendance Policy" in att_page.data
    assert b"Mark Present" not in att_page.data

    with patch("requests.get", return_value=_ok({"summary": {"total_marked": 30, "present_count": 28, "unmarked_days_counted_as_absent": False}, "items": [{"student_code": "S-1", "status": "PRESENT"}]})):
        r_daily = client.get("/api/desktop/erp/student-attendance/reports/daily")
        assert r_daily.status_code == 200
        assert r_daily.get_json()["data"]["summary"]["unmarked_days_counted_as_absent"] is False

    # Write blocking defense-in-depth
    assert client.post("/api/desktop/erp/student-attendance/mark", json={}, headers=CSRF_HDRS).status_code == 403
    assert client.post("/api/desktop/erp/student-attendance/correct", json={}, headers=CSRF_HDRS).status_code == 403

    # TEACHER notice read-only + blocked from creating/publishing
    _set_role_session(client, "TEACHER")
    comm_t = client.get("/erp/communication")
    assert comm_t.status_code == 200
    assert b"Compose Notice" not in comm_t.data
    assert client.post("/api/desktop/erp/communication/notices", json={"body": "x"}, headers=CSRF_HDRS).status_code == 403
    assert client.post(f"/api/desktop/erp/communication/notices/{UUID_1}/publish", headers=CSRF_HDRS).status_code == 403

    with patch("requests.get", return_value=_ok({"notices": [{"id": UUID_1, "title": "Holiday", "state": "PUBLISHED"}]})):
        r_list = client.get("/api/desktop/erp/communication/notices")
        assert r_list.status_code == 200

    # TEACHER_ADMIN can create & publish notices
    _set_role_session(client, "TEACHER_ADMIN")
    with patch("requests.post", return_value=_ok({"notice": {"id": UUID_1, "state": "DRAFT"}}, 201)):
        assert client.post("/api/desktop/erp/communication/notices", json={"title": "Fee Due", "category": "FEE", "audience_scope": "SCHOOL_WIDE", "body": "Reminder"}, headers=CSRF_HDRS).status_code == 201
    with patch("requests.post", return_value=_ok({"notice": {"id": UUID_1, "state": "PUBLISHED"}})):
        assert client.post(f"/api/desktop/erp/communication/notices/{UUID_1}/publish", headers=CSRF_HDRS).status_code == 200

    # Reports catalog + arbitrary key rejection
    assert client.get("/erp/reports").status_code == 200
    assert client.get("/api/desktop/erp/reports/nonexistent_key").status_code == 404


def test_step13a3_csrf_and_uuid_path_traversal_guards(client):
    _set_role_session(client, "TEACHER_ADMIN")

    # Path traversal (404/400) & malformed UUID (400) rejected before outbound HTTP call
    r_trav = client.get("/api/desktop/erp/students/..%2F..%2Fplatform%2Fsummary")
    assert r_trav.status_code in (400, 404)
    r_bad_uuid = client.get("/api/desktop/erp/students/not-a-valid-uuid")
    assert r_bad_uuid.status_code == 400
    assert r_bad_uuid.get_json()["error"]["code"] == "INVALID_IDENTIFIER"

    # Missing CSRF rejected on new Step 13A.3 write routes
    r_no_csrf = client.post("/api/desktop/erp/academics/sessions", json={"year_code": "2026-27"}, headers={"Origin": "http://127.0.0.1:5050"})
    assert r_no_csrf.status_code == 403
    assert r_no_csrf.get_json()["error"]["code"] == "CSRF_VALIDATION_FAILED"

    # Non-HTTP external origin rejected even with CSRF token
    r_bad_orig = client.post("/api/desktop/erp/communication/notices", json={"body": "x"}, headers={"X-CSRF-Token": TEST_CSRF, "Origin": "https://attacker.example"})
    assert r_bad_orig.status_code == 403
