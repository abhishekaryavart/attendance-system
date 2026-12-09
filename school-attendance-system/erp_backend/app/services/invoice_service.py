"""Billing Preview & Atomic Invoice Generation Service (Step 8D)."""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import psycopg2

from app.database.pool import DatabaseManager, sanitize_db_error
from app.repositories.academic_session_repository import AcademicSessionRepository
from app.repositories.audit_repository import AuditRepository
from app.repositories.class_repository import ClassRepository
from app.repositories.enrollment_repository import EnrollmentRepository
from app.repositories.fee_config_repository import (
    BillingPeriodRepository,
    BillingPolicyRepository,
    FeeStructureRepository,
)
from app.repositories.invoice_repository import (
    FeeInvoiceItemRow,
    FeeInvoiceRow,
    InvoiceRepository,
)
from app.repositories.student_fee_repository import (
    ConcessionRepository,
    StudentFeeAssignmentRepository,
)
from app.repositories.student_repository import StudentRepository
from app.services.academic_helpers import parse_iso_date, validate_allowed_fields
from app.services.billing_math import (
    ZERO,
    canonical_obligation_key,
    compute_line_concessions,
    compute_mid_session_amount,
    money_str,
    to_money,
)
from app.services.id_generator import IDGenerator
from app.services.school_branding_service import SchoolBrandingService
from app.utils.exceptions import ConflictError, NotFoundError, ValidationError
from app.utils.validators import parse_uuid, require_non_empty_str

ALLOWED_PREVIEW_SINGLE = frozenset(
    {
        "student_id",
        "academic_year_id",
        "billing_period_id",
        "billing_period",
        "issue_date",
        "due_date",
        "selected_optional_head_ids",
        "include_frequencies",
        "installment_no",
        "notes",
    }
)
ALLOWED_PREVIEW_BULK = frozenset(
    {
        "academic_year_id",
        "class_id",
        "section_id",
        "billing_period_id",
        "billing_period",
        "issue_date",
        "due_date",
        "selected_optional_head_ids",
        "include_frequencies",
        "installment_no",
        "student_ids",
        "notes",
    }
)
ALLOWED_EXECUTE_FIELDS = frozenset({"preview_id", "preview_hash", "idempotency_key", "notes"})


def serialize_invoice_item(r: FeeInvoiceItemRow) -> dict[str, Any]:
    return {
        "id": r.id,
        "invoice_id": r.invoice_id,
        "fee_head_id": r.fee_head_id,
        "fee_head_code": r.fee_head_code,
        "fee_head_name": r.fee_head_name,
        "fee_frequency": r.fee_frequency,
        "description": r.description,
        "quantity": r.quantity,
        "unit_amount": money_str(r.unit_amount),
        "discount_amount": money_str(r.discount_amount),
        "net_amount": money_str(r.net_amount),
        "billing_obligation_key": r.billing_obligation_key,
        "is_one_time_charge": r.is_one_time_charge,
        "is_active_charge": r.is_active_charge,
        "source_structure_id": r.source_structure_id,
        "source_structure_set_id": r.source_structure_set_id,
        "source_assignment_id": r.source_assignment_id,
        "concession_snapshot": r.concession_snapshot,
    }


def serialize_invoice(r: FeeInvoiceRow, items: list[FeeInvoiceItemRow] | None = None) -> dict[str, Any]:
    outstanding = max(ZERO, r.total_amount - r.paid_amount - r.adjusted_amount)
    out: dict[str, Any] = {
        "id": r.id,
        "school_id": r.school_id,
        "invoice_no": r.invoice_no,
        "student_id": r.student_id,
        "student_code": r.student_code,
        "student_name": r.student_name,
        "academic_year_id": r.academic_year_id,
        "academic_year_code": r.academic_year_code,
        "enrollment_id": r.enrollment_id,
        "class_id": r.class_id,
        "class_code": r.class_code,
        "class_name": r.class_name,
        "section_name": r.section_name,
        "billing_period": r.billing_period,
        "billing_period_id": r.billing_period_id,
        "structure_set_id": r.structure_set_id,
        "generation_batch_id": r.generation_batch_id,
        "idempotency_key": r.idempotency_key,
        "pdf_file_id": r.pdf_file_id,
        "pdf_download_url": f"/api/erp/files/{r.pdf_file_id}/download" if r.pdf_file_id else None,
        "issue_date": r.issue_date.isoformat(),
        "due_date": r.due_date.isoformat(),
        "subtotal_amount": money_str(r.subtotal_amount),
        "discount_amount": money_str(r.discount_amount),
        "fine_amount": money_str(r.fine_amount),
        "total_amount": money_str(r.total_amount),
        "paid_amount": money_str(r.paid_amount),
        "adjusted_amount": money_str(r.adjusted_amount),
        "outstanding_amount": money_str(outstanding),
        "previous_outstanding_snapshot": money_str(r.previous_outstanding_snapshot)
        if r.previous_outstanding_snapshot is not None
        else None,
        "status": r.status,
        "notes": r.notes,
        "calculation_policy_snapshot": r.calculation_policy_snapshot,
        "branding_snapshot": r.branding_snapshot,
        "created_at": r.created_at.isoformat() if r.created_at else None,
        "updated_at": r.updated_at.isoformat() if r.updated_at else None,
    }
    if items is not None:
        out["items"] = [serialize_invoice_item(i) for i in items]
    return out


