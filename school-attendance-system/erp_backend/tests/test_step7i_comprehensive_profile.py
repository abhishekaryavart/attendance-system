"""Step 7I Comprehensive Tests — Student Profile, Addresses, Guardian Photos, PHI Isolation, Identifiers, Import, CI Roll & Docs."""

from __future__ import annotations

import csv
import io
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import openpyxl
import pytest
from PIL import ExifTags, Image

from app import create_app
from app.legacy.identity_provider import VerifiedLegacyIdentity
from app.utils.exceptions import UnauthorizedError
from tests.conftest import get_test_app_pool_overrides, get_test_db_manager_kwargs


class _MockProvider:
    def __init__(self, mapping: dict[str, VerifiedLegacyIdentity]) -> None:
        self._m = mapping

    def verify_legacy_token(self, t: str) -> VerifiedLegacyIdentity:
        if t not in self._m:
            raise UnauthorizedError("Invalid token.", error_code="INVALID_LEGACY_CREDENTIAL")
        return self._m[t]


def _h(tok: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {tok}"}


def _make_jpeg_with_exif(size: tuple[int, int] = (800, 600)) -> bytes:
    img = Image.new("RGB", size, color=(20, 120, 190))
    exif = Image.Exif()
    exif[ExifTags.Base.Make] = "PrivacyLeakCamera"
    exif[ExifTags.Base.Software] = "GPS-Unit-XYZ"
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())
    return buf.getvalue()


