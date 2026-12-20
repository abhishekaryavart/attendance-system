"""Fee Head, School Billing Policy, Billing Period & Versioned Fee Structure Service (Step 8B)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
import json
from typing import Any

import psycopg2

from app.database.pool import DatabaseManager, sanitize_db_error
from app.repositories.academic_session_repository import AcademicSessionRepository
from app.repositories.audit_repository import AuditRepository
from app.repositories.class_repository import ClassRepository
from app.repositories.fee_config_repository import (
    BillingPeriodRepository,
    BillingPeriodRow,
    BillingPolicyRepository,
    BillingPolicyRow,
    FeeHeadRepository,
    FeeHeadRow,
    FeeStructureLineRow,
    FeeStructureRepository,
    FeeStructureSetRow,
)
from app.services.academic_helpers import parse_iso_date, validate_allowed_fields
from app.services.billing_math import money_str, parse_decimal
from app.services.student_profile_helpers import parse_bool_flag
from app.utils.exceptions import ConflictError, NotFoundError, ValidationError
from app.utils.validators import parse_uuid, require_non_empty_str

VALID_FEE_CATEGORIES = frozenset(
    {"TUITION", "ADMISSION", "EXAM", "COMPUTER", "DEVELOPMENT", "SPORTS", "TRANSPORT", "HOSTEL", "LATE_FEE", "LAB", "LIBRARY", "ANNUAL", "OTHER"}
)
VALID_FEE_FREQUENCIES = frozenset(
    {"MONTHLY", "QUARTERLY", "HALF_YEARLY", "ANNUAL", "ONE_TIME", "EXAM_SPECIFIC", "CUSTOM"}
)
VALID_MID_SESSION_POLICIES = frozenset({"FULL_PERIOD", "NEXT_PERIOD", "PRORATE_BY_DAYS"})
VALID_STACKING_MODES = frozenset({"HIGHEST_ONLY", "SEQUENTIAL_HEAD_FIRST", "ADDITIVE_CAPPED"})
VALID_ROUNDING_MODES = frozenset({"HALF_UP", "FLOOR", "CEILING"})

ALLOWED_HEAD_CREATE = frozenset({"head_code", "name", "category", "frequency", "is_optional", "is_active", "description"})
ALLOWED_HEAD_UPDATE = frozenset({"name", "category", "frequency", "is_optional", "is_active", "description"})
ALLOWED_POLICY_UPDATE = frozenset(
    {
        "mid_session_policy",
        "allow_discount_stacking",
        "discount_stacking_mode",
        "rounding_mode",
        "allow_fine_compounding",
        "max_total_discount_percent",
        "default_grace_days",
    }
)
ALLOWED_PERIOD_CREATE = frozenset(
    {"academic_year_id", "period_code", "name", "period_type", "start_date", "end_date", "due_date", "is_active"}
)
ALLOWED_STRUCTURE_CREATE = frozenset(
    {"structure_code", "name", "academic_year_id", "class_id", "effective_from", "effective_to", "installment_config", "notes", "items", "finalize", "archive_overlapping"}
)
ALLOWED_STRUCTURE_LINE = frozenset(
    {"fee_head_id", "amount", "due_day", "late_fee_per_day", "is_optional", "installment_count", "installment_config", "effective_from", "effective_to", "is_active"}
)


def serialize_fee_head(r: FeeHeadRow) -> dict[str, Any]:
    return {
        "id": r.id,
        "school_id": r.school_id,
        "head_code": r.head_code,
        "name": r.name,
        "category": r.category,
        "frequency": r.frequency,
        "is_optional": r.is_optional,
        "is_active": r.is_active,
        "description": r.description,
        "created_at": r.created_at.isoformat() if r.created_at else None,
        "updated_at": r.updated_at.isoformat() if r.updated_at else None,
    }


def serialize_policy(r: BillingPolicyRow) -> dict[str, Any]:
    return {
        "id": r.id,
        "school_id": r.school_id,
        "mid_session_policy": r.mid_session_policy,
        "allow_discount_stacking": r.allow_discount_stacking,
        "discount_stacking_mode": r.discount_stacking_mode,
        "rounding_mode": r.rounding_mode,
        "allow_fine_compounding": r.allow_fine_compounding,
        "max_total_discount_percent": money_str(r.max_total_discount_percent),
        "default_grace_days": r.default_grace_days,
        "updated_by": r.updated_by,
        "updated_at": r.updated_at.isoformat() if r.updated_at else None,
    }


def serialize_period(r: BillingPeriodRow) -> dict[str, Any]:
    return {
        "id": r.id,
        "school_id": r.school_id,
        "academic_year_id": r.academic_year_id,
        "academic_year_code": r.academic_year_code,
        "period_code": r.period_code,
        "name": r.name,
        "period_type": r.period_type,
        "start_date": r.start_date.isoformat(),
        "end_date": r.end_date.isoformat(),
        "due_date": r.due_date.isoformat(),
        "is_active": r.is_active,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


def serialize_structure_line(r: FeeStructureLineRow) -> dict[str, Any]:
    return {
        "id": r.id,
        "structure_set_id": r.structure_set_id,
        "fee_head_id": r.fee_head_id,
        "head_code": r.head_code,
        "head_name": r.head_name,
        "head_category": r.head_category,
        "head_frequency": r.head_frequency,
        "amount": money_str(r.amount),
        "due_day": r.due_day,
        "late_fee_per_day": money_str(r.late_fee_per_day),
        "is_optional": r.is_optional,
        "installment_count": r.installment_count,
        "installment_config": r.installment_config,
        "effective_from": r.effective_from.isoformat() if r.effective_from else None,
        "effective_to": r.effective_to.isoformat() if r.effective_to else None,
        "is_active": r.is_active,
    }


def serialize_structure_set(s: FeeStructureSetRow, lines: list[FeeStructureLineRow] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": s.id,
        "school_id": s.school_id,
        "structure_code": s.structure_code,
        "name": s.name,
        "academic_year_id": s.academic_year_id,
        "academic_year_code": s.academic_year_code,
        "class_id": s.class_id,
        "class_code": s.class_code,
        "class_name": s.class_name,
        "version_no": s.version_no,
        "previous_revision_id": s.previous_revision_id,
        "status": s.status,
        "effective_from": s.effective_from.isoformat() if s.effective_from else None,
        "effective_to": s.effective_to.isoformat() if s.effective_to else None,
        "installment_config": s.installment_config,
        "notes": s.notes,
        "activated_at": s.activated_at.isoformat() if s.activated_at else None,
        "finalized_at": s.finalized_at.isoformat() if s.finalized_at else None,
        "created_at": s.created_at.isoformat() if s.created_at else None,
        "updated_at": s.updated_at.isoformat() if s.updated_at else None,
    }
    if lines is not None:
        out["items"] = [serialize_structure_line(x) for x in lines]
    return out


def _map_config_db_error(exc: psycopg2.Error) -> Exception:
    msg = str(exc)
    if "uq_fee_heads_school_code" in msg:
        return ConflictError("Fee head code already exists in this school.", error_code="DUPLICATE_FEE_HEAD_CODE")
    if "uq_fee_heads_school_name" in msg:
        return ConflictError("Fee head name already exists in this school.", error_code="DUPLICATE_FEE_HEAD_NAME")
    if "uq_bp_school_year_code" in msg:
        return ConflictError("Billing period code already exists in this academic session.", error_code="DUPLICATE_BILLING_PERIOD")
    if "BILLING_PERIOD_OVERLAP" in msg:
        return ConflictError("Overlapping active billing period exists for this schedule type.", error_code="BILLING_PERIOD_OVERLAP")
    if "BILLING_PERIOD_OUT_OF_SESSION" in msg or "STRUCTURE_DATES_OUT_OF_SESSION" in msg:
        return ValidationError("Dates must fall within the target academic session start and end dates.", error_code="DATES_OUT_OF_SESSION")
    if "OVERLAPPING_ACTIVE_FEE_STRUCTURE" in msg:
        return ConflictError("An active/finalized fee structure revision already covers this class/session effective window.", error_code="OVERLAPPING_ACTIVE_FEE_STRUCTURE")
    if "FINALIZED_STRUCTURE_IMMUTABLE" in msg or "ARCHIVED_STRUCTURE_IMMUTABLE" in msg or "LIVE_STRUCTURE_IMMUTABLE" in msg or "STRUCTURE_IN_USE_IMMUTABLE" in msg:
        return ConflictError("Finalized, archived, or invoiced fee structure terms cannot be edited; create a new revision.", error_code="STRUCTURE_IMMUTABLE")
    if "uq_fss_" in msg:
        return ConflictError("Fee structure code or version already exists.", error_code="DUPLICATE_FEE_STRUCTURE")
    return sanitize_db_error(exc)


class FeeConfigurationService:
    """Service layer for fee heads, policies, billing periods & versioned class structures."""

    def __init__(
        self,
        db: DatabaseManager,
        *,
        head_repo: FeeHeadRepository | None = None,
        policy_repo: BillingPolicyRepository | None = None,
        period_repo: BillingPeriodRepository | None = None,
        structure_repo: FeeStructureRepository | None = None,
        session_repo: AcademicSessionRepository | None = None,
        class_repo: ClassRepository | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._head_repo = head_repo or FeeHeadRepository()
        self._policy_repo = policy_repo or BillingPolicyRepository()
        self._period_repo = period_repo or BillingPeriodRepository()
        self._structure_repo = structure_repo or FeeStructureRepository()
        self._session_repo = session_repo or AcademicSessionRepository()
        self._class_repo = class_repo or ClassRepository()
        self._audit_repo = audit_repo or AuditRepository()

    # -- Fee Heads --
    def list_fee_heads(
        self, school_id: str, *, category: str | None = None, frequency: str | None = None,
        is_active: bool | None = None, limit: int = 50, offset: int = 0,
    ) -> list[dict[str, Any]]:
        norm_school = parse_uuid(school_id, "school_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                rows = self._head_repo.list_by_school(
                    cur, norm_school,
                    category=category.strip().upper() if category else None,
                    frequency=frequency.strip().upper() if frequency else None,
                    is_active=is_active, limit=limit, offset=offset,
                )
        return [serialize_fee_head(r) for r in rows]

    def get_fee_head(self, *, school_id: str, head_id: str) -> dict[str, Any]:
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                r = self._head_repo.get_by_id(cur, parse_uuid(school_id, "school_id"), parse_uuid(head_id, "head_id"))
                if r is None:
                    raise NotFoundError("Fee head not found for this school.")
        return serialize_fee_head(r)

    def create_fee_head(
        self, *, school_id: str, payload: dict[str, Any], actor_id: str, actor_role: str,
        actor_code: str | None = None, ip_address: str | None = None, request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_HEAD_CREATE, "fee_head")

        head_code = require_non_empty_str(payload.get("head_code"), "head_code", 40).upper()
        name = require_non_empty_str(payload.get("name"), "name", 100)
        cat = require_non_empty_str(payload.get("category") or "TUITION", "category", 30).upper()
        freq = require_non_empty_str(payload.get("frequency") or "MONTHLY", "frequency", 20).upper()
        if cat not in VALID_FEE_CATEGORIES:
            raise ValidationError("Invalid fee head category.", error_code="INVALID_FEE_CATEGORY")
        if freq not in VALID_FEE_FREQUENCIES:
            raise ValidationError("Invalid fee head frequency.", error_code="INVALID_FEE_FREQUENCY")
        is_opt = parse_bool_flag(payload.get("is_optional"), "is_optional", default=False)
        is_act = parse_bool_flag(payload.get("is_active"), "is_active", default=True)
        desc = str(payload["description"]).strip()[:500] if payload.get("description") else None

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    row = self._head_repo.create(
                        cur, school_id=norm_school, head_code=head_code, name=name,
                        category=cat, frequency=freq, is_optional=is_opt, is_active=is_act, description=desc,
                    )
                    self._audit_repo.insert_erp_audit(
                        cur, school_id=norm_school, actor_user_id=norm_actor, actor_user_code=actor_code,
                        actor_role=actor_role, action="FEE_HEAD_CREATED", category="BILLING",
                        result="SUCCESS", severity="INFO", entity_type="FEE_HEAD",
                        entity_id=row.id, entity_code=row.head_code,
                        details={"category": cat, "frequency": freq}, ip_address=ip_address, request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise _map_config_db_error(exc) from exc
        return serialize_fee_head(row)

    def update_fee_head(
        self, *, school_id: str, head_id: str, payload: dict[str, Any], actor_id: str, actor_role: str,
        actor_code: str | None = None, ip_address: str | None = None, request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_hid = parse_uuid(head_id, "head_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_HEAD_UPDATE, "fee_head_update")

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    cur_row = self._head_repo.get_by_id(cur, norm_school, norm_hid, for_update=True)
                    if cur_row is None:
                        raise NotFoundError("Fee head not found for this school.")
                    name = require_non_empty_str(payload["name"], "name", 100) if "name" in payload else cur_row.name
                    cat = require_non_empty_str(payload["category"], "category", 30).upper() if "category" in payload else cur_row.category
                    freq = require_non_empty_str(payload["frequency"], "frequency", 20).upper() if "frequency" in payload else cur_row.frequency
                    if cat not in VALID_FEE_CATEGORIES:
                        raise ValidationError("Invalid fee head category.", error_code="INVALID_FEE_CATEGORY")
                    if freq not in VALID_FEE_FREQUENCIES:
                        raise ValidationError("Invalid fee head frequency.", error_code="INVALID_FEE_FREQUENCY")
                    is_opt = parse_bool_flag(payload["is_optional"], "is_optional") if "is_optional" in payload else cur_row.is_optional
                    is_act = parse_bool_flag(payload["is_active"], "is_active") if "is_active" in payload else cur_row.is_active
                    desc = (str(payload["description"]).strip()[:500] or None) if "description" in payload else cur_row.description

                    updated = self._head_repo.update(
                        cur, school_id=norm_school, head_id=norm_hid, name=name, category=cat,
                        frequency=freq, is_optional=is_opt, is_active=is_act, description=desc,
                    )
                    self._audit_repo.insert_erp_audit(
                        cur, school_id=norm_school, actor_user_id=norm_actor, actor_user_code=actor_code,
                        actor_role=actor_role, action="FEE_HEAD_UPDATED", category="BILLING",
                        result="SUCCESS", severity="INFO", entity_type="FEE_HEAD",
                        entity_id=updated.id, entity_code=updated.head_code,
                        details={"updated_fields": sorted(payload.keys()), "is_active": updated.is_active},
                        ip_address=ip_address, request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise _map_config_db_error(exc) from exc
        return serialize_fee_head(updated)

    # -- Billing Policy --
    def get_billing_policy(self, school_id: str) -> dict[str, Any] | None:
        norm_school = parse_uuid(school_id, "school_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                r = self._policy_repo.get_by_school(cur, norm_school)
        return serialize_policy(r) if r else None

    def upsert_billing_policy(
        self, *, school_id: str, payload: dict[str, Any], actor_id: str, actor_role: str,
        actor_code: str | None = None, ip_address: str | None = None, request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_POLICY_UPDATE, "billing_policy")

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                cur_pol = self._policy_repo.get_by_school(cur, norm_school)
                mid = (
                    require_non_empty_str(payload["mid_session_policy"], "mid_session_policy", 30).upper()
                    if "mid_session_policy" in payload
                    else (cur_pol.mid_session_policy if cur_pol else "FULL_PERIOD")
                )
                if mid not in VALID_MID_SESSION_POLICIES:
                    raise ValidationError("Invalid mid_session_policy.")
                allow_stack = (
                    parse_bool_flag(payload["allow_discount_stacking"], "allow_discount_stacking")
                    if "allow_discount_stacking" in payload
                    else (cur_pol.allow_discount_stacking if cur_pol else False)
                )
                stack_mode = (
                    require_non_empty_str(payload["discount_stacking_mode"], "discount_stacking_mode", 30).upper()
                    if "discount_stacking_mode" in payload
                    else (cur_pol.discount_stacking_mode if cur_pol else "HIGHEST_ONLY")
                )
                if stack_mode not in VALID_STACKING_MODES:
                    raise ValidationError("Invalid discount_stacking_mode.")
                if not allow_stack:
                    stack_mode = "HIGHEST_ONLY"
                rmode = (
                    require_non_empty_str(payload["rounding_mode"], "rounding_mode", 20).upper()
                    if "rounding_mode" in payload
                    else (cur_pol.rounding_mode if cur_pol else "HALF_UP")
                )
                if rmode not in VALID_ROUNDING_MODES:
                    raise ValidationError("Invalid rounding_mode.")
                comp = (
                    parse_bool_flag(payload["allow_fine_compounding"], "allow_fine_compounding")
                    if "allow_fine_compounding" in payload
                    else (cur_pol.allow_fine_compounding if cur_pol else False)
                )
                max_pct = (
                    parse_decimal(payload["max_total_discount_percent"], "max_total_discount_percent", min_value=Decimal("0.00"), max_value=Decimal("100.00"))
                    if "max_total_discount_percent" in payload
                    else (cur_pol.max_total_discount_percent if cur_pol else Decimal("100.00"))
                )
                grace = (
                    int(payload["default_grace_days"])
                    if "default_grace_days" in payload
                    else (cur_pol.default_grace_days if cur_pol else 0)
                )
                if grace < 0 or grace > 365:
                    raise ValidationError("default_grace_days must be between 0 and 365.")

                saved = self._policy_repo.upsert(
                    cur, school_id=norm_school, mid_session_policy=mid,
                    allow_discount_stacking=allow_stack, discount_stacking_mode=stack_mode,
                    rounding_mode=rmode, allow_fine_compounding=comp,
                    max_total_discount_percent=max_pct, default_grace_days=grace, updated_by=norm_actor,
                )
                self._audit_repo.insert_erp_audit(
                    cur, school_id=norm_school, actor_user_id=norm_actor, actor_user_code=actor_code,
                    actor_role=actor_role, action="BILLING_POLICY_UPDATED", category="BILLING",
                    result="SUCCESS", severity="INFO", entity_type="BILLING_POLICY",
                    entity_id=saved.id, details={"mid_session_policy": mid, "allow_discount_stacking": allow_stack, "stacking_mode": stack_mode},
                    ip_address=ip_address, request_id=request_id,
                )
        return serialize_policy(saved)

    # -- Billing Periods --
    def list_billing_periods(
        self, school_id: str, *, academic_year_id: str | None = None, period_type: str | None = None,
        is_active: bool | None = None, limit: int = 50, offset: int = 0,
    ) -> list[dict[str, Any]]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_ay = parse_uuid(academic_year_id, "academic_year_id") if academic_year_id else None
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                rows = self._period_repo.list_by_school(
                    cur, norm_school, academic_year_id=norm_ay,
                    period_type=period_type.strip().upper() if period_type else None,
                    is_active=is_active, limit=limit, offset=offset,
                )
        return [serialize_period(r) for r in rows]

    def create_billing_period(
        self, *, school_id: str, payload: dict[str, Any], actor_id: str, actor_role: str,
        actor_code: str | None = None, ip_address: str | None = None, request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_PERIOD_CREATE, "billing_period")

        ay_id = parse_uuid(payload.get("academic_year_id"), "academic_year_id")
        pcode = require_non_empty_str(payload.get("period_code"), "period_code", 30).upper()
        name = require_non_empty_str(payload.get("name"), "name", 100)
        ptype = require_non_empty_str(payload.get("period_type"), "period_type", 20).upper()
        if ptype not in VALID_FEE_FREQUENCIES or ptype == "ONE_TIME":
            raise ValidationError("period_type must be MONTHLY, QUARTERLY, HALF_YEARLY, ANNUAL, EXAM_SPECIFIC, or CUSTOM.")
        sdate = parse_iso_date(payload.get("start_date"), "start_date")
        edate = parse_iso_date(payload.get("end_date"), "end_date")
        ddate = parse_iso_date(payload.get("due_date"), "due_date")
        if edate < sdate or ddate < sdate:
            raise ValidationError("end_date and due_date must be >= start_date.")
        is_act = parse_bool_flag(payload.get("is_active"), "is_active", default=True)

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    ay = self._session_repo.get_by_id(cur, norm_school, ay_id)
                    if ay is None:
                        raise NotFoundError("Academic session not found for this school.")
                    if ay.status == "CLOSED":
                        raise ConflictError("Cannot define billing periods in a CLOSED academic session.", error_code="SESSION_CLOSED")
                    if ay.start_date and ay.end_date and (sdate < ay.start_date or edate > ay.end_date):
                        raise ValidationError(
                            f"Billing period dates ({sdate.isoformat()} to {edate.isoformat()}) must fall within academic session '{ay.year_code}' ({ay.start_date.isoformat()} to {ay.end_date.isoformat()}).",
                            error_code="DATES_OUT_OF_SESSION",
                        )
                    if self._period_repo.get_by_code(cur, norm_school, ay_id, pcode) is not None:
                        raise ConflictError(
                            "Billing period code already exists in this academic session.",
                            error_code="DUPLICATE_BILLING_PERIOD",
                        )
                    if is_act and ptype in ("MONTHLY", "QUARTERLY", "HALF_YEARLY", "ANNUAL"):
                        existing_active = self._period_repo.list_by_school(
                            cur,
                            norm_school,
                            academic_year_id=ay_id,
                            period_type=ptype,
                            is_active=True,
                            limit=200,
                            offset=0,
                        )
                        for ex in existing_active:
                            if ex.start_date <= edate and ex.end_date >= sdate:
                                raise ConflictError(
                                    "Overlapping active billing period exists for this schedule type.",
                                    error_code="BILLING_PERIOD_OVERLAP",
                                )
                    row = self._period_repo.create(
                        cur, school_id=norm_school, academic_year_id=ay_id, period_code=pcode,
                        name=name, period_type=ptype, start_date=sdate, end_date=edate,
                        due_date=ddate, is_active=is_act, created_by=norm_actor,
                    )
                    self._audit_repo.insert_erp_audit(
                        cur, school_id=norm_school, actor_user_id=norm_actor, actor_user_code=actor_code,
                        actor_role=actor_role, action="BILLING_PERIOD_CREATED", category="BILLING",
                        result="SUCCESS", severity="INFO", entity_type="BILLING_PERIOD",
                        entity_id=row.id, entity_code=row.period_code,
                        details={"academic_year_id": ay_id, "period_type": ptype},
                        ip_address=ip_address, request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise _map_config_db_error(exc) from exc
        return serialize_period(row)

    # -- Versioned Fee Structures --
    def _validate_and_prepare_lines(
        self, cur, *, school_id: str, ay_start: date, ay_end: date, raw_items: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        if not isinstance(raw_items, list) or not raw_items:
            raise ValidationError("At least one fee head item is required in a fee structure.")
        seen_heads: set[str] = set()
        out: list[dict[str, Any]] = []
        for idx, item in enumerate(raw_items, start=1):
            validate_allowed_fields(item, ALLOWED_STRUCTURE_LINE, f"structure_item[{idx}]")
            hid = parse_uuid(item.get("fee_head_id"), "fee_head_id")
            if hid in seen_heads:
                raise ValidationError("Duplicate fee_head_id inside same fee structure revision.")
            seen_heads.add(hid)
            fh = self._head_repo.get_by_id(cur, school_id, hid)
            if fh is None or not fh.is_active:
                raise ValidationError(f"Fee head '{hid}' is missing or inactive.", error_code="INACTIVE_REFERENCE")
            amt = parse_decimal(item.get("amount"), "amount", min_value=Decimal("0.00"))
            late_per_day = parse_decimal(item.get("late_fee_per_day") if item.get("late_fee_per_day") is not None else "0.00", "late_fee_per_day", min_value=Decimal("0.00"))
            due_day = int(item["due_day"]) if item.get("due_day") is not None else None
            if due_day is not None and not (1 <= due_day <= 31):
                raise ValidationError("due_day must be between 1 and 31.")
            is_opt = parse_bool_flag(item.get("is_optional"), "is_optional", default=fh.is_optional)
            inst_cnt = int(item["installment_count"]) if item.get("installment_count") is not None else None
            if inst_cnt is not None and inst_cnt < 1:
                raise ValidationError("installment_count must be >= 1.")
            inst_cfg = item.get("installment_config") or []
            if not isinstance(inst_cfg, list):
                raise ValidationError("installment_config must be a list.")
            ef_from = parse_iso_date(item["effective_from"], "effective_from") if item.get("effective_from") else None
            ef_to = parse_iso_date(item["effective_to"], "effective_to") if item.get("effective_to") else None
            if ef_from and ef_to and ef_to < ef_from:
                raise ValidationError("effective_to cannot precede effective_from.")
            out.append(
                {
                    "fee_head_id": hid,
                    "amount": amt,
                    "due_day": due_day,
                    "late_fee_per_day": late_per_day,
                    "is_optional": is_opt,
                    "installment_count": inst_cnt,
                    "installment_config": inst_cfg,
                    "effective_from": ef_from,
                    "effective_to": ef_to,
                    "is_active": parse_bool_flag(item.get("is_active"), "is_active", default=True),
                }
            )
        return out

    def _validate_structure_window(
        self, *, ay_start: date, ay_end: date, effective_from, effective_to,
    ) -> None:
        if effective_from and effective_to and effective_to < effective_from:
            raise ValidationError("effective_to cannot precede effective_from.")
        if (effective_from and (effective_from < ay_start or effective_from > ay_end)) or (
            effective_to and (effective_to < ay_start or effective_to > ay_end)
        ):
            raise ValidationError(
                f"Structure effective dates must fall within the academic session ({ay_start.isoformat()} to {ay_end.isoformat()}).",
                error_code="DATES_OUT_OF_SESSION",
            )

    def _find_overlapping_live(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str,
        class_id: str,
        effective_from,
        effective_to,
        exclude_set_id: str | None = None,
    ):
        if hasattr(self._structure_repo, "find_overlapping_live_sets"):
            return self._structure_repo.find_overlapping_live_sets(
                cur,
                school_id,
                academic_year_id,
                class_id,
                effective_from=effective_from,
                effective_to=effective_to,
                exclude_set_id=exclude_set_id,
            )
        from datetime import date as _d

        new_s = effective_from or _d(1900, 1, 1)
        new_e = effective_to or _d(2999, 12, 31)
        candidates = self._structure_repo.list_sets(
            cur, school_id, academic_year_id=academic_year_id, class_id=class_id, limit=100, offset=0,
        )
        hits = []
        for s in candidates:
            if exclude_set_id and s.id == exclude_set_id:
                continue
            if s.status not in ("ACTIVE", "FINALIZED"):
                continue
            ex_s = s.effective_from or _d(1900, 1, 1)
            ex_e = s.effective_to or _d(2999, 12, 31)
            if ex_s <= new_e and ex_e >= new_s:
                hits.append(s)
        return hits

    def list_fee_structures(
        self, school_id: str, *, academic_year_id: str | None = None, class_id: str | None = None,
        status: str | None = None, include_items: bool = False, limit: int = 50, offset: int = 0,
    ) -> list[dict[str, Any]]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_ay = parse_uuid(academic_year_id, "academic_year_id") if academic_year_id else None
        norm_cls = parse_uuid(class_id, "class_id") if class_id else None
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                sets = self._structure_repo.list_sets(
                    cur, norm_school, academic_year_id=norm_ay, class_id=norm_cls,
                    status=status.strip().upper() if status else None, limit=limit, offset=offset,
                )
                if not include_items:
                    return [serialize_structure_set(s) for s in sets]
                return [
                    serialize_structure_set(s, self._structure_repo.list_lines_for_set(cur, norm_school, s.id))
                    for s in sets
                ]

    def get_fee_structure(self, *, school_id: str, structure_id: str) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_sid = parse_uuid(structure_id, "structure_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                s = self._structure_repo.get_set_by_id(cur, norm_school, norm_sid)
                if s is None:
                    raise NotFoundError("Fee structure not found for this school.")
                lines = self._structure_repo.list_lines_for_set(cur, norm_school, norm_sid)
        return serialize_structure_set(s, lines)

    def create_fee_structure(
        self, *, school_id: str, payload: dict[str, Any], actor_id: str, actor_role: str,
        actor_code: str | None = None, ip_address: str | None = None, request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_STRUCTURE_CREATE, "fee_structure")

        scode = require_non_empty_str(payload.get("structure_code"), "structure_code", 40).upper()
        name = require_non_empty_str(payload.get("name"), "name", 120)
        ay_id = parse_uuid(payload.get("academic_year_id"), "academic_year_id")
        cls_id = parse_uuid(payload.get("class_id"), "class_id")
        ef_from = parse_iso_date(payload["effective_from"], "effective_from") if payload.get("effective_from") else None
        ef_to = parse_iso_date(payload["effective_to"], "effective_to") if payload.get("effective_to") else None
        finalize_now = parse_bool_flag(payload.get("finalize"), "finalize", default=False)
        archive_overlapping = parse_bool_flag(payload.get("archive_overlapping"), "archive_overlapping", default=False)
        inst_cfg = payload.get("installment_config") or []
        if not isinstance(inst_cfg, list):
            raise ValidationError("installment_config must be a list.")
        notes = str(payload["notes"]).strip()[:500] if payload.get("notes") else None

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    ay = self._session_repo.get_by_id(cur, norm_school, ay_id)
                    if ay is None:
                        raise NotFoundError("Academic session not found for this school.")
                    if ay.status == "CLOSED":
                        raise ConflictError("Cannot create fee structure for a CLOSED academic session.", error_code="SESSION_CLOSED")
                    self._validate_structure_window(
                        ay_start=ay.start_date, ay_end=ay.end_date, effective_from=ef_from, effective_to=ef_to,
                    )
                    cls = self._class_repo.get_by_id(cur, norm_school, cls_id)
                    if cls is None or not cls.is_active:
                        raise ValidationError("Target class is missing or inactive.", error_code="INACTIVE_REFERENCE")
                    lines_data = self._validate_and_prepare_lines(
                        cur, school_id=norm_school, ay_start=ay.start_date, ay_end=ay.end_date,
                        raw_items=payload.get("items") or [],
                    )
                    if finalize_now:
                        overlaps = self._find_overlapping_live(
                            cur, school_id=norm_school, academic_year_id=ay_id, class_id=cls_id,
                            effective_from=ef_from, effective_to=ef_to,
                        )
                        if overlaps and not archive_overlapping:
                            ex = overlaps[0]
                            raise ConflictError(
                                f"An active/finalized fee structure (v{ex.version_no}: {ex.name}, status {ex.status}) already covers this class/session effective window. Edit the existing structure or create a non-overlapping revision instead.",
                                error_code="OVERLAPPING_ACTIVE_FEE_STRUCTURE",
                            )
                        if overlaps and archive_overlapping:
                            cur.execute(
                                """
                                UPDATE fee_structure_sets
                                SET status = 'ARCHIVED'
                                WHERE school_id = %s AND id = ANY(%s::uuid[]);
                                """,
                                (norm_school, [x.id for x in overlaps]),
                            )
                    ver = self._structure_repo.next_version_no(cur, norm_school, ay_id, cls_id)
                    fset = self._structure_repo.create_set(
                        cur, school_id=norm_school, structure_code=scode, name=name,
                        academic_year_id=ay_id, class_id=cls_id, version_no=ver,
                        previous_revision_id=None, status="DRAFT",
                        effective_from=ef_from, effective_to=ef_to,
                        installment_config=inst_cfg, notes=notes, created_by=norm_actor,
                    )
                    lines = [
                        self._structure_repo.insert_line(
                            cur, school_id=norm_school, structure_set_id=fset.id,
                            academic_year_id=ay_id, class_id=cls_id, **ld,
                        )
                        for ld in lines_data
                    ]
                    if finalize_now:
                        fset = self._structure_repo.set_status(
                            cur, school_id=norm_school, set_id=fset.id, status="FINALIZED", actor_id=norm_actor,
                        )
                    self._audit_repo.insert_erp_audit(
                        cur, school_id=norm_school, actor_user_id=norm_actor, actor_user_code=actor_code,
                        actor_role=actor_role, action="FEE_STRUCTURE_CREATED", category="BILLING",
                        result="SUCCESS", severity="INFO", entity_type="FEE_STRUCTURE",
                        entity_id=fset.id, entity_code=fset.structure_code,
                        details={"version_no": ver, "item_count": len(lines), "status": fset.status},
                        ip_address=ip_address, request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise _map_config_db_error(exc) from exc
        return serialize_structure_set(fset, lines)

    def create_revision(
        self, *, school_id: str, structure_id: str, payload: dict[str, Any], actor_id: str, actor_role: str,
        actor_code: str | None = None, ip_address: str | None = None, request_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a new editable DRAFT revision cloned from or updating an existing structure."""
        norm_school = parse_uuid(school_id, "school_id")
        norm_sid = parse_uuid(structure_id, "structure_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(
            payload,
            frozenset({"name", "effective_from", "effective_to", "installment_config", "notes", "items"}),
            "fee_structure_revision",
        )

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    prev = self._structure_repo.get_set_by_id(cur, norm_school, norm_sid)
                    if prev is None:
                        raise NotFoundError("Base fee structure revision not found for this school.")
                    ay = self._session_repo.get_by_id(cur, norm_school, prev.academic_year_id)
                    if ay and ay.status == "CLOSED":
                        raise ConflictError("Cannot revise fee structure in a CLOSED session.", error_code="SESSION_CLOSED")

                    prev_lines = self._structure_repo.list_lines_for_set(cur, norm_school, norm_sid)
                    if "items" in payload:
                        lines_data = self._validate_and_prepare_lines(
                            cur, school_id=norm_school, ay_start=ay.start_date, ay_end=ay.end_date,
                            raw_items=payload["items"],
                        )
                    else:
                        lines_data = [
                            {
                                "fee_head_id": ln.fee_head_id, "amount": ln.amount, "due_day": ln.due_day,
                                "late_fee_per_day": ln.late_fee_per_day, "is_optional": ln.is_optional,
                                "installment_count": ln.installment_count, "installment_config": ln.installment_config,
                                "effective_from": ln.effective_from, "effective_to": ln.effective_to, "is_active": ln.is_active,
                            }
                            for ln in prev_lines
                        ]

                    ef_from = parse_iso_date(payload["effective_from"], "effective_from") if ("effective_from" in payload and payload["effective_from"]) else (None if "effective_from" in payload else prev.effective_from)
                    ef_to = parse_iso_date(payload["effective_to"], "effective_to") if ("effective_to" in payload and payload["effective_to"]) else (None if "effective_to" in payload else prev.effective_to)
                    if ay:
                        self._validate_structure_window(
                            ay_start=ay.start_date, ay_end=ay.end_date, effective_from=ef_from, effective_to=ef_to,
                        )
                    ver = self._structure_repo.next_version_no(cur, norm_school, prev.academic_year_id, prev.class_id)
                    new_set = self._structure_repo.create_set(
                        cur, school_id=norm_school, structure_code=prev.structure_code,
                        name=require_non_empty_str(payload.get("name") or prev.name, "name", 120),
                        academic_year_id=prev.academic_year_id, class_id=prev.class_id,
                        version_no=ver, previous_revision_id=prev.id, status="DRAFT",
                        effective_from=ef_from,
                        effective_to=ef_to,
                        installment_config=payload.get("installment_config") if "installment_config" in payload else prev.installment_config,
                        notes=str(payload["notes"]).strip()[:500] if "notes" in payload else prev.notes,
                        created_by=norm_actor,
                    )
                    lines = [
                        self._structure_repo.insert_line(
                            cur, school_id=norm_school, structure_set_id=new_set.id,
                            academic_year_id=prev.academic_year_id, class_id=prev.class_id, **ld,
                        )
                        for ld in lines_data
                    ]
                    self._audit_repo.insert_erp_audit(
                        cur, school_id=norm_school, actor_user_id=norm_actor, actor_user_code=actor_code,
                        actor_role=actor_role, action="FEE_STRUCTURE_REVISION_CREATED", category="BILLING",
                        result="SUCCESS", severity="INFO", entity_type="FEE_STRUCTURE",
                        entity_id=new_set.id, entity_code=new_set.structure_code,
                        details={"previous_revision_id": prev.id, "version_no": ver},
                        ip_address=ip_address, request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise _map_config_db_error(exc) from exc
        return serialize_structure_set(new_set, lines)

    def update_draft_structure(
        self, *, school_id: str, structure_id: str, payload: dict[str, Any], actor_id: str, actor_role: str,
        actor_code: str | None = None, ip_address: str | None = None, request_id: str | None = None,
    ) -> dict[str, Any]:
        """Update an unactivated DRAFT fee structure revision; finalized/archived/used revisions are blocked."""
        norm_school = parse_uuid(school_id, "school_id")
        norm_sid = parse_uuid(structure_id, "structure_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(
            payload,
            frozenset({"name", "effective_from", "effective_to", "installment_config", "notes", "items"}),
            "fee_structure_update",
        )
        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    cur_set = self._structure_repo.get_set_by_id(cur, norm_school, norm_sid, for_update=True)
                    if cur_set is None:
                        raise NotFoundError("Fee structure not found for this school.")
                    if cur_set.status != "DRAFT":
                        raise ConflictError(
                            f"Cannot directly edit fee structure in '{cur_set.status}' status; create a new revision.",
                            error_code="STRUCTURE_IMMUTABLE",
                        )
                    ay = self._session_repo.get_by_id(cur, norm_school, cur_set.academic_year_id)
                    new_name = require_non_empty_str(payload["name"], "name", 120) if "name" in payload else cur_set.name
                    ef_from = parse_iso_date(payload["effective_from"], "effective_from") if ("effective_from" in payload and payload["effective_from"]) else (None if "effective_from" in payload else cur_set.effective_from)
                    ef_to = parse_iso_date(payload["effective_to"], "effective_to") if ("effective_to" in payload and payload["effective_to"]) else (None if "effective_to" in payload else cur_set.effective_to)
                    if ay:
                        self._validate_structure_window(
                            ay_start=ay.start_date, ay_end=ay.end_date, effective_from=ef_from, effective_to=ef_to,
                        )
                    inst_cfg = payload["installment_config"] if "installment_config" in payload else cur_set.installment_config
                    notes = (str(payload["notes"]).strip()[:500] or None) if "notes" in payload else cur_set.notes

                    cur.execute(
                        """
                        UPDATE fee_structure_sets
                        SET name = %s, effective_from = %s, effective_to = %s, installment_config = %s::jsonb, notes = %s
                        WHERE school_id = %s AND id = %s;
                        """,
                        (new_name, ef_from, ef_to, json.dumps(inst_cfg), notes, norm_school, norm_sid),
                    )
                    if "items" in payload:
                        lines_data = self._validate_and_prepare_lines(
                            cur, school_id=norm_school, ay_start=ay.start_date, ay_end=ay.end_date,
                            raw_items=payload["items"],
                        )
                        self._structure_repo.delete_lines_for_draft(cur, norm_school, norm_sid)
                        lines = [
                            self._structure_repo.insert_line(
                                cur, school_id=norm_school, structure_set_id=norm_sid,
                                academic_year_id=cur_set.academic_year_id, class_id=cur_set.class_id, **ld,
                            )
                            for ld in lines_data
                        ]
                    else:
                        lines = self._structure_repo.list_lines_for_set(cur, norm_school, norm_sid)
                    updated = self._structure_repo.get_set_by_id(cur, norm_school, norm_sid)
                    self._audit_repo.insert_erp_audit(
                        cur, school_id=norm_school, actor_user_id=norm_actor, actor_user_code=actor_code,
                        actor_role=actor_role, action="FEE_STRUCTURE_DRAFT_UPDATED", category="BILLING",
                        result="SUCCESS", severity="INFO", entity_type="FEE_STRUCTURE",
                        entity_id=updated.id, entity_code=updated.structure_code,
                        details={"updated_fields": sorted(payload.keys())}, ip_address=ip_address, request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise _map_config_db_error(exc) from exc
        return serialize_structure_set(updated, lines)

    def transition_structure_status(
        self, *, school_id: str, structure_id: str, target_status: str,
        archive_overlapping: bool = False,
        actor_id: str, actor_role: str, actor_code: str | None = None,
        ip_address: str | None = None, request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_sid = parse_uuid(structure_id, "structure_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        clean_target = target_status.strip().upper()

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    cur_set = self._structure_repo.get_set_by_id(cur, norm_school, norm_sid, for_update=True)
                    if cur_set is None:
                        raise NotFoundError("Fee structure not found for this school.")
                    if cur_set.status == clean_target:
                        lines = self._structure_repo.list_lines_for_set(cur, norm_school, norm_sid)
                        return serialize_structure_set(cur_set, lines)

                    valid_transitions = {
                        "DRAFT": {"ACTIVE", "FINALIZED", "ARCHIVED"},
                        "ACTIVE": {"FINALIZED", "ARCHIVED"},
                        "FINALIZED": {"ARCHIVED"},
                        "ARCHIVED": set(),
                    }
                    if clean_target not in valid_transitions.get(cur_set.status, set()):
                        raise ConflictError(
                            f"Cannot transition fee structure from '{cur_set.status}' to '{clean_target}'.",
                            error_code="INVALID_STRUCTURE_TRANSITION",
                        )

                    if clean_target in ("ACTIVE", "FINALIZED"):
                        ay = self._session_repo.get_by_id(cur, norm_school, cur_set.academic_year_id)
                        if ay and ay.status == "CLOSED":
                            raise ConflictError("Cannot finalize or activate a fee structure in a CLOSED academic session.", error_code="SESSION_CLOSED")
                        cur_lines = self._structure_repo.list_lines_for_set(cur, norm_school, norm_sid)
                        if not cur_lines:
                            raise ValidationError("Cannot finalize a fee structure without at least one fee head item.")
                        overlaps = self._find_overlapping_live(
                            cur,
                            school_id=norm_school,
                            academic_year_id=cur_set.academic_year_id,
                            class_id=cur_set.class_id,
                            effective_from=cur_set.effective_from,
                            effective_to=cur_set.effective_to,
                            exclude_set_id=norm_sid,
                        )
                        if overlaps and not archive_overlapping:
                            ex = overlaps[0]
                            raise ConflictError(
                                f"An active/finalized fee structure revision (v{ex.version_no}: {ex.name}) already covers this class/session effective window. Archive the prior revision or narrow effective dates before finalizing.",
                                error_code="OVERLAPPING_ACTIVE_FEE_STRUCTURE",
                            )
                        if overlaps and archive_overlapping:
                            for ov in overlaps:
                                if hasattr(cur, "execute"):
                                    cur.execute(
                                        "UPDATE fee_structure_sets SET status = 'ARCHIVED' WHERE school_id = %s AND id = %s;",
                                        (norm_school, ov.id),
                                    )
                                else:
                                    self._structure_repo.set_status(cur, school_id=norm_school, set_id=ov.id, status="ARCHIVED", actor_id=norm_actor)

                    updated = self._structure_repo.set_status(
                        cur, school_id=norm_school, set_id=norm_sid, status=clean_target, actor_id=norm_actor,
                    )
                    lines = self._structure_repo.list_lines_for_set(cur, norm_school, norm_sid)
                    self._audit_repo.insert_erp_audit(
                        cur, school_id=norm_school, actor_user_id=norm_actor, actor_user_code=actor_code,
                        actor_role=actor_role, action=f"FEE_STRUCTURE_{clean_target}", category="BILLING",
                        result="SUCCESS", severity="INFO", entity_type="FEE_STRUCTURE",
                        entity_id=updated.id, entity_code=updated.structure_code,
                        details={"before_status": cur_set.status, "after_status": clean_target, "version_no": updated.version_no},
                        ip_address=ip_address, request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise _map_config_db_error(exc) from exc
        return serialize_structure_set(updated, lines)
