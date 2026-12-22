"""Billing Preview & Atomic Invoice Generation Service (Step 8D)."""

from __future__ import annotations

import hashlib
import json
import re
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
    FeeHeadRepository,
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
from app.utils.timezone import school_today_date
from app.services.billing_math import (
    ZERO,
    canonical_obligation_key,
    canonical_supplementary_obligation_key,
    classify_invoice_period,
    compute_line_concessions,
    compute_mid_session_amount,
    money_str,
    parse_decimal,
    summarize_classified_invoices,
    to_money,
)
from app.services.id_generator import IDGenerator
from app.services.school_branding_service import SchoolBrandingService
from app.utils.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.utils.timezone import school_today_date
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
        "initial_concession_amount",
        "initial_concession_reason",
    }
)
ALLOWED_PREVIEW_BULK = frozenset(
    {
        "academic_year_id",
        "class_id",
        "section_id",
        "all_students",
        "billing_period_id",
        "billing_period",
        "issue_date",
        "due_date",
        "selected_optional_head_ids",
        "include_frequencies",
        "installment_no",
        "student_ids",
        "notes",
        "initial_concession_amount",
        "initial_concession_reason",
    }
)
ALLOWED_EXECUTE_FIELDS = frozenset({"preview_id", "preview_hash", "idempotency_key", "notes"})
ALLOWED_SUPPLEMENTARY_PREVIEW_FIELDS = frozenset(
    {
        "student_id",
        "academic_year_id",
        "billing_period_id",
        "billing_period",
        "fee_head_id",
        "description",
        "amount",
        "issue_date",
        "due_date",
        "reason",
        "notes",
    }
)
ALLOWED_SUPPLEMENTARY_EXECUTE_FIELDS = frozenset(
    {"preview_id", "preview_hash", "idempotency_key", "reason", "notes"}
)
_CTRL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SUPPLEMENTARY_MAX_AMOUNT = Decimal("9999999999.99")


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


