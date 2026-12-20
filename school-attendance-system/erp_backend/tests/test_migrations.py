"""Tests for explicit checksum-verified migration and seed management (Step 3D)."""

from __future__ import annotations

import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app import create_app
from app.database.migrations import MigrationManager, default_erp_database_dir
from app.database.pool import DatabaseManager
from app.utils.exceptions import DatabaseError, MigrationChecksumMismatchError
from tests.conftest import create_scratch_db, drop_scratch_db


def test_migrations_status_apply_verify_seed_and_checksum_detection(base_test_db_url, tmp_path: Path):
    db_name, scratch_url = create_scratch_db(base_test_db_url)
    db = DatabaseManager(dsn=scratch_url, minconn=1, maxconn=2, connect_timeout=5)
    try:
        # 1. Creating the Flask app must NOT auto-run migrations or initialize pool
        app = create_app(
            config_name="testing",
            config_overrides={"ERP_DATABASE_URL": scratch_url},
            load_dotenv_file=False,
        )
        assert app.extensions["db"].is_initialized is False
        app.extensions["db"].close_all()

        with db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT EXISTS (SELECT 1 FROM pg_tables WHERE schemaname='public' AND tablename='erp_schema_migrations');"
                )
                assert cur.fetchone()[0] is False

        mgr = MigrationManager(db)
        initial_status = mgr.status()
        assert len(initial_status) == 21
        assert all(item["state"] == "PENDING" for item in initial_status)

        # 2. Apply all migrations in dependency order
        res1 = mgr.apply_all()
        assert len(res1["applied"]) == 21
        assert res1["skipped"] == []

        # 3. Re-running apply_all skips already-applied migrations
        res2 = mgr.apply_all()
        assert res2["applied"] == []
        assert len(res2["skipped"]) == 21

        # 4. Verify status
        verify_res = mgr.verify()
        assert verify_res["verified"] is True
        assert verify_res["applied_count"] == 21
        assert verify_res["pending_count"] == 0

        # 5. Seed explicitly and verify idempotency (12 seeded + CASHIER_CLOSING from 019)
        seed1 = mgr.run_seed()
        seed2 = mgr.run_seed()
        assert seed1["counts"] == {"id_entity_types": 13, "modules": 16, "features": 14}
        assert seed2["counts"] == seed1["counts"]

        # 6. Modified migration checksum detection on copied erp_database folder (never touching real SQL)
        copied_erp_db = tmp_path / "erp_database_copy"
        shutil.copytree(default_erp_database_dir() / "migrations", copied_erp_db / "migrations")
        target = copied_erp_db / "migrations" / "001_core.sql"
        target.write_text(target.read_text(encoding="utf-8") + "\n-- checksum tamper test\n", encoding="utf-8")

        tampered_mgr = MigrationManager(db, erp_database_dir=copied_erp_db)
        with pytest.raises(MigrationChecksumMismatchError):
            tampered_mgr.verify()
    finally:
        db.close_all()
        drop_scratch_db(base_test_db_url, db_name)


def test_concurrent_migration_protection(base_test_db_url):
    db_name, scratch_url = create_scratch_db(base_test_db_url)
    db1 = DatabaseManager(dsn=scratch_url, minconn=1, maxconn=2, connect_timeout=10)
    db2 = DatabaseManager(dsn=scratch_url, minconn=1, maxconn=2, connect_timeout=10)
    try:
        barrier = threading.Barrier(2)

        def run_apply(db_mgr: DatabaseManager) -> dict:
            mgr = MigrationManager(db_mgr)
            barrier.wait(timeout=10)
            return mgr.apply_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(run_apply, db1)
            f2 = pool.submit(run_apply, db2)
            r1 = f1.result()
            r2 = f2.result()

        # Exactly one runner applies all 21 and the other skips all 21 (pg_advisory_lock serialized them)
        applied_counts = sorted([len(r1["applied"]), len(r2["applied"])])
        skipped_counts = sorted([len(r1["skipped"]), len(r2["skipped"])])
        assert applied_counts == [0, 21]
        assert skipped_counts == [0, 21]
        assert MigrationManager(db1).verify()["verified"] is True
    finally:
        db1.close_all()
        db2.close_all()
        drop_scratch_db(base_test_db_url, db_name)


