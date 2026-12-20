"""School-scoped academic session (academic_years) management service."""

from __future__ import annotations

from typing import Any

import psycopg2

from app.database.pool import DatabaseManager, sanitize_db_error
from app.repositories.academic_session_repository import AcademicSessionRepository, AcademicSessionRow
from app.repositories.audit_repository import AuditRepository
from app.repositories.class_teacher_assignment_repository import ClassTeacherAssignmentRepository
from app.repositories.section_repository import SectionRepository
from app.services.academic_helpers import parse_iso_date, validate_allowed_fields
from app.utils.exceptions import ConflictError, NotFoundError, ValidationError
from app.utils.validators import parse_uuid, require_non_empty_str

VALID_CREATE_SESSION_STATUSES = frozenset({"UPCOMING", "ACTIVE"})
VALID_LIST_SESSION_FILTERS = frozenset({"UPCOMING", "ACTIVE", "CLOSED", "HISTORICAL"})
ALLOWED_CREATE_FIELDS = frozenset({"year_code", "name", "start_date", "end_date", "status"})
ALLOWED_UPDATE_FIELDS = frozenset({"year_code", "name", "start_date", "end_date"})


def serialize_session(row: AcademicSessionRow, dependency_summary: dict[str, Any] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": row.id,
        "school_id": row.school_id,
        "year_code": row.year_code,
        "name": row.name,
        "start_date": row.start_date.isoformat(),
        "end_date": row.end_date.isoformat(),
        "duration_days": (row.end_date - row.start_date).days + 1,
        "is_current": row.is_current,
        "status": row.status,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }
    if dependency_summary is not None:
        out["dependency_summary"] = {
            "billing_periods_count": dependency_summary.get("billing_periods_count", 0),
            "enrollments_count": dependency_summary.get("enrollments_count", 0),
            "invoices_count": dependency_summary.get("invoices_count", 0),
            "structure_sets_count": dependency_summary.get("structure_sets_count", 0),
            "attendance_count": dependency_summary.get("attendance_count", 0),
            "pending_promotion_count": dependency_summary.get("pending_promotion_count", 0),
            "undecided_promotion_count": dependency_summary.get("undecided_promotion_count", 0),
            "held_promotion_count": dependency_summary.get("held_promotion_count", 0),
            "decided_promotion_count": dependency_summary.get("decided_promotion_count", 0),
        }
    return out


