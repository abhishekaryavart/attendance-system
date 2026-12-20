"""Late Fee Rules & Supplementary Non-Compounding Late Fee Service (Step 8E)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import psycopg2

from app.database.pool import DatabaseManager, sanitize_db_error
from app.repositories.academic_session_repository import AcademicSessionRepository
from app.repositories.audit_repository import AuditRepository
from app.repositories.fee_config_repository import BillingPolicyRepository, FeeHeadRepository
from app.repositories.invoice_repository import (
    InvoiceRepository,
    LateFeeApplicationRow,
    LateFeeRepository,
    LateFeeRuleRow,
)
from app.services.academic_helpers import parse_iso_date, validate_allowed_fields
from app.services.billing_math import HUNDRED, ZERO, money_str, parse_decimal, to_money
from app.services.id_generator import IDGenerator
from app.services.invoice_service import serialize_invoice
from app.services.school_branding_service import SchoolBrandingService
from app.services.student_profile_helpers import parse_bool_flag
from app.utils.exceptions import ConflictError, NotFoundError, ValidationError
from app.utils.timezone import school_today_date
from app.utils.validators import parse_uuid, require_non_empty_str

VALID_CALC_TYPES = frozenset({"FIXED", "PERCENTAGE", "PER_DAY"})
ALLOWED_RULE_CREATE = frozenset(
    {
        "rule_code",
        "name",
        "academic_year_id",
        "fee_head_id",
        "calculation_type",
        "rate_value",
        "grace_days",
        "max_late_fee",
        "effective_from",
        "effective_to",
        "allow_compounding",
        "is_active",
    }
)
ALLOWED_RULE_UPDATE = frozenset({"name", "rate_value", "grace_days", "max_late_fee", "is_active"})


def serialize_late_fee_rule(r: LateFeeRuleRow) -> dict[str, Any]:
    return {
        "id": r.id,
        "school_id": r.school_id,
        "rule_code": r.rule_code,
        "name": r.name,
        "academic_year_id": r.academic_year_id,
        "fee_head_id": r.fee_head_id,
        "calculation_type": r.calculation_type,
        "rate_value": money_str(r.rate_value),
        "grace_days": r.grace_days,
        "max_late_fee": money_str(r.max_late_fee) if r.max_late_fee is not None else None,
        "effective_from": r.effective_from.isoformat() if r.effective_from else None,
        "effective_to": r.effective_to.isoformat() if r.effective_to else None,
        "allow_compounding": r.allow_compounding,
        "is_active": r.is_active,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


def serialize_late_fee_app(r: LateFeeApplicationRow) -> dict[str, Any]:
    return {
        "id": r.id,
        "source_invoice_id": r.source_invoice_id,
        "fine_invoice_id": r.fine_invoice_id,
        "fine_invoice_no": r.fine_invoice_no,
        "fine_rule_id": r.fine_rule_id,
        "rule_code": r.rule_code,
        "application_period_key": r.application_period_key,
        "charge_start_date": r.charge_start_date.isoformat(),
        "charge_end_date": r.charge_end_date.isoformat(),
        "overdue_days": r.overdue_days,
        "base_amount": money_str(r.base_amount),
        "fine_amount": money_str(r.fine_amount),
        "applied_at": r.applied_at.isoformat() if r.applied_at else None,
    }


class LateFeeService:
    """Configurable late fee rules + non-mutating supplementary late fee invoice issuance."""

    def __init__(
        self,
        db: DatabaseManager,
        id_generator: IDGenerator,
        *,
        rule_repo: LateFeeRepository | None = None,
        inv_repo: InvoiceRepository | None = None,
        policy_repo: BillingPolicyRepository | None = None,
        head_repo: FeeHeadRepository | None = None,
        session_repo: AcademicSessionRepository | None = None,
        audit_repo: AuditRepository | None = None,
        branding_service: SchoolBrandingService | None = None,
    ) -> None:
        self._db = db
        self._id_gen = id_generator
        self._rule_repo = rule_repo or LateFeeRepository()
        self._inv_repo = inv_repo or InvoiceRepository()
        self._policy_repo = policy_repo or BillingPolicyRepository()
        self._head_repo = head_repo or FeeHeadRepository()
        self._session_repo = session_repo or AcademicSessionRepository()
        self._audit_repo = audit_repo or AuditRepository()
        self._branding_svc = branding_service or SchoolBrandingService(db)

    def list_rules(
        self, school_id: str, *, academic_year_id: str | None = None, is_active: bool | None = None, limit: int = 50, offset: int = 0,
    ) -> list[dict[str, Any]]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_ay = parse_uuid(academic_year_id, "academic_year_id") if academic_year_id else None
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                rows = self._rule_repo.list_rules(cur, norm_school, academic_year_id=norm_ay, is_active=is_active, limit=limit, offset=offset)
        return [serialize_late_fee_rule(r) for r in rows]

    def create_rule(
        self, *, school_id: str, payload: dict[str, Any], actor_id: str, actor_role: str,
        actor_code: str | None = None, ip_address: str | None = None, request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_RULE_CREATE, "late_fee_rule")

        code = require_non_empty_str(payload.get("rule_code"), "rule_code", 40).upper()
        name = require_non_empty_str(payload.get("name"), "name", 120)
        ay_id = parse_uuid(payload["academic_year_id"], "academic_year_id") if payload.get("academic_year_id") else None
        hid = parse_uuid(payload["fee_head_id"], "fee_head_id") if payload.get("fee_head_id") else None
        ctype = require_non_empty_str(payload.get("calculation_type"), "calculation_type", 20).upper()
        if ctype not in VALID_CALC_TYPES:
            raise ValidationError("calculation_type must be FIXED, PERCENTAGE, or PER_DAY.")
        rate = parse_decimal(
            payload.get("rate_value"), "rate_value",
            min_value=Decimal("0.01"), max_value=Decimal("100.00") if ctype == "PERCENTAGE" else None,
        )
        grace = int(payload.get("grace_days") if payload.get("grace_days") is not None else 0)
        if grace < 0 or grace > 365:
            raise ValidationError("grace_days must be between 0 and 365.")
        max_lf = parse_decimal(payload.get("max_late_fee"), "max_late_fee", allow_none=True, min_value=Decimal("0.00"))
        ef_from = parse_iso_date(payload["effective_from"], "effective_from") if payload.get("effective_from") else None
        ef_to = parse_iso_date(payload["effective_to"], "effective_to") if payload.get("effective_to") else None
        if ef_from and ef_to and ef_to < ef_from:
            raise ValidationError("effective_to cannot precede effective_from.")
        allow_comp = parse_bool_flag(payload.get("allow_compounding"), "allow_compounding", default=False)
        is_act = parse_bool_flag(payload.get("is_active"), "is_active", default=True)

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    if ay_id and self._session_repo.get_by_id(cur, norm_school, ay_id) is None:
                        raise NotFoundError("Academic session not found for this school.")
                    if hid and self._head_repo.get_by_id(cur, norm_school, hid) is None:
                        raise NotFoundError("Fee head not found for this school.")
                    created = self._rule_repo.create_rule(
                        cur, school_id=norm_school, rule_code=code, name=name,
                        academic_year_id=ay_id, fee_head_id=hid, calculation_type=ctype,
                        rate_value=rate, grace_days=grace, max_late_fee=max_lf,
                        effective_from=ef_from, effective_to=ef_to,
                        allow_compounding=allow_comp, is_active=is_act, created_by=norm_actor,
                    )
                    self._audit_repo.insert_erp_audit(
                        cur, school_id=norm_school, actor_user_id=norm_actor, actor_user_code=actor_code,
                        actor_role=actor_role, action="LATE_FEE_RULE_CREATED", category="BILLING",
                        result="SUCCESS", severity="INFO", entity_type="LATE_FEE_RULE",
                        entity_id=created.id, entity_code=created.rule_code,
                        details={"calculation_type": ctype, "rate_value": money_str(rate), "grace_days": grace},
                        ip_address=ip_address, request_id=request_id,
                    )
        except psycopg2.Error as exc:
            if "uq_lfr_school_code" in str(exc):
                raise ConflictError("Late fee rule_code already exists in this school.", error_code="DUPLICATE_RULE_CODE") from exc
            raise sanitize_db_error(exc) from exc
        return serialize_late_fee_rule(created)

    def update_rule(
        self, *, school_id: str, rule_id: str, payload: dict[str, Any], actor_id: str, actor_role: str,
        actor_code: str | None = None, ip_address: str | None = None, request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_rid = parse_uuid(rule_id, "rule_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_RULE_UPDATE, "late_fee_rule_update")
        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                cur_rule = self._rule_repo.get_rule_by_id(cur, norm_school, norm_rid)
                if cur_rule is None:
                    raise NotFoundError("Late fee rule not found for this school.")
                rate = (
                    parse_decimal(
                        payload["rate_value"], "rate_value", min_value=Decimal("0.01"),
                        max_value=Decimal("100.00") if cur_rule.calculation_type == "PERCENTAGE" else None,
                    )
                    if "rate_value" in payload
                    else cur_rule.rate_value
                )
                grace = int(payload["grace_days"]) if "grace_days" in payload else cur_rule.grace_days
                if grace < 0 or grace > 365:
                    raise ValidationError("grace_days must be between 0 and 365.")
                max_lf = parse_decimal(payload["max_late_fee"], "max_late_fee", allow_none=True, min_value=ZERO) if "max_late_fee" in payload else cur_rule.max_late_fee
                updated = self._rule_repo.update_rule(
                    cur, school_id=norm_school, rule_id=norm_rid,
                    name=require_non_empty_str(payload["name"], "name", 120) if "name" in payload else cur_rule.name,
                    rate_value=rate, grace_days=grace, max_late_fee=max_lf,
                    is_active=parse_bool_flag(payload["is_active"], "is_active") if "is_active" in payload else cur_rule.is_active,
                )
                self._audit_repo.insert_erp_audit(
                    cur, school_id=norm_school, actor_user_id=norm_actor, actor_user_code=actor_code,
                    actor_role=actor_role, action="LATE_FEE_RULE_UPDATED", category="BILLING",
                    result="SUCCESS", severity="INFO", entity_type="LATE_FEE_RULE",
                    entity_id=updated.id, entity_code=updated.rule_code,
                    details={"updated_fields": sorted(payload.keys())}, ip_address=ip_address, request_id=request_id,
                )
        return serialize_late_fee_rule(updated)

    def apply_late_fee(
        self, *, school_id: str, invoice_id: str, payload: dict[str, Any], actor_id: str, actor_role: str,
        actor_code: str | None = None, ip_address: str | None = None, request_id: str | None = None,
    ) -> dict[str, Any]:
        """Compute and issue a separate supplementary Late Fee invoice without mutating the source invoice."""
        norm_school = parse_uuid(school_id, "school_id")
        norm_iid = parse_uuid(invoice_id, "invoice_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, frozenset({"rule_id", "late_fee_head_id", "as_of_date"}), "apply_late_fee")

        rule_id = parse_uuid(payload.get("rule_id"), "rule_id")
        lf_head_id = parse_uuid(payload.get("late_fee_head_id"), "late_fee_head_id")
        as_of = parse_iso_date(payload["as_of_date"], "as_of_date") if payload.get("as_of_date") else school_today_date()

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    pol = self._policy_repo.get_by_school(cur, norm_school)
                    if pol is None:
                        raise ValidationError("School billing policy must be configured.", error_code="BILLING_POLICY_NOT_CONFIGURED")
                    src = self._inv_repo.get_invoice_by_id(cur, norm_school, norm_iid, for_update=True)
                    if src is None:
                        raise NotFoundError("Source invoice not found for this school.")
                    if src.status not in ("ISSUED", "PARTIAL", "OVERDUE"):
                        raise ConflictError(f"Cannot apply late fee to invoice with status '{src.status}'.", error_code="INELIGIBLE_INVOICE_STATUS")
                    outstanding_principal = max(ZERO, src.total_amount - src.paid_amount - src.adjusted_amount)
                    if outstanding_principal <= ZERO:
                        raise ConflictError("Source invoice has zero outstanding balance.")

                    # Reject applying late fee recursively onto a late-fee invoice unless compounding explicitly enabled
                    cur.execute(
                        "SELECT EXISTS(SELECT 1 FROM invoice_late_fee_applications WHERE school_id = %s AND fine_invoice_id = %s);",
                        (norm_school, norm_iid),
                    )
                    if bool(cur.fetchone()[0]) and not pol.allow_fine_compounding:
                        raise ConflictError("Compounding late fees onto an existing late fee invoice is disabled by school policy.", error_code="LATE_FEE_COMPOUNDING_FORBIDDEN")

                    rule = self._rule_repo.get_rule_by_id(cur, norm_school, rule_id)
                    if rule is None or not rule.is_active:
                        raise ValidationError("Late fee rule is missing or inactive.", error_code="INACTIVE_REFERENCE")
                    if rule.academic_year_id and rule.academic_year_id != src.academic_year_id:
                        raise ValidationError("Late fee rule does not apply to this invoice academic session.")
                    if rule.effective_from and as_of < rule.effective_from:
                        raise ValidationError("Late fee rule is not yet effective on as_of_date.")
                    if rule.effective_to and as_of > rule.effective_to:
                        raise ValidationError("Late fee rule has expired on as_of_date.")

                    lf_head = self._head_repo.get_by_id(cur, norm_school, lf_head_id)
                    if lf_head is None or not lf_head.is_active or lf_head.category != "LATE_FEE":
                        raise ValidationError("late_fee_head_id must refer to an active fee head with category LATE_FEE.")

                    grace = rule.grace_days if rule.grace_days > 0 else pol.default_grace_days
                    charge_start_baseline = src.due_date + timedelta(days=grace + 1)
                    if as_of < charge_start_baseline:
                        raise ValidationError(
                            f"Invoice is still within due_date + grace_days ({grace} days); not overdue on {as_of.isoformat()}.",
                            error_code="NOT_OVERDUE_YET",
                        )

                    # Calculate base amount (optionally scoped to rule.fee_head_id net amount)
                    src_items = self._inv_repo.list_invoice_items(cur, norm_school, norm_iid)
                    if rule.fee_head_id:
                        head_sum = sum((i.net_amount for i in src_items if i.fee_head_id == rule.fee_head_id), ZERO)
                        if head_sum <= ZERO:
                            raise ValidationError("Source invoice does not include the fee head targeted by this late fee rule.")
                        base_amt = min(outstanding_principal, head_sum)
                    else:
                        base_amt = outstanding_principal

                    prior_apps = self._rule_repo.list_applications_for_invoice(cur, norm_school, norm_iid)
                    prior_same_rule = [a for a in prior_apps if a.fine_rule_id == rule.id]
                    if rule.calculation_type in ("FIXED", "PERCENTAGE") and prior_same_rule:
                        raise ConflictError("This FIXED/PERCENTAGE late fee rule has already been applied to this invoice.", error_code="DUPLICATE_LATE_FEE_APPLICATION")

                    if rule.calculation_type == "PER_DAY" and prior_same_rule:
                        last_end = max(a.charge_end_date for a in prior_same_rule)
                        window_start = last_end + timedelta(days=1)
                        if window_start > as_of:
                            raise ConflictError("No new uncharged overdue days exist through as_of_date.", error_code="DUPLICATE_LATE_FEE_WINDOW")
                    else:
                        window_start = charge_start_baseline

                    overdue_days = (as_of - window_start).days + 1
                    if rule.calculation_type == "FIXED":
                        raw_fine = rule.rate_value
                    elif rule.calculation_type == "PERCENTAGE":
                        raw_fine = to_money((base_amt * rule.rate_value) / HUNDRED, pol.rounding_mode)
                    else:
                        raw_fine = to_money(rule.rate_value * Decimal(overdue_days), pol.rounding_mode)

                    prior_rule_total = sum((a.fine_amount for a in prior_same_rule), ZERO)
                    if rule.max_late_fee is not None:
                        remaining_cap = max(ZERO, to_money(rule.max_late_fee - prior_rule_total, pol.rounding_mode))
                        fine_amt = min(raw_fine, remaining_cap)
                    else:
                        fine_amt = to_money(raw_fine, pol.rounding_mode)

                    if fine_amt <= ZERO:
                        raise ConflictError("Late fee cap has already been reached or calculated fine is 0.00.", error_code="LATE_FEE_CAP_REACHED")

                    period_key = f"LF:{src.invoice_no}:{rule.rule_code}:{window_start.isoformat()}:{as_of.isoformat()}"
                    gen_lf = self._id_gen.next_id(cur, norm_school, "INVOICE", require_active_school=True)
                    school_branding_snap = self._branding_svc.build_invoice_snapshot_in_cursor(cur, norm_school)
                    lf_inv = self._inv_repo.create_invoice(
                        cur,
                        school_id=norm_school,
                        invoice_no=gen_lf.business_id,
                        student_id=src.student_id,
                        academic_year_id=src.academic_year_id,
                        enrollment_id=src.enrollment_id,
                        billing_period=f"LATE-{src.billing_period}"[:30],
                        billing_period_id=src.billing_period_id,
                        structure_set_id=None,
                        generation_batch_id=None,
                        idempotency_key=None,
                        issue_date=as_of,
                        due_date=as_of,
                        subtotal_amount=fine_amt,
                        discount_amount=ZERO,
                        fine_amount=ZERO,
                        total_amount=fine_amt,
                        status="ISSUED",
                        notes=f"Late fee for invoice {src.invoice_no} ({rule.rule_code}: {window_start.isoformat()}..{as_of.isoformat()})",
                        calculation_policy_snapshot={"late_fee_rule_id": rule.id, "calculation_type": rule.calculation_type, "overdue_days": overdue_days},
                        previous_outstanding_snapshot=None,
                        created_by=norm_actor,
                        branding_snapshot=school_branding_snap,
                    )
                    lf_item = self._inv_repo.insert_invoice_item(
                        cur,
                        school_id=norm_school,
                        invoice_id=lf_inv.id,
                        fee_head_id=lf_head.id,
                        fee_head_code=lf_head.head_code,
                        fee_head_name=lf_head.name,
                        fee_frequency=lf_head.frequency,
                        description=f"Late fee ({rule.name}) on {src.invoice_no}",
                        quantity=1,
                        unit_amount=fine_amt,
                        discount_amount=ZERO,
                        net_amount=fine_amt,
                        billing_obligation_key=period_key,
                        is_one_time_charge=False,
                        source_structure_id=None,
                        source_structure_set_id=None,
                        source_assignment_id=None,
                        concession_snapshot=[],
                        calculation_snapshot={"source_invoice_id": src.id, "base_amount": money_str(base_amt), "overdue_days": overdue_days},
                    )
                    self._rule_repo.insert_application(
                        cur,
                        school_id=norm_school,
                        source_invoice_id=src.id,
                        fine_invoice_id=lf_inv.id,
                        fine_rule_id=rule.id,
                        application_period_key=period_key,
                        charge_start_date=window_start,
                        charge_end_date=as_of,
                        overdue_days=overdue_days,
                        base_amount=base_amt,
                        fine_amount=fine_amt,
                        applied_by=norm_actor,
                    )
                    self._inv_repo.append_ledger_entry(
                        cur,
                        school_id=norm_school,
                        student_id=src.student_id,
                        academic_year_id=src.academic_year_id,
                        entry_type="LATE_FINE",
                        direction="DEBIT",
                        amount=fine_amt,
                        reference_type="INVOICE",
                        reference_id=lf_inv.id,
                        reference_code=lf_inv.invoice_no,
                        description=f"Late fine {lf_inv.invoice_no} for {src.invoice_no} ({overdue_days}d)",
                        posted_by=norm_actor,
                    )
                    self._audit_repo.insert_erp_audit(
                        cur, school_id=norm_school, actor_user_id=norm_actor, actor_user_code=actor_code,
                        actor_role=actor_role, action="LATE_FEE_APPLIED", category="BILLING",
                        result="SUCCESS", severity="INFO", entity_type="INVOICE",
                        entity_id=lf_inv.id, entity_code=lf_inv.invoice_no,
                        details={"source_invoice_id": src.id, "fine_amount": money_str(fine_amt), "overdue_days": overdue_days},
                        ip_address=ip_address, request_id=request_id,
                    )
        except psycopg2.Error as exc:
            msg = str(exc)
            if "DUPLICATE_LATE_FEE_WINDOW" in msg or "uq_ilfa_rule_period" in msg:
                raise ConflictError("Duplicate late fee application prevented for this invoice window.", error_code="DUPLICATE_LATE_FEE_WINDOW") from exc
            raise sanitize_db_error(exc) from exc

        return {
            "source_invoice_id": norm_iid,
            "late_fee_invoice": serialize_invoice(lf_inv, [lf_item]),
            "overdue_days": overdue_days,
            "base_amount": money_str(base_amt),
            "fine_amount": money_str(fine_amt),
        }
