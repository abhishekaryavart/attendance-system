"""School-scoped student master profile, restricted identifiers & lifecycle service (Steps 7B, 7H & 7I)."""

from __future__ import annotations

from datetime import date
from typing import Any

import psycopg2

from app.database.pool import DatabaseManager, sanitize_db_error
from app.repositories.audit_repository import AuditRepository
from app.repositories.enrollment_repository import EnrollmentRepository, EnrollmentRow
from app.repositories.file_repository import FileRepository
from app.repositories.guardian_repository import GuardianRepository
from app.repositories.student_repository import StudentRepository, StudentRow
from app.services.academic_helpers import parse_iso_date, validate_allowed_fields
from app.services.file_storage_service import serialize_file_metadata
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

VALID_STUDENT_STATUSES = frozenset({"ACTIVE", "INACTIVE", "TC_ISSUED", "PASSED_OUT", "DROPPED"})
VALID_GENDERS = frozenset({"MALE", "FEMALE", "OTHER"})
ALLOWED_SORT_FIELDS = frozenset({"created_at", "full_name", "student_code", "admission_date"})
ALLOWED_PROFILE_UPDATE_FIELDS = frozenset(
    {
        "admission_no",  # only when existing admission_no is NULL (authorized reconciliation)
        "first_name",
        "middle_name",
        "last_name",
        "full_name",
        "date_of_birth",
        "gender",
        "blood_group",
        "nationality",
        "category",
        "religion",
        "identification_mark",
        "mobile",
        "email",
        "previous_school",
        "previous_school_address",
        "previous_class",
        "previous_education_board",
        "tc_number",
        "tc_date",
        "admission_type",
        "transport_required",
        "hostel_required",
        "address",
        "city",
        "state",
        "pincode",
        "current_address",
        "permanent_address",
        "same_as_current_address",
    }
)
ALLOWED_IDENTIFIER_FIELDS = frozenset({"pen_number", "apaar_id"})


