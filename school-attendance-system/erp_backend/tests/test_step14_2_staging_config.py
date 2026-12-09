"""Offline unit tests for Step 14.2 StagingConfig, DB isolation, and test-school restrictions."""

from __future__ import annotations

import hashlib
import shutil
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import create_app
from app.auth.authentication_service import AuthenticationService
from app.auth.password_service import PasswordService
from app.auth.token_service import ERPTokenService
from app.config import load_config
from app.database.migrations import MigrationManager, default_erp_database_dir
from app.legacy.identity_provider import VerifiedLegacyIdentity
from app.utils.exceptions import ConfigurationError, ForbiddenError


_VALID_STAGING_OVERRIDES = {
    "ERP_DATABASE_URL": "postgresql://erp_test_user:testpass@127.0.0.1:5432/erp_test_db",
    "LEGACY_DB_READONLY_URL": "postgresql://erp_legacy_reader:legacypass@127.0.0.1:5432/attendance_db",
    "ERP_SECRET_KEY": "S" * 48,
    "ERP_JWT_SECRET_KEY": "T" * 48,
    "ERP_CONFIRMED_TEST_SCHOOL_CODES": "TESTS01,demo02",
}


def test_staging_config_accepts_erp_test_db_and_enforces_lightweight_pool(monkeypatch):
    monkeypatch.delenv("SECRET_KEY", raising=False)
    cfg = load_config(
        config_name="staging",
        overrides=_VALID_STAGING_OVERRIDES,
        load_dotenv_file=False,
    )
    assert cfg.ERP_ENV == "staging"
    assert cfg.DEBUG is False
    assert cfg.TESTING is False
    assert cfg.ERP_HOST == "127.0.0.1"
    assert cfg.ERP_PORT == 5001
    assert cfg.ERP_DB_POOL_MIN == 1
    assert cfg.ERP_DB_POOL_MAX == 2
    assert cfg.ERP_CONFIRMED_TEST_SCHOOL_CODES == ("TESTS01", "DEMO02")

    sanitized = cfg.to_sanitized_dict()
    assert sanitized["ERP_DB_NAME"] == "erp_test_db"
    assert sanitized["ERP_SECRET_KEY"] == "[REDACTED]"
    assert sanitized["ERP_JWT_SECRET_KEY"] == "[REDACTED]"


@pytest.mark.parametrize(
    "bad_db",
    [
        "erp_db",
        "erp_prod_db",
        "attendance_db",
        "erp_test_scratch_9d7",
        "erp_test_custom",
    ],
)
def test_staging_config_rejects_non_staging_databases(bad_db):
    overrides = {
        **_VALID_STAGING_OVERRIDES,
        "ERP_DATABASE_URL": f"postgresql://erp_test_user:testpass@127.0.0.1:5432/{bad_db}",
    }
    with pytest.raises(ConfigurationError, match="erp_test_db"):
        load_config(config_name="staging", overrides=overrides, load_dotenv_file=False)


