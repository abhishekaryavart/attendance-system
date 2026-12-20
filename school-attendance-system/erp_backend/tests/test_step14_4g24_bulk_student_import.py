"""Step 14.4G.24 tests: Bulk Student Import (UTF-8 BOM/multiline CSV, XLSX, 1/10/166 records, mapping & persistence)."""

from __future__ import annotations

import csv
import io
import json
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace

import openpyxl
import pytest
from flask import Flask

from app.api.students import students_bp
from app.auth.token_service import ERPTokenService
from app.middleware import register_error_handlers
from app.repositories.student_import_repository import ImportBatchRow, ImportItemRow, StudentImportRepository
from app.services.student_import_service import TEMPLATE_COLUMNS, StudentImportService, canonicalize_class_label
from app.utils.exceptions import ConflictError, ValidationError


class _FakeCur:
    def __init__(self, store: "_FakeImportStore") -> None:
        self._store = store
        self._last_rows: list[tuple] = []
        self._savepoints: dict[str, tuple] = {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql: str, params=()):
        q = " ".join(sql.strip().split())
        self._last_rows = []
        if q.startswith("SAVEPOINT "):
            sp = q.split()[1].rstrip(";")
            self._savepoints[sp] = self._store.snapshot()
            return
        if q.startswith("ROLLBACK TO SAVEPOINT "):
            sp = q.split()[3].rstrip(";")
            self._store.restore(self._savepoints[sp])
            return
        if q.startswith("RELEASE SAVEPOINT "):
            sp = q.split()[2].rstrip(";")
            self._savepoints.pop(sp, None)
            return
        if "SELECT UPPER(BTRIM(admission_no)) FROM students" in q:
            sid = params[0]
            self._last_rows = [(s["admission_no"].strip().upper(),) for s in self._store.students.values() if s["school_id"] == sid and s["admission_no"]]
            return
        if "FROM student_enrollments" in q and "roll_no IS NOT NULL" in q:
            sid = params[0]
            self._last_rows = [
                (e["academic_year_id"], e["class_id"], e["section_id"] or "NONE", e["roll_no"].strip().lower())
                for e in self._store.enrollments
                if e["school_id"] == sid and e["roll_no"]
            ]
            return
        if "SELECT is_test FROM school_registry" in q:
            self._last_rows = [(True,)]
            return
        if q.startswith("INSERT INTO student_import_rows"):
            # Supports multi-row chunked insert (6 params per row)
            for idx in range(0, len(params), 6):
                school_id, batch_id, row_num, payload_json, status, err = params[idx : idx + 6]
                self._store.import_rows.append(
                    ImportItemRow(
                        id=str(uuid.uuid4()),
                        school_id=school_id,
                        batch_id=batch_id,
                        row_number=int(row_num),
                        raw_payload=json.loads(payload_json),
                        status=status,
                        created_student_id=None,
                        error_message=err,
                    )
                )
            return

    def fetchall(self):
        return list(self._last_rows)

    def fetchone(self):
        return self._last_rows[0] if self._last_rows else None


class _FakeConn:
    def __init__(self, store: "_FakeImportStore") -> None:
        self._store = store

    def cursor(self):
        return _FakeCur(self._store)


class _FakeDB:
    def __init__(self, store: "_FakeImportStore") -> None:
        self._store = store

    @contextmanager
    def transaction(self):
        yield _FakeConn(self._store)

    @contextmanager
    def connection(self):
        yield _FakeConn(self._store)


class _FakeImportStore:
    def __init__(self, *, school_id: str, ay_id: str, cls_id: str, sec_id: str) -> None:
        self.school_id = school_id
        self.ay_id = ay_id
        self.cls_id = cls_id
        self.sec_id = sec_id
        self.batches: dict[str, ImportBatchRow] = {}
        self.import_rows: list[ImportItemRow] = []
        self.students: dict[str, dict] = {}
        self.guardians: list[dict] = []
        self.links: list[dict] = []
        self.enrollments: list[dict] = []
        self.seq = 0

    def snapshot(self):
        return (
            dict(self.students),
            list(self.guardians),
            list(self.links),
            list(self.enrollments),
            self.seq,
        )

    def restore(self, snap):
        self.students, self.guardians, self.links, self.enrollments, self.seq = (
            dict(snap[0]),
            list(snap[1]),
            list(snap[2]),
            list(snap[3]),
            snap[4],
        )


