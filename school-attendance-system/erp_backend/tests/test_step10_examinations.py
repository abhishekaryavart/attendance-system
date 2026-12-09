"""Step 10 Offline Verification Suite — Examinations, Schedules, Admit Cards, Marks, Report Cards & RBAC."""

from __future__ import annotations

import copy
import os
import re
from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from app import create_app
from app.auth.authentication_service import AuthenticatedERPIdentity
from app.auth.permissions import FUTURE_PERMISSION_NAMESPACES, ROLE_PERMISSIONS, SCHOOL_ACTIVE_PERMISSIONS
from app.repositories.exam_repository import (
    AdmitCardRow,
    EligibilityRuleRow,
    ExamMarkRow,
    ExamRepository,
    ExamRow,
    ExamScheduleRow,
    GradingBandRow,
    StudentExamEnrollmentRow,
)
from app.services.entitlement_service import EntitlementService
from app.services.exam_service import ExamService
from app.services.id_generator import GeneratedBusinessID

SCH_A = "11111111-1111-4111-8111-111111111111"
SCH_B = "22222222-2222-4222-8222-222222222222"

ADMIN_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1"
ADMIN_B = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa99"
TEACHER_MATH = "cccccccc-cccc-4ccc-8ccc-ccccccccccc1"
TEACHER_OTHER = "cccccccc-cccc-4ccc-8ccc-ccccccccccc2"
CASHIER_1 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1"

AY_PREV = "10000000-0000-4000-8000-000000000001"
CLS_5 = "20000000-0000-4000-8000-000000000105"
SEC_A = "20000000-0000-4000-8000-000000000201"
SUB_MATH = "30000000-0000-4000-8000-000000000301"
SUB_SCI = "30000000-0000-4000-8000-000000000302"

STU_1 = "40000000-0000-4000-8000-000000000001"
STU_2 = "40000000-0000-4000-8000-000000000002"
STU_3_UNENROLLED = "40000000-0000-4000-8000-000000000099"
PHOTO_1 = "50000000-0000-4000-8000-000000000001"


class _FakeCur:
    def execute(self, sql: str, params: Any = None) -> None:
        return None

    def fetchone(self):
        return None

    def fetchall(self):
        return []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeConn:
    def cursor(self):
        return _FakeCur()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeTxDB:
    def __init__(self) -> None:
        self.snapshot_provider = None

    @contextmanager
    def connection(self):
        yield _FakeConn()

    @contextmanager
    def transaction(self):
        snap = self.snapshot_provider[0]() if self.snapshot_provider else None
        try:
            yield _FakeConn()
        except Exception:
            if self.snapshot_provider and snap is not None:
                self.snapshot_provider[1](snap)
            raise

    def close_all(self) -> None:
        return None


class _FakeRevokedRepo:
    def is_revoked(self, cur, jti: str) -> bool:
        return False


class _FakeEntitlement(EntitlementService):
    def __init__(self, db) -> None:
        super().__init__(db)
        self.school_states: dict[str, dict[str, Any]] = {}

    def get_effective_access(self, school_id: str, *, now=None) -> dict[str, Any]:
        return self.school_states[school_id]


def _make_access(*, exams_on: bool = True, admit_on: bool = True, fee_gate_on: bool = False) -> dict[str, Any]:
    return {
        "school": {"status": "ACTIVE"},
        "subscriptions": {"ERP": {"is_valid": True, "effective_status": "ACTIVE", "grace_policy": None}},
        "modules": {
            "EXAMS": {"module_key": "EXAMS", "subscription_scope": "ERP", "configured_enabled": exams_on},
            "ADMIT_CARDS": {"module_key": "ADMIT_CARDS", "subscription_scope": "ERP", "configured_enabled": admit_on},
        },
        "features": {
            "ADMIT_CARD_FEE_GATE": {
                "feature_key": "ADMIT_CARD_FEE_GATE",
                "module_key": "ADMIT_CARDS",
                "configured_enabled": fee_gate_on,
                "effective_enabled": bool(fee_gate_on and admit_on),
            }
        },
    }


class _FakeIDGen:
    def __init__(self) -> None:
        self.seq = {"EXAM": 0, "ADMIT_CARD": 0}

    def next_id(self, cur, school_id: str, entity_type: str, *, require_active_school: bool = False):
        self.seq[entity_type] = self.seq.get(entity_type, 0) + 1
        pref = "EXM" if entity_type == "EXAM" else "ADM"
        width = 4 if entity_type == "EXAM" else 6
        return GeneratedBusinessID(f"SCHA-{pref}-{self.seq[entity_type]:0{width}d}", school_id, "SCHA", entity_type, self.seq[entity_type])


class _FakeAuditRepo:
    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []
        self.fail_next = False

    def insert_erp_audit(self, cur, **kwargs) -> None:
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("Simulated DB audit failure inside exam transaction")
        self.entries.append(kwargs)


