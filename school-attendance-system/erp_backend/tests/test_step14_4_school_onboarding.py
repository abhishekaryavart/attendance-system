"""Step 14.4 tests: On-demand legacy->ERP school onboarding, staging allowlist, UUID mapping & idempotency."""

from __future__ import annotations

import os
import re
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from flask import Flask

from app.api.platform_admin import platform_bp
from app.auth.token_service import ERPTokenService
from app.legacy.school_repository import LegacySchoolRecord
from app.legacy.staff_repository import LegacyStaffRecord
from app.middleware import register_error_handlers
from app.repositories.school_registry_repository import ERPSchoolRow, SchoolRegistryRepository
from app.repositories.staff_registry_repository import ERPStaffRow, StaffRegistryRepository
from app.services.school_onboarding_service import SchoolOnboardingService
from app.utils.exceptions import ConflictError, ForbiddenError, NotFoundError, SyncError


class _FakeCur:
    def __init__(self) -> None:
        self.queries: list[str] = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql: str, params=()):
        self.queries.append(" ".join(sql.split()))

    def fetchall(self):
        return []

    def fetchone(self):
        return None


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


class _MemSchoolRepo(SchoolRegistryRepository):
    def __init__(self) -> None:
        self.rows: dict[str, ERPSchoolRow] = {}

    def get_by_id(self, _cur, school_id: str, *, for_update: bool = False, for_share: bool = False):
        return self.rows.get(school_id)

    def get_by_code(self, _cur, school_code: str):
        cu = (school_code or "").strip().upper()
        return next((r for r in self.rows.values() if r.school_code.upper() == cu), None)

    def list_all(self, _cur, *, for_update: bool = False):
        return list(self.rows.values())

    def insert_school(self, _cur, **kw):
        row = ERPSchoolRow(
            id=kw["school_id"],
            school_code=kw["school_code"],
            school_name=kw["school_name"],
            status=kw["status"],
            approval_status=kw["approval_status"],
            official_email=kw.get("official_email"),
            official_phone=kw.get("official_phone"),
            city=kw.get("city"),
            state=kw.get("state"),
            is_test=bool(kw.get("is_test", False)),
            legacy_updated_at=kw.get("legacy_updated_at"),
        )
        self.rows[row.id] = row


class _MemStaffRepo(StaffRegistryRepository):
    def __init__(self) -> None:
        self.rows: dict[str, ERPStaffRow] = {}

    def list_all(self, _cur, *, for_update: bool = False):
        return list(self.rows.values())

    def list_by_school(self, _cur, school_id: str, *, for_update: bool = False):
        return [r for r in self.rows.values() if r.school_id == school_id]

    def insert_staff(self, _cur, **kw):
        row = ERPStaffRow(
            id=kw["staff_id"],
            school_id=kw["school_id"],
            staff_code=kw["staff_code"],
            source_table=kw["source_table"],
            full_name=kw["full_name"],
            role=kw["role"],
            department=kw.get("department"),
            designation=kw.get("designation"),
            status=kw["status"],
            is_test=bool(kw.get("is_test", False)),
            legacy_updated_at=kw.get("legacy_updated_at"),
        )
        self.rows[row.id] = row


class _MemAuditRepo:
    def __init__(self) -> None:
        self.logs: list[dict] = []

    def insert_platform_audit(self, _cur, **kw):
        self.logs.append(kw)


class _MemLegacySchoolRepo:
    def __init__(self, schools: list[LegacySchoolRecord], *, fail_error: Exception | None = None) -> None:
        self.schools = schools
        self.fail_error = fail_error

    def fetch_school_by_id(self, school_id: str):
        if self.fail_error:
            raise self.fail_error
        return next((s for s in self.schools if s.id == school_id), None)

    def fetch_school_by_code(self, school_code: str):
        if self.fail_error:
            raise self.fail_error
        cu = school_code.strip().upper()
        return next((s for s in self.schools if (s.school_code or "").strip().upper() == cu), None)


class _MemLegacyStaffRepo:
    def __init__(self, staff: list[LegacyStaffRecord]) -> None:
        self.staff = staff

    def fetch_staff_for_school(self, school_id: str, batch_size: int = 200):
        return [s for s in self.staff if s.school_id == school_id]


def _make_legacy_school(school_id: str, code: str = "SYN-9021", *, status: str = "ACTIVE", approval: str = "APPROVED") -> LegacySchoolRecord:
    return LegacySchoolRecord(
        id=school_id,
        school_code=code,
        school_name="Synthetic Model Academy",
        status=status,
        approval_status=approval,
        official_email="office@syn9021.example.edu",
        official_phone="9800090210",
        city="Bengaluru",
        state="Karnataka",
        updated_at=datetime.now(timezone.utc),
    )