def serialize_student(row: StudentRow, *, minimal: bool = False, list_view: bool = False) -> dict[str, Any]:
    if minimal:
        return {
            "id": row.id,
            "school_id": row.school_id,
            "student_code": row.student_code,
            "admission_no": row.admission_no,
            "full_name": row.full_name,
            "status": row.status,
            "admission_date": row.admission_date.isoformat() if row.admission_date else None,
        }
    if list_view:
        # Exclude medical info, unmasked/sensitive government IDs & optional demographic data from general lists
        return {
            "id": row.id,
            "school_id": row.school_id,
            "student_code": row.student_code,
            "admission_no": row.admission_no,
            "full_name": row.full_name,
            "date_of_birth": row.date_of_birth.isoformat() if row.date_of_birth else None,
            "gender": row.gender,
            "mobile": row.mobile,
            "email": row.email,
            "admission_date": row.admission_date.isoformat() if row.admission_date else None,
            "admission_type": row.admission_type,
            "transport_required": row.transport_required,
            "hostel_required": row.hostel_required,
            "photo_file_id": row.photo_file_id,
            "status": row.status,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
    return {
        "id": row.id,
        "school_id": row.school_id,
        "student_code": row.student_code,
        "admission_no": row.admission_no,
        "admission_application_id": row.admission_application_id,
        "first_name": row.first_name,
        "middle_name": row.middle_name,
        "last_name": row.last_name,
        "full_name": row.full_name,
        "date_of_birth": row.date_of_birth.isoformat() if row.date_of_birth else None,
        "gender": row.gender,
        "blood_group": row.blood_group,
        "nationality": row.nationality,
        "category": row.category,
        "religion": row.religion,
        "identification_mark": row.identification_mark,
        "mobile": row.mobile,
        "email": row.email,
        "previous_school": row.previous_school,
        "previous_school_address": row.previous_school_address,
        "previous_class": row.previous_class,
        "previous_education_board": row.previous_education_board,
        "tc_number": row.tc_number,
        "tc_date": row.tc_date.isoformat() if row.tc_date else None,
        "pen_number_masked": mask_identifier(row.pen_number),
        "apaar_id_masked": mask_identifier(row.apaar_id),
        "admission_type": row.admission_type,
        "transport_required": row.transport_required,
        "hostel_required": row.hostel_required,
        # Backward-compatible flat address fields + authoritative dual structured addresses
        "address": row.address,
        "city": row.city,
        "state": row.state,
        "pincode": row.pincode,
        "current_address": serialize_address_dict(row.current_address_dict()),
        "permanent_address": serialize_address_dict(row.permanent_address_dict()),
        "same_as_current_address": row.same_as_current_address,
        "admission_date": row.admission_date.isoformat() if row.admission_date else None,
        "photo_file_id": row.photo_file_id,
        "status": row.status,
        "lifecycle_effective_date": row.lifecycle_effective_date.isoformat() if row.lifecycle_effective_date else None,
        "lifecycle_reason": row.lifecycle_reason,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _serialize_enr_brief(e: EnrollmentRow | None) -> dict[str, Any] | None:
    if e is None:
        return None
    return {
        "id": e.id,
        "academic_year_id": e.academic_year_id,
        "academic_year_code": e.academic_year_code,
        "class_id": e.class_id,
        "class_code": e.class_code,
        "class_name": e.class_name,
        "section_id": e.section_id,
        "section_name": e.section_name,
        "roll_no": e.roll_no,
        "enrollment_status": e.enrollment_status,
    }


def _opt_str(payload: dict[str, Any], key: str, existing: str | None, max_len: int) -> str | None:
    if key not in payload:
        return existing
    val = payload[key]
    return require_non_empty_str(val, key, max_len) if val not in (None, "") else None


class StudentService:
    """Manages school-scoped student profiles, restricted identifiers, documents & lifecycle."""

    def __init__(
        self,
        db: DatabaseManager,
        *,
        repo: StudentRepository | None = None,
        enrollment_repo: EnrollmentRepository | None = None,
        guardian_repo: GuardianRepository | None = None,
        file_repo: FileRepository | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._repo = repo or StudentRepository()
        self._enrollment_repo = enrollment_repo or EnrollmentRepository()
        self._guardian_repo = guardian_repo or GuardianRepository()
        self._file_repo = file_repo or FileRepository()
        self._audit_repo = audit_repo or AuditRepository()

    def list_students(
        self,
        school_id: str,
        *,
        actor_id: str,
        actor_role: str,
        status: str | None = None,
        search: str | None = None,
        academic_year_id: str | None = None,
        class_id: str | None = None,
        section_id: str | None = None,
        guardian_id: str | None = None,
        sort_by: str = "created_at",
        sort_dir: str = "desc",
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        norm_school = parse_uuid(school_id, "school_id")
        clean_status = status.strip().upper() if status else None
        if clean_status and clean_status not in VALID_STUDENT_STATUSES:
            raise ValidationError("Invalid student status filter.")
        clean_sort = sort_by.strip().lower() if sort_by else "created_at"
        if clean_sort not in ALLOWED_SORT_FIELDS:
            raise ValidationError(f"Unsupported sort_by field '{sort_by}'.")
        clean_dir = sort_dir.strip().lower() if sort_dir else "desc"
        if clean_dir not in ("asc", "desc"):
            raise ValidationError("sort_dir must be 'asc' or 'desc'.")

        norm_ay = parse_uuid(academic_year_id, "academic_year_id") if academic_year_id else None
        norm_cls = parse_uuid(class_id, "class_id") if class_id else None
        norm_sec = parse_uuid(section_id, "section_id") if section_id else None
        norm_gid = parse_uuid(guardian_id, "guardian_id") if guardian_id else None
        role_upper = actor_role.strip().upper()
        teacher_scope = actor_id if role_upper == "TEACHER" else None
        minimal = role_upper in ("TEACHER", "CASHIER")

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                list_kwargs: dict[str, Any] = {
                    "status": clean_status,
                    "search": search.strip() if search else None,
                    "academic_year_id": norm_ay,
                    "class_id": norm_cls,
                    "section_id": norm_sec,
                    "teacher_scope_id": teacher_scope,
                    "sort_by": clean_sort,
                    "sort_dir": clean_dir,
                    "limit": limit,
                    "offset": offset,
                }
                if norm_gid is not None:
                    list_kwargs["guardian_id"] = norm_gid
                rows = self._repo.list_by_school(cur, norm_school, **list_kwargs)
                enr_map: dict[str, EnrollmentRow] = {}
                if rows and hasattr(self._enrollment_repo, "list_current_by_student_ids"):
                    try:
                        enr_map = self._enrollment_repo.list_current_by_student_ids(
                            cur, school_id=norm_school, student_ids=[r.id for r in rows], academic_year_id=norm_ay
                        )
                    except TypeError:
                        enr_map = self._enrollment_repo.list_current_by_student_ids(
                            cur, school_id=norm_school, student_ids=[r.id for r in rows]
                        )
                adm_photo_map: dict[str, str] = {}
                missing_photo_adm_ids = [
                    r.admission_application_id
                    for r in rows
                    if r.photo_file_id is None and r.admission_application_id is not None
                ]
                if missing_photo_adm_ids and hasattr(self._file_repo, "list_active_photos_for_admissions"):
                    adm_photo_map = self._file_repo.list_active_photos_for_admissions(
                        cur, school_id=norm_school, admission_ids=missing_photo_adm_ids
                    )
        items = []
        for r in rows:
            item = serialize_student(r, minimal=minimal, list_view=True)
            if not item.get("photo_file_id") and r.admission_application_id in adm_photo_map:
                eff_pid = adm_photo_map[r.admission_application_id]
                item["photo_file_id"] = eff_pid
                item["photo_download_url"] = f"/api/erp/files/{eff_pid}/download"
            elif item.get("photo_file_id"):
                item["photo_download_url"] = f"/api/erp/files/{item['photo_file_id']}/download"
            item["current_enrollment"] = _serialize_enr_brief(enr_map.get(r.id))
            items.append(item)
        return items

    def get_student(
        self,
        *,
        school_id: str,
        student_id: str,
        actor_id: str,
        actor_role: str,
        academic_year_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_sid = parse_uuid(student_id, "student_id")
        norm_ay = parse_uuid(academic_year_id, "academic_year_id") if academic_year_id else None
        role_upper = actor_role.strip().upper()

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                row = self._repo.get_by_id(cur, norm_school, norm_sid)
                if row is None:
                    raise NotFoundError("Student not found for this school.")
                if role_upper == "TEACHER":
                    if not self._repo.is_teacher_assigned_to_student(
                        cur, school_id=norm_school, teacher_id=actor_id, student_id=norm_sid
                    ):
                        raise ForbiddenError(
                            "Teacher access is restricted to students in your assigned academic sections/subjects.",
                            error_code="STUDENT_OUTSIDE_TEACHER_SCOPE",
                        )
                try:
                    current_enr = self._enrollment_repo.get_current_for_student(
                        cur, school_id=norm_school, student_id=norm_sid, academic_year_id=norm_ay
                    )
                except TypeError:
                    current_enr = self._enrollment_repo.get_current_for_student(
                        cur, school_id=norm_school, student_id=norm_sid
                    )
                eff_photo_id = row.photo_file_id
                if eff_photo_id is None and row.admission_application_id and hasattr(self._file_repo, "list_by_owner"):
                    adm_photos = self._file_repo.list_by_owner(
                        cur,
                        school_id=norm_school,
                        owner_entity_type="ADMISSION",
                        owner_entity_id=row.admission_application_id,
                        category="PHOTO",
                        limit=1,
                    )
                    if adm_photos:
                        eff_photo_id = adm_photos[0].id

        minimal = role_upper in ("TEACHER", "CASHIER")
        out = serialize_student(row, minimal=minimal, list_view=False)
        if not out.get("photo_file_id") and eff_photo_id:
            out["photo_file_id"] = eff_photo_id
        if out.get("photo_file_id"):
            out["photo_download_url"] = f"/api/erp/files/{out['photo_file_id']}/download"
        out["current_enrollment"] = _serialize_enr_brief(current_enr)
        return out

    def update_student_profile(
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
        validate_allowed_fields(payload, ALLOWED_PROFILE_UPDATE_FIELDS, "student_profile")

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    existing = self._repo.get_by_id(cur, norm_school, norm_sid, for_update=True)
                    if existing is None:
                        raise NotFoundError("Student not found for this school.")

                    new_adm_no = existing.admission_no
                    if "admission_no" in payload:
                        raw_adm = payload["admission_no"]
                        if existing.admission_no is not None:
                            raise ConflictError(
                                "Admission number is immutable once assigned.",
                                error_code="ADMISSION_NO_IMMUTABLE",
                            )
                        new_adm_no = " ".join(require_non_empty_str(raw_adm, "admission_no", 40).split())

                    new_gender = existing.gender
                    if "gender" in payload:
                        if payload["gender"] is None:
                            new_gender = None
                        else:
                            new_gender = str(payload["gender"]).strip().upper()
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

                    first_name = require_non_empty_str(payload["first_name"], "first_name", 80) if "first_name" in payload else existing.first_name
                    middle_name = _opt_str(payload, "middle_name", existing.middle_name, 80)
                    last_name = _opt_str(payload, "last_name", existing.last_name, 80)
                    if "full_name" in payload:
                        full_name = require_non_empty_str(payload["full_name"], "full_name", 200)
                    elif any(k in payload for k in ("first_name", "middle_name", "last_name")):
                        full_name = " ".join(p for p in (first_name, middle_name, last_name) if p)[:200]
                    else:
                        full_name = existing.full_name

                    updated = self._repo.update_profile(
                        cur,
                        school_id=norm_school,
                        student_id=norm_sid,
                        admission_no=new_adm_no,
                        first_name=first_name,
                        middle_name=middle_name,
                        last_name=last_name,
                        full_name=full_name,
                        date_of_birth=(parse_iso_date(payload["date_of_birth"], "date_of_birth") if payload["date_of_birth"] else None) if "date_of_birth" in payload else existing.date_of_birth,
                        gender=new_gender,
                        blood_group=new_bg,
                        nationality=_opt_str(payload, "nationality", existing.nationality, 80),
                        category=_opt_str(payload, "category", existing.category, 30),
                        religion=_opt_str(payload, "religion", existing.religion, 40),
                        identification_mark=_opt_str(payload, "identification_mark", existing.identification_mark, 200),
                        mobile=_opt_str(payload, "mobile", existing.mobile, 20),
                        email=_opt_str(payload, "email", existing.email, 255),
                        previous_school=_opt_str(payload, "previous_school", existing.previous_school, 200),
                        previous_school_address=_opt_str(payload, "previous_school_address", existing.previous_school_address, 300),
                        previous_class=_opt_str(payload, "previous_class", existing.previous_class, 60),
                        previous_education_board=_opt_str(payload, "previous_education_board", existing.previous_education_board, 100),
                        tc_number=_opt_str(payload, "tc_number", existing.tc_number, 60),
                        tc_date=new_tc_date,
                        pen_number=existing.pen_number,
                        apaar_id=existing.apaar_id,
                        admission_type=new_adm_type,
                        transport_required=new_transport,
                        hostel_required=new_hostel,
                        address=flat_addr,
                        current_address=cur_addr,
                        permanent_address=perm_addr,
                        same_as_current_address=same_flag,
                    )
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action="STUDENT_PROFILE_UPDATED",
                        category="STUDENTS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="STUDENT",
                        entity_id=updated.id,
                        entity_code=updated.student_code,
                        details={"updated_fields": sorted(payload.keys())},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            msg = str(exc)
            if "uq_students_school_admission_no" in msg:
                raise ConflictError("Admission number already exists in this school.", error_code="DUPLICATE_ADMISSION_NO") from exc
            if "ADMISSION_NO_IMMUTABLE" in msg:
                raise ConflictError("Admission number is immutable once assigned.", error_code="ADMISSION_NO_IMMUTABLE") from exc
            raise sanitize_db_error(exc) from exc
        return serialize_student(updated)

    def get_restricted_identifiers(
        self,
        *,
        school_id: str,
        student_id: str,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_sid = parse_uuid(student_id, "student_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                row = self._repo.get_by_id(cur, norm_school, norm_sid)
                if row is None:
                    raise NotFoundError("Student not found for this school.")
                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=norm_school,
                    actor_user_id=norm_actor,
                    actor_user_code=actor_code,
                    actor_role=actor_role,
                    action="STUDENT_IDENTIFIERS_ACCESSED",
                    category="STUDENTS",
                    result="SUCCESS",
                    severity="INFO",
                    entity_type="STUDENT",
                    entity_id=row.id,
                    entity_code=row.student_code,
                    details={"has_pen": bool(row.pen_number), "has_apaar": bool(row.apaar_id)},
                    ip_address=ip_address,
                    request_id=request_id,
                )
        return {
            "student_id": row.id,
            "student_code": row.student_code,
            "pen_number": row.pen_number,
            "apaar_id": row.apaar_id,
            "pen_number_masked": mask_identifier(row.pen_number),
            "apaar_id_masked": mask_identifier(row.apaar_id),
        }

    def update_restricted_identifiers(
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
        validate_allowed_fields(payload, ALLOWED_IDENTIFIER_FIELDS, "student_identifiers")

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    existing = self._repo.get_by_id(cur, norm_school, norm_sid, for_update=True)
                    if existing is None:
                        raise NotFoundError("Student not found for this school.")
                    new_pen = _opt_str(payload, "pen_number", existing.pen_number, 30)
                    new_apaar = _opt_str(payload, "apaar_id", existing.apaar_id, 30)
                    cur.execute(
                        "UPDATE students SET pen_number = %s, apaar_id = %s WHERE school_id = %s AND id = %s;",
                        (new_pen, new_apaar, norm_school, norm_sid),
                    )
                    updated = self._repo.get_by_id(cur, norm_school, norm_sid)
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action="STUDENT_IDENTIFIERS_UPDATED",
                        category="STUDENTS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="STUDENT",
                        entity_id=updated.id,
                        entity_code=updated.student_code,
                        details={"fields_touched": sorted(payload.keys())},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            msg = str(exc)
            if "uq_students_school_pen" in msg:
                raise ConflictError("PEN number already assigned to another student in this school.", error_code="DUPLICATE_PEN_NUMBER") from exc
            if "uq_students_school_apaar" in msg:
                raise ConflictError("APAAR ID already assigned to another student in this school.", error_code="DUPLICATE_APAAR_ID") from exc
            raise sanitize_db_error(exc) from exc
        return {
            "student_id": updated.id,
            "student_code": updated.student_code,
            "pen_number": updated.pen_number,
            "apaar_id": updated.apaar_id,
            "pen_number_masked": mask_identifier(updated.pen_number),
            "apaar_id_masked": mask_identifier(updated.apaar_id),
        }

    def list_student_documents(self, *, school_id: str, student_id: str, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_sid = parse_uuid(student_id, "student_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                if self._repo.get_by_id(cur, norm_school, norm_sid) is None:
                    raise NotFoundError("Student not found for this school.")
                rows = self._file_repo.list_by_owner(
                    cur, school_id=norm_school, owner_entity_type="STUDENT", owner_entity_id=norm_sid, limit=limit, offset=offset
                )
        return [serialize_file_metadata(r) for r in rows]

    def get_promotion_and_lifecycle_history(
        self,
        *,
        school_id: str,
        student_id: str,
        actor_id: str | None = None,
        actor_role: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_sid = parse_uuid(student_id, "student_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                stu = self._repo.get_by_id(cur, norm_school, norm_sid)
                if stu is None:
                    raise NotFoundError("Student not found for this school.")
                if actor_role and actor_role.strip().upper() == "TEACHER":
                    if not actor_id or not self._repo.is_teacher_assigned_to_student(
                        cur, school_id=norm_school, teacher_id=actor_id, student_id=norm_sid
                    ):
                        raise ForbiddenError(
                            "Teacher access is restricted to students in your assigned academic sections/subjects.",
                            error_code="STUDENT_OUTSIDE_TEACHER_SCOPE",
                        )
                enrollments = self._enrollment_repo.list_for_student(cur, school_id=norm_school, student_id=norm_sid, limit=100, offset=0)
                cur.execute(
                    """
                    SELECT id::text, action, actor_user_id::text, actor_role, details, request_id, created_at
                    FROM erp_audit_logs
                    WHERE school_id = %s
                      AND entity_type = 'STUDENT'
                      AND entity_id = %s
                      AND action IN (
                          'STUDENT_PROMOTED', 'STUDENT_REPEATED', 'STUDENT_HELD', 'STUDENT_GRADUATED',
                          'STUDENT_TRANSFERRED_OUT', 'STUDENT_WITHDRAWN', 'STUDENT_CREATED'
                      )
                    ORDER BY created_at DESC
                    LIMIT 100;
                    """,
                    (norm_school, norm_sid),
                )
                audit_events = [
                    {
                        "id": r[0],
                        "action": r[1],
                        "actor_user_id": r[2],
                        "actor_role": r[3],
                        "details": r[4] or {},
                        "request_id": r[5],
                        "created_at": r[6].isoformat() if r[6] else None,
                    }
                    for r in cur.fetchall()
                ]
        return {
            "student": serialize_student(stu, minimal=True),
            "enrollments": [_serialize_enr_brief(e) for e in enrollments],
            "history_events": audit_events,
        }

    def transition_lifecycle(
        self,
        *,
        school_id: str,
        student_id: str,
        operation: str,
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
        validate_allowed_fields(payload, frozenset({"effective_date", "reason"}), "student_lifecycle")

        op = operation.strip().upper()
        op_map = {
            "TRANSFER": ("TC_ISSUED", "TRANSFERRED", "STUDENT_TRANSFERRED_OUT"),
            "WITHDRAW": ("DROPPED", "TRANSFERRED", "STUDENT_WITHDRAWN"),
            "GRADUATE": ("PASSED_OUT", "COMPLETED", "STUDENT_GRADUATED"),
        }
        if op not in op_map:
            raise ValidationError("Unsupported lifecycle operation.")
        target_stu_status, target_enr_status, audit_action = op_map[op]
        reason = require_non_empty_str(payload.get("reason"), "reason", 255)
        eff_date = parse_iso_date(payload["effective_date"], "effective_date") if payload.get("effective_date") else school_today_date()

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    stu = self._repo.get_by_id(cur, norm_school, norm_sid, for_update=True)
                    if stu is None:
                        raise NotFoundError("Student not found for this school.")
                    if stu.status != "ACTIVE":
                        raise ConflictError(
                            f"Lifecycle transition '{op}' requires ACTIVE student status (current: '{stu.status}').",
                            error_code="INVALID_STUDENT_LIFECYCLE_TRANSITION",
                        )

                    if op == "GRADUATE":
                        cur.execute(
                            """
                            SELECT se.id::text, c.is_terminal
                            FROM student_enrollments se
                            JOIN classes c ON c.school_id = se.school_id AND c.id = se.class_id
                            JOIN academic_years ay ON ay.school_id = se.school_id AND ay.id = se.academic_year_id
                            WHERE se.school_id = %s AND se.student_id = %s AND se.enrollment_status = 'ACTIVE'
                            ORDER BY ay.start_date DESC
                            LIMIT 1;
                            """,
                            (norm_school, norm_sid),
                        )
                        enr_check = cur.fetchone()
                        if enr_check is None or not enr_check[1]:
                            raise ConflictError(
                                "Graduation requires an active enrollment in an explicitly configured terminal class (is_terminal = TRUE).",
                                error_code="TERMINAL_CLASS_REQUIRED_FOR_GRADUATION",
                            )
                        active_enr_id = enr_check[0]
                    else:
                        cur.execute(
                            """
                            SELECT se.id::text
                            FROM student_enrollments se
                            JOIN academic_years ay ON ay.school_id = se.school_id AND ay.id = se.academic_year_id
                            WHERE se.school_id = %s AND se.student_id = %s AND se.enrollment_status = 'ACTIVE'
                            ORDER BY ay.start_date DESC
                            LIMIT 1;
                            """,
                            (norm_school, norm_sid),
                        )
                        row_e = cur.fetchone()
                        active_enr_id = row_e[0] if row_e else None

                    updated_stu = self._repo.set_lifecycle_status(
                        cur,
                        school_id=norm_school,
                        student_id=norm_sid,
                        status=target_stu_status,
                        effective_date=eff_date,
                        reason=reason,
                    )
                    if active_enr_id:
                        self._enrollment_repo.authorize_rollover_context(cur)
                        self._enrollment_repo.set_lifecycle_outcome(
                            cur,
                            school_id=norm_school,
                            enrollment_id=active_enr_id,
                            enrollment_status=target_enr_status,
                        )

                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action=audit_action,
                        category="STUDENTS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="STUDENT",
                        entity_id=updated_stu.id,
                        entity_code=updated_stu.student_code,
                        details={
                            "before_status": stu.status,
                            "after_status": updated_stu.status,
                            "effective_date": eff_date.isoformat(),
                            "reason": reason,
                            "affected_enrollment_id": active_enr_id,
                        },
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc
        return serialize_student(updated_stu)
