"""Step 12 Offline Verification Suite — School Notices, Centralized Reports Hub & School Admin Dashboard."""

from __future__ import annotations

import copy
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

import pytest

from app import create_app
from app.auth.authentication_service import AuthenticatedERPIdentity
from app.auth.permissions import FUTURE_PERMISSION_NAMESPACES, ROLE_PERMISSIONS, SCHOOL_ACTIVE_PERMISSIONS
from app.repositories.centralized_report_repository import CentralizedReportRepository
from app.repositories.communication_repository import (
    CommunicationRepository,
    SchoolNoticeRow,
    decode_notice_state_and_category,
)
from app.services.centralized_report_service import CentralizedReportService
from app.services.communication_service import CommunicationService
from tests.test_step11_transport_and_attendance import (
    ADMIN_A,
    AY_CURR,
    CASHIER_1,
    CLS_5,
    CLS_6,
    SCH_A,
    SCH_B,
    SEC_A,
    SEC_B,
    STU_1,
    TEACHER_ASSIGNED,
    TEACHER_SUBJECT_ONLY,
    TRANSPORT_MGR,
    _FakeAuditRepo,
    _FakeTxDB,
    _headers,
)

SUPER_ADM = "ffffffff-ffff-4fff-8fff-fffffffffff1"
QR_STAFF_1 = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeee1"
EXAM_1 = "81000000-0000-4000-8000-000000000001"
ROUTE_1 = "71000000-0000-4000-8000-000000000001"


class _ConfigurableEntitlementService:
    def __init__(self, disabled_modules: set[str] | None = None) -> None:
        self.disabled_modules = set(disabled_modules or ())

    def assert_access(self, *, school_id: str, module_key: str, feature_key: str | None = None, domain_scope=None, http_method="GET") -> None:
        if module_key in self.disabled_modules:
            from app.utils.exceptions import ForbiddenError

            raise ForbiddenError(f"Module '{module_key}' is disabled.", error_code="MODULE_DISABLED")

    def get_effective_access(self, school_id: str) -> dict[str, Any]:
        all_keys = (
            "SCHOOL",
            "STAFF",
            "ADMISSION",
            "STUDENTS",
            "STAFF_ATTENDANCE",
            "STUDENT_ATTENDANCE",
            "BILLING",
            "PAYMENTS",
            "EXAMS",
            "ADMIT_CARDS",
            "TRANSPORT",
            "REPORTS",
            "COMMUNICATION",
            "FILES",
        )
        return {
            "school_id": school_id,
            "modules": {
                k: {
                    "module_key": k,
                    "effective_enabled": k not in self.disabled_modules,
                    "blocked_reason": "MODULE_DISABLED" if k in self.disabled_modules else None,
                }
                for k in all_keys
            },
        }