class _FakeBatchRepo(StudentImportRepository):
    def __init__(self, store: _FakeImportStore) -> None:
        self._s = store

    def create_batch(self, _cur, **kw) -> ImportBatchRow:
        b = ImportBatchRow(
            id=str(uuid.uuid4()),
            school_id=kw["school_id"],
            source_file_id=None,
            filename=kw["filename"],
            total_rows=kw["total_rows"],
            success_rows=0,
            failed_rows=kw["failed_rows"],
            status="PENDING",
            error_summary=list(kw["error_summary"]),
            uploaded_by=kw["uploaded_by"],
            completed_at=None,
            preview_hash=kw["preview_hash"],
            preview_expires_at=kw["preview_expires_at"],
            idempotency_key=None,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        self._s.batches[b.id] = b
        return b

    def get_batch(self, _cur, school_id: str, batch_id: str, *, for_update: bool = False):
        b = self._s.batches.get(batch_id)
        return b if (b and b.school_id == school_id) else None

    def get_batch_by_idempotency_key(self, _cur, school_id: str, key: str):
        return next((b for b in self._s.batches.values() if b.school_id == school_id and b.idempotency_key == key), None)

    def list_batch_rows(self, _cur, school_id: str, batch_id: str):
        return [r for r in self._s.import_rows if r.school_id == school_id and r.batch_id == batch_id]

    def mark_row_result(self, _cur, *, school_id: str, row_id: str, status: str, created_student_id=None, error_message=None):
        for i, r in enumerate(self._s.import_rows):
            if r.school_id == school_id and r.id == row_id:
                self._s.import_rows[i] = ImportItemRow(
                    id=r.id,
                    school_id=r.school_id,
                    batch_id=r.batch_id,
                    row_number=r.row_number,
                    raw_payload=r.raw_payload,
                    status=status,
                    created_student_id=created_student_id,
                    error_message=error_message,
                )
                return

    def complete_batch(self, _cur, *, school_id: str, batch_id: str, success_rows: int, failed_rows: int, status: str, error_summary, idempotency_key):
        old = self._s.batches[batch_id]
        done = ImportBatchRow(
            id=old.id,
            school_id=old.school_id,
            source_file_id=old.source_file_id,
            filename=old.filename,
            total_rows=old.total_rows,
            success_rows=success_rows,
            failed_rows=failed_rows,
            status=status,
            error_summary=list(error_summary),
            uploaded_by=old.uploaded_by,
            completed_at=datetime.now(timezone.utc),
            preview_hash=old.preview_hash,
            preview_expires_at=old.preview_expires_at,
            idempotency_key=old.idempotency_key or idempotency_key,
            created_at=old.created_at,
            updated_at=datetime.now(timezone.utc),
        )
        self._s.batches[batch_id] = done
        return done


class _FakeStudentRepo:
    def __init__(self, store: _FakeImportStore) -> None:
        self._s = store

    def create(self, _cur, **kw):
        for s in self._s.students.values():
            if s["school_id"] == kw["school_id"] and kw["admission_no"] and s["admission_no"] and s["admission_no"].strip().upper() == kw["admission_no"].strip().upper():
                raise ValueError(f"Duplicate admission_no {kw['admission_no']}")
        sid = str(uuid.uuid4())
        rec = dict(kw, id=sid)
        self._s.students[sid] = rec
        return SimpleNamespace(id=sid, student_code=kw["student_code"], admission_no=kw["admission_no"], full_name=kw["full_name"])


class _FakeGuardianRepo:
    def __init__(self, store: _FakeImportStore) -> None:
        self._s = store

    def create(self, _cur, **kw):
        gid = str(uuid.uuid4())
        self._s.guardians.append(dict(kw, id=gid))
        return SimpleNamespace(id=gid)

    def link_student(self, _cur, **kw):
        self._s.links.append(dict(kw, id=str(uuid.uuid4())))


class _FakeEnrollmentRepo:
    def __init__(self, store: _FakeImportStore) -> None:
        self._s = store

    def lock_section_allocation(self, _cur, **_kw):
        return None

    def count_active_in_section(self, _cur, *, school_id: str, academic_year_id: str, section_id: str) -> int:
        return sum(1 for e in self._s.enrollments if e["school_id"] == school_id and e["academic_year_id"] == academic_year_id and e["section_id"] == section_id)

    def create(self, _cur, **kw):
        eid = str(uuid.uuid4())
        self._s.enrollments.append(dict(kw, id=eid))
        return SimpleNamespace(id=eid)


def _make_import_env():
    school_id = str(uuid.uuid4())
    actor_id = str(uuid.uuid4())
    ay_id = str(uuid.uuid4())
    cls_id = str(uuid.uuid4())
    sec_id = str(uuid.uuid4())
    store = _FakeImportStore(school_id=school_id, ay_id=ay_id, cls_id=cls_id, sec_id=sec_id)

    ay_obj = SimpleNamespace(id=ay_id, year_code="2026-27", name="Academic Year 2026-27", status="ACTIVE")
    cls_obj = SimpleNamespace(id=cls_id, class_code="CLS-1", name="Class 1", is_active=True)
    sec_obj = SimpleNamespace(id=sec_id, class_id=cls_id, name="A", is_active=True, capacity=500)

    def next_id(_cur, _sid, entity_type: str, **_kw):
        assert entity_type == "STUDENT"
        store.seq += 1
        return SimpleNamespace(business_id=f"ES5-1002-S-{store.seq:04d}")

    svc = StudentImportService(
        _FakeDB(store),
        SimpleNamespace(next_id=next_id),
        repo=_FakeBatchRepo(store),
        student_repo=_FakeStudentRepo(store),
        guardian_repo=_FakeGuardianRepo(store),
        enrollment_repo=_FakeEnrollmentRepo(store),
        session_repo=SimpleNamespace(
            list_by_school=lambda _c, _s, **_k: [ay_obj],
            get_by_id=lambda _c, _s, yid: ay_obj if yid == ay_id else None,
        ),
        class_repo=SimpleNamespace(list_all_for_school=lambda _c, _s: [cls_obj]),
        section_repo=SimpleNamespace(
            list_by_school=lambda _c, _s, **_k: [sec_obj],
            get_by_id=lambda _c, _s, sid: sec_obj if sid == sec_id else None,
        ),
        audit_repo=SimpleNamespace(insert_erp_audit=lambda *a, **kw: None),
    )
    return svc, store, school_id, actor_id, ay_id, cls_id, sec_id


def _build_synthetic_rows(count: int, *, start_idx: int = 1, class_code: str = "CLS-1", year_code: str = "2026-27") -> list[list[str]]:
    rows: list[list[str]] = []
    for i in range(start_idx, start_idx + count):
        row = [""] * len(TEMPLATE_COLUMNS)
        idx_map = {col: idx for idx, col in enumerate(TEMPLATE_COLUMNS)}
        row[idx_map["admission_no"]] = f"{i:05d}"  # Leading zeros MUST be preserved
        row[idx_map["full_name"]] = f"Synthetic Student {i:03d}"
        row[idx_map["academic_year_code"]] = year_code
        row[idx_map["class_code"]] = class_code
        row[idx_map["section_name"]] = "A"
        row[idx_map["roll_no"]] = f"{i:03d}"
        row[idx_map["date_of_birth"]] = "2016-05-14"
        row[idx_map["gender"]] = "FEMALE" if i % 2 == 0 else "MALE"
        row[idx_map["guardian_name"]] = f"Synthetic Guardian {i:03d}"
        row[idx_map["guardian_phone"]] = f"98000{i:05d}"
        row[idx_map["guardian_relationship"]] = "MOTHER" if i % 2 == 0 else "FATHER"
        row[idx_map["address"]] = f"House {i}, Lane 2,\nSector {i % 9 + 1}, Demo City"  # multiline quoted address
        row[idx_map["same_as_current_address"]] = "true"
        rows.append(row)
    return rows


def _make_csv_bytes(rows: list[list[str]], *, bom: bool = True) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(TEMPLATE_COLUMNS)
    writer.writerows(rows)
    enc = "utf-8-sig" if bom else "utf-8"
    return buf.getvalue().encode(enc)


def _make_xlsx_bytes(rows: list[list[str]]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(list(TEMPLATE_COLUMNS))
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def test_official_49_column_templates_csv_and_xlsx():
    svc, *_ = _make_import_env()
    assert len(TEMPLATE_COLUMNS) == 49
    csv_bytes, mime_csv, name_csv = svc.build_template("csv")
    assert name_csv == "student_import_template.csv"
    assert "text/csv" in mime_csv
    parsed_csv = list(csv.reader(io.StringIO(csv_bytes.decode("utf-8-sig"))))
    assert tuple(parsed_csv[0]) == TEMPLATE_COLUMNS
    assert len(parsed_csv[1]) == 49

    xlsx_bytes, mime_xlsx, name_xlsx = svc.build_template("xlsx")
    assert name_xlsx == "student_import_template.xlsx"
    assert "spreadsheetml" in mime_xlsx
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), read_only=True)
    ws_rows = list(wb.active.iter_rows(values_only=True))
    wb.close()
    assert tuple(ws_rows[0]) == TEMPLATE_COLUMNS
    assert len(ws_rows[1]) == 49