class _FakeBrandingService:
    def get_school_branding_in_cursor(self, cur, school_id: str, *, include_signatory_assets: bool = False, lock_for_snapshot: bool = False):
        return {
            "school_id": school_id,
            "school_code": "SCHA",
            "school_name": "Alpha Public School",
            "tagline": "Excellence First",
            "affiliation_board": "CBSE",
            "affiliation_no": "CBSE-1001",
            "official_email": "info@alpha.edu.in",
            "official_phone": "+91-9800000001",
            "website": "https://alpha.edu.in",
            "address": {"display": "Sector 5, Alpha City"},
            "principal_name": "Dr. Meera Nair",
            "branding": {
                "logo_file_id": "60000000-0000-4000-8000-000000000001",
                "logo_download_url": "/api/erp/files/60000000-0000-4000-8000-000000000001/download",
                "show_logo": True,
                "show_contact_info": True,
                "show_principal_signature": True,
                "show_authorized_signature": True,
                "authorized_signatory_designation": "Controller of Examinations",
                "has_principal_signature": True,
                "has_authorized_signature": True,
                "has_school_stamp": True,
            },
        }


class _InMemoryExamRepo(ExamRepository):
    def __init__(self) -> None:
        self.server_now = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
        self.staff = {
            (SCH_A, ADMIN_A): (ADMIN_A, "ADM-001", "TEACHER_ADMIN"),
            (SCH_A, TEACHER_MATH): (TEACHER_MATH, "TCH-001", "TEACHER"),
            (SCH_A, TEACHER_OTHER): (TEACHER_OTHER, "TCH-002", "TEACHER"),
        }
        self.years = {(SCH_A, AY_PREV): (AY_PREV, "2025-26", "Academic Session 2025-26")}
        self.classes = {(SCH_A, CLS_5): (CLS_5, "CLS-5", "Class V")}
        self.subjects = {
            (SCH_A, SUB_MATH): (SUB_MATH, "MATH", "Mathematics", "CORE", True),
            (SCH_A, SUB_SCI): (SUB_SCI, "SCI", "Science", "CORE", True),
        }
        self.teacher_subject_map = {(SCH_A, AY_PREV, CLS_5, SUB_MATH, TEACHER_MATH)}
        self.class_teacher_map: set[tuple[str, str, str, str | None, str]] = set()
        self.enrollments = {
            (SCH_A, STU_1, AY_PREV): StudentExamEnrollmentRow(
                "70000000-0000-4000-8000-000000000001", STU_1, "SCHA-S-0001", "ADM-2025-01", "Aarav Sharma",
                "ACTIVE", PHOTO_1, AY_PREV, "2025-26", "Academic Session 2025-26", CLS_5, "CLS-5", "Class V", SEC_A, "A", "01", "ACTIVE",
            ),
            (SCH_A, STU_2, AY_PREV): StudentExamEnrollmentRow(
                "70000000-0000-4000-8000-000000000002", STU_2, "SCHA-S-0002", "ADM-2025-02", "Diya Patel",
                "ACTIVE", None, AY_PREV, "2025-26", "Academic Session 2025-26", CLS_5, "CLS-5", "Class V", SEC_A, "A", "02", "ACTIVE",
            ),
        }
        self.fee_standings: dict[str, tuple[Decimal, int]] = {
            STU_1: (Decimal("500.00"), 1),  # STU_1 has overdue fee dues
            STU_2: (Decimal("0.00"), 0),    # STU_2 is zero-due
        }
        self.grading_scales: dict[tuple[str, str], list[GradingBandRow]] = {}
        self.exams: dict[str, ExamRow] = {}
        self.schedules: dict[str, ExamScheduleRow] = {}
        self.rules: list[EligibilityRuleRow] = []
        self.admit_cards: dict[str, AdmitCardRow] = {}
        self.marks: dict[tuple[str, str], ExamMarkRow] = {}
        self._seq = 0

    def _next_uuid(self, prefix_hex: str) -> str:
        self._seq += 1
        return f"{prefix_hex}-0000-4000-8000-{self._seq:012d}"

    def get_server_timestamp(self, cur):
        return self.server_now

    def get_active_staff(self, cur, school_id: str, staff_id: str):
        return self.staff.get((school_id, staff_id))

    def get_academic_year_ref(self, cur, school_id: str, academic_year_id: str):
        return self.years.get((school_id, academic_year_id))

    def get_class_ref(self, cur, school_id: str, class_id: str):
        return self.classes.get((school_id, class_id))

    def get_subject_ref(self, cur, school_id: str, subject_id: str):
        return self.subjects.get((school_id, subject_id))

    def is_teacher_assigned_for_schedule(self, cur, *, school_id, teacher_id, academic_year_id, class_id, subject_id) -> bool:
        return (school_id, academic_year_id, class_id, subject_id, teacher_id) in self.teacher_subject_map or any(
            k[0] == school_id and k[1] == academic_year_id and k[2] == class_id and k[4] == teacher_id for k in self.class_teacher_map
        )

    def is_teacher_assigned_for_class_or_section(self, cur, *, school_id, teacher_id, academic_year_id, class_id, section_id=None) -> bool:
        return any(k[0] == school_id and k[1] == academic_year_id and k[2] == class_id and k[4] == teacher_id for k in self.teacher_subject_map) or any(
            k[0] == school_id and k[1] == academic_year_id and k[2] == class_id and k[4] == teacher_id for k in self.class_teacher_map
        )

    def list_grading_scales(self, cur, school_id: str, scale_name: str | None = None):
        return list(self.grading_scales.get((school_id, scale_name or "DEFAULT"), []))

    def replace_grading_scale(self, cur, *, school_id: str, scale_name: str, bands: list[dict[str, Any]]):
        saved = [
            GradingBandRow(self._next_uuid("81000000"), school_id, scale_name, b["min_percent"], b["max_percent"], b["grade"], b["grade_point"], b["remarks"])
            for b in sorted(bands, key=lambda x: x["min_percent"], reverse=True)
        ]
        self.grading_scales[(school_id, scale_name)] = saved
        return saved

    def create_exam(self, cur, *, school_id, exam_code, academic_year_id, name, exam_type, start_date, end_date, status="DRAFT"):
        eid = self._next_uuid("82000000")
        ay = self.years[(school_id, academic_year_id)]
        self.exams[eid] = ExamRow(eid, school_id, exam_code, academic_year_id, ay[1], ay[2], name, exam_type, start_date, end_date, status, self.server_now, self.server_now)
        return eid

    def get_exam(self, cur, school_id: str, exam_id: str, *, for_update: bool = False):
        e = self.exams.get(exam_id)
        return e if e and e.school_id == school_id else None

    def count_exams(self, cur, *, school_id, academic_year_id, status):
        return len(self.list_exams(cur, school_id=school_id, academic_year_id=academic_year_id, status=status, limit=1000, offset=0))

    def list_exams(self, cur, *, school_id, academic_year_id, status, limit, offset):
        out = [e for e in self.exams.values() if e.school_id == school_id and (not academic_year_id or e.academic_year_id == academic_year_id) and (not status or e.status == status)]
        return out[offset : offset + limit]

    def update_exam(self, cur, *, school_id, exam_id, name, exam_type, start_date, end_date, status):
        e = self.exams[exam_id]
        self.exams[exam_id] = ExamRow(**{**e.__dict__, "name": name, "exam_type": exam_type, "start_date": start_date, "end_date": end_date, "status": status})

    def create_schedule(self, cur, *, school_id, exam_id, class_id, subject_id, exam_date, start_time, end_time, room_no, max_marks, pass_marks):
        sid = self._next_uuid("83000000")
        c = self.classes[(school_id, class_id)]
        sub = self.subjects[(school_id, subject_id)]
        self.schedules[sid] = ExamScheduleRow(sid, school_id, exam_id, class_id, c[1], c[2], subject_id, sub[1], sub[2], sub[3], exam_date, start_time, end_time, room_no, max_marks, pass_marks, self.server_now)
        return sid

    def get_schedule(self, cur, school_id, schedule_id, *, exam_id=None, for_update=False):
        s = self.schedules.get(schedule_id)
        if not s or s.school_id != school_id or (exam_id and s.exam_id != exam_id):
            return None
        return s

    def get_schedule_by_exam_class_subject(self, cur, school_id, exam_id, class_id, subject_id):
        return next((s for s in self.schedules.values() if s.school_id == school_id and s.exam_id == exam_id and s.class_id == class_id and s.subject_id == subject_id), None)

    def list_schedules(self, cur, *, school_id, exam_id, class_id=None, teacher_id=None, academic_year_id=None):
        out = [s for s in self.schedules.values() if s.school_id == school_id and s.exam_id == exam_id and (not class_id or s.class_id == class_id)]
        if teacher_id and academic_year_id:
            out = [s for s in out if self.is_teacher_assigned_for_schedule(cur, school_id=school_id, teacher_id=teacher_id, academic_year_id=academic_year_id, class_id=s.class_id, subject_id=s.subject_id)]
        return out

    def update_schedule(self, cur, *, school_id, schedule_id, exam_date, start_time, end_time, room_no, max_marks, pass_marks):
        s = self.schedules[schedule_id]
        self.schedules[schedule_id] = ExamScheduleRow(**{**s.__dict__, "exam_date": exam_date, "start_time": start_time, "end_time": end_time, "room_no": room_no, "max_marks": max_marks, "pass_marks": pass_marks})

    def get_student_enrollment_for_year(self, cur, school_id, student_id, academic_year_id):
        return self.enrollments.get((school_id, student_id, academic_year_id))

    def list_enrollments_for_class_year(self, cur, *, school_id, academic_year_id, class_id, section_id=None, active_students_only=True):
        return [e for (sid_k, _stu, ay_k), e in self.enrollments.items() if sid_k == school_id and ay_k == academic_year_id and e.class_id == class_id and (not section_id or e.section_id == section_id)]

    def list_eligibility_rules(self, cur, school_id, *, rule_type="ADMIT_CARD"):
        return [r for r in self.rules if r.school_id == school_id and r.rule_type == rule_type]

    def get_active_admit_card_rule(self, cur, school_id, *, exam_id, academic_year_id):
        return next((r for r in reversed(self.rules) if r.school_id == school_id and r.is_active and (r.exam_id in (None, exam_id))), None)

    def create_eligibility_rule(self, cur, *, school_id, rule_code, academic_year_id, exam_id, max_allowed_due_amount, block_on_overdue_invoice, allow_manual_override, created_by):
        rule = EligibilityRuleRow(self._next_uuid("84000000"), school_id, rule_code, "ADMIT_CARD", academic_year_id, exam_id, "ADMIT_CARD_FEE_GATE", max_allowed_due_amount, 0, Decimal("0.00"), block_on_overdue_invoice, allow_manual_override, True)
        self.rules.append(rule)
        return rule

    def get_students_fee_standing(self, cur, school_id, student_ids):
        return {sid: self.fee_standings[sid] for sid in student_ids if sid in self.fee_standings}

    def get_admit_card_by_exam_student(self, cur, school_id, exam_id, student_id, *, for_update=False):
        return next((a for a in self.admit_cards.values() if a.school_id == school_id and a.exam_id == exam_id and a.student_id == student_id), None)

    def get_admit_card_by_id(self, cur, school_id, exam_id, admit_card_id, *, for_update=False):
        a = self.admit_cards.get(admit_card_id)
        return a if a and a.school_id == school_id and a.exam_id == exam_id else None

    def insert_admit_card(self, cur, **kw):
        aid = self._next_uuid("85000000")
        self.admit_cards[aid] = AdmitCardRow(
            aid, kw["school_id"], kw["admit_card_no"], kw["exam_id"], kw["student_id"], kw["enrollment_id"],
            kw["roll_no"], kw["seat_no"], kw["exam_center"], "ISSUED", kw["eligibility_rule_id"],
            kw["eligibility_overridden"], kw["override_reason"], None, kw["generated_by"], kw["generated_at"],
        )
        return aid

    def update_admit_card_status(self, cur, *, school_id, admit_card_id, status):
        a = self.admit_cards[admit_card_id]
        self.admit_cards[admit_card_id] = AdmitCardRow(**{**a.__dict__, "status": status})

    def list_admit_cards(self, cur, *, school_id, exam_id, class_id, section_id, status, limit, offset):
        pairs = []
        for a in self.admit_cards.values():
            if a.school_id != school_id or a.exam_id != exam_id or (status and a.status != status):
                continue
            ex = self.exams[exam_id]
            e = self.enrollments[(school_id, a.student_id, ex.academic_year_id)]
            if class_id and e.class_id != class_id:
                continue
            if section_id and e.section_id != section_id:
                continue
            pairs.append((a, e))
        return len(pairs), pairs[offset : offset + limit]

    def get_mark(self, cur, school_id, exam_schedule_id, student_id, *, for_update=False):
        m = self.marks.get((exam_schedule_id, student_id))
        return m if m and m.school_id == school_id else None

    def upsert_mark(self, cur, **kw):
        key = (kw["exam_schedule_id"], kw["student_id"])
        prev = self.marks.get(key)
        mid = prev.id if prev else self._next_uuid("86000000")
        row = ExamMarkRow(
            mid, kw["school_id"], kw["exam_schedule_id"], kw["student_id"],
            kw["marks_obtained"], kw["is_absent"], kw["grade"], kw["remarks"],
            kw["entered_by"], "Staff User", kw["verified_by"] or (prev.verified_by if prev else None),
            prev.is_locked if prev else False, self.server_now,
        )
        self.marks[key] = row
        return row

    def lock_marks_for_exam(self, cur, school_id, exam_id):
        sched_ids = {s.id for s in self.schedules.values() if s.school_id == school_id and s.exam_id == exam_id}
        for k, m in list(self.marks.items()):
            if m.school_id == school_id and m.exam_schedule_id in sched_ids:
                self.marks[k] = ExamMarkRow(**{**m.__dict__, "is_locked": True})

    def list_marks_for_schedule(self, cur, school_id, exam_schedule_id):
        return [m for (sid, _stu), m in self.marks.items() if sid == exam_schedule_id and m.school_id == school_id]

    def list_marks_for_exam_students(self, cur, school_id, schedule_ids, student_ids):
        return {
            (sid, stu): m
            for (sid, stu), m in self.marks.items()
            if m.school_id == school_id and sid in schedule_ids and stu in student_ids
        }


