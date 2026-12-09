"""School-scoped class-subject mapping service (class_subjects)."""

from __future__ import annotations

from typing import Any

import psycopg2

from app.database.pool import DatabaseManager, sanitize_db_error
from app.repositories.academic_mapping_repository import AcademicMappingRepository, ClassSubjectRow
from app.repositories.academic_session_repository import AcademicSessionRepository
from app.repositories.audit_repository import AuditRepository
from app.repositories.class_repository import ClassRepository
from app.repositories.section_repository import SectionRepository
from app.repositories.subject_repository import SubjectRepository
from app.repositories.teacher_assignment_repository import TeacherAssignmentRepository
from app.services.academic_helpers import validate_allowed_fields, validate_eligible_academic_teacher
from app.utils.exceptions import ConflictError, NotFoundError, ValidationError
from app.utils.validators import parse_uuid

ALLOWED_CREATE_FIELDS = frozenset(
    {"academic_year_id", "class_id", "section_id", "subject_id", "is_mandatory", "teacher_id"}
)
ALLOWED_UPDATE_FIELDS = frozenset({"is_mandatory", "teacher_id"})


def serialize_mapping(row: ClassSubjectRow, *, include_teacher: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": row.id,
        "school_id": row.school_id,
        "academic_year_id": row.academic_year_id,
        "academic_year_code": row.academic_year_code,
        "academic_year_status": row.academic_year_status,
        "class_id": row.class_id,
        "class_code": row.class_code,
        "class_name": row.class_name,
        "section_id": row.section_id,
        "section_name": row.section_name,
        "subject_id": row.subject_id,
        "subject_code": row.subject_code,
        "subject_name": row.subject_name,
        "subject_type": row.subject_type,
        "is_mandatory": row.is_mandatory,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }
    if include_teacher:
        out["teacher_id"] = row.teacher_id
        out["teacher_code"] = row.teacher_code
        out["teacher_name"] = row.teacher_name
    return out


