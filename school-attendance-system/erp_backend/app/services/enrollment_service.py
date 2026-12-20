"""School-scoped session enrollment service (Step 7D — ordinary PATCH blocks CLOSED sessions)."""

from __future__ import annotations

from datetime import date
from typing import Any

import psycopg2

from app.database.pool import DatabaseManager, sanitize_db_error
from app.repositories.academic_session_repository import AcademicSessionRepository
from app.repositories.audit_repository import AuditRepository
from app.repositories.class_repository import ClassRepository
from app.repositories.enrollment_repository import EnrollmentRepository, EnrollmentRow
from app.repositories.section_repository import SectionRepository
from app.repositories.student_repository import StudentRepository
from app.services.academic_helpers import parse_iso_date, validate_allowed_fields
from app.utils.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.utils.timezone import school_today_date
from app.utils.validators import parse_uuid, require_non_empty_str

VALID_ENROLLMENT_STATUSES = frozenset({"ACTIVE", "PROMOTED", "DETAINED", "TRANSFERRED", "COMPLETED"})
ALLOWED_CREATE_FIELDS = frozenset({"student_id", "academic_year_id", "class_id", "section_id", "roll_no", "enrolled_date"})
ALLOWED_UPDATE_FIELDS = frozenset({"class_id", "section_id", "roll_no"})


def _map_enrollment_db_error(exc: psycopg2.Error) -> Exception:
    msg = str(exc)
    if "uq_enrollments_student_year" in msg:
        return ConflictError(
            "Student already has an enrollment for this academic session.",
            error_code="DUPLICATE_ENROLLMENT",
        )
    if "uq_enrollments_section_roll_no" in msg or "uq_enrollments_class_roll_no" in msg:
        return ConflictError(
            "Roll number is already assigned within this class/section for the academic session.",
            error_code="DUPLICATE_ROLL_NO",
        )
    if "CLOSED_DESTINATION_SESSION" in msg or "SESSION_CLOSED" in msg or "CLOSED_SESSION_" in msg:
        return ConflictError(
            "Closed academic session enrollments cannot be modified through standard enrollment endpoints.",
            error_code="SESSION_CLOSED",
        )
    return sanitize_db_error(exc)


