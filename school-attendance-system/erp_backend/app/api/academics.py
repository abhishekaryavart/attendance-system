"""Academic Management API endpoints under /api/erp/academics/."""

from __future__ import annotations

from flask import Blueprint, current_app, g, request

from app.auth.decorators import require_entitlement, require_permissions
from app.auth.permissions import get_permissions_for_role
from app.utils.exceptions import ValidationError
from app.utils.responses import get_request_id, success_response
from app.utils.validators import parse_positive_int, validate_json_body
from app.version import API_PREFIX

academics_bp = Blueprint("erp_academics", __name__, url_prefix=f"{API_PREFIX}/academics")


def _parse_pagination() -> tuple[int, int]:
    limit = parse_positive_int(request.args.get("limit", 50), "limit", minimum=1, maximum=200)
    offset = parse_positive_int(request.args.get("offset", 0), "offset", minimum=0, maximum=100000)
    return limit, offset


def _parse_optional_bool(raw: str | None, field_name: str) -> bool | None:
    if raw is None or raw == "":
        return None
    low = raw.strip().lower()
    if low == "true":
        return True
    if low == "false":
        return False
    raise ValidationError(f"Query parameter '{field_name}' must be 'true' or 'false'.")


def _can_view_all_assignments() -> bool:
    return "academics:assignments:read" in get_permissions_for_role(g.erp_identity.role)


def _actor_kwargs() -> dict:
    ident = g.erp_identity
    return {
        "school_id": ident.school_id,
        "actor_id": ident.user_id,
        "actor_role": ident.role,
        "actor_code": ident.user_code,
        "ip_address": request.remote_addr,
        "request_id": get_request_id(),
    }


