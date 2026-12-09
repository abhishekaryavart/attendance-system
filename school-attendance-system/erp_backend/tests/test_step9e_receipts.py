"""Step 9E.2 Offline Verification Suite — Receipt Lookup, Search, History, RBAC & Financial Integrity."""

from __future__ import annotations

import copy
import re
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

import pytest

from app import create_app
from app.auth.authentication_service import AuthenticatedERPIdentity
from app.auth.permissions import (
    FUTURE_PERMISSION_NAMESPACES,
    ROLE_PERMISSIONS,
    SCHOOL_ACTIVE_PERMISSIONS,
)
from app.repositories.payment_repository import (
    CurrentAcademicSessionRow,
    PaymentAllocationMetaRow,
    PaymentRepository,
)
from app.repositories.receipt_repository import ReceiptRecordRow, ReceiptRepository
from app.services.entitlement_service import EntitlementService
from app.services.receipt_service import ReceiptService

SCH_A = "11111111-1111-4111-8111-111111111111"
SCH_B = "22222222-2222-4222-8222-222222222222"

ADMIN_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
CASHIER_1 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1"
CASHIER_2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb2"
TEACHER_A = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
QR_STAFF_A = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
ACCOUNTANT_A = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
SUPER_ADMIN = "ffffffff-ffff-4fff-8fff-ffffffffffff"

AY_PREV = "10000000-0000-4000-8000-000000000001"
AY_CURR = "10000000-0000-4000-8000-000000000002"

STU_1 = "20000000-0000-4000-8000-000000000001"
STU_2 = "20000000-0000-4000-8000-000000000002"
STU_3 = "20000000-0000-4000-8000-000000000003"
STU_B = "20000000-0000-4000-8000-000000000099"
GUARDIAN_1 = "30000000-0000-4000-8000-000000000001"


class _DummyCursor:
    """In-memory SQL recorder verifying read-only parameterized SQL execution."""

    def __init__(self, db: "_ReadOnlyFakeDB") -> None:
        self._db = db

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] | None = None) -> None:
        normalized = " ".join(sql.split())
        for kw in ("INSERT ", "UPDATE ", "DELETE ", "ALTER ", "CREATE ", "DROP ", "TRUNCATE "):
            if kw in normalized.upper():
                raise AssertionError(f"Write SQL executed during read-only receipt lookup: {normalized}")
        self._db.executed_queries.append((normalized, tuple(params or ())))

    def fetchone(self):
        return None

    def fetchall(self):
        return []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class _DummyConn:
    def __init__(self, db: "_ReadOnlyFakeDB") -> None:
        self._db = db

    def cursor(self) -> _DummyCursor:
        return _DummyCursor(self._db)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class _ReadOnlyFakeDB:
    """DatabaseManager test double blocking transactions while tracking read queries."""

    def __init__(self) -> None:
        self.executed_queries: list[tuple[str, tuple[Any, ...]]] = []
        self.transaction_calls = 0

    def connection(self) -> _DummyConn:
        return _DummyConn(self)

    def transaction(self):
        self.transaction_calls += 1
        raise AssertionError("Receipt lookup must never open a write transaction.")

    def close_all(self) -> None:
        return None


class _FakeRevokedRepo:
    def is_revoked(self, cur, jti: str) -> bool:
        return False


class _FakeEntitlementService(EntitlementService):
    """Uses real EntitlementService.assert_access over deterministic offline school state."""

    def __init__(self, db) -> None:
        super().__init__(db)
        self.school_states: dict[str, dict[str, Any]] = {}

    def get_effective_access(self, school_id: str, *, now=None) -> dict[str, Any]:
        return self.school_states[school_id]


def _make_access_state(
    *,
    school_status: str = "ACTIVE",
    erp_status: str = "ACTIVE",
    grace_policy: str | None = None,
    payments_enabled: bool = True,
    pdf_receipt_enabled: bool = True,
) -> dict[str, Any]:
    is_valid = erp_status in ("TRIAL", "ACTIVE", "GRACE") and grace_policy != "LOCKED"
    eff_status = "GRACE_LOCKED" if (erp_status == "GRACE" and grace_policy == "LOCKED") else erp_status
    return {
        "school": {"status": school_status},
        "subscriptions": {
            "ERP": {
                "is_valid": is_valid,
                "effective_status": eff_status,
                "grace_policy": grace_policy,
                "grace_ends_at": None,
                "blocked_reason": None if is_valid else f"ERP_SUBSCRIPTION_{eff_status}",
            },
            "ATTENDANCE": {
                "is_valid": True,
                "effective_status": "ACTIVE",
                "grace_policy": None,
                "grace_ends_at": None,
                "blocked_reason": None,
            },
        },
        "modules": {
            "PAYMENTS": {
                "module_key": "PAYMENTS",
                "subscription_scope": "ERP",
                "configured_enabled": payments_enabled,
            }
        },
        "features": {
            "PDF_RECEIPT": {
                "feature_key": "PDF_RECEIPT",
                "module_key": "PAYMENTS",
                "configured_enabled": pdf_receipt_enabled,
                "effective_enabled": bool(pdf_receipt_enabled and payments_enabled and is_valid and school_status == "ACTIVE"),
            }
        },
    }


def _row(
    *,
    receipt_id: str,
    school_id: str,
    receipt_no: str,
    payment_id: str,
    payment_no: str,
    total: str,
    allocated: str,
    advance: str,
    issued_at: datetime,
    collected_by: str,
    collected_by_role: str,
    payment_mode: str = "CASH",
    receipt_status: str = "ACTIVE",
    payment_status: str = "COMPLETED",
    refunded: str = "0.00",
    is_family: bool = False,
    payer_guardian_id: str | None = None,
    guardian_name: str | None = None,
    primary_student_id: str | None = None,
    student_code: str | None = None,
    admission_no: str | None = None,
    student_name: str | None = None,
    advance_student_id: str | None = None,
    adv_code: str | None = None,
    adv_adm: str | None = None,
    adv_name: str | None = None,
    academic_year_id: str | None = AY_CURR,
    ay_code: str | None = "2026-27",
    ay_name: str | None = "2026-27",
    void_reason: str | None = None,
    voided_by: str | None = None,
    voided_at: datetime | None = None,
    reversal_reason: str | None = None,
    reversed_at: datetime | None = None,
    advance_credit_id: str | None = None,
    advance_credit_status: str | None = None,
    adv_utilized: str | None = None,
    allocation_snapshot: list[dict[str, Any]] | None = None,
    payment_snapshot: dict[str, Any] | None = None,
    branding_snapshot: dict[str, Any] | None = None,
) -> ReceiptRecordRow:
    return ReceiptRecordRow(
        id=receipt_id,
        school_id=school_id,
        receipt_no=receipt_no,
        payment_id=payment_id,
        payer_name=guardian_name or student_name or "Parent",
        total_amount=Decimal(total),
        status=receipt_status,
        void_reason=void_reason,
        voided_by=voided_by,
        voided_at=voided_at,
        issued_by=collected_by,
        issued_at=issued_at,
        pdf_file_id=None,
        payment_no=payment_no,
        payment_mode=payment_mode,
        payment_status=payment_status,
        payment_allocated_amount=Decimal(allocated),
        payment_advance_amount=Decimal(advance),
        payment_refunded_amount=Decimal(refunded),
        is_family_payment=is_family,
        payer_guardian_id=payer_guardian_id,
        guardian_name=guardian_name,
        primary_student_id=primary_student_id,
        student_code=student_code,
        student_admission_no=admission_no,
        student_name=student_name,
        advance_student_id=advance_student_id,
        advance_student_code=adv_code,
        advance_student_admission_no=adv_adm,
        advance_student_name=adv_name,
        academic_year_id=academic_year_id,
        academic_year_code=ay_code,
        academic_year_name=ay_name,
        instrument_ref="UTR-9E2-001" if payment_mode != "CASH" else None,
        instrument_date=date(2026, 12, 7) if payment_mode != "CASH" else None,
        bank_name="SBI" if payment_mode != "CASH" else None,
        remarks="Step 9E test receipt",
        collected_by=collected_by,
        collected_by_role=collected_by_role,
        collector_name="Staff Collector",
        collector_code="STF-01",
        paid_at=issued_at,
        reversed_at=reversed_at,
        reversal_reason=reversal_reason,
        advance_credit_id=advance_credit_id,
        advance_credit_status=advance_credit_status,
        advance_credit_utilized_amount=Decimal(adv_utilized) if adv_utilized is not None else None,
        advance_credit_refunded_amount=Decimal("0.00") if advance_credit_id else None,
        advance_credit_reversed_amount=Decimal("0.00") if advance_credit_id else None,
        allocation_snapshot=allocation_snapshot,
        payment_snapshot=payment_snapshot,
        branding_snapshot=branding_snapshot,
    )