class _InMemoryCommunicationRepo:
    def __init__(self) -> None:
        self.notices: dict[str, SchoolNoticeRow] = {}
        self.classes = {
            (SCH_A, CLS_5, SEC_A): ("5", "Class 5", "A"),
            (SCH_A, CLS_5, SEC_B): ("5", "Class 5", "B"),
            (SCH_A, CLS_6, SEC_A): ("6", "Class 6", "A"),
        }
        self.teachers = {
            TEACHER_ASSIGNED: "TCH-1001",
            TEACHER_SUBJECT_ONLY: "TCH-1002",
            ADMIN_A: "ADM-1001",
        }
        # TEACHER_ASSIGNED -> Class 5-A; TEACHER_SUBJECT_ONLY -> Class 6-A
        self.teacher_assignments: dict[str, set[tuple[str, str]]] = {
            TEACHER_ASSIGNED: {(CLS_5, SEC_A)},
            TEACHER_SUBJECT_ONLY: {(CLS_6, SEC_A)},
        }
        self._seq = 0

    def verify_class_section(self, cur, school_id: str, class_id: str, section_id: str | None) -> bool:
        if section_id:
            return (school_id, class_id, section_id) in self.classes
        return any(s == school_id and c == class_id for s, c, _ in self.classes)

    def resolve_active_teachers(self, cur, school_id: str, teacher_ids: list[str]) -> dict[str, str]:
        if school_id != SCH_A:
            return {}
        return {tid: self.teachers[tid] for tid in teacher_ids if tid in self.teachers}

    def get_notice_by_id(self, cur, school_id: str, notice_id: str, *, for_update=False, include_targets=False):
        n = self.notices.get(notice_id)
        return n if n and n.school_id == school_id else None

    def create_notice(self, cur, *, school_id: str, title: str, body: str, event_type: str, audience_type: str, class_id: str | None, section_id: str | None, created_by: str, publish_now: bool, target_teachers: dict[str, str]) -> SchoolNoticeRow:
        self._seq += 1
        nid = f"88000000-0000-4000-8000-{self._seq:012d}"
        now = datetime.now(timezone.utc)
        cc = cn = sn = None
        if class_id:
            for (s, c, sec), meta in self.classes.items():
                if s == school_id and c == class_id and (section_id is None or sec == section_id):
                    cc, cn = meta[0], meta[1]
                    sn = meta[2] if section_id else None
                    break
        row = SchoolNoticeRow(
            id=nid,
            school_id=school_id,
            channel="IN_APP",
            event_type=event_type,
            audience_type=audience_type,
            class_id=class_id,
            class_code=cc,
            class_name=cn,
            section_id=section_id,
            section_name=sn,
            title=title,
            body=body,
            status="SENT" if publish_now else "QUEUED",
            created_by=created_by,
            created_by_name="Admin A",
            sent_at=now if publish_now else None,
            created_at=now,
            updated_at=now,
            targeted_staff_count=len(target_teachers),
            target_teacher_ids=tuple(target_teachers.keys()),
        )
        self.notices[nid] = row
        return row

    def update_draft_notice(self, cur, *, school_id: str, notice_id: str, title: str, body: str, event_type: str, audience_type: str, class_id: str | None, section_id: str | None, target_teachers: dict[str, str] | None):
        n = self.get_notice_by_id(cur, school_id, notice_id)
        if not n or n.notice_state != "DRAFT":
            return None
        targets = tuple(target_teachers.keys()) if target_teachers is not None else n.target_teacher_ids
        row = SchoolNoticeRow(
            **{
                **n.__dict__,
                "title": title,
                "body": body,
                "event_type": event_type,
                "audience_type": audience_type,
                "class_id": class_id,
                "section_id": section_id,
                "targeted_staff_count": len(targets),
                "target_teacher_ids": targets,
                "updated_at": datetime.now(timezone.utc),
            }
        )
        self.notices[notice_id] = row
        return row

    def publish_notice(self, cur, *, school_id: str, notice_id: str):
        n = self.get_notice_by_id(cur, school_id, notice_id)
        if not n or n.notice_state != "DRAFT":
            return None
        now = datetime.now(timezone.utc)
        row = SchoolNoticeRow(**{**n.__dict__, "status": "SENT", "sent_at": now, "updated_at": now})
        self.notices[notice_id] = row
        return row

    def archive_notice(self, cur, *, school_id: str, notice_id: str, archived_event_type: str):
        n = self.get_notice_by_id(cur, school_id, notice_id)
        if not n or n.notice_state == "ARCHIVED":
            return None
        row = SchoolNoticeRow(**{**n.__dict__, "event_type": archived_event_type, "updated_at": datetime.now(timezone.utc)})
        self.notices[notice_id] = row
        return row

    def list_notices_for_admin(self, cur, *, school_id: str, state=None, category=None, class_id=None, section_id=None, limit=50, offset=0):
        out = []
        for n in self.notices.values():
            if n.school_id != school_id:
                continue
            st, cat = decode_notice_state_and_category(n.status, n.sent_at, n.event_type)
            if state and st != state:
                continue
            if category and cat != category:
                continue
            if class_id and n.class_id != class_id:
                continue
            if section_id and n.section_id != section_id:
                continue
            out.append(n)
        out.sort(key=lambda x: x.sent_at or x.created_at, reverse=True)
        return out[offset : offset + limit]

    def _teacher_can_see(self, n: SchoolNoticeRow, teacher_id: str) -> bool:
        if n.notice_state != "PUBLISHED":
            return False
        assigned = self.teacher_assignments.get(teacher_id, set())
        if n.audience_type == "ALL_PARENTS":
            return True
        if n.audience_type == "STAFF":
            return (n.targeted_staff_count == 0) or (teacher_id in n.target_teacher_ids)
        if n.audience_type == "CLASS":
            return any(c == n.class_id for c, _ in assigned)
        if n.audience_type == "SECTION":
            return (n.class_id, n.section_id) in assigned
        return False

    def list_published_notices_for_teacher(self, cur, *, school_id: str, teacher_id: str, category=None, class_id=None, section_id=None, limit=50, offset=0):
        out = [
            n
            for n in self.notices.values()
            if n.school_id == school_id
            and self._teacher_can_see(n, teacher_id)
            and (not category or n.category == category)
            and (not class_id or n.class_id == class_id)
            and (not section_id or n.section_id == section_id)
        ]
        out.sort(key=lambda x: x.sent_at or x.created_at, reverse=True)
        return out[offset : offset + limit]

    def get_published_notice_for_teacher(self, cur, *, school_id: str, teacher_id: str, notice_id: str):
        n = self.notices.get(notice_id)
        return n if n and n.school_id == school_id and self._teacher_can_see(n, teacher_id) else None


