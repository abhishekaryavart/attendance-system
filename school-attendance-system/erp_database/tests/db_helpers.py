"""Shared sanitized PostgreSQL helpers for Step 2D ERP schema validation."""

from __future__ import annotations

import os
import re
import secrets
import urllib.parse
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

import psycopg2
from psycopg2 import sql

ERP_DB_ROOT = Path(__file__).resolve().parent.parent
MIGRATIONS_DIR = ERP_DB_ROOT / "migrations"
ROLLBACKS_DIR = ERP_DB_ROOT / "rollbacks"
SEED_FILE = ERP_DB_ROOT / "seed.sql"

MIGRATION_FILES = [
    "001_core.sql",
    "002_module_control.sql",
    "003_files.sql",
    "004_academics.sql",
    "005_students.sql",
    "006_billing.sql",
    "007_payments.sql",
    "008_exams.sql",
    "009_transport.sql",
    "010_communication.sql",
    "011_reports_views.sql",
    "012_attendance_module_control.sql",
    "013_platform_authentication.sql",
    "014_academic_progression.sql",
    "015_student_management_extensions.sql",
    "016_comprehensive_student_profile.sql",
    "017_billing_and_fee_extensions.sql",
    "018_school_settings_and_branding.sql",
    "019_payment_and_financial_extensions.sql",
    "020_school_branding_website_visibility.sql",
    "021_mobile_attendance_devices_and_transport_sync.sql",
]

ROLLBACK_FILES = [
    "021_mobile_attendance_devices_and_transport_sync_rollback.sql",
    "020_school_branding_website_visibility_rollback.sql",
    "019_payment_and_financial_extensions_rollback.sql",
    "018_school_settings_and_branding_rollback.sql",
    "017_billing_and_fee_extensions_rollback.sql",
    "016_comprehensive_student_profile_rollback.sql",
    "015_student_management_extensions_rollback.sql",
    "014_academic_progression_rollback.sql",
    "013_platform_authentication_rollback.sql",
    "012_attendance_module_control_rollback.sql",
    "011_reports_views_rollback.sql",
    "010_communication_rollback.sql",
    "009_transport_rollback.sql",
    "008_exams_rollback.sql",
    "007_payments_rollback.sql",
    "006_billing_rollback.sql",
    "005_students_rollback.sql",
    "004_academics_rollback.sql",
    "003_files_rollback.sql",
    "002_module_control_rollback.sql",
    "001_core_rollback.sql",
]


ALLOWED_TEST_PORTS = frozenset({5432, 15432})
PERMANENT_ONLINE_TEST_DB = "erp_test_db"
PROTECTED_DATABASES = frozenset(
    {
        "attendance_db",
        "attendance_test_db",
        "erp_db",
        "yogmath",
        "sdc_sso",
        "postgres",
        "template0",
        "template1",
    }
)
ONLINE_SCRATCH_DB_PREFIXES = ("erp_test_scratch", "erp_scratch_")
_EPHEMERAL_SCRATCH_RE = re.compile(r"^erp_test_\d{8}_\d{6}_[0-9a-f]{6}$")


class OnlineScratchDatabaseRequiredError(RuntimeError):
    """Raised when online destructive/scratch DB tests lack an admin-provisioned scratch DB."""


def is_online_tunnel_url(db_url: str) -> bool:
    """Return True when the configured test URL targets the approved SSH tunnel port 15432."""
    return urllib.parse.urlparse(db_url).port == 15432


def _read_user_env_or_registry(var_name: str) -> tuple[str | None, str]:
    val = os.environ.get(var_name)
    if val and val.strip():
        return val.strip(), "PROCESS_ENV"
    if os.name == "nt":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                reg_val, _ = winreg.QueryValueEx(key, var_name)
            if isinstance(reg_val, str) and reg_val.strip():
                return reg_val.strip(), "HKCU_REGISTRY"
        except OSError:
            pass
    return None, "UNSET"