@pytest.fixture()
def step7i_env(migrated_scratch_db_url, tmp_path):
    from app.auth.password_service import PasswordService
    from app.database.pool import DatabaseManager

    db = DatabaseManager(dsn=migrated_scratch_db_url, **get_test_db_manager_kwargs(migrated_scratch_db_url, local_maxconn=4))
    sch_a = str(uuid.uuid4())
    sch_b = str(uuid.uuid4())
    code_a = f"S7IA-{uuid.uuid4().hex[:5].upper()}"
    code_b = f"S7IB-{uuid.uuid4().hex[:5].upper()}"

    admin_a = str(uuid.uuid4())
    teacher_a = str(uuid.uuid4())
    qr_staff_a = str(uuid.uuid4())
    cashier_a = str(uuid.uuid4())
    admin_b = str(uuid.uuid4())

    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
                VALUES
                    (%s, %s, 'Step7I School A', 'ACTIVE', 'APPROVED', TRUE),
                    (%s, %s, 'Step7I School B', 'ACTIVE', 'APPROVED', TRUE);

                INSERT INTO staff_registry
                    (id, school_id, staff_code, source_table, full_name, role, status, is_test)
                VALUES
                    (%s, %s, %s, 'admin_users', 'Admin 7I A', 'TEACHER_ADMIN', 'active', TRUE),
                    (%s, %s, %s, 'teachers', 'Teacher 7I A', 'TEACHER', 'active', TRUE),
                    (%s, %s, %s, 'teachers', 'QR 7I A', 'QR_STAFF', 'active', TRUE),
                    (%s, %s, %s, 'admin_users', 'Admin 7I B', 'TEACHER_ADMIN', 'active', TRUE);

                INSERT INTO erp_users
                    (id, school_id, user_code, username, full_name, mobile, password_hash, role, status)
                VALUES
                    (%s, %s, %s, %s, 'Cashier 7I A', '9811112222', %s, 'CASHIER', 'active');
                """,
                (
                    sch_a, code_a,
                    sch_b, code_b,
                    admin_a, sch_a, code_a,
                    teacher_a, sch_a, f"{code_a}-T-001",
                    qr_staff_a, sch_a, f"{code_a}-QR-001",
                    admin_b, sch_b, code_b,
                    cashier_a, sch_a, f"{code_a}-C-001", f"{code_a}-C-001",
                    PasswordService.hash_password("CashierPass#7I!"),
                ),
            )
    db.close_all()

    provider = _MockProvider(
        {
            "tok-admin-a": VerifiedLegacyIdentity(admin_a, sch_a, "TEACHER_ADMIN", "ADMIN", "mock"),
            "tok-teacher-a": VerifiedLegacyIdentity(teacher_a, sch_a, "TEACHER", "TEACHER", "mock"),
            "tok-qr-a": VerifiedLegacyIdentity(qr_staff_a, sch_a, "QR_STAFF", "STAFF", "mock"),
            "tok-admin-b": VerifiedLegacyIdentity(admin_b, sch_b, "TEACHER_ADMIN", "ADMIN", "mock"),
        }
    )

    storage_dir = tmp_path / "storage_7i"
    app = create_app(
        config_name="testing",
        config_overrides={
            "ERP_DATABASE_URL": migrated_scratch_db_url,
            "ERP_SECRET_KEY": "step7i-secret-key-at-least-64-bytes-long-for-hmac-safety-pad0001",
            "ERP_JWT_SECRET_KEY": "step7i-jwt-secret-key-at-least-64-bytes-long-for-hmac-safety-pad0002",
            "ERP_STORAGE_ROOT": str(storage_dir),
            "ERP_DOCUMENT_MAX_BYTES": 512 * 1024,
            **get_test_app_pool_overrides(migrated_scratch_db_url, local_maxconn=10),
        },
        load_dotenv_file=False,
        legacy_identity_provider=provider,
    )

    sa_name = f"s7isa_{uuid.uuid4().hex[:6]}"
    app.extensions["super_admin_service"].create_super_admin(
        username=sa_name,
        display_name="Step7I SA",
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
        json={"username": f"{code_a}-C-001", "password": "CashierPass#7I!"},
    )
    assert c_login.status_code == 200
    toks["cashier_a"] = c_login.get_json()["data"]["access_token"]

    ay_1 = client.post(
        "/api/erp/academics/sessions",
        headers=_h(toks["admin_a"]),
        json={"year_code": "2026-27", "name": "AY 2026-27", "start_date": "2026-04-01", "end_date": "2027-03-31"},
    ).get_json()["data"]["session"]["id"]
    assert client.post(f"/api/erp/academics/sessions/{ay_1}/activate", headers=_h(toks["admin_a"])).status_code == 200

    ay_2 = client.post(
        "/api/erp/academics/sessions",
        headers=_h(toks["admin_a"]),
        json={"year_code": "2027-28", "name": "AY 2027-28", "start_date": "2027-04-01", "end_date": "2028-03-31"},
    ).get_json()["data"]["session"]["id"]

    cls_1 = client.post(
        "/api/erp/academics/classes",
        headers=_h(toks["admin_a"]),
        json={"class_code": "CLS-1", "name": "Class 1", "numeric_order": 1},
    ).get_json()["data"]["class"]["id"]
    cls_2 = client.post(
        "/api/erp/academics/classes",
        headers=_h(toks["admin_a"]),
        json={"class_code": "CLS-2", "name": "Class 2", "numeric_order": 2},
    ).get_json()["data"]["class"]["id"]
    assert (
        client.patch(
            f"/api/erp/academics/classes/{cls_1}",
            headers=_h(toks["admin_a"]),
            json={"next_class_id": cls_2},
        ).status_code
        == 200
    )

    sec_1a = client.post(
        "/api/erp/academics/sections",
        headers=_h(toks["admin_a"]),
        json={"class_id": cls_1, "name": "A", "capacity": 30},
    ).get_json()["data"]["section"]["id"]

    cls_unsec = client.post(
        "/api/erp/academics/classes",
        headers=_h(toks["admin_a"]),
        json={"class_code": "CLS-UNSEC", "name": "Unsectioned", "numeric_order": 9},
    ).get_json()["data"]["class"]["id"]

    assert (
        client.post(
            "/api/erp/academics/teacher-assignments",
            headers=_h(toks["admin_a"]),
            json={
                "assignment_type": "CLASS_TEACHER",
                "academic_year_id": ay_1,
                "class_id": cls_1,
                "section_id": sec_1a,
                "teacher_id": teacher_a,
            },
        ).status_code
        == 201
    )

    try:
        yield {
            "app": app,
            "client": client,
            "sch_a": sch_a,
            "sch_b": sch_b,
            "tokens": toks,
            "ay_1": ay_1,
            "ay_2": ay_2,
            "cls_1": cls_1,
            "cls_2": cls_2,
            "sec_1a": sec_1a,
            "cls_unsec": cls_unsec,
            "storage_dir": storage_dir,
        }
    finally:
        app.extensions["db"].close_all()


def test_comprehensive_admission_transfer_addresses_medical_identifiers_and_rollback(step7i_env):
    c = step7i_env["client"]
    ha = _h(step7i_env["tokens"]["admin_a"])
    hb = _h(step7i_env["tokens"]["admin_b"])
    ht = _h(step7i_env["tokens"]["teacher_a"])
    hc = _h(step7i_env["tokens"]["cashier_a"])
    hsa = _h(step7i_env["tokens"]["super_admin"])

    # 1. Invalid blood group & admission_type validation
    r_bad_bg = c.post(
        "/api/erp/admissions/applications",
        headers=ha,
        json={
            "academic_year_id": step7i_env["ay_1"],
            "applied_class_id": step7i_env["cls_1"],
            "student_name": "Invalid BG Student",
            "guardian_name": "Guardian One",
            "guardian_phone": "9810000001",
            "blood_group": "X+",
        },
    )
    assert r_bad_bg.status_code == 400

    # 2. Full comprehensive admission creation (same_as_current_address=True + restricted IDs)
    r_create = c.post(
        "/api/erp/admissions/applications",
        headers=ha,
        json={
            "academic_year_id": step7i_env["ay_1"],
            "applied_class_id": step7i_env["cls_1"],
            "student_name": "Ananya Verma",
            "date_of_birth": "2015-08-19",
            "gender": "FEMALE",
            "blood_group": "ab-",
            "nationality": "Indian",
            "category": "GENERAL",
            "religion": "Hindu",
            "identification_mark": "Small mole on left cheek",
            "student_mobile": "9810000011",
            "student_email": "ananya@example.edu",
            "guardian_name": "Rajesh Verma",
            "guardian_phone": "9810000012",
            "guardian_email": "rajesh@example.edu",
            "current_address": {
                "address_line_1": "42 Lotus Enclave",
                "address_line_2": "Sector 14",
                "village_or_locality": "Gomti Nagar",
                "city": "Lucknow",
                "district": "Lucknow",
                "state": "Uttar Pradesh",
                "pincode": "226010",
                "country": "India",
            },
            "same_as_current_address": True,
            "admission_type": "TRANSFER",
            "previous_school": "Sunshine Public School",
            "previous_school_address": "10 Station Road, Kanpur",
            "previous_class": "UKG",
            "previous_education_board": "CBSE",
            "tc_number": "TC-2026-889",
            "tc_date": "2026-03-15",
            "pen_number": "00123456789",
            "apaar_id": "000987654321",
            "transport_required": True,
            "hostel_required": False,
        },
    )
    assert r_create.status_code == 201
    app_data = r_create.get_json()["data"]["application"]
    app_id = app_data["id"]
    assert app_data["blood_group"] == "AB-"
    assert app_data["same_as_current_address"] is True
    assert app_data["current_address"]["pincode"] == "226010"
    assert app_data["permanent_address"]["city"] == "Lucknow"
    assert app_data["pen_number_masked"] == "*******6789"
    assert app_data["apaar_id_masked"] == "********4321"
    assert "pen_number" not in app_data
    assert "apaar_id" not in app_data

    # 3. Admission medical profile (restricted PHI)
    r_med_app = c.put(
        f"/api/erp/admissions/applications/{app_id}/medical-profile",
        headers=ha,
        json={
            "blood_group": "ab+",
            "allergies": "Peanuts, penicillin",
            "existing_medical_conditions": "Mild asthma",
            "regular_medication": "Inhaler PRN",
            "special_medical_requirements": "Keep inhaler in infirmary",
            "disability_requirements": "None",
            "emergency_contact_name": "Meera Verma",
            "emergency_contact_relationship": "AUNT",
            "emergency_contact_number": "9810000099",
        },
    )
    assert r_med_app.status_code == 200
    assert r_med_app.get_json()["data"]["medical_profile"]["blood_group"] == "AB+"

    # 4. General admission list omits restricted gov IDs, medical & demographic extras
    r_app_list = c.get("/api/erp/admissions/applications", headers=ha)
    assert r_app_list.status_code == 200
    listed_app = next(x for x in r_app_list.get_json()["data"]["applications"] if x["id"] == app_id)
    for forbidden_k in ("pen_number", "apaar_id", "allergies", "existing_medical_conditions", "religion", "category"):
        assert forbidden_k not in listed_app

    # 5. Restricted admission identifiers endpoint returns raw leading zeros
    assert c.get(f"/api/erp/admissions/applications/{app_id}/identifiers", headers=ht).status_code == 403
    r_app_ids = c.get(f"/api/erp/admissions/applications/{app_id}/identifiers", headers=ha)
    assert r_app_ids.status_code == 200
    assert r_app_ids.get_json()["data"]["identifiers"]["pen_number"] == "00123456789"
    assert r_app_ids.get_json()["data"]["identifiers"]["apaar_id"] == "000987654321"

    # 6. Approve and convert admission -> student
    assert c.post(f"/api/erp/admissions/applications/{app_id}/approve", headers=ha).status_code == 200
    r_conv = c.post(
        f"/api/erp/admissions/applications/{app_id}/convert",
        headers=ha,
        json={
            "admission_no": "ADM-7I-001",
            "section_id": step7i_env["sec_1a"],
            "roll_no": "A01",
            "is_emergency_contact": True,
        },
    )
    assert r_conv.status_code == 201
    conv_data = r_conv.get_json()["data"]
    stu_id = conv_data["student_id"]
    guard_id = conv_data["guardian_id"]

    # Verify full field transfer onto student & medical profile
    r_stu = c.get(f"/api/erp/students/{stu_id}", headers=ha)
    assert r_stu.status_code == 200
    stu = r_stu.get_json()["data"]
    assert stu["blood_group"] == "AB+"
    assert stu["nationality"] == "Indian"
    assert stu["religion"] == "Hindu"
    assert stu["category"] == "GENERAL"
    assert stu["identification_mark"] == "Small mole on left cheek"
    assert stu["admission_type"] == "TRANSFER"
    assert stu["previous_school_address"] == "10 Station Road, Kanpur"
    assert stu["previous_class"] == "UKG"
    assert stu["previous_education_board"] == "CBSE"
    assert stu["tc_number"] == "TC-2026-889"
    assert stu["tc_date"] == "2026-03-15"
    assert stu["transport_required"] is True
    assert stu["hostel_required"] is False
    assert stu["pen_number_masked"] == "*******6789"
    assert stu["apaar_id_masked"] == "********4321"
    assert "pen_number" not in stu
    assert "allergies" not in stu

    # 7. Dual address independence check: updating current_address leaves permanent_address untouched
    r_addr_upd = c.patch(
        f"/api/erp/students/{stu_id}",
        headers=ha,
        json={
            "current_address": {"address_line_1": "99 Hostel Wing", "city": "Noida", "pincode": "201301"},
        },
    )
    assert r_addr_upd.status_code == 200
    stu_after = r_addr_upd.get_json()["data"]["student"]
    assert stu_after["current_address"]["city"] == "Noida"
    assert stu_after["current_address"]["pincode"] == "201301"
    assert stu_after["permanent_address"]["city"] == "Lucknow"
    assert stu_after["permanent_address"]["pincode"] == "226010"

    # 8. Guardian is_emergency_contact link + guardian photo upload/download + EXIF strip + soft-end clears emergency
    r_links = c.get(f"/api/erp/students/{stu_id}/guardians", headers=ha)
    assert r_links.status_code == 200
    link_id = r_links.get_json()["data"]["guardians"][0]["id"]
    assert r_links.get_json()["data"]["guardians"][0]["is_emergency_contact"] is True

    r_gphoto = c.post(
        f"/api/erp/guardians/{guard_id}/photo",
        headers=ha,
        data={"file": (io.BytesIO(_make_jpeg_with_exif()), "guardian.jpg")},
        content_type="multipart/form-data",
    )
    assert r_gphoto.status_code == 201
    gfile_id = r_gphoto.get_json()["data"]["document"]["id"]

    r_gdet = c.get(f"/api/erp/guardians/{guard_id}", headers=ha)
    assert r_gdet.status_code == 200
    assert r_gdet.get_json()["data"]["guardian"]["photo_file_id"] == gfile_id
    r_gcash = c.get(f"/api/erp/guardians/{guard_id}", headers=hc)
    assert r_gcash.status_code == 200
    assert "photo_file_id" not in r_gcash.get_json()["data"]["guardian"]
    assert c.post(f"/api/erp/guardians/{guard_id}/photo", headers=hb, data={"file": (io.BytesIO(_make_jpeg_with_exif()), "x.jpg")}, content_type="multipart/form-data").status_code == 404
    assert c.get(f"/api/erp/students/{stu_id}", headers=hb).status_code == 404
    assert c.patch(f"/api/erp/students/{stu_id}", headers=hb, json={"nationality": "Other"}).status_code == 404

    r_gdocs = c.get(f"/api/erp/guardians/{guard_id}/documents", headers=ha)
    assert r_gdocs.status_code == 200
    assert any(d["id"] == gfile_id for d in r_gdocs.get_json()["data"]["documents"])
    assert c.get(f"/api/erp/guardians/{guard_id}/documents", headers=hc).status_code == 403

    r_dl = c.get(f"/api/erp/files/{gfile_id}/download", headers=ha)
    assert r_dl.status_code == 200
    assert r_dl.headers["X-Content-Type-Options"] == "nosniff"
    assert "no-store" in r_dl.headers["Cache-Control"]
    img_back = Image.open(io.BytesIO(r_dl.data))
    assert len(img_back.getexif()) == 0
    assert c.get(f"/api/erp/files/{gfile_id}/download", headers=hb).status_code == 404

    # Soft-ending guardian link preserves history and clears is_emergency_contact
    assert (
        c.patch(
            f"/api/erp/students/{stu_id}/guardians/{link_id}",
            headers=ha,
            json={"is_active": False, "end_reason": "Primary guardian changed"},
        ).status_code
        == 200
    )
    r_hist_links = c.get(f"/api/erp/students/{stu_id}/guardians?include_history=true", headers=ha)
    assert r_hist_links.status_code == 200
    ended_link = next(x for x in r_hist_links.get_json()["data"]["guardians"] if x["id"] == link_id)
    assert ended_link["is_active"] is False
    assert ended_link["is_emergency_contact"] is False

    # 9. Medical profile RBAC isolation & PHI-free audit log check
    assert c.get(f"/api/erp/students/{stu_id}/medical-profile", headers=ht).status_code == 403
    assert c.get(f"/api/erp/students/{stu_id}/medical-profile", headers=hc).status_code == 403
    assert c.get(f"/api/erp/students/{stu_id}/medical-profile", headers=hsa).status_code == 403
    assert c.get(f"/api/erp/students/{stu_id}/medical-profile", headers=hb).status_code == 404

    r_smed = c.get(f"/api/erp/students/{stu_id}/medical-profile", headers=ha)
    assert r_smed.status_code == 200
    med = r_smed.get_json()["data"]["medical_profile"]
    assert med["blood_group"] == "AB+"
    assert med["allergies"] == "Peanuts, penicillin"
    assert med["emergency_contact_number"] == "9810000099"

    # General student list & teacher minimal view must NOT expose medical/PEN/APAAR
    r_slist = c.get("/api/erp/students", headers=ha)
    assert r_slist.status_code == 200
    assert "allergies" not in r_slist.get_json()["data"]["students"][0]
    assert "pen_number" not in r_slist.get_json()["data"]["students"][0]
    r_tstu = c.get(f"/api/erp/students/{stu_id}", headers=ht)
    assert r_tstu.status_code == 200
    assert "pen_number_masked" not in r_tstu.get_json()["data"]
    assert "allergies" not in r_tstu.get_json()["data"]

    # Check audit log does not contain raw PHI values
    with step7i_env["app"].extensions["db"].connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT details::text FROM erp_audit_logs WHERE school_id = %s AND action LIKE '%%MEDICAL%%';",
                (step7i_env["sch_a"],),
            )
            audit_texts = [r[0] for r in cur.fetchall()]
    assert len(audit_texts) >= 2
    assert all("Peanuts" not in txt and "inhaler" not in txt for txt in audit_texts)

    # 10. Restricted Identifiers RBAC + Duplicate PEN atomic conversion rollback
    assert c.get(f"/api/erp/students/{stu_id}/identifiers", headers=ht).status_code == 403
    assert c.get(f"/api/erp/students/{stu_id}/identifiers", headers=hc).status_code == 403
    assert c.get(f"/api/erp/students/{stu_id}/identifiers", headers=hb).status_code == 404

    r_sids = c.get(f"/api/erp/students/{stu_id}/identifiers", headers=ha)
    assert r_sids.status_code == 200
    assert r_sids.get_json()["data"]["identifiers"]["pen_number"] == "00123456789"

    assert c.patch(f"/api/erp/students/{stu_id}/identifiers", headers=ht, json={"apaar_id": "000111222333"}).status_code == 403
    r_upd_id = c.patch(f"/api/erp/students/{stu_id}/identifiers", headers=ha, json={"apaar_id": "000111222333"})
    assert r_upd_id.status_code == 200
    assert r_upd_id.get_json()["data"]["identifiers"]["apaar_id"] == "000111222333"

    # Duplicate PEN fails cleanly during atomic conversion without creating partial student/enrollment
    r_app2 = c.post(
        "/api/erp/admissions/applications",
        headers=ha,
        json={
            "academic_year_id": step7i_env["ay_1"],
            "applied_class_id": step7i_env["cls_1"],
            "student_name": "Duplicate PEN Candidate",
            "guardian_name": "Guardian Two",
            "guardian_phone": "9810000055",
            "pen_number": "00123456789",
        },
    )
    assert r_app2.status_code == 201
    app2_id = r_app2.get_json()["data"]["application"]["id"]
    assert c.post(f"/api/erp/admissions/applications/{app2_id}/approve", headers=ha).status_code == 200
    r_fail_conv = c.post(
        f"/api/erp/admissions/applications/{app2_id}/convert",
        headers=ha,
        json={"admission_no": "ADM-7I-ROLLBACK"},
    )
    assert r_fail_conv.status_code == 409
    r_chk2 = c.get(f"/api/erp/admissions/applications/{app2_id}", headers=ha)
    assert r_chk2.get_json()["data"]["application"]["admission_status"] == "APPROVED"

    # 11. Extended private document categories (PREVIOUS_MARKSHEET, ADDRESS_PROOF) + size limit
    for cat in ("PREVIOUS_MARKSHEET", "ADDRESS_PROOF"):
        up = c.post(
            f"/api/erp/students/{stu_id}/documents",
            headers=ha,
            data={"category": cat, "file": (io.BytesIO(b"%PDF-1.4\n% 1 0 obj << /Type /Catalog >> endobj\n%%EOF\n"), f"{cat.lower()}.pdf")},
            content_type="multipart/form-data",
        )
        assert up.status_code == 201
        assert up.get_json()["data"]["document"]["category"] == cat

    too_big = c.post(
        f"/api/erp/students/{stu_id}/documents",
        headers=ha,
        data={"category": "ADDRESS_PROOF", "file": (io.BytesIO(b"A" * (600 * 1024)), "huge.pdf")},
        content_type="multipart/form-data",
    )
    assert too_big.status_code == 400
    assert too_big.get_json()["error"]["code"] == "FILE_TOO_LARGE"


def test_case_insensitive_roll_uniqueness_promotion_and_concurrency(step7i_env):
    c = step7i_env["client"]
    ha = _h(step7i_env["tokens"]["admin_a"])

    # Direct admit with roll A05 in section A
    s1 = c.post(
        "/api/erp/admissions/applications",
        headers=ha,
        json={
            "academic_year_id": step7i_env["ay_1"],
            "applied_class_id": step7i_env["cls_1"],
            "student_name": "Roll Alpha",
            "guardian_name": "G Alpha",
            "guardian_phone": "9812000001",
            "direct_admit": True,
            "admission_no": "ADM-RL-01",
            "section_id": step7i_env["sec_1a"],
            "roll_no": "A05",
        },
    )
    assert s1.status_code == 201
    e1 = s1.get_json()["data"]["enrollment_id"]

    # Case-insensitive & whitespace duplicate ' a05 ' rejected
    s2 = c.post(
        "/api/erp/admissions/applications",
        headers=ha,
        json={
            "academic_year_id": step7i_env["ay_1"],
            "applied_class_id": step7i_env["cls_1"],
            "student_name": "Roll Beta",
            "guardian_name": "G Beta",
            "guardian_phone": "9812000002",
            "direct_admit": True,
            "admission_no": "ADM-RL-02",
            "section_id": step7i_env["sec_1a"],
            "roll_no": " a05 ",
        },
    )
    assert s2.status_code == 409

    # Unsectioned class also enforces case-insensitive uniqueness
    u1 = c.post(
        "/api/erp/admissions/applications",
        headers=ha,
        json={
            "academic_year_id": step7i_env["ay_1"],
            "applied_class_id": step7i_env["cls_unsec"],
            "student_name": "Unsec One",
            "guardian_name": "G U1",
            "guardian_phone": "9812000003",
            "direct_admit": True,
            "admission_no": "ADM-RL-03",
            "roll_no": "U10",
        },
    )
    assert u1.status_code == 201
    u2 = c.post(
        "/api/erp/admissions/applications",
        headers=ha,
        json={
            "academic_year_id": step7i_env["ay_1"],
            "applied_class_id": step7i_env["cls_unsec"],
            "student_name": "Unsec Two",
            "guardian_name": "G U2",
            "guardian_phone": "9812000004",
            "direct_admit": True,
            "admission_no": "ADM-RL-04",
            "roll_no": "u10",
        },
    )
    assert u2.status_code == 409

    # Promotion batch detects intra-batch case-insensitive roll conflict in preview
    s3 = c.post(
        "/api/erp/admissions/applications",
        headers=ha,
        json={
            "academic_year_id": step7i_env["ay_1"],
            "applied_class_id": step7i_env["cls_1"],
            "student_name": "Roll Gamma",
            "guardian_name": "G Gamma",
            "guardian_phone": "9812000005",
            "direct_admit": True,
            "admission_no": "ADM-RL-05",
            "section_id": step7i_env["sec_1a"],
            "roll_no": "A06",
        },
    )
    assert s3.status_code == 201
    e3 = s3.get_json()["data"]["enrollment_id"]

    r_prom = c.post(
        "/api/erp/students/promotion/preview",
        headers=ha,
        json={
            "destination_academic_year_id": step7i_env["ay_2"],
            "items": [
                {"source_enrollment_id": e1, "decision": "PROMOTE", "roll_no": "B01"},
                {"source_enrollment_id": e3, "decision": "PROMOTE", "roll_no": "b01"},
            ],
        },
    )
    assert r_prom.status_code == 200
    assert r_prom.get_json()["data"]["all_valid"] is False

    # Concurrent case-insensitive roll allocation race ('C01' vs 'c01') -> strictly 1 wins, 1 conflicts
    barrier = threading.Barrier(2)

    def _race_admit(adm_no: str, roll_val: str) -> int:
        cli = step7i_env["app"].test_client()
        barrier.wait(timeout=10)
        resp = cli.post(
            "/api/erp/admissions/applications",
            headers=ha,
            json={
                "academic_year_id": step7i_env["ay_1"],
                "applied_class_id": step7i_env["cls_1"],
                "student_name": f"Race {roll_val}",
                "guardian_name": "Race Guardian",
                "guardian_phone": "9812000099",
                "direct_admit": True,
                "admission_no": adm_no,
                "section_id": step7i_env["sec_1a"],
                "roll_no": roll_val,
            },
        )
        return resp.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_race_admit, "ADM-RACE-1", "C01")
        f2 = pool.submit(_race_admit, "ADM-RACE-2", "c01")
        statuses = sorted([f1.result(), f2.result()])
    assert statuses == [201, 409]

    # Execute valid promotion and verify historical enrollment is preserved alongside destination enrollment
    r_p_ok = c.post(
        "/api/erp/students/promotion/preview",
        headers=ha,
        json={
            "destination_academic_year_id": step7i_env["ay_2"],
            "items": [{"source_enrollment_id": e1, "decision": "PROMOTE", "roll_no": "B01"}],
        },
    )
    assert r_p_ok.status_code == 200 and r_p_ok.get_json()["data"]["all_valid"] is True
    r_exec_ok = c.post(
        "/api/erp/students/promotion/execute",
        headers=ha,
        json={
            "preview_token": r_p_ok.get_json()["data"]["preview_token"],
            "destination_academic_year_id": step7i_env["ay_2"],
            "items": [{"source_enrollment_id": e1, "decision": "PROMOTE", "roll_no": "B01"}],
        },
    )
    assert r_exec_ok.status_code == 200
    stu1_id = s1.get_json()["data"]["student_id"]
    r_hist = c.get(f"/api/erp/students/{stu1_id}/enrollments?current_only=false", headers=ha)
    assert r_hist.status_code == 200
    enrs = r_hist.get_json()["data"]["enrollments"]
    assert len(enrs) == 2
    assert {e["enrollment_status"] for e in enrs} == {"PROMOTED", "ACTIVE"}


def test_extended_bulk_import_csv_xlsx_and_backward_compatibility(step7i_env):
    c = step7i_env["client"]
    ha = _h(step7i_env["tokens"]["admin_a"])

    # 1. Template download excludes restricted PHI/government IDs and includes section_name & extended fields
    tpl_csv = c.get("/api/erp/students/import/template?format=csv", headers=ha)
    assert tpl_csv.status_code == 200
    csv_hdr = next(csv.reader(io.StringIO(tpl_csv.data.decode("utf-8"))))
    assert "section_name" in csv_hdr
    assert "blood_group" in csv_hdr
    assert "current_address_line_1" in csv_hdr
    assert "pen_number" not in csv_hdr
    assert "allergies" not in csv_hdr

    # 2. Backward-compatible 16-column CSV import still succeeds cleanly
    legacy_csv = (
        "admission_no,full_name,academic_year_code,class_code,section_name,roll_no,date_of_birth,gender,"
        "guardian_name,guardian_phone,guardian_relationship,guardian_email,mobile,email,address,previous_school\n"
        "IMP-7I-LEG1,Legacy Import Kid,2026-27,CLS-1,A,R50,2016-01-10,MALE,Parent Leg,9813000001,FATHER,p@ex.com,,,12 Main St,Old School\n"
    )
    r_prev1 = c.post(
        "/api/erp/students/import/preview",
        headers=ha,
        data={"file": (io.BytesIO(legacy_csv.encode("utf-8")), "legacy.csv")},
        content_type="multipart/form-data",
    )
    assert r_prev1.status_code == 201
    b1 = r_prev1.get_json()["data"]
    assert b1["valid_rows"] == 1
    assert b1["failed_rows"] == 0
    r_exec1 = c.post(
        "/api/erp/students/import/execute",
        headers=ha,
        json={"batch_id": b1["batch"]["id"], "preview_hash": b1["batch"]["preview_hash"]},
    )
    assert r_exec1.status_code == 200

    # 3. Restricted column ('pen_number' or 'allergies') rejected outright
    bad_cols_csv = (
        "admission_no,full_name,academic_year_code,class_code,section_name,roll_no,guardian_name,guardian_phone,pen_number\n"
        "IMP-BAD1,Bad Kid,2026-27,CLS-1,A,R51,Parent,9813000002,123456\n"
    )
    r_forbid = c.post(
        "/api/erp/students/import/preview",
        headers=ha,
        data={"file": (io.BytesIO(bad_cols_csv.encode("utf-8")), "forbidden.csv")},
        content_type="multipart/form-data",
    )
    assert r_forbid.status_code == 400

    # 4. Extended XLSX workbook with valid & invalid rows + case-insensitive roll conflict check
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(
        [
            "admission_no", "full_name", "academic_year_code", "class_code", "section_name",
            "roll_no", "guardian_name", "guardian_phone", "blood_group", "nationality",
            "current_address_line_1", "current_city", "current_pincode", "same_as_current_address",
            "admission_type", "tc_number", "tc_date", "guardian_is_emergency_contact",
        ]
    )
    ws.append(
        [
            "IMP-7I-EXT1", "Extended Kid One", "2026-27", "CLS-1", "A",
            "R52", "Parent Ext", "9813000003", "b+", "Indian",
            "77 Park Lane", "Jaipur", "302001", "true",
            "TRANSFER", "TC-901", "2026-03-01", "true",
        ]
    )
    ws.append(
        [
            "IMP-7I-EXT2", "Bad Roll Conflict", "2026-27", "CLS-1", "A",
            "r52", "Parent Conflict", "9813000004", "O+", "Indian",
            "88 Park Lane", "Jaipur", "302001", "true",
            "NEW", "", "", "false",
        ]
    )
    ws.append(
        [
            "IMP-7I-EXT3", "Invalid Blood Group", "2026-27", "CLS-1", "A",
            "R53", "Parent Invalid", "9813000005", "Z+", "Indian",
            "99 Park Lane", "Jaipur", "302001", "true",
            "NEW", "", "", "false",
        ]
    )
    xbuf = io.BytesIO()
    wb.save(xbuf)
    wb.close()

    r_prev2 = c.post(
        "/api/erp/students/import/preview",
        headers=ha,
        data={"file": (io.BytesIO(xbuf.getvalue()), "extended.xlsx")},
        content_type="multipart/form-data",
    )
    assert r_prev2.status_code == 201
    b2 = r_prev2.get_json()["data"]
    assert b2["valid_rows"] == 1
    assert b2["failed_rows"] == 2
    r_exec2 = c.post(
        "/api/erp/students/import/execute",
        headers=ha,
        json={"batch_id": b2["batch"]["id"], "preview_hash": b2["batch"]["preview_hash"], "allow_partial": True},
    )
    assert r_exec2.status_code == 200
    assert r_exec2.get_json()["data"]["batch"]["success_rows"] == 1

    # Verify import error report excludes medical & gov-ID fields and imported student retained extended fields
    r_err_csv = c.get(f"/api/erp/students/import/{b2['batch']['id']}/errors", headers=ha)
    assert r_err_csv.status_code == 200
    err_txt = r_err_csv.data.decode("utf-8").lower()
    assert "pen_number" not in err_txt and "allergies" not in err_txt

    r_found = c.get("/api/erp/students?search=IMP-7I-EXT1", headers=ha)
    assert r_found.status_code == 200
    imp_sid = r_found.get_json()["data"]["students"][0]["id"]
    imp_det = c.get(f"/api/erp/students/{imp_sid}", headers=ha).get_json()["data"]
    assert imp_det["blood_group"] == "B+"
    assert imp_det["nationality"] == "Indian"
    assert imp_det["permanent_address"]["city"] == "Jaipur"
    assert imp_det["tc_number"] == "TC-901"
    assert imp_det["admission_type"] == "TRANSFER"
