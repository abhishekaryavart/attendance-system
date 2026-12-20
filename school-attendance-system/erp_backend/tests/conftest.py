"""Shared pytest fixtures creating and cleaning up isolated erp_test_* scratch databases."""

from __future__ import annotations

import importlib.util
import os
import sys
import threading
import time
import urllib.parse
import weakref
from pathlib import Path
from typing import Any, Callable

import jwt
import pytest

BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app import create_app  # noqa: E402
from app.auth.rate_limiter import BoundedAuthRateLimiter  # noqa: E402
from app.database.migrations import MigrationManager  # noqa: E402
from app.database.pool import DatabaseManager  # noqa: E402


_TEST_RATE_LIMITERS: weakref.WeakSet[BoundedAuthRateLimiter] = weakref.WeakSet()
_ORIG_RATE_LIMITER_INIT = BoundedAuthRateLimiter.__init__


def _tracked_rate_limiter_init(self: BoundedAuthRateLimiter, *args: Any, **kwargs: Any) -> None:
    _ORIG_RATE_LIMITER_INIT(self, *args, **kwargs)
    _TEST_RATE_LIMITERS.add(self)


BoundedAuthRateLimiter.__init__ = _tracked_rate_limiter_init  # type: ignore[method-assign]


@pytest.fixture(autouse=True)
def _isolate_auth_rate_limiters_between_tests():
    """Isolate process-local auth rate-limiter buckets between tests without weakening production limits."""
    for limiter in list(_TEST_RATE_LIMITERS):
        limiter.clear()
    yield
    for limiter in list(_TEST_RATE_LIMITERS):
        limiter.clear()


