"""Student Profiles, Documents, Bulk Import, Promotion & Lifecycle API endpoints."""

from __future__ import annotations

import io

from flask import Blueprint, current_app, g, make_response, request, send_file

from app.api._request_helpers import (
    actor_context_kwargs,
    parse_api_pagination,
    parse_optional_bool_param,
    read_multipart_upload,
)
from app.auth.decorators import (
    enforce_tenant_school_scope,
    require_entitlement,
    require_erp_auth,
    require_permissions,
)
from app.auth.permissions import authorize_permissions, get_permissions_for_role
from app.utils.exceptions import ValidationError
from app.utils.responses import success_response
from app.utils.validators import validate_json_body
from app.version import API_PREFIX

students_bp = Blueprint("erp_students", __name__, url_prefix=f"{API_PREFIX}/students")
files_bp = Blueprint("erp_files", __name__, url_prefix=f"{API_PREFIX}/files")


# ---------------------------------------------------------------------------
# Student Profiles & History
# ---------------------------------------------------------------------------
@students_bp.route("", methods=["GET"])
@require_permissions("students:read", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def list_students():
    limit, offset = parse_api_pagination()
    ident = g.erp_identity
    svc = current_app.extensions["student_service"]
    rows = svc.list_students(
        ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        status=request.args.get("status"),
        search=request.args.get("search"),
        academic_year_id=request.args.get("academic_year_id"),
        class_id=request.args.get("class_id"),
        section_id=request.args.get("section_id"),
        guardian_id=request.args.get("guardian_id"),
        sort_by=request.args.get("sort_by", "created_at"),
        sort_dir=request.args.get("sort_dir", "desc"),
        limit=limit,
        offset=offset,
    )
    return success_response(
        data={"students": rows, "limit": limit, "offset": offset},
        message="Students retrieved",
        status_code=200,
    )


@students_bp.route("/<student_id>", methods=["GET"])
@require_permissions("students:read", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def get_student(student_id: str):
    ident = g.erp_identity
    svc = current_app.extensions["student_service"]
    row = svc.get_student(
        school_id=ident.school_id,
        student_id=student_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        academic_year_id=request.args.get("academic_year_id"),
    )
    return success_response(data=row, message="Student profile retrieved", status_code=200)


@students_bp.route("/<student_id>", methods=["PATCH"])
@require_permissions("students:update", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def update_student(student_id: str):
    data = validate_json_body()
    svc = current_app.extensions["student_service"]
    updated = svc.update_student_profile(
        student_id=student_id,
        payload=data,
        **actor_context_kwargs(),
    )
    return success_response(data={"student": updated}, message="Student profile updated", status_code=200)


@students_bp.route("/<student_id>/identifiers", methods=["GET"])
@require_permissions("students:identifiers:read", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def get_student_identifiers(student_id: str):
    svc = current_app.extensions["student_service"]
    result = svc.get_restricted_identifiers(
        student_id=student_id,
        **actor_context_kwargs(),
    )
    return success_response(data={"identifiers": result}, message="Student identifiers retrieved", status_code=200)


@students_bp.route("/<student_id>/identifiers", methods=["PATCH"])
@require_permissions("students:identifiers:manage", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def update_student_identifiers(student_id: str):
    data = validate_json_body()
    svc = current_app.extensions["student_service"]
    result = svc.update_restricted_identifiers(
        student_id=student_id,
        payload=data,
        **actor_context_kwargs(),
    )
    return success_response(data={"identifiers": result}, message="Student identifiers updated", status_code=200)


@students_bp.route("/<student_id>/medical-profile", methods=["GET"])
@require_permissions("students:medical:read", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def get_student_medical_profile(student_id: str):
    med_svc = current_app.extensions["medical_profile_service"]
    result = med_svc.get_student_medical_profile(
        student_id=student_id,
        **actor_context_kwargs(),
    )
    return success_response(data={"medical_profile": result}, message="Student medical profile retrieved", status_code=200)


@students_bp.route("/<student_id>/medical-profile", methods=["PUT"])
@require_permissions("students:medical:manage", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def upsert_student_medical_profile(student_id: str):
    data = validate_json_body()
    med_svc = current_app.extensions["medical_profile_service"]
    result = med_svc.upsert_student_medical_profile(
        student_id=student_id,
        payload=data,
        **actor_context_kwargs(),
    )
    return success_response(data={"medical_profile": result}, message="Student medical profile updated", status_code=200)


@students_bp.route("/<student_id>/enrollments", methods=["GET"])
@require_permissions("students:enrollments:read", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def list_student_enrollments(student_id: str):
    limit, offset = parse_api_pagination()
    current_only = bool(parse_optional_bool_param(request.args.get("current_only"), "current_only"))
    ident = g.erp_identity
    svc = current_app.extensions["enrollment_service"]
    rows = svc.list_student_enrollments(
        school_id=ident.school_id,
        student_id=student_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        academic_year_id=request.args.get("academic_year_id"),
        current_only=current_only,
        limit=limit,
        offset=offset,
    )
    return success_response(
        data={"enrollments": rows, "limit": limit, "offset": offset},
        message="Student enrollments retrieved",
        status_code=200,
    )


# ---------------------------------------------------------------------------
# Student Guardian Links & Siblings
# ---------------------------------------------------------------------------
@students_bp.route("/<student_id>/guardians", methods=["GET"])
@require_permissions("students:guardians:read", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def list_student_guardians(student_id: str):
    include_history = bool(parse_optional_bool_param(request.args.get("include_history"), "include_history"))
    ident = g.erp_identity
    svc = current_app.extensions["guardian_service"]
    rows = svc.list_student_guardians(
        school_id=ident.school_id,
        student_id=student_id,
        include_history=include_history,
        actor_role=ident.role,
    )
    return success_response(data={"guardians": rows}, message="Student guardians retrieved", status_code=200)


@students_bp.route("/<student_id>/guardians", methods=["POST"])
@require_permissions("students:guardians:manage", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def link_student_guardian(student_id: str):
    data = validate_json_body(required_fields=["guardian_id", "relationship"])
    svc = current_app.extensions["guardian_service"]
    created = svc.link_guardian_to_student(
        student_id=student_id,
        payload=data,
        **actor_context_kwargs(),
    )
    return success_response(data={"guardian_link": created}, message="Guardian linked to student", status_code=201)


@students_bp.route("/<student_id>/guardians/<link_id>", methods=["PATCH"])
@require_permissions("students:guardians:manage", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def update_student_guardian_link(student_id: str, link_id: str):
    data = validate_json_body()
    svc = current_app.extensions["guardian_service"]
    updated = svc.update_or_end_student_guardian(
        student_id=student_id,
        link_id=link_id,
        payload=data,
        **actor_context_kwargs(),
    )
    return success_response(data={"guardian_link": updated}, message="Student guardian link updated", status_code=200)


@students_bp.route("/<student_id>/siblings", methods=["GET"])
@require_permissions("students:guardians:read", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def list_student_siblings(student_id: str):
    svc = current_app.extensions["guardian_service"]
    rows = svc.list_siblings(school_id=g.erp_identity.school_id, student_id=student_id)
    return success_response(data={"siblings": rows}, message="Student siblings retrieved", status_code=200)


# ---------------------------------------------------------------------------
# Private Student Photos & Documents + Secure File Download
# ---------------------------------------------------------------------------
@students_bp.route("/<student_id>/documents", methods=["GET"])
@require_permissions("files:read", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
@require_entitlement("FILES", domain_scope="ERP")
def list_student_documents(student_id: str):
    limit, offset = parse_api_pagination()
    file_svc = current_app.extensions["file_storage_service"]
    include_adm = str(request.args.get("include_admission", "true")).strip().lower() != "false"
    rows = file_svc.list_student_documents_with_admission(
        school_id=g.erp_identity.school_id,
        student_id=student_id,
        category=request.args.get("category"),
        include_admission=include_adm,
        limit=limit,
        offset=offset,
    )
    return success_response(
        data={"documents": rows, "limit": limit, "offset": offset},
        message="Student documents retrieved",
        status_code=200,
    )


@students_bp.route("/<student_id>/documents", methods=["POST"])
@require_permissions("students:documents:manage", "files:upload", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
@require_entitlement("FILES", domain_scope="ERP")
def upload_student_document(student_id: str):
    cfg = current_app.extensions["erp_config"]
    category = (request.form.get("category") or "DOCUMENT").strip().upper()
    set_photo = (request.form.get("set_as_student_photo") or "").strip().lower() == "true" or category == "PHOTO"
    max_bytes = cfg.ERP_PHOTO_MAX_BYTES if category == "PHOTO" else cfg.ERP_DOCUMENT_MAX_BYTES
    orig_name, raw_bytes = read_multipart_upload("file", max_bytes=max_bytes)

    file_svc = current_app.extensions["file_storage_service"]
    uploaded = file_svc.upload_student_file(
        owner_entity_type="STUDENT",
        owner_entity_id=student_id,
        category=category,
        original_filename=orig_name,
        raw_bytes=raw_bytes,
        set_as_student_photo=set_photo,
        **actor_context_kwargs(),
    )
    return success_response(data={"document": uploaded}, message="Student file uploaded", status_code=201)


@students_bp.route("/<student_id>/photo", methods=["POST"])
@require_permissions("students:documents:manage", "files:upload", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
@require_entitlement("FILES", domain_scope="ERP")
def upload_student_photo(student_id: str):
    cfg = current_app.extensions["erp_config"]
    orig_name, raw_bytes = read_multipart_upload("file", max_bytes=cfg.ERP_PHOTO_MAX_BYTES)
    file_svc = current_app.extensions["file_storage_service"]
    uploaded = file_svc.upload_student_file(
        owner_entity_type="STUDENT",
        owner_entity_id=student_id,
        category="PHOTO",
        original_filename=orig_name,
        raw_bytes=raw_bytes,
        set_as_student_photo=True,
        **actor_context_kwargs(),
    )
    return success_response(data={"document": uploaded}, message="Student photo uploaded", status_code=201)


@files_bp.route("/<file_id>/download", methods=["GET"])
@require_erp_auth
@require_entitlement("FILES", domain_scope="ANY")
def download_private_file(file_id: str):
    enforce_tenant_school_scope(g.erp_identity)
    authorize_permissions(g.erp_identity, ["school:access:read"], scope="school")
    granted = get_permissions_for_role(g.erp_identity.role)
    file_svc = current_app.extensions["file_storage_service"]
    entitlement_svc = current_app.extensions["entitlement_service"]

    def _guard_private_file(cur, row) -> None:
        if row.owner_entity_type == "SCHOOL" and row.category == "LOGO":
            if "school:branding:read" in granted:
                entitlement_svc.assert_access(
                    school_id=g.erp_identity.school_id,
                    module_key="SCHOOL",
                    domain_scope="ANY",
                    http_method=request.method,
                )
                return

            has_invoice_perm = "billing:invoices:pdf" in granted
            has_receipt_perm = "payments:receipts:read" in granted
            if not (has_invoice_perm or has_receipt_perm):
                authorize_permissions(g.erp_identity, ["school:branding:read"], scope="school")
                return

            from app.utils.exceptions import ForbiddenError

            invoice_ent_err: ForbiddenError | None = None
            receipt_ent_err: ForbiddenError | None = None

            if has_invoice_perm:
                try:
                    entitlement_svc.assert_access(
                        school_id=g.erp_identity.school_id,
                        module_key="FILES",
                        domain_scope="ERP",
                        http_method=request.method,
                    )
                    entitlement_svc.assert_access(
                        school_id=g.erp_identity.school_id,
                        module_key="BILLING",
                        feature_key="PDF_INVOICE",
                        domain_scope="ERP",
                        http_method=request.method,
                    )
                    cur.execute(
                        """
                        SELECT EXISTS (
                            SELECT 1 FROM school_branding_settings
                            WHERE school_id = %s AND logo_file_id = %s
                        ) OR EXISTS (
                            SELECT 1 FROM fee_invoices
                            WHERE school_id = %s
                              AND (
                                  branding_snapshot -> 'branding' ->> 'logo_file_id' = %s
                                  OR branding_snapshot #>> '{branding,logo,id}' = %s
                              )
                        );
                        """,
                        (row.school_id, row.id, row.school_id, row.id, row.id),
                    )
                    if bool((cur.fetchone() or [False])[0]):
                        return
                except ForbiddenError as exc:
                    invoice_ent_err = exc

            if has_receipt_perm:
                try:
                    entitlement_svc.assert_access(
                        school_id=g.erp_identity.school_id,
                        module_key="FILES",
                        domain_scope="ERP",
                        http_method=request.method,
                    )
                    entitlement_svc.assert_access(
                        school_id=g.erp_identity.school_id,
                        module_key="PAYMENTS",
                        feature_key="PDF_RECEIPT",
                        domain_scope="ERP",
                        http_method=request.method,
                    )
                    is_cashier = g.erp_identity.role.strip().upper() == "CASHIER"
                    cur.execute(
                        """
                        SELECT EXISTS (
                            SELECT 1
                            FROM receipts r
                            JOIN payments p
                              ON p.school_id = r.school_id
                             AND p.id = r.payment_id
                            WHERE r.school_id = %s
                              AND (
                                  r.branding_snapshot -> 'branding' ->> 'logo_file_id' = %s
                                  OR r.branding_snapshot #>> '{branding,logo,id}' = %s
                              )
                              AND (
                                  %s
                                  OR (p.collected_by = %s AND p.collected_by_role = 'CASHIER')
                              )
                        );
                        """,
                        (row.school_id, row.id, row.id, not is_cashier, g.erp_identity.user_id),
                    )
                    if bool((cur.fetchone() or [False])[0]):
                        return
                except ForbiddenError as exc:
                    receipt_ent_err = exc

            if receipt_ent_err is not None:
                raise receipt_ent_err
            if invoice_ent_err is not None:
                raise invoice_ent_err
            raise ForbiddenError(
                "Logo access is restricted to authorized invoice or receipt school logos.",
                error_code="PERMISSION_DENIED",
            )

        if row.owner_entity_type == "SCHOOL" and row.category in (
            "PRINCIPAL_SIGNATURE",
            "AUTHORIZED_SIGNATURE",
            "SCHOOL_STAMP",
        ):
            authorize_permissions(g.erp_identity, ["files:read", "school:signatories:manage"], scope="school")
            entitlement_svc.assert_access(
                school_id=g.erp_identity.school_id,
                module_key="SCHOOL",
                domain_scope="ANY",
                http_method=request.method,
            )
            return

        if row.owner_entity_type == "SCHOOL":
            authorize_permissions(g.erp_identity, ["files:read", "school:settings:read"], scope="school")
            entitlement_svc.assert_access(
                school_id=g.erp_identity.school_id,
                module_key="FILES",
                domain_scope="ERP",
                http_method=request.method,
            )
            entitlement_svc.assert_access(
                school_id=g.erp_identity.school_id,
                module_key="SCHOOL",
                domain_scope="ERP",
                http_method=request.method,
            )
            return

        authorize_permissions(g.erp_identity, ["files:read"], scope="school")
        owner_mod_map = {
            "ADMISSION": "ADMISSION",
            "INVOICE": "BILLING",
        }
        required_owner_mod = owner_mod_map.get(row.owner_entity_type, "STUDENTS")
        required_feature = "PDF_INVOICE" if row.owner_entity_type == "INVOICE" and row.category == "INVOICE_PDF" else None
        entitlement_svc.assert_access(
            school_id=g.erp_identity.school_id,
            module_key="FILES",
            domain_scope="ERP",
            http_method=request.method,
        )
        entitlement_svc.assert_access(
            school_id=g.erp_identity.school_id,
            module_key=required_owner_mod,
            feature_key=required_feature,
            domain_scope="ERP",
            http_method=request.method,
        )

    row, abs_path = file_svc.get_file_for_download(
        file_id=file_id,
        access_guard=_guard_private_file,
        **actor_context_kwargs(),
    )
    resp = make_response(
        send_file(
            abs_path,
            mimetype=row.mime_type,
            as_attachment=True,
            download_name=row.original_filename,
            max_age=0,
        )
    )
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Cache-Control"] = "private, no-store"
    return resp


# ---------------------------------------------------------------------------
# Bulk Student Import (Two-Phase Preview & Confirm)
# ---------------------------------------------------------------------------
@students_bp.route("/import/template", methods=["GET"])
@require_permissions("students:import:preview", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def download_import_template():
    fmt = (request.args.get("format") or "csv").strip().lower()
    svc = current_app.extensions["student_import_service"]
    payload_bytes, mime_type, filename = svc.build_template(fmt)
    resp = make_response(
        send_file(
            io.BytesIO(payload_bytes),
            mimetype=mime_type,
            as_attachment=True,
            download_name=filename,
            max_age=0,
        )
    )
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Cache-Control"] = "private, no-store"
    return resp


@students_bp.route("/import/preview", methods=["POST"])
@require_permissions("students:import:preview", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def preview_student_import():
    import json as _json

    cfg = current_app.extensions["erp_config"]
    orig_name, raw_bytes = read_multipart_upload("file", max_bytes=cfg.ERP_IMPORT_MAX_BYTES)
    default_ay = (request.form.get("default_academic_year_id") or "").strip() or None
    default_cls = (request.form.get("default_class_id") or "").strip() or None
    class_map = None
    session_map = None
    raw_cls_map = (request.form.get("class_mapping_json") or "").strip()
    if raw_cls_map:
        try:
            class_map = _json.loads(raw_cls_map)
        except Exception as exc:
            raise ValidationError("class_mapping_json must be valid JSON.") from exc
    raw_sess_map = (request.form.get("session_mapping_json") or "").strip()
    if raw_sess_map:
        try:
            session_map = _json.loads(raw_sess_map)
        except Exception as exc:
            raise ValidationError("session_mapping_json must be valid JSON.") from exc

    svc = current_app.extensions["student_import_service"]
    result = svc.preview_import(
        filename=orig_name or "import.csv",
        raw_bytes=raw_bytes,
        default_academic_year_id=default_ay,
        default_class_id=default_cls,
        class_mapping=class_map,
        session_mapping=session_map,
        **actor_context_kwargs(),
    )
    return success_response(data=result, message="Student import preview generated", status_code=201)


@students_bp.route("/import/execute", methods=["POST"])
@require_permissions("students:import:execute", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def execute_student_import():
    data = validate_json_body(required_fields=["batch_id", "preview_hash"])
    svc = current_app.extensions["student_import_service"]
    result = svc.execute_import(
        batch_id=data["batch_id"],
        preview_hash=data["preview_hash"],
        idempotency_key=data.get("idempotency_key"),
        allow_partial=bool(data.get("allow_partial", False)),
        **actor_context_kwargs(),
    )
    return success_response(data=result, message="Student import executed", status_code=200)


@students_bp.route("/import/<batch_id>", methods=["GET"])
@require_permissions("students:import:preview", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def get_import_batch(batch_id: str):
    svc = current_app.extensions["student_import_service"]
    summary = svc.get_batch_summary(school_id=g.erp_identity.school_id, batch_id=batch_id)
    return success_response(data=summary, message="Import batch retrieved", status_code=200)


@students_bp.route("/import/<batch_id>/errors", methods=["GET"])
@require_permissions("students:import:preview", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def download_import_errors(batch_id: str):
    svc = current_app.extensions["student_import_service"]
    csv_bytes, filename = svc.export_error_report_csv(
        school_id=g.erp_identity.school_id,
        batch_id=batch_id,
    )
    resp = make_response(
        send_file(
            io.BytesIO(csv_bytes),
            mimetype="text/csv",
            as_attachment=True,
            download_name=filename,
            max_age=0,
        )
    )
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Cache-Control"] = "private, no-store"
    return resp


# ---------------------------------------------------------------------------
# Promotion, Closed-Session Option-A Rollover & Student Exit Lifecycle
# ---------------------------------------------------------------------------
@students_bp.route("/promotion/preview", methods=["POST"])
@require_permissions("students:promotion:preview", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def preview_student_promotion():
    data = validate_json_body(required_fields=["items"])
    svc = current_app.extensions["student_promotion_service"]
    result = svc.preview_promotion(payload=data, **actor_context_kwargs())
    return success_response(data=result, message="Student promotion preview generated", status_code=200)


@students_bp.route("/promotion/execute", methods=["POST"])
@require_permissions("students:promotion:execute", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def execute_student_promotion():
    data = validate_json_body(required_fields=["preview_token", "items"])
    svc = current_app.extensions["student_promotion_service"]
    result = svc.execute_promotion(payload=data, **actor_context_kwargs())
    return success_response(data=result, message="Student promotion executed", status_code=200)


@students_bp.route("/<student_id>/promotion-history", methods=["GET"])
@require_permissions("students:read", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def get_student_promotion_history(student_id: str):
    ident = g.erp_identity
    svc = current_app.extensions["student_service"]
    history = svc.get_promotion_and_lifecycle_history(
        school_id=ident.school_id,
        student_id=student_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
    )
    return success_response(data=history, message="Student promotion and lifecycle history retrieved", status_code=200)


def _lifecycle_endpoint(student_id: str, operation: str, message: str):
    data = validate_json_body(required_fields=["reason"])
    svc = current_app.extensions["student_service"]
    result = svc.transition_lifecycle(
        student_id=student_id,
        operation=operation,
        payload=data,
        **actor_context_kwargs(),
    )
    return success_response(data={"student": result}, message=message, status_code=200)


@students_bp.route("/<student_id>/transfer", methods=["POST"])
@require_permissions("students:lifecycle:manage", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def transfer_student(student_id: str):
    return _lifecycle_endpoint(student_id, "TRANSFER", "Student transferred out (TC issued)")


@students_bp.route("/<student_id>/withdraw", methods=["POST"])
@require_permissions("students:lifecycle:manage", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def withdraw_student(student_id: str):
    return _lifecycle_endpoint(student_id, "WITHDRAW", "Student withdrawn/dropped")


@students_bp.route("/<student_id>/graduate", methods=["POST"])
@require_permissions("students:lifecycle:manage", scope="school")
@require_entitlement("STUDENTS", domain_scope="ERP")
def graduate_student(student_id: str):
    return _lifecycle_endpoint(student_id, "GRADUATE", "Student graduated/passed out")
