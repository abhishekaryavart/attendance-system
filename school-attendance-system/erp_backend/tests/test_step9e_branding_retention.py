"""Step 9E.4 Offline Verification Suite — Historical Branding Retention, Concurrency Locking & Logo Download Auth."""

from __future__ import annotations

import copy
import hashlib
import io
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from app import create_app
from app.auth.authentication_service import AuthenticatedERPIdentity
from app.repositories.file_repository import FileRow
from app.repositories.school_branding_repository import SchoolBrandingRow
from app.repositories.school_registry_repository import ERPSchoolRow
from app.services.file_storage_service import FileStorageService
from app.services.receipt_service import ReceiptService
from app.services.school_branding_service import SchoolBrandingService
from app.services.school_settings_service import SchoolSettingsService
from tests.test_step9e_receipts import (
    ADMIN_A,
    AY_CURR,
    CASHIER_1,
    CASHIER_2,
    SCH_A,
    SCH_B,
    STU_1,
    _FakeEntitlementService,
    _FakeRevokedRepo,
    _InMemoryPaymentRepo,
    _InMemoryReceiptRepo,
    _make_access_state,
    _row,
)


def _make_png_bytes(color: tuple[int, int, int]) -> bytes:
    img = Image.new("RGB", (32, 32), color=color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class _InMemoryState:
    def __init__(self, tmp_path: Path) -> None:
        self.storage_root = tmp_path / "erp_storage"
        self.schools: dict[str, ERPSchoolRow] = {
            SCH_A: ERPSchoolRow(
                id=SCH_A,
                school_code="SCHA",
                school_name="Alpha Public School",
                status="ACTIVE",
                approval_status="APPROVED",
                official_email="office@alpha.example.edu",
                official_phone="020-5550101",
                city="Pune",
                state="Maharashtra",
                is_test=False,
                legacy_updated_at=None,
                udise_code="27250100101",
                website="https://alpha.example.edu",
            )
        }
        self.branding: dict[str, SchoolBrandingRow] = {
            SCH_A: SchoolBrandingRow(school_id=SCH_A, branding_version=1)
        }
        self.files: dict[str, FileRow] = {}
        self.invoices: list[dict[str, Any]] = []
        self.receipts: list[dict[str, Any]] = []
        self.executed_sql: list[tuple[str, tuple[Any, ...]]] = []
        self.lock_modes_observed: list[str] = []


class _StatefulCursor:
    def __init__(self, state: _InMemoryState) -> None:
        self._s = state
        self._result: Any = None

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] | None = None) -> None:
        norm = " ".join(sql.split())
        p = tuple(params or ())
        self._s.executed_sql.append((norm, p))
        if "FOR SHARE" in norm:
            self._s.lock_modes_observed.append("FOR SHARE")
        elif "FOR UPDATE" in norm:
            self._s.lock_modes_observed.append("FOR UPDATE")

        up = norm.upper()
        if "FROM FEE_INVOICES" in up and "FROM RECEIPTS" in up:
            # SchoolSettingsService._is_branding_asset_referenced_in_history
            s_inv, f1, f2, s_rcp, f3, f4 = p
            assert s_inv == s_rcp and f1 == f2 == f3 == f4
            inv_match = any(
                inv["school_id"] == s_inv and self._snap_matches_logo(inv.get("branding_snapshot"), f1)
                for inv in self._s.invoices
            )
            rcp_match = any(
                r["school_id"] == s_rcp and self._snap_matches_logo(r.get("branding_snapshot"), f3)
                for r in self._s.receipts
            )
            self._result = (inv_match or rcp_match,)
        elif "FROM SCHOOL_BRANDING_SETTINGS" in up and "FROM FEE_INVOICES" in up:
            # students.py invoice-logo SQL
            s_b, fid_b, s_i, fid_i1, fid_i2 = p
            b_row = self._s.branding.get(s_b)
            active_match = bool(b_row and b_row.logo_file_id == fid_b)
            inv_match = any(
                inv["school_id"] == s_i and self._snap_matches_logo(inv.get("branding_snapshot"), fid_i1)
                for inv in self._s.invoices
            )
            self._result = (active_match or inv_match,)
        elif "SELECT EXISTS ( SELECT 1 FROM RECEIPTS R JOIN PAYMENTS P" in up:
            # students.py receipt-logo SQL
            s_r, fid_1, fid_2, bypass_cashier, actor_id = p
            matched = any(
                r["school_id"] == s_r
                and self._snap_matches_logo(r.get("branding_snapshot"), fid_1)
                and (bypass_cashier or (r["collected_by"] == actor_id and r["collected_by_role"] == "CASHIER"))
                for r in self._s.receipts
            )
            self._result = (matched,)
        elif "SELECT IS_DELETED, STORAGE_KEY FROM FILES" in up:
            sid, fid = p
            frow = self._s.files.get(fid)
            if frow and frow.school_id == sid and frow.owner_entity_type == "SCHOOL" and frow.category == "LOGO":
                self._result = (frow.is_deleted, frow.storage_key)
            else:
                self._result = None
        else:
            self._result = None

    @staticmethod
    def _snap_matches_logo(snap: dict[str, Any] | None, fid: str) -> bool:
        if not isinstance(snap, dict):
            return False
        b = snap.get("branding")
        if not isinstance(b, dict):
            return False
        if b.get("logo_file_id") == fid:
            return True
        logo = b.get("logo")
        return isinstance(logo, dict) and logo.get("id") == fid

    def fetchone(self):
        return self._result

    def fetchall(self):
        return self._result if isinstance(self._result, list) else []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class _StatefulConn:
    def __init__(self, state: _InMemoryState) -> None:
        self._s = state

    def cursor(self) -> _StatefulCursor:
        return _StatefulCursor(self._s)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class _StatefulDB:
    def __init__(self, state: _InMemoryState) -> None:
        self._s = state

    def connection(self) -> _StatefulConn:
        return _StatefulConn(self._s)

    def transaction(self) -> _StatefulConn:
        return _StatefulConn(self._s)

    def close_all(self) -> None:
        return None


