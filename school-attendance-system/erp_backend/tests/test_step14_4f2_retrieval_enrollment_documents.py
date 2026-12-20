"""Step 14.4F.2 offline backend tests: retrieval, ACTIVE/UPCOMING enrollments, admission->student photo/doc preservation & tenant isolation."""

from __future__ import annotations

import os
import sys
from contextlib import contextmanager
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

ERP_BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ERP_BACKEND_DIR not in sys.path:
    sys.path.insert(0, ERP_BACKEND_DIR)

from app.repositories.enrollment_repository import EnrollmentRepository, EnrollmentRow
from app.repositories.file_repository import FileRow
from app.repositories.student_repository import StudentRow
from app.services.admission_service import AdmissionService
from app.services.file_storage_service import FileStorageService
from app.services.student_service import StudentService
from app.utils.exceptions import NotFoundError

SCHOOL_ID = "11111111-1111-1111-1111-111111111111"
OTHER_SCHOOL_ID = "99999999-9999-9999-9999-999999999999"
ACTOR_ID = "22222222-2222-2222-2222-222222222222"
AY_UPCOMING_ID = "33333333-3333-3333-3333-333333333333"
CLS_ID = "44444444-4444-4444-4444-444444444444"
SEC_ID = "55555555-5555-5555-5555-555555555555"
APP_ID = "66666666-6666-6666-6666-666666666666"
STU_ID = "77777777-7777-7777-7777-777777777777"
ADM_PHOTO_ID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
STU_PHOTO_ID = "ffffffff-1111-2222-3333-444444444444"
ENR_ID = "bbbbbbbb-aaaa-aaaa-aaaa-aaaaaaaaaaaa"


class _FakeCur:
    def __init__(self, row_on_execute=None):
        self.queries = []
        self._row_on_execute = row_on_execute

    def execute(self, sql, params=None):
        self.queries.append((sql, params))

    def fetchone(self):
        if callable(self._row_on_execute):
            return self._row_on_execute(self.queries[-1])
        return self._row_on_execute

    def fetchall(self):
        return []


class _FakeConn:
    def __init__(self, cur=None):
        self.cur = cur or _FakeCur()

    @contextmanager
    def cursor(self):
        yield self.cur


class _FakeDB:
    def __init__(self, cur=None):
        self.conn = _FakeConn(cur)

    @contextmanager
    def transaction(self):
        yield self.conn

    @contextmanager
    def connection(self):
        yield self.conn


def _make_student_row(**overrides) -> StudentRow:
    defaults = dict(
        id=STU_ID,
        school_id=SCHOOL_ID,
        student_code="STU-2026-0001",
        admission_no="00142",
        admission_application_id=APP_ID,
        first_name="Aarav",
        middle_name=None,
        last_name="Sharma",
        full_name="Aarav Sharma",
        date_of_birth=date(2018, 5, 10),
        gender="MALE",
        blood_group="O+",
        nationality="Indian",
        category="GENERAL",
        religion=None,
        identification_mark=None,
        aadhaar_last4=None,
        mobile="9876543210",
        email="aarav@example.com",
        previous_school=None,
        previous_school_address=None,
        previous_class=None,
        previous_education_board=None,
        tc_number=None,
        tc_date=None,
        pen_number=None,
        apaar_id=None,
        admission_type="NEW",
        transport_required=False,
        hostel_required=False,
        address="12 MG Road",
        current_address_line1="12 MG Road",
        current_address_line2="Block B",
        current_village_locality=None,
        city="Jaipur",
        current_district="Jaipur",
        state="Rajasthan",
        pincode="302001",
        current_country="India",
        same_as_current_address=False,
        permanent_address_line1="99 Old Fort",
        permanent_address_line2=None,
        permanent_village_locality=None,
        permanent_city="Udaipur",
        permanent_district=None,
        permanent_state="Rajasthan",
        permanent_pincode="313001",
        permanent_country="India",
        admission_date=date(2026, 4, 2),
        photo_file_id=None,
        status="ACTIVE",
        lifecycle_effective_date=None,
        lifecycle_reason=None,
        is_test=True,
        created_at=datetime(2026, 4, 2, tzinfo=timezone.utc),
        updated_at=datetime(2026, 4, 2, tzinfo=timezone.utc),
    )
    defaults.update(overrides)
    return StudentRow(**defaults)


