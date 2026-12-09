"""Step 10 Basic Examination, Schedule, Admit Card, Grading, Marks & Report Card Service."""

from __future__ import annotations

import re
from datetime import date, datetime, time, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

import psycopg2

from app.database.pool import DatabaseManager, sanitize_db_error
from app.repositories.audit_repository import AuditRepository
from app.repositories.exam_repository import (
    AdmitCardRow,
    EligibilityRuleRow,
    ExamMarkRow,
    ExamRepository,
    ExamRow,
    ExamScheduleRow,
    GradingBandRow,
    StudentExamEnrollmentRow,
)
from app.services.academic_helpers import parse_iso_date
from app.services.billing_math import ZERO
from app.services.entitlement_service import EntitlementService
from app.services.id_generator import IDGenerator
from app.services.school_branding_service import SchoolBrandingService
from app.utils.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.utils.validators import parse_positive_int, parse_uuid, require_non_empty_str

VALID_EXAM_TYPES = frozenset({"UNIT_TEST", "MIDTERM", "FINAL", "PRACTICAL", "OTHER"})
VALID_EXAM_STATUSES = frozenset({"DRAFT", "SCHEDULED", "ONGOING", "MARKS_LOCKED", "PUBLISHED"})
VALID_ADMIT_CARD_STATUSES = frozenset({"GENERATED", "ISSUED", "REVOKED"})

_CTRL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_DEFAULT_ADMIT_INSTRUCTIONS = (
    "Carry this admit card and school ID card to the examination hall.",
    "Report at least 15 minutes before the scheduled start time.",
    "Electronic devices and unauthorized study material are strictly prohibited.",
)
_DEFAULT_GRADING_BANDS: tuple[tuple[Decimal, Decimal, str, Decimal, str], ...] = (
    (Decimal("90.00"), Decimal("100.00"), "A+", Decimal("10.00"), "Outstanding"),
    (Decimal("80.00"), Decimal("89.99"), "A", Decimal("9.00"), "Excellent"),
    (Decimal("70.00"), Decimal("79.99"), "B+", Decimal("8.00"), "Very Good"),
    (Decimal("60.00"), Decimal("69.99"), "B", Decimal("7.00"), "Good"),
    (Decimal("50.00"), Decimal("59.99"), "C", Decimal("6.00"), "Satisfactory"),
    (Decimal("33.00"), Decimal("49.99"), "D", Decimal("4.00"), "Pass"),
    (Decimal("0.00"), Decimal("32.99"), "F", Decimal("0.00"), "Needs Improvement"),
)


def _clean_opt_str(raw: Any, field: str, *, max_len: int = 200) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValidationError(f"Field '{field}' must be a string.")
    cleaned = _CTRL_CHARS_RE.sub("", raw).strip()
    if not cleaned:
        return None
    if len(cleaned) > max_len:
        raise ValidationError(f"Field '{field}' exceeds max length {max_len}.")
    return cleaned


def _parse_dec(
    raw: Any,
    field: str,
    *,
    min_val: Decimal = ZERO,
    max_val: Decimal = Decimal("9999.99"),
    allow_zero: bool = True,
) -> Decimal:
    if raw is None or isinstance(raw, bool):
        raise ValidationError(f"Field '{field}' must be numeric.", error_code="INVALID_NUMERIC")
    try:
        d = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError):
        raise ValidationError(f"Field '{field}' is not a valid number.", error_code="INVALID_NUMERIC") from None
    if not d.is_finite():
        raise ValidationError(f"Field '{field}' must be finite.", error_code="INVALID_NUMERIC")
    exp = d.as_tuple().exponent
    if isinstance(exp, int) and exp < -2:
        raise ValidationError(f"Field '{field}' cannot exceed 2 decimal places.", error_code="INVALID_NUMERIC")
    q = d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if (allow_zero and q < min_val) or (not allow_zero and q <= min_val) or q > max_val:
        raise ValidationError(f"Field '{field}' is out of allowed range.", error_code="OUT_OF_RANGE")
    return q


def _parse_time_opt(raw: Any, field: str) -> time | None:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    if not isinstance(raw, str):
        raise ValidationError(f"Field '{field}' must be HH:MM or HH:MM:SS.")
    txt = raw.strip()
    for fmt in ("%H:%M", "%H:%M:%S"):
        try:
            return datetime.strptime(txt, fmt).time()
        except ValueError:
            continue
    raise ValidationError(f"Field '{field}' must match HH:MM or HH:MM:SS.")


def _pct_str(obtained: Decimal, max_marks: Decimal) -> str:
    if max_marks <= ZERO:
        return "0.00"
    return f"{((obtained / max_marks) * Decimal('100')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}"


def _resolve_grade(percent: Decimal, bands: list[GradingBandRow]) -> tuple[str, str | None, str | None, str]:
    pct = percent.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if bands:
        for b in bands:
            if b.min_percent <= pct <= b.max_percent:
                return (
                    b.grade,
                    f"{b.grade_point:.2f}" if b.grade_point is not None else None,
                    b.remarks,
                    "SCHOOL_CONFIGURED",
                )
        return ("NA", None, None, "SCHOOL_CONFIGURED")
    for lo, hi, grade, gp, rem in _DEFAULT_GRADING_BANDS:
        if lo <= pct <= hi:
            return (grade, f"{gp:.2f}", rem, "DEFAULT_PHASE1_FALLBACK")
    return ("F", "0.00", "Needs Improvement", "DEFAULT_PHASE1_FALLBACK")


def _serialize_exam(e: ExamRow) -> dict[str, Any]:
    return {
        "exam_id": e.id,
        "school_id": e.school_id,
        "exam_code": e.exam_code,
        "academic_year_id": e.academic_year_id,
        "academic_year_code": e.academic_year_code,
        "academic_year_name": e.academic_year_name,
        "name": e.name,
        "exam_type": e.exam_type,
        "start_date": e.start_date.isoformat(),
        "end_date": e.end_date.isoformat(),
        "status": e.status,
    }


def _serialize_schedule(s: ExamScheduleRow) -> dict[str, Any]:
    return {
        "schedule_id": s.id,
        "exam_id": s.exam_id,
        "class_id": s.class_id,
        "class_code": s.class_code,
        "class_name": s.class_name,
        "subject_id": s.subject_id,
        "subject_code": s.subject_code,
        "subject_name": s.subject_name,
        "subject_type": s.subject_type,
        "exam_date": s.exam_date.isoformat(),
        "start_time": s.start_time.strftime("%H:%M:%S") if s.start_time else None,
        "end_time": s.end_time.strftime("%H:%M:%S") if s.end_time else None,
        "room_no": s.room_no,
        "max_marks": f"{s.max_marks:.2f}",
        "pass_marks": f"{s.pass_marks:.2f}",
    }


def _serialize_admit_card(ac: AdmitCardRow, enr: StudentExamEnrollmentRow) -> dict[str, Any]:
    return {
        "admit_card_id": ac.id,
        "admit_card_no": ac.admit_card_no,
        "exam_id": ac.exam_id,
        "student_id": ac.student_id,
        "student_code": enr.student_code,
        "admission_no": enr.admission_no,
        "student_name": enr.student_name,
        "photo_file_id": enr.photo_file_id,
        "photo_download_url": f"/api/erp/files/{enr.photo_file_id}/download" if enr.photo_file_id else None,
        "enrollment_id": ac.enrollment_id,
        "class_id": enr.class_id,
        "class_name": enr.class_name,
        "section_id": enr.section_id,
        "section_name": enr.section_name,
        "roll_no": ac.roll_no or enr.roll_no,
        "seat_no": ac.seat_no,
        "exam_center": ac.exam_center,
        "status": ac.status,
        "eligibility_rule_id": ac.eligibility_rule_id,
        "eligibility_overridden": ac.eligibility_overridden,
        "override_reason": ac.override_reason,
        "generated_by": ac.generated_by,
        "generated_at": ac.generated_at.astimezone(timezone.utc).isoformat(),
    }


def _sanitize_branding_for_doc(raw_brand: dict[str, Any]) -> dict[str, Any]:
    b = raw_brand.get("branding") if isinstance(raw_brand.get("branding"), dict) else {}
    return {
        "school_id": raw_brand.get("school_id"),
        "school_code": raw_brand.get("school_code"),
        "school_name": raw_brand.get("school_name"),
        "tagline": raw_brand.get("tagline"),
        "affiliation_board": raw_brand.get("affiliation_board"),
        "affiliation_no": raw_brand.get("affiliation_no"),
        "official_email": raw_brand.get("official_email"),
        "official_phone": raw_brand.get("official_phone"),
        "website": raw_brand.get("website"),
        "address": raw_brand.get("address"),
        "principal_name": raw_brand.get("principal_name"),
        "branding": {
            "logo_file_id": b.get("logo_file_id"),
            "logo_download_url": b.get("logo_download_url"),
            "show_logo": b.get("show_logo", True),
            "show_contact_info": b.get("show_contact_info", True),
            "show_principal_signature": b.get("show_principal_signature", False),
            "show_authorized_signature": b.get("show_authorized_signature", False),
            "show_school_stamp": b.get("show_school_stamp", False),
            "authorized_signatory_designation": b.get("authorized_signatory_designation"),
            "has_principal_signature": b.get("has_principal_signature", False),
            "has_authorized_signature": b.get("has_authorized_signature", False),
            "has_school_stamp": b.get("has_school_stamp", False),
            "report_header_text": b.get("report_header_text"),
            "report_footer_text": b.get("report_footer_text"),
        },
    }