class _InMemoryReceiptRepo(ReceiptRepository):
    """Executes real SQL builder for query auditing, then filters deterministic records in memory."""

    def __init__(
        self,
        rows: list[ReceiptRecordRow],
        allocs: list[PaymentAllocationMetaRow],
        invoice_items: dict[str, list[dict[str, Any]]] | None = None,
        adv_available: dict[str, Decimal] | None = None,
    ) -> None:
        self._rows = rows
        self._allocs = allocs
        self._invoice_items = invoice_items or {}
        self._adv_available = adv_available or {}
        self.last_count_filters: dict[str, Any] = {}
        self.last_list_filters: dict[str, Any] = {}
        self.detail_calls = 0

    def _matches(self, r: ReceiptRecordRow, **f) -> bool:
        if r.school_id != f["school_id"]:
            return False
        if f.get("cashier_actor_id") is not None:
            if r.collected_by != f["cashier_actor_id"] or r.collected_by_role != "CASHIER":
                return False
        elif f.get("filter_cashier_id") is not None:
            if r.collected_by != f["filter_cashier_id"]:
                return False
        if f.get("receipt_no") is not None and r.receipt_no != f["receipt_no"]:
            return False
        if f.get("payment_no") is not None and r.payment_no != f["payment_no"]:
            return False
        if f.get("receipt_status") is not None and r.status != f["receipt_status"]:
            return False
        if f.get("payment_status") is not None and r.payment_status != f["payment_status"]:
            return False
        if f.get("payment_mode") is not None and r.payment_mode != f["payment_mode"]:
            return False
        if f.get("is_family_payment") is not None and r.is_family_payment is not f["is_family_payment"]:
            return False
        if f.get("is_advance_only") is True and not (
            r.payment_allocated_amount == Decimal("0.00") and r.payment_advance_amount > Decimal("0.00")
        ):
            return False
        if f.get("is_advance_only") is False and not (r.payment_allocated_amount > Decimal("0.00")):
            return False

        row_allocs = [a for a in self._allocs if a.payment_id == r.payment_id]
        if f.get("student_id") is not None:
            sid = f["student_id"]
            if sid not in {r.primary_student_id, r.advance_student_id} | {a.student_id for a in row_allocs}:
                return False
        if f.get("student_code") is not None:
            needle = f["student_code"].lower()
            codes = [c.lower() for c in (r.student_code, r.advance_student_code) if c]
            if r.is_family_payment and r.payment_snapshot:
                for st in r.payment_snapshot.get("students", []):
                    if st.get("student_code"):
                        codes.append(str(st["student_code"]).lower())
            if not any(needle in c for c in codes):
                return False
        if f.get("admission_no") is not None:
            needle = f["admission_no"].lower()
            adms = [a.lower() for a in (r.student_admission_no, r.advance_student_admission_no) if a]
            if r.is_family_payment and r.payment_snapshot:
                for st in r.payment_snapshot.get("students", []):
                    if st.get("admission_no"):
                        adms.append(str(st["admission_no"]).lower())
            if not any(needle in a for a in adms):
                return False
        if f.get("academic_year_id") is not None:
            ay = f["academic_year_id"]
            if r.academic_year_id != ay and not any(a.academic_year_id == ay for a in row_allocs):
                return False
        if f.get("from_date") is not None and r.issued_at.date() < f["from_date"]:
            return False
        if f.get("to_date") is not None and r.issued_at.date() > f["to_date"]:
            return False
        return True

    def count_receipts(self, cur, **filters) -> int:
        super().count_receipts(cur, **filters)
        self.last_count_filters = dict(filters)
        return sum(1 for r in self._rows if self._matches(r, **filters))

    def list_receipts(self, cur, *, limit: int = 50, offset: int = 0, **filters) -> list[ReceiptRecordRow]:
        super().list_receipts(cur, limit=limit, offset=offset, **filters)
        self.last_list_filters = dict(filters)
        matched = sorted(
            [r for r in self._rows if self._matches(r, **filters)],
            key=lambda x: (x.issued_at, x.id),
            reverse=True,
        )
        # Match list query behavior: snapshots omitted in list query
        page = matched[offset : offset + limit]
        return [
            ReceiptRecordRow(
                **{
                    **r.__dict__,
                    "allocation_snapshot": None,
                    "payment_snapshot": None,
                    "branding_snapshot": None,
                }
            )
            for r in page
        ]

    def get_receipt_detail(self, cur, *, school_id: str, receipt_id: str, cashier_actor_id: str | None = None):
        self.detail_calls += 1
        super().get_receipt_detail(
            cur,
            school_id=school_id,
            receipt_id=receipt_id,
            cashier_actor_id=cashier_actor_id,
        )
        for r in self._rows:
            if r.school_id != school_id or r.id != receipt_id:
                continue
            if cashier_actor_id is not None and (
                r.collected_by != cashier_actor_id or r.collected_by_role != "CASHIER"
            ):
                return None
            return copy.deepcopy(r)
        return None

    def list_invoice_items_by_invoice_ids(self, cur, *, school_id: str, invoice_ids: list[str]):
        super().list_invoice_items_by_invoice_ids(cur, school_id=school_id, invoice_ids=invoice_ids)
        if not invoice_ids:
            return {}
        return {iid: copy.deepcopy(self._invoice_items[iid]) for iid in invoice_ids if iid in self._invoice_items}

    def get_advance_available_by_students(self, cur, school_id: str, student_ids: list[str]):
        super().get_advance_available_by_students(cur, school_id, student_ids)
        return {sid: self._adv_available.get(sid, Decimal("0.00")) for sid in student_ids}

    def get_logo_file_status(self, cur, *, school_id: str, file_id: str):
        super().get_logo_file_status(cur, school_id=school_id, file_id=file_id)
        return True, None


class _InMemoryPaymentRepo(PaymentRepository):
    def __init__(
        self,
        allocs: list[PaymentAllocationMetaRow],
        outstanding: dict[str, tuple[int, Decimal, Decimal, Decimal]] | None = None,
    ) -> None:
        self._allocs = allocs
        self._outstanding = outstanding or {}

    def get_allocation_metadata_for_payments(self, cur, *, school_id: str, payment_ids: list[str]):
        if not payment_ids:
            return []
        pid_set = set(payment_ids)
        return [a for a in self._allocs if a.payment_id in pid_set]

    def get_current_academic_session(self, cur, school_id: str):
        return CurrentAcademicSessionRow(id=AY_CURR, year_code="2026-27", name="2026-27", start_date=date(2026, 4, 1))

    def get_outstanding_summaries_for_students(self, cur, school_id: str, student_ids: list[str], *, current_year_id):
        return {sid: self._outstanding[sid] for sid in student_ids if sid in self._outstanding}


