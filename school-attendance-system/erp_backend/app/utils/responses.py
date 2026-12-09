"""Standardized JSON response helpers matching Step 3F API contract."""

from __future__ import annotations

from typing import Any

from flask import g, has_request_context, jsonify


def get_request_id() -> str:
    if has_request_context():
        req_id = getattr(g, "request_id", None)
        if req_id:
            return str(req_id)
    return "no-request-context"


def success_response(
    data: Any = None,
    message: str = "Operation successful",
    status_code: int = 200,
):
    payload = {
        "success": True,
        "message": message,
        "data": {} if data is None else data,
        "request_id": get_request_id(),
    }
    return jsonify(payload), status_code


def error_response(
    code: str,
    message: str,
    status_code: int = 400,
):
    payload = {
        "success": False,
        "error": {
            "code": code,
            "message": message,
        },
        "request_id": get_request_id(),
    }
    return jsonify(payload), status_code