def test_new_school_onboarding_idempotency_staff_sync_and_no_auto_paid_sub():
    school_id = str(uuid.uuid4())
    actor_id = str(uuid.uuid4())
    adm_id = str(uuid.uuid4())
    tch_id = str(uuid.uuid4())
    sup_id = str(uuid.uuid4())

    school_repo = _MemSchoolRepo()
    staff_repo = _MemStaffRepo()
    audit_repo = _MemAuditRepo()

    svc = SchoolOnboardingService(
        _FakeDB(),
        legacy_school_repo=_MemLegacySchoolRepo([_make_legacy_school(school_id, "SYN-9021")]),
        legacy_staff_repo=_MemLegacyStaffRepo(
            [
                LegacyStaffRecord(adm_id, school_id, "SYN9021_ADMIN", "admin_users", "Admin User", "ADMIN", None, None, "active", None),
                LegacyStaffRecord(tch_id, school_id, "SYN9021-T01", "teachers", "Teacher One", "TEACHER", "Math", "PRT", "active", None),
                LegacyStaffRecord(sup_id, school_id, "SUPER", "admin_users", "Platform SA", "SUPER_ADMIN", None, None, "active", None),
            ]
        ),
        school_repo=school_repo,
        staff_repo=staff_repo,
        audit_repo=audit_repo,
        confirmed_test_codes=("SYN-9021",),
        allowed_school_codes=("SYN-9021",),
    )

    first = svc.ensure_school_onboarded(school_id=school_id, actor_id=actor_id)
    assert first["onboarded"] is True
    assert first["already_onboarded"] is False
    assert first["sync_status"] == "ONBOARDED"
    assert first["erp_school_id"] == school_id
    assert first["school"]["school_code"] == "SYN-9021"
    assert first["staff_sync"]["inserted"] == 2
    assert first["staff_sync"]["skipped_platform_admins"] == 1
    assert set(staff_repo.rows.keys()) == {adm_id, tch_id}
    assert any(l["action"] == "SCHOOL_ONBOARDED" for l in audit_repo.logs)

    # Repeated invocation must be fast & idempotent (zero duplicate rows or additional onboard audit)
    second = svc.ensure_school_onboarded(school_id=school_id, actor_id=actor_id)
    assert second["already_onboarded"] is True
    assert second["sync_status"] == "ALREADY_SYNCHRONIZED"
    assert len(school_repo.rows) == 1
    assert len(staff_repo.rows) == 2

    # Code-based lookup resolves to exact legacy->ERP UUID
    by_code = svc.ensure_school_onboarded(school_code="syn-9021", actor_id=actor_id)
    assert by_code["erp_school_id"] == school_id


def test_staging_allowlist_blocks_unauthorized_school_before_any_db_write():
    isch_id = str(uuid.uuid4())
    actor_id = str(uuid.uuid4())
    school_repo = _MemSchoolRepo()
    staff_repo = _MemStaffRepo()
    svc = SchoolOnboardingService(
        _FakeDB(),
        legacy_school_repo=_MemLegacySchoolRepo([_make_legacy_school(isch_id, "ISCH-1021")]),
        legacy_staff_repo=_MemLegacyStaffRepo([]),
        school_repo=school_repo,
        staff_repo=staff_repo,
        audit_repo=_MemAuditRepo(),
        confirmed_test_codes=("ES5-1002",),
        allowed_school_codes=("ES5-1002",),
    )

    with pytest.raises(ForbiddenError) as exc:
        svc.ensure_school_onboarded(school_id=isch_id, actor_id=actor_id)
    assert exc.value.error_code == "STAGING_REAL_SCHOOL_BLOCKED"
    assert isch_id not in school_repo.rows
    assert len(school_repo.rows) == 0


