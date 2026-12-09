"""Step 11H Offline Verification Suite — Per-Device Mobile Authentication, Migration 021 & Ownership-Scoped Transport Billing."""

from __future__ import annotations

import copy
import json
import logging
import shutil
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app import create_app
from app.auth.authentication_service import AuthenticatedERPIdentity, AuthenticationService
from app.config import load_config
from app.database.migrations import MigrationManager, default_erp_database_dir
from app.legacy.identity_provider import VerifiedLegacyIdentity
from app.repositories.mobile_device_repository import MobileDeviceRepository, MobileDeviceRow
from app.repositories.school_registry_repository import ERPSchoolRow
from app.repositories.staff_registry_repository import ERPStaffRow
from app.repositories.transport_repository import StudentTransportAssignmentRow, TransportRepository
from app.services.mobile_device_service import MobileDeviceService
from app.services.student_attendance_service import StudentAttendanceService, school_local_today
from app.utils.exceptions import ValidationError
from tests.test_step11_transport_and_attendance import (
    ADMIN_A,
    AY_CURR,
    CASHIER_1,
    CLS_5,
    SCH_A,
    SCH_B,
    SEC_A,
    STU_1,
    STU_2,
    TEACHER_ASSIGNED,
    TEACHER_SUBJECT_ONLY,
    _FakeAuditRepo,
    _FakeEntitlementService,
    _FakeLegacyProvider,
    _FakeTxDB,
    _headers,
    _InMemoryStudentAttendanceRepo,
)

ADMIN_B = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa99"
ROUTE_1 = "71000000-0000-4000-8000-000000000001"
ASGN_1 = "72000000-0000-4000-8000-000000000001"
HEAD_BUS = "51000000-0000-4000-8000-000000000001"
HEAD_VAN = "51000000-0000-4000-8000-000000000002"
HEAD_TUITION = "51000000-0000-4000-8000-000000000003"


# ---------------------------------------------------------------------------
# In-Memory Device + Nonce Repository Double Enforcing Migration 021 Rules
# ---------------------------------------------------------------------------