class ExamService:
    """Lightweight school-scoped service for Step 10 examinations, admit cards & report cards."""

    def __init__(
        self,
        db: DatabaseManager,
        *,
        id_generator: IDGenerator,
        branding_service: SchoolBrandingService,
        entitlement_service: EntitlementService,
        repo: ExamRepository | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._id_gen = id_generator
        self._branding = branding_service
        self._ent = entitlement_service
        self._repo = repo or ExamRepository()
        self._audit = audit_repo or AuditRepository()

    def _is_fee_gate_enabled(self, school_id: str) -> bool:
        try:
            eff = self._ent.get_effective_access(school_id)
            feat = eff.get("features", {}).get("ADMIT_CARD_FEE_GATE", {})
            return bool(feat.get("effective_enabled", False))
        except Exception:
            return False

    # -----------------------------------------------------------------------
    # 1. Grading Rules
    # -----------------------------------------------------------------------

    def list_grading_scales(self, *, school_id: str, scale_name: str | None = None) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        clean_name = _clean_opt_str(scale_name, "scale_name", max_len=60)
        try:
            with self._db.connection() as conn:
                with conn.cursor() as cur:
                    rows = self._repo.list_grading_scales(cur, norm_school, scale_name=clean_name)
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc
        if rows:
            bands = [
                {
                    "id": b.id,
                    "scale_name": b.scale_name,
                    "min_percent": f"{b.min_percent:.2f}",
                    "max_percent": f"{b.max_percent:.2f}",
                    "grade": b.grade,
                    "grade_point": f"{b.grade_point:.2f}" if b.grade_point is not None else None,
                    "remarks": b.remarks,
                }
                for b in rows
            ]
            source = "SCHOOL_CONFIGURED"
        else:
            bands = [
                {
                    "id": None,
                    "scale_name": clean_name or "DEFAULT",
                    "min_percent": f"{lo:.2f}",
                    "max_percent": f"{hi:.2f}",
                    "grade": gr,
                    "grade_point": f"{gp:.2f}",
                    "remarks": rem,
                }
                for lo, hi, gr, gp, rem in _DEFAULT_GRADING_BANDS
            ]
            source = "DEFAULT_PHASE1_FALLBACK"
        return {"grading_source": source, "bands": bands}

    def replace_grading_scale(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_code: str,
        actor_role: str,
        payload: dict[str, Any],
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        if actor_role.strip().upper() != "TEACHER_ADMIN":
            raise ForbiddenError("Only School Administrators may configure grading rules.", error_code="INSUFFICIENT_PERMISSION")
        scale_name = (_clean_opt_str(payload.get("scale_name"), "scale_name", max_len=60) or "DEFAULT").upper()
        raw_bands = payload.get("bands")
        if not isinstance(raw_bands, list) or not raw_bands or len(raw_bands) > 20:
            raise ValidationError("Field 'bands' must be a non-empty list (max 20).", error_code="INVALID_GRADING_BANDS")

        parsed_bands: list[dict[str, Any]] = []
        seen_grades: set[str] = set()
        for item in raw_bands:
            if not isinstance(item, dict):
                raise ValidationError("Each grading band must be a JSON object.")
            lo = _parse_dec(item.get("min_percent"), "min_percent", min_val=ZERO, max_val=Decimal("100.00"))
            hi = _parse_dec(item.get("max_percent"), "max_percent", min_val=lo, max_val=Decimal("100.00"))
            grade = require_non_empty_str(item.get("grade"), "grade", 10).upper()
            if grade in seen_grades:
                raise ValidationError(f"Duplicate grade '{grade}' in grading scale.", error_code="DUPLICATE_GRADE")
            seen_grades.add(grade)
            gp = _parse_dec(item.get("grade_point"), "grade_point", min_val=ZERO, max_val=Decimal("20.00")) if item.get("grade_point") is not None else None
            rem = _clean_opt_str(item.get("remarks"), "remarks", max_len=100)
            parsed_bands.append({"min_percent": lo, "max_percent": hi, "grade": grade, "grade_point": gp, "remarks": rem})

        ordered = sorted(parsed_bands, key=lambda b: b["min_percent"])
        for i in range(1, len(ordered)):
            if ordered[i]["min_percent"] <= ordered[i - 1]["max_percent"]:
                raise ValidationError("Grading percentage bands must not overlap.", error_code="OVERLAPPING_GRADING_BANDS")

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    saved = self._repo.replace_grading_scale(
                        cur, school_id=norm_school, scale_name=scale_name, bands=parsed_bands
                    )
                    self._audit.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role="TEACHER_ADMIN",
                        action="EXAM_GRADING_SCALE_UPDATED",
                        category="EXAMS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="GRADING_SCALE",
                        entity_code=scale_name,
                        details={"band_count": len(saved)},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        return {
            "scale_name": scale_name,
            "grading_source": "SCHOOL_CONFIGURED",
            "bands": [
                {
                    "id": b.id,
                    "scale_name": b.scale_name,
                    "min_percent": f"{b.min_percent:.2f}",
                    "max_percent": f"{b.max_percent:.2f}",
                    "grade": b.grade,
                    "grade_point": f"{b.grade_point:.2f}" if b.grade_point is not None else None,
                    "remarks": b.remarks,
                }
                for b in saved
            ],
        }

    # -----------------------------------------------------------------------
    # 2. Exams & Schedules
    # -----------------------------------------------------------------------

    def create_exam(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_code: str,
        actor_role: str,
        payload: dict[str, Any],
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        if actor_role.strip().upper() != "TEACHER_ADMIN":
            raise ForbiddenError("Only School Administrators may create examinations.", error_code="INSUFFICIENT_PERMISSION")

        ay_id = parse_uuid(payload.get("academic_year_id"), "academic_year_id")
        name = require_non_empty_str(payload.get("name"), "name", 120)
        exam_type = (payload.get("exam_type") or "MIDTERM").strip().upper()
        if exam_type not in VALID_EXAM_TYPES:
            raise ValidationError(f"Unsupported exam_type '{exam_type}'.", error_code="INVALID_EXAM_TYPE")
        start_dt = parse_iso_date(payload.get("start_date"), "start_date")
        end_dt = parse_iso_date(payload.get("end_date"), "end_date")
        if end_dt < start_dt:
            raise ValidationError("end_date must be on or after start_date.", error_code="INVALID_DATE_RANGE")
        status = (payload.get("status") or "DRAFT").strip().upper()
        if status not in ("DRAFT", "SCHEDULED"):
            raise ValidationError("Initial exam status must be DRAFT or SCHEDULED.", error_code="INVALID_EXAM_STATUS")

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    if not self._repo.get_academic_year_ref(cur, norm_school, ay_id):
                        raise NotFoundError("Academic session not found for this school.", error_code="ACADEMIC_YEAR_NOT_FOUND")
                    code_res = self._id_gen.next_id(cur, norm_school, "EXAM", require_active_school=True)
                    exam_id = self._repo.create_exam(
                        cur,
                        school_id=norm_school,
                        exam_code=code_res.business_id,
                        academic_year_id=ay_id,
                        name=name,
                        exam_type=exam_type,
                        start_date=start_dt,
                        end_date=end_dt,
                        status=status,
                    )
                    row = self._repo.get_exam(cur, norm_school, exam_id)
                    self._audit.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role="TEACHER_ADMIN",
                        action="EXAM_CREATED",
                        category="EXAMS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="EXAM",
                        entity_id=exam_id,
                        entity_code=code_res.business_id,
                        details={"name": name, "exam_type": exam_type, "academic_year_id": ay_id},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except (ValidationError, ForbiddenError, NotFoundError):
            raise
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        return {"exam": _serialize_exam(row)}

    def update_exam(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_code: str,
        actor_role: str,
        exam_id: str,
        payload: dict[str, Any],
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        if actor_role.strip().upper() != "TEACHER_ADMIN":
            raise ForbiddenError("Only School Administrators may modify examinations.", error_code="INSUFFICIENT_PERMISSION")
        norm_exam = parse_uuid(exam_id, "exam_id")

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    existing = self._repo.get_exam(cur, norm_school, norm_exam, for_update=True)
                    if not existing:
                        raise NotFoundError("Examination not found.", error_code="EXAM_NOT_FOUND")
                    name = require_non_empty_str(payload.get("name", existing.name), "name", 120)
                    exam_type = str(payload.get("exam_type", existing.exam_type)).strip().upper()
                    if exam_type not in VALID_EXAM_TYPES:
                        raise ValidationError(f"Unsupported exam_type '{exam_type}'.", error_code="INVALID_EXAM_TYPE")
                    start_dt = parse_iso_date(payload["start_date"], "start_date") if payload.get("start_date") is not None else existing.start_date
                    end_dt = parse_iso_date(payload["end_date"], "end_date") if payload.get("end_date") is not None else existing.end_date
                    if end_dt < start_dt:
                        raise ValidationError("end_date must be on or after start_date.", error_code="INVALID_DATE_RANGE")
                    status = str(payload.get("status", existing.status)).strip().upper()
                    if status not in VALID_EXAM_STATUSES:
                        raise ValidationError(f"Unsupported exam status '{status}'.", error_code="INVALID_EXAM_STATUS")
                    self._repo.update_exam(
                        cur,
                        school_id=norm_school,
                        exam_id=norm_exam,
                        name=name,
                        exam_type=exam_type,
                        start_date=start_dt,
                        end_date=end_dt,
                        status=status,
                    )
                    updated = self._repo.get_exam(cur, norm_school, norm_exam)
                    self._audit.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role="TEACHER_ADMIN",
                        action="EXAM_UPDATED",
                        category="EXAMS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="EXAM",
                        entity_id=norm_exam,
                        entity_code=existing.exam_code,
                        details={"status_before": existing.status, "status_after": status},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except (ValidationError, ForbiddenError, NotFoundError):
            raise
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        return {"exam": _serialize_exam(updated)}

    def list_exams(
        self,
        *,
        school_id: str,
        academic_year_id: str | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_ay = parse_uuid(academic_year_id, "academic_year_id") if academic_year_id else None
        clean_st = _clean_opt_str(status, "status", max_len=20)
        eff_st = clean_st.upper() if clean_st else None
        if eff_st and eff_st not in VALID_EXAM_STATUSES:
            raise ValidationError(f"Unsupported exam status '{eff_st}'.", error_code="INVALID_EXAM_STATUS")
        safe_limit = parse_positive_int(limit, "limit", minimum=1, maximum=100)
        safe_offset = parse_positive_int(offset, "offset", minimum=0, maximum=100000)

        try:
            with self._db.connection() as conn:
                with conn.cursor() as cur:
                    total = self._repo.count_exams(cur, school_id=norm_school, academic_year_id=norm_ay, status=eff_st)
                    rows = self._repo.list_exams(
                        cur, school_id=norm_school, academic_year_id=norm_ay, status=eff_st, limit=safe_limit, offset=safe_offset
                    )
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        items = [_serialize_exam(e) for e in rows]
        return {
            "exams": items,
            "pagination": {
                "limit": safe_limit,
                "offset": safe_offset,
                "total_count": total,
                "returned_count": len(items),
                "has_more": (safe_offset + len(items)) < total,
            },
        }

    def get_exam_detail(self, *, school_id: str, actor_id: str, actor_role: str, exam_id: str) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = require_non_empty_str(actor_role, "actor_role", 30).upper()
        norm_exam = parse_uuid(exam_id, "exam_id")

        try:
            with self._db.connection() as conn:
                with conn.cursor() as cur:
                    exam = self._repo.get_exam(cur, norm_school, norm_exam)
                    if not exam:
                        raise NotFoundError("Examination not found.", error_code="EXAM_NOT_FOUND")
                    schedules = self._repo.list_schedules(
                        cur,
                        school_id=norm_school,
                        exam_id=norm_exam,
                        teacher_id=norm_actor if norm_role == "TEACHER" else None,
                        academic_year_id=exam.academic_year_id,
                    )
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        return {"exam": _serialize_exam(exam), "schedules": [_serialize_schedule(s) for s in schedules]}

    def create_schedule(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_code: str,
        actor_role: str,
        exam_id: str,
        payload: dict[str, Any],
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        if actor_role.strip().upper() != "TEACHER_ADMIN":
            raise ForbiddenError("Only School Administrators may configure examination schedules.", error_code="INSUFFICIENT_PERMISSION")
        norm_exam = parse_uuid(exam_id, "exam_id")
        class_id = parse_uuid(payload.get("class_id"), "class_id")
        subject_id = parse_uuid(payload.get("subject_id"), "subject_id")
        ex_date = parse_iso_date(payload.get("exam_date"), "exam_date")
        start_t = _parse_time_opt(payload.get("start_time"), "start_time")
        end_t = _parse_time_opt(payload.get("end_time"), "end_time")
        if start_t and end_t and end_t <= start_t:
            raise ValidationError("end_time must be after start_time.", error_code="INVALID_SCHEDULE_TIME")
        max_marks = _parse_dec(payload.get("max_marks"), "max_marks", min_val=ZERO, allow_zero=False)
        pass_marks = _parse_dec(payload.get("pass_marks"), "pass_marks", min_val=ZERO, max_val=max_marks)
        room_no = _clean_opt_str(payload.get("room_no"), "room_no", max_len=30)

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    exam = self._repo.get_exam(cur, norm_school, norm_exam, for_update=True)
                    if not exam:
                        raise NotFoundError("Examination not found.", error_code="EXAM_NOT_FOUND")
                    if exam.status in ("MARKS_LOCKED", "PUBLISHED"):
                        raise ConflictError("Cannot add schedule after marks lock/publication.", error_code="EXAM_LOCKED")
                    if ex_date < exam.start_date or ex_date > exam.end_date:
                        raise ValidationError("exam_date must fall within examination start_date and end_date.", error_code="SCHEDULE_DATE_OUT_OF_RANGE")
                    if not self._repo.get_class_ref(cur, norm_school, class_id):
                        raise NotFoundError("Class not found for this school.", error_code="CLASS_NOT_FOUND")
                    sub = self._repo.get_subject_ref(cur, norm_school, subject_id)
                    if not sub or not sub[4]:
                        raise NotFoundError("Active subject not found for this school.", error_code="SUBJECT_NOT_FOUND")
                    if self._repo.get_schedule_by_exam_class_subject(cur, norm_school, norm_exam, class_id, subject_id):
                        raise ConflictError("Schedule already exists for this exam, class, and subject.", error_code="DUPLICATE_EXAM_SCHEDULE")

                    sched_id = self._repo.create_schedule(
                        cur,
                        school_id=norm_school,
                        exam_id=norm_exam,
                        class_id=class_id,
                        subject_id=subject_id,
                        exam_date=ex_date,
                        start_time=start_t,
                        end_time=end_t,
                        room_no=room_no,
                        max_marks=max_marks,
                        pass_marks=pass_marks,
                    )
                    sched = self._repo.get_schedule(cur, norm_school, sched_id)
                    self._audit.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role="TEACHER_ADMIN",
                        action="EXAM_SCHEDULE_CREATED",
                        category="EXAMS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="EXAM_SCHEDULE",
                        entity_id=sched_id,
                        entity_code=exam.exam_code,
                        details={"class_id": class_id, "subject_id": subject_id, "max_marks": str(max_marks), "pass_marks": str(pass_marks)},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except (ValidationError, ForbiddenError, NotFoundError, ConflictError):
            raise
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        return {"schedule": _serialize_schedule(sched)}

    def update_schedule(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_code: str,
        actor_role: str,
        exam_id: str,
        schedule_id: str,
        payload: dict[str, Any],
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        if actor_role.strip().upper() != "TEACHER_ADMIN":
            raise ForbiddenError("Only School Administrators may modify examination schedules.", error_code="INSUFFICIENT_PERMISSION")
        norm_exam = parse_uuid(exam_id, "exam_id")
        norm_sched = parse_uuid(schedule_id, "schedule_id")

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    exam = self._repo.get_exam(cur, norm_school, norm_exam, for_update=True)
                    if not exam:
                        raise NotFoundError("Examination not found.", error_code="EXAM_NOT_FOUND")
                    if exam.status in ("MARKS_LOCKED", "PUBLISHED"):
                        raise ConflictError("Cannot update schedule after marks lock/publication.", error_code="EXAM_LOCKED")
                    existing = self._repo.get_schedule(cur, norm_school, norm_sched, exam_id=norm_exam, for_update=True)
                    if not existing:
                        raise NotFoundError("Examination schedule not found.", error_code="SCHEDULE_NOT_FOUND")

                    ex_date = parse_iso_date(payload["exam_date"], "exam_date") if payload.get("exam_date") is not None else existing.exam_date
                    if ex_date < exam.start_date or ex_date > exam.end_date:
                        raise ValidationError("exam_date must fall within examination start_date and end_date.", error_code="SCHEDULE_DATE_OUT_OF_RANGE")
                    start_t = _parse_time_opt(payload["start_time"], "start_time") if "start_time" in payload else existing.start_time
                    end_t = _parse_time_opt(payload["end_time"], "end_time") if "end_time" in payload else existing.end_time
                    if start_t and end_t and end_t <= start_t:
                        raise ValidationError("end_time must be after start_time.", error_code="INVALID_SCHEDULE_TIME")
                    max_m = _parse_dec(payload["max_marks"], "max_marks", min_val=ZERO, allow_zero=False) if "max_marks" in payload else existing.max_marks
                    pass_m = _parse_dec(payload["pass_marks"], "pass_marks", min_val=ZERO, max_val=max_m) if "pass_marks" in payload else existing.pass_marks
                    if pass_m > max_m:
                        raise ValidationError("pass_marks cannot exceed max_marks.", error_code="OUT_OF_RANGE")
                    room = _clean_opt_str(payload["room_no"], "room_no", max_len=30) if "room_no" in payload else existing.room_no

                    self._repo.update_schedule(
                        cur,
                        school_id=norm_school,
                        schedule_id=norm_sched,
                        exam_date=ex_date,
                        start_time=start_t,
                        end_time=end_t,
                        room_no=room,
                        max_marks=max_m,
                        pass_marks=pass_m,
                    )
                    updated = self._repo.get_schedule(cur, norm_school, norm_sched, exam_id=norm_exam)
        except (ValidationError, ForbiddenError, NotFoundError, ConflictError):
            raise
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        return {"schedule": _serialize_schedule(updated)}

    def list_schedules(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        exam_id: str,
        class_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = require_non_empty_str(actor_role, "actor_role", 30).upper()
        norm_exam = parse_uuid(exam_id, "exam_id")
        norm_cls = parse_uuid(class_id, "class_id") if class_id else None

        try:
            with self._db.connection() as conn:
                with conn.cursor() as cur:
                    exam = self._repo.get_exam(cur, norm_school, norm_exam)
                    if not exam:
                        raise NotFoundError("Examination not found.", error_code="EXAM_NOT_FOUND")
                    rows = self._repo.list_schedules(
                        cur,
                        school_id=norm_school,
                        exam_id=norm_exam,
                        class_id=norm_cls,
                        teacher_id=norm_actor if norm_role == "TEACHER" else None,
                        academic_year_id=exam.academic_year_id,
                    )
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        return {"exam": _serialize_exam(exam), "schedules": [_serialize_schedule(s) for s in rows]}

    # -----------------------------------------------------------------------
    # 3. Eligibility Rules & Admit Cards
    # -----------------------------------------------------------------------

    def list_eligibility_rules(self, *, school_id: str) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        gate_on = self._is_fee_gate_enabled(norm_school)
        try:
            with self._db.connection() as conn:
                with conn.cursor() as cur:
                    rules = self._repo.list_eligibility_rules(cur, norm_school)
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc
        return {
            "admit_card_fee_gate_enabled": gate_on,
            "rules": [
                {
                    "rule_id": r.id,
                    "rule_code": r.rule_code,
                    "rule_type": r.rule_type,
                    "academic_year_id": r.academic_year_id,
                    "exam_id": r.exam_id,
                    "max_allowed_due_amount": f"{r.max_allowed_due_amount:.2f}",
                    "block_on_overdue_invoice": r.block_on_overdue_invoice,
                    "allow_manual_override": r.allow_manual_override,
                    "is_active": r.is_active,
                }
                for r in rules
            ],
        }

    def create_eligibility_rule(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        if actor_role.strip().upper() != "TEACHER_ADMIN":
            raise ForbiddenError("Only School Administrators may configure admit card eligibility rules.", error_code="INSUFFICIENT_PERMISSION")
        rule_code = require_non_empty_str(payload.get("rule_code"), "rule_code", 40).upper()
        ay_id = parse_uuid(payload["academic_year_id"], "academic_year_id") if payload.get("academic_year_id") else None
        ex_id = parse_uuid(payload["exam_id"], "exam_id") if payload.get("exam_id") else None
        max_due = _parse_dec(payload.get("max_allowed_due_amount", "0.00"), "max_allowed_due_amount", min_val=ZERO, max_val=Decimal("9999999.99"))
        block_ov = bool(payload.get("block_on_overdue_invoice", True))
        allow_ov = bool(payload.get("allow_manual_override", True))

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    rule = self._repo.create_eligibility_rule(
                        cur,
                        school_id=norm_school,
                        rule_code=rule_code,
                        academic_year_id=ay_id,
                        exam_id=ex_id,
                        max_allowed_due_amount=max_due,
                        block_on_overdue_invoice=block_ov,
                        allow_manual_override=allow_ov,
                        created_by=norm_actor,
                    )
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        return {
            "admit_card_fee_gate_enabled": self._is_fee_gate_enabled(norm_school),
            "rule": {
                "rule_id": rule.id,
                "rule_code": rule.rule_code,
                "max_allowed_due_amount": f"{rule.max_allowed_due_amount:.2f}",
                "block_on_overdue_invoice": rule.block_on_overdue_invoice,
                "allow_manual_override": rule.allow_manual_override,
                "is_active": rule.is_active,
            },
        }

    @staticmethod
    def _evaluate_student_eligibility(
        enr: StudentExamEnrollmentRow,
        *,
        fee_gate_enabled: bool,
        rule: EligibilityRuleRow | None,
        due_amt: Decimal,
        overdue_cnt: int,
    ) -> tuple[bool, str | None, str]:
        if enr.student_status != "ACTIVE" or enr.enrollment_status not in ("ACTIVE", "PROMOTED", "COMPLETED"):
            return False, "Student is not active for this examination.", "INACTIVE_ENROLLMENT"
        if not fee_gate_enabled or rule is None:
            return True, None, "NOT_ENFORCED_DEFAULT"
        if due_amt > rule.max_allowed_due_amount:
            return False, f"Outstanding dues ({due_amt:.2f}) exceed allowed limit ({rule.max_allowed_due_amount:.2f}).", "FEE_DUE_EXCEEDS_LIMIT"
        if rule.block_on_overdue_invoice and overdue_cnt > 0:
            return False, f"Student has {overdue_cnt} overdue invoice(s).", "OVERDUE_INVOICES_EXIST"
        return True, None, "FEE_GATE_PASSED"

    def check_admit_card_eligibility(
        self,
        *,
        school_id: str,
        exam_id: str,
        student_id: str | None = None,
        class_id: str | None = None,
        section_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_exam = parse_uuid(exam_id, "exam_id")
        if not student_id and not class_id:
            raise ValidationError("Either student_id or class_id is required.", error_code="MISSING_TARGET")
        norm_stu = parse_uuid(student_id, "student_id") if student_id else None
        norm_cls = parse_uuid(class_id, "class_id") if class_id else None
        norm_sec = parse_uuid(section_id, "section_id") if section_id else None
        fee_gate = self._is_fee_gate_enabled(norm_school)

        try:
            with self._db.connection() as conn:
                with conn.cursor() as cur:
                    exam = self._repo.get_exam(cur, norm_school, norm_exam)
                    if not exam:
                        raise NotFoundError("Examination not found.", error_code="EXAM_NOT_FOUND")
                    rule = self._repo.get_active_admit_card_rule(cur, norm_school, exam_id=norm_exam, academic_year_id=exam.academic_year_id)
                    if norm_stu:
                        enr = self._repo.get_student_enrollment_for_year(cur, norm_school, norm_stu, exam.academic_year_id)
                        if not enr:
                            raise NotFoundError("Student enrollment not found for examination session.", error_code="ENROLLMENT_NOT_FOUND")
                        enrs = [enr]
                    else:
                        enrs = self._repo.list_enrollments_for_class_year(
                            cur, school_id=norm_school, academic_year_id=exam.academic_year_id, class_id=norm_cls, section_id=norm_sec, active_students_only=False
                        )
                    standings = self._repo.get_students_fee_standing(cur, norm_school, [e.student_id for e in enrs])
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        results: list[dict[str, Any]] = []
        for e in enrs:
            due, ov_cnt = standings.get(e.student_id, (ZERO, 0))
            ok, reason, status_code = self._evaluate_student_eligibility(e, fee_gate_enabled=fee_gate, rule=rule, due_amt=due, overdue_cnt=ov_cnt)
            results.append(
                {
                    "student_id": e.student_id,
                    "student_code": e.student_code,
                    "student_name": e.student_name,
                    "class_name": e.class_name,
                    "section_name": e.section_name,
                    "roll_no": e.roll_no,
                    "is_eligible": ok,
                    "fee_eligibility_status": status_code,
                    "reason": reason,
                    "outstanding_due_amount": f"{due:.2f}",
                    "overdue_invoice_count": ov_cnt,
                }
            )
        return {
            "exam_id": exam.id,
            "fee_gate_enforced": bool(fee_gate and rule is not None),
            "rule_id": rule.id if rule else None,
            "students": results,
        }

    def issue_admit_cards(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_code: str,
        actor_role: str,
        exam_id: str,
        payload: dict[str, Any],
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        if actor_role.strip().upper() != "TEACHER_ADMIN":
            raise ForbiddenError("Only School Administrators may issue admit cards.", error_code="INSUFFICIENT_PERMISSION")
        norm_exam = parse_uuid(exam_id, "exam_id")
        stu_id = parse_uuid(payload["student_id"], "student_id") if payload.get("student_id") else None
        cls_id = parse_uuid(payload["class_id"], "class_id") if payload.get("class_id") else None
        sec_id = parse_uuid(payload["section_id"], "section_id") if payload.get("section_id") else None
        if bool(stu_id) == bool(cls_id):
            raise ValidationError("Provide either 'student_id' (individual) OR 'class_id' (bulk).", error_code="INVALID_ADMIT_CARD_TARGET")
        exam_center = _clean_opt_str(payload.get("exam_center"), "exam_center", max_len=120)
        seat_no = _clean_opt_str(payload.get("seat_no"), "seat_no", max_len=20)
        override_flag = bool(payload.get("override_eligibility", False))
        override_reason = _clean_opt_str(payload.get("override_reason"), "override_reason", max_len=300)
        if override_flag and (not override_reason or len(override_reason) < 3):
            raise ValidationError("override_reason (at least 3 chars) is required when overriding eligibility.", error_code="OVERRIDE_REASON_REQUIRED")

        fee_gate = self._is_fee_gate_enabled(norm_school)
        issued_list: list[dict[str, Any]] = []
        existing_list: list[dict[str, Any]] = []
        blocked_list: list[dict[str, Any]] = []

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    exam = self._repo.get_exam(cur, norm_school, norm_exam)
                    if not exam:
                        raise NotFoundError("Examination not found.", error_code="EXAM_NOT_FOUND")
                    server_now = self._repo.get_server_timestamp(cur)
                    rule = self._repo.get_active_admit_card_rule(cur, norm_school, exam_id=norm_exam, academic_year_id=exam.academic_year_id)

                    if stu_id:
                        enr = self._repo.get_student_enrollment_for_year(cur, norm_school, stu_id, exam.academic_year_id)
                        if not enr:
                            raise NotFoundError("Student enrollment not found for examination session.", error_code="ENROLLMENT_NOT_FOUND")
                        enrs = [enr]
                    else:
                        enrs = self._repo.list_enrollments_for_class_year(
                            cur, school_id=norm_school, academic_year_id=exam.academic_year_id, class_id=cls_id, section_id=sec_id, active_students_only=True
                        )
                        if not enrs:
                            raise NotFoundError("No active enrolled students found for class/section.", error_code="NO_ELIGIBLE_STUDENTS")

                    standings = self._repo.get_students_fee_standing(cur, norm_school, [e.student_id for e in enrs])
                    for idx, e in enumerate(enrs):
                        existing = self._repo.get_admit_card_by_exam_student(cur, norm_school, norm_exam, e.student_id, for_update=True)
                        if existing:
                            if existing.status == "REVOKED":
                                if stu_id:
                                    raise ConflictError(f"Admit card {existing.admit_card_no} was REVOKED and cannot be reissued directly.", error_code="ADMIT_CARD_REVOKED")
                                blocked_list.append({"student_id": e.student_id, "reason": f"Admit card {existing.admit_card_no} is REVOKED"})
                                continue
                            # Preserve identical admit_card_no on re-issuance / reprint
                            existing_list.append(_serialize_admit_card(existing, e))
                            continue

                        due, ov_cnt = standings.get(e.student_id, (ZERO, 0))
                        ok, reason, _code = self._evaluate_student_eligibility(
                            e, fee_gate_enabled=fee_gate, rule=rule, due_amt=due, overdue_cnt=ov_cnt
                        )
                        used_override = False
                        if not ok:
                            if override_flag and e.student_status == "ACTIVE" and (rule is None or rule.allow_manual_override):
                                used_override = True
                            else:
                                if stu_id:
                                    raise ConflictError(reason or "Student is not eligible for admit card.", error_code="ADMIT_CARD_FEE_ELIGIBILITY_BLOCKED")
                                blocked_list.append({"student_id": e.student_id, "student_name": e.student_name, "reason": reason})
                                continue

                        adm_no = self._id_gen.next_id(cur, norm_school, "ADMIT_CARD", require_active_school=True).business_id
                        card_seat = seat_no if (stu_id and seat_no) else (f"{seat_no}-{idx + 1}" if seat_no else None)
                        card_id = self._repo.insert_admit_card(
                            cur,
                            school_id=norm_school,
                            admit_card_no=adm_no,
                            exam_id=norm_exam,
                            student_id=e.student_id,
                            enrollment_id=e.enrollment_id,
                            roll_no=e.roll_no,
                            seat_no=card_seat,
                            exam_center=exam_center,
                            eligibility_rule_id=rule.id if rule else None,
                            eligibility_overridden=used_override,
                            override_reason=override_reason if used_override else None,
                            generated_by=norm_actor,
                            generated_at=server_now,
                        )
                        created = self._repo.get_admit_card_by_id(cur, norm_school, norm_exam, card_id)
                        issued_list.append(_serialize_admit_card(created, e))
                        self._audit.insert_erp_audit(
                            cur,
                            school_id=norm_school,
                            actor_user_id=norm_actor,
                            actor_user_code=actor_code,
                            actor_role="TEACHER_ADMIN",
                            action="ADMIT_CARD_ISSUED",
                            category="ADMIT_CARDS",
                            result="SUCCESS",
                            severity="INFO",
                            entity_type="ADMIT_CARD",
                            entity_id=card_id,
                            entity_code=adm_no,
                            details={"exam_id": norm_exam, "student_id": e.student_id, "eligibility_overridden": used_override},
                            ip_address=ip_address,
                            request_id=request_id,
                        )
        except (ValidationError, ForbiddenError, NotFoundError, ConflictError):
            raise
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        return {
            "exam": _serialize_exam(exam),
            "issued_count": len(issued_list),
            "reused_existing_count": len(existing_list),
            "ineligible_count": len(blocked_list),
            "issued": issued_list,
            "existing": existing_list,
            "ineligible": blocked_list,
        }

    def list_admit_cards(
        self,
        *,
        school_id: str,
        exam_id: str,
        class_id: str | None = None,
        section_id: str | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_exam = parse_uuid(exam_id, "exam_id")
        norm_cls = parse_uuid(class_id, "class_id") if class_id else None
        norm_sec = parse_uuid(section_id, "section_id") if section_id else None
        eff_st = status.strip().upper() if status and status.strip() else None
        if eff_st and eff_st not in VALID_ADMIT_CARD_STATUSES:
            raise ValidationError(f"Unsupported admit card status '{eff_st}'.", error_code="INVALID_ADMIT_CARD_STATUS")
        safe_limit = parse_positive_int(limit, "limit", minimum=1, maximum=100)
        safe_offset = parse_positive_int(offset, "offset", minimum=0, maximum=100000)

        try:
            with self._db.connection() as conn:
                with conn.cursor() as cur:
                    exam = self._repo.get_exam(cur, norm_school, norm_exam)
                    if not exam:
                        raise NotFoundError("Examination not found.", error_code="EXAM_NOT_FOUND")
                    total, pairs = self._repo.list_admit_cards(
                        cur, school_id=norm_school, exam_id=norm_exam, class_id=norm_cls, section_id=norm_sec, status=eff_st, limit=safe_limit, offset=safe_offset
                    )
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        items = [_serialize_admit_card(ac, enr) for ac, enr in pairs]
        return {
            "exam": _serialize_exam(exam),
            "admit_cards": items,
            "pagination": {"limit": safe_limit, "offset": safe_offset, "total_count": total, "returned_count": len(items), "has_more": (safe_offset + len(items)) < total},
        }

    def revoke_admit_card(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_code: str,
        actor_role: str,
        exam_id: str,
        admit_card_id: str,
        reason: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        if actor_role.strip().upper() != "TEACHER_ADMIN":
            raise ForbiddenError("Only School Administrators may revoke admit cards.", error_code="INSUFFICIENT_PERMISSION")
        norm_exam = parse_uuid(exam_id, "exam_id")
        norm_ac = parse_uuid(admit_card_id, "admit_card_id")
        clean_reason = require_non_empty_str(reason, "reason", 300)

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    ac = self._repo.get_admit_card_by_id(cur, norm_school, norm_exam, norm_ac, for_update=True)
                    if not ac:
                        raise NotFoundError("Admit card not found.", error_code="ADMIT_CARD_NOT_FOUND")
                    if ac.status == "REVOKED":
                        raise ConflictError("Admit card is already REVOKED.", error_code="ADMIT_CARD_ALREADY_REVOKED")
                    self._repo.update_admit_card_status(cur, school_id=norm_school, admit_card_id=norm_ac, status="REVOKED")
                    self._audit.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role="TEACHER_ADMIN",
                        action="ADMIT_CARD_REVOKED",
                        category="ADMIT_CARDS",
                        result="SUCCESS",
                        severity="WARNING",
                        entity_type="ADMIT_CARD",
                        entity_id=norm_ac,
                        entity_code=ac.admit_card_no,
                        details={"reason": clean_reason},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except (ValidationError, ForbiddenError, NotFoundError, ConflictError):
            raise
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        return {"admit_card_id": norm_ac, "admit_card_no": ac.admit_card_no, "status": "REVOKED", "reason": clean_reason}

    def get_admit_card_document_data(
        self,
        *,
        school_id: str,
        exam_id: str,
        admit_card_id: str,
        reprint: bool = False,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_exam = parse_uuid(exam_id, "exam_id")
        norm_ac = parse_uuid(admit_card_id, "admit_card_id")

        try:
            with self._db.connection() as conn:
                with conn.cursor() as cur:
                    exam = self._repo.get_exam(cur, norm_school, norm_exam)
                    if not exam:
                        raise NotFoundError("Examination not found.", error_code="EXAM_NOT_FOUND")
                    ac = self._repo.get_admit_card_by_id(cur, norm_school, norm_exam, norm_ac)
                    if not ac:
                        raise NotFoundError("Admit card not found.", error_code="ADMIT_CARD_NOT_FOUND")
                    enr = self._repo.get_student_enrollment_for_year(cur, norm_school, ac.student_id, exam.academic_year_id)
                    if not enr:
                        raise NotFoundError("Student enrollment not found.", error_code="ENROLLMENT_NOT_FOUND")
                    schedules = self._repo.list_schedules(cur, school_id=norm_school, exam_id=norm_exam, class_id=enr.class_id)
                    brand = _sanitize_branding_for_doc(self._branding.get_school_branding_in_cursor(cur, norm_school))
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        return {
            "document_metadata": {
                "document_type": "EXAM_ADMIT_CARD",
                "render_mode": "DESKTOP_CLIENT",
                "presentation_mode": "REPRINT" if reprint else "ORIGINAL",
                "watermark_label": "REVOKED ADMIT CARD" if ac.status == "REVOKED" else None,
            },
            "school": brand,
            "exam": _serialize_exam(exam),
            "admit_card": _serialize_admit_card(ac, enr),
            "schedule": [_serialize_schedule(s) for s in schedules],
            "instructions": list(_DEFAULT_ADMIT_INSTRUCTIONS),
        }

    def get_bulk_admit_cards_document_data(
        self,
        *,
        school_id: str,
        exam_id: str,
        class_id: str | None = None,
        section_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_exam = parse_uuid(exam_id, "exam_id")
        norm_cls = parse_uuid(class_id, "class_id") if class_id else None
        norm_sec = parse_uuid(section_id, "section_id") if section_id else None
        safe_limit = parse_positive_int(limit, "limit", minimum=1, maximum=100)
        safe_offset = parse_positive_int(offset, "offset", minimum=0, maximum=100000)

        try:
            with self._db.connection() as conn:
                with conn.cursor() as cur:
                    exam = self._repo.get_exam(cur, norm_school, norm_exam)
                    if not exam:
                        raise NotFoundError("Examination not found.", error_code="EXAM_NOT_FOUND")
                    total, pairs = self._repo.list_admit_cards(
                        cur, school_id=norm_school, exam_id=norm_exam, class_id=norm_cls, section_id=norm_sec, status="ISSUED", limit=safe_limit, offset=safe_offset
                    )
                    all_scheds = self._repo.list_schedules(cur, school_id=norm_school, exam_id=norm_exam, class_id=norm_cls)
                    brand = _sanitize_branding_for_doc(self._branding.get_school_branding_in_cursor(cur, norm_school))
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        sched_by_class: dict[str, list[dict[str, Any]]] = {}
        for s in all_scheds:
            sched_by_class.setdefault(s.class_id, []).append(_serialize_schedule(s))

        cards = [
            {
                "admit_card": _serialize_admit_card(ac, enr),
                "schedule": sched_by_class.get(enr.class_id, []),
            }
            for ac, enr in pairs
        ]
        return {
            "document_metadata": {"document_type": "EXAM_ADMIT_CARD_BULK", "render_mode": "DESKTOP_CLIENT"},
            "school": brand,
            "exam": _serialize_exam(exam),
            "instructions": list(_DEFAULT_ADMIT_INSTRUCTIONS),
            "admit_cards": cards,
            "pagination": {"limit": safe_limit, "offset": safe_offset, "total_count": total, "returned_count": len(cards), "has_more": (safe_offset + len(cards)) < total},
        }

    # -----------------------------------------------------------------------
    # 4. Marks Entry, Corrections, Publication & Report Cards
    # -----------------------------------------------------------------------

    def get_schedule_marks(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        exam_id: str,
        schedule_id: str,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = require_non_empty_str(actor_role, "actor_role", 30).upper()
        norm_exam = parse_uuid(exam_id, "exam_id")
        norm_sched = parse_uuid(schedule_id, "schedule_id")

        try:
            with self._db.connection() as conn:
                with conn.cursor() as cur:
                    exam = self._repo.get_exam(cur, norm_school, norm_exam)
                    if not exam:
                        raise NotFoundError("Examination not found.", error_code="EXAM_NOT_FOUND")
                    sched = self._repo.get_schedule(cur, norm_school, norm_sched, exam_id=norm_exam)
                    if not sched:
                        raise NotFoundError("Examination schedule not found.", error_code="SCHEDULE_NOT_FOUND")
                    if norm_role == "TEACHER":
                        if not self._repo.is_teacher_assigned_for_schedule(
                            cur,
                            school_id=norm_school,
                            teacher_id=norm_actor,
                            academic_year_id=exam.academic_year_id,
                            class_id=sched.class_id,
                            subject_id=sched.subject_id,
                        ):
                            raise ForbiddenError("Teacher is not assigned to this class/subject.", error_code="TEACHER_NOT_ASSIGNED")
                    enrs = self._repo.list_enrollments_for_class_year(
                        cur, school_id=norm_school, academic_year_id=exam.academic_year_id, class_id=sched.class_id, active_students_only=False
                    )
                    marks = self._repo.list_marks_for_schedule(cur, norm_school, norm_sched)
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        marks_map = {m.student_id: m for m in marks}
        roster: list[dict[str, Any]] = []
        for e in enrs:
            m = marks_map.get(e.student_id)
            roster.append(
                {
                    "student_id": e.student_id,
                    "student_code": e.student_code,
                    "student_name": e.student_name,
                    "roll_no": e.roll_no,
                    "section_name": e.section_name,
                    "mark_id": m.id if m else None,
                    "marks_obtained": f"{m.marks_obtained:.2f}" if (m and m.marks_obtained is not None) else None,
                    "is_absent": m.is_absent if m else False,
                    "grade": m.grade if m else None,
                    "remarks": m.remarks if m else None,
                    "is_locked": m.is_locked if m else False,
                }
            )
        return {"exam": _serialize_exam(exam), "schedule": _serialize_schedule(sched), "marks": roster}

    def submit_schedule_marks(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_code: str,
        actor_role: str,
        exam_id: str,
        schedule_id: str,
        payload: dict[str, Any],
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = require_non_empty_str(actor_role, "actor_role", 30).upper()
        if norm_role not in ("TEACHER_ADMIN", "TEACHER"):
            raise ForbiddenError("Only teachers and administrators may enter marks.", error_code="INSUFFICIENT_PERMISSION")
        norm_exam = parse_uuid(exam_id, "exam_id")
        norm_sched = parse_uuid(schedule_id, "schedule_id")

        raw_entries = payload.get("entries")
        if not isinstance(raw_entries, list) or not raw_entries or len(raw_entries) > 200:
            raise ValidationError("Field 'entries' must be a non-empty list (max 200).", error_code="INVALID_MARKS_ENTRIES")
        is_correction = bool(payload.get("is_correction", False))
        correction_reason = _clean_opt_str(payload.get("correction_reason"), "correction_reason", max_len=300)
        if is_correction and (norm_role != "TEACHER_ADMIN" or not correction_reason or len(correction_reason) < 3):
            if norm_role != "TEACHER_ADMIN":
                raise ForbiddenError("Only School Administrators may perform authorized mark corrections.", error_code="INSUFFICIENT_PERMISSION")
            raise ValidationError("correction_reason (min 3 chars) is required for mark corrections.", error_code="CORRECTION_REASON_REQUIRED")

        parsed_entries: list[dict[str, Any]] = []
        seen_sids: set[str] = set()
        for item in raw_entries:
            if not isinstance(item, dict):
                raise ValidationError("Each marks entry must be an object.")
            sid = parse_uuid(item.get("student_id"), "student_id")
            if sid in seen_sids:
                raise ValidationError(f"Duplicate student_id '{sid}' in marks entries.", error_code="DUPLICATE_STUDENT_MARK")
            seen_sids.add(sid)
            is_abs = bool(item.get("is_absent", False))
            raw_m = item.get("marks_obtained")
            if is_abs:
                if raw_m is not None:
                    raise ValidationError("Absent students cannot have numeric marks_obtained.", error_code="ABSENT_WITH_MARKS")
                marks_val = None
            else:
                if raw_m is None:
                    raise ValidationError("Present students require marks_obtained.", error_code="MISSING_MARKS")
                marks_val = raw_m  # validated after reading schedule.max_marks
            rem = _clean_opt_str(item.get("remarks"), "remarks", max_len=200)
            parsed_entries.append({"student_id": sid, "is_absent": is_abs, "raw_marks": marks_val, "remarks": rem})

        saved_items: list[dict[str, Any]] = []
        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    staff = self._repo.get_active_staff(cur, norm_school, norm_actor)
                    if not staff:
                        raise ForbiddenError("Active staff account required for marks entry.", error_code="INACTIVE_ACTOR")
                    exam = self._repo.get_exam(cur, norm_school, norm_exam, for_update=True)
                    if not exam:
                        raise NotFoundError("Examination not found.", error_code="EXAM_NOT_FOUND")
                    sched = self._repo.get_schedule(cur, norm_school, norm_sched, exam_id=norm_exam, for_update=True)
                    if not sched:
                        raise NotFoundError("Examination schedule not found.", error_code="SCHEDULE_NOT_FOUND")

                    if norm_role == "TEACHER":
                        if exam.status in ("MARKS_LOCKED", "PUBLISHED"):
                            raise ForbiddenError("Marks are locked/published; contact School Administrator for corrections.", error_code="MARKS_LOCKED")
                        if not self._repo.is_teacher_assigned_for_schedule(
                            cur,
                            school_id=norm_school,
                            teacher_id=norm_actor,
                            academic_year_id=exam.academic_year_id,
                            class_id=sched.class_id,
                            subject_id=sched.subject_id,
                        ):
                            raise ForbiddenError("Teacher is not assigned to this class/subject.", error_code="TEACHER_NOT_ASSIGNED")

                    bands = self._repo.list_grading_scales(cur, norm_school, scale_name="DEFAULT")
                    enrs = self._repo.list_enrollments_for_class_year(
                        cur, school_id=norm_school, academic_year_id=exam.academic_year_id, class_id=sched.class_id, active_students_only=False
                    )
                    enrolled_sids = {e.student_id for e in enrs}

                    for entry in parsed_entries:
                        sid = entry["student_id"]
                        if sid not in enrolled_sids:
                            raise ValidationError(f"Student '{sid}' is not enrolled in this class/session.", error_code="STUDENT_NOT_ENROLLED")
                        prev = self._repo.get_mark(cur, norm_school, norm_sched, sid, for_update=True)
                        if (exam.status in ("MARKS_LOCKED", "PUBLISHED") or (prev and prev.is_locked)):
                            if norm_role != "TEACHER_ADMIN" or not is_correction:
                                raise ConflictError(
                                    "Marks are locked/published; TEACHER_ADMIN must submit with is_correction=true and correction_reason.",
                                    error_code="MARKS_LOCKED",
                                )

                        if entry["is_absent"]:
                            clean_m: Decimal | None = None
                            grade = "AB"
                        else:
                            clean_m = _parse_dec(entry["raw_marks"], "marks_obtained", min_val=ZERO, max_val=sched.max_marks)
                            pct = Decimal(_pct_str(clean_m, sched.max_marks))
                            grade, _, _, _ = _resolve_grade(pct, bands)

                        saved = self._repo.upsert_mark(
                            cur,
                            school_id=norm_school,
                            exam_schedule_id=norm_sched,
                            student_id=sid,
                            marks_obtained=clean_m,
                            is_absent=entry["is_absent"],
                            grade=grade,
                            remarks=entry["remarks"],
                            entered_by=norm_actor,
                            verified_by=norm_actor if norm_role == "TEACHER_ADMIN" else None,
                        )
                        if is_correction or (prev is not None and (prev.marks_obtained != clean_m or prev.is_absent != entry["is_absent"])):
                            self._audit.insert_erp_audit(
                                cur,
                                school_id=norm_school,
                                actor_user_id=norm_actor,
                                actor_user_code=actor_code,
                                actor_role=norm_role,
                                action="EXAM_MARKS_CORRECTED" if is_correction else "EXAM_MARKS_UPDATED",
                                category="EXAMS",
                                result="SUCCESS",
                                severity="INFO",
                                entity_type="EXAM_MARK",
                                entity_id=saved.id,
                                entity_code=exam.exam_code,
                                details={
                                    "student_id": sid,
                                    "schedule_id": norm_sched,
                                    "marks_before": str(prev.marks_obtained) if (prev and prev.marks_obtained is not None) else None,
                                    "marks_after": str(clean_m) if clean_m is not None else None,
                                    "is_absent_before": prev.is_absent if prev else None,
                                    "is_absent_after": entry["is_absent"],
                                    "correction_reason": correction_reason,
                                },
                                ip_address=ip_address,
                                request_id=request_id,
                            )
                        saved_items.append(
                            {
                                "mark_id": saved.id,
                                "student_id": saved.student_id,
                                "marks_obtained": f"{saved.marks_obtained:.2f}" if saved.marks_obtained is not None else None,
                                "is_absent": saved.is_absent,
                                "grade": saved.grade,
                                "is_locked": saved.is_locked,
                            }
                        )
        except (ValidationError, ForbiddenError, NotFoundError, ConflictError):
            raise
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        return {"exam_id": exam.id, "schedule_id": sched.id, "saved_count": len(saved_items), "marks": saved_items}

    def publish_exam_results(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_code: str,
        actor_role: str,
        exam_id: str,
        payload: dict[str, Any],
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        if actor_role.strip().upper() != "TEACHER_ADMIN":
            raise ForbiddenError("Only School Administrators may publish examination results.", error_code="INSUFFICIENT_PERMISSION")
        norm_exam = parse_uuid(exam_id, "exam_id")
        lock_marks = bool(payload.get("lock_marks", True))

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    exam = self._repo.get_exam(cur, norm_school, norm_exam, for_update=True)
                    if not exam:
                        raise NotFoundError("Examination not found.", error_code="EXAM_NOT_FOUND")
                    scheds = self._repo.list_schedules(cur, school_id=norm_school, exam_id=norm_exam)
                    if not scheds:
                        raise ConflictError("Cannot publish results before configuring examination schedules.", error_code="NO_EXAM_SCHEDULES")
                    self._repo.update_exam(
                        cur,
                        school_id=norm_school,
                        exam_id=norm_exam,
                        name=exam.name,
                        exam_type=exam.exam_type,
                        start_date=exam.start_date,
                        end_date=exam.end_date,
                        status="PUBLISHED",
                    )
                    if lock_marks:
                        self._repo.lock_marks_for_exam(cur, norm_school, norm_exam)
                    updated = self._repo.get_exam(cur, norm_school, norm_exam)
                    self._audit.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role="TEACHER_ADMIN",
                        action="EXAM_RESULTS_PUBLISHED",
                        category="EXAMS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="EXAM",
                        entity_id=norm_exam,
                        entity_code=exam.exam_code,
                        details={"previous_status": exam.status, "marks_locked": lock_marks},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except (ValidationError, ForbiddenError, NotFoundError, ConflictError):
            raise
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        return {"exam": _serialize_exam(updated), "marks_locked": lock_marks}

    # -----------------------------------------------------------------------
    # 5. Report Cards Document-Data JSON
    # -----------------------------------------------------------------------

    @staticmethod
    def _build_student_report_card(
        enr: StudentExamEnrollmentRow,
        schedules: list[ExamScheduleRow],
        marks_map: dict[tuple[str, str], ExamMarkRow],
        bands: list[GradingBandRow],
    ) -> dict[str, Any]:
        subject_rows: list[dict[str, Any]] = []
        tot_max = ZERO
        tot_obt = ZERO
        any_fail = False
        any_absent = False
        any_missing = False

        for s in schedules:
            tot_max += s.max_marks
            m = marks_map.get((s.id, enr.student_id))
            if m is None:
                any_missing = True
                subject_rows.append(
                    {
                        "schedule_id": s.id,
                        "subject_id": s.subject_id,
                        "subject_code": s.subject_code,
                        "subject_name": s.subject_name,
                        "max_marks": f"{s.max_marks:.2f}",
                        "pass_marks": f"{s.pass_marks:.2f}",
                        "marks_obtained": None,
                        "is_absent": False,
                        "percentage": None,
                        "grade": None,
                        "subject_status": "NOT_ENTERED",
                    }
                )
            elif m.is_absent:
                any_absent = True
                any_fail = True
                subject_rows.append(
                    {
                        "schedule_id": s.id,
                        "subject_id": s.subject_id,
                        "subject_code": s.subject_code,
                        "subject_name": s.subject_name,
                        "max_marks": f"{s.max_marks:.2f}",
                        "pass_marks": f"{s.pass_marks:.2f}",
                        "marks_obtained": None,
                        "is_absent": True,
                        "percentage": "0.00",
                        "grade": "AB",
                        "subject_status": "ABSENT",
                        "remarks": m.remarks,
                    }
                )
            else:
                obt = m.marks_obtained if m.marks_obtained is not None else ZERO
                tot_obt += obt
                sub_pass = obt >= s.pass_marks
                if not sub_pass:
                    any_fail = True
                sub_pct_str = _pct_str(obt, s.max_marks)
                sub_grade = m.grade or _resolve_grade(Decimal(sub_pct_str), bands)[0]
                subject_rows.append(
                    {
                        "schedule_id": s.id,
                        "subject_id": s.subject_id,
                        "subject_code": s.subject_code,
                        "subject_name": s.subject_name,
                        "max_marks": f"{s.max_marks:.2f}",
                        "pass_marks": f"{s.pass_marks:.2f}",
                        "marks_obtained": f"{obt:.2f}",
                        "is_absent": False,
                        "percentage": sub_pct_str,
                        "grade": sub_grade,
                        "subject_status": "PASS" if sub_pass else "FAIL",
                        "remarks": m.remarks,
                    }
                )

        pct_str = _pct_str(tot_obt, tot_max)
        grade, gp, g_rem, g_src = _resolve_grade(Decimal(pct_str), bands)
        if not schedules or any_missing:
            result_status = "FAIL" if any_fail else "INCOMPLETE"
        elif any_fail or any_absent:
            result_status = "FAIL"
        else:
            result_status = "PASS"

        return {
            "student": {
                "student_id": enr.student_id,
                "student_code": enr.student_code,
                "admission_no": enr.admission_no,
                "student_name": enr.student_name,
                "photo_file_id": enr.photo_file_id,
                "photo_download_url": f"/api/erp/files/{enr.photo_file_id}/download" if enr.photo_file_id else None,
                "academic_year_id": enr.academic_year_id,
                "academic_year_code": enr.academic_year_code,
                "academic_year_name": enr.academic_year_name,
                "class_id": enr.class_id,
                "class_name": enr.class_name,
                "section_id": enr.section_id,
                "section_name": enr.section_name,
                "roll_no": enr.roll_no,
            },
            "subjects": subject_rows,
            "summary": {
                "subject_count": len(schedules),
                "total_max_marks": f"{tot_max:.2f}",
                "total_obtained_marks": f"{tot_obt:.2f}",
                "percentage": pct_str,
                "overall_grade": grade,
                "grade_point": gp,
                "grade_remarks": g_rem,
                "grading_source": g_src,
                "result_status": result_status,
            },
        }

    def get_student_report_card_document_data(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        exam_id: str,
        student_id: str,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = require_non_empty_str(actor_role, "actor_role", 30).upper()
        norm_exam = parse_uuid(exam_id, "exam_id")
        norm_stu = parse_uuid(student_id, "student_id")

        try:
            with self._db.connection() as conn:
                with conn.cursor() as cur:
                    exam = self._repo.get_exam(cur, norm_school, norm_exam)
                    if not exam:
                        raise NotFoundError("Examination not found.", error_code="EXAM_NOT_FOUND")
                    enr = self._repo.get_student_enrollment_for_year(cur, norm_school, norm_stu, exam.academic_year_id)
                    if not enr:
                        raise NotFoundError("Student enrollment not found for examination session.", error_code="ENROLLMENT_NOT_FOUND")
                    if norm_role == "TEACHER":
                        if not self._repo.is_teacher_assigned_for_class_or_section(
                            cur,
                            school_id=norm_school,
                            teacher_id=norm_actor,
                            academic_year_id=exam.academic_year_id,
                            class_id=enr.class_id,
                            section_id=enr.section_id,
                        ):
                            raise ForbiddenError("Teacher is not assigned to this student's class/section.", error_code="TEACHER_NOT_ASSIGNED")
                    scheds = self._repo.list_schedules(cur, school_id=norm_school, exam_id=norm_exam, class_id=enr.class_id)
                    marks_map = self._repo.list_marks_for_exam_students(cur, norm_school, [s.id for s in scheds], [enr.student_id])
                    bands = self._repo.list_grading_scales(cur, norm_school, scale_name="DEFAULT")
                    brand = _sanitize_branding_for_doc(self._branding.get_school_branding_in_cursor(cur, norm_school))
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        card = self._build_student_report_card(enr, scheds, marks_map, bands)
        is_pub = exam.status == "PUBLISHED"
        return {
            "document_metadata": {
                "document_type": "EXAM_REPORT_CARD",
                "render_mode": "DESKTOP_CLIENT",
                "publication_status": exam.status,
                "is_published": is_pub,
                "watermark_label": None if is_pub else f"DRAFT ({exam.status})",
            },
            "school": brand,
            "exam": _serialize_exam(exam),
            "report_card": card,
        }

    def get_class_report_cards_document_data(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        exam_id: str,
        class_id: str,
        section_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = require_non_empty_str(actor_role, "actor_role", 30).upper()
        norm_exam = parse_uuid(exam_id, "exam_id")
        norm_cls = parse_uuid(class_id, "class_id")
        norm_sec = parse_uuid(section_id, "section_id") if section_id else None
        safe_limit = parse_positive_int(limit, "limit", minimum=1, maximum=100)
        safe_offset = parse_positive_int(offset, "offset", minimum=0, maximum=100000)

        try:
            with self._db.connection() as conn:
                with conn.cursor() as cur:
                    exam = self._repo.get_exam(cur, norm_school, norm_exam)
                    if not exam:
                        raise NotFoundError("Examination not found.", error_code="EXAM_NOT_FOUND")
                    if norm_role == "TEACHER":
                        if not self._repo.is_teacher_assigned_for_class_or_section(
                            cur,
                            school_id=norm_school,
                            teacher_id=norm_actor,
                            academic_year_id=exam.academic_year_id,
                            class_id=norm_cls,
                            section_id=norm_sec,
                        ):
                            raise ForbiddenError("Teacher is not assigned to this class/section.", error_code="TEACHER_NOT_ASSIGNED")
                    scheds = self._repo.list_schedules(cur, school_id=norm_school, exam_id=norm_exam, class_id=norm_cls)
                    enrs = self._repo.list_enrollments_for_class_year(
                        cur, school_id=norm_school, academic_year_id=exam.academic_year_id, class_id=norm_cls, section_id=norm_sec, active_students_only=False
                    )
                    page_enrs = enrs[safe_offset : safe_offset + safe_limit]
                    marks_map = self._repo.list_marks_for_exam_students(cur, norm_school, [s.id for s in scheds], [e.student_id for e in page_enrs])
                    bands = self._repo.list_grading_scales(cur, norm_school, scale_name="DEFAULT")
                    brand = _sanitize_branding_for_doc(self._branding.get_school_branding_in_cursor(cur, norm_school))
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        cards = [self._build_student_report_card(e, scheds, marks_map, bands) for e in page_enrs]
        is_pub = exam.status == "PUBLISHED"
        return {
            "document_metadata": {
                "document_type": "EXAM_REPORT_CARD_BULK",
                "render_mode": "DESKTOP_CLIENT",
                "publication_status": exam.status,
                "is_published": is_pub,
                "watermark_label": None if is_pub else f"DRAFT ({exam.status})",
            },
            "school": brand,
            "exam": _serialize_exam(exam),
            "report_cards": cards,
            "pagination": {"limit": safe_limit, "offset": safe_offset, "total_count": len(enrs), "returned_count": len(cards), "has_more": (safe_offset + len(cards)) < len(enrs)},
        }