def validate_test_url(url: str, *, allow_local_maintenance_postgres: bool = True) -> tuple[urllib.parse.ParseResult, str]:
    """Enforce localhost/127.0.0.1, approved ports (5432 local, 15432 tunnel), and protected DB denials."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("postgresql", "postgres"):
        raise ValueError(f"Invalid scheme: {parsed.scheme}")
    if parsed.hostname not in ("127.0.0.1", "localhost"):
        raise ValueError(f"Refusing non-local host: {parsed.hostname}")
    if parsed.port not in ALLOWED_TEST_PORTS:
        raise ValueError(f"Refusing unapproved port: {parsed.port} (allowed: 5432 local, 15432 SSH tunnel)")

    db_name = parsed.path.lstrip("/")
    if not db_name:
        raise ValueError("Test database URL must include a database name.")

    lowered = db_name.lower()
    if lowered in PROTECTED_DATABASES:
        if lowered == "postgres" and parsed.port == 5432 and allow_local_maintenance_postgres:
            return parsed, db_name
        raise ValueError(f"Refusing protected or non-test database '{db_name}'.")
    return parsed, db_name


def validate_destructive_target(
    db_name: str, *, online_mode: bool = False, allow_ephemeral_alias: bool = True
) -> None:
    """Reject any protected, unrelated, or permanent database as a destructive test target."""
    if not db_name or not db_name.strip():
        raise ValueError("Refusing empty destructive target database name.")
    lowered = db_name.strip().lower()
    if lowered in PROTECTED_DATABASES:
        raise ValueError(f"Refusing protected database '{db_name}' as a destructive test target.")
    if lowered == PERMANENT_ONLINE_TEST_DB:
        raise ValueError("Refusing destructive drop/wipe on permanent 'erp_test_db'.")
    if online_mode:
        is_provisioned_prefix = db_name.startswith(ONLINE_SCRATCH_DB_PREFIXES)
        is_ephemeral_alias = (
            allow_ephemeral_alias
            and _EPHEMERAL_SCRATCH_RE.match(db_name) is not None
            and os.environ.get("ERP_ALLOW_ONLINE_DESTRUCTIVE_TESTS") == "1"
        )
        if not (is_provisioned_prefix or is_ephemeral_alias):
            raise ValueError(
                "Online destructive scratch database must start with 'erp_test_scratch' or 'erp_scratch_'."
            )
    elif not db_name.startswith(("erp_test_", "erp_legacy_test_")):
        raise ValueError("Scratch database name must start with 'erp_test_'.")


def get_recommended_test_pool_bounds(db_url: str) -> tuple[int, int, int]:
    """Return (minconn, maxconn, connect_timeout) sized safely for VPS vs local capacity."""
    if is_online_tunnel_url(db_url):
        # Online VPS capacity: 1 CPU, 2 GB RAM, rolconnlimit=5 per ERP user.
        return 1, 2, 8
    return 1, 4, 5


def load_test_database_url() -> tuple[str, str]:
    """Load and validate ERP_TEST_DATABASE_URL without ever returning credentials in logs."""
    url, source = _read_user_env_or_registry("ERP_TEST_DATABASE_URL")
    if not url:
        raise RuntimeError("ERP_TEST_DATABASE_URL is not configured.")

    validate_test_url(url, allow_local_maintenance_postgres=True)
    return url, source


def load_online_scratch_database_url() -> tuple[str, str]:
    """Load and strictly validate an administrator-provisioned online disposable scratch database."""
    if os.environ.get("ERP_ALLOW_ONLINE_DESTRUCTIVE_TESTS") != "1":
        raise OnlineScratchDatabaseRequiredError(
            "Online destructive/rollback scratch tests require ERP_ALLOW_ONLINE_DESTRUCTIVE_TESTS=1 "
            "and an administrator-provisioned disposable scratch DB in ERP_ONLINE_SCRATCH_DATABASE_URL. "
            "ERP roles intentionally lack CREATEDB, and permanent 'erp_test_db' must never be dropped."
        )
    url, source = _read_user_env_or_registry("ERP_ONLINE_SCRATCH_DATABASE_URL")
    if not url:
        raise OnlineScratchDatabaseRequiredError(
            "ERP_ONLINE_SCRATCH_DATABASE_URL is not configured for online destructive scratch tests."
        )
    parsed, db_name = validate_test_url(url, allow_local_maintenance_postgres=False)
    if parsed.port != 15432:
        raise ValueError(f"Online scratch DB must use SSH tunnel port 15432, got {parsed.port}.")
    validate_destructive_target(db_name, online_mode=True, allow_ephemeral_alias=False)
    return url, source


def build_db_url(base_url: str, db_name: str) -> str:
    """Replace only the database path in the parsed URL (routing online scratch aliases safely)."""
    if is_online_tunnel_url(base_url) and (
        db_name.startswith(ONLINE_SCRATCH_DB_PREFIXES) or _EPHEMERAL_SCRATCH_RE.match(db_name)
    ):
        scratch_url, _ = load_online_scratch_database_url()
        return scratch_url
    parsed = urllib.parse.urlparse(base_url)
    return urllib.parse.urlunparse(parsed._replace(path=f"/{db_name}"))


def verify_local_postgres(base_url: str) -> dict:
    """Verify PostgreSQL connectivity, local/tunnel bounds, privilege separation, and port."""
    parsed, expected_db = validate_test_url(base_url, allow_local_maintenance_postgres=True)
    online_mode = parsed.port == 15432
    timeout = 8 if online_mode else 5
    conn = psycopg2.connect(base_url, connect_timeout=timeout)
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT version(),
                       current_database(),
                       current_user,
                       host(inet_server_addr()),
                       inet_server_port(),
                       r.rolsuper,
                       r.rolcreatedb,
                       r.rolconnlimit
                FROM pg_roles r
                WHERE r.rolname = current_user;
                """
            )
            (
                version,
                current_db,
                current_user,
                server_addr,
                server_port,
                rolsuper,
                rolcreatedb,
                rolconnlimit,
            ) = cur.fetchone()
    finally:
        conn.close()

    if server_addr not in ("127.0.0.1", "::1", None):
        raise RuntimeError(f"Unexpected PostgreSQL server address: {server_addr}")
    if server_port != 5432:
        raise RuntimeError(f"Unexpected PostgreSQL server port: {server_port}")
    if current_db.lower() in PROTECTED_DATABASES and not (not online_mode and current_db.lower() == "postgres"):
        raise RuntimeError(f"Refusing protected database connection: {current_db}")
    if online_mode and (rolsuper or rolcreatedb):
        raise RuntimeError(
            f"Online test role '{current_user}' must not hold SUPERUSER or CREATEDB privileges."
        )

    return {
        "mode": "ONLINE_SSH_TUNNEL" if online_mode else "LOCAL_POSTGRES",
        "client_port": parsed.port,
        "version": version,
        "maintenance_db": current_db,
        "current_user": current_user,
        "server_addr": server_addr,
        "server_port": server_port,
        "rolsuper": bool(rolsuper),
        "rolcreatedb": bool(rolcreatedb),
        "rolconnlimit": int(rolconnlimit),
    }


