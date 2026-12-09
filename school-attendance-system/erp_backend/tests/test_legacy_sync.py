"""Isolated read-only legacy database, school sync, and staff sync tests (Step 4B-4D, 4G)."""

from __future__ import annotations

import secrets
import urllib.parse
import uuid
from datetime import datetime, timezone

import psycopg2
from psycopg2 import sql
import pytest

from app.database.migrations import MigrationManager
from app.database.pool import DatabaseManager
from app.legacy.connection import LegacyDatabaseManager
from app.legacy.school_repository import LegacySchoolRecord
from app.legacy.staff_repository import LegacyStaffRecord
from app.services.legacy_sync_service import LEGACY_SYNC_ADVISORY_LOCK_ID, LegacySyncService
from app.services.school_sync_service import SchoolSyncService
from app.services.staff_sync_service import StaffSyncService
from app.utils.exceptions import DatabaseError, SyncAlreadyRunningError, SyncError
from tests.conftest import RedactedURL, build_scratch_url, create_scratch_db, drop_scratch_db

_LEGACY_SYNTHETIC_SCHEMA_SQL = """
CREATE TABLE schools (
    id UUID PRIMARY KEY,
    school_code VARCHAR(50) UNIQUE,
    school_name VARCHAR(200) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'INACTIVE',
    approval_status VARCHAR(20) NOT NULL DEFAULT 'PENDING',
    official_email VARCHAR(255),
    official_phone VARCHAR(20),
    city VARCHAR(100),
    state VARCHAR(100),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE teachers (
    id UUID PRIMARY KEY,
    school_id UUID REFERENCES schools(id),
    teacher_code VARCHAR(20) NOT NULL,
    name VARCHAR(100) NOT NULL,
    mobile VARCHAR(20) NOT NULL,
    email VARCHAR(255),
    password_hash VARCHAR(255) NOT NULL,
    department VARCHAR(100) NOT NULL,
    designation VARCHAR(100) NOT NULL,
    role VARCHAR(20) NOT NULL DEFAULT 'TEACHER',
    status VARCHAR(20) NOT NULL DEFAULT 'active',
    face_embedding TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE admin_users (
    id UUID PRIMARY KEY,
    school_id UUID REFERENCES schools(id),
    username VARCHAR(50) NOT NULL UNIQUE,
    email VARCHAR(255) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    full_name VARCHAR(100) NOT NULL,
    role VARCHAR(20) NOT NULL DEFAULT 'TEACHER_ADMIN',
    status VARCHAR(20) NOT NULL DEFAULT 'active',
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def _create_legacy_scratch_with_ro_role(base_url: RedactedURL):
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    suffix = secrets.token_hex(3)
    legacy_db_name = f"erp_legacy_test_{stamp}_{suffix}"
    ro_role = f"erp_ro_role_{suffix}"
    ro_pass = secrets.token_urlsafe(16)

    conn = psycopg2.connect(base_url, connect_timeout=5)
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(legacy_db_name)))
            cur.execute(
                sql.SQL("CREATE ROLE {} WITH LOGIN PASSWORD %s NOSUPERUSER NOCREATEDB NOCREATEROLE;").format(
                    sql.Identifier(ro_role)
                ),
                (ro_pass,),
            )
    finally:
        conn.close()

    admin_legacy_url = build_scratch_url(base_url, legacy_db_name)
    lconn = psycopg2.connect(admin_legacy_url, connect_timeout=5)
    lconn.autocommit = True
    try:
        with lconn.cursor() as cur:
            cur.execute(_LEGACY_SYNTHETIC_SCHEMA_SQL)
            cur.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {};").format(sql.Identifier(legacy_db_name), sql.Identifier(ro_role)))
            cur.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {};").format(sql.Identifier(ro_role)))
            cur.execute(sql.SQL("GRANT SELECT ON public.schools, public.teachers, public.admin_users TO {};").format(sql.Identifier(ro_role)))
            cur.execute(sql.SQL("REVOKE ALL ON SCHEMA public FROM PUBLIC;"))
            cur.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {};").format(sql.Identifier(ro_role)))
    finally:
        lconn.close()

    parsed = urllib.parse.urlparse(admin_legacy_url)
    ro_netloc = f"{ro_role}:{urllib.parse.quote(ro_pass, safe='')}@{parsed.hostname}:{parsed.port}"
    ro_url = RedactedURL(urllib.parse.urlunparse(parsed._replace(netloc=ro_netloc)))
    return legacy_db_name, admin_legacy_url, ro_url, ro_role


def _drop_legacy_scratch_and_role(base_url: RedactedURL, legacy_db_name: str, ro_role: str) -> None:
    if not legacy_db_name.startswith("erp_legacy_test_") or not ro_role.startswith("erp_ro_role_"):
        raise ValueError("Refusing to drop non-scratch legacy db or role.")
    conn = psycopg2.connect(base_url, connect_timeout=5)
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid();",
                (legacy_db_name,),
            )
            cur.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(legacy_db_name)))
            cur.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(ro_role)))
    finally:
        conn.close()


@pytest.fixture()
def isolated_sync_env(base_test_db_url: RedactedURL):
    erp_db_name, erp_url = create_scratch_db(base_test_db_url)
    legacy_db_name, legacy_admin_url, legacy_ro_url, ro_role = _create_legacy_scratch_with_ro_role(base_test_db_url)

    erp_db = DatabaseManager(dsn=erp_url, minconn=1, maxconn=3, connect_timeout=5)
    MigrationManager(erp_db).apply_all()
    MigrationManager(erp_db).run_seed()

    try:
        yield {
            "erp_db": erp_db,
            "erp_url": erp_url,
            "legacy_admin_url": legacy_admin_url,
            "legacy_ro_url": legacy_ro_url,
        }
    finally:
        erp_db.close_all()
        drop_scratch_db(base_test_db_url, erp_db_name)
        _drop_legacy_scratch_and_role(base_test_db_url, legacy_db_name, ro_role)


def test_restricted_readonly_role_and_legacy_manager_guard(isolated_sync_env):
    legacy_ro_url = isolated_sync_env["legacy_ro_url"]
    legacy_mgr = LegacyDatabaseManager(dsn=legacy_ro_url, minconn=1, maxconn=2, connect_timeout=5)
    try:
        assert legacy_mgr.is_initialized is False
        # Approved SELECT works
        rows = legacy_mgr.fetch_all("SELECT COUNT(*) FROM public.schools;")
        assert rows == [(0,)]

        # App-level SQL guard rejects write/DDL SQL
        for bad_sql in (
            "INSERT INTO public.schools (id, school_name) VALUES (gen_random_uuid(), 'X');",
            "UPDATE public.schools SET status = 'INACTIVE';",
            "DELETE FROM public.schools;",
            "ALTER TABLE public.schools ADD COLUMN x TEXT;",
        ):
            with pytest.raises(SyncError):
                legacy_mgr.fetch_all(bad_sql)

        # PostgreSQL restricted role + read-only transaction rejects direct writes too
        with legacy_mgr.read_only_connection() as conn:
            with pytest.raises(psycopg2.Error):
                with conn.cursor() as cur:
                    cur.execute("INSERT INTO public.schools (id, school_name) VALUES (gen_random_uuid(), 'Hack');")
    finally:
        legacy_mgr.close_all()


def test_full_school_and_staff_sync_lifecycle(isolated_sync_env):
    erp_db: DatabaseManager = isolated_sync_env["erp_db"]
    legacy_admin_url = isolated_sync_env["legacy_admin_url"]
    legacy_ro_url = isolated_sync_env["legacy_ro_url"]

    sch_ngas = str(uuid.uuid4())
    sch_es_test = str(uuid.uuid4())
    sch_es_real = str(uuid.uuid4())
    sch_inactive = str(uuid.uuid4())

    t1 = str(uuid.uuid4())
    qrs1 = str(uuid.uuid4())
    adm1 = str(uuid.uuid4())
    super_adm = str(uuid.uuid4())

    with psycopg2.connect(legacy_admin_url) as lconn:
        with lconn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO schools (id, school_code, school_name, status, approval_status, official_email, city, state)
                VALUES
                    (%s, 'NGAS-1001', 'New Guru Ashram School', 'ACTIVE', 'APPROVED', 'ngas@example.local', 'Delhi', 'Delhi'),
                    (%s, 'ESPS-1002', 'Confirmed Test School 1002', 'ACTIVE', 'APPROVED', 'test@example.local', 'Haridwar', 'UK'),
                    (%s, 'ES-9999', 'Real ES Prefix School', 'ACTIVE', 'APPROVED', 'real-es@example.local', 'Jaipur', 'RJ'),
                    (%s, 'INAC-1010', 'Inactive School', 'INACTIVE', 'APPROVED', 'inac@example.local', 'Pune', 'MH');

                INSERT INTO teachers (id, school_id, teacher_code, name, mobile, password_hash, department, designation, role, status, face_embedding)
                VALUES
                    (%s, %s, 'NGAS-1001-1001', 'Teacher One', '9900000001', 'pbkdf2:sha256:600000$synthetic$hash', 'Math', 'Senior Teacher', 'TEACHER', 'active', 'SYNTHETIC_EMBEDDING_NEVER_SYNC'),
                    (%s, %s, 'NGAS-1001-QRS-1001', 'QR Staff One', '9900000002', 'pbkdf2:sha256:600000$synthetic$hash', 'Gate', 'QR Staff', 'QR_STAFF', 'active', NULL);

                INSERT INTO admin_users (id, school_id, username, email, password_hash, full_name, role, status)
                VALUES
                    (%s, %s, 'NGAS-1001', 'admin.ngas@example.local', 'pbkdf2:sha256:600000$synthetic$hash', 'Principal NGAS', 'TEACHER_ADMIN', 'active'),
                    (%s, NULL, 'super_admin_root', 'root@example.local', 'pbkdf2:sha256:600000$synthetic$hash', 'Root Super Admin', 'SUPER_ADMIN', 'active');
                """,
                (
                    sch_ngas, sch_es_test, sch_es_real, sch_inactive,
                    t1, sch_ngas, qrs1, sch_ngas,
                    adm1, sch_ngas, super_adm,
                ),
            )
        lconn.commit()

    legacy_mgr = LegacyDatabaseManager(dsn=legacy_ro_url, minconn=1, maxconn=2, connect_timeout=5)
    try:
        sync_svc = LegacySyncService(
            erp_db=erp_db,
            legacy_db=legacy_mgr,
            confirmed_test_codes=("ESPS-1002",),
            batch_size=2,  # exercise pagination across multiple batches
        )

        # 1. Dry-run is genuinely non-mutating
        dry_res = sync_svc.run(sync_schools=True, sync_staff=True, dry_run=True)
        assert dry_res["schools"]["inserted"] == 4
        assert dry_res["staff"]["inserted"] == 3
        assert dry_res["staff"]["skipped_platform_admins"] == 1
        with erp_db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM school_registry;")
                assert cur.fetchone()[0] == 0
                cur.execute("SELECT COUNT(*) FROM staff_registry;")
                assert cur.fetchone()[0] == 0

        # 2. Initial live sync
        res1 = sync_svc.run(sync_schools=True, sync_staff=True, dry_run=False)
        assert res1["schools"]["inserted"] == 4
        assert res1["schools"]["test_schools_classified"] == 1
        assert res1["staff"]["inserted"] == 3
        assert res1["staff"]["skipped_platform_admins"] == 1

        # Verify exact test school classification (ES-9999 must NOT be inferred as test)
        with erp_db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT school_code, is_test, status FROM school_registry;")
                smap = {r[0]: (r[1], r[2]) for r in cur.fetchall()}
                assert smap["NGAS-1001"] == (False, "ACTIVE")
                assert smap["ESPS-1002"] == (True, "ACTIVE")
                assert smap["ES-9999"] == (False, "ACTIVE")
                assert smap["INAC-1010"] == (False, "INACTIVE")

                cur.execute("SELECT id::text, staff_code, role, source_table FROM staff_registry;")
                stmap = {r[0]: (r[1], r[2], r[3]) for r in cur.fetchall()}
                assert stmap[t1] == ("NGAS-1001-1001", "TEACHER", "teachers")
                assert stmap[qrs1] == ("NGAS-1001-QRS-1001", "QR_STAFF", "teachers")
                assert stmap[adm1] == ("NGAS-1001", "TEACHER_ADMIN", "admin_users")
                assert super_adm not in stmap

                # Verify no sensitive columns exist on staff_registry
                cur.execute(
                    "SELECT column_name FROM information_schema.columns WHERE table_name='staff_registry';"
                )
                cols = {r[0] for r in cur.fetchall()}
                assert "password_hash" not in cols
                assert "face_embedding" not in cols

        # 3. Repeated sync is strictly idempotent
        res2 = sync_svc.run(sync_schools=True, sync_staff=True, dry_run=False)
        assert res2["schools"]["inserted"] == 0 and res2["schools"]["updated"] == 0 and res2["schools"]["unchanged"] == 4
        assert res2["staff"]["inserted"] == 0 and res2["staff"]["updated"] == 0 and res2["staff"]["unchanged"] == 3

        # 4. ERP-owned module config and manual is_test preserved across school metadata update
        with erp_db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM modules WHERE module_key = 'BILLING';")
                mod_id = cur.fetchone()[0]
                cur.execute(
                    "INSERT INTO school_modules (school_id, module_id, is_enabled) VALUES (%s, %s, TRUE);",
                    (sch_ngas, mod_id),
                )
                cur.execute("UPDATE school_registry SET is_test = TRUE WHERE id = %s;", (sch_es_real,))

        with psycopg2.connect(legacy_admin_url) as lconn:
            with lconn.cursor() as cur:
                cur.execute(
                    "UPDATE schools SET city = 'New Delhi', updated_at = CURRENT_TIMESTAMP WHERE id = %s;",
                    (sch_ngas,),
                )
                # Remove INAC-1010 from source to test missing-from-source reporting without deletion
                cur.execute("DELETE FROM schools WHERE id = %s;", (sch_inactive,))
            lconn.commit()

        res3 = sync_svc.run(sync_schools=True, sync_staff=False, dry_run=False)
        assert res3["schools"]["updated"] == 1
        assert "INAC-1010" in res3["schools"]["missing_from_source"]
        with erp_db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT city FROM school_registry WHERE id = %s;", (sch_ngas,))
                assert cur.fetchone()[0] == "New Delhi"
                cur.execute("SELECT is_test FROM school_registry WHERE id = %s;", (sch_es_real,))
                assert cur.fetchone()[0] is True  # Manual ERP is_test preserved
                cur.execute("SELECT is_enabled FROM school_modules WHERE school_id = %s;", (sch_ngas,))
                assert cur.fetchone()[0] is True  # ERP-owned module preserved
                cur.execute("SELECT COUNT(*) FROM school_registry WHERE id = %s;", (sch_inactive,))
                assert cur.fetchone()[0] == 1  # Not hard-deleted
    finally:
        legacy_mgr.close_all()