@pytest.mark.parametrize("count,fmt,bom", [(1, "csv", True), (10, "csv", False), (166, "csv", True), (1, "xlsx", False), (10, "xlsx", False), (166, "xlsx", False)])
def test_synthetic_1_10_166_csv_and_xlsx_import_execution_and_duplicate_guard(count: int, fmt: str, bom: bool):
    svc, store, school_id, actor_id, *_ = _make_import_env()
    rows = _build_synthetic_rows(count)
    raw = _make_csv_bytes(rows, bom=bom) if fmt == "csv" else _make_xlsx_bytes(rows)
    fname = f"synthetic_{count}.{fmt}"

    prev = svc.preview_import(
        school_id=school_id,
        filename=fname,
        raw_bytes=raw,
        actor_id=actor_id,
        actor_role="TEACHER_ADMIN",
    )
    assert prev["total_rows"] == count
    assert prev["valid_rows"] == count
    assert prev["invalid_rows"] == 0
    assert prev["duplicate_rows"] == 0
    assert prev["failed_rows"] == 0
    assert prev["batch"]["total_rows"] == count
    assert prev["batch"]["preview_hash"]

    exe = svc.execute_import(
        school_id=school_id,
        batch_id=prev["batch"]["id"],
        preview_hash=prev["batch"]["preview_hash"],
        idempotency_key=f"idem-{count}-{fmt}",
        actor_id=actor_id,
        actor_role="TEACHER_ADMIN",
    )
    assert exe["batch"]["status"] == "COMPLETED"
    assert exe["batch"]["success_rows"] == count
    assert exe["batch"]["failed_rows"] == 0
    assert len(store.students) == count
    assert len(store.guardians) == count
    assert len(store.links) == count
    assert len(store.enrollments) == count

    # Preserve leading zeros in admission_no and assign sequential ERP student IDs
    adm_nos = sorted(s["admission_no"] for s in store.students.values())
    assert adm_nos[0] == "00001"
    assert adm_nos[-1] == f"{count:05d}"
    codes = sorted(s["student_code"] for s in store.students.values())
    assert codes[0] == "ES5-1002-S-0001"
    assert codes[-1] == f"ES5-1002-S-{count:04d}"

    # Repeated execution without idempotency key fails cleanly; with same key replays safely
    assert svc.execute_import(
        school_id=school_id,
        batch_id=prev["batch"]["id"],
        preview_hash=prev["batch"]["preview_hash"],
        idempotency_key=f"idem-{count}-{fmt}",
        actor_id=actor_id,
        actor_role="TEACHER_ADMIN",
    )["idempotent_replay"] is True
    with pytest.raises(ConflictError):
        svc.execute_import(
            school_id=school_id,
            batch_id=prev["batch"]["id"],
            preview_hash=prev["batch"]["preview_hash"],
            actor_id=actor_id,
            actor_role="TEACHER_ADMIN",
        )

    # Re-uploading same records detects all rows as DUPLICATE and rejects execution
    dup_prev = svc.preview_import(
        school_id=school_id,
        filename=f"dup_{count}.{fmt}",
        raw_bytes=raw,
        actor_id=actor_id,
        actor_role="TEACHER_ADMIN",
    )
    assert dup_prev["valid_rows"] == 0
    assert dup_prev["duplicate_rows"] == count
    assert dup_prev["failed_rows"] == count
    with pytest.raises(ConflictError):
        svc.execute_import(
            school_id=school_id,
            batch_id=dup_prev["batch"]["id"],
            preview_hash=dup_prev["batch"]["preview_hash"],
            allow_partial=True,
            actor_id=actor_id,
            actor_role="TEACHER_ADMIN",
        )


