"""Teacher assignment service over synchronized staff_registry + class_teacher_assignments / class_subjects."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import psycopg2

from app.database.pool import DatabaseManager, sanitize_db_error
from app.repositories.academic_mapping_repository import AcademicMappingRepository, ClassSubjectRow
from app.repositories.academic_session_repository import AcademicSessionRepository, AcademicSessionRow
from app.repositories.audit_repository import AuditRepository
from app.repositories.class_teacher_assignment_repository import (
    ClassTeacherAssignmentRepository,
    ClassTeacherAssignmentRow,
    UnreconciledLegacySectionRow,
)
from app.repositories.section_repository import SectionRepository
from app.repositories.teacher_assignment_repository import TeacherAssignmentRepository
from app.services.academic_helpers import parse_iso_date, validate_allowed_fields, validate_eligible_academic_teacher
from app.utils.exceptions import ConflictError, NotFoundError, ValidationError
from app.utils.timezone import school_today_date
from app.utils.validators import parse_uuid

VALID_ASSIGNMENT_TYPES = frozenset({"CLASS_TEACHER", "SUBJECT_TEACHER"})
VALID_CTA_STATUSES = frozenset({"ACTIVE", "REPLACED", "ENDED"})
ALLOWED_CLASS_TEACHER_CREATE_FIELDS = frozenset(
    {"assignment_type", "academic_year_id", "section_id", "class_id", "teacher_id", "assigned_from", "assigned_until"}
)
ALLOWED_SUBJECT_TEACHER_CREATE_FIELDS = frozenset(
    {"assignment_type", "academic_year_id", "class_id", "section_id", "subject_id", "teacher_id"}
)
ALLOWED_UPDATE_FIELDS = frozenset(
    {"assignment_type", "academic_year_id", "teacher_id", "assigned_from", "assigned_until", "end_reason"}
)


def _map_assignment_db_error(exc: psycopg2.Error) -> Exception:
    msg = str(exc)
    if "uq_cta_one_active_per_section_year" in msg:
        return ConflictError(
            "Section already has an active class teacher for this academic session.",
            error_code="CLASS_TEACHER_ALREADY_ASSIGNED",
        )
    if "OVERLAPPING_CLASS_TEACHER_ASSIGNMENT" in msg:
        return ConflictError(
            "Overlapping class teacher assignment in the same section and academic session.",
            error_code="OVERLAPPING_CLASS_TEACHER_ASSIGNMENT",
        )
    if "SESSION_CLOSED" in msg:
        return ConflictError(
            "Closed academic session teacher assignments are immutable.",
            error_code="SESSION_CLOSED",
        )
    if "ASSIGNMENT_OUTSIDE_SESSION" in msg:
        return ValidationError(
            "Assignment dates must fall within the target academic session start_date and end_date.",
            error_code="ASSIGNMENT_OUTSIDE_SESSION",
        )
    return sanitize_db_error(exc)


def _serialize_cta_row(row: ClassTeacherAssignmentRow, *, compat_ended: bool = False) -> dict[str, Any]:
    return {
        "assignment_id": row.id,
        "assignment_type": "CLASS_TEACHER",
        "school_id": row.school_id,
        "academic_year_id": row.academic_year_id,
        "academic_year_code": row.academic_year_code,
        "academic_year_status": row.academic_year_status,
        "academic_year_is_current": row.academic_year_is_current,
        "class_id": row.class_id,
        "class_code": row.class_code,
        "class_name": row.class_name,
        "section_id": row.section_id,
        "section_name": row.section_name,
        "subject_id": None,
        "subject_code": None,
        "subject_name": None,
        "teacher_id": None if compat_ended else row.teacher_id,
        "ended_teacher_id": row.teacher_id if compat_ended else None,
        "teacher_code": None if compat_ended else row.teacher_code,
        "teacher_name": None if compat_ended else row.teacher_name,
        "assigned_from": row.assigned_from.isoformat(),
        "assigned_until": row.assigned_until.isoformat() if row.assigned_until else None,
        "status": row.status,
        "end_reason": row.end_reason,
        "is_active": row.status == "ACTIVE",
    }


def _serialize_subject_teacher_row(row: ClassSubjectRow) -> dict[str, Any]:
    return {
        "assignment_id": row.id,
        "assignment_type": "SUBJECT_TEACHER",
        "school_id": row.school_id,
        "academic_year_id": row.academic_year_id,
        "academic_year_code": row.academic_year_code,
        "class_id": row.class_id,
        "class_code": row.class_code,
        "class_name": row.class_name,
        "section_id": row.section_id,
        "section_name": row.section_name,
        "subject_id": row.subject_id,
        "subject_code": row.subject_code,
        "subject_name": row.subject_name,
        "teacher_id": row.teacher_id,
        "teacher_code": row.teacher_code,
        "teacher_name": row.teacher_name,
        "is_mandatory": row.is_mandatory,
    }


def _serialize_unreconciled_legacy(row: UnreconciledLegacySectionRow) -> dict[str, Any]:
    return {
        "section_id": row.section_id,
        "school_id": row.school_id,
        "class_id": row.class_id,
        "class_code": row.class_code,
        "class_name": row.class_name,
        "section_name": row.section_name,
        "legacy_class_teacher_id": row.class_teacher_id,
        "legacy_class_teacher_code": row.class_teacher_code,
        "legacy_class_teacher_name": row.class_teacher_name,
        "reconciliation_status": "AMBIGUOUS_LEGACY_ASSIGNMENT",
    }


class TeacherAssignmentService:
    """Manages session-scoped class teacher history & subject teacher assignments."""

    def __init__(
        self,
        db: DatabaseManager,
        *,
        section_repo: SectionRepository | None = None,
        mapping_repo: AcademicMappingRepository | None = None,
        teacher_repo: TeacherAssignmentRepository | None = None,
        session_repo: AcademicSessionRepository | None = None,
        cta_repo: ClassTeacherAssignmentRepository | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._section_repo = section_repo or SectionRepository()
        self._mapping_repo = mapping_repo or AcademicMappingRepository()
        self._teacher_repo = teacher_repo or TeacherAssignmentRepository()
        self._session_repo = session_repo or AcademicSessionRepository()
        self._cta_repo = cta_repo or ClassTeacherAssignmentRepository()
        self._audit_repo = audit_repo or AuditRepository()

    @staticmethod
    def _default_effective_date(ay: AcademicSessionRow) -> date:
        today = school_today_date()
        if ay.status == "UPCOMING" or today < ay.start_date:
            return ay.start_date
        if today > ay.end_date:
            return ay.end_date
        return today

    def _sync_legacy_projection_if_current(
        self,
        cur,
        *,
        school_id: str,
        section_id: str,
        session_is_current: bool,
        teacher_id: str | None,
    ) -> None:
        if session_is_current:
            self._section_repo.set_class_teacher(
                cur,
                school_id=school_id,
                section_id=section_id,
                class_teacher_id=teacher_id,
            )

    def assign_teacher(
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
        atype = str(payload.get("assignment_type") or "").strip().upper()
        if atype not in VALID_ASSIGNMENT_TYPES:
            raise ValidationError("assignment_type must be 'CLASS_TEACHER' or 'SUBJECT_TEACHER'.")

        if atype == "CLASS_TEACHER":
            validate_allowed_fields(payload, ALLOWED_CLASS_TEACHER_CREATE_FIELDS, "class_teacher_assignment")
            section_id = parse_uuid(payload.get("section_id"), "section_id")
            opt_class_id = parse_uuid(payload["class_id"], "class_id") if payload.get("class_id") else None
            teacher_id = parse_uuid(payload.get("teacher_id"), "teacher_id")
            req_year_id = parse_uuid(payload["academic_year_id"], "academic_year_id") if payload.get("academic_year_id") else None
            raw_from = parse_iso_date(payload["assigned_from"], "assigned_from") if payload.get("assigned_from") else None
            raw_until = parse_iso_date(payload["assigned_until"], "assigned_until") if payload.get("assigned_until") else None

            try:
                with self._db.transaction() as conn:
                    with conn.cursor() as cur:
                        if req_year_id is not None:
                            ay = self._session_repo.get_by_id(cur, norm_school, req_year_id)
                            if ay is None:
                                raise NotFoundError("Academic session not found for this school.")
                        else:
                            ay = self._session_repo.get_current(cur, norm_school)
                            if ay is None:
                                raise NotFoundError(
                                    "No active current academic session is configured; specify academic_year_id or activate a session.",
                                    error_code="NO_CURRENT_SESSION",
                                )

                        if ay.status == "CLOSED":
                            raise ConflictError(
                                "Cannot assign class teachers in a closed academic session.",
                                error_code="SESSION_CLOSED",
                            )

                        sec = self._section_repo.get_by_id(cur, norm_school, section_id)
                        if sec is None:
                            raise NotFoundError("Section not found for this school.")
                        if opt_class_id and sec.class_id != opt_class_id:
                            raise ValidationError(
                                "Section does not belong to the specified class.",
                                error_code="SECTION_CLASS_MISMATCH",
                            )
                        if not sec.is_active:
                            raise ValidationError(
                                "Cannot assign class teacher to an inactive section.",
                                error_code="INACTIVE_REFERENCE",
                            )

                        self._cta_repo.lock_section_year(cur, norm_school, ay.id, section_id)
                        existing_active = self._cta_repo.get_active_for_section_year(
                            cur, school_id=norm_school, academic_year_id=ay.id, section_id=section_id
                        )
                        if existing_active is not None:
                            raise ConflictError(
                                "Section already has a class teacher assigned for this academic session. Update or end the existing assignment.",
                                error_code="CLASS_TEACHER_ALREADY_ASSIGNED",
                            )

                        validate_eligible_academic_teacher(
                            cur, self._teacher_repo, school_id=norm_school, teacher_id=teacher_id
                        )

                        assigned_from = raw_from or self._default_effective_date(ay)
                        if assigned_from < ay.start_date or assigned_from > ay.end_date:
                            raise ValidationError(
                                "assigned_from must fall within the target academic session dates.",
                                error_code="ASSIGNMENT_OUTSIDE_SESSION",
                            )
                        if raw_until is not None:
                            if raw_until < assigned_from or raw_until > ay.end_date:
                                raise ValidationError(
                                    "assigned_until must fall between assigned_from and the academic session end_date.",
                                    error_code="ASSIGNMENT_OUTSIDE_SESSION",
                                )

                        created = self._cta_repo.create(
                            cur,
                            school_id=norm_school,
                            academic_year_id=ay.id,
                            class_id=sec.class_id,
                            section_id=section_id,
                            teacher_id=teacher_id,
                            assigned_from=assigned_from,
                            assigned_until=raw_until,
                            status="ACTIVE",
                            created_by=norm_actor,
                        )
                        self._sync_legacy_projection_if_current(
                            cur,
                            school_id=norm_school,
                            section_id=section_id,
                            session_is_current=ay.is_current,
                            teacher_id=teacher_id,
                        )
                        serialized = _serialize_cta_row(created)
                        self._audit_repo.insert_erp_audit(
                            cur,
                            school_id=norm_school,
                            actor_user_id=norm_actor,
                            actor_user_code=actor_code,
                            actor_role=actor_role,
                            action="ACADEMIC_TEACHER_ASSIGNED",
                            category="ACADEMICS",
                            result="SUCCESS",
                            severity="INFO",
                            entity_type="CLASS_TEACHER_ASSIGNMENT",
                            entity_id=created.id,
                            entity_code=created.teacher_code,
                            details={"after": serialized},
                            ip_address=ip_address,
                            request_id=request_id,
                        )
            except psycopg2.Error as exc:
                raise _map_assignment_db_error(exc) from exc
            return serialized

        # SUBJECT_TEACHER
        validate_allowed_fields(payload, ALLOWED_SUBJECT_TEACHER_CREATE_FIELDS, "subject_teacher_assignment")
        year_id = parse_uuid(payload.get("academic_year_id"), "academic_year_id")
        class_id = parse_uuid(payload.get("class_id"), "class_id")
        section_id = parse_uuid(payload["section_id"], "section_id") if payload.get("section_id") else None
        subject_id = parse_uuid(payload.get("subject_id"), "subject_id")
        teacher_id = parse_uuid(payload.get("teacher_id"), "teacher_id")

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    mapping = self._mapping_repo.find_exact_mapping(
                        cur,
                        school_id=norm_school,
                        academic_year_id=year_id,
                        class_id=class_id,
                        section_id=section_id,
                        subject_id=subject_id,
                    )
                    if mapping is None:
                        raise ValidationError(
                            "Subject must be mapped to the target class/session before assigning a subject teacher.",
                            error_code="SUBJECT_NOT_MAPPED_TO_CLASS",
                        )
                    if mapping.academic_year_status == "CLOSED":
                        raise ConflictError(
                            "Cannot modify teacher assignments in a closed academic session.",
                            error_code="SESSION_CLOSED",
                        )
                    if mapping.teacher_id is not None:
                        raise ConflictError(
                            "A subject teacher is already assigned to this class-subject mapping.",
                            error_code="SUBJECT_TEACHER_ALREADY_ASSIGNED",
                        )

                    validate_eligible_academic_teacher(
                        cur, self._teacher_repo, school_id=norm_school, teacher_id=teacher_id
                    )
                    updated = self._mapping_repo.set_teacher(
                        cur, school_id=norm_school, mapping_id=mapping.id, teacher_id=teacher_id
                    )
                    serialized = _serialize_subject_teacher_row(updated)
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action="ACADEMIC_TEACHER_ASSIGNED",
                        category="ACADEMICS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="CLASS_SUBJECT",
                        entity_id=updated.id,
                        entity_code=updated.teacher_code,
                        details={"after": serialized},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc
        return serialized

    def update_or_end_assignment(
        self,
        *,
        school_id: str,
        assignment_id: str,
        payload: dict[str, Any],
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_aid = parse_uuid(assignment_id, "assignment_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_UPDATE_FIELDS, "teacher_assignment")
        if "teacher_id" not in payload:
            raise ValidationError("Field 'teacher_id' (UUID or null to end assignment) is required.")

        raw_tid = payload["teacher_id"]
        new_teacher_id = parse_uuid(raw_tid, "teacher_id") if raw_tid is not None else None
        req_type = str(payload["assignment_type"]).strip().upper() if payload.get("assignment_type") else None
        if req_type is not None and req_type not in VALID_ASSIGNMENT_TYPES:
            raise ValidationError("assignment_type must be 'CLASS_TEACHER' or 'SUBJECT_TEACHER'.")
        req_year_id = parse_uuid(payload["academic_year_id"], "academic_year_id") if payload.get("academic_year_id") else None
        opt_from = parse_iso_date(payload["assigned_from"], "assigned_from") if payload.get("assigned_from") else None
        opt_until = parse_iso_date(payload["assigned_until"], "assigned_until") if payload.get("assigned_until") else None
        end_reason = str(payload["end_reason"]).strip()[:120] if payload.get("end_reason") else None

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    cta = self._cta_repo.get_by_id(cur, norm_school, norm_aid) if req_type in (None, "CLASS_TEACHER") else None
                    sec = (
                        self._section_repo.get_by_id(cur, norm_school, norm_aid)
                        if (cta is None and req_type in (None, "CLASS_TEACHER"))
                        else None
                    )
                    mapping = self._mapping_repo.get_by_id(cur, norm_school, norm_aid) if req_type in (None, "SUBJECT_TEACHER") else None

                    if cta is None and sec is None and mapping is None:
                        raise NotFoundError("Teacher assignment not found for this school.")

                    if new_teacher_id is not None:
                        validate_eligible_academic_teacher(
                            cur, self._teacher_repo, school_id=norm_school, teacher_id=new_teacher_id
                        )

                    # SUBJECT_TEACHER path
                    if mapping is not None and (req_type == "SUBJECT_TEACHER" or (cta is None and sec is None)):
                        if mapping.academic_year_status == "CLOSED":
                            raise ConflictError(
                                "Cannot modify teacher assignments in a closed academic session.",
                                error_code="SESSION_CLOSED",
                            )
                        before = _serialize_subject_teacher_row(mapping)
                        updated = self._mapping_repo.set_teacher(
                            cur, school_id=norm_school, mapping_id=norm_aid, teacher_id=new_teacher_id
                        )
                        after = _serialize_subject_teacher_row(updated)
                        action = "ACADEMIC_TEACHER_ASSIGNMENT_ENDED" if new_teacher_id is None else "ACADEMIC_TEACHER_ASSIGNMENT_UPDATED"
                        self._audit_repo.insert_erp_audit(
                            cur,
                            school_id=norm_school,
                            actor_user_id=norm_actor,
                            actor_user_code=actor_code,
                            actor_role=actor_role,
                            action=action,
                            category="ACADEMICS",
                            result="SUCCESS",
                            severity="INFO",
                            entity_type="CLASS_SUBJECT",
                            entity_id=norm_aid,
                            entity_code=after.get("teacher_code"),
                            details={"before": before, "after": after},
                            ip_address=ip_address,
                            request_id=request_id,
                        )
                        return after

                    # CLASS_TEACHER path (by class_teacher_assignments.id or compatibility section_id)
                    if cta is not None:
                        if req_year_id is not None and cta.academic_year_id != req_year_id:
                            raise ValidationError("academic_year_id does not match the target assignment.")
                        target_cta = cta
                        ay = self._session_repo.get_by_id(cur, norm_school, cta.academic_year_id)
                    else:
                        if req_year_id is not None:
                            ay = self._session_repo.get_by_id(cur, norm_school, req_year_id)
                            if ay is None:
                                raise NotFoundError("Academic session not found for this school.")
                        else:
                            ay = self._session_repo.get_current(cur, norm_school)
                            if ay is None:
                                raise NotFoundError(
                                    "No active current academic session is configured; specify academic_year_id.",
                                    error_code="NO_CURRENT_SESSION",
                                )
                        target_cta = self._cta_repo.get_active_for_section_year(
                            cur, school_id=norm_school, academic_year_id=ay.id, section_id=sec.id
                        )
                        if target_cta is None:
                            # Unreconciled legacy projection edge-case: allow clearing sections.class_teacher_id if requested
                            if new_teacher_id is None and sec.class_teacher_id is not None:
                                updated_sec = self._section_repo.set_class_teacher(
                                    cur, school_id=norm_school, section_id=sec.id, class_teacher_id=None
                                )
                                return {
                                    "assignment_id": updated_sec.id,
                                    "assignment_type": "CLASS_TEACHER",
                                    "section_id": updated_sec.id,
                                    "teacher_id": None,
                                    "status": "ENDED",
                                }
                            raise NotFoundError("No active class teacher assignment found for this section and session.")

                    if ay.status == "CLOSED":
                        raise ConflictError(
                            "Cannot modify class teacher assignments in a closed academic session.",
                            error_code="SESSION_CLOSED",
                        )
                    if target_cta.status != "ACTIVE":
                        raise ConflictError(
                            f"Only ACTIVE class teacher assignments can be replaced or ended (current status: {target_cta.status}).",
                            error_code="ASSIGNMENT_NOT_ACTIVE",
                        )

                    self._cta_repo.lock_section_year(cur, norm_school, ay.id, target_cta.section_id)
                    before = _serialize_cta_row(target_cta)

                    if new_teacher_id is None:
                        eff_until = opt_until or max(target_cta.assigned_from, self._default_effective_date(ay))
                        closed = self._cta_repo.close_assignment(
                            cur,
                            school_id=norm_school,
                            assignment_id=target_cta.id,
                            status="ENDED",
                            assigned_until=eff_until,
                            end_reason=end_reason or "ENDED_BY_ADMIN",
                        )
                        self._sync_legacy_projection_if_current(
                            cur,
                            school_id=norm_school,
                            section_id=target_cta.section_id,
                            session_is_current=ay.is_current,
                            teacher_id=None,
                        )
                        after = _serialize_cta_row(closed, compat_ended=True)
                        action = "ACADEMIC_TEACHER_ASSIGNMENT_ENDED"
                    else:
                        if not target_cta.section_is_active:
                            raise ValidationError(
                                "Cannot assign class teacher to an inactive section.",
                                error_code="INACTIVE_REFERENCE",
                            )
                        eff_from = opt_from or max(target_cta.assigned_from, self._default_effective_date(ay))
                        if eff_from < ay.start_date or eff_from > ay.end_date:
                            raise ValidationError(
                                "Replacement effective date falls outside academic session bounds.",
                                error_code="ASSIGNMENT_OUTSIDE_SESSION",
                            )
                        prev_until = (
                            eff_from - timedelta(days=1)
                            if eff_from > target_cta.assigned_from
                            else target_cta.assigned_from
                        )
                        self._cta_repo.close_assignment(
                            cur,
                            school_id=norm_school,
                            assignment_id=target_cta.id,
                            status="REPLACED",
                            assigned_until=prev_until,
                            end_reason=end_reason or "REPLACED",
                        )
                        new_cta = self._cta_repo.create(
                            cur,
                            school_id=norm_school,
                            academic_year_id=ay.id,
                            class_id=target_cta.class_id,
                            section_id=target_cta.section_id,
                            teacher_id=new_teacher_id,
                            assigned_from=eff_from,
                            assigned_until=opt_until,
                            status="ACTIVE",
                            created_by=norm_actor,
                        )
                        self._sync_legacy_projection_if_current(
                            cur,
                            school_id=norm_school,
                            section_id=target_cta.section_id,
                            session_is_current=ay.is_current,
                            teacher_id=new_teacher_id,
                        )
                        after = _serialize_cta_row(new_cta)
                        after["replaced_assignment_id"] = target_cta.id
                        action = "ACADEMIC_TEACHER_ASSIGNMENT_UPDATED"

                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action=action,
                        category="ACADEMICS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="CLASS_TEACHER_ASSIGNMENT",
                        entity_id=after["assignment_id"],
                        entity_code=after.get("teacher_code") or target_cta.teacher_code,
                        details={"before": before, "after": after},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise _map_assignment_db_error(exc) from exc
        return after

    def list_assignments(
        self,
        school_id: str,
        *,
        assignment_type: str | None = None,
        academic_year_id: str | None = None,
        class_id: str | None = None,
        section_id: str | None = None,
        subject_id: str | None = None,
        teacher_id: str | None = None,
        status: str | None = None,
        include_history: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, list[dict[str, Any]]]:
        norm_school = parse_uuid(school_id, "school_id")
        clean_type = assignment_type.strip().upper() if assignment_type else None
        if clean_type and clean_type not in VALID_ASSIGNMENT_TYPES:
            raise ValidationError("assignment_type filter must be 'CLASS_TEACHER' or 'SUBJECT_TEACHER'.")
        clean_status = status.strip().upper() if status else None
        if clean_status and clean_status not in VALID_CTA_STATUSES:
            raise ValidationError("status filter must be 'ACTIVE', 'REPLACED', or 'ENDED'.")

        norm_ay = parse_uuid(academic_year_id, "academic_year_id") if academic_year_id else None
        norm_cls = parse_uuid(class_id, "class_id") if class_id else None
        norm_sec = parse_uuid(section_id, "section_id") if section_id else None
        norm_sub = parse_uuid(subject_id, "subject_id") if subject_id else None
        norm_tid = parse_uuid(teacher_id, "teacher_id") if teacher_id else None

        class_teachers: list[dict[str, Any]] = []
        subject_teachers: list[dict[str, Any]] = []

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                if clean_type in (None, "CLASS_TEACHER"):
                    ctas = self._cta_repo.list_by_school(
                        cur,
                        norm_school,
                        academic_year_id=norm_ay,
                        class_id=norm_cls,
                        section_id=norm_sec,
                        teacher_id=norm_tid,
                        status=clean_status,
                        include_history=include_history,
                        limit=limit,
                        offset=offset,
                    )
                    class_teachers = [_serialize_cta_row(r) for r in ctas]

                if clean_type in (None, "SUBJECT_TEACHER"):
                    maps = self._mapping_repo.list_by_school(
                        cur,
                        norm_school,
                        academic_year_id=norm_ay,
                        class_id=norm_cls,
                        section_id=norm_sec,
                        subject_id=norm_sub,
                        teacher_id=norm_tid,
                        only_assigned_teachers=True,
                        limit=limit,
                        offset=offset,
                    )
                    subject_teachers = [_serialize_subject_teacher_row(m) for m in maps]

        return {
            "class_teacher_assignments": class_teachers,
            "subject_teacher_assignments": subject_teachers,
        }

    def list_reconciliation_candidates(self, school_id: str) -> list[dict[str, Any]]:
        norm_school = parse_uuid(school_id, "school_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                rows = self._cta_repo.list_unreconciled_legacy_sections(cur, norm_school)
        return [_serialize_unreconciled_legacy(r) for r in rows]
