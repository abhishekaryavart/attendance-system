"""Step 14.4G.21 Backend Regression Tests: Session Transition Guidance & Billing Prerequisites."""

from __future__ import annotations

import os
import sys
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
BACKEND_DIR = os.path.join(ROOT_DIR, "erp_backend")
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app import create_app
from app.auth.authentication_service import AuthenticatedERPIdentity
from app.services.academic_session_service import serialize_session
from app.services.invoice_service import InvoiceService

SCH_A = "11111111-1111-4111-8111-111111111111"
USR_ADM = "22222222-2222-4222-8222-222222222201"
USR_TCH = "22222222-2222-4222-8222-222222222202"
AY_26 = "33333333-3333-4333-8333-333333333301"
AY_27 = "33333333-3333-4333-8333-333333333302"
CLS_1 = "44444444-4444-4444-8444-444444444401"
CLS_2 = "44444444-4444-4444-8444-444444444402"
CLS_5 = "44444444-4444-4444-8444-444444444405"
BP_27 = "55555555-5555-4555-8555-555555555501"
FSET_27 = "66666666-6666-4666-8666-666666666601"


class _FakeCur:
    def __init__(self, state: dict) -> None:
        self.s = state
        self._res = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql: str, params=None) -> None:
        low = " ".join(sql.lower().split())
        params = params or ()
        ay_id = self.s["ay_id"]
        cls_id = self.s.get("cls_id")
        scenario = self.s["scenario"]

        # 1. Eligible active enrollment count / student_rows query
        if "from student_enrollments se" in low and "join students s" in low and "se_old" not in low:
            enr_map = self.s.get("active_counts", {})
            cnt = int(enr_map.get((ay_id, cls_id), 0))
            if "count(*)::int" in low:
                self._res = [(cnt,)]
            else:
                self._res = [
                    (f"77777777-7777-4777-8777-77777777770{i+1}", f"88888888-8888-4888-8888-88888888880{i+1}", cls_id or CLS_1, f"STU-00{i+1}", f"Student {i+1}", date(2027, 4, 1), None)
                    for i in range(cnt)
                ]
            return

        # 2. Promoted out of selected class into another class
        if "se_new.class_id <> %s" in low:
            cnt = 1 if (scenario == "PROMOTED_OTHER_CLASS" and cls_id == CLS_1) else 0
            self._res = [(cnt,)]
            return

        # 3. Prior unpromoted active enrollments
        if "as all_unpromoted" in low:
            if scenario == "PENDING_PROMOTION":
                feeder = 3 if cls_id == CLS_2 else 0
                same_cls = 3 if cls_id == CLS_1 else 0
                self._res = [(3, feeder, same_cls)]
            elif scenario == "PROMOTED_OTHER_CLASS":
                self._res = [(0, 0, 0)]
            else:
                self._res = [(0, 0, 0)]
            return

        # 4. Billing periods count
        if "from billing_periods" in low and "count(*)::int" in low:
            self._res = [(0 if scenario == "MISSING_PERIOD" else 1,)]
            return

        # 5. All-classes fee structure sets count
        if "from fee_structure_sets fs" in low and "count(distinct" in low:
            self._res = [(0 if scenario == "MISSING_STRUCTURE" else 1,)]
            return

        self._res = []

    def fetchone(self):
        return self._res[0] if self._res else None

    def fetchall(self):
        return list(self._res)


class _FakeConn:
    def __init__(self, state: dict) -> None:
        self.s = state

    def cursor(self):
        return _FakeCur(self.s)


class _FakeDB:
    def __init__(self, state: dict) -> None:
        self.s = state

    def connection(self):
        state = self.s

        class _Ctx:
            def __enter__(self):
                return _FakeConn(state)

            def __exit__(self, *args):
                return False

        return _Ctx()

    def transaction(self):
        return self.connection()


