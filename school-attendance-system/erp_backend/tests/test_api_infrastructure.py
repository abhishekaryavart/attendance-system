"""Tests for Step 3F API infrastructure under /api/erp/, readiness, version, and redaction."""

from __future__ import annotations

import json
import logging
from collections import Counter
from decimal import Decimal

import pytest

from app import create_app
from app.utils.exceptions import ValidationError
from app.utils.logging import StructuredJsonFormatter
from app.utils.validators import parse_decimal_amount, parse_positive_int, parse_uuid, require_non_empty_str
from app.version import APP_VERSION
from tests.conftest import create_scratch_db, drop_scratch_db


def test_health_ready_version_and_request_id(erp_app):
    client = erp_app.test_client()

    # 1. GET /api/erp/health
    resp = client.get("/api/erp/health", headers={"X-Request-ID": "req-abc-12345"})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["success"] is True
    assert body["data"]["status"] == "healthy"
    assert body["data"]["port"] == 5001
    assert body["request_id"] == "req-abc-12345"
    assert resp.headers["X-Request-ID"] == "req-abc-12345"

    # 2. GET /api/erp/ready
    ready_resp = client.get("/api/erp/ready")
    assert ready_resp.status_code == 200
    ready_body = ready_resp.get_json()
    assert ready_body["success"] is True
    assert ready_body["data"]["status"] == "ready"
    assert ready_body["data"]["database"] == "connected"
    assert ready_body["data"]["applied_migrations"] == 21
    assert ready_body["data"]["active_id_entity_types"] == 13
    assert ready_body["request_id"]

    # 3. GET /api/erp/version
    ver_resp = client.get("/api/erp/version")
    assert ver_resp.status_code == 200
    ver_body = ver_resp.get_json()
    assert ver_body["success"] is True
    assert ver_body["data"]["version"] == APP_VERSION
    assert ver_body["data"]["api_prefix"] == "/api/erp"
    assert "SECRET" not in json.dumps(ver_body).upper()
    assert "POSTGRES" not in json.dumps(ver_body).upper()


def test_liveness_stays_200_and_readiness_503_when_db_unavailable():
    app = create_app(
        config_name="testing",
        config_overrides={
            "ERP_DATABASE_URL": "postgresql://postgres:topsecretpw@127.0.0.1:59999/nonexistent",
            "ERP_DB_CONNECT_TIMEOUT": 1,
        },
        load_dotenv_file=False,
    )
    try:
        client = app.test_client()

        health_resp = client.get("/api/erp/health")
        assert health_resp.status_code == 200
        assert health_resp.get_json()["success"] is True

        ready_resp = client.get("/api/erp/ready")
        assert ready_resp.status_code == 503
        body = ready_resp.get_json()
        assert body["success"] is False
        assert "topsecretpw" not in json.dumps(body)
        assert "59999" not in json.dumps(body)
    finally:
        app.extensions["db"].close_all()


def test_readiness_503_when_schema_missing(base_test_db_url):
    db_name, empty_url = create_scratch_db(base_test_db_url)
    app = create_app(
        config_name="testing",
        config_overrides={
            "ERP_DATABASE_URL": empty_url,
            "ERP_DB_CONNECT_TIMEOUT": 2,
        },
        load_dotenv_file=False,
    )
    try:
        client = app.test_client()
        ready_resp = client.get("/api/erp/ready")
        assert ready_resp.status_code == 503
        body = ready_resp.get_json()
        assert body["success"] is False
        assert body["error"]["code"] == "SCHEMA_NOT_READY"
    finally:
        app.extensions["db"].close_all()
        drop_scratch_db(base_test_db_url, db_name)


