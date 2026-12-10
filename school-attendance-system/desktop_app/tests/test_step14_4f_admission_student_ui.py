"""Step 14.4F offline desktop proxy & erp_students UI contract tests."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import MagicMock, patch

import pytest

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from desktop_app.erp_client import erp_client
from desktop_app.main import app as desktop_app

SCHOOL_ID = "11111111-1111-1111-1111-111111111111"
APP_ID = "22222222-2222-2222-2222-222222222222"
STU_ID = "33333333-3333-3333-3333-333333333333"
CSRF_TOKEN = "csrf-test-token-144f"


@pytest.fixture()
def client():
    desktop_app.config["TESTING"] = True
    with desktop_app.test_client() as c:
        yield c


def _setup_school_session(client, role: str = "TEACHER_ADMIN"):
    with client.session_transaction() as sess:
        sess["admin_user"] = "admin@test.local"
        sess["role"] = role
        sess["school_id"] = SCHOOL_ID
        sess["school_name"] = "Step 14.4F Test School"
        sess["admin_jwt"] = "legacy-jwt-token"
        sess["erp_jwt"] = "erp-jwt-token"
        sess["erp_exp"] = 9999999999
        sess["_desktop_csrf_token"] = CSRF_TOKEN
        sess["erp_readiness"] = {"reachable": True, "ready": True, "applied_migrations": 19}
        sess["erp_access"] = {
            "erp_subscription": {"is_valid": True, "status": "ACTIVE"},
            "grace_read_only": False,
            "modules": {
                "SCHOOL": {"enabled": True},
                "ACADEMICS": {"enabled": True},
                "ADMISSION": {"enabled": True},
                "STUDENTS": {"enabled": True},
                "FILES": {"enabled": True},
                "REPORTS": {"enabled": True},
            },
            "features": {},
        }


def test_erp_client_forwards_multipart_form_data():
    mock_resp = MagicMock()
    mock_resp.status_code = 201
    mock_resp.json.return_value = {"success": True, "data": {"document": {"id": "f1", "category": "PHOTO"}}}

    with desktop_app.test_request_context("/"):
        from flask import session
        session["role"] = "TEACHER_ADMIN"
        session["school_id"] = SCHOOL_ID
        session["erp_jwt"] = "tok"
        session["erp_exp"] = 9999999999
        with patch.object(erp_client, "resolve_erp_base_url", return_value=("https://erp.example.com", None)), \
             patch.object(erp_client, "_raw_http", return_value=mock_resp) as raw_mock:
            res = erp_client.request(
                "POST",
                f"/api/erp/admissions/applications/{APP_ID}/documents",
                scope="school",
                data={"category": "PHOTO"},
                files={"file": ("photo.jpg", b"abc", "image/jpeg")},
            )

    assert res["ok"] is True
    assert raw_mock.call_args.kwargs["data"] == {"category": "PHOTO"}
    assert "file" in raw_mock.call_args.kwargs["files"]


def test_admission_and_student_document_proxies_forward_category(client):
    _setup_school_session(client)
    from io import BytesIO

    with patch.object(erp_client, "request", return_value={"ok": True, "status_code": 201, "data": {"document": {"category": "PHOTO"}}}) as req_mock:
        r1 = client.post(
            f"/api/desktop/erp/admissions/applications/{APP_ID}/documents",
            data={"file": (BytesIO(b"jpegbytes"), "photo.jpg"), "category": "photo"},
            headers={"X-CSRF-Token": CSRF_TOKEN},
            content_type="multipart/form-data",
        )
        assert r1.status_code == 201
        assert req_mock.call_args.kwargs["data"] == {"category": "PHOTO"}

        r2 = client.post(
            f"/api/desktop/erp/students/{STU_ID}/documents",
            data={"file": (BytesIO(b"pdfbytes"), "tc.pdf"), "category": "tc", "set_as_student_photo": "false"},
            headers={"X-CSRF-Token": CSRF_TOKEN},
            content_type="multipart/form-data",
        )
        assert r2.status_code == 201
        assert req_mock.call_args.kwargs["data"] == {"category": "TC", "set_as_student_photo": "false"}


def test_rendered_erp_students_page_contracts_and_valid_js(client):
    _setup_school_session(client)
    resp = client.get("/erp/students")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    # 1. Exact directory status options match backend VALID_STUDENT_STATUSES
    sel_match = re.search(r'<select id="dir_status">(.*?)</select>', html, re.S)
    assert sel_match is not None
    sel_block = sel_match.group(1)
    for valid_st in ("ACTIVE", "INACTIVE", "TC_ISSUED", "PASSED_OUT", "DROPPED"):
        assert f'value="{valid_st}"' in sel_block
    for stale_st in ('value="TRANSFERRED"', 'value="WITHDRAWN"', 'value="GRADUATED"'):
        assert stale_st not in sel_block

    # 2. Admission types exclude invalid READMISSION
    type_match = re.search(r'<select id="adm_type">(.*?)</select>', html, re.S)
    assert type_match is not None
    assert 'value="NEW"' in type_match.group(1)
    assert 'value="TRANSFER"' in type_match.group(1)
    assert "READMISSION" not in type_match.group(1)

    # 3. Direct admission & convert admission_no + real admission serialization keys
    for marker in (
        'id="adm_no"',
        'id="adm_date"',
        'id="adm_section_id"',
        'id="adm_roll_no"',
        'id="adm_photo_file"',
        'id="adm_same_addr"',
        'id="adm_pen"',
        'id="adm_med_allergies"',
        'id="conv_adm_no"',
        "a.application_no",
        "a.admission_status",
        "saveStudentProfileEdit",
        "saveStudentIdentifiers",
        "saveStudentMedical",
        "uploadActiveStudentPhoto",
        "window.ErpDocs.formatAddress",
        "runStudentLifecycle('transfer')",
        "runStudentLifecycle('graduate')",
        "runStudentLifecycle('withdraw')",
        "source_enrollment_id",
        "preview_token",
        "retryPendingFollowups",
    ):
        assert marker in html, f"Missing expected Step 14.4F UI marker: {marker}"

    assert "a.application_code" not in html
    assert "current_address.display" not in html
    assert "permanent_address.display" not in html

    # 4. Syntax check inline JS with Node if available
    node_bin = r"F:\python dsvv\node\node.EXE" if os.path.exists(r"F:\python dsvv\node\node.EXE") else shutil.which("node")
    if node_bin:
        scripts = re.findall(r"<script(?![^>]*src=)[^>]*>(.*?)</script>", html, re.S)
        assert scripts, "Expected inline script block in erp_students.html"
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tmp:
            tmp.write("\n".join(scripts))
            tmp_path = tmp.name
        try:
            proc = subprocess.run([node_bin, "--check", tmp_path], capture_output=True, text=True, timeout=15)
            assert proc.returncode == 0, f"JS syntax check failed: {proc.stderr}"
        finally:
            os.unlink(tmp_path)
