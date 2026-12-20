"""Step 14.4G.13 backend regression tests: Fee Setup revisions/overlaps + Admission/Promotion/Annual billing."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from app import create_app
from app.auth.authentication_service import AuthenticatedERPIdentity
from app.repositories.academic_session_repository import AcademicSessionRow
from app.repositories.class_repository import ClassRow
from app.repositories.fee_config_repository import (
    BillingPeriodRow,
    BillingPolicyRow,
    FeeHeadRow,
    FeeStructureLineRow,
    FeeStructureSetRow,
)
from app.repositories.invoice_repository import FeeInvoiceItemRow, FeeInvoiceRow, InvoiceGenerationBatchRow
from app.repositories.student_fee_repository import ConcessionRow
from app.services.fee_configuration_service import FeeConfigurationService
from app.services.invoice_service import InvoiceService

SCH_A = "11111111-1111-4111-8111-111111111111"
ADMIN_A = "33333333-3333-4333-8333-333333333331"
AY_26 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1"
AY_27 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2"
CLS_1 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1"
CLS_2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb2"
STU_1 = "cccccccc-cccc-4ccc-8ccc-ccccccccccc1"


class _FakeCur:
    def __init__(self, inv_repo=None, struct_repo=None) -> None:
        self._inv_repo = inv_repo
        self._struct_repo = struct_repo
        self._last_rows: list[Any] = []

    def execute(self, sql: str, params=None):
        s = sql or ""
        if "FROM fee_invoice_items fii" in s and self._inv_repo is not None:
            sids = set(params[1]) if params and len(params) > 1 else set()
            rows = []
            for it in self._inv_repo.items.values():
                inv_stu = self._inv_repo.invoices[it.invoice_id].student_id if it.invoice_id in self._inv_repo.invoices else None
                if it.is_active_charge and inv_stu in sids:
                    cat = "ADMISSION" if "ADMISSION" in (it.fee_head_code or "") else "TUITION"
                    rows.append((inv_stu, it.fee_head_id, it.billing_obligation_key, it.is_one_time_charge, cat))
            self._last_rows = rows
        elif "FROM student_enrollments" in s and self._inv_repo is not None:
            self._last_rows = self._inv_repo.student_rows_for_query(params)
        elif "UPDATE fee_structure_sets" in s and "SET name" in s and self._struct_repo is not None and params:
            new_name, ef_from, ef_to, _inst, notes, _sch, set_id = params
            old = self._struct_repo.sets.get(set_id)
            if old is not None:
                self._struct_repo.sets[set_id] = FeeStructureSetRow(
                    **{**old.__dict__, "name": new_name, "effective_from": ef_from, "effective_to": ef_to, "notes": notes}
                )
            self._last_rows = []
        else:
            self._last_rows = []
        return None

    def fetchall(self):
        return self._last_rows

    def fetchone(self):
        return self._last_rows[0] if self._last_rows else None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None


class _FakeTxDB:
    def __init__(self, inv_repo=None, struct_repo=None) -> None:
        self._inv_repo = inv_repo
        self._struct_repo = struct_repo

    @contextmanager
    def transaction(self):
        class _Conn:
            def __init__(self, inv_repo, struct_repo):
                self._inv_repo = inv_repo
                self._struct_repo = struct_repo

            def cursor(self):
                return _FakeCur(self._inv_repo, self._struct_repo)

        yield _Conn(self._inv_repo, self._struct_repo)

    @contextmanager
    def connection(self):
        with self.transaction() as conn:
            yield conn


class _MemSessionRepo:
    def __init__(self) -> None:
        now = datetime(2026, 4, 1, tzinfo=timezone.utc)
        self.rows = {
            (SCH_A, AY_26): AcademicSessionRow(AY_26, SCH_A, "2026-27", "2026-27", date(2026, 4, 1), date(2027, 3, 31), True, "ACTIVE", now, now),
            (SCH_A, AY_27): AcademicSessionRow(AY_27, SCH_A, "2027-28", "2027-28", date(2027, 4, 1), date(2028, 3, 31), False, "UPCOMING", now, now),
        }

    def get_by_id(self, cur, school_id: str, ay_id: str):
        return self.rows.get((school_id, ay_id))


class _MemClassRepo:
    def __init__(self) -> None:
        now = datetime(2026, 4, 1, tzinfo=timezone.utc)
        self.rows = {
            (SCH_A, CLS_1): ClassRow(id=CLS_1, school_id=SCH_A, class_code="CLASS1", name="Class 1", numeric_order=1, is_active=True, created_at=now, updated_at=now),
            (SCH_A, CLS_2): ClassRow(id=CLS_2, school_id=SCH_A, class_code="CLASS2", name="Class 2", numeric_order=2, is_active=True, created_at=now, updated_at=now),
        }

    def get_by_id(self, cur, school_id: str, cls_id: str):
        return self.rows.get((school_id, cls_id))


class _MemHeadRepo:
    def __init__(self) -> None:
        self._seq = 1
        now = datetime(2026, 4, 1, tzinfo=timezone.utc)
        self.rows: dict[str, FeeHeadRow] = {
            "dddddddd-dddd-4ddd-8ddd-dddddddd0001": FeeHeadRow("dddddddd-dddd-4ddd-8ddd-dddddddd0001", SCH_A, "ADMISSION", "Admission Fee", "ADMISSION", "ONE_TIME", False, True, None, now, now),
            "dddddddd-dddd-4ddd-8ddd-dddddddd0002": FeeHeadRow("dddddddd-dddd-4ddd-8ddd-dddddddd0002", SCH_A, "TUITION", "Monthly Tuition Fee", "TUITION", "MONTHLY", False, True, None, now, now),
            "dddddddd-dddd-4ddd-8ddd-dddddddd0003": FeeHeadRow("dddddddd-dddd-4ddd-8ddd-dddddddd0003", SCH_A, "ANNUAL", "Annual Fee", "ANNUAL", "ANNUAL", False, True, None, now, now),
            "dddddddd-dddd-4ddd-8ddd-dddddddd0004": FeeHeadRow("dddddddd-dddd-4ddd-8ddd-dddddddd0004", SCH_A, "TRANSPORT", "Transport Fee", "TRANSPORT", "MONTHLY", True, True, None, now, now),
        }

    def get_by_id(self, cur, school_id: str, hid: str):
        r = self.rows.get(hid)
        return r if r and r.school_id == school_id else None

    def list_by_school(self, cur, school_id: str, **kwargs):
        return [r for r in self.rows.values() if r.school_id == school_id]

    def create(self, cur, **kwargs):
        self._seq += 1
        hid = f"dddddddd-dddd-4ddd-8ddd-dddddddd01{self._seq:02d}"
        now = datetime(2026, 4, 1, tzinfo=timezone.utc)
        row = FeeHeadRow(
            hid, kwargs["school_id"], kwargs["head_code"], kwargs["name"],
            kwargs["category"], kwargs["frequency"], kwargs["is_optional"], True, kwargs.get("description"), now, now,
        )
        self.rows[hid] = row
        return row


class _MemStructureRepo:
    def __init__(self, head_repo: _MemHeadRepo, sess_repo: _MemSessionRepo, cls_repo: _MemClassRepo) -> None:
        self._seq = 1
        self._lseq = 1
        self._head_repo = head_repo
        self._sess_repo = sess_repo
        self._cls_repo = cls_repo
        self.sets: dict[str, FeeStructureSetRow] = {}
        self.lines: dict[str, list[FeeStructureLineRow]] = {}

    def next_version_no(self, cur, school_id: str, ay_id: str, cls_id: str) -> int:
        vers = [s.version_no for s in self.sets.values() if s.school_id == school_id and s.academic_year_id == ay_id and s.class_id == cls_id]
        return max(vers, default=0) + 1

    def create_set(self, cur, **kwargs) -> FeeStructureSetRow:
        self._seq += 1
        sid = f"eeeeeeee-eeee-4eee-8eee-eeeeeeee{self._seq:04d}"
        now = datetime(2026, 4, 1, 9, 0, tzinfo=timezone.utc)
        ay = self._sess_repo.rows[(kwargs["school_id"], kwargs["academic_year_id"])]
        cl = self._cls_repo.rows[(kwargs["school_id"], kwargs["class_id"])]
        row = FeeStructureSetRow(
            id=sid, school_id=kwargs["school_id"], structure_code=kwargs["structure_code"], name=kwargs["name"],
            academic_year_id=kwargs["academic_year_id"], academic_year_code=ay.year_code,
            class_id=kwargs["class_id"], class_code=cl.class_code, class_name=cl.name,
            version_no=kwargs["version_no"], previous_revision_id=kwargs.get("previous_revision_id"),
            status=kwargs["status"], effective_from=kwargs.get("effective_from"), effective_to=kwargs.get("effective_to"),
            installment_config=kwargs.get("installment_config") or [], notes=kwargs.get("notes"),
            activated_at=None, activated_by=None, finalized_at=None, finalized_by=None,
            created_by=kwargs["created_by"], created_at=now, updated_at=now,
        )
        self.sets[sid] = row
        self.lines[sid] = []
        return row

    def insert_line(self, cur, **kwargs) -> FeeStructureLineRow:
        self._lseq += 1
        lid = f"ffffffff-ffff-4fff-8fff-ffffffff{self._lseq:04d}"
        h = self._head_repo.rows[kwargs["fee_head_id"]]
        now = datetime(2026, 4, 1, 9, 0, tzinfo=timezone.utc)
        ln = FeeStructureLineRow(
            id=lid, school_id=kwargs["school_id"], structure_set_id=kwargs["structure_set_id"],
            academic_year_id=kwargs["academic_year_id"], class_id=kwargs["class_id"],
            fee_head_id=h.id, head_code=h.head_code, head_name=h.name, head_category=h.category,
            head_frequency=h.frequency, amount=kwargs["amount"], due_day=kwargs.get("due_day"),
            late_fee_per_day=kwargs["late_fee_per_day"], is_optional=kwargs["is_optional"],
            installment_count=kwargs.get("installment_count"), installment_config=kwargs.get("installment_config") or [],
            effective_from=kwargs.get("effective_from"), effective_to=kwargs.get("effective_to"),
            is_active=kwargs["is_active"], created_at=now, updated_at=now,
        )
        self.lines[kwargs["structure_set_id"]].append(ln)
        return ln

    def get_set_by_id(self, cur, school_id: str, set_id: str, *, for_update: bool = False):
        r = self.sets.get(set_id)
        return r if r and r.school_id == school_id else None

    def get_live_set_for_class_year(self, cur, school_id: str, ay_id: str, cls_id: str, *, as_of_date: date | None = None):
        matches = []
        for s in self.sets.values():
            if s.school_id != school_id or s.academic_year_id != ay_id or s.class_id != cls_id or s.status not in ("ACTIVE", "FINALIZED"):
                continue
            if as_of_date is not None:
                if s.effective_from and as_of_date < s.effective_from:
                    continue
                if s.effective_to and as_of_date > s.effective_to:
                    continue
            matches.append(s)
        return sorted(matches, key=lambda x: x.version_no, reverse=True)[0] if matches else None

    def list_sets(self, cur, school_id: str, *, academic_year_id=None, class_id=None, status=None, limit=50, offset=0):
        out = [s for s in self.sets.values() if s.school_id == school_id]
        if academic_year_id:
            out = [s for s in out if s.academic_year_id == academic_year_id]
        if class_id:
            out = [s for s in out if s.class_id == class_id]
        if status:
            out = [s for s in out if s.status == status]
        return out[offset : offset + limit]

    def find_overlapping_live_sets(self, cur, school_id: str, ay_id: str, cls_id: str, *, effective_from=None, effective_to=None, exclude_set_id=None):
        new_s = effective_from or date(1900, 1, 1)
        new_e = effective_to or date(2999, 12, 31)
        hits = []
        for s in self.sets.values():
            if s.school_id != school_id or s.academic_year_id != ay_id or s.class_id != cls_id or s.status not in ("ACTIVE", "FINALIZED"):
                continue
            if exclude_set_id and s.id == exclude_set_id:
                continue
            ex_s = s.effective_from or date(1900, 1, 1)
            ex_e = s.effective_to or date(2999, 12, 31)
            if ex_s <= new_e and ex_e >= new_s:
                hits.append(s)
        return hits

    def set_status(self, cur, *, school_id: str, set_id: str, status: str, actor_id=None):
        s = self.sets[set_id]
        now = datetime(2026, 4, 2, tzinfo=timezone.utc)
        upd = FeeStructureSetRow(
            s.id, s.school_id, s.structure_code, s.name, s.academic_year_id, s.academic_year_code,
            s.class_id, s.class_code, s.class_name, s.version_no, s.previous_revision_id,
            status, s.effective_from, s.effective_to, s.installment_config, s.notes,
            now if status == "ACTIVE" else s.activated_at, actor_id if status == "ACTIVE" else s.activated_by,
            now if status == "FINALIZED" else s.finalized_at, actor_id if status == "FINALIZED" else s.finalized_by,
            s.created_by, s.created_at, now,
        )
        self.sets[set_id] = upd
        return upd

    def list_lines_for_set(self, cur, school_id: str, set_id: str):
        return list(self.lines.get(set_id, []))

    def delete_lines_for_draft(self, cur, school_id: str, set_id: str):
        self.lines[set_id] = []


class _MemPolicyRepo:
    def get_by_school(self, cur, school_id: str):
        now = datetime(2026, 4, 1, tzinfo=timezone.utc)
        return BillingPolicyRow("pol-1", school_id, "FULL_PERIOD", False, "HIGHEST_SINGLE", "HALF_UP", False, Decimal("100.00"), 0, ADMIN_A, now, now)


class _MemPeriodRepo:
    def __init__(self) -> None:
        now = datetime(2026, 4, 1, tzinfo=timezone.utc)
        self.rows = {
            "bp-dec26": BillingPeriodRow("bp-dec26", SCH_A, AY_26, "2026-27", "2026-12", "December 2026", "MONTHLY", date(2026, 12, 1), date(2026, 12, 31), date(2026, 12, 10), True, ADMIN_A, now, now),
            "bp-jan27": BillingPeriodRow("bp-jan27", SCH_A, AY_26, "2026-27", "2027-01", "January 2027", "MONTHLY", date(2027, 1, 1), date(2027, 1, 31), date(2027, 1, 10), True, ADMIN_A, now, now),
            "bp-apr27": BillingPeriodRow("bp-apr27", SCH_A, AY_27, "2027-28", "2027-04", "April 2027", "MONTHLY", date(2027, 4, 1), date(2027, 4, 30), date(2027, 4, 10), True, ADMIN_A, now, now),
        }

    def get_by_id(self, cur, school_id: str, pid: str):
        return self.rows.get(pid)

    def get_by_code(self, cur, school_id: str, ay_id: str, code: str):
        for r in self.rows.values():
            if r.school_id == school_id and r.academic_year_id == ay_id and r.period_code == code:
                return r
        return None


class _MemAssignRepo:
    def list_active_for_billing(self, cur, **kwargs):
        return {}


class _MemConcessionRepo:
    def __init__(self) -> None:
        self.discounts: dict[str, list[ConcessionRow]] = {}

    def list_approved_for_billing(self, cur, **kwargs):
        return self.discounts


class _MemInvoiceRepo:
    def __init__(self) -> None:
        self.batches: dict[str, InvoiceGenerationBatchRow] = {}
        self.invoices: dict[str, FeeInvoiceRow] = {}
        self.items: dict[str, FeeInvoiceItemRow] = {}
        self._pseq = 0
        self._iseq = 0
        self._itseq = 0
        # Active enrollment tuple: (student_id, enr_id, class_id, code, name, enrolled_date, promoted_from_id)
        self.enrollments: dict[tuple[str, str], tuple[str, str, str, str, str, date, str | None]] = {
            (AY_26, STU_1): (STU_1, "enr-26", CLS_1, "ES5-1002-S-0001", "Aarav", date(2026, 12, 1), None),
            (AY_27, STU_1): (STU_1, "enr-27", CLS_2, "ES5-1002-S-0001", "Aarav", date(2027, 4, 1), "enr-26"),
        }

    def student_rows_for_query(self, params):
        # Single preview passes (norm_school, sid, ay_id); bulk passes (norm_school, ay_id, ...)
        ay_id = params[2] if params and len(params) == 3 else (params[1] if params and len(params) > 1 else AY_26)
        r = self.enrollments.get((ay_id, STU_1))
        return [r] if r else []

    def get_student_account_summary(self, cur, **kwargs):
        return {
            "current_demand": Decimal("0.00"),
            "total_collected": Decimal("0.00"),
            "current_outstanding": Decimal("0.00"),
            "previous_outstanding": Decimal("0.00"),
            "total_outstanding": Decimal("0.00"),
            "advance_credit": Decimal("0.00"),
            "net_account_balance": Decimal("0.00"),
        }

    def create_batch(self, cur, **kw):
        self._pseq += 1
        bid = f"99999999-9999-4999-8999-99999999{self._pseq:04d}"
        now = datetime(2026, 12, 10, tzinfo=timezone.utc)
        b = InvoiceGenerationBatchRow(
            id=bid, school_id=kw["school_id"], academic_year_id=kw["academic_year_id"],
            class_id=kw["class_id"], billing_period=kw["billing_period"],
            billing_period_id=kw["billing_period_id"], preview_hash=kw["preview_hash"],
            preview_payload=kw["preview_payload"], preview_expires_at=kw["preview_expires_at"],
            idempotency_key=None, status="PREVIEWED", generated_count=0, skipped_count=0,
            created_by=kw["created_by"], executed_at=None, created_at=now,
        )
        self.batches[bid] = b
        return b

    def get_batch_by_id(self, cur, school_id: str, batch_id: str, *, for_update: bool = False):
        b = self.batches.get(batch_id)
        return b if b and b.school_id == school_id else None

    def get_batch_by_idempotency(self, cur, school_id: str, idem: str):
        for b in self.batches.values():
            if b.school_id == school_id and b.idempotency_key == idem:
                return b
        return None

    def complete_batch(self, cur, **kw):
        b = self.batches[kw["batch_id"]]
        done = InvoiceGenerationBatchRow(
            **{**b.__dict__, "status": kw["status"], "idempotency_key": kw["idempotency_key"],
               "generated_count": kw["generated_count"], "skipped_count": kw["skipped_count"]}
        )
        self.batches[b.id] = done
        return done

    def create_invoice(self, cur, **kw):
        self._iseq += 1
        iid = f"88888888-8888-4888-8888-88888888{self._iseq:04d}"
        now = datetime(2026, 12, 10, tzinfo=timezone.utc)
        ay_code = "2026-27" if kw["academic_year_id"] == AY_26 else "2027-28"
        inv = FeeInvoiceRow(
            id=iid, school_id=kw["school_id"], invoice_no=kw["invoice_no"],
            student_id=kw["student_id"], student_code="ES5-1002-S-0001", student_name="Aarav",
            academic_year_id=kw["academic_year_id"], academic_year_code=ay_code,
            enrollment_id=kw["enrollment_id"], class_id=CLS_1, class_code="CLASS1", class_name="Class 1",
            section_name="A", billing_period=kw["billing_period"], billing_period_id=kw.get("billing_period_id"),
            structure_set_id=kw.get("structure_set_id"), generation_batch_id=kw.get("generation_batch_id"),
            idempotency_key=kw.get("idempotency_key"), pdf_file_id=None,
            issue_date=kw["issue_date"], due_date=kw["due_date"],
            subtotal_amount=kw["subtotal_amount"], discount_amount=kw["discount_amount"],
            fine_amount=kw["fine_amount"], total_amount=kw["total_amount"],
            paid_amount=Decimal("0.00"), adjusted_amount=Decimal("0.00"),
            status=kw["status"], notes=kw.get("notes"),
            calculation_policy_snapshot=kw["calculation_policy_snapshot"],
            previous_outstanding_snapshot=kw.get("previous_outstanding_snapshot"),
            created_by=kw["created_by"], created_at=now, updated_at=now,
            branding_snapshot=kw.get("branding_snapshot") or {},
        )
        self.invoices[iid] = inv
        return inv

    def insert_invoice_item(self, cur, **kw):
        self._itseq += 1
        itid = f"77777777-7777-4777-8777-77777777{self._itseq:04d}"
        it = FeeInvoiceItemRow(
            id=itid, school_id=kw["school_id"], invoice_id=kw["invoice_id"],
            fee_head_id=kw["fee_head_id"], fee_head_code=kw["fee_head_code"],
            fee_head_name=kw["fee_head_name"], fee_frequency=kw["fee_frequency"],
            description=kw["description"], quantity=kw["quantity"], unit_amount=kw["unit_amount"],
            discount_amount=kw["discount_amount"], net_amount=kw["net_amount"],
            billing_obligation_key=kw["billing_obligation_key"],
            is_one_time_charge=kw["is_one_time_charge"], is_active_charge=True,
            source_structure_id=kw.get("source_structure_id"),
            source_structure_set_id=kw.get("source_structure_set_id"),
            source_assignment_id=kw.get("source_assignment_id"),
            concession_snapshot=kw.get("concession_snapshot") or [],
            calculation_snapshot=kw.get("calculation_snapshot") or {},
        )
        self.items[itid] = it
        return it

    def append_ledger_entry(self, cur, **kw):
        return Decimal("0.00")


class _FakeIDGen:
    def __init__(self) -> None:
        self._n = 0

    def next_id(self, cur, school_id: str, entity_type: str, **kwargs):
        self._n += 1
        return SimpleNamespace(business_id=f"ES5-1002-INV-{self._n:06d}")


class _MemAuditRepo:
    def insert_erp_audit(self, cur, **kwargs):
        return None


class _MemBrandingSvc:
    def build_invoice_snapshot_in_cursor(self, cur, school_id: str):
        return {"school_name": "Demo Public School"}


class _AllowEntitlement:
    def assert_access(self, **kwargs):
        return None


def _build_test_app():
    app = create_app("testing")
    head_repo = _MemHeadRepo()
    sess_repo = _MemSessionRepo()
    cls_repo = _MemClassRepo()
    struct_repo = _MemStructureRepo(head_repo, sess_repo, cls_repo)
    inv_repo = _MemInvoiceRepo()
    db = _FakeTxDB(inv_repo, struct_repo)
    conc_repo = _MemConcessionRepo()
    cfg_svc = FeeConfigurationService(
        db=db, head_repo=head_repo, policy_repo=_MemPolicyRepo(), period_repo=_MemPeriodRepo(),
        structure_repo=struct_repo, session_repo=sess_repo, class_repo=cls_repo, audit_repo=_MemAuditRepo(),
    )
    inv_svc = InvoiceService(
        db=db, id_generator=_FakeIDGen(), repo=inv_repo, policy_repo=_MemPolicyRepo(),
        period_repo=_MemPeriodRepo(), structure_repo=struct_repo, assign_repo=_MemAssignRepo(),
        concession_repo=conc_repo, session_repo=sess_repo, class_repo=cls_repo,
        audit_repo=_MemAuditRepo(), branding_service=_MemBrandingSvc(),
    )
    ident = AuthenticatedERPIdentity(ADMIN_A, SCH_A, "ES5-1002", "LEGACY_STAFF", "TEACHER_ADMIN", "ADM-1", "School Admin", "STANDARD")
    tok, _ = app.extensions["token_service"].issue_access_token(
        user_id=ident.user_id, school_id=ident.school_id, identity_type=ident.identity_type,
        role=ident.role, token_version=ident.token_version, session_channel="STANDARD",
    )

    class _Auth:
        def verify_active_erp_identity(self, claims):
            return ident

    app.extensions["auth_service"] = _Auth()
    app.extensions["entitlement_service"] = _AllowEntitlement()
    app.extensions["fee_configuration_service"] = cfg_svc
    app.extensions["invoice_service"] = inv_svc
    return app, {"Authorization": f"Bearer {tok}"}, struct_repo, inv_repo, conc_repo


def test_fee_structure_setup_overlap_guard_include_items_and_safe_revision():
    app, hdr, struct_repo, _, _ = _build_test_app()
    c = app.test_client()

    items = [
        {"fee_head_id": "dddddddd-dddd-4ddd-8ddd-dddddddd0001", "amount": "1500.00"},
        {"fee_head_id": "dddddddd-dddd-4ddd-8ddd-dddddddd0002", "amount": "1200.00"},
        {"fee_head_id": "dddddddd-dddd-4ddd-8ddd-dddddddd0003", "amount": "800.00"},
        {"fee_head_id": "dddddddd-dddd-4ddd-8ddd-dddddddd0004", "amount": "600.00", "is_optional": True},
    ]

    # 1. Create Draft with effective window & finalize cleanly
    r_dr = c.post(
        "/api/erp/billing/fee-structures",
        headers=hdr,
        json={"structure_code": "FS_C1_26", "name": "Class 1 2026-27", "academic_year_id": AY_26, "class_id": CLS_1, "effective_from": "2026-04-01", "effective_to": "2026-12-31", "items": items},
    )
    assert r_dr.status_code == 201, r_dr.get_json()
    fs1_id = r_dr.get_json()["data"]["fee_structure"]["id"]

    # Draft edit works
    r_pat = c.patch(f"/api/erp/billing/fee-structures/{fs1_id}", headers=hdr, json={"name": "Class 1 2026-27 Term A"})
    assert r_pat.status_code == 200 and r_pat.get_json()["data"]["fee_structure"]["name"] == "Class 1 2026-27 Term A"

    # Finalize succeeds
    r_fin = c.post(f"/api/erp/billing/fee-structures/{fs1_id}/finalize", headers=hdr)
    assert r_fin.status_code == 200 and r_fin.get_json()["data"]["fee_structure"]["status"] == "FINALIZED"

    # include_items=true returns configured items directly in list API
    r_list = c.get(f"/api/erp/billing/fee-structures?academic_year_id={AY_26}&class_id={CLS_1}&include_items=true", headers=hdr)
    assert r_list.status_code == 200
    assert len(r_list.get_json()["data"]["fee_structures"][0]["items"]) == 4

    # 2. Overlapping finalize=true leaves ZERO orphaned draft (rejected 409 before commit!)
    before_count = len(struct_repo.sets)
    r_ov = c.post(
        "/api/erp/billing/fee-structures",
        headers=hdr,
        json={"structure_code": "FS_DUP", "name": "Duplicate Overlap", "academic_year_id": AY_26, "class_id": CLS_1, "finalize": True, "items": items[:2]},
    )
    assert r_ov.status_code == 409
    assert r_ov.get_json()["error"]["code"] == "OVERLAPPING_ACTIVE_FEE_STRUCTURE"
    assert len(struct_repo.sets) == before_count

    # 3. Future non-overlapping revision preserves fee heads & optional flags, finalizes cleanly
    r_rev = c.post(
        f"/api/erp/billing/fee-structures/{fs1_id}/revisions",
        headers=hdr,
        json={"name": "Class 1 2026-27 Q4 Revision", "effective_from": "2027-01-01", "effective_to": "2027-03-31"},
    )
    assert r_rev.status_code == 201
    rev = r_rev.get_json()["data"]["fee_structure"]
    assert rev["status"] == "DRAFT" and rev["version_no"] == 2 and len(rev["items"]) == 4
    assert any(it["fee_head_id"] == "dddddddd-dddd-4ddd-8ddd-dddddddd0004" and it["is_optional"] for it in rev["items"])
    assert c.post(f"/api/erp/billing/fee-structures/{rev['id']}/finalize", headers=hdr).status_code == 200


def test_admission_annual_recurring_optional_concession_and_promotion_billing():
    app, hdr, _, inv_repo, conc_repo = _build_test_app()
    c = app.test_client()

    struct_items = [
        {"fee_head_id": "dddddddd-dddd-4ddd-8ddd-dddddddd0001", "amount": "1500.00"},  # ONE_TIME Admission
        {"fee_head_id": "dddddddd-dddd-4ddd-8ddd-dddddddd0002", "amount": "1200.00"},  # MONTHLY Tuition
        {"fee_head_id": "dddddddd-dddd-4ddd-8ddd-dddddddd0003", "amount": "800.00"},   # ANNUAL
        {"fee_head_id": "dddddddd-dddd-4ddd-8ddd-dddddddd0004", "amount": "600.00", "is_optional": True},  # Optional Transport
    ]
    r_s1 = c.post(
        "/api/erp/billing/fee-structures",
        headers=hdr,
        json={"structure_code": "FS_C1", "name": "Class 1 Plan", "academic_year_id": AY_26, "class_id": CLS_1, "finalize": True, "items": struct_items},
    )
    assert r_s1.status_code == 201, r_s1.get_json()

    assert c.post(
        "/api/erp/billing/fee-structures",
        headers=hdr,
        json={"structure_code": "FS_C2", "name": "Class 2 Plan", "academic_year_id": AY_27, "class_id": CLS_2, "finalize": True, "items": struct_items},
    ).status_code == 201

    # Approve a sibling/merit fixed concession of 200 on Monthly Tuition only
    now = datetime(2026, 4, 1, tzinfo=timezone.utc)
    conc_repo.discounts[STU_1] = [
        ConcessionRow(
            id="conc-1", school_id=SCH_A, student_id=STU_1, student_code="ES5-1002-S-0001", student_name="Aarav",
            academic_year_id=AY_26, academic_year_code="2026-27",
            fee_head_id="dddddddd-dddd-4ddd-8ddd-dddddddd0002", head_code="TUITION", head_name="Monthly Tuition Fee",
            concession_category="SIBLING", discount_type="FIXED", discount_value=Decimal("200.00"),
            reason="Sibling discount", status="APPROVED", requested_by=ADMIN_A, approved_by=ADMIN_A,
            approved_at=now, rejected_reason=None, linked_guardian_id=None, sibling_student_id=None,
            linked_staff_id=None, stacking_order=1, is_stackable=False, max_discount_amount=None,
            effective_from=date(2026, 4, 1), effective_to=date(2027, 3, 31),
            is_active=True, created_at=now, updated_at=now,
        )
    ]

    # 1. New Admission first bill (Dec 2026, optional transport NOT selected): 1500 + (1200 - 200) + 800 = 3300.00
    p1 = c.post(
        "/api/erp/billing/invoices/preview",
        headers=hdr,
        json={"student_id": STU_1, "academic_year_id": AY_26, "billing_period": "2026-12", "issue_date": "2026-12-01", "due_date": "2026-12-10"},
    ).get_json()["data"]
    assert p1["candidates"][0]["total_amount"] == "3300.00"
    assert len(p1["candidates"][0]["items"]) == 3  # Transport excluded
    assert c.post("/api/erp/billing/invoices/generate", headers=hdr, json={"preview_id": p1["preview_id"], "preview_hash": p1["preview_hash"], "idempotency_key": "k-dec"}).status_code == 201

    # 2. Next month (Jan 2027) bill WITH Optional Transport selected:
    # MUST NOT duplicate Admission (ONE_TIME) or Annual (already billed in 2026-27) -> Tuition (1000) + Transport (600) = 1600.00
    p2 = c.post(
        "/api/erp/billing/invoices/preview",
        headers=hdr,
        json={
            "student_id": STU_1, "academic_year_id": AY_26, "billing_period": "2027-01",
            "issue_date": "2027-01-01", "due_date": "2027-01-10",
            "selected_optional_head_ids": ["dddddddd-dddd-4ddd-8ddd-dddddddd0004"],
        },
    ).get_json()["data"]
    assert p2["candidates"][0]["total_amount"] == "1600.00"
    assert len(p2["candidates"][0]["items"]) == 2
    assert c.post("/api/erp/billing/invoices/generate", headers=hdr, json={"preview_id": p2["preview_id"], "preview_hash": p2["preview_hash"], "idempotency_key": "k-jan"}).status_code == 201

    # 3. Promotion to Class 2 in 2027-28 (promoted_from_id='enr-26'):
    # NEVER duplicates ONE_TIME Admission fee; charges 2027-28 ANNUAL (800) + MONTHLY Tuition (1200) = 2000.00
    conc_repo.discounts[STU_1] = []
    p3 = c.post(
        "/api/erp/billing/invoices/preview",
        headers=hdr,
        json={"student_id": STU_1, "academic_year_id": AY_27, "billing_period": "2027-04", "issue_date": "2027-04-01", "due_date": "2027-04-10"},
    ).get_json()["data"]
    assert p3["candidates"][0]["total_amount"] == "2000.00"
    freqs = {it["fee_frequency"] for it in p3["candidates"][0]["items"]}
    assert freqs == {"ANNUAL", "MONTHLY"}
    assert len(inv_repo.invoices) == 2  # Historical 2026-27 invoices untouched