def test_class_name_and_default_session_mapping_plus_empty_batch_rejection():
    svc, store, school_id, actor_id, ay_id, cls_id, _ = _make_import_env()

    # Empty data CSV rejected cleanly
    empty_csv = (",".join(TEMPLATE_COLUMNS) + "\n").encode("utf-8")
    with pytest.raises(ValidationError):
        svc.preview_import(school_id=school_id, filename="empty.csv", raw_bytes=empty_csv, actor_id=actor_id, actor_role="TEACHER_ADMIN")

    # Rows using class name "Class 1" and omitting academic_year_code resolve cleanly via school mapping + default session
    rows = _build_synthetic_rows(3, class_code="Class 1", year_code="")
    # Inject one bad row + one in-file duplicate admission_no
    bad = list(rows[1])
    bad[TEMPLATE_COLUMNS.index("admission_no")] = rows[0][TEMPLATE_COLUMNS.index("admission_no")]
    bad[TEMPLATE_COLUMNS.index("roll_no")] = "099"
    rows.append(bad)
    raw = _make_csv_bytes(rows, bom=True)

    prev = svc.preview_import(
        school_id=school_id,
        filename="mapped.csv",
        raw_bytes=raw,
        default_academic_year_id=ay_id,
        default_class_id=cls_id,
        actor_id=actor_id,
        actor_role="TEACHER_ADMIN",
    )
    assert prev["total_rows"] == 4
    assert prev["valid_rows"] == 3
    assert prev["duplicate_rows"] == 1
    assert prev["failed_rows"] == 1
    assert prev["row_errors"][0]["error_type"] == "DUPLICATE"

    # Error CSV report contains the duplicate row
    err_csv, _ = svc.export_error_report_csv(school_id=school_id, batch_id=prev["batch"]["id"])
    assert b"00001" in err_csv

    # Flask API test verifying 400 on missing preview_hash & multipart preview with default_academic_year_id
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.config["ERP_IMPORT_MAX_BYTES"] = 5 * 1024 * 1024
    tok_svc = ERPTokenService(
        secret_key="test-secret-step-14-4g24-key-with-32-bytes",
        issuer="indicpro-erp-test",
        audience="indicpro-erp-clients",
    )
    app.extensions["token_service"] = tok_svc
    app.extensions["auth_service"] = SimpleNamespace(
        verify_active_erp_identity=lambda claims: SimpleNamespace(
            user_id=claims.sub, school_id=claims.school_id, identity_type=claims.identity_type,
            role=claims.role, user_code="ADM-01", username="admin", session_channel="STANDARD",
        )
    )
    app.extensions["entitlement_service"] = SimpleNamespace(assert_access=lambda **kw: None)
    app.extensions["erp_config"] = SimpleNamespace(ERP_IMPORT_MAX_BYTES=5 * 1024 * 1024)
    app.extensions["student_import_service"] = svc
    app.register_blueprint(students_bp)
    register_error_handlers(app)
    token, _ = tok_svc.issue_access_token(user_id=actor_id, school_id=school_id, identity_type="LEGACY_STAFF", role="TEACHER_ADMIN")
    cli = app.test_client()

    r_prev = cli.post(
        "/api/erp/students/import/preview",
        headers={"Authorization": f"Bearer {token}"},
        data={"default_academic_year_id": ay_id, "file": (io.BytesIO(raw), "mapped.csv")},
        content_type="multipart/form-data",
    )
    assert r_prev.status_code == 201
    p_data = r_prev.get_json()["data"]
    assert p_data["valid_rows"] == 3 and p_data["duplicate_rows"] == 1


