"""Step 7 Tests — Admissions, Student Profiles, Private Files, Guardians, Siblings, RBAC & Isolation."""

from __future__ import annotations

import io
import threading
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from PIL import ExifTags, Image

from app import create_app
from app.legacy.identity_provider import VerifiedLegacyIdentity
from app.utils.exceptions import UnauthorizedError
from tests.conftest import get_test_app_pool_overrides, get_test_db_manager_kwargs, get_test_thread_join_timeout


class _MockProvider:
    def __init__(self, mapping: dict[str, VerifiedLegacyIdentity]) -> None:
        self._m = mapping

    def verify_legacy_token(self, t: str) -> VerifiedLegacyIdentity:
        if t not in self._m:
            raise UnauthorizedError("Invalid token.", error_code="INVALID_LEGACY_CREDENTIAL")
        return self._m[t]


def _h(tok: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {tok}"}


def _make_jpeg_with_exif(*, size: tuple[int, int] = (1200, 1000)) -> bytes:
    img = Image.new("RGB", size, color=(40, 110, 210))
    exif = Image.Exif()
    exif[ExifTags.Base.Make] = "SecretCameraBrand"
    exif[ExifTags.Base.Software] = "GPS-Tracker-Unit"
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())
    return buf.getvalue()


def _make_decompression_bomb_png() -> bytes:
    # 5000 x 3000 = 15,000,000 pixels > default ERP_IMAGE_MAX_DECODED_PIXELS (12,000,000)
    img = Image.new("RGB", (5000, 3000), color=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture()
def step7_env(migrated_scratch_db_url, tmp_path):
    from app.auth.password_service import PasswordService
    from app.database.pool import DatabaseManager

    db = DatabaseManager(dsn=migrated_scratch_db_url, **get_test_db_manager_kwargs(migrated_scratch_db_url, local_maxconn=4))

    sch_a = str(uuid.uuid4())
    sch_b = str(uuid.uuid4())
    code_a = f"S7A-{uuid.uuid4().hex[:5].upper()}"
    code_b = f"S7B-{uuid.uuid4().hex[:5].upper()}"

    admin_a = str(uuid.uuid4())
    teacher_a = str(uuid.uuid4())
    teacher_other = str(uuid.uuid4())
    qr_staff_a = str(uuid.uuid4())
    cashier_a = str(uuid.uuid4())
    admin_b = str(uuid.uuid4())

    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
                VALUES
                    (%s, %s, 'Step7 School A', 'ACTIVE', 'APPROVED', TRUE),
                    (%s, %s, 'Step7 School B', 'ACTIVE', 'APPROVED', TRUE);

                INSERT INTO staff_registry
                    (id, school_id, staff_code, source_table, full_name, role, status, is_test)
                VALUES
                    (%s, %s, %s, 'admin_users', 'Admin A', 'TEACHER_ADMIN', 'active', TRUE),
                    (%s, %s, %s, 'teachers', 'Teacher Assigned', 'TEACHER', 'active', TRUE),
                    (%s, %s, %s, 'teachers', 'Teacher Other', 'TEACHER', 'active', TRUE),
                    (%s, %s, %s, 'teachers', 'QR Staff A', 'QR_STAFF', 'active', TRUE),
                    (%s, %s, %s, 'admin_users', 'Admin B', 'TEACHER_ADMIN', 'active', TRUE);

                INSERT INTO erp_users
                    (id, school_id, user_code, username, full_name, mobile, password_hash, role, status)
                VALUES
                    (%s, %s, %s, %s, 'Cashier A', '9800000199', %s, 'CASHIER', 'active');
                """,
                (
                    sch_a, code_a,
                    sch_b, code_b,
                    admin_a, sch_a, code_a,
                    teacher_a, sch_a, f"{code_a}-T-001",
                    teacher_other, sch_a, f"{code_a}-T-002",
                    qr_staff_a, sch_a, f"{code_a}-QR-001",
                    admin_b, sch_b, code_b,
                    cashier_a, sch_a, f"{code_a}-C-001", f"{code_a}-C-001",
                    PasswordService.hash_password("CashierPass#2026"),
                ),
            )
    db.close_all()

    provider = _MockProvider(
        {
            "tok-admin-a": VerifiedLegacyIdentity(admin_a, sch_a, "TEACHER_ADMIN", "ADMIN", "mock"),
            "tok-teacher-a": VerifiedLegacyIdentity(teacher_a, sch_a, "TEACHER", "TEACHER", "mock"),
            "tok-teacher-other": VerifiedLegacyIdentity(teacher_other, sch_a, "TEACHER", "TEACHER", "mock"),
            "tok-qr-a": VerifiedLegacyIdentity(qr_staff_a, sch_a, "QR_STAFF", "STAFF", "mock"),
            "tok-admin-b": VerifiedLegacyIdentity(admin_b, sch_b, "TEACHER_ADMIN", "ADMIN", "mock"),
        }
    )

    storage_dir = tmp_path / "private_storage"
    app = create_app(
        config_name="testing",
        config_overrides={
            "ERP_DATABASE_URL": migrated_scratch_db_url,
            "ERP_SECRET_KEY": "step7-app-secret-key-at-least-64-bytes-long-for-hmac-safety-pad0001",
            "ERP_JWT_SECRET_KEY": "step7-jwt-secret-key-at-least-64-bytes-long-for-hmac-safety-pad0002",
            "ERP_STORAGE_ROOT": str(storage_dir),
            **get_test_app_pool_overrides(migrated_scratch_db_url, local_maxconn=8),
        },
        load_dotenv_file=False,
        legacy_identity_provider=provider,
    )

    sa_name = f"s7sa_{uuid.uuid4().hex[:6]}"
    app.extensions["super_admin_service"].create_super_admin(
        username=sa_name,
        display_name="Step7 SA",
        password="SuperAdminStrong#2026!",
    )

    client = app.test_client()

    def xch(tok: str) -> str:
        r = client.post("/api/erp/auth/exchange", json={"legacy_token": tok})
        assert r.status_code == 200
        return r.get_json()["data"]["access_token"]

    sa_r = client.post(
        "/api/erp/auth/super-admin/login",
        json={"username": sa_name, "password": "SuperAdminStrong#2026!"},
    )
    assert sa_r.status_code == 200

    toks = {
        "super_admin": sa_r.get_json()["data"]["access_token"],
        "admin_a": xch("tok-admin-a"),
        "teacher_a": xch("tok-teacher-a"),
        "teacher_other": xch("tok-teacher-other"),
        "qr_staff_a": xch("tok-qr-a"),
        "admin_b": xch("tok-admin-b"),
    }

    now = datetime.now(timezone.utc)
    for sid in (sch_a, sch_b):
        for scope in ("ERP", "ATTENDANCE"):
            r_sub = client.post(
                f"/api/erp/platform/schools/{sid}/subscriptions",
                headers=_h(toks["super_admin"]),
                json={
                    "subscription_scope": scope,
                    "plan_code": f"{scope}-PRO",
                    "plan_name": f"{scope} Pro",
                    "status": "ACTIVE",
                    "starts_at": (now - timedelta(days=1)).isoformat(),
                    "ends_at": (now + timedelta(days=365)).isoformat(),
                },
            )
            assert r_sub.status_code == 201

    c_login = client.post(
        "/api/erp/auth/cashier/login",
        json={"username": f"{code_a}-C-001", "password": "CashierPass#2026"},
    )
    assert c_login.status_code == 200
    toks["cashier_a"] = c_login.get_json()["data"]["access_token"]

    # Seed Academic Setup for School A and School B
    ay_a = client.post(
        "/api/erp/academics/sessions",
        headers=_h(toks["admin_a"]),
        json={"year_code": "2025-26", "name": "AY 2025-26", "start_date": "2025-04-01", "end_date": "2026-03-31"},
    ).get_json()["data"]["session"]["id"]
    assert client.post(f"/api/erp/academics/sessions/{ay_a}/activate", headers=_h(toks["admin_a"])).status_code == 200

    ay_a_closed = client.post(
        "/api/erp/academics/sessions",
        headers=_h(toks["admin_a"]),
        json={"year_code": "2024-25", "name": "AY 2024-25", "start_date": "2024-04-01", "end_date": "2025-03-31"},
    ).get_json()["data"]["session"]["id"]
    assert client.post(f"/api/erp/academics/sessions/{ay_a_closed}/close", headers=_h(toks["admin_a"])).status_code == 200

    cls_1 = client.post(
        "/api/erp/academics/classes",
        headers=_h(toks["admin_a"]),
        json={"class_code": "G1", "name": "Grade 1", "numeric_order": 1},
    ).get_json()["data"]["class"]["id"]
    sec_1a = client.post(
        "/api/erp/academics/sections",
        headers=_h(toks["admin_a"]),
        json={"class_id": cls_1, "name": "Section A", "capacity": 10},
    ).get_json()["data"]["section"]["id"]

    # Assign teacher_a as class teacher to sec_1a
    assert (
        client.post(
            "/api/erp/academics/teacher-assignments",
            headers=_h(toks["admin_a"]),
            json={
                "assignment_type": "CLASS_TEACHER",
                "academic_year_id": ay_a,
                "class_id": cls_1,
                "section_id": sec_1a,
                "teacher_id": teacher_a,
            },
        ).status_code
        == 201
    )

    # Seed School B year + class
    ay_b = client.post(
        "/api/erp/academics/sessions",
        headers=_h(toks["admin_b"]),
        json={"year_code": "2025-26", "name": "AY B 2025-26", "start_date": "2025-04-01", "end_date": "2026-03-31"},
    ).get_json()["data"]["session"]["id"]
    assert client.post(f"/api/erp/academics/sessions/{ay_b}/activate", headers=_h(toks["admin_b"])).status_code == 200
    cls_b = client.post(
        "/api/erp/academics/classes",
        headers=_h(toks["admin_b"]),
        json={"class_code": "G1", "name": "Grade 1 B", "numeric_order": 1},
    ).get_json()["data"]["class"]["id"]

    try:
        yield {
            "app": app,
            "client": client,
            "sch_a": sch_a,
            "sch_b": sch_b,
            "tokens": toks,
            "ay_a": ay_a,
            "ay_a_closed": ay_a_closed,
            "cls_1": cls_1,
            "sec_1a": sec_1a,
            "ay_b": ay_b,
            "cls_b": cls_b,
            "storage_dir": storage_dir,
        }
    finally:
        app.extensions["db"].close_all()


def test_admission_lifecycle_validation_and_search(step7_env):
    c = step7_env["client"]
    h = _h(step7_env["tokens"]["admin_a"])

    # Closed session admission must be rejected
    r_closed = c.post(
        "/api/erp/admissions/applications",
        headers=h,
        json={
            "academic_year_id": step7_env["ay_a_closed"],
            "applied_class_id": step7_env["cls_1"],
            "student_name": "Closed Applicant",
            "guardian_name": "Parent C",
            "guardian_phone": "9811111111",
        },
    )
    assert r_closed.status_code == 409

    # Create INQUIRY -> submit -> verify -> approve
    r1 = c.post(
        "/api/erp/admissions/applications",
        headers=h,
        json={
            "academic_year_id": step7_env["ay_a"],
            "applied_class_id": step7_env["cls_1"],
            "student_name": "Aarav Sharma",
            "date_of_birth": "2018-05-10",
            "gender": "MALE",
            "guardian_name": "Rajesh Sharma",
            "guardian_phone": "+91 98111-22333",
            "guardian_email": "rajesh@example.com",
            "admission_status": "INQUIRY",
        },
    )
    assert r1.status_code == 201
    app1 = r1.get_json()["data"]["application"]
    assert app1["admission_status"] == "INQUIRY"
    assert "-APP-" in app1["application_no"]

    assert c.post(f"/api/erp/admissions/applications/{app1['id']}/submit", headers=h).get_json()["data"]["application"]["admission_status"] == "APPLIED"
    assert c.post(f"/api/erp/admissions/applications/{app1['id']}/verify-documents", headers=h).get_json()["data"]["application"]["admission_status"] == "DOCUMENTS_VERIFIED"

    # PATCH update allowed field
    r_upd = c.patch(
        f"/api/erp/admissions/applications/{app1['id']}",
        headers=h,
        json={"previous_school": "Little Stars Preschool"},
    )
    assert r_upd.status_code == 200
    assert r_upd.get_json()["data"]["application"]["previous_school"] == "Little Stars Preschool"

    # Reject requires reason
    r_rej_app = c.post(
        "/api/erp/admissions/applications",
        headers=h,
        json={
            "academic_year_id": step7_env["ay_a"],
            "applied_class_id": step7_env["cls_1"],
            "student_name": "Reject Candidate",
            "guardian_name": "Parent R",
            "guardian_phone": "9822222222",
        },
    )
    rej_id = r_rej_app.get_json()["data"]["application"]["id"]
    assert c.post(f"/api/erp/admissions/applications/{rej_id}/reject", headers=h, json={}).status_code == 400
    r_rej = c.post(
        f"/api/erp/admissions/applications/{rej_id}/reject",
        headers=h,
        json={"reason": "Incomplete birth record"},
    )
    assert r_rej.status_code == 200
    assert r_rej.get_json()["data"]["application"]["admission_status"] == "REJECTED"

    # Cannot convert rejected application
    assert c.post(f"/api/erp/admissions/applications/{rej_id}/convert", headers=h, json={"admission_no": "ADM-REJ"}).status_code == 409

    # List & search filter
    r_list = c.get("/api/erp/admissions/applications?search=Aarav&limit=10", headers=h)
    assert r_list.status_code == 200
    assert any(row["id"] == app1["id"] for row in r_list.get_json()["data"]["applications"])


def test_admission_conversion_idempotency_concurrency_and_direct_admit(step7_env):
    c = step7_env["client"]
    h = _h(step7_env["tokens"]["admin_a"])

    # Create & approve an application for concurrent conversion
    r_app = c.post(
        "/api/erp/admissions/applications",
        headers=h,
        json={
            "academic_year_id": step7_env["ay_a"],
            "applied_class_id": step7_env["cls_1"],
            "student_name": "Diya Nair",
            "date_of_birth": "2018-02-14",
            "gender": "FEMALE",
            "guardian_name": "Meera Nair",
            "guardian_phone": "9844001122",
        },
    )
    aid = r_app.get_json()["data"]["application"]["id"]
    assert c.post(f"/api/erp/admissions/applications/{aid}/approve", headers=h).status_code == 200

    # Concurrent conversion race -> only 1 succeeds with 201, others fail with 409
    barrier = threading.Barrier(4)
    statuses: list[int] = []
    lock = threading.Lock()

    def _worker(idx: int) -> None:
        cli = step7_env["app"].test_client()
        barrier.wait(timeout=10)
        resp = cli.post(
            f"/api/erp/admissions/applications/{aid}/convert",
            headers=h,
            json={
                "admission_no": f"ADM-RACE-{idx}",
                "section_id": step7_env["sec_1a"],
                "roll_no": f"R-RACE-{idx}",
                "idempotency_key": f"race-key-{idx}",
            },
        )
        with lock:
            statuses.append(resp.status_code)

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    join_timeout = get_test_thread_join_timeout(step7_env["app"].extensions["erp_config"].ERP_DATABASE_URL, 15)
    for t in threads:
        t.join(timeout=join_timeout)

    assert sorted(statuses) == [201, 409, 409, 409]

    # Create, approve & convert with idempotency key + replay
    r2 = c.post(
        "/api/erp/admissions/applications",
        headers=h,
        json={
            "academic_year_id": step7_env["ay_a"],
            "applied_class_id": step7_env["cls_1"],
            "student_name": "Kabir Mehta",
            "guardian_name": "Suresh Mehta",
            "guardian_phone": "9855001122",
        },
    )
    aid2 = r2.get_json()["data"]["application"]["id"]
    assert c.post(f"/api/erp/admissions/applications/{aid2}/approve", headers=h).status_code == 200

    conv1 = c.post(
        f"/api/erp/admissions/applications/{aid2}/convert",
        headers=h,
        json={"admission_no": "ADM-2025-002", "section_id": step7_env["sec_1a"], "roll_no": "02", "idempotency_key": "idem-adm-2"},
    )
    assert conv1.status_code == 201
    conv_data = conv1.get_json()["data"]
    assert conv_data["student_code"].startswith("S")
    assert conv_data["already_converted"] is False

    # Same idempotency key returns 200 idempotent replay without duplicate student
    conv_replay = c.post(
        f"/api/erp/admissions/applications/{aid2}/convert",
        headers=h,
        json={"admission_no": "ADM-2025-002", "section_id": step7_env["sec_1a"], "roll_no": "02", "idempotency_key": "idem-adm-2"},
    )
    assert conv_replay.status_code == 200
    assert conv_replay.get_json()["data"]["already_converted"] is True
    assert conv_replay.get_json()["data"]["student_id"] == conv_data["student_id"]

    # Direct admit workflow creates application + student + guardian + enrollment atomically
    r_direct = c.post(
        "/api/erp/admissions/applications",
        headers=h,
        json={
            "academic_year_id": step7_env["ay_a"],
            "applied_class_id": step7_env["cls_1"],
            "student_name": "Rohan Verma",
            "guardian_name": "Anita Verma",
            "guardian_phone": "9866001122",
            "direct_admit": True,
            "admission_no": "ADM-2025-003",
            "section_id": step7_env["sec_1a"],
            "roll_no": "03",
        },
    )
    assert r_direct.status_code == 201
    assert r_direct.get_json()["data"]["student_id"]
    assert r_direct.get_json()["data"]["enrollment_id"]


def test_student_profiles_private_files_exif_bomb_and_scoping(step7_env):
    c = step7_env["client"]
    h_admin = _h(step7_env["tokens"]["admin_a"])
    h_teacher = _h(step7_env["tokens"]["teacher_a"])
    h_other_t = _h(step7_env["tokens"]["teacher_other"])
    h_cashier = _h(step7_env["tokens"]["cashier_a"])

    # Direct admit student in Teacher A's section sec_1a
    stu_data = c.post(
        "/api/erp/admissions/applications",
        headers=h_admin,
        json={
            "academic_year_id": step7_env["ay_a"],
            "applied_class_id": step7_env["cls_1"],
            "student_name": "Ishaan Kapoor",
            "guardian_name": "Neha Kapoor",
            "guardian_phone": "9877001122",
            "direct_admit": True,
            "admission_no": "ADM-PROF-1",
            "section_id": step7_env["sec_1a"],
            "roll_no": "10",
        },
    ).get_json()["data"]
    sid = stu_data["student_id"]

    # Profile PATCH allowlist + admission_no immutability
    assert c.patch(f"/api/erp/students/{sid}", headers=h_admin, json={"blood_group": "O+"}).status_code == 200
    assert c.patch(f"/api/erp/students/{sid}", headers=h_admin, json={"admission_no": "TAMPER-1"}).status_code == 409
    assert c.patch(f"/api/erp/students/{sid}", headers=h_admin, json={"status": "PASSED_OUT"}).status_code == 400
    assert c.patch(f"/api/erp/students/{sid}", headers=h_admin, json={"student_code": "S9999"}).status_code == 400

    # Teacher A (assigned to sec_1a) gets minimal profile; Teacher Other (not assigned) gets 403
    rt = c.get(f"/api/erp/students/{sid}", headers=h_teacher)
    assert rt.status_code == 200
    assert "address" not in rt.get_json()["data"]
    assert c.get(f"/api/erp/students/{sid}", headers=h_other_t).status_code == 403
    assert c.get(f"/api/erp/students/{sid}/promotion-history", headers=h_other_t).status_code == 403

    # Cashier gets minimal read, blocked from writes and blocked from student documents
    rc = c.get(f"/api/erp/students/{sid}", headers=h_cashier)
    assert rc.status_code == 200
    assert "blood_group" not in rc.get_json()["data"]
    assert c.patch(f"/api/erp/students/{sid}", headers=h_cashier, json={"city": "Delhi"}).status_code == 403
    assert c.get(f"/api/erp/students/{sid}/documents", headers=h_cashier).status_code == 403
    assert c.get(f"/api/erp/students/{sid}/documents", headers=h_teacher).status_code == 403

    # Upload EXIF JPEG photo -> re-encoded, EXIF stripped, bounded <= 800x800, no storage_key leaked
    jpeg_bytes = _make_jpeg_with_exif(size=(1200, 1000))
    r_up = c.post(
        f"/api/erp/students/{sid}/photo",
        headers=h_admin,
        data={"file": (io.BytesIO(jpeg_bytes), "../../evil_photo.jpg")},
        content_type="multipart/form-data",
    )
    assert r_up.status_code == 201
    doc = r_up.get_json()["data"]["document"]
    assert "storage_key" not in doc
    assert "storage_root" not in str(doc)
    assert doc["mime_type"] == "image/jpeg"

    # Download private photo via authenticated route with nosniff
    r_dl = c.get(doc["download_url"], headers=h_admin)
    assert r_dl.status_code == 200
    assert r_dl.headers.get("X-Content-Type-Options") == "nosniff"
    with Image.open(io.BytesIO(r_dl.data)) as clean_img:
        assert clean_img.width <= 800 and clean_img.height <= 800
        assert len(clean_img.getexif()) == 0

    # Cashier / Teacher / School B blocked from file download
    assert c.get(doc["download_url"], headers=h_cashier).status_code == 403
    assert c.get(doc["download_url"], headers=h_teacher).status_code == 403
    assert c.get(doc["download_url"], headers=_h(step7_env["tokens"]["admin_b"])).status_code == 404

    # Decompression bomb PNG rejected
    bomb_bytes = _make_decompression_bomb_png()
    r_bomb = c.post(
        f"/api/erp/students/{sid}/photo",
        headers=h_admin,
        data={"file": (io.BytesIO(bomb_bytes), "bomb.png")},
        content_type="multipart/form-data",
    )
    assert r_bomb.status_code == 400

    # Disguised executable rejected
    r_exe = c.post(
        f"/api/erp/students/{sid}/documents",
        headers=h_admin,
        data={"category": "DOCUMENT", "file": (io.BytesIO(b"MZ\x90\x00\x03\x00fake-exe"), "malware.pdf")},
        content_type="multipart/form-data",
    )
    assert r_exe.status_code == 400

    # Valid PDF accepted
    r_pdf = c.post(
        f"/api/erp/students/{sid}/documents",
        headers=h_admin,
        data={
            "category": "BIRTH_CERT",
            "file": (io.BytesIO(b"%PDF-1.4\n%Valid Birth Certificate\n1 0 obj\n<<>>\nendobj\n%%EOF\n"), "birth.pdf"),
        },
        content_type="multipart/form-data",
    )
    assert r_pdf.status_code == 201


def test_guardians_history_duplicate_confirmation_and_siblings(step7_env):
    c = step7_env["client"]
    h_admin = _h(step7_env["tokens"]["admin_a"])
    h_cashier = _h(step7_env["tokens"]["cashier_a"])
    h_teacher = _h(step7_env["tokens"]["teacher_a"])

    # Two children sharing one parent
    s1 = c.post(
        "/api/erp/admissions/applications",
        headers=h_admin,
        json={
            "academic_year_id": step7_env["ay_a"],
            "applied_class_id": step7_env["cls_1"],
            "student_name": "Sib One",
            "guardian_name": "Vikram Joshi",
            "guardian_phone": "9812345678",
            "direct_admit": True,
            "admission_no": "ADM-SIB-1",
            "section_id": step7_env["sec_1a"],
            "roll_no": "21",
        },
    ).get_json()["data"]["student_id"]

    g1_id = c.get(f"/api/erp/students/{s1}/guardians", headers=h_admin).get_json()["data"]["guardians"][0]["guardian_id"]

    # Attempting to link already-linked guardian without confirm_existing_guardian must raise 409
    r_unconf = c.post(
        "/api/erp/admissions/applications",
        headers=h_admin,
        json={
            "academic_year_id": step7_env["ay_a"],
            "applied_class_id": step7_env["cls_1"],
            "student_name": "Sib Unconfirmed",
            "guardian_name": "Vikram Joshi",
            "guardian_phone": "9812345678",
            "direct_admit": True,
            "admission_no": "ADM-SIB-U",
            "guardian_id": g1_id,
            "confirm_existing_guardian": False,
        },
    )
    assert r_unconf.status_code == 409

    s2_resp = c.post(
        "/api/erp/admissions/applications",
        headers=h_admin,
        json={
            "academic_year_id": step7_env["ay_a"],
            "applied_class_id": step7_env["cls_1"],
            "student_name": "Sib Two",
            "guardian_name": "Vikram Joshi",
            "guardian_phone": "+91 98123-45678",
            "direct_admit": True,
            "admission_no": "ADM-SIB-2",
            "section_id": step7_env["sec_1a"],
            "roll_no": "22",
            "guardian_id": g1_id,
            "confirm_existing_guardian": True,
        },
    )
    assert s2_resp.status_code == 201
    s2 = s2_resp.get_json()["data"]["student_id"]

    # Verified sibling derivation
    r_sib = c.get(f"/api/erp/students/{s1}/siblings", headers=h_admin)
    assert r_sib.status_code == 200
    sibs = r_sib.get_json()["data"]["siblings"]
    assert len(sibs) == 1 and sibs[0]["student_id"] == s2

    # Creating another guardian with same phone never silently auto-merges into existing guardian
    dup_g = c.post("/api/erp/guardians", headers=h_admin, json={"full_name": "Another Relative", "mobile": "9812345678"})
    assert dup_g.status_code == 201
    assert dup_g.get_json()["data"]["guardian"]["id"] != g1_id

    g2 = c.post(
        "/api/erp/guardians",
        headers=h_admin,
        json={"full_name": "Anjali Joshi", "mobile": "9899887766", "email": "anjali@example.com"},
    ).get_json()["data"]["guardian"]

    link_resp = c.post(
        f"/api/erp/students/{s1}/guardians",
        headers=h_admin,
        json={"guardian_id": g2["id"], "relationship": "MOTHER", "is_fee_payer": True},
    )
    assert link_resp.status_code == 201
    link_id = link_resp.get_json()["data"]["guardian_link"]["id"]

    # Soft-end guardian link preserves history and excludes from active links
    assert (
        c.patch(
            f"/api/erp/students/{s1}/guardians/{link_id}",
            headers=h_admin,
            json={"is_active": False, "end_reason": "Custody updated"},
        ).status_code
        == 200
    )
    active_links = c.get(f"/api/erp/students/{s1}/guardians", headers=h_admin).get_json()["data"]["guardians"]
    all_links = c.get(f"/api/erp/students/{s1}/guardians?include_history=true", headers=h_admin).get_json()["data"]["guardians"]
    assert all(lk["is_active"] for lk in active_links)
    assert len(all_links) == len(active_links) + 1

    # Re-link second guardian cleanly after soft-end
    assert (
        c.post(
            f"/api/erp/students/{s1}/guardians",
            headers=h_admin,
            json={"guardian_id": g2["id"], "relationship": "MOTHER"},
        ).status_code
        == 201
    )

    # Inactive guardian cannot be linked and is excluded from siblings
    assert c.patch(f"/api/erp/guardians/{g2['id']}", headers=h_admin, json={"is_active": False}).status_code == 200
    assert (
        c.post(
            f"/api/erp/students/{s2}/guardians",
            headers=h_admin,
            json={"guardian_id": g2["id"], "relationship": "MOTHER"},
        ).status_code
        == 404
    )

    # Cashier read-only guardian access; Teacher denied
    assert c.get(f"/api/erp/students/{s1}/guardians", headers=h_cashier).status_code == 200
    assert c.post("/api/erp/guardians", headers=h_cashier, json={"full_name": "X", "mobile": "9811199911"}).status_code == 403
    assert c.get(f"/api/erp/students/{s1}/guardians", headers=h_teacher).status_code == 403


def test_step7_rbac_entitlements_subscription_and_isolation(step7_env):
    c = step7_env["client"]
    h_admin_a = _h(step7_env["tokens"]["admin_a"])
    h_admin_b = _h(step7_env["tokens"]["admin_b"])
    h_qr = _h(step7_env["tokens"]["qr_staff_a"])
    h_sa = _h(step7_env["tokens"]["super_admin"])
    sch_a = step7_env["sch_a"]

    # Seed an application & student in School A
    app_a = c.post(
        "/api/erp/admissions/applications",
        headers=h_admin_a,
        json={
            "academic_year_id": step7_env["ay_a"],
            "applied_class_id": step7_env["cls_1"],
            "student_name": "Tenant Check",
            "guardian_name": "Parent T",
            "guardian_phone": "9800112233",
        },
    ).get_json()["data"]["application"]
    assert c.post(f"/api/erp/admissions/applications/{app_a['id']}/approve", headers=h_admin_a).status_code == 200

    # QR_STAFF & SUPER_ADMIN blocked from Step 7 school APIs
    assert c.get("/api/erp/students", headers=h_qr).status_code == 403
    assert c.get("/api/erp/admissions/applications", headers=h_qr).status_code == 403
    assert c.get("/api/erp/students", headers=h_sa).status_code == 403
    assert c.get("/api/erp/admissions/applications", headers=h_sa).status_code == 403

    # Cross-tenant isolation (School B Admin -> School A IDs or spoofed school_id)
    assert c.get(f"/api/erp/admissions/applications/{app_a['id']}", headers=h_admin_b).status_code == 404
    assert c.get(f"/api/erp/students?school_id={sch_a}", headers=h_admin_b).status_code == 403

    # Module gates: disabling STUDENTS blocks conversion while ADMISSION stays enabled
    assert c.put(
        f"/api/erp/platform/schools/{sch_a}/modules/STUDENTS",
        headers=h_sa,
        json={"is_enabled": False},
    ).status_code == 200
    assert c.get("/api/erp/admissions/applications", headers=h_admin_a).status_code == 200
    assert c.get("/api/erp/students", headers=h_admin_a).status_code == 403
    assert (
        c.post(
            f"/api/erp/admissions/applications/{app_a['id']}/convert",
            headers=h_admin_a,
            json={"admission_no": "ADM-GATE-1"},
        ).status_code
        == 403
    )
    assert c.put(
        f"/api/erp/platform/schools/{sch_a}/modules/STUDENTS",
        headers=h_sa,
        json={"is_enabled": True},
    ).status_code == 200

    # Attendance-only subscription isolation: expire active ERP subscription -> Step 7 blocked even though ATTENDANCE active
    now = datetime.now(timezone.utc)
    subs_list = c.get(f"/api/erp/platform/schools/{sch_a}/subscriptions?scope=ERP", headers=h_sa).get_json()["data"]["subscriptions"]
    erp_sub_id = subs_list[0]["id"]
    assert (
        c.patch(
            f"/api/erp/platform/schools/{sch_a}/subscriptions/{erp_sub_id}",
            headers=h_sa,
            json={
                "status": "EXPIRED",
                "ends_at": (now - timedelta(hours=2)).isoformat(),
                "grace_until": (now - timedelta(hours=1)).isoformat(),
                "grace_policy": "LOCKED",
            },
        ).status_code
        == 200
    )
    assert c.get("/api/erp/students", headers=h_admin_a).status_code == 403

    # READ_ONLY grace allows GET, blocks POST
    assert (
        c.patch(
            f"/api/erp/platform/schools/{sch_a}/subscriptions/{erp_sub_id}",
            headers=h_sa,
            json={
                "status": "GRACE",
                "ends_at": (now - timedelta(hours=2)).isoformat(),
                "grace_until": (now + timedelta(days=5)).isoformat(),
                "grace_policy": "READ_ONLY",
            },
        ).status_code
        == 200
    )
    assert c.get("/api/erp/students", headers=h_admin_a).status_code == 200
    assert (
        c.post(
            "/api/erp/admissions/applications",
            headers=h_admin_a,
            json={
                "academic_year_id": step7_env["ay_a"],
                "applied_class_id": step7_env["cls_1"],
                "student_name": "Blocked Write",
                "guardian_name": "P",
                "guardian_phone": "9811111111",
            },
        ).status_code
        == 403
    )