class AcademicSessionService:
    """Manages school-scoped academic_years lifecycle without modifying historical data."""

    def __init__(
        self,
        db: DatabaseManager,
        *,
        repo: AcademicSessionRepository | None = None,
        audit_repo: AuditRepository | None = None,
        cta_repo: ClassTeacherAssignmentRepository | None = None,
        section_repo: SectionRepository | None = None,
    ) -> None:
        self._db = db
        self._repo = repo or AcademicSessionRepository()
        self._audit_repo = audit_repo or AuditRepository()
        self._cta_repo = cta_repo or ClassTeacherAssignmentRepository()
        self._section_repo = section_repo or SectionRepository()

    def create_session(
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
        validate_allowed_fields(payload, ALLOWED_CREATE_FIELDS, "academic_session")

        year_code = require_non_empty_str(payload.get("year_code"), "year_code", 40).upper()
        name = require_non_empty_str(payload.get("name"), "name", 50)
        start_date = parse_iso_date(payload.get("start_date"), "start_date")
        end_date = parse_iso_date(payload.get("end_date"), "end_date")
        if end_date <= start_date:
            raise ValidationError("Field 'end_date' must be strictly after 'start_date'.")

        status = str(payload.get("status") or "UPCOMING").strip().upper()
        if status not in VALID_CREATE_SESSION_STATUSES:
            raise ValidationError("Initial session status must be 'UPCOMING' or 'ACTIVE'.")

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    self._repo.lock_school_for_session_change(cur, norm_school)
                    overlaps = self._repo.find_overlapping(
                        cur, school_id=norm_school, start_date=start_date, end_date=end_date,
                    )
                    if overlaps:
                        ex = overlaps[0]
                        raise ConflictError(
                            f"Session dates ({start_date} to {end_date}) conflict with existing session '{ex.year_code}' ({ex.start_date} to {ex.end_date}).",
                            error_code="SESSION_DATE_RANGE_CONFLICT",
                        )
                    if status == "ACTIVE":
                        active_ex = self._repo.get_active(cur, norm_school)
                        if active_ex is not None:
                            raise ConflictError(
                                f"Another academic session ('{active_ex.year_code}') is already ACTIVE. Close it before creating an active session.",
                                error_code="ACTIVE_SESSION_ALREADY_EXISTS",
                            )
                    created = self._repo.create(
                        cur,
                        school_id=norm_school,
                        year_code=year_code,
                        name=name,
                        start_date=start_date,
                        end_date=end_date,
                        status=status,
                        is_current=(status == "ACTIVE"),
                    )
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action="ACADEMIC_SESSION_CREATED",
                        category="ACADEMICS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="ACADEMIC_SESSION",
                        entity_id=created.id,
                        entity_code=created.year_code,
                        details={"after": serialize_session(created)},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc
        return serialize_session(created)

    def list_sessions(
        self,
        school_id: str,
        *,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        norm_school = parse_uuid(school_id, "school_id")
        db_status: str | None = None
        if status:
            clean = status.strip().upper()
            if clean not in VALID_LIST_SESSION_FILTERS:
                raise ValidationError("Invalid status filter. Allowed: UPCOMING, ACTIVE, CLOSED, HISTORICAL.")
            db_status = "CLOSED" if clean == "HISTORICAL" else clean

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                rows = self._repo.list_by_school(cur, norm_school, status=db_status, limit=limit, offset=offset)
        return [serialize_session(r) for r in rows]

    def get_session(self, *, school_id: str, session_id: str, include_summary: bool = False) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_sid = parse_uuid(session_id, "session_id")
        dep_summary = None
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                row = self._repo.get_by_id(cur, norm_school, norm_sid)
                if row is None:
                    raise NotFoundError("Academic session not found for this school.")
                if include_summary:
                    dep_summary = self._repo.get_dependency_summary(cur, school_id=norm_school, session_id=norm_sid)
        return serialize_session(row, dep_summary)

    def get_current_session(self, school_id: str) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                row = self._repo.get_current(cur, norm_school)
                if row is None:
                    raise NotFoundError(
                        "No active current academic session is configured for this school.",
                        error_code="NO_CURRENT_SESSION",
                    )
        return serialize_session(row)

    def update_session(
        self,
        *,
        school_id: str,
        session_id: str,
        payload: dict[str, Any],
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_sid = parse_uuid(session_id, "session_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_UPDATE_FIELDS, "academic_session")

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    self._repo.lock_school_for_session_change(cur, norm_school)
                    existing = self._repo.get_by_id(cur, norm_school, norm_sid)
                    if existing is None:
                        raise NotFoundError("Academic session not found for this school.")
                    if existing.status == "CLOSED":
                        raise ConflictError(
                            "Closed academic sessions are read-only and cannot be modified.",
                            error_code="SESSION_CLOSED",
                        )

                    new_code = (
                        require_non_empty_str(payload["year_code"], "year_code", 40).upper()
                        if "year_code" in payload
                        else existing.year_code
                    )
                    new_name = (
                        require_non_empty_str(payload["name"], "name", 50)
                        if "name" in payload
                        else existing.name
                    )
                    new_start = (
                        parse_iso_date(payload["start_date"], "start_date")
                        if "start_date" in payload
                        else existing.start_date
                    )
                    new_end = (
                        parse_iso_date(payload["end_date"], "end_date")
                        if "end_date" in payload
                        else existing.end_date
                    )
                    if new_end <= new_start:
                        raise ValidationError("Field 'end_date' must be strictly after 'start_date'.")

                    if existing.status == "ACTIVE" and new_code != existing.year_code:
                        raise ConflictError(
                            "Active session year_code cannot be changed while the session is active. Update name or non-conflicting dates only.",
                            error_code="ACTIVE_SESSION_CODE_LOCKED",
                        )

                    overlaps = self._repo.find_overlapping(
                        cur, school_id=norm_school, start_date=new_start, end_date=new_end, exclude_session_id=norm_sid,
                    )
                    if overlaps:
                        ex = overlaps[0]
                        raise ConflictError(
                            f"Updated dates ({new_start} to {new_end}) conflict with existing session '{ex.year_code}' ({ex.start_date} to {ex.end_date}).",
                            error_code="SESSION_DATE_RANGE_CONFLICT",
                        )

                    if new_start != existing.start_date or new_end != existing.end_date:
                        deps = self._repo.get_dependency_summary(cur, school_id=norm_school, session_id=norm_sid)
                        if deps["billing_periods_count"] > 0 and (
                            (deps["min_period_start"] and deps["min_period_start"] < new_start)
                            or (deps["max_period_end"] and deps["max_period_end"] > new_end)
                        ):
                            raise ConflictError(
                                f"Cannot change session dates: {deps['billing_periods_count']} billing period(s) span {deps['min_period_start']} to {deps['max_period_end']} outside {new_start}..{new_end}.",
                                error_code="SESSION_DATES_INVALIDATE_BILLING_PERIODS",
                            )
                        if deps["invoices_count"] > 0 and (
                            (deps["min_invoice_issue_date"] and deps["min_invoice_issue_date"] < new_start)
                            or (deps["max_invoice_issue_date"] and deps["max_invoice_issue_date"] > new_end)
                        ):
                            raise ConflictError(
                                f"Cannot change session dates: {deps['invoices_count']} issued fee invoice(s) fall outside {new_start}..{new_end}.",
                                error_code="SESSION_DATES_INVALIDATE_INVOICES",
                            )
                        if deps["enrollments_count"] > 0 and (
                            (deps["min_enrolled_date"] and deps["min_enrolled_date"] < new_start)
                            or (deps["max_enrolled_date"] and deps["max_enrolled_date"] > new_end)
                        ):
                            raise ConflictError(
                                f"Cannot change session dates: {deps['enrollments_count']} student enrollment(s) have enrolled_date outside {new_start}..{new_end}.",
                                error_code="SESSION_DATES_INVALIDATE_ENROLLMENTS",
                            )
                        if deps["structure_sets_count"] > 0 and (
                            (deps["min_structure_from"] and deps["min_structure_from"] < new_start)
                            or (deps["max_structure_to"] and deps["max_structure_to"] > new_end)
                        ):
                            raise ConflictError(
                                "Cannot change session dates: fee structure effective dates fall outside the updated range.",
                                error_code="SESSION_DATES_INVALIDATE_STRUCTURES",
                            )
                        if deps["attendance_count"] > 0 and (
                            (deps["min_attendance_date"] and deps["min_attendance_date"] < new_start)
                            or (deps["max_attendance_date"] and deps["max_attendance_date"] > new_end)
                        ):
                            raise ConflictError(
                                f"Cannot change session dates: {deps['attendance_count']} attendance record(s) fall outside {new_start}..{new_end}.",
                                error_code="SESSION_DATES_INVALIDATE_ATTENDANCE",
                            )

                    updated = self._repo.update_fields(
                        cur,
                        school_id=norm_school,
                        session_id=norm_sid,
                        year_code=new_code,
                        name=new_name,
                        start_date=new_start,
                        end_date=new_end,
                    )
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action="ACADEMIC_SESSION_UPDATED",
                        category="ACADEMICS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="ACADEMIC_SESSION",
                        entity_id=updated.id,
                        entity_code=updated.year_code,
                        details={"before": serialize_session(existing), "after": serialize_session(updated)},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc
        return serialize_session(updated)

    def activate_session(
        self,
        *,
        school_id: str,
        session_id: str,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_sid = parse_uuid(session_id, "session_id")
        norm_actor = parse_uuid(actor_id, "actor_id")

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    self._repo.lock_school_for_session_change(cur, norm_school)
                    existing = self._repo.get_by_id(cur, norm_school, norm_sid)
                    if existing is None:
                        raise NotFoundError("Academic session not found for this school.")
                    if existing.status == "CLOSED":
                        raise ConflictError(
                            "Closed academic sessions cannot be reactivated.",
                            error_code="SESSION_CLOSED",
                        )
                    if existing.is_current:
                        raise ConflictError(
                            "Academic session is already the current active session.",
                            error_code="SESSION_ALREADY_ACTIVE",
                        )
                    current = self._repo.get_active(cur, norm_school)
                    if current is not None and current.id != existing.id:
                        raise ConflictError(
                            f"Another academic session ('{current.year_code}') is already current. Close it first.",
                            error_code="ACTIVE_SESSION_ALREADY_EXISTS",
                        )

                    activated = self._repo.activate(cur, school_id=norm_school, session_id=norm_sid)
                    # Sync sections.class_teacher_id compatibility projection for the newly active session
                    # without wiping unreconciled legacy sections that have no history in class_teacher_assignments.
                    active_map = self._cta_repo.list_active_map_for_year(
                        cur, school_id=norm_school, academic_year_id=activated.id
                    )
                    cur.execute(
                        """
                        UPDATE sections s
                        SET class_teacher_id = NULL
                        WHERE s.school_id = %s
                          AND s.class_teacher_id IS NOT NULL
                          AND EXISTS (
                              SELECT 1 FROM class_teacher_assignments cta
                              WHERE cta.school_id = s.school_id AND cta.section_id = s.id
                          );
                        """,
                        (norm_school,),
                    )
                    for sec_id, tid in active_map.items():
                        self._section_repo.set_class_teacher(
                            cur, school_id=norm_school, section_id=sec_id, class_teacher_id=tid
                        )
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action="ACADEMIC_SESSION_ACTIVATED",
                        category="ACADEMICS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="ACADEMIC_SESSION",
                        entity_id=activated.id,
                        entity_code=activated.year_code,
                        details={"before": serialize_session(existing), "after": serialize_session(activated)},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc
        return serialize_session(activated)

    def close_session(
        self,
        *,
        school_id: str,
        session_id: str,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_sid = parse_uuid(session_id, "session_id")
        norm_actor = parse_uuid(actor_id, "actor_id")

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    self._repo.lock_school_for_session_change(cur, norm_school)
                    existing = self._repo.get_by_id(cur, norm_school, norm_sid)
                    if existing is None:
                        raise NotFoundError("Academic session not found for this school.")
                    if existing.status == "CLOSED":
                        raise ConflictError(
                            "Academic session is already closed.",
                            error_code="SESSION_ALREADY_CLOSED",
                        )
                    closed = self._repo.close(cur, school_id=norm_school, session_id=norm_sid)
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action="ACADEMIC_SESSION_CLOSED",
                        category="ACADEMICS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="ACADEMIC_SESSION",
                        entity_id=closed.id,
                        entity_code=closed.year_code,
                        details={"before": serialize_session(existing), "after": serialize_session(closed)},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc
        return serialize_session(closed)

