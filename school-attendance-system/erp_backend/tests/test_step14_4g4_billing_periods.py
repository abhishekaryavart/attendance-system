"""Step 14.4G.4 backend regression tests: Billing Period API, ISO date validation, bounds & duplicates."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timezone
from typing import Any

from app import create_app
from app.auth.authentication_service import AuthenticatedERPIdentity
from app.repositories.academic_session_repository import AcademicSessionRow
from app.repositories.fee_config_repository import BillingPeriodRow
from app.services.fee_configuration_service import FeeConfigurationService

SCH_A = "11111111-1111-4111-8111-111111111111"
SCH_B = "22222222-2222-4222-8222-222222222222"
ADMIN_A = "33333333-3333-4333-8333-333333333331"
AY_ACTIVE = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1"
AY_CLOSED = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2"


class _FakeTxDB:
    @contextmanager
    def transaction(self):
        class _Cur:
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
        self.rows = {
            (SCH_A, AY_ACTIVE): AcademicSessionRow(
                id=AY_ACTIVE,
                school_id=SCH_A,
                year_code="2026-27",
                name="2026-27",
                start_date=date(2026, 4, 1),
                end_date=date(2027, 3, 31),
                is_current=True,
                status="ACTIVE",
                created_at=None,
                updated_at=None,
            ),
            (SCH_A, AY_CLOSED): AcademicSessionRow(
                id=AY_CLOSED,
                school_id=SCH_A,
                year_code="2025-26",
                name="2025-26",
                start_date=date(2025, 4, 1),
                end_date=date(2026, 3, 31),
                is_current=False,
                status="CLOSED",
                created_at=None,
                updated_at=None,
            ),
        }

    def get_by_id(self, cur, school_id: str, ay_id: str):
        return self.rows.get((school_id, ay_id))


class _MemPeriodRepo:
    def __init__(self) -> None:
        self.items: list[BillingPeriodRow] = []

    def create(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str,
        period_code: str,
        name: str,
        period_type: str,
        start_date: date,
        end_date: date,
        due_date: date,
        is_active: bool,
        created_by: str,
    ) -> BillingPeriodRow:
        row = BillingPeriodRow(
            id=f"bp-{len(self.items) + 1}",
            school_id=school_id,
            academic_year_id=academic_year_id,
            academic_year_code="2026-27",
            period_code=period_code,
            name=name,
            period_type=period_type,
            start_date=start_date,
            end_date=end_date,
            due_date=due_date,
            is_active=is_active,
            created_by=created_by,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        self.items.append(row)
        return row

    def get_by_code(self, cur, school_id: str, academic_year_id: str, period_code: str):
        for r in self.items:
            if r.school_id == school_id and r.academic_year_id == academic_year_id and r.period_code.upper() == period_code.upper():
                return r
        return None

    def list_by_school(self, cur, school_id: str, *, academic_year_id=None, period_type=None, is_active=None, limit=50, offset=0):
        out = [r for r in self.items if r.school_id == school_id]
        if academic_year_id:
            out = [r for r in out if r.academic_year_id == academic_year_id]
        if period_type:
            out = [r for r in out if r.period_type == period_type]
        if is_active is not None:
            out = [r for r in out if r.is_active == is_active]
        return out[offset : offset + limit]


class _MemAuditRepo:
    def insert_erp_audit(self, cur, **kwargs):
        return None


class _AllowEntitlement:
    def assert_access(self, **kwargs):
        return None


def _build_billing_test_app():
    app = create_app("testing")
    fake_db = _FakeTxDB()
    svc = FeeConfigurationService(
        db=fake_db,
        session_repo=_MemSessionRepo(),
        period_repo=_MemPeriodRepo(),
        audit_repo=_MemAuditRepo(),
    )
    ident = AuthenticatedERPIdentity(
        user_id=ADMIN_A,
        school_id=SCH_A,
        school_code="ES5-1002",
        identity_type="LEGACY_STAFF",
        role="TEACHER_ADMIN",
        user_code="ADM-1",
        full_name="School Admin",
        session_channel="STANDARD",
    )
    tok, _ = app.extensions["token_service"].issue_access_token(
        user_id=ident.user_id,
        school_id=ident.school_id,
        identity_type=ident.identity_type,
        role=ident.role,
        token_version=ident.token_version,
        session_channel="STANDARD",
    )

    class _Auth:
        def verify_active_erp_identity(self, claims):
            return ident

    app.extensions["auth_service"] = _Auth()
    app.extensions["entitlement_service"] = _AllowEntitlement()
    app.extensions["fee_configuration_service"] = svc
    return app, tok


def test_billing_period_creation_month_year_contract_validation_and_duplicates():
    app, tok = _build_billing_test_app()
    c = app.test_client()
    hdrs = {"Authorization": f"Bearer {tok}"}

    # 1. Missing start_date reproduces exact contract error safely as 400
    r_missing = c.post(
        "/api/erp/billing/billing-periods",
        headers=hdrs,
        json={
            "academic_year_id": AY_ACTIVE,
            "period_code": "2026-12",
            "name": "December 2026",
            "period_type": "MONTHLY",
            "due_date": "2026-12-10",
        },
    )
    assert r_missing.status_code == 400
    assert "Field 'start_date' must be an ISO YYYY-MM-DD date string." in r_missing.get_json()["error"]["message"]

    # 2. Out-of-session bounds (2026-02 outside 2026-27 April-March session) -> 400 DATES_OUT_OF_SESSION
    r_oob = c.post(
        "/api/erp/billing/billing-periods",
        headers=hdrs,
        json={
            "academic_year_id": AY_ACTIVE,
            "period_code": "2026-02",
            "name": "February 2026",
            "period_type": "MONTHLY",
            "start_date": "2026-02-01",
            "end_date": "2026-02-28",
            "due_date": "2026-02-10",
        },
    )
    assert r_oob.status_code == 400
    assert r_oob.get_json()["error"]["code"] == "DATES_OUT_OF_SESSION"

    # 3. Valid December 2026 period -> 201 and listed cleanly
    r_ok = c.post(
        "/api/erp/billing/billing-periods",
        headers=hdrs,
        json={
            "academic_year_id": AY_ACTIVE,
            "period_code": "2026-12",
            "name": "December 2026",
            "period_type": "MONTHLY",
            "start_date": "2026-12-01",
            "end_date": "2026-12-31",
            "due_date": "2026-12-10",
        },
    )
    assert r_ok.status_code == 201
    bp = r_ok.get_json()["data"]["billing_period"]
    assert bp["period_code"] == "2026-12"
    assert bp["start_date"] == "2026-12-01"
    assert bp["end_date"] == "2026-12-31"
    assert bp["due_date"] == "2026-12-10"

    # 4. Duplicate code -> 409 DUPLICATE_BILLING_PERIOD
    r_dup = c.post(
        "/api/erp/billing/billing-periods",
        headers=hdrs,
        json={
            "academic_year_id": AY_ACTIVE,
            "period_code": "2026-12",
            "name": "December 2026 Dup",
            "period_type": "MONTHLY",
            "start_date": "2026-12-01",
            "end_date": "2026-12-31",
            "due_date": "2026-12-10",
        },
    )
    assert r_dup.status_code == 409
    assert r_dup.get_json()["error"]["code"] == "DUPLICATE_BILLING_PERIOD"

    # 5. Overlapping active MONTHLY window with different code -> 409 BILLING_PERIOD_OVERLAP
    r_ov = c.post(
        "/api/erp/billing/billing-periods",
        headers=hdrs,
        json={
            "academic_year_id": AY_ACTIVE,
            "period_code": "DEC-2026-ALT",
            "name": "Dec Alt",
            "period_type": "MONTHLY",
            "start_date": "2026-12-15",
            "end_date": "2026-12-31",
            "due_date": "2026-12-20",
        },
    )
    assert r_ov.status_code == 409
    assert r_ov.get_json()["error"]["code"] == "BILLING_PERIOD_OVERLAP"

    # 6. Coexisting ANNUAL period in same session -> 201
    r_ann = c.post(
        "/api/erp/billing/billing-periods",
        headers=hdrs,
        json={
            "academic_year_id": AY_ACTIVE,
            "period_code": "ANNUAL-2026",
            "name": "Annual 2026-27",
            "period_type": "ANNUAL",
            "start_date": "2026-04-01",
            "end_date": "2027-03-31",
            "due_date": "2026-04-10",
        },
    )
    assert r_ann.status_code == 201

    # 7. Closed session rejected -> 409 SESSION_CLOSED
    r_closed = c.post(
        "/api/erp/billing/billing-periods",
        headers=hdrs,
        json={
            "academic_year_id": AY_CLOSED,
            "period_code": "2025-12",
            "name": "December 2025",
            "period_type": "MONTHLY",
            "start_date": "2025-12-01",
            "end_date": "2025-12-31",
            "due_date": "2025-12-10",
        },
    )
    assert r_closed.status_code == 409
    assert r_closed.get_json()["error"]["code"] == "SESSION_CLOSED"

    # 8. List returns both active school periods cleanly
    r_list = c.get(f"/api/erp/billing/billing-periods?academic_year_id={AY_ACTIVE}", headers=hdrs)
    assert r_list.status_code == 200
    codes = {p["period_code"] for p in r_list.get_json()["data"]["billing_periods"]}
    assert codes == {"2026-12", "ANNUAL-2026"}
