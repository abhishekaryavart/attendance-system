"""Service for Step 12 School Notice Communication Management (Draft, Publish, Archive & Audience Visibility)."""

from __future__ import annotations

from typing import Any

from app.database.pool import DatabaseManager
from app.repositories.audit_repository import AuditRepository
from app.repositories.communication_repository import (
    CommunicationRepository,
    encode_notice_event_type,
)
from app.utils.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.utils.validators import parse_uuid, require_non_empty_str

VALID_NOTICE_CATEGORIES = frozenset({"EXAMINATION", "HOLIDAY", "FEE", "GENERAL"})
VALID_NOTICE_STATES = frozenset({"DRAFT", "PUBLISHED", "ARCHIVED"})
VALID_AUDIENCE_SCOPES = frozenset(
    {
        "SCHOOL_WIDE",
        "CLASS",
        "SECTION",
        "ALL_TEACHERS",
        "SPECIFIC_TEACHERS",
    }
)


class CommunicationService:
    """Lightweight school notice service reusing `communication_messages` (`IN_APP`, `MANUAL`)."""

    def __init__(
        self,
        *,
        db: DatabaseManager,
        repo: CommunicationRepository | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._repo = repo or CommunicationRepository()
        self._audit_repo = audit_repo or AuditRepository()

    @staticmethod
    def _parse_category(raw: Any, *, default: str | None = "GENERAL") -> str:
        if raw is None or raw == "":
            if default is not None:
                return default
            raise ValidationError("Field 'category' is required.")
        cat = require_non_empty_str(raw, "category", max_length=30).upper()
        if cat not in VALID_NOTICE_CATEGORIES:
            raise ValidationError(
                f"category must be one of {', '.join(sorted(VALID_NOTICE_CATEGORIES))}."
            )
        return cat

    def _parse_audience(
        self,
        cur,
        *,
        school_id: str,
        audience_scope_raw: Any,
        class_id_raw: Any,
        section_id_raw: Any,
        target_teacher_ids_raw: Any,
    ) -> tuple[str, str | None, str | None, dict[str, str]]:
        scope = require_non_empty_str(audience_scope_raw or "SCHOOL_WIDE", "audience_scope", max_length=30).upper()
        if scope not in VALID_AUDIENCE_SCOPES:
            raise ValidationError(
                f"audience_scope must be one of {', '.join(sorted(VALID_AUDIENCE_SCOPES))}."
            )

        if scope == "SCHOOL_WIDE":
            if class_id_raw or section_id_raw or target_teacher_ids_raw:
                raise ValidationError("SCHOOL_WIDE notices must not specify class_id, section_id, or target_teacher_ids.")
            return "ALL_PARENTS", None, None, {}

        if scope == "CLASS":
            cid = parse_uuid(class_id_raw, "class_id")
            if section_id_raw or target_teacher_ids_raw:
                raise ValidationError("CLASS notices require class_id only (no section_id or target_teacher_ids).")
            if not self._repo.verify_class_section(cur, school_id, cid, None):
                raise NotFoundError("Selected class not found in this school.")
            return "CLASS", cid, None, {}

        if scope == "SECTION":
            cid = parse_uuid(class_id_raw, "class_id")
            sid = parse_uuid(section_id_raw, "section_id")
            if target_teacher_ids_raw:
                raise ValidationError("SECTION notices must not specify target_teacher_ids.")
            if not self._repo.verify_class_section(cur, school_id, cid, sid):
                raise NotFoundError("Selected class/section combination not found in this school.")
            return "SECTION", cid, sid, {}

        if scope == "ALL_TEACHERS":
            if class_id_raw or section_id_raw or target_teacher_ids_raw:
                raise ValidationError("ALL_TEACHERS notices must not specify class_id, section_id, or target_teacher_ids.")
            return "STAFF", None, None, {}

        # SPECIFIC_TEACHERS
        if class_id_raw or section_id_raw:
            raise ValidationError("SPECIFIC_TEACHERS notices must not specify class_id or section_id.")
        if not isinstance(target_teacher_ids_raw, list) or not target_teacher_ids_raw:
            raise ValidationError("SPECIFIC_TEACHERS notices require a non-empty list of 'target_teacher_ids'.")
        if len(target_teacher_ids_raw) > 200:
            raise ValidationError("target_teacher_ids supports at most 200 staff members per notice.")

        unique_ids: list[str] = []
        seen: set[str] = set()
        for idx, raw_tid in enumerate(target_teacher_ids_raw):
            tid = parse_uuid(raw_tid, f"target_teacher_ids[{idx}]")
            if tid not in seen:
                seen.add(tid)
                unique_ids.append(tid)

        resolved = self._repo.resolve_active_teachers(cur, school_id, unique_ids)
        if len(resolved) != len(unique_ids):
            raise NotFoundError("One or more target_teacher_ids are not active teachers in this school.")
        return "STAFF", None, None, resolved

    def list_notices(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        state: str | None = None,
        category: str | None = None,
        class_id: str | None = None,
        section_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        role_upper = (actor_role or "").strip().upper()
        clean_state = state.strip().upper() if state and state.strip() else None
        if clean_state and clean_state not in VALID_NOTICE_STATES:
            raise ValidationError("state filter must be DRAFT, PUBLISHED, or ARCHIVED.")
        clean_cat = self._parse_category(category, default=None) if (category and category.strip()) else None
        cid = parse_uuid(class_id, "class_id") if class_id else None
        sid = parse_uuid(section_id, "section_id") if section_id else None

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                if role_upper == "TEACHER_ADMIN":
                    rows = self._repo.list_notices_for_admin(
                        cur,
                        school_id=school_id,
                        state=clean_state,
                        category=clean_cat,
                        class_id=cid,
                        section_id=sid,
                        limit=limit,
                        offset=offset,
                    )
                elif role_upper == "TEACHER":
                    if clean_state in ("DRAFT", "ARCHIVED"):
                        raise ForbiddenError(
                            "Teachers may only access PUBLISHED notices.",
                            error_code="NOTICE_STATE_FORBIDDEN",
                        )
                    rows = self._repo.list_published_notices_for_teacher(
                        cur,
                        school_id=school_id,
                        teacher_id=actor_id,
                        category=clean_cat,
                        class_id=cid,
                        section_id=sid,
                        limit=limit,
                        offset=offset,
                    )
                else:
                    raise ForbiddenError("Insufficient role permissions.", error_code="INSUFFICIENT_PERMISSION")

        return {
            "notices": [r.to_dict(include_target_teachers=False) for r in rows],
            "count": len(rows),
            "limit": limit,
            "offset": offset,
        }

    def get_notice_detail(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        notice_id: str,
    ) -> dict[str, Any]:
        nid = parse_uuid(notice_id, "notice_id")
        role_upper = (actor_role or "").strip().upper()

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                if role_upper == "TEACHER_ADMIN":
                    row = self._repo.get_notice_by_id(cur, school_id, nid, include_targets=True)
                    if row is None:
                        raise NotFoundError("Notice not found in this school.")
                    return {"notice": row.to_dict(include_target_teachers=True)}

                if role_upper == "TEACHER":
                    row = self._repo.get_published_notice_for_teacher(
                        cur,
                        school_id=school_id,
                        teacher_id=actor_id,
                        notice_id=nid,
                    )
                    if row is None:
                        raise ForbiddenError(
                            "Notice is unavailable or not authorized for your audience scope.",
                            error_code="NOTICE_ACCESS_FORBIDDEN",
                        )
                    return {"notice": row.to_dict(include_target_teachers=False)}

        raise ForbiddenError("Insufficient role permissions.", error_code="INSUFFICIENT_PERMISSION")

    def create_notice(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        if (actor_role or "").strip().upper() != "TEACHER_ADMIN":
            raise ForbiddenError("Only TEACHER_ADMIN can create notices.", error_code="INSUFFICIENT_PERMISSION")

        title = require_non_empty_str(payload.get("title") or payload.get("subject"), "title", max_length=200)
        body = require_non_empty_str(payload.get("body"), "body", max_length=5000)
        category = self._parse_category(payload.get("category"), default="GENERAL")
        publish_now = bool(payload.get("publish_now", False))

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                audience_type, cid, sid, target_teachers = self._parse_audience(
                    cur,
                    school_id=school_id,
                    audience_scope_raw=payload.get("audience_scope"),
                    class_id_raw=payload.get("class_id"),
                    section_id_raw=payload.get("section_id"),
                    target_teacher_ids_raw=payload.get("target_teacher_ids"),
                )
                created = self._repo.create_notice(
                    cur,
                    school_id=school_id,
                    title=title,
                    body=body,
                    event_type=encode_notice_event_type(category, archived=False),
                    audience_type=audience_type,
                    class_id=cid,
                    section_id=sid,
                    created_by=actor_id,
                    publish_now=publish_now,
                    target_teachers=target_teachers,
                )
                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=school_id,
                    actor_user_id=actor_id,
                    actor_user_code=actor_code,
                    actor_role="TEACHER_ADMIN",
                    action="NOTICE_PUBLISHED" if publish_now else "NOTICE_DRAFT_CREATED",
                    category="COMMUNICATION",
                    result="SUCCESS",
                    severity="INFO",
                    target_type="NOTICE",
                    target_id=created.id,
                    details={
                        "category": created.category,
                        "state": created.notice_state,
                        "audience_scope": created.audience_scope,
                        "class_id": cid,
                        "section_id": sid,
                        "targeted_teacher_count": created.targeted_staff_count,
                    },
                    ip_address=ip_address,
                    request_id=request_id,
                )
        return {"notice": created.to_dict(include_target_teachers=True)}

    def update_draft_notice(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
        notice_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        if (actor_role or "").strip().upper() != "TEACHER_ADMIN":
            raise ForbiddenError("Only TEACHER_ADMIN can edit notices.", error_code="INSUFFICIENT_PERMISSION")
        nid = parse_uuid(notice_id, "notice_id")
        if not payload:
            raise ValidationError("At least one updatable notice field is required.")

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                existing = self._repo.get_notice_by_id(cur, school_id, nid, for_update=True, include_targets=True)
                if existing is None:
                    raise NotFoundError("Notice not found in this school.")
                if existing.notice_state != "DRAFT":
                    raise ConflictError(
                        f"Only DRAFT notices can be edited (current state: {existing.notice_state}).",
                        error_code="NOTICE_NOT_EDITABLE",
                    )

                next_title = (
                    require_non_empty_str(payload.get("title") or payload.get("subject"), "title", max_length=200)
                    if ("title" in payload or "subject" in payload)
                    else existing.title
                )
                next_body = (
                    require_non_empty_str(payload["body"], "body", max_length=5000)
                    if "body" in payload
                    else existing.body
                )
                next_cat = (
                    self._parse_category(payload["category"], default=None)
                    if "category" in payload
                    else existing.category
                )

                audience_changed = any(
                    k in payload for k in ("audience_scope", "class_id", "section_id", "target_teacher_ids")
                )
                if audience_changed:
                    aud_type, cid, sid, target_teachers_opt = self._parse_audience(
                        cur,
                        school_id=school_id,
                        audience_scope_raw=payload.get("audience_scope", existing.audience_scope),
                        class_id_raw=payload.get("class_id", existing.class_id if "audience_scope" not in payload else None),
                        section_id_raw=payload.get("section_id", existing.section_id if "audience_scope" not in payload else None),
                        target_teacher_ids_raw=payload.get("target_teacher_ids"),
                    )
                else:
                    aud_type, cid, sid, target_teachers_opt = (
                        existing.audience_type,
                        existing.class_id,
                        existing.section_id,
                        None,
                    )

                updated = self._repo.update_draft_notice(
                    cur,
                    school_id=school_id,
                    notice_id=nid,
                    title=next_title,
                    body=next_body,
                    event_type=encode_notice_event_type(next_cat, archived=False),
                    audience_type=aud_type,
                    class_id=cid,
                    section_id=sid,
                    target_teachers=target_teachers_opt,
                )
                if updated is None:
                    raise ConflictError("Draft notice could not be updated.", error_code="NOTICE_NOT_EDITABLE")

                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=school_id,
                    actor_user_id=actor_id,
                    actor_user_code=actor_code,
                    actor_role="TEACHER_ADMIN",
                    action="NOTICE_DRAFT_UPDATED",
                    category="COMMUNICATION",
                    result="SUCCESS",
                    severity="INFO",
                    target_type="NOTICE",
                    target_id=updated.id,
                    details={"category": updated.category, "audience_scope": updated.audience_scope},
                    ip_address=ip_address,
                    request_id=request_id,
                )

        return {"notice": updated.to_dict(include_target_teachers=True)}

    def publish_notice(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
        notice_id: str,
    ) -> dict[str, Any]:
        if (actor_role or "").strip().upper() != "TEACHER_ADMIN":
            raise ForbiddenError("Only TEACHER_ADMIN can publish notices.", error_code="INSUFFICIENT_PERMISSION")
        nid = parse_uuid(notice_id, "notice_id")

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                existing = self._repo.get_notice_by_id(cur, school_id, nid, for_update=True)
                if existing is None:
                    raise NotFoundError("Notice not found in this school.")
                if existing.notice_state != "DRAFT":
                    raise ConflictError(
                        f"Only DRAFT notices can be published (current state: {existing.notice_state}).",
                        error_code="INVALID_NOTICE_STATE",
                    )

                published = self._repo.publish_notice(cur, school_id=school_id, notice_id=nid)
                assert published is not None
                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=school_id,
                    actor_user_id=actor_id,
                    actor_user_code=actor_code,
                    actor_role="TEACHER_ADMIN",
                    action="NOTICE_PUBLISHED",
                    category="COMMUNICATION",
                    result="SUCCESS",
                    severity="INFO",
                    target_type="NOTICE",
                    target_id=published.id,
                    details={"category": published.category, "audience_scope": published.audience_scope},
                    ip_address=ip_address,
                    request_id=request_id,
                )

        return {"notice": published.to_dict(include_target_teachers=True)}

    def archive_notice(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
        notice_id: str,
    ) -> dict[str, Any]:
        if (actor_role or "").strip().upper() != "TEACHER_ADMIN":
            raise ForbiddenError("Only TEACHER_ADMIN can archive notices.", error_code="INSUFFICIENT_PERMISSION")
        nid = parse_uuid(notice_id, "notice_id")

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                existing = self._repo.get_notice_by_id(cur, school_id, nid, for_update=True)
                if existing is None:
                    raise NotFoundError("Notice not found in this school.")
                if existing.notice_state == "ARCHIVED":
                    raise ConflictError("Notice is already ARCHIVED.", error_code="NOTICE_ALREADY_ARCHIVED")

                archived = self._repo.archive_notice(
                    cur,
                    school_id=school_id,
                    notice_id=nid,
                    archived_event_type=encode_notice_event_type(existing.category, archived=True),
                )
                assert archived is not None
                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=school_id,
                    actor_user_id=actor_id,
                    actor_user_code=actor_code,
                    actor_role="TEACHER_ADMIN",
                    action="NOTICE_ARCHIVED",
                    category="COMMUNICATION",
                    result="SUCCESS",
                    severity="INFO",
                    target_type="NOTICE",
                    target_id=archived.id,
                    details={"previous_state": existing.notice_state, "category": archived.category},
                    ip_address=ip_address,
                    request_id=request_id,
                )

        return {"notice": archived.to_dict(include_target_teachers=True)}
