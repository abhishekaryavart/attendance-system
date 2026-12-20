"""Unit tests for secure environment-based configuration (Step 3B + Step 4)."""

from __future__ import annotations

import pytest

from app.config import load_config
from app.utils.exceptions import ConfigurationError


def test_missing_erp_database_url_fails_safely(monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    monkeypatch.setenv("ERP_ENV", "development")
    with pytest.raises(ConfigurationError, match="ERP_DATABASE_URL"):
        load_config(load_dotenv_file=False)


def test_invalid_database_url_configurations():
    bad_urls = [
        "mysql://user:pw@127.0.0.1:3306/erp_db",
        "postgresql:///erp_db",
        "postgresql://user:pw@127.0.0.1:5432/",
        "not-a-url",
    ]
    for bad in bad_urls:
        with pytest.raises(ConfigurationError):
            load_config(
                config_name="testing",
                overrides={"ERP_DATABASE_URL": bad},
                load_dotenv_file=False,
            )


def test_development_defaults_and_credential_masking(monkeypatch):
    monkeypatch.setenv("ERP_DATABASE_URL", "postgresql://postgres:supersecret99@127.0.0.1:5432/erp_db")
    monkeypatch.delenv("ERP_PORT", raising=False)
    monkeypatch.delenv("ERP_HOST", raising=False)
    cfg = load_config(config_name="development", load_dotenv_file=False)
    assert cfg.ERP_HOST == "127.0.0.1"
    assert cfg.ERP_PORT == 5001
    assert cfg.ERP_DB_POOL_MIN == 1
    assert cfg.ERP_DB_POOL_MAX == 3
    assert cfg.ERP_ACCESS_TOKEN_TTL_SECONDS == 900
    assert cfg.DEBUG is False

    sanitized = cfg.to_sanitized_dict()
    assert sanitized["ERP_DATABASE_URL"] == "[REDACTED]"
    assert sanitized["ERP_SECRET_KEY"] == "[REDACTED]"
    assert sanitized["ERP_JWT_SECRET_KEY"] == "[REDACTED]"
    assert "supersecret99" not in str(sanitized)
    assert "supersecret99" not in repr(cfg)


def test_invalid_pool_bounds_rejected(monkeypatch):
    with pytest.raises(ConfigurationError, match="ERP_DB_POOL_MAX"):
        load_config(
            config_name="testing",
            overrides={
                "ERP_DATABASE_URL": "postgresql://postgres:secret@127.0.0.1:5432/erp_db",
                "ERP_DB_POOL_MIN": 4,
                "ERP_DB_POOL_MAX": 2,
            },
            load_dotenv_file=False,
        )

    monkeypatch.setenv("ERP_DATABASE_URL", "postgresql://postgres:secret@127.0.0.1:5432/erp_db")
    monkeypatch.setenv("ERP_DB_POOL_MIN", "0")
    with pytest.raises(ConfigurationError, match="ERP_DB_POOL_MIN"):
        load_config(config_name="testing", load_dotenv_file=False)


def test_production_debug_disabled_and_secret_validation(monkeypatch):
    cfg = load_config(
        config_name="production",
        overrides={
            "ERP_DATABASE_URL": "postgresql://postgres:secret@127.0.0.1:5432/erp_prod_db",
            "ERP_SECRET_KEY": "P" * 48,
            "ERP_JWT_SECRET_KEY": "J" * 48,
        },
        load_dotenv_file=False,
    )
    assert cfg.DEBUG is False
    assert cfg.TESTING is False
    assert cfg.ERP_DB_POOL_MAX == 2

    # Production must reject shared ERP_SECRET_KEY and ERP_JWT_SECRET_KEY
    with pytest.raises(ConfigurationError, match="separate from ERP_SECRET_KEY"):
        load_config(
            config_name="production",
            overrides={
                "ERP_DATABASE_URL": "postgresql://postgres:secret@127.0.0.1:5432/erp_prod_db",
                "ERP_SECRET_KEY": "P" * 48,
                "ERP_JWT_SECRET_KEY": "P" * 48,
            },
            load_dotenv_file=False,
        )

    # Missing ERP_SECRET_KEY or ERP_JWT_SECRET_KEY
    with pytest.raises(ConfigurationError, match="ERP_SECRET_KEY"):
        load_config(
            config_name="production",
            overrides={
                "ERP_DATABASE_URL": "postgresql://postgres:secret@127.0.0.1:5432/erp_prod_db",
                "ERP_SECRET_KEY": "",
                "ERP_JWT_SECRET_KEY": "J" * 48,
            },
            load_dotenv_file=False,
        )

    with pytest.raises(ConfigurationError, match="ERP_JWT_SECRET_KEY"):
        load_config(
            config_name="production",
            overrides={
                "ERP_DATABASE_URL": "postgresql://postgres:secret@127.0.0.1:5432/erp_prod_db",
                "ERP_SECRET_KEY": "P" * 48,
                "ERP_JWT_SECRET_KEY": "",
            },
            load_dotenv_file=False,
        )

    with pytest.raises(ConfigurationError, match="at least 32"):
        load_config(
            config_name="production",
            overrides={
                "ERP_DATABASE_URL": "postgresql://postgres:secret@127.0.0.1:5432/erp_prod_db",
                "ERP_SECRET_KEY": "too-short",
                "ERP_JWT_SECRET_KEY": "J" * 48,
            },
            load_dotenv_file=False,
        )

    with pytest.raises(ConfigurationError, match="Insecure default"):
        load_config(
            config_name="production",
            overrides={
                "ERP_DATABASE_URL": "postgresql://postgres:secret@127.0.0.1:5432/erp_prod_db",
                "ERP_SECRET_KEY": "replace-with-a-long-random-secret-key-at-least-32-chars",
                "ERP_JWT_SECRET_KEY": "J" * 48,
            },
            load_dotenv_file=False,
        )

    # ERP_JWT_SECRET_KEY must not match legacy SECRET_KEY
    monkeypatch.setenv("SECRET_KEY", "S" * 48)
    with pytest.raises(ConfigurationError, match="legacy attendance SECRET_KEY"):
        load_config(
            config_name="production",
            overrides={
                "ERP_DATABASE_URL": "postgresql://postgres:secret@127.0.0.1:5432/erp_prod_db",
                "ERP_SECRET_KEY": "P" * 48,
                "ERP_JWT_SECRET_KEY": "S" * 48,
            },
            load_dotenv_file=False,
        )


def test_production_rejects_test_database_urls(monkeypatch):
    test_url = "postgresql://postgres:secret@127.0.0.1:5432/erp_dev"
    monkeypatch.setenv("ERP_TEST_DATABASE_URL", test_url)

    with pytest.raises(ConfigurationError, match="ERP_TEST_DATABASE_URL"):
        load_config(
            config_name="production",
            overrides={
                "ERP_DATABASE_URL": test_url,
                "ERP_SECRET_KEY": "A" * 40,
                "ERP_JWT_SECRET_KEY": "B" * 40,
            },
            load_dotenv_file=False,
        )

    with pytest.raises(ConfigurationError, match="erp_test_"):
        load_config(
            config_name="production",
            overrides={
                "ERP_DATABASE_URL": "postgresql://postgres:secret@127.0.0.1:5432/erp_test_scratch",
                "ERP_SECRET_KEY": "A" * 40,
                "ERP_JWT_SECRET_KEY": "B" * 40,
            },
            load_dotenv_file=False,
        )
