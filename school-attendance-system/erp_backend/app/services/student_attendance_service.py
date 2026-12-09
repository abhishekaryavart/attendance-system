"""Service for Step 11 Mobile-First Student Attendance & Read-Only Reports."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.database.pool import DatabaseManager
from app.repositories.audit_repository import AuditRepository
from app.repositories.student_attendance_repository import StudentAttendanceRepository
from app.utils.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.utils.validators import parse_uuid, require_non_empty_str

SCHOOL_TIMEZONE_NAME = "Asia/Kolkata"
try:
    SCHOOL_TZ: ZoneInfo | timezone = ZoneInfo(SCHOOL_TIMEZONE_NAME)
except ZoneInfoNotFoundError:
    # Windows without the optional `tzdata` package: Asia/Kolkata is fixed UTC+05:30 (no DST).
    SCHOOL_TZ = timezone(timedelta(hours=5, minutes=30), name="IST")
MARKING_STATUSES = frozenset({"PRESENT", "ABSENT", "LEAVE"})
REPORT_NAMES = frozenset({"daily", "monthly", "class_summary", "student_percentage"})


def school_local_today() -> date:
    """Return current date in the school's authoritative local timezone (`Asia/Kolkata`)."""
    return datetime.now(SCHOOL_TZ).date()


def _parse_attendance_date(raw: Any, field_name: str = "attendance_date", *, default_today: bool = False) -> date:
    if raw is None or raw == "":
        if default_today:
            return school_local_today()
        raise ValidationError(f"Field '{field_name}' is required.")
    if isinstance(raw, date):
        return raw
    if not isinstance(raw, str):
        raise ValidationError(f"Field '{field_name}' must be an ISO YYYY-MM-DD date string.")
    try:
        return date.fromisoformat(raw.strip())
    except ValueError as exc:
        raise ValidationError(f"Field '{field_name}' must be a valid YYYY-MM-DD date.") from exc


def _parse_optional_remarks(raw: Any, field_name: str = "remarks", *, max_length: int = 300) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValidationError(f"Field '{field_name}' must be a string.")
    cleaned = raw.strip()
    if not cleaned:
        return None
    if len(cleaned) > max_length:
        raise ValidationError(f"Field '{field_name}' exceeds maximum length of {max_length}.")
    return cleaned


