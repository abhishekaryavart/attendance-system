"""Step 11 Offline Verification Suite — Transport Management & Mobile-First Student Attendance."""

from __future__ import annotations

import copy
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest

from app import create_app
from app.auth.authentication_service import AuthenticatedERPIdentity, AuthenticationService
from app.auth.permissions import FUTURE_PERMISSION_NAMESPACES, ROLE_PERMISSIONS, SCHOOL_ACTIVE_PERMISSIONS
from app.legacy.identity_provider import LegacyIdentityProvider, VerifiedLegacyIdentity
from app.repositories.mobile_device_repository import MobileDeviceRow
from app.repositories.staff_registry_repository import ERPStaffRow
from app.repositories.school_registry_repository import ERPSchoolRow
from app.repositories.student_attendance_repository import (
    AttendanceRosterStudentRow,
    AuthorizedAttendanceClassRow,
    StudentAttendanceRecordRow,
    StudentAttendanceRepository,
)
from app.repositories.transport_repository import (
    RouteStopRow,
    StudentTransportAssignmentRow,
    TransportRepository,
    TransportRouteRow,
    VehicleRow,
)
from app.services.id_generator import GeneratedBusinessID
from app.services.student_attendance_service import StudentAttendanceService, school_local_today
from app.services.transport_service import TransportService

SCH_A = "11111111-1111-4111-8111-111111111111"
SCH_B = "22222222-2222-4222-8222-222222222222"

ADMIN_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1"
TEACHER_ASSIGNED = "cccccccc-cccc-4ccc-8ccc-ccccccccccc1"
TEACHER_SUBJECT_ONLY = "cccccccc-cccc-4ccc-8ccc-ccccccccccc2"
TRANSPORT_MGR = "dddddddd-dddd-4ddd-8ddd-ddddddddddd1"
CASHIER_1 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1"

AY_CURR = "10000000-0000-4000-8000-000000000002"
AY_PREV = "10000000-0000-4000-8000-000000000001"
CLS_5 = "20000000-0000-4000-8000-000000000105"
CLS_6 = "20000000-0000-4000-8000-000000000106"
SEC_A = "20000000-0000-4000-8000-000000000201"
SEC_B = "20000000-0000-4000-8000-000000000202"

STU_1 = "40000000-0000-4000-8000-000000000001"
STU_2 = "40000000-0000-4000-8000-000000000002"
STU_3_OTHER_CLASS = "40000000-0000-4000-8000-000000000099"
FEE_HEAD_TRANSPORT = "50000000-0000-4000-8000-000000000501"
MOBILE_SECRET = "test-mobile-hmac-secret-step11-xyz"


class _FakeCur:
    def execute(self, sql: str, params: Any = None) -> None:
        return None

    def fetchone(self):
        return None

    def fetchall(self):
        return []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeConn:
    def cursor(self):
        return _FakeCur()

    def commit(self) -> None:
        return None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeTxDB:
    def __init__(self) -> None:
        self.snapshot_provider = None

    @contextmanager
    def connection(self):
        yield _FakeConn()

    @contextmanager
    def transaction(self):
        snap = self.snapshot_provider[0]() if self.snapshot_provider else None
        try:
            yield _FakeConn()
        except Exception:
            if self.snapshot_provider and snap is not None:
                self.snapshot_provider[1](snap)
            raise

    def close_all(self) -> None:
        return None


class _FakeAuditRepo:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def insert_erp_audit(self, cur, **kwargs) -> None:
        self.events.append(kwargs)

    def insert_platform_audit(self, cur, **kwargs) -> None:
        self.events.append(kwargs)


class _FakeEntitlementService:
    def assert_access(self, **kwargs) -> None:
        return None


class _FakeIDGenerator:
    def __init__(self) -> None:
        self._counters: dict[str, int] = {}

    def next_id(self, cur, school_id: str, entity_type: str, require_active_school: bool = True) -> str:
        n = self._counters.get(entity_type, 0) + 1
        self._counters[entity_type] = n
        prefix = {"VEHICLE": "VEH", "ROUTE": "RTE"}.get(entity_type, "ID")
        return f"{prefix}-{n:04d}"


class _FakeLegacyProvider:
    def __init__(self, mapping: dict[str, VerifiedLegacyIdentity]) -> None:
        self._mapping = mapping

    def verify_legacy_token(self, token: str) -> VerifiedLegacyIdentity:
        return self._mapping[token]


