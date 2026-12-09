"""Restricted Medical & Emergency Profile Service (Step 7I PHI Isolation)."""

from __future__ import annotations

from typing import Any

import psycopg2

from app.database.pool import DatabaseManager, sanitize_db_error
from app.repositories.admission_repository import AdmissionRepository
from app.repositories.audit_repository import AuditRepository
from app.repositories.student_medical_repository import MedicalProfileRow, StudentMedicalRepository
from app.repositories.student_repository import StudentRepository
from app.services.academic_helpers import validate_allowed_fields
from app.services.student_profile_helpers import normalize_blood_group
from app.utils.exceptions import NotFoundError, ValidationError
from app.utils.validators import parse_uuid, require_non_empty_str

ALLOWED_MEDICAL_FIELDS = frozenset(
    {
        "blood_group",
        "allergies",
        "existing_medical_conditions",
        "regular_medication",
        "special_medical_requirements",
        "disability_requirements",
        "emergency_contact_name",
        "emergency_contact_relationship",
        "emergency_contact_number",
    }
)


def _clean_opt_text(val: Any, field: str, max_len: int = 1000) -> str | None:
    if val is None or val == "":
        return None
    if not isinstance(val, str):
        raise ValidationError(f"Field '{field}' must be a string.")
    cleaned = val.strip()
    if len(cleaned) > max_len:
        raise ValidationError(f"Field '{field}' exceeds max length {max_len}.")
    return cleaned or None


def serialize_medical_profile(
    row: MedicalProfileRow | None,
    *,
    school_id: str,
    student_id: str | None = None,
    application_id: str | None = None,
    blood_group: str | None = None,
) -> dict[str, Any]:
    return {
        "id": row.id if row else None,
        "school_id": school_id,
        "student_id": row.student_id if row else student_id,
        "admission_application_id": row.admission_application_id if row else application_id,
        "blood_group": row.blood_group if row else blood_group,
        "allergies": row.allergies if row else None,
        "existing_medical_conditions": row.existing_medical_conditions if row else None,
        "regular_medication": row.regular_medication if row else None,
        "special_medical_requirements": row.special_medical_requirements if row else None,
        "disability_requirements": row.disability_requirements if row else None,
        "emergency_contact_name": row.emergency_contact_name if row else None,
        "emergency_contact_relationship": row.emergency_contact_relationship if row else None,
        "emergency_contact_number": row.emergency_contact_number if row else None,
        "updated_at": row.updated_at.isoformat() if row and row.updated_at else None,
    }