@pytest.fixture()
def offline_receipt_env():
    rcp_ind = str(uuid.uuid4())
    pay_ind = str(uuid.uuid4())
    rcp_fam = str(uuid.uuid4())
    pay_fam = str(uuid.uuid4())
    rcp_adv_only = str(uuid.uuid4())
    pay_adv_only = str(uuid.uuid4())
    rcp_inv_adv = str(uuid.uuid4())
    pay_inv_adv = str(uuid.uuid4())
    rcp_void_rev = str(uuid.uuid4())
    pay_void_rev = str(uuid.uuid4())
    rcp_other_school = str(uuid.uuid4())
    pay_other_school = str(uuid.uuid4())

    inv_1 = "50000000-0000-4000-8000-000000000001"
    inv_2 = "50000000-0000-4000-8000-000000000002"
    inv_3 = "50000000-0000-4000-8000-000000000003"
    inv_4 = "50000000-0000-4000-8000-000000000004"
    inv_5 = "50000000-0000-4000-8000-000000000005"
    inv_6 = "50000000-0000-4000-8000-000000000006"

    branding_snap = {
        "school_id": SCH_A,
        "school_code": "SCHA",
        "school_name": "Alpha Public School",
        "udise_code": "27250100101",
        "registration_no": "REG-991",
        "affiliation_board": "CBSE",
        "affiliation_no": "CBSE-1234",
        "official_email": "office@alpha.example.edu",
        "official_phone": "020-5550101",
        "website": "https://alpha.example.edu",
        "address": {
            "address_line1": "101 Knowledge Park",
            "city": "Pune",
            "state": "Maharashtra",
            "pincode": "411001",
            "country": "India",
            "display": "101 Knowledge Park, Pune, Maharashtra, 411001, India",
        },
        "branding": {
            "branding_version": 2,
            "logo_file_id": "99999999-9999-4999-8999-999999999999",
            "logo_checksum_sha256": "abc123checksum",
            "logo_download_url": "/api/erp/files/99999999-9999-4999-8999-999999999999/download",
            "logo": {
                "id": "99999999-9999-4999-8999-999999999999",
                "original_filename": "alpha_logo.png",
                "mime_type": "image/png",
                "checksum_sha256": "abc123checksum",
                "storage_key": "must/be/stripped/from/output.png",
            },
            "show_logo": True,
            "show_udise_code": True,
            "show_affiliation_details": True,
            "show_contact_info": True,
            "receipt_declaration": "Subject to realization; computer-assisted official ERP receipt.",
            "authorized_signatory_designation": "Accounts Officer",
            "default_paper_size": "A4",
            "default_orientation": "PORTRAIT",
            "storage_key": "must/be/stripped/from/output.png",
        },
    }
    branding_snap_hidden_web = copy.deepcopy(branding_snap)
    branding_snap_hidden_web["branding"]["show_website"] = False

    rows = [
        # 1. Individual mixed-session invoice payment by CASHIER_1
        _row(
            receipt_id=rcp_ind,
            school_id=SCH_A,
            receipt_no="SCHA-RCP-000001",
            payment_id=pay_ind,
            payment_no="SCHA-PAY-000001",
            total="1500.00",
            allocated="1500.00",
            advance="0.00",
            issued_at=datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc),
            collected_by=CASHIER_1,
            collected_by_role="CASHIER",
            payment_mode="CASH",
            primary_student_id=STU_1,
            student_code="STU-001",
            admission_no="ADM-001",
            student_name="Aarav Sharma",
            academic_year_id=None,
            ay_code=None,
            ay_name=None,
            allocation_snapshot=[
                {
                    "invoice_id": inv_1,
                    "invoice_no": "SCHA-INV-001",
                    "student_id": STU_1,
                    "academic_year_id": AY_PREV,
                    "academic_year_code": "2025-26",
                    "billing_period": "2025-Q4",
                    "invoice_total_amount": "800.00",
                    "remaining_before": "800.00",
                    "allocated_amount": "500.00",
                    "remaining_after": "300.00",
                    "status_before": "ISSUED",
                    "status_after": "PARTIAL",
                },
                {
                    "invoice_id": inv_2,
                    "invoice_no": "SCHA-INV-002",
                    "student_id": STU_1,
                    "academic_year_id": AY_CURR,
                    "academic_year_code": "2026-27",
                    "billing_period": "2026-Q1",
                    "invoice_total_amount": "1000.00",
                    "remaining_before": "1000.00",
                    "allocated_amount": "1000.00",
                    "remaining_after": "0.00",
                    "status_before": "ISSUED",
                    "status_after": "PAID",
                },
            ],
            payment_snapshot={
                "receipt_no": "SCHA-RCP-000001",
                "received_amount": "1500.00",
                "student": {
                    "student_id": STU_1,
                    "student_code": "STU-001",
                    "admission_no": "ADM-001",
                    "student_name": "Aarav Sharma",
                    "student_status": "ACTIVE",
                    "current_class": {"id": "c1", "class_code": "CLS-05", "name": "Grade 5"},
                    "current_section": {"id": "s1", "name": "A"},
                    "current_academic_session": {"id": AY_CURR, "year_code": "2026-27", "name": "2026-27"},
                    "blood_group": "O+",
                    "allergies": "PeanutAllergyPHI",
                    "pen": "PEN999888",
                    "apaar": "APAAR777666",
                    "aadhaar": "123456789012",
                },
                "reference_summary": {
                    "payer_name": "Aarav Sharma",
                    "instrument_ref": None,
                    "card_pan": "4111111111111111",
                    "cvv": "999",
                },
            },
            branding_snapshot=branding_snap,
        ),
        # 2. Combined sibling (family) invoice+advance receipt by CASHIER_1
        _row(
            receipt_id=rcp_fam,
            school_id=SCH_A,
            receipt_no="SCHA-RCP-000002",
            payment_id=pay_fam,
            payment_no="SCHA-PAY-000002",
            total="2500.00",
            allocated="2000.00",
            advance="500.00",
            issued_at=datetime(2026, 12, 2, 10, 30, tzinfo=timezone.utc),
            collected_by=CASHIER_1,
            collected_by_role="CASHIER",
            payment_mode="UPI",
            is_family=True,
            payer_guardian_id=GUARDIAN_1,
            guardian_name="Meera Sharma",
            advance_student_id=STU_1,
            adv_code="STU-001",
            adv_adm="ADM-001",
            adv_name="Aarav Sharma",
            advance_credit_id="40000000-0000-4000-8000-000000000001",
            advance_credit_status="AVAILABLE",
            adv_utilized="0.00",
            allocation_snapshot=[
                {"invoice_id": inv_3, "invoice_no": "SCHA-INV-003", "student_id": STU_1, "allocated_amount": "1000.00"},
                {"invoice_id": inv_4, "invoice_no": "SCHA-INV-004", "student_id": STU_2, "allocated_amount": "1000.00"},
            ],
            payment_snapshot={
                "is_family_payment": True,
                "guardian": {"guardian_id": GUARDIAN_1, "full_name": "Meera Sharma", "is_active": True, "mobile": "9999900000"},
                "students": [
                    {
                        "student_id": STU_1,
                        "student_code": "STU-001",
                        "admission_no": "ADM-001",
                        "student_name": "Aarav Sharma",
                        "student_status": "ACTIVE",
                        "relationship": "MOTHER",
                        "allocated_total": "1000.00",
                        "advance_amount": "500.00",
                        "outstanding_before": "1000.00",
                        "remaining_outstanding": "0.00",
                    },
                    {
                        "student_id": STU_2,
                        "student_code": "STU-002",
                        "admission_no": "ADM-002",
                        "student_name": "Diya Sharma",
                        "student_status": "ACTIVE",
                        "relationship": "MOTHER",
                        "allocated_total": "1000.00",
                        "advance_amount": "0.00",
                        "outstanding_before": "1500.00",
                        "remaining_outstanding": "500.00",
                    },
                ],
                "advance_student": {"student_id": STU_1, "student_code": "STU-001", "admission_no": "ADM-001", "student_name": "Aarav Sharma", "student_status": "ACTIVE"},
                "advance_credit": {"credit_id": "40000000-0000-4000-8000-000000000001", "original_amount": "500.00", "status": "AVAILABLE"},
                "received_amount": "2500.00",
            },
            branding_snapshot=branding_snap_hidden_web,
        ),
        # 3. Advance-only receipt by CASHIER_2
        _row(
            receipt_id=rcp_adv_only,
            school_id=SCH_A,
            receipt_no="SCHA-RCP-000003",
            payment_id=pay_adv_only,
            payment_no="SCHA-PAY-000003",
            total="3000.00",
            allocated="0.00",
            advance="3000.00",
            issued_at=datetime(2026, 12, 3, 11, 0, tzinfo=timezone.utc),
            collected_by=CASHIER_2,
            collected_by_role="CASHIER",
            payment_mode="NEFT",
            primary_student_id=STU_3,
            student_code="STU-003",
            admission_no="ADM-003",
            student_name="Kabir Verma",
            advance_student_id=STU_3,
            adv_code="STU-003",
            adv_adm="ADM-003",
            adv_name="Kabir Verma",
            advance_credit_id="40000000-0000-4000-8000-000000000002",
            advance_credit_status="AVAILABLE",
            adv_utilized="500.00",
            allocation_snapshot=[],
            payment_snapshot={"is_advance_only": True, "received_amount": "3000.00"},
            branding_snapshot=branding_snap,
        ),
        # 4. Invoice+advance single student receipt by TEACHER_A
        _row(
            receipt_id=rcp_inv_adv,
            school_id=SCH_A,
            receipt_no="SCHA-RCP-000004",
            payment_id=pay_inv_adv,
            payment_no="SCHA-PAY-000004",
            total="1800.00",
            allocated="1200.00",
            advance="600.00",
            issued_at=datetime(2026, 12, 4, 14, 0, tzinfo=timezone.utc),
            collected_by=ADMIN_A,
            collected_by_role="TEACHER_ADMIN",
            payment_mode="BANK_TRANSFER",
            primary_student_id=STU_1,
            student_code="STU-001",
            admission_no="ADM-001",
            student_name="Aarav Sharma",
            advance_student_id=STU_1,
            adv_code="STU-001",
            adv_adm="ADM-001",
            adv_name="Aarav Sharma",
            advance_credit_id="40000000-0000-4000-8000-000000000003",
            advance_credit_status="AVAILABLE",
            adv_utilized="0.00",
            allocation_snapshot=[{"invoice_id": inv_5, "invoice_no": "SCHA-INV-005", "allocated_amount": "1200.00"}],
            payment_snapshot={"received_amount": "1800.00"},
            branding_snapshot={},  # Historical missing snapshot
        ),
        # 5. Voided/Reversed receipt retaining original amounts separately from current status
        _row(
            receipt_id=rcp_void_rev,
            school_id=SCH_A,
            receipt_no="SCHA-RCP-000005",
            payment_id=pay_void_rev,
            payment_no="SCHA-PAY-000005",
            total="900.00",
            allocated="900.00",
            advance="0.00",
            issued_at=datetime(2026, 12, 5, 16, 0, tzinfo=timezone.utc),
            collected_by=CASHIER_1,
            collected_by_role="CASHIER",
            payment_mode="CASH",
            receipt_status="VOID",
            payment_status="REVERSED",
            void_reason="Payment reversed in settlement test",
            voided_by=ADMIN_A,
            voided_at=datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc),
            reversal_reason="Duplicate entry",
            reversed_at=datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc),
            primary_student_id=STU_2,
            student_code="STU-002",
            admission_no="ADM-002",
            student_name="Diya Sharma",
            allocation_snapshot=[{"invoice_id": inv_6, "invoice_no": "SCHA-INV-006", "allocated_amount": "900.00"}],
            payment_snapshot={"received_amount": "900.00", "status": "COMPLETED"},
            branding_snapshot=branding_snap,
        ),
        # 6. School B receipt (cross-tenant isolation check)
        _row(
            receipt_id=rcp_other_school,
            school_id=SCH_B,
            receipt_no="SCHB-RCP-000001",
            payment_id=pay_other_school,
            payment_no="SCHB-PAY-000001",
            total="700.00",
            allocated="700.00",
            advance="0.00",
            issued_at=datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc),
            collected_by="99999999-0000-4000-8000-000000000099",
            collected_by_role="TEACHER_ADMIN",
            primary_student_id=STU_B,
            student_code="STUB-1",
            admission_no="ADMB-1",
            student_name="Other Student",
            allocation_snapshot=[{"invoice_no": "SCHB-INV-001", "allocated_amount": "700.00"}],
            payment_snapshot={"received_amount": "700.00"},
            branding_snapshot={},
        ),
    ]

    allocs = [
        PaymentAllocationMetaRow(pay_ind, STU_1, AY_PREV, "2025-26", "2025-26", Decimal("500.00")),
        PaymentAllocationMetaRow(pay_ind, STU_1, AY_CURR, "2026-27", "2026-27", Decimal("1000.00")),
        PaymentAllocationMetaRow(pay_fam, STU_1, AY_CURR, "2026-27", "2026-27", Decimal("1000.00")),
        PaymentAllocationMetaRow(pay_fam, STU_2, AY_CURR, "2026-27", "2026-27", Decimal("1000.00")),
        PaymentAllocationMetaRow(pay_inv_adv, STU_1, AY_CURR, "2026-27", "2026-27", Decimal("1200.00")),
        PaymentAllocationMetaRow(pay_void_rev, STU_2, AY_CURR, "2026-27", "2026-27", Decimal("900.00")),
        PaymentAllocationMetaRow(pay_other_school, STU_B, AY_CURR, "2026-27", "2026-27", Decimal("700.00")),
    ]

    app = create_app(
        config_name="testing",
        config_overrides={
            "ERP_DATABASE_URL": "postgresql://postgres:unused@127.0.0.1:59999/unused",
            "ERP_DB_CONNECT_TIMEOUT": 1,
        },
        load_dotenv_file=False,
    )
    invoice_items = {
        inv_1: [
            {"item_id": "i1", "fee_head_id": "h1", "fee_head_code": "TUI", "fee_head_name": "Tuition Fee", "fee_frequency": "QUARTERLY", "description": "Q4 Tuition", "quantity": 1, "unit_amount": "800.00", "original_amount": "800.00", "discount_amount": "0.00", "net_amount": "800.00", "is_one_time_charge": False, "is_active_charge": True}
        ],
        inv_2: [
            {"item_id": "i2", "fee_head_id": "h2", "fee_head_code": "DEV", "fee_head_name": "Development Fee", "fee_frequency": "ANNUAL", "description": "Annual Dev", "quantity": 1, "unit_amount": "1000.00", "original_amount": "1000.00", "discount_amount": "0.00", "net_amount": "1000.00", "is_one_time_charge": False, "is_active_charge": True}
        ],
        inv_3: [
            {"item_id": "i3", "fee_head_id": "h1", "fee_head_code": "TUI", "fee_head_name": "Tuition Fee", "fee_frequency": "QUARTERLY", "description": "Q1 Tuition", "quantity": 1, "unit_amount": "1000.00", "original_amount": "1000.00", "discount_amount": "0.00", "net_amount": "1000.00", "is_one_time_charge": False, "is_active_charge": True}
        ],
        inv_4: [
            {"item_id": "i4", "fee_head_id": "h1", "fee_head_code": "TUI", "fee_head_name": "Tuition Fee", "fee_frequency": "QUARTERLY", "description": "Q1 Sibling Tuition", "quantity": 1, "unit_amount": "1500.00", "original_amount": "1500.00", "discount_amount": "0.00", "net_amount": "1500.00", "is_one_time_charge": False, "is_active_charge": True}
        ],
    }
    outstanding_map = {
        STU_1: (1, Decimal("300.00"), Decimal("0.00"), Decimal("300.00")),
        STU_2: (1, Decimal("500.00"), Decimal("500.00"), Decimal("0.00")),
        STU_3: (0, Decimal("0.00"), Decimal("0.00"), Decimal("0.00")),
    }
    adv_avail_map = {
        STU_1: Decimal("500.00"),
        STU_2: Decimal("0.00"),
        STU_3: Decimal("2500.00"),
    }

    fake_db = _ReadOnlyFakeDB()
    fake_repo = _InMemoryReceiptRepo(rows, allocs, invoice_items=invoice_items, adv_available=adv_avail_map)
    fake_pay_repo = _InMemoryPaymentRepo(allocs, outstanding=outstanding_map)
    fake_ent = _FakeEntitlementService(fake_db)
    fake_ent.school_states[SCH_A] = _make_access_state()
    fake_ent.school_states[SCH_B] = _make_access_state()

    identities = {
        ADMIN_A: AuthenticatedERPIdentity(ADMIN_A, SCH_A, "SCHA", "LEGACY_STAFF", "TEACHER_ADMIN", "ADM-A", "Admin A"),
        CASHIER_1: AuthenticatedERPIdentity(CASHIER_1, SCH_A, "SCHA", "ERP_CASHIER", "CASHIER", "CSH-1", "Cashier 1", 1),
        CASHIER_2: AuthenticatedERPIdentity(CASHIER_2, SCH_A, "SCHA", "ERP_CASHIER", "CASHIER", "CSH-2", "Cashier 2", 1),
        TEACHER_A: AuthenticatedERPIdentity(TEACHER_A, SCH_A, "SCHA", "LEGACY_STAFF", "TEACHER", "TCH-1", "Teacher A"),
        QR_STAFF_A: AuthenticatedERPIdentity(QR_STAFF_A, SCH_A, "SCHA", "LEGACY_STAFF", "QR_STAFF", "QR-1", "QR Staff"),
        ACCOUNTANT_A: AuthenticatedERPIdentity(ACCOUNTANT_A, SCH_A, "SCHA", "LEGACY_STAFF", "ACCOUNTANT", "ACC-1", "Accountant"),
        SUPER_ADMIN: AuthenticatedERPIdentity(SUPER_ADMIN, None, None, "PLATFORM_SUPER_ADMIN", "SUPER_ADMIN", "SA-1", "Super Admin", 1),
    }

    token_svc = app.extensions["token_service"]
    tokens = {
        k: token_svc.issue_access_token(
            user_id=ident.user_id,
            school_id=ident.school_id,
            identity_type=ident.identity_type,
            role=ident.role,
            token_version=ident.token_version,
        )[0]
        for k, ident in identities.items()
    }

    app.extensions["auth_service"].verify_active_erp_identity = lambda claims: identities[claims.sub]
    app.extensions["revoked_token_repo"] = _FakeRevokedRepo()
    app.extensions["entitlement_service"] = fake_ent
    app.extensions["receipt_service"] = ReceiptService(
        fake_db,
        receipt_repo=fake_repo,
        payment_repo=fake_pay_repo,
    )

    try:
        yield {
            "app": app,
            "client": app.test_client(),
            "fake_db": fake_db,
            "fake_repo": fake_repo,
            "fake_ent": fake_ent,
            "tokens": tokens,
            "ids": {
                "rcp_ind": rcp_ind,
                "rcp_fam": rcp_fam,
                "rcp_adv_only": rcp_adv_only,
                "rcp_inv_adv": rcp_inv_adv,
                "rcp_void_rev": rcp_void_rev,
                "rcp_other_school": rcp_other_school,
            },
        }
    finally:
        app.extensions["db"].close_all()


