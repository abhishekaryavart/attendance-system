"""Secure environment-based configuration for IndicPro ERP Backend."""

from __future__ import annotations

import os
import secrets
import urllib.parse
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from app.utils.exceptions import ConfigurationError
from app.utils.timezone import DEFAULT_SCHOOL_TIMEZONE, resolve_school_tz

_INSECURE_SECRETS = frozenset(
    {
        "changeme",
        "change-me",
        "replace-with-a-long-random-secret-key-at-least-32-chars",
        "replace-with-separate-erp-jwt-secret-key-32-chars-min",
        "secret",
        "dev-secret",
        "test-secret",
        "erp-secret",
        "dev-secret-key-change-in-production-12345",
        "password",
        "123456",
    }
)

_VALID_LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})


def _parse_int(env_key: str, default: int, minimum: int, maximum: int, overrides: dict[str, Any] | None = None) -> int:
    if overrides and env_key in overrides and overrides[env_key] is not None:
        raw = str(overrides[env_key])
    else:
        raw = os.environ.get(env_key)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise ConfigurationError(f"Configuration '{env_key}' must be an integer.") from exc
    if value < minimum or value > maximum:
        raise ConfigurationError(f"Configuration '{env_key}' must be between {minimum} and {maximum}.")
    return value


def _validate_postgres_url(url: str | None, key_name: str) -> str:
    if not url or not url.strip():
        raise ConfigurationError(f"Missing required configuration: {key_name}.")
    cleaned = url.strip()
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme not in ("postgresql", "postgres"):
        raise ConfigurationError(f"'{key_name}' must use postgresql:// or postgres:// scheme.")
    if not parsed.hostname:
        raise ConfigurationError(f"'{key_name}' must include a valid database host.")
    if not parsed.path or parsed.path == "/":
        raise ConfigurationError(f"'{key_name}' must include a target database name.")
    return cleaned


def _parse_exact_code_list(raw: Any) -> tuple[str, ...]:
    if raw is None:
        return ()
    if isinstance(raw, (list, tuple, set, frozenset)):
        items = [str(x).strip().upper() for x in raw if str(x).strip()]
    else:
        items = [part.strip().upper() for part in str(raw).split(",") if part.strip()]
    # Preserve deterministic order without duplicates
    return tuple(dict.fromkeys(items))


def _get_test_database_urls() -> set[str]:
    urls: set[str] = set()
    proc_test = os.environ.get("ERP_TEST_DATABASE_URL")
    if proc_test and proc_test.strip():
        urls.add(proc_test.strip())
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                reg_val, _ = winreg.QueryValueEx(key, "ERP_TEST_DATABASE_URL")
                if isinstance(reg_val, str) and reg_val.strip():
                    urls.add(reg_val.strip())
        except OSError:
            pass
    return urls