class _InMemoryStudentAttendanceRepo:
    """In-memory relational double respecting active class_teacher_assignments and uq_student_attendance_date."""

    def __init__(self) -> None:
        self.years = {
            AY_CURR: (AY_CURR, "2026-27", "ACTIVE"),
            AY_PREV: (AY_PREV, "2025-26", "CLOSED"),
        }
        self.classes = {
            (SCH_A, CLS_5, SEC_A): ("5", "Class 5", "A"),
            (SCH_A, CLS_5, SEC_B): ("5", "Class 5", "B"),
            (SCH_A, CLS_6, SEC_A): ("6", "Class 6", "A"),
        }
        self.class_teacher_assignments: set[tuple[str, str, str, str, str]] = {
            (SCH_A, AY_CURR, CLS_5, SEC_A, TEACHER_ASSIGNED),
            (SCH_A, AY_PREV, CLS_5, SEC_A, TEACHER_ASSIGNED),
        }
        self.enrollments: dict[tuple[str, str, str], dict[str, Any]] = {
            (SCH_A, AY_CURR, STU_1): {
                "enrollment_id": "e1000000-0000-4000-8000-000000000001",
                "student_id": STU_1,
                "student_code": "STU-001",
                "full_name": "Aarav Sharma",
                "class_id": CLS_5,
                "section_id": SEC_A,
                "roll_no": "1",
                "enrollment_status": "ACTIVE",
            },
            (SCH_A, AY_CURR, STU_2): {
                "enrollment_id": "e1000000-0000-4000-8000-000000000002",
                "student_id": STU_2,
                "student_code": "STU-002",
                "full_name": "Diya Verma",
                "class_id": CLS_5,
                "section_id": SEC_A,
                "roll_no": "2",
                "enrollment_status": "ACTIVE",
            },
            (SCH_A, AY_CURR, STU_3_OTHER_CLASS): {
                "enrollment_id": "e1000000-0000-4000-8000-000000000003",
                "student_id": STU_3_OTHER_CLASS,
                "student_code": "STU-099",
                "full_name": "Kabir Singh",
                "class_id": CLS_5,
                "section_id": SEC_B,
                "roll_no": "1",
                "enrollment_status": "ACTIVE",
            },
            # Historical enrollment from prior year after promotion (kept with enrollment_status='PROMOTED')
            (SCH_A, AY_PREV, STU_1): {
                "enrollment_id": "e1000000-0000-4000-8000-000000000010",
                "student_id": STU_1,
                "student_code": "STU-001",
                "full_name": "Aarav Sharma",
                "class_id": CLS_5,
                "section_id": SEC_A,
                "roll_no": "1",
                "enrollment_status": "PROMOTED",
            },
        }
        self.records: dict[str, StudentAttendanceRecordRow] = {}
        self._seq = 0

    def snapshot(self):
        return copy.deepcopy((self.records, self._seq))

    def restore(self, snap):
        self.records, self._seq = snap

    def resolve_academic_year(self, cur, school_id: str, academic_year_id: str | None = None):
        if school_id != SCH_A:
            return None
        if academic_year_id:
            return self.years.get(academic_year_id)
        return self.years[AY_CURR]

    def verify_class_section_in_school(self, cur, school_id: str, class_id: str, section_id: str | None) -> bool:
        if section_id:
            return (school_id, class_id, section_id) in self.classes
        return any(s == school_id and c == class_id for s, c, _ in self.classes)

    def is_teacher_class_teacher(
        self,
        cur,
        *,
        school_id: str,
        academic_year_id: str,
        class_id: str,
        section_id: str | None,
        teacher_id: str,
    ) -> bool:
        if not section_id:
            return False
        return (school_id, academic_year_id, class_id, section_id, teacher_id) in self.class_teacher_assignments

    def list_authorized_classes_for_teacher(self, cur, *, school_id: str, teacher_id: str, academic_year_id: str | None = None):
        ay = academic_year_id or AY_CURR
        out = []
        for s, y, c, sec, t in sorted(self.class_teacher_assignments):
            if s == school_id and y == ay and t == teacher_id:
                cc, cn, sn = self.classes[(s, c, sec)]
                out.append(
                    AuthorizedAttendanceClassRow(
                        academic_year_id=y,
                        academic_year_code=self.years[y][1],
                        class_id=c,
                        class_code=cc,
                        class_name=cn,
                        section_id=sec,
                        section_name=sn,
                        assignment_id="cta-1",
                    )
                )
        return out

    def list_all_school_classes(self, cur, *, school_id: str, academic_year_id: str, academic_year_code: str):
        out = []
        for (s, c, sec), (cc, cn, sn) in sorted(self.classes.items()):
            if s == school_id:
                out.append(
                    AuthorizedAttendanceClassRow(
                        academic_year_id=academic_year_id,
                        academic_year_code=academic_year_code,
                        class_id=c,
                        class_code=cc,
                        class_name=cn,
                        section_id=sec,
                        section_name=sn,
                        assignment_id=None,
                    )
                )
        return out

    def get_class_roster(self, cur, *, school_id: str, academic_year_id: str, class_id: str, section_id: str | None, attendance_date: date):
        out = []
        existing = {
            (r.school_id, r.student_id, r.attendance_date): r
            for r in self.records.values()
        }
        for (s, ay, st_id), e in self.enrollments.items():
            if (
                s == school_id
                and ay == academic_year_id
                and e["class_id"] == class_id
                and e["section_id"] == section_id
                and e["enrollment_status"] == "ACTIVE"
            ):
                att = existing.get((school_id, st_id, attendance_date))
                out.append(
                    AttendanceRosterStudentRow(
                        enrollment_id=e["enrollment_id"],
                        student_id=st_id,
                        student_code=e["student_code"],
                        full_name=e["full_name"],
                        roll_no=e["roll_no"],
                        photo_file_id=None,
                        attendance_id=att.id if att else None,
                        attendance_status=att.status if att else None,
                        remarks=att.remarks if att else None,
                        marked_by=att.marked_by if att else None,
                        marked_at=att.updated_at if att else None,
                    )
                )
        return sorted(out, key=lambda x: int(x.roll_no or "0"))

    def get_active_enrolled_student_ids(self, cur, *, school_id: str, academic_year_id: str, class_id: str, section_id: str | None) -> set[str]:
        return {
            st_id
            for (s, ay, st_id), e in self.enrollments.items()
            if s == school_id
            and ay == academic_year_id
            and e["class_id"] == class_id
            and e["section_id"] == section_id
            and e["enrollment_status"] == "ACTIVE"
        }

    def lock_class_date(self, cur, **kwargs) -> None:
        return None

    def get_existing_marks_for_students_on_date(self, cur, *, school_id: str, student_ids: list[str], attendance_date: date):
        out = {}
        wanted = set(student_ids)
        for rec in self.records.values():
            if rec.school_id == school_id and rec.attendance_date == attendance_date and rec.student_id in wanted:
                out[rec.student_id] = (rec.id, rec.status, rec.remarks)
        return out

    def insert_attendance(self, cur, *, school_id: str, student_id: str, academic_year_id: str, class_id: str, section_id: str | None, attendance_date: date, status: str, marked_by: str, remarks: str | None) -> str:
        for r in self.records.values():
            if r.school_id == school_id and r.student_id == student_id and r.attendance_date == attendance_date:
                raise RuntimeError("uq_student_attendance_date violation")
        self._seq += 1
        rec_id = f"90000000-0000-4000-8000-{self._seq:012d}"
        enr = self.enrollments.get((school_id, academic_year_id, student_id), {})
        cc, cn, sn = self.classes[(school_id, class_id, section_id)]
        now = datetime.now(timezone.utc)
        self.records[rec_id] = StudentAttendanceRecordRow(
            id=rec_id,
            school_id=school_id,
            student_id=student_id,
            student_code=enr.get("student_code", "STU"),
            student_name=enr.get("full_name", "Student"),
            roll_no=enr.get("roll_no"),
            academic_year_id=academic_year_id,
            academic_year_code=self.years[academic_year_id][1],
            class_id=class_id,
            class_code=cc,
            class_name=cn,
            section_id=section_id,
            section_name=sn,
            attendance_date=attendance_date,
            status=status,
            marked_by=marked_by,
            marked_by_code="STF",
            marked_by_name="Staff",
            remarks=remarks,
            created_at=now,
            updated_at=now,
        )
        return rec_id

    def update_attendance(self, cur, *, school_id: str, attendance_id: str, status: str, marked_by: str, remarks: str | None) -> str:
        r = self.records[attendance_id]
        self.records[attendance_id] = StudentAttendanceRecordRow(
            **{
                **r.__dict__,
                "status": status,
                "marked_by": marked_by,
                "remarks": remarks,
                "updated_at": datetime.now(timezone.utc),
            }
        )
        return attendance_id

    def get_record_by_id(self, cur, school_id: str, attendance_id: str):
        rec = self.records.get(attendance_id)
        return rec if rec and rec.school_id == school_id else None

    def get_record_by_student_date(self, cur, school_id: str, student_id: str, attendance_date: date):
        for r in self.records.values():
            if r.school_id == school_id and r.student_id == student_id and r.attendance_date == attendance_date:
                return r
        return None

    def _filtered(self, *, school_id: str, academic_year_id=None, class_id=None, section_id=None, student_id=None, start_date=None, end_date=None, status=None, teacher_scope_id=None):
        rows = []
        for r in self.records.values():
            if r.school_id != school_id:
                continue
            if academic_year_id and r.academic_year_id != academic_year_id:
                continue
            if class_id and r.class_id != class_id:
                continue
            if section_id and r.section_id != section_id:
                continue
            if student_id and r.student_id != student_id:
                continue
            if start_date and r.attendance_date < start_date:
                continue
            if end_date and r.attendance_date > end_date:
                continue
            if status and r.status != status:
                continue
            if teacher_scope_id and (school_id, r.academic_year_id, r.class_id, r.section_id, teacher_scope_id) not in self.class_teacher_assignments:
                continue
            rows.append(r)
        return rows

    @staticmethod
    def _pct(present: int, total: int) -> str:
        if total <= 0:
            return "0.00"
        return f"{((Decimal(present) * Decimal('100')) / Decimal(total)).quantize(Decimal('0.01'))}"

    def list_history(self, cur, *, limit=50, offset=0, **filters):
        rows = sorted(self._filtered(**filters), key=lambda r: (r.attendance_date, r.student_name), reverse=True)
        return rows[offset : offset + limit]

    def report_daily(self, cur, **filters):
        grouped: dict[tuple[date, str, str | None], list[StudentAttendanceRecordRow]] = {}
        for r in self._filtered(**filters):
            grouped.setdefault((r.attendance_date, r.class_id, r.section_id), []).append(r)
        out = []
        for (dt, cid, sid), recs in sorted(grouped.items(), reverse=True):
            total = len(recs)
            pres = sum(1 for x in recs if x.status == "PRESENT")
            ab = sum(1 for x in recs if x.status == "ABSENT")
            lv = sum(1 for x in recs if x.status == "LEAVE")
            out.append(
                {
                    "attendance_date": dt.isoformat(),
                    "class_id": cid,
                    "class_code": recs[0].class_code,
                    "class_name": recs[0].class_name,
                    "section_id": sid,
                    "section_name": recs[0].section_name,
                    "total_marked": total,
                    "present_count": pres,
                    "absent_count": ab,
                    "leave_count": lv,
                    "attendance_percentage": self._pct(pres, total),
                }
            )
        return out

    def report_monthly(self, cur, **filters):
        grouped: dict[str, list[StudentAttendanceRecordRow]] = {}
        for r in self._filtered(**filters):
            grouped.setdefault(r.attendance_date.strftime("%Y-%m"), []).append(r)
        out = []
        for m, recs in sorted(grouped.items(), reverse=True):
            total = len(recs)
            pres = sum(1 for x in recs if x.status == "PRESENT")
            out.append(
                {
                    "month": m,
                    "marked_days": len({x.attendance_date for x in recs}),
                    "total_marked": total,
                    "present_count": pres,
                    "absent_count": sum(1 for x in recs if x.status == "ABSENT"),
                    "leave_count": sum(1 for x in recs if x.status == "LEAVE"),
                    "attendance_percentage": self._pct(pres, total),
                }
            )
        return out

    def report_class_summary(self, cur, **filters):
        grouped: dict[tuple[str, str, str | None], list[StudentAttendanceRecordRow]] = {}
        for r in self._filtered(**filters):
            grouped.setdefault((r.academic_year_id, r.class_id, r.section_id), []).append(r)
        out = []
        for (ay, cid, sid), recs in grouped.items():
            total = len(recs)
            pres = sum(1 for x in recs if x.status == "PRESENT")
            out.append(
                {
                    "academic_year_id": ay,
                    "academic_year_code": recs[0].academic_year_code,
                    "class_id": cid,
                    "class_code": recs[0].class_code,
                    "class_name": recs[0].class_name,
                    "section_id": sid,
                    "section_name": recs[0].section_name,
                    "marked_students": len({x.student_id for x in recs}),
                    "marked_days": len({x.attendance_date for x in recs}),
                    "total_marked": total,
                    "present_count": pres,
                    "absent_count": sum(1 for x in recs if x.status == "ABSENT"),
                    "leave_count": sum(1 for x in recs if x.status == "LEAVE"),
                    "attendance_percentage": self._pct(pres, total),
                }
            )
        return out

    def report_student_percentage(self, cur, *, limit=100, offset=0, **filters):
        grouped: dict[tuple[str, str, str, str | None], list[StudentAttendanceRecordRow]] = {}
        for r in self._filtered(**filters):
            grouped.setdefault((r.student_id, r.academic_year_id, r.class_id, r.section_id), []).append(r)
        out = []
        for (stid, ay, cid, sid), recs in grouped.items():
            total = len(recs)
            pres = sum(1 for x in recs if x.status == "PRESENT")
            out.append(
                {
                    "student_id": stid,
                    "student_code": recs[0].student_code,
                    "full_name": recs[0].student_name,
                    "roll_no": recs[0].roll_no,
                    "academic_year_id": ay,
                    "academic_year_code": recs[0].academic_year_code,
                    "class_id": cid,
                    "class_code": recs[0].class_code,
                    "class_name": recs[0].class_name,
                    "section_id": sid,
                    "section_name": recs[0].section_name,
                    "total_marked_days": total,
                    "present_days": pres,
                    "absent_days": sum(1 for x in recs if x.status == "ABSENT"),
                    "leave_days": sum(1 for x in recs if x.status == "LEAVE"),
                    "attendance_percentage": self._pct(pres, total),
                }
            )
        return out[offset : offset + limit]