class _FakeFileRepo:
    def __init__(self, state: _InMemoryState) -> None:
        self._s = state

    def create(self, cur, **kw) -> FileRow:
        row = FileRow(
            id=kw["file_id"],
            school_id=kw["school_id"],
            owner_entity_type=kw["owner_entity_type"],
            owner_entity_id=kw["owner_entity_id"],
            owner_entity_code=kw["owner_entity_code"],
            category=kw["category"],
            original_filename=kw["original_filename"],
            storage_provider=kw["storage_provider"],
            storage_key=kw["storage_key"],
            mime_type=kw["mime_type"],
            file_size_bytes=kw["file_size_bytes"],
            checksum_sha256=kw["checksum_sha256"],
            visibility=kw["visibility"],
            uploaded_by=kw["uploaded_by"],
            uploaded_by_role=kw["uploaded_by_role"],
            image_width=kw.get("image_width"),
            image_height=kw.get("image_height"),
            is_deleted=False,
            deleted_at=None,
            deleted_by=None,
            created_at=datetime.now(timezone.utc),
            updated_at=None,
        )
        self._s.files[row.id] = row
        return row

    def get_by_id(self, cur, school_id: str, file_id: str, *, include_deleted: bool = False) -> FileRow | None:
        row = self._s.files.get(file_id)
        if row is None or row.school_id != school_id:
            return None
        if not include_deleted and row.is_deleted:
            return None
        return row

    def soft_delete(self, cur, *, school_id: str, file_id: str, deleted_by: str) -> FileRow | None:
        row = self.get_by_id(cur, school_id, file_id)
        if row is None:
            return None
        updated = FileRow(**{**row.__dict__, "is_deleted": True, "deleted_at": datetime.now(timezone.utc), "deleted_by": deleted_by})
        self._s.files[file_id] = updated
        return updated


class _FakeSchoolRepo:
    def __init__(self, state: _InMemoryState) -> None:
        self._s = state

    def get_by_id(self, cur, school_id: str, *, for_update: bool = False, for_share: bool = False) -> ERPSchoolRow | None:
        if for_update:
            self._s.lock_modes_observed.append("school_registry:FOR UPDATE")
        elif for_share:
            self._s.lock_modes_observed.append("school_registry:FOR SHARE")
        return self._s.schools.get(school_id)