class _InMemoryCentralReportRepo:
    def __init__(self) -> None:
        self.last_excluded_test_codes: tuple[str, ...] = ()

    def resolve_active_academic_year_id(self, cur, school_id: str) -> str | None:
        return AY_CURR if school_id == SCH_A else None

    def query_student_directory(self, cur, *, school_id: str, teacher_scope_id=None, limit=50, offset=0, **kw):
        rows = [
            {"student_id": STU_1, "student_code": "STU-001", "full_name": "Aarav Sharma", "class_id": CLS_5, "section_id": SEC_A, "student_status": "ACTIVE"},
            {"student_id": "stu-6a", "student_code": "STU-009", "full_name": "Meera Nair", "class_id": CLS_6, "section_id": SEC_A, "student_status": "ACTIVE"},
        ]
        if teacher_scope_id == TEACHER_ASSIGNED:
            rows = [r for r in rows if r["class_id"] == CLS_5 and r["section_id"] == SEC_A]
        return rows[offset : offset + limit], len(rows)

    def query_admission_summary(self, cur, *, school_id: str, limit=50, offset=0, **kw):
        items = [{"application_no": "SCHA-APP-000001", "student_name": "Rohan Gupta", "admission_status": "APPROVED"}]
        return {"total_applications": 1, "by_status": {"APPROVED": 1}}, items, 1

    def query_class_strength(self, cur, *, school_id: str, academic_year_id: str, teacher_scope_id=None, limit=100, offset=0, **kw):
        items = [
            {"class_id": CLS_5, "class_code": "5", "class_name": "Class 5", "section_id": SEC_A, "section_name": "A", "student_count": 28, "male_count": 14, "female_count": 14, "other_or_unspecified_count": 0},
            {"class_id": CLS_6, "class_code": "6", "class_name": "Class 6", "section_id": SEC_A, "section_name": "A", "student_count": 30, "male_count": 15, "female_count": 15, "other_or_unspecified_count": 0},
        ]
        if teacher_scope_id == TEACHER_ASSIGNED:
            items = [i for i in items if i["class_id"] == CLS_5]
        summary = {"academic_year_id": academic_year_id, "total_students": sum(i["student_count"] for i in items)}
        return summary, items, len(items)

    def query_exam_results_summary(self, cur, *, school_id: str, teacher_scope_id=None, limit=50, offset=0, **kw):
        items = [{"exam_id": EXAM_1, "exam_name": "Midterm 2026", "class_id": CLS_5, "student_id": STU_1, "percentage": "88.50"}]
        return items, 1

    def query_transport_route_occupancy(self, cur, *, school_id: str, limit=50, offset=0, **kw):
        items = [{"route_id": ROUTE_1, "route_code": "RTE-001", "vehicle_capacity": 40, "active_students": 25, "available_seats": 15, "expected_monthly_revenue": "37500.00"}]
        summary = {"route_count": 1, "total_capacity": 40, "total_active_students": 25, "total_available_seats": 15, "total_expected_monthly_revenue": "37500.00"}
        return summary, items, 1

    def count_active_students(self, cur, school_id: str) -> int:
        return 142

    def count_active_staff_and_teachers(self, cur, school_id: str) -> dict[str, int]:
        return {"total_active_teachers": 18, "total_active_staff": 22}

    def count_active_classes_and_sections(self, cur, school_id: str) -> dict[str, int]:
        return {"active_classes": 10, "active_sections": 20}

    def summarize_recorded_student_attendance(self, cur, school_id: str, target_date: date) -> dict[str, Any]:
        return {
            "attendance_date": target_date.isoformat(),
            "total_marked": 120,
            "present_count": 114,
            "absent_count": 4,
            "leave_count": 2,
            "attendance_percentage": "95.00",
            "unmarked_days_counted_as_absent": False,
        }

    def list_upcoming_examinations(self, cur, school_id: str, from_date: date, *, limit: int = 5):
        return [{"exam_id": EXAM_1, "exam_code": "EXM-0001", "name": "Half-Yearly Exam", "start_date": "2026-12-15", "end_date": "2026-12-22", "status": "SCHEDULED"}]

    def query_platform_business_summary(self, cur, *, excluded_test_school_codes: tuple[str, ...]):
        self.last_excluded_test_codes = excluded_test_school_codes
        return {
            "active_schools": 12,
            "total_non_test_schools": 14,
            "active_students": 5400,
            "active_staff": 380,
            "excluded_test_schools_count": len(excluded_test_school_codes),
            "test_schools_excluded": True,
        }


