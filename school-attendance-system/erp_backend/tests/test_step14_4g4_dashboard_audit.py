"""Step 14.4G.4 backend dashboard audit tests using real repositories and services over simulated DB rows."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

import pytest

from app import create_app
from app.auth.authentication_service import AuthenticatedERPIdentity
from app.repositories.centralized_report_repository import CentralizedReportRepository
from app.repositories.communication_repository import CommunicationRepository
from app.repositories.payment_reporting_repository import PaymentReportingRepository
from app.services.centralized_report_service import CentralizedReportService
from app.services.id_generator import IDGenerator
from app.services.payment_reporting_service import PaymentReportingService
from app.utils.exceptions import ForbiddenError

SCH_A = "11111111-1111-4111-8111-111111111111"
ADMIN_A = "22222222-2222-4222-8222-222222222221"


class _SequencedCursor:
    """Fake psycopg2 cursor recording SQL and returning empty or populated rows safely."""

    def __init__(self, *, populated: bool = False) -> None:
        self.populated = populated
        self.executed: list[tuple[str, Any]] = []
        self._one: Any = None
        self._all: list[Any] = []

    def __enter__(self) -> _SequencedCursor:
        return self

    def __exit__(self, *args: Any) -> None:
        return None

    def execute(self, sql: str, params: Any = ()) -> None:
        self.executed.append((sql, params))
        norm = " ".join(sql.split())
        self._one = None
        self._all = []

        if "FROM students WHERE" in norm:
            self._one = (42,) if self.populated else (0,)
        elif "FROM staff_registry" in norm:
            self._one = (9, 12) if self.populated else (0, 0)
        elif "FROM classes WHERE" in norm and "FROM sections WHERE" in norm:
            self._one = (8, 16) if self.populated else (0, 0)
        elif "FROM student_attendance" in norm:
            self._one = (35, 30, 3, 2) if self.populated else (0, 0, 0, 0)
        elif "FROM fee_invoices fi" in norm and "COUNT(DISTINCT fi.student_id)" in norm:
            self._one = (
                (
                    10,
                    14,
                    Decimal("100000.00"),
                    Decimal("75000.00"),
                    Decimal("5000.00"),
                    Decimal("20000.00"),
                    Decimal("5000.00"),
                )
                if self.populated
                else (0, 0, Decimal("0.00"), Decimal("0.00"), Decimal("0.00"), Decimal("0.00"), Decimal("0.00"))
            )
        elif "WITH invoice_balances AS" in norm:
            self._all = []
        elif "FROM exams e" in norm and "academic_years ay" in norm:
            self._all = (
                [
                    (
                        "ex-1",
                        "UT-1",
                        "Unit Test 1",
                        "TERM",
                        date(2026, 12, 20),
                        date(2026, 12, 24),
                        "SCHEDULED",
                        "2026-27",
                    )
                ]
                if self.populated
                else []
            )
        elif "FROM communication_messages" in norm:
            self._all = (
                [
                    (
                        "n-1",
                        SCH_A,
                        "IN_APP",
                        "SCHOOL_NOTICE",
                        "ALL",
                        None,
                        None,
                        None,
                        None,
                        None,
                        "[HOLIDAY] Holiday Notice",
                        "School closed tomorrow",
                        "SENT",
                        ADMIN_A,
                        "School Admin",
                        datetime(2026, 12, 16, 4, 0, tzinfo=timezone.utc),
                        datetime(2026, 12, 16, 4, 0, tzinfo=timezone.utc),
                        datetime(2026, 12, 16, 4, 0, tzinfo=timezone.utc),
                        0,
                    )
                ]
                if self.populated
                else []
            )
        elif "FROM payments p" in norm and "LEFT JOIN erp_users eu" in norm:
            self._all = (
                [
                    (
                        date(2026, 12, 15),
                        ADMIN_A,
                        "CASHIER",
                        "Cashier One",
                        "CA-1",
                        "CASH",
                        1,
                        Decimal("5000.00"),
                    )
                ]
                if self.populated
                else []
            )
        elif "FROM refunds r" in norm:
            self._all = []

    def fetchone(self) -> Any:
        return self._one

    def fetchall(self) -> list[Any]:
        return list(self._all)


class _NonNestedTrackingDB:
    def __init__(self, *, populated: bool = False) -> None:
        self.populated = populated
        self.active_connections = 0
        self.max_concurrent_connections = 0
        self.cursors: list[_SequencedCursor] = []

    @contextmanager
    def connection(self):
        self.active_connections += 1
        self.max_concurrent_connections = max(self.max_concurrent_connections, self.active_connections)
        assert self.active_connections == 1, "Nested DB connection acquisition detected in dashboard service!"
        cur_parent = self

        class _Conn:
            def cursor(self):
                cur = _SequencedCursor(populated=cur_parent.populated)
                cur_parent.cursors.append(cur)
                return cur

        try:
            yield _Conn()
        finally:
            self.active_connections -= 1


class _StubEntitlementService:
    def __init__(self, *, blocked: bool = False, disabled: set[str] | None = None) -> None:
        self.blocked = blocked
        self.disabled = set(disabled or ())

    def assert_access(self, *, school_id: str, module_key: str, feature_key=None, domain_scope=None, http_method="GET"):
        if self.blocked:
            raise ForbiddenError("Subscription expired.", error_code="SUBSCRIPTION_EXPIRED")
        if module_key in self.disabled:
            raise ForbiddenError(f"Module {module_key} disabled.", error_code="MODULE_DISABLED")

    def get_effective_access(self, school_id: str) -> dict[str, Any]:
        mods = {}
        for k in ("SCHOOL", "STAFF", "STUDENTS", "STUDENT_ATTENDANCE", "BILLING", "PAYMENTS", "EXAMS", "COMMUNICATION"):
            enabled = k not in self.disabled
            mods[k] = {
                "effective_enabled": enabled,
                "blocked_reason": None if enabled else "MODULE_DISABLED",
            }
        return {"school_id": school_id, "modules": mods}


def _build_dashboard_app(*, populated: bool, blocked: bool = False, disabled: set[str] | None = None):
    app = create_app("testing")
    fake_db = _NonNestedTrackingDB(populated=populated)
    ent = _StubEntitlementService(blocked=blocked, disabled=disabled)
    id_gen = IDGenerator(fake_db)
    pay_rep = PaymentReportingService(db=fake_db, id_generator=id_gen, repo=PaymentReportingRepository())
    cent = CentralizedReportService(
        db=fake_db,
        entitlement_service=ent,
        billing_report_service=None,
        payment_reporting_service=pay_rep,
        receipt_service=None,
        student_attendance_service=None,
        repo=CentralizedReportRepository(),
        payment_reporting_repo=PaymentReportingRepository(),
        comm_repo=CommunicationRepository(),
    )

    tok_svc = app.extensions["token_service"]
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
    tok, _ = tok_svc.issue_access_token(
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
    app.extensions["entitlement_service"] = ent
    app.extensions["payment_reporting_service"] = pay_rep
    app.extensions["centralized_report_service"] = cent
    return app, fake_db, tok


def test_dashboard_endpoint_real_repos_empty_school_and_single_connection():
    app, fake_db, tok = _build_dashboard_app(populated=False)
    resp = app.test_client().get("/api/erp/school/dashboard", headers={"Authorization": f"Bearer {tok}"})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["success"] is True
    assert fake_db.max_concurrent_connections == 1
    assert body["data"]["widgets"]["active_students"]["data"]["total_active_students"] == 0
    assert body["data"]["widgets"]["outstanding_fees"]["data"]["total_outstanding"] == "0.00"
    assert body["data"]["widgets"]["current_month_fee_collection"]["data"]["gross_collection"] == "0.00"
    assert body["data"]["widgets"]["upcoming_examinations"]["data"]["items"] == []
    assert body["data"]["widgets"]["recent_published_notices"]["data"]["items"] == []


def test_dashboard_endpoint_real_repos_populated_decimal_and_date_serialization():
    app, fake_db, tok = _build_dashboard_app(populated=True)
    resp = app.test_client().get("/api/erp/school/dashboard", headers={"Authorization": f"Bearer {tok}"})
    assert resp.status_code == 200
    body = resp.get_json()
    w = body["data"]["widgets"]
    assert fake_db.max_concurrent_connections == 1
    assert w["active_students"]["data"]["total_active_students"] == 42
    assert w["active_teachers"]["data"]["total_active_teachers"] == 9
    assert w["classes_and_sections"]["data"]["active_classes"] == 8
    assert w["outstanding_fees"]["data"]["total_outstanding"] == "20000.00"
    assert w["current_month_fee_collection"]["data"]["gross_collection"] == "5000.00"
    assert w["upcoming_examinations"]["data"]["items"][0]["exam_code"] == "UT-1"
    assert w["recent_published_notices"]["data"]["items"][0]["title"] == "[HOLIDAY] Holiday Notice"


def test_dashboard_endpoint_returns_403_when_subscription_blocked():
    app, _, tok = _build_dashboard_app(populated=True, blocked=True)
    resp = app.test_client().get("/api/erp/school/dashboard", headers={"Authorization": f"Bearer {tok}"})
    assert resp.status_code == 403
    assert resp.get_json()["error"]["code"] == "SUBSCRIPTION_EXPIRED"