class _FakeBrandingRepo:
    def __init__(self, state: _InMemoryState) -> None:
        self._s = state

    def get_by_school(
        self, cur, school_id: str, *, for_update: bool = False, for_share: bool = False
    ) -> SchoolBrandingRow | None:
        if for_update:
            self._s.lock_modes_observed.append("school_branding_settings:FOR UPDATE")
        elif for_share:
            self._s.lock_modes_observed.append("school_branding_settings:FOR SHARE")
        return self._s.branding.get(school_id)

    def ensure_row(self, cur, *, school_id: str, actor_id: str | None) -> SchoolBrandingRow:
        return self._s.branding.setdefault(school_id, SchoolBrandingRow(school_id=school_id, branding_version=1))

    def set_asset_file_id(self, cur, *, school_id: str, category: str, file_id: str | None, actor_id: str) -> SchoolBrandingRow:
        cur_row = self.ensure_row(cur, school_id=school_id, actor_id=actor_id)
        col_map = {
            "LOGO": "logo_file_id",
            "PRINCIPAL_SIGNATURE": "principal_signature_file_id",
            "AUTHORIZED_SIGNATURE": "authorized_signature_file_id",
            "SCHOOL_STAMP": "stamp_file_id",
        }
        updated = SchoolBrandingRow(
            **{
                **cur_row.__dict__,
                col_map[category]: file_id,
                "branding_version": cur_row.branding_version + 1,
                "updated_by": actor_id,
            }
        )
        self._s.branding[school_id] = updated
        return updated


class _NoopAuditRepo:
    def insert_erp_audit(self, cur, **kw) -> None:
        return None


def _make_full_access_state(*, pdf_receipt_enabled: bool = True, pdf_invoice_enabled: bool = True, files_enabled: bool = True) -> dict[str, Any]:
    base = _make_access_state(pdf_receipt_enabled=pdf_receipt_enabled)
    base["modules"]["BILLING"] = {
        "module_key": "BILLING",
        "subscription_scope": "ERP",
        "configured_enabled": pdf_invoice_enabled,
    }
    base["modules"]["FILES"] = {
        "module_key": "FILES",
        "subscription_scope": "SHARED",
        "configured_enabled": files_enabled,
    }
    base["modules"]["SCHOOL"] = {
        "module_key": "SCHOOL",
        "subscription_scope": "SHARED",
        "configured_enabled": True,
    }
    base["features"]["PDF_INVOICE"] = {
        "feature_key": "PDF_INVOICE",
        "module_key": "BILLING",
        "configured_enabled": pdf_invoice_enabled,
        "effective_enabled": pdf_invoice_enabled,
    }
    return base


