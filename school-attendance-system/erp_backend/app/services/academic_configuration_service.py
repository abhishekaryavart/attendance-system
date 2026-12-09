"""Consolidated bounded school-scoped academic configuration service (Step 6G / 6I)."""

from __future__ import annotations

from typing import Any

from app.auth.permissions import get_permissions_for_role
from app.database.pool import DatabaseManager
from app.repositories.academic_mapping_repository import AcademicMappingRepository
from app.repositories.academic_session_repository import AcademicSessionRepository
from app.repositories.class_repository import ClassRepository
from app.repositories.class_teacher_assignment_repository import ClassTeacherAssignmentRepository
from app.repositories.section_repository import SectionRepository
from app.repositories.subject_repository import SubjectRepository
from app.services.academic_mapping_service import serialize_mapping
from app.services.academic_session_service import serialize_session
from app.services.class_service import serialize_class
from app.services.section_service import serialize_section
from app.services.subject_service import serialize_subject
from app.services.teacher_assignment_service import (
    _serialize_cta_row,
    _serialize_subject_teacher_row,
)
from app.utils.validators import parse_uuid


class AcademicConfigurationService:
    """Builds bounded, permission-filtered academic reference snapshots for ERP workflows."""

    def __init__(
        self,
        db: DatabaseManager,
        *,
        session_repo: AcademicSessionRepository | None = None,
        class_repo: ClassRepository | None = None,
        section_repo: SectionRepository | None = None,
        subject_repo: SubjectRepository | None = None,
        mapping_repo: AcademicMappingRepository | None = None,
        cta_repo: ClassTeacherAssignmentRepository | None = None,
    ) -> None:
        self._db = db
        self._session_repo = session_repo or AcademicSessionRepository()
        self._class_repo = class_repo or ClassRepository()
        self._section_repo = section_repo or SectionRepository()
        self._subject_repo = subject_repo or SubjectRepository()
        self._mapping_repo = mapping_repo or AcademicMappingRepository()
        self._cta_repo = cta_repo or ClassTeacherAssignmentRepository()

    def get_configuration(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        academic_year_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_ay = parse_uuid(academic_year_id, "academic_year_id") if academic_year_id else None
        perms = get_permissions_for_role(actor_role)
        can_read_all_assignments = "academics:assignments:read" in perms
        can_read_own_assignments = "academics:assignments:read_own" in perms

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                sessions = self._session_repo.list_by_school(cur, norm_school, limit=50, offset=0)
                current_session = next((s for s in sessions if s.is_current), None)
                effective_year_id = norm_ay or (current_session.id if current_session else None)

                classes = self._class_repo.list_by_school(cur, norm_school, is_active=True, limit=200, offset=0)
                sections = self._section_repo.list_by_school(cur, norm_school, is_active=True, limit=200, offset=0)
                subjects = self._subject_repo.list_by_school(cur, norm_school, is_active=True, limit=200, offset=0)
                mappings = (
                    self._mapping_repo.list_by_school(
                        cur, norm_school, academic_year_id=effective_year_id, limit=200, offset=0
                    )
                    if effective_year_id
                    else []
                )
                class_teachers = (
                    self._cta_repo.list_by_school(
                        cur,
                        norm_school,
                        academic_year_id=effective_year_id,
                        status="ACTIVE",
                        limit=200,
                        offset=0,
                    )
                    if effective_year_id
                    else []
                )

        include_teacher_fields = can_read_all_assignments
        result: dict[str, Any] = {
            "school_id": norm_school,
            "current_session": serialize_session(current_session) if current_session else None,
            "sessions": [serialize_session(s) for s in sessions],
            "classes": [serialize_class(c) for c in classes],
            "sections": [serialize_section(sec, include_teacher=include_teacher_fields) for sec in sections],
            "subjects": [serialize_subject(sub) for sub in subjects],
            "class_subjects": [serialize_mapping(m, include_teacher=include_teacher_fields) for m in mappings],
            "progression_summary": {
                "active_classes": len(classes),
                "configured_next_count": sum(1 for c in classes if not c.is_terminal and c.next_class_id is not None),
                "terminal_count": sum(1 for c in classes if c.is_terminal),
                "unconfigured_count": sum(1 for c in classes if not c.is_terminal and c.next_class_id is None),
            },
        }

        if can_read_all_assignments:
            result["teacher_assignments"] = {
                "class_teacher_assignments": [_serialize_cta_row(c) for c in class_teachers],
                "subject_teacher_assignments": [
                    _serialize_subject_teacher_row(m) for m in mappings if m.teacher_id is not None
                ],
            }
        elif can_read_own_assignments:
            result["my_assignments"] = {
                "class_teacher_assignments": [
                    _serialize_cta_row(c) for c in class_teachers if c.teacher_id == actor_id
                ],
                "subject_teacher_assignments": [
                    _serialize_subject_teacher_row(m) for m in mappings if m.teacher_id == actor_id
                ],
            }

        return result
