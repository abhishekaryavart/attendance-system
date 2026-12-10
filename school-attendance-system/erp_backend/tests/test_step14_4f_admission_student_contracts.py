"""Step 14.4F offline unit & contract tests for Admission & Student fixes."""

from __future__ import annotations

import os
import sys
from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

ERP_BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ERP_BACKEND_DIR not in sys.path:
    sys.path.insert(0, ERP_BACKEND_DIR)

from app.repositories.admission_repository import AdmissionRow
from app.repositories.enrollment_repository import EnrollmentRow
from app.repositories.guardian_repository import GuardianRow
from app.repositories.student_repository import StudentRow
from app.services.admission_service import (
    ALLOWED_CREATE_FIELDS,
    AdmissionService,
    serialize_admission,
)
from app.services.student_service import StudentService
from app.utils.exceptions import ValidationError

SCHOOL_ID = "11111111-1111-1111-1111-111111111111"
ACTOR_ID = "22222222-2222-2222-2222-222222222222"
AY_ID = "33333333-3333-3333-3333-333333333333"
CLS_ID = "44444444-4444-4444-4444-444444444444"
SEC_ID = "55555555-5555-5555-5555-555555555555"
APP_ID = "66666666-6666-6666-6666-666666666666"
STU_ID = "77777777-7777-7777-7777-777777777777"
GUARD_ID = "88888888-8888-8888-8888-888888888888"
LINK_ID = "99999999-9999-9999-9999-999999999999"
ENR_ID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"


class _FakeCur:
    def execute(self, sql, params=None):
        self._last = (sql, params)

    def fetchone(self):
        return (False,)

    def fetchall(self):
        return []


class _FakeConn:
    def __init__(self):
        self.cur = _FakeCur()

    @contextmanager
    def cursor(self):
        yield self.cur


class _FakeDB:
    def __init__(self):
        self.conn = _FakeConn()

    @contextmanager
    def transaction(self):
        yield self.conn

    @contextmanager
    def connection(self):
        yield self.conn


def _make_admission_row(**overrides) -> AdmissionRow:
    defaults = dict(
        id=APP_ID,
        school_id=SCHOOL_ID,
        application_no="APP-2026-0001",
        academic_year_id=AY_ID,
        academic_year_code="2026-27",
        applied_class_id=CLS_ID,
        applied_class_code="CLS-01",
        applied_class_name="Class 1",
        student_name="Aarav Kumar Sharma",
        date_of_birth=date(2018, 5, 10),
        gender="MALE",
        blood_group="O+",
        nationality="Indian",
        religion=None,
        category="GENERAL",
        identification_mark=None,
        student_mobile=None,
        student_email=None,
        guardian_name="Rajesh Sharma",
        guardian_phone="9876543210",
        guardian_email="rajesh@example.com",
        address="Line 1, Jaipur",
        current_address_line1="Line 1",
        current_address_line2=None,
        current_village_locality=None,
        current_city="Jaipur",
        current_district=None,
        current_state="Rajasthan",
        current_pincode="302001",
        current_country="India",
        same_as_current_address=True,
        permanent_address_line1=None,
        permanent_address_line2=None,
        permanent_village_locality=None,
        permanent_city=None,
        permanent_district=None,
        permanent_state=None,
        permanent_pincode=None,
        permanent_country=None,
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
        admission_status="APPLIED",
        application_fee_amount=Decimal("0.00"),
        reviewed_by=None,
        reviewed_at=None,
        remarks=None,
        created_at=datetime(2026, 4, 1, tzinfo=timezone.utc),
        updated_at=datetime(2026, 4, 1, tzinfo=timezone.utc),
    )
    defaults.update(overrides)
    return AdmissionRow(**defaults)