def _build_env():
    app = create_app(
        config_name="testing",
        config_overrides={"ERP_DATABASE_URL": "postgresql://postgres:unused@127.0.0.1:59999/unused", "ERP_DB_CONNECT_TIMEOUT": 1},
        load_dotenv_file=False,
    )
    fake_db = _FakeTxDB()
    repo = _InMemoryExamRepo()
    audit = _FakeAuditRepo()
    id_gen = _FakeIDGen()
    ent = _FakeEntitlement(fake_db)
    ent.school_states[SCH_A] = _make_access()
    ent.school_states[SCH_B] = _make_access()

    def _take():
        return (
            copy.deepcopy(repo.exams), copy.deepcopy(repo.schedules), copy.deepcopy(repo.admit_cards),
            copy.deepcopy(repo.marks), copy.deepcopy(repo.grading_scales), copy.deepcopy(audit.entries),
            copy.deepcopy(id_gen.seq),
        )

    def _restore(s):
        repo.exams, repo.schedules, repo.admit_cards, repo.marks, repo.grading_scales, audit.entries, id_gen.seq = s

    fake_db.snapshot_provider = (_take, _restore)

    identities = {
        ADMIN_A: AuthenticatedERPIdentity(ADMIN_A, SCH_A, "SCHA", "LEGACY_STAFF", "TEACHER_ADMIN", "ADM-001", "Admin Alpha"),
        ADMIN_B: AuthenticatedERPIdentity(ADMIN_B, SCH_B, "SCHB", "LEGACY_STAFF", "TEACHER_ADMIN", "ADMB-1", "Admin Beta"),
        TEACHER_MATH: AuthenticatedERPIdentity(TEACHER_MATH, SCH_A, "SCHA", "LEGACY_STAFF", "TEACHER", "TCH-001", "Math Teacher"),
        TEACHER_OTHER: AuthenticatedERPIdentity(TEACHER_OTHER, SCH_A, "SCHA", "LEGACY_STAFF", "TEACHER", "TCH-002", "Other Teacher"),
        CASHIER_1: AuthenticatedERPIdentity(CASHIER_1, SCH_A, "SCHA", "ERP_CASHIER", "CASHIER", "CSH-001", "Cashier One", 1),
    }
    app.extensions["db"] = fake_db
    app.extensions["revoked_token_repo"] = _FakeRevokedRepo()
    app.extensions["entitlement_service"] = ent
    app.extensions["exam_service"] = ExamService(
        fake_db, id_generator=id_gen, branding_service=_FakeBrandingService(), entitlement_service=ent, repo=repo, audit_repo=audit
    )
    app.extensions["auth_service"].verify_active_erp_identity = lambda claims: identities[claims.sub]

    tok = app.extensions["token_service"]
    tokens = {
        "admin_a": tok.issue_access_token(user_id=ADMIN_A, school_id=SCH_A, identity_type="LEGACY_STAFF", role="TEACHER_ADMIN")[0],
        "admin_b": tok.issue_access_token(user_id=ADMIN_B, school_id=SCH_B, identity_type="LEGACY_STAFF", role="TEACHER_ADMIN")[0],
        "t_math": tok.issue_access_token(user_id=TEACHER_MATH, school_id=SCH_A, identity_type="LEGACY_STAFF", role="TEACHER")[0],
        "t_other": tok.issue_access_token(user_id=TEACHER_OTHER, school_id=SCH_A, identity_type="LEGACY_STAFF", role="TEACHER")[0],
        "cashier": tok.issue_access_token(user_id=CASHIER_1, school_id=SCH_A, identity_type="ERP_CASHIER", role="CASHIER", token_version=1)[0],
    }
    return app, app.test_client(), repo, audit, ent, tokens