def make_scratch_db_name() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    suffix = secrets.token_hex(3)
    return f"erp_test_{stamp}_{suffix}"


def reset_online_scratch_schema(scratch_url: str) -> None:
    """Safely clear all public objects inside an approved disposable online scratch DB without DROP DATABASE."""
    parsed, db_name = validate_test_url(scratch_url, allow_local_maintenance_postgres=False)
    if parsed.port != 15432:
        raise ValueError("reset_online_scratch_schema only targets online tunnel URLs (port 15432).")
    validate_destructive_target(db_name, online_mode=True)
    if os.environ.get("ERP_ALLOW_ONLINE_DESTRUCTIVE_TESTS") != "1":
        raise OnlineScratchDatabaseRequiredError("ERP_ALLOW_ONLINE_DESTRUCTIVE_TESTS=1 is required.")

    conn = psycopg2.connect(scratch_url, connect_timeout=8)
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_get_userbyid(datdba) = current_user FROM pg_database WHERE datname = current_database();")
            is_owner = bool(cur.fetchone()[0])
            if not is_owner:
                raise PermissionError(f"Current role does not own disposable scratch DB '{db_name}'.")
            cur.execute("DROP SCHEMA IF EXISTS public CASCADE;")
            cur.execute("CREATE SCHEMA public;")
    finally:
        conn.close()


