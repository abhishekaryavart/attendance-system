"""School-scoped guardian, family relationship history & sibling service (Step 7C)."""

from __future__ import annotations

from typing import Any

import psycopg2

from app.database.pool import DatabaseManager, sanitize_db_error
from app.repositories.audit_repository import AuditRepository
from app.repositories.guardian_repository import GuardianRepository, GuardianRow, StudentGuardianLinkRow
from app.repositories.student_repository import StudentRepository
from app.services.academic_helpers import validate_allowed_fields
from app.utils.exceptions import ConflictError, NotFoundError, ValidationError
from app.utils.validators import parse_uuid, require_non_empty_str

VALID_RELATIONSHIPS = frozenset({"FATHER", "MOTHER", "GUARDIAN", "OTHER"})
ALLOWED_GUARDIAN_CREATE_FIELDS = frozenset(
    {"full_name", "mobile", "alternate_mobile", "email", "occupation", "address"}
)
ALLOWED_GUARDIAN_UPDATE_FIELDS = frozenset(
    {"full_name", "mobile", "alternate_mobile", "email", "occupation", "address", "is_active"}
)
ALLOWED_LINK_CREATE_FIELDS = frozenset(
    {
        "guardian_id",
        "relationship",
        "is_primary_contact",
        "is_emergency_contact",
        "is_fee_payer",
        "can_pickup",
        "confirm_existing_guardian",
    }
)
ALLOWED_LINK_UPDATE_FIELDS = frozenset(
    {"relationship", "is_primary_contact", "is_emergency_contact", "is_fee_payer", "can_pickup", "is_active", "end_reason"}
)