class _InMemoryTransportRepo:
    def __init__(self, *, has_transport_fee_head: bool = True) -> None:
        self.vehicles: dict[str, VehicleRow] = {}
        self.routes: dict[str, TransportRouteRow] = {}
        self.stops: dict[str, RouteStopRow] = {}
        self.assignments: dict[str, StudentTransportAssignmentRow] = {}
        self.fee_assignments: list[dict[str, Any]] = []
        self.has_transport_fee_head = has_transport_fee_head
        self._seq = 0

    def snapshot(self):
        return copy.deepcopy((self.vehicles, self.routes, self.stops, self.assignments, self.fee_assignments, self._seq))

    def restore(self, snap):
        self.vehicles, self.routes, self.stops, self.assignments, self.fee_assignments, self._seq = snap

    def _next_uuid(self) -> str:
        self._seq += 1
        return f"70000000-0000-4000-8000-{self._seq:012d}"

    def list_vehicles(self, cur, school_id, *, status=None, vehicle_type=None, limit=50, offset=0):
        rows = [v for v in self.vehicles.values() if v.school_id == school_id and (not status or v.status == status) and (not vehicle_type or v.vehicle_type == vehicle_type)]
        return rows[offset : offset + limit]

    def get_vehicle(self, cur, school_id, vehicle_id):
        v = self.vehicles.get(vehicle_id)
        return v if v and v.school_id == school_id else None

    def vehicle_registration_exists(self, cur, school_id, registration_no, *, exclude_id=None):
        return any(
            v.school_id == school_id and v.registration_no.upper() == registration_no.upper() and v.id != exclude_id
            for v in self.vehicles.values()
        )

    def vehicle_code_exists(self, cur, school_id, vehicle_code):
        return any(v.school_id == school_id and v.vehicle_code.upper() == vehicle_code.upper() for v in self.vehicles.values())

    def create_vehicle(self, cur, **kw):
        vid = self._next_uuid()
        now = datetime.now(timezone.utc)
        row = VehicleRow(id=vid, created_at=now, updated_at=now, **kw)
        self.vehicles[vid] = row
        return row

    def update_vehicle(self, cur, *, school_id, vehicle_id, updates):
        v = self.get_vehicle(cur, school_id, vehicle_id)
        if not v:
            return None
        row = VehicleRow(**{**v.__dict__, **updates, "updated_at": datetime.now(timezone.utc)})
        self.vehicles[vehicle_id] = row
        return row

    def _hydrate_route(self, r: TransportRouteRow) -> TransportRouteRow:
        v = self.vehicles.get(r.vehicle_id) if r.vehicle_id else None
        cnt = sum(1 for s in self.stops.values() if s.school_id == r.school_id and s.route_id == r.id)
        return TransportRouteRow(
            **{
                **r.__dict__,
                "vehicle_code": v.vehicle_code if v else None,
                "registration_no": v.registration_no if v else None,
                "driver_name": v.driver_name if v else None,
                "driver_phone": v.driver_phone if v else None,
                "stop_count": cnt,
            }
        )

    def list_routes(self, cur, school_id, *, status=None, limit=50, offset=0):
        rows = [self._hydrate_route(r) for r in self.routes.values() if r.school_id == school_id and (not status or r.status == status)]
        return rows[offset : offset + limit]

    def get_route(self, cur, school_id, route_id):
        r = self.routes.get(route_id)
        return self._hydrate_route(r) if r and r.school_id == school_id else None

    def route_code_exists(self, cur, school_id, route_code):
        return any(r.school_id == school_id and r.route_code.upper() == route_code.upper() for r in self.routes.values())

    def create_route(self, cur, **kw):
        rid = self._next_uuid()
        now = datetime.now(timezone.utc)
        row = TransportRouteRow(
            id=rid,
            vehicle_code=None,
            registration_no=None,
            driver_name=None,
            driver_phone=None,
            stop_count=0,
            created_at=now,
            updated_at=now,
            **kw,
        )
        self.routes[rid] = row
        return self._hydrate_route(row)

    def update_route(self, cur, *, school_id, route_id, updates):
        r = self.routes.get(route_id)
        if not r or r.school_id != school_id:
            return None
        row = TransportRouteRow(**{**r.__dict__, **updates, "updated_at": datetime.now(timezone.utc)})
        self.routes[route_id] = row
        return self._hydrate_route(row)

    def list_route_stops(self, cur, school_id, route_id):
        return sorted(
            [s for s in self.stops.values() if s.school_id == school_id and s.route_id == route_id],
            key=lambda s: (s.stop_order, s.stop_name),
        )

    def get_stop(self, cur, school_id, stop_id, *, route_id=None):
        s = self.stops.get(stop_id)
        if not s or s.school_id != school_id:
            return None
        if route_id and s.route_id != route_id:
            return None
        return s

    def stop_order_exists(self, cur, school_id, route_id, stop_order, *, exclude_stop_id=None):
        return any(
            s.school_id == school_id and s.route_id == route_id and s.stop_order == stop_order and s.id != exclude_stop_id
            for s in self.stops.values()
        )

    def create_route_stop(self, cur, **kw):
        sid = self._next_uuid()
        now = datetime.now(timezone.utc)
        row = RouteStopRow(id=sid, created_at=now, updated_at=now, **kw)
        self.stops[sid] = row
        return row

    def update_route_stop(self, cur, *, school_id, route_id, stop_id, updates):
        s = self.get_stop(cur, school_id, stop_id, route_id=route_id)
        if not s:
            return None
        row = RouteStopRow(**{**s.__dict__, **updates, "updated_at": datetime.now(timezone.utc)})
        self.stops[stop_id] = row
        return row

    def stop_has_assignments(self, cur, school_id, stop_id):
        return any(a.school_id == school_id and a.stop_id == stop_id for a in self.assignments.values())

    def delete_route_stop(self, cur, school_id, route_id, stop_id):
        s = self.get_stop(cur, school_id, stop_id, route_id=route_id)
        if not s:
            return False
        del self.stops[stop_id]
        return True

    def student_exists(self, cur, school_id, student_id):
        return school_id == SCH_A and student_id in {STU_1, STU_2, STU_3_OTHER_CLASS}

    def academic_year_exists(self, cur, school_id, academic_year_id):
        return school_id == SCH_A and academic_year_id in {AY_CURR, AY_PREV}

    def _hydrate_assignment(self, a: StudentTransportAssignmentRow) -> StudentTransportAssignmentRow:
        r = self.routes[a.route_id]
        s = self.stops.get(a.stop_id) if a.stop_id else None
        eff = a.custom_monthly_fee if a.custom_monthly_fee is not None else (
            s.monthly_fee if (s and s.monthly_fee is not None) else r.default_monthly_fee
        )
        return StudentTransportAssignmentRow(
            **{
                **a.__dict__,
                "route_code": r.route_code,
                "route_name": r.route_name,
                "route_default_fee": r.default_monthly_fee,
                "stop_name": s.stop_name if s else None,
                "stop_monthly_fee": s.monthly_fee if s else None,
                "effective_monthly_fee": eff,
            }
        )

    def get_assignment(self, cur, school_id, assignment_id):
        a = self.assignments.get(assignment_id)
        return self._hydrate_assignment(a) if a and a.school_id == school_id else None

    def get_assignment_by_student_year(self, cur, school_id, student_id, academic_year_id):
        for a in self.assignments.values():
            if a.school_id == school_id and a.student_id == student_id and a.academic_year_id == academic_year_id:
                return self._hydrate_assignment(a)
        return None

    def list_assignments(self, cur, school_id, *, academic_year_id=None, route_id=None, student_id=None, status=None, limit=50, offset=0):
        rows = [
            self._hydrate_assignment(a)
            for a in self.assignments.values()
            if a.school_id == school_id
            and (not academic_year_id or a.academic_year_id == academic_year_id)
            and (not route_id or a.route_id == route_id)
            and (not student_id or a.student_id == student_id)
            and (not status or a.status == status)
        ]
        return rows[offset : offset + limit]

    def create_or_reactivate_assignment(self, cur, *, existing_cancelled_id=None, **kw):
        aid = existing_cancelled_id or self._next_uuid()
        now = datetime.now(timezone.utc)
        row = StudentTransportAssignmentRow(
            id=aid,
            student_code="STU-001",
            student_name="Aarav Sharma",
            academic_year_code="2026-27",
            route_code=None,
            route_name=None,
            route_default_fee=Decimal("0.00"),
            stop_name=None,
            stop_monthly_fee=None,
            effective_monthly_fee=Decimal("0.00"),
            fee_head_id=None,
            synced_fee_assignment_id=None,
            created_at=now,
            updated_at=now,
            **kw,
        )
        self.assignments[aid] = row
        return self._hydrate_assignment(row)

    def update_assignment(self, cur, *, school_id, assignment_id, updates):
        a = self.assignments.get(assignment_id)
        if not a or a.school_id != school_id:
            return None
        row = StudentTransportAssignmentRow(**{**a.__dict__, **updates, "updated_at": datetime.now(timezone.utc)})
        self.assignments[assignment_id] = row
        return self._hydrate_assignment(row)

    def sync_transport_billing_assignment(self, cur, *, school_id, assignment, actor_id, fee_head_id=None):
        if not self.has_transport_fee_head:
            return {"synced": False, "reason": "NO_ACTIVE_TRANSPORT_FEE_HEAD"}
        for item in self.fee_assignments:
            if (
                item["school_id"] == school_id
                and item["student_id"] == assignment.student_id
                and item["academic_year_id"] == assignment.academic_year_id
            ):
                item["is_active"] = False
        if assignment.status != "ACTIVE" or assignment.effective_monthly_fee <= Decimal("0.00"):
            return {"synced": True, "action": "DEACTIVATED", "fee_head_id": FEE_HEAD_TRANSPORT}
        sfa_id = self._next_uuid()
        self.fee_assignments.append(
            {
                "id": sfa_id,
                "school_id": school_id,
                "student_id": assignment.student_id,
                "academic_year_id": assignment.academic_year_id,
                "fee_head_id": fee_head_id or FEE_HEAD_TRANSPORT,
                "override_amount": f"{assignment.effective_monthly_fee:.2f}",
                "is_active": True,
            }
        )
        return {
            "synced": True,
            "action": "UPSERTED_OVERRIDE",
            "student_fee_assignment_id": sfa_id,
            "fee_head_id": fee_head_id or FEE_HEAD_TRANSPORT,
            "override_amount": f"{assignment.effective_monthly_fee:.2f}",
        }