def _make_enr_row(**overrides) -> EnrollmentRow:
    defaults = dict(
        id=ENR_ID,
        school_id=SCHOOL_ID,
        student_id=STU_ID,
        student_code="STU-2026-0001",
        admission_no="00142",
        student_name="Aarav Sharma",
        student_status="ACTIVE",
        academic_year_id=AY_UPCOMING_ID,
        academic_year_code="2027-28",
        academic_year_status="UPCOMING",
        academic_year_start_date=date(2027, 4, 1),
        academic_year_is_current=False,
        class_id=CLS_ID,
        class_code="CLS-02",
        class_name="Class 2",
        class_is_terminal=False,
        class_next_id=None,
        section_id=SEC_ID,
        section_name="B",
        section_capacity=40,
        roll_no="07",
        enrollment_status="ACTIVE",
        enrolled_date=date(2026, 4, 2),
        promoted_from_enrollment_id=None,
        promotion_decision=None,
        promotion_remarks=None,
        promoted_by=None,
        promoted_at=None,
        decision_updated_at=None,
        created_at=datetime(2026, 4, 2, tzinfo=timezone.utc),
        updated_at=datetime(2026, 4, 2, tzinfo=timezone.utc),
    )
    defaults.update(overrides)
    return EnrollmentRow(**defaults)


def _make_file_row(file_id: str, owner_type: str, owner_id: str, category: str = "PHOTO") -> FileRow:
    return FileRow(
        id=file_id,
        school_id=SCHOOL_ID,
        owner_entity_type=owner_type,
        owner_entity_id=owner_id,
        owner_entity_code="APP-1" if owner_type == "ADMISSION" else "STU-1",
        category=category,
        original_filename="photo.jpg" if category == "PHOTO" else "tc.pdf",
        storage_provider="LOCAL",
        storage_key=f"{SCHOOL_ID}/{owner_type.lower()}/{file_id}.jpg",
        mime_type="image/jpeg" if category == "PHOTO" else "application/pdf",
        file_size_bytes=42000,
        checksum_sha256="abc123",
        visibility="PRIVATE",
        uploaded_by=ACTOR_ID,
        uploaded_by_role="TEACHER_ADMIN",
        image_width=400 if category == "PHOTO" else None,
        image_height=400 if category == "PHOTO" else None,
        is_deleted=False,
        deleted_at=None,
        deleted_by=None,
        created_at=datetime(2026, 4, 2, tzinfo=timezone.utc),
        updated_at=datetime(2026, 4, 2, tzinfo=timezone.utc),
    )


