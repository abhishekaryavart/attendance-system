"""Shared request parsing helpers for ERP API blueprints."""

from __future__ import annotations

from flask import current_app, g, request

from app.utils.exceptions import ValidationError
from app.utils.responses import get_request_id
from app.utils.validators import parse_positive_int


def parse_api_pagination() -> tuple[int, int]:
    """Parse bounded API pagination parameters (default 50, max configured 100)."""
    cfg = current_app.extensions["erp_config"]
    limit = parse_positive_int(
        request.args.get("limit", cfg.ERP_API_DEFAULT_LIMIT),
        "limit",
        minimum=1,
        maximum=cfg.ERP_API_MAX_LIMIT,
    )
    offset = parse_positive_int(
        request.args.get("offset", 0),
        "offset",
        minimum=0,
        maximum=100000,
    )
    return limit, offset


def parse_optional_bool_param(raw: str | None, field_name: str) -> bool | None:
    if raw is None or raw == "":
        return None
    low = raw.strip().lower()
    if low == "true":
        return True
    if low == "false":
        return False
    raise ValidationError(f"Query parameter '{field_name}' must be 'true' or 'false'.")


def actor_context_kwargs() -> dict:
    ident = g.erp_identity
    return {
        "school_id": ident.school_id,
        "actor_id": ident.user_id,
        "actor_role": ident.role,
        "actor_code": ident.user_code,
        "ip_address": request.remote_addr,
        "request_id": get_request_id(),
    }


def read_multipart_upload(field_name: str = "file", *, max_bytes: int) -> tuple[str | None, bytes]:
    if field_name not in request.files:
        raise ValidationError(
            f"Multipart form field '{field_name}' is required.",
            error_code="FILE_REQUIRED",
        )
    uploaded = request.files[field_name]
    raw_bytes = uploaded.stream.read(max_bytes + 1)
    if not raw_bytes:
        raise ValidationError("Uploaded file is empty.", error_code="EMPTY_FILE")
    if len(raw_bytes) > max_bytes:
        mb = max(1, max_bytes // (1024 * 1024))
        raise ValidationError(
            f"Uploaded file exceeds maximum allowed size of {mb} MB.",
            error_code="FILE_TOO_LARGE",
        )
    return uploaded.filename, raw_bytes