def test_sync_edge_cases_duplicates_cross_school_rollback_and_locks(isolated_sync_env):
    erp_db: DatabaseManager = isolated_sync_env["erp_db"]
    legacy_ro_url = isolated_sync_env["legacy_ro_url"]

    s1 = str(uuid.uuid4())
    s2 = str(uuid.uuid4())
    missing_school = str(uuid.uuid4())
    staff1 = str(uuid.uuid4())

    school_svc = SchoolSyncService(confirmed_test_codes=())
    staff_svc = StaffSyncService()

    # 1. Duplicate source records, invalid records, cross-school staff transfer, missing school
    with erp_db.transaction() as conn:
        with conn.cursor() as cur:
            s_res = school_svc.sync_records(
                cur,
                [
                    LegacySchoolRecord(s1, "SCH-A", "School A", "ACTIVE", "APPROVED", None, None, None, None, None),
                    LegacySchoolRecord(s2, "SCH-B", "School B", "ACTIVE", "APPROVED", None, None, None, None, None),
                    LegacySchoolRecord(str(uuid.uuid4()), "SCH-A", "Dup Code", "ACTIVE", "APPROVED", None, None, None, None, None),
                    LegacySchoolRecord("bad-uuid", "BAD-1", "Bad UUID", "ACTIVE", "APPROVED", None, None, None, None, None),
                ],
                dry_run=False,
            )
            assert s_res.inserted == 2
            assert s_res.conflicts == 1
            assert s_res.rejected == 1

            st_res = staff_svc.sync_records(
                cur,
                [
                    LegacyStaffRecord(staff1, s1, "SCH-A-1001", "teachers", "Alice", "TEACHER", "Math", "Teacher", "active", None),
                    LegacyStaffRecord(str(uuid.uuid4()), missing_school, "MISS-1001", "teachers", "Orphan", "TEACHER", "Math", "Teacher", "active", None),
                ],
                dry_run=False,
            )
            assert st_res.inserted == 1
            assert st_res.rejected == 1

            # Attempt to transfer staff1 to school s2 -> blocked as cross-school conflict
            st_transfer = staff_svc.sync_records(
                cur,
                [
                    LegacyStaffRecord(staff1, s2, "SCH-B-1001", "teachers", "Alice", "TEACHER", "Math", "Teacher", "active", None),
                ],
                dry_run=False,
            )
            assert st_transfer.conflicts == 1

    # 2. Concurrent sync protection via advisory lock
    with erp_db.connection() as lock_conn:
        with lock_conn.cursor() as lock_cur:
            lock_cur.execute("SELECT pg_advisory_lock(%s);", (LEGACY_SYNC_ADVISORY_LOCK_ID,))
        lock_conn.commit()
        legacy_mgr = LegacyDatabaseManager(dsn=legacy_ro_url, minconn=1, maxconn=2, connect_timeout=5)
        try:
            svc = LegacySyncService(erp_db=erp_db, legacy_db=legacy_mgr)
            with pytest.raises(SyncAlreadyRunningError):
                svc.run(sync_schools=True, sync_staff=False, dry_run=False)
        finally:
            legacy_mgr.close_all()
            with lock_conn.cursor() as unlock_cur:
                unlock_cur.execute("SELECT pg_advisory_unlock(%s);", (LEGACY_SYNC_ADVISORY_LOCK_ID,))
            lock_conn.commit()

    # 3. Legacy DB connection failure does not corrupt ERP state
    bad_legacy = LegacyDatabaseManager(
        dsn="postgresql://ro:pw@127.0.0.1:59998/nonexistent",
        minconn=1,
        maxconn=1,
        connect_timeout=1,
    )
    try:
        failing_svc = LegacySyncService(erp_db=erp_db, legacy_db=bad_legacy)
        with pytest.raises(DatabaseError):
            failing_svc.run(sync_schools=True, sync_staff=True, dry_run=False)
    finally:
        bad_legacy.close_all()

    # 4. Rollback mid-sync (exception during staff sync rolls back new school insert in same tx)
    s_rb = str(uuid.uuid4())
    with pytest.raises(RuntimeError):
        with erp_db.transaction() as conn:
            with conn.cursor() as cur:
                school_svc.sync_records(
                    cur,
                    [LegacySchoolRecord(s_rb, "RB-999", "Rollback School", "ACTIVE", "APPROVED", None, None, None, None, None)],
                    dry_run=False,
                )
                raise RuntimeError("Simulated mid-sync failure")
    with erp_db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM school_registry WHERE id = %s;", (s_rb,))
            assert cur.fetchone() is None