def _build_offline_app(*, has_transport_fee_head: bool = True):
    app = create_app(
        "development",
        config_overrides={
            "TESTING": True,
            "ERP_SECRET_KEY": "test-erp-secret-step11-32bytes-key",
            "ERP_JWT_SECRET_KEY": "test-jwt-secret-step11-32bytes-key",
        },
        load_dotenv_file=False,
    )
    fake_db = _FakeTxDB()
    audit_repo = _FakeAuditRepo()
    att_repo = _InMemoryStudentAttendanceRepo()
    tr_repo = _InMemoryTransportRepo(has_transport_fee_head=has_transport_fee_head)
    fake_db.snapshot_provider = (att_repo.snapshot, att_repo.restore)

    dev_admin = "60000000-0000-4000-8000-000000000001"
    dev_t1 = "60000000-0000-4000-8000-000000000002"
    dev_t2 = "60000000-0000-4000-8000-000000000003"
    active_devices = {
        (SCH_A, ADMIN_A, dev_admin),
        (SCH_A, TEACHER_ASSIGNED, dev_t1),
        (SCH_A, TEACHER_SUBJECT_ONLY, dev_t2),
    }

    class _FakeMobileDeviceSvc:
        def assert_active_approved_device(self, *, school_id: str, staff_id: str, device_id: str) -> None:
            if (school_id, staff_id, device_id) not in active_devices:
                from app.utils.exceptions import ForbiddenError

                raise ForbiddenError("Device not approved.", error_code="MOBILE_DEVICE_REVOKED")

    app.extensions["db"] = fake_db
    app.extensions["audit_repo"] = audit_repo
    app.extensions["entitlement_service"] = _FakeEntitlementService()
    app.extensions["mobile_device_service"] = _FakeMobileDeviceSvc()
    app.extensions["student_attendance_service"] = StudentAttendanceService(
        db=fake_db,
        repo=att_repo,
        audit_repo=audit_repo,
    )
    app.extensions["transport_service"] = TransportService(
        db=fake_db,
        id_generator=_FakeIDGenerator(),
        repo=tr_repo,
        audit_repo=audit_repo,
    )

    identities = {
        "admin-standard": (
            AuthenticatedERPIdentity(ADMIN_A, SCH_A, "SCHA", "LEGACY_STAFF", "TEACHER_ADMIN", "ADM1", "Admin A", session_channel="STANDARD"),
            "STANDARD",
            None,
        ),
        "admin-mobile": (
            AuthenticatedERPIdentity(ADMIN_A, SCH_A, "SCHA", "LEGACY_STAFF", "TEACHER_ADMIN", "ADM1", "Admin A", session_channel="MOBILE", device_id=dev_admin),
            "MOBILE",
            dev_admin,
        ),
        "teacher-assigned-standard": (
            AuthenticatedERPIdentity(TEACHER_ASSIGNED, SCH_A, "SCHA", "LEGACY_STAFF", "TEACHER", "TCH1", "Class Teacher", session_channel="STANDARD"),
            "STANDARD",
            None,
        ),
        "teacher-assigned-mobile": (
            AuthenticatedERPIdentity(TEACHER_ASSIGNED, SCH_A, "SCHA", "LEGACY_STAFF", "TEACHER", "TCH1", "Class Teacher", session_channel="MOBILE", device_id=dev_t1),
            "MOBILE",
            dev_t1,
        ),
        "teacher-subject-mobile": (
            AuthenticatedERPIdentity(TEACHER_SUBJECT_ONLY, SCH_A, "SCHA", "LEGACY_STAFF", "TEACHER", "TCH2", "Subject Only", session_channel="MOBILE", device_id=dev_t2),
            "MOBILE",
            dev_t2,
        ),
        "transport-mgr": (
            AuthenticatedERPIdentity(TRANSPORT_MGR, SCH_A, "SCHA", "ERP_CASHIER", "TRANSPORT_MANAGER", "TRM1", "Transport Mgr", token_version=1, session_channel="STANDARD"),
            "STANDARD",
            None,
        ),
        "cashier-1": (
            AuthenticatedERPIdentity(CASHIER_1, SCH_A, "SCHA", "ERP_CASHIER", "CASHIER", "CSH1", "Cashier One", token_version=1, session_channel="STANDARD"),
            "STANDARD",
            None,
        ),
    }

    tok_svc = app.extensions["token_service"]
    issued_tokens: dict[str, str] = {}
    claims_to_identity: dict[str, AuthenticatedERPIdentity] = {}
    for key, (ident, ch, did) in identities.items():
        tok, _ = tok_svc.issue_access_token(
            user_id=ident.user_id,
            school_id=ident.school_id,
            identity_type=ident.identity_type,
            role=ident.role,
            token_version=ident.token_version,
            session_channel=ch,
            device_id=did,
        )
        issued_tokens[key] = tok
        claims_to_identity[ident.user_id + ":" + ch] = ident

    class _FakeAuthSvc:
        def verify_active_erp_identity(self, claims):
            return claims_to_identity[claims.sub + ":" + claims.session_channel]

    app.extensions["auth_service"] = _FakeAuthSvc()
    return app, issued_tokens, att_repo, tr_repo, audit_repo