def test_step10_permissions_routes_and_entitlements():
    for p in ("exams:read", "exams:manage", "exams:schedules:write", "exams:marks:write", "exams:results:publish", "admit_cards:read", "admit_cards:issue"):
        assert p in SCHOOL_ACTIVE_PERMISSIONS
        assert p in ROLE_PERMISSIONS["TEACHER_ADMIN"]
    assert {"exams:read", "exams:schedules:read", "exams:marks:read", "exams:marks:write", "exams:results:read"} <= ROLE_PERMISSIONS["TEACHER"]
    assert "exams:manage" not in ROLE_PERMISSIONS["TEACHER"]
    assert "exams:results:publish" not in ROLE_PERMISSIONS["TEACHER"]
    assert "admit_cards:issue" not in ROLE_PERMISSIONS["TEACHER"]
    assert "exams:read" not in ROLE_PERMISSIONS["CASHIER"]
    assert len(FUTURE_PERMISSION_NAMESPACES["exams"]) >= 2
    assert len(FUTURE_PERMISSION_NAMESPACES["admit_cards"]) >= 2

    app, client, _repo, _audit, ent, toks = _build_env()
    rules = [r.rule for r in app.url_map.iter_rules() if r.rule.startswith("/api/erp/exams")]
    assert len(rules) >= 15

    ent.school_states[SCH_A] = _make_access(exams_on=False, admit_on=False)
    assert client.get("/api/erp/exams", headers={"Authorization": f"Bearer {toks['admin_a']}"}).status_code == 403
    ent.school_states[SCH_A] = _make_access(exams_on=True, admit_on=False)
    assert client.get("/api/erp/exams", headers={"Authorization": f"Bearer {toks['admin_a']}"}).status_code == 200
    assert client.get("/api/erp/exams/eligibility-rules", headers={"Authorization": f"Bearer {toks['admin_a']}"}).status_code == 403