class StudentAttendanceService:
    """Student Attendance rules: assigned-class enforcement, atomic marking, correction audit & reports."""

    def __init__(
        self,
        *,
        db: DatabaseManager,
        repo: StudentAttendanceRepository | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._repo = repo or StudentAttendanceRepository()
        self._audit_repo = audit_repo or AuditRepository()

    def _assert_actor_class_scope(
        self,
        cur,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        academic_year_id: str,
        class_id: str,
        section_id: str | None,
    ) -> None:
        role_upper = (actor_role or "").strip().upper()
        if role_upper == "TEACHER_ADMIN":
            if not self._repo.verify_class_section_in_school(cur, school_id, class_id, section_id):
                raise NotFoundError("Class or section not found in this school.")
            return
        if role_upper == "TEACHER":
            if not self._repo.verify_class_section_in_school(cur, school_id, class_id, section_id):
                raise ForbiddenError(
                    "You are not assigned as class teacher for this class/section.",
                    error_code="ATTENDANCE_CLASS_FORBIDDEN",
                )
            if not self._repo.is_teacher_class_teacher(
                cur,
                school_id=school_id,
                academic_year_id=academic_year_id,
                class_id=class_id,
                section_id=section_id,
                teacher_id=actor_id,
            ):
                raise ForbiddenError(
                    "Student attendance access requires an active class teacher assignment.",
                    error_code="ATTENDANCE_CLASS_FORBIDDEN",
                )
            return
        raise ForbiddenError("Insufficient role permissions for student attendance.", error_code="INSUFFICIENT_PERMISSION")

    # ------------------------------------------------------------------
    # 1. Authorized Classes & Roster
    # ------------------------------------------------------------------

    def get_authorized_classes(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        academic_year_id: str | None = None,
    ) -> dict[str, Any]:
        ay_id = parse_uuid(academic_year_id, "academic_year_id") if academic_year_id else None
        role_upper = (actor_role or "").strip().upper()
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                ay = self._repo.resolve_academic_year(cur, school_id, ay_id)
                if ay is None:
                    raise NotFoundError("Active academic year not found for school.")
                resolved_ay_id, resolved_ay_code, _ = ay

                if role_upper == "TEACHER_ADMIN":
                    rows = self._repo.list_all_school_classes(
                        cur,
                        school_id=school_id,
                        academic_year_id=resolved_ay_id,
                        academic_year_code=resolved_ay_code,
                    )
                elif role_upper == "TEACHER":
                    rows = self._repo.list_authorized_classes_for_teacher(
                        cur,
                        school_id=school_id,
                        teacher_id=actor_id,
                        academic_year_id=resolved_ay_id,
                    )
                else:
                    raise ForbiddenError("Insufficient role permissions.", error_code="INSUFFICIENT_PERMISSION")

        return {
            "academic_year_id": resolved_ay_id,
            "academic_year_code": resolved_ay_code,
            "school_local_today": school_local_today().isoformat(),
            "timezone": SCHOOL_TIMEZONE_NAME,
            "classes": [r.to_dict() for r in rows],
            "count": len(rows),
        }

    def get_class_roster(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        academic_year_id: str | None = None,
        class_id: str,
        section_id: str | None = None,
        attendance_date: str | None = None,
    ) -> dict[str, Any]:
        cid = parse_uuid(class_id, "class_id")
        sid = parse_uuid(section_id, "section_id") if section_id else None
        ay_id_opt = parse_uuid(academic_year_id, "academic_year_id") if academic_year_id else None
        att_date = _parse_attendance_date(attendance_date, "attendance_date", default_today=True)

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                ay = self._repo.resolve_academic_year(cur, school_id, ay_id_opt)
                if ay is None:
                    raise NotFoundError("Academic year not found for school.")
                resolved_ay_id, resolved_ay_code, _ = ay
                self._assert_actor_class_scope(
                    cur,
                    school_id=school_id,
                    actor_id=actor_id,
                    actor_role=actor_role,
                    academic_year_id=resolved_ay_id,
                    class_id=cid,
                    section_id=sid,
                )
                roster = self._repo.get_class_roster(
                    cur,
                    school_id=school_id,
                    academic_year_id=resolved_ay_id,
                    class_id=cid,
                    section_id=sid,
                    attendance_date=att_date,
                )

        return {
            "academic_year_id": resolved_ay_id,
            "academic_year_code": resolved_ay_code,
            "class_id": cid,
            "section_id": sid,
            "attendance_date": att_date.isoformat(),
            "school_local_today": school_local_today().isoformat(),
            "students": [r.to_dict() for r in roster],
            "count": len(roster),
        }

    # ------------------------------------------------------------------
    # 2. Mobile-Only Bulk Attendance Submission & Correction
    # ------------------------------------------------------------------

    def mark_bulk_attendance(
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
        cid = parse_uuid(payload.get("class_id"), "class_id")
        sid = parse_uuid(payload["section_id"], "section_id") if payload.get("section_id") else None
        ay_id_opt = parse_uuid(payload["academic_year_id"], "academic_year_id") if payload.get("academic_year_id") else None
        att_date = _parse_attendance_date(payload.get("attendance_date"), "attendance_date", default_today=True)
        local_today = school_local_today()
        allow_same_day_update = bool(payload.get("allow_same_day_update", False))
        role_upper = (actor_role or "").strip().upper()

        if att_date > local_today:
            raise ValidationError("Cannot mark attendance for a future date in school-local time.")
        if role_upper == "TEACHER" and att_date != local_today:
            raise ForbiddenError(
                "Teachers may only mark or update attendance for the current school-local date.",
                error_code="ATTENDANCE_HISTORICAL_EDIT_FORBIDDEN",
            )
        if allow_same_day_update and att_date != local_today:
            raise ForbiddenError(
                "Historical attendance updates require the dedicated correction workflow.",
                error_code="ATTENDANCE_HISTORICAL_EDIT_FORBIDDEN",
            )

        raw_records = payload.get("records")
        if not isinstance(raw_records, list) or not raw_records:
            raise ValidationError("Field 'records' must be a non-empty list of attendance entries.")
        if len(raw_records) > 500:
            raise ValidationError("Bulk attendance submission supports at most 500 students per request.")

        parsed_entries: list[tuple[str, str, str | None]] = []
        seen_students: set[str] = set()
        for idx, item in enumerate(raw_records):
            if not isinstance(item, dict):
                raise ValidationError(f"Record at index {idx} must be a JSON object.")
            student_id = parse_uuid(item.get("student_id"), f"records[{idx}].student_id")
            if student_id in seen_students:
                raise ValidationError(
                    f"Duplicate student_id '{student_id}' in attendance batch.",
                    error_code="DUPLICATE_STUDENT_IN_BATCH",
                )
            seen_students.add(student_id)
            st_val = require_non_empty_str(item.get("status"), f"records[{idx}].status", max_length=20).upper()
            if st_val not in MARKING_STATUSES:
                raise ValidationError(f"records[{idx}].status must be one of PRESENT, ABSENT, LEAVE.")
            remarks = _parse_optional_remarks(item.get("remarks"), f"records[{idx}].remarks")
            parsed_entries.append((student_id, st_val, remarks))

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                ay = self._repo.resolve_academic_year(cur, school_id, ay_id_opt)
                if ay is None:
                    raise NotFoundError("Academic year not found for school.")
                resolved_ay_id, resolved_ay_code, ay_status = ay
                if ay_status != "ACTIVE":
                    raise ValidationError("Attendance marking requires an ACTIVE academic year.")

                self._assert_actor_class_scope(
                    cur,
                    school_id=school_id,
                    actor_id=actor_id,
                    actor_role=role_upper,
                    academic_year_id=resolved_ay_id,
                    class_id=cid,
                    section_id=sid,
                )

                self._repo.lock_class_date(
                    cur,
                    school_id=school_id,
                    academic_year_id=resolved_ay_id,
                    class_id=cid,
                    section_id=sid,
                    attendance_date=att_date,
                )

                active_enrolled = self._repo.get_active_enrolled_student_ids(
                    cur,
                    school_id=school_id,
                    academic_year_id=resolved_ay_id,
                    class_id=cid,
                    section_id=sid,
                )
                not_enrolled = [s for s, _, _ in parsed_entries if s not in active_enrolled]
                if not_enrolled:
                    raise ValidationError(
                        "One or more students do not hold an ACTIVE enrollment in the selected class/section/year.",
                        error_code="STUDENT_NOT_ENROLLED_IN_CLASS",
                    )

                existing_map = self._repo.get_existing_marks_for_students_on_date(
                    cur,
                    school_id=school_id,
                    student_ids=[s for s, _, _ in parsed_entries],
                    attendance_date=att_date,
                )

                if existing_map and not allow_same_day_update:
                    raise ConflictError(
                        "Attendance is already marked for one or more students on this date. Duplicate records are not allowed.",
                        error_code="DUPLICATE_ATTENDANCE_EXISTS",
                    )

                inserted_count = 0
                same_day_updated: list[dict[str, Any]] = []
                for student_id, new_status, remarks in parsed_entries:
                    if student_id in existing_map:
                        att_id, old_status, old_remarks = existing_map[student_id]
                        self._repo.update_attendance(
                            cur,
                            school_id=school_id,
                            attendance_id=att_id,
                            status=new_status,
                            marked_by=actor_id,
                            remarks=remarks,
                        )
                        if old_status != new_status or old_remarks != remarks:
                            same_day_updated.append(
                                {
                                    "attendance_id": att_id,
                                    "student_id": student_id,
                                    "before_status": old_status,
                                    "after_status": new_status,
                                }
                            )
                    else:
                        self._repo.insert_attendance(
                            cur,
                            school_id=school_id,
                            student_id=student_id,
                            academic_year_id=resolved_ay_id,
                            class_id=cid,
                            section_id=sid,
                            attendance_date=att_date,
                            status=new_status,
                            marked_by=actor_id,
                            remarks=remarks,
                        )
                        inserted_count += 1

                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=school_id,
                    actor_user_id=actor_id,
                    actor_user_code=actor_code,
                    actor_role=role_upper,
                    action="STUDENT_ATTENDANCE_BULK_MARKED",
                    category="STUDENT_ATTENDANCE",
                    result="SUCCESS",
                    severity="INFO",
                    target_type="CLASS_SECTION",
                    target_id=sid or cid,
                    details={
                        "academic_year_id": resolved_ay_id,
                        "class_id": cid,
                        "section_id": sid,
                        "attendance_date": att_date.isoformat(),
                        "total_submitted": len(parsed_entries),
                        "inserted_count": inserted_count,
                        "same_day_updated_count": len(same_day_updated),
                        "same_day_changes": same_day_updated[:50],
                    },
                    ip_address=ip_address,
                    request_id=request_id,
                )

        return {
            "academic_year_id": resolved_ay_id,
            "academic_year_code": resolved_ay_code,
            "class_id": cid,
            "section_id": sid,
            "attendance_date": att_date.isoformat(),
            "total_processed": len(parsed_entries),
            "inserted_count": inserted_count,
            "same_day_updated_count": len(same_day_updated),
        }

    def correct_attendance(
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
        """TEACHER_ADMIN mobile-only correction with mandatory reason and immutable audit record."""
        if (actor_role or "").strip().upper() != "TEACHER_ADMIN":
            raise ForbiddenError(
                "Authorized attendance corrections are restricted to TEACHER_ADMIN.",
                error_code="INSUFFICIENT_PERMISSION",
            )

        reason = require_non_empty_str(payload.get("reason"), "reason", max_length=300)
        new_status = require_non_empty_str(payload.get("status"), "status", max_length=20).upper()
        if new_status not in MARKING_STATUSES:
            raise ValidationError("status must be one of PRESENT, ABSENT, LEAVE.")

        attendance_id = parse_uuid(payload["attendance_id"], "attendance_id") if payload.get("attendance_id") else None
        student_id = parse_uuid(payload["student_id"], "student_id") if payload.get("student_id") else None
        att_date = (
            _parse_attendance_date(payload["attendance_date"], "attendance_date")
            if payload.get("attendance_date")
            else None
        )
        if not attendance_id and not (student_id and att_date):
            raise ValidationError("Provide either 'attendance_id' or both 'student_id' and 'attendance_date'.")
        if att_date and att_date > school_local_today():
            raise ValidationError("Cannot correct attendance for a future date.")

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                if attendance_id:
                    existing = self._repo.get_record_by_id(cur, school_id, attendance_id)
                else:
                    assert student_id is not None and att_date is not None
                    existing = self._repo.get_record_by_student_date(cur, school_id, student_id, att_date)
                if existing is None:
                    raise NotFoundError("Attendance record not found in this school.")

                self._repo.lock_class_date(
                    cur,
                    school_id=school_id,
                    academic_year_id=existing.academic_year_id,
                    class_id=existing.class_id,
                    section_id=existing.section_id,
                    attendance_date=existing.attendance_date,
                )

                updated_remarks = _parse_optional_remarks(payload.get("remarks"), "remarks") or reason
                self._repo.update_attendance(
                    cur,
                    school_id=school_id,
                    attendance_id=existing.id,
                    status=new_status,
                    marked_by=actor_id,
                    remarks=updated_remarks,
                )
                updated = self._repo.get_record_by_id(cur, school_id, existing.id)
                assert updated is not None

                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=school_id,
                    actor_user_id=actor_id,
                    actor_user_code=actor_code,
                    actor_role=actor_role,
                    action="STUDENT_ATTENDANCE_CORRECTED",
                    category="STUDENT_ATTENDANCE",
                    result="SUCCESS",
                    severity="INFO",
                    target_type="STUDENT_ATTENDANCE",
                    target_id=existing.id,
                    details={
                        "student_id": existing.student_id,
                        "attendance_date": existing.attendance_date.isoformat(),
                        "before_status": existing.status,
                        "after_status": new_status,
                        "before_remarks": existing.remarks,
                        "after_remarks": updated_remarks,
                        "reason": reason,
                    },
                    ip_address=ip_address,
                    request_id=request_id,
                )

        return {"record": updated.to_dict(), "previous_status": existing.status, "reason": reason}

    # ------------------------------------------------------------------
    # 3. History & Read-Only Reports (Allowed on Desktop & Mobile)
    # ------------------------------------------------------------------

    def get_history(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        academic_year_id: str | None = None,
        class_id: str | None = None,
        section_id: str | None = None,
        student_id: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        ay_id = parse_uuid(academic_year_id, "academic_year_id") if academic_year_id else None
        cid = parse_uuid(class_id, "class_id") if class_id else None
        sid = parse_uuid(section_id, "section_id") if section_id else None
        st_id = parse_uuid(student_id, "student_id") if student_id else None
        sd = _parse_attendance_date(start_date, "start_date") if start_date else None
        ed = _parse_attendance_date(end_date, "end_date") if end_date else None
        if sd and ed and ed < sd:
            raise ValidationError("end_date cannot be before start_date.")
        clean_status = status.strip().upper() if status and status.strip() else None
        if clean_status and clean_status not in MARKING_STATUSES:
            raise ValidationError("status filter must be PRESENT, ABSENT, or LEAVE.")

        role_upper = (actor_role or "").strip().upper()
        teacher_scope_id = actor_id if role_upper == "TEACHER" else None

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                if role_upper == "TEACHER" and cid and sid and ay_id:
                    self._assert_actor_class_scope(
                        cur,
                        school_id=school_id,
                        actor_id=actor_id,
                        actor_role=role_upper,
                        academic_year_id=ay_id,
                        class_id=cid,
                        section_id=sid,
                    )
                rows = self._repo.list_history(
                    cur,
                    school_id=school_id,
                    academic_year_id=ay_id,
                    class_id=cid,
                    section_id=sid,
                    student_id=st_id,
                    start_date=sd,
                    end_date=ed,
                    status=clean_status,
                    teacher_scope_id=teacher_scope_id,
                    limit=limit,
                    offset=offset,
                )
        return {"records": [r.to_dict() for r in rows], "count": len(rows)}

    def get_report(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        report_name: str,
        academic_year_id: str | None = None,
        class_id: str | None = None,
        section_id: str | None = None,
        student_id: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        clean_name = (report_name or "").strip().lower()
        if clean_name not in REPORT_NAMES:
            raise NotFoundError(f"Unknown attendance report '{report_name}'.")

        ay_id = parse_uuid(academic_year_id, "academic_year_id") if academic_year_id else None
        cid = parse_uuid(class_id, "class_id") if class_id else None
        sid = parse_uuid(section_id, "section_id") if section_id else None
        st_id = parse_uuid(student_id, "student_id") if student_id else None
        sd = _parse_attendance_date(start_date, "start_date") if start_date else None
        ed = _parse_attendance_date(end_date, "end_date") if end_date else None
        if sd and ed and ed < sd:
            raise ValidationError("end_date cannot be before start_date.")

        role_upper = (actor_role or "").strip().upper()
        teacher_scope_id = actor_id if role_upper == "TEACHER" else None

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                if role_upper == "TEACHER" and cid and sid and ay_id:
                    self._assert_actor_class_scope(
                        cur,
                        school_id=school_id,
                        actor_id=actor_id,
                        actor_role=role_upper,
                        academic_year_id=ay_id,
                        class_id=cid,
                        section_id=sid,
                    )

                if clean_name == "daily":
                    items = self._repo.report_daily(
                        cur,
                        school_id=school_id,
                        academic_year_id=ay_id,
                        class_id=cid,
                        section_id=sid,
                        start_date=sd,
                        end_date=ed,
                        teacher_scope_id=teacher_scope_id,
                    )
                elif clean_name == "monthly":
                    items = self._repo.report_monthly(
                        cur,
                        school_id=school_id,
                        academic_year_id=ay_id,
                        class_id=cid,
                        section_id=sid,
                        start_date=sd,
                        end_date=ed,
                        teacher_scope_id=teacher_scope_id,
                    )
                elif clean_name == "class_summary":
                    items = self._repo.report_class_summary(
                        cur,
                        school_id=school_id,
                        academic_year_id=ay_id,
                        class_id=cid,
                        section_id=sid,
                        start_date=sd,
                        end_date=ed,
                        teacher_scope_id=teacher_scope_id,
                    )
                else:
                    items = self._repo.report_student_percentage(
                        cur,
                        school_id=school_id,
                        academic_year_id=ay_id,
                        class_id=cid,
                        section_id=sid,
                        student_id=st_id,
                        start_date=sd,
                        end_date=ed,
                        teacher_scope_id=teacher_scope_id,
                        limit=limit,
                        offset=offset,
                    )

        return {
            "report_name": clean_name,
            "calculation_rule": {
                "formula": "round((present_days / total_marked_days) * 100, 2)",
                "unmarked_days_counted_as_absent": False,
                "timezone": SCHOOL_TIMEZONE_NAME,
            },
            "rows": items,
            "count": len(items),
        }