class _StubPaymentReportingRepo:
    def query_outstanding_fees(self, cur, *, school_id: str, limit=1, offset=0, **kw):
        # (student_count, invoice_count, billed, paid, adjusted, outstanding, overdue)
        return {
            "summary": (45, 60, Decimal("250000.00"), Decimal("175000.00"), Decimal("5000.00"), Decimal("70000.00"), Decimal("15000.00")),
            "rows": [],
            "total_count": 45,
        }


class _StubPaymentReportingService:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def generate_collection_report(self, *, school_id: str, actor_id: str, actor_role: str, report_name: str, filters=None, limit=50, offset=0):
        self.calls.append({"actor_role": actor_role, "report_name": report_name, "filters": filters})
        scope = "OWN_COLLECTIONS_ONLY" if actor_role == "CASHIER" else "SCHOOL_WIDE"
        return {
            "report": report_name,
            "scope": scope,
            "summary": {
                "payment_count": 19,
                "gross_collection": "95000.00",
                "refunds_amount": "2000.00",
                "reversals_amount": "1000.00",
                "bounced_amount": "0.00",
                "net_collection": "92000.00",
                "pending_cheques_excluded": {"count": 2, "amount": "8000.00"},
            },
            "items": [],
            "pagination": {"limit": limit, "offset": offset, "total_count": 0, "returned_count": 0, "has_more": False},
        }


class _StubBillingReportService:
    def generate_report(self, school_id: str, report_name: str, **kw):
        return {"report": report_name, "items": [{"total_outstanding": "70000.00"}]}


class _StubReceiptService:
    def list_receipts(self, *, school_id: str, actor_id: str, actor_role: str, filters=None, limit=50, offset=0):
        return {
            "scope": "OWN_RECEIPTS_ONLY" if actor_role == "CASHIER" else "SCHOOL_WIDE",
            "receipts": [{"receipt_no": "SCHA-RCP-000001"}],
        }


class _StubStudentAttendanceService:
    def get_report(self, *, school_id: str, actor_id: str, actor_role: str, report_name: str, **kw):
        return {
            "report_name": report_name,
            "scope": "ASSIGNED_CLASSES_ONLY" if actor_role == "TEACHER" else "SCHOOL_WIDE",
            "calculation_rule": {"unmarked_days_counted_as_absent": False},
            "rows": [{"attendance_percentage": "95.00"}],
            "count": 1,
        }


