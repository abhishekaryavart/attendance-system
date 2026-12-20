"""Step 14.4G.22 tests: subscription plans, lifecycle actions, server-authoritative timing & read-only school endpoint."""

from __future__ import annotations

import dataclasses
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from flask import Flask

from app.api.platform_admin import platform_bp
from app.api.school_admin import school_bp
from app.auth.token_service import ERPTokenService
from app.middleware import register_error_handlers
from app.repositories.subscription_repository import SubscriptionRow
from app.services.entitlement_service import EntitlementService
from app.services.subscription_service import SubscriptionService, classify_subscription_plan
from app.utils.exceptions import ConflictError, ForbiddenError, ValidationError
from app.utils.timezone import compute_subscription_timing, school_today_date


def _school(school_id: str, *, is_test: bool = True, code: str = "ES5-1002"):
    return SimpleNamespace(id=school_id, school_code=code, school_name="IndicPro Demo School", status="ACTIVE", is_test=is_test)


class _FakeCur:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeConn:
    def cursor(self):
        return _FakeCur()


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
            (r for r in self.rows if r.school_id == school_id and r.subscription_scope == scope and r.status in ("TRIAL", "ACTIVE", "GRACE")),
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
        assert idx is not None
        old = self.rows[idx]
        changes = {
            f: kw[f]
            for f in (
                "plan_code",
                "plan_name",
                "status",
                "billing_cycle",
                "amount",
                "currency",
                "starts_at",
                "ends_at",
                "grace_days",
                "grace_ends_at",
                "grace_policy",
                "auto_renew",
                "notes",
            )
            if f in kw and kw[f] is not None
        }
        updated = dataclasses.replace(old, **changes)
        self.rows[idx] = updated
        return updated


class _FakeSchoolRepo:
    def __init__(self, schools: dict[str, SimpleNamespace]):
        self.schools = schools

    def get_by_id(self, _cur, school_id: str):
        return self.schools.get(school_id)


