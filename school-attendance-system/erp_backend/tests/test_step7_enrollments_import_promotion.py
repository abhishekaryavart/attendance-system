"""Step 7 Tests — Enrollments, Bulk CSV/XLSX Import, Promotion Rollover (Option A) & Lifecycle."""

from __future__ import annotations

import io
import threading
import uuid
import zipfile
from datetime import datetime, timedelta, timezone

import openpyxl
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


def _build_xlsx(headers: list[str], rows: list[list[str]]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.fixture()
def step7_promo_env(migrated_scratch_db_url, tmp_path):
    from app.database.pool import DatabaseManager

    db = DatabaseManager(dsn=migrated_scratch_db_url, **get_test_db_manager_kwargs(migrated_scratch_db_url, local_maxconn=4))
    sch_a = str(uuid.uuid4())
    code_a = f"S7P-{uuid.uuid4().hex[:5].upper()}"
    admin_a = str(uuid.uuid4())

    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
                VALUES (%s, %s, 'Step7 Promo School', 'ACTIVE', 'APPROVED', TRUE);

                INSERT INTO staff_registry
                    (id, school_id, staff_code, source_table, full_name, role, status, is_test)
                VALUES (%s, %s, %s, 'admin_users', 'Admin Promo', 'TEACHER_ADMIN', 'active', TRUE);
                """,
                (sch_a, code_a, admin_a, sch_a, code_a),
            )
    db.close_all()

    provider = _MockProvider(
        {"tok-admin-a": VerifiedLegacyIdentity(admin_a, sch_a, "TEACHER_ADMIN", "ADMIN", "mock")}
    )
    app = create_app(
        config_name="testing",
        config_overrides={
            "ERP_DATABASE_URL": migrated_scratch_db_url,
            "ERP_SECRET_KEY": "step7-promo-app-secret-at-least-64-bytes-long-for-hmac-safety01",
            "ERP_JWT_SECRET_KEY": "step7-promo-jwt-secret-at-least-64-bytes-long-for-hmac-safety02",
            "ERP_STORAGE_ROOT": str(tmp_path / "private_storage"),
            **get_test_app_pool_overrides(migrated_scratch_db_url, local_maxconn=8),
        },
        load_dotenv_file=False,
        legacy_identity_provider=provider,
    )

    sa_name = f"s7psa_{uuid.uuid4().hex[:6]}"
    app.extensions["super_admin_service"].create_super_admin(
        username=sa_name,
        display_name="Step7 SA",
        password="SuperAdminStrong#2026!",
    )
    client = app.test_client()

    sa_tok = client.post(
        "/api/erp/auth/super-admin/login",
        json={"username": sa_name, "password": "SuperAdminStrong#2026!"},
    ).get_json()["data"]["access_token"]
    now = datetime.now(timezone.utc)
    client.post(
        f"/api/erp/platform/schools/{sch_a}/subscriptions",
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

    admin_tok = client.post(
        "/api/erp/auth/exchange", json={"legacy_token": "tok-admin-a"}
    ).get_json()["data"]["access_token"]
    h = _h(admin_tok)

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

    ay_closed_dest = client.post(
        "/api/erp/academics/sessions",
        headers=h,
        json={"year_code": "2023-24", "name": "AY 2023-24", "start_date": "2023-04-01", "end_date": "2024-03-31"},
    ).get_json()["data"]["session"]["id"]
    client.post(f"/api/erp/academics/sessions/{ay_closed_dest}/close", headers=h)

    cls_10 = client.post(
        "/api/erp/academics/classes",
        headers=h,
        json={"class_code": "G10", "name": "Grade 10", "numeric_order": 10, "is_terminal": True},
    ).get_json()["data"]["class"]["id"]
    cls_2 = client.post(
        "/api/erp/academics/classes",
        headers=h,
        json={"class_code": "G2", "name": "Grade 2", "numeric_order": 2, "next_class_id": cls_10},
    ).get_json()["data"]["class"]["id"]
    cls_1 = client.post(
        "/api/erp/academics/classes",
        headers=h,
        json={"class_code": "G1", "name": "Grade 1", "numeric_order": 1, "next_class_id": cls_2},
    ).get_json()["data"]["class"]["id"]
    cls_unconf = client.post(
        "/api/erp/academics/classes",
        headers=h,
        json={"class_code": "G_UNCONF", "name": "Unconfigured", "numeric_order": 5, "is_terminal": False},
    ).get_json()["data"]["class"]["id"]

    sec_1a = client.post(
        "/api/erp/academics/sections",
        headers=h,
        json={"class_id": cls_1, "name": "A", "capacity": 20},
    ).get_json()["data"]["section"]["id"]
    sec_1_cap2 = client.post(
        "/api/erp/academics/sections",
        headers=h,
        json={"class_id": cls_1, "name": "Cap2 Sec", "capacity": 2},
    ).get_json()["data"]["section"]["id"]
    sec_2a = client.post(
        "/api/erp/academics/sections",
        headers=h,
        json={"class_id": cls_2, "name": "Sec 2A", "capacity": 20},
    ).get_json()["data"]["section"]["id"]
    sec_10a = client.post(
        "/api/erp/academics/sections",
        headers=h,
        json={"class_id": cls_10, "name": "Sec 10A", "capacity": 20},
    ).get_json()["data"]["section"]["id"]

    try:
        yield {
            "app": app,
            "client": client,
            "h": h,
            "sch_a": sch_a,
            "ay_src": ay_src,
            "ay_dest": ay_dest,
            "ay_closed_dest": ay_closed_dest,
            "cls_1": cls_1,
            "cls_2": cls_2,
            "cls_10": cls_10,
            "cls_unconf": cls_unconf,
            "sec_1a": sec_1a,
            "sec_1_cap2": sec_1_cap2,
            "sec_2a": sec_2a,
            "sec_10a": sec_10a,
        }
    finally:
        app.extensions["db"].close_all()


def _create_direct_student(c, h, *, ay_id: str, class_id: str, name: str, adm_no: str, section_id: str | None = None, roll_no: str | None = None) -> dict:
    r = c.post(
        "/api/erp/admissions/applications",
        headers=h,
        json={
            "academic_year_id": ay_id,
            "applied_class_id": class_id,
            "student_name": name,
            "guardian_name": f"Parent of {name}",
            "guardian_phone": f"98{uuid.uuid4().int % 100000000:08d}",
            "direct_admit": True,
            "admission_no": adm_no,
            "section_id": section_id,
            "roll_no": roll_no,
        },
    )
    assert r.status_code == 201, r.get_json()
    return r.get_json()["data"]


def test_enrollment_uniqueness_and_concurrent_capacity_and_roll_races(step7_promo_env):
    c = step7_promo_env["client"]
    h = step7_promo_env["h"]

    # Create 4 students in Grade 1 without section initially
    students = [
        _create_direct_student(c, h, ay_id=step7_promo_env["ay_src"], class_id=step7_promo_env["cls_1"], name=f"Cap Stu {i}", adm_no=f"CAP-{i}")
        for i in range(4)
    ]

    # Concurrent section capacity race (sec_1_cap2 has capacity=2)
    barrier = threading.Barrier(4)
    statuses: list[int] = []
    lock = threading.Lock()

    def _move_cap(enr_id: str, idx: int) -> None:
        cli = step7_promo_env["app"].test_client()
        barrier.wait(timeout=10)
        resp = cli.patch(
            f"/api/erp/enrollments/{enr_id}",
            headers=h,
            json={"section_id": step7_promo_env["sec_1_cap2"], "roll_no": f"C-{idx}"},
        )
        with lock:
            statuses.append(resp.status_code)

    threads = [threading.Thread(target=_move_cap, args=(students[i]["enrollment_id"], i)) for i in range(4)]
    for t in threads:
        t.start()
    join_timeout = get_test_thread_join_timeout(step7_promo_env["app"].extensions["erp_config"].ERP_DATABASE_URL, 15)
    for t in threads:
        t.join(timeout=join_timeout)

    assert sorted(statuses) == [200, 200, 409, 409]

    # Concurrent duplicate roll_no in dest year -> only 1 succeeds
    barrier2 = threading.Barrier(3)
    roll_statuses: list[int] = []

    def _same_roll(stu_id: str) -> None:
        cli = step7_promo_env["app"].test_client()
        barrier2.wait(timeout=10)
        resp = cli.post(
            "/api/erp/enrollments",
            headers=h,
            json={
                "student_id": stu_id,
                "academic_year_id": step7_promo_env["ay_dest"],
                "class_id": step7_promo_env["cls_2"],
                "section_id": step7_promo_env["sec_2a"],
                "roll_no": "SAME-ROLL-1",
            },
        )
        with lock:
            roll_statuses.append(resp.status_code)

    threads2 = [threading.Thread(target=_same_roll, args=(students[i]["student_id"],)) for i in range(3)]
    for t in threads2:
        t.start()
    for t in threads2:
        t.join(timeout=join_timeout)

    assert sorted(roll_statuses) == [201, 409, 409]

    # Enrollment into CLOSED destination rejected
    s_extra = _create_direct_student(
        c, h, ay_id=step7_promo_env["ay_src"], class_id=step7_promo_env["cls_1"], name="Extra", adm_no="EXTRA-1"
    )
    assert (
        c.post(
            "/api/erp/enrollments",
            headers=h,
            json={
                "student_id": s_extra["student_id"],
                "academic_year_id": step7_promo_env["ay_closed_dest"],
                "class_id": step7_promo_env["cls_1"],
            },
        ).status_code
        == 409
    )


def test_bulk_import_csv_xlsx_formula_and_idempotency(step7_promo_env):
    c = step7_promo_env["client"]
    h = step7_promo_env["h"]

    # Template CSV & XLSX
    r_tpl = c.get("/api/erp/students/import/template?format=csv", headers=h)
    assert r_tpl.status_code == 200
    assert b"admission_no,full_name" in r_tpl.data
    assert r_tpl.headers.get("X-Content-Type-Options") == "nosniff"
    assert c.get("/api/erp/students/import/template?format=xlsx", headers=h).status_code == 200

    # Valid XLSX preview + confirm/execute
    headers = [
        "admission_no", "full_name", "date_of_birth", "gender",
        "academic_year_code", "class_code", "section_code", "roll_no",
        "guardian_name", "guardian_phone", "guardian_relationship",
    ]
    xlsx_bytes = _build_xlsx(
        headers,
        [
            ["IMP-001", "Maya Lin", "2018-01-12", "FEMALE", "2025-26", "G1", "A", "41", "Wei Lin", "9810002001", "FATHER"],
            ["IMP-002", "Arjun Dev", "2018-03-22", "MALE", "2025-26", "G1", "A", "42", "Ritu Dev", "9810002002", "MOTHER"],
        ],
    )
    r_prev = c.post(
        "/api/erp/students/import/preview",
        headers=h,
        data={"file": (io.BytesIO(xlsx_bytes), "students.xlsx")},
        content_type="multipart/form-data",
    )
    assert r_prev.status_code == 201
    prev = r_prev.get_json()["data"]
    assert prev["valid_rows"] == 2 and prev["failed_rows"] == 0
    batch_id = prev["batch"]["id"]
    phash = prev["batch"]["preview_hash"]

    # Stale/wrong preview_hash rejected
    assert (
        c.post(
            "/api/erp/students/import/execute",
            headers=h,
            json={"batch_id": batch_id, "preview_hash": "0" * 64, "idempotency_key": "imp-k1"},
        ).status_code
        == 409
    )

    r_exec = c.post(
        "/api/erp/students/import/execute",
        headers=h,
        json={"batch_id": batch_id, "preview_hash": phash, "idempotency_key": "imp-k1"},
    )
    assert r_exec.status_code == 200
    assert r_exec.get_json()["data"]["batch"]["status"] == "COMPLETED"

    # Idempotent replay returns completed batch; conflicting reuse raises 409; re-execution without key raises 409
    assert (
        c.post(
            "/api/erp/students/import/execute",
            headers=h,
            json={"batch_id": batch_id, "preview_hash": phash, "idempotency_key": "imp-k1"},
        ).get_json()["data"]["idempotent_replay"]
        is True
    )
    assert (
        c.post(
            "/api/erp/students/import/execute",
            headers=h,
            json={"batch_id": batch_id, "preview_hash": phash},
        ).status_code
        == 409
    )

    # Formula injection in cell rejected on preview
    bad_csv = (
        "admission_no,full_name,date_of_birth,gender,academic_year_code,class_code,section_code,roll_no,guardian_name,guardian_phone,guardian_relationship\n"
        "IMP-F1,=CMD('calc'),2018-01-01,MALE,2025-26,G1,A,43,P,9810002003,FATHER\n"
    ).encode("utf-8")
    assert (
        c.post(
            "/api/erp/students/import/preview",
            headers=h,
            data={"file": (io.BytesIO(bad_csv), "formula.csv")},
            content_type="multipart/form-data",
        ).status_code
        == 400
    )

    # XLSX ZIP-bomb (>200 entries) rejected
    bomb_buf = io.BytesIO()
    with zipfile.ZipFile(bomb_buf, "w") as zf:
        for i in range(210):
            zf.writestr(f"e_{i}.xml", "<x/>")
    assert (
        c.post(
            "/api/erp/students/import/preview",
            headers=h,
            data={"file": (io.BytesIO(bomb_buf.getvalue()), "bomb.xlsx")},
            content_type="multipart/form-data",
        ).status_code
        == 400
    )

    # Partial CSV import + formula neutralization in exported error report
    mixed_csv = (
        "admission_no,full_name,date_of_birth,gender,academic_year_code,class_code,section_code,roll_no,guardian_name,guardian_phone,guardian_relationship\n"
        "IMP-003,Good Kid,2018-06-06,FEMALE,2025-26,G1,A,44,Parent Good,9810002004,FATHER\n"
        "+IMP-BAD,Bad Class,2018-06-06,FEMALE,2025-26,NO_CLASS,A,45,Parent Bad,9810002005,FATHER\n"
    ).encode("utf-8")
    p_mix = c.post(
        "/api/erp/students/import/preview",
        headers=h,
        data={"file": (io.BytesIO(mixed_csv), "mixed.csv")},
        content_type="multipart/form-data",
    ).get_json()["data"]
    assert p_mix["valid_rows"] == 1 and p_mix["failed_rows"] == 1
    mix_bid = p_mix["batch"]["id"]

    # allow_partial=False blocks when errors exist; allow_partial=True commits valid row
    assert (
        c.post(
            "/api/erp/students/import/execute",
            headers=h,
            json={"batch_id": mix_bid, "preview_hash": p_mix["batch"]["preview_hash"], "allow_partial": False},
        ).status_code
        == 409
    )
    assert (
        c.post(
            "/api/erp/students/import/execute",
            headers=h,
            json={"batch_id": mix_bid, "preview_hash": p_mix["batch"]["preview_hash"], "allow_partial": True},
        ).status_code
        == 200
    )

    r_err_csv = c.get(f"/api/erp/students/import/{mix_bid}/errors", headers=h)
    assert r_err_csv.status_code == 200
    assert b"'+IMP-BAD" in r_err_csv.data


def test_promotion_option_a_closed_session_rollover_and_terminal_graduation(step7_promo_env):
    c = step7_promo_env["client"]
    h = step7_promo_env["h"]

    s_promo = _create_direct_student(
        c, h, ay_id=step7_promo_env["ay_src"], class_id=step7_promo_env["cls_1"], name="Promo Stu", adm_no="PR-1", section_id=step7_promo_env["sec_1a"], roll_no="1"
    )
    s_rep = _create_direct_student(
        c, h, ay_id=step7_promo_env["ay_src"], class_id=step7_promo_env["cls_1"], name="Repeat Stu", adm_no="PR-2", section_id=step7_promo_env["sec_1a"], roll_no="2"
    )
    s_hold = _create_direct_student(
        c, h, ay_id=step7_promo_env["ay_src"], class_id=step7_promo_env["cls_1"], name="Hold Stu", adm_no="PR-3", section_id=step7_promo_env["sec_1a"], roll_no="3"
    )
    s_grad = _create_direct_student(
        c, h, ay_id=step7_promo_env["ay_src"], class_id=step7_promo_env["cls_10"], name="Grad Stu", adm_no="PR-4", section_id=step7_promo_env["sec_10a"], roll_no="1"
    )
    s_unconf = _create_direct_student(
        c, h, ay_id=step7_promo_env["ay_src"], class_id=step7_promo_env["cls_unconf"], name="Unconf Stu", adm_no="PR-5"
    )

    # Unconfigured class without next_class_id and is_terminal=False must preview as invalid
    r_bad_prev = c.post(
        "/api/erp/students/promotion/preview",
        headers=h,
        json={
            "destination_academic_year_id": step7_promo_env["ay_dest"],
            "items": [{"source_enrollment_id": s_unconf["enrollment_id"], "decision": "PROMOTE"}],
        },
    )
    assert r_bad_prev.status_code == 200
    assert r_bad_prev.get_json()["data"]["all_valid"] is False
    assert r_bad_prev.get_json()["data"]["preview_token"] is None

    # Now close source academic year ay_src to verify Option A closed-session rollover!
    assert c.post(f"/api/erp/academics/sessions/{step7_promo_env['ay_src']}/close", headers=h).status_code == 200

    # Ordinary PATCH on closed session enrollment MUST remain blocked (Option A protection)
    assert (
        c.patch(
            f"/api/erp/enrollments/{s_promo['enrollment_id']}",
            headers=h,
            json={"roll_no": "999"},
        ).status_code
        == 409
    )

    # Preview mixed batch (PROMOTE, REPEAT, HOLD, COMPLETE) from CLOSED source -> ACTIVE destination
    items_payload = [
        {
            "source_enrollment_id": s_promo["enrollment_id"],
            "decision": "PROMOTE",
            "destination_section_id": step7_promo_env["sec_2a"],
            "roll_no": "11",
        },
        {
            "source_enrollment_id": s_rep["enrollment_id"],
            "decision": "REPEAT",
            "destination_section_id": step7_promo_env["sec_1a"],
            "roll_no": "12",
            "remarks": "Needs remedial year",
        },
        {
            "source_enrollment_id": s_hold["enrollment_id"],
            "decision": "HOLD",
            "remarks": "Result pending",
        },
        {
            "source_enrollment_id": s_grad["enrollment_id"],
            "decision": "COMPLETE",
            "remarks": "Board passed",
        },
    ]
    r_prev = c.post(
        "/api/erp/students/promotion/preview",
        headers=h,
        json={"destination_academic_year_id": step7_promo_env["ay_dest"], "items": items_payload},
    )
    assert r_prev.status_code == 200
    pdata = r_prev.get_json()["data"]
    assert pdata["all_valid"] is True
    token = pdata["preview_token"]

    # Tampered preview token rejected
    assert (
        c.post(
            "/api/erp/students/promotion/execute",
            headers=h,
            json={"preview_token": token[:-4] + "0000", "destination_academic_year_id": step7_promo_env["ay_dest"], "items": items_payload},
        ).status_code
        == 409
    )

    # Authorized execution from CLOSED source -> ACTIVE destination succeeds atomically
    r_exec = c.post(
        "/api/erp/students/promotion/execute",
        headers=h,
        json={"preview_token": token, "destination_academic_year_id": step7_promo_env["ay_dest"], "items": items_payload},
    )
    assert r_exec.status_code == 200
    edata = r_exec.get_json()["data"]
    assert edata["counts"] == {"PROMOTED": 1, "REPEATED": 1, "HELD": 1, "COMPLETED": 1}

    # Historical source enrollment preserved with status PROMOTED & original class/section intact
    src_hist = c.get(f"/api/erp/enrollments/{s_promo['enrollment_id']}", headers=h).get_json()["data"]["enrollment"]
    assert src_hist["enrollment_status"] == "PROMOTED"
    assert src_hist["class_id"] == step7_promo_env["cls_1"]
    assert src_hist["roll_no"] == "1"

    # Destination enrollment linked via promoted_from_enrollment_id
    stu_enrs = c.get(f"/api/erp/students/{s_promo['student_id']}/enrollments", headers=h).get_json()["data"]["enrollments"]
    dest_enr = next(e for e in stu_enrs if e["academic_year_id"] == step7_promo_env["ay_dest"])
    assert dest_enr["class_id"] == step7_promo_env["cls_2"]
    assert dest_enr["promoted_from_enrollment_id"] == s_promo["enrollment_id"]

    # Graduation student marked PASSED_OUT
    grad_prof = c.get(f"/api/erp/students/{s_grad['student_id']}", headers=h).get_json()["data"]
    assert grad_prof["status"] == "PASSED_OUT"


def test_student_transfer_withdraw_graduate_and_pagination_bounds(step7_promo_env):
    c = step7_promo_env["client"]
    h = step7_promo_env["h"]

    # Close source session, then activate destination year so we can test live exit lifecycle on active enrollments
    assert c.post(f"/api/erp/academics/sessions/{step7_promo_env['ay_src']}/close", headers=h).status_code == 200
    assert c.post(f"/api/erp/academics/sessions/{step7_promo_env['ay_dest']}/activate", headers=h).status_code == 200

    s_tr = _create_direct_student(
        c, h, ay_id=step7_promo_env["ay_dest"], class_id=step7_promo_env["cls_2"], name="Transfer Stu", adm_no="LF-1", section_id=step7_promo_env["sec_2a"]
    )
    s_wd = _create_direct_student(
        c, h, ay_id=step7_promo_env["ay_dest"], class_id=step7_promo_env["cls_2"], name="Withdraw Stu", adm_no="LF-2", section_id=step7_promo_env["sec_2a"]
    )
    s_gr = _create_direct_student(
        c, h, ay_id=step7_promo_env["ay_dest"], class_id=step7_promo_env["cls_10"], name="Grad LF", adm_no="LF-3", section_id=step7_promo_env["sec_10a"]
    )

    # Transfer
    rt = c.post(
        f"/api/erp/students/{s_tr['student_id']}/transfer",
        headers=h,
        json={"reason": "Family relocated", "effective_date": "2026-06-01"},
    )
    assert rt.status_code == 200
    assert rt.get_json()["data"]["student"]["status"] == "TC_ISSUED"
    # Duplicate exit transition rejected
    assert c.post(f"/api/erp/students/{s_tr['student_id']}/withdraw", headers=h, json={"reason": "Dup"}).status_code == 409

    # Withdraw
    rw = c.post(f"/api/erp/students/{s_wd['student_id']}/withdraw", headers=h, json={"reason": "Parent request"})
    assert rw.status_code == 200
    assert rw.get_json()["data"]["student"]["status"] == "DROPPED"

    # Non-terminal class cannot use graduate endpoint
    s_nonterm = _create_direct_student(
        c, h, ay_id=step7_promo_env["ay_dest"], class_id=step7_promo_env["cls_2"], name="NonTerm", adm_no="LF-4"
    )
    assert c.post(f"/api/erp/students/{s_nonterm['student_id']}/graduate", headers=h, json={"reason": "Early"}).status_code == 409

    # Terminal class succeeds on graduate
    rg = c.post(f"/api/erp/students/{s_gr['student_id']}/graduate", headers=h, json={"reason": "Final exam cleared"})
    assert rg.status_code == 200
    assert rg.get_json()["data"]["student"]["status"] == "PASSED_OUT"

    # Audit & promotion-history endpoint + SQL injection safety + pagination max 100
    rh = c.get(f"/api/erp/students/{s_gr['student_id']}/promotion-history", headers=h)
    assert rh.status_code == 200
    assert any(ev["action"] == "STUDENT_GRADUATED" for ev in rh.get_json()["data"]["history_events"])

    assert c.get("/api/erp/students?limit=101", headers=h).status_code == 400
    r_sqli = c.get("/api/erp/students?search='; DROP TABLE students;--", headers=h)
    assert r_sqli.status_code == 200