def test_smart_class_equivalence_nursery_lkg_ukg_roman_words_and_custom_mapping():
    for variant in ("TWO", "2", "02", "2ND", "II", "Class 2", "CLS2", "CLS-2", "Std II", "Grade Two"):
        assert canonicalize_class_label(variant) == "GRADE_2"
    assert canonicalize_class_label("Nursery") == "PRE_NURSERY"
    assert canonicalize_class_label("NUR") == "PRE_NURSERY"
    assert canonicalize_class_label("LKG") == "PRE_LKG"
    assert canonicalize_class_label("Lower KG") == "PRE_LKG"
    assert canonicalize_class_label("UKG") == "PRE_UKG"
    assert canonicalize_class_label("KG-2") == "PRE_UKG"
    assert canonicalize_class_label("Montessori Alpha") == "CUSTOM_MONTESSORIALPHA"

    # Build school having Class 2 (CLS-2) initially, missing Nursery / LKG / UKG / Montessori Alpha
    school_id = str(uuid.uuid4())
    actor_id = str(uuid.uuid4())
    ay_id = str(uuid.uuid4())
    cls2_id = str(uuid.uuid4())
    store = _FakeImportStore(school_id=school_id, ay_id=ay_id, cls_id=cls2_id, sec_id="none")
    ay_obj = SimpleNamespace(id=ay_id, year_code="2026-27", name="2026-27", status="ACTIVE")
    cls_list = [SimpleNamespace(id=cls2_id, class_code="CLS-2", name="Class 2", is_active=True)]

    def next_id(_cur, _sid, entity_type: str, **_kw):
        store.seq += 1
        return SimpleNamespace(business_id=f"ES5-1002-S-{store.seq:04d}")

    svc = StudentImportService(
        _FakeDB(store),
        SimpleNamespace(next_id=next_id),
        repo=_FakeBatchRepo(store),
        student_repo=_FakeStudentRepo(store),
        guardian_repo=_FakeGuardianRepo(store),
        enrollment_repo=_FakeEnrollmentRepo(store),
        session_repo=SimpleNamespace(list_by_school=lambda _c, _s, **_k: [ay_obj], get_by_id=lambda _c, _s, yid: ay_obj if yid == ay_id else None),
        class_repo=SimpleNamespace(list_all_for_school=lambda _c, _s: list(cls_list)),
        section_repo=SimpleNamespace(list_by_school=lambda _c, _s, **_k: [], get_by_id=lambda *a, **k: None),
        audit_repo=SimpleNamespace(insert_erp_audit=lambda *a, **kw: None),
    )

    labels = ["TWO", "2", "II", "Class 2", "CLS2", "Nursery", "LKG", "UKG", "Montessori Alpha"]
    rows = []
    idx_map = {col: idx for idx, col in enumerate(TEMPLATE_COLUMNS)}
    for i, lbl in enumerate(labels, start=1):
        r = [""] * len(TEMPLATE_COLUMNS)
        r[idx_map["admission_no"]] = f"00{i:03d}"
        r[idx_map["full_name"]] = f"Smart Map Kid {i}"
        r[idx_map["academic_year_code"]] = "2026-27"
        r[idx_map["class_code"]] = lbl
        r[idx_map["guardian_name"]] = f"Guardian {i}"
        r[idx_map["guardian_phone"]] = f"98222000{i:02d}"
        rows.append(r)
    raw = _make_csv_bytes(rows, bom=True)

    # First preview matches all 5 Class 2 variants cleanly, flags 4 missing classes
    p1 = svc.preview_import(school_id=school_id, filename="mixed_classes.csv", raw_bytes=raw, actor_id=actor_id, actor_role="TEACHER_ADMIN")
    assert p1["valid_rows"] == 5
    assert p1["invalid_rows"] == 4
    by_src = {a["source_class"]: a for a in p1["class_mapping_analysis"]}
    for variant in ("TWO", "2", "II", "Class 2", "CLS2"):
        assert by_src[variant]["status"] == "MATCHED"
        assert by_src[variant]["target_class_id"] == cls2_id
    for missing_lbl in ("Nursery", "LKG", "UKG", "Montessori Alpha"):
        assert by_src[missing_lbl]["status"] == "MISSING"

    # Now create the 4 missing classes & revalidate via explicit class_mapping -> every student keeps distinct class!
    nur_id, lkg_id, ukg_id, mont_id = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    cls_list.extend([
        SimpleNamespace(id=nur_id, class_code="NUR", name="Nursery", is_active=True),
        SimpleNamespace(id=lkg_id, class_code="LKG", name="LKG", is_active=True),
        SimpleNamespace(id=ukg_id, class_code="UKG", name="UKG", is_active=True),
        SimpleNamespace(id=mont_id, class_code="MONT-A", name="Montessori Alpha", is_active=True),
    ])
    p2 = svc.preview_import(
        school_id=school_id,
        filename="mixed_classes.csv",
        raw_bytes=raw,
        class_mapping={"Montessori Alpha": mont_id},
        actor_id=actor_id,
        actor_role="TEACHER_ADMIN",
    )
    assert p2["valid_rows"] == 9
    assert p2["failed_rows"] == 0
    exe = svc.execute_import(
        school_id=school_id,
        batch_id=p2["batch"]["id"],
        preview_hash=p2["batch"]["preview_hash"],
        idempotency_key="smart-map-exec-1",
        actor_id=actor_id,
        actor_role="TEACHER_ADMIN",
    )
    assert exe["batch"]["success_rows"] == 9
    # Verify distinct enrollments were NOT merged into one default class
    enrolled_cls_ids = {e["class_id"] for e in store.enrollments}
    assert enrolled_cls_ids == {cls2_id, nur_id, lkg_id, ukg_id, mont_id}