# ---------------------------------------------------------------------------
# STEP 6A: Academic Sessions (academic_years)
# ---------------------------------------------------------------------------
@academics_bp.route("/sessions", methods=["GET"])
@require_permissions("academics:sessions:read", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def list_academic_sessions():
    limit, offset = _parse_pagination()
    svc = current_app.extensions["academic_session_service"]
    rows = svc.list_sessions(
        g.erp_identity.school_id,
        status=request.args.get("status"),
        limit=limit,
        offset=offset,
    )
    return success_response(
        data={"sessions": rows, "limit": limit, "offset": offset},
        message="Academic sessions retrieved",
        status_code=200,
    )


@academics_bp.route("/sessions", methods=["POST"])
@require_permissions("academics:sessions:create", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def create_academic_session():
    data = validate_json_body(required_fields=["year_code", "name", "start_date", "end_date"])
    svc = current_app.extensions["academic_session_service"]
    created = svc.create_session(payload=data, **_actor_kwargs())
    return success_response(data={"session": created}, message="Academic session created", status_code=201)


@academics_bp.route("/sessions/current", methods=["GET"])
@require_permissions("academics:sessions:read", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def get_current_academic_session():
    svc = current_app.extensions["academic_session_service"]
    row = svc.get_current_session(g.erp_identity.school_id)
    return success_response(data={"session": row}, message="Current academic session retrieved", status_code=200)


@academics_bp.route("/sessions/<session_id>", methods=["GET"])
@require_permissions("academics:sessions:read", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def get_academic_session(session_id: str):
    svc = current_app.extensions["academic_session_service"]
    inc_sum = _parse_optional_bool(request.args.get("include_summary"), "include_summary") or False
    row = svc.get_session(
        school_id=g.erp_identity.school_id,
        session_id=session_id,
        include_summary=inc_sum,
    )
    return success_response(data={"session": row}, message="Academic session retrieved", status_code=200)


@academics_bp.route("/sessions/<session_id>", methods=["PATCH"])
@require_permissions("academics:sessions:update", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def update_academic_session(session_id: str):
    data = validate_json_body()
    svc = current_app.extensions["academic_session_service"]
    updated = svc.update_session(session_id=session_id, payload=data, **_actor_kwargs())
    return success_response(data={"session": updated}, message="Academic session updated", status_code=200)


@academics_bp.route("/sessions/<session_id>/activate", methods=["POST"])
@require_permissions("academics:sessions:activate", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def activate_academic_session(session_id: str):
    svc = current_app.extensions["academic_session_service"]
    activated = svc.activate_session(session_id=session_id, **_actor_kwargs())
    return success_response(data={"session": activated}, message="Academic session activated", status_code=200)


@academics_bp.route("/sessions/<session_id>/close", methods=["POST"])
@require_permissions("academics:sessions:close", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def close_academic_session(session_id: str):
    svc = current_app.extensions["academic_session_service"]
    closed = svc.close_session(session_id=session_id, **_actor_kwargs())
    return success_response(data={"session": closed}, message="Academic session closed", status_code=200)


# ---------------------------------------------------------------------------
# STEP 6B: Classes
# ---------------------------------------------------------------------------
@academics_bp.route("/classes", methods=["GET"])
@require_permissions("academics:classes:read", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def list_classes():
    limit, offset = _parse_pagination()
    is_active = _parse_optional_bool(request.args.get("is_active"), "is_active")
    svc = current_app.extensions["class_service"]
    rows = svc.list_classes(g.erp_identity.school_id, is_active=is_active, limit=limit, offset=offset)
    return success_response(
        data={"classes": rows, "limit": limit, "offset": offset},
        message="Classes retrieved",
        status_code=200,
    )


@academics_bp.route("/classes", methods=["POST"])
@require_permissions("academics:classes:manage", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def create_class():
    data = validate_json_body(required_fields=["class_code", "name"])
    svc = current_app.extensions["class_service"]
    created = svc.create_class(payload=data, **_actor_kwargs())
    return success_response(data={"class": created}, message="Class created", status_code=201)


@academics_bp.route("/classes/<class_id>", methods=["GET"])
@require_permissions("academics:classes:read", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def get_class(class_id: str):
    svc = current_app.extensions["class_service"]
    row = svc.get_class(school_id=g.erp_identity.school_id, class_id=class_id)
    return success_response(data={"class": row}, message="Class retrieved", status_code=200)


@academics_bp.route("/classes/<class_id>", methods=["PATCH"])
@require_permissions("academics:classes:manage", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def update_class(class_id: str):
    data = validate_json_body()
    svc = current_app.extensions["class_service"]
    updated = svc.update_class(class_id=class_id, payload=data, **_actor_kwargs())
    return success_response(data={"class": updated}, message="Class updated", status_code=200)


@academics_bp.route("/classes/<class_id>/progression", methods=["PATCH"])
@require_permissions("academics:classes:manage", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def configure_class_progression(class_id: str):
    data = validate_json_body()
    svc = current_app.extensions["class_service"]
    updated = svc.configure_class_progression(class_id=class_id, payload=data, **_actor_kwargs())
    return success_response(data={"class": updated}, message="Class progression updated", status_code=200)


@academics_bp.route("/class-progression", methods=["GET"])
@require_permissions("academics:classes:read", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def get_class_progression():
    svc = current_app.extensions["class_service"]
    data = svc.get_progression_map(g.erp_identity.school_id)
    return success_response(data=data, message="Class progression map retrieved", status_code=200)


@academics_bp.route("/class-progression/validate", methods=["POST"])
@require_permissions("academics:classes:read", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def validate_class_progression():
    svc = current_app.extensions["class_service"]
    data = svc.validate_progression_graph(g.erp_identity.school_id)
    return success_response(data=data, message="Class progression graph validated", status_code=200)


@academics_bp.route("/classes/<class_id>/sections", methods=["GET"])
@require_permissions("academics:sections:read", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def list_sections_for_class(class_id: str):
    limit, offset = _parse_pagination()
    is_active = _parse_optional_bool(request.args.get("is_active"), "is_active")
    current_app.extensions["class_service"].get_class(school_id=g.erp_identity.school_id, class_id=class_id)
    svc = current_app.extensions["section_service"]
    rows = svc.list_sections(
        g.erp_identity.school_id,
        class_id=class_id,
        is_active=is_active,
        include_teacher=_can_view_all_assignments(),
        limit=limit,
        offset=offset,
    )
    return success_response(
        data={"class_id": class_id, "sections": rows, "limit": limit, "offset": offset},
        message="Class sections retrieved",
        status_code=200,
    )


# ---------------------------------------------------------------------------
# STEP 6C: Sections
# ---------------------------------------------------------------------------
@academics_bp.route("/sections", methods=["GET"])
@require_permissions("academics:sections:read", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def list_sections():
    limit, offset = _parse_pagination()
    is_active = _parse_optional_bool(request.args.get("is_active"), "is_active")
    svc = current_app.extensions["section_service"]
    rows = svc.list_sections(
        g.erp_identity.school_id,
        class_id=request.args.get("class_id"),
        is_active=is_active,
        include_teacher=_can_view_all_assignments(),
        limit=limit,
        offset=offset,
    )
    return success_response(
        data={"sections": rows, "limit": limit, "offset": offset},
        message="Sections retrieved",
        status_code=200,
    )


@academics_bp.route("/sections", methods=["POST"])
@require_permissions("academics:sections:manage", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def create_section():
    data = validate_json_body(required_fields=["class_id", "name"])
    svc = current_app.extensions["section_service"]
    created = svc.create_section(payload=data, **_actor_kwargs())
    return success_response(data={"section": created}, message="Section created", status_code=201)


@academics_bp.route("/sections/<section_id>", methods=["GET"])
@require_permissions("academics:sections:read", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def get_section(section_id: str):
    svc = current_app.extensions["section_service"]
    row = svc.get_section(
        school_id=g.erp_identity.school_id,
        section_id=section_id,
        include_teacher=_can_view_all_assignments(),
    )
    return success_response(data={"section": row}, message="Section retrieved", status_code=200)


@academics_bp.route("/sections/<section_id>", methods=["PATCH"])
@require_permissions("academics:sections:manage", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def update_section(section_id: str):
    data = validate_json_body()
    svc = current_app.extensions["section_service"]
    updated = svc.update_section(section_id=section_id, payload=data, **_actor_kwargs())
    return success_response(data={"section": updated}, message="Section updated", status_code=200)


# ---------------------------------------------------------------------------
# STEP 6D: Subjects
# ---------------------------------------------------------------------------
@academics_bp.route("/subjects", methods=["GET"])
@require_permissions("academics:subjects:read", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def list_subjects():
    limit, offset = _parse_pagination()
    is_active = _parse_optional_bool(request.args.get("is_active"), "is_active")
    svc = current_app.extensions["subject_service"]
    rows = svc.list_subjects(
        g.erp_identity.school_id,
        subject_type=request.args.get("subject_type"),
        is_active=is_active,
        limit=limit,
        offset=offset,
    )
    return success_response(
        data={"subjects": rows, "limit": limit, "offset": offset},
        message="Subjects retrieved",
        status_code=200,
    )


@academics_bp.route("/subjects", methods=["POST"])
@require_permissions("academics:subjects:manage", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def create_subject():
    data = validate_json_body(required_fields=["subject_code", "name"])
    svc = current_app.extensions["subject_service"]
    created = svc.create_subject(payload=data, **_actor_kwargs())
    return success_response(data={"subject": created}, message="Subject created", status_code=201)


@academics_bp.route("/subjects/<subject_id>", methods=["GET"])
@require_permissions("academics:subjects:read", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def get_subject(subject_id: str):
    svc = current_app.extensions["subject_service"]
    row = svc.get_subject(school_id=g.erp_identity.school_id, subject_id=subject_id)
    return success_response(data={"subject": row}, message="Subject retrieved", status_code=200)


@academics_bp.route("/subjects/<subject_id>", methods=["PATCH"])
@require_permissions("academics:subjects:manage", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def update_subject(subject_id: str):
    data = validate_json_body()
    svc = current_app.extensions["subject_service"]
    updated = svc.update_subject(subject_id=subject_id, payload=data, **_actor_kwargs())
    return success_response(data={"subject": updated}, message="Subject updated", status_code=200)


# ---------------------------------------------------------------------------
# STEP 6E: Class-Subject Mappings (class_subjects)
# ---------------------------------------------------------------------------
@academics_bp.route("/class-subjects", methods=["GET"])
@require_permissions("academics:classes:read", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def list_class_subjects():
    limit, offset = _parse_pagination()
    svc = current_app.extensions["academic_mapping_service"]
    rows = svc.list_mappings(
        g.erp_identity.school_id,
        academic_year_id=request.args.get("academic_year_id"),
        class_id=request.args.get("class_id"),
        section_id=request.args.get("section_id"),
        subject_id=request.args.get("subject_id"),
        include_teacher=_can_view_all_assignments(),
        limit=limit,
        offset=offset,
    )
    return success_response(
        data={"mappings": rows, "limit": limit, "offset": offset},
        message="Class-subject mappings retrieved",
        status_code=200,
    )


@academics_bp.route("/class-subjects", methods=["POST"])
@require_permissions("academics:classes:manage", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def create_class_subject():
    data = validate_json_body(required_fields=["academic_year_id", "class_id", "subject_id"])
    svc = current_app.extensions["academic_mapping_service"]
    created = svc.create_mapping(payload=data, **_actor_kwargs())
    return success_response(data={"mapping": created}, message="Class-subject mapping created", status_code=201)


@academics_bp.route("/class-subjects/<mapping_id>", methods=["PATCH"])
@require_permissions("academics:classes:manage", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def update_class_subject(mapping_id: str):
    data = validate_json_body()
    svc = current_app.extensions["academic_mapping_service"]
    updated = svc.update_mapping(mapping_id=mapping_id, payload=data, **_actor_kwargs())
    return success_response(data={"mapping": updated}, message="Class-subject mapping updated", status_code=200)


# ---------------------------------------------------------------------------
# STEP 6F: Teacher Assignments (sections.class_teacher_id + class_subjects.teacher_id)
# ---------------------------------------------------------------------------
@academics_bp.route("/teacher-assignments", methods=["GET"])
@require_permissions("academics:assignments:read", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def list_teacher_assignments():
    limit, offset = _parse_pagination()
    include_history = bool(_parse_optional_bool(request.args.get("include_history"), "include_history"))
    svc = current_app.extensions["teacher_assignment_service"]
    data = svc.list_assignments(
        g.erp_identity.school_id,
        assignment_type=request.args.get("assignment_type"),
        academic_year_id=request.args.get("academic_year_id"),
        class_id=request.args.get("class_id"),
        section_id=request.args.get("section_id"),
        subject_id=request.args.get("subject_id"),
        teacher_id=request.args.get("teacher_id"),
        status=request.args.get("status"),
        include_history=include_history,
        limit=limit,
        offset=offset,
    )
    return success_response(
        data={**data, "limit": limit, "offset": offset},
        message="Teacher assignments retrieved",
        status_code=200,
    )


@academics_bp.route("/teacher-assignments/me", methods=["GET"])
@require_permissions("academics:assignments:read_own", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def list_my_teacher_assignments():
    limit, offset = _parse_pagination()
    include_history = bool(_parse_optional_bool(request.args.get("include_history"), "include_history"))
    svc = current_app.extensions["teacher_assignment_service"]
    data = svc.list_assignments(
        g.erp_identity.school_id,
        assignment_type=request.args.get("assignment_type"),
        academic_year_id=request.args.get("academic_year_id"),
        class_id=request.args.get("class_id"),
        section_id=request.args.get("section_id"),
        subject_id=request.args.get("subject_id"),
        teacher_id=g.erp_identity.user_id,
        status=request.args.get("status"),
        include_history=include_history,
        limit=limit,
        offset=offset,
    )
    return success_response(
        data={**data, "limit": limit, "offset": offset},
        message="Authenticated teacher assignments retrieved",
        status_code=200,
    )


@academics_bp.route("/teacher-assignments/reconciliation", methods=["GET"])
@require_permissions("academics:assignments:read", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def list_teacher_reconciliation_candidates():
    svc = current_app.extensions["teacher_assignment_service"]
    rows = svc.list_reconciliation_candidates(g.erp_identity.school_id)
    return success_response(
        data={"unreconciled_sections": rows, "count": len(rows)},
        message="Legacy class teacher reconciliation candidates retrieved",
        status_code=200,
    )


@academics_bp.route("/teacher-assignments", methods=["POST"])
@require_permissions("academics:assignments:manage", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def create_teacher_assignment():
    data = validate_json_body(required_fields=["assignment_type", "teacher_id"])
    svc = current_app.extensions["teacher_assignment_service"]
    created = svc.assign_teacher(payload=data, **_actor_kwargs())
    return success_response(data={"assignment": created}, message="Teacher assigned", status_code=201)


@academics_bp.route("/teacher-assignments/<assignment_id>", methods=["PATCH"])
@require_permissions("academics:assignments:manage", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def update_teacher_assignment(assignment_id: str):
    data = validate_json_body()
    svc = current_app.extensions["teacher_assignment_service"]
    updated = svc.update_or_end_assignment(assignment_id=assignment_id, payload=data, **_actor_kwargs())
    return success_response(data={"assignment": updated}, message="Teacher assignment updated", status_code=200)


# ---------------------------------------------------------------------------
# STEP 6G: Academic Configuration Snapshot
# ---------------------------------------------------------------------------
@academics_bp.route("/configuration", methods=["GET"])
@require_permissions("academics:configuration:read", scope="school")
@require_entitlement("SCHOOL", domain_scope="ERP")
def get_academic_configuration():
    svc = current_app.extensions["academic_configuration_service"]
    config = svc.get_configuration(
        school_id=g.erp_identity.school_id,
        actor_id=g.erp_identity.user_id,
        actor_role=g.erp_identity.role,
        academic_year_id=request.args.get("academic_year_id"),
    )
    return success_response(data=config, message="Academic configuration retrieved", status_code=200)