def serialize_invoice(
    r: FeeInvoiceRow,
    items: list[FeeInvoiceItemRow] | None = None,
    *,
    period_cls: dict[str, Any] | None = None,
    receipt_allocations: list[dict[str, Any]] | None = None,
    rebate_amount: Decimal = ZERO,
) -> dict[str, Any]:
    outstanding = max(ZERO, r.total_amount - r.paid_amount - r.adjusted_amount)
    bp_start = getattr(r, "billing_period_start_date", None)
    bp_end = getattr(r, "billing_period_end_date", None)
    if period_cls:
        bp_start = bp_start or period_cls.get("effective_period_start")
        bp_end = bp_end or period_cls.get("effective_period_end")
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
        "billing_period_name": getattr(r, "billing_period_name", None),
        "billing_period_type": getattr(r, "billing_period_type", None),
        "billing_period_start_date": bp_start.isoformat() if bp_start else None,
        "billing_period_end_date": bp_end.isoformat() if bp_end else None,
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
        "initial_concession_amount": money_str(r.discount_amount),
        "total_concession_and_rebates": money_str(r.discount_amount + rebate_amount),
        "net_fee_amount": money_str(r.total_amount - rebate_amount),
        "total_settled_amount": money_str(r.paid_amount + r.adjusted_amount),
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
    if period_cls is not None:
        out["period_bucket"] = period_cls["period_bucket"]
        out["is_previous_dues"] = period_cls["is_previous_dues"]
        out["is_current_month"] = period_cls["is_current_month"]
        out["is_upcoming"] = period_cls["is_upcoming"]
        out["classification_metadata_complete"] = period_cls["metadata_complete"]
    if items is not None:
        out["items"] = [serialize_invoice_item(i) for i in items]
    if receipt_allocations is not None:
        out["receipt_allocations"] = receipt_allocations
    out["gross_amount"] = money_str(r.subtotal_amount + r.fine_amount)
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
        head_repo: FeeHeadRepository | None = None,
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
        self._head_repo = head_repo or FeeHeadRepository()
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

        # Preload active obligations & active one-time heads in one bounded query across all sessions
        cur.execute(
            """
            SELECT fii.student_id::text, fii.fee_head_id::text, fii.billing_obligation_key,
                   fii.is_one_time_charge, fh.category
            FROM fee_invoice_items fii
            LEFT JOIN fee_heads fh
              ON fh.school_id = fii.school_id AND fh.id = fii.fee_head_id
            WHERE fii.school_id = %s AND fii.student_id = ANY(%s::uuid[]) AND fii.is_active_charge = TRUE;
            """,
            (school_id, sids),
        )
        active_obls: set[tuple[str, str, str]] = set()
        active_one_times: set[tuple[str, str]] = set()
        active_admission_one_time_students: set[str] = set()
        for r_sid, r_hid, r_key, r_one, r_cat in cur.fetchall():
            if r_key:
                active_obls.add((r_sid, r_hid, r_key))
            if r_one:
                active_one_times.add((r_sid, r_hid))
                if (r_cat or "").upper() == "ADMISSION":
                    active_admission_one_time_students.add(r_sid)

        # Cache fee structures per class_id
        class_cache: dict[str, tuple[Any, list[Any]]] = {}
        candidates: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        fp_parts: list[str] = [f"pol:{policy_snapshot['policy_updated_at']}"]

        for s_row in student_rows:
            sid, enr_id, cls_id, s_code, s_name, enrolled_dt = s_row[:6]
            promoted_from_id = s_row[6] if len(s_row) > 6 else None
            if cls_id not in class_cache:
                fset = self._structure_repo.get_live_set_for_class_year(
                    cur, school_id, academic_year_id, cls_id, as_of_date=issue_date,
                )
                lines = self._structure_repo.list_lines_for_set(cur, school_id, fset.id) if fset else []
                class_cache[cls_id] = (fset, lines)

            fset, struct_lines = class_cache[cls_id]
            if fset is None or not struct_lines:
                skipped.append(
                    {
                        "student_id": sid,
                        "student_code": s_code,
                        "student_name": s_name,
                        "reason": "NO_ACTIVE_FEE_STRUCTURE",
                        "message": "No active or finalized fee structure found for this student's class and session.",
                    }
                )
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
                if is_one_time and (ln.head_category or "").upper() == "ADMISSION":
                    if sid in active_admission_one_time_students or promoted_from_id is not None:
                        continue

                base_unit = asg.override_amount if (asg and asg.override_amount is not None) else ln.amount
                if is_one_time:
                    adj_unit, skip_period = to_money(base_unit, pol.rounding_mode), False
                else:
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
                skipped.append(
                    {
                        "student_id": sid,
                        "student_code": s_code,
                        "student_name": s_name,
                        "reason": "NO_NEW_CHARGES_OR_ALREADY_BILLED",
                        "message": "All applicable fees for this period are already billed, exempt, or deferred.",
                    }
                )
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
                    "academic_year_id": academic_year_id,
                    "academic_year_code": ay.year_code,
                    "class_id": cls_id,
                    "class_code": fset.class_code,
                    "class_name": fset.class_name,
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
                    "available_advance": money_str(acct.get("advance_credit")),
                    "items": planned_items,
                }
            )
            fp_parts.append(f"stu:{sid}:{enr_id}:{cls_id}")

        state_fingerprint = hashlib.sha256("|".join(sorted(set(fp_parts))).encode("utf-8")).hexdigest()
        return policy_snapshot, candidates, skipped, state_fingerprint

    def _diagnose_empty_bulk_scope(
        self,
        cur,
        *,
        school_id: str,
        ay,
        class_id: str | None,
        section_id: str | None,
    ) -> tuple[str, str, str]:
        """Determine the true backend reason for zero active enrollments in bulk scope.

        Returns (error_code, message, suggested_action) without falsely assuming promotion is pending.
        """
        cur.execute(
            """
            SELECT COUNT(*)::int
            FROM student_enrollments se
            JOIN students s ON s.school_id = se.school_id AND s.id = se.student_id
            WHERE se.school_id = %s
              AND se.academic_year_id = %s
              AND se.enrollment_status = 'ACTIVE'
              AND s.status = 'ACTIVE';
            """,
            (school_id, ay.id),
        )
        target_total_active = int((cur.fetchone() or [0])[0] or 0)

        promoted_from_this_class_elsewhere = 0
        if class_id:
            if section_id:
                cur.execute(
                    """
                    SELECT COUNT(*)::int
                    FROM student_enrollments se
                    JOIN students s ON s.school_id = se.school_id AND s.id = se.student_id
                    WHERE se.school_id = %s
                      AND se.academic_year_id = %s
                      AND se.class_id = %s
                      AND se.enrollment_status = 'ACTIVE'
                      AND s.status = 'ACTIVE';
                    """,
                    (school_id, ay.id, class_id),
                )
                class_total_active = int((cur.fetchone() or [0])[0] or 0)
                if class_total_active > 0:
                    return (
                        "NO_STUDENTS_PROMOTED_OTHER_CLASS",
                        "No students are enrolled in the selected class. Please select the appropriate class.",
                        "CHANGE_CLASS",
                    )

            cur.execute(
                """
                SELECT COUNT(DISTINCT se_new.student_id)::int
                FROM student_enrollments se_old
                JOIN academic_years ay_old
                  ON ay_old.school_id = se_old.school_id AND ay_old.id = se_old.academic_year_id
                JOIN student_enrollments se_new
                  ON se_new.school_id = se_old.school_id AND se_new.student_id = se_old.student_id
                JOIN students s
                  ON s.school_id = se_old.school_id AND s.id = se_old.student_id
                WHERE se_old.school_id = %s
                  AND ay_old.start_date < %s
                  AND se_old.class_id = %s
                  AND se_new.academic_year_id = %s
                  AND se_new.class_id <> %s
                  AND se_new.enrollment_status = 'ACTIVE'
                  AND s.status = 'ACTIVE';
                """,
                (school_id, ay.start_date, class_id, ay.id, class_id),
            )
            promoted_from_this_class_elsewhere = int((cur.fetchone() or [0])[0] or 0)

        cur.execute(
            """
            SELECT
                COUNT(*)::int AS all_unpromoted,
                COUNT(*) FILTER (
                    WHERE %s::uuid IS NOT NULL AND c_old.next_class_id = %s::uuid
                )::int AS feeder_unpromoted,
                COUNT(*) FILTER (
                    WHERE %s::uuid IS NOT NULL AND se_old.class_id = %s::uuid
                )::int AS same_class_unpromoted
            FROM student_enrollments se_old
            JOIN academic_years ay_old
              ON ay_old.school_id = se_old.school_id AND ay_old.id = se_old.academic_year_id
            JOIN students s
              ON s.school_id = se_old.school_id AND s.id = se_old.student_id
            JOIN classes c_old
              ON c_old.school_id = se_old.school_id AND c_old.id = se_old.class_id
            WHERE se_old.school_id = %s
              AND ay_old.start_date < %s
              AND se_old.enrollment_status = 'ACTIVE'
              AND s.status = 'ACTIVE'
              AND (se_old.promotion_decision IS NULL OR se_old.promotion_decision = 'HOLD')
              AND NOT EXISTS (
                  SELECT 1 FROM student_enrollments se_n
                  WHERE se_n.school_id = se_old.school_id
                    AND se_n.student_id = se_old.student_id
                    AND se_n.academic_year_id = %s
              );
            """,
            (class_id, class_id, class_id, class_id, school_id, ay.start_date, ay.id),
        )
        u_row = cur.fetchone() or (0, 0, 0)
        all_unpromoted = int(u_row[0] or 0)
        feeder_unpromoted = int(u_row[1] or 0)
        same_class_unpromoted = int(u_row[2] or 0)

        if (class_id and feeder_unpromoted > 0) or (not class_id and all_unpromoted > 0):
            return (
                "NO_STUDENTS_PENDING_PROMOTION",
                "Please complete student promotion to the new academic session before generating fee bills.",
                "GO_TO_PROMOTION",
            )
        if promoted_from_this_class_elsewhere > 0:
            return (
                "NO_STUDENTS_PROMOTED_OTHER_CLASS",
                "No students are enrolled in the selected class. Please select the appropriate class.",
                "CHANGE_CLASS",
            )
        if class_id and same_class_unpromoted > 0 and target_total_active == 0:
            return (
                "NO_STUDENTS_PENDING_PROMOTION",
                "Please complete student promotion to the new academic session before generating fee bills.",
                "GO_TO_PROMOTION",
            )
        return (
            "NO_STUDENTS_ENROLLED",
            "Please enroll students in the selected academic session and class.",
            "GO_TO_ENROLLMENT",
        )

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

        initial_concession = ZERO
        initial_concession_reason = None
        raw_initial_concession = payload.get("initial_concession_amount")
        if raw_initial_concession is not None:
            if str(actor_role or "").upper() != "TEACHER_ADMIN":
                raise ForbiddenError("Only a Teacher Admin may authorize an initial concession.", error_code="INSUFFICIENT_PERMISSION")
            initial_concession = parse_decimal(raw_initial_concession, "initial_concession_amount", min_value=Decimal("0.01"))
            initial_concession_reason = require_non_empty_str(payload.get("initial_concession_reason"), "initial_concession_reason", 500)
            if is_bulk and (payload.get("all_students") or not (payload.get("class_id") or payload.get("section_id") or payload.get("student_ids"))):
                raise ValidationError(
                    "Bulk initial concession requires explicit class, section, or selected-student scope; school-wide scope is not allowed.",
                    error_code="INITIAL_CONCESSION_REQUIRES_EXPLICIT_SCOPE",
                )

        ay_id = parse_uuid(payload.get("academic_year_id"), "academic_year_id")
        bp_id = parse_uuid(payload["billing_period_id"], "billing_period_id") if payload.get("billing_period_id") else None
        opt_heads = {parse_uuid(x, "selected_optional_head_ids[]") for x in (payload.get("selected_optional_head_ids") or [])}
        inc_freqs = {str(x).strip().upper() for x in (payload.get("include_frequencies") or [])} or None
        inst_no = int(payload["installment_no"]) if payload.get("installment_no") is not None else None

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                ay = self._session_repo.get_by_id(cur, norm_school, ay_id)
                if ay is None:
                    raise NotFoundError("Academic session not found for this school.")
                if ay.status == "CLOSED":
                    raise ConflictError("Cannot preview or generate invoices for a CLOSED session.", error_code="SESSION_CLOSED")

                bp_obj = None
                if bp_id:
                    bp_obj = self._period_repo.get_by_id(cur, norm_school, bp_id)
                    if bp_obj is None or not bp_obj.is_active or bp_obj.academic_year_id != ay_id:
                        raise ValidationError(
                            "Please configure the billing period before generating bills.",
                            error_code="BILLING_PERIOD_NOT_CONFIGURED",
                        )
                    bp_code = bp_obj.period_code
                else:
                    bp_code = require_non_empty_str(payload.get("billing_period"), "billing_period", 30).upper()
                    bp_obj = self._period_repo.get_by_code(cur, norm_school, ay_id, bp_code)

                issue_dt = parse_iso_date(payload["issue_date"], "issue_date") if payload.get("issue_date") else school_today_date()
                due_dt = (
                    parse_iso_date(payload["due_date"], "due_date")
                    if payload.get("due_date")
                    else (bp_obj.due_date if bp_obj else issue_dt)
                )
                if due_dt < issue_dt:
                    raise ValidationError("due_date cannot precede issue_date.")

                class_id: str | None = None
                sec_id: str | None = None
                all_students = False
                if is_bulk:
                    if "all_students" in payload and not isinstance(payload["all_students"], bool):
                        raise ValidationError("Field 'all_students' must be a boolean.")
                    all_students = bool(payload.get("all_students", False))
                    class_id = parse_uuid(payload["class_id"], "class_id") if payload.get("class_id") else None
                    sec_id = parse_uuid(payload["section_id"], "section_id") if payload.get("section_id") else None
                    explicit_sids = [parse_uuid(x, "student_ids[]") for x in (payload.get("student_ids") or [])]
                    if not class_id and not sec_id and not explicit_sids and not all_students:
                        raise ValidationError("Bulk preview requires class_id, section_id, student_ids, or all_students.")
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
                               s.student_code, s.full_name, se.enrolled_date, se.promoted_from_enrollment_id::text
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
                        diag_code, diag_msg, _diag_action = self._diagnose_empty_bulk_scope(
                            cur,
                            school_id=norm_school,
                            ay=ay,
                            class_id=class_id,
                            section_id=sec_id,
                        )
                        raise ValidationError(diag_msg, error_code=diag_code)
                else:
                    sid = parse_uuid(payload.get("student_id"), "student_id")
                    cur.execute(
                        """
                        SELECT se.student_id::text, se.id::text, se.class_id::text,
                               s.student_code, s.full_name, se.enrolled_date, se.promoted_from_enrollment_id::text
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
                base_candidates = json.loads(json.dumps(candidates))
                if initial_concession > ZERO:
                    for candidate in candidates:
                        if initial_concession >= Decimal(candidate["total_amount"]):
                            raise ValidationError("Initial concession must be less than every generated bill amount.", error_code="INITIAL_CONCESSION_EXCEEDS_BILL")
                        candidate["initial_concession_amount"] = money_str(initial_concession)
                        candidate["initial_concession_reason"] = initial_concession_reason
                        candidate["original_fee_amount"] = candidate["total_amount"]
                        candidate["initial_concession_total"] = money_str(Decimal(candidate["discount_amount"]) + initial_concession)
                        candidate["initial_concession_from_bill"] = money_str(initial_concession)
                        candidate["total_amount"] = money_str(Decimal(candidate["total_amount"]) - initial_concession)
                        candidate["one_time_concession_authorization"] = {"actor_id": norm_actor, "actor_role": str(actor_role).upper()}

                preview_payload = {
                    "is_bulk": is_bulk,
                    "policy_snapshot": pol_snap,
                    "state_fingerprint": state_fp,
                    "base_candidates": base_candidates,
                    "request_params": {
                        "academic_year_id": ay_id,
                        "class_id": class_id,
                        "section_id": sec_id,
                        "all_students": all_students,
                        "billing_period_id": bp_obj.id if bp_obj else None,
                        "billing_period": bp_code,
                        "issue_date": issue_dt.isoformat(),
                        "due_date": due_dt.isoformat(),
                        "selected_optional_head_ids": sorted(opt_heads),
                        "include_frequencies": sorted(inc_freqs) if inc_freqs else None,
                        "installment_no": inst_no,
                        "student_ids": [r[0] for r in student_rows],
                        "notes": str(payload["notes"]).strip()[:500] if payload.get("notes") else None,
                        "initial_concession_amount": money_str(initial_concession) if initial_concession > ZERO else None,
                        "initial_concession_reason": initial_concession_reason,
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
            "initial_concession_amount": money_str(initial_concession),
            "initial_concession_reason": initial_concession_reason,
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
                                matched_invs = [i for i in existing_invs if i.generation_batch_id == prior_batch.id]
                                loader = getattr(self._repo, "list_applied_adjustments_for_invoices", None)
                                adjustments = loader(cur, norm_school, [i.id for i in matched_invs]) if callable(loader) and matched_invs else {}
                                matched = [serialize_invoice(i, rebate_amount=sum((Decimal(e["amount"]) for e in adjustments.get(i.id, [])), ZERO)) for i in matched_invs]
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
                    if p_data.get("is_supplementary"):
                        raise ValidationError(
                            "Supplementary charge previews must use the supplementary invoice generate endpoint.",
                            error_code="INVALID_PREVIEW_TYPE",
                        )
                    if bool(p_data.get("is_bulk")) != is_bulk:
                        raise ValidationError("Preview type does not match individual vs bulk execution endpoint.")

                    candidates = p_data.get("candidates") or []
                    base_candidates = p_data.get("base_candidates") or candidates
                    if not candidates:
                        raise ValidationError("Preview contains no billable candidates.", error_code="NO_BILLABLE_CANDIDATES")

                    req_p = p_data["request_params"]
                    sids = req_p["student_ids"]
                    # Lock target student rows in deterministic UUID order to avoid deadlocks under concurrency
                    cur.execute(
                        """
                        SELECT se.student_id::text, se.id::text, se.class_id::text,
                               s.student_code, s.full_name, se.enrolled_date, se.promoted_from_enrollment_id::text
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
                    if live_fp != p_data.get("state_fingerprint") or len(live_cands) != len(base_candidates):
                        raise ConflictError(
                            "Fee structure, assignment, concession, or enrollment state changed after preview; preview again.",
                            error_code="STALE_BILLING_PREVIEW",
                        )
                    base_by_student = {base.get("student_id"): base for base in base_candidates}
                    if len(base_by_student) != len(base_candidates):
                        raise ConflictError("Bill candidates changed after preview; preview again.", error_code="STALE_BILLING_PREVIEW")
                    for live in live_cands:
                        base = base_by_student.get(live.get("student_id"))
                        if base is None or any(live.get(k) != base.get(k) for k in ("student_id", "subtotal_amount", "discount_amount", "fine_amount", "total_amount")):
                            raise ConflictError("Bill totals changed after preview; preview again.", error_code="STALE_BILLING_PREVIEW")

                    created_invoices: list[dict[str, Any]] = []
                    notes_val = extra_notes if extra_notes is not None else req_p.get("notes")
                    school_branding_snap = self._branding_svc.build_invoice_snapshot_in_cursor(cur, norm_school)

                    initial_raw = req_p.get("initial_concession_amount")
                    initial_concession_amt = Decimal(str(initial_raw)) if initial_raw else ZERO
                    initial_concession_reason = req_p.get("initial_concession_reason")
                    if initial_concession_amt > ZERO and str(actor_role).upper() != "TEACHER_ADMIN":
                        raise ForbiddenError("One-time initial concession requires Teacher Admin authorization.", error_code="INSUFFICIENT_PERMISSION")
                    for idx, cand in enumerate(live_cands):
                        if initial_concession_amt > ZERO:
                            if initial_concession_amt >= Decimal(cand["total_amount"]):
                                raise ConflictError("Initial concession amount is stale or exceeds billable amount.", error_code="STALE_BILLING_PREVIEW")
                            cand["original_fee_amount"] = cand["total_amount"]
                            cand["total_amount"] = money_str(Decimal(cand["total_amount"]) - initial_concession_amt)
                        gen_inv = self._id_gen.next_id(cur, norm_school, "INVOICE", require_active_school=True)
                        inv_idem = f"{idem}:{idx}" if idem else None
                        sub_amt = Decimal(cand["subtotal_amount"])
                        disc_amt = Decimal(cand["discount_amount"])
                        tot_amt = Decimal(cand["total_amount"])
                        total_discount_amt = to_money(disc_amt + initial_concession_amt)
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
                            discount_amount=total_discount_amt,
                            fine_amount=ZERO,
                            total_amount=tot_amt,
                            status=init_status,
                            notes=notes_val,
                            calculation_policy_snapshot={
                                **pol_snap,
                                **({
                                    "one_time_initial_concession": {
                                        "amount": money_str(initial_concession_amt),
                                        "reason": initial_concession_reason,
                                        "authorized_by": norm_actor,
                                        "authorized_role": str(actor_role).upper(),
                                    }
                                } if initial_concession_amt > ZERO else {}),
                            },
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
                                "initial_concession_amount": money_str(initial_concession_amt),
                                "initial_concession_reason": initial_concession_reason,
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

    # -- Student-Specific Supplementary Charges (Step 14.4G.17B) --
    @staticmethod
    def _clean_supp_text(raw: Any, field_name: str, *, min_len: int = 1, max_len: int = 200, required: bool = False) -> str | None:
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            if required:
                raise ValidationError(f"Field '{field_name}' is required.", error_code="MISSING_FIELD")
            return None
        if not isinstance(raw, str):
            raise ValidationError(f"Field '{field_name}' must be a string.")
        if _CTRL_CHARS_RE.search(raw):
            raise ValidationError(f"Field '{field_name}' contains invalid control characters.")
        clean = " ".join(raw.strip().split())
        if len(clean) < min_len:
            raise ValidationError(f"Field '{field_name}' must be at least {min_len} characters.")
        if len(clean) > max_len:
            raise ValidationError(f"Field '{field_name}' exceeds maximum length of {max_len}.")
        return clean

    @staticmethod
    def _supp_state_fingerprint(
        *,
        school_id: str,
        student_id: str,
        enrollment_id: str,
        class_id: str,
        academic_year_id: str,
        ay_status: str,
        period_id: str,
        fee_head_id: str,
        fee_head_code: str,
        fee_head_name: str,
        fee_head_category: str,
        fee_head_frequency: str,
        amount_str: str,
        description: str,
    ) -> str:
        raw = "|".join(
            [
                "supp",
                school_id,
                student_id,
                enrollment_id,
                class_id,
                academic_year_id,
                str(ay_status).upper(),
                period_id,
                fee_head_id,
                str(fee_head_code),
                str(fee_head_name),
                str(fee_head_category),
                str(fee_head_frequency),
                amount_str,
                description,
            ]
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _validate_supplementary_references(
        self,
        cur,
        *,
        school_id: str,
        student_id: str,
        academic_year_id: str,
        billing_period_id: str | None,
        billing_period_code: str | None,
        fee_head_id: str,
    ):
        stu = self._student_repo.get_by_id(cur, school_id, student_id)
        if stu is None:
            raise NotFoundError("Student not found for this school.")
        if stu.status != "ACTIVE":
            raise ConflictError(
                f"Cannot add supplementary charge for student with status '{stu.status}'.",
                error_code="STUDENT_NOT_ACTIVE",
            )

        ay = self._session_repo.get_by_id(cur, school_id, academic_year_id)
        if ay is None:
            raise NotFoundError("Academic session not found for this school.")
        if ay.status == "CLOSED":
            raise ConflictError(
                "Cannot add supplementary charges in a CLOSED academic session.",
                error_code="SESSION_CLOSED",
            )

        enr = self._enrollment_repo.get_for_student_year(
            cur, school_id=school_id, student_id=student_id, academic_year_id=academic_year_id
        )
        if enr is None or enr.enrollment_status != "ACTIVE":
            raise ConflictError(
                "Student does not have an ACTIVE enrollment in the selected academic session.",
                error_code="ENROLLMENT_REQUIRED",
            )

        bp_obj = None
        if billing_period_id:
            bp_obj = self._period_repo.get_by_id(cur, school_id, billing_period_id)
            if bp_obj is None or not bp_obj.is_active or bp_obj.academic_year_id != academic_year_id:
                raise ValidationError(
                    "Billing period is invalid or inactive for the target academic session.",
                    error_code="INVALID_BILLING_PERIOD",
                )
        else:
            bp_code_norm = require_non_empty_str(billing_period_code, "billing_period", 30).upper()
            bp_obj = self._period_repo.get_by_code(cur, school_id, academic_year_id, bp_code_norm)
            if bp_obj is None or not bp_obj.is_active:
                raise ValidationError(
                    "Billing period is invalid or inactive for the target academic session.",
                    error_code="INVALID_BILLING_PERIOD",
                )

        fh = self._head_repo.get_by_id(cur, school_id, fee_head_id)
        if fh is None or not fh.is_active:
            raise ValidationError(
                "Selected fee head is missing or inactive for this school.",
                error_code="INACTIVE_OR_INVALID_FEE_HEAD",
            )
        if fh.category == "ADMISSION":
            raise ValidationError(
                "Admission fee heads are not eligible for supplementary additional charges.",
                error_code="INELIGIBLE_FEE_HEAD",
            )
        return stu, ay, enr, bp_obj, fh

    def preview_supplementary_charge(
        self,
        *,
        school_id: str,
        payload: dict[str, Any],
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Validate & preview a student-specific supplementary charge without creating billing records."""
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_SUPPLEMENTARY_PREVIEW_FIELDS, "supplementary_charge_preview")

        sid = parse_uuid(payload.get("student_id"), "student_id")
        ay_id = parse_uuid(payload.get("academic_year_id"), "academic_year_id")
        fh_id = parse_uuid(payload.get("fee_head_id"), "fee_head_id")
        bp_id = parse_uuid(payload["billing_period_id"], "billing_period_id") if payload.get("billing_period_id") else None
        bp_code_arg = payload.get("billing_period") if not bp_id else None
        if not bp_id and not (isinstance(bp_code_arg, str) and bp_code_arg.strip()):
            raise ValidationError("Either 'billing_period_id' or 'billing_period' is required.", error_code="MISSING_FIELD")

        amount = parse_decimal(
            payload.get("amount"),
            "amount",
            min_value=Decimal("0.01"),
            max_value=_SUPPLEMENTARY_MAX_AMOUNT,
        )
        description = self._clean_supp_text(payload.get("description"), "description", min_len=3, max_len=200, required=True)
        reason = self._clean_supp_text(payload.get("reason"), "reason", min_len=1, max_len=400, required=False)
        notes = self._clean_supp_text(payload.get("notes"), "notes", min_len=1, max_len=500, required=False)

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                stu, ay, enr, bp_obj, fh = self._validate_supplementary_references(
                    cur,
                    school_id=norm_school,
                    student_id=sid,
                    academic_year_id=ay_id,
                    billing_period_id=bp_id,
                    billing_period_code=bp_code_arg,
                    fee_head_id=fh_id,
                )

                issue_dt = (
                    parse_iso_date(payload["issue_date"], "issue_date")
                    if payload.get("issue_date")
                    else school_today_date()
                )
                if payload.get("due_date"):
                    due_dt = parse_iso_date(payload["due_date"], "due_date")
                else:
                    due_dt = bp_obj.due_date if (bp_obj.due_date and bp_obj.due_date >= issue_dt) else issue_dt
                if due_dt < issue_dt:
                    raise ValidationError("due_date cannot precede issue_date.")

                acct = self._repo.get_student_account_summary(
                    cur, school_id=norm_school, student_id=sid, current_year_id=ay_id
                )
                period_invs = self._repo.list_invoices(
                    cur, norm_school, student_id=sid, academic_year_id=ay_id, billing_period=bp_obj.period_code, limit=100, offset=0
                )
                existing_period_out = sum(
                    (max(ZERO, i.total_amount - i.paid_amount - i.adjusted_amount) for i in period_invs if i.status != "VOID"),
                    ZERO,
                )
                existing_total_out = acct["total_outstanding"]
                revised_period_out = existing_period_out + amount
                revised_total_out = existing_total_out + amount

                amt_str = money_str(amount)
                state_fp = self._supp_state_fingerprint(
                    school_id=norm_school,
                    student_id=sid,
                    enrollment_id=enr.id,
                    class_id=enr.class_id,
                    academic_year_id=ay_id,
                    ay_status=ay.status,
                    period_id=bp_obj.id,
                    fee_head_id=fh.id,
                    fee_head_code=fh.head_code,
                    fee_head_name=fh.name,
                    fee_head_category=fh.category,
                    fee_head_frequency=fh.frequency,
                    amount_str=amt_str,
                    description=description,
                )
                cand_summary = {
                    "student_id": sid,
                    "student_code": stu.student_code,
                    "admission_no": stu.admission_no,
                    "student_name": stu.full_name,
                    "enrollment_id": enr.id,
                    "class_id": enr.class_id,
                    "class_code": enr.class_code,
                    "class_name": enr.class_name,
                    "section_name": enr.section_name,
                    "roll_no": enr.roll_no,
                    "academic_year_id": ay_id,
                    "academic_year_code": ay.year_code,
                    "billing_period_id": bp_obj.id,
                    "billing_period": bp_obj.period_code,
                    "billing_period_name": bp_obj.name,
                    "fee_head_id": fh.id,
                    "fee_head_code": fh.head_code,
                    "fee_head_name": fh.name,
                    "fee_head_category": fh.category,
                    "fee_head_frequency": fh.frequency,
                    "description": description,
                    "amount": amt_str,
                    "reason": reason,
                    "notes": notes,
                    "issue_date": issue_dt.isoformat(),
                    "due_date": due_dt.isoformat(),
                }
                preview_hash = hashlib.sha256(
                    json.dumps(
                        {
                            "is_supplementary": True,
                            "state_fingerprint": state_fp,
                            "issue_date": issue_dt.isoformat(),
                            "due_date": due_dt.isoformat(),
                        },
                        sort_keys=True,
                        separators=(",", ":"),
                    ).encode("utf-8")
                ).hexdigest()

                preview_payload = {
                    "is_supplementary": True,
                    "is_bulk": False,
                    "state_fingerprint": state_fp,
                    "request_params": {
                        "student_id": sid,
                        "student_ids": [sid],
                        "academic_year_id": ay_id,
                        "billing_period_id": bp_obj.id,
                        "billing_period": bp_obj.period_code,
                        "fee_head_id": fh.id,
                        "description": description,
                        "amount": amt_str,
                        "reason": reason,
                        "notes": notes,
                        "issue_date": issue_dt.isoformat(),
                        "due_date": due_dt.isoformat(),
                    },
                    "candidate": cand_summary,
                }
                expires_at = datetime.now(timezone.utc) + timedelta(seconds=self._preview_ttl)
                batch = self._repo.create_batch(
                    cur,
                    school_id=norm_school,
                    academic_year_id=ay_id,
                    class_id=enr.class_id,
                    billing_period=bp_obj.period_code,
                    billing_period_id=bp_obj.id,
                    preview_hash=preview_hash,
                    preview_payload=preview_payload,
                    preview_expires_at=expires_at,
                    created_by=norm_actor,
                )
                obl_key = canonical_supplementary_obligation_key(
                    billing_period_code=bp_obj.period_code,
                    preview_batch_id=batch.id,
                )
                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=norm_school,
                    actor_user_id=norm_actor,
                    actor_user_code=actor_code,
                    actor_role=actor_role,
                    action="SUPPLEMENTARY_CHARGE_PREVIEWED",
                    category="BILLING",
                    result="SUCCESS",
                    severity="INFO",
                    entity_type="INVOICE_PREVIEW_BATCH",
                    entity_id=batch.id,
                    entity_code=bp_obj.period_code,
                    details={
                        "student_id": sid,
                        "fee_head_id": fh.id,
                        "fee_head_code": fh.head_code,
                        "amount": amt_str,
                        "billing_obligation_key": obl_key,
                    },
                    ip_address=ip_address,
                    request_id=request_id,
                )

        return {
            "preview_id": batch.id,
            "preview_hash": batch.preview_hash,
            "preview_expires_at": batch.preview_expires_at.isoformat(),
            "billing_obligation_key": obl_key,
            "student": {
                "student_id": sid,
                "student_code": stu.student_code,
                "admission_no": stu.admission_no,
                "full_name": stu.full_name,
                "class_name": enr.class_name,
                "class_code": enr.class_code,
                "section_name": enr.section_name,
                "roll_no": enr.roll_no,
            },
            "academic_year_id": ay_id,
            "academic_year_code": ay.year_code,
            "billing_period_id": bp_obj.id,
            "billing_period": bp_obj.period_code,
            "billing_period_name": bp_obj.name,
            "fee_head": {
                "id": fh.id,
                "head_code": fh.head_code,
                "name": fh.name,
                "category": fh.category,
                "frequency": fh.frequency,
            },
            "description": description,
            "amount": amt_str,
            "reason": reason,
            "issue_date": issue_dt.isoformat(),
            "due_date": due_dt.isoformat(),
            "existing_period_outstanding": money_str(existing_period_out),
            "additional_charge_amount": amt_str,
            "revised_period_outstanding": money_str(revised_period_out),
            "existing_total_outstanding": money_str(existing_total_out),
            "revised_total_outstanding": money_str(revised_total_out),
            "available_advance": money_str(acct.get("advance_credit")),
        }

    def execute_supplementary_charge(
        self,
        *,
        school_id: str,
        payload: dict[str, Any],
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Atomically create a separate supplementary invoice and ledger debit from a valid preview."""
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_SUPPLEMENTARY_EXECUTE_FIELDS, "supplementary_charge_generate")

        preview_id = parse_uuid(payload.get("preview_id"), "preview_id")
        preview_hash = require_non_empty_str(payload.get("preview_hash"), "preview_hash", 64).lower()
        idem = require_non_empty_str(payload.get("idempotency_key"), "idempotency_key", 120)
        if _CTRL_CHARS_RE.search(idem):
            raise ValidationError("Field 'idempotency_key' contains invalid control characters.")
        extra_reason = self._clean_supp_text(payload.get("reason"), "reason", min_len=1, max_len=400, required=False)
        extra_notes = self._clean_supp_text(payload.get("notes"), "notes", min_len=1, max_len=500, required=False)

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    prior_batch = self._repo.get_batch_by_idempotency(cur, norm_school, idem)
                    if prior_batch is not None:
                        if prior_batch.created_by != norm_actor:
                            raise ForbiddenError(
                                "Idempotency key belongs to another actor.",
                                error_code="IDEMPOTENCY_ACTOR_MISMATCH",
                            )
                        if (
                            prior_batch.id == preview_id
                            and prior_batch.preview_hash == preview_hash
                            and bool((prior_batch.preview_payload or {}).get("is_supplementary"))
                        ):
                            existing_invs = self._repo.list_invoices(
                                cur, norm_school, billing_period=prior_batch.billing_period, limit=100, offset=0
                            )
                            matched_inv = next(
                                (i for i in existing_invs if i.generation_batch_id == prior_batch.id),
                                None,
                            )
                            if matched_inv is not None:
                                inv_items = self._repo.list_invoice_items(cur, norm_school, matched_inv.id)
                                loader = getattr(self._repo, "list_applied_adjustments_for_invoices", None)
                                adjustments = loader(cur, norm_school, [matched_inv.id]) if callable(loader) else {}
                                rebate_amount = sum((Decimal(e["amount"]) for e in adjustments.get(matched_inv.id, [])), ZERO)
                                serialized = serialize_invoice(matched_inv, inv_items, rebate_amount=rebate_amount)
                                return {
                                    "idempotent_replay": True,
                                    "batch_id": prior_batch.id,
                                    "generated_count": 1,
                                    "invoice": serialized,
                                    "invoices": [serialized],
                                }
                        raise ConflictError(
                            "Idempotency key already used for a different supplementary billing request.",
                            error_code="IDEMPOTENCY_CONFLICT",
                        )

                    batch = self._repo.get_batch_by_id(cur, norm_school, preview_id, for_update=True)
                    if batch is None:
                        raise NotFoundError("Supplementary charge preview not found for this school.")
                    if batch.created_by != norm_actor:
                        raise ForbiddenError(
                            "Supplementary charge preview belongs to another user.",
                            error_code="PREVIEW_ACTOR_MISMATCH",
                        )
                    p_data = batch.preview_payload or {}
                    if not p_data.get("is_supplementary"):
                        raise ValidationError(
                            "Regular billing previews cannot be executed via the supplementary charge endpoint.",
                            error_code="INVALID_PREVIEW_TYPE",
                        )
                    if batch.status != "PREVIEWED":
                        raise ConflictError(
                            f"Supplementary charge preview '{batch.id}' has already been executed (status: {batch.status}).",
                            error_code="PREVIEW_ALREADY_EXECUTED",
                        )
                    if batch.preview_hash != preview_hash:
                        raise ConflictError(
                            "Preview hash mismatch (stale or modified preview).",
                            error_code="STALE_BILLING_PREVIEW",
                        )
                    if batch.preview_expires_at < datetime.now(timezone.utc):
                        raise ConflictError(
                            "Supplementary charge preview has expired; please preview again.",
                            error_code="EXPIRED_BILLING_PREVIEW",
                        )

                    req_p = p_data["request_params"]
                    sid = req_p["student_id"]
                    ay_id = req_p["academic_year_id"]
                    bp_id = req_p["billing_period_id"]
                    fh_id = req_p["fee_head_id"]
                    desc = req_p["description"]
                    amt = Decimal(str(req_p["amount"]))

                    # Lock student row in consistent order before ledger/invoice creation
                    cur.execute(
                        "SELECT id::text FROM students WHERE school_id = %s AND id = %s FOR UPDATE;",
                        (norm_school, sid),
                    )
                    if cur.fetchone() is None:
                        raise NotFoundError("Student not found for this school.")

                    stu, ay, enr, bp_obj, fh = self._validate_supplementary_references(
                        cur,
                        school_id=norm_school,
                        student_id=sid,
                        academic_year_id=ay_id,
                        billing_period_id=bp_id,
                        billing_period_code=req_p.get("billing_period"),
                        fee_head_id=fh_id,
                    )
                    live_fp = self._supp_state_fingerprint(
                        school_id=norm_school,
                        student_id=sid,
                        enrollment_id=enr.id,
                        class_id=enr.class_id,
                        academic_year_id=ay_id,
                        ay_status=ay.status,
                        period_id=bp_obj.id,
                        fee_head_id=fh.id,
                        fee_head_code=fh.head_code,
                        fee_head_name=fh.name,
                        fee_head_category=fh.category,
                        fee_head_frequency=fh.frequency,
                        amount_str=money_str(amt),
                        description=desc,
                    )
                    if live_fp != p_data.get("state_fingerprint"):
                        raise ConflictError(
                            "Student enrollment, academic session, billing period, or fee head changed after preview; preview again.",
                            error_code="STALE_BILLING_PREVIEW",
                        )

                    obl_key = canonical_supplementary_obligation_key(
                        billing_period_code=bp_obj.period_code,
                        preview_batch_id=batch.id,
                    )
                    acct = self._repo.get_student_account_summary(
                        cur, school_id=norm_school, student_id=sid, current_year_id=ay_id
                    )
                    eff_reason = extra_reason if extra_reason is not None else req_p.get("reason")
                    eff_notes = extra_notes if extra_notes is not None else req_p.get("notes")
                    notes_parts = [f"Additional Charge: {desc}"]
                    if eff_reason:
                        notes_parts.append(f"Reason: {eff_reason}")
                    if eff_notes:
                        notes_parts.append(eff_notes)
                    inv_notes = " | ".join(notes_parts)[:500]

                    now_iso = datetime.now(timezone.utc).isoformat()
                    gen_inv = self._id_gen.next_id(cur, norm_school, "INVOICE", require_active_school=True)
                    school_branding_snap = self._branding_svc.build_invoice_snapshot_in_cursor(cur, norm_school)
                    calc_policy_snap = {
                        "charge_type": "SUPPLEMENTARY_STUDENT_CHARGE",
                        "preview_batch_id": batch.id,
                        "reason": eff_reason,
                        "created_by_actor_id": norm_actor,
                        "created_by_role": actor_role,
                        "created_by_code": actor_code,
                        "issued_at": now_iso,
                    }

                    inv = self._repo.create_invoice(
                        cur,
                        school_id=norm_school,
                        invoice_no=gen_inv.business_id,
                        student_id=sid,
                        academic_year_id=ay_id,
                        enrollment_id=enr.id,
                        billing_period=bp_obj.period_code,
                        billing_period_id=bp_obj.id,
                        structure_set_id=None,
                        generation_batch_id=batch.id,
                        idempotency_key=f"{idem}:0",
                        issue_date=parse_iso_date(req_p["issue_date"], "issue_date"),
                        due_date=parse_iso_date(req_p["due_date"], "due_date"),
                        subtotal_amount=amt,
                        discount_amount=ZERO,
                        fine_amount=ZERO,
                        total_amount=amt,
                        status="ISSUED",
                        notes=inv_notes,
                        calculation_policy_snapshot=calc_policy_snap,
                        previous_outstanding_snapshot=acct["total_outstanding"],
                        created_by=norm_actor,
                        branding_snapshot=school_branding_snap,
                    )
                    item_row = self._repo.insert_invoice_item(
                        cur,
                        school_id=norm_school,
                        invoice_id=inv.id,
                        fee_head_id=fh.id,
                        fee_head_code=fh.head_code,
                        fee_head_name=fh.name,
                        fee_frequency=fh.frequency,
                        description=desc,
                        quantity=1,
                        unit_amount=amt,
                        discount_amount=ZERO,
                        net_amount=amt,
                        billing_obligation_key=obl_key,
                        is_one_time_charge=False,
                        source_structure_id=None,
                        source_structure_set_id=None,
                        source_assignment_id=None,
                        concession_snapshot=[],
                        calculation_snapshot={
                            "charge_type": "SUPPLEMENTARY_STUDENT_CHARGE",
                            "preview_batch_id": batch.id,
                            "reason": eff_reason,
                            "created_by_actor_id": norm_actor,
                            "created_by_role": actor_role,
                            "issued_at": now_iso,
                        },
                    )
                    self._repo.append_ledger_entry(
                        cur,
                        school_id=norm_school,
                        student_id=sid,
                        academic_year_id=ay_id,
                        entry_type="INVOICE_CHARGE",
                        direction="DEBIT",
                        amount=amt,
                        reference_type="INVOICE",
                        reference_id=inv.id,
                        reference_code=inv.invoice_no,
                        description=f"Supplementary Charge {inv.invoice_no} ({bp_obj.period_code}): {desc}",
                        posted_by=norm_actor,
                    )
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action="SUPPLEMENTARY_CHARGE_ISSUED",
                        category="BILLING",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="INVOICE",
                        entity_id=inv.id,
                        entity_code=inv.invoice_no,
                        details={
                            "student_id": sid,
                            "student_code": stu.student_code,
                            "billing_period": bp_obj.period_code,
                            "fee_head_id": fh.id,
                            "fee_head_code": fh.head_code,
                            "amount": money_str(amt),
                            "description": desc,
                            "reason": eff_reason,
                            "billing_obligation_key": obl_key,
                            "actor_role": actor_role,
                            "issued_at": now_iso,
                        },
                        ip_address=ip_address,
                        request_id=request_id,
                    )
                    done_batch = self._repo.complete_batch(
                        cur,
                        school_id=norm_school,
                        batch_id=batch.id,
                        idempotency_key=idem,
                        status="EXECUTED",
                        generated_count=1,
                        skipped_count=0,
                    )
                    serialized_inv = serialize_invoice(inv, [item_row])
        except psycopg2.Error as exc:
            raise _map_invoice_db_error(exc) from exc

        return {
            "idempotent_replay": False,
            "batch_id": done_batch.id,
            "generated_count": 1,
            "invoice": serialized_inv,
            "invoices": [serialized_inv],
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
                loader = getattr(self._repo, "list_applied_adjustments_for_invoices", None)
                adjustments = loader(cur, norm_school, [r.id for r in rows]) if callable(loader) and rows else {}
        return [serialize_invoice(r, rebate_amount=sum((Decimal(e["amount"]) for e in adjustments.get(r.id, [])), ZERO)) for r in rows]

    def get_invoice(self, *, school_id: str, invoice_id: str) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_iid = parse_uuid(invoice_id, "invoice_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                inv = self._repo.get_invoice_by_id(cur, norm_school, norm_iid)
                if inv is None:
                    raise NotFoundError("Invoice not found for this school.")
                items = self._repo.list_invoice_items(cur, norm_school, norm_iid)
                loader = getattr(self._repo, "list_applied_adjustments_for_invoices", None)
                adjustments = loader(cur, norm_school, [norm_iid]) if callable(loader) else {}
        rebate_amount = sum((Decimal(e["amount"]) for e in adjustments.get(norm_iid, [])), ZERO)
        return serialize_invoice(inv, items, rebate_amount=rebate_amount)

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

    def get_student_statement(
        self,
        *,
        school_id: str,
        student_id: str,
        academic_year_id: str | None = None,
        minimal: bool = False,
        all_sessions: bool = False,
        from_date: str | None = None,
        to_date: str | None = None,
        include_items: bool = False,
        as_of_date: date | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_sid = parse_uuid(student_id, "student_id")
        from_dt = parse_iso_date(from_date, "from_date") if from_date else None
        to_dt = parse_iso_date(to_date, "to_date") if to_date else None
        if from_dt and to_dt and from_dt > to_dt:
            raise ValidationError("Field 'from_date' cannot exceed 'to_date'.")
        explicit_ay = parse_uuid(academic_year_id, "academic_year_id") if (academic_year_id and not all_sessions) else None
        eff_date = as_of_date or school_today_date()

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                stu = self._student_repo.get_by_id(cur, norm_school, norm_sid)
                if stu is None:
                    raise NotFoundError("Student not found for this school.")
                target_ay = explicit_ay
                cur_ay = self._session_repo.get_current(cur, norm_school)
                if target_ay is None:
                    target_ay = cur_ay.id if cur_ay else None
                cur_ay_start = getattr(cur_ay, "start_date", None) if cur_ay else None

                summary = self._repo.get_student_account_summary(
                    cur, school_id=norm_school, student_id=norm_sid, current_year_id=target_ay,
                )
                inv_limit = 200 if (all_sessions or from_dt or to_dt) else 100
                invs = self._repo.list_invoices(
                    cur,
                    norm_school,
                    student_id=norm_sid,
                    academic_year_id=explicit_ay,
                    limit=inv_limit,
                    offset=0,
                )
                if from_dt or to_dt:
                    invs = [
                        i for i in invs
                        if (not from_dt or (i.issue_date and i.issue_date >= from_dt))
                        and (not to_dt or (i.issue_date and i.issue_date <= to_dt))
                    ]
                cls_loader = getattr(self._repo, "list_non_void_invoice_classification_rows", None)
                if callable(cls_loader):
                    cls_rows = cls_loader(cur, norm_school, norm_sid)
                else:
                    cls_rows = [
                        {
                            "academic_year_id": i.academic_year_id,
                            "academic_year_start_date": getattr(i, "academic_year_start_date", None),
                            "academic_year_end_date": getattr(i, "academic_year_end_date", None),
                            "academic_year_status": getattr(i, "academic_year_status", None),
                            "billing_period": i.billing_period,
                            "period_start_date": getattr(i, "billing_period_start_date", None),
                            "period_end_date": getattr(i, "billing_period_end_date", None),
                            "remaining_amount": max(ZERO, i.total_amount - i.paid_amount - i.adjusted_amount),
                        }
                        for i in invs
                        if i.status != "VOID" and (i.total_amount - i.paid_amount - i.adjusted_amount) > ZERO
                    ]
                breakdown = summarize_classified_invoices(
                    cls_rows,
                    as_of_date=eff_date,
                    current_year_id=target_ay,
                    current_year_start_date=cur_ay_start,
                )
                items_by_inv: dict[str, list] = {}
                if include_items and invs:
                    for i in invs:
                        items_by_inv[i.id] = self._repo.list_invoice_items(cur, norm_school, i.id)
                rec_alloc_loader = getattr(self._repo, "list_receipt_allocations_for_invoices", None)
                receipts_by_inv: dict[str, list[dict[str, Any]]] = (
                    rec_alloc_loader(cur, norm_school, [i.id for i in invs])
                    if (callable(rec_alloc_loader) and invs)
                    else {}
                )
                adjustment_loader = getattr(self._repo, "list_applied_adjustments_for_invoices", None)
                adjustments_by_inv = (
                    adjustment_loader(cur, norm_school, [i.id for i in invs])
                    if callable(adjustment_loader) and invs else {}
                )

                ledger_limit = 200 if (all_sessions or from_dt or to_dt) else 100
                cur.execute(
                    """
                    SELECT l.id::text, l.academic_year_id::text, l.entry_type, l.direction,
                           l.amount, l.balance_after, l.reference_type, l.reference_code,
                           l.description, l.posted_at
                    FROM student_fee_ledger l
                    WHERE l.school_id = %s AND l.student_id = %s
                      AND (%s::uuid IS NULL OR l.academic_year_id = %s::uuid)
                      AND (%s::date IS NULL OR l.posted_at::date >= %s::date)
                      AND (%s::date IS NULL OR l.posted_at::date <= %s::date)
                    ORDER BY l.posted_at DESC, l.created_at DESC
                    LIMIT %s;
                    """,
                    (norm_school, norm_sid, explicit_ay, explicit_ay, from_dt, from_dt, to_dt, to_dt, ledger_limit),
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

        invs_sorted = sorted(
            invs,
            key=lambda i: (
                getattr(i, "billing_period_start_date", None)
                or getattr(i, "academic_year_start_date", None)
                or i.issue_date
                or date(1900, 1, 1),
                str(i.billing_period or ""),
                i.issue_date or date(1900, 1, 1),
                str(i.invoice_no or ""),
            ),
        )
        non_void = [i for i in invs_sorted if i.status != "VOID"]
        filt_gross = sum((i.subtotal_amount + i.fine_amount for i in non_void), ZERO)
        filt_disc = sum((i.discount_amount for i in non_void), ZERO)
        filt_rebates = sum((Decimal(e["amount"]) for i in non_void for e in adjustments_by_inv.get(i.id, [])), ZERO)
        filt_billed = sum((i.total_amount for i in non_void), ZERO)
        filt_paid = sum((i.paid_amount for i in non_void), ZERO)
        filt_adj = sum((i.adjusted_amount for i in non_void), ZERO)
        filt_settled = filt_paid + filt_adj
        filt_out = sum((max(ZERO, i.total_amount - i.paid_amount - i.adjusted_amount) for i in non_void), ZERO)

        summary_out = {k: money_str(v) for k, v in summary.items()}
        summary_out.update(
            {
                "previous_dues_outstanding": money_str(breakdown["previous_dues_outstanding"]),
                "current_month_outstanding": money_str(breakdown["current_month_outstanding"]),
                "total_payable_outstanding": money_str(breakdown["total_payable_outstanding"]),
                "upcoming_outstanding": money_str(breakdown["upcoming_outstanding"]),
                "unclassified_outstanding": money_str(breakdown["unclassified_outstanding"]),
                "classification_complete": bool(breakdown["classification_complete"]),
            }
        )

        serialized_invs = []
        for i in invs_sorted:
            inv_cls = (
                classify_invoice_period(
                    as_of_date=eff_date,
                    academic_year_id=i.academic_year_id,
                    current_year_id=target_ay,
                    current_year_start_date=cur_ay_start,
                    academic_year_start_date=getattr(i, "academic_year_start_date", None),
                    academic_year_end_date=getattr(i, "academic_year_end_date", None),
                    academic_year_status=getattr(i, "academic_year_status", None),
                    billing_period=i.billing_period,
                    period_start_date=getattr(i, "billing_period_start_date", None),
                    period_end_date=getattr(i, "billing_period_end_date", None),
                )
                if i.status != "VOID"
                else None
            )
            serialized_inv = serialize_invoice(
                    i,
                    items_by_inv.get(i.id) if include_items else None,
                    period_cls=inv_cls,
                    receipt_allocations=receipts_by_inv.get(i.id) if receipts_by_inv else None,
                )
            serialized_inv["initial_concession_amount"] = money_str(i.discount_amount)
            serialized_inv["applied_rebates"] = adjustments_by_inv.get(i.id, [])
            rebate_amount = sum((Decimal(e["amount"]) for e in adjustments_by_inv.get(i.id, [])), ZERO)
            serialized_inv["rebate_amount"] = money_str(rebate_amount)
            serialized_inv["total_concession_and_rebates"] = money_str(i.discount_amount + rebate_amount)
            serialized_inv["net_fee_amount"] = money_str(i.total_amount - rebate_amount)
            serialized_invs.append(serialized_inv)

        out: dict[str, Any] = {
            "student": {
                "id": stu.id,
                "student_code": stu.student_code,
                "admission_no": getattr(stu, "admission_no", None),
                "admission_date": stu.admission_date.isoformat() if getattr(stu, "admission_date", None) else None,
                "full_name": stu.full_name,
                "status": stu.status,
            },
            "as_of_date": eff_date.isoformat(),
            "current_academic_year_id": target_ay,
            "summary": summary_out,
            "filtered_summary": {
                "invoice_count": len(non_void),
                "gross_demand": money_str(filt_gross),
                "total_concessions": money_str(filt_disc + filt_rebates),
                "net_demand": money_str(filt_billed - filt_rebates),
                "billed_amount": money_str(filt_billed),
                "paid_amount": money_str(filt_paid),
                "adjusted_amount": money_str(filt_adj),
                "settled_amount": money_str(filt_settled),
                "outstanding_amount": money_str(filt_out),
            },
            "filters": {
                "academic_year_id": explicit_ay,
                "all_sessions": bool(all_sessions),
                "from_date": from_dt.isoformat() if from_dt else None,
                "to_date": to_dt.isoformat() if to_dt else None,
                "include_items": bool(include_items),
            },
            "invoices": serialized_invs,
        }
        if not minimal:
            out["ledger"] = ledger
        return out

    def check_billing_prerequisites(
        self,
        *,
        school_id: str,
        academic_year_id: str,
        class_id: str | None = None,
        section_id: str | None = None,
        billing_period_id: str | None = None,
        as_of_date: str | None = None,
    ) -> dict[str, Any]:
        """Inspect readiness prerequisites for billing in a session/class without mutating state."""
        norm_school = parse_uuid(school_id, "school_id")
        ay_id = parse_uuid(academic_year_id, "academic_year_id")
        cls_id = parse_uuid(class_id, "class_id") if class_id else None
        sec_id = parse_uuid(section_id, "section_id") if section_id else None
        bp_id = parse_uuid(billing_period_id, "billing_period_id") if billing_period_id else None
        eff_date = parse_iso_date(as_of_date, "as_of_date") if as_of_date else school_today_date()

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                ay = self._session_repo.get_by_id(cur, norm_school, ay_id)
                if ay is None:
                    raise NotFoundError("Academic session not found for this school.")

                cls_obj = self._class_repo.get_by_id(cur, norm_school, cls_id) if cls_id else None
                if cls_id and cls_obj is None:
                    raise NotFoundError("Class not found for this school.")

                sec_obj = None
                if sec_id:
                    cur.execute(
                        "SELECT id::text, name, class_id::text FROM sections WHERE school_id = %s AND id = %s;",
                        (norm_school, sec_id),
                    )
                    sr = cur.fetchone()
                    if sr is None:
                        raise NotFoundError("Section not found for this school.")
                    sec_obj = {"id": sr[0], "name": sr[1], "class_id": sr[2]}

                clauses = [
                    "se.school_id = %s",
                    "se.academic_year_id = %s",
                    "se.enrollment_status = 'ACTIVE'",
                    "s.status = 'ACTIVE'",
                ]
                params: list[Any] = [norm_school, ay_id]
                if cls_id:
                    clauses.append("se.class_id = %s")
                    params.append(cls_id)
                if sec_id:
                    clauses.append("se.section_id = %s")
                    params.append(sec_id)
                cur.execute(
                    f"""
                    SELECT COUNT(*)::int
                    FROM student_enrollments se
                    JOIN students s ON s.school_id = se.school_id AND s.id = se.student_id
                    WHERE {' AND '.join(clauses)};
                    """,
                    tuple(params),
                )
                eligible_count = int((cur.fetchone() or [0])[0] or 0)

                cur.execute(
                    """
                    SELECT COUNT(*)::int
                    FROM billing_periods
                    WHERE school_id = %s AND academic_year_id = %s AND is_active = TRUE;
                    """,
                    (norm_school, ay_id),
                )
                period_count = int((cur.fetchone() or [0])[0] or 0)

                valid_bp = period_count > 0
                if bp_id:
                    bp_row = self._period_repo.get_by_id(cur, norm_school, bp_id)
                    valid_bp = bool(bp_row and bp_row.is_active and bp_row.academic_year_id == ay_id)

                pol = self._policy_repo.get_by_school(cur, norm_school)
                policy_ok = pol is not None

                fee_structure_ok = False
                if cls_id:
                    fset = self._structure_repo.get_live_set_for_class_year(
                        cur, norm_school, ay_id, cls_id, as_of_date=eff_date,
                    )
                    lines = self._structure_repo.list_lines_for_set(cur, norm_school, fset.id) if fset else []
                    fee_structure_ok = bool(fset and lines)
                else:
                    cur.execute(
                        """
                        SELECT COUNT(DISTINCT fs.class_id)::int
                        FROM fee_structure_sets fs
                        WHERE fs.school_id = %s
                          AND fs.academic_year_id = %s
                          AND fs.status IN ('FINALIZED', 'ACTIVE');
                        """,
                        (norm_school, ay_id),
                    )
                    fee_structure_ok = int((cur.fetchone() or [0])[0] or 0) > 0

                status = "READY"
                warning_code: str | None = None
                action: str | None = None
                message = f"{eligible_count} active enrolled student(s) ready for bill preview."

                if ay.status == "CLOSED":
                    status = "SESSION_CLOSED"
                    warning_code = "SESSION_CLOSED"
                    message = "Cannot preview or generate invoices for a CLOSED session."
                elif not policy_ok:
                    status = "MISSING_BILLING_POLICY"
                    warning_code = "BILLING_POLICY_NOT_CONFIGURED"
                    action = "CONFIGURE_BILLING_POLICY"
                    message = "Save your School Billing Policy under Billing Setup above first."
                elif period_count == 0 or not valid_bp:
                    status = "MISSING_BILLING_PERIOD"
                    warning_code = "BILLING_PERIOD_NOT_CONFIGURED"
                    action = "CONFIGURE_BILLING_PERIOD"
                    message = "Please configure the billing period before generating bills."
                elif eligible_count == 0:
                    diag_code, diag_msg, diag_act = self._diagnose_empty_bulk_scope(
                        cur,
                        school_id=norm_school,
                        ay=ay,
                        class_id=cls_id,
                        section_id=sec_id,
                    )
                    status = diag_code
                    warning_code = diag_code
                    message = diag_msg
                    action = diag_act
                elif not fee_structure_ok:
                    status = "MISSING_FEE_STRUCTURE"
                    warning_code = "NO_ACTIVE_FEE_STRUCTURE"
                    action = "CONFIGURE_FEE_STRUCTURE"
                    message = "Please configure the fee structure for the selected class and academic session."

        return {
            "academic_year": {
                "id": ay.id,
                "year_code": ay.year_code,
                "name": ay.name,
                "status": ay.status,
            },
            "class": (
                {"id": cls_obj.id, "class_code": cls_obj.class_code, "name": cls_obj.name}
                if cls_obj
                else None
            ),
            "section": sec_obj,
            "eligible_student_count": eligible_count,
            "billing_period_count": period_count,
            "billing_policy_configured": policy_ok,
            "fee_structure_configured": fee_structure_ok,
            "status": status,
            "warning_code": warning_code,
            "message": message,
            "action": action,
        }