def test_ineligible_duplicate_and_legacy_failure_guards():
    actor_id = str(uuid.uuid4())
    pend_id = str(uuid.uuid4())
    dup_id = str(uuid.uuid4())
    other_id = str(uuid.uuid4())

    # Pending/Inactive school cannot be onboarded
    svc_pend = SchoolOnboardingService(
        _FakeDB(),
        legacy_school_repo=_MemLegacySchoolRepo([_make_legacy_school(pend_id, "SYN-PEND", status="INACTIVE", approval="PENDING")]),
        legacy_staff_repo=_MemLegacyStaffRepo([]),
        school_repo=_MemSchoolRepo(),
        staff_repo=_MemStaffRepo(),
        audit_repo=_MemAuditRepo(),
    )
    with pytest.raises(ConflictError) as exc_pend:
        svc_pend.ensure_school_onboarded(school_id=pend_id, actor_id=actor_id)
    assert exc_pend.value.error_code == "SCHOOL_NOT_ELIGIBLE_FOR_ERP"

    # Duplicate school code under different UUID blocked (preserves existing code & prevents duplicate school)
    s_repo = _MemSchoolRepo()
    s_repo.rows[other_id] = ERPSchoolRow(
        id=other_id, school_code="SYN-DUP", school_name="Existing School",
        status="ACTIVE", approval_status="APPROVED", official_email=None, official_phone=None,
        city=None, state=None, is_test=False, legacy_updated_at=None,
    )
    svc_dup = SchoolOnboardingService(
        _FakeDB(),
        legacy_school_repo=_MemLegacySchoolRepo([_make_legacy_school(dup_id, "SYN-DUP")]),
        legacy_staff_repo=_MemLegacyStaffRepo([]),
        school_repo=s_repo,
        staff_repo=_MemStaffRepo(),
        audit_repo=_MemAuditRepo(),
    )
    with pytest.raises(ConflictError) as exc_dup:
        svc_dup.ensure_school_onboarded(school_id=dup_id, actor_id=actor_id)
    assert exc_dup.value.error_code == "SCHOOL_CODE_UUID_CONFLICT"
    assert dup_id not in s_repo.rows

    # Unreachable legacy DB raises actionable SyncError with zero ERP registry write
    s_repo2 = _MemSchoolRepo()
    svc_down = SchoolOnboardingService(
        _FakeDB(),
        legacy_school_repo=_MemLegacySchoolRepo([], fail_error=RuntimeError("connection timed out")),
        legacy_staff_repo=_MemLegacyStaffRepo([]),
        school_repo=s_repo2,
        staff_repo=_MemStaffRepo(),
        audit_repo=_MemAuditRepo(),
    )
    with pytest.raises(SyncError) as exc_down:
        svc_down.ensure_school_onboarded(school_id=str(uuid.uuid4()), actor_id=actor_id)
    assert exc_down.value.error_code == "LEGACY_REGISTRY_UNREACHABLE"
    assert len(s_repo2.rows) == 0