def _headers(token: str, *, extra: dict[str, str] | None = None) -> dict[str, str]:
    h = {"Authorization": f"Bearer {token}"}
    if extra:
        h.update(extra)
    return h


# ---------------------------------------------------------------------------
# 1. Server-Signed Mobile Session Exchange & Tamper Resistance
# ---------------------------------------------------------------------------

def test_mobile_session_exchange_and_desktop_header_spoof_rejected():
    import hashlib

    legacy_provider = _FakeLegacyProvider(
        {
            "leg-teacher": VerifiedLegacyIdentity(TEACHER_ASSIGNED, SCH_A, "TEACHER", "teacher", "token"),
            "leg-admin": VerifiedLegacyIdentity(ADMIN_A, SCH_A, "TEACHER_ADMIN", "admin", "token"),
        }
    )
    app = create_app(
        "development",
        config_overrides={
            "TESTING": True,
            "ERP_SECRET_KEY": "test-erp-secret-step11-32bytes-key",
            "ERP_JWT_SECRET_KEY": "test-jwt-secret-step11-32bytes-key",
        },
        load_dotenv_file=False,
        legacy_identity_provider=legacy_provider,
    )
    fake_db = _FakeTxDB()
    audit_repo = _FakeAuditRepo()
    staff_map = {
        TEACHER_ASSIGNED: ERPStaffRow(TEACHER_ASSIGNED, SCH_A, "TCH1", "teachers", "Class Teacher", "TEACHER", None, None, "active", False, None),
        ADMIN_A: ERPStaffRow(ADMIN_A, SCH_A, "ADM1", "teachers", "Admin A", "TEACHER_ADMIN", None, None, "active", False, None),
    }

    class _StaffRepo:
        def get_by_id(self, cur, staff_id):
            return staff_map.get(staff_id)

    class _SchoolRepo:
        def get_by_id(self, cur, school_id):
            return ERPSchoolRow(SCH_A, "SCHA", "Alpha School", "ACTIVE", "APPROVED", None, None, None, None, False, None)

    approved_did = "60000000-0000-4000-8000-000000000011"
    raw_cred = "opaque-device-credential-high-entropy-step11h-secret-value"
    cred_hash = hashlib.sha256(raw_cred.encode("utf-8")).hexdigest()
    used_nonces: set[str] = set()

    class _DeviceRepo:
        def consume_nonce(self, cur, *, school_id, purpose, nonce_sha256, staff_id, ttl_seconds=900):
            key = f"{school_id}:{purpose}:{nonce_sha256}"
            if key in used_nonces:
                return False
            used_nonces.add(key)
            return True

        def get_by_id(self, cur, school_id, device_id, *, for_update=False):
            if school_id == SCH_A and device_id == approved_did:
                return MobileDeviceRow(
                    id=approved_did,
                    school_id=SCH_A,
                    staff_id=TEACHER_ASSIGNED,
                    staff_code="TCH1",
                    staff_name="Class Teacher",
                    staff_role="TEACHER",
                    staff_status="active",
                    device_label="Teacher Phone",
                    status="APPROVED",
                    claim_token_sha256=None,
                    claim_expires_at=None,
                    claim_token_used_at=datetime.now(timezone.utc),
                    credential_sha256=cred_hash,
                    credential_issued_at=datetime.now(timezone.utc),
                    approved_by=ADMIN_A,
                    approved_at=datetime.now(timezone.utc),
                    revoked_by=None,
                    revoked_at=None,
                    revoke_reason=None,
                    last_used_at=None,
                    created_at=datetime.now(timezone.utc),
                    updated_at=datetime.now(timezone.utc),
                )
            return None

        def touch_last_used(self, cur, *, school_id, device_id):
            return None

    auth_svc = AuthenticationService(
        db=fake_db,
        token_service=app.extensions["token_service"],
        legacy_provider=legacy_provider,
        school_repo=_SchoolRepo(),
        staff_repo=_StaffRepo(),
        audit_repo=audit_repo,
        mobile_device_repo=_DeviceRepo(),
    )

    std_res = auth_svc.exchange_legacy_token(legacy_token="leg-teacher")
    assert std_res["identity"]["session_channel"] == "STANDARD"
    std_claims = app.extensions["token_service"].verify_access_token(std_res["access_token"])
    assert std_claims.session_channel == "STANDARD"
    assert std_claims.device_id is None

    mob_res = auth_svc.exchange_legacy_token(
        legacy_token="leg-teacher",
        session_channel="MOBILE",
        device_id=approved_did,
        device_credential=raw_cred,
        exchange_nonce="nonce-exchange-0001",
    )
    assert mob_res["identity"]["session_channel"] == "MOBILE"
    assert mob_res["identity"]["device_id"] == approved_did
    mob_claims = app.extensions["token_service"].verify_access_token(mob_res["access_token"])
    assert mob_claims.session_channel == "MOBILE"
    assert mob_claims.device_id == approved_did

    from app.utils.exceptions import ConflictError, ForbiddenError

    with pytest.raises(ForbiddenError) as exc_bad_cred:
        auth_svc.exchange_legacy_token(
            legacy_token="leg-teacher",
            session_channel="MOBILE",
            device_id=approved_did,
            device_credential="wrong-credential-value-0000000000000000",
            exchange_nonce="nonce-exchange-0002",
        )
    assert exc_bad_cred.value.error_code == "MOBILE_DEVICE_CREDENTIAL_INVALID"

    with pytest.raises(ConflictError) as exc_replay:
        auth_svc.exchange_legacy_token(
            legacy_token="leg-teacher",
            session_channel="MOBILE",
            device_id=approved_did,
            device_credential=raw_cred,
            exchange_nonce="nonce-exchange-0001",
        )
    assert exc_replay.value.error_code == "NONCE_REPLAY_DETECTED"


