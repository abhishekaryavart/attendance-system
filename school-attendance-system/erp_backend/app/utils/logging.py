"""Structured logging with strict redaction of secrets, credentials, PII, and financial payloads."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import Any

from flask import g, has_request_context

_URI_CRED_RE = re.compile(r"(postgres(?:ql)?://[^:\s/]+:)([^@\s]+)(@)", re.IGNORECASE)
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9\-_\.=]+", re.IGNORECASE)

SENSITIVE_KEYS = frozenset(
    {
        "password",
        "passwd",
        "password_hash",
        "cashier_password",
        "secret",
        "erp_secret_key",
        "erp_jwt_secret_key",
        "authorization",
        "token",
        "jwt",
        "legacy_token",
        "erp_token",
        "raw_token",
        "access_token",
        "refresh_token",
        "erp_database_url",
        "erp_test_database_url",
        "database_url",
        "legacy_db_readonly_url",
        "dsn",
        "credentials",
        "biometric",
        "face_embedding",
        "aadhaar",
        "pan",
        "financial_body",
        "request_body",
    }
)


def sanitize_log_text(text: str) -> str:
    cleaned = _URI_CRED_RE.sub(r"\1[REDACTED]\3", text)
    cleaned = _BEARER_RE.sub(r"\1[REDACTED]", cleaned)
    return cleaned


def sanitize_log_value(key: str, value: Any) -> Any:
    if key.lower() in SENSITIVE_KEYS:
        return "[REDACTED]"
    if isinstance(value, str):
        return sanitize_log_text(value)
    if isinstance(value, dict):
        return {k: sanitize_log_value(str(k), v) for k, v in value.items()}
    if isinstance(value, list):
        return [sanitize_log_value(key, v) for v in value]
    return value


class StructuredJsonFormatter(logging.Formatter):
    """Formats log records as single-line sanitized JSON."""

    _RESERVED = frozenset(
        {
            "args",
            "asctime",
            "created",
            "exc_info",
            "exc_text",
            "filename",
            "funcName",
            "levelname",
            "levelno",
            "lineno",
            "module",
            "msecs",
            "message",
            "msg",
            "name",
            "pathname",
            "process",
            "processName",
            "relativeCreated",
            "stack_info",
            "thread",
            "threadName",
            "taskName",
        }
    )

    def format(self, record: logging.LogRecord) -> str:
        req_id = None
        if has_request_context():
            req_id = getattr(g, "request_id", None)

        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "request_id": req_id,
            "message": sanitize_log_text(record.getMessage()),
        }

        for key, val in record.__dict__.items():
            if key not in self._RESERVED and not key.startswith("_"):
                payload[key] = sanitize_log_value(key, val)

        if record.exc_info:
            payload["exception"] = sanitize_log_text(self.formatException(record.exc_info))

        return json.dumps(payload, default=str)


def configure_logging(level_name: str = "INFO") -> None:
    level = getattr(logging, level_name.upper(), logging.INFO)
    root = logging.getLogger("erp_backend")
    root.setLevel(level)
    root.propagate = False

    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(StructuredJsonFormatter())
        root.addHandler(handler)
    else:
        for handler in root.handlers:
            handler.setLevel(level)
            handler.setFormatter(StructuredJsonFormatter())

