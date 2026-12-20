"""Step 12 Centralized Reports Hub, School Admin Dashboard & Non-Test Platform Summary Service."""

from __future__ import annotations

from datetime import date
from typing import Any

from app.auth.permissions import get_permissions_for_role
from app.database.pool import DatabaseManager
from app.repositories.centralized_report_repository import CentralizedReportRepository
from app.repositories.communication_repository import CommunicationRepository
from app.repositories.payment_reporting_repository import PaymentReportingRepository
from app.services.billing_math import ZERO, money_str, to_money
from app.services.billing_report_service import BillingReportService
from app.services.entitlement_service import EntitlementService
from app.services.payment_reporting_service import PaymentReportingService
from app.services.receipt_service import ReceiptService
from app.services.student_attendance_service import StudentAttendanceService, school_local_today
from app.utils.exceptions import ForbiddenError, NotFoundError, ValidationError
from app.utils.validators import parse_uuid

REPORT_CATALOG_SPECS: tuple[dict[str, Any], ...] = (
    {
        "report_key": "student_directory",
        "category": "STUDENTS_AND_ADMISSIONS",
        "title": "Student Directory & Enrollment Register",
        "module_key": "STUDENTS",
        "required_permission": "students:read",
        "allowed_roles": ("TEACHER_ADMIN", "TEACHER"),
        "filters": ("academic_year_id", "class_id", "section_id", "status"),
    },
    {
        "report_key": "admission_summary",
        "category": "STUDENTS_AND_ADMISSIONS",
        "title": "Admission Applications & Status Summary",
        "module_key": "ADMISSION",
        "required_permission": "admissions:read",
        "allowed_roles": ("TEACHER_ADMIN",),
        "filters": ("academic_year_id", "class_id", "status", "from_date", "to_date"),
    },
    {
        "report_key": "class_strength",
        "category": "ACADEMICS",
        "title": "Class & Section Strength Summary",
        "module_key": "STUDENTS",
        "required_permission": "academics:classes:read",
        "allowed_roles": ("TEACHER_ADMIN", "TEACHER"),
        "filters": ("academic_year_id", "class_id", "section_id", "status"),
    },
    {
        "report_key": "fee_collections",
        "category": "FEES_AND_PAYMENTS",
        "title": "Fee Collections (Daily, Mode, Class & Cashier)",
        "module_key": "PAYMENTS",
        "required_permission": "payments:reports:read",
        "allowed_roles": ("TEACHER_ADMIN", "CASHIER"),
        "filters": ("sub_report", "from_date", "to_date", "academic_year_id", "class_id", "student_id", "cashier_id"),
    },
    {
        "report_key": "fee_outstanding",
        "category": "FEES_AND_PAYMENTS",
        "title": "Fee Outstanding Dues",
        "module_key": "BILLING",
        "required_permission": "reports:finance:read",
        "allowed_roles": ("TEACHER_ADMIN",),
        "filters": ("sub_report", "academic_year_id", "class_id", "student_id", "only_with_dues"),
    },
    {
        "report_key": "fee_demand",
        "category": "FEES_AND_PAYMENTS",
        "title": "Fee Demand, Concessions & Invoice Status",
        "module_key": "BILLING",
        "required_permission": "reports:finance:read",
        "allowed_roles": ("TEACHER_ADMIN",),
        "filters": ("sub_report", "academic_year_id", "class_id", "student_id", "status"),
    },
    {
        "report_key": "payment_exceptions",
        "category": "PAYMENTS_RECEIPTS_AND_REFUNDS",
        "title": "Refunds, Reversals & Cheque Status Register",
        "module_key": "PAYMENTS",
        "required_permission": "payments:reports:read",
        "allowed_roles": ("TEACHER_ADMIN", "CASHIER"),
        "filters": ("from_date", "to_date", "academic_year_id", "class_id", "student_id", "cashier_id"),
    },
    {
        "report_key": "receipt_register",
        "category": "PAYMENTS_RECEIPTS_AND_REFUNDS",
        "title": "Fee Receipt Register",
        "module_key": "PAYMENTS",
        "required_permission": "payments:receipts:read",
        "allowed_roles": ("TEACHER_ADMIN", "CASHIER"),
        "filters": ("from_date", "to_date", "student_id", "payment_mode", "receipt_status", "search"),
    },
    {
        "report_key": "student_attendance",
        "category": "STUDENT_ATTENDANCE",
        "title": "Student Attendance (Daily, Monthly, Class & Percentage)",
        "module_key": "STUDENT_ATTENDANCE",
        "required_permission": "attendance:student:reports:read",
        "allowed_roles": ("TEACHER_ADMIN", "TEACHER"),
        "filters": ("sub_report", "academic_year_id", "class_id", "section_id", "student_id", "from_date", "to_date"),
    },
    {
        "report_key": "exam_results_summary",
        "category": "EXAMINATIONS",
        "title": "Examination & Student Results Summary",
        "module_key": "EXAMS",
        "required_permission": "exams:results:read",
        "allowed_roles": ("TEACHER_ADMIN", "TEACHER"),
        "filters": ("academic_year_id", "exam_id", "class_id", "section_id", "status"),
    },
    {
        "report_key": "transport_route_occupancy",
        "category": "TRANSPORT",
        "title": "Transport Route Occupancy & Monthly Revenue",
        "module_key": "TRANSPORT",
        "required_permission": "transport:routes:read",
        "allowed_roles": ("TEACHER_ADMIN", "TRANSPORT_MANAGER"),
        "filters": ("route_id", "status"),
    },
)