# ---------------------------------------------------------------------------
# 2. Mobile Write vs Desktop Read-Only & Teacher Assigned-Class Access
# ---------------------------------------------------------------------------

def test_teacher_assigned_class_scope_and_mobile_vs_desktop_writes():
    app, tokens, att_repo, _, _ = _build_offline_app()
    client = app.test_client()
    today_iso = school_local_today().isoformat()

    # Teacher sees ONLY their actively assigned class-section (Class 5-A), not 5-B or 6-A
    r_cls = client.get("/api/erp/student-attendance/authorized-classes", headers=_headers(tokens["teacher-assigned-mobile"]))
    assert r_cls.status_code == 200
    cls_items = r_cls.get_json()["data"]["classes"]
    assert len(cls_items) == 1
    assert cls_items[0]["class_id"] == CLS_5 and cls_items[0]["section_id"] == SEC_A

    # Subject-only teacher (not in class_teacher_assignments) gets empty list and 403 on roster/mark
    r_sub_cls = client.get("/api/erp/student-attendance/authorized-classes", headers=_headers(tokens["teacher-subject-mobile"]))
    assert r_sub_cls.status_code == 200
    assert r_sub_cls.get_json()["data"]["classes"] == []

    r_sub_roster = client.get(
        f"/api/erp/student-attendance/roster?class_id={CLS_5}&section_id={SEC_A}",
        headers=_headers(tokens["teacher-subject-mobile"]),
    )
    assert r_sub_roster.status_code == 403
    assert r_sub_roster.get_json()["error"]["code"] == "ATTENDANCE_CLASS_FORBIDDEN"

    # Desktop STANDARD session CAN read roster & reports, but CANNOT mark even with spoofed headers
    r_desk_roster = client.get(
        f"/api/erp/student-attendance/roster?class_id={CLS_5}&section_id={SEC_A}",
        headers=_headers(tokens["teacher-assigned-standard"]),
    )
    assert r_desk_roster.status_code == 200
    students = r_desk_roster.get_json()["data"]["students"]
    assert [s["student_id"] for s in students] == [STU_1, STU_2]
    assert students[0]["roll_no"] == "1" and students[0]["full_name"] == "Aarav Sharma"

    r_desk_spoof = client.post(
        "/api/erp/student-attendance/mark",
        headers=_headers(
            tokens["teacher-assigned-standard"],
            extra={"User-Agent": "IndicPro-Mobile-Android/2.0", "X-Platform": "mobile", "X-ERP-Session-Channel": "MOBILE"},
        ),
        json={
            "class_id": CLS_5,
            "section_id": SEC_A,
            "attendance_date": today_iso,
            "records": [{"student_id": STU_1, "status": "PRESENT"}],
        },
    )
    assert r_desk_spoof.status_code == 403
    assert r_desk_spoof.get_json()["error"]["code"] == "MOBILE_ATTENDANCE_SESSION_REQUIRED"

    # Mobile assigned teacher cannot mark an unassigned section (5-B)
    r_unassigned_mark = client.post(
        "/api/erp/student-attendance/mark",
        headers=_headers(tokens["teacher-assigned-mobile"]),
        json={
            "class_id": CLS_5,
            "section_id": SEC_B,
            "attendance_date": today_iso,
            "records": [{"student_id": STU_3_OTHER_CLASS, "status": "PRESENT"}],
        },
    )
    assert r_unassigned_mark.status_code == 403
    assert r_unassigned_mark.get_json()["error"]["code"] == "ATTENDANCE_CLASS_FORBIDDEN"

    # Cannot smuggle student enrolled in another class into 5-A submission
    r_wrong_student = client.post(
        "/api/erp/student-attendance/mark",
        headers=_headers(tokens["teacher-assigned-mobile"]),
        json={
            "class_id": CLS_5,
            "section_id": SEC_A,
            "attendance_date": today_iso,
            "records": [{"student_id": STU_3_OTHER_CLASS, "status": "PRESENT"}],
        },
    )
    assert r_wrong_student.status_code == 400
    assert r_wrong_student.get_json()["error"]["code"] == "STUDENT_NOT_ENROLLED_IN_CLASS"

    # Valid mobile bulk submission succeeds atomically
    r_ok = client.post(
        "/api/erp/student-attendance/mark",
        headers=_headers(tokens["teacher-assigned-mobile"]),
        json={
            "class_id": CLS_5,
            "section_id": SEC_A,
            "attendance_date": today_iso,
            "records": [
                {"student_id": STU_1, "status": "PRESENT"},
                {"student_id": STU_2, "status": "LEAVE", "remarks": "Medical"},
            ],
        },
    )
    assert r_ok.status_code == 201
    assert r_ok.get_json()["data"]["inserted_count"] == 2
    assert len(att_repo.records) == 2


# ---------------------------------------------------------------------------
# 3. Duplicate Prevention, Historical Edit Restrictions & Corrections
# ---------------------------------------------------------------------------