class BaseConfig:
    """Base configuration shared across environments."""

    ENV_NAME: str = "development"
    DEBUG: bool = False
    TESTING: bool = False
    DEFAULT_ERP_DB_POOL_MAX: int = 3

    def __init__(self, overrides: dict[str, Any] | None = None) -> None:
        overrides = overrides or {}

        self.ERP_ENV = str(overrides.get("ERP_ENV") or os.environ.get("ERP_ENV") or self.ENV_NAME).strip().lower()
        self.ERP_HOST = str(overrides.get("ERP_HOST") or os.environ.get("ERP_HOST") or "127.0.0.1").strip()
        self.ERP_PORT = _parse_int("ERP_PORT", 5001, 1, 65535, overrides)

        self.ERP_DB_POOL_MIN = _parse_int("ERP_DB_POOL_MIN", 1, 1, 50, overrides)
        self.ERP_DB_POOL_MAX = _parse_int("ERP_DB_POOL_MAX", self.DEFAULT_ERP_DB_POOL_MAX, 1, 100, overrides)
        if self.ERP_DB_POOL_MAX < self.ERP_DB_POOL_MIN:
            raise ConfigurationError("ERP_DB_POOL_MAX must be >= ERP_DB_POOL_MIN.")

        self.ERP_DB_CONNECT_TIMEOUT = _parse_int("ERP_DB_CONNECT_TIMEOUT", 5, 1, 60, overrides)

        log_level = str(overrides.get("ERP_LOG_LEVEL") or os.environ.get("ERP_LOG_LEVEL") or "INFO").strip().upper()
        if log_level not in _VALID_LOG_LEVELS:
            raise ConfigurationError(f"Invalid ERP_LOG_LEVEL '{log_level}'.")
        self.ERP_LOG_LEVEL = log_level

        raw_db_url = overrides.get("ERP_DATABASE_URL", os.environ.get("ERP_DATABASE_URL"))
        self.ERP_DATABASE_URL = _validate_postgres_url(raw_db_url, "ERP_DATABASE_URL")

        # Legacy read-only connection (optional for HTTP server; strictly validated if set; never falls back)
        raw_legacy_url = overrides.get("LEGACY_DB_READONLY_URL", os.environ.get("LEGACY_DB_READONLY_URL"))
        self.LEGACY_DB_READONLY_URL: str | None = (
            _validate_postgres_url(raw_legacy_url, "LEGACY_DB_READONLY_URL")
            if raw_legacy_url and str(raw_legacy_url).strip()
            else None
        )
        self.LEGACY_DB_POOL_MIN = _parse_int("LEGACY_DB_POOL_MIN", 1, 1, 10, overrides)
        self.LEGACY_DB_POOL_MAX = _parse_int("LEGACY_DB_POOL_MAX", 2, 1, 20, overrides)
        if self.LEGACY_DB_POOL_MAX < self.LEGACY_DB_POOL_MIN:
            raise ConfigurationError("LEGACY_DB_POOL_MAX must be >= LEGACY_DB_POOL_MIN.")
        self.LEGACY_DB_CONNECT_TIMEOUT = _parse_int("LEGACY_DB_CONNECT_TIMEOUT", 5, 1, 60, overrides)
        self.LEGACY_DB_STATEMENT_TIMEOUT_MS = _parse_int("LEGACY_DB_STATEMENT_TIMEOUT_MS", 5000, 500, 60000, overrides)

        # Explicit configurable exact list of confirmed test school codes (no prefix inference)
        raw_test_codes = overrides.get("ERP_CONFIRMED_TEST_SCHOOL_CODES", os.environ.get("ERP_CONFIRMED_TEST_SCHOOL_CODES"))
        self.ERP_CONFIRMED_TEST_SCHOOL_CODES = _parse_exact_code_list(raw_test_codes)

        # Legacy token verification endpoint (server-side GET /api/auth/me)
        raw_introspect = overrides.get("ERP_LEGACY_AUTH_INTROSPECT_URL", os.environ.get("ERP_LEGACY_AUTH_INTROSPECT_URL"))
        self.ERP_LEGACY_AUTH_INTROSPECT_URL: str | None = (
            str(raw_introspect).strip() if raw_introspect and str(raw_introspect).strip() else None
        )
        if self.ERP_LEGACY_AUTH_INTROSPECT_URL:
            parsed_introspect = urllib.parse.urlparse(self.ERP_LEGACY_AUTH_INTROSPECT_URL)
            if parsed_introspect.scheme not in ("http", "https") or not parsed_introspect.netloc:
                raise ConfigurationError("ERP_LEGACY_AUTH_INTROSPECT_URL must be a valid http(s) URL.")
        self.ERP_LEGACY_AUTH_TIMEOUT_SECONDS = _parse_int("ERP_LEGACY_AUTH_TIMEOUT_SECONDS", 3, 1, 30, overrides)

        raw_secret = overrides.get("ERP_SECRET_KEY", os.environ.get("ERP_SECRET_KEY"))
        self.ERP_SECRET_KEY = self._resolve_secret_key(raw_secret, "ERP_SECRET_KEY")
        self.SECRET_KEY = self.ERP_SECRET_KEY

        raw_jwt_secret = overrides.get("ERP_JWT_SECRET_KEY", os.environ.get("ERP_JWT_SECRET_KEY"))
        self.ERP_JWT_SECRET_KEY = self._resolve_secret_key(raw_jwt_secret, "ERP_JWT_SECRET_KEY")
        self.ERP_JWT_ISSUER = str(
            overrides.get("ERP_JWT_ISSUER") or os.environ.get("ERP_JWT_ISSUER") or "indicpro-erp-backend"
        ).strip()
        self.ERP_JWT_AUDIENCE = str(
            overrides.get("ERP_JWT_AUDIENCE") or os.environ.get("ERP_JWT_AUDIENCE") or "indicpro-erp-clients"
        ).strip()
        self.ERP_JWT_ALGORITHM = "HS256"
        self.ERP_ACCESS_TOKEN_TTL_SECONDS = _parse_int("ERP_ACCESS_TOKEN_TTL_SECONDS", 900, 60, 86400, overrides)

        # Bounded process-local authentication rate limiting & trusted reverse proxy hops
        self.ERP_AUTH_RATE_LIMIT_WINDOW_SECONDS = _parse_int(
            "ERP_AUTH_RATE_LIMIT_WINDOW_SECONDS", 60, 10, 3600, overrides
        )
        self.ERP_AUTH_RATE_LIMIT_IP_MAX = _parse_int("ERP_AUTH_RATE_LIMIT_IP_MAX", 20, 1, 1000, overrides)
        self.ERP_AUTH_RATE_LIMIT_ACCOUNT_MAX = _parse_int(
            "ERP_AUTH_RATE_LIMIT_ACCOUNT_MAX", 8, 1, 500, overrides
        )
        self.ERP_AUTH_RATE_LIMIT_MAX_KEYS = _parse_int(
            "ERP_AUTH_RATE_LIMIT_MAX_KEYS", 4096, 64, 100000, overrides
        )
        self.ERP_TRUST_PROXY_HOPS = _parse_int("ERP_TRUST_PROXY_HOPS", 0, 0, 10, overrides)

        # Private file storage and Step 7 resource defaults (1 CPU, 2 GB RAM, 40 GB storage)
        default_storage = str((Path(__file__).resolve().parent.parent / "storage" / "private").resolve())
        raw_storage = str(overrides.get("ERP_STORAGE_ROOT") or os.environ.get("ERP_STORAGE_ROOT") or default_storage).strip()
        if not raw_storage:
            raise ConfigurationError("ERP_STORAGE_ROOT cannot be empty.")
        self.ERP_STORAGE_ROOT = str(Path(raw_storage).resolve())
        self.ERP_PHOTO_MAX_BYTES = _parse_int("ERP_PHOTO_MAX_BYTES", 5 * 1024 * 1024, 10240, 25 * 1024 * 1024, overrides)
        self.ERP_PHOTO_MAX_WIDTH = _parse_int("ERP_PHOTO_MAX_WIDTH", 800, 64, 4096, overrides)
        self.ERP_PHOTO_MAX_HEIGHT = _parse_int("ERP_PHOTO_MAX_HEIGHT", 800, 64, 4096, overrides)
        self.ERP_IMAGE_MAX_DECODED_PIXELS = _parse_int(
            "ERP_IMAGE_MAX_DECODED_PIXELS", 12_000_000, 100_000, 100_000_000, overrides
        )
        self.ERP_DOCUMENT_MAX_BYTES = _parse_int(
            "ERP_DOCUMENT_MAX_BYTES", 10 * 1024 * 1024, 10240, 50 * 1024 * 1024, overrides
        )
        self.ERP_IMPORT_MAX_BYTES = _parse_int(
            "ERP_IMPORT_MAX_BYTES", 5 * 1024 * 1024, 1024, 25 * 1024 * 1024, overrides
        )
        self.ERP_IMPORT_MAX_ROWS = _parse_int("ERP_IMPORT_MAX_ROWS", 1000, 1, 10000, overrides)
        self.ERP_IMPORT_PREVIEW_TTL_SECONDS = _parse_int("ERP_IMPORT_PREVIEW_TTL_SECONDS", 1800, 60, 86400, overrides)
        self.ERP_PROMOTION_MAX_BATCH = _parse_int("ERP_PROMOTION_MAX_BATCH", 500, 1, 5000, overrides)
        self.ERP_BILLING_MAX_BATCH = _parse_int("ERP_BILLING_MAX_BATCH", 500, 1, 5000, overrides)
        self.ERP_BILLING_PREVIEW_TTL_SECONDS = _parse_int(
            "ERP_BILLING_PREVIEW_TTL_SECONDS", 1800, 60, 86400, overrides
        )
        self.ERP_PAYMENT_PREVIEW_TTL_SECONDS = _parse_int(
            "ERP_PAYMENT_PREVIEW_TTL_SECONDS", 900, 60, 86400, overrides
        )
        self.ERP_PAYMENT_MAX_ALLOCATIONS = _parse_int(
            "ERP_PAYMENT_MAX_ALLOCATIONS", 100, 1, 500, overrides
        )
        self.ERP_API_DEFAULT_LIMIT = _parse_int("ERP_API_DEFAULT_LIMIT", 50, 1, 100, overrides)
        self.ERP_API_MAX_LIMIT = _parse_int("ERP_API_MAX_LIMIT", 100, 1, 500, overrides)
        raw_tz = str(
            overrides.get("ERP_DEFAULT_SCHOOL_TIMEZONE")
            or os.environ.get("ERP_DEFAULT_SCHOOL_TIMEZONE")
            or DEFAULT_SCHOOL_TIMEZONE
        ).strip()
        try:
            resolved_tz, _ = resolve_school_tz(raw_tz)
        except Exception as exc:
            raise ConfigurationError(f"Invalid ERP_DEFAULT_SCHOOL_TIMEZONE '{raw_tz}'.") from exc
        self.ERP_DEFAULT_SCHOOL_TIMEZONE = resolved_tz
        self.MAX_CONTENT_LENGTH = max(self.ERP_DOCUMENT_MAX_BYTES, self.ERP_IMPORT_MAX_BYTES, self.ERP_PHOTO_MAX_BYTES) + (
            1024 * 1024
        )

        self.JSON_SORT_KEYS = False
        self.PROPAGATE_EXCEPTIONS = False

    def _resolve_secret_key(self, raw_secret: str | None, key_name: str) -> str:
        if raw_secret and raw_secret.strip():
            return raw_secret.strip()
        # Ephemeral secret for local development/testing only (never allowed in production)
        return secrets.token_urlsafe(48)

    def to_sanitized_dict(self) -> dict[str, Any]:
        """Return safe configuration summary with zero secrets or credentials."""
        parsed = urllib.parse.urlparse(self.ERP_DATABASE_URL)
        return {
            "ERP_ENV": self.ERP_ENV,
            "ERP_HOST": self.ERP_HOST,
            "ERP_PORT": self.ERP_PORT,
            "DEBUG": self.DEBUG,
            "TESTING": self.TESTING,
            "ERP_DB_HOST": parsed.hostname,
            "ERP_DB_PORT": parsed.port,
            "ERP_DB_NAME": parsed.path.lstrip("/"),
            "ERP_DB_POOL_MIN": self.ERP_DB_POOL_MIN,
            "ERP_DB_POOL_MAX": self.ERP_DB_POOL_MAX,
            "ERP_DB_CONNECT_TIMEOUT": self.ERP_DB_CONNECT_TIMEOUT,
            "LEGACY_DB_CONFIGURED": self.LEGACY_DB_READONLY_URL is not None,
            "ERP_CONFIRMED_TEST_SCHOOL_CODES_COUNT": len(self.ERP_CONFIRMED_TEST_SCHOOL_CODES),
            "ERP_ACCESS_TOKEN_TTL_SECONDS": self.ERP_ACCESS_TOKEN_TTL_SECONDS,
            "ERP_DEFAULT_SCHOOL_TIMEZONE": self.ERP_DEFAULT_SCHOOL_TIMEZONE,
            "ERP_LOG_LEVEL": self.ERP_LOG_LEVEL,
            "ERP_STORAGE_ROOT_CONFIGURED": bool(self.ERP_STORAGE_ROOT),
            "ERP_IMPORT_MAX_ROWS": self.ERP_IMPORT_MAX_ROWS,
            "ERP_PROMOTION_MAX_BATCH": self.ERP_PROMOTION_MAX_BATCH,
            "ERP_SECRET_KEY": "[REDACTED]",
            "ERP_JWT_SECRET_KEY": "[REDACTED]",
            "ERP_DATABASE_URL": "[REDACTED]",
            "LEGACY_DB_READONLY_URL": "[REDACTED]" if self.LEGACY_DB_READONLY_URL else None,
        }

    def __repr__(self) -> str:
        return f"<{type(self).__name__} env={self.ERP_ENV} host={self.ERP_HOST}:{self.ERP_PORT}>"


