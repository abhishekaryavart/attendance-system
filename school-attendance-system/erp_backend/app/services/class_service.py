"""School-scoped class configuration and Migration 014 progression service."""

from __future__ import annotations

from typing import Any

import psycopg2

from app.database.pool import DatabaseManager, sanitize_db_error
from app.repositories.audit_repository import AuditRepository
from app.repositories.class_repository import ClassRepository, ClassRow
from app.services.academic_helpers import validate_allowed_fields
from app.utils.exceptions import ConflictError, NotFoundError, ValidationError
from app.utils.validators import parse_positive_int, parse_uuid, require_non_empty_str

ALLOWED_CREATE_FIELDS = frozenset(
    {"class_code", "name", "numeric_order", "is_active", "next_class_id", "is_terminal"}
)
ALLOWED_UPDATE_FIELDS = frozenset(
    {"class_code", "name", "numeric_order", "is_active", "next_class_id", "is_terminal"}
)
ALLOWED_PROGRESSION_FIELDS = frozenset({"next_class_id", "is_terminal"})


def serialize_class(row: ClassRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "school_id": row.school_id,
        "class_code": row.class_code,
        "name": row.name,
        "numeric_order": row.numeric_order,
        "is_active": row.is_active,
        "next_class_id": row.next_class_id,
        "next_class_code": row.next_class_code,
        "next_class_name": row.next_class_name,
        "is_terminal": row.is_terminal,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _parse_numeric_order(val: Any) -> int:
    if isinstance(val, bool):
        raise ValidationError("Field 'numeric_order' must be an integer.")
    return parse_positive_int(val, "numeric_order", minimum=-50, maximum=1000)


def _map_class_db_error(exc: psycopg2.Error) -> Exception:
    msg = str(exc)
    if "PROGRESSION_CYCLE_DETECTED" in msg or "SELF_PROGRESSION_CYCLE" in msg:
        return ConflictError(
            "Circular class progression is forbidden.",
            error_code="PROGRESSION_CYCLE_DETECTED",
        )
    if "PROGRESSION_TARGET_REFERENCED" in msg:
        return ConflictError(
            "Cannot deactivate a class while another class references it as next_class_id.",
            error_code="PROGRESSION_TARGET_REFERENCED",
        )
    if "INACTIVE_PROGRESSION_TARGET" in msg:
        return ValidationError(
            "Cannot configure an inactive class as next_class_id.",
            error_code="INACTIVE_PROGRESSION_TARGET",
        )
    if "TERMINAL_WITH_NEXT_CLASS" in msg or "chk_classes_terminal_no_next" in msg:
        return ValidationError(
            "Terminal classes cannot have a next_class_id.",
            error_code="TERMINAL_WITH_NEXT_CLASS",
        )
    if "chk_classes_no_self_next" in msg:
        return ValidationError(
            "A class cannot reference itself as next_class_id.",
            error_code="SELF_PROGRESSION_CYCLE",
        )
    if "fk_classes_next_class" in msg or "INVALID_PROGRESSION_TARGET" in msg:
        return ValidationError(
            "Target next_class_id does not belong to this school.",
            error_code="INVALID_PROGRESSION_TARGET",
        )
    return sanitize_db_error(exc)


def _classify_state(row: ClassRow) -> str:
    if not row.is_active:
        return "INACTIVE"
    if row.is_terminal:
        return "TERMINAL"
    if row.next_class_id:
        return "CONFIGURED"
    return "UNCONFIGURED"


def _detect_cycle_from(adjacency: dict[str, str | None], start_id: str, candidate_next: str | None) -> bool:
    seen: set[str] = {start_id}
    curr = candidate_next
    steps = 0
    while curr is not None and steps < 500:
        if curr in seen:
            return True
        seen.add(curr)
        curr = adjacency.get(curr)
        steps += 1
    return False


class ClassService:
    """Manages school-specific classes and explicit progression configuration."""

    def __init__(
        self,
        db: DatabaseManager,
        *,
        repo: ClassRepository | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._repo = repo or ClassRepository()
        self._audit_repo = audit_repo or AuditRepository()

    def _validate_progression_pair(
        self,
        cur,
        *,
        school_id: str,
        class_id: str | None,
        next_class_id: str | None,
        is_terminal: bool,
    ) -> None:
        if is_terminal and next_class_id is not None:
            raise ValidationError(
                "A terminal class cannot configure a next_class_id.",
                error_code="TERMINAL_WITH_NEXT_CLASS",
            )
        if next_class_id is None:
            return
        if class_id is not None and next_class_id == class_id:
            raise ConflictError(
                "A class cannot reference itself as next_class_id.",
                error_code="SELF_PROGRESSION_CYCLE",
            )

        all_classes = {c.id: c for c in self._repo.list_all_for_school(cur, school_id)}
        target = all_classes.get(next_class_id)
        if target is None:
            raise ValidationError(
                "Target next_class_id not found in this school.",
                error_code="INVALID_PROGRESSION_TARGET",
            )
        if not target.is_active:
            raise ValidationError(
                "Cannot configure an inactive class as next_class_id.",
                error_code="INACTIVE_PROGRESSION_TARGET",
            )

        if class_id is not None:
            adjacency = {cid: c.next_class_id for cid, c in all_classes.items()}
            adjacency[class_id] = next_class_id
            if _detect_cycle_from(adjacency, class_id, next_class_id):
                raise ConflictError(
                    "Circular class progression cycle is not allowed.",
                    error_code="PROGRESSION_CYCLE_DETECTED",
                )

    def create_class(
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
        validate_allowed_fields(payload, ALLOWED_CREATE_FIELDS, "class")

        class_code = require_non_empty_str(payload.get("class_code"), "class_code", 40).upper()
        name = require_non_empty_str(payload.get("name"), "name", 60)
        numeric_order = _parse_numeric_order(payload.get("numeric_order", 0))
        is_active = payload.get("is_active", True)
        if not isinstance(is_active, bool):
            raise ValidationError("Field 'is_active' must be a boolean.")

        raw_terminal = payload.get("is_terminal", False)
        if not isinstance(raw_terminal, bool):
            raise ValidationError("Field 'is_terminal' must be a boolean.")
        raw_next = payload.get("next_class_id")
        next_class_id = parse_uuid(raw_next, "next_class_id") if raw_next is not None else None

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    self._repo.lock_school_for_progression(cur, norm_school)
                    self._validate_progression_pair(
                        cur,
                        school_id=norm_school,
                        class_id=None,
                        next_class_id=next_class_id,
                        is_terminal=raw_terminal,
                    )
                    created = self._repo.create(
                        cur,
                        school_id=norm_school,
                        class_code=class_code,
                        name=name,
                        numeric_order=numeric_order,
                        is_active=is_active,
                        next_class_id=next_class_id,
                        is_terminal=raw_terminal,
                    )
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action="ACADEMIC_CLASS_CREATED",
                        category="ACADEMICS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="CLASS",
                        entity_id=created.id,
                        entity_code=created.class_code,
                        details={"after": serialize_class(created)},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise _map_class_db_error(exc) from exc
        return serialize_class(created)

    def list_classes(
        self,
        school_id: str,
        *,
        is_active: bool | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        norm_school = parse_uuid(school_id, "school_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                rows = self._repo.list_by_school(cur, norm_school, is_active=is_active, limit=limit, offset=offset)
        return [serialize_class(r) for r in rows]

    def get_class(self, *, school_id: str, class_id: str) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_cid = parse_uuid(class_id, "class_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                row = self._repo.get_by_id(cur, norm_school, norm_cid)
                if row is None:
                    raise NotFoundError("Class not found for this school.")
        return serialize_class(row)

    def update_class(
        self,
        *,
        school_id: str,
        class_id: str,
        payload: dict[str, Any],
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_cid = parse_uuid(class_id, "class_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_UPDATE_FIELDS, "class")

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    self._repo.lock_school_for_progression(cur, norm_school)
                    existing = self._repo.get_by_id(cur, norm_school, norm_cid)
                    if existing is None:
                        raise NotFoundError("Class not found for this school.")

                    new_code = (
                        require_non_empty_str(payload["class_code"], "class_code", 40).upper()
                        if "class_code" in payload
                        else existing.class_code
                    )
                    new_name = (
                        require_non_empty_str(payload["name"], "name", 60)
                        if "name" in payload
                        else existing.name
                    )
                    new_order = (
                        _parse_numeric_order(payload["numeric_order"])
                        if "numeric_order" in payload
                        else existing.numeric_order
                    )
                    if "is_active" in payload:
                        if not isinstance(payload["is_active"], bool):
                            raise ValidationError("Field 'is_active' must be a boolean.")
                        new_active = payload["is_active"]
                    else:
                        new_active = existing.is_active

                    if existing.is_active and not new_active:
                        referrers = self._repo.list_referrers(cur, school_id=norm_school, target_class_id=norm_cid)
                        if referrers:
                            codes = ", ".join(r.class_code for r in referrers[:5])
                            raise ConflictError(
                                f"Cannot deactivate class '{existing.class_code}' while referenced as next_class_id by: {codes}. Reconfigure progression first.",
                                error_code="PROGRESSION_TARGET_REFERENCED",
                            )

                    if "is_terminal" in payload:
                        if not isinstance(payload["is_terminal"], bool):
                            raise ValidationError("Field 'is_terminal' must be a boolean.")
                        new_terminal = payload["is_terminal"]
                    else:
                        new_terminal = existing.is_terminal

                    if "next_class_id" in payload:
                        raw_next = payload["next_class_id"]
                        new_next = parse_uuid(raw_next, "next_class_id") if raw_next is not None else None
                    else:
                        new_next = existing.next_class_id

                    if new_terminal != existing.is_terminal or new_next != existing.next_class_id:
                        self._validate_progression_pair(
                            cur,
                            school_id=norm_school,
                            class_id=norm_cid,
                            next_class_id=new_next,
                            is_terminal=new_terminal,
                        )

                    updated = self._repo.update_fields(
                        cur,
                        school_id=norm_school,
                        class_id=norm_cid,
                        class_code=new_code,
                        name=new_name,
                        numeric_order=new_order,
                        is_active=new_active,
                        next_class_id=new_next,
                        is_terminal=new_terminal,
                    )

                    if existing.is_active != updated.is_active:
                        action = "ACADEMIC_CLASS_ACTIVATED" if updated.is_active else "ACADEMIC_CLASS_DEACTIVATED"
                    else:
                        action = "ACADEMIC_CLASS_UPDATED"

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
                        entity_type="CLASS",
                        entity_id=updated.id,
                        entity_code=updated.class_code,
                        details={"before": serialize_class(existing), "after": serialize_class(updated)},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise _map_class_db_error(exc) from exc
        return serialize_class(updated)

    def configure_class_progression(
        self,
        *,
        school_id: str,
        class_id: str,
        payload: dict[str, Any],
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_cid = parse_uuid(class_id, "class_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_PROGRESSION_FIELDS, "class_progression")

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    self._repo.lock_school_for_progression(cur, norm_school)
                    existing = self._repo.get_by_id(cur, norm_school, norm_cid)
                    if existing is None:
                        raise NotFoundError("Class not found for this school.")

                    if "is_terminal" in payload:
                        if not isinstance(payload["is_terminal"], bool):
                            raise ValidationError("Field 'is_terminal' must be a boolean.")
                        new_terminal = payload["is_terminal"]
                    else:
                        new_terminal = existing.is_terminal

                    if "next_class_id" in payload:
                        raw_next = payload["next_class_id"]
                        new_next = parse_uuid(raw_next, "next_class_id") if raw_next is not None else None
                    elif new_terminal and "is_terminal" in payload:
                        # Explicitly setting is_terminal without passing next_class_id still refuses
                        # if existing already had next_class_id unless caller passes next_class_id=null.
                        new_next = existing.next_class_id
                    else:
                        new_next = existing.next_class_id

                    self._validate_progression_pair(
                        cur,
                        school_id=norm_school,
                        class_id=norm_cid,
                        next_class_id=new_next,
                        is_terminal=new_terminal,
                    )

                    updated = self._repo.update_progression(
                        cur,
                        school_id=norm_school,
                        class_id=norm_cid,
                        next_class_id=new_next,
                        is_terminal=new_terminal,
                    )
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action="ACADEMIC_CLASS_PROGRESSION_UPDATED",
                        category="ACADEMICS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="CLASS",
                        entity_id=updated.id,
                        entity_code=updated.class_code,
                        details={
                            "before": {
                                "next_class_id": existing.next_class_id,
                                "is_terminal": existing.is_terminal,
                            },
                            "after": {
                                "next_class_id": updated.next_class_id,
                                "is_terminal": updated.is_terminal,
                            },
                        },
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise _map_class_db_error(exc) from exc
        return serialize_class(updated)

    def _evaluate_progression_rows(self, rows: list[ClassRow]) -> dict[str, Any]:
        by_id = {r.id: r for r in rows}
        warnings: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        active_rows = [r for r in rows if r.is_active]

        adjacency = {r.id: r.next_class_id for r in rows}
        cycle_classes: list[str] = []
        for r in rows:
            if r.next_class_id is not None:
                target = by_id.get(r.next_class_id)
                if target is None:
                    errors.append(
                        {
                            "code": "INVALID_PROGRESSION_TARGET",
                            "class_id": r.id,
                            "class_code": r.class_code,
                            "message": f"Class '{r.class_code}' points to missing next_class_id.",
                        }
                    )
                elif not target.is_active:
                    errors.append(
                        {
                            "code": "INACTIVE_PROGRESSION_TARGET",
                            "class_id": r.id,
                            "class_code": r.class_code,
                            "target_class_id": target.id,
                            "target_class_code": target.class_code,
                            "message": f"Class '{r.class_code}' points to inactive target '{target.class_code}'.",
                        }
                    )
                if r.is_terminal:
                    errors.append(
                        {
                            "code": "TERMINAL_WITH_NEXT_CLASS",
                            "class_id": r.id,
                            "class_code": r.class_code,
                            "message": f"Terminal class '{r.class_code}' cannot also configure next_class_id.",
                        }
                    )
                if _detect_cycle_from(adjacency, r.id, r.next_class_id):
                    cycle_classes.append(r.class_code)

        if cycle_classes:
            errors.append(
                {
                    "code": "PROGRESSION_CYCLE_DETECTED",
                    "class_codes": cycle_classes,
                    "message": f"Circular progression cycle detected involving: {', '.join(cycle_classes)}.",
                }
            )

        unconfigured = [r for r in active_rows if not r.is_terminal and r.next_class_id is None]
        for r in unconfigured:
            warnings.append(
                {
                    "code": "MISSING_NEXT_CLASS_CONFIGURATION",
                    "class_id": r.id,
                    "class_code": r.class_code,
                    "message": (
                        f"Active non-terminal class '{r.class_code}' ({r.name}) has no configured next_class_id."
                    ),
                }
            )

        terminals = [r for r in active_rows if r.is_terminal]
        if active_rows and not terminals:
            warnings.append(
                {
                    "code": "NO_TERMINAL_CLASS_CONFIGURED",
                    "message": "No active class is marked is_terminal = TRUE for this school.",
                }
            )

        configured_count = sum(1 for r in active_rows if not r.is_terminal and r.next_class_id is not None)
        return {
            "school_id": rows[0].school_id if rows else None,
            "valid": len(errors) == 0 and len(warnings) == 0,
            "graph_consistent": len(errors) == 0,
            "errors": errors,
            "warnings": warnings,
            "summary": {
                "total_classes": len(rows),
                "active_classes": len(active_rows),
                "configured_next_count": configured_count,
                "terminal_count": len(terminals),
                "unconfigured_count": len(unconfigured),
            },
            "classes": [
                {
                    **serialize_class(r),
                    "progression_state": _classify_state(r),
                }
                for r in rows
            ],
        }

    def get_progression_map(self, school_id: str) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                rows = self._repo.list_all_for_school(cur, norm_school)
        res = self._evaluate_progression_rows(rows)
        res["school_id"] = norm_school
        return res

    def validate_progression_graph(self, school_id: str) -> dict[str, Any]:
        return self.get_progression_map(school_id)
