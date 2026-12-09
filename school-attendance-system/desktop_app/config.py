import os
import socket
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

    DESKTOP_ENV = (
        os.getenv('INDICPRO_DESKTOP_ENV')
        or os.getenv('ERP_ENV')
        or 'development'
    ).strip().lower()

    REQUIRE_HTTPS = (
        os.getenv('INDICPRO_REQUIRE_HTTPS', '').strip().lower() in ('1', 'true', 'yes')
        or DESKTOP_ENV == 'production'
    )

    @classmethod
    def _resolve_api_url(cls) -> str:
        return (
            os.getenv('INDICPRO_API_URL')
            or os.getenv('API_BASE_URL')
            or 'http://118.139.164.30:5000'
        ).strip().rstrip('/')

    @classmethod
    def get_legacy_api_url(cls) -> str:
        raw = (
            os.getenv('INDICPRO_API_URL')
            or os.getenv('API_BASE_URL')
            or cls.API_BASE_URL
        )
        return validate_service_base_url(
            raw,
            require_https=cls.is_https_required(),
            label='LEGACY_API_BASE_URL',
        )

    @classmethod
    def get_erp_api_url(cls) -> str:
        raw = (
            os.getenv('INDICPRO_ERP_API_URL')
            or os.getenv('ERP_API_BASE_URL')
            or cls.ERP_API_BASE_URL
        )
        return validate_service_base_url(
            raw,
            require_https=cls.is_https_required(),
            label='ERP_API_BASE_URL',
        )

    @classmethod
    def is_https_required(cls) -> bool:
        env_val = (
            os.getenv('INDICPRO_DESKTOP_ENV')
            or os.getenv('ERP_ENV')
            or cls.DESKTOP_ENV
        ).strip().lower()
        flag_val = os.getenv('INDICPRO_REQUIRE_HTTPS', '').strip().lower()
        if flag_val in ('1', 'true', 'yes'):
            return True
        if flag_val in ('0', 'false', 'no'):
            return False
        return env_val == 'production' or bool(cls.REQUIRE_HTTPS)

    LEGACY_API_BASE_URL = (
        os.getenv('INDICPRO_API_URL')
        or os.getenv('API_BASE_URL')
        or 'http://118.139.164.30:5000'
    ).strip().rstrip('/')
    API_BASE_URL = LEGACY_API_BASE_URL

    ERP_API_BASE_URL = (
        os.getenv('INDICPRO_ERP_API_URL')
        or os.getenv('ERP_API_BASE_URL')
        or 'http://118.139.164.30:5001'
    ).strip().rstrip('/')

    ERP_CONNECT_TIMEOUT = 3.0
    ERP_READ_TIMEOUT = 15.0
    ERP_BULK_READ_TIMEOUT = 30.0
    ERP_SHORT_TIMEOUT = 3.0
    ERP_TOKEN_RENEW_SKEW_SECONDS = 60
    ERP_ACCESS_CACHE_TTL_SECONDS = 60

    APP_TITLE     = "IndicPro School Attendance — Desktop Portal"
    WINDOW_WIDTH  = 1280
    WINDOW_HEIGHT = 820