def test_duplicate_prevention_same_day_update_and_admin_corrections():
    app, tokens, att_repo, _, audit_repo = _build_offline_app()
    client = app.test_client()
    today = school_local_today()
    today_iso = today.isoformat()
    yesterday_iso = (today - timedelta(days=1)).isoformat()

    # Duplicate student inside single batch -> 400 + atomic rollback (0 saved)
    r_dup_batch = client.post(
        "/api/erp/student-attendance/mark",
        headers=_headers(tokens["teacher-assigned-mobile"]),
        json={
            "class_id": CLS_5,
            "section_id": SEC_A,
            "attendance_date": today_iso,
            "records": [
                {"student_id": STU_1, "status": "PRESENT"},
                {"student_id": STU_1, "status": "ABSENT"},
            ],
        },
    )
    assert r_dup_batch.status_code == 400
    assert r_dup_batch.get_json()["error"]["code"] == "DUPLICATE_STUDENT_IN_BATCH"
    assert len(att_repo.records) == 0

    # Mark today's attendance cleanly
    r1 = client.post(
        "/api/erp/student-attendance/mark",
        headers=_headers(tokens["teacher-assigned-mobile"]),
        json={
            "class_id": CLS_5,
            "section_id": SEC_A,
            "attendance_date": today_iso,
            "records": [
                {"student_id": STU_1, "status": "PRESENT"},
                {"student_id": STU_2, "status": "ABSENT"},
            ],
        },
    )
    assert r1.status_code == 201

    # Re-submitting without allow_same_day_update=True -> 409 Conflict
    r_dup_db = client.post(
        "/api/erp/student-attendance/mark",
        headers=_headers(tokens["teacher-assigned-mobile"]),
        json={
            "class_id": CLS_5,
            "section_id": SEC_A,
            "attendance_date": today_iso,
            "records": [{"student_id": STU_2, "status": "LEAVE"}],
        },
    )
    assert r_dup_db.status_code == 409
    assert r_dup_db.get_json()["error"]["code"] == "DUPLICATE_ATTENDANCE_EXISTS"

    # Teacher CAN do same-day update within assigned class with explicit flag
    r_same_day = client.post(
        "/api/erp/student-attendance/mark",
        headers=_headers(tokens["teacher-assigned-mobile"]),
        json={
            "class_id": CLS_5,
            "section_id": SEC_A,
            "attendance_date": today_iso,
            "allow_same_day_update": True,
            "records": [
                {"student_id": STU_1, "status": "PRESENT"},
                {"student_id": STU_2, "status": "LEAVE", "remarks": "Parent called"},
            ],
        },
    )
    assert r_same_day.status_code == 201
    assert r_same_day.get_json()["data"]["same_day_updated_count"] == 1
    assert len(att_repo.records) == 2

    # Teacher CANNOT mark or update yesterday or use /correct
    r_hist = client.post(
        "/api/erp/student-attendance/mark",
        headers=_headers(tokens["teacher-assigned-mobile"]),
        json={
            "class_id": CLS_5,
            "section_id": SEC_A,
            "attendance_date": yesterday_iso,
            "records": [{"student_id": STU_1, "status": "PRESENT"}],
        },
    )
    assert r_hist.status_code == 403
    assert r_hist.get_json()["error"]["code"] == "ATTENDANCE_HISTORICAL_EDIT_FORBIDDEN"

    r_teacher_correct = client.post(
        "/api/erp/student-attendance/correct",
        headers=_headers(tokens["teacher-assigned-mobile"]),
        json={"student_id": STU_1, "attendance_date": today_iso, "status": "ABSENT", "reason": "Try"},
    )
    assert r_teacher_correct.status_code == 403

    # TEACHER_ADMIN sees all school classes, marks unassigned class 5-B, and corrects past/same-day with mandatory reason
    r_admin_cls = client.get("/api/erp/student-attendance/authorized-classes", headers=_headers(tokens["admin-mobile"]))
    assert r_admin_cls.status_code == 200
    assert len(r_admin_cls.get_json()["data"]["classes"]) == 3

    r_admin_past = client.post(
        "/api/erp/student-attendance/mark",
        headers=_headers(tokens["admin-mobile"]),
        json={
            "class_id": CLS_5,
            "section_id": SEC_B,
            "attendance_date": yesterday_iso,
            "records": [{"student_id": STU_3_OTHER_CLASS, "status": "ABSENT"}],
        },
    )
    assert r_admin_past.status_code == 201

    # Desktop admin CANNOT call /correct; Mobile admin without reason rejected 400
    r_admin_desk_corr = client.post(
        "/api/erp/student-attendance/correct",
        headers=_headers(tokens["admin-standard"]),
        json={"student_id": STU_3_OTHER_CLASS, "attendance_date": yesterday_iso, "status": "PRESENT", "reason": "Late verification"},
    )
    assert r_admin_desk_corr.status_code == 403
    assert r_admin_desk_corr.get_json()["error"]["code"] == "MOBILE_ATTENDANCE_SESSION_REQUIRED"

    r_admin_corr_no_reason = client.post(
        "/api/erp/student-attendance/correct",
        headers=_headers(tokens["admin-mobile"]),
        json={"student_id": STU_3_OTHER_CLASS, "attendance_date": yesterday_iso, "status": "PRESENT", "reason": "   "},
    )
    assert r_admin_corr_no_reason.status_code == 400

    r_admin_corr_ok = client.post(
        "/api/erp/student-attendance/correct",
        headers=_headers(tokens["admin-mobile"]),
        json={"student_id": STU_3_OTHER_CLASS, "attendance_date": yesterday_iso, "status": "PRESENT", "reason": "Biometric verification at gate"},
    )
    assert r_admin_corr_ok.status_code == 200
    corr_data = r_admin_corr_ok.get_json()["data"]
    assert corr_data["previous_status"] == "ABSENT"
    assert corr_data["record"]["status"] == "PRESENT"
    assert any(e["action"] == "STUDENT_ATTENDANCE_CORRECTED" for e in audit_repo.events)


# ---------------------------------------------------------------------------
# 4. Reports, Unmarked Days & Historical Preservation Across Promotion
# ---------------------------------------------------------------------------

def test_reports_calculations_unmarked_days_and_historical_promotion():
    app, tokens, att_repo, _, _ = _build_offline_app()
    client = app.test_client()

    with app.extensions["db"].transaction() as conn:
        with conn.cursor() as cur:
            # 3 marked days for STU_1 in AY_CURR across a 30-day month -> 2 PRESENT, 1 ABSENT = 66.67%
            # (27 unmarked days MUST NOT count as ABSENT)
            att_repo.insert_attendance(
                cur,
                school_id=SCH_A,
                student_id=STU_1,
                academic_year_id=AY_CURR,
                class_id=CLS_5,
                section_id=SEC_A,
                attendance_date=date(2026, 7, 1),
                status="PRESENT",
                marked_by=TEACHER_ASSIGNED,
                remarks=None,
            )
            att_repo.insert_attendance(
                cur,
                school_id=SCH_A,
                student_id=STU_1,
                academic_year_id=AY_CURR,
                class_id=CLS_5,
                section_id=SEC_A,
                attendance_date=date(2026, 7, 2),
                status="PRESENT",
                marked_by=TEACHER_ASSIGNED,
                remarks=None,
            )
            att_repo.insert_attendance(
                cur,
                school_id=SCH_A,
                student_id=STU_1,
                academic_year_id=AY_CURR,
                class_id=CLS_5,
                section_id=SEC_A,
                attendance_date=date(2026, 7, 3),
                status="ABSENT",
                marked_by=TEACHER_ASSIGNED,
                remarks=None,
            )
            # Historical record from prior year (enrollment status = PROMOTED)
            att_repo.insert_attendance(
                cur,
                school_id=SCH_A,
                student_id=STU_1,
                academic_year_id=AY_PREV,
                class_id=CLS_5,
                section_id=SEC_A,
                attendance_date=date(2025, 8, 10),
                status="PRESENT",
                marked_by=TEACHER_ASSIGNED,
                remarks=None,
            )

    # Desktop STANDARD admin reads all 4 report views
    r_pct = client.get(
        f"/api/erp/student-attendance/reports/student_percentage?academic_year_id={AY_CURR}&student_id={STU_1}",
        headers=_headers(tokens["admin-standard"]),
    )
    assert r_pct.status_code == 200
    assert r_pct.headers["Cache-Control"] == "private, no-store"
    row = r_pct.get_json()["data"]["rows"][0]
    assert row["total_marked_days"] == 3
    assert row["present_days"] == 2
    assert row["absent_days"] == 1
    assert row["attendance_percentage"] == "66.67"
    assert r_pct.get_json()["data"]["calculation_rule"]["unmarked_days_counted_as_absent"] is False

    for rep in ("daily", "monthly", "class_summary"):
        rr = client.get(
            f"/api/erp/student-attendance/reports/{rep}?academic_year_id={AY_CURR}",
            headers=_headers(tokens["admin-standard"]),
        )
        assert rr.status_code == 200
        assert rr.get_json()["data"]["count"] >= 1

    # Historical attendance preserved after student moved to PROMOTED status in AY_PREV
    r_hist_prev = client.get(
        f"/api/erp/student-attendance/history?academic_year_id={AY_PREV}&student_id={STU_1}",
        headers=_headers(tokens["admin-standard"]),
    )
    assert r_hist_prev.status_code == 200
    assert r_hist_prev.get_json()["data"]["count"] == 1
    assert r_hist_prev.get_json()["data"]["records"][0]["attendance_date"] == "2025-08-10"