def test_step9e4_retention_replacement_removal_void_and_unreferenced_bytes(tmp_path: Path):
    state = _InMemoryState(tmp_path)
    db = _StatefulDB(state)
    f_repo = _FakeFileRepo(state)
    s_repo = _FakeSchoolRepo(state)
    b_repo = _FakeBrandingRepo(state)
    file_svc = FileStorageService(db, storage_root=state.storage_root, repo=f_repo, audit_repo=_NoopAuditRepo())
    brand_svc = SchoolBrandingService(db, school_repo=s_repo, branding_repo=b_repo, file_repo=f_repo)
    settings_svc = SchoolSettingsService(
        db,
        file_storage=file_svc,
        branding_service=brand_svc,
        school_repo=s_repo,
        branding_repo=b_repo,
        audit_repo=_NoopAuditRepo(),
    )

    # 1. Upload Logo A and capture frozen snapshot onto Receipt 1 (CASHIER_1)
    logo_a_bytes = _make_png_bytes((200, 10, 10))
    meta_a, _ = settings_svc.upload_logo(
        school_id=SCH_A, original_filename="logo_a.png", raw_bytes=logo_a_bytes, actor_id=ADMIN_A, actor_role="TEACHER_ADMIN"
    )
    logo_a_id = meta_a["id"]
    logo_a_sha = meta_a["checksum_sha256"]
    logo_a_path = file_svc._safe_resolve(state.files[logo_a_id].storage_key)
    stored_a_bytes = logo_a_path.read_bytes()
    assert hashlib.sha256(stored_a_bytes).hexdigest() == logo_a_sha

    with db.transaction() as conn:
        with conn.cursor() as cur:
            snap_1 = brand_svc.build_invoice_snapshot_in_cursor(cur, SCH_A)
    assert "school_registry:FOR SHARE" in state.lock_modes_observed
    assert "school_branding_settings:FOR SHARE" in state.lock_modes_observed
    state.receipts.append(
        {"school_id": SCH_A, "status": "ACTIVE", "collected_by": CASHIER_1, "collected_by_role": "CASHIER", "branding_snapshot": snap_1}
    )

    # 2. Replace Logo A with Logo B -> Logo A MUST be retained in files + physical disk (unchanged bytes/SHA)
    logo_b_bytes = _make_png_bytes((10, 200, 10))
    meta_b, _ = settings_svc.upload_logo(
        school_id=SCH_A, original_filename="logo_b.png", raw_bytes=logo_b_bytes, actor_id=ADMIN_A, actor_role="TEACHER_ADMIN"
    )
    logo_b_id = meta_b["id"]
    assert logo_b_id != logo_a_id
    assert state.files[logo_a_id].is_deleted is False
    assert logo_a_path.is_file() and logo_a_path.read_bytes() == stored_a_bytes
    assert hashlib.sha256(logo_a_path.read_bytes()).hexdigest() == logo_a_sha
    assert file_svc._safe_resolve(state.files[logo_b_id].storage_key).is_file()

    # Query specifically checked BOTH fee_invoices and receipts
    assert any("FROM fee_invoices" in sql and "FROM receipts" in sql for sql, _ in state.executed_sql)

    # 3. Upload unreferenced Logo C -> replace with Logo D (still unreferenced) -> Logo C safely deleted & unlinked
    meta_c, _ = settings_svc.upload_logo(
        school_id=SCH_A, original_filename="logo_c.png", raw_bytes=_make_png_bytes((10, 10, 200)), actor_id=ADMIN_A, actor_role="TEACHER_ADMIN"
    )
    logo_c_id = meta_c["id"]
    logo_c_path = file_svc._safe_resolve(state.files[logo_c_id].storage_key)
    assert logo_c_path.is_file()
    # Replace Logo B -> Logo C retained? Note Logo B is NOT referenced in receipts/invoices yet! So Logo B gets deleted:
    assert state.files[logo_b_id].is_deleted is True
    # Now replace Logo C with Logo D -> Logo C (unreferenced) is soft-deleted & unlinked on disk!
    meta_d, _ = settings_svc.upload_logo(
        school_id=SCH_A, original_filename="logo_d.png", raw_bytes=_make_png_bytes((220, 220, 10)), actor_id=ADMIN_A, actor_role="TEACHER_ADMIN"
    )
    assert state.files[logo_c_id].is_deleted is True
    assert not logo_c_path.exists()

    # 4. Reference Logo D only from a VOID receipt, then delete active school logo -> Logo D preserved!
    with db.transaction() as conn:
        with conn.cursor() as cur:
            snap_void = brand_svc.build_invoice_snapshot_in_cursor(cur, SCH_A)
    state.receipts.append(
        {"school_id": SCH_A, "status": "VOID", "collected_by": CASHIER_1, "collected_by_role": "CASHIER", "branding_snapshot": snap_void}
    )
    logo_d_id = meta_d["id"]
    logo_d_path = file_svc._safe_resolve(state.files[logo_d_id].storage_key)
    settings_svc.delete_logo(school_id=SCH_A, actor_id=ADMIN_A, actor_role="TEACHER_ADMIN")
    assert state.branding[SCH_A].logo_file_id is None
    assert state.files[logo_d_id].is_deleted is False
    assert logo_d_path.is_file()

    # 5. Invoice-only logo retention check
    meta_i, _ = settings_svc.upload_logo(
        school_id=SCH_A, original_filename="logo_inv.png", raw_bytes=_make_png_bytes((150, 50, 150)), actor_id=ADMIN_A, actor_role="TEACHER_ADMIN"
    )
    logo_i_id = meta_i["id"]
    with db.transaction() as conn:
        with conn.cursor() as cur:
            snap_inv = brand_svc.build_invoice_snapshot_in_cursor(cur, SCH_A)
    state.invoices.append({"school_id": SCH_A, "branding_snapshot": snap_inv})
    settings_svc.delete_logo(school_id=SCH_A, actor_id=ADMIN_A, actor_role="TEACHER_ADMIN")
    assert state.files[logo_i_id].is_deleted is False