class MedicalProfileService:
    """Authorized medical profile management with PHI-safe audit logging."""

    def __init__(
        self,
        db: DatabaseManager,
        *,
        repo: StudentMedicalRepository | None = None,
        student_repo: StudentRepository | None = None,
        admission_repo: AdmissionRepository | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._repo = repo or StudentMedicalRepository()
        self._student_repo = student_repo or StudentRepository()
        self._admission_repo = admission_repo or AdmissionRepository()
        self._audit_repo = audit_repo or AuditRepository()

    def get_student_medical_profile(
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
                stu = self._student_repo.get_by_id(cur, norm_school, norm_sid)
                if stu is None:
                    raise NotFoundError("Student not found for this school.")
                med = self._repo.get_by_student(cur, norm_school, norm_sid)
                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=norm_school,
                    actor_user_id=norm_actor,
                    actor_user_code=actor_code,
                    actor_role=actor_role,
                    action="STUDENT_MEDICAL_ACCESSED",
                    category="STUDENTS",
                    result="SUCCESS",
                    severity="INFO",
                    entity_type="STUDENT",
                    entity_id=stu.id,
                    entity_code=stu.student_code,
                    # PHI-safe: never write allergies/conditions/medication values into audit logs
                    details={"profile_present": med is not None},
                    ip_address=ip_address,
                    request_id=request_id,
                )
        return serialize_medical_profile(med, school_id=norm_school, student_id=stu.id, blood_group=stu.blood_group)

    def upsert_student_medical_profile(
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
        validate_allowed_fields(payload, ALLOWED_MEDICAL_FIELDS, "medical_profile")

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    stu = self._student_repo.get_by_id(cur, norm_school, norm_sid, for_update=True)
                    if stu is None:
                        raise NotFoundError("Student not found for this school.")
                    cur_med = self._repo.get_by_student(cur, norm_school, norm_sid)

                    if "blood_group" in payload:
                        bg = normalize_blood_group(payload["blood_group"])
                        self._student_repo.set_blood_group(cur, school_id=norm_school, student_id=norm_sid, blood_group=bg)

                    updated = self._repo.upsert_for_student(
                        cur,
                        school_id=norm_school,
                        student_id=norm_sid,
                        allergies=_clean_opt_text(payload["allergies"], "allergies", 2000) if "allergies" in payload else (cur_med.allergies if cur_med else None),
                        existing_medical_conditions=_clean_opt_text(payload["existing_medical_conditions"], "existing_medical_conditions", 2000) if "existing_medical_conditions" in payload else (cur_med.existing_medical_conditions if cur_med else None),
                        regular_medication=_clean_opt_text(payload["regular_medication"], "regular_medication", 2000) if "regular_medication" in payload else (cur_med.regular_medication if cur_med else None),
                        special_medical_requirements=_clean_opt_text(payload["special_medical_requirements"], "special_medical_requirements", 2000) if "special_medical_requirements" in payload else (cur_med.special_medical_requirements if cur_med else None),
                        disability_requirements=_clean_opt_text(payload["disability_requirements"], "disability_requirements", 2000) if "disability_requirements" in payload else (cur_med.disability_requirements if cur_med else None),
                        emergency_contact_name=(require_non_empty_str(payload["emergency_contact_name"], "emergency_contact_name", 120) if payload["emergency_contact_name"] else None) if "emergency_contact_name" in payload else (cur_med.emergency_contact_name if cur_med else None),
                        emergency_contact_relationship=(require_non_empty_str(payload["emergency_contact_relationship"], "emergency_contact_relationship", 40) if payload["emergency_contact_relationship"] else None) if "emergency_contact_relationship" in payload else (cur_med.emergency_contact_relationship if cur_med else None),
                        emergency_contact_number=(require_non_empty_str(payload["emergency_contact_number"], "emergency_contact_number", 20) if payload["emergency_contact_number"] else None) if "emergency_contact_number" in payload else (cur_med.emergency_contact_number if cur_med else None),
                    )
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action="STUDENT_MEDICAL_UPDATED",
                        category="STUDENTS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="STUDENT",
                        entity_id=stu.id,
                        entity_code=stu.student_code,
                        details={"fields_touched": sorted(payload.keys())},
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc
        return serialize_medical_profile(updated, school_id=norm_school, student_id=stu.id)

    def get_admission_medical_profile(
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
                app_row = self._admission_repo.get_by_id(cur, norm_school, norm_aid)
                if app_row is None:
                    raise NotFoundError("Admission application not found for this school.")
                med = self._repo.get_by_admission(cur, norm_school, norm_aid)
                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=norm_school,
                    actor_user_id=norm_actor,
                    actor_user_code=actor_code,
                    actor_role=actor_role,
                    action="ADMISSION_MEDICAL_ACCESSED",
                    category="ADMISSIONS",
                    result="SUCCESS",
                    severity="INFO",
                    entity_type="ADMISSION",
                    entity_id=app_row.id,
                    entity_code=app_row.application_no,
                    details={"profile_present": med is not None},
                    ip_address=ip_address,
                    request_id=request_id,
                )
        return serialize_medical_profile(med, school_id=norm_school, application_id=app_row.id, blood_group=app_row.blood_group)

    def upsert_admission_medical_profile(
        self,
        *,
        school_id: str,
        application_id: str,
        payload: dict[str, Any],
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_aid = parse_uuid(application_id, "application_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        validate_allowed_fields(payload, ALLOWED_MEDICAL_FIELDS, "medical_profile")

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                app_row = self._admission_repo.get_by_id(cur, norm_school, norm_aid, for_update=True)
                if app_row is None:
                    raise NotFoundError("Admission application not found for this school.")
                cur_med = self._repo.get_by_admission(cur, norm_school, norm_aid)
                if "blood_group" in payload:
                    bg = normalize_blood_group(payload["blood_group"])
                    cur.execute(
                        "UPDATE admission_applications SET blood_group = %s WHERE school_id = %s AND id = %s;",
                        (bg, norm_school, norm_aid),
                    )
                updated = self._repo.upsert_for_admission(
                    cur,
                    school_id=norm_school,
                    application_id=norm_aid,
                    allergies=_clean_opt_text(payload["allergies"], "allergies", 2000) if "allergies" in payload else (cur_med.allergies if cur_med else None),
                    existing_medical_conditions=_clean_opt_text(payload["existing_medical_conditions"], "existing_medical_conditions", 2000) if "existing_medical_conditions" in payload else (cur_med.existing_medical_conditions if cur_med else None),
                    regular_medication=_clean_opt_text(payload["regular_medication"], "regular_medication", 2000) if "regular_medication" in payload else (cur_med.regular_medication if cur_med else None),
                    special_medical_requirements=_clean_opt_text(payload["special_medical_requirements"], "special_medical_requirements", 2000) if "special_medical_requirements" in payload else (cur_med.special_medical_requirements if cur_med else None),
                    disability_requirements=_clean_opt_text(payload["disability_requirements"], "disability_requirements", 2000) if "disability_requirements" in payload else (cur_med.disability_requirements if cur_med else None),
                    emergency_contact_name=(require_non_empty_str(payload["emergency_contact_name"], "emergency_contact_name", 120) if payload["emergency_contact_name"] else None) if "emergency_contact_name" in payload else (cur_med.emergency_contact_name if cur_med else None),
                    emergency_contact_relationship=(require_non_empty_str(payload["emergency_contact_relationship"], "emergency_contact_relationship", 40) if payload["emergency_contact_relationship"] else None) if "emergency_contact_relationship" in payload else (cur_med.emergency_contact_relationship if cur_med else None),
                    emergency_contact_number=(require_non_empty_str(payload["emergency_contact_number"], "emergency_contact_number", 20) if payload["emergency_contact_number"] else None) if "emergency_contact_number" in payload else (cur_med.emergency_contact_number if cur_med else None),
                )
                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=norm_school,
                    actor_user_id=norm_actor,
                    actor_user_code=actor_code,
                    actor_role=actor_role,
                    action="ADMISSION_MEDICAL_UPDATED",
                    category="ADMISSIONS",
                    result="SUCCESS",
                    severity="INFO",
                    entity_type="ADMISSION",
                    entity_id=app_row.id,
                    entity_code=app_row.application_no,
                    details={"fields_touched": sorted(payload.keys())},
                    ip_address=ip_address,
                    request_id=request_id,
                )
        return serialize_medical_profile(updated, school_id=norm_school, application_id=app_row.id)

