"""Shared normalization, validation & address resolution helpers for Step 7I profiles."""

from __future__ import annotations

from typing import Any

from app.utils.exceptions import ValidationError
from app.utils.validators import require_non_empty_str

VALID_BLOOD_GROUPS = frozenset({"A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-", "UNKNOWN"})
VALID_ADMISSION_TYPES = frozenset({"NEW", "TRANSFER"})

ADDRESS_FIELD_LIMITS: dict[str, int] = {
    "address_line_1": 200,
    "address_line_2": 200,
    "village_or_locality": 120,
    "city": 100,
    "district": 100,
    "state": 100,
    "pincode": 20,
    "country": 80,
}

EMPTY_ADDRESS: dict[str, str | None] = {k: None for k in ADDRESS_FIELD_LIMITS}


def normalize_blood_group(raw: Any) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValidationError("blood_group must be a string.", error_code="INVALID_BLOOD_GROUP")
    cleaned = "".join(raw.strip().upper().split())
    if not cleaned:
        return None
    if cleaned not in VALID_BLOOD_GROUPS:
        raise ValidationError(
            "blood_group must be one of A+, A-, B+, B-, AB+, AB-, O+, O-, UNKNOWN.",
            error_code="INVALID_BLOOD_GROUP",
        )
    return cleaned


def normalize_admission_type(raw: Any, *, default: str = "NEW") -> str:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return default
    val = require_non_empty_str(raw, "admission_type", 20).upper()
    if val not in VALID_ADMISSION_TYPES:
        raise ValidationError("admission_type must be NEW or TRANSFER.", error_code="INVALID_ADMISSION_TYPE")
    return val


def parse_bool_flag(raw: Any, field_name: str, *, default: bool | None = None) -> bool:
    if raw is None or raw == "":
        if default is not None:
            return default
        raise ValidationError(f"Field '{field_name}' must be a boolean.")
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        low = raw.strip().lower()
        if low in ("true", "1", "yes"):
            return True
        if low in ("false", "0", "no"):
            return False
    raise ValidationError(f"Field '{field_name}' must be a boolean.")


def mask_identifier(value: str | None) -> str | None:
    if not value:
        return None
    clean = value.strip()
    if len(clean) <= 4:
        return "*" * len(clean)
    return ("*" * (len(clean) - 4)) + clean[-4:]


def _parse_address_dict(
    raw: Any,
    existing: dict[str, str | None],
    *,
    prefix: str,
) -> dict[str, str | None]:
    if raw is None:
        return dict(existing)
    if not isinstance(raw, dict):
        raise ValidationError(f"'{prefix}' must be an object.")
    bad = sorted(k for k in raw if k not in ADDRESS_FIELD_LIMITS)
    if bad:
        raise ValidationError(f"Unsupported field(s) in {prefix}: {', '.join(bad)}.", error_code="DISALLOWED_FIELD")
    out = dict(existing)
    for k, max_len in ADDRESS_FIELD_LIMITS.items():
        if k in raw:
            val = raw[k]
            out[k] = require_non_empty_str(val, f"{prefix}.{k}", max_len) if val not in (None, "") else None
    return out


def resolve_addresses_payload(
    payload: dict[str, Any],
    *,
    existing_current: dict[str, str | None] | None = None,
    existing_permanent: dict[str, str | None] | None = None,
    existing_flat_address: str | None = None,
    existing_same_flag: bool = False,
) -> tuple[dict[str, str | None], dict[str, str | None], bool, str | None]:
    """Resolve independent Current & Permanent structured addresses + backward-compatible flat address.

    - Supports `current_address` dict AND legacy top-level `address`/`city`/`state`/`pincode`.
    - When `same_as_current_address=True` in this payload, copies resolved current values into
      permanent address at write time; later updates where `same_as_current_address` is NOT set
      leave `permanent_address` completely independent.
    """
    cur_addr = dict(existing_current or EMPTY_ADDRESS)
    perm_addr = dict(existing_permanent or EMPTY_ADDRESS)
    flat_address = existing_flat_address

    if "address" in payload:
        flat_address = str(payload["address"]).strip() if payload["address"] not in (None, "") else None
        if "current_address" not in payload:
            cur_addr["address_line_1"] = flat_address[:200] if flat_address else None

    if "city" in payload:
        cur_addr["city"] = require_non_empty_str(payload["city"], "city", 100) if payload["city"] not in (None, "") else None
    if "state" in payload:
        cur_addr["state"] = require_non_empty_str(payload["state"], "state", 100) if payload["state"] not in (None, "") else None
    if "pincode" in payload:
        cur_addr["pincode"] = require_non_empty_str(payload["pincode"], "pincode", 20) if payload["pincode"] not in (None, "") else None

    if "current_address" in payload:
        cur_addr = _parse_address_dict(payload["current_address"], cur_addr, prefix="current_address")
        if "address" not in payload and cur_addr.get("address_line_1"):
            flat_address = cur_addr["address_line_1"]

    if "permanent_address" in payload:
        perm_addr = _parse_address_dict(payload["permanent_address"], perm_addr, prefix="permanent_address")

    if "same_as_current_address" in payload:
        same_flag = parse_bool_flag(payload["same_as_current_address"], "same_as_current_address")
        if same_flag:
            perm_addr = dict(cur_addr)
    else:
        same_flag = existing_same_flag

    return cur_addr, perm_addr, same_flag, flat_address


def serialize_address_dict(addr: dict[str, str | None]) -> dict[str, str | None]:
    return {k: addr.get(k) for k in ADDRESS_FIELD_LIMITS}
