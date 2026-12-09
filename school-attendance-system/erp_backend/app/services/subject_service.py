"""School-scoped subject catalog management service."""

from __future__ import annotations

from typing import Any

import psycopg2

from app.database.pool import DatabaseManager, sanitize_db_error
from app.repositories.audit_repository import AuditRepository
from app.repositories.subject_repository import SubjectRepository, SubjectRow
from app.services.academic_helpers import validate_allowed_fields
from app.utils.exceptions import NotFoundError, ValidationError
from app.utils.validators import parse_uuid, require_non_empty_str

VALID_SUBJECT_TYPES = frozenset({"CORE", "ELECTIVE", "LAB", "ACTIVITY"})
ALLOWED_CREATE_FIELDS = frozenset({"subject_code", "name", "subject_type", "is_active"})
ALLOWED_UPDATE_FIELDS = frozenset({"subject_code", "name", "subject_type", "is_active"})


def serialize_subject(row: SubjectRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "school_id": row.school_id,
        "subject_code": row.subject_code,
        "name": row.name,
        "subject_type": row.subject_type,
        "is_active": row.is_active,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


class SubjectService:
    """Manages school-specific subjects following validated schema constraints."""

    def __init__(
        self,
        db: DatabaseManager,
        *,
        repo: SubjectRepository | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._repo = repo or SubjectRepository()
        self._audit_repo = audit_repo or AuditRepository()

    def create_subject(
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
        validate_allowed_fields(payload, ALLOWED_CREATE_FIELDS, "subject")

        subject_code = require_non_empty_str(payload.get("subject_code"), "subject_code", 40).upper()
        name = require_non_empty_str(payload.get("name"), "name", 100)
        subject_type = str(payload.get("subject_type") or "CORE").strip().upper()
        if subject_type not in VALID_SUBJECT_TYPES:
            raise ValidationError("subject_type must be one of: CORE, ELECTIVE, LAB, ACTIVITY.")
        is_active = payload.get("is_active", True)
        if not isinstance(is_active, bool):
            raise ValidationError("Field 'is_active' must be a boolean.")

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    created = self._repo.create(
                        cur,
                        school_id=norm_school,
                        subject_code=subject_code,
                        name=name,
                        subject_type=subject_type,
                        is_active=is_active,
                    )
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action="ACADEMIC_SUBJECT_CREATED",
                        category="ACADEMICS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="SUBJECT",
                        entity_id=created.id,
                        entity_code=created.subject_code,
                        details={"after": serialize_subject(created)},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc
        return serialize_subject(created)

    def list_subjects(
        self,
        school_id: str,
        *,
        subject_type: str | None = None,
        is_active: bool | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        norm_school = parse_uuid(school_id, "school_id")
        clean_type: str | None = None
        if subject_type:
            clean_type = subject_type.strip().upper()
            if clean_type not in VALID_SUBJECT_TYPES:
                raise ValidationError("Invalid subject_type filter. Allowed: CORE, ELECTIVE, LAB, ACTIVITY.")

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                rows = self._repo.list_by_school(
                    cur,
                    norm_school,
                    subject_type=clean_type,
                    is_active=is_active,
                    limit=limit,
                    offset=offset,
                )
        return [serialize_subject(r) for r in rows]

    def get_subject(self, *, school_id: str, subject_id: str) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_sub = parse_uuid(subject_id, "subject_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                row = self._repo.get_by_id(cur, norm_school, norm_sub)
                if row is None:
                    raise NotFoundError("Subject not found for this school.")
        return serialize_subject(row)

    def update_subject(
        self,
        *,
        school_id: str,
        subject_id: str,
        payload: dict[str, Any],
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_sub = parse_uuid(subject_id, "subject_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_UPDATE_FIELDS, "subject")

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    existing = self._repo.get_by_id(cur, norm_school, norm_sub)
                    if existing is None:
                        raise NotFoundError("Subject not found for this school.")

                    new_code = (
                        require_non_empty_str(payload["subject_code"], "subject_code", 40).upper()
                        if "subject_code" in payload
                        else existing.subject_code
                    )
                    new_name = (
                        require_non_empty_str(payload["name"], "name", 100)
                        if "name" in payload
                        else existing.name
                    )
                    if "subject_type" in payload:
                        new_type = str(payload["subject_type"] or "").strip().upper()
                        if new_type not in VALID_SUBJECT_TYPES:
                            raise ValidationError("subject_type must be one of: CORE, ELECTIVE, LAB, ACTIVITY.")
                    else:
                        new_type = existing.subject_type
                    if "is_active" in payload:
                        if not isinstance(payload["is_active"], bool):
                            raise ValidationError("Field 'is_active' must be a boolean.")
                        new_active = payload["is_active"]
                    else:
                        new_active = existing.is_active

                    updated = self._repo.update_fields(
                        cur,
                        school_id=norm_school,
                        subject_id=norm_sub,
                        subject_code=new_code,
                        name=new_name,
                        subject_type=new_type,
                        is_active=new_active,
                    )
                    action = (
                        ("ACADEMIC_SUBJECT_ACTIVATED" if updated.is_active else "ACADEMIC_SUBJECT_DEACTIVATED")
                        if existing.is_active != updated.is_active
                        else "ACADEMIC_SUBJECT_UPDATED"
                    )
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
                        entity_type="SUBJECT",
                        entity_id=updated.id,
                        entity_code=updated.subject_code,
                        details={"before": serialize_subject(existing), "after": serialize_subject(updated)},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc
        return serialize_subject(updated)

