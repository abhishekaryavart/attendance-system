"""Service for Step 11 Transport Management (vehicles, routes, stops, assignments & billing sync)."""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal
from typing import Any

from app.database.pool import DatabaseManager
from app.repositories.audit_repository import AuditRepository
from app.repositories.transport_repository import TransportRepository
from app.services.id_generator import IDGenerator
from app.utils.exceptions import ConflictError, NotFoundError, ValidationError
from app.utils.timezone import school_today_date
from app.utils.validators import parse_decimal_amount, parse_positive_int, parse_uuid, require_non_empty_str

VALID_VEHICLE_TYPES = frozenset({"BUS", "VAN", "MINIBUS", "OTHER"})
VALID_VEHICLE_STATUSES = frozenset({"ACTIVE", "MAINTENANCE", "INACTIVE"})
VALID_ROUTE_STATUSES = frozenset({"ACTIVE", "INACTIVE"})
VALID_ASSIGNMENT_STATUSES = frozenset({"ACTIVE", "PAUSED", "CANCELLED"})


def _parse_iso_date(raw: Any, field_name: str, *, required: bool = False) -> date | None:
    if raw is None or raw == "":
        if required:
            raise ValidationError(f"Field '{field_name}' is required.")
        return None
    if isinstance(raw, date):
        return raw
    if not isinstance(raw, str):
        raise ValidationError(f"Field '{field_name}' must be an ISO YYYY-MM-DD date string.")
    try:
        return date.fromisoformat(raw.strip())
    except ValueError as exc:
        raise ValidationError(f"Field '{field_name}' must be a valid YYYY-MM-DD date.") from exc


def _parse_hhmm_time(raw: Any, field_name: str) -> time | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, time):
        return raw
    if not isinstance(raw, str):
        raise ValidationError(f"Field '{field_name}' must be HH:MM time string.")
    cleaned = raw.strip()
    for fmt in ("%H:%M", "%H:%M:%S"):
        try:
            parts = [int(p) for p in cleaned.split(":")]
            if fmt == "%H:%M" and len(parts) == 2:
                return time(hour=parts[0], minute=parts[1])
            if fmt == "%H:%M:%S" and len(parts) == 3:
                return time(hour=parts[0], minute=parts[1], second=parts[2])
        except ValueError:
            pass
    raise ValidationError(f"Field '{field_name}' must be formatted as HH:MM or HH:MM:SS.")


def _parse_optional_str(raw: Any, field_name: str, *, max_length: int = 200) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValidationError(f"Field '{field_name}' must be a string.")
    cleaned = raw.strip()
    if not cleaned:
        return None
    if len(cleaned) > max_length:
        raise ValidationError(f"Field '{field_name}' exceeds maximum length of {max_length}.")
    return cleaned


