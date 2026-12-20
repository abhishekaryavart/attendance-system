"""Step 14.4G.21A Backend Regression Tests: Class Progression Configuration & Promotion Guidance."""

from __future__ import annotations

import os
import sys
from contextlib import contextmanager
from datetime import date, datetime, timezone
from types import SimpleNamespace
from typing import Any

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
BACKEND_DIR = os.path.join(ROOT_DIR, "erp_backend")
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app import create_app
from app.auth.authentication_service import AuthenticatedERPIdentity
from app.repositories.class_repository import ClassRow
from app.services.class_service import ClassService
from app.services.student_promotion_service import StudentPromotionService

SCH_A = "11111111-1111-4111-8111-111111111111"
SCH_B = "22222222-2222-4222-8222-222222222222"
USR_ADM = "33333333-3333-4333-8333-333333333301"
USR_TCH = "33333333-3333-4333-8333-333333333302"
USR_CSH = "33333333-3333-4333-8333-333333333303"
AY_26 = "44444444-4444-4444-8444-444444444401"
AY_27 = "44444444-4444-4444-8444-444444444402"
CLS_1 = "55555555-5555-4555-8555-555555555501"
CLS_2 = "55555555-5555-4555-8555-555555555502"
CLS_INACT = "55555555-5555-4555-8555-555555555509"
CLS_B1 = "55555555-5555-4555-8555-555555555599"
STU_1 = "66666666-6666-4666-8666-666666666601"
ENR_1 = "77777777-7777-4777-8777-777777777701"
ENR_2 = "77777777-7777-4777-8777-777777777702"


class _Cur:
    def __init__(self, st: dict[str, Any]) -> None:
        self.st = st
        self._res: list[Any] = []

    def execute(self, sql: str, params=None) -> None:
        self._res = []

    def fetchall(self):
        return list(self._res)

    def fetchone(self):
        return self._res[0] if self._res else None


class _Conn:
    def __init__(self, st: dict[str, Any]) -> None:
        self.st = st

    @contextmanager
    def cursor(self):
        yield _Cur(self.st)


class _DB:
    def __init__(self, st: dict[str, Any]) -> None:
        self.st = st

    @contextmanager
    def connection(self):
        yield _Conn(self.st)

    @contextmanager
    def transaction(self):
        yield _Conn(self.st)


class _ClassRepo:
    def __init__(self, st: dict[str, Any]) -> None:
        self.st = st

    def lock_school_for_progression(self, cur, school_id: str) -> None:
        return None

    def get_by_id(self, cur, school_id: str, class_id: str) -> ClassRow | None:
        c = self.st["classes"].get(class_id)
        return c if (c and c.school_id == school_id) else None

    def list_all_for_school(self, cur, school_id: str) -> list[ClassRow]:
        return [c for c in self.st["classes"].values() if c.school_id == school_id]

    def update_progression(self, cur, *, school_id: str, class_id: str, next_class_id: str | None, is_terminal: bool) -> ClassRow:
        old = self.st["classes"][class_id]
        nxt = self.st["classes"].get(next_class_id) if next_class_id else None
        upd = ClassRow(
            id=old.id,
            school_id=old.school_id,
            class_code=old.class_code,
            name=old.name,
            numeric_order=old.numeric_order,
            is_active=old.is_active,
            next_class_id=next_class_id,
            next_class_code=nxt.class_code if nxt else None,
            next_class_name=nxt.name if nxt else None,
            is_terminal=is_terminal,
            created_at=old.created_at,
            updated_at=datetime.now(timezone.utc),
        )
        self.st["classes"][class_id] = upd
        return upd