def test_staging_config_enforces_pool_secrets_and_test_school_isolation(monkeypatch):
    # Requires test school codes
    with pytest.raises(ConfigurationError, match="ERP_CONFIRMED_TEST_SCHOOL_CODES"):
        load_config(
            config_name="staging",
            overrides={**_VALID_STAGING_OVERRIDES, "ERP_CONFIRMED_TEST_SCHOOL_CODES": ""},
            load_dotenv_file=False,
        )

    # Enforces max DB pool <= 2 on single-CPU VPS
    with pytest.raises(ConfigurationError, match="ERP_DB_POOL_MAX"):
        load_config(
            config_name="staging",
            overrides={**_VALID_STAGING_OVERRIDES, "ERP_DB_POOL_MAX": 3},
            load_dotenv_file=False,
        )

    # Enforces distinct >= 32 char secrets
    with pytest.raises(ConfigurationError, match="ERP_JWT_SECRET_KEY"):
        load_config(
            config_name="staging",
            overrides={**_VALID_STAGING_OVERRIDES, "ERP_JWT_SECRET_KEY": _VALID_STAGING_OVERRIDES["ERP_SECRET_KEY"]},
            load_dotenv_file=False,
        )

    monkeypatch.setenv("SECRET_KEY", _VALID_STAGING_OVERRIDES["ERP_JWT_SECRET_KEY"])
    with pytest.raises(ConfigurationError, match="legacy attendance SECRET_KEY"):
        load_config(config_name="staging", overrides=_VALID_STAGING_OVERRIDES, load_dotenv_file=False)
    monkeypatch.delenv("SECRET_KEY", raising=False)

    # Enforces separate legacy read-only URL
    with pytest.raises(ConfigurationError, match="LEGACY_DB_READONLY_URL"):
        load_config(
            config_name="staging",
            overrides={
                **_VALID_STAGING_OVERRIDES,
                "LEGACY_DB_READONLY_URL": _VALID_STAGING_OVERRIDES["ERP_DATABASE_URL"],
            },
            load_dotenv_file=False,
        )


def test_production_config_preserves_test_db_block(monkeypatch):
    for db_name in ("erp_test_db", "erp_test_scratch_9d7"):
        with pytest.raises(ConfigurationError, match="erp_test_"):
            load_config(
                config_name="production",
                overrides={
                    "ERP_DATABASE_URL": f"postgresql://erp_user:pw@127.0.0.1:5432/{db_name}",
                    "ERP_SECRET_KEY": "P" * 48,
                    "ERP_JWT_SECRET_KEY": "Q" * 48,
                },
                load_dotenv_file=False,
            )

    cfg = load_config(
        config_name="production",
        overrides={
            "ERP_DATABASE_URL": "postgresql://erp_user:pw@127.0.0.1:5432/erp_db",
            "ERP_SECRET_KEY": "P" * 48,
            "ERP_JWT_SECRET_KEY": "Q" * 48,
        },
        load_dotenv_file=False,
    )
    assert cfg.ERP_ENV == "production"


class _FakeCursor:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeConn:
    def cursor(self):
        return _FakeCursor()

    def commit(self):
        return None


class _FakeDB:
    @contextmanager
    def transaction(self):
        yield _FakeConn()

    @contextmanager
    def connection(self):
        yield _FakeConn()

    def close_all(self):
        return None


class _FakeAuditRepo:
    def __init__(self):
        self.events: list[dict] = []

    def insert_erp_audit(self, cur, **kwargs):
        self.events.append(kwargs)


class _FakeRevokedRepo:
    def is_revoked(self, cur, jti):
        return False


class _FakeUserRepo:
    def __init__(self, users_by_username):
        self._users = users_by_username

    def get_by_username(self, cur, username):
        return self._users.get(username)

    def get_by_id(self, cur, user_id):
        for user in self._users.values():
            if user.id == user_id:
                return user
        return None

    def update_last_login(self, cur, user_id):
        return None


