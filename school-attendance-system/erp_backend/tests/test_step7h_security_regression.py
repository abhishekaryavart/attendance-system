"""Step 7H Regression Tests — Missing Edge Cases Identified During Step 7 Security & Integrity Audit.

Covers:
1. Roll-number uniqueness WITHOUT sections (`section_id IS NULL`), concurrent race, & historical roll preservation.
2. Concurrent duplicate promotion (`threading.Barrier(2)` across distinct preview tokens).
3. Promotion preview expiry (`exp` in past) and stale preview detection after state mutation.
4. Persistent `HOLD` promotion decision state (no destination enrollment, remains `ACTIVE` + `HOLD`).
5. Import preview expiry (`preview_expires_at` in past) and `idempotency_key` conflict across batches.
6. Oversized upload rejection, `FILES` module disabled gate, and `ADMISSION` document upload/download.
7. `TEACHER` list scoping on `GET /api/erp/students` and `GET /api/erp/enrollments` across sections.
"""

from __future__ import annotations

import io
import threading
import uuid
from datetime import datetime, timedelta, timezone

import pytest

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


@pytest.fixture()
def step7h_env(migrated_scratch_db_url, tmp_path):
    from app.database.pool import DatabaseManager

    db = DatabaseManager(dsn=migrated_scratch_db_url, **get_test_db_manager_kwargs(migrated_scratch_db_url, local_maxconn=4))
    sch_a = str(uuid.uuid4())
    sch_b = str(uuid.uuid4())
    code_a = f"S7H-{uuid.uuid4().hex[:5].upper()}"
    code_b = f"S7HB-{uuid.uuid4().hex[:4].upper()}"
    admin_a = str(uuid.uuid4())
    teacher_a = str(uuid.uuid4())
    admin_b = str(uuid.uuid4())

    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
                VALUES
                    (%s, %s, 'Step7H School A', 'ACTIVE', 'APPROVED', TRUE),
                    (%s, %s, 'Step7H School B', 'ACTIVE', 'APPROVED', TRUE);

                INSERT INTO staff_registry
                    (id, school_id, staff_code, source_table, full_name, role, status, is_test)
                VALUES
                    (%s, %s, %s, 'admin_users', 'Admin A', 'TEACHER_ADMIN', 'active', TRUE),
                    (%s, %s, %s, 'teachers', 'Teacher A', 'TEACHER', 'active', TRUE),
                    (%s, %s, %s, 'admin_users', 'Admin B', 'TEACHER_ADMIN', 'active', TRUE);
                """,
                (
                    sch_a, code_a,
                    sch_b, code_b,
                    admin_a, sch_a, code_a,
                    teacher_a, sch_a, f"{code_a}-T-01",
                    admin_b, sch_b, code_b,
                ),
            )
    db.close_all()

    provider = _MockProvider(
        {
            "tok-admin-a": VerifiedLegacyIdentity(admin_a, sch_a, "TEACHER_ADMIN", "ADMIN", "mock"),
            "tok-teacher-a": VerifiedLegacyIdentity(teacher_a, sch_a, "TEACHER", "TEACHER", "mock"),
            "tok-admin-b": VerifiedLegacyIdentity(admin_b, sch_b, "TEACHER_ADMIN", "ADMIN", "mock"),
        }
    )
    app = create_app(
        config_name="testing",
        config_overrides={
            "ERP_DATABASE_URL": migrated_scratch_db_url,
            "ERP_SECRET_KEY": "step7h-app-secret-key-at-least-64-bytes-long-for-hmac-checks-01",
            "ERP_JWT_SECRET_KEY": "step7h-jwt-secret-key-at-least-64-bytes-long-for-hmac-checks-02",
            "ERP_STORAGE_ROOT": str(tmp_path / "private_storage"),
            "ERP_PHOTO_MAX_BYTES": 20480,
            "ERP_DOCUMENT_MAX_BYTES": 32768,
            **get_test_app_pool_overrides(migrated_scratch_db_url, local_maxconn=8),
        },
        load_dotenv_file=False,
        legacy_identity_provider=provider,
    )

    sa_name = f"s7hsa_{uuid.uuid4().hex[:6]}"
    app.extensions["super_admin_service"].create_super_admin(
        username=sa_name,
        display_name="Step7H SA",
        password="SuperAdminStrong#2026!",
    )
    client = app.test_client()
    sa_tok = client.post(
        "/api/erp/auth/super-admin/login",
        json={"username": sa_name, "password": "SuperAdminStrong#2026!"},
    ).get_json()["data"]["access_token"]

    now = datetime.now(timezone.utc)
    for sid in (sch_a, sch_b):
        client.post(
            f"/api/erp/platform/schools/{sid}/subscriptions",
            headers=_h(sa_tok),
            json={
                "subscription_scope": "ERP",
                "plan_code": "ERP-PRO",
                "plan_name": "ERP Pro",
                "status": "ACTIVE",
                "starts_at": (now - timedelta(days=1)).isoformat(),
                "ends_at": (now + timedelta(days=365)).isoformat(),
            },
        )

    tok_a = client.post("/api/erp/auth/exchange", json={"legacy_token": "tok-admin-a"}).get_json()["data"]["access_token"]
    tok_t = client.post("/api/erp/auth/exchange", json={"legacy_token": "tok-teacher-a"}).get_json()["data"]["access_token"]
    tok_b = client.post("/api/erp/auth/exchange", json={"legacy_token": "tok-admin-b"}).get_json()["data"]["access_token"]
    h = _h(tok_a)

    ay_src = client.post(
        "/api/erp/academics/sessions",
        headers=h,
        json={"year_code": "2025-26", "name": "AY 2025-26", "start_date": "2025-04-01", "end_date": "2026-03-31"},
    ).get_json()["data"]["session"]["id"]
    client.post(f"/api/erp/academics/sessions/{ay_src}/activate", headers=h)
    ay_dest = client.post(
        "/api/erp/academics/sessions",
        headers=h,
        json={"year_code": "2026-27", "name": "AY 2026-27", "start_date": "2026-04-01", "end_date": "2027-03-31"},
    ).get_json()["data"]["session"]["id"]

    cls_2 = client.post(
        "/api/erp/academics/classes",
        headers=h,
        json={"class_code": "G2", "name": "Grade 2", "numeric_order": 2},
    ).get_json()["data"]["class"]["id"]
    cls_1 = client.post(
        "/api/erp/academics/classes",
        headers=h,
        json={"class_code": "G1", "name": "Grade 1", "numeric_order": 1, "next_class_id": cls_2},
    ).get_json()["data"]["class"]["id"]
    sec_1a = client.post("/api/erp/academics/sections", headers=h, json={"class_id": cls_1, "name": "A", "capacity": 20}).get_json()["data"]["section"]["id"]
    sec_1b = client.post("/api/erp/academics/sections", headers=h, json={"class_id": cls_1, "name": "B", "capacity": 20}).get_json()["data"]["section"]["id"]
    sec_2a = client.post("/api/erp/academics/sections", headers=h, json={"class_id": cls_2, "name": "A", "capacity": 20}).get_json()["data"]["section"]["id"]

    assert (
        client.post(
            "/api/erp/academics/teacher-assignments",
            headers=h,
            json={
                "assignment_type": "CLASS_TEACHER",
                "academic_year_id": ay_src,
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
            "h": h,
            "h_teacher": _h(tok_t),
            "h_b": _h(tok_b),
            "h_sa": _h(sa_tok),
            "ay_src": ay_src,
            "ay_dest": ay_dest,
            "cls_1": cls_1,
            "cls_2": cls_2,
            "sec_1a": sec_1a,
            "sec_1b": sec_1b,
            "sec_2a": sec_2a,
        }
    finally:
        app.extensions["db"].close_all()


def _admit(c, h, *, ay_id: str, class_id: str, name: str, adm_no: str, section_id: str | None = None, roll_no: str | None = None) -> dict:
    r = c.post(
        "/api/erp/admissions/applications",
        headers=h,
        json={
            "academic_year_id": ay_id,
            "applied_class_id": class_id,
            "student_name": name,
            "guardian_name": f"Guardian {name}",
            "guardian_phone": f"98{uuid.uuid4().int % 100000000:08d}",
            "direct_admit": True,
            "admission_no": adm_no,
            "section_id": section_id,
            "roll_no": roll_no,
        },
    )
    assert r.status_code == 201, r.get_json()
    return r.get_json()["data"]


def test_class_without_section_roll_uniqueness_race_and_historical_roll_preservation(step7h_env):
    c = step7h_env["client"]
    h = step7h_env["h"]

    # Two students in Grade 1 WITHOUT section: roll_no NULL allowed on both; duplicate non-null roll_no blocked concurrently
    s1 = _admit(c, h, ay_id=step7h_env["ay_src"], class_id=step7h_env["cls_1"], name="NoSec One", adm_no="NS-1", section_id=None, roll_no="NOSEC-01")
    # Same roll in same class without section fails
    r_dup = c.post(
        "/api/erp/admissions/applications",
        headers=h,
        json={
            "academic_year_id": step7h_env["ay_src"],
            "applied_class_id": step7h_env["cls_1"],
            "student_name": "NoSec Dup",
            "guardian_name": "G",
            "guardian_phone": "9811122233",
            "direct_admit": True,
            "admission_no": "NS-DUP",
            "section_id": None,
            "roll_no": "NOSEC-01",
        },
    )
    assert r_dup.status_code == 409

    # Concurrent PATCH assigning same roll_no WITHOUT section -> strictly 1 succeeds, 1 gets 409
    s2 = _admit(c, h, ay_id=step7h_env["ay_src"], class_id=step7h_env["cls_1"], name="NoSec Two", adm_no="NS-2", section_id=None, roll_no=None)
    s3 = _admit(c, h, ay_id=step7h_env["ay_src"], class_id=step7h_env["cls_1"], name="NoSec Three", adm_no="NS-3", section_id=None, roll_no=None)
    barrier = threading.Barrier(2)
    codes: list[int] = []
    lock = threading.Lock()

    def _race(eid: str) -> None:
        cli = step7h_env["app"].test_client()
        barrier.wait(timeout=10)
        resp = cli.patch(f"/api/erp/enrollments/{eid}", headers=h, json={"roll_no": "NOSEC-RACE"})
        with lock:
            codes.append(resp.status_code)

    threads = [threading.Thread(target=_race, args=(s2["enrollment_id"],)), threading.Thread(target=_race, args=(s3["enrollment_id"],))]
    for t in threads:
        t.start()
    join_timeout = get_test_thread_join_timeout(step7h_env["app"].extensions["erp_config"].ERP_DATABASE_URL, 15)
    for t in threads:
        t.join(timeout=join_timeout)
    assert sorted(codes) == [200, 409]

    # Historical roll preservation: promote s1 into ay_dest with roll_no='NOSEC-01' -> historical ay_src row still reserves NOSEC-01
    items = [{"source_enrollment_id": s1["enrollment_id"], "decision": "PROMOTE", "destination_section_id": step7h_env["sec_2a"], "roll_no": "NOSEC-01"}]
    tok = c.post(
        "/api/erp/students/promotion/preview",
        headers=h,
        json={"destination_academic_year_id": step7h_env["ay_dest"], "items": items},
    ).get_json()["data"]["preview_token"]
    assert (
        c.post(
            "/api/erp/students/promotion/execute",
            headers=h,
            json={"preview_token": tok, "destination_academic_year_id": step7h_env["ay_dest"], "items": items},
        ).status_code
        == 200
    )

    # Attempting to assign historical roll_no='NOSEC-01' to s2 in ay_src must STILL conflict cleanly (409)
    assert c.patch(f"/api/erp/enrollments/{s2['enrollment_id']}", headers=h, json={"roll_no": "NOSEC-01"}).status_code == 409
    # Closed source placement immutability on class_id and section_id after closing ay_src
    assert c.post(f"/api/erp/academics/sessions/{step7h_env['ay_src']}/close", headers=h).status_code == 200
    assert c.patch(f"/api/erp/enrollments/{s1['enrollment_id']}", headers=h, json={"class_id": step7h_env["cls_2"]}).status_code == 409
    assert c.patch(f"/api/erp/enrollments/{s1['enrollment_id']}", headers=h, json={"section_id": step7h_env["sec_1a"]}).status_code == 409


def test_concurrent_duplicate_promotion_hold_persistence_expiry_and_stale_preview(step7h_env):
    c = step7h_env["client"]
    h = step7h_env["h"]

    s_race = _admit(c, h, ay_id=step7h_env["ay_src"], class_id=step7h_env["cls_1"], name="Promo Race", adm_no="PR-RACE", section_id=step7h_env["sec_1a"], roll_no="11")
    s_hold = _admit(c, h, ay_id=step7h_env["ay_src"], class_id=step7h_env["cls_1"], name="Hold Keep", adm_no="PR-HOLD", section_id=step7h_env["sec_1a"], roll_no="12")

    # 1. Persistent HOLD decision keeps enrollment ACTIVE + HOLD with zero destination enrollment created
    hold_items = [{"source_enrollment_id": s_hold["enrollment_id"], "decision": "HOLD", "remarks": "Result withheld"}]
    hold_tok = c.post(
        "/api/erp/students/promotion/preview",
        headers=h,
        json={"destination_academic_year_id": step7h_env["ay_dest"], "items": hold_items},
    ).get_json()["data"]["preview_token"]
    assert (
        c.post(
            "/api/erp/students/promotion/execute",
            headers=h,
            json={"preview_token": hold_tok, "destination_academic_year_id": step7h_env["ay_dest"], "items": hold_items},
        ).status_code
        == 200
    )
    hold_enr = c.get(f"/api/erp/enrollments/{s_hold['enrollment_id']}", headers=h).get_json()["data"]["enrollment"]
    assert hold_enr["enrollment_status"] == "ACTIVE"
    assert hold_enr["promotion_decision"] == "HOLD"
    assert hold_enr["promoted_at"] is None
    assert len(c.get(f"/api/erp/students/{s_hold['student_id']}/enrollments", headers=h).get_json()["data"]["enrollments"]) == 1

    # 2. Stale preview detection when enrollment state mutates between preview and execute
    items_stale = [{"source_enrollment_id": s_race["enrollment_id"], "decision": "PROMOTE", "destination_section_id": step7h_env["sec_2a"], "roll_no": "05"}]
    stale_tok = c.post(
        "/api/erp/students/promotion/preview",
        headers=h,
        json={"destination_academic_year_id": step7h_env["ay_dest"], "items": items_stale},
    ).get_json()["data"]["preview_token"]
    # Mutate class progression config -> preview_token is now stale (409)
    assert c.patch(f"/api/erp/enrollments/{s_race['enrollment_id']}", headers=h, json={"section_id": step7h_env["sec_1b"]}).status_code == 200
    # Note fingerprint includes class_id/enrollment_status/promotion_decision/next_class_id; mutate next_class_id or promotion_decision!
    # Re-generate clean token before mutation of promotion_decision on s_race via HOLD then check stale!
    promo_tok_for_stale = c.post(
        "/api/erp/students/promotion/preview",
        headers=h,
        json={"destination_academic_year_id": step7h_env["ay_dest"], "items": items_stale},
    ).get_json()["data"]["preview_token"]
    # Change class progression via classes API (or set decision HOLD first) -> stale token rejected with 409!
    assert (
        c.patch(
            f"/api/erp/academics/classes/{step7h_env['cls_1']}/progression",
            headers=h,
            json={"next_class_id": None, "is_terminal": True},
        ).status_code
        == 200
    )
    r_stale = c.post(
        "/api/erp/students/promotion/execute",
        headers=h,
        json={"preview_token": promo_tok_for_stale, "destination_academic_year_id": step7h_env["ay_dest"], "items": items_stale},
    )
    assert r_stale.status_code == 409
    # Restore cls_1 -> cls_2 progression
    assert (
        c.patch(
            f"/api/erp/academics/classes/{step7h_env['cls_1']}/progression",
            headers=h,
            json={"next_class_id": step7h_env["cls_2"], "is_terminal": False},
        ).status_code
        == 200
    )
    assert stale_tok

    # 3. Expired promotion preview token rejected cleanly with 409
    promo_svc = step7h_env["app"].extensions["student_promotion_service"]
    expired_tok = promo_svc._sign_preview(
        {"jti": str(uuid.uuid4()), "school_id": step7h_env["sch_a"], "dest_ay": step7h_env["ay_dest"], "fp": "0" * 64, "exp": 1000}
    )
    assert (
        c.post(
            "/api/erp/students/promotion/execute",
            headers=h,
            json={"preview_token": expired_tok, "destination_academic_year_id": step7h_env["ay_dest"], "items": items_stale},
        ).status_code
        == 409
    )

    # 4. Concurrent duplicate promotion with two distinct valid preview tokens -> strictly 1 succeeds (200), 1 conflicts (409)
    tok1 = c.post(
        "/api/erp/students/promotion/preview",
        headers=h,
        json={"destination_academic_year_id": step7h_env["ay_dest"], "items": items_stale},
    ).get_json()["data"]["preview_token"]
    tok2 = c.post(
        "/api/erp/students/promotion/preview",
        headers=h,
        json={"destination_academic_year_id": step7h_env["ay_dest"], "items": items_stale},
    ).get_json()["data"]["preview_token"]

    barrier = threading.Barrier(2)
    promo_codes: list[int] = []
    lock = threading.Lock()

    def _promo_worker(tok_x: str) -> None:
        cli = step7h_env["app"].test_client()
        barrier.wait(timeout=10)
        resp = cli.post(
            "/api/erp/students/promotion/execute",
            headers=h,
            json={"preview_token": tok_x, "destination_academic_year_id": step7h_env["ay_dest"], "items": items_stale},
        )
        with lock:
            promo_codes.append(resp.status_code)

    t1 = threading.Thread(target=_promo_worker, args=(tok1,))
    t2 = threading.Thread(target=_promo_worker, args=(tok2,))
    t1.start()
    t2.start()
    join_timeout = get_test_thread_join_timeout(step7h_env["app"].extensions["erp_config"].ERP_DATABASE_URL, 15)
    t1.join(timeout=join_timeout)
    t2.join(timeout=join_timeout)
    assert sorted(promo_codes) == [200, 409]


def test_import_expiry_idempotency_conflict_file_limits_and_teacher_list_scoping(step7h_env):
    c = step7h_env["client"]
    h = step7h_env["h"]

    # 1. TEACHER GET /api/erp/students and GET /api/erp/enrollments only return sec_1a students, NOT sec_1b
    s_in = _admit(c, h, ay_id=step7h_env["ay_src"], class_id=step7h_env["cls_1"], name="In Scope", adm_no="SCP-1", section_id=step7h_env["sec_1a"], roll_no="71")
    s_out = _admit(c, h, ay_id=step7h_env["ay_src"], class_id=step7h_env["cls_1"], name="Out Scope", adm_no="SCP-2", section_id=step7h_env["sec_1b"], roll_no="72")

    t_students = c.get("/api/erp/students", headers=step7h_env["h_teacher"]).get_json()["data"]["students"]
    t_enrs = c.get("/api/erp/enrollments", headers=step7h_env["h_teacher"]).get_json()["data"]["enrollments"]
    assert {s["id"] for s in t_students} == {s_in["student_id"]}
    assert {e["id"] for e in t_enrs} == {s_in["enrollment_id"]}
    assert c.get(f"/api/erp/enrollments/{s_out['enrollment_id']}", headers=step7h_env["h_teacher"]).status_code == 403

    # 2. Import preview expiry + idempotency conflict across different batches
    csv_1 = (
        "admission_no,full_name,date_of_birth,gender,academic_year_code,class_code,section_name,roll_no,guardian_name,guardian_phone,guardian_relationship\n"
        "IMP7H-1,Exp One,2018-01-01,MALE,2025-26,G1,A,81,P1,9810010001,FATHER\n"
    ).encode("utf-8")
    csv_2 = (
        "admission_no,full_name,date_of_birth,gender,academic_year_code,class_code,section_name,roll_no,guardian_name,guardian_phone,guardian_relationship\n"
        "IMP7H-2,Good Two,2018-01-01,FEMALE,2025-26,G1,A,82,P2,9810010002,MOTHER\n"
    ).encode("utf-8")
    b1 = c.post(
        "/api/erp/students/import/preview",
        headers=h,
        data={"file": (io.BytesIO(csv_1), "b1.csv")},
        content_type="multipart/form-data",
    ).get_json()["data"]["batch"]
    b2 = c.post(
        "/api/erp/students/import/preview",
        headers=h,
        data={"file": (io.BytesIO(csv_2), "b2.csv")},
        content_type="multipart/form-data",
    ).get_json()["data"]["batch"]

    # Expire b1 explicitly in DB and assert 409 EXPIRED_IMPORT_PREVIEW
    db = step7h_env["app"].extensions["db"]
    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE student_import_batches SET preview_expires_at = CURRENT_TIMESTAMP - INTERVAL '1 minute' WHERE id = %s;",
                (b1["id"],),
            )
    assert (
        c.post(
            "/api/erp/students/import/execute",
            headers=h,
            json={"batch_id": b1["id"], "preview_hash": b1["preview_hash"], "idempotency_key": "k-7h-exec"},
        ).status_code
        == 409
    )

    # Execute b2 with idempotency_key, then try reusing same idempotency_key with b1 -> 409 IDEMPOTENCY_CONFLICT
    assert (
        c.post(
            "/api/erp/students/import/execute",
            headers=h,
            json={"batch_id": b2["id"], "preview_hash": b2["preview_hash"], "idempotency_key": "k-7h-exec"},
        ).status_code
        == 200
    )
    assert (
        c.post(
            "/api/erp/students/import/execute",
            headers=h,
            json={"batch_id": b1["id"], "preview_hash": b1["preview_hash"], "idempotency_key": "k-7h-exec"},
        ).status_code
        == 409
    )

    # 3. Oversized document upload (> ERP_DOCUMENT_MAX_BYTES=32768) rejected cleanly + ADMISSION doc upload/download + FILES module gate
    big_pdf = b"%PDF-1.4\n" + (b"0" * 40000) + b"\n%%EOF"
    assert (
        c.post(
            f"/api/erp/students/{s_in['student_id']}/documents",
            headers=h,
            data={"category": "DOCUMENT", "file": (io.BytesIO(big_pdf), "big.pdf")},
            content_type="multipart/form-data",
        ).status_code
        == 400
    )

    adm_app = c.post(
        "/api/erp/admissions/applications",
        headers=h,
        json={
            "academic_year_id": step7h_env["ay_src"],
            "applied_class_id": step7h_env["cls_1"],
            "student_name": "Doc Applicant",
            "guardian_name": "P",
            "guardian_phone": "9811199887",
        },
    ).get_json()["data"]["application"]
    r_adm_doc = c.post(
        f"/api/erp/admissions/applications/{adm_app['id']}/documents",
        headers=h,
        data={"category": "ID_PROOF", "file": (io.BytesIO(b"%PDF-1.4\n%Admission ID proof\n1 0 obj\n<<>>\nendobj\n%%EOF\n"), "id.pdf")},
        content_type="multipart/form-data",
    )
    assert r_adm_doc.status_code == 201
    dl_url = r_adm_doc.get_json()["data"]["document"]["download_url"]
    assert c.get(dl_url, headers=h).status_code == 200
    assert c.get(dl_url, headers=step7h_env["h_b"]).status_code == 404

    # Disabling FILES module blocks private file download and uploads (403)
    assert (
        c.put(
            f"/api/erp/platform/schools/{step7h_env['sch_a']}/modules/FILES",
            headers=step7h_env["h_sa"],
            json={"is_enabled": False},
        ).status_code
        == 200
    )
    assert c.get(dl_url, headers=h).status_code == 403
    assert c.get(f"/api/erp/students/{s_in['student_id']}/documents", headers=h).status_code == 403