class _EnrollmentRepo:
    def __init__(self, st: dict[str, Any]) -> None:
        self.st = st

    def authorize_rollover_context(self, cur) -> None:
        return None

    def get_by_id(self, cur, school_id: str, enrollment_id: str, for_update: bool = False):
        e = self.st["enrollments"].get(enrollment_id)
        return e if (e and e.school_id == school_id) else None

    def get_for_student_year(self, cur, *, school_id: str, student_id: str, academic_year_id: str):
        for e in self.st["enrollments"].values():
            if e.school_id == school_id and e.student_id == student_id and e.academic_year_id == academic_year_id:
                return e
        return None

    def set_rollover_outcome(self, cur, *, school_id: str, enrollment_id: str, enrollment_status: str, promotion_decision: str, promotion_remarks: str | None, actor_id: str, mark_promoted_timestamp: bool):
        old = self.st["enrollments"][enrollment_id]
        upd = SimpleNamespace(**{**old.__dict__, "enrollment_status": enrollment_status, "promotion_decision": promotion_decision, "promotion_remarks": promotion_remarks})
        self.st["enrollments"][enrollment_id] = upd
        return upd

    def create(self, cur, *, school_id: str, student_id: str, academic_year_id: str, class_id: str, section_id: str | None, roll_no: str | None, enrollment_status: str, promoted_from_enrollment_id: str | None):
        cls = self.st["classes"][class_id]
        ay = self.st["sessions"][academic_year_id]
        src = self.st["enrollments"][promoted_from_enrollment_id]
        new_row = SimpleNamespace(
            id=ENR_2, school_id=school_id, student_id=student_id, student_code=src.student_code,
            admission_no=src.admission_no, student_name=src.student_name, student_status="ACTIVE",
            academic_year_id=academic_year_id, academic_year_code=ay.year_code,
            academic_year_name=ay.name, academic_year_status=ay.status,
            academic_year_start_date=ay.start_date, class_id=class_id, class_code=cls.class_code,
            class_name=cls.name, section_id=section_id, section_name=None, roll_no=roll_no,
            enrollment_status=enrollment_status, enrolled_date=date(2027, 4, 1),
            promoted_from_enrollment_id=promoted_from_enrollment_id, promotion_decision=None,
            promotion_remarks=None, promoted_by=None, promoted_at=None, decision_updated_at=None,
            created_at=datetime.now(timezone.utc), updated_at=datetime.now(timezone.utc),
        )
        self.st["enrollments"][ENR_2] = new_row
        return new_row