def serialize_guardian(row: GuardianRow, *, minimal: bool = False) -> dict[str, Any]:
    if minimal:
        return {
            "id": row.id,
            "school_id": row.school_id,
            "full_name": row.full_name,
            "mobile": row.mobile,
            "is_active": row.is_active,
        }
    return {
        "id": row.id,
        "school_id": row.school_id,
        "full_name": row.full_name,
        "mobile": row.mobile,
        "alternate_mobile": row.alternate_mobile,
        "email": row.email,
        "occupation": row.occupation,
        "address": row.address,
        "photo_file_id": row.photo_file_id,
        "photo_download_url": f"/api/erp/files/{row.photo_file_id}/download" if row.photo_file_id else None,
        "is_active": row.is_active,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def serialize_guardian_link(row: StudentGuardianLinkRow, *, minimal: bool = False) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": row.id,
        "school_id": row.school_id,
        "student_id": row.student_id,
        "student_code": row.student_code,
        "student_name": row.student_name,
        "guardian_id": row.guardian_id,
        "guardian_name": row.guardian_name,
        "guardian_mobile": row.guardian_mobile,
        "relationship": row.relationship,
        "is_primary_contact": row.is_primary_contact,
        "is_emergency_contact": row.is_emergency_contact,
        "is_fee_payer": row.is_fee_payer,
        "is_active": row.is_active,
    }
    if not minimal:
        base.update(
            {
                "guardian_email": row.guardian_email,
                "guardian_photo_file_id": row.guardian_photo_file_id,
                "can_pickup": row.can_pickup,
                "ended_at": row.ended_at.isoformat() if row.ended_at else None,
                "ended_by": row.ended_by,
                "end_reason": row.end_reason,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
        )
    return base


class GuardianService:
    """Manages guardians, non-destructive link history, and verified sibling derivation."""

    def __init__(
        self,
        db: DatabaseManager,
        *,
        repo: GuardianRepository | None = None,
        student_repo: StudentRepository | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._repo = repo or GuardianRepository()
        self._student_repo = student_repo or StudentRepository()
        self._audit_repo = audit_repo or AuditRepository()

    def create_guardian(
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
        validate_allowed_fields(payload, ALLOWED_GUARDIAN_CREATE_FIELDS, "guardian")

        full_name = require_non_empty_str(payload.get("full_name"), "full_name", 120)
        mobile = require_non_empty_str(payload.get("mobile"), "mobile", 20)
        alt_mobile = require_non_empty_str(payload["alternate_mobile"], "alternate_mobile", 20) if payload.get("alternate_mobile") else None
        email = require_non_empty_str(payload["email"], "email", 255) if payload.get("email") else None
        occupation = require_non_empty_str(payload["occupation"], "occupation", 100) if payload.get("occupation") else None
        address = str(payload["address"]).strip() if payload.get("address") else None

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                # Never auto-merge by name or mobile: always create a dedicated guardian record
                created = self._repo.create(
                    cur,
                    school_id=norm_school,
                    full_name=full_name,
                    mobile=mobile,
                    alternate_mobile=alt_mobile,
                    email=email,
                    occupation=occupation,
                    address=address,
                )
                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=norm_school,
                    actor_user_id=norm_actor,
                    actor_user_code=actor_code,
                    actor_role=actor_role,
                    action="GUARDIAN_CREATED",
                    category="STUDENTS",
                    result="SUCCESS",
                    severity="INFO",
                    entity_type="GUARDIAN",
                    entity_id=created.id,
                    entity_code=created.mobile,
                    details={"after": serialize_guardian(created)},
                    ip_address=ip_address,
                    request_id=request_id,
                )
        return serialize_guardian(created)

    def list_guardians(
        self,
        school_id: str,
        *,
        search: str | None = None,
        is_active: bool | None = None,
        actor_role: str = "TEACHER_ADMIN",
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        norm_school = parse_uuid(school_id, "school_id")
        minimal = actor_role.strip().upper() == "CASHIER"
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                rows = self._repo.list_by_school(
                    cur, norm_school, search=search.strip() if search else None, is_active=is_active, limit=limit, offset=offset
                )
        return [serialize_guardian(r, minimal=minimal) for r in rows]

    def list_guardian_links(
        self,
        school_id: str,
        *,
        is_active: bool | None = True,
        actor_role: str = "TEACHER_ADMIN",
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        norm_school = parse_uuid(school_id, "school_id")
        minimal = actor_role.strip().upper() == "CASHIER"
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                rows = self._repo.list_links_by_school(
                    cur, norm_school, is_active=is_active, limit=limit, offset=offset
                )
        return [serialize_guardian_link(r, minimal=minimal) for r in rows]

    def get_guardian(self, *, school_id: str, guardian_id: str, actor_role: str = "TEACHER_ADMIN") -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_gid = parse_uuid(guardian_id, "guardian_id")
        minimal = actor_role.strip().upper() == "CASHIER"
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                row = self._repo.get_by_id(cur, norm_school, norm_gid)
                if row is None:
                    raise NotFoundError("Guardian not found for this school.")
                links = self._repo.list_links_for_guardian(cur, school_id=norm_school, guardian_id=norm_gid)
        out = serialize_guardian(row, minimal=minimal)
        out["linked_students"] = [serialize_guardian_link(l, minimal=minimal) for l in links]
        return out

    def update_guardian(
        self,
        *,
        school_id: str,
        guardian_id: str,
        payload: dict[str, Any],
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_gid = parse_uuid(guardian_id, "guardian_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_GUARDIAN_UPDATE_FIELDS, "guardian")

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                existing = self._repo.get_by_id(cur, norm_school, norm_gid)
                if existing is None:
                    raise NotFoundError("Guardian not found for this school.")
                if "is_active" in payload and not isinstance(payload["is_active"], bool):
                    raise ValidationError("is_active must be a boolean.")

                updated = self._repo.update_guardian(
                    cur,
                    school_id=norm_school,
                    guardian_id=norm_gid,
                    full_name=require_non_empty_str(payload["full_name"], "full_name", 120) if "full_name" in payload else existing.full_name,
                    mobile=require_non_empty_str(payload["mobile"], "mobile", 20) if "mobile" in payload else existing.mobile,
                    alternate_mobile=(require_non_empty_str(payload["alternate_mobile"], "alternate_mobile", 20) if payload["alternate_mobile"] else None) if "alternate_mobile" in payload else existing.alternate_mobile,
                    email=(require_non_empty_str(payload["email"], "email", 255) if payload["email"] else None) if "email" in payload else existing.email,
                    occupation=(require_non_empty_str(payload["occupation"], "occupation", 100) if payload["occupation"] else None) if "occupation" in payload else existing.occupation,
                    address=(str(payload["address"]).strip() if payload["address"] else None) if "address" in payload else existing.address,
                    is_active=payload["is_active"] if "is_active" in payload else existing.is_active,
                )
                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=norm_school,
                    actor_user_id=norm_actor,
                    actor_user_code=actor_code,
                    actor_role=actor_role,
                    action="GUARDIAN_UPDATED",
                    category="STUDENTS",
                    result="SUCCESS",
                    severity="INFO",
                    entity_type="GUARDIAN",
                    entity_id=updated.id,
                    entity_code=updated.mobile,
                    details={"updated_fields": sorted(payload.keys())},
                    ip_address=ip_address,
                    request_id=request_id,
                )
        return serialize_guardian(updated)

    def link_guardian_to_student(
        self,
        *,
        school_id: str,
        student_id: str,
        payload: dict[str, Any],
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_sid = parse_uuid(student_id, "student_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_LINK_CREATE_FIELDS, "student_guardian_link")

        gid = parse_uuid(payload.get("guardian_id"), "guardian_id")
        rel = require_non_empty_str(payload.get("relationship"), "relationship", 30).upper()
        if rel not in VALID_RELATIONSHIPS:
            raise ValidationError("relationship must be FATHER, MOTHER, GUARDIAN, or OTHER.")
        is_primary = bool(payload.get("is_primary_contact", False))
        is_emergency = bool(payload.get("is_emergency_contact", False))
        is_fee_payer = bool(payload.get("is_fee_payer", False))
        can_pickup = bool(payload.get("can_pickup", True))

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    stu = self._student_repo.get_by_id(cur, norm_school, norm_sid)
                    if stu is None:
                        raise NotFoundError("Student not found for this school.")
                    g_row = self._repo.get_by_id(cur, norm_school, gid)
                    if g_row is None or not g_row.is_active:
                        raise NotFoundError("Guardian not found or inactive for this school.")

                    # Prevent duplicate active link OR require explicit confirmation when sharing guardian across siblings
                    existing_links = self._repo.list_links_for_student(cur, school_id=norm_school, student_id=norm_sid)
                    if any(l.guardian_id == gid for l in existing_links):
                        raise ConflictError(
                            "Guardian is already actively linked to this student.",
                            error_code="DUPLICATE_GUARDIAN_LINK",
                        )

                    other_students = self._repo.count_active_linked_students(cur, school_id=norm_school, guardian_id=gid)
                    if other_students > 0 and not bool(payload.get("confirm_existing_guardian", False)):
                        raise ConflictError(
                            "Existing guardian is already linked to another student; set confirm_existing_guardian=true to confirm linking.",
                            error_code="EXISTING_GUARDIAN_CONFIRMATION_REQUIRED",
                        )

                    created = self._repo.link_student(
                        cur,
                        school_id=norm_school,
                        student_id=norm_sid,
                        guardian_id=gid,
                        relationship=rel,
                        is_primary_contact=is_primary,
                        is_emergency_contact=is_emergency,
                        is_fee_payer=is_fee_payer,
                        can_pickup=can_pickup,
                    )
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action="STUDENT_GUARDIAN_LINKED",
                        category="STUDENTS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="STUDENT",
                        entity_id=stu.id,
                        entity_code=stu.student_code,
                        details={"after": serialize_guardian_link(created)},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            if "uq_student_guardians_active_pair" in str(exc):
                raise ConflictError("Guardian is already actively linked to this student.", error_code="DUPLICATE_GUARDIAN_LINK") from exc
            raise sanitize_db_error(exc) from exc
        return serialize_guardian_link(created)

    def update_or_end_student_guardian(
        self,
        *,
        school_id: str,
        student_id: str,
        link_id: str,
        payload: dict[str, Any],
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_sid = parse_uuid(student_id, "student_id")
        norm_lid = parse_uuid(link_id, "link_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_LINK_UPDATE_FIELDS, "student_guardian_link")

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                existing = self._repo.get_link_by_id(cur, norm_school, norm_lid)
                if existing is None or existing.student_id != norm_sid:
                    raise NotFoundError("Student guardian relationship not found.")
                if not existing.is_active:
                    raise ConflictError(
                        "Cannot modify an already ended historical guardian relationship.",
                        error_code="GUARDIAN_LINK_ALREADY_ENDED",
                    )

                if payload.get("is_active") is False:
                    reason = require_non_empty_str(payload.get("end_reason") or "Ended by administrator", "end_reason", 200)
                    updated = self._repo.soft_end_link(
                        cur, school_id=norm_school, link_id=norm_lid, ended_by=norm_actor, end_reason=reason
                    )
                    action = "STUDENT_GUARDIAN_UNLINKED"
                else:
                    rel = existing.relationship
                    if "relationship" in payload:
                        rel = require_non_empty_str(payload["relationship"], "relationship", 30).upper()
                        if rel not in VALID_RELATIONSHIPS:
                            raise ValidationError("relationship must be FATHER, MOTHER, GUARDIAN, or OTHER.")
                    updated = self._repo.update_link(
                        cur,
                        school_id=norm_school,
                        link_id=norm_lid,
                        relationship=rel,
                        is_primary_contact=bool(payload["is_primary_contact"]) if "is_primary_contact" in payload else existing.is_primary_contact,
                        is_emergency_contact=bool(payload["is_emergency_contact"]) if "is_emergency_contact" in payload else existing.is_emergency_contact,
                        is_fee_payer=bool(payload["is_fee_payer"]) if "is_fee_payer" in payload else existing.is_fee_payer,
                        can_pickup=bool(payload["can_pickup"]) if "can_pickup" in payload else existing.can_pickup,
                    )
                    action = "STUDENT_GUARDIAN_UPDATED"

                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=norm_school,
                    actor_user_id=norm_actor,
                    actor_user_code=actor_code,
                    actor_role=actor_role,
                    action=action,
                    category="STUDENTS",
                    result="SUCCESS",
                    severity="INFO",
                    entity_type="STUDENT",
                    entity_id=norm_sid,
                    entity_code=existing.student_code,
                    details={"before": serialize_guardian_link(existing), "after": serialize_guardian_link(updated)},
                    ip_address=ip_address,
                    request_id=request_id,
                )
        return serialize_guardian_link(updated)

    def list_student_guardians(
        self,
        *,
        school_id: str,
        student_id: str,
        include_history: bool = False,
        actor_role: str = "TEACHER_ADMIN",
    ) -> list[dict[str, Any]]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_sid = parse_uuid(student_id, "student_id")
        role_upper = actor_role.strip().upper()
        minimal = role_upper == "CASHIER"
        if role_upper == "CASHIER" and include_history:
            include_history = False

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                if self._student_repo.get_by_id(cur, norm_school, norm_sid) is None:
                    raise NotFoundError("Student not found for this school.")
                rows = self._repo.list_links_for_student(
                    cur, school_id=norm_school, student_id=norm_sid, include_history=include_history
                )
        return [serialize_guardian_link(r, minimal=minimal) for r in rows]

    def list_siblings(self, *, school_id: str, student_id: str) -> list[dict[str, Any]]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_sid = parse_uuid(student_id, "student_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                if self._student_repo.get_by_id(cur, norm_school, norm_sid) is None:
                    raise NotFoundError("Student not found for this school.")
                return self._repo.list_siblings_for_student(cur, school_id=norm_school, student_id=norm_sid)
