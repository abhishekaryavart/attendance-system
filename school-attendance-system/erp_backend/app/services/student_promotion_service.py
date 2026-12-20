"""Student Promotion & Academic Session Rollover Service using Migration 014 & 015 Option A."""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import date, datetime, timezone
from typing import Any

import psycopg2

from app.database.pool import DatabaseManager, sanitize_db_error
from app.repositories.academic_session_repository import AcademicSessionRepository, AcademicSessionRow
from app.repositories.audit_repository import AuditRepository
from app.repositories.class_repository import ClassRepository, ClassRow
from app.repositories.enrollment_repository import EnrollmentRepository, EnrollmentRow
from app.repositories.section_repository import SectionRepository
from app.repositories.student_repository import StudentRepository
from app.services.academic_helpers import validate_allowed_fields
from app.services.enrollment_service import serialize_enrollment
from app.utils.exceptions import ConflictError, NotFoundError, ValidationError
from app.utils.timezone import school_today_date
from app.utils.validators import parse_uuid, require_non_empty_str

VALID_PROMOTION_DECISIONS = frozenset({"PROMOTE", "REPEAT", "HOLD", "COMPLETE", "EXCEPTIONAL"})


class StudentPromotionService:
    """Transactional promotion, repetition, hold, terminal completion, and rollover service.

    Enforces:
    - Migration 014 explicit classes.next_class_id & classes.is_terminal (never infers progression).
    - Migration 015 Option A: CLOSED source sessions allow strictly forward ACTIVE -> outcome transitions
      while preserving closed placement columns & rejecting CLOSED destination sessions.
    - HMAC-signed state-bound preview tokens preventing stale execution or silent re-runs.
    - Bounded batch limit (default <= 500) & zero financial/exam fabrication.
    """

    def __init__(
        self,
        db: DatabaseManager,
        *,
        secret_key: str,
        max_batch_size: int = 500,
        preview_ttl_seconds: int = 1800,
        enrollment_repo: EnrollmentRepository | None = None,
        session_repo: AcademicSessionRepository | None = None,
        class_repo: ClassRepository | None = None,
        section_repo: SectionRepository | None = None,
        student_repo: StudentRepository | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._secret_key = secret_key.encode("utf-8")
        self._max_batch_size = max_batch_size
        self._preview_ttl_seconds = preview_ttl_seconds
        self._enrollment_repo = enrollment_repo or EnrollmentRepository()
        self._session_repo = session_repo or AcademicSessionRepository()
        self._class_repo = class_repo or ClassRepository()
        self._section_repo = section_repo or SectionRepository()
        self._student_repo = student_repo or StudentRepository()
        self._audit_repo = audit_repo or AuditRepository()

    def _sign_preview(self, claims: dict[str, Any]) -> str:
        raw = json.dumps(claims, sort_keys=True, separators=(",", ":")).encode("utf-8")
        sig = hmac.new(self._secret_key, raw, hashlib.sha256).hexdigest()
        return f"{raw.hex()}.{sig}"

    def _verify_preview_token(self, token: str) -> dict[str, Any]:
        if not isinstance(token, str) or "." not in token:
            raise ValidationError("Invalid promotion preview token.", error_code="INVALID_PREVIEW_TOKEN")
        hex_part, sig_part = token.split(".", 1)
        try:
            raw = bytes.fromhex(hex_part)
        except ValueError as exc:
            raise ValidationError("Malformed promotion preview token.", error_code="INVALID_PREVIEW_TOKEN") from exc
        expected_sig = hmac.new(self._secret_key, raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig_part, expected_sig):
            raise ConflictError("Promotion preview token signature is invalid.", error_code="INVALID_PREVIEW_TOKEN")
        claims = json.loads(raw.decode("utf-8"))
        if int(claims.get("exp", 0)) < int(datetime.now(timezone.utc).timestamp()):
            raise ConflictError("Promotion preview token has expired; generate a new preview.", error_code="STALE_PROMOTION_PREVIEW")
        return claims

    @staticmethod
    def _state_fingerprint(
        *,
        school_id: str,
        target_year_id: str | None,
        evaluated_rows: list[tuple[EnrollmentRow, ClassRow, str, str | None, str | None]],
    ) -> str:
        parts = [
            f"{school_id}:{target_year_id or 'NONE'}",
            *[
                f"{src.id}|{src.enrollment_status}|{src.promotion_decision}|{src.class_id}|"
                f"{cls.next_class_id}|{cls.is_terminal}|{dec}|{tgt_cls or 'NONE'}|{tgt_sec or 'NONE'}"
                for src, cls, dec, tgt_cls, tgt_sec in sorted(evaluated_rows, key=lambda x: x[0].id)
            ],
        ]
        return hashlib.sha256(";".join(parts).encode("utf-8")).hexdigest()

    def _resolve_plan(
        self,
        cur,
        *,
        school_id: str,
        destination_academic_year_id: str | None,
        items: list[dict[str, Any]],
    ) -> tuple[AcademicSessionRow | None, list[dict[str, Any]], list[tuple[EnrollmentRow, ClassRow, str, str | None, str | None]]]:
        if not isinstance(items, list) or not items:
            raise ValidationError("At least one promotion item is required.")
        if len(items) > self._max_batch_size:
            raise ValidationError(
                f"Promotion batch exceeds limit of {self._max_batch_size} students.",
                error_code="PROMOTION_BATCH_LIMIT_EXCEEDED",
            )

        dest_ay: AcademicSessionRow | None = None
        if destination_academic_year_id:
            dest_ay = self._session_repo.get_by_id(cur, school_id, parse_uuid(destination_academic_year_id, "destination_academic_year_id"))
            if dest_ay is None:
                raise NotFoundError("Destination academic session not found for this school.")
            if dest_ay.status == "CLOSED":
                raise ConflictError(
                    "Cannot promote students into a CLOSED destination academic session.",
                    error_code="CLOSED_DESTINATION_SESSION",
                )

        classes_by_id = {c.id: c for c in self._class_repo.list_all_for_school(cur, school_id)}
        secs_by_id = {s.id: s for s in self._section_repo.list_by_school(cur, school_id, limit=500, offset=0)}

        existing_dest_rolls: set[tuple[str, str, str]] = set()
        if dest_ay is not None:
            cur.execute(
                """
                SELECT class_id::text, COALESCE(section_id::text, 'NONE'), LOWER(BTRIM(roll_no))
                FROM student_enrollments
                WHERE school_id = %s AND academic_year_id = %s AND roll_no IS NOT NULL;
                """,
                (school_id, dest_ay.id),
            )
            existing_dest_rolls = {(r[0], r[1], r[2]) for r in cur.fetchall()}

        seen_sources: set[str] = set()
        seen_dest_rolls: set[tuple[str, str, str]] = set()
        preview_items: list[dict[str, Any]] = []
        plan_tuples: list[tuple[EnrollmentRow, ClassRow, str, str | None, str | None]] = []
        dest_section_demand: dict[str, int] = {}

        for idx, raw_item in enumerate(items, start=1):
            validate_allowed_fields(
                raw_item,
                frozenset(
                    {
                        "source_enrollment_id",
                        "decision",
                        "destination_class_id",
                        "destination_section_id",
                        "roll_no",
                        "remarks",
                        "allow_exceptional_placement",
                    }
                ),
                f"promotion_item[{idx}]",
            )
            src_id = parse_uuid(raw_item.get("source_enrollment_id"), "source_enrollment_id")
            if src_id in seen_sources:
                raise ValidationError(f"Duplicate source_enrollment_id '{src_id}' in batch.")
            seen_sources.add(src_id)

            dec = require_non_empty_str(raw_item.get("decision"), "decision", 20).upper()
            if dec not in VALID_PROMOTION_DECISIONS:
                raise ValidationError("decision must be PROMOTE, REPEAT, HOLD, COMPLETE, or EXCEPTIONAL.")

            src = self._enrollment_repo.get_by_id(cur, school_id, src_id, for_update=True)
            if src is None:
                raise NotFoundError(f"Source enrollment '{src_id}' not found for this school.")

            src_cls = classes_by_id.get(src.class_id)
            item_errors: list[str] = []
            if src.student_status != "ACTIVE":
                item_errors.append(f"Student lifecycle status is '{src.student_status}' (must be ACTIVE).")
            if src.enrollment_status != "ACTIVE":
                item_errors.append(f"Source enrollment status is '{src.enrollment_status}' (must be ACTIVE).")

            tgt_class_id: str | None = None
            tgt_cls_obj = None
            tgt_sec_id = parse_uuid(raw_item["destination_section_id"], "destination_section_id") if raw_item.get("destination_section_id") else None
            remarks = str(raw_item.get("remarks") or "").strip()[:255] or None

            if dec == "HOLD":
                if tgt_sec_id is not None or raw_item.get("destination_class_id") is not None:
                    item_errors.append("HOLD decision must not specify a destination class or section.")
            elif dec == "COMPLETE":
                if not src_cls.is_terminal:
                    item_errors.append(
                        f"Class '{src_cls.class_code}' is not marked is_terminal = TRUE; cannot complete education here."
                    )
                if raw_item.get("destination_class_id") or tgt_sec_id:
                    item_errors.append("Terminal class completion must not invent or assign a next destination class.")
            else:
                if dest_ay is None:
                    item_errors.append("destination_academic_year_id is required for PROMOTE, REPEAT, or EXCEPTIONAL.")
                elif dest_ay.start_date <= src.academic_year_start_date:
                    item_errors.append("Destination academic session must start strictly after the source session.")
                else:
                    existing_dest = self._enrollment_repo.get_for_student_year(
                        cur, school_id=school_id, student_id=src.student_id, academic_year_id=dest_ay.id
                    )
                    if existing_dest is not None:
                        item_errors.append("Student already has a destination enrollment in the target session.")

                if dec == "PROMOTE":
                    if src_cls.is_terminal:
                        item_errors.append(
                            f"Terminal class '{src_cls.class_code}' cannot be promoted to another class; use COMPLETE."
                        )
                    elif not src_cls.next_class_id:
                        item_errors.append(
                            f"Please configure the next class for {src_cls.class_code} before promoting students."
                        )
                    else:
                        tgt_class_id = src_cls.next_class_id
                        req_dc = raw_item.get("destination_class_id")
                        if req_dc and parse_uuid(req_dc, "destination_class_id") != tgt_class_id:
                            item_errors.append(
                                "destination_class_id does not match configured classes.next_class_id (use EXCEPTIONAL if overriding)."
                            )
                elif dec == "REPEAT":
                    tgt_class_id = src.class_id
                    if raw_item.get("destination_class_id") and parse_uuid(raw_item["destination_class_id"], "destination_class_id") != tgt_class_id:
                        item_errors.append("REPEAT decision must target the same class.")
                elif dec == "EXCEPTIONAL":
                    if not bool(raw_item.get("allow_exceptional_placement", False)) or not remarks:
                        item_errors.append("EXCEPTIONAL placement requires allow_exceptional_placement=true and remarks.")
                    else:
                        tgt_class_id = parse_uuid(raw_item.get("destination_class_id"), "destination_class_id")

                if tgt_class_id is not None:
                    tgt_cls_obj = classes_by_id.get(tgt_class_id)
                    if tgt_cls_obj is None or not tgt_cls_obj.is_active:
                        item_errors.append("Destination class is invalid or inactive.")
                    if tgt_sec_id is not None:
                        sec = secs_by_id.get(tgt_sec_id)
                        if sec is None or not sec.is_active or sec.class_id != tgt_class_id:
                            item_errors.append("Destination section is invalid, inactive, or does not belong to destination class.")
                        else:
                            dest_section_demand[tgt_sec_id] = dest_section_demand.get(tgt_sec_id, 0) + 1
                            if dest_ay and sec.capacity is not None:
                                cur_active = self._enrollment_repo.count_active_in_section(
                                    cur, school_id=school_id, academic_year_id=dest_ay.id, section_id=tgt_sec_id
                                )
                                if cur_active + dest_section_demand[tgt_sec_id] > sec.capacity:
                                    item_errors.append(
                                        f"Destination section '{sec.name}' capacity ({sec.capacity}) would be exceeded."
                                    )

            roll_val = require_non_empty_str(raw_item["roll_no"], "roll_no", 20) if raw_item.get("roll_no") else None
            if roll_val is not None and tgt_class_id is not None and dest_ay is not None:
                roll_key = (tgt_class_id, tgt_sec_id or "NONE", roll_val.strip().lower())
                if roll_key in existing_dest_rolls or roll_key in seen_dest_rolls:
                    item_errors.append(
                        f"Duplicate destination roll_no '{roll_val}' (case-insensitive) in target class/section."
                    )
                seen_dest_rolls.add(roll_key)

            preview_items.append(
                {
                    "source_enrollment_id": src.id,
                    "student_id": src.student_id,
                    "student_code": src.student_code,
                    "admission_no": src.admission_no,
                    "student_name": src.student_name,
                    "source_class_id": src.class_id,
                    "source_class_code": src.class_code,
                    "source_class_name": src_cls.name if src_cls else None,
                    "decision": dec,
                    "destination_class_id": tgt_class_id,
                    "destination_class_code": tgt_cls_obj.class_code if tgt_cls_obj else None,
                    "destination_class_name": tgt_cls_obj.name if tgt_cls_obj else None,
                    "destination_academic_year_id": dest_ay.id if dest_ay else None,
                    "destination_academic_year_code": dest_ay.year_code if dest_ay else None,
                    "destination_academic_year_name": dest_ay.name if dest_ay else None,
                    "destination_section_id": tgt_sec_id,
                    "roll_no": roll_val,
                    "remarks": remarks,
                    "valid": len(item_errors) == 0,
                    "error_code": (
                        "MISSING_NEXT_CLASS"
                        if (dec == "PROMOTE" and src_cls and not src_cls.is_terminal and not src_cls.next_class_id)
                        else None
                    ),
                    "errors": item_errors,
                }
            )
            plan_tuples.append((src, src_cls, dec, tgt_class_id, tgt_sec_id))

        return dest_ay, preview_items, plan_tuples

    def preview_promotion(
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
        validate_allowed_fields(payload, frozenset({"destination_academic_year_id", "items"}), "promotion_preview")

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                dest_ay, preview_items, plan_tuples = self._resolve_plan(
                    cur,
                    school_id=norm_school,
                    destination_academic_year_id=payload.get("destination_academic_year_id"),
                    items=payload.get("items") or [],
                )
                all_valid = all(x["valid"] for x in preview_items)
                fp = self._state_fingerprint(
                    school_id=norm_school, target_year_id=dest_ay.id if dest_ay else None, evaluated_rows=plan_tuples
                )
                now_ts = int(datetime.now(timezone.utc).timestamp())
                preview_jti = str(uuid.uuid4())
                token = (
                    self._sign_preview(
                        {
                            "jti": preview_jti,
                            "school_id": norm_school,
                            "dest_ay": dest_ay.id if dest_ay else None,
                            "fp": fp,
                            "exp": now_ts + self._preview_ttl_seconds,
                        }
                    )
                    if all_valid
                    else None
                )
                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=norm_school,
                    actor_user_id=norm_actor,
                    actor_user_code=actor_code,
                    actor_role=actor_role,
                    action="STUDENT_PROMOTION_PREVIEWED",
                    category="PROMOTION",
                    result="SUCCESS",
                    severity="INFO",
                    entity_type="ACADEMIC_YEAR",
                    entity_id=dest_ay.id if dest_ay else None,
                    entity_code=dest_ay.year_code if dest_ay else None,
                    details={"item_count": len(preview_items), "all_valid": all_valid, "preview_jti": preview_jti},
                    ip_address=ip_address,
                    request_id=request_id,
                )
        return {
            "all_valid": all_valid,
            "destination_academic_year_id": dest_ay.id if dest_ay else None,
            "destination_year_code": dest_ay.year_code if dest_ay else None,
            "preview_token": token,
            "items": preview_items,
        }

    def execute_promotion(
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
        validate_allowed_fields(
            payload,
            frozenset({"destination_academic_year_id", "preview_token", "items"}),
            "promotion_execution",
        )
        token = require_non_empty_str(payload.get("preview_token"), "preview_token", 1024)
        claims = self._verify_preview_token(token)
        if claims.get("school_id") != norm_school:
            raise ConflictError("Promotion preview token does not match authenticated school.", error_code="CROSS_TENANT_PREVIEW")
        preview_jti = claims["jti"]

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    # Idempotent replay check against immutable audit log using preview_jti
                    cur.execute(
                        """
                        SELECT details FROM erp_audit_logs
                        WHERE school_id = %s
                          AND action = 'STUDENT_PROMOTION_BATCH_EXECUTED'
                          AND details->>'preview_jti' = %s
                        LIMIT 1;
                        """,
                        (norm_school, preview_jti),
                    )
                    prior = cur.fetchone()
                    if prior:
                        prior_details = prior[0] or {}
                        if prior_details.get("fingerprint") != claims.get("fp"):
                            raise ConflictError(
                                "Promotion preview token already used with different data.",
                                error_code="IDEMPOTENCY_CONFLICT",
                            )
                        return {"idempotent_replay": True, **prior_details.get("summary", {})}

                    dest_ay, preview_items, plan_tuples = self._resolve_plan(
                        cur,
                        school_id=norm_school,
                        destination_academic_year_id=payload.get("destination_academic_year_id"),
                        items=payload.get("items") or [],
                    )
                    dest_id = dest_ay.id if dest_ay else None
                    if dest_id != claims.get("dest_ay"):
                        raise ConflictError("Destination session does not match preview token.", error_code="STALE_PROMOTION_PREVIEW")

                    live_fp = self._state_fingerprint(school_id=norm_school, target_year_id=dest_id, evaluated_rows=plan_tuples)
                    if live_fp != claims.get("fp"):
                        raise ConflictError(
                            "Enrollment state, class progression, or section capacity changed after preview; preview again.",
                            error_code="STALE_PROMOTION_PREVIEW",
                        )

                    bad_items = [x for x in preview_items if not x["valid"]]
                    if bad_items:
                        raise ConflictError(
                            f"Promotion validation failed for student '{bad_items[0]['student_code']}': {'; '.join(bad_items[0]['errors'])}",
                            error_code="PROMOTION_VALIDATION_FAILED",
                        )

                    # Atomic execution for whole batch (rollback all on any failure)
                    self._enrollment_repo.authorize_rollover_context(cur)
                    results: list[dict[str, Any]] = []
                    counts = {"PROMOTED": 0, "REPEATED": 0, "HELD": 0, "COMPLETED": 0}

                    for item, (src, _cls, dec, tgt_class_id, tgt_sec_id) in zip(preview_items, plan_tuples):
                        if dec == "HOLD":
                            updated_src = self._enrollment_repo.set_rollover_outcome(
                                cur,
                                school_id=norm_school,
                                enrollment_id=src.id,
                                enrollment_status="ACTIVE",
                                promotion_decision="HOLD",
                                promotion_remarks=item["remarks"] or "Held for administrative decision",
                                actor_id=norm_actor,
                                mark_promoted_timestamp=False,
                            )
                            counts["HELD"] += 1
                            dest_enr = None
                            audit_action = "STUDENT_HELD"
                        elif dec == "COMPLETE":
                            updated_src = self._enrollment_repo.set_rollover_outcome(
                                cur,
                                school_id=norm_school,
                                enrollment_id=src.id,
                                enrollment_status="COMPLETED",
                                promotion_decision="COMPLETE",
                                promotion_remarks=item["remarks"] or "Terminal class completed",
                                actor_id=norm_actor,
                                mark_promoted_timestamp=True,
                            )
                            self._student_repo.set_lifecycle_status(
                                cur,
                                school_id=norm_school,
                                student_id=src.student_id,
                                status="PASSED_OUT",
                                effective_date=school_today_date(),
                                reason=item["remarks"] or "Terminal class completed",
                            )
                            counts["COMPLETED"] += 1
                            dest_enr = None
                            audit_action = "STUDENT_GRADUATED"
                        else:
                            # PROMOTE | REPEAT | EXCEPTIONAL -> update source status + create linked destination enrollment
                            if tgt_sec_id is not None:
                                self._enrollment_repo.lock_section_allocation(
                                    cur,
                                    school_id=norm_school,
                                    academic_year_id=dest_ay.id,
                                    class_id=tgt_class_id,
                                    section_id=tgt_sec_id,
                                )
                            src_target_status = "DETAINED" if dec == "REPEAT" else "PROMOTED"
                            dec_col = "REPEAT" if dec == "REPEAT" else "PROMOTE"
                            updated_src = self._enrollment_repo.set_rollover_outcome(
                                cur,
                                school_id=norm_school,
                                enrollment_id=src.id,
                                enrollment_status=src_target_status,
                                promotion_decision=dec_col,
                                promotion_remarks=item["remarks"],
                                actor_id=norm_actor,
                                mark_promoted_timestamp=True,
                            )
                            dest_enr = self._enrollment_repo.create(
                                cur,
                                school_id=norm_school,
                                student_id=src.student_id,
                                academic_year_id=dest_ay.id,
                                class_id=tgt_class_id,
                                section_id=tgt_sec_id,
                                roll_no=item["roll_no"],
                                enrollment_status="ACTIVE",
                                promoted_from_enrollment_id=src.id,
                            )
                            if dec == "REPEAT":
                                counts["REPEATED"] += 1
                                audit_action = "STUDENT_REPEATED"
                            else:
                                counts["PROMOTED"] += 1
                                audit_action = "STUDENT_PROMOTED"

                        self._audit_repo.insert_erp_audit(
                            cur,
                            school_id=norm_school,
                            actor_user_id=norm_actor,
                            actor_user_code=actor_code,
                            actor_role=actor_role,
                            action=audit_action,
                            category="PROMOTION",
                            result="SUCCESS",
                            severity="INFO",
                            entity_type="STUDENT",
                            entity_id=src.student_id,
                            entity_code=src.student_code,
                            details={
                                "before_enrollment_status": src.enrollment_status,
                                "after_enrollment_status": updated_src.enrollment_status,
                                "before_promotion_decision": src.promotion_decision,
                                "after_promotion_decision": updated_src.promotion_decision,
                                "source_enrollment_id": src.id,
                                "destination_enrollment_id": dest_enr.id if dest_enr else None,
                                "decision": dec,
                                "reason": item["remarks"],
                                "preview_jti": preview_jti,
                            },
                            ip_address=ip_address,
                            request_id=request_id,
                        )
                        results.append(
                            {
                                "student_id": src.student_id,
                                "student_code": src.student_code,
                                "admission_no": src.admission_no,
                                "decision": dec,
                                "source_enrollment": serialize_enrollment(updated_src),
                                "destination_enrollment": serialize_enrollment(dest_enr) if dest_enr else None,
                            }
                        )

                    summary = {
                        "destination_academic_year_id": dest_id,
                        "counts": counts,
                        "processed": len(results),
                        "results": results,
                    }
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action="STUDENT_PROMOTION_BATCH_EXECUTED",
                        category="PROMOTION",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="ACADEMIC_YEAR",
                        entity_id=dest_id,
                        entity_code=dest_ay.year_code if dest_ay else None,
                        details={"preview_jti": preview_jti, "fingerprint": live_fp, "summary": summary},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            msg = str(exc)
            if "uq_enrollments_student_year" in msg:
                raise ConflictError("Duplicate destination enrollment detected.", error_code="DUPLICATE_ENROLLMENT") from exc
            if "uq_enrollments_section_roll_no" in msg or "uq_enrollments_class_roll_no" in msg:
                raise ConflictError("Roll number conflict in destination section.", error_code="DUPLICATE_ROLL_NO") from exc
            if "CLOSED_DESTINATION_SESSION" in msg:
                raise ConflictError("Destination session cannot be CLOSED.", error_code="CLOSED_DESTINATION_SESSION") from exc
            raise sanitize_db_error(exc) from exc
        return {"idempotent_replay": False, **summary}