def test_step10_exam_setup_scheduling_and_admit_cards():
    _app, client, _repo, _audit, ent, toks = _build_env()
    h_adm = {"Authorization": f"Bearer {toks['admin_a']}"}

    # 1. Create Exam & Schedules
    ex_resp = client.post(
        "/api/erp/exams",
        json={"academic_year_id": AY_PREV, "name": "Annual Examination 2025-26", "exam_type": "FINAL", "start_date": "2026-03-01", "end_date": "2026-03-15", "status": "SCHEDULED"},
        headers=h_adm,
    )
    assert ex_resp.status_code == 201
    exam = ex_resp.get_json()["data"]["exam"]
    exam_id = exam["exam_id"]
    assert exam["exam_code"] == "SCHA-EXM-0001"

    # Reject out-of-range schedule date and pass_marks > max_marks
    assert client.post(
        f"/api/erp/exams/{exam_id}/schedules",
        json={"class_id": CLS_5, "subject_id": SUB_MATH, "exam_date": "2026-03-20", "max_marks": "100", "pass_marks": "33"},
        headers=h_adm,
    ).status_code == 400
    assert client.post(
        f"/api/erp/exams/{exam_id}/schedules",
        json={"class_id": CLS_5, "subject_id": SUB_MATH, "exam_date": "2026-03-02", "max_marks": "50", "pass_marks": "60"},
        headers=h_adm,
    ).status_code == 400

    sc_m = client.post(
        f"/api/erp/exams/{exam_id}/schedules",
        json={"class_id": CLS_5, "subject_id": SUB_MATH, "exam_date": "2026-03-02", "start_time": "09:00", "end_time": "12:00", "room_no": "R-101", "max_marks": "100", "pass_marks": "33"},
        headers=h_adm,
    )
    assert sc_m.status_code == 201
    assert client.post(
        f"/api/erp/exams/{exam_id}/schedules",
        json={"class_id": CLS_5, "subject_id": SUB_MATH, "exam_date": "2026-03-03", "max_marks": "100", "pass_marks": "33"},
        headers=h_adm,
    ).status_code == 409

    # 2. Default fee gate DISABLED -> student with overdue dues still eligible & gets ADMIT_CARD
    elig = client.get(f"/api/erp/exams/{exam_id}/admit-cards/eligibility?student_id={STU_1}", headers=h_adm).get_json()["data"]
    assert elig["fee_gate_enforced"] is False
    assert elig["students"][0]["is_eligible"] is True
    assert elig["students"][0]["fee_eligibility_status"] == "NOT_ENFORCED_DEFAULT"

    iss1 = client.post(f"/api/erp/exams/{exam_id}/admit-cards/issue", json={"student_id": STU_1, "exam_center": "Main Block", "seat_no": "A-01"}, headers=h_adm)
    assert iss1.status_code == 201
    adm1 = iss1.get_json()["data"]["issued"][0]
    assert adm1["admit_card_no"] == "SCHA-ADM-000001"
    assert adm1["photo_file_id"] == PHOTO_1

    # Duplicate / reprint preserves SAME admit_card_no
    re_iss = client.post(f"/api/erp/exams/{exam_id}/admit-cards/issue", json={"student_id": STU_1}, headers=h_adm)
    assert re_iss.status_code == 200
    assert re_iss.get_json()["data"]["existing"][0]["admit_card_no"] == "SCHA-ADM-000001"
    assert re_iss.get_json()["data"]["issued_count"] == 0

    # Document-data (reprint) contains school branding, instructions, student photo ref & schedule
    doc = client.get(f"/api/erp/exams/{exam_id}/admit-cards/{adm1['admit_card_id']}/document-data?reprint=true", headers=h_adm).get_json()["data"]
    assert doc["document_metadata"]["presentation_mode"] == "REPRINT"
    assert doc["school"]["school_name"] == "Alpha Public School"
    assert doc["admit_card"]["admission_no"] == "ADM-2025-01"
    assert len(doc["schedule"]) == 1
    assert len(doc["instructions"]) >= 3

    # 3. Optional Fee Gate Enabled -> Rule blocks STU_1 on bulk/single unless overridden; STU_2 issues cleanly
    client.post(f"/api/erp/exams/{exam_id}/admit-cards/{adm1['admit_card_id']}/revoke", json={"reason": "Test fee gate transition"}, headers=h_adm)
    assert client.post("/api/erp/exams/eligibility-rules", json={"rule_code": "NO_DUE", "max_allowed_due_amount": "0.00"}, headers=h_adm).status_code == 201
    ent.school_states[SCH_A] = _make_access(fee_gate_on=True)
    bulk = client.post(f"/api/erp/exams/{exam_id}/admit-cards/issue", json={"class_id": CLS_5, "exam_center": "Hall B", "seat_no": "B"}, headers=h_adm)
    assert bulk.status_code == 201
    bd = bulk.get_json()["data"]
    assert bd["issued_count"] == 1
    assert bd["issued"][0]["student_id"] == STU_2
    assert bd["issued"][0]["admit_card_no"] == "SCHA-ADM-000002"
    assert len(bd["ineligible"]) == 1