def test_staging_blocks_real_school_accounts_across_auth_paths():
    real_school = SimpleNamespace(
        id="11111111-1111-1111-1111-111111111111",
        school_code="REALSCHOOL",
        status="ACTIVE",
    )
    test_school = SimpleNamespace(
        id="22222222-2222-2222-2222-222222222222",
        school_code="TESTS01",
        status="ACTIVE",
    )
    real_staff = SimpleNamespace(
        id="33333333-3333-3333-3333-333333333333",
        school_id=real_school.id,
        staff_code="TCH001",
        role="TEACHER_ADMIN",
        full_name="Real Admin",
        status="active",
    )
    test_staff = SimpleNamespace(
        id="44444444-4444-4444-4444-444444444444",
        school_id=test_school.id,
        staff_code="TCH901",
        role="TEACHER_ADMIN",
        full_name="Test Admin",
        status="active",
    )
    real_cashier = SimpleNamespace(
        id="55555555-5555-5555-5555-555555555555",
        school_id=real_school.id,
        user_code="CSH001",
        role="CASHIER",
        full_name="Real Cashier",
        status="active",
        token_version=1,
        password_hash=PasswordService.hash_password("Secret#123456"),
    )

    school_repo = SimpleNamespace(get_by_id=lambda _cur, sid: {real_school.id: real_school, test_school.id: test_school}.get(sid))
    staff_repo = SimpleNamespace(get_by_id=lambda _cur, uid: {real_staff.id: real_staff, test_staff.id: test_staff}.get(uid))
    audit_repo = _FakeAuditRepo()
    token_svc = ERPTokenService(
        secret_key="U" * 48,
        issuer="indicpro-erp-backend",
        audience="indicpro-erp-clients",
        algorithm="HS256",
        ttl_seconds=900,
    )

    legacy_provider = SimpleNamespace(
        verify_legacy_token=lambda tok: VerifiedLegacyIdentity(
            user_id=real_staff.id if tok == "real-tok" else test_staff.id,
            role="TEACHER_ADMIN",
            user_type="teacher",
            school_id=real_school.id if tok == "real-tok" else test_school.id,
            verification_source="MOCK",
        )
    )

    auth = AuthenticationService(
        db=_FakeDB(),
        token_service=token_svc,
        legacy_provider=legacy_provider,
        school_repo=school_repo,
        staff_repo=staff_repo,
        user_repo=_FakeUserRepo({"real_cashier": real_cashier}),
        revoked_repo=_FakeRevokedRepo(),
        audit_repo=audit_repo,
        allowed_school_codes=("TESTS01",),
    )

    # 1. Real school legacy exchange is blocked & audited
    with pytest.raises(ForbiddenError) as exc1:
        auth.exchange_legacy_token(legacy_token="real-tok")
    assert exc1.value.error_code == "STAGING_REAL_SCHOOL_BLOCKED"
    assert audit_repo.events[-1]["details"]["reason"] == "STAGING_REAL_SCHOOL_BLOCKED"

    # 2. Real school cashier login is blocked & audited
    with pytest.raises(ForbiddenError) as exc2:
        auth.login_cashier(username="real_cashier", password="Secret#123456")
    assert exc2.value.error_code == "STAGING_REAL_SCHOOL_BLOCKED"
    assert audit_repo.events[-1]["action"] == "CASHIER_LOGIN_BLOCKED"

    # 3. Pre-existing token for a real school is blocked per-request
    real_jwt, _ = token_svc.issue_access_token(
        user_id=real_staff.id,
        school_id=real_school.id,
        identity_type="LEGACY_STAFF",
        role="TEACHER_ADMIN",
    )
    claims = token_svc.verify_access_token(real_jwt)
    with pytest.raises(ForbiddenError) as exc3:
        auth.verify_active_erp_identity(claims)
    assert exc3.value.error_code == "STAGING_REAL_SCHOOL_BLOCKED"

    # 4. Confirmed test school succeeds
    ok = auth.exchange_legacy_token(legacy_token="test-tok")
    assert ok["identity"]["school_code"] == "TESTS01"
    test_claims = token_svc.verify_access_token(ok["access_token"])
    verified = auth.verify_active_erp_identity(test_claims)
    assert verified.school_code == "TESTS01"


def test_create_app_wires_staging_school_isolation():
    app = create_app(config_name="staging", config_overrides=_VALID_STAGING_OVERRIDES, load_dotenv_file=False)
    try:
        assert app.extensions["erp_config"].ERP_ENV == "staging"
        assert app.extensions["db"].is_initialized is False
        assert app.extensions["auth_service"]._allowed_school_codes == frozenset({"TESTS01", "DEMO02"})
    finally:
        app.extensions["db"].close_all()


