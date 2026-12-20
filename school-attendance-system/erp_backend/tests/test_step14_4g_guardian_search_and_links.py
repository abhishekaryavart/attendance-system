"""Step 14.4G — Backend Guardian Search Normalization, Links Pagination & Fee Particulars Tests."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

ERP_ROOT = Path(__file__).resolve().parents[1]
if str(ERP_ROOT) not in sys.path:
    sys.path.insert(0, str(ERP_ROOT))

from app.auth.permissions import get_permissions_for_role
from app.repositories.guardian_repository import GuardianRepository
from app.repositories.student_repository import StudentRepository
from app.services.guardian_service import GuardianService
from app.services.payment_service import PaymentService

SCHOOL_ID = "11111111-1111-4111-8111-111111111111"
USER_ID = "22222222-2222-4222-8222-222222222222"
STU_1 = "33333333-3333-4333-8333-333333333331"
STU_2 = "33333333-3333-4333-8333-333333333332"
GRD_1 = "44444444-4444-4444-8444-444444444441"
INV_1 = "55555555-5555-4555-8555-555555555551"
AY_1 = "66666666-6666-4666-8666-666666666661"


def test_guardian_repository_normalizes_mobile_search_with_country_code_and_separators():
    repo = GuardianRepository()
    captured = {}

    def fake_fetch_all(cur, sql, params):
        captured["sql"] = sql
        captured["params"] = params
        return []

    repo.fetch_all = fake_fetch_all  # type: ignore[assignment]
    repo.list_by_school(MagicMock(), SCHOOL_ID, search="+91 98765-43210", is_active=True, limit=50, offset=0)

    assert "regexp_replace(mobile" in captured["sql"]
    assert "%9876543210%" in captured["params"]


def test_student_repository_searches_guardians_normalized_mobile_and_roll_no():
    repo = StudentRepository()
    captured = {}

    def fake_fetch_all(cur, sql, params):
        captured["sql"] = sql
        captured["params"] = params
        return []

    repo.fetch_all = fake_fetch_all  # type: ignore[assignment]
    repo.list_by_school(MagicMock(), SCHOOL_ID, search="098765 43210", guardian_id=GRD_1, limit=100, offset=0)

    assert "student_guardians" in captured["sql"]
    assert "regexp_replace" in captured["sql"]
    assert "se_s.roll_no" in captured["sql"]
    assert GRD_1 in captured["params"]
    assert "%9876543210%" in captured["params"]


def test_guardian_service_list_guardian_links_minimizes_fields_for_cashier():
    class FakeLinkRepo:
        def list_links_by_school(self, cur, school_id, *, is_active=True, limit=100, offset=0):
            return [
                SimpleNamespace(
                    id="lnk-1",
                    school_id=school_id,
                    student_id=STU_1,
                    student_code="STU-001",
                    student_name="Aarav Sharma",
                    student_status="ACTIVE",
                    guardian_id=GRD_1,
                    guardian_name="Ramesh Sharma",
                    guardian_mobile="9876543210",
                    guardian_email="ramesh@example.com",
                    guardian_photo_file_id="secret-photo-id",
                    relationship="FATHER",
                    is_primary_contact=True,
                    is_emergency_contact=False,
                    is_fee_payer=True,
                    can_pickup=True,
                    is_active=True,
                    ended_at=None,
                    ended_by=None,
                    end_reason=None,
                    created_at=datetime.now(timezone.utc),
                )
            ]

    db = MagicMock()
    db.connection.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value = MagicMock()
    svc = GuardianService(db, repo=FakeLinkRepo())  # type: ignore[arg-type]

    cashier_rows = svc.list_guardian_links(SCHOOL_ID, actor_role="CASHIER", limit=100, offset=0)
    assert len(cashier_rows) == 1
    assert cashier_rows[0]["guardian_name"] == "Ramesh Sharma"
    assert cashier_rows[0]["guardian_mobile"] == "9876543210"
    assert "guardian_email" not in cashier_rows[0]
    assert "guardian_photo_file_id" not in cashier_rows[0]

    admin_rows = svc.list_guardian_links(SCHOOL_ID, actor_role="TEACHER_ADMIN", limit=100, offset=0)
    assert admin_rows[0]["guardian_email"] == "ramesh@example.com"


def test_guardians_links_endpoint_authorization_and_pagination():
    from flask import Flask
    from app.api.guardians import guardians_bp
    from app.utils.exceptions import AppError

    app = Flask("test_step14_4g_guardians")
    app.config["ERP_MAX_LIMIT"] = 100
    app.extensions["erp_config"] = SimpleNamespace(ERP_API_MAX_LIMIT=100, ERP_API_DEFAULT_LIMIT=50)
    current_role = {"role": "CASHIER"}

    app.extensions["token_service"] = SimpleNamespace(
        verify_access_token=lambda tok: {
            "sub": USER_ID,
            "school_id": SCHOOL_ID,
            "role": current_role["role"],
        }
    )
    app.extensions["auth_service"] = SimpleNamespace(
        verify_active_erp_identity=lambda claims: SimpleNamespace(
            user_id=USER_ID,
            school_id=SCHOOL_ID,
            role=current_role["role"],
            identity_type="ERP_CASHIER" if current_role["role"] == "CASHIER" else "LEGACY_STAFF",
            session_channel="STANDARD",
            permissions=get_permissions_for_role(current_role["role"]),
        )
    )
    app.extensions["entitlement_service"] = SimpleNamespace(
        assert_access=lambda *a, **kw: None,
        require_module=lambda *a, **kw: None,
        assert_entitlement=lambda *a, **kw: None,
        get_effective_access=lambda sid: {"subscriptions": {"ERP": {"is_valid": True}}, "modules": {"STUDENTS": {"effective_enabled": True}}},
    )
    app.extensions["guardian_service"] = SimpleNamespace(
        list_guardian_links=lambda school_id, **kw: [{"id": "lnk-1", "student_id": STU_1, "guardian_id": GRD_1}]
    )

    @app.errorhandler(AppError)
    def _handle_erp(exc):
        return {"success": False, "error": {"code": exc.error_code, "message": exc.message}}, exc.status_code

    app.register_blueprint(guardians_bp)

    client = app.test_client()
    hdrs = {"Authorization": "Bearer test-token"}

    # Cashier succeeds with bounded pagination
    resp = client.get("/api/erp/guardians/links?limit=100&offset=0", headers=hdrs)
    assert resp.status_code == 200
    assert resp.get_json()["data"]["links"][0]["guardian_id"] == GRD_1

    # Teacher lacks students:guardians:read -> 403 Forbidden
    current_role["role"] = "TEACHER"
    resp_t = client.get("/api/erp/guardians/links?limit=100&offset=0", headers=hdrs)
    assert resp_t.status_code == 403


def test_payment_service_attaches_fee_head_items_to_outstanding_invoices():
    inv_row = SimpleNamespace(
        id=INV_1,
        school_id=SCHOOL_ID,
        student_id=STU_1,
        invoice_no="INV-2026-001",
        academic_year_id=AY_1,
        academic_year_code="2026-27",
        academic_year_name="2026-2027",
        academic_year_start_date=date(2026, 4, 1),
        billing_period="2026-04",
        issue_date=date(2026, 4, 1),
        due_date=date(2026, 4, 10),
        total_amount=Decimal("1500.00"),
        paid_amount=Decimal("0.00"),
        adjusted_amount=Decimal("0.00"),
        status="ISSUED",
        updated_at=datetime.now(timezone.utc),
    )

    class FakePaymentRepo:
        def get_student_payment_identity(self, cur, school_id, student_id):
            return SimpleNamespace(id=student_id, school_id=school_id, student_code="STU-1", admission_no="A1", full_name="Aarav", status="ACTIVE")

        def get_current_academic_session(self, cur, school_id):
            return SimpleNamespace(id=AY_1, year_code="2026-27", name="2026-2027", status="ACTIVE")

        def get_current_student_enrollment(self, cur, school_id, student_id):
            return None

        def get_student_outstanding_summary(self, cur, school_id, student_id, current_year_id=None):
            return 1, Decimal("1500.00"), Decimal("1500.00"), Decimal("0.00")

        def list_student_outstanding_invoices(self, cur, school_id, student_id, limit=50, offset=0):
            return [inv_row]

        def list_invoice_items_by_invoice_ids(self, cur, school_id, invoice_ids):
            return {INV_1: [{"fee_head_name": "Monthly Tuition Fee", "net_amount": "1500.00"}]}

    db = MagicMock()
    db.connection.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value = MagicMock()
    svc = PaymentService(db, payment_repo=FakePaymentRepo())  # type: ignore[arg-type]
    out = svc.get_student_outstanding_invoices(school_id=SCHOOL_ID, student_id=STU_1)
    assert len(out["invoices"]) == 1
    assert out["invoices"][0]["items"][0]["fee_head_name"] == "Monthly Tuition Fee"