class TransportService:
    """Simplified Phase 1 transport operations with student_fee_assignments billing sync."""

    def __init__(
        self,
        *,
        db: DatabaseManager,
        id_generator: IDGenerator,
        repo: TransportRepository | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._id_generator = id_generator
        self._repo = repo or TransportRepository()
        self._audit_repo = audit_repo or AuditRepository()

    # ------------------------------------------------------------------
    # Vehicles
    # ------------------------------------------------------------------

    def list_vehicles(
        self,
        *,
        school_id: str,
        status: str | None = None,
        vehicle_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        clean_status = status.strip().upper() if status and status.strip() else None
        if clean_status and clean_status not in VALID_VEHICLE_STATUSES:
            raise ValidationError("Invalid vehicle status filter.")
        clean_type = vehicle_type.strip().upper() if vehicle_type and vehicle_type.strip() else None
        if clean_type and clean_type not in VALID_VEHICLE_TYPES:
            raise ValidationError("Invalid vehicle_type filter.")

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                rows = self._repo.list_vehicles(
                    cur,
                    school_id,
                    status=clean_status,
                    vehicle_type=clean_type,
                    limit=limit,
                    offset=offset,
                )
        return {"vehicles": [r.to_dict() for r in rows], "count": len(rows)}

    def create_vehicle(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        reg_no = require_non_empty_str(payload.get("registration_no"), "registration_no", max_length=40).upper()
        vehicle_type = require_non_empty_str(payload.get("vehicle_type") or "BUS", "vehicle_type", max_length=30).upper()
        if vehicle_type not in VALID_VEHICLE_TYPES:
            raise ValidationError("vehicle_type must be one of BUS, VAN, MINIBUS, OTHER.")
        capacity = parse_positive_int(payload.get("capacity"), "capacity", minimum=1, maximum=120)
        status = require_non_empty_str(payload.get("status") or "ACTIVE", "status", max_length=20).upper()
        if status not in VALID_VEHICLE_STATUSES:
            raise ValidationError("status must be ACTIVE, MAINTENANCE, or INACTIVE.")

        driver_name = _parse_optional_str(payload.get("driver_name"), "driver_name", max_length=150)
        driver_phone = _parse_optional_str(payload.get("driver_phone"), "driver_phone", max_length=20)
        helper_name = _parse_optional_str(payload.get("helper_name"), "helper_name", max_length=150)
        helper_phone = _parse_optional_str(payload.get("helper_phone"), "helper_phone", max_length=20)
        explicit_code = _parse_optional_str(payload.get("vehicle_code"), "vehicle_code", max_length=40)

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                if self._repo.vehicle_registration_exists(cur, school_id, reg_no):
                    raise ConflictError(f"Vehicle with registration '{reg_no}' already exists.")
                if explicit_code:
                    vehicle_code = explicit_code.upper()
                    if self._repo.vehicle_code_exists(cur, school_id, vehicle_code):
                        raise ConflictError(f"Vehicle code '{vehicle_code}' already exists.")
                else:
                    vehicle_code = self._id_generator.next_id(cur, school_id, "VEHICLE")

                vehicle = self._repo.create_vehicle(
                    cur,
                    school_id=school_id,
                    vehicle_code=vehicle_code,
                    registration_no=reg_no,
                    vehicle_type=vehicle_type,
                    capacity=capacity,
                    driver_name=driver_name,
                    driver_phone=driver_phone,
                    helper_name=helper_name,
                    helper_phone=helper_phone,
                    status=status,
                )
                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=school_id,
                    actor_user_id=actor_id,
                    actor_user_code=actor_code,
                    actor_role=actor_role,
                    action="TRANSPORT_VEHICLE_CREATED",
                    category="TRANSPORT",
                    result="SUCCESS",
                    severity="INFO",
                    target_type="VEHICLE",
                    target_id=vehicle.id,
                    details={"vehicle_code": vehicle.vehicle_code, "registration_no": vehicle.registration_no},
                    ip_address=ip_address,
                    request_id=request_id,
                )
        return {"vehicle": vehicle.to_dict()}

    def update_vehicle(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
        vehicle_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        vid = parse_uuid(vehicle_id, "vehicle_id")
        updates: dict[str, Any] = {}
        if "registration_no" in payload and payload["registration_no"] is not None:
            updates["registration_no"] = require_non_empty_str(
                payload["registration_no"], "registration_no", max_length=40
            ).upper()
        if "vehicle_type" in payload and payload["vehicle_type"] is not None:
            vt = require_non_empty_str(payload["vehicle_type"], "vehicle_type", max_length=30).upper()
            if vt not in VALID_VEHICLE_TYPES:
                raise ValidationError("vehicle_type must be BUS, VAN, MINIBUS, or OTHER.")
            updates["vehicle_type"] = vt
        if "capacity" in payload and payload["capacity"] is not None:
            updates["capacity"] = parse_positive_int(payload["capacity"], "capacity", minimum=1, maximum=120)
        if "status" in payload and payload["status"] is not None:
            st = require_non_empty_str(payload["status"], "status", max_length=20).upper()
            if st not in VALID_VEHICLE_STATUSES:
                raise ValidationError("status must be ACTIVE, MAINTENANCE, or INACTIVE.")
            updates["status"] = st
        for fld, max_len in (
            ("driver_name", 150),
            ("driver_phone", 20),
            ("helper_name", 150),
            ("helper_phone", 20),
        ):
            if fld in payload:
                updates[fld] = _parse_optional_str(payload[fld], fld, max_length=max_len)

        if not updates:
            raise ValidationError("At least one updatable vehicle field is required.")

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                existing = self._repo.get_vehicle(cur, school_id, vid)
                if existing is None:
                    raise NotFoundError("Vehicle not found.")
                if "registration_no" in updates and self._repo.vehicle_registration_exists(
                    cur, school_id, updates["registration_no"], exclude_id=vid
                ):
                    raise ConflictError(f"Vehicle with registration '{updates['registration_no']}' already exists.")
                updated = self._repo.update_vehicle(cur, school_id=school_id, vehicle_id=vid, updates=updates)
                assert updated is not None
                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=school_id,
                    actor_user_id=actor_id,
                    actor_user_code=actor_code,
                    actor_role=actor_role,
                    action="TRANSPORT_VEHICLE_UPDATED",
                    category="TRANSPORT",
                    result="SUCCESS",
                    severity="INFO",
                    target_type="VEHICLE",
                    target_id=updated.id,
                    details={"updated_fields": sorted(updates.keys())},
                    ip_address=ip_address,
                    request_id=request_id,
                )
        return {"vehicle": updated.to_dict()}

    # ------------------------------------------------------------------
    # Routes & Stops
    # ------------------------------------------------------------------

    def list_routes(
        self,
        *,
        school_id: str,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        clean_status = status.strip().upper() if status and status.strip() else None
        if clean_status and clean_status not in VALID_ROUTE_STATUSES:
            raise ValidationError("Invalid route status filter.")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                rows = self._repo.list_routes(cur, school_id, status=clean_status, limit=limit, offset=offset)
        return {"routes": [r.to_dict() for r in rows], "count": len(rows)}

    def get_route_detail(self, *, school_id: str, route_id: str) -> dict[str, Any]:
        rid = parse_uuid(route_id, "route_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                route = self._repo.get_route(cur, school_id, rid)
                if route is None:
                    raise NotFoundError("Transport route not found.")
                stops = self._repo.list_route_stops(cur, school_id, rid)
        return {"route": route.to_dict(), "stops": [s.to_dict() for s in stops]}

    def create_route(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        route_name = require_non_empty_str(payload.get("route_name"), "route_name", max_length=150)
        vehicle_id = parse_uuid(payload["vehicle_id"], "vehicle_id") if payload.get("vehicle_id") else None
        default_fee = parse_decimal_amount(
            payload.get("default_monthly_fee", "0.00"),
            field_name="default_monthly_fee",
            allow_zero=True,
        )
        status = require_non_empty_str(payload.get("status") or "ACTIVE", "status", max_length=20).upper()
        if status not in VALID_ROUTE_STATUSES:
            raise ValidationError("status must be ACTIVE or INACTIVE.")
        explicit_code = _parse_optional_str(payload.get("route_code"), "route_code", max_length=40)

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                if vehicle_id and self._repo.get_vehicle(cur, school_id, vehicle_id) is None:
                    raise NotFoundError("Referenced vehicle not found in this school.")
                if explicit_code:
                    route_code = explicit_code.upper()
                    if self._repo.route_code_exists(cur, school_id, route_code):
                        raise ConflictError(f"Route code '{route_code}' already exists.")
                else:
                    route_code = self._id_generator.next_id(cur, school_id, "ROUTE")

                route = self._repo.create_route(
                    cur,
                    school_id=school_id,
                    route_code=route_code,
                    route_name=route_name,
                    vehicle_id=vehicle_id,
                    default_monthly_fee=default_fee,
                    status=status,
                )
                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=school_id,
                    actor_user_id=actor_id,
                    actor_user_code=actor_code,
                    actor_role=actor_role,
                    action="TRANSPORT_ROUTE_CREATED",
                    category="TRANSPORT",
                    result="SUCCESS",
                    severity="INFO",
                    target_type="ROUTE",
                    target_id=route.id,
                    details={"route_code": route.route_code, "route_name": route.route_name},
                    ip_address=ip_address,
                    request_id=request_id,
                )
        return {"route": route.to_dict()}

    def update_route(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
        route_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        rid = parse_uuid(route_id, "route_id")
        updates: dict[str, Any] = {}
        if "route_name" in payload and payload["route_name"] is not None:
            updates["route_name"] = require_non_empty_str(payload["route_name"], "route_name", max_length=150)
        if "vehicle_id" in payload:
            updates["vehicle_id"] = parse_uuid(payload["vehicle_id"], "vehicle_id") if payload["vehicle_id"] else None
        if "default_monthly_fee" in payload and payload["default_monthly_fee"] is not None:
            updates["default_monthly_fee"] = parse_decimal_amount(
                payload["default_monthly_fee"],
                field_name="default_monthly_fee",
                allow_zero=True,
            )
        if "status" in payload and payload["status"] is not None:
            st = require_non_empty_str(payload["status"], "status", max_length=20).upper()
            if st not in VALID_ROUTE_STATUSES:
                raise ValidationError("status must be ACTIVE or INACTIVE.")
            updates["status"] = st

        if not updates:
            raise ValidationError("At least one updatable route field is required.")

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                if self._repo.get_route(cur, school_id, rid) is None:
                    raise NotFoundError("Transport route not found.")
                if updates.get("vehicle_id") and self._repo.get_vehicle(cur, school_id, updates["vehicle_id"]) is None:
                    raise NotFoundError("Referenced vehicle not found in this school.")
                updated = self._repo.update_route(cur, school_id=school_id, route_id=rid, updates=updates)
                assert updated is not None
                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=school_id,
                    actor_user_id=actor_id,
                    actor_user_code=actor_code,
                    actor_role=actor_role,
                    action="TRANSPORT_ROUTE_UPDATED",
                    category="TRANSPORT",
                    result="SUCCESS",
                    severity="INFO",
                    target_type="ROUTE",
                    target_id=updated.id,
                    details={"updated_fields": sorted(updates.keys())},
                    ip_address=ip_address,
                    request_id=request_id,
                )
        return {"route": updated.to_dict()}

    def add_route_stop(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
        route_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        rid = parse_uuid(route_id, "route_id")
        stop_name = require_non_empty_str(payload.get("stop_name"), "stop_name", max_length=150)
        stop_order = parse_positive_int(payload.get("stop_order"), "stop_order", minimum=1, maximum=500)
        pickup_time = _parse_hhmm_time(payload.get("pickup_time"), "pickup_time")
        drop_time = _parse_hhmm_time(payload.get("drop_time"), "drop_time")
        monthly_fee = (
            parse_decimal_amount(payload["monthly_fee"], field_name="monthly_fee", allow_zero=True)
            if payload.get("monthly_fee") is not None
            else None
        )
        landmark = _parse_optional_str(payload.get("landmark"), "landmark", max_length=200)

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                if self._repo.get_route(cur, school_id, rid) is None:
                    raise NotFoundError("Transport route not found.")
                if self._repo.stop_order_exists(cur, school_id, rid, stop_order):
                    raise ConflictError(f"Stop order {stop_order} already exists on this route.")
                stop = self._repo.create_route_stop(
                    cur,
                    school_id=school_id,
                    route_id=rid,
                    stop_name=stop_name,
                    stop_order=stop_order,
                    pickup_time=pickup_time,
                    drop_time=drop_time,
                    monthly_fee=monthly_fee,
                    landmark=landmark,
                )
                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=school_id,
                    actor_user_id=actor_id,
                    actor_user_code=actor_code,
                    actor_role=actor_role,
                    action="TRANSPORT_STOP_ADDED",
                    category="TRANSPORT",
                    result="SUCCESS",
                    severity="INFO",
                    target_type="ROUTE",
                    target_id=rid,
                    details={"stop_id": stop.id, "stop_name": stop.stop_name, "stop_order": stop.stop_order},
                    ip_address=ip_address,
                    request_id=request_id,
                )
        return {"stop": stop.to_dict()}

    def update_route_stop(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
        route_id: str,
        stop_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        rid = parse_uuid(route_id, "route_id")
        sid = parse_uuid(stop_id, "stop_id")
        updates: dict[str, Any] = {}
        if "stop_name" in payload and payload["stop_name"] is not None:
            updates["stop_name"] = require_non_empty_str(payload["stop_name"], "stop_name", max_length=150)
        if "stop_order" in payload and payload["stop_order"] is not None:
            updates["stop_order"] = parse_positive_int(payload["stop_order"], "stop_order", minimum=1, maximum=500)
        if "pickup_time" in payload:
            updates["pickup_time"] = _parse_hhmm_time(payload["pickup_time"], "pickup_time")
        if "drop_time" in payload:
            updates["drop_time"] = _parse_hhmm_time(payload["drop_time"], "drop_time")
        if "monthly_fee" in payload:
            updates["monthly_fee"] = (
                parse_decimal_amount(payload["monthly_fee"], field_name="monthly_fee", allow_zero=True)
                if payload["monthly_fee"] is not None
                else None
            )
        if "landmark" in payload:
            updates["landmark"] = _parse_optional_str(payload["landmark"], "landmark", max_length=200)

        if not updates:
            raise ValidationError("At least one updatable stop field is required.")

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                if self._repo.get_stop(cur, school_id, sid, route_id=rid) is None:
                    raise NotFoundError("Route stop not found.")
                if "stop_order" in updates and self._repo.stop_order_exists(
                    cur, school_id, rid, updates["stop_order"], exclude_stop_id=sid
                ):
                    raise ConflictError(f"Stop order {updates['stop_order']} already exists on this route.")
                updated = self._repo.update_route_stop(
                    cur, school_id=school_id, route_id=rid, stop_id=sid, updates=updates
                )
                assert updated is not None
                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=school_id,
                    actor_user_id=actor_id,
                    actor_user_code=actor_code,
                    actor_role=actor_role,
                    action="TRANSPORT_STOP_UPDATED",
                    category="TRANSPORT",
                    result="SUCCESS",
                    severity="INFO",
                    target_type="ROUTE",
                    target_id=rid,
                    details={"stop_id": sid, "updated_fields": sorted(updates.keys())},
                    ip_address=ip_address,
                    request_id=request_id,
                )
        return {"stop": updated.to_dict()}

    def delete_route_stop(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
        route_id: str,
        stop_id: str,
    ) -> dict[str, Any]:
        rid = parse_uuid(route_id, "route_id")
        sid = parse_uuid(stop_id, "stop_id")
        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                if self._repo.get_stop(cur, school_id, sid, route_id=rid) is None:
                    raise NotFoundError("Route stop not found.")
                if self._repo.stop_has_assignments(cur, school_id, sid):
                    raise ConflictError("Cannot delete a route stop referenced by student transport assignments.")
                deleted = self._repo.delete_route_stop(cur, school_id, rid, sid)
                if not deleted:
                    raise NotFoundError("Route stop not found.")
                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=school_id,
                    actor_user_id=actor_id,
                    actor_user_code=actor_code,
                    actor_role=actor_role,
                    action="TRANSPORT_STOP_DELETED",
                    category="TRANSPORT",
                    result="SUCCESS",
                    severity="INFO",
                    target_type="ROUTE",
                    target_id=rid,
                    details={"stop_id": sid},
                    ip_address=ip_address,
                    request_id=request_id,
                )
        return {"deleted": True, "stop_id": sid}

    # ------------------------------------------------------------------
    # Student Transport Assignments
    # ------------------------------------------------------------------

    def list_assignments(
        self,
        *,
        school_id: str,
        academic_year_id: str | None = None,
        route_id: str | None = None,
        student_id: str | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        ay_id = parse_uuid(academic_year_id, "academic_year_id") if academic_year_id else None
        r_id = parse_uuid(route_id, "route_id") if route_id else None
        s_id = parse_uuid(student_id, "student_id") if student_id else None
        clean_status = status.strip().upper() if status and status.strip() else None
        if clean_status and clean_status not in VALID_ASSIGNMENT_STATUSES:
            raise ValidationError("Invalid transport assignment status filter.")

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                rows = self._repo.list_assignments(
                    cur,
                    school_id,
                    academic_year_id=ay_id,
                    route_id=r_id,
                    student_id=s_id,
                    status=clean_status,
                    limit=limit,
                    offset=offset,
                )
        return {"assignments": [r.to_dict() for r in rows], "count": len(rows)}

    def create_assignment(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        student_id = parse_uuid(payload.get("student_id"), "student_id")
        academic_year_id = parse_uuid(payload.get("academic_year_id"), "academic_year_id")
        route_id = parse_uuid(payload.get("route_id"), "route_id")
        stop_id = parse_uuid(payload["stop_id"], "stop_id") if payload.get("stop_id") else None
        fee_head_id = parse_uuid(payload["fee_head_id"], "fee_head_id") if payload.get("fee_head_id") else None
        pickup_required = bool(payload.get("pickup_required", True))
        drop_required = bool(payload.get("drop_required", True))
        if not pickup_required and not drop_required:
            raise ValidationError("At least one of pickup_required or drop_required must be true.")

        custom_fee = (
            parse_decimal_amount(payload["custom_monthly_fee"], field_name="custom_monthly_fee", allow_zero=True)
            if payload.get("custom_monthly_fee") is not None
            else None
        )
        effective_from = _parse_iso_date(payload.get("effective_from") or school_today_date(), "effective_from", required=True)
        assert effective_from is not None
        effective_to = _parse_iso_date(payload.get("effective_to"), "effective_to")
        if effective_to and effective_to < effective_from:
            raise ValidationError("effective_to cannot be before effective_from.")

        status = require_non_empty_str(payload.get("status") or "ACTIVE", "status", max_length=20).upper()
        if status not in VALID_ASSIGNMENT_STATUSES:
            raise ValidationError("status must be ACTIVE, PAUSED, or CANCELLED.")
        sync_billing = bool(payload.get("sync_billing", True))

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                if not self._repo.student_exists(cur, school_id, student_id):
                    raise NotFoundError("Student not found in this school.")
                if not self._repo.academic_year_exists(cur, school_id, academic_year_id):
                    raise NotFoundError("Academic year not found in this school.")
                route = self._repo.get_route(cur, school_id, route_id)
                if route is None or route.status != "ACTIVE":
                    raise NotFoundError("Active transport route not found in this school.")
                if stop_id and self._repo.get_stop(cur, school_id, stop_id, route_id=route_id) is None:
                    raise NotFoundError("Route stop not found on the selected route.")

                existing = self._repo.get_assignment_by_student_year(cur, school_id, student_id, academic_year_id)
                existing_cancelled_id: str | None = None
                if existing is not None:
                    if existing.status in ("ACTIVE", "PAUSED"):
                        raise ConflictError(
                            "Student already has a transport assignment for this academic year; use PATCH to update."
                        )
                    existing_cancelled_id = existing.id

                assignment = self._repo.create_or_reactivate_assignment(
                    cur,
                    school_id=school_id,
                    student_id=student_id,
                    academic_year_id=academic_year_id,
                    route_id=route_id,
                    stop_id=stop_id,
                    pickup_required=pickup_required,
                    drop_required=drop_required,
                    custom_monthly_fee=custom_fee,
                    effective_from=effective_from,
                    effective_to=effective_to,
                    status=status,
                    existing_cancelled_id=existing_cancelled_id,
                )

                billing_sync: dict[str, Any] = {"synced": False, "reason": "SKIPPED_BY_REQUEST"}
                if sync_billing:
                    billing_sync = self._repo.sync_transport_billing_assignment(
                        cur,
                        school_id=school_id,
                        assignment=assignment,
                        actor_id=actor_id,
                        fee_head_id=fee_head_id,
                    )
                    reloaded = self._repo.get_assignment(cur, school_id, assignment.id)
                    if reloaded is not None:
                        assignment = reloaded

                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=school_id,
                    actor_user_id=actor_id,
                    actor_user_code=actor_code,
                    actor_role=actor_role,
                    action="TRANSPORT_ASSIGNMENT_SAVED",
                    category="TRANSPORT",
                    result="SUCCESS",
                    severity="INFO",
                    target_type="STUDENT",
                    target_id=student_id,
                    details={
                        "assignment_id": assignment.id,
                        "route_id": route_id,
                        "stop_id": stop_id,
                        "status": assignment.status,
                        "effective_monthly_fee": f"{assignment.effective_monthly_fee:.2f}",
                        "billing_sync": billing_sync,
                    },
                    ip_address=ip_address,
                    request_id=request_id,
                )

        return {"assignment": assignment.to_dict(), "billing_sync": billing_sync}

    def update_assignment(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
        assignment_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        aid = parse_uuid(assignment_id, "assignment_id")
        sync_billing = bool(payload.get("sync_billing", True))
        fee_head_id = parse_uuid(payload["fee_head_id"], "fee_head_id") if payload.get("fee_head_id") else None

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                existing = self._repo.get_assignment(cur, school_id, aid)
                if existing is None:
                    raise NotFoundError("Student transport assignment not found.")

                updates: dict[str, Any] = {}
                target_route_id = existing.route_id
                if "route_id" in payload and payload["route_id"] is not None:
                    target_route_id = parse_uuid(payload["route_id"], "route_id")
                    route = self._repo.get_route(cur, school_id, target_route_id)
                    if route is None:
                        raise NotFoundError("Transport route not found in this school.")
                    updates["route_id"] = target_route_id
                if "stop_id" in payload:
                    sid = parse_uuid(payload["stop_id"], "stop_id") if payload["stop_id"] else None
                    if sid and self._repo.get_stop(cur, school_id, sid, route_id=target_route_id) is None:
                        raise NotFoundError("Route stop not found on the selected route.")
                    updates["stop_id"] = sid
                if "pickup_required" in payload and payload["pickup_required"] is not None:
                    updates["pickup_required"] = bool(payload["pickup_required"])
                if "drop_required" in payload and payload["drop_required"] is not None:
                    updates["drop_required"] = bool(payload["drop_required"])
                next_pickup = updates.get("pickup_required", existing.pickup_required)
                next_drop = updates.get("drop_required", existing.drop_required)
                if not next_pickup and not next_drop:
                    raise ValidationError("At least one of pickup_required or drop_required must be true.")
                if "custom_monthly_fee" in payload:
                    updates["custom_monthly_fee"] = (
                        parse_decimal_amount(payload["custom_monthly_fee"], field_name="custom_monthly_fee", allow_zero=True)
                        if payload["custom_monthly_fee"] is not None
                        else None
                    )
                if "effective_from" in payload and payload["effective_from"] is not None:
                    updates["effective_from"] = _parse_iso_date(payload["effective_from"], "effective_from", required=True)
                if "effective_to" in payload:
                    updates["effective_to"] = _parse_iso_date(payload["effective_to"], "effective_to")
                eff_from = updates.get("effective_from", existing.effective_from)
                eff_to = updates.get("effective_to", existing.effective_to)
                if eff_to and eff_to < eff_from:
                    raise ValidationError("effective_to cannot be before effective_from.")
                if "status" in payload and payload["status"] is not None:
                    st = require_non_empty_str(payload["status"], "status", max_length=20).upper()
                    if st not in VALID_ASSIGNMENT_STATUSES:
                        raise ValidationError("status must be ACTIVE, PAUSED, or CANCELLED.")
                    updates["status"] = st

                if not updates and fee_head_id is None:
                    raise ValidationError("At least one updatable transport assignment field is required.")

                updated = (
                    self._repo.update_assignment(cur, school_id=school_id, assignment_id=aid, updates=updates)
                    if updates
                    else existing
                )
                assert updated is not None

                billing_sync: dict[str, Any] = {"synced": False, "reason": "SKIPPED_BY_REQUEST"}
                if sync_billing:
                    billing_sync = self._repo.sync_transport_billing_assignment(
                        cur,
                        school_id=school_id,
                        assignment=updated,
                        actor_id=actor_id,
                        fee_head_id=fee_head_id,
                    )
                    reloaded = self._repo.get_assignment(cur, school_id, updated.id)
                    if reloaded is not None:
                        updated = reloaded

                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=school_id,
                    actor_user_id=actor_id,
                    actor_user_code=actor_code,
                    actor_role=actor_role,
                    action="TRANSPORT_ASSIGNMENT_UPDATED",
                    category="TRANSPORT",
                    result="SUCCESS",
                    severity="INFO",
                    target_type="STUDENT",
                    target_id=updated.student_id,
                    details={
                        "assignment_id": updated.id,
                        "updated_fields": sorted(updates.keys()),
                        "status": updated.status,
                        "effective_monthly_fee": f"{updated.effective_monthly_fee:.2f}",
                        "billing_sync": billing_sync,
                    },
                    ip_address=ip_address,
                    request_id=request_id,
                )

        return {"assignment": updated.to_dict(), "billing_sync": billing_sync}