def _build_step12_app(*, disabled_modules: set[str] | None = None):
    app = create_app(
        "development",
        config_overrides={
            "TESTING": True,
            "ERP_SECRET_KEY": "test-erp-secret-step12-32bytes-key",
            "ERP_JWT_SECRET_KEY": "test-jwt-secret-step12-32bytes-key",
            "ERP_CONFIRMED_TEST_SCHOOL_CODES": "SCHA-TEST,ES1-1002",
        },
        load_dotenv_file=False,
    )
    fake_db = _FakeTxDB()
    audit_repo = _FakeAuditRepo()
    ent_svc = _ConfigurableEntitlementService(disabled_modules=disabled_modules)
    comm_repo = _InMemoryCommunicationRepo()
    rep_repo = _InMemoryCentralReportRepo()
    pay_rep_svc = _StubPaymentReportingService()

    comm_svc = CommunicationService(db=fake_db, repo=comm_repo, audit_repo=audit_repo)
    central_svc = CentralizedReportService(
        db=fake_db,
        entitlement_service=ent_svc,
        billing_report_service=_StubBillingReportService(),
        payment_reporting_service=pay_rep_svc,
        receipt_service=_StubReceiptService(),
        student_attendance_service=_StubStudentAttendanceService(),
        repo=rep_repo,
        comm_repo=comm_repo,
        payment_reporting_repo=_StubPaymentReportingRepo(),
    )

    app.extensions["db"] = fake_db
    app.extensions["audit_repo"] = audit_repo
    app.extensions["entitlement_service"] = ent_svc
    app.extensions["communication_service"] = comm_svc
    app.extensions["centralized_report_service"] = central_svc

    dev_t1 = "60000000-0000-4000-8000-000000000021"
    identities = {
        "super-admin": (
            AuthenticatedERPIdentity(SUPER_ADM, None, None, "PLATFORM_SUPER_ADMIN", "SUPER_ADMIN", "root", "Super Admin", token_version=1),
            "STANDARD",
            None,
        ),
        "admin-std": (
            AuthenticatedERPIdentity(ADMIN_A, SCH_A, "SCHA", "LEGACY_STAFF", "TEACHER_ADMIN", "ADM1", "Admin A"),
            "STANDARD",
            None,
        ),
        "t1-std": (
            AuthenticatedERPIdentity(TEACHER_ASSIGNED, SCH_A, "SCHA", "LEGACY_STAFF", "TEACHER", "TCH1", "Teacher 5A"),
            "STANDARD",
            None,
        ),
        "t1-mobile": (
            AuthenticatedERPIdentity(TEACHER_ASSIGNED, SCH_A, "SCHA", "LEGACY_STAFF", "TEACHER", "TCH1", "Teacher 5A", session_channel="MOBILE", device_id=dev_t1),
            "MOBILE",
            dev_t1,
        ),
        "t2-std": (
            AuthenticatedERPIdentity(TEACHER_SUBJECT_ONLY, SCH_A, "SCHA", "LEGACY_STAFF", "TEACHER", "TCH2", "Teacher 6A"),
            "STANDARD",
            None,
        ),
        "cashier": (
            AuthenticatedERPIdentity(CASHIER_1, SCH_A, "SCHA", "ERP_CASHIER", "CASHIER", "CSH1", "Cashier One", token_version=1),
            "STANDARD",
            None,
        ),
        "transport-mgr": (
            AuthenticatedERPIdentity(TRANSPORT_MGR, SCH_A, "SCHA", "ERP_CASHIER", "TRANSPORT_MANAGER", "TRM1", "Transport Mgr", token_version=1),
            "STANDARD",
            None,
        ),
        "qr-staff": (
            AuthenticatedERPIdentity(QR_STAFF_1, SCH_A, "SCHA", "LEGACY_STAFF", "QR_STAFF", "QRS1", "QR Staff"),
            "STANDARD",
            None,
        ),
    }

    tok_svc = app.extensions["token_service"]
    tokens: dict[str, str] = {}
    by_sub_ch: dict[str, AuthenticatedERPIdentity] = {}
    for k, (ident, ch, did) in identities.items():
        tok, _ = tok_svc.issue_access_token(
            user_id=ident.user_id,
            school_id=ident.school_id,
            identity_type=ident.identity_type,
            role=ident.role,
            token_version=ident.token_version,
            session_channel=ch,
            device_id=did,
        )
        tokens[k] = tok
        by_sub_ch[f"{ident.user_id}:{ch}"] = ident

    class _FakeAuth:
        def verify_active_erp_identity(self, claims):
            return by_sub_ch[f"{claims.sub}:{claims.session_channel}"]

    app.extensions["auth_service"] = _FakeAuth()
    return app, tokens, comm_repo, rep_repo, pay_rep_svc


# ---------------------------------------------------------------------------
# 1. Communication / Notice Lifecycle & Teacher Audience Visibility
# ---------------------------------------------------------------------------