def test_step9e4_download_auth_and_document_data_logo_states(tmp_path: Path):
    state = _InMemoryState(tmp_path)
    db = _StatefulDB(state)
    f_repo = _FakeFileRepo(state)
    s_repo = _FakeSchoolRepo(state)
    b_repo = _FakeBrandingRepo(state)
    file_svc = FileStorageService(db, storage_root=state.storage_root, repo=f_repo, audit_repo=_NoopAuditRepo())
    brand_svc = SchoolBrandingService(db, school_repo=s_repo, branding_repo=b_repo, file_repo=f_repo)
    settings_svc = SchoolSettingsService(
        db,
        file_storage=file_svc,
        branding_service=brand_svc,
        school_repo=s_repo,
        branding_repo=b_repo,
        audit_repo=_NoopAuditRepo(),
    )

    # Logo A (Cashier 1 receipt), Logo B (Cashier 2 receipt), Logo I (invoice-only), Logo U (unreferenced), Sig, Student Photo
    bytes_a = _make_png_bytes((10, 120, 220))
    meta_a, _ = settings_svc.upload_logo(school_id=SCH_A, original_filename="a.png", raw_bytes=bytes_a, actor_id=ADMIN_A, actor_role="TEACHER_ADMIN")
    stored_bytes_a = file_svc._safe_resolve(state.files[meta_a["id"]].storage_key).read_bytes()
    with db.transaction() as conn:
        with conn.cursor() as cur:
            snap_a = brand_svc.build_invoice_snapshot_in_cursor(cur, SCH_A)
    snap_a_disabled = copy.deepcopy(snap_a)
    snap_a_disabled["branding"]["show_logo"] = False
    state.receipts.append({"school_id": SCH_A, "collected_by": CASHIER_1, "collected_by_role": "CASHIER", "branding_snapshot": snap_a})

    bytes_b = _make_png_bytes((220, 120, 10))
    meta_b, _ = settings_svc.upload_logo(school_id=SCH_A, original_filename="b.png", raw_bytes=bytes_b, actor_id=ADMIN_A, actor_role="TEACHER_ADMIN")
    with db.transaction() as conn:
        with conn.cursor() as cur:
            snap_b = brand_svc.build_invoice_snapshot_in_cursor(cur, SCH_A)
    state.receipts.append({"school_id": SCH_A, "collected_by": CASHIER_2, "collected_by_role": "CASHIER", "branding_snapshot": snap_b})

    # Keep Logo I on an invoice
    meta_i, _ = settings_svc.upload_logo(school_id=SCH_A, original_filename="i.png", raw_bytes=_make_png_bytes((50, 150, 50)), actor_id=ADMIN_A, actor_role="TEACHER_ADMIN")
    with db.transaction() as conn:
        with conn.cursor() as cur:
            snap_i = brand_svc.build_invoice_snapshot_in_cursor(cur, SCH_A)
    state.invoices.append({"school_id": SCH_A, "branding_snapshot": snap_i})

    # Active Logo D (unrelated/orphan to Cashier 1 receipts and invoices after delete? Keep unreferenced orphan row directly)
    settings_svc.delete_logo(school_id=SCH_A, actor_id=ADMIN_A, actor_role="TEACHER_ADMIN")
    orphan_logo_id = str(uuid.uuid4())
    orphan_path = file_svc._safe_resolve(f"{SCH_A}/school/orphan.png")
    orphan_path.parent.mkdir(parents=True, exist_ok=True)
    orphan_path.write_bytes(_make_png_bytes((1, 2, 3)))
    state.files[orphan_logo_id] = FileRow(
        id=orphan_logo_id, school_id=SCH_A, owner_entity_type="SCHOOL", owner_entity_id=SCH_A, owner_entity_code="SCHA",
        category="LOGO", original_filename="orphan.png", storage_provider="LOCAL", storage_key=f"{SCH_A}/school/orphan.png",
        mime_type="image/png", file_size_bytes=orphan_path.stat().st_size, checksum_sha256="x", visibility="PRIVATE",
        uploaded_by=ADMIN_A, uploaded_by_role="TEACHER_ADMIN", image_width=32, image_height=32,
        is_deleted=False, deleted_at=None, deleted_by=None, created_at=None, updated_at=None,
    )
    sig_meta, _ = settings_svc.upload_signatory_asset(
        school_id=SCH_A, asset_type="principal-signature", original_filename="sig.png",
        raw_bytes=_make_png_bytes((40, 40, 40)), actor_id=ADMIN_A, actor_role="TEACHER_ADMIN",
    )
    stu_photo_id = str(uuid.uuid4())
    stu_path = file_svc._safe_resolve(f"{SCH_A}/student/p.png")
    stu_path.parent.mkdir(parents=True, exist_ok=True)
    stu_path.write_bytes(_make_png_bytes((9, 9, 9)))
    state.files[stu_photo_id] = FileRow(
        id=stu_photo_id, school_id=SCH_A, owner_entity_type="STUDENT", owner_entity_id=STU_1, owner_entity_code="STU-001",
        category="PHOTO", original_filename="p.png", storage_provider="LOCAL", storage_key=f"{SCH_A}/student/p.png",
        mime_type="image/png", file_size_bytes=stu_path.stat().st_size, checksum_sha256="y", visibility="PRIVATE",
        uploaded_by=ADMIN_A, uploaded_by_role="TEACHER_ADMIN", image_width=32, image_height=32,
        is_deleted=False, deleted_at=None, deleted_by=None, created_at=None, updated_at=None,
    )
    other_school_logo = str(uuid.uuid4())
    state.files[other_school_logo] = FileRow(
        id=other_school_logo, school_id=SCH_B, owner_entity_type="SCHOOL", owner_entity_id=SCH_B, owner_entity_code="SCHB",
        category="LOGO", original_filename="b_school.png", storage_provider="LOCAL", storage_key=f"{SCH_B}/school/x.png",
        mime_type="image/png", file_size_bytes=10, checksum_sha256="z", visibility="PRIVATE",
        uploaded_by=ADMIN_A, uploaded_by_role="TEACHER_ADMIN", image_width=32, image_height=32,
        is_deleted=False, deleted_at=None, deleted_by=None, created_at=None, updated_at=None,
    )

    # Receipt rows for ReceiptService + students.py download guard
    rcp_1_id, pay_1_id = str(uuid.uuid4()), str(uuid.uuid4())
    rcp_2_id, pay_2_id = str(uuid.uuid4()), str(uuid.uuid4())
    rcp_missing_file_id, pay_3_id = str(uuid.uuid4()), str(uuid.uuid4())
    rcp_disabled_logo_id, pay_4_id = str(uuid.uuid4()), str(uuid.uuid4())
    rcp_missing_snap_id, pay_5_id = str(uuid.uuid4()), str(uuid.uuid4())

    snap_missing_phys = copy.deepcopy(snap_b)
    dead_logo_id = str(uuid.uuid4())
    snap_missing_phys["branding"]["logo_file_id"] = dead_logo_id
    snap_missing_phys["branding"]["logo_download_url"] = f"/api/erp/files/{dead_logo_id}/download"
    snap_missing_phys["branding"]["logo"]["id"] = dead_logo_id

    state.receipts.extend([
        {"school_id": SCH_A, "collected_by": CASHIER_1, "collected_by_role": "CASHIER", "branding_snapshot": snap_a},
        {"school_id": SCH_A, "collected_by": CASHIER_2, "collected_by_role": "CASHIER", "branding_snapshot": snap_b},
    ])

    receipt_rows = [
        _row(
            receipt_id=rcp_1_id, school_id=SCH_A, receipt_no="SCHA-RCP-000011", payment_id=pay_1_id, payment_no="SCHA-PAY-000011",
            total="500.00", allocated="500.00", advance="0.00", issued_at=datetime(2026, 12, 7, 8, 0, tzinfo=timezone.utc),
            collected_by=CASHIER_1, collected_by_role="CASHIER", primary_student_id=STU_1, student_code="STU-001",
            student_name="Aarav Sharma", branding_snapshot=snap_a, payment_snapshot={"receipt_no": "SCHA-RCP-000011"},
            allocation_snapshot=[],
        ),
        _row(
            receipt_id=rcp_2_id, school_id=SCH_A, receipt_no="SCHA-RCP-000012", payment_id=pay_2_id, payment_no="SCHA-PAY-000012",
            total="600.00", allocated="600.00", advance="0.00", issued_at=datetime(2026, 12, 7, 8, 10, tzinfo=timezone.utc),
            collected_by=CASHIER_2, collected_by_role="CASHIER", primary_student_id=STU_1, student_code="STU-001",
            student_name="Aarav Sharma", branding_snapshot=snap_b, payment_snapshot={"receipt_no": "SCHA-RCP-000012"},
            allocation_snapshot=[],
        ),
        _row(
            receipt_id=rcp_missing_file_id, school_id=SCH_A, receipt_no="SCHA-RCP-000013", payment_id=pay_3_id, payment_no="SCHA-PAY-000013",
            total="700.00", allocated="700.00", advance="0.00", issued_at=datetime(2026, 12, 7, 8, 20, tzinfo=timezone.utc),
            collected_by=CASHIER_1, collected_by_role="CASHIER", primary_student_id=STU_1, student_code="STU-001",
            student_name="Aarav Sharma", branding_snapshot=snap_missing_phys, payment_snapshot={"receipt_no": "SCHA-RCP-000013"},
            allocation_snapshot=[],
        ),
        _row(
            receipt_id=rcp_disabled_logo_id, school_id=SCH_A, receipt_no="SCHA-RCP-000014", payment_id=pay_4_id, payment_no="SCHA-PAY-000014",
            total="800.00", allocated="800.00", advance="0.00", issued_at=datetime(2026, 12, 7, 8, 30, tzinfo=timezone.utc),
            collected_by=CASHIER_1, collected_by_role="CASHIER", primary_student_id=STU_1, student_code="STU-001",
            student_name="Aarav Sharma", branding_snapshot=snap_a_disabled, payment_snapshot={"receipt_no": "SCHA-RCP-000014"},
            allocation_snapshot=[],
        ),
        _row(
            receipt_id=rcp_missing_snap_id, school_id=SCH_A, receipt_no="SCHA-RCP-000015", payment_id=pay_5_id, payment_no="SCHA-PAY-000015",
            total="900.00", allocated="900.00", advance="0.00", issued_at=datetime(2026, 12, 7, 8, 40, tzinfo=timezone.utc),
            collected_by=CASHIER_1, collected_by_role="CASHIER", primary_student_id=STU_1, student_code="STU-001",
            student_name="Aarav Sharma", branding_snapshot={}, payment_snapshot={"receipt_no": "SCHA-RCP-000015"},
            allocation_snapshot=[],
        ),
    ]

    class _RepoWithFileLookup(_InMemoryReceiptRepo):
        def get_logo_file_status(self, cur, *, school_id: str, file_id: str):
            frow = state.files.get(file_id)
            if frow and frow.school_id == school_id and frow.owner_entity_type == "SCHOOL" and frow.category == "LOGO":
                return (not frow.is_deleted), frow.storage_key
            return False, None

    app = create_app(
        config_name="testing",
        config_overrides={"ERP_DATABASE_URL": "postgresql://postgres:unused@127.0.0.1:59999/unused", "ERP_DB_CONNECT_TIMEOUT": 1},
        load_dotenv_file=False,
    )
    fake_ent = _FakeEntitlementService(db)
    fake_ent.school_states[SCH_A] = _make_full_access_state()

    identities = {
        ADMIN_A: AuthenticatedERPIdentity(ADMIN_A, SCH_A, "SCHA", "LEGACY_STAFF", "TEACHER_ADMIN", "ADM-A", "Admin A"),
        CASHIER_1: AuthenticatedERPIdentity(CASHIER_1, SCH_A, "SCHA", "ERP_CASHIER", "CASHIER", "CSH-1", "Cashier 1", 1),
        CASHIER_2: AuthenticatedERPIdentity(CASHIER_2, SCH_A, "SCHA", "ERP_CASHIER", "CASHIER", "CSH-2", "Cashier 2", 1),
    }
    toks = {
        k: app.extensions["token_service"].issue_access_token(
            user_id=i.user_id, school_id=i.school_id, identity_type=i.identity_type, role=i.role, token_version=i.token_version
        )[0]
        for k, i in identities.items()
    }
    app.extensions["auth_service"].verify_active_erp_identity = lambda claims: identities[claims.sub]
    app.extensions["revoked_token_repo"] = _FakeRevokedRepo()
    app.extensions["entitlement_service"] = fake_ent
    app.extensions["file_storage_service"] = file_svc
    app.extensions["receipt_service"] = ReceiptService(
        db,
        receipt_repo=_RepoWithFileLookup(receipt_rows, []),
        payment_repo=_InMemoryPaymentRepo([]),
        file_storage=file_svc,
    )

    try:
        client = app.test_client()
        h_adm = {"Authorization": f"Bearer {toks[ADMIN_A]}"}
        h_c1 = {"Authorization": f"Bearer {toks[CASHIER_1]}"}

        # 1. Cashier 1 can download own historical Logo A (even when active logo deleted & BILLING disabled!)
        fake_ent.school_states[SCH_A] = _make_full_access_state(pdf_receipt_enabled=True, pdf_invoice_enabled=False)
        dl_a = client.get(f"/api/erp/files/{meta_a['id']}/download", headers=h_c1)
        assert dl_a.status_code == 200
        assert dl_a.data == stored_bytes_a
        assert dl_a.headers["Cache-Control"] == "private, no-store"
        assert dl_a.headers["X-Content-Type-Options"] == "nosniff"

        # 2. Cashier 1 DENIED on Cashier 2's historical Logo B, orphan logo, signatory & student photo; 404 on cross-school
        fake_ent.school_states[SCH_A] = _make_full_access_state(pdf_receipt_enabled=True, pdf_invoice_enabled=True)
        assert client.get(f"/api/erp/files/{meta_b['id']}/download", headers=h_c1).status_code == 403
        assert client.get(f"/api/erp/files/{orphan_logo_id}/download", headers=h_c1).status_code == 403
        assert client.get(f"/api/erp/files/{sig_meta['id']}/download", headers=h_c1).status_code == 403
        assert client.get(f"/api/erp/files/{stu_photo_id}/download", headers=h_c1).status_code == 403
        assert client.get(f"/api/erp/files/{other_school_logo}/download", headers=h_c1).status_code == 404

        # 3. Existing invoice-logo download preserved independently for Cashier
        assert client.get(f"/api/erp/files/{meta_i['id']}/download", headers=h_c1).status_code == 200

        # 4. Teacher Admin allowed on school logos & signatures
        assert client.get(f"/api/erp/files/{meta_a['id']}/download", headers=h_adm).status_code == 200
        assert client.get(f"/api/erp/files/{meta_b['id']}/download", headers=h_adm).status_code == 200
        assert client.get(f"/api/erp/files/{sig_meta['id']}/download", headers=h_adm).status_code == 200

        # 5. PDF_RECEIPT disabled denies Cashier receipt-only logo download
        fake_ent.school_states[SCH_A] = _make_full_access_state(pdf_receipt_enabled=False, pdf_invoice_enabled=True)
        res_no_feat = client.get(f"/api/erp/files/{meta_a['id']}/download", headers=h_c1)
        assert res_no_feat.status_code == 403
        assert res_no_feat.get_json()["error"]["code"] == "FEATURE_DISABLED"

        # 6. Receipt document-data logo states & website preservation
        fake_ent.school_states[SCH_A] = _make_full_access_state(pdf_receipt_enabled=True, pdf_invoice_enabled=True)
        doc1 = client.get(f"/api/erp/payments/receipts/{rcp_1_id}/document-data", headers=h_c1).get_json()["data"]
        assert doc1["school"]["branding"]["logo_file_id"] == meta_a["id"]
        assert doc1["school"]["branding"]["logo_available"] is True
        assert doc1["school"]["branding"]["logo_status"] == "AVAILABLE"
        assert doc1["school"]["branding"]["effective_show_logo"] is True
        assert doc1["school"]["branding"]["logo_download_url"] == f"/api/erp/files/{meta_a['id']}/download"
        assert doc1["school"]["branding"]["effective_show_website"] is True
        assert "Step 9E.4" not in str(doc1)

        doc_miss_file = client.get(f"/api/erp/payments/receipts/{rcp_missing_file_id}/document-data", headers=h_c1).get_json()["data"]
        assert doc_miss_file["school"]["branding"]["logo_file_id"] == dead_logo_id
        assert doc_miss_file["school"]["branding"]["logo_available"] is False
        assert doc_miss_file["school"]["branding"]["logo_status"] == "FILE_MISSING"
        assert doc_miss_file["school"]["branding"]["logo_download_url"] is None
        assert doc_miss_file["school"]["branding"]["effective_show_logo"] is False

        doc_dis_logo = client.get(f"/api/erp/payments/receipts/{rcp_disabled_logo_id}/document-data", headers=h_c1).get_json()["data"]
        assert doc_dis_logo["school"]["branding"]["logo_available"] is True
        assert doc_dis_logo["school"]["branding"]["show_logo"] is False
        assert doc_dis_logo["school"]["branding"]["effective_show_logo"] is False
        assert doc_dis_logo["school"]["branding"]["logo_status"] == "VISIBILITY_DISABLED"

        doc_miss_snap = client.get(f"/api/erp/payments/receipts/{rcp_missing_snap_id}/document-data", headers=h_c1).get_json()["data"]
        assert doc_miss_snap["school"]["branding"]["logo_status"] == "MISSING_SNAPSHOT"
        assert doc_miss_snap["school"]["branding"]["logo_file_id"] is None
        assert doc_miss_snap["school"]["website"] is None
    finally:
        app.extensions["db"].close_all()