def test_step10_marks_grading_teacher_scope_publication_and_report_cards():
    _app, client, repo, audit, _ent, toks = _build_env()
    h_adm = {"Authorization": f"Bearer {toks['admin_a']}"}
    h_tmath = {"Authorization": f"Bearer {toks['t_math']}"}
    h_tother = {"Authorization": f"Bearer {toks['t_other']}"}

    # Custom school grading rule
    assert client.put(
        "/api/erp/exams/grading-scales",
        json={"scale_name": "DEFAULT", "bands": [{"min_percent": "80", "max_percent": "100", "grade": "DIST"}, {"min_percent": "33", "max_percent": "79.99", "grade": "PASS"}, {"min_percent": "0", "max_percent": "32.99", "grade": "FAIL"}]},
        headers=h_adm,
    ).status_code == 200

    ex_id = client.post("/api/erp/exams", json={"academic_year_id": AY_PREV, "name": "Midterm", "start_date": "2025-09-01", "end_date": "2025-09-10", "status": "SCHEDULED"}, headers=h_adm).get_json()["data"]["exam"]["exam_id"]
    sch_m = client.post(f"/api/erp/exams/{ex_id}/schedules", json={"class_id": CLS_5, "subject_id": SUB_MATH, "exam_date": "2025-09-02", "max_marks": "100", "pass_marks": "33"}, headers=h_adm).get_json()["data"]["schedule"]["schedule_id"]
    sch_s = client.post(f"/api/erp/exams/{ex_id}/schedules", json={"class_id": CLS_5, "subject_id": SUB_SCI, "exam_date": "2025-09-04", "max_marks": "50", "pass_marks": "18"}, headers=h_adm).get_json()["data"]["schedule"]["schedule_id"]

    # Validation: marks > max_marks, numeric mark on absent, non-enrolled student rejected
    assert client.post(f"/api/erp/exams/{ex_id}/schedules/{sch_m}/marks", json={"entries": [{"student_id": STU_1, "marks_obtained": "105"}]}, headers=h_adm).status_code == 400
    assert client.post(f"/api/erp/exams/{ex_id}/schedules/{sch_m}/marks", json={"entries": [{"student_id": STU_1, "is_absent": True, "marks_obtained": "10"}]}, headers=h_adm).status_code == 400
    assert client.post(f"/api/erp/exams/{ex_id}/schedules/{sch_m}/marks", json={"entries": [{"student_id": STU_3_UNENROLLED, "marks_obtained": "40"}]}, headers=h_adm).status_code == 400

    # Assigned teacher (Math) saves Math marks, blocked on unassigned Science (403); unassigned teacher blocked (403)
    assert client.post(
        f"/api/erp/exams/{ex_id}/schedules/{sch_m}/marks",
        json={"entries": [{"student_id": STU_1, "marks_obtained": "85"}, {"student_id": STU_2, "is_absent": True}]},
        headers=h_tmath,
    ).status_code == 200
    assert client.post(
        f"/api/erp/exams/{ex_id}/schedules/{sch_s}/marks",
        json={"entries": [{"student_id": STU_1, "marks_obtained": "40"}]},
        headers=h_tmath,
    ).status_code == 403
    assert client.post(
        f"/api/erp/exams/{ex_id}/schedules/{sch_m}/marks",
        json={"entries": [{"student_id": STU_1, "marks_obtained": "80"}]},
        headers=h_tother,
    ).status_code == 403

    # Admin enters Science marks
    assert client.post(
        f"/api/erp/exams/{ex_id}/schedules/{sch_s}/marks",
        json={"entries": [{"student_id": STU_1, "marks_obtained": "45"}, {"student_id": STU_2, "marks_obtained": "35"}]},
        headers=h_adm,
    ).status_code == 200

    # Draft report card check (historical session preserved)
    draft_rc = client.get(f"/api/erp/exams/{ex_id}/report-cards/students/{STU_1}/document-data", headers=h_adm).get_json()["data"]
    assert draft_rc["document_metadata"]["is_published"] is False
    assert "DRAFT" in draft_rc["document_metadata"]["watermark_label"]
    assert draft_rc["report_card"]["student"]["academic_year_code"] == "2025-26"
    assert draft_rc["report_card"]["summary"]["total_obtained_marks"] == "130.00"
    assert draft_rc["report_card"]["summary"]["total_max_marks"] == "150.00"
    assert draft_rc["report_card"]["summary"]["percentage"] == "86.67"
    assert draft_rc["report_card"]["summary"]["overall_grade"] == "DIST"
    assert draft_rc["report_card"]["summary"]["result_status"] == "PASS"

    # Absent student STU_2 fails overall despite Science pass
    rc2 = client.get(f"/api/erp/exams/{ex_id}/report-cards/students/{STU_2}/document-data", headers=h_adm).get_json()["data"]
    assert rc2["report_card"]["summary"]["result_status"] == "FAIL"

    # Publish & lock -> TEACHER blocked (403); TEACHER_ADMIN correction requires reason & audits before/after
    pub = client.post(f"/api/erp/exams/{ex_id}/publish", json={"lock_marks": True}, headers=h_adm)
    assert pub.status_code == 200
    assert pub.get_json()["data"]["exam"]["status"] == "PUBLISHED"
    assert client.post(f"/api/erp/exams/{ex_id}/schedules/{sch_m}/marks", json={"entries": [{"student_id": STU_1, "marks_obtained": "90"}]}, headers=h_tmath).status_code == 403
    assert client.post(f"/api/erp/exams/{ex_id}/schedules/{sch_m}/marks", json={"entries": [{"student_id": STU_1, "marks_obtained": "90"}]}, headers=h_adm).status_code == 409

    corr = client.post(
        f"/api/erp/exams/{ex_id}/schedules/{sch_m}/marks",
        json={"entries": [{"student_id": STU_1, "marks_obtained": "92"}], "is_correction": True, "correction_reason": "Recount totaling error verified"},
        headers=h_adm,
    )
    assert corr.status_code == 200
    corr_audits = [e for e in audit.entries if e["action"] == "EXAM_MARKS_CORRECTED"]
    assert len(corr_audits) == 1
    assert corr_audits[0]["details"]["marks_before"] == "85.00"
    assert corr_audits[0]["details"]["marks_after"] == "92.00"

    # Bulk class-wise published report card reflects updated 137/150
    bulk_rc = client.get(f"/api/erp/exams/{ex_id}/report-cards/document-data?class_id={CLS_5}", headers=h_adm).get_json()["data"]
    assert bulk_rc["document_metadata"]["is_published"] is True
    assert bulk_rc["report_cards"][0]["summary"]["total_obtained_marks"] == "137.00"