def test_platform_api_onboards_on_demand_before_subscription_and_rejects_unauthorized():
    school_id = str(uuid.uuid4())
    actor_id = str(uuid.uuid4())
    school_repo = _MemSchoolRepo()
    staff_repo = _MemStaffRepo()
    audit_repo = _MemAuditRepo()

    onboarding_svc = SchoolOnboardingService(
        _FakeDB(),
        legacy_school_repo=_MemLegacySchoolRepo([_make_legacy_school(school_id, "SYN-1021")]),
        legacy_staff_repo=_MemLegacyStaffRepo(
            [LegacyStaffRecord(str(uuid.uuid4()), school_id, "SYN_ADM", "admin_users", "Admin", "ADMIN", None, None, "active", None)]
        ),
        school_repo=school_repo,
        staff_repo=staff_repo,
        audit_repo=audit_repo,
        confirmed_test_codes=("SYN-1021",),
        allowed_school_codes=("SYN-1021",),
    )

    created_subs: list[dict] = []

    def _create_sub(*, school_id: str, payload: dict, **_kw):
        # Subscription activation must only run AFTER school_registry contains school_id
        assert school_id in school_repo.rows
        rec = {"id": str(uuid.uuid4()), "school_id": school_id, "plan_name": payload["plan_name"], "status": payload.get("status", "ACTIVE")}
        created_subs.append(rec)
        return rec

    app = Flask(__name__)
    app.config["TESTING"] = True
    tok_svc = ERPTokenService(
        secret_key="test-secret-step-14-4-key-with-at-least-32-bytes",
        issuer="indicpro-erp-test",
        audience="indicpro-erp-clients",
    )
    app.extensions["erp_config"] = SimpleNamespace(ERP_ENV="staging", ERP_CONFIRMED_TEST_SCHOOL_CODES=("SYN-1021",))
    app.extensions["db"] = _FakeDB()
    app.extensions["token_service"] = tok_svc
    app.extensions["auth_service"] = SimpleNamespace(
        verify_active_erp_identity=lambda claims: SimpleNamespace(
            user_id=claims.sub, school_id=claims.school_id, identity_type=claims.identity_type,
            role=claims.role, user_code="PLAT-01", username="super", session_channel="STANDARD",
        )
    )
    app.extensions["school_onboarding_service"] = onboarding_svc
    app.extensions["entitlement_service"] = SimpleNamespace(
        get_effective_access=lambda sid: {"school": {"id": sid, "school_code": school_repo.rows[sid].school_code}, "subscriptions": {}, "modules": {}, "features": {}}
    )
    app.extensions["subscription_service"] = SimpleNamespace(
        list_school_subscriptions=lambda sid, scope=None: [s for s in created_subs if s["school_id"] == sid],
        create_subscription=_create_sub,
    )
    app.register_blueprint(platform_bp)
    register_error_handlers(app)

    sa_token, _ = tok_svc.issue_access_token(user_id=actor_id, school_id=None, identity_type="PLATFORM_SUPER_ADMIN", role="SUPER_ADMIN", token_version=1)
    ta_token, _ = tok_svc.issue_access_token(user_id=actor_id, school_id=school_id, identity_type="LEGACY_STAFF", role="TEACHER_ADMIN")
    cli = app.test_client()

    # Unauthorized school role rejected (403) before any sync
    assert cli.post(f"/api/erp/platform/schools/{school_id}/onboard", headers={"Authorization": f"Bearer {ta_token}"}).status_code == 403
    assert len(school_repo.rows) == 0

    # STRICT READ-ONLY VERIFICATION: GET endpoints MUST NOT create school/staff records or audit logs
    for get_path in (
        f"/api/erp/platform/schools/{school_id}/effective-access",
        f"/api/erp/platform/schools/{school_id}/subscriptions",
        f"/api/erp/platform/schools/{school_id}/modules",
    ):
        r_get = cli.get(get_path, headers={"Authorization": f"Bearer {sa_token}"})
        assert r_get.status_code == 404
        assert r_get.get_json()["error"]["code"] == "SCHOOL_NOT_ONBOARDED"
        assert len(school_repo.rows) == 0
        assert len(staff_repo.rows) == 0
        assert len(audit_repo.logs) == 0

    # Explicit POST onboard creates registry record WITHOUT automatically creating a paid subscription
    r_onb = cli.post(f"/api/erp/platform/schools/{school_id}/onboard", headers={"Authorization": f"Bearer {sa_token}"})
    assert r_onb.status_code == 201
    assert r_onb.get_json()["data"]["erp_school_id"] == school_id
    assert len(created_subs) == 0

    # Subscription activation succeeds cleanly afterward
    r_sub = cli.post(
        f"/api/erp/platform/schools/{school_id}/subscriptions",
        headers={"Authorization": f"Bearer {sa_token}"},
        json={"subscription_scope": "ERP", "plan_code": "PLAN_PROFESSIONAL", "plan_name": "Professional Plan", "starts_at": "2026-12-20", "ends_at": "2027-12-20"},
    )
    assert r_sub.status_code == 201
    assert len(created_subs) == 1

    # Direct POST /subscriptions for a second eligible unsynced school auto-onboards FIRST before activating
    school_2 = str(uuid.uuid4())
    onboarding_svc._legacy_school_repo.schools.append(_make_legacy_school(school_2, "SYN-1021"))  # reuse allowlisted code safely? no, add distinct:
    # Actually replace with allowlisted code check on POST /modules + POST /subscriptions via a fresh allowlisted test school:
    school_3 = str(uuid.uuid4())
    onboarding_svc._allowed_school_codes = frozenset({"SYN-1021", "SYN-1022"})
    onboarding_svc._confirmed_test_codes = frozenset({"SYN-1021", "SYN-1022"})
    onboarding_svc._school_sync._confirmed_test_codes = onboarding_svc._confirmed_test_codes
    onboarding_svc._legacy_school_repo.schools.append(_make_legacy_school(school_3, "SYN-1022"))
    r_auto_sub = cli.post(
        f"/api/erp/platform/schools/{school_3}/subscriptions",
        headers={"Authorization": f"Bearer {sa_token}"},
        json={"subscription_scope": "ERP", "plan_code": "PLAN_TESTING", "plan_name": "Testing Plan", "starts_at": "2026-12-20", "ends_at": "2026-12-27"},
    )
    assert r_auto_sub.status_code == 201
    assert school_3 in school_repo.rows
    assert len([s for s in created_subs if s["school_id"] == school_3]) == 1

    # Re-syncing school preserves existing subscriptions untouched
    r_resync = cli.post(
        f"/api/erp/platform/schools/{school_3}/onboard",
        headers={"Authorization": f"Bearer {sa_token}"},
        json={"force_resync": True},
    )
    assert r_resync.status_code == 200
    assert len([s for s in created_subs if s["school_id"] == school_3]) == 1


