"""School-scoped class section management service."""

from __future__ import annotations

from typing import Any

import psycopg2

from app.database.pool import DatabaseManager, sanitize_db_error
from app.repositories.audit_repository import AuditRepository
from app.repositories.class_repository import ClassRepository
from app.repositories.section_repository import SectionRepository, SectionRow
from app.services.academic_helpers import validate_allowed_fields
from app.utils.exceptions import NotFoundError, ValidationError
from app.utils.validators import parse_positive_int, parse_uuid, require_non_empty_str

ALLOWED_CREATE_FIELDS = frozenset({"class_id", "name", "capacity", "is_active"})
ALLOWED_UPDATE_FIELDS = frozenset({"name", "capacity", "is_active"})


def serialize_section(row: SectionRow, *, include_teacher: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": row.id,
        "school_id": row.school_id,
        "class_id": row.class_id,
        "class_code": row.class_code,
        "class_name": row.class_name,
        "name": row.name,
        "capacity": row.capacity,
        "is_active": row.is_active,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }
    if include_teacher:
        out["class_teacher_id"] = row.class_teacher_id
        out["class_teacher_code"] = row.class_teacher_code
        out["class_teacher_name"] = row.class_teacher_name
    return out


def _parse_capacity(val: Any) -> int | None:
    if val is None:
        return None
    if isinstance(val, bool):
        raise ValidationError("Field 'capacity' must be a positive integer or null.")
    return parse_positive_int(val, "capacity", minimum=1, maximum=500)


class SectionService:
    """Manages class sections within trusted school scope."""

    def __init__(
        self,
        db: DatabaseManager,
        *,
        repo: SectionRepository | None = None,
        class_repo: ClassRepository | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._repo = repo or SectionRepository()
        self._class_repo = class_repo or ClassRepository()
        self._audit_repo = audit_repo or AuditRepository()

    def create_section(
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
        validate_allowed_fields(payload, ALLOWED_CREATE_FIELDS, "section")

        class_id = parse_uuid(payload.get("class_id"), "class_id")
        name = require_non_empty_str(payload.get("name"), "name", 30)
        capacity = _parse_capacity(payload.get("capacity"))
        is_active = payload.get("is_active", True)
        if not isinstance(is_active, bool):
            raise ValidationError("Field 'is_active' must be a boolean.")

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    parent_cls = self._class_repo.get_by_id(cur, norm_school, class_id)
                    if parent_cls is None:
                        raise NotFoundError("Target class not found for this school.")
                    if not parent_cls.is_active:
                        raise ValidationError("Cannot create a section under an inactive class.")

                    created = self._repo.create(
                        cur,
                        school_id=norm_school,
                        class_id=class_id,
                        name=name,
                        capacity=capacity,
                        is_active=is_active,
                    )
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action="ACADEMIC_SECTION_CREATED",
                        category="ACADEMICS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="SECTION",
                        entity_id=created.id,
                        entity_code=f"{created.class_code}-{created.name}",
                        details={"after": serialize_section(created)},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc
        return serialize_section(created)

    def list_sections(
        self,
        school_id: str,
        *,
        class_id: str | None = None,
        is_active: bool | None = None,
        include_teacher: bool = True,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_cid = parse_uuid(class_id, "class_id") if class_id else None
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                rows = self._repo.list_by_school(
                    cur,
                    norm_school,
                    class_id=norm_cid,
                    is_active=is_active,
                    limit=limit,
                    offset=offset,
                )
        return [serialize_section(r, include_teacher=include_teacher) for r in rows]

    def get_section(self, *, school_id: str, section_id: str, include_teacher: bool = True) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_sec = parse_uuid(section_id, "section_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                row = self._repo.get_by_id(cur, norm_school, norm_sec)
                if row is None:
                    raise NotFoundError("Section not found for this school.")
        return serialize_section(row, include_teacher=include_teacher)

    def update_section(
        self,
        *,
        school_id: str,
        section_id: str,
        payload: dict[str, Any],
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_sec = parse_uuid(section_id, "section_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_UPDATE_FIELDS, "section")

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    existing = self._repo.get_by_id(cur, norm_school, norm_sec)
                    if existing is None:
                        raise NotFoundError("Section not found for this school.")

                    new_name = (
                        require_non_empty_str(payload["name"], "name", 30)
                        if "name" in payload
                        else existing.name
                    )
                    new_cap = _parse_capacity(payload["capacity"]) if "capacity" in payload else existing.capacity
                    if "is_active" in payload:
                        if not isinstance(payload["is_active"], bool):
                            raise ValidationError("Field 'is_active' must be a boolean.")
                        new_active = payload["is_active"]
                    else:
                        new_active = existing.is_active

                    updated = self._repo.update_fields(
                        cur,
                        school_id=norm_school,
                        section_id=norm_sec,
                        name=new_name,
                        capacity=new_cap,
                        is_active=new_active,
                    )
                    action = (
                        ("ACADEMIC_SECTION_ACTIVATED" if updated.is_active else "ACADEMIC_SECTION_DEACTIVATED")
                        if existing.is_active != updated.is_active
                        else "ACADEMIC_SECTION_UPDATED"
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
                        entity_type="SECTION",
                        entity_id=updated.id,
                        entity_code=f"{updated.class_code}-{updated.name}",
                        details={"before": serialize_section(existing), "after": serialize_section(updated)},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc
        return serialize_section(updated)