def test_offline_migration_discovery_proposals_and_numbering_gap_compatibility(tmp_path: Path):
    erp_db_dir = default_erp_database_dir()
    mgr = MigrationManager(db=None, erp_database_dir=erp_db_dir)  # type: ignore[arg-type]
    discovered = mgr._discover_migrations()
    versions = [item["version"] for item in discovered]
    assert versions == [f"{idx:03d}" for idx in range(1, 20)]

    proposals_dir = erp_db_dir / "proposals"
    m020 = proposals_dir / "020_school_branding_website_visibility.sql"
    r020 = proposals_dir / "020_school_branding_website_visibility_rollback.sql"
    m021 = proposals_dir / "021_mobile_attendance_devices_and_transport_sync.sql"
    r021 = proposals_dir / "021_mobile_attendance_devices_and_transport_sync_rollback.sql"
    for sql_file in (m020, r020, m021, r021):
        assert sql_file.is_file(), f"Missing staged proposal SQL: {sql_file}"

    # Verify numbering-gap compatibility (e.g. if 021 is promoted alone without 020)
    copied_dir = tmp_path / "erp_db_gap_test"
    shutil.copytree(erp_db_dir / "migrations", copied_dir / "migrations")
    shutil.copy2(m021, copied_dir / "migrations" / m021.name)
    gap_mgr = MigrationManager(db=None, erp_database_dir=copied_dir)  # type: ignore[arg-type]
    gap_versions = [item["version"] for item in gap_mgr._discover_migrations()]
    assert gap_versions[-2:] == ["019", "021"]

    # Verify both 020 and 021 together sort deterministically after 019
    shutil.copy2(m020, copied_dir / "migrations" / m020.name)
    full_mgr = MigrationManager(db=None, erp_database_dir=copied_dir)  # type: ignore[arg-type]
    full_versions = [item["version"] for item in full_mgr._discover_migrations()]
    assert full_versions[-3:] == ["019", "020", "021"]
    assert all(len(hashlib.sha256(Path(item["path"]).read_bytes()).hexdigest()) == 64 for item in full_mgr._discover_migrations())


def test_staging_legacy_sync_excludes_real_schools_and_staff():
    from app.legacy.school_repository import LegacySchoolRecord
    from app.legacy.staff_repository import LegacyStaffRecord
    from app.services.legacy_sync_service import LegacySyncService

    real_sid = "11111111-1111-1111-1111-111111111111"
    test_sid = "22222222-2222-2222-2222-222222222222"

    class _SyncCursor(_FakeCursor):
        def __init__(self):
            self._last_sql = ""

        def execute(self, sql, params=None):
            self._last_sql = str(sql)

        def fetchone(self):
            if "pg_try_advisory_lock" in self._last_sql:
                return (True,)
            return (1,)

    class _SyncConn:
        def __init__(self):
            self._cur = _SyncCursor()

        def cursor(self):
            return self._cur

        def commit(self):
            return None

        def rollback(self):
            return None

    class _SyncDB:
        @contextmanager
        def connection(self):
            yield _SyncConn()

        @contextmanager
        def transaction(self):
            yield _SyncConn()

    legacy_schools = [
        LegacySchoolRecord(
            id=real_sid,
            school_code="REALSCHOOL",
            school_name="Real Private School",
            status="ACTIVE",
            approval_status="APPROVED",
            official_email="real@example.com",
            official_phone="9999999999",
            city="Delhi",
            state="DL",
            updated_at=datetime.now(timezone.utc),
        ),
        LegacySchoolRecord(
            id=test_sid,
            school_code="TESTS01",
            school_name="Confirmed Staging School",
            status="ACTIVE",
            approval_status="APPROVED",
            official_email="test@example.com",
            official_phone="8888888888",
            city="TestCity",
            state="TS",
            updated_at=datetime.now(timezone.utc),
        ),
    ]
    legacy_staff = [
        LegacyStaffRecord(
            id="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
            school_id=real_sid,
            staff_code="TCHREAL1",
            source_table="teachers",
            full_name="Real Teacher",
            raw_role="TEACHER",
            department="Math",
            designation="Teacher",
            status="active",
            updated_at=datetime.now(timezone.utc),
        ),
        LegacyStaffRecord(
            id="bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
            school_id=test_sid,
            staff_code="TCHTEST1",
            source_table="teachers",
            full_name="Test Teacher",
            raw_role="TEACHER",
            department="Science",
            designation="Teacher",
            status="active",
            updated_at=datetime.now(timezone.utc),
        ),
    ]

    inserted_schools = []
    inserted_staff = []
    svc = LegacySyncService(
        erp_db=_SyncDB(),
        legacy_db=SimpleNamespace(),
        confirmed_test_codes=("TESTS01",),
        allowed_school_codes=("TESTS01",),
    )
    svc._legacy_school_repo = SimpleNamespace(fetch_all_schools=lambda _bs: legacy_schools)
    svc._legacy_staff_repo = SimpleNamespace(fetch_all_staff=lambda _bs: legacy_staff)
    svc._audit_repo = SimpleNamespace(insert_platform_audit=lambda *a, **kw: None)
    svc._school_sync = SimpleNamespace(sync_records=lambda _c, recs, dry_run=False: (inserted_schools.extend(recs), SimpleNamespace(to_dict=lambda: {"source_total": len(recs)}))[1])
    svc._staff_sync = SimpleNamespace(sync_records=lambda _c, recs, dry_run=False, projected_schools=None: (inserted_staff.extend(recs), SimpleNamespace(to_dict=lambda: {"source_total": len(recs)}))[1])
    svc._erp_school_repo = SimpleNamespace(
        list_all=lambda _c: [SimpleNamespace(id=test_sid, school_code="TESTS01")]
    )

    out = svc.run(sync_schools=True, sync_staff=True, dry_run=False)
    assert [s.school_code for s in inserted_schools] == ["TESTS01"]
    assert [t.staff_code for t in inserted_staff] == ["TCHTEST1"]
    assert out["staging_filter"] == {
        "enabled": True,
        "filtered_non_allowed_schools": 1,
        "filtered_non_allowed_staff": 1,
    }


