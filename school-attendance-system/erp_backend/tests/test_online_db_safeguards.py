"""Tests for online SSH tunnel test safeguards and controlled scratch DB lifecycle."""

from __future__ import annotations

import time

import pytest

from app.auth.token_service import ERPTokenService
from app.utils.exceptions import UnauthorizedError
from tests.conftest import (
    _DB_HELPERS,
    PROTECTED_DATABASES,
    FreshEnvDict,
    FreshTokenDict,
    OnlineScratchDatabaseRequiredError,
    RedactedURL,
    create_scratch_db,
    drop_scratch_db,
    get_test_app_pool_overrides,
    get_test_db_manager_kwargs,
    get_test_thread_join_timeout,
    is_online_tunnel_url,
    load_local_test_base_url,
    validate_destructive_target,
)


def test_allowed_ports_and_local_postgres_preservation():
    parsed_local, db_local = _DB_HELPERS.validate_test_url(
        "postgresql://postgres:pw@127.0.0.1:5432/postgres",
        allow_local_maintenance_postgres=True,
    )
    assert parsed_local.port == 5432
    assert db_local == "postgres"
    assert not is_online_tunnel_url("postgresql://postgres:pw@127.0.0.1:5432/postgres")

    parsed_online, db_online = _DB_HELPERS.validate_test_url(
        "postgresql://erp_test_user:pw@127.0.0.1:15432/erp_test_db?sslmode=prefer",
        allow_local_maintenance_postgres=True,
    )
    assert parsed_online.port == 15432
    assert db_online == "erp_test_db"
    assert is_online_tunnel_url("postgresql://erp_test_user:pw@127.0.0.1:15432/erp_test_db?sslmode=prefer")

    for bad_url in (
        "postgresql://erp_test_user:pw@118.139.164.30:15432/erp_test_db",
        "postgresql://erp_test_user:pw@127.0.0.1:5433/erp_test_db",
        "postgresql://erp_test_user:pw@127.0.0.1:15432/postgres",
    ):
        with pytest.raises(ValueError):
            _DB_HELPERS.validate_test_url(bad_url)


@pytest.mark.parametrize(
    "protected_db",
    sorted(PROTECTED_DATABASES | {"erp_test_db"}),
)
def test_protected_and_permanent_databases_rejected_as_destructive_targets(protected_db: str):
    online_url = "postgresql://erp_test_user:pw@127.0.0.1:15432/erp_test_db?sslmode=prefer"
    local_url = "postgresql://postgres:pw@127.0.0.1:5432/postgres"

    if protected_db != "erp_test_db" and protected_db != "postgres":
        with pytest.raises(ValueError):
            _DB_HELPERS.validate_test_url(f"postgresql://u:pw@127.0.0.1:15432/{protected_db}")

    for online_mode in (False, True):
        with pytest.raises(ValueError):
            validate_destructive_target(protected_db, online_mode=online_mode)

    with pytest.raises(ValueError):
        drop_scratch_db(online_url, protected_db)
    with pytest.raises(ValueError):
        drop_scratch_db(local_url, protected_db)


def test_online_scratch_requires_admin_provisioned_db_and_opt_in(monkeypatch):
    online_url = "postgresql://erp_test_user:pw@127.0.0.1:15432/erp_test_db?sslmode=prefer"
    monkeypatch.delenv("ERP_ALLOW_ONLINE_DESTRUCTIVE_TESTS", raising=False)
    monkeypatch.delenv("ERP_ONLINE_SCRATCH_DATABASE_URL", raising=False)

    with pytest.raises(OnlineScratchDatabaseRequiredError):
        create_scratch_db(online_url)

    # Opt-in without provisioning URL fails cleanly
    monkeypatch.setenv("ERP_ALLOW_ONLINE_DESTRUCTIVE_TESTS", "1")
    with pytest.raises(OnlineScratchDatabaseRequiredError):
        create_scratch_db(online_url)

    # Provisioned URL pointing to permanent erp_test_db or erp_db is rejected
    for forbidden_target in ("erp_test_db", "erp_db", "attendance_db", "attendance_test_db", "postgres"):
        monkeypatch.setenv(
            "ERP_ONLINE_SCRATCH_DATABASE_URL",
            f"postgresql://erp_test_user:pw@127.0.0.1:15432/{forbidden_target}",
        )
        with pytest.raises(ValueError):
            _DB_HELPERS.load_online_scratch_database_url()


def test_pool_bounds_and_redacted_url_representation():
    online_url = RedactedURL("postgresql://erp_test_user:Secret123!@127.0.0.1:15432/erp_test_db?sslmode=prefer")
    local_url = RedactedURL("postgresql://postgres:Secret123!@127.0.0.1:5432/postgres")

    assert repr(online_url) == "'[REDACTED_DB_URL]'"
    assert "Secret123" not in repr(online_url)

    assert _DB_HELPERS.get_recommended_test_pool_bounds(online_url) == (1, 2, 8)
    assert _DB_HELPERS.get_recommended_test_pool_bounds(local_url) == (1, 4, 5)


def test_configured_online_test_database_read_only_readiness():
    base_url = load_local_test_base_url()
    if not is_online_tunnel_url(base_url):
        pytest.skip("Current ERP_TEST_DATABASE_URL targets local port 5432.")

    info = _DB_HELPERS.verify_local_postgres(base_url)
    assert info["mode"] == "ONLINE_SSH_TUNNEL"
    assert info["client_port"] == 15432
    assert info["server_port"] == 5432
    assert info["maintenance_db"] == "erp_test_db"
    assert info["rolsuper"] is False
    assert info["rolcreatedb"] is False
    assert info["rolconnlimit"] == 5