def test_failed_migration_rollback_and_recovery(base_test_db_url, tmp_path: Path):
    db_name, scratch_url = create_scratch_db(base_test_db_url)
    db = DatabaseManager(dsn=scratch_url, minconn=1, maxconn=2, connect_timeout=5)
    try:
        copied_erp_db = tmp_path / "erp_db_fail_recover"
        shutil.copytree(default_erp_database_dir() / "migrations", copied_erp_db / "migrations")
        shutil.copy2(default_erp_database_dir() / "seed.sql", copied_erp_db / "seed.sql")

        m003 = copied_erp_db / "migrations" / "003_files.sql"
        original_003 = m003.read_text(encoding="utf-8")
        # Inject invalid SQL after a valid CREATE TABLE statement to test atomic DDL + history rollback
        m003.write_text(
            original_003 + "\nCREATE TABLE broken_partial_tbl (id INT); SELECT * FROM definitely_missing_tbl_999;\n",
            encoding="utf-8",
        )

        mgr = MigrationManager(db, erp_database_dir=copied_erp_db)
        with pytest.raises(DatabaseError):
            mgr.apply_all()

        # 001 and 002 committed; 003 rolled back completely (no files table, no broken_partial_tbl, no 003 history row)
        status_mid = {s["version"]: s["state"] for s in mgr.status()}
        assert status_mid["001"] == "APPLIED"
        assert status_mid["002"] == "APPLIED"
        assert status_mid["003"] == "PENDING"

        with db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT COUNT(*) FROM pg_tables WHERE schemaname='public' AND tablename IN ('files', 'broken_partial_tbl');"
                )
                assert cur.fetchone()[0] == 0

        # Restore valid 003_files.sql and recover cleanly
        m003.write_text(original_003, encoding="utf-8")
        recovery = mgr.apply_all()
        assert len(recovery["applied"]) == 19  # 003..021
        assert len(recovery["skipped"]) == 2  # 001..002
        assert mgr.verify()["verified"] is True
    finally:
        db.close_all()
        drop_scratch_db(base_test_db_url, db_name)


def test_migration_upgrade_018_to_019_and_readiness(base_test_db_url, tmp_path: Path):
    db_name, scratch_url = create_scratch_db(base_test_db_url)
    db = DatabaseManager(dsn=scratch_url, minconn=1, maxconn=2, connect_timeout=5)
    try:
        # Prepare a 001..018 subset copy (excluding 019..021) to simulate upgrade 018 -> 019..021
        pre019_dir = tmp_path / "erp_db_018"
        shutil.copytree(default_erp_database_dir() / "migrations", pre019_dir / "migrations")
        shutil.copy2(default_erp_database_dir() / "seed.sql", pre019_dir / "seed.sql")
        for fname in (
            "019_payment_and_financial_extensions.sql",
            "020_school_branding_website_visibility.sql",
            "021_mobile_attendance_devices_and_transport_sync.sql",
        ):
            fpath = pre019_dir / "migrations" / fname
            assert fpath.is_file()
            fpath.unlink()

        mgr_018 = MigrationManager(db, erp_database_dir=pre019_dir)
        res_018 = mgr_018.apply_all()
        assert len(res_018["applied"]) == 18
        mgr_018.run_seed()

        # Full MigrationManager sees 019..021 as PENDING, so readiness MUST reject incomplete 018 schema
        mgr_full = MigrationManager(db)
        st_before = {s["version"]: s["state"] for s in mgr_full.status()}
        assert len(st_before) == 21
        assert st_before["019"] == "PENDING"
        incomplete_ready = mgr_full.check_readiness()
        assert incomplete_ready["ready"] is False
        assert incomplete_ready["reason"] == "PENDING_MIGRATIONS"

        # Apply upgrade 019..021 -> re-run is idempotent and readiness accepts complete 021 schema
        res_upg = mgr_full.apply_all()
        assert [a["version"] for a in res_upg["applied"]] == ["019", "020", "021"]
        assert len(res_upg["skipped"]) == 18
        assert mgr_full.apply_all()["applied"] == []

        complete_ready = mgr_full.check_readiness()
        assert complete_ready["ready"] is True
        assert complete_ready["reason"] == "OK"
        assert complete_ready["applied_migrations"] == 21
        assert complete_ready["active_id_entity_types"] == 13

        # Also verify readiness rejects missing 019 table even if migration row exists
        with db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("DROP TABLE advance_credit_applications;")
            conn.commit()
        missing_tbl_ready = mgr_full.check_readiness()
        assert missing_tbl_ready["ready"] is False
        assert missing_tbl_ready["reason"] == "MISSING_CORE_TABLES"
        assert "advance_credit_applications" in missing_tbl_ready["missing_tables"]
    finally:
        db.close_all()
        drop_scratch_db(base_test_db_url, db_name)
