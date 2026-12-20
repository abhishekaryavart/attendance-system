"""Manual Cheque Collection, Clearance, Bounce & History Service (Step 9F.5)."""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import psycopg2

from app.database.pool import DatabaseManager, sanitize_db_error
from app.repositories.audit_repository import AuditRepository
from app.repositories.cheque_repository import ChequePaymentRow, ChequeRepository
from app.repositories.payment_repository import PaymentRepository
from app.repositories.reversal_repository import PaymentReversalRepository
from app.services.academic_helpers import parse_iso_date
from app.utils.timezone import school_today_date
from app.services.billing_math import ZERO, money_str, to_money
from app.services.id_generator import IDGenerator
from app.services.payment_reversal_service import (
    PaymentReversalService,
    _compute_invoice_status_after_reversal,
)
from app.services.payment_service import (
    _CARD_PAN_LIKE_RE,
    _MANUAL_VERIFICATION_DECLARATION,
    _SAFE_REF_RE,
    _build_session_attribution,
    _build_student_summary,
    _clean_optional_filter_str,
    _clean_optional_text,
    _parse_strict_non_negative_money,
    _parse_strict_positive_money,
    _validate_request_keys,
)
from app.services.school_branding_service import SchoolBrandingService
from app.utils.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.utils.validators import parse_positive_int, parse_uuid, require_non_empty_str

ALLOWED_CHEQUE_INTAKE_FIELDS = frozenset(
    {
        "student_id",
        "amount",
        "total_amount",
        "allocations",
        "advance_amount",
        "cheque_number",
        "instrument_ref",
        "cheque_date",
        "instrument_date",
        "bank_name",
        "deposit_date",
        "payer_name",
        "remarks",
        "idempotency_key",
    }
)
ALLOWED_CHEQUE_ALLOCATION_FIELDS = frozenset({"invoice_id", "amount"})
ALLOWED_CHEQUE_CLEAR_FIELDS = frozenset(
    {"cleared_date", "deposit_date", "confirmed_cleared", "confirmed", "idempotency_key", "remarks"}
)
ALLOWED_CHEQUE_BOUNCE_FIELDS = frozenset(
    {"reason", "bounced_date", "confirmed_bounced", "confirmed", "idempotency_key"}
)
VALID_CHEQUE_FILTER_STATUSES = frozenset({"PENDING", "COMPLETED", "BOUNCED", "REVERSED", "PARTIALLY_REFUNDED", "REFUNDED", "FAILED"})