def _map_invoice_db_error(exc: psycopg2.Error) -> Exception:
    msg = str(exc)
    if "uq_fii_active_obligation" in msg or "uq_fii_active_one_time_head" in msg:
        return ConflictError(
            "Duplicate active fee charge for this student, fee head, and billing obligation.",
            error_code="DUPLICATE_BILLING_CHARGE",
        )
    if "uq_fee_invoices_school_idemp" in msg or "uq_igb_school_idemp" in msg:
        return ConflictError("Duplicate idempotency key for a different invoice request.", error_code="IDEMPOTENCY_CONFLICT")
    if "REQUIRES_STEP9_PAYMENT_REVERSAL" in msg:
        return ConflictError(
            "Cannot void an invoice that already has payments or adjustments; refund/reversal requires Step 9.",
            error_code="REQUIRES_STEP9_PAYMENT_REVERSAL",
        )
    if "ISSUED_INVOICE_IMMUTABLE" in msg or "ISSUED_INVOICE_ITEM_IMMUTABLE" in msg:
        return ConflictError("Issued invoice amounts and items are immutable.", error_code="ISSUED_INVOICE_IMMUTABLE")
    return sanitize_db_error(exc)


class InvoiceService:
    """Two-phase invoice preview & atomic issuance engine with Decimal precision."""

    def __init__(
        self,
        db: DatabaseManager,
        id_generator: IDGenerator,
        *,
        max_batch_size: int = 500,
        preview_ttl_seconds: int = 1800,
        repo: InvoiceRepository | None = None,
        policy_repo: BillingPolicyRepository | None = None,
        period_repo: BillingPeriodRepository | None = None,
        structure_repo: FeeStructureRepository | None = None,
        assign_repo: StudentFeeAssignmentRepository | None = None,
        concession_repo: ConcessionRepository | None = None,
        student_repo: StudentRepository | None = None,
        session_repo: AcademicSessionRepository | None = None,
        class_repo: ClassRepository | None = None,
        enrollment_repo: EnrollmentRepository | None = None,
        audit_repo: AuditRepository | None = None,
        branding_service: SchoolBrandingService | None = None,
    ) -> None:
        self._db = db
        self._id_gen = id_generator
        self._max_batch = max_batch_size
        self._preview_ttl = preview_ttl_seconds
        self._repo = repo or InvoiceRepository()
        self._policy_repo = policy_repo or BillingPolicyRepository()
        self._period_repo = period_repo or BillingPeriodRepository()
        self._structure_repo = structure_repo or FeeStructureRepository()
        self._assign_repo = assign_repo or StudentFeeAssignmentRepository()
        self._concession_repo = concession_repo or ConcessionRepository()
        self._student_repo = student_repo or StudentRepository()
        self._session_repo = session_repo or AcademicSessionRepository()
        self._class_repo = class_repo or ClassRepository()
        self._enrollment_repo = enrollment_repo or EnrollmentRepository()
        self._audit_repo = audit_repo or AuditRepository()
        self._branding_svc = branding_service or SchoolBrandingService(db)

    def _build_plan_rows(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str,
        student_rows: list[tuple[str, str, str, str, str, date]],  # (student_id, enr_id, class_id, stu_code, stu_name, enrolled_date)
        billing_period_code: str,
        billing_period_obj,
        issue_date: date,
        due_date: date,
        selected_optional_heads: set[str],
        include_frequencies: set[str] | None,
        installment_no: int | None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], str]:
        pol = self._policy_repo.get_by_school(cur, school_id)
        if pol is None:
            raise ValidationError(
                "School billing policy must be configured before previewing or generating invoices.",
                error_code="BILLING_POLICY_NOT_CONFIGURED",
            )
        ay = self._session_repo.get_by_id(cur, school_id, academic_year_id)
        if ay is None:
            raise NotFoundError("Academic session not found for this school.")
        if ay.status == "CLOSED":
            raise ConflictError("Cannot preview or generate invoices for a CLOSED session.", error_code="SESSION_CLOSED")

        policy_snapshot = {
            "mid_session_policy": pol.mid_session_policy,
            "allow_discount_stacking": pol.allow_discount_stacking,
            "discount_stacking_mode": pol.discount_stacking_mode,
            "rounding_mode": pol.rounding_mode,
            "allow_fine_compounding": pol.allow_fine_compounding,
            "max_total_discount_percent": money_str(pol.max_total_discount_percent),
            "policy_updated_at": pol.updated_at.isoformat() if pol.updated_at else None,
        }

        sids = [r[0] for r in student_rows]
        assignments_map = self._assign_repo.list_active_for_billing(
            cur, school_id=school_id, student_ids=sids, academic_year_id=academic_year_id, as_of_date=issue_date,
        )
        discounts_map = self._concession_repo.list_approved_for_billing(
            cur, school_id=school_id, student_ids=sids, academic_year_id=academic_year_id, as_of_date=issue_date,
        )

        # Preload active obligations & active one-time heads in one bounded query
        cur.execute(
            """
            SELECT student_id::text, fee_head_id::text, billing_obligation_key, is_one_time_charge
            FROM fee_invoice_items
            WHERE school_id = %s AND student_id = ANY(%s::uuid[]) AND is_active_charge = TRUE;
            """,
            (school_id, sids),
        )
        active_obls: set[tuple[str, str, str]] = set()
        active_one_times: set[tuple[str, str]] = set()
        for r_sid, r_hid, r_key, r_one in cur.fetchall():
            if r_key:
                active_obls.add((r_sid, r_hid, r_key))
            if r_one:
                active_one_times.add((r_sid, r_hid))

        # Cache fee structures per class_id
        class_cache: dict[str, tuple[Any, list[Any]]] = {}
        candidates: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        fp_parts: list[str] = [f"pol:{policy_snapshot['policy_updated_at']}"]

        for sid, enr_id, cls_id, s_code, s_name, enrolled_dt in student_rows:
            if cls_id not in class_cache:
                fset = self._structure_repo.get_live_set_for_class_year(
                    cur, school_id, academic_year_id, cls_id, as_of_date=issue_date,
                )
                lines = self._structure_repo.list_lines_for_set(cur, school_id, fset.id) if fset else []
                class_cache[cls_id] = (fset, lines)

            fset, struct_lines = class_cache[cls_id]
            if fset is None or not struct_lines:
                skipped.append({"student_id": sid, "student_code": s_code, "reason": "NO_ACTIVE_FEE_STRUCTURE"})
                continue
            fp_parts.append(f"fset:{fset.id}:{fset.updated_at.isoformat() if fset.updated_at else ''}")

            stu_assign_by_head = {a.fee_head_id: a for a in assignments_map.get(sid, [])}
            stu_discounts = discounts_map.get(sid, [])
            for a in stu_assign_by_head.values():
                fp_parts.append(f"asg:{a.id}:{a.updated_at.isoformat() if a.updated_at else ''}")
            for d in stu_discounts:
                fp_parts.append(f"disc:{d.id}:{d.updated_at.isoformat() if d.updated_at else ''}")

            acct = self._repo.get_student_account_summary(
                cur, school_id=school_id, student_id=sid, current_year_id=academic_year_id,
            )

            planned_items: list[dict[str, Any]] = []
            for ln in struct_lines:
                if not ln.is_active:
                    continue
                if ln.effective_from and issue_date < ln.effective_from:
                    continue
                if ln.effective_to and issue_date > ln.effective_to:
                    continue
                freq = ln.head_frequency or "MONTHLY"
                if include_frequencies is not None and freq not in include_frequencies:
                    continue

                asg = stu_assign_by_head.get(ln.fee_head_id)
                if asg and asg.is_exempt:
                    continue

                # Optional heads must NEVER auto-charge unless explicitly selected or OPT_IN/OVERRIDE
                if ln.is_optional:
                    if not (
                        ln.fee_head_id in selected_optional_heads
                        or (asg and asg.assignment_type in ("OPT_IN", "OVERRIDE"))
                    ):
                        continue

                obl_key, is_one_time = canonical_obligation_key(
                    freq,
                    academic_year_code=ay.year_code,
                    billing_period_code=billing_period_code,
                    installment_no=installment_no,
                )
                if (sid, ln.fee_head_id, obl_key) in active_obls:
                    continue
                if is_one_time and (sid, ln.fee_head_id) in active_one_times:
                    continue

                base_unit = asg.override_amount if (asg and asg.override_amount is not None) else ln.amount
                adj_unit, skip_period = compute_mid_session_amount(
                    base_unit,
                    enrolled_date=enrolled_dt,
                    period_start=billing_period_obj.start_date if billing_period_obj else None,
                    period_end=billing_period_obj.end_date if billing_period_obj else None,
                    mid_session_policy=pol.mid_session_policy,
                    rounding_mode=pol.rounding_mode,
                )
                if skip_period:
                    continue

                disc_amt, conc_snap = compute_line_concessions(
                    adj_unit,
                    ln.fee_head_id,
                    stu_discounts,
                    allow_discount_stacking=pol.allow_discount_stacking,
                    discount_stacking_mode=pol.discount_stacking_mode,
                    max_total_discount_percent=pol.max_total_discount_percent,
                    rounding_mode=pol.rounding_mode,
                )
                net_amt = max(ZERO, to_money(adj_unit - disc_amt, pol.rounding_mode))

                planned_items.append(
                    {
                        "fee_head_id": ln.fee_head_id,
                        "fee_head_code": ln.head_code,
                        "fee_head_name": ln.head_name,
                        "fee_frequency": freq,
                        "description": f"{ln.head_name} ({billing_period_code})",
                        "quantity": 1,
                        "unit_amount": money_str(adj_unit),
                        "discount_amount": money_str(disc_amt),
                        "net_amount": money_str(net_amt),
                        "billing_obligation_key": obl_key,
                        "is_one_time_charge": is_one_time,
                        "source_structure_id": ln.id,
                        "source_structure_set_id": fset.id,
                        "source_assignment_id": asg.id if asg else None,
                        "concession_snapshot": conc_snap,
                        "calculation_snapshot": {
                            "raw_structure_amount": money_str(ln.amount),
                            "override_applied": asg.id if (asg and asg.override_amount is not None) else None,
                            "mid_session_policy": pol.mid_session_policy,
                        },
                    }
                )

            if not planned_items:
                skipped.append({"student_id": sid, "student_code": s_code, "reason": "NO_NEW_CHARGES_OR_ALREADY_BILLED"})
                continue

            sub_total = sum((Decimal(x["unit_amount"]) for x in planned_items), ZERO)
            disc_total = sum((Decimal(x["discount_amount"]) for x in planned_items), ZERO)
            net_total = sum((Decimal(x["net_amount"]) for x in planned_items), ZERO)
            candidates.append(
                {
                    "student_id": sid,
                    "student_code": s_code,
                    "student_name": s_name,
                    "enrollment_id": enr_id,
                    "class_id": cls_id,
                    "structure_set_id": fset.id,
                    "issue_date": issue_date.isoformat(),
                    "due_date": due_date.isoformat(),
                    "billing_period": billing_period_code,
                    "billing_period_id": billing_period_obj.id if billing_period_obj else None,
                    "subtotal_amount": money_str(sub_total),
                    "discount_amount": money_str(disc_total),
                    "fine_amount": "0.00",
                    "total_amount": money_str(net_total),
                    "previous_outstanding": money_str(acct["previous_outstanding"]),
                    "items": planned_items,
                }
            )
            fp_parts.append(f"stu:{sid}:{enr_id}:{cls_id}")

        state_fingerprint = hashlib.sha256("|".join(sorted(set(fp_parts))).encode("utf-8")).hexdigest()
        return policy_snapshot, candidates, skipped, state_fingerprint

    def _create_preview(
        self,
        *,
        school_id: str,
        payload: dict[str, Any],
        is_bulk: bool,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_PREVIEW_BULK if is_bulk else ALLOWED_PREVIEW_SINGLE, "invoice_preview")

        ay_id = parse_uuid(payload.get("academic_year_id"), "academic_year_id")
        bp_id = parse_uuid(payload["billing_period_id"], "billing_period_id") if payload.get("billing_period_id") else None
        opt_heads = {parse_uuid(x, "selected_optional_head_ids[]") for x in (payload.get("selected_optional_head_ids") or [])}
        inc_freqs = {str(x).strip().upper() for x in (payload.get("include_frequencies") or [])} or None
        inst_no = int(payload["installment_no"]) if payload.get("installment_no") is not None else None

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                bp_obj = None
                if bp_id:
                    bp_obj = self._period_repo.get_by_id(cur, norm_school, bp_id)
                    if bp_obj is None or not bp_obj.is_active or bp_obj.academic_year_id != ay_id:
                        raise ValidationError("Billing period is invalid or inactive for target academic session.")
                    bp_code = bp_obj.period_code
                else:
                    bp_code = require_non_empty_str(payload.get("billing_period"), "billing_period", 30).upper()
                    bp_obj = self._period_repo.get_by_code(cur, norm_school, ay_id, bp_code)

                issue_dt = parse_iso_date(payload["issue_date"], "issue_date") if payload.get("issue_date") else date.today()
                due_dt = (
                    parse_iso_date(payload["due_date"], "due_date")
                    if payload.get("due_date")
                    else (bp_obj.due_date if bp_obj else issue_dt)
                )
                if due_dt < issue_dt:
                    raise ValidationError("due_date cannot precede issue_date.")

                class_id: str | None = None
                if is_bulk:
                    class_id = parse_uuid(payload["class_id"], "class_id") if payload.get("class_id") else None
                    sec_id = parse_uuid(payload["section_id"], "section_id") if payload.get("section_id") else None
                    explicit_sids = [parse_uuid(x, "student_ids[]") for x in (payload.get("student_ids") or [])]
                    if not class_id and not explicit_sids:
                        raise ValidationError("Bulk preview requires class_id or student_ids.")
                    clauses = [
                        "se.school_id = %s",
                        "se.academic_year_id = %s",
                        "se.enrollment_status = 'ACTIVE'",
                        "s.status = 'ACTIVE'",
                    ]
                    params: list[Any] = [norm_school, ay_id]
                    if class_id:
                        clauses.append("se.class_id = %s")
                        params.append(class_id)
                    if sec_id:
                        clauses.append("se.section_id = %s")
                        params.append(sec_id)
                    if explicit_sids:
                        clauses.append("se.student_id = ANY(%s::uuid[])")
                        params.append(explicit_sids)
                    cur.execute(
                        f"""
                        SELECT se.student_id::text, se.id::text, se.class_id::text,
                               s.student_code, s.full_name, se.enrolled_date
                        FROM student_enrollments se
                        JOIN students s ON s.school_id = se.school_id AND s.id = se.student_id
                        WHERE {' AND '.join(clauses)}
                        ORDER BY s.student_code ASC
                        LIMIT %s;
                        """,
                        (*params, self._max_batch + 1),
                    )
                    student_rows = cur.fetchall()
                    if len(student_rows) > self._max_batch:
                        raise ValidationError(
                            f"Bulk invoice preview exceeds limit of {self._max_batch} students.",
                            error_code="BILLING_BATCH_LIMIT_EXCEEDED",
                        )
                    if not student_rows:
                        raise ValidationError("No eligible active enrolled students matched bulk criteria.")
                else:
                    sid = parse_uuid(payload.get("student_id"), "student_id")
                    cur.execute(
                        """
                        SELECT se.student_id::text, se.id::text, se.class_id::text,
                               s.student_code, s.full_name, se.enrolled_date
                        FROM student_enrollments se
                        JOIN students s ON s.school_id = se.school_id AND s.id = se.student_id
                        WHERE se.school_id = %s AND se.student_id = %s AND se.academic_year_id = %s
                          AND se.enrollment_status = 'ACTIVE' AND s.status = 'ACTIVE';
                        """,
                        (norm_school, sid, ay_id),
                    )
                    row = cur.fetchone()
                    if row is None:
                        raise NotFoundError("Active student enrollment not found for this academic session.")
                    class_id = row[2]
                    student_rows = [row]

                pol_snap, candidates, skipped, state_fp = self._build_plan_rows(
                    cur,
                    school_id=norm_school,
                    academic_year_id=ay_id,
                    student_rows=student_rows,
                    billing_period_code=bp_code,
                    billing_period_obj=bp_obj,
                    issue_date=issue_dt,
                    due_date=due_dt,
                    selected_optional_heads=opt_heads,
                    include_frequencies=inc_freqs,
                    installment_no=inst_no,
                )

                preview_payload = {
                    "is_bulk": is_bulk,
                    "policy_snapshot": pol_snap,
                    "state_fingerprint": state_fp,
                    "request_params": {
                        "academic_year_id": ay_id,
                        "class_id": class_id,
                        "billing_period_id": bp_obj.id if bp_obj else None,
                        "billing_period": bp_code,
                        "issue_date": issue_dt.isoformat(),
                        "due_date": due_dt.isoformat(),
                        "selected_optional_head_ids": sorted(opt_heads),
                        "include_frequencies": sorted(inc_freqs) if inc_freqs else None,
                        "installment_no": inst_no,
                        "student_ids": [r[0] for r in student_rows],
                        "notes": str(payload["notes"]).strip()[:500] if payload.get("notes") else None,
                    },
                    "candidates": candidates,
                    "skipped": skipped,
                }
                canonical_json = json.dumps(
                    {"candidates": candidates, "state_fingerprint": state_fp},
                    sort_keys=True,
                )
                preview_hash = hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()
                expires_at = datetime.now(timezone.utc) + timedelta(seconds=self._preview_ttl)
                batch = self._repo.create_batch(
                    cur,
                    school_id=norm_school,
                    academic_year_id=ay_id,
                    class_id=class_id,
                    billing_period=bp_code,
                    billing_period_id=bp_obj.id if bp_obj else None,
                    preview_hash=preview_hash,
                    preview_payload=preview_payload,
                    preview_expires_at=expires_at,
                    created_by=norm_actor,
                )
                self._audit_repo.insert_erp_audit(
                    cur, school_id=norm_school, actor_user_id=norm_actor, actor_user_code=actor_code,
                    actor_role=actor_role, action="INVOICE_PREVIEW_GENERATED", category="BILLING",
                    result="SUCCESS", severity="INFO", entity_type="INVOICE_PREVIEW_BATCH",
                    entity_id=batch.id, entity_code=bp_code,
                    details={"is_bulk": is_bulk, "candidate_count": len(candidates), "skipped_count": len(skipped)},
                    ip_address=ip_address, request_id=request_id,
                )

        return {
            "preview_id": batch.id,
            "preview_hash": batch.preview_hash,
            "preview_expires_at": batch.preview_expires_at.isoformat(),
            "academic_year_id": ay_id,
            "billing_period": bp_code,
            "policy_snapshot": pol_snap,
            "candidate_count": len(candidates),
            "skipped_count": len(skipped),
            "candidates": candidates,
            "skipped": skipped,
        }

    def preview_single(self, **kwargs) -> dict[str, Any]:
        return self._create_preview(is_bulk=False, **kwargs)

    def preview_bulk(self, **kwargs) -> dict[str, Any]:
        return self._create_preview(is_bulk=True, **kwargs)

    def execute_generation(
        self,
        *,
        school_id: str,
        payload: dict[str, Any],
        is_bulk: bool,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_EXECUTE_FIELDS, "invoice_generate")

        preview_id = parse_uuid(payload.get("preview_id"), "preview_id")
        preview_hash = require_non_empty_str(payload.get("preview_hash"), "preview_hash", 64)
        idem = require_non_empty_str(payload["idempotency_key"], "idempotency_key", 120) if payload.get("idempotency_key") else None
        extra_notes = str(payload["notes"]).strip()[:500] if payload.get("notes") else None

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    if idem:
                        prior_batch = self._repo.get_batch_by_idempotency(cur, norm_school, idem)
                        if prior_batch is not None:
                            if prior_batch.id == preview_id and prior_batch.preview_hash == preview_hash:
                                existing_invs = self._repo.list_invoices(
                                    cur, norm_school, billing_period=prior_batch.billing_period, limit=self._max_batch, offset=0,
                                )
                                matched = [serialize_invoice(i) for i in existing_invs if i.generation_batch_id == prior_batch.id]
                                return {
                                    "idempotent_replay": True,
                                    "batch_id": prior_batch.id,
                                    "generated_count": prior_batch.generated_count,
                                    "invoices": matched,
                                }
                            raise ConflictError(
                                "Idempotency key already used for a different billing request.",
                                error_code="IDEMPOTENCY_CONFLICT",
                            )

                    batch = self._repo.get_batch_by_id(cur, norm_school, preview_id, for_update=True)
                    if batch is None:
                        raise NotFoundError("Invoice preview batch not found for this school.")
                    if batch.status != "PREVIEWED":
                        raise ConflictError(
                            f"Invoice preview batch '{batch.id}' has already been executed (status: {batch.status}).",
                            error_code="PREVIEW_ALREADY_EXECUTED",
                        )
                    if batch.preview_hash != preview_hash:
                        raise ConflictError("Preview hash mismatch (stale or modified preview).", error_code="STALE_BILLING_PREVIEW")
                    if batch.preview_expires_at < datetime.now(timezone.utc):
                        raise ConflictError("Invoice preview has expired; please preview again.", error_code="EXPIRED_BILLING_PREVIEW")

                    p_data = batch.preview_payload
                    if bool(p_data.get("is_bulk")) != is_bulk:
                        raise ValidationError("Preview type does not match individual vs bulk execution endpoint.")

                    candidates = p_data.get("candidates") or []
                    if not candidates:
                        raise ValidationError("Preview contains no billable candidates.", error_code="NO_BILLABLE_CANDIDATES")

                    req_p = p_data["request_params"]
                    sids = req_p["student_ids"]
                    # Lock target student rows in deterministic UUID order to avoid deadlocks under concurrency
                    cur.execute(
                        """
                        SELECT se.student_id::text, se.id::text, se.class_id::text,
                               s.student_code, s.full_name, se.enrolled_date
                        FROM student_enrollments se
                        JOIN students s ON s.school_id = se.school_id AND s.id = se.student_id
                        WHERE se.school_id = %s AND se.student_id = ANY(%s::uuid[])
                          AND se.academic_year_id = %s AND se.enrollment_status = 'ACTIVE' AND s.status = 'ACTIVE'
                        ORDER BY se.student_id ASC
                        FOR UPDATE OF s;
                        """,
                        (norm_school, sids, req_p["academic_year_id"]),
                    )
                    live_student_rows = cur.fetchall()
                    bp_obj = (
                        self._period_repo.get_by_id(cur, norm_school, req_p["billing_period_id"])
                        if req_p.get("billing_period_id")
                        else None
                    )
                    pol_snap, live_cands, _, live_fp = self._build_plan_rows(
                        cur,
                        school_id=norm_school,
                        academic_year_id=req_p["academic_year_id"],
                        student_rows=live_student_rows,
                        billing_period_code=req_p["billing_period"],
                        billing_period_obj=bp_obj,
                        issue_date=parse_iso_date(req_p["issue_date"], "issue_date"),
                        due_date=parse_iso_date(req_p["due_date"], "due_date"),
                        selected_optional_heads=set(req_p.get("selected_optional_head_ids") or []),
                        include_frequencies=set(req_p["include_frequencies"]) if req_p.get("include_frequencies") else None,
                        installment_no=req_p.get("installment_no"),
                    )
                    if live_fp != p_data.get("state_fingerprint") or len(live_cands) != len(candidates):
                        raise ConflictError(
                            "Fee structure, assignment, concession, or enrollment state changed after preview; preview again.",
                            error_code="STALE_BILLING_PREVIEW",
                        )

                    created_invoices: list[dict[str, Any]] = []
                    notes_val = extra_notes if extra_notes is not None else req_p.get("notes")
                    school_branding_snap = self._branding_svc.build_invoice_snapshot_in_cursor(cur, norm_school)

                    for idx, cand in enumerate(live_cands):
                        gen_inv = self._id_gen.next_id(cur, norm_school, "INVOICE", require_active_school=True)
                        inv_idem = f"{idem}:{idx}" if idem else None
                        sub_amt = Decimal(cand["subtotal_amount"])
                        disc_amt = Decimal(cand["discount_amount"])
                        tot_amt = Decimal(cand["total_amount"])
                        prev_out = Decimal(cand["previous_outstanding"])
                        init_status = "PAID" if tot_amt == ZERO else "ISSUED"

                        inv = self._repo.create_invoice(
                            cur,
                            school_id=norm_school,
                            invoice_no=gen_inv.business_id,
                            student_id=cand["student_id"],
                            academic_year_id=req_p["academic_year_id"],
                            enrollment_id=cand["enrollment_id"],
                            billing_period=cand["billing_period"],
                            billing_period_id=cand["billing_period_id"],
                            structure_set_id=cand["structure_set_id"],
                            generation_batch_id=batch.id,
                            idempotency_key=inv_idem,
                            issue_date=parse_iso_date(cand["issue_date"], "issue_date"),
                            due_date=parse_iso_date(cand["due_date"], "due_date"),
                            subtotal_amount=sub_amt,
                            discount_amount=disc_amt,
                            fine_amount=ZERO,
                            total_amount=tot_amt,
                            status=init_status,
                            notes=notes_val,
                            calculation_policy_snapshot=pol_snap,
                            previous_outstanding_snapshot=prev_out,
                            created_by=norm_actor,
                            branding_snapshot=school_branding_snap,
                        )
                        item_rows = [
                            self._repo.insert_invoice_item(
                                cur,
                                school_id=norm_school,
                                invoice_id=inv.id,
                                fee_head_id=it["fee_head_id"],
                                fee_head_code=it["fee_head_code"],
                                fee_head_name=it["fee_head_name"],
                                fee_frequency=it["fee_frequency"],
                                description=it["description"],
                                quantity=it["quantity"],
                                unit_amount=Decimal(it["unit_amount"]),
                                discount_amount=Decimal(it["discount_amount"]),
                                net_amount=Decimal(it["net_amount"]),
                                billing_obligation_key=it["billing_obligation_key"],
                                is_one_time_charge=bool(it["is_one_time_charge"]),
                                source_structure_id=it["source_structure_id"],
                                source_structure_set_id=it["source_structure_set_id"],
                                source_assignment_id=it["source_assignment_id"],
                                concession_snapshot=it["concession_snapshot"],
                                calculation_snapshot=it["calculation_snapshot"],
                            )
                            for it in cand["items"]
                        ]
                        if tot_amt > ZERO:
                            self._repo.append_ledger_entry(
                                cur,
                                school_id=norm_school,
                                student_id=cand["student_id"],
                                academic_year_id=req_p["academic_year_id"],
                                entry_type="INVOICE_CHARGE",
                                direction="DEBIT",
                                amount=tot_amt,
                                reference_type="INVOICE",
                                reference_id=inv.id,
                                reference_code=inv.invoice_no,
                                description=f"Invoice {inv.invoice_no} ({cand['billing_period']})",
                                posted_by=norm_actor,
                            )
                        self._audit_repo.insert_erp_audit(
                            cur, school_id=norm_school, actor_user_id=norm_actor, actor_user_code=actor_code,
                            actor_role=actor_role, action="INVOICE_ISSUED", category="BILLING",
                            result="SUCCESS", severity="INFO", entity_type="INVOICE",
                            entity_id=inv.id, entity_code=inv.invoice_no,
                            details={
                                "student_id": inv.student_id,
                                "billing_period": inv.billing_period,
                                "total_amount": money_str(inv.total_amount),
                                "discount_amount": money_str(inv.discount_amount),
                            },
                            ip_address=ip_address, request_id=request_id,
                        )
                        created_invoices.append(serialize_invoice(inv, item_rows))

                    done_batch = self._repo.complete_batch(
                        cur,
                        school_id=norm_school,
                        batch_id=batch.id,
                        idempotency_key=idem,
                        status="EXECUTED",
                        generated_count=len(created_invoices),
                        skipped_count=len(p_data.get("skipped") or []),
                    )
        except psycopg2.Error as exc:
            raise _map_invoice_db_error(exc) from exc

        return {
            "idempotent_replay": False,
            "batch_id": done_batch.id,
            "generated_count": len(created_invoices),
            "invoices": created_invoices,
        }

    # -- Queries & Pre-Payment Void --
    def list_invoices(
        self, school_id: str, *, student_id: str | None = None, academic_year_id: str | None = None,
        status: str | None = None, billing_period: str | None = None, limit: int = 50, offset: int = 0,
    ) -> list[dict[str, Any]]:
        norm_school = parse_uuid(school_id, "school_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                rows = self._repo.list_invoices(
                    cur, norm_school,
                    student_id=parse_uuid(student_id, "student_id") if student_id else None,
                    academic_year_id=parse_uuid(academic_year_id, "academic_year_id") if academic_year_id else None,
                    status=status.strip().upper() if status else None,
                    billing_period=billing_period.strip().upper() if billing_period else None,
                    limit=limit, offset=offset,
                )
        return [serialize_invoice(r) for r in rows]

    def get_invoice(self, *, school_id: str, invoice_id: str) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_iid = parse_uuid(invoice_id, "invoice_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                inv = self._repo.get_invoice_by_id(cur, norm_school, norm_iid)
                if inv is None:
                    raise NotFoundError("Invoice not found for this school.")
                items = self._repo.list_invoice_items(cur, norm_school, norm_iid)
        return serialize_invoice(inv, items)

    def void_unpaid_invoice(
        self, *, school_id: str, invoice_id: str, reason: str,
        actor_id: str, actor_role: str, actor_code: str | None = None,
        ip_address: str | None = None, request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_iid = parse_uuid(invoice_id, "invoice_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        clean_reason = require_non_empty_str(reason, "reason", 400)

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    inv = self._repo.get_invoice_by_id(cur, norm_school, norm_iid, for_update=True)
                    if inv is None:
                        raise NotFoundError("Invoice not found for this school.")
                    if inv.status == "VOID":
                        items = self._repo.list_invoice_items(cur, norm_school, norm_iid)
                        return serialize_invoice(inv, items)
                    if inv.paid_amount > ZERO or inv.adjusted_amount > ZERO:
                        raise ConflictError(
                            "Cannot void an invoice that already has payments or adjustments; refund/reversal requires Step 9.",
                            error_code="REQUIRES_STEP9_PAYMENT_REVERSAL",
                        )
                    cur.execute(
                        "SELECT EXISTS(SELECT 1 FROM payment_allocations WHERE school_id = %s AND invoice_id = %s);",
                        (norm_school, norm_iid),
                    )
                    if bool(cur.fetchone()[0]):
                        raise ConflictError(
                            "Invoice has payment allocations; reversal requires Step 9.",
                            error_code="REQUIRES_STEP9_PAYMENT_REVERSAL",
                        )

                    voided = self._repo.void_unpaid_invoice(
                        cur, school_id=norm_school, invoice_id=norm_iid, notes=f"VOID: {clean_reason}",
                    )
                    if inv.total_amount > ZERO:
                        self._repo.append_ledger_entry(
                            cur,
                            school_id=norm_school,
                            student_id=inv.student_id,
                            academic_year_id=inv.academic_year_id,
                            entry_type="REVERSAL",
                            direction="CREDIT",
                            amount=inv.total_amount,
                            reference_type="INVOICE",
                            reference_id=inv.id,
                            reference_code=inv.invoice_no,
                            description=f"Void unpaid invoice {inv.invoice_no}: {clean_reason}",
                            posted_by=norm_actor,
                        )
                    items = self._repo.list_invoice_items(cur, norm_school, norm_iid)
                    self._audit_repo.insert_erp_audit(
                        cur, school_id=norm_school, actor_user_id=norm_actor, actor_user_code=actor_code,
                        actor_role=actor_role, action="INVOICE_VOIDED", category="BILLING",
                        result="SUCCESS", severity="WARNING", entity_type="INVOICE",
                        entity_id=voided.id, entity_code=voided.invoice_no,
                        details={"reason": clean_reason, "reversed_amount": money_str(inv.total_amount)},
                        ip_address=ip_address, request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise _map_invoice_db_error(exc) from exc
        return serialize_invoice(voided, items)

    def get_student_statement(self, *, school_id: str, student_id: str, academic_year_id: str | None = None, minimal: bool = False) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_sid = parse_uuid(student_id, "student_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                stu = self._student_repo.get_by_id(cur, norm_school, norm_sid)
                if stu is None:
                    raise NotFoundError("Student not found for this school.")
                target_ay = parse_uuid(academic_year_id, "academic_year_id") if academic_year_id else None
                if target_ay is None:
                    cur_ay = self._session_repo.get_current(cur, norm_school)
                    target_ay = cur_ay.id if cur_ay else None

                summary = self._repo.get_student_account_summary(
                    cur, school_id=norm_school, student_id=norm_sid, current_year_id=target_ay,
                )
                invs = self._repo.list_invoices(cur, norm_school, student_id=norm_sid, limit=100, offset=0)
                cur.execute(
                    """
                    SELECT l.id::text, l.academic_year_id::text, l.entry_type, l.direction,
                           l.amount, l.balance_after, l.reference_type, l.reference_code,
                           l.description, l.posted_at
                    FROM student_fee_ledger l
                    WHERE l.school_id = %s AND l.student_id = %s
                    ORDER BY l.posted_at DESC, l.created_at DESC
                    LIMIT 100;
                    """,
                    (norm_school, norm_sid),
                )
                ledger = [
                    {
                        "id": r[0], "academic_year_id": r[1], "entry_type": r[2],
                        "direction": r[3], "amount": money_str(r[4]),
                        "balance_after": money_str(r[5]), "reference_type": r[6],
                        "reference_code": r[7], "description": r[8],
                        "posted_at": r[9].isoformat() if r[9] else None,
                    }
                    for r in cur.fetchall()
                ]

        out: dict[str, Any] = {
            "student": {
                "id": stu.id,
                "student_code": stu.student_code,
                "full_name": stu.full_name,
                "status": stu.status,
            },
            "current_academic_year_id": target_ay,
            "summary": {k: money_str(v) for k, v in summary.items()},
            "invoices": [serialize_invoice(i) for i in invs],
        }
        if not minimal:
            out["ledger"] = ledger
        return out
