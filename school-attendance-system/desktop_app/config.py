import os
import socket
import sys
from urllib.parse import urlparse

_FORBIDDEN_DB_SCHEMES = frozenset(
    {
        "postgres",
        "postgresql",
        "psycopg2",
        "sqlite",
        "mysql",
        "mariadb",
        "mssql",
        "mongodb",
        "redis",
        "file",
    }
)


def _local_backend_reachable(host: str = '127.0.0.1', port: int = 5000) -> bool:
    """Quick TCP check — does NOT make an HTTP request."""
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


def validate_service_base_url(
    raw_url: str,
    *,
    require_https: bool = False,
    label: str = "API_BASE_URL",
) -> str:
    """Validate an HTTP/HTTPS API base URL; forbid DB schemes and enforce HTTPS in production."""
    cleaned = (raw_url or "").strip().rstrip("/")
    if not cleaned:
        raise ValueError(f"{label} must be a non-empty HTTP/HTTPS URL.")

    parsed = urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme in _FORBIDDEN_DB_SCHEMES:
        raise ValueError(f"{label} must never use direct database or file scheme '{scheme}'.")
    if scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"{label} must be a valid http:// or https:// base URL.")

    if require_https and scheme != "https":
        raise ValueError(
            f"{label} requires an https:// connection when running in production mode."
        )

    return cleaned


class DesktopConfig:
    SECRET_KEY = os.getenv('DESKTOP_SECRET_KEY', 'desktop-admin-secret-key-4815162342')

    PRODUCTION_BASE_URL = 'https://erp.indicpro.com'
    DEFAULT_STAGING_ERP_API_URL = 'http://127.0.0.1:15001'
    DEFAULT_DEV_LEGACY_API_URL = 'http://118.139.164.30:5000'

    DESKTOP_ENV = (
        os.getenv('INDICPRO_DESKTOP_ENV')
        or os.getenv('ERP_ENV')
        or ('production' if getattr(sys, 'frozen', False) else 'development')
    ).strip().lower()

    REQUIRE_HTTPS = (
        os.getenv('INDICPRO_REQUIRE_HTTPS', '').strip().lower() in ('1', 'true', 'yes')
        or DESKTOP_ENV == 'production'
        or bool(getattr(sys, 'frozen', False))
    )

    @classmethod
    def _is_frozen_production(cls) -> bool:
        return bool(getattr(sys, 'frozen', False)) and cls.get_desktop_env() == 'production'

    @classmethod
    def _resolve_api_url(cls) -> str:
        fallback = cls.PRODUCTION_BASE_URL if cls.get_desktop_env() == 'production' else cls.DEFAULT_DEV_LEGACY_API_URL
        return (
            os.getenv('INDICPRO_API_URL')
            or os.getenv('API_BASE_URL')
            or fallback
        ).strip().rstrip('/')

    @classmethod
    def get_legacy_api_url(cls) -> str:
        env_raw = (os.getenv('INDICPRO_API_URL') or os.getenv('API_BASE_URL') or '').strip()
        if env_raw:
            raw = env_raw
        elif cls.get_desktop_env() == 'production':
            raw = cls.PRODUCTION_BASE_URL
        else:
            raw = cls.API_BASE_URL
        return validate_service_base_url(
            raw,
            require_https=cls.is_https_required(),
            label='LEGACY_API_BASE_URL',
        )

    @classmethod
    def get_desktop_env(cls) -> str:
        return (
            os.getenv('INDICPRO_DESKTOP_ENV')
            or os.getenv('ERP_ENV')
            or ('production' if getattr(sys, 'frozen', False) else cls.DESKTOP_ENV)
            or 'development'
        ).strip().lower()

    @classmethod
    def get_erp_api_url(cls) -> str:
        env_raw = (
            os.getenv('INDICPRO_ERP_API_URL')
            or os.getenv('ERP_API_BASE_URL')
            or ''
        ).strip()
        if env_raw:
            raw = env_raw
        else:
            class_override = (cls.ERP_API_BASE_URL or '').strip()
            if cls.get_desktop_env() == 'production':
                if cls._is_frozen_production():
                    raw = (
                        class_override
                        if class_override and class_override.startswith('https://') and class_override != cls.DEFAULT_STAGING_ERP_API_URL
                        else cls.PRODUCTION_BASE_URL
                    )
                elif not class_override or class_override == cls.DEFAULT_STAGING_ERP_API_URL:
                    raise ValueError(
                        'ERP_API_BASE_URL must be explicitly configured with an https:// endpoint in production mode.'
                    )
                else:
                    raw = class_override
            else:
                raw = class_override or cls.DEFAULT_STAGING_ERP_API_URL
        return validate_service_base_url(
            raw,
            require_https=cls.is_https_required(),
            label='ERP_API_BASE_URL',
        )

    @classmethod
    def is_https_required(cls) -> bool:
        env_val = cls.get_desktop_env()
        flag_val = os.getenv('INDICPRO_REQUIRE_HTTPS', '').strip().lower()
        if flag_val in ('1', 'true', 'yes'):
            return True
        if flag_val in ('0', 'false', 'no'):
            return False if not cls._is_frozen_production() else True
        return env_val == 'production' or bool(cls.REQUIRE_HTTPS)

    LEGACY_API_BASE_URL = (
        os.getenv('INDICPRO_API_URL')
        or os.getenv('API_BASE_URL')
        or (PRODUCTION_BASE_URL if DESKTOP_ENV == 'production' else DEFAULT_DEV_LEGACY_API_URL)
    ).strip().rstrip('/')
    API_BASE_URL = LEGACY_API_BASE_URL

    ERP_API_BASE_URL = (
        os.getenv('INDICPRO_ERP_API_URL')
        or os.getenv('ERP_API_BASE_URL')
        or (PRODUCTION_BASE_URL if DESKTOP_ENV == 'production' else DEFAULT_STAGING_ERP_API_URL)
    ).strip().rstrip('/')

    ERP_CONNECT_TIMEOUT = 3.0
    ERP_READ_TIMEOUT = 15.0
    ERP_BULK_READ_TIMEOUT = 120.0
    ERP_SHORT_TIMEOUT = 3.0
    ERP_PRELOAD_READ_TIMEOUT = float(os.getenv('INDICPRO_ERP_PRELOAD_TIMEOUT', '6.0') or '6.0')
    ERP_PRELOAD_STAGE1_DELAY_SECONDS = max(
        0.0,
        float(os.getenv('INDICPRO_ERP_PRELOAD_STAGE1_DELAY', '0.5') or '0.5'),
    )
    ERP_PRELOAD_STAGE2_DELAY_SECONDS = max(
        0.0,
        float(os.getenv('INDICPRO_ERP_PRELOAD_STAGE2_DELAY', '1.5') or '1.5'),
    )
    ERP_TOKEN_RENEW_SKEW_SECONDS = 60
    ERP_ACCESS_CACHE_TTL_SECONDS = 60
    ERP_CACHE_TTL_SECONDS = max(30, int(os.getenv('INDICPRO_ERP_CACHE_TTL_SECONDS', '300') or '300'))
    ERP_CACHE_PAGE_LIMIT = 100
    ERP_CACHE_MAX_PAGES = 50

    APP_TITLE     = "IndicPro School Attendance — Desktop Portal"
    WINDOW_WIDTH  = 1280
    WINDOW_HEIGHT = 820