class DevelopmentConfig(BaseConfig):
    ENV_NAME = "development"
    DEBUG = False


class TestingConfig(BaseConfig):
    ENV_NAME = "testing"
    DEBUG = False
    TESTING = True


def _validate_strict_secret_key(raw_secret: str | None, key_name: str, env_label: str) -> str:
    if not raw_secret or not raw_secret.strip():
        raise ConfigurationError(f"{key_name} is required in {env_label}.")
    cleaned = raw_secret.strip()
    if len(cleaned) < 32:
        raise ConfigurationError(f"{key_name} in {env_label} must be at least 32 characters.")
    if cleaned.lower() in _INSECURE_SECRETS:
        raise ConfigurationError(f"Insecure default {key_name} is forbidden in {env_label}.")
    return cleaned


class StagingConfig(BaseConfig):
    """Hardened single-host staging configuration restricted to erp_test_db and test schools."""

    ENV_NAME = "staging"
    DEBUG = False
    TESTING = False
    DEFAULT_ERP_DB_POOL_MAX = 2

    def __init__(self, overrides: dict[str, Any] | None = None) -> None:
        super().__init__(overrides=overrides)
        if self.DEBUG:
            raise ConfigurationError("Flask DEBUG must be disabled in staging.")
        if self.TESTING:
            raise ConfigurationError("Flask TESTING must be disabled in staging.")

        parsed = urllib.parse.urlparse(self.ERP_DATABASE_URL)
        db_name = parsed.path.lstrip("/")
        if db_name != "erp_test_db":
            raise ConfigurationError(
                "Staging configuration must target 'erp_test_db' only (never erp_db or scratch databases)."
            )
        if self.ERP_DB_POOL_MAX > 2:
            raise ConfigurationError(
                "Staging ERP_DB_POOL_MAX must not exceed 2 on the single-CPU staging VPS."
            )

        legacy_secret = os.environ.get("SECRET_KEY", "").strip()
        if legacy_secret and self.ERP_JWT_SECRET_KEY == legacy_secret:
            raise ConfigurationError("ERP_JWT_SECRET_KEY must not match legacy attendance SECRET_KEY.")
        if self.ERP_SECRET_KEY == self.ERP_JWT_SECRET_KEY:
            raise ConfigurationError("ERP_JWT_SECRET_KEY must be separate from ERP_SECRET_KEY in staging.")
        if self.LEGACY_DB_READONLY_URL and self.LEGACY_DB_READONLY_URL == self.ERP_DATABASE_URL:
            raise ConfigurationError("LEGACY_DB_READONLY_URL must be separate from ERP_DATABASE_URL.")
        if not self.ERP_CONFIRMED_TEST_SCHOOL_CODES:
            raise ConfigurationError(
                "Staging configuration requires non-empty ERP_CONFIRMED_TEST_SCHOOL_CODES for test-school isolation."
            )

    def _resolve_secret_key(self, raw_secret: str | None, key_name: str) -> str:
        return _validate_strict_secret_key(raw_secret, key_name, "staging")


