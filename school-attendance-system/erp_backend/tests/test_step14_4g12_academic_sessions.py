"""Step 14.4G.12 backend regression tests: Academic Session Management lifecycle, conflicts, dependencies & RBAC."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timezone
from typing import Any

from app import create_app
from app.auth.authentication_service import AuthenticatedERPIdentity
from app.repositories.academic_session_repository import AcademicSessionRow
from app.services.academic_session_service import AcademicSessionService

SCH_A = "11111111-1111-4111-8111-111111111111"
SCH_B = "22222222-2222-4222-8222-222222222222"
ADMIN_A = "33333333-3333-4333-8333-333333333331"
TEACHER_A = "33333333-3333-4333-8333-333333333332"
CASHIER_A = "33333333-3333-4333-8333-333333333333"
AY_26 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1"


class _FakeTxDB:
    @contextmanager
    def transaction(self):
        class _Cur:
            def execute(self, sql, params=None):
                return None

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return None

        class _Conn:
            def cursor(self):
                return _Cur()

        yield _Conn()

    @contextmanager
    def connection(self):
        with self.transaction() as conn:
            yield conn


class _MemSessionRepo:
    def __init__(self) -> None:
        self._seq = 10
        now = datetime(2026, 4, 1, 9, 0, tzinfo=timezone.utc)
        self.rows: dict[tuple[str, str], AcademicSessionRow] = {
            (SCH_A, AY_26): AcademicSessionRow(
                id=AY_26,
                school_id=SCH_A,
                year_code="2026-27",
                name="Academic Year 2026-27",
                start_date=date(2026, 4, 1),
                end_date=date(2027, 3, 31),
                is_current=True,
                status="ACTIVE",
                created_at=now,
                updated_at=now,
            ),
        }
        self.deps_by_session: dict[str, dict[str, Any]] = {}

    def lock_school_for_session_change(self, cur, school_id: str) -> None:
        return None

    def get_by_id(self, cur, school_id: str, session_id: str):
        return self.rows.get((school_id, session_id))

    def get_current(self, cur, school_id: str):
        for (sid, _), r in self.rows.items():
            if sid == school_id and r.is_current:
                return r
        return None

    def get_active(self, cur, school_id: str):
        for (sid, _), r in self.rows.items():
            if sid == school_id and (r.status == "ACTIVE" or r.is_current):
                return r
        return None

    def find_overlapping(
        self,
        cur,
        *,
        school_id: str,
        start_date: date,
        end_date: date,
        exclude_session_id: str | None = None,
    ):
        hits = []
        for (sid, row_id), r in self.rows.items():
            if sid != school_id:
                continue
            if exclude_session_id and row_id == exclude_session_id:
                continue
            if r.start_date <= end_date and r.end_date >= start_date:
                hits.append(r)
        return sorted(hits, key=lambda r: r.start_date)

    def get_dependency_summary(self, cur, *, school_id: str, session_id: str) -> dict[str, Any]:
        base = {
            "billing_periods_count": 0,
            "min_period_start": None,
            "max_period_end": None,
            "enrollments_count": 0,
            "min_enrolled_date": None,
            "max_enrolled_date": None,
            "invoices_count": 0,
            "min_invoice_issue_date": None,
            "max_invoice_issue_date": None,
            "structure_sets_count": 0,
            "min_structure_from": None,
            "max_structure_to": None,
            "attendance_count": 0,
            "min_attendance_date": None,
            "max_attendance_date": None,
        }
        base.update(self.deps_by_session.get(session_id, {}))
        return base

    def list_by_school(self, cur, school_id: str, *, status: str | None = None, limit: int = 50, offset: int = 0):
        out = [r for (sid, _), r in self.rows.items() if sid == school_id]
        if status:
            out = [r for r in out if r.status == status]
        out.sort(key=lambda r: r.start_date, reverse=True)
        return out[offset : offset + limit]

    def create(self, cur, *, school_id: str, year_code: str, name: str, start_date: date, end_date: date, status: str = "UPCOMING", is_current: bool = False):
        for (sid, _), r in self.rows.items():
            if sid == school_id and (r.year_code == year_code or r.name == name):
                raise ValueError("duplicate key value violates unique constraint")
        self._seq += 1
        rid = f"aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaa{self._seq:04d}"
        now = datetime(2026, 4, 2, 9, 0, tzinfo=timezone.utc)
        row = AcademicSessionRow(
            id=rid,
            school_id=school_id,
            year_code=year_code,
            name=name,
            start_date=start_date,
            end_date=end_date,
            is_current=is_current,
            status=status,
            created_at=now,
            updated_at=now,
        )
        self.rows[(school_id, rid)] = row
        return row

    def update_fields(self, cur, *, school_id: str, session_id: str, year_code: str, name: str, start_date: date, end_date: date):
        ex = self.rows.get((school_id, session_id))
        if not ex:
            return None
        upd = AcademicSessionRow(
            id=ex.id,
            school_id=ex.school_id,
            year_code=year_code,
            name=name,
            start_date=start_date,
            end_date=end_date,
            is_current=ex.is_current,
            status=ex.status,
            created_at=ex.created_at,
            updated_at=datetime(2026, 4, 5, 9, 0, tzinfo=timezone.utc),
        )
        self.rows[(school_id, session_id)] = upd
        return upd

    def activate(self, cur, *, school_id: str, session_id: str):
        ex = self.rows.get((school_id, session_id))
        if not ex:
            return None
        upd = AcademicSessionRow(
            id=ex.id,
            school_id=ex.school_id,
            year_code=ex.year_code,
            name=ex.name,
            start_date=ex.start_date,
            end_date=ex.end_date,
            is_current=True,
            status="ACTIVE",
            created_at=ex.created_at,
            updated_at=datetime(2026, 4, 5, 10, 0, tzinfo=timezone.utc),
        )
        self.rows[(school_id, session_id)] = upd
        return upd

    def close(self, cur, *, school_id: str, session_id: str):
        ex = self.rows.get((school_id, session_id))
        if not ex:
            return None
        upd = AcademicSessionRow(
            id=ex.id,
            school_id=ex.school_id,
            year_code=ex.year_code,
            name=ex.name,
            start_date=ex.start_date,
            end_date=ex.end_date,
            is_current=False,
            status="CLOSED",
            created_at=ex.created_at,
            updated_at=datetime(2027, 3, 31, 18, 0, tzinfo=timezone.utc),
        )
        self.rows[(school_id, session_id)] = upd
        return upd


class _MemAuditRepo:
    def insert_erp_audit(self, cur, **kwargs):
        return None


class _MemCtaRepo:
    def list_active_map_for_year(self, cur, *, school_id: str, academic_year_id: str) -> dict[str, str]:
        return {}


class _AllowEntitlement:
    def assert_access(self, **kwargs):
        return None


def _build_session_app():
    app = create_app("testing")
    repo = _MemSessionRepo()
    svc = AcademicSessionService(db=_FakeTxDB(), repo=repo, audit_repo=_MemAuditRepo(), cta_repo=_MemCtaRepo())
    identities = {
        "ADMIN_A": AuthenticatedERPIdentity(ADMIN_A, SCH_A, "ES5-1002", "LEGACY_STAFF", "TEACHER_ADMIN", "ADM-1", "School Admin", "STANDARD"),
        "TEACHER_A": AuthenticatedERPIdentity(TEACHER_A, SCH_A, "ES5-1002", "LEGACY_STAFF", "TEACHER", "TCH-1", "Teacher", "STANDARD"),
        "CASHIER_A": AuthenticatedERPIdentity(CASHIER_A, SCH_A, "ES5-1002", "LEGACY_STAFF", "CASHIER", "CSH-1", "Cashier", "STANDARD"),
        "ADMIN_B": AuthenticatedERPIdentity("44444444-4444-4444-8444-444444444441", SCH_B, "SCH-B", "LEGACY_STAFF", "TEACHER_ADMIN", "ADM-B", "Other Admin", "STANDARD"),
    }
    by_user = {ident.user_id: ident for ident in identities.values()}
    tokens = {}
    for k, ident in identities.items():
        tok, _ = app.extensions["token_service"].issue_access_token(
            user_id=ident.user_id,
            school_id=ident.school_id,
            identity_type=ident.identity_type,
            role=ident.role,
            token_version=ident.token_version,
            session_channel="STANDARD",
        )
        tokens[k] = {"Authorization": f"Bearer {tok}"}

    class _Auth:
        def verify_active_erp_identity(self, claims):
            return by_user[claims.sub]

    app.extensions["auth_service"] = _Auth()
    app.extensions["entitlement_service"] = _AllowEntitlement()
    app.extensions["academic_session_service"] = svc
    return app, repo, tokens


def test_academic_session_presets_overlap_conflict_and_single_active_lifecycle():
    app, repo, tokens = _build_session_app()
    c = app.test_client()
    hdr = tokens["ADMIN_A"]

    # 1. Overlapping date range with existing 2026-27 (2026-04-01..2027-03-31) -> 409 SESSION_DATE_RANGE_CONFLICT
    r_ov = c.post(
        "/api/erp/academics/sessions",
        headers=hdr,
        json={"year_code": "2027-CUSTOM", "name": "Overlap Test", "start_date": "2027-01-01", "end_date": "2027-12-31"},
    )
    assert r_ov.status_code == 409
    assert r_ov.get_json()["error"]["code"] == "SESSION_DATE_RANGE_CONFLICT"

    # 2. Cannot create a second ACTIVE session while 2026-27 is still ACTIVE -> 409 ACTIVE_SESSION_ALREADY_EXISTS
    r_sec_act = c.post(
        "/api/erp/academics/sessions",
        headers=hdr,
        json={"year_code": "2027-28", "name": "Academic Year 2027-28", "start_date": "2027-04-01", "end_date": "2028-03-31", "status": "ACTIVE"},
    )
    assert r_sec_act.status_code == 409
    assert r_sec_act.get_json()["error"]["code"] == "ACTIVE_SESSION_ALREADY_EXISTS"
    assert repo.rows[(SCH_A, AY_26)].status == "ACTIVE"  # existing active not auto-closed

    # 3. Create upcoming April-March session & custom Jan-Dec future session
    r_up = c.post(
        "/api/erp/academics/sessions",
        headers=hdr,
        json={"year_code": "2027-28", "name": "Academic Year 2027-28", "start_date": "2027-04-01", "end_date": "2028-03-31", "status": "UPCOMING"},
    )
    assert r_up.status_code == 201
    s27 = r_up.get_json()["data"]["session"]
    assert s27["status"] == "UPCOMING"
    assert s27["duration_days"] == 366  # 2028 is leap year

    r_jan_dec = c.post(
        "/api/erp/academics/sessions",
        headers=hdr,
        json={"year_code": "2029", "name": "Jan-Dec 2029", "start_date": "2029-01-01", "end_date": "2029-12-31"},
    )
    assert r_jan_dec.status_code == 201
    s29 = r_jan_dec.get_json()["data"]["session"]
    assert s29["duration_days"] == 365

    # 4. Activating UPCOMING while 2026-27 is ACTIVE fails 409 without auto-closing 2026-27
    r_act_fail = c.post(f"/api/erp/academics/sessions/{s27['id']}/activate", headers=hdr)
    assert r_act_fail.status_code == 409
    assert r_act_fail.get_json()["error"]["code"] == "ACTIVE_SESSION_ALREADY_EXISTS"

    # 5. UPCOMING edit can change year_code and non-conflicting dates
    r_edit_up = c.patch(
        f"/api/erp/academics/sessions/{s27['id']}",
        headers=hdr,
        json={"year_code": "2027-28-REV", "name": "Session 2027-28 Revised", "start_date": "2027-04-05", "end_date": "2028-03-25"},
    )
    assert r_edit_up.status_code == 200
    assert r_edit_up.get_json()["data"]["session"]["year_code"] == "2027-28-REV"

    # 6. Explicit Close of 2026-27 -> CLOSED, then Activate 2027-28 -> ACTIVE
    r_close_26 = c.post(f"/api/erp/academics/sessions/{AY_26}/close", headers=hdr)
    assert r_close_26.status_code == 200
    assert r_close_26.get_json()["data"]["session"]["status"] == "CLOSED"

    # CLOSED session is immutable (409 on edit)
    r_edit_closed = c.patch(f"/api/erp/academics/sessions/{AY_26}", headers=hdr, json={"name": "Cannot Edit"})
    assert r_edit_closed.status_code == 409

    r_act_27 = c.post(f"/api/erp/academics/sessions/{s27['id']}/activate", headers=hdr)
    assert r_act_27.status_code == 200
    assert r_act_27.get_json()["data"]["session"]["status"] == "ACTIVE"

    # 7. ACTIVE session restricts year_code edits (409 ACTIVE_SESSION_CODE_LOCKED)
    r_lock_code = c.patch(f"/api/erp/academics/sessions/{s27['id']}", headers=hdr, json={"year_code": "2027-CHANGED"})
    assert r_lock_code.status_code == 409
    assert r_lock_code.get_json()["error"]["code"] == "ACTIVE_SESSION_CODE_LOCKED"

    # But non-conflicting name change succeeds on ACTIVE session
    r_name_ok = c.patch(f"/api/erp/academics/sessions/{s27['id']}", headers=hdr, json={"name": "Active 2027-28 Updated"})
    assert r_name_ok.status_code == 200
    assert r_name_ok.get_json()["data"]["session"]["name"] == "Active 2027-28 Updated"


def test_academic_session_dependency_guards_summary_rbac_and_isolation():
    app, repo, tokens = _build_session_app()
    c = app.test_client()
    hdr_admin = tokens["ADMIN_A"]

    # Attach historical dependencies to active AY_26 (2026-04-01 .. 2027-03-31)
    repo.deps_by_session[AY_26] = {
        "billing_periods_count": 2,
        "min_period_start": date(2026, 4, 1),
        "max_period_end": date(2026, 12, 31),
        "invoices_count": 1,
        "min_invoice_issue_date": date(2026, 4, 15),
        "max_invoice_issue_date": date(2026, 12, 10),
        "enrollments_count": 5,
        "min_enrolled_date": date(2026, 4, 2),
        "max_enrolled_date": date(2026, 5, 1),
        "structure_sets_count": 1,
        "min_structure_from": date(2026, 4, 1),
        "max_structure_to": date(2027, 3, 31),
        "attendance_count": 12,
        "min_attendance_date": date(2026, 4, 3),
        "max_attendance_date": date(2026, 12, 15),
    }

    # 1. Detail with include_summary=true returns counts & duration
    r_det = c.get(f"/api/erp/academics/sessions/{AY_26}?include_summary=true", headers=hdr_admin)
    assert r_det.status_code == 200
    det = r_det.get_json()["data"]["session"]
    assert det["duration_days"] == 365
    assert det["dependency_summary"]["billing_periods_count"] == 2
    assert det["dependency_summary"]["invoices_count"] == 1
    assert det["dependency_summary"]["enrollments_count"] == 5

    # 2. Shrinking start_date inside existing billing_periods -> 409 SESSION_DATES_INVALIDATE_BILLING_PERIODS
    r_shrink = c.patch(
        f"/api/erp/academics/sessions/{AY_26}",
        headers=hdr_admin,
        json={"start_date": "2026-06-01"},
    )
    assert r_shrink.status_code == 409
    assert r_shrink.get_json()["error"]["code"] == "SESSION_DATES_INVALIDATE_BILLING_PERIODS"

    # Clear billing periods, verify invoices & enrollments & structures & attendance each guard cleanly
    repo.deps_by_session[AY_26]["billing_periods_count"] = 0
    assert c.patch(f"/api/erp/academics/sessions/{AY_26}", headers=hdr_admin, json={"start_date": "2026-06-01"}).get_json()["error"]["code"] == "SESSION_DATES_INVALIDATE_INVOICES"
    repo.deps_by_session[AY_26]["invoices_count"] = 0
    assert c.patch(f"/api/erp/academics/sessions/{AY_26}", headers=hdr_admin, json={"start_date": "2026-06-01"}).get_json()["error"]["code"] == "SESSION_DATES_INVALIDATE_ENROLLMENTS"
    repo.deps_by_session[AY_26]["enrollments_count"] = 0
    assert c.patch(f"/api/erp/academics/sessions/{AY_26}", headers=hdr_admin, json={"start_date": "2026-06-01"}).get_json()["error"]["code"] == "SESSION_DATES_INVALIDATE_STRUCTURES"
    repo.deps_by_session[AY_26]["structure_sets_count"] = 0
    assert c.patch(f"/api/erp/academics/sessions/{AY_26}", headers=hdr_admin, json={"start_date": "2026-06-01"}).get_json()["error"]["code"] == "SESSION_DATES_INVALIDATE_ATTENDANCE"

    # Expanding range outward (earlier start_date) when no overlap succeeds cleanly
    r_expand = c.patch(f"/api/erp/academics/sessions/{AY_26}", headers=hdr_admin, json={"start_date": "2026-03-15"})
    assert r_expand.status_code == 200
    assert r_expand.get_json()["data"]["session"]["start_date"] == "2026-03-15"

    # 3. RBAC: TEACHER and CASHIER can read list, but cannot create/edit/activate/close (403)
    for role_key in ("TEACHER_A", "CASHIER_A"):
        h = tokens[role_key]
        assert c.get("/api/erp/academics/sessions", headers=h).status_code == 200
        assert c.post("/api/erp/academics/sessions", headers=h, json={"year_code": "2030", "name": "X", "start_date": "2030-01-01", "end_date": "2030-12-31"}).status_code == 403
        assert c.patch(f"/api/erp/academics/sessions/{AY_26}", headers=h, json={"name": "Nope"}).status_code == 403
        assert c.post(f"/api/erp/academics/sessions/{AY_26}/close", headers=h).status_code == 403

    # 4. Cross-school isolation: School B admin gets 404 on School A session
    assert c.get(f"/api/erp/academics/sessions/{AY_26}", headers=tokens["ADMIN_B"]).status_code == 404
    assert c.patch(f"/api/erp/academics/sessions/{AY_26}", headers=tokens["ADMIN_B"], json={"name": "Hack"}).status_code == 404
    assert c.post(f"/api/erp/academics/sessions/{AY_26}/close", headers=tokens["ADMIN_B"]).status_code == 404
