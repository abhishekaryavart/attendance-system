"""Step 12 Centralized Reports Hub API Blueprint under /api/erp/reports."""

from __future__ import annotations

from flask import Blueprint, current_app, g, make_response, request

from app.api._request_helpers import parse_api_pagination
from app.auth.decorators import require_entitlement, require_permissions
from app.utils.responses import success_response
from app.version import API_PREFIX

reports_bp = Blueprint("erp_reports", __name__, url_prefix=f"{API_PREFIX}/reports")


def _no_store_response(data: dict, message: str, *, status_code: int = 200):
    resp = make_response(success_response(data=data, message=message, status_code=status_code))
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@reports_bp.route("/catalog", methods=["GET"])
@require_permissions("reports:hub:read", scope="school")
@require_entitlement("REPORTS", domain_scope="ERP")
def get_reports_catalog():
    ident = g.erp_identity
    svc = current_app.extensions["centralized_report_service"]
    data = svc.get_catalog(school_id=ident.school_id, actor_role=ident.role)
    return _no_store_response(data, "Centralized report catalog retrieved")


@reports_bp.route("/<report_key>", methods=["GET"])
@require_permissions("reports:hub:read", scope="school")
@require_entitlement("REPORTS", domain_scope="ERP")
def execute_centralized_report(report_key: str):
    limit, offset = parse_api_pagination()
    ident = g.erp_identity
    svc = current_app.extensions["centralized_report_service"]
    data = svc.run_report(
        school_id=ident.school_id,
        actor_id=ident.user_id,
        actor_role=ident.role,
        report_key=report_key,
        params=dict(request.args),
        limit=limit,
        offset=offset,
    )
    return _no_store_response(data, "Report generated")