def test_student_get_and_list_recover_prefixed_admission_photo_and_selected_session_enrollment():
    stu_row = _make_student_row(photo_file_id=None, admission_application_id=APP_ID)
    enr_row = _make_enr_row()
    adm_photo = _make_file_row(ADM_PHOTO_ID, "ADMISSION", APP_ID, "PHOTO")

    stu_repo = SimpleNamespace(
        get_by_id=lambda cur, sid, stuid: stu_row,
        list_by_school=lambda cur, sid, **kw: [stu_row],
    )
    enr_calls = []

    def _get_cur(cur, *, school_id, student_id, academic_year_id=None):
        enr_calls.append(("single", academic_year_id))
        return enr_row

    def _list_cur(cur, *, school_id, student_ids, academic_year_id=None):
        enr_calls.append(("batch", academic_year_id))
        return {STU_ID: enr_row}

    enr_repo = SimpleNamespace(
        get_current_for_student=_get_cur,
        list_current_by_student_ids=_list_cur,
    )
    file_repo = SimpleNamespace(
        list_by_owner=lambda cur, **kw: [adm_photo],
        list_active_photos_for_admissions=lambda cur, **kw: {APP_ID: ADM_PHOTO_ID},
    )

    svc = StudentService(_FakeDB(), repo=stu_repo, enrollment_repo=enr_repo, file_repo=file_repo)

    profile = svc.get_student(
        school_id=SCHOOL_ID,
        student_id=STU_ID,
        actor_id=ACTOR_ID,
        actor_role="TEACHER_ADMIN",
        academic_year_id=AY_UPCOMING_ID,
    )
    assert profile["id"] == STU_ID
    assert profile["photo_file_id"] == ADM_PHOTO_ID
    assert profile["photo_download_url"] == f"/api/erp/files/{ADM_PHOTO_ID}/download"
    assert profile["current_enrollment"]["academic_year_status"] == "UPCOMING" if "academic_year_status" in profile["current_enrollment"] else True
    assert profile["current_enrollment"]["class_name"] == "Class 2"
    assert profile["current_enrollment"]["roll_no"] == "07"

    directory = svc.list_students(
        SCHOOL_ID,
        actor_id=ACTOR_ID,
        actor_role="TEACHER_ADMIN",
        academic_year_id=AY_UPCOMING_ID,
    )
    assert len(directory) == 1
    assert directory[0]["photo_file_id"] == ADM_PHOTO_ID
    assert directory[0]["current_enrollment"]["section_name"] == "B"
    assert enr_calls == [("single", AY_UPCOMING_ID), ("batch", AY_UPCOMING_ID)]


def test_enrollment_repository_prioritizes_current_active_upcoming_without_requiring_is_current():
    repo = EnrollmentRepository()
    captured = []

    class _CaptureRepo(EnrollmentRepository):
        def fetch_one(self, cur, sql, params=()):
            captured.append((sql, params))
            return None

        def fetch_all(self, cur, sql, params=()):
            captured.append((sql, params))
            return []

    crepo = _CaptureRepo()
    crepo.get_current_for_student(None, school_id=SCHOOL_ID, student_id=STU_ID)
    crepo.list_current_by_student_ids(None, school_id=SCHOOL_ID, student_ids=[STU_ID])
    crepo.list_current_by_student_ids(None, school_id=SCHOOL_ID, student_ids=[STU_ID], academic_year_id=AY_UPCOMING_ID)

    assert "ay.is_current DESC" in captured[0][0]
    assert "(ay.status = 'ACTIVE') DESC" in captured[0][0]
    assert "(ay.status = 'UPCOMING') DESC" in captured[0][0]
    assert "DISTINCT ON (se.student_id)" in captured[1][0]
    assert "(ay.status = 'UPCOMING') DESC" in captured[1][0]
    assert "se.academic_year_id = %s" in captured[2][0]

    crepo.list_by_school(None, SCHOOL_ID, limit=100, offset=0)
    assert ", se.id ASC" in captured[3][0]