def test_fresh_token_store_preserves_ttl_refreshes_and_redacts_secrets():
    svc = ERPTokenService(
        secret_key="test-fresh-token-store-secret-key-at-least-64-bytes-long-padding",
        issuer="indicpro-erp-backend",
        audience="indicpro-erp-clients",
        ttl_seconds=900,
    )
    mint_calls = 0
    fake_now = [float(int(time.time()))]

    def _mint_cashier() -> str:
        nonlocal mint_calls
        mint_calls += 1
        tok, ttl = svc.issue_access_token(
            user_id="00000000-0000-0000-0000-000000000101",
            school_id="00000000-0000-0000-0000-000000000202",
            identity_type="ERP_CASHIER",
            role="CASHIER",
            token_version=2,
        )
        assert ttl == 900
        return tok

    store = FreshTokenDict({"cashier_a": _mint_cashier}, refresh_margin_seconds=300, clock=lambda: fake_now[0])
    assert mint_calls == 1
    t1 = store["cashier_a"]
    assert mint_calls == 1
    assert repr(store) == "FreshTokenDict(keys=['cashier_a'], tokens='[REDACTED]')"
    assert t1 not in repr(store) and t1 not in str(store)

    claims1 = svc.verify_access_token(t1)
    assert (claims1.exp - claims1.iat) == 900
    assert claims1.token_version == 2
    assert claims1.role == "CASHIER"

    # Within refresh window (< 600s elapsed): cached token reused cleanly
    fake_now[0] += 300
    assert store["cashier_a"] == t1
    assert mint_calls == 1

    # Near expiry window (>= 600s elapsed): fresh 900s token minted transparently
    fake_now[0] += 350
    t2 = store["cashier_a"]
    assert mint_calls == 2
    assert t2 != t1
    claims2 = svc.verify_access_token(t2)
    assert claims2.token_version == 2
    assert claims2.school_id == "00000000-0000-0000-0000-000000000202"

    # Real JWT expiry validation stays strictly enforced
    expired_svc = ERPTokenService(
        secret_key="test-fresh-token-store-secret-key-at-least-64-bytes-long-padding",
        issuer="indicpro-erp-backend",
        audience="indicpro-erp-clients",
        ttl_seconds=-5,
    )
    expired_tok, _ = expired_svc.issue_access_token(
        user_id="00000000-0000-0000-0000-000000000101",
        school_id="00000000-0000-0000-0000-000000000202",
        identity_type="ERP_CASHIER",
        role="CASHIER",
        token_version=2,
    )
    with pytest.raises(UnauthorizedError) as exc_info:
        svc.verify_access_token(expired_tok)
    assert exc_info.value.error_code == "TOKEN_EXPIRED"

    env_proxy = FreshEnvDict({"sch_id": "s1"}, {"tok_cashier": _mint_cashier})
    assert t1 not in repr(env_proxy) and "REDACTED_TOKEN" in repr(env_proxy)


def test_centralized_pool_budget_accounts_for_simultaneous_connections():
    online_dsn = "postgresql://erp_test_user:pw@127.0.0.1:15432/erp_test_scratch_9d7?sslmode=prefer"
    local_dsn = "postgresql://postgres:pw@127.0.0.1:5432/postgres"

    # Single active pool (setup db closed): max 4 <= 5 rolconnlimit, connect_timeout=8
    assert get_test_app_pool_overrides(online_dsn, local_maxconn=14) == {
        "ERP_DB_POOL_MIN": 1,
        "ERP_DB_POOL_MAX": 4,
        "ERP_DB_CONNECT_TIMEOUT": 8,
    }
    # Simultaneous auxiliary db (maxconn=2) + app pool (maxconn=2) = 4 <= 5 rolconnlimit
    aux = get_test_db_manager_kwargs(online_dsn, local_maxconn=10)
    app_ov = get_test_app_pool_overrides(
        online_dsn, local_maxconn=10, concurrent_auxiliary_conns=aux["maxconn"]
    )
    assert aux == {"minconn": 1, "maxconn": 2, "connect_timeout": 8}
    assert app_ov == {"ERP_DB_POOL_MIN": 1, "ERP_DB_POOL_MAX": 2, "ERP_DB_CONNECT_TIMEOUT": 8}
    assert aux["maxconn"] + app_ov["ERP_DB_POOL_MAX"] <= 4
    assert get_test_thread_join_timeout(online_dsn, 15) == 60

    # Local preserves full sizes and local timeouts
    assert get_test_app_pool_overrides(local_dsn, local_maxconn=14) == {
        "ERP_DB_POOL_MIN": 1,
        "ERP_DB_POOL_MAX": 14,
        "ERP_DB_CONNECT_TIMEOUT": 5,
    }
    assert get_test_db_manager_kwargs(local_dsn, local_maxconn=10) == {
        "minconn": 1,
        "maxconn": 10,
        "connect_timeout": 5,
    }
    assert get_test_thread_join_timeout(local_dsn, 15) == 15

    # Pool error sanitization maps pgcode 53300 (too_many_connections) & OperationalError -> 503 DATABASE_UNAVAILABLE
    import psycopg2
    from app.database.pool import DatabaseManager, sanitize_db_error

    class FakeTooMany:
        pgcode = "53300"
        diag = None

    err = sanitize_db_error(FakeTooMany())
    assert err.status_code == 503 and err.error_code == "DATABASE_UNAVAILABLE"
    assert sanitize_db_error(psycopg2.OperationalError("connection failed")).error_code == "DATABASE_UNAVAILABLE"
    with pytest.raises(ValueError):
        DatabaseManager(dsn=local_dsn, minconn=1, maxconn=1, connect_timeout=5, pool_acquire_timeout=0)