def _make_student_row(**overrides) -> StudentRow:
    defaults = dict(
        id=STU_ID,
        school_id=SCHOOL_ID,
        student_code="STU-2026-0001",
        admission_no="00142",
        admission_application_id=APP_ID,
        first_name="Aarav",
        middle_name="Kumar",
        last_name="Sharma",
        full_name="Aarav Kumar Sharma",
        date_of_birth=date(2018, 5, 10),
        gender="MALE",
        blood_group="O+",
        nationality="Indian",
        category="GENERAL",
        religion=None,
        identification_mark=None,
        aadhaar_last4=None,
        mobile=None,
        email=None,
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
        address="Line 1, Jaipur",
        current_address_line1="Line 1",
        current_address_line2=None,
        current_village_locality=None,
        city="Jaipur",
        current_district=None,
        state="Rajasthan",
        pincode="302001",
        current_country="India",
        same_as_current_address=True,
        permanent_address_line1=None,
        permanent_address_line2=None,
        permanent_village_locality=None,
        permanent_city=None,
        permanent_district=None,
        permanent_state=None,
        permanent_pincode=None,
        permanent_country=None,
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


def _make_enrollment_row(**overrides) -> EnrollmentRow:
    defaults = dict(
        id=ENR_ID,
        school_id=SCHOOL_ID,
        student_id=STU_ID,
        student_code="STU-2026-0001",
        admission_no="00142",
        student_name="Aarav Kumar Sharma",
        student_status="ACTIVE",
        academic_year_id=AY_ID,
        academic_year_code="2026-27",
        academic_year_status="ACTIVE",
        academic_year_start_date=date(2026, 4, 1),
        academic_year_is_current=True,
        class_id=CLS_ID,
        class_code="CLS-01",
        class_name="Class 1",
        class_is_terminal=False,
        class_next_id=None,
        section_id=SEC_ID,
        section_name="A",
        section_capacity=40,
        roll_no="12",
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


class _FakeIdGen:
    def __init__(self):
        self.calls = []

    def next_id(self, cur, school_id, entity_type, require_active_school=True):
        self.calls.append((school_id, entity_type))
        return SimpleNamespace(business_id="APP-2026-0001" if entity_type == "APPLICATION" else "STU-2026-0001")


class _FakeAuditRepo:
    def insert_erp_audit(self, *args, **kwargs):
        return None


class _FakeSessionRepo:
    def get_by_id(self, cur, school_id, ay_id):
        return SimpleNamespace(id=ay_id, status="ACTIVE")


class _FakeClassRepo:
    def get_by_id(self, cur, school_id, cls_id):
        return SimpleNamespace(id=cls_id, is_active=True)


class _FakeSectionRepo:
    def get_by_id(self, cur, school_id, sec_id):
        return SimpleNamespace(id=sec_id, class_id=CLS_ID, is_active=True, capacity=40, name="A")


class _FakeAdmissionRepo:
    def __init__(self):
        self.row = None

    def create(self, cur, **kwargs):
        self.row = _make_admission_row(**{k: v for k, v in kwargs.items() if hasattr(_make_admission_row(), k)})
        return self.row

    def set_status(self, cur, *, school_id, app_id, admission_status, reviewed_by, remarks):
        self.row = _make_admission_row(admission_status=admission_status)
        return self.row

    def get_by_id(self, cur, school_id, app_id, for_update=False):
        return self.row


class _FakeStudentRepo:
    def __init__(self):
        self.created_kwargs = None
        self.attached_photo_calls = []
        self.list_rows = []

    def get_by_application_id(self, cur, school_id, app_id):
        return None

    def create(self, cur, **kwargs):
        self.created_kwargs = kwargs
        return _make_student_row(
            admission_no=kwargs["admission_no"],
            admission_date=kwargs.get("admission_date") or date.today(),
        )

    def attach_admission_photo_from_files(self, cur, *, school_id, application_id, student_id):
        self.attached_photo_calls.append((school_id, application_id, student_id))
        return "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"

    def list_by_school(self, *args, **kwargs):
        return self.list_rows


class _FakeGuardianRepo:
    def create(self, cur, **kwargs):
        return GuardianRow(
            id=GUARD_ID,
            school_id=SCHOOL_ID,
            full_name=kwargs["full_name"],
            mobile=kwargs["mobile"],
            alternate_mobile=None,
            email=kwargs.get("email"),
            occupation=None,
            address=kwargs.get("address"),
            photo_file_id=None,
            is_active=True,
            created_at=None,
            updated_at=None,
        )

    def link_student(self, cur, **kwargs):
        return SimpleNamespace(id=LINK_ID)


class _FakeEnrollmentRepo:
    def lock_section_allocation(self, *args, **kwargs):
        return None

    def count_active_in_section(self, *args, **kwargs):
        return 0

    def create(self, cur, **kwargs):
        return _make_enrollment_row(roll_no=kwargs.get("roll_no"))

    def list_current_by_student_ids(self, cur, *, school_id, student_ids):
        return {STU_ID: _make_enrollment_row()} if STU_ID in student_ids else {}


class _FakeMedicalRepo:
    def attach_admission_medical_to_student(self, *args, **kwargs):
        return None


def _build_admission_svc():
    id_gen = _FakeIdGen()
    adm_repo = _FakeAdmissionRepo()
    stu_repo = _FakeStudentRepo()
    svc = AdmissionService(
        _FakeDB(),
        id_gen,
        repo=adm_repo,
        student_repo=stu_repo,
        guardian_repo=_FakeGuardianRepo(),
        enrollment_repo=_FakeEnrollmentRepo(),
        medical_repo=_FakeMedicalRepo(),
        session_repo=_FakeSessionRepo(),
        class_repo=_FakeClassRepo(),
        section_repo=_FakeSectionRepo(),
        audit_repo=_FakeAuditRepo(),
    )
    return svc, id_gen, adm_repo, stu_repo


def test_direct_admission_accepts_admission_date_and_preserves_leading_zeros():
    assert "admission_date" in ALLOWED_CREATE_FIELDS
    svc, id_gen, _, stu_repo = _build_admission_svc()

    res = svc.create_application(
        school_id=SCHOOL_ID,
        payload={
            "academic_year_id": AY_ID,
            "applied_class_id": CLS_ID,
            "student_name": "Aarav Kumar Sharma",
            "guardian_name": "Rajesh Sharma",
            "guardian_phone": "9876543210",
            "direct_admit": True,
            "admission_no": "00142",
            "admission_date": "2026-04-02",
            "section_id": SEC_ID,
            "roll_no": "12",
            "admission_type": "NEW",
        },
        actor_id=ACTOR_ID,
        actor_role="TEACHER_ADMIN",
        can_approve_direct=True,
    )

    assert res["admission_no"] == "00142"
    assert res["student_code"] == "STU-2026-0001"
    assert stu_repo.created_kwargs["admission_no"] == "00142"
    assert stu_repo.created_kwargs["admission_date"] == date(2026, 4, 2)
    assert len(stu_repo.attached_photo_calls) == 1
    assert id_gen.calls == [(SCHOOL_ID, "APPLICATION"), (SCHOOL_ID, "STUDENT")]


def test_direct_admission_rejects_missing_admission_no_before_generating_ids():
    svc, id_gen, _, _ = _build_admission_svc()

    with pytest.raises(ValidationError) as exc:
        svc.create_application(
            school_id=SCHOOL_ID,
            payload={
                "academic_year_id": AY_ID,
                "applied_class_id": CLS_ID,
                "student_name": "Aarav Kumar Sharma",
                "guardian_name": "Rajesh Sharma",
                "guardian_phone": "9876543210",
                "direct_admit": True,
            },
            actor_id=ACTOR_ID,
            actor_role="TEACHER_ADMIN",
            can_approve_direct=True,
        )

    assert "admission_no" in str(exc.value)
    assert id_gen.calls == []


def test_convert_application_preserves_alphanumeric_admission_no_and_attaches_photo():
    svc, _, adm_repo, stu_repo = _build_admission_svc()
    adm_repo.row = _make_admission_row(admission_status="APPROVED")

    res = svc.convert_application(
        school_id=SCHOOL_ID,
        application_id=APP_ID,
        payload={
            "admission_no": "ADM-2026-009",
            "admission_date": "2026-04-03",
            "section_id": SEC_ID,
            "roll_no": "15",
        },
        actor_id=ACTOR_ID,
        actor_role="TEACHER_ADMIN",
    )

    assert res["admission_no"] == "ADM-2026-009"
    assert stu_repo.created_kwargs["admission_date"] == date(2026, 4, 3)
    assert stu_repo.attached_photo_calls == [(SCHOOL_ID, APP_ID, STU_ID)]


def test_serialize_admission_exposes_application_no_and_admission_status():
    serialized = serialize_admission(_make_admission_row(), list_view=True)
    assert serialized["application_no"] == "APP-2026-0001"
    assert serialized["admission_status"] == "APPLIED"
    assert "application_code" not in serialized


def test_student_directory_enriches_current_enrollment():
    stu_repo = _FakeStudentRepo()
    stu_repo.list_rows = [_make_student_row()]
    svc = StudentService(
        _FakeDB(),
        repo=stu_repo,
        enrollment_repo=_FakeEnrollmentRepo(),
        guardian_repo=_FakeGuardianRepo(),
        audit_repo=_FakeAuditRepo(),
    )

    out = svc.list_students(school_id=SCHOOL_ID, actor_id=ACTOR_ID, actor_role="TEACHER_ADMIN")
    assert len(out) == 1
    assert out[0]["admission_no"] == "00142"
    assert out[0]["current_enrollment"]["class_name"] == "Class 1"
    assert out[0]["current_enrollment"]["section_name"] == "A"
    assert out[0]["current_enrollment"]["roll_no"] == "12"