def _iso_dt(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt is not None else None


def _iso_d(d: date | None) -> str | None:
    return d.isoformat() if d is not None else None


def _validate_idempotency_key(raw: Any) -> str:
    key = require_non_empty_str(raw, "idempotency_key", 120)
    if not _SAFE_REF_RE.fullmatch(key):
        raise ValidationError(
            "Field 'idempotency_key' contains unsupported characters.",
            error_code="INVALID_IDEMPOTENCY_KEY",
        )
    return key


def _validate_flag(payload: dict[str, Any], keys: tuple[str, ...], message: str) -> None:
    flags = [payload.get(k) for k in keys if k in payload and payload.get(k) is not None]
    if not flags or any(v is not True for v in flags):
        raise ValidationError(message, error_code="CONFIRMATION_REQUIRED")


class ChequeService:
    """Practical Phase 1 manual cheque intake, clearance, bounce, and history service."""

    def __init__(
        self,
        *,
        db: DatabaseManager,
        id_generator: IDGenerator,
        branding_service: SchoolBrandingService,
        cheque_repo: ChequeRepository | None = None,
        payment_repo: PaymentRepository | None = None,
        reversal_repo: PaymentReversalRepository | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._id_gen = id_generator
        self._branding_svc = branding_service
        self._repo = cheque_repo or ChequeRepository()
        self._payment_repo = payment_repo or PaymentRepository()
        self._rev_repo = reversal_repo or PaymentReversalRepository()
        self._audit_repo = audit_repo or AuditRepository()

    @staticmethod
    def _ensure_allowed_role(actor_role: str) -> str:
        role = (actor_role or "").strip().upper()
        if role not in {"TEACHER_ADMIN", "CASHIER"}:
            raise ForbiddenError("Only TEACHER_ADMIN or CASHIER may access cheques.", error_code="FORBIDDEN_ROLE")
        return role

    @staticmethod
    def _ensure_admin_role(actor_role: str) -> str:
        role = (actor_role or "").strip().upper()
        if role != "TEACHER_ADMIN":
            raise ForbiddenError("Only TEACHER_ADMIN may clear or bounce cheques.", error_code="CHEQUE_MANAGE_ADMIN_ONLY")
        return role

    def _require_active_actor(self, cur, school_id: str, actor_id: str, actor_role: str) -> tuple[str, str]:
        info = self._payment_repo.get_actor_display_info(cur, school_id, actor_id, actor_role)
        if not info:
            raise ForbiddenError("Authenticated actor is inactive or unauthorized.", error_code="INACTIVE_OR_UNKNOWN_ACTOR")
        return info

    @staticmethod
    def _serialize_cheque(row: ChequePaymentRow) -> dict[str, Any]:
        return {
            "id": row.id,
            "payment_id": row.id,
            "payment_no": row.payment_no,
            "school_id": row.school_id,
            "payment_mode": "CHEQUE",
            "status": row.status,
            "cheque_number": row.instrument_ref,
            "instrument_ref": row.instrument_ref,
            "cheque_date": _iso_d(row.instrument_date),
            "instrument_date": _iso_d(row.instrument_date),
            "bank_name": row.bank_name,
            "deposit_date": _iso_d(row.deposit_date),
            "cleared_date": _iso_d(row.cleared_date),
            "cleared_at": _iso_dt(row.cleared_at),
            "cleared_by": row.cleared_by,
            "bounced_date": _iso_d(row.bounced_date),
            "bounced_at": _iso_dt(row.bounced_at),
            "bounced_by": row.bounced_by,
            "bounce_reason": row.bounce_reason,
            "is_post_clearance_bounce": bool(row.status == "BOUNCED" and row.cleared_at is not None),
            "student_id": row.primary_student_id,
            "student_code": row.student_code,
            "student_admission_no": row.student_admission_no,
            "student_name": row.student_name,
            "payer_name": row.payer_name,
            "total_amount": money_str(row.total_amount),
            "allocated_amount": money_str(row.allocated_amount),
            "advance_amount": money_str(row.advance_amount),
            "refunded_amount": money_str(row.refunded_amount),
            "pending_allocation_plan": row.pending_allocation_plan,
            "receipt_issued": bool(row.receipt_id is not None),
            "receipt": (
                {"receipt_id": row.receipt_id, "receipt_no": row.receipt_no, "status": row.receipt_status}
                if row.receipt_id
                else None
            ),
            "collected_by": {
                "actor_id": row.collected_by,
                "actor_role": row.collected_by_role,
                "actor_name": row.collector_name,
                "actor_code": row.collector_code,
            },
            "recorded_at": _iso_dt(row.paid_at),
            "remarks": row.remarks,
        }

    def collect_cheque(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        payload: dict[str, Any],
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Record a manual PENDING cheque intake with zero financial settlement or receipt."""
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = self._ensure_allowed_role(actor_role)

        _validate_request_keys(payload, ALLOWED_CHEQUE_INTAKE_FIELDS, "cheque collection payload")
        norm_student = parse_uuid(payload.get("student_id"), "student_id")
        idempotency_key = _validate_idempotency_key(payload.get("idempotency_key"))

        raw_total = payload.get("amount") if payload.get("amount") is not None else payload.get("total_amount")
        total_amount = _parse_strict_positive_money(raw_total, "amount")

        raw_chq_no = payload.get("cheque_number") if payload.get("cheque_number") is not None else payload.get("instrument_ref")
        cheque_number = require_non_empty_str(raw_chq_no, "cheque_number", 100)
        if len(cheque_number) < 4 or not _SAFE_REF_RE.fullmatch(cheque_number):
            raise ValidationError("Field 'cheque_number' must be 4-100 safe alphanumeric/reference characters.", error_code="INVALID_CHEQUE_NUMBER")

        bank_name = require_non_empty_str(payload.get("bank_name"), "bank_name", 100)
        if _CARD_PAN_LIKE_RE.fullmatch(cheque_number) or _CARD_PAN_LIKE_RE.fullmatch(bank_name):
            raise ValidationError("Sensitive card data rejected.", error_code="SENSITIVE_PAYMENT_DATA_REJECTED")

        raw_chq_date = payload.get("cheque_date") if payload.get("cheque_date") is not None else payload.get("instrument_date")
        if raw_chq_date is None:
            raise ValidationError("Field 'cheque_date' is required.", error_code="MISSING_CHEQUE_DATE")
        today_local = school_today_date()
        cheque_date = parse_iso_date(raw_chq_date, "cheque_date")
        if cheque_date.year < 2000 or cheque_date > (today_local + timedelta(days=180)):
            raise ValidationError("Field 'cheque_date' is outside valid operational date bounds.", error_code="INVALID_CHEQUE_DATE")

        deposit_date: date | None = None
        if payload.get("deposit_date") is not None:
            deposit_date = parse_iso_date(payload.get("deposit_date"), "deposit_date")
            if deposit_date < cheque_date or deposit_date > (today_local + timedelta(days=30)):
                raise ValidationError("Field 'deposit_date' must be on/after cheque_date.", error_code="INVALID_DEPOSIT_DATE")

        raw_allocs = payload.get("allocations")
        if raw_allocs is None:
            raw_allocs = []
        if not isinstance(raw_allocs, list):
            raise ValidationError("Field 'allocations' must be a list.", error_code="INVALID_ALLOCATIONS")

        parsed_allocs: list[tuple[str, Decimal]] = []
        seen_invs: set[str] = set()
        allocated_amount = ZERO
        for item in raw_allocs:
            _validate_request_keys(item, ALLOWED_CHEQUE_ALLOCATION_FIELDS, "cheque allocation item")
            iid = parse_uuid(item.get("invoice_id"), "invoice_id")
            if iid in seen_invs:
                raise ValidationError(f"Duplicate invoice_id '{iid}' in cheque allocations.", error_code="DUPLICATE_INVOICE_ALLOCATION")
            seen_invs.add(iid)
            amt = _parse_strict_positive_money(item.get("amount"), "amount")
            parsed_allocs.append((iid, amt))
            allocated_amount = to_money(allocated_amount + amt)

        advance_amount = (
            _parse_strict_non_negative_money(payload.get("advance_amount"), "advance_amount")
            if payload.get("advance_amount") is not None
            else ZERO
        )
        if not parsed_allocs and advance_amount == ZERO:
            raise ValidationError(
                "At least one invoice allocation or positive advance_amount is required.",
                error_code="EMPTY_CHEQUE_ALLOCATION",
            )
        if to_money(allocated_amount + advance_amount) != total_amount:
            raise ValidationError(
                f"Cheque amount {money_str(total_amount)} must equal allocations ({money_str(allocated_amount)}) + advance ({money_str(advance_amount)}).",
                error_code="CHEQUE_AMOUNT_MISMATCH",
            )

        payer_name = _clean_optional_text(payload.get("payer_name"), "payer_name", max_length=150)
        remarks = _clean_optional_text(payload.get("remarks"), "remarks", max_length=500)

        idem_digest = hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()
        db_idem_key = f"__CHEQUE_INTAKE__:{idem_digest}"
        request_hash = hashlib.sha256(
            json.dumps(
                {
                    "op": "CHEQUE_INTAKE",
                    "school_id": norm_school,
                    "student_id": norm_student,
                    "amount": money_str(total_amount),
                    "allocations": [{"invoice_id": i, "amount": money_str(a)} for i, a in sorted(parsed_allocs)],
                    "advance_amount": money_str(advance_amount),
                    "cheque_number": cheque_number,
                    "cheque_date": cheque_date.isoformat(),
                    "bank_name": bank_name,
                    "deposit_date": deposit_date.isoformat() if deposit_date else None,
                    "payer_name": payer_name,
                    "remarks": remarks,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    actor_name, db_code = self._require_active_actor(cur, norm_school, norm_actor, norm_role)
                    eff_code = db_code or actor_code
                    server_now = self._rev_repo.get_server_timestamp(cur)

                    idem_row_id = self._payment_repo.reserve_idempotency_key(
                        cur,
                        school_id=norm_school,
                        idempotency_key=db_idem_key,
                        request_hash=request_hash,
                        expires_at=server_now + timedelta(days=3650),
                    )
                    if idem_row_id is None:
                        existing = self._payment_repo.get_idempotency_key(cur, norm_school, db_idem_key, for_update=True)
                        if existing is None:
                            raise ConflictError("Idempotency state conflict; retry.", error_code="IDEMPOTENCY_KEY_CONFLICT")
                        if existing.response_body is not None:
                            coll = (existing.response_body.get("cheque") or {}).get("collected_by") or {}
                            if (coll.get("actor_id"), coll.get("actor_role")) != (norm_actor, norm_role):
                                raise ForbiddenError("Idempotency key belongs to another collector.", error_code="IDEMPOTENCY_ACTOR_MISMATCH")
                        if existing.request_hash != request_hash:
                            raise ConflictError("idempotency_key already used with a different cheque payload.", error_code="IDEMPOTENCY_KEY_CONFLICT")
                        if existing.response_status in (200, 201) and existing.response_body is not None:
                            replay = copy.deepcopy(existing.response_body)
                            replay["idempotent_replay"] = True
                            return replay, False
                        raise ConflictError("Existing idempotency key cannot be replayed.", error_code="IDEMPOTENCY_KEY_CONFLICT")

                    self._payment_repo.lock_students_for_update(cur, norm_school, [norm_student])
                    student = self._payment_repo.get_student_identity(cur, norm_school, norm_student)
                    if not student:
                        raise NotFoundError("Student was not found for this school.", error_code="STUDENT_NOT_FOUND")
                    if student.status != "ACTIVE":
                        raise ValidationError(f"Cheque payment requires an ACTIVE student (current '{student.status}').", error_code="STUDENT_INACTIVE")

                    ordered_inv_ids = sorted(seen_invs)
                    inv_rows = (
                        self._payment_repo.get_invoices_by_ids(cur, norm_school, ordered_inv_ids, for_update=True)
                        if ordered_inv_ids
                        else []
                    )
                    inv_by_id = {inv.id: inv for inv in inv_rows}
                    if len(inv_by_id) != len(ordered_inv_ids):
                        raise NotFoundError("One or more target invoices were not found.", error_code="INVOICE_NOT_FOUND")

                    plan_allocs: list[dict[str, Any]] = []
                    ay_ids: set[str] = set()
                    for iid, amt in parsed_allocs:
                        inv = inv_by_id[iid]
                        if inv.student_id != norm_student:
                            raise ValidationError(f"Invoice '{inv.invoice_no}' does not belong to student.", error_code="INVOICE_STUDENT_MISMATCH")
                        if inv.status in ("DRAFT", "VOID", "PAID"):
                            raise ConflictError(f"Invoice '{inv.invoice_no}' is in non-collectible status '{inv.status}'.", error_code="INVOICE_NOT_COLLECTIBLE")
                        rem = max(ZERO, to_money(inv.total_amount - inv.paid_amount - inv.adjusted_amount))
                        if amt > rem:
                            raise ConflictError(
                                f"Planned allocation {money_str(amt)} exceeds invoice '{inv.invoice_no}' remaining balance {money_str(rem)}.",
                                error_code="ALLOCATION_EXCEEDS_OUTSTANDING",
                            )
                        ay_ids.add(inv.academic_year_id)
                        plan_allocs.append(
                            {"invoice_id": inv.id, "invoice_no": inv.invoice_no, "student_id": norm_student, "amount": money_str(amt)}
                        )

                    pay_ay_id = next(iter(ay_ids)) if len(ay_ids) == 1 and advance_amount == ZERO else None
                    pay_id_res = self._id_gen.next_id(cur, norm_school, "PAYMENT", require_active_school=True)
                    eff_payer = (payer_name or student.full_name)[:150]
                    plan = {
                        "student_id": norm_student,
                        "payer_name": eff_payer,
                        "allocations": plan_allocs,
                        "advance_amount": money_str(advance_amount),
                    }
                    payment_id, _ = self._repo.create_pending_cheque_payment(
                        cur,
                        school_id=norm_school,
                        payment_no=pay_id_res.business_id,
                        student_id=norm_student,
                        advance_student_id=norm_student if advance_amount > ZERO else None,
                        academic_year_id=pay_ay_id,
                        total_amount=total_amount,
                        allocated_amount=allocated_amount,
                        advance_amount=advance_amount,
                        cheque_number=cheque_number,
                        cheque_date=cheque_date,
                        bank_name=bank_name,
                        deposit_date=deposit_date,
                        pending_allocation_plan=plan,
                        idempotency_key=idempotency_key,
                        collected_by=norm_actor,
                        collected_by_role=norm_role,
                        remarks=remarks,
                    )

                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=eff_code,
                        actor_role=norm_role,
                        action="CHEQUE_RECORDED",
                        category="PAYMENTS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="PAYMENT",
                        entity_id=payment_id,
                        entity_code=pay_id_res.business_id,
                        details={
                            "payment_no": pay_id_res.business_id,
                            "student_id": norm_student,
                            "cheque_number": cheque_number,
                            "bank_name": bank_name,
                            "cheque_date": cheque_date.isoformat(),
                            "deposit_date": deposit_date.isoformat() if deposit_date else None,
                            "total_amount": money_str(total_amount),
                            "status": "PENDING",
                            "actor_name": actor_name,
                        },
                        ip_address=ip_address,
                        request_id=request_id,
                    )

                    created_row = self._repo.get_cheque_payment(cur, norm_school, payment_id, for_update=False)
                    if not created_row:
                        raise RuntimeError("Newly created pending cheque payment could not be loaded.")
                    response_payload: dict[str, Any] = {
                        "acknowledgment_type": "PENDING_CHEQUE_INTAKE",
                        "receipt_issued": False,
                        "cheque": self._serialize_cheque(created_row),
                        "notice": "Pending cheque recorded manually. Invoices, advance credits, and confirmed receipt remain unsettled until cleared.",
                        "idempotent_replay": False,
                    }
                    self._payment_repo.complete_idempotency_key(
                        cur,
                        school_id=norm_school,
                        idempotency_row_id=idem_row_id,
                        payment_id=payment_id,
                        response_status=201,
                        response_body=response_payload,
                    )
                    return response_payload, True
        except (ValidationError, ForbiddenError, NotFoundError, ConflictError):
            raise
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

    def clear_cheque(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        payment_id: str,
        payload: dict[str, Any],
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Manually confirm cheque clearance (PENDING -> COMPLETED), settle invoices/advance & issue receipt."""
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = self._ensure_admin_role(actor_role)
        norm_payment = parse_uuid(payment_id, "payment_id")

        _validate_request_keys(payload, ALLOWED_CHEQUE_CLEAR_FIELDS, "cheque clearance payload")
        _validate_flag(payload, ("confirmed_cleared", "confirmed"), "Explicit manual cheque clearance confirmation (confirmed_cleared: true) is required.")
        idempotency_key = _validate_idempotency_key(payload.get("idempotency_key"))

        req_cleared_date = parse_iso_date(payload.get("cleared_date"), "cleared_date") if payload.get("cleared_date") is not None else None
        req_deposit_date = parse_iso_date(payload.get("deposit_date"), "deposit_date") if payload.get("deposit_date") is not None else None
        clean_remarks = _clean_optional_text(payload.get("remarks"), "remarks", max_length=500)

        idem_digest = hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()
        db_idem_key = f"__CHEQUE_CLEAR__:{idem_digest}"
        request_hash = hashlib.sha256(
            json.dumps(
                {
                    "op": "CHEQUE_CLEAR",
                    "school_id": norm_school,
                    "payment_id": norm_payment,
                    "cleared_date": req_cleared_date.isoformat() if req_cleared_date else None,
                    "deposit_date": req_deposit_date.isoformat() if req_deposit_date else None,
                    "confirmed_cleared": True,
                    "remarks": clean_remarks,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    actor_name, db_code = self._require_active_actor(cur, norm_school, norm_actor, norm_role)
                    eff_code = db_code or actor_code
                    server_now = self._rev_repo.get_server_timestamp(cur)

                    idem_row_id = self._payment_repo.reserve_idempotency_key(
                        cur,
                        school_id=norm_school,
                        idempotency_key=db_idem_key,
                        request_hash=request_hash,
                        expires_at=server_now + timedelta(days=3650),
                    )
                    if idem_row_id is None:
                        existing = self._payment_repo.get_idempotency_key(cur, norm_school, db_idem_key, for_update=True)
                        if existing is None:
                            raise ConflictError("Idempotency conflict; retry.", error_code="IDEMPOTENCY_KEY_CONFLICT")
                        if existing.response_body is not None:
                            clr_by = (existing.response_body.get("cheque") or {}).get("cleared_by")
                            if clr_by and clr_by != norm_actor:
                                raise ForbiddenError("Clearance idempotency key belongs to another administrator.", error_code="IDEMPOTENCY_ACTOR_MISMATCH")
                        if existing.request_hash != request_hash:
                            raise ConflictError("idempotency_key already used with a different clearance payload.", error_code="IDEMPOTENCY_KEY_CONFLICT")
                        if existing.response_status == 200 and existing.response_body is not None:
                            replay = copy.deepcopy(existing.response_body)
                            replay["idempotent_replay"] = True
                            return replay
                        raise ConflictError("Existing clearance idempotency key cannot be replayed.", error_code="IDEMPOTENCY_KEY_CONFLICT")

                    preview = self._repo.get_cheque_payment(cur, norm_school, norm_payment, for_update=False)
                    if not preview:
                        raise NotFoundError("Cheque payment was not found for this school.", error_code="CHEQUE_NOT_FOUND")
                    plan = preview.pending_allocation_plan or {}
                    norm_student = parse_uuid(plan.get("student_id") or preview.primary_student_id, "student_id")

                    # Canonical deterministic lock order matching Step 9C/9D/9F.4:
                    # students FOR UPDATE -> payments FOR UPDATE -> fee_invoices FOR UPDATE asc -> IDGenerator RECEIPT
                    self._payment_repo.lock_students_for_update(cur, norm_school, [norm_student])
                    cheque = self._repo.get_cheque_payment(cur, norm_school, norm_payment, for_update=True)
                    if not cheque:
                        raise NotFoundError("Cheque payment was not found for this school.", error_code="CHEQUE_NOT_FOUND")
                    if cheque.status != "PENDING":
                        raise ConflictError(
                            f"Only PENDING cheques can be cleared; current status is '{cheque.status}'.",
                            error_code="INVALID_CHEQUE_STATUS",
                        )

                    plan = cheque.pending_allocation_plan or {}
                    raw_plan_allocs = plan.get("allocations") if isinstance(plan.get("allocations"), list) else []
                    planned_allocs: list[tuple[str, Decimal]] = []
                    seen_invs: set[str] = set()
                    alloc_sum = ZERO
                    for item in raw_plan_allocs:
                        iid = parse_uuid(item.get("invoice_id"), "invoice_id")
                        amt = _parse_strict_positive_money(item.get("amount"), "amount")
                        if iid in seen_invs:
                            raise ConflictError("Corrupt duplicate invoice in pending allocation plan.", error_code="CHEQUE_CLEARANCE_ALLOCATION_CONFLICT")
                        seen_invs.add(iid)
                        planned_allocs.append((iid, amt))
                        alloc_sum = to_money(alloc_sum + amt)

                    planned_adv = to_money(Decimal(str(plan.get("advance_amount", money_str(cheque.advance_amount)))))
                    if alloc_sum != cheque.allocated_amount or planned_adv != cheque.advance_amount or to_money(alloc_sum + planned_adv) != cheque.total_amount:
                        raise ConflictError("Pending allocation plan does not reconcile with cheque amount split.", error_code="CHEQUE_CLEARANCE_ALLOCATION_CONFLICT")

                    ordered_inv_ids = sorted(seen_invs)
                    inv_rows = (
                        self._payment_repo.get_invoices_by_ids(cur, norm_school, ordered_inv_ids, for_update=True)
                        if ordered_inv_ids
                        else []
                    )
                    inv_by_id = {inv.id: inv for inv in inv_rows}
                    if len(inv_by_id) != len(ordered_inv_ids):
                        raise ConflictError("One or more planned invoices no longer exist.", error_code="CHEQUE_CLEARANCE_ALLOCATION_CONFLICT")

                    for iid, amt in planned_allocs:
                        inv = inv_by_id[iid]
                        if inv.student_id != norm_student or inv.status in ("DRAFT", "VOID", "PAID"):
                            raise ConflictError(
                                f"Invoice '{inv.invoice_no}' is in non-collectible status '{inv.status}'; cheque cannot clear against original plan.",
                                error_code="CHEQUE_CLEARANCE_ALLOCATION_CONFLICT",
                            )
                        rem_before = max(ZERO, to_money(inv.total_amount - inv.paid_amount - inv.adjusted_amount))
                        if amt > rem_before:
                            raise ConflictError(
                                f"Invoice '{inv.invoice_no}' remaining balance {money_str(rem_before)} is now below planned cheque allocation {money_str(amt)}.",
                                error_code="CHEQUE_CLEARANCE_ALLOCATION_CONFLICT",
                            )

                    eff_cleared_date = req_cleared_date or server_now.date()
                    if cheque.instrument_date and eff_cleared_date < cheque.instrument_date:
                        raise ValidationError("cleared_date cannot precede cheque_date.", error_code="INVALID_CLEARED_DATE")
                    if req_deposit_date and cheque.instrument_date and req_deposit_date < cheque.instrument_date:
                        raise ValidationError("deposit_date cannot precede cheque_date.", error_code="INVALID_DEPOSIT_DATE")

                    # Transition PENDING -> COMPLETED before child inserts so erp_guard_cheque_state passes!
                    marked = self._repo.mark_cheque_cleared(
                        cur,
                        school_id=norm_school,
                        payment_id=cheque.id,
                        cleared_date=eff_cleared_date,
                        cleared_at=server_now,
                        cleared_by=norm_actor,
                        clearance_idempotency_key=idempotency_key,
                        deposit_date=req_deposit_date,
                    )
                    if not marked:
                        raise ConflictError("Cheque status changed concurrently.", error_code="INVALID_CHEQUE_STATUS")

                    if planned_allocs:
                        self._payment_repo.insert_payment_allocations(
                            cur,
                            school_id=norm_school,
                            payment_id=cheque.id,
                            student_id=norm_student,
                            allocations=planned_allocs,
                        )

                    student = self._payment_repo.get_student_identity(cur, norm_school, norm_student)
                    current_session = self._payment_repo.get_current_academic_session(cur, norm_school)
                    enrollment = self._payment_repo.get_current_student_enrollment(cur, norm_school, norm_student)
                    current_year_id = current_session.id if current_session else None

                    running_bal = self._payment_repo.get_latest_student_ledger_balance(cur, norm_school, norm_student)
                    confirmed_allocs: list[dict[str, Any]] = []
                    distinct_sessions: dict[str, dict[str, str]] = {}

                    for idx, (iid, alloc_amt) in enumerate(planned_allocs):
                        inv = inv_by_id[iid]
                        rem_before = max(ZERO, to_money(inv.total_amount - inv.paid_amount - inv.adjusted_amount))
                        new_paid = to_money(inv.paid_amount + alloc_amt)
                        new_rem = max(ZERO, to_money(inv.total_amount - new_paid - inv.adjusted_amount))
                        new_status = "PAID" if new_rem == ZERO else "PARTIAL"
                        is_prev = bool(current_year_id is not None and inv.academic_year_id != current_year_id)
                        distinct_sessions[inv.academic_year_id] = {
                            "id": inv.academic_year_id,
                            "year_code": inv.academic_year_code,
                            "name": inv.academic_year_name,
                        }

                        running_bal = to_money(running_bal - alloc_amt)
                        self._payment_repo.append_payment_ledger_entry(
                            cur,
                            school_id=norm_school,
                            student_id=norm_student,
                            academic_year_id=inv.academic_year_id,
                            amount=alloc_amt,
                            balance_after=running_bal,
                            payment_id=cheque.id,
                            payment_no=cheque.payment_no,
                            description=f"Cleared cheque {cheque.payment_no} applied to invoice {inv.invoice_no}",
                            posted_by=norm_actor,
                            posted_at=server_now + timedelta(microseconds=idx),
                        )
                        self._payment_repo.update_invoice_payment_balance(
                            cur,
                            school_id=norm_school,
                            invoice_id=inv.id,
                            new_paid_amount=new_paid,
                            new_status=new_status,
                        )
                        confirmed_allocs.append(
                            {
                                "invoice_id": inv.id,
                                "invoice_no": inv.invoice_no,
                                "student_id": norm_student,
                                "student_code": student.student_code if student else cheque.student_code,
                                "student_name": student.full_name if student else cheque.student_name,
                                "academic_year_id": inv.academic_year_id,
                                "academic_year_code": inv.academic_year_code,
                                "academic_year_name": inv.academic_year_name,
                                "is_previous_session": is_prev,
                                "invoice_total_amount": money_str(inv.total_amount),
                                "paid_before": money_str(inv.paid_amount),
                                "allocated_amount": money_str(alloc_amt),
                                "paid_after": money_str(new_paid),
                                "remaining_after": money_str(new_rem),
                                "status_before": inv.status,
                                "status_after": new_status,
                            }
                        )

                    advance_credit_block: dict[str, Any] | None = None
                    if planned_adv > ZERO:
                        credit_year_id = (
                            (enrollment.academic_year_id if enrollment else None)
                            or cheque.academic_year_id
                            or (inv_rows[0].academic_year_id if inv_rows else None)
                            or current_year_id
                            or self._payment_repo.get_fallback_school_academic_year_id(cur, norm_school)
                        )
                        if not credit_year_id:
                            raise ConflictError("No academic year configured for advance ledger posting.", error_code="ACADEMIC_YEAR_REQUIRED")
                        credit_id, credit_created_at = self._payment_repo.create_advance_credit_record(
                            cur,
                            school_id=norm_school,
                            student_id=norm_student,
                            source_payment_id=cheque.id,
                            academic_year_id=credit_year_id,
                            original_amount=planned_adv,
                            created_by=norm_actor,
                        )
                        running_bal = to_money(running_bal - planned_adv)
                        self._payment_repo.append_advance_credit_ledger_entry(
                            cur,
                            school_id=norm_school,
                            student_id=norm_student,
                            academic_year_id=credit_year_id,
                            amount=planned_adv,
                            balance_after=running_bal,
                            credit_id=credit_id,
                            payment_no=cheque.payment_no,
                            description=f"Advance credit from cleared cheque {cheque.payment_no}",
                            posted_by=norm_actor,
                            posted_at=server_now + timedelta(microseconds=len(planned_allocs)),
                        )
                        advance_credit_block = {
                            "credit_id": credit_id,
                            "student_id": norm_student,
                            "source_payment_id": cheque.id,
                            "payment_no": cheque.payment_no,
                            "original_amount": money_str(planned_adv),
                            "status": "AVAILABLE",
                            "created_at": credit_created_at.astimezone(timezone.utc).isoformat(),
                        }

                    rcp_id_res = self._id_gen.next_id(cur, norm_school, "RECEIPT", require_active_school=True)
                    branding_snapshot = self._branding_svc.build_invoice_snapshot_in_cursor(cur, norm_school)
                    eff_payer = (plan.get("payer_name") or (student.full_name if student else cheque.payer_name) or "Payer")[:150]
                    session_attr = _build_session_attribution(distinct_sessions, current_year_id=current_year_id)
                    confirmed_at_iso = server_now.astimezone(timezone.utc).isoformat()
                    payment_snapshot = {
                        "school": {
                            "school_id": branding_snapshot["school_id"],
                            "school_code": branding_snapshot["school_code"],
                            "school_name": branding_snapshot["school_name"],
                            "branding_version": branding_snapshot["branding"]["branding_version"],
                        },
                        "student": _build_student_summary(student, current_session, enrollment) if student else None,
                        "payer_name": eff_payer,
                        "payment_id": cheque.id,
                        "payment_no": cheque.payment_no,
                        "receipt_no": rcp_id_res.business_id,
                        "is_advance_only": bool(alloc_sum == ZERO and planned_adv > ZERO),
                        "academic_session_attribution": session_attr,
                        "received_amount": money_str(cheque.total_amount),
                        "allocated_amount": money_str(alloc_sum),
                        "advance_amount": money_str(planned_adv),
                        "advance_credit": advance_credit_block,
                        "payment_mode": "CHEQUE",
                        "reference_summary": {
                            "payer_name": eff_payer,
                            "instrument_ref": cheque.instrument_ref,
                            "instrument_date": _iso_d(cheque.instrument_date),
                            "bank_name": cheque.bank_name,
                            "deposit_date": _iso_d(cheque.deposit_date),
                            "cleared_date": eff_cleared_date.isoformat(),
                            "remarks": clean_remarks or cheque.remarks,
                        },
                        "collected_by": {
                            "actor_id": cheque.collected_by,
                            "actor_code": cheque.collector_code,
                            "actor_name": cheque.collector_name,
                            "actor_role": cheque.collected_by_role,
                        },
                        "confirmed_at": confirmed_at_iso,
                        "manual_verification_declaration": _MANUAL_VERIFICATION_DECLARATION,
                        "allocations": confirmed_allocs,
                    }
                    receipt_id = self._payment_repo.create_receipt_record(
                        cur,
                        school_id=norm_school,
                        receipt_no=rcp_id_res.business_id,
                        payment_id=cheque.id,
                        payer_name=eff_payer,
                        total_amount=cheque.total_amount,
                        allocation_snapshot=confirmed_allocs,
                        branding_snapshot=branding_snapshot,
                        payment_snapshot=payment_snapshot,
                        issued_by=norm_actor,
                        issued_at=server_now,
                    )

                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=eff_code,
                        actor_role=norm_role,
                        action="CHEQUE_CLEARED",
                        category="PAYMENTS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="PAYMENT",
                        entity_id=cheque.id,
                        entity_code=cheque.payment_no,
                        details={
                            "payment_no": cheque.payment_no,
                            "receipt_id": receipt_id,
                            "receipt_no": rcp_id_res.business_id,
                            "cleared_date": eff_cleared_date.isoformat(),
                            "total_amount": money_str(cheque.total_amount),
                            "actor_name": actor_name,
                        },
                        ip_address=ip_address,
                        request_id=request_id,
                    )

                    reloaded = self._repo.get_cheque_payment(cur, norm_school, cheque.id, for_update=False)
                    if not reloaded:
                        raise RuntimeError("Cleared cheque payment could not be reloaded.")
                    response_payload = {
                        "cheque": self._serialize_cheque(reloaded),
                        "receipt_issued": True,
                        "receipt": {
                            "receipt_id": receipt_id,
                            "receipt_no": rcp_id_res.business_id,
                            "status": "ACTIVE",
                        },
                        "allocations": confirmed_allocs,
                        "advance_credit": advance_credit_block,
                        "idempotent_replay": False,
                    }
                    self._payment_repo.complete_idempotency_key(
                        cur,
                        school_id=norm_school,
                        idempotency_row_id=idem_row_id,
                        payment_id=cheque.id,
                        response_status=200,
                        response_body=response_payload,
                    )
                    return response_payload
        except (ValidationError, ForbiddenError, NotFoundError, ConflictError):
            raise
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

    def bounce_cheque(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        payment_id: str,
        payload: dict[str, Any],
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Record cheque bounce: pre-clearance (PENDING -> BOUNCED) or post-clearance (COMPLETED -> BOUNCED with reversal)."""
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = self._ensure_admin_role(actor_role)
        norm_payment = parse_uuid(payment_id, "payment_id")

        _validate_request_keys(payload, ALLOWED_CHEQUE_BOUNCE_FIELDS, "cheque bounce payload")
        _validate_flag(payload, ("confirmed_bounced", "confirmed"), "Explicit manual cheque bounce confirmation (confirmed_bounced: true) is required.")
        reason = require_non_empty_str(payload.get("reason"), "reason", 500)
        if len(reason) < 3:
            raise ValidationError("Field 'reason' must be at least 3 characters.", error_code="INVALID_BOUNCE_REASON")
        if _CARD_PAN_LIKE_RE.fullmatch(reason):
            raise ValidationError("Sensitive card data rejected.", error_code="SENSITIVE_PAYMENT_DATA_REJECTED")
        idempotency_key = _validate_idempotency_key(payload.get("idempotency_key"))
        req_bounced_date = parse_iso_date(payload.get("bounced_date"), "bounced_date") if payload.get("bounced_date") is not None else None

        idem_digest = hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()
        db_idem_key = f"__CHEQUE_BOUNCE__:{idem_digest}"
        request_hash = hashlib.sha256(
            json.dumps(
                {
                    "op": "CHEQUE_BOUNCE",
                    "school_id": norm_school,
                    "payment_id": norm_payment,
                    "reason": reason,
                    "bounced_date": req_bounced_date.isoformat() if req_bounced_date else None,
                    "confirmed_bounced": True,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    actor_name, db_code = self._require_active_actor(cur, norm_school, norm_actor, norm_role)
                    eff_code = db_code or actor_code
                    server_now = self._rev_repo.get_server_timestamp(cur)

                    idem_row_id = self._payment_repo.reserve_idempotency_key(
                        cur,
                        school_id=norm_school,
                        idempotency_key=db_idem_key,
                        request_hash=request_hash,
                        expires_at=server_now + timedelta(days=3650),
                    )
                    if idem_row_id is None:
                        existing = self._payment_repo.get_idempotency_key(cur, norm_school, db_idem_key, for_update=True)
                        if existing is None:
                            raise ConflictError("Idempotency conflict; retry.", error_code="IDEMPOTENCY_KEY_CONFLICT")
                        if existing.response_body is not None:
                            b_by = (existing.response_body.get("cheque") or {}).get("bounced_by")
                            if b_by and b_by != norm_actor:
                                raise ForbiddenError("Bounce idempotency key belongs to another administrator.", error_code="IDEMPOTENCY_ACTOR_MISMATCH")
                        if existing.request_hash != request_hash:
                            raise ConflictError("idempotency_key already used with a different bounce payload.", error_code="IDEMPOTENCY_KEY_CONFLICT")
                        if existing.response_status == 200 and existing.response_body is not None:
                            replay = copy.deepcopy(existing.response_body)
                            replay["idempotent_replay"] = True
                            return replay
                        raise ConflictError("Existing bounce idempotency key cannot be replayed.", error_code="IDEMPOTENCY_KEY_CONFLICT")

                    preview = self._repo.get_cheque_payment(cur, norm_school, norm_payment, for_update=False)
                    if not preview:
                        raise NotFoundError("Cheque payment was not found for this school.", error_code="CHEQUE_NOT_FOUND")

                    alloc_preview = self._rev_repo.list_payment_allocations(cur, norm_school, norm_payment)
                    student_lock_ids = sorted(
                        {
                            sid
                            for sid in (
                                preview.primary_student_id,
                                preview.advance_student_id,
                                *(a.student_id for a in alloc_preview),
                            )
                            if sid
                        }
                    )
                    self._payment_repo.lock_students_for_update(cur, norm_school, student_lock_ids)
                    cheque = self._repo.get_cheque_payment(cur, norm_school, norm_payment, for_update=True)
                    if not cheque:
                        raise NotFoundError("Cheque payment was not found for this school.", error_code="CHEQUE_NOT_FOUND")

                    eff_bounced_date = req_bounced_date or server_now.date()
                    if cheque.instrument_date and eff_bounced_date < cheque.instrument_date:
                        raise ValidationError("bounced_date cannot precede cheque_date.", error_code="INVALID_BOUNCED_DATE")

                    if cheque.status == "PENDING":
                        marked = self._repo.mark_cheque_bounced(
                            cur,
                            school_id=norm_school,
                            payment_id=cheque.id,
                            expected_status="PENDING",
                            bounced_date=eff_bounced_date,
                            bounced_at=server_now,
                            bounced_by=norm_actor,
                            bounce_reason=reason,
                            bounce_idempotency_key=idempotency_key,
                        )
                        if not marked:
                            raise ConflictError("Cheque status changed concurrently.", error_code="INVALID_CHEQUE_STATUS")
                        self._audit_repo.insert_erp_audit(
                            cur,
                            school_id=norm_school,
                            actor_user_id=norm_actor,
                            actor_user_code=eff_code,
                            actor_role=norm_role,
                            action="CHEQUE_BOUNCED_PRE_CLEARANCE",
                            category="PAYMENTS",
                            result="SUCCESS",
                            severity="INFO",
                            entity_type="PAYMENT",
                            entity_id=cheque.id,
                            entity_code=cheque.payment_no,
                            details={
                                "payment_no": cheque.payment_no,
                                "bounced_date": eff_bounced_date.isoformat(),
                                "reason": reason,
                                "post_clearance": False,
                                "actor_name": actor_name,
                            },
                            ip_address=ip_address,
                            request_id=request_id,
                        )
                        reloaded = self._repo.get_cheque_payment(cur, norm_school, cheque.id, for_update=False)
                        response_payload = {
                            "cheque": self._serialize_cheque(reloaded),
                            "post_clearance_reversal_applied": False,
                            "restored_invoices": [],
                            "reversed_advance_credit": None,
                            "ledger_entries": [],
                            "receipt": None,
                            "idempotent_replay": False,
                        }
                        self._payment_repo.complete_idempotency_key(
                            cur,
                            school_id=norm_school,
                            idempotency_row_id=idem_row_id,
                            payment_id=cheque.id,
                            response_status=200,
                            response_body=response_payload,
                        )
                        return response_payload

                    if cheque.status != "COMPLETED":
                        raise ConflictError(
                            f"Cannot bounce cheque in status '{cheque.status}'.",
                            error_code="INVALID_CHEQUE_STATUS",
                        )

                    # Post-clearance bounce: reuse Step 9F.4 eligibility/reversal logic cleanly!
                    pay_row = self._rev_repo.get_payment_for_reversal(cur, norm_school, cheque.id, for_update=False)
                    if not pay_row:
                        raise NotFoundError("Cheque payment header was not found.", error_code="PAYMENT_NOT_FOUND")
                    allocations = self._rev_repo.list_payment_allocations(cur, norm_school, cheque.id)
                    credit = (
                        self._rev_repo.get_advance_credit_for_payment(cur, norm_school, cheque.id, for_update=True)
                        if pay_row.advance_amount > ZERO
                        else None
                    )
                    inv_ids = sorted({a.invoice_id for a in allocations})
                    invoices = self._rev_repo.get_invoices_by_ids(cur, norm_school, inv_ids, for_update=True)
                    invoices_by_id = {inv.id: inv for inv in invoices}
                    refund_deps = self._rev_repo.get_refund_dependencies(cur, norm_school, cheque.id)
                    receipt = self._rev_repo.get_receipt_for_payment(cur, norm_school, cheque.id, for_update=True)

                    is_elig, inelig_code, inelig_reason = PaymentReversalService._evaluate_eligibility(
                        payment=pay_row,
                        allocations=allocations,
                        invoices_by_id=invoices_by_id,
                        credit=credit,
                        refund_deps=refund_deps,
                        receipt=receipt,
                    )
                    if not is_elig:
                        raise ConflictError(
                            inelig_reason or "Cleared cheque cannot be bounced due to existing dependencies.",
                            error_code=inelig_code or "CHEQUE_BOUNCE_BLOCKED",
                        )

                    running_balances = {
                        sid: self._rev_repo.get_latest_student_ledger_balance(cur, norm_school, sid)
                        for sid in student_lock_ids
                    }
                    restored_invoices: list[dict[str, Any]] = []
                    ledger_entries: list[dict[str, Any]] = []
                    total_reversed = ZERO

                    for idx, alloc in enumerate(allocations):
                        inv = invoices_by_id[alloc.invoice_id]
                        new_paid = to_money(inv.paid_amount - alloc.allocated_amount)
                        new_rem, new_status = _compute_invoice_status_after_reversal(
                            total_amount=inv.total_amount,
                            new_paid_amount=new_paid,
                            adjusted_amount=inv.adjusted_amount,
                            due_date=inv.due_date,
                            as_of_date=server_now.date(),
                        )
                        self._rev_repo.update_invoice_reversal_balance(
                            cur,
                            school_id=norm_school,
                            invoice_id=inv.id,
                            new_paid_amount=new_paid,
                            new_status=new_status,
                        )
                        bal_before = running_balances.get(alloc.student_id, ZERO)
                        bal_after = to_money(bal_before + alloc.allocated_amount)
                        running_balances[alloc.student_id] = bal_after
                        total_reversed = to_money(total_reversed + alloc.allocated_amount)
                        self._rev_repo.append_reversal_ledger_entry(
                            cur,
                            school_id=norm_school,
                            student_id=alloc.student_id,
                            academic_year_id=inv.academic_year_id,
                            amount=alloc.allocated_amount,
                            balance_after=bal_after,
                            payment_id=pay_row.id,
                            payment_no=pay_row.payment_no,
                            description=f"Post-clearance cheque bounce {pay_row.payment_no}: restored invoice {inv.invoice_no} ({reason})",
                            posted_by=norm_actor,
                            posted_at=server_now + timedelta(microseconds=idx),
                        )
                        restored_invoices.append(
                            {
                                "invoice_id": inv.id,
                                "invoice_no": inv.invoice_no,
                                "student_id": alloc.student_id,
                                "reversed_allocated_amount": money_str(alloc.allocated_amount),
                                "paid_after": money_str(new_paid),
                                "remaining_after": money_str(new_rem),
                                "status_after": new_status,
                            }
                        )
                        ledger_entries.append(
                            {
                                "student_id": alloc.student_id,
                                "academic_year_id": inv.academic_year_id,
                                "entry_type": "REVERSAL",
                                "direction": "DEBIT",
                                "amount": money_str(alloc.allocated_amount),
                                "balance_after": money_str(bal_after),
                            }
                        )

                    reversed_adv_block: dict[str, Any] | None = None
                    if pay_row.advance_amount > ZERO and credit is not None:
                        adv_year_id = (
                            self._rev_repo.get_origin_credit_ledger_academic_year_id(cur, norm_school, credit.id)
                            or credit.academic_year_id
                            or pay_row.academic_year_id
                            or self._rev_repo.get_fallback_academic_year_id(cur, norm_school)
                        )
                        if not adv_year_id:
                            raise ConflictError("No academic_year_id for advance reversal ledger.", error_code="ACADEMIC_YEAR_REQUIRED_FOR_LEDGER")
                        self._rev_repo.reverse_advance_credit(
                            cur,
                            school_id=norm_school,
                            credit_id=credit.id,
                            reversed_amount=credit.original_amount,
                        )
                        adv_bal_before = running_balances.get(credit.student_id, ZERO)
                        adv_bal_after = to_money(adv_bal_before + credit.original_amount)
                        running_balances[credit.student_id] = adv_bal_after
                        total_reversed = to_money(total_reversed + credit.original_amount)
                        self._rev_repo.append_reversal_ledger_entry(
                            cur,
                            school_id=norm_school,
                            student_id=credit.student_id,
                            academic_year_id=adv_year_id,
                            amount=credit.original_amount,
                            balance_after=adv_bal_after,
                            payment_id=pay_row.id,
                            payment_no=pay_row.payment_no,
                            description=f"Post-clearance cheque bounce {pay_row.payment_no}: reversed unused advance ({reason})",
                            posted_by=norm_actor,
                            posted_at=server_now + timedelta(microseconds=len(allocations)),
                        )
                        reversed_adv_block = {
                            "credit_id": credit.id,
                            "student_id": credit.student_id,
                            "reversed_amount": money_str(credit.original_amount),
                            "status_after": "REVERSED",
                        }
                        ledger_entries.append(
                            {
                                "student_id": credit.student_id,
                                "academic_year_id": adv_year_id,
                                "entry_type": "REVERSAL",
                                "direction": "DEBIT",
                                "amount": money_str(credit.original_amount),
                                "balance_after": money_str(adv_bal_after),
                            }
                        )

                    marked = self._repo.mark_cheque_bounced(
                        cur,
                        school_id=norm_school,
                        payment_id=cheque.id,
                        expected_status="COMPLETED",
                        bounced_date=eff_bounced_date,
                        bounced_at=server_now,
                        bounced_by=norm_actor,
                        bounce_reason=reason,
                        bounce_idempotency_key=idempotency_key,
                    )
                    if not marked:
                        raise ConflictError("Cheque status changed concurrently.", error_code="INVALID_CHEQUE_STATUS")

                    receipt_block: dict[str, Any] | None = None
                    if receipt is not None:
                        void_reason = f"Cheque bounced: {reason}"
                        voided = self._rev_repo.void_receipt(
                            cur,
                            school_id=norm_school,
                            receipt_id=receipt.id,
                            void_reason=void_reason,
                            voided_by=norm_actor,
                            voided_at=server_now,
                        )
                        if not voided:
                            raise ConflictError("Linked receipt could not be voided.", error_code="RECEIPT_VOID_CONFLICT")
                        receipt_block = {
                            "receipt_id": receipt.id,
                            "receipt_no": receipt.receipt_no,
                            "status": "VOID",
                            "is_active_payment_confirmation": False,
                            "void_reason": void_reason,
                        }

                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=eff_code,
                        actor_role=norm_role,
                        action="CHEQUE_BOUNCED_POST_CLEARANCE",
                        category="PAYMENTS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="PAYMENT",
                        entity_id=cheque.id,
                        entity_code=cheque.payment_no,
                        details={
                            "payment_no": cheque.payment_no,
                            "bounced_date": eff_bounced_date.isoformat(),
                            "reason": reason,
                            "post_clearance": True,
                            "total_compensated_amount": money_str(total_reversed),
                            "receipt_id": receipt.id if receipt else None,
                            "actor_name": actor_name,
                        },
                        ip_address=ip_address,
                        request_id=request_id,
                    )

                    reloaded = self._repo.get_cheque_payment(cur, norm_school, cheque.id, for_update=False)
                    response_payload = {
                        "cheque": self._serialize_cheque(reloaded),
                        "post_clearance_reversal_applied": True,
                        "restored_invoices": restored_invoices,
                        "reversed_advance_credit": reversed_adv_block,
                        "ledger_entries": ledger_entries,
                        "total_compensated_amount": money_str(total_reversed),
                        "receipt": receipt_block,
                        "idempotent_replay": False,
                    }
                    self._payment_repo.complete_idempotency_key(
                        cur,
                        school_id=norm_school,
                        idempotency_row_id=idem_row_id,
                        payment_id=cheque.id,
                        response_status=200,
                        response_body=response_payload,
                    )
                    return response_payload
        except (ValidationError, ForbiddenError, NotFoundError, ConflictError):
            raise
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

    def list_cheques(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        filters: dict[str, Any] | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = self._ensure_allowed_role(actor_role)
        safe_limit = parse_positive_int(limit, "limit", minimum=1, maximum=100)
        safe_offset = parse_positive_int(offset, "offset", minimum=0, maximum=100000)
        raw = filters or {}

        status = _clean_optional_filter_str(raw.get("status"), "status", max_length=25)
        if status is not None:
            status = status.upper()
            if status not in VALID_CHEQUE_FILTER_STATUSES:
                raise ValidationError(f"Invalid cheque status '{status}'.", error_code="INVALID_CHEQUE_STATUS")
        student_id = parse_uuid(raw["student_id"], "student_id") if raw.get("student_id") else None
        cheque_number = _clean_optional_filter_str(raw.get("cheque_number"), "cheque_number", max_length=100)
        from_date = parse_iso_date(raw["from_date"], "from_date") if raw.get("from_date") else None
        to_date = parse_iso_date(raw["to_date"], "to_date") if raw.get("to_date") else None
        if from_date and to_date and from_date > to_date:
            raise ValidationError("from_date cannot be after to_date.", error_code="INVALID_DATE_RANGE")

        cashier_scope = norm_actor if norm_role == "CASHIER" else None
        kwargs = {
            "school_id": norm_school,
            "cashier_actor_id": cashier_scope,
            "status": status,
            "student_id": student_id,
            "cheque_number": cheque_number,
            "from_date": from_date,
            "to_date": to_date,
        }

        try:
            with self._db.connection() as conn:
                with conn.cursor() as cur:
                    self._require_active_actor(cur, norm_school, norm_actor, norm_role)
                    total = self._repo.count_cheques(cur, **kwargs)
                    rows = self._repo.list_cheques(cur, limit=safe_limit, offset=safe_offset, **kwargs)
        except (ValidationError, ForbiddenError):
            raise
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        serialized = [self._serialize_cheque(r) for r in rows]
        return {
            "scope": "OWN_COLLECTIONS_ONLY" if norm_role == "CASHIER" else "SCHOOL_WIDE",
            "cheques": serialized,
            "pagination": {
                "limit": safe_limit,
                "offset": safe_offset,
                "total_count": total,
                "returned_count": len(serialized),
                "has_more": (safe_offset + len(serialized)) < total,
            },
        }

    def get_cheque_detail(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        payment_id: str,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = self._ensure_allowed_role(actor_role)
        norm_payment = parse_uuid(payment_id, "payment_id")
        cashier_scope = norm_actor if norm_role == "CASHIER" else None

        try:
            with self._db.connection() as conn:
                with conn.cursor() as cur:
                    self._require_active_actor(cur, norm_school, norm_actor, norm_role)
                    row = self._repo.get_cheque_payment(
                        cur, norm_school, norm_payment, for_update=False, cashier_actor_id=cashier_scope
                    )
                    if not row:
                        raise NotFoundError("Cheque payment was not found for this school.", error_code="CHEQUE_NOT_FOUND")
        except (ValidationError, ForbiddenError, NotFoundError):
            raise
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        return {"cheque": self._serialize_cheque(row)}