# ---------------------------------------------------------------------------
# 5. Cross-School Tenant Isolation & Transport Role Restrictions
# ---------------------------------------------------------------------------

def test_cross_school_isolation_and_role_boundaries():
    app, tokens, _, _, _ = _build_offline_app()
    client = app.test_client()

    r_cross = client.get(
        f"/api/erp/student-attendance/authorized-classes?school_id={SCH_B}",
        headers=_headers(tokens["admin-standard"]),
    )
    assert r_cross.status_code == 403
    assert r_cross.get_json()["error"]["code"] == "CROSS_TENANT_FORBIDDEN"

    # TRANSPORT_MANAGER cannot access student attendance; CASHIER cannot access transport writes
    r_tr_att = client.get("/api/erp/student-attendance/authorized-classes", headers=_headers(tokens["transport-mgr"]))
    assert r_tr_att.status_code == 403

    r_cashier_tr = client.post(
        "/api/erp/transport/vehicles",
        headers=_headers(tokens["cashier-1"]),
        json={"registration_no": "KA01AB9999", "capacity": 40},
    )
    assert r_cashier_tr.status_code == 403


# ---------------------------------------------------------------------------
# 6. Transport Management CRUD & Billing Sync Integration
# ---------------------------------------------------------------------------

def test_transport_crud_and_student_fee_assignments_billing_sync():
    app, tokens, _, tr_repo, _ = _build_offline_app(has_transport_fee_head=True)
    client = app.test_client()

    # Create vehicle (uses IDGenerator VEHICLE -> VEH-0001)
    rv = client.post(
        "/api/erp/transport/vehicles",
        headers=_headers(tokens["transport-mgr"]),
        json={
            "registration_no": "KA01ER1234",
            "vehicle_type": "BUS",
            "capacity": 45,
            "driver_name": "Ramesh Kumar",
            "driver_phone": "9876543210",
        },
    )
    assert rv.status_code == 201
    veh = rv.get_json()["data"]["vehicle"]
    assert veh["vehicle_code"] == "VEH-0001"
    assert veh["registration_no"] == "KA01ER1234"

    # Duplicate registration fails 409
    rv_dup = client.post(
        "/api/erp/transport/vehicles",
        headers=_headers(tokens["transport-mgr"]),
        json={"registration_no": "ka01er1234", "capacity": 30},
    )
    assert rv_dup.status_code == 409

    # Create route (uses IDGenerator ROUTE -> RTE-0001) & two stops
    rr = client.post(
        "/api/erp/transport/routes",
        headers=_headers(tokens["transport-mgr"]),
        json={"route_name": "Indiranagar Express", "vehicle_id": veh["id"], "default_monthly_fee": "1500.00"},
    )
    assert rr.status_code == 201
    route = rr.get_json()["data"]["route"]
    assert route["route_code"] == "RTE-0001"
    assert route["driver_name"] == "Ramesh Kumar"

    rs1 = client.post(
        f"/api/erp/transport/routes/{route['id']}/stops",
        headers=_headers(tokens["transport-mgr"]),
        json={"stop_name": "Domlur Flyover", "stop_order": 1, "pickup_time": "07:15", "drop_time": "15:45", "monthly_fee": "1800.00"},
    )
    assert rs1.status_code == 201
    stop1 = rs1.get_json()["data"]["stop"]

    # Assign student -> picks stop monthly fee (1800.00) & syncs to student_fee_assignments
    ra = client.post(
        "/api/erp/transport/assignments",
        headers=_headers(tokens["transport-mgr"]),
        json={
            "student_id": STU_1,
            "academic_year_id": AY_CURR,
            "route_id": route["id"],
            "stop_id": stop1["id"],
            "effective_from": "2026-07-01",
        },
    )
    assert ra.status_code == 201
    asgn_data = ra.get_json()["data"]
    assert asgn_data["assignment"]["effective_monthly_fee"] == "1800.00"
    assert asgn_data["billing_sync"]["action"] == "UPSERTED_OVERRIDE"
    assert tr_repo.fee_assignments[-1]["override_amount"] == "1800.00"

    # Deleting stop in use returns 409
    r_del_stop = client.delete(
        f"/api/erp/transport/routes/{route['id']}/stops/{stop1['id']}",
        headers=_headers(tokens["transport-mgr"]),
    )
    assert r_del_stop.status_code == 409

    # Pausing transport assignment deactivates active transport fee assignment without deleting assignment
    asgn_id = asgn_data["assignment"]["id"]
    r_pause = client.patch(
        f"/api/erp/transport/assignments/{asgn_id}",
        headers=_headers(tokens["transport-mgr"]),
        json={"status": "PAUSED"},
    )
    assert r_pause.status_code == 200
    assert r_pause.get_json()["data"]["assignment"]["status"] == "PAUSED"
    assert r_pause.get_json()["data"]["billing_sync"]["action"] == "DEACTIVATED"
    assert all(not fa["is_active"] for fa in tr_repo.fee_assignments)


def test_step11_permissions_and_future_namespaces():
    for perm in (
        "transport:routes:read",
        "transport:routes:write",
        "transport:assignments:read",
        "transport:assignments:write",
        "attendance:student:read",
        "attendance:student:mark",
        "attendance:student:correct",
        "attendance:student:reports:read",
    ):
        assert perm in SCHOOL_ACTIVE_PERMISSIONS
        assert perm in ROLE_PERMISSIONS["TEACHER_ADMIN"]
    assert "attendance:student:mark" in ROLE_PERMISSIONS["TEACHER"]
    assert "attendance:student:correct" not in ROLE_PERMISSIONS["TEACHER"]
    assert len(FUTURE_PERMISSION_NAMESPACES["student_attendance"]) >= 2
    assert len(FUTURE_PERMISSION_NAMESPACES["transport"]) >= 2


def test_repositories_use_valid_base_repository_fetch_methods():
    executed: list[str] = []

    class _Cur:
        def execute(self, sql, params=()):
            executed.append(sql)

        def fetchone(self):
            return None

        def fetchall(self):
            return []

    tr = TransportRepository()
    att = StudentAttendanceRepository()
    c = _Cur()
    assert tr.list_vehicles(c, SCH_A) == []
    assert tr.get_vehicle(c, SCH_A, "v1") is None
    assert tr.list_routes(c, SCH_A) == []
    assert tr.list_assignments(c, SCH_A) == []
    assert att.list_authorized_classes_for_teacher(c, school_id=SCH_A, teacher_id=TEACHER_ASSIGNED) == []
    assert att.list_all_school_classes(c, school_id=SCH_A, academic_year_id=AY_CURR, academic_year_code="2026-27") == []
    assert att.list_history(c, school_id=SCH_A) == []
    assert att.report_daily(c, school_id=SCH_A) == []
    assert att.report_monthly(c, school_id=SCH_A) == []
    assert att.report_class_summary(c, school_id=SCH_A) == []
    assert att.report_student_percentage(c, school_id=SCH_A) == []
    assert len(executed) == 11


def test_step11_live_postgres_constraints_configured_online():
    pytest.skip("Deferred to final live online PostgreSQL staging validation per Step 11 instructions.")


def test_step11_live_postgres_attendance_rls_and_trigger_configured_online():
    pytest.skip("Deferred to final live online PostgreSQL staging validation per Step 11 instructions.")