STUDENT_ATTENDANCE_ALIASES: dict[str, str] = {
    "student_attendance_daily": "daily",
    "student_attendance_monthly": "monthly",
    "student_attendance_class_summary": "class_summary",
    "student_attendance_percentage": "student_percentage",
}


def _parse_optional_iso_date(raw: str | None, field_name: str) -> date | None:
    if not raw or not raw.strip():
        return None
    try:
        return date.fromisoformat(raw.strip())
    except ValueError as exc:
        raise ValidationError(f"Query parameter '{field_name}' must be a valid YYYY-MM-DD date.") from exc


class CentralizedReportService:
    """Unified report catalogue, delegated domain report execution, and consolidated school dashboard."""

    def __init__(
        self,
        *,
        db: DatabaseManager,
        entitlement_service: EntitlementService,
        billing_report_service: BillingReportService,
        payment_reporting_service: PaymentReportingService,
        receipt_service: ReceiptService,
        student_attendance_service: StudentAttendanceService,
        repo: CentralizedReportRepository | None = None,
        comm_repo: CommunicationRepository | None = None,
        payment_reporting_repo: PaymentReportingRepository | None = None,
    ) -> None:
        self._db = db
        self._entitlement_service = entitlement_service
        self._billing_report_service = billing_report_service
        self._payment_reporting_service = payment_reporting_service
        self._receipt_service = receipt_service
        self._student_attendance_service = student_attendance_service
        self._repo = repo or CentralizedReportRepository()
        self._comm_repo = comm_repo or CommunicationRepository()
        self._payment_reporting_repo = payment_reporting_repo or PaymentReportingRepository()

    @staticmethod
    def _pagination_meta(limit: int, offset: int, returned: int, total: int) -> dict[str, Any]:
        return {
            "limit": limit,
            "offset": offset,
            "returned_count": returned,
            "total_count": total,
            "has_more": (offset + returned) < total,
        }

    def get_catalog(self, *, school_id: str, actor_role: str) -> dict[str, Any]:
        role_upper = (actor_role or "").strip().upper()
        granted = get_permissions_for_role(role_upper)
        eff = self._entitlement_service.get_effective_access(school_id)
        mod_map = eff.get("modules", {})

        items: list[dict[str, Any]] = []
        for spec in REPORT_CATALOG_SPECS:
            if role_upper not in spec["allowed_roles"] or spec["required_permission"] not in granted:
                continue
            mod_state = mod_map.get(spec["module_key"], {})
            available = bool(mod_state.get("effective_enabled", False))
            items.append(
                {
                    "report_key": spec["report_key"],
                    "category": spec["category"],
                    "title": spec["title"],
                    "module_key": spec["module_key"],
                    "available": available,
                    "unavailable_reason": None if available else (mod_state.get("blocked_reason") or "MODULE_DISABLED"),
                    "supported_filters": list(spec["filters"]),
                }
            )

        external_reports: list[dict[str, Any]] = []
        if role_upper == "TEACHER_ADMIN":
            staff_att = mod_map.get("STAFF_ATTENDANCE", {})
            external_reports.append(
                {
                    "report_key": "staff_attendance",
                    "category": "STAFF_ATTENDANCE",
                    "title": "Staff QR & Face Attendance Reports",
                    "provider": "LEGACY_ATTENDANCE_API",
                    "module_key": "STAFF_ATTENDANCE",
                    "available": bool(staff_att.get("effective_enabled", False)),
                    "note": "Served directly through the existing authorized Staff Attendance API without cross-database ERP queries.",
                }
            )

        return {"reports": items, "external_reports": external_reports, "count": len(items)}

    def run_report(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        report_key: str,
        params: dict[str, Any],
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        role_upper = (actor_role or "").strip().upper()
        clean_key = (report_key or "").strip().lower()
        forced_sub_report: str | None = None
        if clean_key in STUDENT_ATTENDANCE_ALIASES:
            forced_sub_report = STUDENT_ATTENDANCE_ALIASES[clean_key]
            clean_key = "student_attendance"

        spec = next((s for s in REPORT_CATALOG_SPECS if s["report_key"] == clean_key), None)
        if spec is None:
            raise NotFoundError(f"Unknown report '{report_key}'.")

        granted = get_permissions_for_role(role_upper)
        if role_upper not in spec["allowed_roles"] or spec["required_permission"] not in granted:
            raise ForbiddenError(
                "Insufficient role permissions for the requested report.",
                error_code="INSUFFICIENT_PERMISSION",
            )

        # Enforce underlying domain module entitlement
        self._entitlement_service.assert_access(
            school_id=school_id,
            module_key=spec["module_key"],
            domain_scope="ERP",
            http_method="GET",
        )

        from_str = params.get("from_date") or params.get("start_date")
        to_str = params.get("to_date") or params.get("end_date")
        from_dt = _parse_optional_iso_date(from_str, "from_date")
        to_dt = _parse_optional_iso_date(to_str, "to_date")
        if from_dt and to_dt and from_dt > to_dt:
            raise ValidationError("from_date cannot be after to_date.", error_code="INVALID_DATE_RANGE")

        ay_id = parse_uuid(params["academic_year_id"], "academic_year_id") if params.get("academic_year_id") else None
        cls_id = parse_uuid(params["class_id"], "class_id") if params.get("class_id") else None
        sec_id = parse_uuid(params["section_id"], "section_id") if params.get("section_id") else None
        stu_id = parse_uuid(params["student_id"], "student_id") if params.get("student_id") else None
        raw_status = params["status"].strip().upper() if params.get("status") and str(params["status"]).strip() else None

        # 1. Delegated Authoritative Financial & Attendance Reports (zero duplicated SQL)
        if clean_key == "fee_collections":
            sub = (params.get("sub_report") or "daily").strip().lower()
            if sub not in ("daily", "payment_modes", "classes", "cashiers", "students"):
                raise ValidationError("sub_report for fee_collections must be daily, payment_modes, classes, cashiers, or students.")
            delegated = self._payment_reporting_service.generate_collection_report(
                school_id=school_id,
                actor_id=actor_id,
                actor_role=role_upper,
                report_name=sub,
                filters={
                    "from_date": from_str,
                    "to_date": to_str,
                    "academic_year_id": ay_id,
                    "class_id": cls_id,
                    "student_id": stu_id,
                    "cashier_id": params.get("cashier_id"),
                },
                limit=limit,
                offset=offset,
            )
            return {"report_key": clean_key, "sub_report": sub, **delegated}

        if clean_key == "payment_exceptions":
            delegated = self._payment_reporting_service.generate_collection_report(
                school_id=school_id,
                actor_id=actor_id,
                actor_role=role_upper,
                report_name="refunds_reversals_cheques",
                filters={
                    "from_date": from_str,
                    "to_date": to_str,
                    "academic_year_id": ay_id,
                    "class_id": cls_id,
                    "student_id": stu_id,
                    "cashier_id": params.get("cashier_id"),
                },
                limit=limit,
                offset=offset,
            )
            return {"report_key": clean_key, **delegated}

        if clean_key == "receipt_register":
            delegated = self._receipt_service.list_receipts(
                school_id=school_id,
                actor_id=actor_id,
                actor_role=role_upper,
                filters={
                    "from_date": from_str,
                    "to_date": to_str,
                    "student_id": stu_id,
                    "payment_mode": params.get("payment_mode"),
                    "receipt_status": params.get("receipt_status") or raw_status,
                    "search": params.get("search"),
                },
                limit=limit,
                offset=offset,
            )
            return {"report_key": clean_key, **delegated}

        if clean_key == "fee_outstanding":
            sub = (params.get("sub_report") or "class_outstanding").strip().lower()
            if sub not in ("class_outstanding", "student_outstanding", "session_outstanding"):
                raise ValidationError("sub_report for fee_outstanding must be class_outstanding, student_outstanding, or session_outstanding.")
            only_dues = str(params.get("only_with_dues") or "").strip().lower() in ("true", "1", "yes")
            delegated = self._billing_report_service.generate_report(
                school_id,
                sub,
                academic_year_id=ay_id,
                class_id=cls_id,
                student_id=stu_id,
                only_with_dues=only_dues,
                limit=limit,
                offset=offset,
            )
            return {"report_key": clean_key, "sub_report": sub, **delegated}

        if clean_key == "fee_demand":
            sub = (params.get("sub_report") or "fee_head_demand").strip().lower()
            if sub not in ("fee_head_demand", "student_demand", "concession_summary", "invoice_status_summary"):
                raise ValidationError("sub_report for fee_demand must be fee_head_demand, student_demand, concession_summary, or invoice_status_summary.")
            delegated = self._billing_report_service.generate_report(
                school_id,
                sub,
                academic_year_id=ay_id,
                class_id=cls_id,
                student_id=stu_id,
                status=raw_status,
                limit=limit,
                offset=offset,
            )
            return {"report_key": clean_key, "sub_report": sub, **delegated}

        if clean_key == "student_attendance":
            sub = forced_sub_report or (params.get("sub_report") or "class_summary").strip().lower()
            delegated = self._student_attendance_service.get_report(
                school_id=school_id,
                actor_id=actor_id,
                actor_role=role_upper,
                report_name=sub,
                academic_year_id=ay_id,
                class_id=cls_id,
                section_id=sec_id,
                student_id=stu_id,
                start_date=from_str,
                end_date=to_str,
                limit=limit,
                offset=offset,
            )
            return {"report_key": clean_key, "sub_report": sub, **delegated}

        # 2. View / Aggregate Queries for Remaining Domains
        teacher_scope_id = actor_id if role_upper == "TEACHER" else None
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                if clean_key == "student_directory":
                    items, total = self._repo.query_student_directory(
                        cur,
                        school_id=school_id,
                        academic_year_id=ay_id,
                        class_id=cls_id,
                        section_id=sec_id,
                        status=raw_status,
                        teacher_scope_id=teacher_scope_id,
                        limit=limit,
                        offset=offset,
                    )
                    return {
                        "report_key": clean_key,
                        "scope": "ASSIGNED_CLASSES_ONLY" if teacher_scope_id else "SCHOOL_WIDE",
                        "items": items,
                        "pagination": self._pagination_meta(limit, offset, len(items), total),
                    }

                if clean_key == "admission_summary":
                    summary, items, total = self._repo.query_admission_summary(
                        cur,
                        school_id=school_id,
                        academic_year_id=ay_id,
                        class_id=cls_id,
                        status=raw_status,
                        from_date=from_dt,
                        to_date=to_dt,
                        limit=limit,
                        offset=offset,
                    )
                    return {
                        "report_key": clean_key,
                        "summary": summary,
                        "items": items,
                        "pagination": self._pagination_meta(limit, offset, len(items), total),
                    }

                if clean_key == "class_strength":
                    resolved_ay = ay_id or self._repo.resolve_active_academic_year_id(cur, school_id)
                    if not resolved_ay:
                        raise NotFoundError("Active academic year not found for school.")
                    enr_st = raw_status or "ACTIVE"
                    summary, items, total = self._repo.query_class_strength(
                        cur,
                        school_id=school_id,
                        academic_year_id=resolved_ay,
                        class_id=cls_id,
                        section_id=sec_id,
                        enrollment_status=enr_st,
                        teacher_scope_id=teacher_scope_id,
                        limit=limit,
                        offset=offset,
                    )
                    return {
                        "report_key": clean_key,
                        "scope": "ASSIGNED_CLASSES_ONLY" if teacher_scope_id else "SCHOOL_WIDE",
                        "summary": summary,
                        "items": items,
                        "pagination": self._pagination_meta(limit, offset, len(items), total),
                    }

                if clean_key == "exam_results_summary":
                    exam_id = parse_uuid(params["exam_id"], "exam_id") if params.get("exam_id") else None
                    items, total = self._repo.query_exam_results_summary(
                        cur,
                        school_id=school_id,
                        academic_year_id=ay_id,
                        exam_id=exam_id,
                        class_id=cls_id,
                        section_id=sec_id,
                        status=raw_status,
                        teacher_scope_id=teacher_scope_id,
                        limit=limit,
                        offset=offset,
                    )
                    return {
                        "report_key": clean_key,
                        "scope": "ASSIGNED_CLASSES_ONLY" if teacher_scope_id else "SCHOOL_WIDE",
                        "items": items,
                        "pagination": self._pagination_meta(limit, offset, len(items), total),
                    }

                if clean_key == "transport_route_occupancy":
                    route_id = parse_uuid(params["route_id"], "route_id") if params.get("route_id") else None
                    summary, items, total = self._repo.query_transport_route_occupancy(
                        cur,
                        school_id=school_id,
                        route_id=route_id,
                        status=raw_status,
                        limit=limit,
                        offset=offset,
                    )
                    return {
                        "report_key": clean_key,
                        "summary": summary,
                        "items": items,
                        "pagination": self._pagination_meta(limit, offset, len(items), total),
                    }

        raise NotFoundError(f"Unknown report '{report_key}'.")

    # ------------------------------------------------------------------
    # Consolidated School Admin Dashboard
    # ------------------------------------------------------------------

    def get_school_dashboard(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
    ) -> dict[str, Any]:
        if (actor_role or "").strip().upper() != "TEACHER_ADMIN":
            raise ForbiddenError("School dashboard requires TEACHER_ADMIN role.", error_code="INSUFFICIENT_PERMISSION")

        eff = self._entitlement_service.get_effective_access(school_id)
        mod_map = eff.get("modules", {})
        local_today = school_local_today()
        month_start = local_today.replace(day=1)

        def _mod_enabled(mod_key: str) -> bool:
            return bool(mod_map.get(mod_key, {}).get("effective_enabled", False))

        def _unavailable(mod_key: str) -> dict[str, Any]:
            reason = mod_map.get(mod_key, {}).get("blocked_reason") or "MODULE_DISABLED"
            return {"status": "UNAVAILABLE", "module_key": mod_key, "reason": reason, "data": None}

        def _available(mod_key: str, data: Any) -> dict[str, Any]:
            return {"status": "AVAILABLE", "module_key": mod_key, "data": data}

        widgets: dict[str, Any] = {}

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                # 1. Active students
                widgets["active_students"] = (
                    _available("STUDENTS", {"total_active_students": self._repo.count_active_students(cur, school_id)})
                    if _mod_enabled("STUDENTS")
                    else _unavailable("STUDENTS")
                )

                # 2. Active teachers from ERP staff_registry
                widgets["active_teachers"] = (
                    _available("STAFF", self._repo.count_active_staff_and_teachers(cur, school_id))
                    if _mod_enabled("STAFF")
                    else _unavailable("STAFF")
                )

                # 3. Class & section counts
                widgets["classes_and_sections"] = (
                    _available("SCHOOL", self._repo.count_active_classes_and_sections(cur, school_id))
                    if _mod_enabled("SCHOOL")
                    else _unavailable("SCHOOL")
                )

                # 4. Recorded student attendance summary (unmarked never counted as absent)
                widgets["recorded_student_attendance"] = (
                    _available(
                        "STUDENT_ATTENDANCE",
                        self._repo.summarize_recorded_student_attendance(cur, school_id, local_today),
                    )
                    if _mod_enabled("STUDENT_ATTENDANCE")
                    else _unavailable("STUDENT_ATTENDANCE")
                )

                # 5. Outstanding fees (authoritative non-VOID invoice dues via PaymentReportingRepository)
                if _mod_enabled("BILLING"):
                    out_res = self._payment_reporting_repo.query_outstanding_fees(
                        cur,
                        school_id=school_id,
                        academic_year_id=None,
                        class_id=None,
                        student_id=None,
                        overdue_only=False,
                        limit=1,
                        offset=0,
                    )
                    s = out_res["summary"]
                    widgets["outstanding_fees"] = _available(
                        "BILLING",
                        {
                            "student_count": int(s[0]) if s else 0,
                            "invoice_count": int(s[1]) if s else 0,
                            "total_billed": money_str(to_money(s[2]) if s and s[2] is not None else ZERO),
                            "total_paid": money_str(to_money(s[3]) if s and s[3] is not None else ZERO),
                            "total_adjusted": money_str(to_money(s[4]) if s and s[4] is not None else ZERO),
                            "total_outstanding": money_str(to_money(s[5]) if s and s[5] is not None else ZERO),
                            "total_overdue": money_str(to_money(s[6]) if s and s[6] is not None else ZERO),
                        },
                    )
                else:
                    widgets["outstanding_fees"] = _unavailable("BILLING")

                # 6. Upcoming examinations
                widgets["upcoming_examinations"] = (
                    _available(
                        "EXAMS",
                        {"items": self._repo.list_upcoming_examinations(cur, school_id, local_today, limit=5)},
                    )
                    if _mod_enabled("EXAMS")
                    else _unavailable("EXAMS")
                )

                # 7. Recent published notices (never DRAFT or ARCHIVED)
                if _mod_enabled("COMMUNICATION"):
                    notices = self._comm_repo.list_notices_for_admin(
                        cur,
                        school_id=school_id,
                        state="PUBLISHED",
                        limit=5,
                        offset=0,
                    )
                    widgets["recent_published_notices"] = _available(
                        "COMMUNICATION",
                        {"items": [n.to_dict(include_target_teachers=False) for n in notices]},
                    )
                else:
                    widgets["recent_published_notices"] = _unavailable("COMMUNICATION")

        # 8. Current month fee collection (reusing authoritative PaymentReportingService net/gross/pending-cheque math)
        if _mod_enabled("PAYMENTS"):
            coll = self._payment_reporting_service.generate_collection_report(
                school_id=school_id,
                actor_id=actor_id,
                actor_role="TEACHER_ADMIN",
                report_name="daily",
                filters={
                    "from_date": month_start.isoformat(),
                    "to_date": local_today.isoformat(),
                },
                limit=1,
                offset=0,
            )
            widgets["current_month_fee_collection"] = _available(
                "PAYMENTS",
                {
                    "period_start": month_start.isoformat(),
                    "period_end": local_today.isoformat(),
                    **coll["summary"],
                },
            )
        else:
            widgets["current_month_fee_collection"] = _unavailable("PAYMENTS")

        return {
            "school_id": school_id,
            "as_of_date": local_today.isoformat(),
            "timezone": "Asia/Kolkata",
            "widgets": widgets,
        }

    # ------------------------------------------------------------------
    # Platform-Wide Summary (Confirmed Test Schools Strictly Excluded)
    # ------------------------------------------------------------------

    def get_platform_business_summary(self, *, excluded_test_school_codes: tuple[str, ...]) -> dict[str, Any]:
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                return self._repo.query_platform_business_summary(
                    cur,
                    excluded_test_school_codes=excluded_test_school_codes,
                )