def test_legacy_sync_preserves_erp_overrides_and_quarantines_code_mismatches(isolated_sync_env):
    from app.repositories.school_registry_repository import SchoolRegistryRepository

    erp_db = isolated_sync_env["erp_db"]
    repo = SchoolRegistryRepository()
    school_svc = SchoolSyncService(repo=repo)
    sid = str(uuid.uuid4())
    t1 = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 2, 1, 10, 0, tzinfo=timezone.utc)

    with erp_db.transaction() as conn:
        with conn.cursor() as cur:
            ins = school_svc.sync_records(
                cur,
                [
                    LegacySchoolRecord(
                        sid, "SCH-OVR1", "Legacy Name One", "ACTIVE", "APPROVED",
                        "old@school.edu", "9000000001", "OldCity", "OldState", t1,
                    )
                ],
                dry_run=False,
            )
            assert ins.inserted == 1

            repo.update_erp_settings(
                cur,
                school_id=sid,
                updates={
                    "school_name": "ERP Customized Public School",
                    "official_email": "erp@school.edu",
                    "official_phone": "9999988888",
                    "city": "Pune",
                },
                erp_overridden_fields=["school_name", "official_email", "official_phone", "city"],
            )

            # Re-running sync with unchanged legacy snapshot must report unchanged & keep overrides
            res_same = school_svc.sync_records(
                cur,
                [
                    LegacySchoolRecord(
                        sid, "SCH-OVR1", "Legacy Name One", "ACTIVE", "APPROVED",
                        "old@school.edu", "9000000001", "OldCity", "OldState", t1,
                    )
                ],
                dry_run=False,
            )
            assert res_same.unchanged == 1
            assert res_same.updated == 0

            # Legitimate legacy update (status + non-overridden state) with SAME school_code succeeds
            res_legit = school_svc.sync_records(
                cur,
                [
                    LegacySchoolRecord(
                        sid, "SCH-OVR1", "Legacy Updated Name", "INACTIVE", "APPROVED",
                        "newer@school.edu", "9000000099", "LegacyCity", "Gujarat", t2,
                    )
                ],
                dry_run=False,
            )
            assert res_legit.updated == 1
            assert res_legit.conflicts == 0
            row_ok = repo.get_by_id(cur, sid)
            assert row_ok is not None
            assert row_ok.school_code == "SCH-OVR1"
            assert row_ok.status == "INACTIVE"
            assert row_ok.state == "Gujarat"  # non-overridden field synced
            assert row_ok.school_name == "ERP Customized Public School"
            assert row_ok.official_email == "erp@school.edu"
            assert row_ok.official_phone == "9999988888"
            assert row_ok.city == "Pune"

            # Repeated sync after legitimate update remains strictly idempotent
            res_idem = school_svc.sync_records(
                cur,
                [
                    LegacySchoolRecord(
                        sid, "SCH-OVR1", "Legacy Updated Name", "INACTIVE", "APPROVED",
                        "newer@school.edu", "9000000099", "LegacyCity", "Gujarat", t2,
                    )
                ],
                dry_run=False,
            )
            assert res_idem.unchanged == 1 and res_idem.updated == 0

            # Conflicting legacy school_code MUST be quarantined for manual review and NEVER rename school_code
            res_conflict = school_svc.sync_records(
                cur,
                [
                    LegacySchoolRecord(
                        sid, "SCH-OVR2", "Attempted Rename", "ACTIVE", "APPROVED",
                        "hack@school.edu", "9000000000", "Delhi", "Delhi", t2,
                    )
                ],
                dry_run=False,
            )
            assert res_conflict.updated == 0
            assert res_conflict.conflicts == 1
            assert res_conflict.missing_from_source == []
            assert res_conflict.conflict_details[0]["reason"] == "SCHOOL_CODE_MISMATCH_QUARANTINED"
            assert res_conflict.conflict_details[0]["action"] == "MANUAL_REVIEW_REQUIRED"
            assert res_conflict.conflict_details[0]["school_code"] == "SCH-OVR1"
            assert res_conflict.conflict_details[0]["legacy_school_code"] == "SCH-OVR2"

            row_after = repo.get_by_id(cur, sid)
            assert row_after is not None
            assert row_after.school_code == "SCH-OVR1"
            assert row_after.status == "INACTIVE"

    # Database trigger erp_validate_school_registry_018() also blocks direct SQL school_code updates
    with pytest.raises(psycopg2.Error, match="IMMUTABLE_SCHOOL_CODE"):
        with erp_db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE school_registry SET school_code = 'DIRECT-HACK' WHERE id = %s;", (sid,))