def test_notice_lifecycle_categories_and_teacher_mobile_audience_filtering():
    app, tokens, _, _, _ = _build_step12_app()
    client = app.test_client()

    # 1. Admin creates DRAFT general school-wide notice, edits it, then publishes it
    r_draft = client.post(
        "/api/erp/communication/notices",
        headers=_headers(tokens["admin-std"]),
        json={"title": "Draft Holiday", "body": "Initial body", "category": "HOLIDAY", "audience_scope": "SCHOOL_WIDE"},
    )
    assert r_draft.status_code == 201
    n_wide_id = r_draft.get_json()["data"]["notice"]["id"]
    assert r_draft.get_json()["data"]["notice"]["state"] == "DRAFT"

    # Teacher CANNOT view draft notices or query state=DRAFT
    assert client.get(f"/api/erp/communication/notices/{n_wide_id}", headers=_headers(tokens["t1-mobile"])).status_code == 403
    assert client.get("/api/erp/communication/notices?state=DRAFT", headers=_headers(tokens["t1-mobile"])).status_code == 403
    assert client.post("/api/erp/communication/notices", headers=_headers(tokens["t1-std"]), json={"title": "X", "body": "Y"}).status_code == 403

    # Edit draft -> succeeds
    r_edit = client.patch(
        f"/api/erp/communication/notices/{n_wide_id}",
        headers=_headers(tokens["admin-std"]),
        json={"title": "Diwali Vacation", "body": "School closed Nov 1-5"},
    )
    assert r_edit.status_code == 200
    assert r_edit.get_json()["data"]["notice"]["title"] == "Diwali Vacation"

    # Publish draft -> succeeds; subsequent edit fails 409
    r_pub = client.post(f"/api/erp/communication/notices/{n_wide_id}/publish", headers=_headers(tokens["admin-std"]))
    assert r_pub.status_code == 200
    assert r_pub.get_json()["data"]["notice"]["state"] == "PUBLISHED"
    assert client.patch(f"/api/erp/communication/notices/{n_wide_id}", headers=_headers(tokens["admin-std"]), json={"body": "Late edit"}).status_code == 409

    # 2. Publish Section 5-A exam notice, Class 6 fee notice, All-Teachers notice, and Teacher-2-only notice
    n_5a = client.post(
        "/api/erp/communication/notices",
        headers=_headers(tokens["admin-std"]),
        json={"title": "5-A Practical", "body": "Lab at 9 AM", "category": "EXAMINATION", "audience_scope": "SECTION", "class_id": CLS_5, "section_id": SEC_A, "publish_now": True},
    ).get_json()["data"]["notice"]["id"]

    n_cls6 = client.post(
        "/api/erp/communication/notices",
        headers=_headers(tokens["admin-std"]),
        json={"title": "Class 6 Fee Due", "body": "Quarter 3 due", "category": "FEE", "audience_scope": "CLASS", "class_id": CLS_6, "publish_now": True},
    ).get_json()["data"]["notice"]["id"]

    n_all_staff = client.post(
        "/api/erp/communication/notices",
        headers=_headers(tokens["admin-std"]),
        json={"title": "Staff Meeting", "body": "3 PM Auditorium", "category": "GENERAL", "audience_scope": "ALL_TEACHERS", "publish_now": True},
    ).get_json()["data"]["notice"]["id"]

    n_t2_only = client.post(
        "/api/erp/communication/notices",
        headers=_headers(tokens["admin-std"]),
        json={"title": "Science Dept Duty", "body": "Invigilation", "category": "EXAMINATION", "audience_scope": "SPECIFIC_TEACHERS", "target_teacher_ids": [TEACHER_SUBJECT_ONLY], "publish_now": True},
    ).get_json()["data"]["notice"]["id"]

    # Teacher 1 on MOBILE sees ONLY: school-wide + 5-A + all-teachers (3 notices); NEVER Class 6 or Teacher-2-only!
    r_t1_list = client.get("/api/erp/communication/notices", headers=_headers(tokens["t1-mobile"]))
    assert r_t1_list.status_code == 200
    t1_ids = {n["id"] for n in r_t1_list.get_json()["data"]["notices"]}
    assert t1_ids == {n_wide_id, n_5a, n_all_staff}
    assert n_cls6 not in t1_ids and n_t2_only not in t1_ids
    assert client.get(f"/api/erp/communication/notices/{n_t2_only}", headers=_headers(tokens["t1-mobile"])).status_code == 403

    # Teacher 2 sees: school-wide + Class 6 + all-teachers + Teacher-2-only; NEVER 5-A!
    t2_ids = {n["id"] for n in client.get("/api/erp/communication/notices", headers=_headers(tokens["t2-std"])).get_json()["data"]["notices"]}
    assert t2_ids == {n_wide_id, n_cls6, n_all_staff, n_t2_only}

    # 3. Archiving a published notice immediately hides it from teachers while keeping admin ARCHIVED history
    r_arch = client.post(f"/api/erp/communication/notices/{n_5a}/archive", headers=_headers(tokens["admin-std"]))
    assert r_arch.status_code == 200
    assert r_arch.get_json()["data"]["notice"]["state"] == "ARCHIVED"
    t1_after_arch = {n["id"] for n in client.get("/api/erp/communication/notices", headers=_headers(tokens["t1-mobile"])).get_json()["data"]["notices"]}
    assert n_5a not in t1_after_arch


# ---------------------------------------------------------------------------
# 2. Centralized Reports Hub — Role Scoping & Delegated Services
# ---------------------------------------------------------------------------

