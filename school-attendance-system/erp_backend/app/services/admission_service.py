"""Student Admission Application lifecycle and atomic conversion service (Steps 7A & 7I)."""

from __future__ import annotations

from datetime import date
from typing import Any

import psycopg2

from app.database.pool import DatabaseManager, sanitize_db_error
from app.repositories.academic_session_repository import AcademicSessionRepository
from app.repositories.admission_repository import AdmissionRepository, AdmissionRow
from app.repositories.audit_repository import AuditRepository
from app.repositories.class_repository import ClassRepository
from app.repositories.enrollment_repository import EnrollmentRepository
from app.repositories.guardian_repository import GuardianRepository
from app.repositories.section_repository import SectionRepository
from app.repositories.student_medical_repository import StudentMedicalRepository
from app.repositories.student_repository import StudentRepository, StudentRow
from app.services.academic_helpers import parse_iso_date, validate_allowed_fields
from app.services.id_generator import IDGenerator
from app.services.student_profile_helpers import (
    mask_identifier,
    normalize_admission_type,
    normalize_blood_group,
    parse_bool_flag,
    resolve_addresses_payload,
    serialize_address_dict,
)
from app.utils.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.utils.timezone import school_today_date
from app.utils.validators import parse_uuid, require_non_empty_str

VALID_APPLICATION_STATUSES = frozenset(
    {"INQUIRY", "APPLIED", "DOCUMENTS_VERIFIED", "APPROVED", "ENROLLED", "REJECTED", "WITHDRAWN"}
)
VALID_GENDERS = frozenset({"MALE", "FEMALE", "OTHER"})
VALID_RELATIONSHIPS = frozenset({"FATHER", "MOTHER", "GUARDIAN", "OTHER"})

ALLOWED_CREATE_FIELDS = frozenset(
    {
        "academic_year_id",
        "applied_class_id",
        "student_name",
        "date_of_birth",
        "gender",
        "blood_group",
        "nationality",
        "religion",
        "category",
        "identification_mark",
        "student_mobile",
        "student_email",
        "guardian_name",
        "guardian_phone",
        "guardian_email",
        "address",
        "city",
        "state",
        "pincode",
        "current_address",
        "permanent_address",
        "same_as_current_address",
        "previous_school",
        "previous_school_address",
        "previous_class",
        "previous_education_board",
        "tc_number",
        "tc_date",
        "pen_number",
        "apaar_id",
        "admission_type",
        "transport_required",
        "hostel_required",
        "admission_status",
        "remarks",
        "direct_admit",
        "admission_no",
        "admission_date",
        "section_id",
        "roll_no",
        "relationship",
        "guardian_id",
        "confirm_existing_guardian",
        "is_emergency_contact",
    }
)
ALLOWED_UPDATE_FIELDS = frozenset(
    {
        "academic_year_id",
        "applied_class_id",
        "student_name",
        "date_of_birth",
        "gender",
        "blood_group",
        "nationality",
        "religion",
        "category",
        "identification_mark",
        "student_mobile",
        "student_email",
        "guardian_name",
        "guardian_phone",
        "guardian_email",
        "address",
        "city",
        "state",
        "pincode",
        "current_address",
        "permanent_address",
        "same_as_current_address",
        "previous_school",
        "previous_school_address",
        "previous_class",
        "previous_education_board",
        "tc_number",
        "tc_date",
        "pen_number",
        "apaar_id",
        "admission_type",
        "transport_required",
        "hostel_required",
        "remarks",
    }
)
ALLOWED_CONVERT_FIELDS = frozenset(
    {
        "admission_no",
        "section_id",
        "roll_no",
        "admission_date",
        "mobile",
        "email",
        "city",
        "state",
        "pincode",
        "current_address",
        "permanent_address",
        "same_as_current_address",
        "blood_group",
        "nationality",
        "category",
        "religion",
        "identification_mark",
        "previous_school_address",
        "previous_class",
        "previous_education_board",
        "tc_number",
        "tc_date",
        "pen_number",
        "apaar_id",
        "admission_type",
        "transport_required",
        "hostel_required",
        "guardian_id",
        "confirm_existing_guardian",
        "relationship",
        "is_emergency_contact",
        "idempotency_key",
    }
)


def split_student_name(full_name: str) -> tuple[str, str | None, str | None, str]:
    clean = " ".join(full_name.strip().split())
    parts = clean.split(" ")
    if len(parts) == 1:
        return parts[0][:80], None, None, clean[:200]
    if len(parts) == 2:
        return parts[0][:80], None, parts[1][:80], clean[:200]
    return parts[0][:80], " ".join(parts[1:-1])[:80], parts[-1][:80], clean[:200]


