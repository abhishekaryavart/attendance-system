"""Focused tests for PostgreSQL-only legacy Attendance ProductionConfig and fail-closed auth."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from app import create_app
from config import ProductionConfig, get_config
from services import auth_service
from utils.security import hash_password


def _set_valid_prod_env(monkeypatch):
    monkeypatch.setenv("FLASK_ENV", "production")
    monkeypatch.setenv("SECRET_KEY", "prod-legacy-attendance-jwt-secret-key-0123456789")
    monkeypatch.setenv("CORS_ORIGINS", "https://erp.indicpro.com")
    monkeypatch.setenv("DATABASE_URL", "postgresql://yogmath:dbpass@127.0.0.1:5432/attendance_db")
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)


def test_production_config_postgresql_only_succeeds_without_supabase(monkeypatch):
    _set_valid_prod_env(monkeypatch)
    monkeypatch.setenv("DEBUG", "true")  # ProductionConfig must stay DEBUG=False

    with patch("app.get_supabase_client", return_value=MagicMock()):
        prod_app = create_app(get_config("production"))

    assert prod_app.config["DEBUG"] is False
    assert prod_app.config["TESTING"] is False
    assert prod_app.config["SECRET_KEY"] == "prod-legacy-attendance-jwt-secret-key-0123456789"
    assert prod_app.config["CORS_ORIGINS"] == "https://erp.indicpro.com"
    assert prod_app.config["DATABASE_URL"] == "postgresql://yogmath:dbpass@127.0.0.1:5432/attendance_db"
    assert prod_app.config["SUPABASE_URL"] == ""
    assert prod_app.config["SUPABASE_SERVICE_ROLE_KEY"] == ""


@pytest.mark.parametrize(
    "bad_secret",
    ["", "short", "dev-secret-key-change-in-production-12345", "change-in-production-now", "changeme"],
)
def test_production_config_rejects_weak_or_missing_secret(monkeypatch, bad_secret):
    _set_valid_prod_env(monkeypatch)
    monkeypatch.setenv("SECRET_KEY", bad_secret)
    with pytest.raises(ValueError, match="SECRET_KEY"):
        ProductionConfig.validate()


@pytest.mark.parametrize("bad_cors", ["", "*", "   "])
def test_production_config_rejects_wildcard_or_missing_cors(monkeypatch, bad_cors):
    _set_valid_prod_env(monkeypatch)
    monkeypatch.setenv("CORS_ORIGINS", bad_cors)
    with pytest.raises(ValueError, match="CORS_ORIGINS"):
        ProductionConfig.validate()


@pytest.mark.parametrize(
    "bad_db",
    [
        "",
        "sqlite:///attendance.db",
        "https://validproject.supabase.co",
        "mysql://user:pw@127.0.0.1:3306/attendance_db",
        "postgresql://127.0.0.1:5432/",
        "postgresql:///attendance_db",
    ],
)
def test_production_config_rejects_invalid_database_url(monkeypatch, bad_db):
    _set_valid_prod_env(monkeypatch)
    monkeypatch.setenv("DATABASE_URL", bad_db)
    with pytest.raises(ValueError, match="DATABASE_URL"):
        ProductionConfig.validate()


def test_production_fails_closed_when_database_unavailable_at_startup(monkeypatch):
    _set_valid_prod_env(monkeypatch)
    with patch("app.get_supabase_client", return_value=None):
        with pytest.raises(RuntimeError, match="PostgreSQL database is unavailable in Production mode"):
            create_app(ProductionConfig)


def test_production_disables_mock_auth_and_fails_closed_when_db_down(monkeypatch):
    _set_valid_prod_env(monkeypatch)

    with patch("app.get_supabase_client", return_value=MagicMock()):
        prod_app = create_app(ProductionConfig)

    # Even if FLASK_ENV were cleared, ProductionConfig disables mock auth
    monkeypatch.delenv("FLASK_ENV", raising=False)
    with prod_app.app_context():
        assert auth_service.is_mock_allowed() is False

        with patch("services.auth_service.get_supabase_client", return_value=None):
            status_adm, body_adm = auth_service.authenticate_admin("admin_dev", "DevTestAdmin123!")
            assert status_adm == 503
            assert body_adm["error"] == "database_unavailable"

            status_tch, body_tch = auth_service.authenticate_teacher("TCH-1001", "DevTeacherPass123!")
            assert status_tch == 503
            assert body_tch["error"] == "database_unavailable"

            assert auth_service.verify_active_user("11111111-1111-1111-1111-111111111111", "ADMIN") is False
            assert auth_service.is_school_active("a0000000-0000-0000-0000-000000001001") is False

        # Empty DB lookup (e.g. non-existent admin_dev in production) rejects cleanly without mock fallback
        empty_client = MagicMock()
        empty_tbl = MagicMock()
        empty_tbl.select.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
        empty_client.table.return_value = empty_tbl
        with patch("services.auth_service.get_supabase_client", return_value=empty_client):
            st_nf, bd_nf = auth_service.authenticate_admin("admin_dev", "DevTestAdmin123!")
            assert st_nf == 401
            assert bd_nf["error"] == "invalid_credentials"
            assert auth_service.verify_active_user("11111111-1111-1111-1111-111111111111", "ADMIN") is False


def test_production_preserves_valid_db_teacher_and_admin_authentication(monkeypatch):
    _set_valid_prod_env(monkeypatch)
    with patch("app.get_supabase_client", return_value=MagicMock()):
        prod_app = create_app(ProductionConfig)

    sch_id = "00000000-0000-4000-8000-000000000123"
    tch_id = "00000000-0000-4000-8000-000000000456"
    pw_hash = hash_password("RealTeacher#2026")

    def _table_dispatch(name: str):
        q = MagicMock()
        if name == "teachers":
            q.select.return_value.eq.return_value.execute.return_value = MagicMock(
                data=[
                    {
                        "id": tch_id,
                        "school_id": sch_id,
                        "teacher_code": "ISCH-1021-1001",
                        "name": "Real Teacher",
                        "password_hash": pw_hash,
                        "status": "active",
                    }
                ]
            )
        elif name == "schools":
            q.select.return_value.eq.return_value.execute.return_value = MagicMock(data=[{"status": "ACTIVE"}])
        else:
            q.select.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
        return q

    fake_client = MagicMock()
    fake_client.table.side_effect = _table_dispatch

    with prod_app.app_context():
        with (
            patch("services.auth_service.get_supabase_client", return_value=fake_client),
            patch("services.audit_service.detect_brute_force", return_value=False),
            patch("services.audit_service.record_audit_event"),
        ):
            status, payload = auth_service.authenticate_teacher("ISCH-1021-1001", "RealTeacher#2026")

    assert status == 200
    assert payload["token"]
    assert payload["user"]["teacher_code"] == "ISCH-1021-1001"
    assert payload["user"]["role"] == "TEACHER"
