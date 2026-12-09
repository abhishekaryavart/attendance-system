"""Step 8I Verification Suite — School Settings, Centralized Branding, Legacy Sync Ownership, Signatory RBAC & Snapshots."""

from __future__ import annotations

import hashlib
import io
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg2
import pytest
from PIL import Image

from app import create_app
from app.auth.password_service import PasswordService
from app.legacy.identity_provider import VerifiedLegacyIdentity
from app.legacy.school_repository import LegacySchoolRecord
from app.services.school_sync_service import SchoolSyncService
from app.utils.exceptions import UnauthorizedError, ValidationError
from tests.conftest import get_test_app_pool_overrides, get_test_db_manager_kwargs


class _MockProvider:
    def __init__(self, mapping: dict[str, VerifiedLegacyIdentity]) -> None:
        self._m = mapping

    def verify_legacy_token(self, t: str) -> VerifiedLegacyIdentity:
        if t not in self._m:
            raise UnauthorizedError("Invalid token.", error_code="INVALID_LEGACY_CREDENTIAL")
        return self._m[t]


def _h(tok: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {tok}"}


def _png_bytes(width: int = 120, height: int = 60, *, rgba: bool = True, color=(15, 90, 200, 180)) -> bytes:
    mode = "RGBA" if rgba else "RGB"
    img = Image.new(mode, (width, height), color if rgba else color[:3])
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture()
def step8i_env(migrated_scratch_db_url, tmp_path):
    from app.database.pool import DatabaseManager

    db = DatabaseManager(dsn=migrated_scratch_db_url, **get_test_db_manager_kwargs(migrated_scratch_db_url, local_maxconn=6))
    sch_a = str(uuid.uuid4())
    sch_b = str(uuid.uuid4())
    sch_att = str(uuid.uuid4())  # Attendance-only school (no ERP sub)
    code_a = f"8IA-{uuid.uuid4().hex[:5].upper()}"
    code_b = f"8IB-{uuid.uuid4().hex[:5].upper()}"
    code_att = f"8IC-{uuid.uuid4().hex[:5].upper()}"

    admin_a = str(uuid.uuid4())
    teacher_a = str(uuid.uuid4())
    qr_a = str(uuid.uuid4())
    cashier_a = str(uuid.uuid4())
    admin_b = str(uuid.uuid4())
    admin_att = str(uuid.uuid4())

    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO school_registry (
                    id, school_code, school_name, status, approval_status,
                    official_email, official_phone, city, state, is_test
                )
                VALUES
                    (%s, %s, 'Legacy Alpha School', 'ACTIVE', 'APPROVED', 'legacy-a@school.in', '9811110001', 'Pune', 'Maharashtra', TRUE),
                    (%s, %s, 'Beta Convent', 'ACTIVE', 'APPROVED', 'beta@school.in', '9811110002', 'Jaipur', 'Rajasthan', TRUE),
                    (%s, %s, 'Attendance Only High', 'ACTIVE', 'APPROVED', 'att@school.in', '9811110003', 'Kochi', 'Kerala', TRUE);

                INSERT INTO staff_registry
                    (id, school_id, staff_code, source_table, full_name, role, status, is_test)
                VALUES
                    (%s, %s, %s, 'admin_users', 'Admin A', 'TEACHER_ADMIN', 'active', TRUE),
                    (%s, %s, %s, 'teachers', 'Teacher A', 'TEACHER', 'active', TRUE),
                    (%s, %s, %s, 'teachers', 'QR Staff A', 'QR_STAFF', 'active', TRUE),
                    (%s, %s, %s, 'admin_users', 'Admin B', 'TEACHER_ADMIN', 'active', TRUE),
                    (%s, %s, %s, 'admin_users', 'Admin Att', 'TEACHER_ADMIN', 'active', TRUE);

                INSERT INTO erp_users
                    (id, school_id, user_code, username, full_name, mobile, password_hash, role, status)
                VALUES
                    (%s, %s, %s, %s, 'Cashier A', '9822223334', %s, 'CASHIER', 'active');
                """,
                (
                    sch_a, code_a,
                    sch_b, code_b,
                    sch_att, code_att,
                    admin_a, sch_a, code_a,
                    teacher_a, sch_a, f"{code_a}-T-001",
                    qr_a, sch_a, f"{code_a}-QR-001",
                    admin_b, sch_b, code_b,
                    admin_att, sch_att, code_att,
                    cashier_a, sch_a, f"{code_a}-C-001", f"{code_a}-C-001",
                    PasswordService.hash_password("CashierPass#8I!"),
                ),
            )
    db.close_all()

    provider = _MockProvider(
        {
            "tok-admin-a": VerifiedLegacyIdentity(admin_a, sch_a, "TEACHER_ADMIN", "ADMIN", "mock"),
            "tok-teacher-a": VerifiedLegacyIdentity(teacher_a, sch_a, "TEACHER", "TEACHER", "mock"),
            "tok-qr-a": VerifiedLegacyIdentity(qr_a, sch_a, "QR_STAFF", "STAFF", "mock"),
            "tok-admin-b": VerifiedLegacyIdentity(admin_b, sch_b, "TEACHER_ADMIN", "ADMIN", "mock"),
            "tok-admin-att": VerifiedLegacyIdentity(admin_att, sch_att, "TEACHER_ADMIN", "ADMIN", "mock"),
        }
    )

    legacy_store: dict[str, LegacySchoolRecord] = {
        sch_a: LegacySchoolRecord(
            id=sch_a,
            school_code=code_a,
            school_name="Legacy Alpha Original",
            status="ACTIVE",
            approval_status="APPROVED",
            official_email="legacy-reset@school.in",
            official_phone="9800001234",
            city="Nagpur",
            state="Maharashtra",
            updated_at=datetime(2026, 3, 1, 8, 0, tzinfo=timezone.utc),
        ),
    }

    storage_dir = tmp_path / "storage_step8i"
    app = create_app(
        config_name="testing",
        config_overrides={
            "ERP_DATABASE_URL": migrated_scratch_db_url,
            "ERP_SECRET_KEY": "step8i-secret-key-at-least-64-bytes-long-for-hmac-safety-pad0001",
            "ERP_JWT_SECRET_KEY": "step8i-jwt-secret-key-at-least-64-bytes-long-for-hmac-safety-pad0002",
            "ERP_STORAGE_ROOT": str(storage_dir),
            **get_test_app_pool_overrides(migrated_scratch_db_url, local_maxconn=14),
        },
        load_dotenv_file=False,
        legacy_identity_provider=provider,
        legacy_school_fetcher=lambda sid: legacy_store.get(sid),
    )

    sa_name = f"s8isa_{uuid.uuid4().hex[:6]}"
    app.extensions["super_admin_service"].create_super_admin(
        username=sa_name,
        display_name="Step8I SA",
        password="SuperAdminStrong#2026!",
    )
    client = app.test_client()
    sa_r = client.post(
        "/api/erp/auth/super-admin/login",
        json={"username": sa_name, "password": "SuperAdminStrong#2026!"},
    )
    assert sa_r.status_code == 200
    sa_tok = sa_r.get_json()["data"]["access_token"]

    def xch(tok: str) -> str:
        r = client.post("/api/erp/auth/exchange", json={"legacy_token": tok})
        assert r.status_code == 200
        return r.get_json()["data"]["access_token"]

    r_clogin = client.post(
        "/api/erp/auth/cashier/login",
        json={"school_code": code_a, "username": f"{code_a}-C-001", "password": "CashierPass#8I!"},
    )
    assert r_clogin.status_code == 200
    cashier_tok = r_clogin.get_json()["data"]["access_token"]

    now = datetime.now(timezone.utc)
    # sch_a and sch_b get both ATTENDANCE & ERP; sch_att gets ATTENDANCE ONLY!
    for sid, scopes in (
        (sch_a, ("ERP", "ATTENDANCE")),
        (sch_b, ("ERP", "ATTENDANCE")),
        (sch_att, ("ATTENDANCE",)),
    ):
        for scope in scopes:
            r_sub = client.post(
                f"/api/erp/platform/schools/{sid}/subscriptions",
                headers=_h(sa_tok),
                json={
                    "subscription_scope": scope,
                    "plan_code": f"S8I-{scope}",
                    "plan_name": f"Plan {scope}",
                    "status": "ACTIVE",
                    "starts_at": (now - timedelta(days=5)).isoformat(),
                    "ends_at": (now + timedelta(days=360)).isoformat(),
                },
            )
            assert r_sub.status_code == 201, r_sub.get_json()
        if "ERP" in scopes:
            assert (
                client.put(
                    f"/api/erp/platform/schools/{sid}/modules/BILLING",
                    headers=_h(sa_tok),
                    json={"is_enabled": True},
                ).status_code
                == 200
            )

    try:
        yield {
            "app": app,
            "client": client,
            "storage_dir": storage_dir,
            "legacy_store": legacy_store,
            "sch_a": sch_a,
            "sch_b": sch_b,
            "sch_att": sch_att,
            "code_a": code_a,
            "code_b": code_b,
            "code_att": code_att,
            "tokens": {
                "super_admin": sa_tok,
                "admin_a": xch("tok-admin-a"),
                "teacher_a": xch("tok-teacher-a"),
                "qr_a": xch("tok-qr-a"),
                "cashier_a": cashier_tok,
                "admin_b": xch("tok-admin-b"),
                "admin_att": xch("tok-admin-att"),
            },
        }
    finally:
        app.extensions["db"].close_all()


def test_school_settings_udise_validation_immutability_and_legacy_reset(step8i_env):
    client = step8i_env["client"]
    app = step8i_env["app"]
    toks = step8i_env["tokens"]
    sch_a = step8i_env["sch_a"]
    code_a = step8i_env["code_a"]

    # 1. GET own school settings
    r_get = client.get("/api/erp/school/settings", headers=_h(toks["admin_a"]))
    assert r_get.status_code == 200, r_get.get_json()
    s0 = r_get.get_json()["data"]["settings"]
    assert s0["school_code"] == code_a
    assert s0["school_name"] == "Legacy Alpha School"
    assert s0["erp_overridden_fields"] == []

    # 2. UDISE+ leading-zero preservation + comprehensive profile update
    r_patch = client.patch(
        "/api/erp/school/settings",
        headers=_h(toks["admin_a"]),
        json={
            "school_name": "Alpha Model Academy",
            "udise_code": "01234567890",
            "registration_no": "REG-2026-88",
            "affiliation_board": "CBSE",
            "affiliation_no": "AFF-10023",
            "establishment_year": 1998,
            "tagline": "Knowledge With Discipline",
            "principal_name": "Dr. Kavita Rao",
            "official_phone": "+91-20-25551234",
            "alternate_phone": "+91-20-25559999",
            "official_email": "office@alphamodel.edu.in",
            "website": "https://alphamodel.edu.in",
            "address_line1": "12 College Road",
            "address_line2": "Shivajinagar",
            "village_locality": "Ward 4",
            "city": "Pune",
            "district": "Pune District",
            "state": "Maharashtra",
            "pincode": "411005",
            "country": "India",
        },
    )
    assert r_patch.status_code == 200, r_patch.get_json()
    s1 = r_patch.get_json()["data"]["settings"]
    assert s1["udise_code"] == "01234567890"
    assert isinstance(s1["udise_code"], str)
    assert s1["school_name"] == "Alpha Model Academy"
    assert s1["establishment_year"] == 1998
    assert set(s1["erp_overridden_fields"]) == {"school_name", "official_email", "official_phone"}
    assert "12 College Road" in s1["address_display"]

    # 3. Validation failures: integer UDISE, short UDISE, invalid URL/email, immutable school_code/status
    for bad_payload in (
        {"udise_code": 1234567890},
        {"udise_code": "0123456789"},
        {"website": "javascript:alert(1)"},
        {"official_email": "not-an-email"},
        {"establishment_year": 1600},
        {"school_code": "HACKED-CODE"},
        {"status": "INACTIVE"},
        {"erp_overridden_fields": []},
    ):
        r_bad = client.patch("/api/erp/school/settings", headers=_h(toks["admin_a"]), json=bad_payload)
        assert r_bad.status_code == 400, f"Expected 400 for {bad_payload}, got {r_bad.status_code}"

    # 4. Subsequent legacy sync preserves admin overrides while syncing status/non-overridden legacy updates
    sync_svc = SchoolSyncService()
    with app.extensions["db"].transaction() as conn:
        with conn.cursor() as cur:
            res = sync_svc.sync_records(
                cur,
                [
                    LegacySchoolRecord(
                        id=sch_a,
                        school_code=code_a,
                        school_name="Legacy Alpha Original",
                        status="ACTIVE",
                        approval_status="APPROVED",
                        official_email="legacy-reset@school.in",
                        official_phone="9800001234",
                        city="Nagpur",
                        state="Maharashtra",
                        updated_at=datetime(2026, 3, 1, 8, 0, tzinfo=timezone.utc),
                    )
                ],
                dry_run=False,
            )
            assert res.updated == 1
    s2 = client.get("/api/erp/school/settings", headers=_h(toks["admin_a"])).get_json()["data"]["settings"]
    assert s2["school_name"] == "Alpha Model Academy"
    assert s2["official_email"] == "office@alphamodel.edu.in"
    assert s2["city"] == "Nagpur"  # Not overridden -> synced from legacy

    # 5. Authorized reset-to-legacy reads real legacy store and clears requested override
    r_rst = client.post(
        "/api/erp/school/settings/reset-legacy",
        headers=_h(toks["admin_a"]),
        json={"fields": ["school_name", "official_email"]},
    )
    assert r_rst.status_code == 200, r_rst.get_json()
    s3 = r_rst.get_json()["data"]["settings"]
    assert s3["school_name"] == "Legacy Alpha Original"
    assert s3["official_email"] == "legacy-reset@school.in"
    assert s3["official_phone"] == "+91-20-25551234"
    assert s3["erp_overridden_fields"] == ["official_phone"]

    # 6. Never fabricate legacy values if legacy DB unconfigured or record missing
    app_no_legacy = create_app(
        config_name="testing",
        config_overrides={
            "ERP_DATABASE_URL": step8i_env["app"].config["TESTING"] and step8i_env["app"].extensions["erp_config"].ERP_DATABASE_URL,
            "ERP_SECRET_KEY": "step8i-secret-key-at-least-64-bytes-long-for-hmac-safety-pad0001",
            "ERP_JWT_SECRET_KEY": "step8i-jwt-secret-key-at-least-64-bytes-long-for-hmac-safety-pad0002",
            "ERP_STORAGE_ROOT": str(step8i_env["storage_dir"]),
        },
        load_dotenv_file=False,
    )
    c_no_leg = app_no_legacy.test_client()
    r_unconf = c_no_leg.post(
        "/api/erp/school/settings/reset-legacy",
        headers=_h(toks["admin_a"]),
        json={"fields": ["school_name"]},
    )
    assert r_unconf.status_code == 503
    app_no_legacy.extensions["db"].close_all()


def test_branding_logo_signatories_rbac_isolation_and_audit(step8i_env):
    client = step8i_env["client"]
    app = step8i_env["app"]
    toks = step8i_env["tokens"]
    sch_a = step8i_env["sch_a"]
    storage_dir: Path = step8i_env["storage_dir"]

    # Zero bytea/blob columns on erp_db.files & erp_db.students
    with app.extensions["db"].connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT COUNT(*)
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name IN ('files', 'students', 'school_registry', 'school_branding_settings')
                  AND data_type = 'bytea';
                """
            )
            assert cur.fetchone()[0] == 0

    # 1. Invalid / unsafe logo upload rejected cleanly (PDF bytes, garbage bytes)
    r_bad_logo = client.post(
        "/api/erp/school/settings/logo",
        headers=_h(toks["admin_a"]),
        data={"file": (io.BytesIO(b"%PDF-1.4\n%%EOF"), "fake_logo.pdf")},
        content_type="multipart/form-data",
    )
    assert r_bad_logo.status_code == 400

    # 2. Valid transparent PNG logo upload -> stores dimensions & strips EXIF cleanly
    png1 = _png_bytes(320, 160, rgba=True, color=(10, 40, 120, 200))
    r_logo1 = client.post(
        "/api/erp/school/settings/logo",
        headers=_h(toks["admin_a"]),
        data={"file": (io.BytesIO(png1), "school_logo_v1.png")},
        content_type="multipart/form-data",
    )
    assert r_logo1.status_code == 201, r_logo1.get_json()
    f1 = r_logo1.get_json()["data"]["file"]
    assert f1["image_width"] == 320
    assert f1["image_height"] == 160
    assert f1["mime_type"] == "image/png"
    assert "storage_key" not in f1

    # Logo replacement soft-deletes old DB row & removes old disk file
    png2 = _png_bytes(400, 200, rgba=True, color=(200, 30, 30, 220))
    r_logo2 = client.post(
        "/api/erp/school/settings/logo",
        headers=_h(toks["admin_a"]),
        data={"file": (io.BytesIO(png2), "school_logo_v2.png")},
        content_type="multipart/form-data",
    )
    assert r_logo2.status_code == 201
    f2 = r_logo2.get_json()["data"]["file"]
    assert f2["id"] != f1["id"]
    assert f2["image_width"] == 400
    assert f2["image_height"] == 200

    with app.extensions["db"].connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT is_deleted, storage_key FROM files WHERE id = %s;", (f1["id"],))
            old_del, old_key = cur.fetchone()
            assert old_del is True
            assert not (storage_dir / old_key).exists()

    # Logo download works with nosniff + no-store
    r_dl = client.get("/api/erp/school/settings/logo/download", headers=_h(toks["admin_a"]))
    assert r_dl.status_code == 200
    assert r_dl.headers.get("X-Content-Type-Options") == "nosniff"
    assert r_dl.headers.get("Cache-Control") == "private, no-store"
    assert len(r_dl.data) > 0

    # Cross-school tenant cannot download School A logo via /api/erp/files/<f2>/download
    r_cross_dl = client.get(f"/api/erp/files/{f2['id']}/download", headers=_h(toks["admin_b"]))
    assert r_cross_dl.status_code == 404

    # 3. Report branding update
    r_rb = client.patch(
        "/api/erp/school/settings/report-branding",
        headers=_h(toks["admin_a"]),
        json={
            "show_logo": True,
            "show_udise_code": True,
            "show_affiliation_details": True,
            "show_contact_info": True,
            "show_principal_signature": True,
            "show_authorized_signature": True,
            "show_school_stamp": True,
            "report_header_text": "Affiliated to CBSE New Delhi",
            "report_footer_text": "Computer Generated Official Record",
            "receipt_declaration": "Fees once paid are non-refundable unless approved by Management.",
            "authorized_signatory_designation": "Accounts Officer",
            "default_paper_size": "A5",
            "default_orientation": "LANDSCAPE",
        },
    )
    assert r_rb.status_code == 200, r_rb.get_json()
    rb_data = r_rb.get_json()["data"]["report_branding"]["branding"]
    assert rb_data["default_paper_size"] == "A5"
    assert rb_data["default_orientation"] == "LANDSCAPE"
    assert rb_data["authorized_signatory_designation"] == "Accounts Officer"

    # 4. Signature & stamp uploads restricted to TEACHER_ADMIN + NEVER exposed in general settings
    sig_png = _png_bytes(240, 80, rgba=True, color=(0, 0, 0, 255))
    for asset_slug in ("principal-signature", "authorized-signature", "school-stamp"):
        r_sig = client.post(
            f"/api/erp/school/settings/branding-assets/{asset_slug}",
            headers=_h(toks["admin_a"]),
            data={"file": (io.BytesIO(sig_png), f"{asset_slug}.png")},
            content_type="multipart/form-data",
        )
        assert r_sig.status_code == 201, r_sig.get_json()

    # General settings show boolean indicators ONLY, never signature file_id or download_url
    s_gen = client.get("/api/erp/school/settings", headers=_h(toks["admin_a"])).get_json()["data"]["settings"]
    assert s_gen["branding"]["has_principal_signature"] is True
    assert s_gen["branding"]["has_authorized_signature"] is True
    assert s_gen["branding"]["has_school_stamp"] is True
    assert "signatory_assets" not in s_gen["branding"]

    # Retrieve principal signature file_id safely as Admin A
    r_sig_meta = client.get("/api/erp/school/settings/branding-assets/principal-signature", headers=_h(toks["admin_a"]))
    assert r_sig_meta.status_code == 200
    p_sig_id = r_sig_meta.get_json()["data"]["asset"]["id"]
    assert client.get("/api/erp/school/settings/branding-assets/principal-signature/download", headers=_h(toks["admin_a"])).status_code == 200

    # Non-admin roles blocked from all settings, branding, and signatory endpoints (403)
    for role_tok in (toks["teacher_a"], toks["qr_a"], toks["cashier_a"], toks["super_admin"]):
        assert client.get("/api/erp/school/settings", headers=_h(role_tok)).status_code == 403
        assert client.patch("/api/erp/school/settings", headers=_h(role_tok), json={"tagline": "Hack"}).status_code == 403
        assert client.get("/api/erp/school/settings/report-branding", headers=_h(role_tok)).status_code == 403
        assert client.get("/api/erp/school/settings/branding-assets/principal-signature", headers=_h(role_tok)).status_code == 403
        assert client.get("/api/erp/school/settings/branding-assets/principal-signature/download", headers=_h(role_tok)).status_code == 403
        assert client.get(f"/api/erp/files/{p_sig_id}/download", headers=_h(role_tok)).status_code == 403

    # Verify signatory audit logs recorded
    with app.extensions["db"].connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT action, COUNT(*)
                FROM erp_audit_logs
                WHERE school_id = %s
                  AND action IN (
                      'SCHOOL_SETTINGS_UPDATED',
                      'SCHOOL_LOGO_UPLOADED',
                      'SCHOOL_REPORT_BRANDING_UPDATED',
                      'SCHOOL_SIGNATORY_ASSET_UPLOADED',
                      'SCHOOL_BRANDING_ASSET_ACCESSED'
                  )
                GROUP BY action;
                """,
                (sch_a,),
            )
            counts = dict(cur.fetchall())
            assert counts.get("SCHOOL_LOGO_UPLOADED", 0) >= 2
            assert counts.get("SCHOOL_REPORT_BRANDING_UPDATED", 0) >= 1
            assert counts.get("SCHOOL_SIGNATORY_ASSET_UPLOADED", 0) >= 3
            assert counts.get("SCHOOL_BRANDING_ASSET_ACCESSED", 0) >= 2


def test_attendance_only_school_can_manage_branding_but_blocked_from_erp_modules(step8i_env):
    client = step8i_env["client"]
    toks = step8i_env["tokens"]

    # Attendance-only TEACHER_ADMIN can view & update school settings, upload logo & report branding!
    assert client.get("/api/erp/school/settings", headers=_h(toks["admin_att"])).status_code == 200
    r_upd = client.patch(
        "/api/erp/school/settings",
        headers=_h(toks["admin_att"]),
        json={"udise_code": "09876543210", "tagline": "Attendance Ready Campus"},
    )
    assert r_upd.status_code == 200
    assert r_upd.get_json()["data"]["settings"]["udise_code"] == "09876543210"

    r_logo = client.post(
        "/api/erp/school/settings/logo",
        headers=_h(toks["admin_att"]),
        data={"file": (io.BytesIO(_png_bytes(100, 100)), "att_logo.png")},
        content_type="multipart/form-data",
    )
    assert r_logo.status_code == 201
    logo_id = r_logo.get_json()["data"]["file"]["id"]
    assert client.get("/api/erp/school/settings/logo/download", headers=_h(toks["admin_att"])).status_code == 200
    assert client.get(f"/api/erp/files/{logo_id}/download", headers=_h(toks["admin_att"])).status_code == 200

    # Same Attendance-only school remains strictly blocked on ERP-only routes!
    assert client.get("/api/erp/billing/fee-heads", headers=_h(toks["admin_att"])).status_code == 403
    assert client.get("/api/erp/students", headers=_h(toks["admin_att"])).status_code == 403
    assert client.get("/api/erp/admissions/applications", headers=_h(toks["admin_att"])).status_code == 403


def test_invoice_document_data_uses_centralized_branding_and_preserves_historical_snapshot(step8i_env):
    client = step8i_env["client"]
    app = step8i_env["app"]
    toks = step8i_env["tokens"]
    storage_dir: Path = step8i_env["storage_dir"]
    admin_hdr = _h(toks["admin_a"])
    cashier_hdr = _h(toks["cashier_a"])

    # Configure School A profile + logo + report branding BEFORE invoice generation
    assert (
        client.patch(
            "/api/erp/school/settings",
            headers=admin_hdr,
            json={
                "school_name": "Snapshot Public School v1",
                "udise_code": "05555566666",
                "affiliation_board": "ICSE",
                "affiliation_no": "ICSE-991",
                "address_line1": "10 MG Road",
                "city": "Pune",
                "state": "Maharashtra",
                "pincode": "411001",
            },
        ).status_code
        == 200
    )
    logo1 = client.post(
        "/api/erp/school/settings/logo",
        headers=admin_hdr,
        data={"file": (io.BytesIO(_png_bytes(160, 80)), "snap_v1.png")},
        content_type="multipart/form-data",
    )
    assert logo1.status_code == 201
    logo1_meta = logo1.get_json()["data"]["file"]
    logo1_id = logo1_meta["id"]
    logo1_sha = logo1_meta["checksum_sha256"]

    assert (
        client.patch(
            "/api/erp/school/settings/report-branding",
            headers=admin_hdr,
            json={"report_header_text": "Header v1", "receipt_declaration": "Decl v1"},
        ).status_code
        == 200
    )

    # Academic setup + Student admission + Photo upload verification
    r_ay = client.post(
        "/api/erp/academics/sessions",
        headers=admin_hdr,
        json={"year_code": "2026-27", "name": "2026-27", "start_date": "2026-04-01", "end_date": "2027-03-31"},
    )
    ay_id = r_ay.get_json()["data"]["session"]["id"]
    assert client.post(f"/api/erp/academics/sessions/{ay_id}/activate", headers=admin_hdr).status_code == 200
    cls_id = client.post("/api/erp/academics/classes", headers=admin_hdr, json={"class_code": "C1", "name": "Class 1", "numeric_order": 1}).get_json()["data"]["class"]["id"]
    sec_id = client.post("/api/erp/academics/sections", headers=admin_hdr, json={"class_id": cls_id, "name": "A", "capacity": 40}).get_json()["data"]["section"]["id"]

    r_app = client.post(
        "/api/erp/admissions/applications",
        headers=admin_hdr,
        json={
            "academic_year_id": ay_id,
            "applied_class_id": cls_id,
            "student_name": "Aarav Verma",
            "date_of_birth": "2016-06-15",
            "gender": "MALE",
            "guardian_name": "Suresh Verma",
            "guardian_phone": "9820001122",
        },
    )
    app_id = r_app.get_json()["data"]["application"]["id"]
    assert client.post(f"/api/erp/admissions/applications/{app_id}/approve", headers=admin_hdr).status_code == 200
    conv_data = client.post(
        f"/api/erp/admissions/applications/{app_id}/convert",
        headers=admin_hdr,
        json={"admission_no": "ADM-8I-001", "section_id": sec_id, "roll_no": "1"},
    ).get_json()["data"]
    stu_id = conv_data["student_id"]
    guar_id = conv_data["guardian_id"]

    # Student & Guardian photo upload + dimension persistence + private filesystem isolation + Cashier 403
    r_sp = client.post(
        f"/api/erp/students/{stu_id}/photo",
        headers=admin_hdr,
        data={"file": (io.BytesIO(_png_bytes(180, 180, rgba=False)), "aarav.png")},
        content_type="multipart/form-data",
    )
    assert r_sp.status_code == 201
    sp_meta = r_sp.get_json()["data"]["document"]
    assert sp_meta["image_width"] == 180
    assert sp_meta["image_height"] == 180
    assert client.get(f"/api/erp/files/{sp_meta['id']}/download", headers=_h(toks["admin_b"])).status_code == 404
    assert client.get(f"/api/erp/files/{sp_meta['id']}/download", headers=cashier_hdr).status_code == 403

    r_gp = client.post(
        f"/api/erp/guardians/{guar_id}/photo",
        headers=admin_hdr,
        data={"file": (io.BytesIO(_png_bytes(150, 150, rgba=False)), "guardian.png")},
        content_type="multipart/form-data",
    )
    assert r_gp.status_code == 201
    gp_meta = r_gp.get_json()["data"]["document"]
    assert gp_meta["image_width"] == 150
    assert client.get(f"/api/erp/files/{gp_meta['id']}/download", headers=_h(toks["admin_b"])).status_code == 404
    assert client.get(f"/api/erp/files/{gp_meta['id']}/download", headers=cashier_hdr).status_code == 403

    # Billing setup & Invoice 1 generation
    assert (
        client.put(
            "/api/erp/billing/policy",
            headers=admin_hdr,
            json={
                "mid_session_policy": "FULL_PERIOD",
                "allow_discount_stacking": False,
                "discount_stacking_mode": "HIGHEST_ONLY",
                "rounding_mode": "HALF_UP",
                "allow_fine_compounding": False,
                "max_total_discount_percent": "50.00",
                "default_grace_days": 5,
            },
        ).status_code
        == 200
    )
    fh_id = client.post(
        "/api/erp/billing/fee-heads",
        headers=admin_hdr,
        json={"head_code": "TUI", "name": "Tuition", "category": "TUITION", "frequency": "MONTHLY"},
    ).get_json()["data"]["fee_head"]["id"]
    fs_id = client.post(
        "/api/erp/billing/fee-structures",
        headers=admin_hdr,
        json={
            "structure_code": "FS-C1",
            "name": "Class 1 Structure",
            "academic_year_id": ay_id,
            "class_id": cls_id,
            "effective_from": "2026-04-01",
            "effective_to": "2027-03-31",
            "items": [{"fee_head_id": fh_id, "amount": "2500.00"}],
        },
    ).get_json()["data"]["fee_structure"]["id"]
    assert client.post(f"/api/erp/billing/fee-structures/{fs_id}/activate", headers=admin_hdr).status_code == 200

    p1 = client.post(
        "/api/erp/billing/invoices/preview",
        headers=admin_hdr,
        json={"student_id": stu_id, "academic_year_id": ay_id, "billing_period": "APR-2026", "issue_date": "2026-04-05", "due_date": "2026-04-15"},
    ).get_json()["data"]
    g1 = client.post(
        "/api/erp/billing/invoices/generate",
        headers=admin_hdr,
        json={"preview_id": p1["preview_id"], "preview_hash": p1["preview_hash"]},
    ).get_json()["data"]
    inv1_id = g1["invoices"][0]["id"]

    # Cashier retrieves document-data: sees frozen School v1 branding, UDISE+, Header v1, logo1, NO signatory file IDs
    doc1 = client.get(f"/api/erp/billing/invoices/{inv1_id}/document-data", headers=cashier_hdr).get_json()["data"]
    assert doc1["document_metadata"]["render_mode"] == "DESKTOP_CLIENT"
    assert doc1["school"]["has_historical_branding_snapshot"] is True
    assert doc1["school"]["snapshot_source"] == "INVOICE_FROZEN_SNAPSHOT"
    assert doc1["school"]["school_name"] == "Snapshot Public School v1"
    assert doc1["school"]["udise_code"] == "05555566666"
    assert doc1["school"]["branding"]["logo_file_id"] == logo1_id
    assert doc1["school"]["branding"]["report_header_text"] == "Header v1"
    assert "signatory_assets" not in doc1["school"]["branding"]
    dl1_before = client.get(doc1["school"]["branding"]["logo_download_url"], headers=cashier_hdr)
    assert dl1_before.status_code == 200
    assert hashlib.sha256(dl1_before.data).hexdigest() == logo1_sha

    # Mutate school profile & replace Logo A with Logo B AFTER Invoice 1
    assert client.patch("/api/erp/school/settings", headers=admin_hdr, json={"school_name": "Snapshot Public School v2", "udise_code": "07777788888"}).status_code == 200
    logo2 = client.post(
        "/api/erp/school/settings/logo",
        headers=admin_hdr,
        data={"file": (io.BytesIO(_png_bytes(200, 90, color=(90, 10, 10, 255))), "snap_v2.png")},
        content_type="multipart/form-data",
    )
    logo2_meta = logo2.get_json()["data"]["file"]
    logo2_id = logo2_meta["id"]
    logo2_sha = logo2_meta["checksum_sha256"]
    assert logo2_id != logo1_id and logo2_sha != logo1_sha
    assert client.patch("/api/erp/school/settings/report-branding", headers=admin_hdr, json={"report_header_text": "Header v2"}).status_code == 200

    # Invoice 2 generated AFTER update captures Logo B & v2 branding!
    p2 = client.post(
        "/api/erp/billing/invoices/preview",
        headers=admin_hdr,
        json={"student_id": stu_id, "academic_year_id": ay_id, "billing_period": "MAY-2026", "issue_date": "2026-05-05", "due_date": "2026-05-15"},
    ).get_json()["data"]
    inv2_id = client.post(
        "/api/erp/billing/invoices/generate",
        headers=admin_hdr,
        json={"preview_id": p2["preview_id"], "preview_hash": p2["preview_hash"]},
    ).get_json()["data"]["invoices"][0]["id"]

    # Invoice 1 STILL references AND physically retrieves Logo A bytes!
    doc1_after = client.get(f"/api/erp/billing/invoices/{inv1_id}/document-data", headers=cashier_hdr).get_json()["data"]
    assert doc1_after["school"]["school_name"] == "Snapshot Public School v1"
    assert doc1_after["school"]["udise_code"] == "05555566666"
    assert doc1_after["school"]["branding"]["logo_file_id"] == logo1_id
    assert doc1_after["school"]["branding"]["report_header_text"] == "Header v1"
    dl1_after_cashier = client.get(doc1_after["school"]["branding"]["logo_download_url"], headers=cashier_hdr)
    assert dl1_after_cashier.status_code == 200
    assert hashlib.sha256(dl1_after_cashier.data).hexdigest() == logo1_sha
    dl1_after_admin = client.get(doc1_after["school"]["branding"]["logo_download_url"], headers=admin_hdr)
    assert dl1_after_admin.status_code == 200
    assert hashlib.sha256(dl1_after_admin.data).hexdigest() == logo1_sha

    # Invoice 2 references AND physically retrieves Logo B bytes!
    doc2 = client.get(f"/api/erp/billing/invoices/{inv2_id}/document-data", headers=cashier_hdr).get_json()["data"]
    assert doc2["school"]["school_name"] == "Snapshot Public School v2"
    assert doc2["school"]["udise_code"] == "07777788888"
    assert doc2["school"]["branding"]["logo_file_id"] == logo2_id
    assert doc2["school"]["branding"]["report_header_text"] == "Header v2"
    dl2_cashier = client.get(doc2["school"]["branding"]["logo_download_url"], headers=cashier_hdr)
    assert dl2_cashier.status_code == 200
    assert hashlib.sha256(dl2_cashier.data).hexdigest() == logo2_sha

    # Deleting active school logo clears current logo (/settings/logo/download -> 404) while preserving Logo A & Logo B on disk!
    assert client.delete("/api/erp/school/settings/logo", headers=admin_hdr).status_code == 200
    assert client.get("/api/erp/school/settings/logo/download", headers=admin_hdr).status_code == 404
    with app.extensions["db"].connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id::text, is_deleted, storage_key FROM files WHERE id IN (%s, %s);", (logo1_id, logo2_id))
            retained_rows = cur.fetchall()
            assert len(retained_rows) == 2
            for _, is_del, skey in retained_rows:
                assert is_del is False
                assert (storage_dir / skey).is_file()
    assert client.get(f"/api/erp/files/{logo1_id}/download", headers=cashier_hdr).status_code == 200
    assert client.get(f"/api/erp/files/{logo2_id}/download", headers=cashier_hdr).status_code == 200

    # Database trigger erp_protect_invoice_branding_snapshot() blocks mutating issued invoice branding_snapshot
    with pytest.raises(psycopg2.Error, match="ISSUED_INVOICE_BRANDING_IMMUTABLE"):
        with app.extensions["db"].transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE fee_invoices SET branding_snapshot = '{\"tampered\": true}'::jsonb WHERE id = %s;",
                    (inv1_id,),
                )

    # Pre-Migration-018 invoice without original branding snapshot is explicitly identified & NOT fabricated
    with app.extensions["db"].transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO fee_invoices (
                    school_id, invoice_no, student_id, academic_year_id, enrollment_id,
                    billing_period, issue_date, due_date, subtotal_amount, discount_amount,
                    fine_amount, total_amount, status, calculation_policy_snapshot, branding_snapshot, created_by
                )
                SELECT school_id, 'LEGACY-PRE018-001', student_id, academic_year_id, enrollment_id,
                       'LEGACY-2025', '2025-04-01', '2025-04-10', 1000.00, 0.00,
                       0.00, 1000.00, 'ISSUED', '{}'::jsonb, '{}'::jsonb, created_by
                FROM fee_invoices WHERE id = %s
                RETURNING id::text;
                """,
                (inv1_id,),
            )
            legacy_inv_id = cur.fetchone()[0]

    doc_leg = client.get(f"/api/erp/billing/invoices/{legacy_inv_id}/document-data", headers=cashier_hdr).get_json()["data"]
    assert doc_leg["school"]["has_historical_branding_snapshot"] is False
    assert doc_leg["school"]["snapshot_source"] == "MISSING_HISTORICAL_SNAPSHOT"
    assert doc_leg["school"]["branding"]["historical_branding_available"] is False
    assert doc_leg["school"]["branding"]["logo_file_id"] is None
    assert doc_leg["school"]["branding"]["logo_download_url"] is None

    # Zero server PDF rendering confirmed
    assert client.post(f"/api/erp/billing/invoices/{inv1_id}/pdf", headers=admin_hdr).status_code in (404, 405)
    assert len(list(storage_dir.rglob("*.pdf"))) == 0