def _auth(tok: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {tok}"}


def test_step9e2_permissions_and_route_registration(offline_receipt_env):
    assert "payments:receipts:read" in SCHOOL_ACTIVE_PERMISSIONS
    assert "payments:receipts:read" in ROLE_PERMISSIONS["CASHIER"]
    assert "payments:receipts:read" in ROLE_PERMISSIONS["TEACHER_ADMIN"]
    assert "payments:receipts:read" not in ROLE_PERMISSIONS["TEACHER"]
    assert len(FUTURE_PERMISSION_NAMESPACES["payments"]) >= 2

    app = offline_receipt_env["app"]
    rules = [(r.rule, m) for r in app.url_map.iter_rules() for m in r.methods if m not in ("HEAD", "OPTIONS")]
    assert ("/api/erp/payments/receipts", "GET") in rules
    assert ("/api/erp/payments/receipts/<receipt_id>", "GET") in rules
    assert ("/api/erp/payments/receipts/<receipt_id>/document-data", "GET") in rules


def test_step9e2_rbac_tenant_and_entitlement_isolation(offline_receipt_env):
    client = offline_receipt_env["client"]
    toks = offline_receipt_env["tokens"]
    fake_ent = offline_receipt_env["fake_ent"]
    ids = offline_receipt_env["ids"]

    assert client.get("/api/erp/payments/receipts").status_code == 401
    for denied in (TEACHER_A, QR_STAFF_A, ACCOUNTANT_A, SUPER_ADMIN):
        assert client.get("/api/erp/payments/receipts", headers=_auth(toks[denied])).status_code == 403
        assert (
            client.get(f"/api/erp/payments/receipts/{ids['rcp_ind']}", headers=_auth(toks[denied])).status_code == 403
        )

    # Cross-tenant school_id param spoofing -> 403
    assert (
        client.get(f"/api/erp/payments/receipts?school_id={SCH_B}", headers=_auth(toks[ADMIN_A])).status_code == 403
    )
    # Cross-school receipt UUID -> 404 (no existence leak)
    assert (
        client.get(f"/api/erp/payments/receipts/{ids['rcp_other_school']}", headers=_auth(toks[ADMIN_A])).status_code
        == 404
    )

    # Grace READ_ONLY and BLOCK_BILLING permit GET lookup even with PDF_RECEIPT disabled (reserved for 9E.3)
    for gp in ("READ_ONLY", "BLOCK_BILLING"):
        fake_ent.school_states[SCH_A] = _make_access_state(
            erp_status="GRACE", grace_policy=gp, pdf_receipt_enabled=False
        )
        assert client.get("/api/erp/payments/receipts", headers=_auth(toks[ADMIN_A])).status_code == 200

    # GRACE_LOCKED, EXPIRED, and MODULE_DISABLED deny access -> 403
    for state in (
        _make_access_state(erp_status="GRACE", grace_policy="LOCKED"),
        _make_access_state(erp_status="EXPIRED"),
        _make_access_state(payments_enabled=False),
        _make_access_state(school_status="SUSPENDED"),
    ):
        fake_ent.school_states[SCH_A] = state
        assert client.get("/api/erp/payments/receipts", headers=_auth(toks[ADMIN_A])).status_code == 403


def test_step9e2_cashier_isolation_and_exact_receipt_lookup(offline_receipt_env):
    client = offline_receipt_env["client"]
    toks = offline_receipt_env["tokens"]
    ids = offline_receipt_env["ids"]
    fake_db = offline_receipt_env["fake_db"]

    # Cashier 1 sees only Cashier 1 receipts (3 of 5 in School A)
    res = client.get("/api/erp/payments/receipts", headers=_auth(toks[CASHIER_1]))
    assert res.status_code == 200
    body = res.get_json()["data"]
    assert body["scope"] == "OWN_COLLECTIONS_ONLY"
    assert [r["receipt_no"] for r in body["receipts"]] == [
        "SCHA-RCP-000005",
        "SCHA-RCP-000002",
        "SCHA-RCP-000001",
    ]
    # Cashier cannot filter by cashier_id -> 403
    assert (
        client.get(f"/api/erp/payments/receipts?cashier_id={CASHIER_2}", headers=_auth(toks[CASHIER_1])).status_code
        == 403
    )
    # Cashier cannot access another cashier's or admin's receipt detail -> 404
    assert client.get(f"/api/erp/payments/receipts/{ids['rcp_adv_only']}", headers=_auth(toks[CASHIER_1])).status_code == 404
    assert client.get(f"/api/erp/payments/receipts/{ids['rcp_inv_adv']}", headers=_auth(toks[CASHIER_1])).status_code == 404

    # Exact permanent receipt_no lookup (case-insensitive input normalized to uppercase SQL exact index lookup)
    exact_res = client.get("/api/erp/payments/receipts?receipt_no=scha-rcp-000002", headers=_auth(toks[CASHIER_1]))
    assert exact_res.status_code == 200
    assert len(exact_res.get_json()["data"]["receipts"]) == 1
    assert exact_res.get_json()["data"]["receipts"][0]["receipt_id"] == ids["rcp_fam"]
    assert any("r.receipt_no = %s" in q and "SCHA-RCP-000002" in p for q, p in fake_db.executed_queries)


def test_step9e2_family_advance_mixed_session_filters_and_pagination(offline_receipt_env):
    client = offline_receipt_env["client"]
    toks = offline_receipt_env["tokens"]
    ids = offline_receipt_env["ids"]

    # Student-wise history including shared family receipt without duplicates + exact attribution distinction
    stu1_res = client.get(f"/api/erp/payments/receipts?student_id={STU_1}", headers=_auth(toks[ADMIN_A]))
    assert stu1_res.status_code == 200
    stu1_list = stu1_res.get_json()["data"]["receipts"]
    assert [r["receipt_id"] for r in stu1_list] == [ids["rcp_inv_adv"], ids["rcp_fam"], ids["rcp_ind"]]

    fam_entry = next(r for r in stu1_list if r["receipt_id"] == ids["rcp_fam"])
    assert fam_entry["receipt_type"] == "FAMILY_INVOICE_AND_ADVANCE"
    assert fam_entry["student_attribution"] == {
        "student_id": STU_1,
        "is_shared_family_receipt": True,
        "full_receipt_total_amount": "2500.00",
        "student_allocated_amount": "1000.00",
        "student_advance_amount": "500.00",
        "student_total_attributed_amount": "1500.00",
    }

    # Mixed-session individual receipt found when filtering by historical academic_year_id
    ay_prev_res = client.get(f"/api/erp/payments/receipts?academic_year_id={AY_PREV}", headers=_auth(toks[ADMIN_A]))
    assert ay_prev_res.status_code == 200
    prev_rows = ay_prev_res.get_json()["data"]["receipts"]
    assert [r["receipt_id"] for r in prev_rows] == [ids["rcp_ind"]]
    assert prev_rows[0]["academic_session_attribution"]["is_mixed_session"] is True
    assert prev_rows[0]["academic_session_attribution"]["academic_year_id"] is None
    assert [s["year_code"] for s in prev_rows[0]["academic_session_attribution"]["distinct_sessions"]] == [
        "2025-26",
        "2026-27",
    ]

    # Advance-only filter, payment_mode filter, cashier filter, date range & receipt status filter
    adv_only = client.get(
        f"/api/erp/payments/receipts?is_advance_only=true&payment_mode=NEFT&cashier_id={CASHIER_2}",
        headers=_auth(toks[ADMIN_A]),
    )
    assert adv_only.status_code == 200
    adv_items = adv_only.get_json()["data"]["receipts"]
    assert [r["receipt_id"] for r in adv_items] == [ids["rcp_adv_only"]]
    assert adv_items[0]["receipt_type"] == "ADVANCE_ONLY"
    assert adv_items[0]["current_payment_status"]["advance_credit"]["available_amount"] == "2500.00"

    date_void = client.get(
        "/api/erp/payments/receipts?from_date=2026-12-05&to_date=2026-12-05&receipt_status=VOID",
        headers=_auth(toks[ADMIN_A]),
    )
    assert date_void.status_code == 200
    assert [r["receipt_id"] for r in date_void.get_json()["data"]["receipts"]] == [ids["rcp_void_rev"]]

    # Bounded pagination
    p1 = client.get("/api/erp/payments/receipts?limit=2&offset=0", headers=_auth(toks[ADMIN_A])).get_json()["data"]
    p2 = client.get("/api/erp/payments/receipts?limit=2&offset=2", headers=_auth(toks[ADMIN_A])).get_json()["data"]
    p3 = client.get("/api/erp/payments/receipts?limit=2&offset=4", headers=_auth(toks[ADMIN_A])).get_json()["data"]
    assert p1["pagination"] == {"limit": 2, "offset": 0, "total_count": 5, "returned_count": 2, "has_more": True}
    assert p2["pagination"] == {"limit": 2, "offset": 2, "total_count": 5, "returned_count": 2, "has_more": True}
    assert p3["pagination"] == {"limit": 2, "offset": 4, "total_count": 5, "returned_count": 1, "has_more": False}


def test_step9e2_detail_immutability_missing_snapshot_and_validation(offline_receipt_env):
    client = offline_receipt_env["client"]
    toks = offline_receipt_env["tokens"]
    ids = offline_receipt_env["ids"]
    fake_db = offline_receipt_env["fake_db"]

    # Detail on VOID/REVERSED receipt preserves original_receipt_data vs current_payment_status & strips storage_key
    void_detail = client.get(
        f"/api/erp/payments/receipts/{ids['rcp_void_rev']}", headers=_auth(toks[ADMIN_A])
    )
    assert void_detail.status_code == 200
    d = void_detail.get_json()["data"]
    assert d["original_receipt_data"]["total_amount"] == "900.00"
    assert d["current_payment_status"]["payment_status"] == "REVERSED"
    assert d["current_payment_status"]["net_settled_amount"] == "0.00"
    assert d["current_payment_status"]["void_info"]["void_reason"] == "Payment reversed in settlement test"
    assert "storage_key" not in str(d["original_snapshot"])
    assert d["reprint_policy"] == {
        "read_only": True,
        "generates_new_receipt_id": False,
        "mutates_financials": False,
        "physical_print_confirmed": False,
    }
    # Invoice-level allocation snapshot is never fabricated into fake fee-head rows
    alloc_snap = d["original_snapshot"]["allocation_snapshot"]
    assert len(alloc_snap) == 1
    assert alloc_snap[0]["invoice_no"] == "SCHA-INV-006"
    assert alloc_snap[0]["allocated_amount"] == "900.00"

    # Missing historical branding snapshot produces notice without fabricating branding
    no_brand = client.get(
        f"/api/erp/payments/receipts/{ids['rcp_inv_adv']}", headers=_auth(toks[ADMIN_A])
    ).get_json()["data"]
    assert no_brand["original_snapshot"]["has_historical_branding_snapshot"] is False
    assert "not fabricated" in no_brand["original_snapshot"]["branding_notice"]
    assert no_brand["receipt_type"] == "INVOICE_AND_ADVANCE"

    # Read-only guarantee: zero transactions and zero advance_credit_applications receipt confusion
    assert fake_db.transaction_calls == 0
    assert any(re.search(r"\bFROM receipts r\b", q) for q, _p in fake_db.executed_queries)
    for q, _p in fake_db.executed_queries:
        assert re.search(r"\bFROM receipts r\b", q) or re.search(r"\bFROM refunds rf\b", q)
        assert "advance_credit_applications" not in q

    # Sanitized 400 validation errors on malformed filters and invalid UUIDs
    for bad_path in (
        "/api/erp/payments/receipts/not-a-uuid",
        "/api/erp/payments/receipts/not-a-uuid/document-data",
        "/api/erp/payments/receipts?student_id=bad-uuid",
        "/api/erp/payments/receipts?from_date=2026-12-10&to_date=2026-12-01",
        "/api/erp/payments/receipts?receipt_status=UNKNOWN",
        "/api/erp/payments/receipts?payment_status=BOGUS",
        "/api/erp/payments/receipts?payment_mode=CRYPTO",
        "/api/erp/payments/receipts?is_family_payment=maybe",
        "/api/erp/payments/receipts?limit=101",
    ):
        r = client.get(bad_path, headers=_auth(toks[ADMIN_A]))
        assert r.status_code == 400


def test_step9e3_document_data_individual_partial_mixed_and_privacy(offline_receipt_env):
    client = offline_receipt_env["client"]
    toks = offline_receipt_env["tokens"]
    ids = offline_receipt_env["ids"]
    fake_db = offline_receipt_env["fake_db"]

    r1 = client.get(f"/api/erp/payments/receipts/{ids['rcp_ind']}/document-data", headers=_auth(toks[CASHIER_1]))
    assert r1.status_code == 200
    doc = r1.get_json()["data"]

    assert doc["document_metadata"]["render_mode"] == "DESKTOP_CLIENT"
    assert doc["document_metadata"]["generates_new_receipt_id_on_reprint"] is False
    assert doc["school"]["udise_code"] == "27250100101"
    assert doc["school"]["website"] == "https://alpha.example.edu"
    # Pre-020 historical snapshot containing website defaults show_website=True
    assert doc["school"]["branding"]["show_website"] is True
    assert doc["school"]["branding"]["effective_show_website"] is True
    assert doc["school"]["branding"]["receipt_declaration"].startswith("Subject to realization")
    assert doc["school"]["branding"]["authorized_signatory_designation"] == "Accounts Officer"

    rcp = doc["receipt"]
    assert rcp["receipt_no"] == "SCHA-RCP-000001"
    assert rcp["payment_no"] == "SCHA-PAY-000001"
    assert rcp["fresh_payment_amount"] == "1500.00"
    assert rcp["allocated_amount"] == "1500.00"
    assert rcp["newly_collected_advance_amount"] == "0.00"
    assert rcp["total_received_amount"] == "1500.00"
    assert rcp["academic_session_attribution"]["is_mixed_session"] is True
    assert rcp["student"]["current_class"]["name"] == "Grade 5"
    assert rcp["student"]["current_section"]["name"] == "A"

    # Partial invoice allocation & batched fee_invoice_items without fabricated fee-head split
    assert len(rcp["allocations"]) == 2
    a0 = rcp["allocations"][0]
    assert a0["invoice_total_amount"] == "800.00"
    assert a0["allocated_amount"] == "500.00"
    assert a0["remaining_after"] == "300.00"
    assert a0["has_fee_particulars"] is True
    assert a0["fee_particulars"][0]["fee_head_code"] == "TUI"
    assert "not split across individual fee heads" in a0["particulars_allocation_note"]

    # Current status separate from immutable snapshot
    assert doc["current_status"]["is_live_balance"] is True
    assert doc["current_status"]["refund_status"] == "NONE"
    assert doc["current_status"]["student_account_summaries"][0]["total_account_outstanding"] == "300.00"
    assert doc["current_status"]["student_account_summaries"][0]["available_advance_credit"] == "500.00"

    # Strict privacy allowlists stripped all injected PHI, gov IDs, paths & card/password keys
    raw_dump = str(doc)
    for forbidden in ("PeanutAllergyPHI", "PEN999888", "APAAR777666", "123456789012", "4111111111111111", "storage_key"):
        assert forbidden not in raw_dump

    # Reprinting again uses same permanent receipt_no and triggers zero write SQL/transactions
    r2 = client.get(f"/api/erp/payments/receipts/{ids['rcp_ind']}/document-data", headers=_auth(toks[CASHIER_1]))
    assert r2.status_code == 200
    assert r2.get_json()["data"]["receipt"]["receipt_no"] == "SCHA-RCP-000001"
    assert fake_db.transaction_calls == 0


def test_step9e3_document_data_family_advance_website_hidden_and_missing_snapshot(offline_receipt_env):
    client = offline_receipt_env["client"]
    toks = offline_receipt_env["tokens"]
    ids = offline_receipt_env["ids"]

    # 1. Family receipt with explicit show_website=False + advance + per-student allocations
    fam_res = client.get(f"/api/erp/payments/receipts/{ids['rcp_fam']}/document-data", headers=_auth(toks[ADMIN_A]))
    assert fam_res.status_code == 200
    fdoc = fam_res.get_json()["data"]
    assert fdoc["school"]["branding"]["show_website"] is False
    assert fdoc["school"]["branding"]["effective_show_website"] is False
    assert fdoc["receipt"]["guardian"]["full_name"] == "Meera Sharma"
    assert "9999900000" not in str(fdoc["receipt"]["guardian"])
    assert len(fdoc["receipt"]["family_students"]) == 2
    assert fdoc["receipt"]["family_students"][0]["allocations"][0]["fee_particulars"][0]["fee_head_code"] == "TUI"
    assert fdoc["receipt"]["newly_collected_advance_amount"] == "500.00"
    assert len(fdoc["current_status"]["student_account_summaries"]) == 2

    # 2. Advance-only receipt
    adv_res = client.get(f"/api/erp/payments/receipts/{ids['rcp_adv_only']}/document-data", headers=_auth(toks[CASHIER_2]))
    assert adv_res.status_code == 200
    adoc = adv_res.get_json()["data"]
    assert adoc["receipt"]["is_advance_only"] is True
    assert adoc["receipt"]["allocated_amount"] == "0.00"
    assert adoc["receipt"]["newly_collected_advance_amount"] == "3000.00"
    assert adoc["receipt"]["fresh_payment_amount"] == "3000.00"
    assert adoc["receipt"]["advance_student"]["student_code"] == "STU-003"
    assert adoc["current_status"]["advance_credit"]["available_amount"] == "2500.00"

    # 3. Invoice+Advance with missing {} branding snapshot -> never fabricates branding or live website
    miss_res = client.get(f"/api/erp/payments/receipts/{ids['rcp_inv_adv']}/document-data", headers=_auth(toks[ADMIN_A]))
    assert miss_res.status_code == 200
    mdoc = miss_res.get_json()["data"]
    assert mdoc["school"]["has_historical_branding_snapshot"] is False
    assert mdoc["school"]["snapshot_source"] == "MISSING_HISTORICAL_SNAPSHOT"
    assert mdoc["school"]["website"] is None
    assert mdoc["school"]["branding"]["logo_file_id"] is None
    assert mdoc["school"]["branding"]["effective_show_website"] is False
    assert mdoc["receipt"]["snapshot_availability"]["has_historical_branding_snapshot"] is False
    assert "logo_retrieval_dependency_notice" not in mdoc["school"]["branding"]
    assert mdoc["school"]["branding"]["logo_status"] == "MISSING_SNAPSHOT"
    assert mdoc["school"]["branding"]["logo_available"] is False


def test_step9e3_document_data_rbac_pdf_receipt_entitlement_and_migration_020_offline(offline_receipt_env):
    client = offline_receipt_env["client"]
    toks = offline_receipt_env["tokens"]
    ids = offline_receipt_env["ids"]
    fake_ent = offline_receipt_env["fake_ent"]

    # Auth, RBAC, cashier & cross-tenant isolation
    assert client.get(f"/api/erp/payments/receipts/{ids['rcp_ind']}/document-data").status_code == 401
    for denied in (TEACHER_A, QR_STAFF_A, ACCOUNTANT_A, SUPER_ADMIN):
        assert client.get(f"/api/erp/payments/receipts/{ids['rcp_ind']}/document-data", headers=_auth(toks[denied])).status_code == 403
    assert client.get(f"/api/erp/payments/receipts/{ids['rcp_adv_only']}/document-data", headers=_auth(toks[CASHIER_1])).status_code == 404
    assert client.get(f"/api/erp/payments/receipts/{ids['rcp_other_school']}/document-data", headers=_auth(toks[ADMIN_A])).status_code == 404
    assert client.get(f"/api/erp/payments/receipts/{ids['rcp_ind']}/document-data?school_id={SCH_B}", headers=_auth(toks[ADMIN_A])).status_code == 403

    # PDF_RECEIPT disabled -> list remains 200, document-data returns 403 FEATURE_DISABLED
    fake_ent.school_states[SCH_A] = _make_access_state(pdf_receipt_enabled=False)
    assert client.get("/api/erp/payments/receipts", headers=_auth(toks[ADMIN_A])).status_code == 200
    res_no_feat = client.get(f"/api/erp/payments/receipts/{ids['rcp_ind']}/document-data", headers=_auth(toks[ADMIN_A]))
    assert res_no_feat.status_code == 403
    assert res_no_feat.get_json()["error"]["code"] == "FEATURE_DISABLED"

    # Grace READ_ONLY and BLOCK_BILLING with PDF_RECEIPT enabled allow GET document-data
    for gp in ("READ_ONLY", "BLOCK_BILLING"):
        fake_ent.school_states[SCH_A] = _make_access_state(erp_status="GRACE", grace_policy=gp, pdf_receipt_enabled=True)
        assert client.get(f"/api/erp/payments/receipts/{ids['rcp_ind']}/document-data", headers=_auth(toks[ADMIN_A])).status_code == 200

    # GRACE_LOCKED & EXPIRED deny document-data
    for st in (_make_access_state(erp_status="GRACE", grace_policy="LOCKED"), _make_access_state(erp_status="EXPIRED")):
        fake_ent.school_states[SCH_A] = st
        assert client.get(f"/api/erp/payments/receipts/{ids['rcp_ind']}/document-data", headers=_auth(toks[ADMIN_A])).status_code == 403

    # Proposed Migration 020 SQL guard verification (offline)
    import sys
    from pathlib import Path

    prop_dir = Path(__file__).resolve().parents[2] / "erp_database" / "proposals"
    sys.path.insert(0, str(prop_dir))
    try:
        from test_020_website_visibility import test_020_proposal_sql_guards_and_safety_offline

        test_020_proposal_sql_guards_and_safety_offline()
    finally:
        sys.path.remove(str(prop_dir))


def test_step9e5_reprint_void_allowlists_sanitization_and_headers(offline_receipt_env):
    client = offline_receipt_env["client"]
    toks = offline_receipt_env["tokens"]
    ids = offline_receipt_env["ids"]
    fake_db = offline_receipt_env["fake_db"]
    fake_repo = offline_receipt_env["fake_repo"]

    # 1. Cache-Control: private, no-store & X-Content-Type-Options: nosniff on all 3 receipt endpoints
    for url in (
        "/api/erp/payments/receipts",
        f"/api/erp/payments/receipts/{ids['rcp_ind']}",
        f"/api/erp/payments/receipts/{ids['rcp_ind']}/document-data",
    ):
        resp = client.get(url, headers=_auth(toks[ADMIN_A]))
        assert resp.status_code == 200
        assert resp.headers.get("Cache-Control") == "private, no-store"
        assert resp.headers.get("X-Content-Type-Options") == "nosniff"

    # 2. Reprint presentation modes: ORIGINAL vs REPRINT preserve receipt_no, amounts & zero print proof
    r_orig = client.get(f"/api/erp/payments/receipts/{ids['rcp_ind']}/document-data", headers=_auth(toks[CASHIER_1]))
    r_repr = client.get(
        f"/api/erp/payments/receipts/{ids['rcp_ind']}/document-data?reprint=true",
        headers=_auth(toks[CASHIER_1]),
    )
    assert r_orig.status_code == 200 and r_repr.status_code == 200
    d_orig = r_orig.get_json()["data"]
    d_repr = r_repr.get_json()["data"]
    assert d_orig["document_metadata"]["presentation_mode"] == "ORIGINAL"
    assert d_orig["document_metadata"]["is_reprint_request"] is False
    assert d_orig["document_metadata"]["copy_label"] == "ORIGINAL"
    assert d_repr["document_metadata"]["presentation_mode"] == "REPRINT"
    assert d_repr["document_metadata"]["is_reprint_request"] is True
    assert d_repr["document_metadata"]["copy_label"] == "REPRINT / DUPLICATE COPY"
    assert d_repr["document_metadata"]["physical_print_confirmed"] is False
    assert d_repr["receipt"]["receipt_no"] == d_orig["receipt"]["receipt_no"] == "SCHA-RCP-000001"
    assert d_repr["receipt"]["total_received_amount"] == d_orig["receipt"]["total_received_amount"] == "1500.00"
    assert client.get(
        f"/api/erp/payments/receipts/{ids['rcp_ind']}/document-data?reprint=invalid",
        headers=_auth(toks[CASHIER_1]),
    ).status_code == 400

    # 3. VOID receipt presentation never pretends active payment confirmation & keeps reversal data authentic
    v_det = client.get(f"/api/erp/payments/receipts/{ids['rcp_void_rev']}", headers=_auth(toks[ADMIN_A])).get_json()["data"]
    assert v_det["is_active_payment_confirmation"] is False
    assert v_det["status_presentation"]["is_void"] is True
    assert v_det["status_presentation"]["watermark_label"] == "VOID RECEIPT"
    assert "VOIDED" in v_det["original_receipt_data"]["manual_verification_notice"]

    v_doc = client.get(
        f"/api/erp/payments/receipts/{ids['rcp_void_rev']}/document-data",
        headers=_auth(toks[ADMIN_A]),
    ).get_json()["data"]
    assert v_doc["document_metadata"]["is_active_payment_confirmation"] is False
    assert v_doc["document_metadata"]["copy_label"] == "VOID RECEIPT (AUDIT COPY ONLY)"
    assert v_doc["receipt"]["is_active_payment_confirmation"] is False
    assert v_doc["receipt"]["status_presentation"]["is_void"] is True
    assert v_doc["receipt"]["original_receipt_data"]["total_received_amount"] == "900.00"
    assert v_doc["current_status"]["reversal_refund_details"]["reversal_reason"] == "Duplicate entry"
    assert v_doc["current_status"]["reversal_refund_details"]["void_info"]["void_reason"] == "Payment reversed in settlement test"

    # 4. Nested snapshot privacy allowlists across BOTH detail and document-data + unsafe URL / control char sanitization
    target_row = next(r for r in fake_repo._rows if r.id == ids["rcp_ind"])
    mutated_brand = copy.deepcopy(target_row.branding_snapshot)
    mutated_brand["website"] = "javascript:alert(1)"
    mutated_brand["branding"]["signatory_assets"] = {"principal_signature": {"id": "secret-sig"}}
    mutated_brand["branding"]["principal_signature_file_id"] = "secret-sig-id"
    mutated_pay = copy.deepcopy(target_row.payment_snapshot)
    mutated_pay["reference_summary"]["remarks"] = "Note\x00\x07\nLine2"
    mutated_row = ReceiptRecordRow(
        **{**target_row.__dict__, "branding_snapshot": mutated_brand, "payment_snapshot": mutated_pay}
    )
    fake_repo._rows = [mutated_row if r.id == ids["rcp_ind"] else r for r in fake_repo._rows]

    sec_det = client.get(f"/api/erp/payments/receipts/{ids['rcp_ind']}", headers=_auth(toks[ADMIN_A])).get_json()["data"]
    sec_doc = client.get(
        f"/api/erp/payments/receipts/{ids['rcp_ind']}/document-data",
        headers=_auth(toks[ADMIN_A]),
    ).get_json()["data"]

    for payload_dump in (str(sec_det), str(sec_doc)):
        for forbidden in (
            "PeanutAllergyPHI",
            "PEN999888",
            "APAAR777666",
            "123456789012",
            "4111111111111111",
            "storage_key",
            "signatory_assets",
            "secret-sig",
            "javascript:",
        ):
            assert forbidden not in payload_dump
    assert sec_det["original_snapshot"]["branding_snapshot"]["website"] is None
    assert sec_doc["school"]["website"] is None
    assert sec_doc["school"]["branding"]["effective_show_website"] is False
    assert sec_doc["receipt"]["reference_summary"]["remarks"] == "Note Line2"
    assert "\x00" not in sec_doc["receipt"]["reference_summary"]["remarks"]

    # 5. Standalone voiding & server PDF generation routes remain absent; zero write transactions occurred
    assert client.post(f"/api/erp/payments/receipts/{ids['rcp_ind']}/void", headers=_auth(toks[ADMIN_A]), json={}).status_code in (404, 405)
    assert client.get(f"/api/erp/payments/receipts/{ids['rcp_ind']}/pdf", headers=_auth(toks[ADMIN_A])).status_code in (404, 405)
    assert fake_db.transaction_calls == 0