def rehydrate_online_scratch_db(scratch_url: str) -> None:
    """Reset the approved online disposable scratch DB and apply 001..019 + seed.sql on one connection."""
    reset_online_scratch_schema(scratch_url)
    with connect_db(scratch_url, autocommit=False) as conn:
        for fname in MIGRATION_FILES:
            sql_text = (MIGRATIONS_DIR / fname).read_text(encoding="utf-8")
            with conn.cursor() as cur:
                cur.execute(sql_text)
            conn.commit()
        seed_sql = SEED_FILE.read_text(encoding="utf-8")
        with conn.cursor() as cur:
            cur.execute(seed_sql)
        conn.commit()


def resolve_scratch_target(base_url: str) -> tuple[str, str]:
    """Resolve disposable scratch database name and URL safely for local or online mode."""
    if is_online_tunnel_url(base_url):
        scratch_url, _ = load_online_scratch_database_url()
        _, scratch_db = validate_test_url(scratch_url, allow_local_maintenance_postgres=False)
        return scratch_db, scratch_url
    scratch_db = make_scratch_db_name()
    return scratch_db, build_db_url(base_url, scratch_db)


def create_scratch_database(base_url: str, db_name: str) -> None:
    if is_online_tunnel_url(base_url):
        scratch_url, _ = load_online_scratch_database_url()
        reset_online_scratch_schema(scratch_url)
        return
    validate_destructive_target(db_name, online_mode=False)
    conn = psycopg2.connect(base_url, connect_timeout=5)
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name)))
    finally:
        conn.close()


def drop_scratch_database(base_url: str, db_name: str) -> bool:
    online_mode = is_online_tunnel_url(base_url)
    validate_destructive_target(db_name, online_mode=online_mode)
    if online_mode:
        # Never execute DROP DATABASE on online tunnel; reset only admin-provisioned scratch DB if opted in.
        scratch_url, _ = load_online_scratch_database_url()
        reset_online_scratch_schema(scratch_url)
        return True

    conn = psycopg2.connect(base_url, connect_timeout=5)
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT pg_terminate_backend(pid)
                FROM pg_stat_activity
                WHERE datname = %s AND pid <> pg_backend_pid();
                """,
                (db_name,),
            )
            cur.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(db_name)))
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s;", (db_name,))
            still_exists = cur.fetchone() is not None
            return not still_exists
    finally:
        conn.close()


@contextmanager
def connect_db(db_url: str, autocommit: bool = False) -> Iterator[psycopg2.extensions.connection]:
    timeout = 8 if is_online_tunnel_url(db_url) else 5
    conn = psycopg2.connect(db_url, connect_timeout=timeout)
    conn.autocommit = autocommit
    try:
        yield conn
    finally:
        conn.close()


def execute_sql_file(db_url: str, file_path: Path) -> None:
    sql_text = file_path.read_text(encoding="utf-8")
    with connect_db(db_url, autocommit=False) as conn:
        with conn.cursor() as cur:
            cur.execute(sql_text)
        conn.commit()


class TestSuiteRecorder:
    """Collects PASS / FAIL / SKIPPED / PENDING results with sanitized details."""

    def __init__(self, suite_name: str) -> None:
        self.suite_name = suite_name
        self.results: list[dict] = []

    def record(self, name: str, status: str, detail: str = "") -> None:
        assert status in ("PASS", "FAIL", "SKIPPED", "PENDING")
        self.results.append(
            {
                "suite": self.suite_name,
                "test": name,
                "status": status,
                "detail": detail,
            }
        )

    def check(self, name: str, fn) -> None:
        try:
            detail = fn()
            self.record(name, "PASS", detail or "OK")
        except Exception as exc:  # noqa: BLE001
            self.record(name, "FAIL", f"{type(exc).__name__}: {exc}")

    def pending(self, name: str, reason: str) -> None:
        self.record(name, "PENDING", f"PENDING BACKEND IMPLEMENTATION: {reason}")