def _load_shared_db_helpers():
    helpers_path = BACKEND_ROOT.parent / "erp_database" / "tests" / "db_helpers.py"
    spec = importlib.util.spec_from_file_location("erp_shared_db_helpers", helpers_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load shared database helpers from {helpers_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_DB_HELPERS = _load_shared_db_helpers()
PROTECTED_DATABASES = _DB_HELPERS.PROTECTED_DATABASES
OnlineScratchDatabaseRequiredError = _DB_HELPERS.OnlineScratchDatabaseRequiredError
is_online_tunnel_url = _DB_HELPERS.is_online_tunnel_url
validate_destructive_target = _DB_HELPERS.validate_destructive_target


class RedactedURL(str):
    """String subclass whose repr masks credentials in pytest output."""

    def __repr__(self) -> str:
        return "'[REDACTED_DB_URL]'"


def _extract_jwt_exp(token: str) -> int:
    claims = jwt.decode(token, options={"verify_signature": False, "verify_exp": False})
    return int(claims["exp"])


class FreshTokenDict(dict):
    """Thread-safe dict returning valid 900s JWTs via lazy refresh before expiry.

    Preserves 15-minute JWT TTL and expiration enforcement while preventing
    module-scoped tokens from expiring during slower SSH-tunnel test runs.
    """

    def __init__(
        self,
        factories: dict[str, Callable[[], str]] | None = None,
        *,
        refresh_margin_seconds: int = 300,
        clock: Callable[[], float] | None = None,
    ) -> None:
        super().__init__()
        self._factories: dict[str, Callable[[], str]] = {}
        self._cache: dict[str, tuple[str, int]] = {}
        self._margin = max(30, int(refresh_margin_seconds))
        self._clock = clock or time.time
        self._lock = threading.Lock()
        if factories:
            for key, fn in factories.items():
                self.register_minter(key, fn)

    def register_minter(self, key: str, minter: Callable[[], str]) -> str:
        """Register an actor token minter and validate initial issuance."""
        with self._lock:
            self._factories[key] = minter
            self._cache.pop(key, None)
            super().__setitem__(key, None)
        return self._resolve(key)

    def _resolve(self, key: str) -> str:
        with self._lock:
            minter = self._factories.get(key)
            if minter is None:
                return super().__getitem__(key)
            cached = self._cache.get(key)
            now_ts = int(self._clock())
            if cached is not None and now_ts < (cached[1] - self._margin):
                return cached[0]
            token = minter()
            exp_ts = _extract_jwt_exp(token)
            self._cache[key] = (token, exp_ts)
            return token

    def __getitem__(self, key: str) -> str:
        if key in self._factories:
            return self._resolve(key)
        return super().__getitem__(key)

    def get(self, key: str, default: Any = None) -> Any:
        if key in self._factories:
            return self._resolve(key)
        return super().get(key, default)

    def values(self):
        return [self[k] for k in self.keys()]

    def items(self):
        return [(k, self[k]) for k in self.keys()]

    def __repr__(self) -> str:
        return f"FreshTokenDict(keys={list(self.keys())}, tokens='[REDACTED]')"

    def __str__(self) -> str:
        return repr(self)


class FreshEnvDict(dict):
    """Module fixture dict proxy refreshing named token keys lazily while redacting repr."""

    def __init__(
        self,
        data: dict[str, Any],
        token_factories: dict[str, Callable[[], str]],
        *,
        refresh_margin_seconds: int = 300,
    ) -> None:
        super().__init__(data)
        self._token_store = FreshTokenDict(
            token_factories,
            refresh_margin_seconds=refresh_margin_seconds,
        )
        for key in token_factories:
            super().__setitem__(key, "[REDACTED_TOKEN]")

    def __getitem__(self, key: str) -> Any:
        if key in self._token_store:
            return self._token_store[key]
        return super().__getitem__(key)

    def get(self, key: str, default: Any = None) -> Any:
        if key in self._token_store:
            return self._token_store[key]
        return super().get(key, default)

    def __repr__(self) -> str:
        redacted = {
            k: ("[REDACTED_TOKEN]" if (k in self._token_store or k == "tokens") else v)
            for k, v in super().items()
        }
        return repr(redacted)


def build_step9_token_store(
    client,
    *,
    super_admin_creds: tuple[str, str],
    legacy_tokens: dict[str, str],
    cashier_creds: dict[str, tuple[str, str]] | None = None,
) -> FreshTokenDict:
    """Construct a FreshTokenDict backed by real ERP auth login/exchange endpoints."""

    def _post_auth(path: str, payload: dict[str, str]) -> str:
        resp = client.post(path, json=payload)
        assert resp.status_code == 200, resp.get_json()
        return resp.get_json()["data"]["access_token"]

    sa_user, sa_pw = super_admin_creds
    factories: dict[str, Callable[[], str]] = {
        "super_admin": lambda u=sa_user, p=sa_pw: _post_auth(
            "/api/erp/auth/super-admin/login", {"username": u, "password": p}
        )
    }
    for role_key, legacy_tok in legacy_tokens.items():
        factories[role_key] = lambda lt=legacy_tok: _post_auth(
            "/api/erp/auth/exchange", {"legacy_token": lt}
        )
    for role_key, (c_user, c_pw) in (cashier_creds or {}).items():
        factories[role_key] = lambda u=c_user, p=c_pw: _post_auth(
            "/api/erp/auth/cashier/login", {"username": u, "password": p}
        )

    store = FreshTokenDict(factories)

    def _register_cashier(role_key: str, username: str, password: str) -> str:
        return store.register_minter(
            role_key,
            lambda u=username, p=password: _post_auth(
                "/api/erp/auth/cashier/login", {"username": u, "password": p}
            ),
        )

    store.register_cashier = _register_cashier  # type: ignore[attr-defined]
    return store


def get_test_db_manager_kwargs(dsn: str, *, local_maxconn: int = 4) -> dict[str, int]:
    """Return DatabaseManager minconn/maxconn/connect_timeout bounds safe for local or online SSH tunnel."""
    if is_online_tunnel_url(dsn):
        return {
            "minconn": 1,
            "maxconn": max(1, min(local_maxconn, 2)),
            "connect_timeout": 8,
        }
    return {
        "minconn": 1,
        "maxconn": local_maxconn,
        "connect_timeout": 5,
    }


def get_test_app_pool_overrides(
    dsn: str,
    *,
    local_maxconn: int = 8,
    concurrent_auxiliary_conns: int = 0,
) -> dict[str, int]:
    """Return create_app config_overrides bounded within rolconnlimit=5 when running online.

    `concurrent_auxiliary_conns` accounts for any separate test DatabaseManager connections
    kept open simultaneously alongside the Flask application's connection pool.
    """
    if is_online_tunnel_url(dsn):
        # Total role connections on VPS are capped at 5; keep <= 4 active across all test pools.
        online_app_max = max(1, 4 - max(0, int(concurrent_auxiliary_conns)))
        return {
            "ERP_DB_POOL_MIN": 1,
            "ERP_DB_POOL_MAX": min(local_maxconn, online_app_max),
            "ERP_DB_CONNECT_TIMEOUT": 8,
        }
    return {
        "ERP_DB_POOL_MIN": 1,
        "ERP_DB_POOL_MAX": local_maxconn,
        "ERP_DB_CONNECT_TIMEOUT": 5,
    }


def get_test_thread_join_timeout(dsn: str, local_timeout: int = 15) -> int:
    """Return thread join timeout accommodating serialized SSH-tunnel DB calls."""
    return 60 if is_online_tunnel_url(dsn) else local_timeout


def load_local_test_base_url() -> RedactedURL:
    """Load and strictly validate ERP_TEST_DATABASE_URL (local 5432 or SSH tunnel 15432)."""
    try:
        url, _ = _DB_HELPERS.load_test_database_url()
    except RuntimeError:
        pytest.skip("ERP_TEST_DATABASE_URL is not configured.")
    return RedactedURL(url)


def build_scratch_url(base_url: str, db_name: str) -> RedactedURL:
    return RedactedURL(_DB_HELPERS.build_db_url(base_url, db_name))


def create_scratch_db(base_url: str) -> tuple[str, RedactedURL]:
    db_name, scratch_url = _DB_HELPERS.resolve_scratch_target(base_url)
    _DB_HELPERS.create_scratch_database(base_url, db_name)
    return db_name, RedactedURL(scratch_url)


def drop_scratch_db(base_url: str, db_name: str) -> None:
    _DB_HELPERS.drop_scratch_database(base_url, db_name)


@pytest.fixture(scope="session")
def base_test_db_url() -> RedactedURL:
    return load_local_test_base_url()


@pytest.fixture(scope="session")
def migrated_scratch_db_url(base_test_db_url: RedactedURL):
    try:
        db_name, scratch_url = create_scratch_db(base_test_db_url)
    except OnlineScratchDatabaseRequiredError as exc:
        pytest.skip(str(exc))
    minconn, maxconn, connect_timeout = _DB_HELPERS.get_recommended_test_pool_bounds(scratch_url)
    db = DatabaseManager(dsn=scratch_url, minconn=minconn, maxconn=maxconn, connect_timeout=connect_timeout)
    try:
        mgr = MigrationManager(db)
        mgr.apply_all()
        mgr.run_seed()
        yield scratch_url
    finally:
        db.close_all()
        drop_scratch_db(base_test_db_url, db_name)


@pytest.fixture()
def erp_app(migrated_scratch_db_url: RedactedURL):
    minconn, maxconn, connect_timeout = _DB_HELPERS.get_recommended_test_pool_bounds(migrated_scratch_db_url)
    app = create_app(
        config_name="testing",
        config_overrides={
            "ERP_DATABASE_URL": migrated_scratch_db_url,
            "ERP_SECRET_KEY": "test-secret-key-for-pytest-only-not-for-prod-123456",
            "ERP_DB_POOL_MIN": minconn,
            "ERP_DB_POOL_MAX": min(maxconn, 3),
            "ERP_DB_CONNECT_TIMEOUT": connect_timeout,
        },
        load_dotenv_file=False,
    )
    try:
        yield app
    finally:
        app.extensions["db"].close_all()
