"""Steps 9F.6–9F.7 Offline Verification Suite — Receipt Integration, Cheque/Refund/Reversal Presentation & Financial Checks."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from app import create_app
from app.auth.authentication_service import AuthenticatedERPIdentity
from app.repositories.payment_repository import CurrentAcademicSessionRow, PaymentAllocationMetaRow
from app.repositories.receipt_repository import ReceiptRecordRow, ReceiptRepository
from app.services.entitlement_service import EntitlementService
from app.services.receipt_service import ReceiptService, _build_status_presentation

SCH_A = "11111111-1111-4111-8111-111111111111"
SCH_B = "22222222-2222-4222-8222-222222222222"
ADMIN_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
CASHIER_1 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1"
CASHIER_2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb2"
AY_PREV = "10000000-0000-4000-8000-000000000001"
AY_CURR = "10000000-0000-4000-8000-000000000002"
STU_1 = "20000000-0000-4000-8000-000000000001"
INV_1 = "40000000-0000-4000-8000-000000000001"
INV_2 = "40000000-0000-4000-8000-000000000002"


class _DummyCursor:
    def __init__(self, db: "_ReadOnlyDB") -> None:
        self._db = db

    def execute(self, sql: str, params: Any = None) -> None:
        norm = " ".join(sql.split())
        assert not any(k in norm.upper() for k in ("INSERT ", "UPDATE ", "DELETE "))
        self._db.queries.append((norm, tuple(params or ())))

    def fetchone(self):
        return None

    def fetchall(self):
        return []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _DummyConn:
    def __init__(self, db: "_ReadOnlyDB") -> None:
        self._db = db

    def cursor(self):
        return _DummyCursor(self._db)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _ReadOnlyDB:
    def __init__(self) -> None:
        self.queries: list[tuple[str, tuple[Any, ...]]] = []

    def connection(self):
        return _DummyConn(self)

    def transaction(self):
        raise AssertionError("Receipt APIs must remain strictly read-only.")

    def close_all(self) -> None:
        return None


class _FakeRevokedRepo:
    def is_revoked(self, cur, jti: str) -> bool:
        return False


class _FakeEntitlement(EntitlementService):
    def get_effective_access(self, school_id: str, *, now=None) -> dict[str, Any]:
        return {
            "school": {"status": "ACTIVE"},
            "subscriptions": {"ERP": {"is_valid": True, "effective_status": "ACTIVE", "grace_policy": None}},
            "modules": {"PAYMENTS": {"module_key": "PAYMENTS", "subscription_scope": "ERP", "configured_enabled": True}},
            "features": {"PDF_RECEIPT": {"feature_key": "PDF_RECEIPT", "module_key": "PAYMENTS", "configured_enabled": True, "effective_enabled": True}},
        }


class _InMemReceiptRepo(ReceiptRepository):
    def __init__(self, rows: dict[str, ReceiptRecordRow], refunds: dict[str, list[dict[str, Any]]]) -> None:
        self._rows = rows
        self._refunds = refunds

    def count_receipts(self, cur, **filters) -> int:
        super().count_receipts(cur, **filters)
        return sum(1 for r in self._rows.values() if r.school_id == filters["school_id"] and (filters.get("cashier_actor_id") is None or (r.collected_by == filters["cashier_actor_id"] and r.collected_by_role == "CASHIER")))

    def list_receipts(self, cur, *, limit: int = 50, offset: int = 0, **filters):
        super().list_receipts(cur, limit=limit, offset=offset, **filters)
        out = [r for r in self._rows.values() if r.school_id == filters["school_id"] and (filters.get("cashier_actor_id") is None or (r.collected_by == filters["cashier_actor_id"] and r.collected_by_role == "CASHIER"))]
        return out[offset : offset + limit]

    def get_receipt_detail(self, cur, *, school_id: str, receipt_id: str, cashier_actor_id: str | None = None):
        super().get_receipt_detail(cur, school_id=school_id, receipt_id=receipt_id, cashier_actor_id=cashier_actor_id)
        r = self._rows.get(receipt_id)
        if not r or r.school_id != school_id:
            return None
        if cashier_actor_id is not None and not (r.collected_by == cashier_actor_id and r.collected_by_role == "CASHIER"):
            return None
        return r

    def list_refund_summaries_for_payment(self, cur, *, school_id: str, payment_id: str):
        super().list_refund_summaries_for_payment(cur, school_id=school_id, payment_id=payment_id)
        return list(self._refunds.get(payment_id, []))

    def list_invoice_items_by_invoice_ids(self, cur, *, school_id: str, invoice_ids: list[str]):
        return {}

    def get_advance_available_by_students(self, cur, school_id: str, student_ids: list[str]):
        return {STU_1: Decimal("0.00")}


class _StubPaymentRepo:
    def get_allocation_metadata_for_payments(self, cur, *, school_id: str, payment_ids: list[str]):
        return [PaymentAllocationMetaRow(pid, STU_1, AY_CURR, "2026-27", "2026-27", Decimal("1000.00")) for pid in payment_ids]

    def get_current_academic_session(self, cur, school_id: str):
        return CurrentAcademicSessionRow(AY_CURR, "2026-27", "2026-27", date(2026, 4, 1))

    def get_outstanding_summaries_for_students(self, cur, school_id: str, student_ids: list[str], *, current_year_id=None):
        return {STU_1: (1, Decimal("400.00"), Decimal("400.00"), Decimal("0.00"))}


def _brand_snap() -> dict[str, Any]:
    return {
        "school_id": SCH_A,
        "school_code": "SCHA",
        "school_name": "Alpha Legacy Academy",
        "website": "https://alpha.edu.in",
        "branding": {"branding_version": 2, "logo_file_id": None, "show_website": True, "receipt_declaration": "Original Declaration"},
    }


def _make_row(
    rcp_id: str,
    rcp_no: str,
    pay_id: str,
    pay_no: str,
    *,
    mode: str = "CASH",
    pay_status: str = "COMPLETED",
    rcp_status: str = "ACTIVE",
    total: str = "1000.00",
    refunded: str = "0.00",
    collected_by: str = CASHIER_1,
    reversed_at: datetime | None = None,
    reversal_reason: str | None = None,
    void_reason: str | None = None,
    voided_at: datetime | None = None,
    deposit_date: date | None = None,
    cleared_date: date | None = None,
    cleared_at: datetime | None = None,
    bounced_date: date | None = None,
    bounced_at: datetime | None = None,
    bounce_reason: str | None = None,
) -> ReceiptRecordRow:
    ts = datetime(2026, 12, 7, 9, 0, tzinfo=timezone.utc)
    return ReceiptRecordRow(
        id=rcp_id,
        school_id=SCH_A,
        receipt_no=rcp_no,
        payment_id=pay_id,
        payer_name="Sunita Verma",
        total_amount=Decimal(total),
        status=rcp_status,
        void_reason=void_reason,
        voided_by=ADMIN_A if rcp_status == "VOID" else None,
        voided_at=voided_at,
        issued_by=collected_by,
        issued_at=ts,
        pdf_file_id=None,
        payment_no=pay_no,
        payment_mode=mode,
        payment_status=pay_status,
        payment_allocated_amount=Decimal(total),
        payment_advance_amount=Decimal("0.00"),
        payment_refunded_amount=Decimal(refunded),
        is_family_payment=False,
        payer_guardian_id=None,
        guardian_name=None,
        primary_student_id=STU_1,
        student_code="SCHA-STU-001",
        student_admission_no="ADM-001",
        student_name="Aarav Verma",
        advance_student_id=None,
        advance_student_code=None,
        advance_student_admission_no=None,
        advance_student_name=None,
        academic_year_id=AY_CURR,
        academic_year_code="2026-27",
        academic_year_name="2026-27",
        instrument_ref="CHQ-884120" if mode == "CHEQUE" else None,
        instrument_date=date(2026, 12, 5) if mode == "CHEQUE" else None,
        bank_name="HDFC Bank" if mode == "CHEQUE" else None,
        remarks="Step 9F receipt integration",
        collected_by=collected_by,
        collected_by_role="CASHIER" if collected_by == CASHIER_1 else "TEACHER_ADMIN",
        collector_name="Cashier One",
        collector_code="CSH-001",
        paid_at=ts,
        reversed_at=reversed_at,
        reversal_reason=reversal_reason,
        reversed_by=ADMIN_A if pay_status == "REVERSED" else None,
        reversed_by_name="Admin Alpha" if pay_status == "REVERSED" else None,
        reversed_by_code="ADM-001" if pay_status == "REVERSED" else None,
        voided_by_name="Admin Alpha" if rcp_status == "VOID" else None,
        voided_by_code="ADM-001" if rcp_status == "VOID" else None,
        payment_total_amount=Decimal(total),
        deposit_date=deposit_date,
        cleared_date=cleared_date,
        cleared_at=cleared_at,
        cleared_by=ADMIN_A if cleared_at else None,
        bounced_date=bounced_date,
        bounced_at=bounced_at,
        bounced_by=ADMIN_A if bounced_at else None,
        bounce_reason=bounce_reason,
        allocation_snapshot=[
            {
                "invoice_id": INV_1,
                "invoice_no": "SCHA-INV-0001",
                "student_id": STU_1,
                "student_code": "SCHA-STU-001",
                "student_name": "Aarav Verma",
                "academic_year_id": AY_CURR,
                "academic_year_code": "2026-27",
                "allocated_amount": total,
            }
        ],
        payment_snapshot={
            "payment_no": pay_no,
            "payment_mode": mode,
            "received_amount": total,
            "reference_summary": {
                "payer_name": "Sunita Verma",
                "instrument_ref": "CHQ-884120" if mode == "CHEQUE" else None,
                "instrument_date": "2026-12-05" if mode == "CHEQUE" else None,
                "bank_name": "HDFC Bank" if mode == "CHEQUE" else None,
                "deposit_date": deposit_date.isoformat() if deposit_date else None,
                "cleared_date": cleared_date.isoformat() if cleared_date else None,
            },
        },
        branding_snapshot=_brand_snap(),
    )


def _setup_app():
    app = create_app(
        config_name="testing",
        config_overrides={
            "ERP_DATABASE_URL": "postgresql://postgres:unused@127.0.0.1:59999/unused",
            "ERP_DB_CONNECT_TIMEOUT": 1,
        },
        load_dotenv_file=False,
    )
    fake_db = _ReadOnlyDB()
    ts = datetime(2026, 12, 7, 11, 0, tzinfo=timezone.utc)
    rows = {
        "93000000-0000-4000-8000-000000000001": _make_row(
            "93000000-0000-4000-8000-000000000001", "SCHA-RCP-001",
            "53000000-0000-4000-8000-000000000001", "SCHA-PAY-001",
            pay_status="PARTIALLY_REFUNDED", refunded="400.00",
        ),
        "93000000-0000-4000-8000-000000000002": _make_row(
            "93000000-0000-4000-8000-000000000002", "SCHA-RCP-002",
            "53000000-0000-4000-8000-000000000002", "SCHA-PAY-002",
            pay_status="REFUNDED", refunded="1000.00",
        ),
        "93000000-0000-4000-8000-000000000003": _make_row(
            "93000000-0000-4000-8000-000000000003", "SCHA-RCP-003",
            "53000000-0000-4000-8000-000000000003", "SCHA-PAY-003",
            pay_status="REVERSED", rcp_status="VOID",
            reversed_at=ts, reversal_reason="Wrong invoice selected",
            void_reason="Payment reversed: Wrong invoice selected", voided_at=ts,
        ),
        "93000000-0000-4000-8000-000000000004": _make_row(
            "93000000-0000-4000-8000-000000000004", "SCHA-RCP-004",
            "53000000-0000-4000-8000-000000000004", "SCHA-PAY-004",
            mode="CHEQUE", pay_status="COMPLETED", rcp_status="ACTIVE",
            deposit_date=date(2026, 12, 6), cleared_date=date(2026, 12, 7), cleared_at=ts,
        ),
        "93000000-0000-4000-8000-000000000005": _make_row(
            "93000000-0000-4000-8000-000000000005", "SCHA-RCP-005",
            "53000000-0000-4000-8000-000000000005", "SCHA-PAY-005",
            mode="CHEQUE", pay_status="BOUNCED", rcp_status="VOID",
            deposit_date=date(2026, 12, 6), cleared_date=date(2026, 12, 7), cleared_at=ts,
            bounced_date=date(2026, 12, 8), bounced_at=ts,
            bounce_reason="Insufficient funds", void_reason="Cheque bounced: Insufficient funds", voided_at=ts,
        ),
    }
    refunds = {
        "53000000-0000-4000-8000-000000000001": [
            {
                "refund_id": "73000000-0000-4000-8000-000000000001",
                "refund_no": "SCHA-REF-001",
                "student_id": STU_1,
                "student_code": "SCHA-STU-001",
                "student_name": "Aarav Verma",
                "invoice_id": INV_1,
                "invoice_no": "SCHA-INV-0001",
                "amount": "400.00",
                "refund_mode": "BANK_TRANSFER",
                "reference_no": "UTR-REF-1",
                "reason": "Fee concession post-payment",
                "status": "PROCESSED",
                "processed_at": ts.isoformat(),
                "created_at": ts.isoformat(),
            }
        ],
        "53000000-0000-4000-8000-000000000002": [
            {
                "refund_id": "73000000-0000-4000-8000-000000000002",
                "refund_no": "SCHA-REF-002",
                "student_id": STU_1,
                "student_code": "SCHA-STU-001",
                "student_name": "Aarav Verma",
                "invoice_id": INV_1,
                "invoice_no": "SCHA-INV-0001",
                "amount": "400.00",
                "refund_mode": "CASH",
                "reference_no": None,
                "reason": "Partial adjustment",
                "status": "PROCESSED",
                "processed_at": ts.isoformat(),
                "created_at": ts.isoformat(),
            },
            {
                "refund_id": "73000000-0000-4000-8000-000000000003",
                "refund_no": "SCHA-REF-003",
                "student_id": STU_1,
                "student_code": "SCHA-STU-001",
                "student_name": "Aarav Verma",
                "invoice_id": INV_1,
                "invoice_no": "SCHA-INV-0001",
                "amount": "600.00",
                "refund_mode": "BANK_TRANSFER",
                "reference_no": "UTR-REF-2",
                "reason": "Student TC issued",
                "status": "PROCESSED",
                "processed_at": ts.isoformat(),
                "created_at": ts.isoformat(),
            },
        ],
    }
    app.extensions["db"] = fake_db
    app.extensions["revoked_token_repo"] = _FakeRevokedRepo()
    app.extensions["entitlement_service"] = _FakeEntitlement(fake_db)
    app.extensions["receipt_service"] = ReceiptService(
        fake_db, receipt_repo=_InMemReceiptRepo(rows, refunds), payment_repo=_StubPaymentRepo()
    )
    ADMIN_B = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaab"
    identities = {
        ADMIN_A: AuthenticatedERPIdentity(ADMIN_A, SCH_A, "SCHA", "LEGACY_STAFF", "TEACHER_ADMIN", "ADM-001", "Admin Alpha"),
        CASHIER_1: AuthenticatedERPIdentity(CASHIER_1, SCH_A, "SCHA", "ERP_CASHIER", "CASHIER", "CSH-001", "Cashier One", 1),
        CASHIER_2: AuthenticatedERPIdentity(CASHIER_2, SCH_A, "SCHA", "ERP_CASHIER", "CASHIER", "CSH-002", "Cashier Two", 1),
        ADMIN_B: AuthenticatedERPIdentity(ADMIN_B, SCH_B, "SCHB", "LEGACY_STAFF", "TEACHER_ADMIN", "ADMB-001", "Admin Beta"),
    }
    app.extensions["auth_service"].verify_active_erp_identity = lambda claims: identities[claims.sub]
    tok = app.extensions["token_service"]
    t_admin = tok.issue_access_token(user_id=ADMIN_A, school_id=SCH_A, identity_type="LEGACY_STAFF", role="TEACHER_ADMIN")[0]
    t_cash1 = tok.issue_access_token(user_id=CASHIER_1, school_id=SCH_A, identity_type="ERP_CASHIER", role="CASHIER", token_version=1)[0]
    t_cash2 = tok.issue_access_token(user_id=CASHIER_2, school_id=SCH_A, identity_type="ERP_CASHIER", role="CASHIER", token_version=1)[0]
    t_other = tok.issue_access_token(user_id=ADMIN_B, school_id=SCH_B, identity_type="LEGACY_STAFF", role="TEACHER_ADMIN")[0]
    return app.test_client(), fake_db, {"admin": t_admin, "cash1": t_cash1, "cash2": t_cash2, "other": t_other}


def test_step9f6_receipt_detail_and_document_data_refunds_and_reversals():
    client, fake_db, toks = _setup_app()
    h_adm = {"Authorization": f"Bearer {toks['admin']}"}

    # 1. Partial refund keeps receipt ACTIVE with linked refund summaries + reduced net_settled_amount
    det_p = client.get("/api/erp/payments/receipts/93000000-0000-4000-8000-000000000001", headers=h_adm)
    assert det_p.status_code == 200
    dp = det_p.get_json()["data"]
    assert dp["status"] == "ACTIVE"
    assert dp["is_active_payment_confirmation"] is True
    assert dp["status_presentation"]["is_partially_refunded"] is True
    assert dp["status_presentation"]["watermark_label"] == "PARTIALLY REFUNDED"
    assert dp["original_receipt_data"]["total_amount"] == "1000.00"
    assert dp["current_payment_status"]["original_payment_amount"] == "1000.00"
    assert dp["current_payment_status"]["total_processed_refund_amount"] == "400.00"
    assert dp["current_payment_status"]["net_settled_amount"] == "600.00"
    assert len(dp["current_payment_status"]["refunds"]) == 1
    assert dp["current_payment_status"]["refunds"][0]["refund_no"] == "SCHA-REF-001"

    doc_p = client.get("/api/erp/payments/receipts/93000000-0000-4000-8000-000000000001/document-data?reprint=true", headers=h_adm)
    assert doc_p.status_code == 200
    jp = doc_p.get_json()["data"]
    assert jp["document_metadata"]["copy_label"] == "REPRINT (PARTIALLY REFUNDED)"
    assert jp["receipt"]["receipt_no"] == "SCHA-RCP-001"
    assert jp["receipt"]["total_received_amount"] == "1000.00"
    assert jp["school"]["school_name"] == "Alpha Legacy Academy"
    assert jp["school"]["website"] == "https://alpha.edu.in"
    assert jp["current_status"]["reversal_refund_details"]["refund_status"] == "PARTIALLY_REFUNDED"
    assert jp["current_status"]["reversal_refund_details"]["net_settled_amount"] == "600.00"
    assert len(jp["current_status"]["reversal_refund_details"]["refunds"]) == 1

    # 2. Full refund keeps receipt ACTIVE for original collection but marks is_active_payment_confirmation=False
    doc_f = client.get("/api/erp/payments/receipts/93000000-0000-4000-8000-000000000002/document-data", headers=h_adm)
    assert doc_f.status_code == 200
    jf = doc_f.get_json()["data"]
    assert jf["receipt"]["status"] == "ACTIVE"
    assert jf["receipt"]["is_active_payment_confirmation"] is False
    assert jf["receipt"]["status_presentation"]["watermark_label"] == "FULLY REFUNDED"
    assert jf["document_metadata"]["copy_label"] == "FULLY REFUNDED (NET SETTLED 0.00)"
    assert jf["current_status"]["total_processed_refund_amount"] == "1000.00"
    assert jf["current_status"]["net_settled_amount"] == "0.00"
    assert [r["refund_no"] for r in jf["current_status"]["refunds"]] == ["SCHA-REF-002", "SCHA-REF-003"]

    # 3. Payment reversal marks VOID receipt and reversal details
    doc_r = client.get("/api/erp/payments/receipts/93000000-0000-4000-8000-000000000003/document-data", headers=h_adm)
    assert doc_r.status_code == 200
    jr = doc_r.get_json()["data"]
    assert jr["receipt"]["status"] == "VOID"
    assert jr["receipt"]["is_active_payment_confirmation"] is False
    assert jr["receipt"]["status_presentation"]["watermark_label"] == "VOID RECEIPT"
    assert jr["current_status"]["reversal_refund_details"]["is_reversed"] is True
    assert jr["current_status"]["reversal_refund_details"]["reversal_reason"] == "Wrong invoice selected"
    assert jr["current_status"]["net_settled_amount"] == "0.00"

    assert len(fake_db.queries) >= 6


def test_step9f6_cheque_cleared_bounced_and_pending_presentation():
    client, _fake_db, toks = _setup_app()
    h_adm = {"Authorization": f"Bearer {toks['admin']}"}

    # Cleared cheque receipt exposes full cheque metadata + cleared_date
    doc_c = client.get("/api/erp/payments/receipts/93000000-0000-4000-8000-000000000004/document-data", headers=h_adm)
    assert doc_c.status_code == 200
    jc = doc_c.get_json()["data"]
    assert jc["receipt"]["is_active_payment_confirmation"] is True
    assert jc["receipt"]["cheque_details"]["cheque_number"] == "CHQ-884120"
    assert jc["receipt"]["cheque_details"]["bank_name"] == "HDFC Bank"
    assert jc["receipt"]["cheque_details"]["cleared_date"] == "2026-12-07"
    assert jc["receipt"]["reference_summary"]["cleared_date"] == "2026-12-07"
    assert jc["current_status"]["cheque_details"]["is_bounced"] is False

    # Post-clearance bounced cheque: VOID RECEIPT — CHEQUE BOUNCED + bounce reason + preserved snapshot
    det_b = client.get("/api/erp/payments/receipts/93000000-0000-4000-8000-000000000005", headers=h_adm)
    assert det_b.status_code == 200
    db_json = det_b.get_json()["data"]
    assert db_json["status"] == "VOID"
    assert db_json["is_active_payment_confirmation"] is False
    assert db_json["status_presentation"]["is_bounced"] is True
    assert db_json["status_presentation"]["watermark_label"] == "VOID RECEIPT — CHEQUE BOUNCED"
    assert db_json["cheque_details"]["bounce_reason"] == "Insufficient funds"
    assert db_json["cheque_details"]["cleared_date"] == "2026-12-07"
    assert db_json["cheque_details"]["bounced_date"] == "2026-12-08"

    doc_b = client.get("/api/erp/payments/receipts/93000000-0000-4000-8000-000000000005/document-data", headers=h_adm)
    assert doc_b.status_code == 200
    jb = doc_b.get_json()["data"]
    assert jb["document_metadata"]["is_active_payment_confirmation"] is False
    assert jb["document_metadata"]["copy_label"] == "VOID RECEIPT — CHEQUE BOUNCED (AUDIT COPY ONLY)"
    assert jb["receipt"]["receipt_no"] == "SCHA-RCP-005"
    assert jb["receipt"]["total_received_amount"] == "1000.00"
    assert jb["school"]["school_name"] == "Alpha Legacy Academy"
    assert jb["current_status"]["net_settled_amount"] == "0.00"
    assert jb["current_status"]["reversal_refund_details"]["is_bounced"] is True
    assert jb["current_status"]["reversal_refund_details"]["bounce_info"]["bounce_reason"] == "Insufficient funds"

    # Defensive guard: PENDING cheque status can never be active confirmation
    pending_row = _make_row(
        "93000000-0000-4000-8000-000000000006", "SCHA-RCP-PENDING",
        "53000000-0000-4000-8000-000000000006", "SCHA-PAY-PENDING",
        mode="CHEQUE", pay_status="PENDING", rcp_status="ACTIVE",
    )
    pres_pending = _build_status_presentation(pending_row)
    assert pres_pending["is_active_payment_confirmation"] is False
    assert pres_pending["watermark_label"] == "PENDING CHEQUE"


def test_step9f7_school_cashier_isolation_and_sql_scope():
    client, fake_db, toks = _setup_app()
    # Owner cashier accesses own receipt; another cashier and other school receive 404
    own_det = client.get(
        "/api/erp/payments/receipts/93000000-0000-4000-8000-000000000005/document-data",
        headers={"Authorization": f"Bearer {toks['cash1']}"},
    )
    assert own_det.status_code == 200
    other_cashier = client.get(
        "/api/erp/payments/receipts/93000000-0000-4000-8000-000000000005/document-data",
        headers={"Authorization": f"Bearer {toks['cash2']}"},
    )
    assert other_cashier.status_code == 404
    cross_school = client.get(
        "/api/erp/payments/receipts/93000000-0000-4000-8000-000000000005",
        headers={"Authorization": f"Bearer {toks['other']}"},
    )
    assert cross_school.status_code == 404

    refund_queries = [q for q, _p in fake_db.queries if "FROM refunds rf" in q]
    assert refund_queries
    assert all("rf.school_id = %s AND rf.payment_id = %s" in q for q in refund_queries)