def test_staff_identity_conflict_quarantine_and_concurrent_sync_safety(isolated_sync_env):
    from concurrent.futures import ThreadPoolExecutor

    from app.repositories.staff_registry_repository import StaffRegistryRepository

    erp_db = isolated_sync_env["erp_db"]
    legacy_admin_url = isolated_sync_env["legacy_admin_url"]
    legacy_ro_url = isolated_sync_env["legacy_ro_url"]
    staff_repo = StaffRegistryRepository()
    school_svc = SchoolSyncService()
    staff_svc = StaffSyncService(staff_repo=staff_repo)

    sch_id = str(uuid.uuid4())
    admin_id = str(uuid.uuid4())
    teacher_id = str(uuid.uuid4())
    qr_id = str(uuid.uuid4())
    t1 = datetime(2026, 3, 1, 9, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 3, 2, 9, 0, tzinfo=timezone.utc)

    with erp_db.transaction() as conn:
        with conn.cursor() as cur:
            assert (
                school_svc.sync_records(
                    cur,
                    [LegacySchoolRecord(sch_id, "IDP-100", "Identity Protected High", "ACTIVE", "APPROVED", None, None, None, None, t1)],
                    dry_run=False,
                ).inserted
                == 1
            )
            ins_st = staff_svc.sync_records(
                cur,
                [
                    LegacyStaffRecord(admin_id, sch_id, "IDP-100", "admin_users", "Principal One", "TEACHER_ADMIN", None, "Principal", "active", t1),
                    LegacyStaffRecord(teacher_id, sch_id, "IDP-100-T-01", "teachers", "Teacher One", "TEACHER", "Science", "TGT", "active", t1),
                    LegacyStaffRecord(qr_id, sch_id, "IDP-100-QR-01", "teachers", "QR Gate One", "QR_STAFF", "Security", "Gate", "active", t1),
                ],
                dry_run=False,
            )
            assert ins_st.inserted == 3

            # Legitimate profile update preserves staff_code; repeat is idempotent
            upd_st = staff_svc.sync_records(
                cur,
                [
                    LegacyStaffRecord(admin_id, sch_id, "IDP-100", "admin_users", "Principal One Updated", "TEACHER_ADMIN", None, "Principal", "active", t2),
                    LegacyStaffRecord(teacher_id, sch_id, "IDP-100-T-01", "teachers", "Teacher One Updated", "TEACHER", "Physics", "PGT", "active", t2),
                    LegacyStaffRecord(qr_id, sch_id, "IDP-100-QR-01", "teachers", "QR Gate One", "QR_STAFF", "Security", "Gate", "active", t1),
                ],
                dry_run=False,
            )
            assert upd_st.updated == 2 and upd_st.unchanged == 1 and upd_st.conflicts == 0

            idem_st = staff_svc.sync_records(
                cur,
                [
                    LegacyStaffRecord(admin_id, sch_id, "IDP-100", "admin_users", "Principal One Updated", "TEACHER_ADMIN", None, "Principal", "active", t2),
                    LegacyStaffRecord(teacher_id, sch_id, "IDP-100-T-01", "teachers", "Teacher One Updated", "TEACHER", "Physics", "PGT", "active", t2),
                    LegacyStaffRecord(qr_id, sch_id, "IDP-100-QR-01", "teachers", "QR Gate One", "QR_STAFF", "Security", "Gate", "active", t1),
                ],
                dry_run=False,
            )
            assert idem_st.unchanged == 3 and idem_st.updated == 0

            # Conflicting teacher_code, QR staff_code, and source_table collision MUST all be quarantined
            bad_st = staff_svc.sync_records(
                cur,
                [
                    LegacyStaffRecord(admin_id, sch_id, "IDP-100", "teachers", "Source Swap", "TEACHER", None, None, "active", t2),
                    LegacyStaffRecord(teacher_id, sch_id, "IDP-100-T-999", "teachers", "Renamed Teacher", "TEACHER", "Physics", "PGT", "active", t2),
                    LegacyStaffRecord(qr_id, sch_id, "IDP-100-QR-999", "teachers", "Renamed QR", "QR_STAFF", "Security", "Gate", "active", t2),
                ],
                dry_run=False,
            )
            assert bad_st.updated == 0
            assert bad_st.conflicts == 3
            assert bad_st.missing_from_source == []
            reasons = {d["reason"] for d in bad_st.conflict_details}
            assert reasons == {"STAFF_SOURCE_TABLE_MISMATCH_QUARANTINED", "STAFF_CODE_MISMATCH_QUARANTINED"}

            assert staff_repo.get_by_id(cur, admin_id).staff_code == "IDP-100"
            assert staff_repo.get_by_id(cur, admin_id).source_table == "admin_users"
            assert staff_repo.get_by_id(cur, teacher_id).staff_code == "IDP-100-T-01"
            assert staff_repo.get_by_id(cur, qr_id).staff_code == "IDP-100-QR-01"

    # Concurrent multi-threaded LegacySyncService execution guarded by advisory lock without corruption
    with psycopg2.connect(legacy_admin_url) as lconn:
        with lconn.cursor() as cur:
            cur.execute(
                "INSERT INTO schools (id, school_code, school_name, status, approval_status) VALUES (%s, 'CONC-101', 'Concurrent Sync School', 'ACTIVE', 'APPROVED');",
                (str(uuid.uuid4()),),
            )
        lconn.commit()

    legacy_mgr = LegacyDatabaseManager(dsn=legacy_ro_url, minconn=1, maxconn=4, connect_timeout=5)
    conc_erp_db = DatabaseManager(dsn=isolated_sync_env["erp_url"], minconn=2, maxconn=6, connect_timeout=5)
    try:
        def _worker():
            svc = LegacySyncService(erp_db=conc_erp_db, legacy_db=legacy_mgr)
            try:
                return ("OK", svc.run(sync_schools=True, sync_staff=True, dry_run=False))
            except SyncAlreadyRunningError:
                return ("LOCKED", None)

        with ThreadPoolExecutor(max_workers=3) as pool:
            outcomes = [f.result() for f in [pool.submit(_worker) for _ in range(3)]]
        ok_count = sum(1 for st, _ in outcomes if st == "OK")
        assert ok_count >= 1
        with conc_erp_db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM school_registry WHERE school_code = 'CONC-101';")
                assert cur.fetchone()[0] == 1
    finally:
        conc_erp_db.close_all()
        legacy_mgr.close_all()


