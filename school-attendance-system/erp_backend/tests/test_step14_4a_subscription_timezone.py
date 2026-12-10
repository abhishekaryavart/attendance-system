"""Step 14.4A targeted offline tests for subscription timezone conversion, edit, and duplicate safety."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.database.pool import sanitize_db_error
from app.repositories.subscription_repository import SubscriptionRow
from app.services.entitlement_service import EntitlementService
from app.services.subscription_service import SubscriptionService
from app.utils.exceptions import ConflictError, ValidationError


def _fake_school(school_id: str, code: str = "ES5-1002") -> SimpleNamespace:
    return SimpleNamespace(id=school_id, school_code=code, school_name="Staging Test School", status="ACTIVE", is_test=True)


class _FakeCursor:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeConn:
    def cursor(self):
        return _FakeCursor()


class _FakeDB:
    @contextmanager
    def transaction(self):
        yield _FakeConn()

    @contextmanager
    def connection(self):
        yield _FakeConn()


class _FakeSubRepo:
    def __init__(self, rows: list[SubscriptionRow] | None = None):
        self.rows: list[SubscriptionRow] = list(rows or [])

    def list_for_school(self, _cur, school_id: str, *, scope: str | None = None):
        out = [r for r in self.rows if r.school_id == school_id]
        if scope:
            out = [r for r in out if r.subscription_scope == scope]
        return out

    def get_by_id(self, _cur, school_id: str, subscription_id: str):
        return next((r for r in self.rows if r.school_id == school_id and r.id == subscription_id), None)

    def get_live_for_scope(self, _cur, school_id: str, scope: str):
        return next(
            (
                r
                for r in self.rows
                if r.school_id == school_id
                and r.subscription_scope == scope
                and r.status in ("TRIAL", "ACTIVE", "GRACE")
            ),
            None,
        )

    def create_subscription(self, _cur, **kw):
        row = SubscriptionRow(
            id=str(uuid.uuid4()),
            school_id=kw["school_id"],
            subscription_scope=kw["subscription_scope"],
            plan_code=kw["plan_code"],
            plan_name=kw["plan_name"],
            status=kw["status"],
            billing_cycle=kw["billing_cycle"],
            amount=kw["amount"],
            currency=kw["currency"],
            starts_at=kw["starts_at"],
            ends_at=kw["ends_at"],
            grace_days=kw["grace_days"],
            grace_ends_at=kw["grace_ends_at"],
            grace_policy=kw["grace_policy"],
            auto_renew=kw["auto_renew"],
            notes=kw["notes"],
        )
        self.rows.append(row)
        return row

    def update_subscription(self, _cur, **kw):
        idx = next(
            (i for i, r in enumerate(self.rows) if r.school_id == kw["school_id"] and r.id == kw["subscription_id"]),
            None,
        )
        if idx is None:
            return None
        old = self.rows[idx]
        updated = SubscriptionRow(
            id=old.id,
            school_id=old.school_id,
            subscription_scope=old.subscription_scope,
            plan_code=kw["plan_code"] or old.plan_code,
            plan_name=kw["plan_name"] or old.plan_name,
            status=kw["status"],
            billing_cycle=kw["billing_cycle"] or old.billing_cycle,
            amount=kw["amount"] if kw["amount"] is not None else old.amount,
            currency=kw["currency"] or old.currency,
            starts_at=kw["starts_at"] or old.starts_at,
            ends_at=kw["ends_at"],
            grace_days=kw["grace_days"] if kw["grace_days"] is not None else old.grace_days,
            grace_ends_at=kw["grace_ends_at"],
            grace_policy=kw["grace_policy"],
            auto_renew=kw["auto_renew"] if kw["auto_renew"] is not None else old.auto_renew,
            notes=kw["notes"],
        )
        self.rows[idx] = updated
        return updated


def test_ist_calendar_dates_prevent_future_start_and_support_independent_scopes_and_edit():
    school_id = str(uuid.uuid4())
    actor_id = str(uuid.uuid4())
    school = _fake_school(school_id, "ES5-1002")
    sub_repo = _FakeSubRepo()
    audit_repo = SimpleNamespace(insert_platform_audit=lambda *a, **kw: None)
    svc = SubscriptionService(
        _FakeDB(),
        sub_repo=sub_repo,
        school_repo=SimpleNamespace(get_by_id=lambda _c, sid: school if sid == school_id else None),
        audit_repo=audit_repo,
        default_timezone="Asia/Kolkata",
    )

    # At 2026-12-10 02:20 IST (= 2026-12-09 20:50 UTC), IST date "2026-12-10" must start at 2026-12-09T18:30:00Z!
    created_erp = svc.create_subscription(
        school_id=school_id,
        actor_id=actor_id,
        payload={
            "subscription_scope": "ERP",
            "plan_code": "ERP_PHASE1_STD",
            "plan_name": "Phase 1 Standard",
            "status": "ACTIVE",
            "timezone": "Asia/Kolkata",
            "starts_at": "2026-12-10",
            "ends_at": "2027-12-09",
        },
    )
    assert created_erp["starts_at"] == "2026-12-09T18:30:00+00:00"
    assert created_erp["ends_at"] == "2027-12-09T18:29:59+00:00"
    assert created_erp["timezone"] == "Asia/Kolkata"

    # Duplicate active ERP subscription is blocked with clean user-safe ConflictError (never raw uq constraint)
    with pytest.raises(ConflictError) as dup_exc:
        svc.create_subscription(
            school_id=school_id,
            actor_id=actor_id,
            payload={
                "subscription_scope": "ERP",
                "plan_code": "ERP_DUP",
                "plan_name": "Duplicate Attempt",
                "status": "ACTIVE",
                "starts_at": "2026-12-10",
                "ends_at": "2027-12-09",
            },
        )
    assert dup_exc.value.error_code == "DUPLICATE_ACTIVE_SUBSCRIPTION"
    assert "uq_school_active_subscription_scope" not in dup_exc.value.message

    # Independent ATTENDANCE scope succeeds on the same school
    created_att = svc.create_subscription(
        school_id=school_id,
        actor_id=actor_id,
        payload={
            "subscription_scope": "ATTENDANCE",
            "plan_code": "ATT_STD",
            "plan_name": "Attendance Plan",
            "status": "ACTIVE",
            "starts_at": "2026-12-10",
            "ends_at": "2027-12-09",
        },
    )
    assert created_att["subscription_scope"] == "ATTENDANCE"

    # Edit existing ERP subscription (plan_name, starts_at, notes)
    edited = svc.update_subscription(
        school_id=school_id,
        subscription_id=created_erp["id"],
        actor_id=actor_id,
        payload={
            "plan_name": "Phase 1 Standard Updated",
            "starts_at": "2026-12-01",
            "ends_at": "2027-12-31",
            "grace_days": 10,
            "notes": "Fixed start date",
        },
    )
    assert edited["plan_name"] == "Phase 1 Standard Updated"
    assert edited["starts_at"] == "2026-11-30T18:30:00+00:00"
    assert edited["grace_days"] == 10


def test_subscription_effective_states_distinguish_active_not_started_grace_and_expired():
    school_id = str(uuid.uuid4())
    school = _fake_school(school_id, "ES5-1002")
    sub = SubscriptionRow(
        id=str(uuid.uuid4()),
        school_id=school_id,
        subscription_scope="ERP",
        plan_code="ERP_STD",
        plan_name="ERP Std",
        status="ACTIVE",
        billing_cycle="YEARLY",
        amount=Decimal("0.00"),
        currency="INR",
        starts_at=datetime(2026, 12, 9, 18, 30, tzinfo=timezone.utc),  # 2026-12-10 00:00 IST
        ends_at=datetime(2026, 12, 20, 18, 29, 59, tzinfo=timezone.utc),
        grace_days=5,
        grace_ends_at=datetime(2026, 12, 25, 18, 29, 59, tzinfo=timezone.utc),
        grace_policy="READ_ONLY",
        auto_renew=False,
        notes=None,
    )
    sub_repo = _FakeSubRepo([sub])
    mc_repo = SimpleNamespace(
        list_modules=lambda _c, include_inactive=True: [
            SimpleNamespace(
                module_key="SCHOOL",
                name="School",
                subscription_scope="SHARED",
                is_core=True,
                default_enabled=True,
                is_active=True,
            ),
            SimpleNamespace(
                module_key="BILLING",
                name="Billing",
                subscription_scope="ERP",
                is_core=False,
                default_enabled=False,
                is_active=True,
            ),
        ],
        list_features=lambda _c, include_inactive=False: [],
        list_school_modules=lambda _c, _sid: {"BILLING": SimpleNamespace(is_enabled=True)},
        list_school_features=lambda _c, _sid: {},
    )
    ent = EntitlementService(
        _FakeDB(),
        school_repo=SimpleNamespace(get_by_id=lambda _c, sid: school if sid == school_id else None),
        mc_repo=mc_repo,
        sub_repo=sub_repo,
        default_timezone="Asia/Kolkata",
    )

    # Before 00:00 IST -> NOT YET STARTED
    early = ent.get_effective_access(school_id, now=datetime(2026, 12, 9, 18, 0, tzinfo=timezone.utc))
    assert early["subscriptions"]["ERP"]["is_valid"] is False
    assert early["subscriptions"]["ERP"]["effective_status"] == "NOT_STARTED"
    assert early["subscriptions"]["ERP"]["effective_state_label"] == "NOT YET STARTED"
    assert early["modules"]["BILLING"]["effective_enabled"] is False

    # Inside IST active window (2026-12-10 02:20 IST = 2026-12-09 20:50 UTC) -> ACTIVE
    active = ent.get_effective_access(school_id, now=datetime(2026, 12, 9, 20, 50, tzinfo=timezone.utc))
    assert active["subscriptions"]["ERP"]["is_valid"] is True
    assert active["subscriptions"]["ERP"]["effective_state_label"] == "ACTIVE"
    assert active["modules"]["BILLING"]["effective_enabled"] is True

    # Grace window -> GRACE PERIOD
    grace = ent.get_effective_access(school_id, now=datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc))
    assert grace["subscriptions"]["ERP"]["is_valid"] is True
    assert grace["subscriptions"]["ERP"]["effective_state_label"] == "GRACE PERIOD"

    # Past grace -> EXPIRED
    expired = ent.get_effective_access(school_id, now=datetime(2026, 12, 27, 10, 0, tzinfo=timezone.utc))
    assert expired["subscriptions"]["ERP"]["is_valid"] is False
    assert expired["subscriptions"]["ERP"]["effective_state_label"] == "EXPIRED"


def test_sanitize_db_error_hides_uq_constraint_name():
    class _Diag:
        constraint_name = "uq_school_active_subscription_scope"

    class _UniqueErr(Exception):
        pgcode = "23505"
        diag = _Diag()

    err = sanitize_db_error(_UniqueErr("duplicate key value violates unique constraint uq_school_active_subscription_scope"))
    assert isinstance(err, ConflictError)
    assert "uq_school_active_subscription_scope" not in err.message
    assert "already exists" in err.message


def test_subscription_invalid_dates_renewal_grace_locked_and_notes_clearing():
    school_id = str(uuid.uuid4())
    actor_id = str(uuid.uuid4())
    school = _fake_school(school_id, "ES5-1002")
    sub_repo = _FakeSubRepo()
    audit_repo = SimpleNamespace(insert_platform_audit=lambda *a, **kw: None)
    svc = SubscriptionService(
        _FakeDB(),
        sub_repo=sub_repo,
        school_repo=SimpleNamespace(get_by_id=lambda _c, sid: school if sid == school_id else None),
        audit_repo=audit_repo,
        default_timezone="Asia/Kolkata",
    )

    # Reject ends_at < starts_at on create
    with pytest.raises(ValidationError, match="ends_at must be >= starts_at"):
        svc.create_subscription(
            school_id=school_id,
            actor_id=actor_id,
            payload={
                "subscription_scope": "ERP",
                "plan_code": "BAD",
                "plan_name": "Bad Dates",
                "starts_at": "2026-12-20",
                "ends_at": "2026-12-10",
            },
        )

    sub1 = svc.create_subscription(
        school_id=school_id,
        actor_id=actor_id,
        payload={
            "subscription_scope": "ERP",
            "plan_code": "ERP_OLD",
            "plan_name": "Old Plan",
            "status": "ACTIVE",
            "starts_at": "2025-12-01",
            "ends_at": "2026-12-01",
            "grace_days": 7,
            "notes": "Initial note",
        },
    )
    # Reject invalid date range on update (preserving existing row unchanged)
    with pytest.raises(ValidationError, match="ends_at must be >= starts_at"):
        svc.update_subscription(
            school_id=school_id,
            subscription_id=sub1["id"],
            actor_id=actor_id,
            payload={"starts_at": "2027-01-01", "ends_at": "2026-12-15"},
        )
    assert sub_repo.rows[0].plan_code == "ERP_OLD"

    # Suspend & clear notes explicitly
    suspended = svc.update_subscription(
        school_id=school_id,
        subscription_id=sub1["id"],
        actor_id=actor_id,
        payload={"status": "SUSPENDED", "notes": ""},
    )
    assert suspended["status"] == "SUSPENDED"
    assert suspended["notes"] is None
    assert suspended["effective_state"] == "SUSPENDED"

    # Renew expired/suspended by creating new ACTIVE ERP subscription while preserving historical sub1
    renewed = svc.create_subscription(
        school_id=school_id,
        actor_id=actor_id,
        payload={
            "subscription_scope": "ERP",
            "plan_code": "ERP_RENEW",
            "plan_name": "Renewed Plan",
            "status": "ACTIVE",
            "billing_cycle": "YEARLY",
            "amount": "12000.00",
            "grace_policy": "LOCKED",
            "grace_days": 5,
            "auto_renew": True,
            "starts_at": "2026-12-10",
            "ends_at": "2027-12-09",
        },
    )
    assert len(sub_repo.rows) == 2
    assert renewed["plan_code"] == "ERP_RENEW"
    assert renewed["auto_renew"] is True

    # Verify LOCKED grace policy blocks entitlement access during grace window
    mc_repo = SimpleNamespace(
        list_modules=lambda _c, include_inactive=True: [
            SimpleNamespace(module_key="BILLING", name="Billing", subscription_scope="ERP", is_core=False, default_enabled=True, is_active=True)
        ],
        list_features=lambda _c, include_inactive=False: [],
        list_school_modules=lambda _c, _sid: {},
        list_school_features=lambda _c, _sid: {},
    )
    ent = EntitlementService(
        _FakeDB(),
        school_repo=SimpleNamespace(get_by_id=lambda _c, sid: school if sid == school_id else None),
        mc_repo=mc_repo,
        sub_repo=sub_repo,
        default_timezone="Asia/Kolkata",
    )
    grace_locked = ent.get_effective_access(school_id, now=datetime(2027, 12, 11, 10, 0, tzinfo=timezone.utc))
    assert grace_locked["subscriptions"]["ERP"]["effective_status"] == "GRACE_LOCKED"
    assert grace_locked["subscriptions"]["ERP"]["is_valid"] is False
    assert grace_locked["modules"]["BILLING"]["effective_enabled"] is False