def _mk_svc(scenario: str, *, cls_id: str | None = CLS_1, ay_id: str = AY_27, active_counts=None):
    state = {
        "scenario": scenario,
        "cls_id": cls_id,
        "ay_id": ay_id,
        "active_counts": active_counts or {},
    }
    ay26 = SimpleNamespace(id=AY_26, year_code="2026-27", name="2026-27", status="ACTIVE", start_date=date(2026, 4, 1), end_date=date(2027, 3, 31), is_current=True)
    ay27 = SimpleNamespace(id=AY_27, year_code="2027-28", name="2027-28", status="UPCOMING", start_date=date(2027, 4, 1), end_date=date(2028, 3, 31), is_current=False)
    cls_map = {
        CLS_1: SimpleNamespace(id=CLS_1, class_code="CLS1", name="Class 1"),
        CLS_2: SimpleNamespace(id=CLS_2, class_code="CLS2", name="Class 2"),
        CLS_5: SimpleNamespace(id=CLS_5, class_code="CLS5", name="Class 5"),
    }
    bp_row = SimpleNamespace(
        id=BP_27,
        school_id=SCH_A,
        academic_year_id=AY_27,
        period_code="2027-04",
        name="April 2027",
        period_type="MONTHLY",
        start_date=date(2027, 4, 1),
        end_date=date(2027, 4, 30),
        due_date=date(2027, 4, 10),
        is_active=True,
    )
    pol_row = SimpleNamespace(
        mid_session_policy="FULL_PERIOD",
        allow_discount_stacking=False,
        discount_stacking_mode="HIGHEST_ONLY",
        rounding_mode="HALF_UP",
        allow_fine_compounding=False,
        max_total_discount_percent=Decimal("100.00"),
        default_grace_days=0,
        updated_at=datetime(2027, 4, 1, tzinfo=timezone.utc),
    )

    session_repo = SimpleNamespace(get_by_id=lambda _c, _s, aid: ay26 if aid == AY_26 else (ay27 if aid == AY_27 else None))
    class_repo = SimpleNamespace(get_by_id=lambda _c, _s, cid: cls_map.get(cid))
    period_repo = SimpleNamespace(
        get_by_id=lambda _c, _s, pid: None if scenario == "MISSING_PERIOD" else (bp_row if pid == BP_27 else None),
        get_by_code=lambda _c, _s, aid, code: None if scenario == "MISSING_PERIOD" else bp_row,
    )
    policy_repo = SimpleNamespace(get_by_school=lambda _c, _s: pol_row)
    struct_repo = SimpleNamespace(
        get_live_set_for_class_year=lambda _c, _s, _ay, _cid, as_of_date=None: None if scenario == "MISSING_STRUCTURE" else SimpleNamespace(id=FSET_27, updated_at=datetime(2027, 4, 1, tzinfo=timezone.utc)),
        list_lines_for_set=lambda _c, _s, _fsid: [] if scenario == "MISSING_STRUCTURE" else [SimpleNamespace(id="1", fee_head_id="2")],
    )
    id_gen = SimpleNamespace(next_id=lambda *a, **kw: None)
    return InvoiceService(
        _FakeDB(state),
        id_gen,
        policy_repo=policy_repo,
        period_repo=period_repo,
        structure_repo=struct_repo,
        session_repo=session_repo,
        class_repo=class_repo,
    )


def test_step14_4g21_prerequisite_diagnosis_all_5_conditions_and_normal_ready():
    # 1. Pending promotion -> feeder class CLS_2 expects unpromoted prior students
    svc_promo = _mk_svc("PENDING_PROMOTION", cls_id=CLS_2, active_counts={})
    r1 = svc_promo.check_billing_prerequisites(school_id=SCH_A, academic_year_id=AY_27, class_id=CLS_2)
    assert r1["status"] == "NO_STUDENTS_PENDING_PROMOTION"
    assert r1["message"] == "Please complete student promotion to the new academic session before generating fee bills."
    assert r1["action"] == "GO_TO_PROMOTION"
    assert r1["eligible_student_count"] == 0

    # 2. Students already promoted out of CLS_1 to CLS_2 -> billing CLS_1 guides Change Class
    svc_moved = _mk_svc("PROMOTED_OTHER_CLASS", cls_id=CLS_1, active_counts={(AY_27, CLS_1): 0, (AY_27, CLS_2): 3})
    r2 = svc_moved.check_billing_prerequisites(school_id=SCH_A, academic_year_id=AY_27, class_id=CLS_1)
    assert r2["status"] == "NO_STUDENTS_PROMOTED_OTHER_CLASS"
    assert r2["message"] == "No students are enrolled in the selected class. Please select the appropriate class."
    assert r2["action"] == "CHANGE_CLASS"

    # 3. Empty class CLS_5 with NO unpromoted students and NO moved-out students -> must NOT falsely say promotion pending
    svc_empty = _mk_svc("NO_ENROLLMENT", cls_id=CLS_5, active_counts={(AY_27, CLS_5): 0})
    r3 = svc_empty.check_billing_prerequisites(school_id=SCH_A, academic_year_id=AY_27, class_id=CLS_5)
    assert r3["status"] == "NO_STUDENTS_ENROLLED"
    assert r3["message"] == "Please enroll students in the selected academic session and class."
    assert r3["action"] == "GO_TO_ENROLLMENT"

    # 4. Students enrolled in CLS_2, fee structure missing
    svc_no_fs = _mk_svc("MISSING_STRUCTURE", cls_id=CLS_2, active_counts={(AY_27, CLS_2): 5})
    r4 = svc_no_fs.check_billing_prerequisites(school_id=SCH_A, academic_year_id=AY_27, class_id=CLS_2)
    assert r4["status"] == "MISSING_FEE_STRUCTURE"
    assert r4["message"] == "Please configure the fee structure for the selected class and academic session."
    assert r4["action"] == "CONFIGURE_FEE_STRUCTURE"
    assert r4["eligible_student_count"] == 5

    # 5. Missing billing period
    svc_no_bp = _mk_svc("MISSING_PERIOD", cls_id=CLS_2, active_counts={(AY_27, CLS_2): 5})
    r5 = svc_no_bp.check_billing_prerequisites(school_id=SCH_A, academic_year_id=AY_27, class_id=CLS_2)
    assert r5["status"] == "MISSING_BILLING_PERIOD"
    assert r5["message"] == "Please configure the billing period before generating bills."
    assert r5["action"] == "CONFIGURE_BILLING_PERIOD"

    # 6. Normal ready state
    svc_ok = _mk_svc("READY", cls_id=CLS_2, active_counts={(AY_27, CLS_2): 5})
    r6 = svc_ok.check_billing_prerequisites(school_id=SCH_A, academic_year_id=AY_27, class_id=CLS_2, billing_period_id=BP_27)
    assert r6["status"] == "READY"
    assert r6["action"] is None
    assert r6["eligible_student_count"] == 5