def _build_env():
    now = datetime(2026, 4, 1, tzinfo=timezone.utc)
    st: dict[str, Any] = {
        "audits": [],
        "invoices": [{"id": "inv-hist-1", "student_id": STU_1, "academic_year_id": AY_26, "total_amount": "1500.00"}],
        "sessions": {
            AY_26: SimpleNamespace(id=AY_26, school_id=SCH_A, year_code="2026-27", name="2026-27", start_date=date(2026, 4, 1), end_date=date(2027, 3, 31), status="ACTIVE", is_current=True),
            AY_27: SimpleNamespace(id=AY_27, school_id=SCH_A, year_code="2027-28", name="2027-28", start_date=date(2027, 4, 1), end_date=date(2028, 3, 31), status="UPCOMING", is_current=False),
        },
        "classes": {
            CLS_1: ClassRow(id=CLS_1, school_id=SCH_A, class_code="CLASS1", name="Class 1", numeric_order=1, is_active=True, next_class_id=None, next_class_code=None, next_class_name=None, is_terminal=False, created_at=now, updated_at=now),
            CLS_2: ClassRow(id=CLS_2, school_id=SCH_A, class_code="CLASS2", name="Class 2", numeric_order=2, is_active=True, next_class_id=None, next_class_code=None, next_class_name=None, is_terminal=True, created_at=now, updated_at=now),
            CLS_INACT: ClassRow(id=CLS_INACT, school_id=SCH_A, class_code="CLSOLD", name="Inactive Class", numeric_order=9, is_active=False, next_class_id=None, next_class_code=None, next_class_name=None, is_terminal=False, created_at=now, updated_at=now),
            CLS_B1: ClassRow(id=CLS_B1, school_id=SCH_B, class_code="OTHER1", name="Other School Class", numeric_order=1, is_active=True, next_class_id=None, next_class_code=None, next_class_name=None, is_terminal=False, created_at=now, updated_at=now),
        },
        "enrollments": {
            ENR_1: SimpleNamespace(
                id=ENR_1, school_id=SCH_A, student_id=STU_1, student_code="ES5-1002-S-0001",
                admission_no="ADM-001", student_name="Aarav Sharma", student_status="ACTIVE",
                academic_year_id=AY_26, academic_year_code="2026-27", academic_year_name="2026-27",
                academic_year_status="ACTIVE", academic_year_start_date=date(2026, 4, 1),
                class_id=CLS_1, class_code="CLASS1", class_name="Class 1",
                section_id=None, section_name=None, roll_no="1",
                enrollment_status="ACTIVE", enrolled_date=date(2026, 4, 1),
                promoted_from_enrollment_id=None, promotion_decision=None, promotion_remarks=None,
                promoted_by=None, promoted_at=None, decision_updated_at=None,
                created_at=now, updated_at=now,
            ),
        },
    }
    db = _DB(st)
    audit_repo = SimpleNamespace(insert_erp_audit=lambda _c, **kw: st["audits"].append(kw))
    cls_repo = _ClassRepo(st)
    enr_repo = _EnrollmentRepo(st)
    class_svc = ClassService(db, repo=cls_repo, audit_repo=audit_repo)
    session_repo = SimpleNamespace(get_by_id=lambda _c, sid, aid: st["sessions"].get(aid) if sid == SCH_A else None)
    section_repo = SimpleNamespace(list_by_school=lambda _c, sid, limit=500, offset=0: [])
    student_repo = SimpleNamespace()
    promo_svc = StudentPromotionService(
        db,
        secret_key="test-promo-secret-key",
        enrollment_repo=enr_repo,
        session_repo=session_repo,
        class_repo=cls_repo,
        section_repo=section_repo,
        student_repo=student_repo,
        audit_repo=audit_repo,
    )

    app = create_app("testing")
    app.extensions["class_service"] = class_svc
    app.extensions["student_promotion_service"] = promo_svc
    app.extensions["entitlement_service"] = SimpleNamespace(assert_access=lambda **kw: None)
    ident_map = {
        USR_ADM: AuthenticatedERPIdentity(user_id=USR_ADM, school_id=SCH_A, school_code="ES5", identity_type="LEGACY_STAFF", role="TEACHER_ADMIN", user_code="ADM-1", full_name="Admin"),
        USR_TCH: AuthenticatedERPIdentity(user_id=USR_TCH, school_id=SCH_A, school_code="ES5", identity_type="LEGACY_STAFF", role="TEACHER", user_code="TCH-1", full_name="Teacher"),
        USR_CSH: AuthenticatedERPIdentity(user_id=USR_CSH, school_id=SCH_A, school_code="ES5", identity_type="ERP_CASHIER", role="CASHIER", user_code="CSH-1", full_name="Cashier", token_version=1),
    }
    app.extensions["auth_service"] = SimpleNamespace(verify_active_erp_identity=lambda claims: ident_map[claims.sub])
    tok_svc = app.extensions["token_service"]
    toks = {
        "admin": tok_svc.issue_access_token(user_id=USR_ADM, school_id=SCH_A, identity_type="LEGACY_STAFF", role="TEACHER_ADMIN")[0],
        "teacher": tok_svc.issue_access_token(user_id=USR_TCH, school_id=SCH_A, identity_type="LEGACY_STAFF", role="TEACHER")[0],
        "cashier": tok_svc.issue_access_token(user_id=USR_CSH, school_id=SCH_A, identity_type="ERP_CASHIER", role="CASHIER", token_version=1)[0],
    }
    return app, app.test_client(), st, toks