def serialize_admission(row: AdmissionRow, *, list_view: bool = False) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": row.id,
        "school_id": row.school_id,
        "application_no": row.application_no,
        "academic_year_id": row.academic_year_id,
        "academic_year_code": row.academic_year_code,
        "applied_class_id": row.applied_class_id,
        "applied_class_code": row.applied_class_code,
        "applied_class_name": row.applied_class_name,
        "student_name": row.student_name,
        "date_of_birth": row.date_of_birth.isoformat() if row.date_of_birth else None,
        "gender": row.gender,
        "guardian_name": row.guardian_name,
        "guardian_phone": row.guardian_phone,
        "admission_type": row.admission_type,
        "transport_required": row.transport_required,
        "hostel_required": row.hostel_required,
        "admission_status": row.admission_status,
        "reviewed_by": row.reviewed_by,
        "reviewed_at": row.reviewed_at.isoformat() if row.reviewed_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }
    if list_view:
        # Exclude restricted gov IDs, medical, religion, category, full addresses from general lists
        return base

    base.update(
        {
            "blood_group": row.blood_group,
            "nationality": row.nationality,
            "religion": row.religion,
            "category": row.category,
            "identification_mark": row.identification_mark,
            "student_mobile": row.student_mobile,
            "student_email": row.student_email,
            "guardian_email": row.guardian_email,
            "address": row.address,
            "current_address": serialize_address_dict(row.current_address_dict()),
            "permanent_address": serialize_address_dict(row.permanent_address_dict()),
            "same_as_current_address": row.same_as_current_address,
            "previous_school": row.previous_school,
            "previous_school_address": row.previous_school_address,
            "previous_class": row.previous_class,
            "previous_education_board": row.previous_education_board,
            "tc_number": row.tc_number,
            "tc_date": row.tc_date.isoformat() if row.tc_date else None,
            "pen_number_masked": mask_identifier(row.pen_number),
            "apaar_id_masked": mask_identifier(row.apaar_id),
            "remarks": row.remarks,
        }
    )
    return base


def _normalize_admission_no(raw: Any) -> str:
    val = require_non_empty_str(raw, "admission_no", 40)
    return " ".join(val.split())


def _opt_field(payload: dict[str, Any], key: str, default: str | None, max_len: int) -> str | None:
    if key not in payload:
        return default
    val = payload[key]
    return require_non_empty_str(val, key, max_len) if val not in (None, "") else None


def _map_admission_db_error(exc: psycopg2.Error) -> Exception:
    msg = str(exc)
    if "uq_students_school_admission_no" in msg:
        return ConflictError("Admission number already exists in this school.", error_code="DUPLICATE_ADMISSION_NO")
    if "uq_students_school_application" in msg:
        return ConflictError("Admission application has already been converted.", error_code="APPLICATION_ALREADY_CONVERTED")
    if "uq_students_school_pen" in msg:
        return ConflictError("PEN number already assigned to another student in this school.", error_code="DUPLICATE_PEN_NUMBER")
    if "uq_students_school_apaar" in msg:
        return ConflictError("APAAR ID already assigned to another student in this school.", error_code="DUPLICATE_APAAR_ID")
    if "uq_enrollments_section_roll_no" in msg or "uq_enrollments_class_roll_no" in msg:
        return ConflictError("Roll number already assigned in this class/section.", error_code="DUPLICATE_ROLL_NO")
    return sanitize_db_error(exc)


