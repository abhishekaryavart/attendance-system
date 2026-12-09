"""Shared validation and teacher-eligibility helpers for Step 6 Academic services."""

from __future__ import annotations

from datetime import date
from typing import Any

from app.repositories.teacher_assignment_repository import EligibleStaffCandidate, TeacherAssignmentRepository
from app.utils.exceptions import NotFoundError, ValidationError
from app.utils.validators import parse_uuid

ELIGIBLE_ACADEMIC_STAFF_ROLES = frozenset({"TEACHER", "TEACHER_ADMIN"})
ELIGIBLE_PROFILE_EMPLOYEE_TYPES = frozenset({"TEACHING", "ADMIN"})


def validate_allowed_fields(payload: dict[str, Any], allowed: frozenset[str], entity_label: str) -> None:
    if not isinstance(payload, dict) or not payload:
        raise ValidationError(f"At least one updatable field is required for {entity_label}.")
    disallowed = sorted(set(payload.keys()) - allowed)
    if disallowed:
        raise ValidationError(
            f"Disallowed or immutable fields for {entity_label}: {', '.join(disallowed)}."
        )


def parse_iso_date(value: Any, field_name: str) -> date:
    if isinstance(value, date) and not hasattr(value, "hour"):
        return value
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"Field '{field_name}' must be an ISO YYYY-MM-DD date string.")
    raw = value.strip()
    if len(raw) != 10:
        raise ValidationError(f"Field '{field_name}' must use YYYY-MM-DD format.")
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise ValidationError(f"Invalid date for '{field_name}'.") from exc


def validate_eligible_academic_teacher(
    cur,
    repo: TeacherAssignmentRepository,
    *,
    school_id: str,
    teacher_id: str,
) -> EligibleStaffCandidate:
    norm_tid = parse_uuid(teacher_id, "teacher_id")
    candidate = repo.get_staff_candidate(cur, school_id, norm_tid)
    if candidate is None:
        raise NotFoundError("Teacher not found in this school's synchronized staff registry.")
    if candidate.status != "active":
        raise ValidationError(
            "Inactive or suspended staff accounts cannot be assigned to academic duties.",
            error_code="TEACHER_INACTIVE",
        )
    if candidate.role not in ELIGIBLE_ACADEMIC_STAFF_ROLES:
        raise ValidationError(
            f"Staff role '{candidate.role}' is not eligible for academic teaching assignments.",
            error_code="INELIGIBLE_TEACHER_ROLE",
        )
    if candidate.profile_active is False:
        raise ValidationError(
            "Staff profile is currently inactive for academic assignment.",
            error_code="TEACHER_INACTIVE",
        )
    if candidate.employee_type is not None and candidate.employee_type not in ELIGIBLE_PROFILE_EMPLOYEE_TYPES:
        raise ValidationError(
            f"Employee type '{candidate.employee_type}' is not eligible for academic teaching duties.",
            error_code="INELIGIBLE_TEACHER_ROLE",
        )
    return candidate