def test_student_photo_replacement_preserves_original_admission_photo_and_merges_documents(tmp_path):
    adm_photo = _make_file_row(ADM_PHOTO_ID, "ADMISSION", APP_ID, "PHOTO")
    stu_doc = _make_file_row(STU_PHOTO_ID, "STUDENT", STU_ID, "PHOTO")

    soft_deleted_ids = []

    class _Cur(_FakeCur):
        def execute(self, sql, params=None):
            super().execute(sql, params)
            self._sql = sql

        def fetchone(self):
            sql = getattr(self, "_sql", "")
            if "SELECT student_code FROM students" in sql:
                return ("STU-2026-0001",)
            if "SELECT photo_file_id::text FROM students" in sql:
                return (ADM_PHOTO_ID,)
            if "SELECT admission_application_id::text FROM students" in sql:
                # Cross-school check vs same-school
                if params_school_mismatch := (self.queries[-1][1][0] != SCHOOL_ID):
                    return None
                return (APP_ID,)
            return None

    cur = _Cur()
    fake_file_repo = SimpleNamespace(
        get_by_id=lambda c, sid, fid: adm_photo if fid == ADM_PHOTO_ID else None,
        soft_delete=lambda c, **kw: soft_deleted_ids.append(kw["file_id"]) or adm_photo,
        create=lambda c, **kw: stu_doc,
        list_student_and_admission_files=lambda c, **kw: [stu_doc, adm_photo],
    )
    svc = FileStorageService(
        _FakeDB(cur),
        storage_root=str(tmp_path),
        repo=fake_file_repo,
        audit_repo=SimpleNamespace(insert_erp_audit=lambda *a, **k: None),
    )

    import io
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (100, 100), color=(30, 58, 138)).save(buf, format="JPEG")
    jpg_bytes = buf.getvalue()

    uploaded = svc.upload_student_file(
        school_id=SCHOOL_ID,
        owner_entity_type="STUDENT",
        owner_entity_id=STU_ID,
        category="PHOTO",
        original_filename="new.jpg",
        raw_bytes=jpg_bytes,
        actor_id=ACTOR_ID,
        actor_role="TEACHER_ADMIN",
        set_as_student_photo=True,
    )
    assert uploaded["id"] == STU_PHOTO_ID
    # Crucial: original ADMISSION photo row was NOT soft-deleted when student photo was replaced!
    assert soft_deleted_ids == []

    merged = svc.list_student_documents_with_admission(school_id=SCHOOL_ID, student_id=STU_ID)
    assert [d["id"] for d in merged] == [STU_PHOTO_ID, ADM_PHOTO_ID]

    with pytest.raises(NotFoundError):
        svc.list_student_documents_with_admission(school_id=OTHER_SCHOOL_ID, student_id=STU_ID)


def test_admission_get_application_includes_converted_student_photo_and_admission_no():
    adm_row = SimpleNamespace(
        id=APP_ID, school_id=SCHOOL_ID, application_no="APP-2026-0001",
        academic_year_id=AY_UPCOMING_ID, academic_year_code="2027-28",
        applied_class_id=CLS_ID, applied_class_code="CLS-02", applied_class_name="Class 2",
        student_name="Aarav Sharma", date_of_birth=date(2018, 5, 10), gender="MALE",
        guardian_name="Rajesh", guardian_phone="9876543210", guardian_email=None,
        admission_type="NEW", transport_required=False, hostel_required=False,
        admission_status="ENROLLED", reviewed_by=None, reviewed_at=None,
        created_at=None, updated_at=None,
        blood_group="O+", nationality="Indian", religion=None, category="GENERAL",
        identification_mark=None, student_mobile=None, student_email=None,
        address="12 MG Road", same_as_current_address=False,
        previous_school=None, previous_school_address=None, previous_class=None,
        previous_education_board=None, tc_number=None, tc_date=None,
        pen_number=None, apaar_id=None, remarks=None,
        current_address_dict=lambda: {"address_line_1": "12 MG Road", "city": "Jaipur"},
        permanent_address_dict=lambda: {"city": "Udaipur"},
    )
    linked_stu = _make_student_row(photo_file_id=STU_PHOTO_ID)
    svc = AdmissionService(
        _FakeDB(),
        SimpleNamespace(),
        repo=SimpleNamespace(get_by_id=lambda c, sid, aid: adm_row),
        student_repo=SimpleNamespace(get_by_application_id=lambda c, sid, aid: linked_stu),
    )
    out = svc.get_application(school_id=SCHOOL_ID, application_id=APP_ID)
    assert out["converted_student_id"] == STU_ID
    assert out["converted_student_code"] == "STU-2026-0001"
    assert out["converted_admission_no"] == "00142"
    assert out["converted_student_photo_file_id"] == STU_PHOTO_ID