class _FakeAuditRepo:
    def __init__(self):
        self.platform_logs: list[dict] = []

    def insert_platform_audit(self, _cur, **kw):
        self.platform_logs.append(
            {
                "id": str(uuid.uuid4()),
                "actor_id": kw.get("actor_user_id") or kw.get("actor_id"),
                "actor_role": kw.get("actor_role"),
                "actor_user_code": kw.get("actor_user_code") or kw.get("actor_role"),
                "action": kw.get("action"),
                "category": kw.get("category"),
                "target_type": kw.get("target_type"),
                "target_id": kw.get("target_id"),
                "target_code": kw.get("target_code"),
                "details": kw.get("details") or {},
                "result": kw.get("result") or "SUCCESS",
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        )

    def list_platform_audit_logs(self, _cur, *, school_id=None, category=None, limit=50, offset: int = 0):
        rows = list(self.platform_logs)
        if school_id:
            rows = [
                r
                for r in rows
                if r.get("target_id") == school_id
                or (isinstance(r.get("details"), dict) and r["details"].get("school_id") == school_id)
            ]
        if category == "SUBSCRIPTION":
            rows = [
                r
                for r in rows
                if str(r.get("action") or "").startswith("SUBSCRIPTION") or r.get("target_type") == "SCHOOL_SUBSCRIPTION"
            ]
        return rows[offset : offset + limit]


class _FakeModuleRepo:
    def list_school_modules(self, _cur, _school_id: str):
        return {}

    def list_school_features(self, _cur, _school_id: str):
        return {}

    def list_modules(self, _cur, *, include_inactive: bool = False):
        return [
            SimpleNamespace(module_key="ATTENDANCE_CORE", name="Attendance Core", subscription_scope="ATTENDANCE", is_core=True, is_active=True, default_enabled=True),
            SimpleNamespace(module_key="SCHOOL", name="School Profile", subscription_scope="SHARED", is_core=True, is_active=True, default_enabled=True),
            SimpleNamespace(module_key="STUDENTS", name="Students", subscription_scope="ERP", is_core=False, is_active=True, default_enabled=True),
            SimpleNamespace(module_key="BILLING", name="Billing", subscription_scope="ERP", is_core=False, is_active=True, default_enabled=True),
        ]

    def list_features(self, _cur, *, include_inactive: bool = False):
        return []


def test_plan_classification_never_inferred_from_is_test_or_amount():
    # Explicit plan code & status drive classification (never school.is_test or amount).
    assert classify_subscription_plan("PLAN_PROFESSIONAL", "ACTIVE") == "PROFESSIONAL"
    assert classify_subscription_plan("PLAN_ERP_PRO", "ACTIVE") == "PROFESSIONAL"
    assert classify_subscription_plan("PLAN_ATTENDANCE", "ACTIVE") == "ATTENDANCE"
    assert classify_subscription_plan("PLAN_TESTING", "ACTIVE") == "TESTING"
    assert classify_subscription_plan("PLAN_CUSTOM", "TRIAL") == "TESTING"
    assert classify_subscription_plan("PLAN_CUSTOM", "ACTIVE") == "CUSTOM"


def test_custom_ist_datetime_conversion_and_exact_expiry_boundary():
    school_id = str(uuid.uuid4())
    actor_id = str(uuid.uuid4())
    sub_repo = _FakeSubRepo()
    audit_repo = _FakeAuditRepo()
    svc = SubscriptionService(
        _FakeDB(),
        sub_repo=sub_repo,
        school_repo=_FakeSchoolRepo({school_id: _school(school_id, is_test=True)}),
        audit_repo=audit_repo,
    )

    created = svc.create_subscription(
        school_id=school_id,
        payload={
            "subscription_scope": "ERP",
            "plan_code": "PLAN_PROFESSIONAL",
            "plan_name": "Professional Plan",
            "status": "ACTIVE",
            "billing_cycle": "YEARLY",
            "amount": "15000.00",
            "currency": "INR",
            "timezone": "Asia/Kolkata",
            "starts_at": "2026-12-20T09:00",
            "ends_at": "2026-12-27T18:30",
            "grace_days": 3,
            "grace_policy": "READ_ONLY",
        },
        actor_id=actor_id,
    )
    sub = created
    # 2026-12-20T09:00 IST == 2026-12-20T03:30:00+00:00 UTC
    assert sub["starts_at"].startswith("2026-12-20T03:30:00")
    assert sub["ends_at"].startswith("2026-12-27T13:00:00")
    assert sub["plan_classification"] == "PROFESSIONAL"
    assert sub["subscription_id"] == sub["id"]
    assert sub["server_time_utc"]

    # Boundary precision check 1 second before vs 1 second after expiry
    row = sub_repo.rows[0]
    before_exp = compute_subscription_timing(
        status=row.status,
        starts_at=row.starts_at,
        ends_at=row.ends_at,
        grace_ends_at=row.grace_ends_at,
        grace_policy=row.grace_policy,
        now=row.ends_at - timedelta(seconds=1),
    )
    assert before_exp["effective_state"] == "ACTIVE"
    assert before_exp["remaining_seconds"] == 1
    assert before_exp["is_currently_valid"] is True

    after_exp = compute_subscription_timing(
        status=row.status,
        starts_at=row.starts_at,
        ends_at=row.ends_at,
        grace_ends_at=row.grace_ends_at,
        grace_policy=row.grace_policy,
        now=row.ends_at + timedelta(seconds=1),
    )
    assert after_exp["effective_state"] == "GRACE PERIOD"
    assert after_exp["remaining_seconds"] == 0


def test_lifecycle_actions_extend_suspend_reactivate_renew_and_history():
    school_id = str(uuid.uuid4())
    actor_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    existing = SubscriptionRow(
        id=str(uuid.uuid4()),
        school_id=school_id,
        subscription_scope="ERP",
        plan_code="PLAN_TESTING",
        plan_name="Testing Plan",
        status="TRIAL",
        billing_cycle="CUSTOM",
        amount=Decimal("0.00"),
        currency="INR",
        starts_at=now - timedelta(days=5),
        ends_at=now + timedelta(days=10),
        grace_days=0,
        grace_ends_at=now + timedelta(days=10),
        grace_policy="LOCKED",
        auto_renew=False,
        notes=None,
    )
    sub_repo = _FakeSubRepo([existing])
    audit_repo = _FakeAuditRepo()
    svc = SubscriptionService(
        _FakeDB(),
        sub_repo=sub_repo,
        school_repo=_FakeSchoolRepo({school_id: _school(school_id, is_test=False)}),
        audit_repo=audit_repo,
    )

    ext = svc.perform_lifecycle_action(
        school_id=school_id,
        subscription_id=existing.id,
        action="extend",
        payload={"days": 30, "reason": "Extended trial"},
        actor_id=actor_id,
    )
    assert ext["total_duration_days"] == 45

    susp = svc.perform_lifecycle_action(
        school_id=school_id,
        subscription_id=existing.id,
        action="suspend",
        payload={"reason": "Payment hold"},
        actor_id=actor_id,
    )
    assert susp["status"] == "SUSPENDED"
    assert susp["is_currently_valid"] is False

    reac = svc.perform_lifecycle_action(
        school_id=school_id,
        subscription_id=existing.id,
        action="reactivate",
        payload={"status": "ACTIVE", "reason": "Payment cleared"},
        actor_id=actor_id,
    )
    assert reac["status"] == "ACTIVE"

    # Cannot suspend twice without reactivation
    svc.perform_lifecycle_action(
        school_id=school_id,
        subscription_id=existing.id,
        action="suspend",
        payload={"reason": "Hold again"},
        actor_id=actor_id,
    )
    with pytest.raises(ConflictError):
        svc.perform_lifecycle_action(
            school_id=school_id,
            subscription_id=existing.id,
            action="suspend",
            payload={},
            actor_id=actor_id,
        )

    # Renewal succeeds and audit history captures all transitions
    ren = svc.perform_lifecycle_action(
        school_id=school_id,
        subscription_id=existing.id,
        action="renew",
        payload={"duration_days": 365, "plan_code": "PLAN_PROFESSIONAL", "plan_name": "Professional Plan", "amount": "24000.00"},
        actor_id=actor_id,
    )
    assert ren["plan_classification"] == "PROFESSIONAL"
    assert ren["status"] == "ACTIVE"

    hist = svc.get_school_subscription_history(school_id=school_id)
    actions = [log["action"] for log in hist["audit_logs"]]
    assert "SUBSCRIPTION_EXTENDED" in actions
    assert "SUBSCRIPTION_SUSPENDED" in actions
    assert "SUBSCRIPTION_REACTIVATED" in actions
    assert "SUBSCRIPTION_RENEWED" in actions


def test_independent_attendance_and_erp_scopes_and_reminder_thresholds():
    school_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    att_sub = SubscriptionRow(
        id=str(uuid.uuid4()),
        school_id=school_id,
        subscription_scope="ATTENDANCE",
        plan_code="PLAN_ATTENDANCE",
        plan_name="Attendance Plan",
        status="ACTIVE",
        billing_cycle="YEARLY",
        amount=Decimal("5000.00"),
        currency="INR",
        starts_at=now - timedelta(days=30),
        ends_at=now + timedelta(days=5),  # within 7-day threshold
        grace_days=0,
        grace_ends_at=now + timedelta(days=5),
        grace_policy="LOCKED",
        auto_renew=False,
        notes=None,
    )
    erp_sub = SubscriptionRow(
        id=str(uuid.uuid4()),
        school_id=school_id,
        subscription_scope="ERP",
        plan_code="PLAN_PROFESSIONAL",
        plan_name="Professional Plan",
        status="EXPIRED",
        billing_cycle="YEARLY",
        amount=Decimal("0.00"),
        currency="INR",
        starts_at=now - timedelta(days=400),
        ends_at=now - timedelta(days=35),
        grace_days=0,
        grace_ends_at=now - timedelta(days=35),
        grace_policy="LOCKED",
        auto_renew=False,
        notes=None,
    )
    ent_svc = EntitlementService(
        _FakeDB(),
        school_repo=_FakeSchoolRepo({school_id: _school(school_id)}),
        sub_repo=_FakeSubRepo([att_sub, erp_sub]),
        mc_repo=_FakeModuleRepo(),
    )
    eff = ent_svc.get_effective_access(school_id)
    assert eff["server_time_utc"]
    assert eff["subscriptions"]["ATTENDANCE"]["is_valid"] is True
    assert eff["subscriptions"]["ATTENDANCE"]["expiry_reminder_days"] == 7
    assert eff["subscriptions"]["ATTENDANCE"]["plan_classification"] == "ATTENDANCE"
    assert eff["subscriptions"]["ERP"]["is_valid"] is False
    assert eff["subscriptions"]["ERP"]["effective_status"] == "EXPIRED"
    assert eff["subscriptions"]["ERP"]["plan_classification"] == "PROFESSIONAL"
    # Attendance remains enabled while ERP modules are blocked independently
    assert eff["modules"]["ATTENDANCE_CORE"]["effective_enabled"] is True
    assert eff["modules"]["STUDENTS"]["effective_enabled"] is False


def test_school_today_date_uses_ist_regardless_of_host_tz():
    # 2026-12-20 19:00 UTC is already 2026-12-21 00:30 IST in Asia/Kolkata
    utc_dt = datetime(2026, 12, 20, 19, 0, 0, tzinfo=timezone.utc)
    assert school_today_date("Asia/Kolkata", now=utc_dt).isoformat() == "2026-12-21"
    assert school_today_date("UTC", now=utc_dt).isoformat() == "2026-12-20"


def test_school_subscription_endpoint_read_only_and_platform_role_restricted():
    school_id = str(uuid.uuid4())
    actor_id = str(uuid.uuid4())
    app = Flask(__name__)
    app.config["TESTING"] = True
    tok_svc = ERPTokenService(
        secret_key="test-secret-step-14-4g22-key-with-32-bytes",
        issuer="indicpro-erp-test",
        audience="indicpro-erp-clients",
    )
    app.extensions["token_service"] = tok_svc
    app.extensions["auth_service"] = SimpleNamespace(
        verify_active_erp_identity=lambda claims: SimpleNamespace(
            user_id=claims.sub,
            school_id=claims.school_id,
            identity_type=claims.identity_type,
            role=claims.role,
            user_code="USR-01",
            username="tester",
            session_channel=claims.session_channel,
        )
    )
    app.extensions["subscription_service"] = SimpleNamespace(
        list_for_school=lambda sid: {"school": {"id": sid}, "subscriptions": []},
    )
    app.extensions["entitlement_service"] = SimpleNamespace(
        get_effective_access=lambda sid: {
            "server_time_utc": "2026-12-20T05:00:00+00:00",
            "server_time_local": "2026-12-20T10:30:00+05:30",
            "school_timezone": "Asia/Kolkata",
            "school": {"id": sid, "school_code": "ES5-1002", "school_name": "Demo School"},
            "subscriptions": {"ERP": {"subscription_id": "sub-1", "is_valid": True, "plan_classification": "PROFESSIONAL"}},
            "modules": {},
            "features": {},
        }
    )
    app.register_blueprint(school_bp)
    app.register_blueprint(platform_bp)
    register_error_handlers(app)

    ta_token, _ = tok_svc.issue_access_token(
        user_id=actor_id,
        school_id=school_id,
        identity_type="LEGACY_STAFF",
        role="TEACHER_ADMIN",
    )
    teacher_token, _ = tok_svc.issue_access_token(
        user_id=actor_id,
        school_id=school_id,
        identity_type="LEGACY_STAFF",
        role="TEACHER",
    )
    client = app.test_client()

    # Teacher Admin allowed read-only GET /api/erp/school/subscription
    r1 = client.get("/api/erp/school/subscription", headers={"Authorization": f"Bearer {ta_token}"})
    assert r1.status_code == 200
    body1 = r1.get_json()
    assert body1["success"] is True
    assert body1["data"]["read_only"] is True
    assert body1["data"]["subscriptions"]["ERP"]["plan_classification"] == "PROFESSIONAL"

    # Regular Teacher denied school subscription endpoint (403)
    r_tch = client.get("/api/erp/school/subscription", headers={"Authorization": f"Bearer {teacher_token}"})
    assert r_tch.status_code == 403

    # Teacher Admin cannot mutate subscriptions on platform endpoints (403)
    r_plat = client.post(
        f"/api/erp/platform/schools/{school_id}/subscriptions",
        json={"plan_code": "PLAN_PROFESSIONAL"},
        headers={"Authorization": f"Bearer {ta_token}"},
    )
    assert r_plat.status_code == 403