def test_step10_rbac_cashier_cross_school_and_rollback():
    _app, client, repo, audit, _ent, toks = _build_env()
    h_adm = {"Authorization": f"Bearer {toks['admin_a']}"}
    ex_id = client.post("/api/erp/exams", json={"academic_year_id": AY_PREV, "name": "Unit Test 1", "start_date": "2025-07-01", "end_date": "2025-07-05"}, headers=h_adm).get_json()["data"]["exam"]["exam_id"]

    # Cashier denied 403; cross-school 404
    assert client.get("/api/erp/exams", headers={"Authorization": f"Bearer {toks['cashier']}"}).status_code == 403
    assert client.post(f"/api/erp/exams/{ex_id}/admit-cards/issue", json={"student_id": STU_1}, headers={"Authorization": f"Bearer {toks['cashier']}"}).status_code == 403
    assert client.get(f"/api/erp/exams/{ex_id}", headers={"Authorization": f"Bearer {toks['admin_b']}"}).status_code == 404

    # Rollback on audit failure leaves zero schedule persisted
    audit.fail_next = True
    r_fail = client.post(f"/api/erp/exams/{ex_id}/schedules", json={"class_id": CLS_5, "subject_id": SUB_MATH, "exam_date": "2025-07-02", "max_marks": "50", "pass_marks": "18"}, headers=h_adm)
    assert r_fail.status_code == 500
    assert len(repo.schedules) == 0


def test_step10_live_postgres_exams_admit_cards_and_marks_configured_online():
    """Deferred live PostgreSQL validation placeholder for Step 10 (Migration 008 + ADMIT_CARD IDs + fk_em_entered_by)."""
    assert os.environ.get("ERP_ONLINE_TESTS_ENABLED") == "1"
    assert re.match(r"^postgres", os.environ.get("ERP_DATABASE_URL", ""))