def test_centralized_reports_catalog_delegation_and_strict_role_scoping():
    app, tokens, _, _, pay_rep_svc = _build_step12_app()
    client = app.test_client()

    # Admin sees all 11 reports + legacy staff_attendance external reference
    r_adm_cat = client.get("/api/erp/reports/catalog", headers=_headers(tokens["admin-std"]))
    assert r_adm_cat.status_code == 200
    adm_cat = r_adm_cat.get_json()["data"]
    assert adm_cat["count"] == 11
    assert adm_cat["external_reports"][0]["report_key"] == "staff_attendance"
    assert adm_cat["external_reports"][0]["provider"] == "LEGACY_ATTENDANCE_API"

    # Admin executes across all 7 domain families cleanly
    for key in (
        "student_directory",
        "admission_summary",
        "class_strength",
        "fee_collections",
        "fee_outstanding",
        "fee_demand",
        "payment_exceptions",
        "receipt_register",
        "student_attendance",
        "exam_results_summary",
        "transport_route_occupancy",
    ):
        resp = client.get(f"/api/erp/reports/{key}", headers=_headers(tokens["admin-std"]))
        assert resp.status_code == 200, key

    # Teacher accesses assigned academic/attendance/exam reports ONLY (scoped to 5-A), blocked on financial/transport/admission
    r_t1_cat = client.get("/api/erp/reports/catalog", headers=_headers(tokens["t1-std"])).get_json()["data"]
    assert {x["report_key"] for x in r_t1_cat["reports"]} == {
        "student_directory",
        "class_strength",
        "student_attendance",
        "exam_results_summary",
    }
    r_t1_dir = client.get("/api/erp/reports/student_directory", headers=_headers(tokens["t1-std"])).get_json()["data"]
    assert r_t1_dir["scope"] == "ASSIGNED_CLASSES_ONLY"
    assert len(r_t1_dir["items"]) == 1 and r_t1_dir["items"][0]["class_id"] == CLS_5

    for forbidden_for_teacher in ("fee_collections", "fee_outstanding", "admission_summary", "transport_route_occupancy"):
        assert client.get(f"/api/erp/reports/{forbidden_for_teacher}", headers=_headers(tokens["t1-std"])).status_code == 403

    # Cashier accesses ONLY existing authorized financial collection/exception/receipt reports (OWN_COLLECTIONS_ONLY)
    r_csh_cat = client.get("/api/erp/reports/catalog", headers=_headers(tokens["cashier"])).get_json()["data"]
    assert {x["report_key"] for x in r_csh_cat["reports"]} == {
        "fee_collections",
        "payment_exceptions",
        "receipt_register",
    }
    r_csh_coll = client.get("/api/erp/reports/fee_collections", headers=_headers(tokens["cashier"]))
    assert r_csh_coll.status_code == 200
    assert r_csh_coll.get_json()["data"]["scope"] == "OWN_COLLECTIONS_ONLY"

    for forbidden_for_cashier in ("fee_outstanding", "fee_demand", "student_directory", "class_strength", "student_attendance", "transport_route_occupancy"):
        assert client.get(f"/api/erp/reports/{forbidden_for_cashier}", headers=_headers(tokens["cashier"])).status_code == 403
    assert client.get("/api/erp/communication/notices", headers=_headers(tokens["cashier"])).status_code == 403

    # Transport manager accesses only transport_route_occupancy; QR_STAFF default-denied
    assert client.get("/api/erp/reports/transport_route_occupancy", headers=_headers(tokens["transport-mgr"])).status_code == 200
    assert client.get("/api/erp/reports/fee_collections", headers=_headers(tokens["transport-mgr"])).status_code == 403
    assert client.get("/api/erp/reports/catalog", headers=_headers(tokens["qr-staff"])).status_code == 403


# ---------------------------------------------------------------------------
# 3. Consolidated School Admin Dashboard & Disabled Module Handling
# ---------------------------------------------------------------------------

