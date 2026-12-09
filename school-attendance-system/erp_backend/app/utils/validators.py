"""Reusable input validation utilities for ERP APIs and services."""

from __future__ import annotations

import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

from flask import request

from app.utils.exceptions import ValidationError


def parse_uuid(value: Any, field_name: str = "id") -> str:
    if not isinstance(value, (str, uuid.UUID)):
        raise ValidationError(f"Invalid UUID for '{field_name}'.")
    try:
        return str(uuid.UUID(str(value).strip()))
    except (ValueError, AttributeError) as exc:
        raise ValidationError(f"Invalid UUID format for '{field_name}'.") from exc


def require_non_empty_str(value: Any, field_name: str, max_length: int = 255) -> str:
    if not isinstance(value, str):
        raise ValidationError(f"Field '{field_name}' must be a string.")
    cleaned = value.strip()
    if not cleaned:
        raise ValidationError(f"Field '{field_name}' cannot be empty.")
    if len(cleaned) > max_length:
        raise ValidationError(f"Field '{field_name}' exceeds maximum length of {max_length}.")
    return cleaned


def parse_positive_int(value: Any, field_name: str, minimum: int = 1, maximum: int | None = None) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"Field '{field_name}' must be an integer.") from exc
    if parsed < minimum:
        raise ValidationError(f"Field '{field_name}' must be >= {minimum}.")
    if maximum is not None and parsed > maximum:
        raise ValidationError(f"Field '{field_name}' must be <= {maximum}.")
    return parsed


def parse_decimal_amount(
    value: Any,
    field_name: str = "amount",
    allow_zero: bool = False,
) -> Decimal:
    if isinstance(value, float):
        raise ValidationError(f"Field '{field_name}' must not be passed as float; use string or Decimal.")
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValidationError(f"Field '{field_name}' must be a valid decimal amount.") from exc
    if dec.is_nan() or dec.is_infinite():
        raise ValidationError(f"Field '{field_name}' must be a finite decimal.")
    if allow_zero and dec < Decimal("0"):
        raise ValidationError(f"Field '{field_name}' must be >= 0.")
    if not allow_zero and dec <= Decimal("0"):
        raise ValidationError(f"Field '{field_name}' must be > 0.")
    return dec.quantize(Decimal("0.01"))


def validate_json_body(required_fields: list[str] | None = None) -> dict[str, Any]:
    if not request.is_json:
        raise ValidationError("Request Content-Type must be application/json.")
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ValidationError("Request body must be a valid JSON object.")
    for field in required_fields or []:
        if field not in data or data[field] is None:
            raise ValidationError(f"Missing required field '{field}'.")
    return data

