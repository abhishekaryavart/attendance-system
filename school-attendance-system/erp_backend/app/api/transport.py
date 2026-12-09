"""Step 11 Transport Management API Blueprint under /api/erp/transport."""

from __future__ import annotations

from flask import Blueprint, current_app, g, make_response, request

from app.api._request_helpers import actor_context_kwargs, parse_api_pagination
from app.auth.decorators import require_entitlement, require_permissions
from app.utils.responses import success_response
from app.utils.validators import validate_json_body
from app.version import API_PREFIX

transport_bp = Blueprint("erp_transport", __name__, url_prefix=f"{API_PREFIX}/transport")


def _no_store_response(data: dict, message: str, *, status_code: int = 200):
    resp = make_response(success_response(data=data, message=message, status_code=status_code))
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


# ---------------------------------------------------------------------------
# Vehicles & Drivers
# ---------------------------------------------------------------------------

@transport_bp.route("/vehicles", methods=["GET"])
@require_permissions("transport:routes:read", scope="school")
@require_entitlement("TRANSPORT", domain_scope="ERP")
def list_vehicles():
    limit, offset = parse_api_pagination()
    svc = current_app.extensions["transport_service"]
    data = svc.list_vehicles(
        school_id=g.erp_identity.school_id,
        status=request.args.get("status"),
        vehicle_type=request.args.get("vehicle_type"),
        limit=limit,
        offset=offset,
    )
    return _no_store_response(data, "Vehicles retrieved")


@transport_bp.route("/vehicles", methods=["POST"])
@require_permissions("transport:routes:write", scope="school")
@require_entitlement("TRANSPORT", domain_scope="ERP")
def create_vehicle():
    body = validate_json_body(required_fields=["registration_no", "capacity"])
    svc = current_app.extensions["transport_service"]
    data = svc.create_vehicle(**actor_context_kwargs(), payload=body)
    return _no_store_response(data, "Vehicle created", status_code=201)


@transport_bp.route("/vehicles/<vehicle_id>", methods=["PATCH"])
@require_permissions("transport:routes:write", scope="school")
@require_entitlement("TRANSPORT", domain_scope="ERP")
def update_vehicle(vehicle_id: str):
    body = validate_json_body()
    svc = current_app.extensions["transport_service"]
    data = svc.update_vehicle(**actor_context_kwargs(), vehicle_id=vehicle_id, payload=body)
    return _no_store_response(data, "Vehicle updated")


# ---------------------------------------------------------------------------
# Routes & Stops
# ---------------------------------------------------------------------------

@transport_bp.route("/routes", methods=["GET"])
@require_permissions("transport:routes:read", scope="school")
@require_entitlement("TRANSPORT", domain_scope="ERP")
def list_routes():
    limit, offset = parse_api_pagination()
    svc = current_app.extensions["transport_service"]
    data = svc.list_routes(
        school_id=g.erp_identity.school_id,
        status=request.args.get("status"),
        limit=limit,
        offset=offset,
    )
    return _no_store_response(data, "Transport routes retrieved")


@transport_bp.route("/routes", methods=["POST"])
@require_permissions("transport:routes:write", scope="school")
@require_entitlement("TRANSPORT", domain_scope="ERP")
def create_route():
    body = validate_json_body(required_fields=["route_name"])
    svc = current_app.extensions["transport_service"]
    data = svc.create_route(**actor_context_kwargs(), payload=body)
    return _no_store_response(data, "Transport route created", status_code=201)


@transport_bp.route("/routes/<route_id>", methods=["GET"])
@require_permissions("transport:routes:read", scope="school")
@require_entitlement("TRANSPORT", domain_scope="ERP")
def get_route_detail(route_id: str):
    svc = current_app.extensions["transport_service"]
    data = svc.get_route_detail(school_id=g.erp_identity.school_id, route_id=route_id)
    return _no_store_response(data, "Transport route retrieved")


@transport_bp.route("/routes/<route_id>", methods=["PATCH"])
@require_permissions("transport:routes:write", scope="school")
@require_entitlement("TRANSPORT", domain_scope="ERP")
def update_route(route_id: str):
    body = validate_json_body()
    svc = current_app.extensions["transport_service"]
    data = svc.update_route(**actor_context_kwargs(), route_id=route_id, payload=body)
    return _no_store_response(data, "Transport route updated")


@transport_bp.route("/routes/<route_id>/stops", methods=["POST"])
@require_permissions("transport:routes:write", scope="school")
@require_entitlement("TRANSPORT", domain_scope="ERP")
def add_route_stop(route_id: str):
    body = validate_json_body(required_fields=["stop_name", "stop_order"])
    svc = current_app.extensions["transport_service"]
    data = svc.add_route_stop(**actor_context_kwargs(), route_id=route_id, payload=body)
    return _no_store_response(data, "Route stop added", status_code=201)


@transport_bp.route("/routes/<route_id>/stops/<stop_id>", methods=["PATCH"])
@require_permissions("transport:routes:write", scope="school")
@require_entitlement("TRANSPORT", domain_scope="ERP")
def update_route_stop(route_id: str, stop_id: str):
    body = validate_json_body()
    svc = current_app.extensions["transport_service"]
    data = svc.update_route_stop(**actor_context_kwargs(), route_id=route_id, stop_id=stop_id, payload=body)
    return _no_store_response(data, "Route stop updated")


@transport_bp.route("/routes/<route_id>/stops/<stop_id>", methods=["DELETE"])
@require_permissions("transport:routes:write", scope="school")
@require_entitlement("TRANSPORT", domain_scope="ERP")
def delete_route_stop(route_id: str, stop_id: str):
    svc = current_app.extensions["transport_service"]
    data = svc.delete_route_stop(**actor_context_kwargs(), route_id=route_id, stop_id=stop_id)
    return _no_store_response(data, "Route stop deleted")


# ---------------------------------------------------------------------------
# Student Transport Assignments
# ---------------------------------------------------------------------------

@transport_bp.route("/assignments", methods=["GET"])
@require_permissions("transport:assignments:read", scope="school")
@require_entitlement("TRANSPORT", domain_scope="ERP")
def list_assignments():
    limit, offset = parse_api_pagination()
    svc = current_app.extensions["transport_service"]
    data = svc.list_assignments(
        school_id=g.erp_identity.school_id,
        academic_year_id=request.args.get("academic_year_id"),
        route_id=request.args.get("route_id"),
        student_id=request.args.get("student_id"),
        status=request.args.get("status"),
        limit=limit,
        offset=offset,
    )
    return _no_store_response(data, "Student transport assignments retrieved")


@transport_bp.route("/assignments", methods=["POST"])
@require_permissions("transport:assignments:write", scope="school")
@require_entitlement("TRANSPORT", domain_scope="ERP")
def create_assignment():
    body = validate_json_body(required_fields=["student_id", "academic_year_id", "route_id"])
    svc = current_app.extensions["transport_service"]
    data = svc.create_assignment(**actor_context_kwargs(), payload=body)
    return _no_store_response(data, "Student transport assignment saved", status_code=201)


@transport_bp.route("/assignments/<assignment_id>", methods=["PATCH"])
@require_permissions("transport:assignments:write", scope="school")
@require_entitlement("TRANSPORT", domain_scope="ERP")
def update_assignment(assignment_id: str):
    body = validate_json_body()
    svc = current_app.extensions["transport_service"]
    data = svc.update_assignment(**actor_context_kwargs(), assignment_id=assignment_id, payload=body)
    return _no_store_response(data, "Student transport assignment updated")