def test_staging_platform_admin_and_settings_block_real_schools(monkeypatch):
    from app.services.school_settings_service import SchoolSettingsService
    from app.utils.exceptions import ForbiddenError

    real_sid = "11111111-1111-1111-1111-111111111111"
    real_school = SimpleNamespace(id=real_sid, school_code="REALSCHOOL", status="ACTIVE")

    fetcher_called = []
    svc = SchoolSettingsService(
        db=_FakeDB(),
        file_storage=SimpleNamespace(),
        branding_service=SimpleNamespace(),
        school_repo=SimpleNamespace(get_by_id=lambda _cur, _sid: real_school),
        legacy_school_fetcher=lambda sid: (fetcher_called.append(sid), None)[1],
        allowed_school_codes=("TESTS01",),
    )
    with pytest.raises(ForbiddenError) as exc:
        svc.reset_overridden_fields_from_legacy(
            school_id=real_sid,
            fields=["school_name"],
            actor_id="99999999-9999-9999-9999-999999999999",
            actor_role="TEACHER_ADMIN",
        )
    assert exc.value.error_code == "STAGING_REAL_SCHOOL_BLOCKED"
    assert fetcher_called == []

    # Platform admin endpoint hook blocks real school_id on staging
    app = create_app(config_name="staging", config_overrides=_VALID_STAGING_OVERRIDES, load_dotenv_file=False)
    try:
        from app.api import platform_admin

        monkeypatch.setattr(platform_admin.SchoolRegistryRepository, "get_by_id", lambda self, _cur, _sid: real_school)
        with app.test_request_context(f"/api/erp/platform/schools/{real_sid}/modules"):
            # Simulate Flask view_args routing parameter
            from flask import request as flask_request

            flask_request.view_args = {"school_id": real_sid}
            app.extensions["db"] = _FakeDB()
            with pytest.raises(ForbiddenError) as hook_exc:
                platform_admin._enforce_staging_platform_school_scope()
            assert hook_exc.value.error_code == "STAGING_REAL_SCHOOL_BLOCKED"
    finally:
        app.extensions["db"].close_all()