def test_school_dashboard_metrics_and_disabled_modules_return_unavailable_not_zero():
    app, tokens, _, _, _ = _build_step12_app()
    client = app.test_client()

    # Seed one DRAFT and one PUBLISHED notice -> dashboard must show ONLY PUBLISHED
    client.post(
        "/api/erp/communication/notices",
        headers=_headers(tokens["admin-std"]),
        json={"title": "Hidden Draft", "body": "Do not show"},
    )
    client.post(
        "/api/erp/communication/notices",
        headers=_headers(tokens["admin-std"]),
        json={"title": "Published PTM", "body": "Saturday 10 AM", "category": "GENERAL", "publish_now": True},
    )

    r_dash = client.get("/api/erp/school/dashboard", headers=_headers(tokens["admin-std"]))
    assert r_dash.status_code == 200
    w = r_dash.get_json()["data"]["widgets"]

    assert w["active_students"]["status"] == "AVAILABLE"
    assert w["active_students"]["data"]["total_active_students"] == 142
    assert w["active_teachers"]["data"]["total_active_teachers"] == 18
    assert w["classes_and_sections"]["data"] == {"active_classes": 10, "active_sections": 20}
    assert w["recorded_student_attendance"]["data"]["attendance_percentage"] == "95.00"
    assert w["recorded_student_attendance"]["data"]["unmarked_days_counted_as_absent"] is False
    assert w["current_month_fee_collection"]["data"]["net_collection"] == "92000.00"
    assert w["current_month_fee_collection"]["data"]["pending_cheques_excluded"]["amount"] == "8000.00"
    assert w["outstanding_fees"]["data"]["total_outstanding"] == "70000.00"
    assert len(w["upcoming_examinations"]["data"]["items"]) == 1
    pub_titles = [n["title"] for n in w["recent_published_notices"]["data"]["items"]]
    assert pub_titles == ["Published PTM"]

    # Non-admin roles blocked on dashboard
    assert client.get("/api/erp/school/dashboard", headers=_headers(tokens["t1-std"])).status_code == 403
    assert client.get("/api/erp/school/dashboard", headers=_headers(tokens["cashier"])).status_code == 403

    # Disabled modules MUST return status="UNAVAILABLE" and data=None (never misleading 0 / "0.00" / [])
    app_disabled, tok_dis, _, _, _ = _build_step12_app(
        disabled_modules={"PAYMENTS", "BILLING", "EXAMS", "COMMUNICATION", "STUDENT_ATTENDANCE"}
    )
    w_dis = app_disabled.test_client().get("/api/erp/school/dashboard", headers=_headers(tok_dis["admin-std"])).get_json()["data"]["widgets"]
    for mod_widget in (
        "recorded_student_attendance",
        "current_month_fee_collection",
        "outstanding_fees",
        "upcoming_examinations",
        "recent_published_notices",
    ):
        assert w_dis[mod_widget]["status"] == "UNAVAILABLE", mod_widget
        assert w_dis[mod_widget]["reason"] == "MODULE_DISABLED"
        assert w_dis[mod_widget]["data"] is None
    assert w_dis["active_students"]["status"] == "AVAILABLE"


# ---------------------------------------------------------------------------
# 4. Platform Summary Test-School Exclusion & Repository SQL Method Smoke Test
# ---------------------------------------------------------------------------

def test_platform_summary_excludes_confirmed_test_schools_and_repos_valid():
    app, tokens, _, rep_repo, _ = _build_step12_app()
    client = app.test_client()

    # School admin rejected on platform summary
    assert client.get("/api/erp/platform/summary", headers=_headers(tokens["admin-std"])).status_code == 403

    r_plat = client.get("/api/erp/platform/summary", headers=_headers(tokens["super-admin"]))
    assert r_plat.status_code == 200
    pdata = r_plat.get_json()["data"]
    assert pdata["test_schools_excluded"] is True
    assert set(rep_repo.last_excluded_test_codes) == {"SCHA-TEST", "ES1-1002"}

    # Verify BaseRepository fetch_one/fetch_all usage across CommunicationRepository & CentralizedReportRepository
    executed: list[str] = []

    class _Cur:
        def execute(self, sql, params=()):
            executed.append(sql)

        def fetchone(self):
            return None

        def fetchall(self):
            return []

    c = _Cur()
    comm = CommunicationRepository()
    cent = CentralizedReportRepository()
    assert comm.list_notices_for_admin(c, school_id=SCH_A) == []
    assert comm.list_published_notices_for_teacher(c, school_id=SCH_A, teacher_id=TEACHER_ASSIGNED) == []
    assert cent.query_student_directory(c, school_id=SCH_A) == ([], 0)
    assert cent.query_admission_summary(c, school_id=SCH_A)[2] == 0
    assert cent.query_class_strength(c, school_id=SCH_A, academic_year_id=AY_CURR)[2] == 0
    assert cent.query_exam_results_summary(c, school_id=SCH_A) == ([], 0)
    assert cent.query_transport_route_occupancy(c, school_id=SCH_A)[2] == 0
    assert cent.summarize_recorded_student_attendance(c, SCH_A, date(2026, 12, 7))["total_marked"] == 0
    assert cent.query_platform_business_summary(c, excluded_test_school_codes=("SCHA",))["test_schools_excluded"] is True
    assert len(executed) >= 11

    # Verify RBAC permission sets & preserved future namespaces
    for perm in ("communication:notices:read", "communication:notices:manage", "reports:hub:read", "school:dashboard:read"):
        assert perm in SCHOOL_ACTIVE_PERMISSIONS
        assert perm in ROLE_PERMISSIONS["TEACHER_ADMIN"]
    assert len(FUTURE_PERMISSION_NAMESPACES["reports"]) >= 2


def test_step12_live_postgres_views_and_notices_configured_online():
    pytest.skip("Deferred to final live online PostgreSQL staging validation per Step 12 instructions.")