class AdmissionService:
    """Manages student admission applications and concurrency-safe conversion into students."""

    def __init__(
        self,
        db: DatabaseManager,
        id_generator: IDGenerator,
        *,
        repo: AdmissionRepository | None = None,
        student_repo: StudentRepository | None = None,
        guardian_repo: GuardianRepository | None = None,
        enrollment_repo: EnrollmentRepository | None = None,
        medical_repo: StudentMedicalRepository | None = None,
        session_repo: AcademicSessionRepository | None = None,
        class_repo: ClassRepository | None = None,
        section_repo: SectionRepository | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._id_gen = id_generator
        self._repo = repo or AdmissionRepository()
        self._student_repo = student_repo or StudentRepository()
        self._guardian_repo = guardian_repo or GuardianRepository()
        self._enrollment_repo = enrollment_repo or EnrollmentRepository()
        self._medical_repo = medical_repo or StudentMedicalRepository()
        self._session_repo = session_repo or AcademicSessionRepository()
        self._class_repo = class_repo or ClassRepository()
        self._section_repo = section_repo or SectionRepository()
        self._audit_repo = audit_repo or AuditRepository()

    def _validate_target_year_and_class(self, cur, *, school_id: str, year_id: str, class_id: str) -> None:
        ay = self._session_repo.get_by_id(cur, school_id, year_id)
        if ay is None:
            raise NotFoundError("Academic session not found for this school.")
        if ay.status == "CLOSED":
            raise ConflictError("Cannot submit admissions for a closed academic session.", error_code="SESSION_CLOSED")
        cls = self._class_repo.get_by_id(cur, school_id, class_id)
        if cls is None:
            raise NotFoundError("Applied class not found for this school.")
        if not cls.is_active:
            raise ValidationError("Cannot apply for an inactive class.", error_code="INACTIVE_REFERENCE")

    def create_application(
        self,
        *,
        school_id: str,
        payload: dict[str, Any],
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        can_approve_direct: bool = False,
        can_manage_identifiers: bool = True,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_CREATE_FIELDS, "admission_application")

        if ("pen_number" in payload or "apaar_id" in payload) and not can_manage_identifiers:
            raise ForbiddenError(
                "Managing government identifiers requires students:identifiers:manage permission.",
                error_code="INSUFFICIENT_PERMISSION",
            )

        direct_admit = bool(payload.get("direct_admit", False))
        if direct_admit and not can_approve_direct:
            raise ForbiddenError("Direct admission requires admissions:approve permission.", error_code="INSUFFICIENT_PERMISSION")
        direct_adm_no: str | None = None
        if direct_admit:
            direct_adm_no = _normalize_admission_no(payload.get("admission_no"))
        if payload.get("admission_date"):
            parse_iso_date(payload["admission_date"], "admission_date")

        year_id = parse_uuid(payload.get("academic_year_id"), "academic_year_id")
        class_id = parse_uuid(payload.get("applied_class_id"), "applied_class_id")
        student_name = require_non_empty_str(payload.get("student_name"), "student_name", 150)
        guardian_name = require_non_empty_str(payload.get("guardian_name"), "guardian_name", 120)
        guardian_phone = require_non_empty_str(payload.get("guardian_phone"), "guardian_phone", 20)
        guardian_email = _opt_field(payload, "guardian_email", None, 255)
        dob = parse_iso_date(payload["date_of_birth"], "date_of_birth") if payload.get("date_of_birth") else None
        gender = str(payload["gender"]).strip().upper() if payload.get("gender") else None
        if gender is not None and gender not in VALID_GENDERS:
            raise ValidationError("gender must be MALE, FEMALE, or OTHER.")
        blood_group = normalize_blood_group(payload.get("blood_group"))
        admission_type = normalize_admission_type(payload.get("admission_type"), default="NEW")
        transport_req = parse_bool_flag(payload.get("transport_required"), "transport_required", default=False)
        hostel_req = parse_bool_flag(payload.get("hostel_required"), "hostel_required", default=False)
        tc_date = parse_iso_date(payload["tc_date"], "tc_date") if payload.get("tc_date") else None
        cur_addr, perm_addr, same_flag, flat_addr = resolve_addresses_payload(payload)
        remarks = str(payload["remarks"]).strip()[:500] if payload.get("remarks") else None

        init_status = str(payload.get("admission_status") or ("APPROVED" if direct_admit else "APPLIED")).strip().upper()
        if init_status not in ("INQUIRY", "APPLIED", "APPROVED"):
            raise ValidationError("Initial admission_status must be INQUIRY or APPLIED.")

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    self._validate_target_year_and_class(cur, school_id=norm_school, year_id=year_id, class_id=class_id)
                    gen_id = self._id_gen.next_id(cur, norm_school, "APPLICATION", require_active_school=True)
                    created = self._repo.create(
                        cur,
                        school_id=norm_school,
                        application_no=gen_id.business_id,
                        academic_year_id=year_id,
                        applied_class_id=class_id,
                        student_name=student_name,
                        date_of_birth=dob,
                        gender=gender,
                        blood_group=blood_group,
                        nationality=_opt_field(payload, "nationality", None, 80),
                        religion=_opt_field(payload, "religion", None, 40),
                        category=_opt_field(payload, "category", None, 30),
                        identification_mark=_opt_field(payload, "identification_mark", None, 200),
                        student_mobile=_opt_field(payload, "student_mobile", None, 20),
                        student_email=_opt_field(payload, "student_email", None, 255),
                        guardian_name=guardian_name,
                        guardian_phone=guardian_phone,
                        guardian_email=guardian_email,
                        address=flat_addr,
                        current_address=cur_addr,
                        permanent_address=perm_addr,
                        same_as_current_address=same_flag,
                        previous_school=_opt_field(payload, "previous_school", None, 200),
                        previous_school_address=_opt_field(payload, "previous_school_address", None, 300),
                        previous_class=_opt_field(payload, "previous_class", None, 60),
                        previous_education_board=_opt_field(payload, "previous_education_board", None, 100),
                        tc_number=_opt_field(payload, "tc_number", None, 60),
                        tc_date=tc_date,
                        pen_number=_opt_field(payload, "pen_number", None, 30),
                        apaar_id=_opt_field(payload, "apaar_id", None, 30),
                        admission_type=admission_type,
                        transport_required=transport_req,
                        hostel_required=hostel_req,
                        admission_status=init_status,
                        remarks=remarks,
                    )
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action="ADMISSION_APPLICATION_CREATED",
                        category="ADMISSIONS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="ADMISSION",
                        entity_id=created.id,
                        entity_code=created.application_no,
                        details={"admission_status": created.admission_status, "admission_type": created.admission_type},
                        ip_address=ip_address,
                        request_id=request_id,
                    )

                    if direct_admit:
                        adm_no = direct_adm_no or _normalize_admission_no(payload.get("admission_no"))
                        created = self._repo.set_status(
                            cur,
                            school_id=norm_school,
                            app_id=created.id,
                            admission_status="APPROVED",
                            reviewed_by=norm_actor,
                            remarks=remarks or "Direct admission approved",
                        )
                        conv = self._convert_locked(
                            cur,
                            app_row=created,
                            school_id=norm_school,
                            actor_id=norm_actor,
                            actor_code=actor_code,
                            actor_role=actor_role,
                            payload={
                                "admission_no": adm_no,
                                "admission_date": payload.get("admission_date"),
                                "section_id": payload.get("section_id"),
                                "roll_no": payload.get("roll_no"),
                                "relationship": payload.get("relationship", "GUARDIAN"),
                                "guardian_id": payload.get("guardian_id"),
                                "confirm_existing_guardian": payload.get("confirm_existing_guardian", False),
                                "is_emergency_contact": payload.get("is_emergency_contact", False),
                            },
                            ip_address=ip_address,
                            request_id=request_id,
                        )
                        return conv
        except psycopg2.Error as exc:
            raise _map_admission_db_error(exc) from exc
        return {"application": serialize_admission(created)}

    def list_applications(
        self,
        school_id: str,
        *,
        status: str | None = None,
        academic_year_id: str | None = None,
        applied_class_id: str | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        norm_school = parse_uuid(school_id, "school_id")
        clean_status = status.strip().upper() if status else None
        if clean_status and clean_status not in VALID_APPLICATION_STATUSES:
            raise ValidationError("Invalid admission_status filter.")
        norm_ay = parse_uuid(academic_year_id, "academic_year_id") if academic_year_id else None
        norm_cls = parse_uuid(applied_class_id, "applied_class_id") if applied_class_id else None
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                rows = self._repo.list_by_school(
                    cur,
                    norm_school,
                    status=clean_status,
                    academic_year_id=norm_ay,
                    applied_class_id=norm_cls,
                    search=search.strip() if search else None,
                    limit=limit,
                    offset=offset,
                )
        return [serialize_admission(r, list_view=True) for r in rows]

    def get_application(self, *, school_id: str, application_id: str) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_aid = parse_uuid(application_id, "application_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                row = self._repo.get_by_id(cur, norm_school, norm_aid)
                if row is None:
                    raise NotFoundError("Admission application not found for this school.")
                linked_student = self._student_repo.get_by_application_id(cur, norm_school, norm_aid)
        out = serialize_admission(row, list_view=False)
        out["converted_student_id"] = linked_student.id if linked_student else None
        out["converted_student_code"] = linked_student.student_code if linked_student else None
        out["converted_admission_no"] = linked_student.admission_no if linked_student else None
        out["converted_student_photo_file_id"] = linked_student.photo_file_id if linked_student else None
        return out

    def get_application_identifiers(
        self,
        *,
        school_id: str,
        application_id: str,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_aid = parse_uuid(application_id, "application_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                row = self._repo.get_by_id(cur, norm_school, norm_aid)
                if row is None:
                    raise NotFoundError("Admission application not found for this school.")
                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=norm_school,
                    actor_user_id=norm_actor,
                    actor_user_code=actor_code,
                    actor_role=actor_role,
                    action="ADMISSION_IDENTIFIERS_ACCESSED",
                    category="ADMISSIONS",
                    result="SUCCESS",
                    severity="INFO",
                    entity_type="ADMISSION",
                    entity_id=row.id,
                    entity_code=row.application_no,
                    details={"has_pen": bool(row.pen_number), "has_apaar": bool(row.apaar_id)},
                    ip_address=ip_address,
                    request_id=request_id,
                )
        return {
            "application_id": row.id,
            "application_no": row.application_no,
            "pen_number": row.pen_number,
            "apaar_id": row.apaar_id,
            "pen_number_masked": mask_identifier(row.pen_number),
            "apaar_id_masked": mask_identifier(row.apaar_id),
        }

    def update_application(
        self,
        *,
        school_id: str,
        application_id: str,
        payload: dict[str, Any],
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        can_manage_identifiers: bool = True,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_aid = parse_uuid(application_id, "application_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_UPDATE_FIELDS, "admission_application")

        if ("pen_number" in payload or "apaar_id" in payload) and not can_manage_identifiers:
            raise ForbiddenError(
                "Managing government identifiers requires students:identifiers:manage permission.",
                error_code="INSUFFICIENT_PERMISSION",
            )

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    existing = self._repo.get_by_id(cur, norm_school, norm_aid, for_update=True)
                    if existing is None:
                        raise NotFoundError("Admission application not found for this school.")
                    if existing.admission_status in ("ENROLLED", "REJECTED", "WITHDRAWN"):
                        raise ConflictError(
                            f"Cannot modify application in status '{existing.admission_status}'.",
                            error_code="APPLICATION_FINALIZED",
                        )

                    new_ay = parse_uuid(payload["academic_year_id"], "academic_year_id") if "academic_year_id" in payload else existing.academic_year_id
                    new_cls = parse_uuid(payload["applied_class_id"], "applied_class_id") if "applied_class_id" in payload else existing.applied_class_id
                    if new_ay != existing.academic_year_id or new_cls != existing.applied_class_id:
                        self._validate_target_year_and_class(cur, school_id=norm_school, year_id=new_ay, class_id=new_cls)

                    new_gender = existing.gender
                    if "gender" in payload:
                        raw_g = payload["gender"]
                        if raw_g is None:
                            new_gender = None
                        else:
                            new_gender = str(raw_g).strip().upper()
                            if new_gender not in VALID_GENDERS:
                                raise ValidationError("gender must be MALE, FEMALE, or OTHER.")

                    new_bg = normalize_blood_group(payload["blood_group"]) if "blood_group" in payload else existing.blood_group
                    new_adm_type = (
                        normalize_admission_type(payload["admission_type"]) if "admission_type" in payload else existing.admission_type
                    )
                    new_transport = (
                        parse_bool_flag(payload["transport_required"], "transport_required")
                        if "transport_required" in payload
                        else existing.transport_required
                    )
                    new_hostel = (
                        parse_bool_flag(payload["hostel_required"], "hostel_required")
                        if "hostel_required" in payload
                        else existing.hostel_required
                    )
                    new_tc_date = (
                        (parse_iso_date(payload["tc_date"], "tc_date") if payload["tc_date"] else None)
                        if "tc_date" in payload
                        else existing.tc_date
                    )

                    cur_addr, perm_addr, same_flag, flat_addr = resolve_addresses_payload(
                        payload,
                        existing_current=existing.current_address_dict(),
                        existing_permanent=existing.permanent_address_dict(),
                        existing_flat_address=existing.address,
                        existing_same_flag=existing.same_as_current_address,
                    )

                    updated = self._repo.update_fields(
                        cur,
                        school_id=norm_school,
                        app_id=norm_aid,
                        academic_year_id=new_ay,
                        applied_class_id=new_cls,
                        student_name=require_non_empty_str(payload["student_name"], "student_name", 150) if "student_name" in payload else existing.student_name,
                        date_of_birth=(parse_iso_date(payload["date_of_birth"], "date_of_birth") if payload["date_of_birth"] else None) if "date_of_birth" in payload else existing.date_of_birth,
                        gender=new_gender,
                        blood_group=new_bg,
                        nationality=_opt_field(payload, "nationality", existing.nationality, 80),
                        religion=_opt_field(payload, "religion", existing.religion, 40),
                        category=_opt_field(payload, "category", existing.category, 30),
                        identification_mark=_opt_field(payload, "identification_mark", existing.identification_mark, 200),
                        student_mobile=_opt_field(payload, "student_mobile", existing.student_mobile, 20),
                        student_email=_opt_field(payload, "student_email", existing.student_email, 255),
                        guardian_name=require_non_empty_str(payload["guardian_name"], "guardian_name", 120) if "guardian_name" in payload else existing.guardian_name,
                        guardian_phone=require_non_empty_str(payload["guardian_phone"], "guardian_phone", 20) if "guardian_phone" in payload else existing.guardian_phone,
                        guardian_email=_opt_field(payload, "guardian_email", existing.guardian_email, 255),
                        address=flat_addr,
                        current_address=cur_addr,
                        permanent_address=perm_addr,
                        same_as_current_address=same_flag,
                        previous_school=_opt_field(payload, "previous_school", existing.previous_school, 200),
                        previous_school_address=_opt_field(payload, "previous_school_address", existing.previous_school_address, 300),
                        previous_class=_opt_field(payload, "previous_class", existing.previous_class, 60),
                        previous_education_board=_opt_field(payload, "previous_education_board", existing.previous_education_board, 100),
                        tc_number=_opt_field(payload, "tc_number", existing.tc_number, 60),
                        tc_date=new_tc_date,
                        pen_number=_opt_field(payload, "pen_number", existing.pen_number, 30),
                        apaar_id=_opt_field(payload, "apaar_id", existing.apaar_id, 30),
                        admission_type=new_adm_type,
                        transport_required=new_transport,
                        hostel_required=new_hostel,
                        remarks=(str(payload["remarks"]).strip()[:500] if payload["remarks"] else None) if "remarks" in payload else existing.remarks,
                    )
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action="ADMISSION_APPLICATION_UPDATED",
                        category="ADMISSIONS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="ADMISSION",
                        entity_id=updated.id,
                        entity_code=updated.application_no,
                        details={"updated_fields": sorted(payload.keys())},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise _map_admission_db_error(exc) from exc
        return serialize_admission(updated)

    def transition_status(
        self,
        *,
        school_id: str,
        application_id: str,
        target_status: str,
        reason: str | None,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_aid = parse_uuid(application_id, "application_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        clean_target = target_status.strip().upper()

        allowed_from = {
            "APPLIED": frozenset({"INQUIRY"}),
            "DOCUMENTS_VERIFIED": frozenset({"APPLIED"}),
            "APPROVED": frozenset({"INQUIRY", "APPLIED", "DOCUMENTS_VERIFIED"}),
            "REJECTED": frozenset({"INQUIRY", "APPLIED", "DOCUMENTS_VERIFIED", "APPROVED"}),
            "WITHDRAWN": frozenset({"INQUIRY", "APPLIED", "DOCUMENTS_VERIFIED", "APPROVED"}),
        }.get(clean_target)
        if allowed_from is None:
            raise ValidationError(f"Unsupported transition target '{clean_target}'.")
        if clean_target == "REJECTED":
            reason = require_non_empty_str(reason, "reason", 500)

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                existing = self._repo.get_by_id(cur, norm_school, norm_aid, for_update=True)
                if existing is None:
                    raise NotFoundError("Admission application not found for this school.")
                if existing.admission_status not in allowed_from:
                    raise ConflictError(
                        f"Cannot transition admission from '{existing.admission_status}' to '{clean_target}'.",
                        error_code="INVALID_ADMISSION_TRANSITION",
                    )
                updated = self._repo.set_status(
                    cur,
                    school_id=norm_school,
                    app_id=norm_aid,
                    admission_status=clean_target,
                    reviewed_by=norm_actor,
                    remarks=reason,
                )
                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=norm_school,
                    actor_user_id=norm_actor,
                    actor_user_code=actor_code,
                    actor_role=actor_role,
                    action=f"ADMISSION_{clean_target}",
                    category="ADMISSIONS",
                    result="SUCCESS",
                    severity="INFO",
                    entity_type="ADMISSION",
                    entity_id=updated.id,
                    entity_code=updated.application_no,
                    details={
                        "before_status": existing.admission_status,
                        "after_status": updated.admission_status,
                        "reason": reason,
                    },
                    ip_address=ip_address,
                    request_id=request_id,
                )
        return serialize_admission(updated)

    def _convert_locked(
        self,
        cur,
        *,
        app_row: AdmissionRow,
        school_id: str,
        actor_id: str,
        actor_code: str | None,
        actor_role: str,
        payload: dict[str, Any],
        ip_address: str | None,
        request_id: str | None,
    ) -> dict[str, Any]:
        existing_student: StudentRow | None = self._student_repo.get_by_application_id(cur, school_id, app_row.id)
        req_idem = require_non_empty_str(payload["idempotency_key"], "idempotency_key", 80) if payload.get("idempotency_key") else None
        if existing_student is not None or app_row.admission_status == "ENROLLED":
            if req_idem and existing_student is not None:
                cur.execute(
                    """
                    SELECT 1 FROM erp_audit_logs
                    WHERE school_id = %s AND action = 'ADMISSION_CONVERTED'
                      AND entity_type = 'ADMISSION' AND entity_id = %s
                      AND details->>'idempotency_key' = %s;
                    """,
                    (school_id, app_row.id, req_idem),
                )
                if cur.fetchone():
                    enr = self._enrollment_repo.get_for_student_year(
                        cur, school_id=school_id, student_id=existing_student.id, academic_year_id=app_row.academic_year_id
                    )
                    return {
                        "already_converted": True,
                        "application": serialize_admission(app_row),
                        "student_id": existing_student.id,
                        "student_code": existing_student.student_code,
                        "admission_no": existing_student.admission_no,
                        "enrollment_id": enr.id if enr else None,
                    }
            raise ConflictError(
                "Admission application has already been converted into a student record.",
                error_code="APPLICATION_ALREADY_CONVERTED",
            )

        if app_row.admission_status != "APPROVED":
            raise ConflictError(
                f"Only APPROVED admission applications can be converted (current: '{app_row.admission_status}').",
                error_code="APPLICATION_NOT_APPROVED",
            )

        admission_no = _normalize_admission_no(payload.get("admission_no"))
        first_name, middle_name, last_name, full_name = split_student_name(app_row.student_name)
        adm_date = parse_iso_date(payload["admission_date"], "admission_date") if payload.get("admission_date") else school_today_date()
        rel = str(payload.get("relationship") or "GUARDIAN").strip().upper()
        if rel not in VALID_RELATIONSHIPS:
            raise ValidationError("relationship must be FATHER, MOTHER, GUARDIAN, or OTHER.")
        is_emergency = parse_bool_flag(payload.get("is_emergency_contact"), "is_emergency_contact", default=False)

        cur.execute("SELECT is_test FROM school_registry WHERE id = %s;", (school_id,))
        sch_row = cur.fetchone()
        is_test_school = bool(sch_row and sch_row[0])

        self._validate_target_year_and_class(
            cur, school_id=school_id, year_id=app_row.academic_year_id, class_id=app_row.applied_class_id
        )

        # Merge application values with optional conversion overrides cleanly
        blood_group = normalize_blood_group(payload["blood_group"]) if "blood_group" in payload else app_row.blood_group
        adm_type = normalize_admission_type(payload["admission_type"]) if "admission_type" in payload else app_row.admission_type
        transport_req = (
            parse_bool_flag(payload["transport_required"], "transport_required")
            if "transport_required" in payload
            else app_row.transport_required
        )
        hostel_req = (
            parse_bool_flag(payload["hostel_required"], "hostel_required")
            if "hostel_required" in payload
            else app_row.hostel_required
        )
        tc_date = (
            (parse_iso_date(payload["tc_date"], "tc_date") if payload["tc_date"] else None)
            if "tc_date" in payload
            else app_row.tc_date
        )
        cur_addr, perm_addr, same_flag, flat_addr = resolve_addresses_payload(
            payload,
            existing_current=app_row.current_address_dict(),
            existing_permanent=app_row.permanent_address_dict(),
            existing_flat_address=app_row.address,
            existing_same_flag=app_row.same_as_current_address,
        )

        gen_student = self._id_gen.next_id(cur, school_id, "STUDENT", require_active_school=True)
        student = self._student_repo.create(
            cur,
            school_id=school_id,
            student_code=gen_student.business_id,
            admission_no=admission_no,
            admission_application_id=app_row.id,
            first_name=first_name,
            middle_name=middle_name,
            last_name=last_name,
            full_name=full_name,
            date_of_birth=app_row.date_of_birth,
            gender=app_row.gender,
            blood_group=blood_group,
            nationality=_opt_field(payload, "nationality", app_row.nationality, 80),
            category=_opt_field(payload, "category", app_row.category, 30),
            religion=_opt_field(payload, "religion", app_row.religion, 40),
            identification_mark=_opt_field(payload, "identification_mark", app_row.identification_mark, 200),
            mobile=_opt_field(payload, "mobile", app_row.student_mobile, 20),
            email=_opt_field(payload, "email", app_row.student_email, 255),
            previous_school=app_row.previous_school,
            previous_school_address=_opt_field(payload, "previous_school_address", app_row.previous_school_address, 300),
            previous_class=_opt_field(payload, "previous_class", app_row.previous_class, 60),
            previous_education_board=_opt_field(payload, "previous_education_board", app_row.previous_education_board, 100),
            tc_number=_opt_field(payload, "tc_number", app_row.tc_number, 60),
            tc_date=tc_date,
            pen_number=_opt_field(payload, "pen_number", app_row.pen_number, 30),
            apaar_id=_opt_field(payload, "apaar_id", app_row.apaar_id, 30),
            admission_type=adm_type,
            transport_required=transport_req,
            hostel_required=hostel_req,
            address=flat_addr,
            current_address=cur_addr,
            permanent_address=perm_addr,
            same_as_current_address=same_flag,
            admission_date=adm_date,
            status="ACTIVE",
            is_test=is_test_school,
        )

        # Carry over any restricted medical profile attached during application stage
        self._medical_repo.attach_admission_medical_to_student(
            cur, school_id=school_id, application_id=app_row.id, student_id=student.id
        )
        if hasattr(self._student_repo, "attach_admission_photo_from_files"):
            self._student_repo.attach_admission_photo_from_files(
                cur, school_id=school_id, application_id=app_row.id, student_id=student.id
            )

        raw_gid = payload.get("guardian_id")
        if raw_gid:
            gid = parse_uuid(raw_gid, "guardian_id")
            g_row = self._guardian_repo.get_by_id(cur, school_id, gid)
            if g_row is None or not g_row.is_active:
                raise NotFoundError("Target guardian not found or inactive for this school.")
            linked_cnt = self._guardian_repo.count_active_linked_students(cur, school_id=school_id, guardian_id=gid)
            if linked_cnt > 0 and not bool(payload.get("confirm_existing_guardian", False)):
                raise ConflictError(
                    "Guardian is already linked to another student; set confirm_existing_guardian=true to confirm sibling link.",
                    error_code="EXISTING_GUARDIAN_CONFIRMATION_REQUIRED",
                )
        else:
            g_row = self._guardian_repo.create(
                cur,
                school_id=school_id,
                full_name=app_row.guardian_name,
                mobile=app_row.guardian_phone,
                email=app_row.guardian_email,
                address=flat_addr,
            )

        g_link = self._guardian_repo.link_student(
            cur,
            school_id=school_id,
            student_id=student.id,
            guardian_id=g_row.id,
            relationship=rel,
            is_primary_contact=True,
            is_emergency_contact=is_emergency,
            is_fee_payer=True,
            can_pickup=True,
        )

        section_id = parse_uuid(payload["section_id"], "section_id") if payload.get("section_id") else None
        roll_no = require_non_empty_str(payload["roll_no"], "roll_no", 20) if payload.get("roll_no") else None
        if section_id is not None:
            sec = self._section_repo.get_by_id(cur, school_id, section_id)
            if sec is None or sec.class_id != app_row.applied_class_id or not sec.is_active:
                raise ValidationError("Target section is invalid, inactive, or does not belong to applied class.")
            self._enrollment_repo.lock_section_allocation(
                cur, school_id=school_id, academic_year_id=app_row.academic_year_id,
                class_id=app_row.applied_class_id, section_id=section_id,
            )
            if sec.capacity is not None:
                cnt = self._enrollment_repo.count_active_in_section(
                    cur, school_id=school_id, academic_year_id=app_row.academic_year_id, section_id=section_id
                )
                if cnt >= sec.capacity:
                    raise ConflictError(
                        f"Section '{sec.name}' has reached maximum capacity ({sec.capacity}).",
                        error_code="SECTION_CAPACITY_EXCEEDED",
                    )
        else:
            self._enrollment_repo.lock_section_allocation(
                cur, school_id=school_id, academic_year_id=app_row.academic_year_id,
                class_id=app_row.applied_class_id, section_id=None,
            )

        enr = self._enrollment_repo.create(
            cur,
            school_id=school_id,
            student_id=student.id,
            academic_year_id=app_row.academic_year_id,
            class_id=app_row.applied_class_id,
            section_id=section_id,
            roll_no=roll_no,
            enrollment_status="ACTIVE",
            enrolled_date=adm_date,
        )

        enrolled_app = self._repo.set_status(
            cur, school_id=school_id, app_id=app_row.id, admission_status="ENROLLED", reviewed_by=actor_id, remarks=None
        )

        self._audit_repo.insert_erp_audit(
            cur,
            school_id=school_id,
            actor_user_id=actor_id,
            actor_user_code=actor_code,
            actor_role=actor_role,
            action="ADMISSION_CONVERTED",
            category="ADMISSIONS",
            result="SUCCESS",
            severity="INFO",
            entity_type="ADMISSION",
            entity_id=app_row.id,
            entity_code=app_row.application_no,
            details={
                "student_id": student.id,
                "student_code": student.student_code,
                "admission_no": student.admission_no,
                "enrollment_id": enr.id,
                "guardian_link_id": g_link.id,
                "idempotency_key": req_idem,
            },
            ip_address=ip_address,
            request_id=request_id,
        )
        self._audit_repo.insert_erp_audit(
            cur,
            school_id=school_id,
            actor_user_id=actor_id,
            actor_user_code=actor_code,
            actor_role=actor_role,
            action="STUDENT_CREATED",
            category="STUDENTS",
            result="SUCCESS",
            severity="INFO",
            entity_type="STUDENT",
            entity_id=student.id,
            entity_code=student.student_code,
            details={"admission_application_id": app_row.id, "admission_no": student.admission_no, "enrollment_id": enr.id},
            ip_address=ip_address,
            request_id=request_id,
        )
        return {
            "already_converted": False,
            "application": serialize_admission(enrolled_app),
            "student_id": student.id,
            "student_code": student.student_code,
            "admission_no": student.admission_no,
            "guardian_id": g_row.id,
            "enrollment_id": enr.id,
        }

    def convert_application(
        self,
        *,
        school_id: str,
        application_id: str,
        payload: dict[str, Any],
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        can_manage_identifiers: bool = True,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_aid = parse_uuid(application_id, "application_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_CONVERT_FIELDS, "admission_conversion")

        if ("pen_number" in payload or "apaar_id" in payload) and not can_manage_identifiers:
            raise ForbiddenError(
                "Managing government identifiers requires students:identifiers:manage permission.",
                error_code="INSUFFICIENT_PERMISSION",
            )

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    app_row = self._repo.get_by_id(cur, norm_school, norm_aid, for_update=True)
                    if app_row is None:
                        raise NotFoundError("Admission application not found for this school.")
                    return self._convert_locked(
                        cur,
                        app_row=app_row,
                        school_id=norm_school,
                        actor_id=norm_actor,
                        actor_code=actor_code,
                        actor_role=actor_role,
                        payload=payload,
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise _map_admission_db_error(exc) from exc