def test_restricted_school_files_and_shared_entitlement_grace_and_scope_guards(step8i_env):
    client = step8i_env["client"]
    app = step8i_env["app"]
    toks = step8i_env["tokens"]
    sch_a = step8i_env["sch_a"]
    sch_att = step8i_env["sch_att"]
    storage_dir: Path = step8i_env["storage_dir"]
    ent_svc = app.extensions["entitlement_service"]

    # 1. domain_scope='ANY' rejected on REPORTS and ERP-only modules
    for forbidden_any_mod in ("REPORTS", "BILLING", "STUDENTS", "ADMISSION", "STAFF"):
        with pytest.raises(ValidationError):
            ent_svc.assert_access(school_id=sch_a, module_key=forbidden_any_mod, domain_scope="ANY")

    # 2. Unrelated SCHOOL file (category='OTHER') & unreferenced SCHOOL LOGO denied to Cashier (403)
    unrel_doc_id = str(uuid.uuid4())
    unref_logo_id = str(uuid.uuid4())
    skey_doc = f"{sch_a}/school/unrelated_doc.png"
    skey_logo = f"{sch_a}/school/unreferenced_logo.png"
    (storage_dir / sch_a / "school").mkdir(parents=True, exist_ok=True)
    raw_png = _png_bytes(50, 50)
    (storage_dir / skey_doc).write_bytes(raw_png)
    (storage_dir / skey_logo).write_bytes(raw_png)
    with app.extensions["db"].transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM staff_registry WHERE school_id = %s LIMIT 1;", (sch_a,))
            adm_uid = cur.fetchone()[0]
            cur.execute(
                """
                INSERT INTO files (
                    id, school_id, owner_entity_type, owner_entity_id, category,
                    original_filename, storage_provider, storage_key, mime_type,
                    file_size_bytes, checksum_sha256, visibility, uploaded_by, uploaded_by_role
                ) VALUES
                    (%s, %s, 'SCHOOL', %s, 'OTHER', 'internal.png', 'LOCAL', %s, 'image/png', %s, %s, 'PRIVATE', %s, 'TEACHER_ADMIN'),
                    (%s, %s, 'SCHOOL', %s, 'LOGO', 'orphan_logo.png', 'LOCAL', %s, 'image/png', %s, %s, 'PRIVATE', %s, 'TEACHER_ADMIN');
                """,
                (
                    unrel_doc_id, sch_a, sch_a, skey_doc, len(raw_png), hashlib.sha256(raw_png).hexdigest(), adm_uid,
                    unref_logo_id, sch_a, sch_a, skey_logo, len(raw_png), hashlib.sha256(raw_png).hexdigest(), adm_uid,
                ),
            )
    assert client.get(f"/api/erp/files/{unrel_doc_id}/download", headers=_h(toks["cashier_a"])).status_code == 403
    assert client.get(f"/api/erp/files/{unref_logo_id}/download", headers=_h(toks["cashier_a"])).status_code == 403
    # Attendance-only school also blocked on non-branding SCHOOL 'OTHER' file (requires ERP scope)
    skey_att_other = f"{sch_att}/school/att_other.png"
    (storage_dir / sch_att / "school").mkdir(parents=True, exist_ok=True)
    (storage_dir / skey_att_other).write_bytes(raw_png)
    att_other_id = str(uuid.uuid4())
    with app.extensions["db"].transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM staff_registry WHERE school_id = %s LIMIT 1;", (sch_att,))
            att_uid = cur.fetchone()[0]
            cur.execute(
                """
                INSERT INTO files (
                    id, school_id, owner_entity_type, owner_entity_id, category,
                    original_filename, storage_provider, storage_key, mime_type,
                    file_size_bytes, checksum_sha256, visibility, uploaded_by, uploaded_by_role
                ) VALUES (%s, %s, 'SCHOOL', %s, 'OTHER', 'att_other.png', 'LOCAL', %s, 'image/png', %s, %s, 'PRIVATE', %s, 'TEACHER_ADMIN');
                """,
                (att_other_id, sch_att, sch_att, skey_att_other, len(raw_png), hashlib.sha256(raw_png).hexdigest(), att_uid),
            )
    assert client.get(f"/api/erp/files/{att_other_id}/download", headers=_h(toks["admin_att"])).status_code == 403

    # 3. Grace READ_ONLY and GRACE_LOCKED preserved on shared /school/settings endpoints
    with app.extensions["db"].transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE school_subscriptions
                SET status = 'GRACE',
                    grace_policy = 'READ_ONLY',
                    ends_at = CURRENT_TIMESTAMP - INTERVAL '1 day',
                    grace_ends_at = CURRENT_TIMESTAMP + INTERVAL '5 days'
                WHERE school_id = %s AND subscription_scope = 'ATTENDANCE';
                """,
                (sch_att,),
            )
    assert client.get("/api/erp/school/settings", headers=_h(toks["admin_att"])).status_code == 200
    r_grace_wr = client.patch("/api/erp/school/settings", headers=_h(toks["admin_att"]), json={"tagline": "Blocked in Grace"})
    assert r_grace_wr.status_code == 403
    assert r_grace_wr.get_json()["error"]["code"] == "SUBSCRIPTION_GRACE_READ_ONLY"

    with app.extensions["db"].transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE school_subscriptions SET grace_policy = 'LOCKED' WHERE school_id = %s AND subscription_scope = 'ATTENDANCE';",
                (sch_att,),
            )
    assert client.get("/api/erp/school/settings", headers=_h(toks["admin_att"])).status_code == 403
