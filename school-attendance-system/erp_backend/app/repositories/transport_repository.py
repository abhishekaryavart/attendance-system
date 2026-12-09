"""Repository for Step 11 Transport Management (vehicles, routes, stops, student assignments & fee sync)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from app.repositories.base import BaseRepository
from app.utils.exceptions import NotFoundError, ValidationError


@dataclass(frozen=True)
class VehicleRow:
    id: str
    school_id: str
    vehicle_code: str
    registration_no: str
    vehicle_type: str
    capacity: int
    driver_name: str | None
    driver_phone: str | None
    helper_name: str | None
    helper_phone: str | None
    status: str
    created_at: datetime | None
    updated_at: datetime | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "school_id": self.school_id,
            "vehicle_code": self.vehicle_code,
            "registration_no": self.registration_no,
            "vehicle_type": self.vehicle_type,
            "capacity": self.capacity,
            "driver_name": self.driver_name,
            "driver_phone": self.driver_phone,
            "helper_name": self.helper_name,
            "helper_phone": self.helper_phone,
            "status": self.status,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


@dataclass(frozen=True)
class TransportRouteRow:
    id: str
    school_id: str
    route_code: str
    route_name: str
    vehicle_id: str | None
    vehicle_code: str | None
    registration_no: str | None
    driver_name: str | None
    driver_phone: str | None
    default_monthly_fee: Decimal
    status: str
    stop_count: int
    created_at: datetime | None
    updated_at: datetime | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "school_id": self.school_id,
            "route_code": self.route_code,
            "route_name": self.route_name,
            "vehicle_id": self.vehicle_id,
            "vehicle_code": self.vehicle_code,
            "registration_no": self.registration_no,
            "driver_name": self.driver_name,
            "driver_phone": self.driver_phone,
            "default_monthly_fee": f"{self.default_monthly_fee:.2f}",
            "status": self.status,
            "stop_count": self.stop_count,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


@dataclass(frozen=True)
class RouteStopRow:
    id: str
    school_id: str
    route_id: str
    stop_name: str
    stop_order: int
    pickup_time: time | None
    drop_time: time | None
    monthly_fee: Decimal | None
    landmark: str | None
    created_at: datetime | None
    updated_at: datetime | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "school_id": self.school_id,
            "route_id": self.route_id,
            "stop_name": self.stop_name,
            "stop_order": self.stop_order,
            "pickup_time": self.pickup_time.strftime("%H:%M") if self.pickup_time else None,
            "drop_time": self.drop_time.strftime("%H:%M") if self.drop_time else None,
            "monthly_fee": f"{self.monthly_fee:.2f}" if self.monthly_fee is not None else None,
            "landmark": self.landmark,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


@dataclass(frozen=True)
class StudentTransportAssignmentRow:
    id: str
    school_id: str
    student_id: str
    student_code: str | None
    student_name: str | None
    academic_year_id: str
    academic_year_code: str | None
    route_id: str
    route_code: str | None
    route_name: str | None
    route_default_fee: Decimal
    stop_id: str | None
    stop_name: str | None
    stop_monthly_fee: Decimal | None
    pickup_required: bool
    drop_required: bool
    custom_monthly_fee: Decimal | None
    effective_monthly_fee: Decimal
    effective_from: date
    effective_to: date | None
    status: str
    fee_head_id: str | None
    synced_fee_assignment_id: str | None
    created_at: datetime | None
    updated_at: datetime | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "school_id": self.school_id,
            "student_id": self.student_id,
            "student_code": self.student_code,
            "student_name": self.student_name,
            "academic_year_id": self.academic_year_id,
            "academic_year_code": self.academic_year_code,
            "route_id": self.route_id,
            "route_code": self.route_code,
            "route_name": self.route_name,
            "stop_id": self.stop_id,
            "stop_name": self.stop_name,
            "pickup_required": self.pickup_required,
            "drop_required": self.drop_required,
            "custom_monthly_fee": f"{self.custom_monthly_fee:.2f}" if self.custom_monthly_fee is not None else None,
            "effective_monthly_fee": f"{self.effective_monthly_fee:.2f}",
            "effective_from": self.effective_from.isoformat(),
            "effective_to": self.effective_to.isoformat() if self.effective_to else None,
            "status": self.status,
            "fee_head_id": self.fee_head_id,
            "synced_fee_assignment_id": self.synced_fee_assignment_id,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class TransportRepository(BaseRepository):
    """Tenant-scoped SQL repository for Migration 009 transport tables & billing sync."""

    _VEHICLE_COLS = """
        id::text, school_id::text, vehicle_code, registration_no, vehicle_type,
        capacity, driver_name, driver_phone, helper_name, helper_phone, status,
        created_at, updated_at
    """

    _ROUTE_SELECT = """
        SELECT r.id::text, r.school_id::text, r.route_code, r.route_name,
               r.vehicle_id::text, v.vehicle_code, v.registration_no,
               v.driver_name, v.driver_phone,
               r.default_monthly_fee, r.status,
               (SELECT COUNT(*) FROM route_stops rs WHERE rs.school_id = r.school_id AND rs.route_id = r.id)::int AS stop_count,
               r.created_at, r.updated_at
        FROM transport_routes r
        LEFT JOIN vehicles v
          ON v.school_id = r.school_id AND v.id = r.vehicle_id
    """

    _STOP_COLS = """
        id::text, school_id::text, route_id::text, stop_name, stop_order,
        pickup_time, drop_time, monthly_fee, landmark, created_at, updated_at
    """

    _ASSIGNMENT_SELECT = """
        SELECT sta.id::text, sta.school_id::text, sta.student_id::text,
               s.student_code, s.full_name,
               sta.academic_year_id::text, ay.year_code,
               sta.route_id::text, r.route_code, r.route_name, r.default_monthly_fee,
               sta.stop_id::text, rs.stop_name, rs.monthly_fee,
               sta.pickup_required, sta.drop_required, sta.custom_monthly_fee,
               COALESCE(sta.custom_monthly_fee, rs.monthly_fee, r.default_monthly_fee, 0)::numeric(12,2) AS effective_monthly_fee,
               sta.effective_from, sta.effective_to, sta.status,
               sta.fee_head_id::text, sta.synced_fee_assignment_id::text,
               sta.created_at, sta.updated_at
        FROM student_transport_assignments sta
        JOIN students s ON s.school_id = sta.school_id AND s.id = sta.student_id
        JOIN academic_years ay ON ay.school_id = sta.school_id AND ay.id = sta.academic_year_id
        JOIN transport_routes r ON r.school_id = sta.school_id AND r.id = sta.route_id
        LEFT JOIN route_stops rs ON rs.school_id = sta.school_id AND rs.id = sta.stop_id
    """

    @staticmethod
    def _to_vehicle(r: tuple[Any, ...]) -> VehicleRow:
        return VehicleRow(
            id=r[0],
            school_id=r[1],
            vehicle_code=r[2],
            registration_no=r[3],
            vehicle_type=r[4],
            capacity=int(r[5]),
            driver_name=r[6],
            driver_phone=r[7],
            helper_name=r[8],
            helper_phone=r[9],
            status=r[10],
            created_at=r[11],
            updated_at=r[12],
        )

    @staticmethod
    def _to_route(r: tuple[Any, ...]) -> TransportRouteRow:
        return TransportRouteRow(
            id=r[0],
            school_id=r[1],
            route_code=r[2],
            route_name=r[3],
            vehicle_id=r[4],
            vehicle_code=r[5],
            registration_no=r[6],
            driver_name=r[7],
            driver_phone=r[8],
            default_monthly_fee=Decimal(str(r[9] if r[9] is not None else "0.00")),
            status=r[10],
            stop_count=int(r[11] or 0),
            created_at=r[12],
            updated_at=r[13],
        )

    @staticmethod
    def _to_stop(r: tuple[Any, ...]) -> RouteStopRow:
        return RouteStopRow(
            id=r[0],
            school_id=r[1],
            route_id=r[2],
            stop_name=r[3],
            stop_order=int(r[4]),
            pickup_time=r[5],
            drop_time=r[6],
            monthly_fee=Decimal(str(r[7])) if r[7] is not None else None,
            landmark=r[8],
            created_at=r[9],
            updated_at=r[10],
        )

    @staticmethod
    def _to_assignment(r: tuple[Any, ...]) -> StudentTransportAssignmentRow:
        return StudentTransportAssignmentRow(
            id=r[0],
            school_id=r[1],
            student_id=r[2],
            student_code=r[3],
            student_name=r[4],
            academic_year_id=r[5],
            academic_year_code=r[6],
            route_id=r[7],
            route_code=r[8],
            route_name=r[9],
            route_default_fee=Decimal(str(r[10] if r[10] is not None else "0.00")),
            stop_id=r[11],
            stop_name=r[12],
            stop_monthly_fee=Decimal(str(r[13])) if r[13] is not None else None,
            pickup_required=bool(r[14]),
            drop_required=bool(r[15]),
            custom_monthly_fee=Decimal(str(r[16])) if r[16] is not None else None,
            effective_monthly_fee=Decimal(str(r[17] if r[17] is not None else "0.00")),
            effective_from=r[18],
            effective_to=r[19],
            status=r[20],
            fee_head_id=r[21],
            synced_fee_assignment_id=r[22],
            created_at=r[23],
            updated_at=r[24],
        )

    # ------------------------------------------------------------------
    # Vehicles
    # ------------------------------------------------------------------

    def list_vehicles(
        self,
        cur,
        school_id: str,
        *,
        status: str | None = None,
        vehicle_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[VehicleRow]:
        clauses = ["school_id = %s"]
        params: list[Any] = [school_id]
        if status:
            clauses.append("status = %s")
            params.append(status)
        if vehicle_type:
            clauses.append("vehicle_type = %s")
            params.append(vehicle_type)
        params.extend([limit, offset])
        rows = self.fetch_all(
            cur,
            f"""
            SELECT {self._VEHICLE_COLS}
            FROM vehicles
            WHERE {' AND '.join(clauses)}
            ORDER BY vehicle_code ASC
            LIMIT %s OFFSET %s;
            """,
            tuple(params),
        )
        return [self._to_vehicle(r) for r in rows]

    def get_vehicle(self, cur, school_id: str, vehicle_id: str) -> VehicleRow | None:
        row = self.fetch_one(
            cur,
            f"SELECT {self._VEHICLE_COLS} FROM vehicles WHERE school_id = %s AND id = %s;",
            (school_id, vehicle_id),
        )
        return self._to_vehicle(row) if row else None

    def vehicle_registration_exists(
        self,
        cur,
        school_id: str,
        registration_no: str,
        *,
        exclude_id: str | None = None,
    ) -> bool:
        if exclude_id:
            row = self.fetch_one(
                cur,
                "SELECT 1 FROM vehicles WHERE school_id = %s AND UPPER(registration_no) = UPPER(%s) AND id <> %s;",
                (school_id, registration_no, exclude_id),
            )
        else:
            row = self.fetch_one(
                cur,
                "SELECT 1 FROM vehicles WHERE school_id = %s AND UPPER(registration_no) = UPPER(%s);",
                (school_id, registration_no),
            )
        return row is not None

    def vehicle_code_exists(self, cur, school_id: str, vehicle_code: str) -> bool:
        row = self.fetch_one(
            cur,
            "SELECT 1 FROM vehicles WHERE school_id = %s AND UPPER(vehicle_code) = UPPER(%s);",
            (school_id, vehicle_code),
        )
        return row is not None

    def create_vehicle(
        self,
        cur,
        *,
        school_id: str,
        vehicle_code: str,
        registration_no: str,
        vehicle_type: str,
        capacity: int,
        driver_name: str | None,
        driver_phone: str | None,
        helper_name: str | None,
        helper_phone: str | None,
        status: str,
    ) -> VehicleRow:
        row = self.fetch_one(
            cur,
            f"""
            INSERT INTO vehicles (
                school_id, vehicle_code, registration_no, vehicle_type, capacity,
                driver_name, driver_phone, helper_name, helper_phone, status
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING {self._VEHICLE_COLS};
            """,
            (
                school_id,
                vehicle_code,
                registration_no,
                vehicle_type,
                capacity,
                driver_name,
                driver_phone,
                helper_name,
                helper_phone,
                status,
            ),
        )
        assert row is not None
        return self._to_vehicle(row)

    def update_vehicle(self, cur, *, school_id: str, vehicle_id: str, updates: dict[str, Any]) -> VehicleRow | None:
        if not updates:
            return self.get_vehicle(cur, school_id, vehicle_id)
        sets = [f"{col} = %s" for col in updates]
        params = list(updates.values()) + [school_id, vehicle_id]
        row = self.fetch_one(
            cur,
            f"""
            UPDATE vehicles
            SET {', '.join(sets)}
            WHERE school_id = %s AND id = %s
            RETURNING {self._VEHICLE_COLS};
            """,
            tuple(params),
        )
        return self._to_vehicle(row) if row else None

    # ------------------------------------------------------------------
    # Routes & Stops
    # ------------------------------------------------------------------

    def list_routes(
        self,
        cur,
        school_id: str,
        *,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[TransportRouteRow]:
        clauses = ["r.school_id = %s"]
        params: list[Any] = [school_id]
        if status:
            clauses.append("r.status = %s")
            params.append(status)
        params.extend([limit, offset])
        rows = self.fetch_all(
            cur,
            f"""
            {self._ROUTE_SELECT}
            WHERE {' AND '.join(clauses)}
            ORDER BY r.route_code ASC
            LIMIT %s OFFSET %s;
            """,
            tuple(params),
        )
        return [self._to_route(r) for r in rows]

    def get_route(self, cur, school_id: str, route_id: str) -> TransportRouteRow | None:
        row = self.fetch_one(
            cur,
            f"{self._ROUTE_SELECT} WHERE r.school_id = %s AND r.id = %s;",
            (school_id, route_id),
        )
        return self._to_route(row) if row else None

    def route_code_exists(self, cur, school_id: str, route_code: str) -> bool:
        row = self.fetch_one(
            cur,
            "SELECT 1 FROM transport_routes WHERE school_id = %s AND UPPER(route_code) = UPPER(%s);",
            (school_id, route_code),
        )
        return row is not None

    def create_route(
        self,
        cur,
        *,
        school_id: str,
        route_code: str,
        route_name: str,
        vehicle_id: str | None,
        default_monthly_fee: Decimal,
        status: str,
    ) -> TransportRouteRow:
        row = self.fetch_one(
            cur,
            """
            INSERT INTO transport_routes (
                school_id, route_code, route_name, vehicle_id, default_monthly_fee, status
            )
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING id::text;
            """,
            (school_id, route_code, route_name, vehicle_id, default_monthly_fee, status),
        )
        assert row is not None
        loaded = self.get_route(cur, school_id, row[0])
        assert loaded is not None
        return loaded

    def update_route(self, cur, *, school_id: str, route_id: str, updates: dict[str, Any]) -> TransportRouteRow | None:
        if not updates:
            return self.get_route(cur, school_id, route_id)
        sets = [f"{col} = %s" for col in updates]
        params = list(updates.values()) + [school_id, route_id]
        row = self.fetch_one(
            cur,
            f"""
            UPDATE transport_routes
            SET {', '.join(sets)}
            WHERE school_id = %s AND id = %s
            RETURNING id::text;
            """,
            tuple(params),
        )
        if row is None:
            return None
        return self.get_route(cur, school_id, row[0])

    def list_route_stops(self, cur, school_id: str, route_id: str) -> list[RouteStopRow]:
        rows = self.fetch_all(
            cur,
            f"""
            SELECT {self._STOP_COLS}
            FROM route_stops
            WHERE school_id = %s AND route_id = %s
            ORDER BY stop_order ASC, stop_name ASC;
            """,
            (school_id, route_id),
        )
        return [self._to_stop(r) for r in rows]

    def get_stop(self, cur, school_id: str, stop_id: str, *, route_id: str | None = None) -> RouteStopRow | None:
        if route_id:
            row = self.fetch_one(
                cur,
                f"SELECT {self._STOP_COLS} FROM route_stops WHERE school_id = %s AND id = %s AND route_id = %s;",
                (school_id, stop_id, route_id),
            )
        else:
            row = self.fetch_one(
                cur,
                f"SELECT {self._STOP_COLS} FROM route_stops WHERE school_id = %s AND id = %s;",
                (school_id, stop_id),
            )
        return self._to_stop(row) if row else None

    def stop_order_exists(
        self,
        cur,
        school_id: str,
        route_id: str,
        stop_order: int,
        *,
        exclude_stop_id: str | None = None,
    ) -> bool:
        if exclude_stop_id:
            row = self.fetch_one(
                cur,
                "SELECT 1 FROM route_stops WHERE school_id = %s AND route_id = %s AND stop_order = %s AND id <> %s;",
                (school_id, route_id, stop_order, exclude_stop_id),
            )
        else:
            row = self.fetch_one(
                cur,
                "SELECT 1 FROM route_stops WHERE school_id = %s AND route_id = %s AND stop_order = %s;",
                (school_id, route_id, stop_order),
            )
        return row is not None

    def create_route_stop(
        self,
        cur,
        *,
        school_id: str,
        route_id: str,
        stop_name: str,
        stop_order: int,
        pickup_time: time | None,
        drop_time: time | None,
        monthly_fee: Decimal | None,
        landmark: str | None,
    ) -> RouteStopRow:
        row = self.fetch_one(
            cur,
            f"""
            INSERT INTO route_stops (
                school_id, route_id, stop_name, stop_order,
                pickup_time, drop_time, monthly_fee, landmark
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING {self._STOP_COLS};
            """,
            (school_id, route_id, stop_name, stop_order, pickup_time, drop_time, monthly_fee, landmark),
        )
        assert row is not None
        return self._to_stop(row)

    def update_route_stop(
        self,
        cur,
        *,
        school_id: str,
        route_id: str,
        stop_id: str,
        updates: dict[str, Any],
    ) -> RouteStopRow | None:
        if not updates:
            return self.get_stop(cur, school_id, stop_id, route_id=route_id)
        sets = [f"{col} = %s" for col in updates]
        params = list(updates.values()) + [school_id, route_id, stop_id]
        row = self.fetch_one(
            cur,
            f"""
            UPDATE route_stops
            SET {', '.join(sets)}
            WHERE school_id = %s AND route_id = %s AND id = %s
            RETURNING {self._STOP_COLS};
            """,
            tuple(params),
        )
        return self._to_stop(row) if row else None

    def stop_has_assignments(self, cur, school_id: str, stop_id: str) -> bool:
        row = self.fetch_one(
            cur,
            "SELECT 1 FROM student_transport_assignments WHERE school_id = %s AND stop_id = %s LIMIT 1;",
            (school_id, stop_id),
        )
        return row is not None

    def delete_route_stop(self, cur, school_id: str, route_id: str, stop_id: str) -> bool:
        row = self.fetch_one(
            cur,
            "DELETE FROM route_stops WHERE school_id = %s AND route_id = %s AND id = %s RETURNING id::text;",
            (school_id, route_id, stop_id),
        )
        return row is not None

    # ------------------------------------------------------------------
    # Student Transport Assignments & Billing Fee Sync
    # ------------------------------------------------------------------

    def student_exists(self, cur, school_id: str, student_id: str) -> bool:
        row = self.fetch_one(
            cur,
            "SELECT 1 FROM students WHERE school_id = %s AND id = %s;",
            (school_id, student_id),
        )
        return row is not None

    def academic_year_exists(self, cur, school_id: str, academic_year_id: str) -> bool:
        row = self.fetch_one(
            cur,
            "SELECT 1 FROM academic_years WHERE school_id = %s AND id = %s;",
            (school_id, academic_year_id),
        )
        return row is not None

    def get_assignment(self, cur, school_id: str, assignment_id: str) -> StudentTransportAssignmentRow | None:
        row = self.fetch_one(
            cur,
            f"{self._ASSIGNMENT_SELECT} WHERE sta.school_id = %s AND sta.id = %s;",
            (school_id, assignment_id),
        )
        return self._to_assignment(row) if row else None

    def get_assignment_by_student_year(
        self,
        cur,
        school_id: str,
        student_id: str,
        academic_year_id: str,
    ) -> StudentTransportAssignmentRow | None:
        row = self.fetch_one(
            cur,
            f"{self._ASSIGNMENT_SELECT} WHERE sta.school_id = %s AND sta.student_id = %s AND sta.academic_year_id = %s;",
            (school_id, student_id, academic_year_id),
        )
        return self._to_assignment(row) if row else None

    def list_assignments(
        self,
        cur,
        school_id: str,
        *,
        academic_year_id: str | None = None,
        route_id: str | None = None,
        student_id: str | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[StudentTransportAssignmentRow]:
        clauses = ["sta.school_id = %s"]
        params: list[Any] = [school_id]
        if academic_year_id:
            clauses.append("sta.academic_year_id = %s")
            params.append(academic_year_id)
        if route_id:
            clauses.append("sta.route_id = %s")
            params.append(route_id)
        if student_id:
            clauses.append("sta.student_id = %s")
            params.append(student_id)
        if status:
            clauses.append("sta.status = %s")
            params.append(status)
        params.extend([limit, offset])
        rows = self.fetch_all(
            cur,
            f"""
            {self._ASSIGNMENT_SELECT}
            WHERE {' AND '.join(clauses)}
            ORDER BY sta.created_at DESC
            LIMIT %s OFFSET %s;
            """,
            tuple(params),
        )
        return [self._to_assignment(r) for r in rows]

    def create_or_reactivate_assignment(
        self,
        cur,
        *,
        school_id: str,
        student_id: str,
        academic_year_id: str,
        route_id: str,
        stop_id: str | None,
        pickup_required: bool,
        drop_required: bool,
        custom_monthly_fee: Decimal | None,
        effective_from: date,
        effective_to: date | None,
        status: str,
        existing_cancelled_id: str | None = None,
    ) -> StudentTransportAssignmentRow:
        if existing_cancelled_id:
            row = self.fetch_one(
                cur,
                """
                UPDATE student_transport_assignments
                SET route_id = %s,
                    stop_id = %s,
                    pickup_required = %s,
                    drop_required = %s,
                    custom_monthly_fee = %s,
                    effective_from = %s,
                    effective_to = %s,
                    status = %s
                WHERE school_id = %s AND id = %s
                RETURNING id::text;
                """,
                (
                    route_id,
                    stop_id,
                    pickup_required,
                    drop_required,
                    custom_monthly_fee,
                    effective_from,
                    effective_to,
                    status,
                    school_id,
                    existing_cancelled_id,
                ),
            )
        else:
            row = self.fetch_one(
                cur,
                """
                INSERT INTO student_transport_assignments (
                    school_id, student_id, academic_year_id, route_id, stop_id,
                    pickup_required, drop_required, custom_monthly_fee,
                    effective_from, effective_to, status
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id::text;
                """,
                (
                    school_id,
                    student_id,
                    academic_year_id,
                    route_id,
                    stop_id,
                    pickup_required,
                    drop_required,
                    custom_monthly_fee,
                    effective_from,
                    effective_to,
                    status,
                ),
            )
        assert row is not None
        loaded = self.get_assignment(cur, school_id, row[0])
        assert loaded is not None
        return loaded

    def update_assignment(
        self,
        cur,
        *,
        school_id: str,
        assignment_id: str,
        updates: dict[str, Any],
    ) -> StudentTransportAssignmentRow | None:
        if not updates:
            return self.get_assignment(cur, school_id, assignment_id)
        sets = [f"{col} = %s" for col in updates]
        params = list(updates.values()) + [school_id, assignment_id]
        row = self.fetch_one(
            cur,
            f"""
            UPDATE student_transport_assignments
            SET {', '.join(sets)}
            WHERE school_id = %s AND id = %s
            RETURNING id::text;
            """,
            tuple(params),
        )
        if row is None:
            return None
        return self.get_assignment(cur, school_id, row[0])

    def sync_transport_billing_assignment(
        self,
        cur,
        *,
        school_id: str,
        assignment: StudentTransportAssignmentRow,
        actor_id: str,
        fee_head_id: str | None = None,
    ) -> dict[str, Any]:
        """Ownership-scoped synchronization with `student_fee_assignments`.

        - Resolves only the explicitly selected `fee_head_id` (or the sole active TRANSPORT fee head).
        - Deactivates ONLY `assignment.synced_fee_assignment_id` owned by this transport assignment.
        - Preserves unrelated TRANSPORT fee heads and manual EXEMPT / OVERRIDE / OPT_IN / DEFAULT rows.
        - Never modifies `fee_invoices` or `fee_invoice_items`.
        """
        requested_head_id = fee_head_id or assignment.fee_head_id
        head: tuple[Any, ...] | None = None
        if requested_head_id:
            head = self.fetch_one(
                cur,
                """
                SELECT id::text, head_code, name
                FROM fee_heads
                WHERE school_id = %s AND id = %s AND category = 'TRANSPORT' AND is_active = TRUE;
                """,
                (school_id, requested_head_id),
            )
            if head is None:
                if fee_head_id is not None:
                    raise NotFoundError("Selected active TRANSPORT fee head not found in this school.")
                if assignment.synced_fee_assignment_id:
                    cur.execute(
                        "UPDATE student_transport_assignments SET synced_fee_assignment_id = NULL WHERE school_id = %s AND id = %s;",
                        (school_id, assignment.id),
                    )
                    cur.execute(
                        """
                        UPDATE student_fee_assignments
                        SET is_active = FALSE,
                            ended_at = CURRENT_TIMESTAMP,
                            ended_by = %s
                        WHERE school_id = %s
                          AND id = %s
                          AND student_id = %s
                          AND academic_year_id = %s
                          AND is_exempt = FALSE
                          AND is_active = TRUE;
                        """,
                        (actor_id, school_id, assignment.synced_fee_assignment_id, assignment.student_id, assignment.academic_year_id),
                    )
                return {"synced": False, "reason": "SELECTED_TRANSPORT_FEE_HEAD_INACTIVE"}
        else:
            heads = self.fetch_all(
                cur,
                """
                SELECT id::text, head_code, name
                FROM fee_heads
                WHERE school_id = %s AND category = 'TRANSPORT' AND is_active = TRUE
                ORDER BY created_at ASC;
                """,
                (school_id,),
            )
            if not heads:
                return {"synced": False, "reason": "NO_ACTIVE_TRANSPORT_FEE_HEAD"}
            if len(heads) > 1:
                raise ValidationError(
                    "Multiple active TRANSPORT fee heads exist; specify 'fee_head_id' explicitly.",
                    error_code="AMBIGUOUS_TRANSPORT_FEE_HEAD",
                )
            head = heads[0]

        resolved_head_id, head_code, head_name = head[0], head[1], head[2]

        # Deactivate ONLY the prior fee assignment row explicitly owned by this transport assignment
        if assignment.synced_fee_assignment_id:
            cur.execute(
                """
                UPDATE student_transport_assignments
                SET synced_fee_assignment_id = NULL
                WHERE school_id = %s AND id = %s;
                """,
                (school_id, assignment.id),
            )
            cur.execute(
                """
                UPDATE student_fee_assignments
                SET is_active = FALSE,
                    ended_at = CURRENT_TIMESTAMP,
                    ended_by = %s
                WHERE school_id = %s
                  AND id = %s
                  AND student_id = %s
                  AND academic_year_id = %s
                  AND is_exempt = FALSE
                  AND is_active = TRUE;
                """,
                (actor_id, school_id, assignment.synced_fee_assignment_id, assignment.student_id, assignment.academic_year_id),
            )

        if assignment.status != "ACTIVE" or assignment.effective_monthly_fee <= Decimal("0.00"):
            cur.execute(
                """
                UPDATE student_transport_assignments
                SET fee_head_id = %s,
                    synced_fee_assignment_id = NULL
                WHERE school_id = %s AND id = %s;
                """,
                (resolved_head_id, school_id, assignment.id),
            )
            return {
                "synced": True,
                "action": "DEACTIVATED",
                "fee_head_id": resolved_head_id,
                "head_code": head_code,
                "head_name": head_name,
            }

        # Preserve any manually configured active assignment (EXEMPT, OVERRIDE, OPT_IN, DEFAULT) on this fee head
        manual_existing = self.fetch_one(
            cur,
            """
            SELECT id::text, assignment_type, is_exempt
            FROM student_fee_assignments
            WHERE school_id = %s
              AND student_id = %s
              AND academic_year_id = %s
              AND fee_head_id = %s
              AND is_active = TRUE
            LIMIT 1;
            """,
            (school_id, assignment.student_id, assignment.academic_year_id, resolved_head_id),
        )
        if manual_existing is not None:
            manual_id, manual_type, manual_is_exempt = manual_existing[0], manual_existing[1], bool(manual_existing[2])
            cur.execute(
                """
                UPDATE student_transport_assignments
                SET fee_head_id = %s,
                    synced_fee_assignment_id = NULL
                WHERE school_id = %s AND id = %s;
                """,
                (resolved_head_id, school_id, assignment.id),
            )
            if manual_is_exempt or manual_type == "EXEMPT":
                return {
                    "synced": False,
                    "reason": "MANUAL_EXEMPTION_PRESERVED",
                    "fee_head_id": resolved_head_id,
                    "head_code": head_code,
                    "head_name": head_name,
                    "preserved_fee_assignment_id": manual_id,
                }
            return {
                "synced": False,
                "reason": "MANUAL_FEE_ASSIGNMENT_PRESERVED",
                "fee_head_id": resolved_head_id,
                "head_code": head_code,
                "head_name": head_name,
                "preserved_fee_assignment_id": manual_id,
                "preserved_assignment_type": manual_type,
            }

        enrollment_row = self.fetch_one(
            cur,
            """
            SELECT id::text
            FROM student_enrollments
            WHERE school_id = %s AND student_id = %s AND academic_year_id = %s
            ORDER BY CASE WHEN enrollment_status = 'ACTIVE' THEN 0 ELSE 1 END, created_at DESC
            LIMIT 1;
            """,
            (school_id, assignment.student_id, assignment.academic_year_id),
        )
        enrollment_id = enrollment_row[0] if enrollment_row else None

        sfa_row = self.fetch_one(
            cur,
            """
            INSERT INTO student_fee_assignments (
                school_id, student_id, academic_year_id, enrollment_id,
                fee_head_id, assignment_type, override_amount, is_exempt,
                effective_from, effective_to, reason, approved_by, is_active
            )
            VALUES (%s, %s, %s, %s, %s, 'OVERRIDE', %s, FALSE, %s, %s, %s, %s, TRUE)
            RETURNING id::text;
            """,
            (
                school_id,
                assignment.student_id,
                assignment.academic_year_id,
                enrollment_id,
                resolved_head_id,
                assignment.effective_monthly_fee,
                assignment.effective_from,
                assignment.effective_to,
                f"Transport route {assignment.route_code or assignment.route_id}",
                actor_id,
            ),
        )
        assert sfa_row is not None
        cur.execute(
            """
            UPDATE student_transport_assignments
            SET fee_head_id = %s,
                synced_fee_assignment_id = %s
            WHERE school_id = %s AND id = %s;
            """,
            (resolved_head_id, sfa_row[0], school_id, assignment.id),
        )
        return {
            "synced": True,
            "action": "UPSERTED_OVERRIDE",
            "student_fee_assignment_id": sfa_row[0],
            "fee_head_id": resolved_head_id,
            "head_code": head_code,
            "head_name": head_name,
            "override_amount": f"{assignment.effective_monthly_fee:.2f}",
        }