class AcademicMappingService:
    """Manages school-scoped class_subjects configuration with strict tenant & reference checks."""

    def __init__(
        self,
        db: DatabaseManager,
        *,
        mapping_repo: AcademicMappingRepository | None = None,
        session_repo: AcademicSessionRepository | None = None,
        class_repo: ClassRepository | None = None,
        section_repo: SectionRepository | None = None,
        subject_repo: SubjectRepository | None = None,
        teacher_repo: TeacherAssignmentRepository | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._mapping_repo = mapping_repo or AcademicMappingRepository()
        self._session_repo = session_repo or AcademicSessionRepository()
        self._class_repo = class_repo or ClassRepository()
        self._section_repo = section_repo or SectionRepository()
        self._subject_repo = subject_repo or SubjectRepository()
        self._teacher_repo = teacher_repo or TeacherAssignmentRepository()
        self._audit_repo = audit_repo or AuditRepository()

    def create_mapping(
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
        validate_allowed_fields(payload, ALLOWED_CREATE_FIELDS, "class_subject_mapping")

        year_id = parse_uuid(payload.get("academic_year_id"), "academic_year_id")
        class_id = parse_uuid(payload.get("class_id"), "class_id")
        section_id = parse_uuid(payload["section_id"], "section_id") if payload.get("section_id") else None
        subject_id = parse_uuid(payload.get("subject_id"), "subject_id")
        teacher_id = parse_uuid(payload["teacher_id"], "teacher_id") if payload.get("teacher_id") else None

        is_mandatory = payload.get("is_mandatory", True)
        if not isinstance(is_mandatory, bool):
            raise ValidationError("Field 'is_mandatory' must be a boolean.")

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    session = self._session_repo.get_by_id(cur, norm_school, year_id)
                    if session is None:
                        raise NotFoundError("Academic session not found for this school.")
                    if session.status == "CLOSED":
                        raise ConflictError(
                            "Cannot add subject mappings to a closed academic session.",
                            error_code="SESSION_CLOSED",
                        )

                    cls = self._class_repo.get_by_id(cur, norm_school, class_id)
                    if cls is None:
                        raise NotFoundError("Class not found for this school.")
                    if not cls.is_active:
                        raise ValidationError("Cannot map subjects to an inactive class.", error_code="INACTIVE_REFERENCE")

                    if section_id is not None:
                        sec = self._section_repo.get_by_id(cur, norm_school, section_id)
                        if sec is None:
                            raise NotFoundError("Section not found for this school.")
                        if sec.class_id != class_id:
                            raise ValidationError(
                                "Section does not belong to the specified class.",
                                error_code="SECTION_CLASS_MISMATCH",
                            )
                        if not sec.is_active:
                            raise ValidationError("Cannot map subjects to an inactive section.", error_code="INACTIVE_REFERENCE")

                    sub = self._subject_repo.get_by_id(cur, norm_school, subject_id)
                    if sub is None:
                        raise NotFoundError("Subject not found for this school.")
                    if not sub.is_active:
                        raise ValidationError("Cannot assign an inactive subject.", error_code="INACTIVE_REFERENCE")

                    if teacher_id is not None:
                        validate_eligible_academic_teacher(
                            cur, self._teacher_repo, school_id=norm_school, teacher_id=teacher_id
                        )

                    created = self._mapping_repo.create(
                        cur,
                        school_id=norm_school,
                        academic_year_id=year_id,
                        class_id=class_id,
                        section_id=section_id,
                        subject_id=subject_id,
                        is_mandatory=is_mandatory,
                        teacher_id=teacher_id,
                    )
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action="ACADEMIC_CLASS_SUBJECT_CREATED",
                        category="ACADEMICS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="CLASS_SUBJECT",
                        entity_id=created.id,
                        entity_code=f"{created.class_code}:{created.subject_code}",
                        details={"after": serialize_mapping(created)},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc
        return serialize_mapping(created)

    def list_mappings(
        self,
        school_id: str,
        *,
        academic_year_id: str | None = None,
        class_id: str | None = None,
        section_id: str | None = None,
        subject_id: str | None = None,
        include_teacher: bool = True,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_ay = parse_uuid(academic_year_id, "academic_year_id") if academic_year_id else None
        norm_cls = parse_uuid(class_id, "class_id") if class_id else None
        norm_sec = parse_uuid(section_id, "section_id") if section_id else None
        norm_sub = parse_uuid(subject_id, "subject_id") if subject_id else None

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                rows = self._mapping_repo.list_by_school(
                    cur,
                    norm_school,
                    academic_year_id=norm_ay,
                    class_id=norm_cls,
                    section_id=norm_sec,
                    subject_id=norm_sub,
                    limit=limit,
                    offset=offset,
                )
        return [serialize_mapping(r, include_teacher=include_teacher) for r in rows]

    def update_mapping(
        self,
        *,
        school_id: str,
        mapping_id: str,
        payload: dict[str, Any],
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_mid = parse_uuid(mapping_id, "mapping_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_UPDATE_FIELDS, "class_subject_mapping")

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    existing = self._mapping_repo.get_by_id(cur, norm_school, norm_mid)
                    if existing is None:
                        raise NotFoundError("Class-subject mapping not found for this school.")
                    if existing.academic_year_status == "CLOSED":
                        raise ConflictError(
                            "Mappings in a closed academic session are read-only.",
                            error_code="SESSION_CLOSED",
                        )

                    if "is_mandatory" in payload:
                        if not isinstance(payload["is_mandatory"], bool):
                            raise ValidationError("Field 'is_mandatory' must be a boolean.")
                        new_mandatory = payload["is_mandatory"]
                        if (
                            existing.is_mandatory
                            and not new_mandatory
                            and self._mapping_repo.has_downstream_exam_references(
                                cur,
                                school_id=norm_school,
                                academic_year_id=existing.academic_year_id,
                                class_id=existing.class_id,
                                subject_id=existing.subject_id,
                            )
                        ):
                            raise ConflictError(
                                "Cannot alter compulsory status for a mapping already referenced by examinations.",
                                error_code="REFERENCED_BY_EXAMS",
                            )
                    else:
                        new_mandatory = existing.is_mandatory

                    if "teacher_id" in payload:
                        raw_tid = payload["teacher_id"]
                        if raw_tid is None:
                            new_teacher_id = None
                        else:
                            new_teacher_id = parse_uuid(raw_tid, "teacher_id")
                            validate_eligible_academic_teacher(
                                cur, self._teacher_repo, school_id=norm_school, teacher_id=new_teacher_id
                            )
                    else:
                        new_teacher_id = existing.teacher_id

                    updated = self._mapping_repo.update_fields(
                        cur,
                        school_id=norm_school,
                        mapping_id=norm_mid,
                        is_mandatory=new_mandatory,
                        teacher_id=new_teacher_id,
                    )
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action="ACADEMIC_CLASS_SUBJECT_UPDATED",
                        category="ACADEMICS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="CLASS_SUBJECT",
                        entity_id=updated.id,
                        entity_code=f"{updated.class_code}:{updated.subject_code}",
                        details={"before": serialize_mapping(existing), "after": serialize_mapping(updated)},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc
        return serialize_mapping(updated)