def test_transaction_rollback_concurrent_onboarding_and_readonly_column_grants():
    school_id = str(uuid.uuid4())
    actor_id = str(uuid.uuid4())
    school_repo = _MemSchoolRepo()
    staff_repo = _MemStaffRepo()
    audit_repo = _MemAuditRepo()

    class _TransactionalDB:
        def __init__(self) -> None:
            self._lock = threading.Lock()

        @contextmanager
        def transaction(self):
            with self._lock:
                snap_s = dict(school_repo.rows)
                snap_st = dict(staff_repo.rows)
                snap_a = list(audit_repo.logs)
                try:
                    yield _FakeConn()
                except Exception:
                    school_repo.rows = snap_s
                    staff_repo.rows = snap_st
                    audit_repo.logs = snap_a
                    raise

        @contextmanager
        def connection(self):
            yield _FakeConn()

    # 1. Transaction rollback when staff sync raises mid-transaction -> zero partial school_registry write
    svc_fail = SchoolOnboardingService(
        _TransactionalDB(),
        legacy_school_repo=_MemLegacySchoolRepo([_make_legacy_school(school_id, "SYN-RBK")]),
        legacy_staff_repo=_MemLegacyStaffRepo(
            [LegacyStaffRecord(str(uuid.uuid4()), school_id, "ADM_R", "admin_users", "Admin", "ADMIN", None, None, "active", None)]
        ),
        school_repo=school_repo,
        staff_repo=staff_repo,
        audit_repo=audit_repo,
    )
    def _boom(*args, **kwargs):
        raise RuntimeError("simulated DB failure during staff sync")
    svc_fail._staff_sync.sync_records = _boom
    with pytest.raises(RuntimeError):
        svc_fail.ensure_school_onboarded(school_id=school_id, actor_id=actor_id)
    assert len(school_repo.rows) == 0
    assert len(staff_repo.rows) == 0
    assert len(audit_repo.logs) == 0

    # 2. Concurrent onboarding calls safely resolve without duplicate inserts or errors
    svc_conc = SchoolOnboardingService(
        _TransactionalDB(),
        legacy_school_repo=_MemLegacySchoolRepo([_make_legacy_school(school_id, "SYN-CNC")]),
        legacy_staff_repo=_MemLegacyStaffRepo(
            [LegacyStaffRecord(str(uuid.uuid4()), school_id, "ADM_C", "admin_users", "Admin", "ADMIN", None, None, "active", None)]
        ),
        school_repo=school_repo,
        staff_repo=staff_repo,
        audit_repo=audit_repo,
    )
    barrier = threading.Barrier(2)
    results: list[dict] = []
    errors: list[Exception] = []

    def _worker():
        try:
            barrier.wait(timeout=5)
            results.append(svc_conc.ensure_school_onboarded(school_id=school_id, actor_id=actor_id))
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=_worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert not errors
    assert len(results) == 2
    assert len(school_repo.rows) == 1
    assert len(staff_repo.rows) == 1
    assert {r["sync_status"] for r in results} == {"ONBOARDED", "ALREADY_SYNCHRONIZED"}

    # 3. Verify every column queried by LegacySchoolRepository and LegacyStaffRepository is granted in legacy_readonly_reader.sql
    backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    grant_sql = open(os.path.join(backend_dir, "docs", "sql", "legacy_readonly_reader.sql"), encoding="utf-8").read()
    granted_schools = set(re.findall(r"\b([a-z_]+)\b", re.search(r"GRANT SELECT \((.*?)\) ON public\.schools", grant_sql, re.S).group(1)))
    granted_teachers = set(re.findall(r"\b([a-z_]+)\b", re.search(r"GRANT SELECT \((.*?)\) ON public\.teachers", grant_sql, re.S).group(1)))
    granted_admins = set(re.findall(r"\b([a-z_]+)\b", re.search(r"GRANT SELECT \((.*?)\) ON public\.admin_users", grant_sql, re.S).group(1)))

    for col in ("id", "school_code", "school_name", "status", "approval_status", "official_email", "official_phone", "city", "state", "updated_at", "created_at"):
        assert col in granted_schools
    for col in ("id", "school_id", "teacher_code", "name", "role", "department", "designation", "status", "updated_at", "created_at"):
        assert col in granted_teachers
    for col in ("id", "school_id", "username", "full_name", "role", "status", "updated_at", "created_at"):
        assert col in granted_admins