class _InMemoryMobileDeviceRepo:
    def __init__(self, staff_directory: dict[tuple[str, str], dict[str, str]]) -> None:
        self.staff_directory = staff_directory
        self.devices: dict[str, MobileDeviceRow] = {}
        self.nonces: dict[tuple[str, str, str], datetime] = {}
        self.cleanup_calls: list[int] = []
        self._seq = 0

    def snapshot(self):
        return copy.deepcopy((self.devices, self.nonces, self._seq))

    def restore(self, snap):
        self.devices, self.nonces, self._seq = snap

    def lock_staff_devices(self, cur, school_id: str, staff_id: str) -> None:
        return None

    def consume_nonce(
        self,
        cur,
        *,
        school_id: str,
        purpose: str,
        nonce_sha256: str,
        staff_id: str,
        ttl_seconds: int = 900,
        cleanup_batch_limit: int = 200,
    ) -> bool:
        now = datetime.now(timezone.utc)
        self.cleanup_calls.append(cleanup_batch_limit)
        expired_keys = [k for k, exp in self.nonces.items() if exp <= now][:cleanup_batch_limit]
        for k in expired_keys:
            del self.nonces[k]

        key = (school_id, purpose, nonce_sha256)
        if key in self.nonces:
            return False
        self.nonces[key] = now + timedelta(seconds=ttl_seconds)
        return True

    def get_by_id(self, cur, school_id: str, device_id: str, *, for_update: bool = False) -> MobileDeviceRow | None:
        d = self.devices.get(device_id)
        return d if d and d.school_id == school_id else None

    def get_staff_device_by_status(self, cur, *, school_id: str, staff_id: str, status: str, for_update: bool = False):
        for d in self.devices.values():
            if d.school_id == school_id and d.staff_id == staff_id and d.status == status:
                return d
        return None

    def is_claim_expired(self, cur, school_id: str, device_id: str) -> bool:
        d = self.get_by_id(cur, school_id, device_id)
        return bool(d and d.claim_expires_at and d.claim_expires_at < datetime.now(timezone.utc))

    def supersede_expired_pending(self, cur, *, school_id: str, device_id: str, actor_id: str) -> bool:
        d = self.get_by_id(cur, school_id, device_id)
        if not d or d.status != "PENDING" or not self.is_claim_expired(cur, school_id, device_id):
            return False
        now = datetime.now(timezone.utc)
        self.devices[device_id] = MobileDeviceRow(
            **{
                **d.__dict__,
                "status": "REVOKED",
                "claim_token_sha256": None,
                "credential_sha256": None,
                "revoked_by": actor_id,
                "revoked_at": now,
                "revoke_reason": "EXPIRED_PENDING_SUPERSEDED",
                "updated_at": now,
            }
        )
        return True

    def create_pending(self, cur, *, school_id: str, staff_id: str, device_label: str | None, claim_token_sha256: str, claim_ttl_seconds: int) -> MobileDeviceRow:
        # Enforce partial unique index uq_mad_one_pending_per_staff
        if self.get_staff_device_by_status(cur, school_id=school_id, staff_id=staff_id, status="PENDING"):
            raise RuntimeError("uq_mad_one_pending_per_staff violation")
        self._seq += 1
        did = f"61000000-0000-4000-8000-{self._seq:012d}"
        now = datetime.now(timezone.utc)
        meta = self.staff_directory[(school_id, staff_id)]
        row = MobileDeviceRow(
            id=did,
            school_id=school_id,
            staff_id=staff_id,
            staff_code=meta["code"],
            staff_name=meta["name"],
            staff_role=meta["role"],
            staff_status=meta["status"],
            device_label=device_label,
            status="PENDING",
            claim_token_sha256=claim_token_sha256,
            claim_expires_at=now + timedelta(seconds=claim_ttl_seconds),
            claim_token_used_at=None,
            credential_sha256=None,
            credential_issued_at=None,
            approved_by=None,
            approved_at=None,
            revoked_by=None,
            revoked_at=None,
            revoke_reason=None,
            last_used_at=None,
            created_at=now,
            updated_at=now,
        )
        self.devices[did] = row
        return row

    def list_devices(self, cur, *, school_id: str, status=None, staff_id=None, limit=50, offset=0):
        rows = [
            d
            for d in self.devices.values()
            if d.school_id == school_id
            and (not status or d.status == status)
            and (not staff_id or d.staff_id == staff_id)
        ]
        rows.sort(key=lambda d: d.created_at or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
        return rows[offset : offset + limit]

    def approve(self, cur, *, school_id: str, device_id: str, approved_by: str):
        d = self.get_by_id(cur, school_id, device_id)
        if not d or d.status != "PENDING" or self.is_claim_expired(cur, school_id, device_id):
            return None
        if self.get_staff_device_by_status(cur, school_id=school_id, staff_id=d.staff_id, status="APPROVED"):
            raise RuntimeError("uq_mad_one_approved_per_staff violation")
        now = datetime.now(timezone.utc)
        row = MobileDeviceRow(
            **{
                **d.__dict__,
                "status": "APPROVED",
                "approved_by": approved_by,
                "approved_at": now,
                "updated_at": now,
            }
        )
        self.devices[device_id] = row
        return row

    def claim_credential(self, cur, *, school_id: str, staff_id: str, device_id: str, credential_sha256: str):
        d = self.get_by_id(cur, school_id, device_id)
        if (
            not d
            or d.staff_id != staff_id
            or d.status != "APPROVED"
            or d.credential_sha256 is not None
            or d.claim_token_used_at is not None
            or d.claim_token_sha256 is None
            or self.is_claim_expired(cur, school_id, device_id)
        ):
            return None
        now = datetime.now(timezone.utc)
        row = MobileDeviceRow(
            **{
                **d.__dict__,
                "credential_sha256": credential_sha256,
                "credential_issued_at": now,
                "claim_token_used_at": now,
                "claim_token_sha256": None,
                "updated_at": now,
            }
        )
        self.devices[device_id] = row
        return row

    def revoke(self, cur, *, school_id: str, device_id: str, revoked_by: str, revoke_reason: str):
        d = self.get_by_id(cur, school_id, device_id)
        if not d or d.status not in ("PENDING", "APPROVED"):
            return None
        now = datetime.now(timezone.utc)
        row = MobileDeviceRow(
            **{
                **d.__dict__,
                "status": "REVOKED",
                "claim_token_sha256": None,
                "credential_sha256": None,
                "revoked_by": revoked_by,
                "revoked_at": now,
                "revoke_reason": revoke_reason,
                "updated_at": now,
            }
        )
        self.devices[device_id] = row
        return row

    def touch_last_used(self, cur, *, school_id: str, device_id: str) -> None:
        d = self.get_by_id(cur, school_id, device_id)
        if d and d.status == "APPROVED":
            self.devices[device_id] = MobileDeviceRow(**{**d.__dict__, "last_used_at": datetime.now(timezone.utc)})

    def is_active_claimed_approved_device(self, cur, *, school_id: str, staff_id: str, device_id: str) -> bool:
        d = self.get_by_id(cur, school_id, device_id)
        return bool(d and d.staff_id == staff_id and d.status == "APPROVED" and d.credential_sha256 is not None)


def _build_step11h_app():
    legacy_provider = _FakeLegacyProvider(
        {
            "leg-admin-a": VerifiedLegacyIdentity(ADMIN_A, SCH_A, "TEACHER_ADMIN", "admin", "token"),
            "leg-teacher-1": VerifiedLegacyIdentity(TEACHER_ASSIGNED, SCH_A, "TEACHER", "teacher", "token"),
            "leg-teacher-2": VerifiedLegacyIdentity(TEACHER_SUBJECT_ONLY, SCH_A, "TEACHER", "teacher", "token"),
            "leg-admin-b": VerifiedLegacyIdentity(ADMIN_B, SCH_B, "TEACHER_ADMIN", "admin", "token"),
        }
    )
    app = create_app(
        "development",
        config_overrides={
            "TESTING": True,
            "ERP_SECRET_KEY": "test-erp-secret-step11h-32bytes-key",
            "ERP_JWT_SECRET_KEY": "test-jwt-secret-step11h-32bytes-key",
            "ERP_AUTH_RATE_LIMIT_IP_MAX": 500,
        },
        load_dotenv_file=False,
        legacy_identity_provider=legacy_provider,
    )
    fake_db = _FakeTxDB()
    audit_repo = _FakeAuditRepo()
    att_repo = _InMemoryStudentAttendanceRepo()
    staff_dir = {
        (SCH_A, ADMIN_A): {"code": "ADM1", "name": "Admin A", "role": "TEACHER_ADMIN", "status": "active"},
        (SCH_A, TEACHER_ASSIGNED): {"code": "TCH1", "name": "Class Teacher", "role": "TEACHER", "status": "active"},
        (SCH_A, TEACHER_SUBJECT_ONLY): {"code": "TCH2", "name": "Subject Teacher", "role": "TEACHER", "status": "active"},
        (SCH_B, ADMIN_B): {"code": "ADMB", "name": "Admin B", "role": "TEACHER_ADMIN", "status": "active"},
    }
    dev_repo = _InMemoryMobileDeviceRepo(staff_dir)

    staff_rows = {
        ADMIN_A: ERPStaffRow(ADMIN_A, SCH_A, "ADM1", "admin_users", "Admin A", "TEACHER_ADMIN", None, None, "active", False, None),
        TEACHER_ASSIGNED: ERPStaffRow(TEACHER_ASSIGNED, SCH_A, "TCH1", "teachers", "Class Teacher", "TEACHER", None, None, "active", False, None),
        TEACHER_SUBJECT_ONLY: ERPStaffRow(TEACHER_SUBJECT_ONLY, SCH_A, "TCH2", "teachers", "Subject Teacher", "TEACHER", None, None, "active", False, None),
        ADMIN_B: ERPStaffRow(ADMIN_B, SCH_B, "ADMB", "admin_users", "Admin B", "TEACHER_ADMIN", None, None, "active", False, None),
    }
    school_rows = {
        SCH_A: ERPSchoolRow(SCH_A, "SCHA", "Alpha School", "ACTIVE", "APPROVED", None, None, None, None, False, None),
        SCH_B: ERPSchoolRow(SCH_B, "SCHB", "Beta School", "ACTIVE", "APPROVED", None, None, None, None, False, None),
    }

    class _StaffRepo:
        def get_by_id(self, cur, staff_id):
            return staff_rows.get(staff_id)

    class _SchoolRepo:
        def get_by_id(self, cur, school_id):
            return school_rows.get(school_id)

    class _RevokedRepo:
        def is_revoked(self, cur, jti):
            return False

    auth_svc = AuthenticationService(
        db=fake_db,
        token_service=app.extensions["token_service"],
        legacy_provider=legacy_provider,
        school_repo=_SchoolRepo(),
        staff_repo=_StaffRepo(),
        revoked_repo=_RevokedRepo(),
        audit_repo=audit_repo,
        mobile_device_repo=dev_repo,
    )
    mob_svc = MobileDeviceService(db=fake_db, repo=dev_repo, audit_repo=audit_repo)
    att_svc = StudentAttendanceService(db=fake_db, repo=att_repo, audit_repo=audit_repo)

    app.extensions["db"] = fake_db
    app.extensions["audit_repo"] = audit_repo
    app.extensions["entitlement_service"] = _FakeEntitlementService()
    app.extensions["auth_service"] = auth_svc
    app.extensions["mobile_device_service"] = mob_svc
    app.extensions["student_attendance_service"] = att_svc
    return app, dev_repo, att_repo, audit_repo


# ---------------------------------------------------------------------------
# 1. Staged Migration 021 SQL Guards & Migration Runner Gap / Pending-020 Check
# ---------------------------------------------------------------------------

def test_migration_021_proposal_sql_guards_and_rollback_locks_offline():
    proposals_dir = default_erp_database_dir() / "proposals"
    fwd_path = proposals_dir / "021_mobile_attendance_devices_and_transport_sync.sql"
    rb_path = proposals_dir / "021_mobile_attendance_devices_and_transport_sync_rollback.sql"

    assert fwd_path.is_file() and rb_path.is_file()
    # Active migrations directory still strictly has 001..019 (19 files)
    active_sql = sorted((default_erp_database_dir() / "migrations").glob("*.sql"))
    assert len(active_sql) == 19

    fwd = fwd_path.read_text(encoding="utf-8")
    rb = rb_path.read_text(encoding="utf-8")

    # Forward DDL safety checks
    assert "BEGIN;" in fwd and "COMMIT;" in fwd
    assert "ON DELETE SET NULL" not in fwd.upper()
    assert "REFERENCES student_fee_assignments(school_id, id) ON DELETE RESTRICT" in fwd
    assert "uq_sta_synced_fee_assignment" in fwd
    assert "uq_mad_one_approved_per_staff" in fwd
    assert "uq_mad_one_pending_per_staff" in fwd
    assert "erp_validate_transport_billing_link" in fwd
    assert "erp_validate_mobile_device_transition" in fwd
    assert "update student_transport_assignments" not in fwd.lower()
    assert "update fee_invoices" not in fwd.lower()

    # Guarded rollback safety checks (ACCESS EXCLUSIVE locks before count guards)
    assert "BEGIN;" in rb and "COMMIT;" in rb
    lock_pos = rb.index("LOCK TABLE student_transport_assignments IN ACCESS EXCLUSIVE MODE")
    dev_lock_pos = rb.index("LOCK TABLE mobile_attendance_devices IN ACCESS EXCLUSIVE MODE")
    nonce_lock_pos = rb.index("LOCK TABLE mobile_auth_nonces IN ACCESS EXCLUSIVE MODE")
    count_pos = rb.index("SELECT COUNT(*) FROM mobile_attendance_devices")
    assert lock_pos < count_pos and dev_lock_pos < count_pos and nonce_lock_pos < count_pos
    assert "SELECT COUNT(*) FROM mobile_auth_nonces" in rb
    assert "WHERE fee_head_id IS NOT NULL OR synced_fee_assignment_id IS NOT NULL" in rb


def test_migration_runner_numbering_gap_and_pending_020_compatibility(tmp_path: Path):
    erp_dir = default_erp_database_dir()
    staged_root = tmp_path / "erp_db_gap_test"
    shutil.copytree(erp_dir / "migrations", staged_root / "migrations")
    shutil.copy2(
        erp_dir / "proposals" / "021_mobile_attendance_devices_and_transport_sync.sql",
        staged_root / "migrations" / "021_mobile_attendance_devices_and_transport_sync.sql",
    )

    applied_rows: dict[str, tuple[str, str, str, int, datetime]] = {}
    executed_versions: list[str] = []

    class _MigCur:
        def __init__(self) -> None:
            self._one = None
            self._all = []

        def execute(self, sql: str, params: Any = None) -> None:
            norm = " ".join(sql.split())
            if "information_schema.tables" in norm and "erp_schema_migrations" in norm:
                self._one = (True,)
            elif "SELECT version, filename, checksum_sha256" in norm:
                self._all = [applied_rows[k] for k in sorted(applied_rows)]
            elif "INSERT INTO erp_schema_migrations" in norm:
                ver, fname, csum, ms = params
                applied_rows[ver] = (ver, fname, csum, ms, datetime.now(timezone.utc))
                executed_versions.append(ver)

        def fetchone(self):
            return self._one

        def fetchall(self):
            return self._all

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class _MigConn:
        def cursor(self):
            return _MigCur()

        def commit(self):
            return None

        def rollback(self):
            return None

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class _MigDB:
        @contextmanager
        def connection(self):
            yield _MigConn()

    mgr = MigrationManager(_MigDB(), erp_database_dir=staged_root)
    discovered = mgr._discover_migrations()
    versions = [d["version"] for d in discovered]
    assert versions[-2:] == ["019", "021"]

    # Apply 001..019 + 021 with 020 absent (numbering gap works cleanly)
    res1 = mgr.apply_all()
    assert len(res1["applied"]) == 20
    assert executed_versions[-2:] == ["019", "021"]
    assert mgr.verify()["verified"] is True

    # Now promote 020 after 021 was already applied -> 020 detected as PENDING while 021 stays APPLIED
    shutil.copy2(
        erp_dir / "proposals" / "020_school_branding_website_visibility.sql",
        staged_root / "migrations" / "020_school_branding_website_visibility.sql",
    )
    ver_info = mgr.verify()
    assert ver_info["verified"] is False
    assert ver_info["pending_files"] == ["020_school_branding_website_visibility.sql"]

    res2 = mgr.apply_all()
    assert [x["version"] for x in res2["applied"]] == ["020"]
    assert "021_mobile_attendance_devices_and_transport_sync.sql" in res2["skipped"]
    assert mgr.verify()["verified"] is True


# ---------------------------------------------------------------------------
# 2. Device Lifecycle, Self-Approval, Secret Redaction & Global Secret Removal
# ---------------------------------------------------------------------------

def test_global_secret_removed_and_device_lifecycle_end_to_end(caplog):
    caplog.set_level(logging.INFO, logger="erp_backend")
    cfg = load_config("development", overrides={"ERP_SECRET_KEY": "a" * 32, "ERP_JWT_SECRET_KEY": "b" * 32}, load_dotenv_file=False)
    assert not hasattr(cfg, "ERP_MOBILE_CLIENT_SECRET")
    assert "ERP_MOBILE_CLIENT_SECRET" not in cfg.to_sanitized_dict()

    app, dev_repo, att_repo, audit_repo = _build_step11h_app()
    client = app.test_client()

    # Standard legacy token exchanges work identically to pre-Step-11
    admin_std = client.post("/api/erp/auth/exchange", json={"legacy_token": "leg-admin-a"}).get_json()["data"]["access_token"]
    t1_std = client.post("/api/erp/auth/exchange", json={"legacy_token": "leg-teacher-1"}).get_json()["data"]["access_token"]

    # 1. Teacher registers pending mobile device
    r_reg = client.post(
        "/api/erp/mobile-devices/register",
        headers=_headers(t1_std),
        json={"registration_nonce": "reg-nonce-t1-0001", "device_label": "Redmi Note 13"},
    )
    assert r_reg.status_code == 201
    reg_data = r_reg.get_json()["data"]
    dev_id = reg_data["device"]["id"]
    claim_tok = reg_data["claim_token"]
    assert reg_data["device"]["status"] == "PENDING"
    assert "claim_token_sha256" not in reg_data["device"]
    assert "credential_sha256" not in reg_data["device"]

    # Pending device CANNOT claim credential before admin approval
    r_premature_claim = client.post(
        f"/api/erp/mobile-devices/{dev_id}/claim-credential",
        headers=_headers(t1_std),
        json={"claim_token": claim_tok, "claim_nonce": "claim-nonce-premature-1"},
    )
    assert r_premature_claim.status_code == 403
    assert r_premature_claim.get_json()["error"]["code"] == "MOBILE_DEVICE_NOT_APPROVED"

    # Teacher CANNOT list or approve devices
    assert client.get("/api/erp/mobile-devices", headers=_headers(t1_std)).status_code == 403
    assert client.post(f"/api/erp/mobile-devices/{dev_id}/approve", headers=_headers(t1_std)).status_code == 403

    # 2. Admin lists pending devices (no secrets exposed) & approves from desktop STANDARD session
    r_list = client.get("/api/erp/mobile-devices?status=PENDING", headers=_headers(admin_std))
    assert r_list.status_code == 200
    listed_str = json.dumps(r_list.get_json())
    assert claim_tok not in listed_str and "sha256" not in listed_str

    r_app = client.post(f"/api/erp/mobile-devices/{dev_id}/approve", headers=_headers(admin_std))
    assert r_app.status_code == 200
    assert r_app.get_json()["data"]["device"]["status"] == "APPROVED"
    assert claim_tok not in json.dumps(r_app.get_json())

    # 3. Teacher claims opaque high-entropy credential once; replay of claim token fails 409
    r_claim = client.post(
        f"/api/erp/mobile-devices/{dev_id}/claim-credential",
        headers=_headers(t1_std),
        json={"claim_token": claim_tok, "claim_nonce": "claim-nonce-valid-001"},
    )
    assert r_claim.status_code == 200
    dev_cred = r_claim.get_json()["data"]["device_credential"]
    assert len(dev_cred) >= 48
    assert dev_repo.devices[dev_id].credential_sha256 != dev_cred
    assert dev_repo.devices[dev_id].claim_token_sha256 is None

    r_reclaim = client.post(
        f"/api/erp/mobile-devices/{dev_id}/claim-credential",
        headers=_headers(t1_std),
        json={"claim_token": claim_tok, "claim_nonce": "claim-nonce-second-002"},
    )
    assert r_reclaim.status_code == 409
    assert r_reclaim.get_json()["error"]["code"] == "CREDENTIAL_ALREADY_CLAIMED"

    # Registering a second device while APPROVED exists fails 409 (one active device per staff member)
    r_dup_dev = client.post(
        "/api/erp/mobile-devices/register",
        headers=_headers(t1_std),
        json={"registration_nonce": "reg-nonce-t1-0002", "device_label": "Second Phone"},
    )
    assert r_dup_dev.status_code == 409
    assert r_dup_dev.get_json()["error"]["code"] == "ACTIVE_DEVICE_ALREADY_EXISTS"

    # 4. Teacher Admin self-registers AND self-approves via authenticated desktop STANDARD session
    r_adm_reg = client.post(
        "/api/erp/mobile-devices/register",
        headers=_headers(admin_std),
        json={"registration_nonce": "reg-nonce-admin-001", "device_label": "Principal Pixel"},
    )
    assert r_adm_reg.status_code == 201
    adm_dev_id = r_adm_reg.get_json()["data"]["device"]["id"]
    adm_claim_tok = r_adm_reg.get_json()["data"]["claim_token"]

    r_adm_app = client.post(f"/api/erp/mobile-devices/{adm_dev_id}/approve", headers=_headers(admin_std))
    assert r_adm_app.status_code == 200
    assert r_adm_app.get_json()["data"]["device"]["status"] == "APPROVED"

    r_adm_claim = client.post(
        f"/api/erp/mobile-devices/{adm_dev_id}/claim-credential",
        headers=_headers(admin_std),
        json={"claim_token": adm_claim_tok, "claim_nonce": "claim-nonce-admin-001"},
    )
    assert r_adm_claim.status_code == 200
    adm_cred = r_adm_claim.get_json()["data"]["device_credential"]

    # Admin MOBILE session CANNOT approve devices (desktop STANDARD session required)
    adm_mob = client.post(
        "/api/erp/auth/exchange",
        json={
            "legacy_token": "leg-admin-a",
            "session_channel": "MOBILE",
            "device_id": adm_dev_id,
            "device_credential": adm_cred,
            "exchange_nonce": "exch-admin-mob-001",
        },
    ).get_json()["data"]["access_token"]

    r_t2_std = client.post("/api/erp/auth/exchange", json={"legacy_token": "leg-teacher-2"}).get_json()["data"]["access_token"]
    t2_dev_id = client.post(
        "/api/erp/mobile-devices/register",
        headers=_headers(r_t2_std),
        json={"registration_nonce": "reg-nonce-t2-001"},
    ).get_json()["data"]["device"]["id"]

    r_mob_approve_blocked = client.post(f"/api/erp/mobile-devices/{t2_dev_id}/approve", headers=_headers(adm_mob))
    assert r_mob_approve_blocked.status_code == 403
    assert r_mob_approve_blocked.get_json()["error"]["code"] == "DESKTOP_STANDARD_SESSION_REQUIRED"

    # Zero plaintext credentials or claim tokens in logs or audit records
    all_logs = "\n".join(r.getMessage() for r in caplog.records) + json.dumps(audit_repo.events, default=str)
    assert dev_cred not in all_logs
    assert claim_tok not in all_logs
    assert adm_cred not in all_logs


# ---------------------------------------------------------------------------
# 3. Replay Protection, Expired Pending Replacement, Cross-Tenant/Teacher & Immediate Revocation
# ---------------------------------------------------------------------------

def test_replay_protection_expired_pending_cross_binding_and_immediate_revocation():
    app, dev_repo, att_repo, _ = _build_step11h_app()
    client = app.test_client()
    today_iso = school_local_today().isoformat()

    admin_a_std = client.post("/api/erp/auth/exchange", json={"legacy_token": "leg-admin-a"}).get_json()["data"]["access_token"]
    admin_b_std = client.post("/api/erp/auth/exchange", json={"legacy_token": "leg-admin-b"}).get_json()["data"]["access_token"]
    t1_std = client.post("/api/erp/auth/exchange", json={"legacy_token": "leg-teacher-1"}).get_json()["data"]["access_token"]
    t2_std = client.post("/api/erp/auth/exchange", json={"legacy_token": "leg-teacher-2"}).get_json()["data"]["access_token"]

    # Seed 250 expired nonces -> verify bounded cleanup removes at most 200 in one consume_nonce call
    past = datetime.now(timezone.utc) - timedelta(minutes=10)
    for i in range(250):
        dev_repo.nonces[(SCH_A, "TOKEN_EXCHANGE", f"expired-{i:04d}")] = past

    # Registration nonce replay blocked + expired pending replacement works cleanly
    r_p1 = client.post(
        "/api/erp/mobile-devices/register",
        headers=_headers(t2_std),
        json={"registration_nonce": "unique-reg-nonce-1"},
    )
    assert r_p1.status_code == 201
    assert len(dev_repo.nonces) == 51  # 250 - 200 bounded cleanup + 1 inserted
    p1_id = r_p1.get_json()["data"]["device"]["id"]

    r_replay_reg = client.post(
        "/api/erp/mobile-devices/register",
        headers=_headers(t2_std),
        json={"registration_nonce": "unique-reg-nonce-1"},
    )
    assert r_replay_reg.status_code == 409
    assert r_replay_reg.get_json()["error"]["code"] == "NONCE_REPLAY_DETECTED"

    # Unexpired pending blocks duplicate pending registration
    r_unexpired_dup = client.post(
        "/api/erp/mobile-devices/register",
        headers=_headers(t2_std),
        json={"registration_nonce": "unique-reg-nonce-2"},
    )
    assert r_unexpired_dup.status_code == 409
    assert r_unexpired_dup.get_json()["error"]["code"] == "PENDING_DEVICE_ALREADY_EXISTS"

    # Expire p1 -> safe replacement transitions p1 to REVOKED (EXPIRED_PENDING_SUPERSEDED) and creates p2
    old_p1 = dev_repo.devices[p1_id]
    dev_repo.devices[p1_id] = MobileDeviceRow(**{**old_p1.__dict__, "claim_expires_at": past})
    r_p2 = client.post(
        "/api/erp/mobile-devices/register",
        headers=_headers(t2_std),
        json={"registration_nonce": "unique-reg-nonce-3"},
    )
    assert r_p2.status_code == 201
    assert dev_repo.devices[p1_id].status == "REVOKED"
    assert dev_repo.devices[p1_id].revoke_reason == "EXPIRED_PENDING_SUPERSEDED"

    # Provision active approved claimed device for Teacher 1 in School A
    reg1 = client.post(
        "/api/erp/mobile-devices/register",
        headers=_headers(t1_std),
        json={"registration_nonce": "t1-reg-nonce-100"},
    ).get_json()["data"]
    d1_id, d1_claim = reg1["device"]["id"], reg1["claim_token"]

    # Cross-school admin B CANNOT approve or view School A's device
    assert client.post(f"/api/erp/mobile-devices/{d1_id}/approve", headers=_headers(admin_b_std)).status_code == 404
    assert client.post(f"/api/erp/mobile-devices/{d1_id}/approve", headers=_headers(admin_a_std)).status_code == 200

    # Cross-teacher claim rejected (Teacher 2 trying to claim Teacher 1's device)
    r_cross_claim = client.post(
        f"/api/erp/mobile-devices/{d1_id}/claim-credential",
        headers=_headers(t2_std),
        json={"claim_token": d1_claim, "claim_nonce": "t2-steal-claim-1"},
    )
    assert r_cross_claim.status_code == 403
    assert r_cross_claim.get_json()["error"]["code"] == "MOBILE_DEVICE_UNAUTHORIZED"

    d1_cred = client.post(
        f"/api/erp/mobile-devices/{d1_id}/claim-credential",
        headers=_headers(t1_std),
        json={"claim_token": d1_claim, "claim_nonce": "t1-good-claim-1"},
    ).get_json()["data"]["device_credential"]

    # Cross-teacher exchange rejected (Teacher 2 using Teacher 1's device_id + credential)
    r_cross_teacher_exch = client.post(
        "/api/erp/auth/exchange",
        json={
            "legacy_token": "leg-teacher-2",
            "session_channel": "MOBILE",
            "device_id": d1_id,
            "device_credential": d1_cred,
            "exchange_nonce": "cross-teacher-exch-1",
        },
    )
    assert r_cross_teacher_exch.status_code == 403
    assert r_cross_teacher_exch.get_json()["error"]["code"] == "MOBILE_DEVICE_STAFF_MISMATCH"

    # Cross-school exchange rejected (School B admin using School A device_id + credential)
    r_cross_school_exch = client.post(
        "/api/erp/auth/exchange",
        json={
            "legacy_token": "leg-admin-b",
            "session_channel": "MOBILE",
            "device_id": d1_id,
            "device_credential": d1_cred,
            "exchange_nonce": "cross-school-exch-1",
        },
    )
    assert r_cross_school_exch.status_code == 403
    assert r_cross_school_exch.get_json()["error"]["code"] == "MOBILE_DEVICE_UNAUTHORIZED"

    # Valid Teacher 1 MOBILE exchange issues 15-min (900s) device-bound token
    r_mob_ok = client.post(
        "/api/erp/auth/exchange",
        json={
            "legacy_token": "leg-teacher-1",
            "session_channel": "MOBILE",
            "device_id": d1_id,
            "device_credential": d1_cred,
            "exchange_nonce": "t1-valid-exch-001",
        },
    )
    assert r_mob_ok.status_code == 200
    assert r_mob_ok.get_json()["data"]["expires_in"] == 900
    t1_mob_tok = r_mob_ok.get_json()["data"]["access_token"]

    # Attendance mark works while device is APPROVED
    r_mark1 = client.post(
        "/api/erp/student-attendance/mark",
        headers=_headers(t1_mob_tok),
        json={
            "class_id": CLS_5,
            "section_id": SEC_A,
            "attendance_date": today_iso,
            "records": [{"student_id": STU_1, "status": "PRESENT"}],
        },
    )
    assert r_mark1.status_code == 201

    # Admin revokes device -> existing unexpired 15-min MOBILE JWT immediately loses attendance write access!
    r_rev = client.post(
        f"/api/erp/mobile-devices/{d1_id}/revoke",
        headers=_headers(admin_a_std),
        json={"reason": "Phone reported lost by teacher"},
    )
    assert r_rev.status_code == 200
    assert r_rev.get_json()["data"]["device"]["status"] == "REVOKED"

    r_mark_after_revoke = client.post(
        "/api/erp/student-attendance/mark",
        headers=_headers(t1_mob_tok),
        json={
            "class_id": CLS_5,
            "section_id": SEC_A,
            "attendance_date": today_iso,
            "allow_same_day_update": True,
            "records": [{"student_id": STU_1, "status": "ABSENT"}],
        },
    )
    assert r_mark_after_revoke.status_code == 403
    assert r_mark_after_revoke.get_json()["error"]["code"] == "MOBILE_DEVICE_REVOKED"


# ---------------------------------------------------------------------------
# 4. Ownership-Scoped Transport Billing Sync, Multiple Heads, Exemptions & Invoice Safety
# ---------------------------------------------------------------------------

class _SQLSimTransportCursor:
    """Deterministic SQL simulator exercising TransportRepository.sync_transport_billing_assignment directly."""

    def __init__(self) -> None:
        self.fee_heads: dict[str, dict[str, Any]] = {
            HEAD_BUS: {"id": HEAD_BUS, "school_id": SCH_A, "head_code": "TRN-BUS", "name": "Bus Fee", "category": "TRANSPORT", "is_active": True},
            HEAD_VAN: {"id": HEAD_VAN, "school_id": SCH_A, "head_code": "TRN-VAN", "name": "Van Fee", "category": "TRANSPORT", "is_active": True},
            HEAD_TUITION: {"id": HEAD_TUITION, "school_id": SCH_A, "head_code": "TUI-01", "name": "Tuition", "category": "TUITION", "is_active": True},
        }
        self.sfa: dict[str, dict[str, Any]] = {}
        self.sta_links: dict[str, tuple[str | None, str | None]] = {ASGN_1: (None, None)}
        self.issued_invoices = [
            {"id": "inv-001", "student_id": STU_1, "total_amount": "4500.00", "status": "ISSUED", "items": [{"fee_head_id": HEAD_BUS, "amount": "1500.00"}]}
        ]
        self._one = None
        self._all = []
        self._seq = 0

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        norm = " ".join(sql.split())
        self._one = None
        self._all = []

        if "FROM fee_heads" in norm and "AND id = %s" in norm:
            sch, hid = params
            h = self.fee_heads.get(hid)
            if h and h["school_id"] == sch and h["category"] == "TRANSPORT" and h["is_active"]:
                self._one = (h["id"], h["head_code"], h["name"])
        elif "FROM fee_heads" in norm:
            (sch,) = params
            matches = [
                (h["id"], h["head_code"], h["name"])
                for h in self.fee_heads.values()
                if h["school_id"] == sch and h["category"] == "TRANSPORT" and h["is_active"]
            ]
            self._all = matches
        elif norm.startswith("UPDATE student_transport_assignments SET synced_fee_assignment_id = NULL"):
            sch, aid = params
            old_fh, _ = self.sta_links[aid]
            self.sta_links[aid] = (old_fh, None)
        elif norm.startswith("UPDATE student_transport_assignments SET fee_head_id = %s, synced_fee_assignment_id = NULL"):
            fh, sch, aid = params
            self.sta_links[aid] = (fh, None)
        elif norm.startswith("UPDATE student_transport_assignments SET fee_head_id = %s, synced_fee_assignment_id = %s"):
            fh, sfa_id, sch, aid = params
            self.sta_links[aid] = (fh, sfa_id)
        elif norm.startswith("UPDATE student_fee_assignments SET is_active = FALSE"):
            actor_id, sch, sfa_id, stu_id, ay_id = params
            row = self.sfa.get(sfa_id)
            if row and row["school_id"] == sch and row["student_id"] == stu_id and row["academic_year_id"] == ay_id and not row["is_exempt"] and row["is_active"]:
                row["is_active"] = False
                row["ended_by"] = actor_id
        elif "SELECT id::text, assignment_type, is_exempt FROM student_fee_assignments" in norm:
            sch, stu_id, ay_id, fh_id = params
            for r in self.sfa.values():
                if r["school_id"] == sch and r["student_id"] == stu_id and r["academic_year_id"] == ay_id and r["fee_head_id"] == fh_id and r["is_active"]:
                    self._one = (r["id"], r["assignment_type"], r["is_exempt"])
                    break
        elif "FROM student_enrollments" in norm:
            self._one = ("enr-001",)
        elif norm.startswith("INSERT INTO student_fee_assignments"):
            sch, stu_id, ay_id, enr_id, fh_id, amt, eff_from, eff_to, reason, actor_id = params
            # Enforce Migration 017 trigger rule: no two active rows on same (school, student, year, fee_head)
            for r in self.sfa.values():
                if r["school_id"] == sch and r["student_id"] == stu_id and r["academic_year_id"] == ay_id and r["fee_head_id"] == fh_id and r["is_active"]:
                    raise RuntimeError("OVERLAPPING_STUDENT_FEE_ASSIGNMENT")
            self._seq += 1
            new_id = f"sfa-{self._seq:04d}"
            self.sfa[new_id] = {
                "id": new_id,
                "school_id": sch,
                "student_id": stu_id,
                "academic_year_id": ay_id,
                "fee_head_id": fh_id,
                "assignment_type": "OVERRIDE",
                "override_amount": f"{amt:.2f}",
                "is_exempt": False,
                "is_active": True,
            }
            self._one = (new_id,)
        elif "fee_invoices" in norm or "fee_invoice_items" in norm:
            raise AssertionError("Transport sync must NEVER touch fee_invoices or fee_invoice_items")

    def fetchone(self):
        return self._one

    def fetchall(self):
        return self._all


def _make_sta_row(*, fee: str = "1800.00", status: str = "ACTIVE", fee_head_id=None, synced_sfa_id=None) -> StudentTransportAssignmentRow:
    return StudentTransportAssignmentRow(
        id=ASGN_1,
        school_id=SCH_A,
        student_id=STU_1,
        student_code="STU-001",
        student_name="Aarav Sharma",
        academic_year_id=AY_CURR,
        academic_year_code="2026-27",
        route_id=ROUTE_1,
        route_code="RTE-0001",
        route_name="Route 1",
        route_default_fee=Decimal(fee),
        stop_id=None,
        stop_name=None,
        stop_monthly_fee=None,
        pickup_required=True,
        drop_required=True,
        custom_monthly_fee=None,
        effective_monthly_fee=Decimal(fee),
        effective_from=date(2026, 7, 1),
        effective_to=None,
        status=status,
        fee_head_id=fee_head_id,
        synced_fee_assignment_id=synced_sfa_id,
        created_at=None,
        updated_at=None,
    )


def test_transport_billing_ownership_multiple_heads_exemptions_and_invoice_safety():
    repo = TransportRepository()
    cur = _SQLSimTransportCursor()
    invoice_baseline = copy.deepcopy(cur.issued_invoices)

    # Seed unrelated active fee assignments on TRN-VAN and TUITION
    cur.sfa["manual-van"] = {
        "id": "manual-van",
        "school_id": SCH_A,
        "student_id": STU_1,
        "academic_year_id": AY_CURR,
        "fee_head_id": HEAD_VAN,
        "assignment_type": "OPT_IN",
        "override_amount": None,
        "is_exempt": False,
        "is_active": True,
    }
    cur.sfa["manual-tuition"] = {
        "id": "manual-tuition",
        "school_id": SCH_A,
        "student_id": STU_1,
        "academic_year_id": AY_CURR,
        "fee_head_id": HEAD_TUITION,
        "assignment_type": "OVERRIDE",
        "override_amount": "3000.00",
        "is_exempt": False,
        "is_active": True,
    }

    # 1. With 2 active TRANSPORT heads (TRN-BUS, TRN-VAN), omitting fee_head_id fails closed 400
    with pytest.raises(ValidationError) as exc_ambig:
        repo.sync_transport_billing_assignment(
            cur,
            school_id=SCH_A,
            assignment=_make_sta_row(),
            actor_id=ADMIN_A,
            fee_head_id=None,
        )
    assert exc_ambig.value.error_code == "AMBIGUOUS_TRANSPORT_FEE_HEAD"

    # 2. Explicit fee_head_id=HEAD_BUS creates transport-owned OVERRIDE without touching HEAD_VAN or HEAD_TUITION
    res1 = repo.sync_transport_billing_assignment(
        cur,
        school_id=SCH_A,
        assignment=_make_sta_row(fee="1800.00"),
        actor_id=ADMIN_A,
        fee_head_id=HEAD_BUS,
    )
    assert res1["synced"] is True and res1["action"] == "UPSERTED_OVERRIDE"
    owned_sfa_1 = res1["student_fee_assignment_id"]
    assert cur.sta_links[ASGN_1] == (HEAD_BUS, owned_sfa_1)
    assert cur.sfa["manual-van"]["is_active"] is True
    assert cur.sfa["manual-tuition"]["is_active"] is True

    # 3. Updating fee on same transport assignment deactivates ONLY owned_sfa_1 and links owned_sfa_2
    res2 = repo.sync_transport_billing_assignment(
        cur,
        school_id=SCH_A,
        assignment=_make_sta_row(fee="2100.00", fee_head_id=HEAD_BUS, synced_sfa_id=owned_sfa_1),
        actor_id=ADMIN_A,
    )
    assert res2["synced"] is True and res2["override_amount"] == "2100.00"
    owned_sfa_2 = res2["student_fee_assignment_id"]
    assert cur.sfa[owned_sfa_1]["is_active"] is False
    assert cur.sfa[owned_sfa_2]["is_active"] is True
    assert cur.sfa["manual-van"]["is_active"] is True

    # 4. Pausing transport assignment deactivates owned_sfa_2 while keeping manual-van active
    res_pause = repo.sync_transport_billing_assignment(
        cur,
        school_id=SCH_A,
        assignment=_make_sta_row(fee="2100.00", status="PAUSED", fee_head_id=HEAD_BUS, synced_sfa_id=owned_sfa_2),
        actor_id=ADMIN_A,
    )
    assert res_pause["action"] == "DEACTIVATED"
    assert cur.sfa[owned_sfa_2]["is_active"] is False
    assert cur.sta_links[ASGN_1] == (HEAD_BUS, None)
    assert cur.sfa["manual-van"]["is_active"] is True

    # 5. Manual EXEMPT assignment on HEAD_BUS is preserved untouched (no overwrite, no duplicate active row)
    cur.sfa["manual-exempt-bus"] = {
        "id": "manual-exempt-bus",
        "school_id": SCH_A,
        "student_id": STU_1,
        "academic_year_id": AY_CURR,
        "fee_head_id": HEAD_BUS,
        "assignment_type": "EXEMPT",
        "override_amount": None,
        "is_exempt": True,
        "is_active": True,
    }
    res_exempt = repo.sync_transport_billing_assignment(
        cur,
        school_id=SCH_A,
        assignment=_make_sta_row(fee="2100.00", status="ACTIVE", fee_head_id=HEAD_BUS, synced_sfa_id=None),
        actor_id=ADMIN_A,
    )
    assert res_exempt["synced"] is False
    assert res_exempt["reason"] == "MANUAL_EXEMPTION_PRESERVED"
    assert res_exempt["preserved_fee_assignment_id"] == "manual-exempt-bus"
    assert cur.sfa["manual-exempt-bus"]["is_active"] is True
    assert cur.sta_links[ASGN_1] == (HEAD_BUS, None)

    # 6. Manual OVERRIDE / OPT_IN on HEAD_BUS is also preserved without silent overwrite
    cur.sfa["manual-exempt-bus"]["is_active"] = False
    cur.sfa["manual-override-bus"] = {
        "id": "manual-override-bus",
        "school_id": SCH_A,
        "student_id": STU_1,
        "academic_year_id": AY_CURR,
        "fee_head_id": HEAD_BUS,
        "assignment_type": "OVERRIDE",
        "override_amount": "900.00",
        "is_exempt": False,
        "is_active": True,
    }
    res_manual_ovr = repo.sync_transport_billing_assignment(
        cur,
        school_id=SCH_A,
        assignment=_make_sta_row(fee="2100.00", status="ACTIVE", fee_head_id=HEAD_BUS, synced_sfa_id=None),
        actor_id=ADMIN_A,
    )
    assert res_manual_ovr["synced"] is False
    assert res_manual_ovr["reason"] == "MANUAL_FEE_ASSIGNMENT_PRESERVED"
    assert cur.sfa["manual-override-bus"]["is_active"] is True
    assert cur.sfa["manual-override-bus"]["override_amount"] == "900.00"

    # Issued invoices & items completely untouched
    assert cur.issued_invoices == invoice_baseline


def test_mobile_device_repository_uses_valid_base_repository_methods():
    executed: list[str] = []

    class _Cur:
        def execute(self, sql, params=()):
            executed.append(sql)

        def fetchone(self):
            return None

        def fetchall(self):
            return []

    repo = MobileDeviceRepository()
    c = _Cur()
    assert repo.consume_nonce(c, school_id=SCH_A, purpose="TOKEN_EXCHANGE", nonce_sha256="a" * 64, staff_id=TEACHER_ASSIGNED) is False
    assert repo.get_by_id(c, SCH_A, "d1") is None
    assert repo.list_devices(c, school_id=SCH_A) == []
    assert repo.is_active_claimed_approved_device(c, school_id=SCH_A, staff_id=TEACHER_ASSIGNED, device_id="d1") is False
    assert len(executed) == 5


def test_step11h_live_postgres_migration_021_and_triggers_configured_online():
    pytest.skip("Deferred: Migration 021 is staged in erp_database/proposals/ and live PostgreSQL validation is deferred.")