def test_step14_4g21a_missing_next_class_invalid_mappings_rbac_and_refresh():
    _app, c, st, toks = _build_env()
    h_adm = {"Authorization": f"Bearer {toks['admin']}"}
    h_tch = {"Authorization": f"Bearer {toks['teacher']}"}
    h_csh = {"Authorization": f"Bearer {toks['cashier']}"}

    # 1. Missing CLASS1 -> next_class error is user-friendly, never technical next_class_id text
    r_prev1 = c.post(
        "/api/erp/students/promotion/preview",
        headers=h_adm,
        json={"destination_academic_year_id": AY_27, "items": [{"source_enrollment_id": ENR_1, "decision": "PROMOTE"}]},
    )
    assert r_prev1.status_code == 200
    d1 = r_prev1.get_json()["data"]
    assert d1["all_valid"] is False
    assert d1["preview_token"] is None
    row1 = d1["items"][0]
    assert row1["valid"] is False
    assert row1["error_code"] == "MISSING_NEXT_CLASS"
    assert row1["errors"] == ["Please configure the next class for CLASS1 before promoting students."]
    assert "next_class_id" not in row1["errors"][0]

    # 2. Unauthorized roles cannot configure class progression or preview promotion
    assert c.patch(f"/api/erp/academics/classes/{CLS_1}/progression", headers=h_tch, json={"next_class_id": CLS_2}).status_code == 403
    assert c.patch(f"/api/erp/academics/classes/{CLS_1}/progression", headers=h_csh, json={"next_class_id": CLS_2}).status_code == 403
    assert c.post("/api/erp/students/promotion/preview", headers=h_tch, json={"destination_academic_year_id": AY_27, "items": []}).status_code == 403

    # 3. Invalid mappings rejected cleanly
    assert c.patch(f"/api/erp/academics/classes/{CLS_1}/progression", headers=h_adm, json={"next_class_id": CLS_1}).status_code == 409  # self-cycle
    assert c.patch(f"/api/erp/academics/classes/{CLS_1}/progression", headers=h_adm, json={"next_class_id": CLS_INACT}).status_code == 400  # inactive
    assert c.patch(f"/api/erp/academics/classes/{CLS_1}/progression", headers=h_adm, json={"next_class_id": CLS_B1}).status_code == 400  # cross-school
    assert c.patch(f"/api/erp/academics/classes/{CLS_2}/progression", headers=h_adm, json={"is_terminal": True, "next_class_id": CLS_1}).status_code == 400  # terminal+next

    # 4. Configure valid CLASS1 -> CLASS2 progression; must NOT auto-promote students!
    r_cfg = c.patch(
        f"/api/erp/academics/classes/{CLS_1}/progression",
        headers=h_adm,
        json={"is_terminal": False, "next_class_id": CLS_2},
    )
    assert r_cfg.status_code == 200
    assert r_cfg.get_json()["data"]["class"]["next_class_id"] == CLS_2
    assert len(st["enrollments"]) == 1  # No automatic promotion or next-session enrollment created

    # 5. Re-run promotion preview -> returns valid CLASS1 -> CLASS2 with target session & decision metadata
    r_prev2 = c.post(
        "/api/erp/students/promotion/preview",
        headers=h_adm,
        json={"destination_academic_year_id": AY_27, "items": [{"source_enrollment_id": ENR_1, "decision": "PROMOTE"}]},
    )
    assert r_prev2.status_code == 200
    d2 = r_prev2.get_json()["data"]
    assert d2["all_valid"] is True
    assert d2["preview_token"]
    row2 = d2["items"][0]
    assert row2["valid"] is True
    assert row2["error_code"] is None
    assert row2["source_class_code"] == "CLASS1"
    assert row2["destination_class_id"] == CLS_2
    assert row2["destination_class_code"] == "CLASS2"
    assert row2["destination_class_name"] == "Class 2"
    assert row2["destination_academic_year_code"] == "2027-28"
    assert row2["decision"] == "PROMOTE"

    # 6. Execute promotion -> preserves permanent student ID, historical enrollment & historical fees
    r_exec = c.post(
        "/api/erp/students/promotion/execute",
        headers=h_adm,
        json={
            "destination_academic_year_id": AY_27,
            "preview_token": d2["preview_token"],
            "items": [{"source_enrollment_id": ENR_1, "decision": "PROMOTE"}],
        },
    )
    assert r_exec.status_code == 200
    assert st["enrollments"][ENR_1].enrollment_status == "PROMOTED"
    assert st["enrollments"][ENR_2].student_id == STU_1
    assert st["enrollments"][ENR_2].student_code == "ES5-1002-S-0001"
    assert st["enrollments"][ENR_2].class_id == CLS_2
    assert st["invoices"][0]["academic_year_id"] == AY_26 and st["invoices"][0]["total_amount"] == "1500.00"