def test_json_404_405_no_duplicate_v1_or_business_endpoints(erp_app):
    client = erp_app.test_client()

    route_method_counts = Counter(
        (rule.rule, method)
        for rule in erp_app.url_map.iter_rules()
        for method in rule.methods
        if method not in ("HEAD", "OPTIONS")
    )
    duplicates = {pair: count for pair, count in route_method_counts.items() if count > 1}
    assert not duplicates
    assert not any(rule.rule.startswith("/api/v1/") for rule in erp_app.url_map.iter_rules())

    for path in (
        "/api/erp/nonexistent",
        "/api/erp/id-generator",
        "/api/erp/transport",
        "/api/v1/health",
    ):
        r404 = client.get(path)
        assert r404.status_code == 404
        b404 = r404.get_json()
        assert b404["success"] is False
        assert b404["error"]["code"] == "NOT_FOUND"
        assert b404["request_id"]

    # Step 10/11 implemented endpoints reject unauthenticated requests fail-closed
    for protected_path in ("/api/erp/exams", "/api/erp/transport/vehicles"):
        r401 = client.get(protected_path)
        assert r401.status_code == 401
        b401 = r401.get_json()
        assert b401["success"] is False
        assert b401["error"]["code"] == "AUTHENTICATION_REQUIRED"
        assert b401["request_id"]

    r405 = client.post("/api/erp/health")
    assert r405.status_code == 405
    b405 = r405.get_json()
    assert b405["success"] is False
    assert b405["error"]["code"] == "METHOD_NOT_ALLOWED"
    assert b405["request_id"]


def test_payment_routes_registered_unique_and_require_auth(erp_app):
    """Verify Step 9C payment routes are registered once per method and enforce auth."""
    payment_route_methods = [
        (method, rule.rule)
        for rule in erp_app.url_map.iter_rules()
        if rule.rule.startswith("/api/erp/payments")
        for method in rule.methods
        if method not in ("HEAD", "OPTIONS")
    ]
    assert len(payment_route_methods) == len(set(payment_route_methods))
    expected_routes = {
        ("GET", "/api/erp/payments"),
        ("POST", "/api/erp/payments"),
        ("POST", "/api/erp/payments/preview"),
        ("GET", "/api/erp/payments/<payment_id>"),
        ("GET", "/api/erp/payments/<payment_id>/allocations"),
        ("GET", "/api/erp/payments/students/<student_id>/outstanding"),
        ("GET", "/api/erp/payments/students/<student_id>/history"),
    }
    assert expected_routes.issubset(set(payment_route_methods))

    client = erp_app.test_client()
    for method, payload in (("GET", None), ("POST", {})):
        resp = client.open("/api/erp/payments", method=method, json=payload)
        assert resp.status_code == 401
        body = resp.get_json()
        assert body["success"] is False
        assert body["error"]["code"] == "AUTHENTICATION_REQUIRED"
        assert isinstance(body["error"]["message"], str) and body["error"]["message"]
        assert isinstance(body["request_id"], str) and body["request_id"]


def test_unhandled_exception_sanitized(erp_app):
    @erp_app.route("/api/erp/_test_boom")
    def _boom():
        raise RuntimeError("postgresql://postgres:secret@127.0.0.1:5432/erp_db internal crash")

    client = erp_app.test_client()
    resp = client.get("/api/erp/_test_boom")
    assert resp.status_code == 500
    body = resp.get_json()
    assert body["success"] is False
    assert body["error"]["code"] == "INTERNAL_SERVER_ERROR"
    assert "secret" not in json.dumps(body)
    assert "postgresql" not in json.dumps(body)


def test_structured_logging_redacts_sensitive_fields():
    formatter = StructuredJsonFormatter()
    record = logging.LogRecord(
        name="erp_backend.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Attempted connection postgresql://postgres:mySecretPass@127.0.0.1:5432/erp_db with Bearer eyJhbGciOiJIUzI1NiJ9",
        args=(),
        exc_info=None,
    )
    record.password = "plain-pw"
    record.authorization = "Bearer abc.def"
    record.financial_body = {"amount": "5000.00"}

    formatted = formatter.format(record)
    assert "mySecretPass" not in formatted
    assert "plain-pw" not in formatted
    assert "eyJhbGciOiJIUzI1NiJ9" not in formatted
    assert "abc.def" not in formatted
    assert "5000.00" not in formatted
    assert "[REDACTED]" in formatted


def test_input_validators():
    uid = parse_uuid("550e8400-e29b-41d4-a716-446655440000")
    assert uid == "550e8400-e29b-41d4-a716-446655440000"
    assert require_non_empty_str("  hello  ", "name") == "hello"
    assert parse_positive_int("10", "limit") == 10
    assert parse_decimal_amount("1234.5", "amount") == Decimal("1234.50")

    with pytest.raises(ValidationError):
        parse_uuid("not-a-uuid")
    with pytest.raises(ValidationError):
        parse_decimal_amount(12.34, "amount")  # floats rejected
    with pytest.raises(ValidationError):
        parse_decimal_amount("-10.00", "amount")