class ProductionConfig(BaseConfig):
    ENV_NAME = "production"
    DEBUG = False
    TESTING = False
    DEFAULT_ERP_DB_POOL_MAX = 2

    def __init__(self, overrides: dict[str, Any] | None = None) -> None:
        super().__init__(overrides=overrides)
        if self.DEBUG:
            raise ConfigurationError("Flask DEBUG must be disabled in production.")

        parsed = urllib.parse.urlparse(self.ERP_DATABASE_URL)
        db_name = parsed.path.lstrip("/")
        if db_name.startswith("erp_test_"):
            raise ConfigurationError("Production configuration cannot use a scratch erp_test_* database.")
        if self.ERP_DATABASE_URL in _get_test_database_urls():
            raise ConfigurationError("Production configuration cannot use ERP_TEST_DATABASE_URL.")

        legacy_secret = os.environ.get("SECRET_KEY", "").strip()
        if legacy_secret and self.ERP_JWT_SECRET_KEY == legacy_secret:
            raise ConfigurationError("ERP_JWT_SECRET_KEY must not match legacy attendance SECRET_KEY.")
        if self.ERP_SECRET_KEY == self.ERP_JWT_SECRET_KEY:
            raise ConfigurationError("ERP_JWT_SECRET_KEY must be separate from ERP_SECRET_KEY in production.")
        if self.LEGACY_DB_READONLY_URL and self.LEGACY_DB_READONLY_URL == self.ERP_DATABASE_URL:
            raise ConfigurationError("LEGACY_DB_READONLY_URL must be separate from ERP_DATABASE_URL.")

    def _resolve_secret_key(self, raw_secret: str | None, key_name: str) -> str:
        return _validate_strict_secret_key(raw_secret, key_name, "production")


_CONFIG_MAP = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "staging": StagingConfig,
    "production": ProductionConfig,
}


def load_config(
    config_name: str | None = None,
    overrides: dict[str, Any] | None = None,
    load_dotenv_file: bool = True,
) -> BaseConfig:
    """Load validated environment configuration without printing secrets."""
    if load_dotenv_file:
        env_path = Path(__file__).resolve().parent.parent / ".env"
        if env_path.exists():
            load_dotenv(dotenv_path=env_path, override=False)

    env_name = (
        config_name
        or (overrides or {}).get("ERP_ENV")
        or os.environ.get("ERP_ENV")
        or "development"
    ).strip().lower()

    cfg_cls = _CONFIG_MAP.get(env_name)
    if cfg_cls is None:
        raise ConfigurationError(
            f"Unsupported ERP_ENV '{env_name}'. Expected one of: {', '.join(sorted(_CONFIG_MAP))}."
        )
    return cfg_cls(overrides=overrides)