def serialize_enrollment(row: EnrollmentRow, *, minimal: bool = False) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": row.id,
        "school_id": row.school_id,
        "student_id": row.student_id,
        "student_code": row.student_code,
        "admission_no": row.admission_no,
        "student_name": row.student_name,
        "student_status": row.student_status,
        "academic_year_id": row.academic_year_id,
        "academic_year_code": row.academic_year_code,
        "academic_year_status": row.academic_year_status,
        "class_id": row.class_id,
        "class_code": row.class_code,
        "class_name": row.class_name,
        "section_id": row.section_id,
        "section_name": row.section_name,
        "roll_no": row.roll_no,
        "enrollment_status": row.enrollment_status,
        "enrolled_date": row.enrolled_date.isoformat() if row.enrolled_date else None,
        "promoted_from_enrollment_id": row.promoted_from_enrollment_id,
    }
    if not minimal:
        base.update(
            {
                "promotion_decision": row.promotion_decision,
                "promotion_remarks": row.promotion_remarks,
                "promoted_by": row.promoted_by,
                "promoted_at": row.promoted_at.isoformat() if row.promoted_at else None,
                "decision_updated_at": row.decision_updated_at.isoformat() if row.decision_updated_at else None,
                "created_at": row.created_at.isoformat() if row.created_at else None,
                "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            }
        )
    return base


class EnrollmentService:
    """Manages session-scoped student enrollments with concurrency-safe capacity & roll checks."""

    def __init__(
        self,
        db: DatabaseManager,
        *,
        repo: EnrollmentRepository | None = None,
        student_repo: StudentRepository | None = None,
        session_repo: AcademicSessionRepository | None = None,
        class_repo: ClassRepository | None = None,
        section_repo: SectionRepository | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._repo = repo or EnrollmentRepository()
        self._student_repo = student_repo or StudentRepository()
        self._session_repo = session_repo or AcademicSessionRepository()
        self._class_repo = class_repo or ClassRepository()
        self._section_repo = section_repo or SectionRepository()
        self._audit_repo = audit_repo or AuditRepository()

    def create_enrollment(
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
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_CREATE_FIELDS, "student_enrollment")

        student_id = parse_uuid(payload.get("student_id"), "student_id")
        year_id = parse_uuid(payload.get("academic_year_id"), "academic_year_id")
        class_id = parse_uuid(payload.get("class_id"), "class_id")
        section_id = parse_uuid(payload["section_id"], "section_id") if payload.get("section_id") else None
        roll_no = require_non_empty_str(payload["roll_no"], "roll_no", 20) if payload.get("roll_no") else None
        enrolled_date = parse_iso_date(payload["enrolled_date"], "enrolled_date") if payload.get("enrolled_date") else school_today_date()

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    stu = self._student_repo.get_by_id(cur, norm_school, student_id, for_update=True)
                    if stu is None:
                        raise NotFoundError("Student not found for this school.")
                    if stu.status != "ACTIVE":
                        raise ConflictError(
                            f"Cannot enroll student with status '{stu.status}'.",
                            error_code="INELIGIBLE_STUDENT_STATUS",
                        )

                    ay = self._session_repo.get_by_id(cur, norm_school, year_id)
                    if ay is None:
                        raise NotFoundError("Academic session not found for this school.")
                    if ay.status == "CLOSED":
                        raise ConflictError(
                            "Cannot create new enrollments in a closed academic session.",
                            error_code="SESSION_CLOSED",
                        )

                    cls = self._class_repo.get_by_id(cur, norm_school, class_id)
                    if cls is None:
                        raise NotFoundError("Class not found for this school.")
                    if not cls.is_active:
                        raise ValidationError("Cannot enroll into an inactive class.", error_code="INACTIVE_REFERENCE")

                    sec = None
                    if section_id is not None:
                        sec = self._section_repo.get_by_id(cur, norm_school, section_id)
                        if sec is None:
                            raise NotFoundError("Section not found for this school.")
                        if sec.class_id != class_id:
                            raise ValidationError("Section does not belong to the specified class.", error_code="SECTION_CLASS_MISMATCH")
                        if not sec.is_active:
                            raise ValidationError("Cannot enroll into an inactive section.", error_code="INACTIVE_REFERENCE")

                    self._repo.lock_section_allocation(
                        cur, school_id=norm_school, academic_year_id=year_id, class_id=class_id, section_id=section_id
                    )
                    if self._repo.get_for_student_year(cur, school_id=norm_school, student_id=student_id, academic_year_id=year_id):
                        raise ConflictError(
                            "Student already has an enrollment for this academic session.",
                            error_code="DUPLICATE_ENROLLMENT",
                        )

                    if sec is not None and sec.capacity is not None:
                        active_cnt = self._repo.count_active_in_section(
                            cur, school_id=norm_school, academic_year_id=year_id, section_id=section_id
                        )
                        if active_cnt >= sec.capacity:
                            raise ConflictError(
                                f"Section '{sec.name}' has reached maximum capacity ({sec.capacity}).",
                                error_code="SECTION_CAPACITY_EXCEEDED",
                            )

                    created = self._repo.create(
                        cur,
                        school_id=norm_school,
                        student_id=student_id,
                        academic_year_id=year_id,
                        class_id=class_id,
                        section_id=section_id,
                        roll_no=roll_no,
                        enrollment_status="ACTIVE",
                        enrolled_date=enrolled_date,
                    )
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action="STUDENT_ENROLLMENT_CREATED",
                        category="ENROLLMENTS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="STUDENT",
                        entity_id=stu.id,
                        entity_code=stu.student_code,
                        details={"after": serialize_enrollment(created)},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise _map_enrollment_db_error(exc) from exc
        return serialize_enrollment(created)

    def list_enrollments(
        self,
        school_id: str,
        *,
        actor_id: str,
        actor_role: str,
        academic_year_id: str | None = None,
        class_id: str | None = None,
        section_id: str | None = None,
        student_id: str | None = None,
        enrollment_status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        norm_school = parse_uuid(school_id, "school_id")
        clean_st = enrollment_status.strip().upper() if enrollment_status else None
        if clean_st and clean_st not in VALID_ENROLLMENT_STATUSES:
            raise ValidationError("Invalid enrollment_status filter.")
        norm_ay = parse_uuid(academic_year_id, "academic_year_id") if academic_year_id else None
        norm_cls = parse_uuid(class_id, "class_id") if class_id else None
        norm_sec = parse_uuid(section_id, "section_id") if section_id else None
        norm_stu = parse_uuid(student_id, "student_id") if student_id else None

        role_upper = actor_role.strip().upper()
        teacher_scope = actor_id if role_upper == "TEACHER" else None
        minimal = role_upper in ("TEACHER", "CASHIER")

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                rows = self._repo.list_by_school(
                    cur,
                    norm_school,
                    academic_year_id=norm_ay,
                    class_id=norm_cls,
                    section_id=norm_sec,
                    student_id=norm_stu,
                    enrollment_status=clean_st,
                    teacher_scope_id=teacher_scope,
                    limit=limit,
                    offset=offset,
                )
        return [serialize_enrollment(r, minimal=minimal) for r in rows]

    def get_enrollment(
        self, *, school_id: str, enrollment_id: str, actor_id: str, actor_role: str
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_eid = parse_uuid(enrollment_id, "enrollment_id")
        role_upper = actor_role.strip().upper()

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                row = self._repo.get_by_id(cur, norm_school, norm_eid)
                if row is None:
                    raise NotFoundError("Enrollment record not found for this school.")
                if role_upper == "TEACHER":
                    if not self._student_repo.is_teacher_assigned_to_student(
                        cur, school_id=norm_school, teacher_id=actor_id, student_id=row.student_id
                    ):
                        raise ForbiddenError(
                            "Enrollment access is restricted to your assigned sections/subjects.",
                            error_code="STUDENT_OUTSIDE_TEACHER_SCOPE",
                        )
        return serialize_enrollment(row, minimal=role_upper in ("TEACHER", "CASHIER"))

    def list_student_enrollments(
        self,
        *,
        school_id: str,
        student_id: str,
        actor_id: str,
        actor_role: str,
        academic_year_id: str | None = None,
        current_only: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_sid = parse_uuid(student_id, "student_id")
        role_upper = actor_role.strip().upper()

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                if self._student_repo.get_by_id(cur, norm_school, norm_sid) is None:
                    raise NotFoundError("Student not found for this school.")
                if role_upper == "TEACHER" and not self._student_repo.is_teacher_assigned_to_student(
                    cur, school_id=norm_school, teacher_id=actor_id, student_id=norm_sid
                ):
                    raise ForbiddenError(
                        "Student enrollment access is restricted to your assigned classes/sections.",
                        error_code="STUDENT_OUTSIDE_TEACHER_SCOPE",
                    )
                if current_only:
                    cur_row = self._repo.get_current_for_student(cur, school_id=norm_school, student_id=norm_sid)
                    rows = [cur_row] if cur_row else []
                elif academic_year_id:
                    norm_ay = parse_uuid(academic_year_id, "academic_year_id")
                    ay_row = self._repo.get_for_student_year(
                        cur, school_id=norm_school, student_id=norm_sid, academic_year_id=norm_ay
                    )
                    rows = [ay_row] if ay_row else []
                else:
                    rows = self._repo.list_for_student(cur, school_id=norm_school, student_id=norm_sid, limit=limit, offset=offset)
        return [serialize_enrollment(r, minimal=role_upper in ("TEACHER", "CASHIER")) for r in rows]

    def update_enrollment_placement(
        self,
        *,
        school_id: str,
        enrollment_id: str,
        payload: dict[str, Any],
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Authorized placement correction / section reassignment / roll update.

        Strictly rejects CLOSED academic sessions (never sets erp.rollover_context).
        """
        norm_school = parse_uuid(school_id, "school_id")
        norm_eid = parse_uuid(enrollment_id, "enrollment_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_UPDATE_FIELDS, "student_enrollment")

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    existing = self._repo.get_by_id(cur, norm_school, norm_eid, for_update=True)
                    if existing is None:
                        raise NotFoundError("Enrollment record not found for this school.")
                    if existing.academic_year_status == "CLOSED":
                        raise ConflictError(
                            "Cannot modify enrollments in a closed academic session.",
                            error_code="SESSION_CLOSED",
                        )
                    if existing.enrollment_status != "ACTIVE":
                        raise ConflictError(
                            f"Only ACTIVE enrollments can be reassigned (current: '{existing.enrollment_status}').",
                            error_code="ENROLLMENT_NOT_ACTIVE",
                        )

                    new_class_id = parse_uuid(payload["class_id"], "class_id") if "class_id" in payload else existing.class_id
                    if "section_id" in payload:
                        new_section_id = parse_uuid(payload["section_id"], "section_id") if payload["section_id"] is not None else None
                    else:
                        new_section_id = existing.section_id

                    if "roll_no" in payload:
                        new_roll_no = require_non_empty_str(payload["roll_no"], "roll_no", 20) if payload["roll_no"] is not None else None
                    else:
                        new_roll_no = existing.roll_no

                    if new_class_id != existing.class_id:
                        cls = self._class_repo.get_by_id(cur, norm_school, new_class_id)
                        if cls is None:
                            raise NotFoundError("Target class not found for this school.")
                        if not cls.is_active:
                            raise ValidationError("Target class is inactive.", error_code="INACTIVE_REFERENCE")

                    sec = None
                    if new_section_id is not None:
                        sec = self._section_repo.get_by_id(cur, norm_school, new_section_id)
                        if sec is None:
                            raise NotFoundError("Target section not found for this school.")
                        if sec.class_id != new_class_id:
                            raise ValidationError("Section does not belong to target class.", error_code="SECTION_CLASS_MISMATCH")
                        if not sec.is_active:
                            raise ValidationError("Target section is inactive.", error_code="INACTIVE_REFERENCE")

                    self._repo.lock_section_allocation(
                        cur,
                        school_id=norm_school,
                        academic_year_id=existing.academic_year_id,
                        class_id=new_class_id,
                        section_id=new_section_id,
                    )
                    if sec is not None and sec.capacity is not None and new_section_id != existing.section_id:
                        cnt = self._repo.count_active_in_section(
                            cur, school_id=norm_school, academic_year_id=existing.academic_year_id, section_id=new_section_id
                        )
                        if cnt >= sec.capacity:
                            raise ConflictError(
                                f"Target section '{sec.name}' has reached maximum capacity ({sec.capacity}).",
                                error_code="SECTION_CAPACITY_EXCEEDED",
                            )

                    updated = self._repo.update_placement(
                        cur,
                        school_id=norm_school,
                        enrollment_id=norm_eid,
                        class_id=new_class_id,
                        section_id=new_section_id,
                        roll_no=new_roll_no,
                    )
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action="STUDENT_ENROLLMENT_UPDATED",
                        category="ENROLLMENTS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="STUDENT",
                        entity_id=updated.student_id,
                        entity_code=updated.student_code,
                        details={"before": serialize_enrollment(existing), "after": serialize_enrollment(updated)},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise _map_enrollment_db_error(exc) from exc
        return serialize_enrollment(updated)