def test_step14_4g21_api_bulk_preview_guidance_rbac_and_session_summary():
    app = create_app("testing")
    svc = _mk_svc("PENDING_PROMOTION", cls_id=CLS_2, active_counts={})
    app.extensions["invoice_service"] = svc
    app.extensions["entitlement_service"] = SimpleNamespace(
        require_active_entitlement=lambda **kw: None,
        assert_access=lambda **kw: None,
    )

    ident_map: dict[str, AuthenticatedERPIdentity] = {
        USR_ADM: AuthenticatedERPIdentity(
            user_id=USR_ADM, school_id=SCH_A, school_code="SCHA", identity_type="LEGACY_STAFF",
            role="TEACHER_ADMIN", user_code="ADM-1", full_name="Admin One",
        ),
        USR_TCH: AuthenticatedERPIdentity(
            user_id=USR_TCH, school_id=SCH_A, school_code="SCHA", identity_type="LEGACY_STAFF",
            role="TEACHER", user_code="TCH-1", full_name="Teacher One",
        ),
    }
    app.extensions["auth_service"] = SimpleNamespace(
        verify_active_erp_identity=lambda claims: ident_map[claims.sub]
    )

    tok_svc = app.extensions["token_service"]
    adm_tok, _ = tok_svc.issue_access_token(
        user_id=USR_ADM, school_id=SCH_A, identity_type="LEGACY_STAFF", role="TEACHER_ADMIN",
    )
    tch_tok, _ = tok_svc.issue_access_token(
        user_id=USR_TCH, school_id=SCH_A, identity_type="LEGACY_STAFF", role="TEACHER",
    )

    client = app.test_client()
    assert client.get(f"/api/erp/billing/prerequisites?academic_year_id={AY_27}", headers={"Authorization": f"Bearer {tch_tok}"}).status_code == 403

    r_ok = client.get(f"/api/erp/billing/prerequisites?academic_year_id={AY_27}&class_id={CLS_2}", headers={"Authorization": f"Bearer {adm_tok}"})
    assert r_ok.status_code == 200
    assert r_ok.get_json()["data"]["status"] == "NO_STUDENTS_PENDING_PROMOTION"

    # Bulk preview returns actionable guidance instead of generic message
    bp_resp = client.post(
        "/api/erp/billing/invoices/bulk-preview",
        headers={"Authorization": f"Bearer {adm_tok}"},
        json={
            "academic_year_id": AY_27,
            "class_id": CLS_2,
            "billing_period_id": BP_27,
            "issue_date": "2027-04-01",
            "due_date": "2027-04-10",
        },
    )
    assert bp_resp.status_code == 400
    err = bp_resp.get_json()["error"]
    assert err["code"] == "NO_STUDENTS_PENDING_PROMOTION"
    assert err["message"] == "Please complete student promotion to the new academic session before generating fee bills."

    # serialize_session forwards promotion readiness summary cleanly
    row = SimpleNamespace(
        id=AY_26, school_id=SCH_A, year_code="2026-27", name="Academic Year 2026-27",
        start_date=date(2026, 4, 1), end_date=date(2027, 3, 31),
        is_current=True, status="ACTIVE", created_at=None, updated_at=None,
    )
    ser = serialize_session(
        row,
        {
            "enrollments_count": 10,
            "pending_promotion_count": 4,
            "undecided_promotion_count": 3,
            "held_promotion_count": 1,
            "decided_promotion_count": 6,
        },
    )
    assert ser["dependency_summary"]["pending_promotion_count"] == 4
    assert ser["dependency_summary"]["undecided_promotion_count"] == 3
    assert ser["dependency_summary"]["held_promotion_count"] == 1
    assert ser["dependency_summary"]["decided_promotion_count"] == 6
