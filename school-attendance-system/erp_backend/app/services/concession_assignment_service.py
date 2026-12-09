"""Student Fee Assignment & Concession Approval Service (Step 8C)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import psycopg2

from app.database.pool import DatabaseManager, sanitize_db_error
from app.repositories.academic_session_repository import AcademicSessionRepository
from app.repositories.audit_repository import AuditRepository
from app.repositories.enrollment_repository import EnrollmentRepository
from app.repositories.fee_config_repository import FeeHeadRepository
from app.repositories.student_fee_repository import (
    ConcessionRepository,
    ConcessionRow,
    StudentFeeAssignmentRepository,
    StudentFeeAssignmentRow,
)
from app.repositories.student_repository import StudentRepository
from app.services.academic_helpers import parse_iso_date, validate_allowed_fields
from app.services.billing_math import money_str, parse_decimal
from app.services.student_profile_helpers import parse_bool_flag
from app.utils.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.utils.validators import parse_uuid, require_non_empty_str

VALID_ASSIGNMENT_TYPES = frozenset({"DEFAULT", "OPT_IN", "OVERRIDE", "EXEMPT"})
VALID_CONCESSION_CATEGORIES = frozenset({"SCHOLARSHIP", "SIBLING", "STAFF_CHILD", "SPECIAL", "EXEMPTION", "GENERAL"})
VALID_DISCOUNT_TYPES = frozenset({"FIXED", "PERCENTAGE"})

ALLOWED_ASSIGNMENT_CREATE = frozenset(
    {
        "student_id",
        "academic_year_id",
        "enrollment_id",
        "fee_head_id",
        "assignment_type",
        "override_amount",
        "effective_from",
        "effective_to",
        "reason",
    }
)
ALLOWED_CONCESSION_CREATE = frozenset(
    {
        "student_id",
        "academic_year_id",
        "fee_head_id",
        "concession_category",
        "discount_type",
        "discount_value",
        "reason",
        "linked_guardian_id",
        "sibling_student_id",
        "linked_staff_id",
        "stacking_order",
        "is_stackable",
        "max_discount_amount",
        "effective_from",
        "effective_to",
        "approve_immediately",
    }
)


def serialize_assignment(r: StudentFeeAssignmentRow) -> dict[str, Any]:
    return {
        "id": r.id,
        "school_id": r.school_id,
        "student_id": r.student_id,
        "student_code": r.student_code,
        "student_name": r.student_name,
        "academic_year_id": r.academic_year_id,
        "academic_year_code": r.academic_year_code,
        "enrollment_id": r.enrollment_id,
        "fee_head_id": r.fee_head_id,
        "head_code": r.head_code,
        "head_name": r.head_name,
        "assignment_type": r.assignment_type,
        "override_amount": money_str(r.override_amount) if r.override_amount is not None else None,
        "is_exempt": r.is_exempt,
        "effective_from": r.effective_from.isoformat() if r.effective_from else None,
        "effective_to": r.effective_to.isoformat() if r.effective_to else None,
        "reason": r.reason,
        "approved_by": r.approved_by,
        "is_active": r.is_active,
        "ended_at": r.ended_at.isoformat() if r.ended_at else None,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


def serialize_concession(r: ConcessionRow) -> dict[str, Any]:
    return {
        "id": r.id,
        "school_id": r.school_id,
        "student_id": r.student_id,
        "student_code": r.student_code,
        "student_name": r.student_name,
        "academic_year_id": r.academic_year_id,
        "academic_year_code": r.academic_year_code,
        "fee_head_id": r.fee_head_id,
        "head_code": r.head_code,
        "head_name": r.head_name,
        "concession_category": r.concession_category,
        "discount_type": r.discount_type,
        "discount_value": money_str(r.discount_value),
        "reason": r.reason,
        "status": r.status,
        "requested_by": r.requested_by,
        "approved_by": r.approved_by,
        "approved_at": r.approved_at.isoformat() if r.approved_at else None,
        "rejected_reason": r.rejected_reason,
        "linked_guardian_id": r.linked_guardian_id,
        "sibling_student_id": r.sibling_student_id,
        "linked_staff_id": r.linked_staff_id,
        "stacking_order": r.stacking_order,
        "is_stackable": r.is_stackable,
        "max_discount_amount": money_str(r.max_discount_amount) if r.max_discount_amount is not None else None,
        "effective_from": r.effective_from.isoformat() if r.effective_from else None,
        "effective_to": r.effective_to.isoformat() if r.effective_to else None,
        "is_active": r.is_active,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


class ConcessionAssignmentService:
    """Manages student fee assignments/overrides/exemptions & multi-stage concessions."""

    def __init__(
        self,
        db: DatabaseManager,
        *,
        assign_repo: StudentFeeAssignmentRepository | None = None,
        concession_repo: ConcessionRepository | None = None,
        student_repo: StudentRepository | None = None,
        session_repo: AcademicSessionRepository | None = None,
        enrollment_repo: EnrollmentRepository | None = None,
        head_repo: FeeHeadRepository | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._assign_repo = assign_repo or StudentFeeAssignmentRepository()
        self._concession_repo = concession_repo or ConcessionRepository()
        self._student_repo = student_repo or StudentRepository()
        self._session_repo = session_repo or AcademicSessionRepository()
        self._enrollment_repo = enrollment_repo or EnrollmentRepository()
        self._head_repo = head_repo or FeeHeadRepository()
        self._audit_repo = audit_repo or AuditRepository()

    # -- Student Fee Assignments --
    def list_assignments(
        self, school_id: str, *, student_id: str | None = None, academic_year_id: str | None = None,
        fee_head_id: str | None = None, include_history: bool = False, limit: int = 50, offset: int = 0,
    ) -> list[dict[str, Any]]:
        norm_school = parse_uuid(school_id, "school_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                rows = self._assign_repo.list_assignments(
                    cur, norm_school,
                    student_id=parse_uuid(student_id, "student_id") if student_id else None,
                    academic_year_id=parse_uuid(academic_year_id, "academic_year_id") if academic_year_id else None,
                    fee_head_id=parse_uuid(fee_head_id, "fee_head_id") if fee_head_id else None,
                    include_history=include_history, limit=limit, offset=offset,
                )
        return [serialize_assignment(r) for r in rows]

    def create_assignment(
        self, *, school_id: str, payload: dict[str, Any], actor_id: str, actor_role: str,
        actor_code: str | None = None, ip_address: str | None = None, request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_ASSIGNMENT_CREATE, "student_fee_assignment")

        sid = parse_uuid(payload.get("student_id"), "student_id")
        ay_id = parse_uuid(payload.get("academic_year_id"), "academic_year_id")
        enr_id = parse_uuid(payload["enrollment_id"], "enrollment_id") if payload.get("enrollment_id") else None
        hid = parse_uuid(payload.get("fee_head_id"), "fee_head_id")
        atype = require_non_empty_str(payload.get("assignment_type"), "assignment_type", 20).upper()
        if atype not in VALID_ASSIGNMENT_TYPES:
            raise ValidationError("assignment_type must be DEFAULT, OPT_IN, OVERRIDE, or EXEMPT.")

        is_exempt = atype == "EXEMPT"
        ov_amt: Decimal | None = None
        if atype == "OVERRIDE":
            ov_amt = parse_decimal(payload.get("override_amount"), "override_amount", min_value=Decimal("0.00"))
        elif atype in ("DEFAULT", "OPT_IN") and payload.get("override_amount") is not None:
            ov_amt = parse_decimal(payload.get("override_amount"), "override_amount", min_value=Decimal("0.00"))
        elif is_exempt and payload.get("override_amount") is not None:
            raise ValidationError("EXEMPT assignment cannot specify override_amount.")

        ef_from = parse_iso_date(payload["effective_from"], "effective_from") if payload.get("effective_from") else None
        ef_to = parse_iso_date(payload["effective_to"], "effective_to") if payload.get("effective_to") else None
        if ef_from and ef_to and ef_to < ef_from:
            raise ValidationError("effective_to cannot precede effective_from.")
        reason = str(payload["reason"]).strip()[:400] if payload.get("reason") else None

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    stu = self._student_repo.get_by_id(cur, norm_school, sid)
                    if stu is None:
                        raise NotFoundError("Student not found for this school.")
                    ay = self._session_repo.get_by_id(cur, norm_school, ay_id)
                    if ay is None:
                        raise NotFoundError("Academic session not found for this school.")
                    if ay.status == "CLOSED":
                        raise ConflictError("Cannot create fee assignments in a CLOSED session.", error_code="SESSION_CLOSED")
                    fh = self._head_repo.get_by_id(cur, norm_school, hid)
                    if fh is None or not fh.is_active:
                        raise ValidationError("Fee head is missing or inactive.", error_code="INACTIVE_REFERENCE")
                    if enr_id is None:
                        enr = self._enrollment_repo.get_for_student_year(cur, school_id=norm_school, student_id=sid, academic_year_id=ay_id)
                        enr_id = enr.id if enr else None
                    created = self._assign_repo.create(
                        cur, school_id=norm_school, student_id=sid, academic_year_id=ay_id,
                        enrollment_id=enr_id, fee_head_id=hid, assignment_type=atype,
                        override_amount=ov_amt, is_exempt=is_exempt,
                        effective_from=ef_from, effective_to=ef_to, reason=reason, approved_by=norm_actor,
                    )
                    self._audit_repo.insert_erp_audit(
                        cur, school_id=norm_school, actor_user_id=norm_actor, actor_user_code=actor_code,
                        actor_role=actor_role, action="STUDENT_FEE_ASSIGNMENT_CREATED", category="BILLING",
                        result="SUCCESS", severity="INFO", entity_type="STUDENT", entity_id=sid, entity_code=stu.student_code,
                        details={"assignment_id": created.id, "fee_head_id": hid, "assignment_type": atype},
                        ip_address=ip_address, request_id=request_id,
                    )
        except psycopg2.Error as exc:
            msg = str(exc)
            if "OVERLAPPING_STUDENT_FEE_ASSIGNMENT" in msg:
                raise ConflictError("An active fee assignment already covers an overlapping period for this student and fee head.", error_code="OVERLAPPING_FEE_ASSIGNMENT") from exc
            if "ENROLLMENT_SCOPE_MISMATCH" in msg:
                raise ValidationError("enrollment_id does not belong to student and academic session.") from exc
            raise sanitize_db_error(exc) from exc
        return serialize_assignment(created)

    def deactivate_assignment(
        self, *, school_id: str, assignment_id: str, actor_id: str, actor_role: str,
        actor_code: str | None = None, ip_address: str | None = None, request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_aid = parse_uuid(assignment_id, "assignment_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                cur_row = self._assign_repo.get_by_id(cur, norm_school, norm_aid, for_update=True)
                if cur_row is None:
                    raise NotFoundError("Student fee assignment not found for this school.")
                if not cur_row.is_active:
                    return serialize_assignment(cur_row)
                ended = self._assign_repo.deactivate(cur, school_id=norm_school, assignment_id=norm_aid, ended_by=norm_actor)
                self._audit_repo.insert_erp_audit(
                    cur, school_id=norm_school, actor_user_id=norm_actor, actor_user_code=actor_code,
                    actor_role=actor_role, action="STUDENT_FEE_ASSIGNMENT_ENDED", category="BILLING",
                    result="SUCCESS", severity="INFO", entity_type="STUDENT", entity_id=ended.student_id,
                    entity_code=ended.student_code, details={"assignment_id": ended.id},
                    ip_address=ip_address, request_id=request_id,
                )
        return serialize_assignment(ended)

    # -- Concessions & Scholarships --
    def list_concessions(
        self, school_id: str, *, student_id: str | None = None, academic_year_id: str | None = None,
        status: str | None = None, category: str | None = None, limit: int = 50, offset: int = 0,
    ) -> list[dict[str, Any]]:
        norm_school = parse_uuid(school_id, "school_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                rows = self._concession_repo.list_concessions(
                    cur, norm_school,
                    student_id=parse_uuid(student_id, "student_id") if student_id else None,
                    academic_year_id=parse_uuid(academic_year_id, "academic_year_id") if academic_year_id else None,
                    status=status.strip().upper() if status else None,
                    category=category.strip().upper() if category else None,
                    limit=limit, offset=offset,
                )
        return [serialize_concession(r) for r in rows]

    def create_concession(
        self, *, school_id: str, payload: dict[str, Any], can_approve: bool,
        actor_id: str, actor_role: str, actor_code: str | None = None,
        ip_address: str | None = None, request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_CONCESSION_CREATE, "concession")

        sid = parse_uuid(payload.get("student_id"), "student_id")
        ay_id = parse_uuid(payload.get("academic_year_id"), "academic_year_id")
        hid = parse_uuid(payload["fee_head_id"], "fee_head_id") if payload.get("fee_head_id") else None
        cat = require_non_empty_str(payload.get("concession_category") or "SPECIAL", "concession_category", 30).upper()
        if cat not in VALID_CONCESSION_CATEGORIES:
            raise ValidationError("Invalid concession_category.")
        dtype = require_non_empty_str(payload.get("discount_type"), "discount_type", 20).upper()
        if dtype not in VALID_DISCOUNT_TYPES:
            raise ValidationError("discount_type must be FIXED or PERCENTAGE.")
        dval = parse_decimal(
            payload.get("discount_value"), "discount_value",
            min_value=Decimal("0.01"),
            max_value=Decimal("100.00") if dtype == "PERCENTAGE" else None,
        )
        reason = require_non_empty_str(payload.get("reason"), "reason", 500)
        g_id = parse_uuid(payload["linked_guardian_id"], "linked_guardian_id") if payload.get("linked_guardian_id") else None
        sib_id = parse_uuid(payload["sibling_student_id"], "sibling_student_id") if payload.get("sibling_student_id") else None
        staff_id = parse_uuid(payload["linked_staff_id"], "linked_staff_id") if payload.get("linked_staff_id") else None
        s_order = int(payload.get("stacking_order") if payload.get("stacking_order") is not None else 100)
        is_stackable = parse_bool_flag(payload.get("is_stackable"), "is_stackable", default=True)
        max_disc = parse_decimal(payload.get("max_discount_amount"), "max_discount_amount", allow_none=True, min_value=Decimal("0.01"))
        ef_from = parse_iso_date(payload["effective_from"], "effective_from") if payload.get("effective_from") else None
        ef_to = parse_iso_date(payload["effective_to"], "effective_to") if payload.get("effective_to") else None
        if ef_from and ef_to and ef_to < ef_from:
            raise ValidationError("effective_to cannot precede effective_from.")

        approve_now = parse_bool_flag(payload.get("approve_immediately"), "approve_immediately", default=False)
        if approve_now and not can_approve:
            raise ForbiddenError("Approving concessions requires fees:concessions:approve permission.", error_code="INSUFFICIENT_PERMISSION")
        init_status = "APPROVED" if approve_now else "PENDING"

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    stu = self._student_repo.get_by_id(cur, norm_school, sid)
                    if stu is None:
                        raise NotFoundError("Student not found for this school.")
                    ay = self._session_repo.get_by_id(cur, norm_school, ay_id)
                    if ay is None:
                        raise NotFoundError("Academic session not found for this school.")
                    if ay.status == "CLOSED":
                        raise ConflictError("Cannot configure concessions in a CLOSED session.", error_code="SESSION_CLOSED")
                    if hid:
                        fh = self._head_repo.get_by_id(cur, norm_school, hid)
                        if fh is None or not fh.is_active:
                            raise ValidationError("Fee head is missing or inactive.", error_code="INACTIVE_REFERENCE")

                    # Verify explicit guardian/sibling or staff-child eligibility (never auto-granted)
                    if cat == "SIBLING":
                        if not sib_id or not g_id:
                            raise ValidationError("SIBLING concession requires explicit sibling_student_id and linked_guardian_id.")
                        if sib_id == sid:
                            raise ValidationError("sibling_student_id must differ from student_id.")
                        cur.execute(
                            """
                            SELECT COUNT(DISTINCT sg.student_id)
                            FROM student_guardians sg
                            JOIN guardians g ON g.school_id = sg.school_id AND g.id = sg.guardian_id
                            WHERE sg.school_id = %s AND sg.guardian_id = %s AND sg.is_active = TRUE
                              AND g.is_active = TRUE AND sg.student_id IN (%s, %s);
                            """,
                            (norm_school, g_id, sid, sib_id),
                        )
                        if int(cur.fetchone()[0]) < 2:
                            raise ConflictError("Verified shared active guardian relationship not found between siblings.", error_code="SIBLING_ELIGIBILITY_FAILED")
                    elif cat == "STAFF_CHILD":
                        if not staff_id:
                            raise ValidationError("STAFF_CHILD concession requires linked_staff_id.")
                        cur.execute(
                            "SELECT status FROM staff_registry WHERE school_id = %s AND id = %s;",
                            (norm_school, staff_id),
                        )
                        stf = cur.fetchone()
                        if not stf or stf[0] != "active":
                            raise ConflictError("Linked staff member is missing or inactive in this school.", error_code="STAFF_ELIGIBILITY_FAILED")

                    created = self._concession_repo.create(
                        cur, school_id=norm_school, student_id=sid, academic_year_id=ay_id, fee_head_id=hid,
                        concession_category=cat, discount_type=dtype, discount_value=dval, reason=reason,
                        status=init_status, requested_by=norm_actor, approved_by=norm_actor,
                        approved_at_now=approve_now, linked_guardian_id=g_id, sibling_student_id=sib_id,
                        linked_staff_id=staff_id, stacking_order=s_order, is_stackable=is_stackable,
                        max_discount_amount=max_disc, effective_from=ef_from, effective_to=ef_to,
                    )
                    self._audit_repo.insert_erp_audit(
                        cur, school_id=norm_school, actor_user_id=norm_actor, actor_user_code=actor_code,
                        actor_role=actor_role, action=f"FEE_CONCESSION_{init_status}", category="BILLING",
                        result="SUCCESS", severity="INFO", entity_type="CONCESSION", entity_id=created.id,
                        entity_code=stu.student_code,
                        details={"category": cat, "discount_type": dtype, "discount_value": money_str(dval)},
                        ip_address=ip_address, request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc
        return serialize_concession(created)

    def transition_concession(
        self, *, school_id: str, concession_id: str, target_status: str, reason: str | None = None,
        actor_id: str, actor_role: str, actor_code: str | None = None,
        ip_address: str | None = None, request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_cid = parse_uuid(concession_id, "concession_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        clean_target = target_status.strip().upper()
        if clean_target not in ("APPROVED", "REJECTED", "REVOKED"):
            raise ValidationError("target_status must be APPROVED, REJECTED, or REVOKED.")
        clean_reason = require_non_empty_str(reason, "reason", 500) if clean_target in ("REJECTED", "REVOKED") else None

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                cur_row = self._concession_repo.get_by_id(cur, norm_school, norm_cid, for_update=True)
                if cur_row is None:
                    raise NotFoundError("Concession not found for this school.")
                allowed = {
                    "PENDING": {"APPROVED", "REJECTED"},
                    "APPROVED": {"REVOKED"},
                    "REJECTED": set(),
                    "REVOKED": set(),
                }
                if clean_target not in allowed.get(cur_row.status, set()):
                    raise ConflictError(
                        f"Cannot transition concession from '{cur_row.status}' to '{clean_target}'.",
                        error_code="INVALID_CONCESSION_TRANSITION",
                    )
                updated = self._concession_repo.set_status(
                    cur, school_id=norm_school, concession_id=norm_cid, status=clean_target,
                    actor_id=norm_actor, reason=clean_reason,
                )
                self._audit_repo.insert_erp_audit(
                    cur, school_id=norm_school, actor_user_id=norm_actor, actor_user_code=actor_code,
                    actor_role=actor_role, action=f"FEE_CONCESSION_{clean_target}", category="BILLING",
                    result="SUCCESS", severity="INFO", entity_type="CONCESSION", entity_id=updated.id,
                    entity_code=updated.student_code,
                    details={"before_status": cur_row.status, "after_status": clean_target, "reason": clean_reason},
                    ip_address=ip_address, request_id=request_id,
                )
        return serialize_concession(updated)
