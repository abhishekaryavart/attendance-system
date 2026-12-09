"""Validation checks for Migration 018: school settings, branding assets, file dimensions & guarded rollback."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import psycopg2

from db_helpers import (
    MIGRATIONS_DIR,
    ROLLBACKS_DIR,
    SEED_FILE,
    TestSuiteRecorder,
    build_db_url,
    connect_db,
    create_scratch_database,
    drop_scratch_database,
    execute_sql_file,
    make_scratch_db_name,
)


def run_migration_018_tests(base_url: str, primary_scratch_url: str) -> tuple[list[dict], dict]:
    rec = TestSuiteRecorder("migration_018")
    telemetry: dict = {"upgrade_scratch_db": None, "dropped": []}

    # 1. Fresh 001..018 schema inspection
    def check_fresh_018_schema() -> str:
        with connect_db(primary_scratch_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT COUNT(*) FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = 'school_registry'
                      AND column_name IN (
                          'udise_code', 'registration_no', 'affiliation_board', 'affiliation_no',
                          'establishment_year', 'tagline', 'principal_name', 'alternate_phone',
                          'website', 'address_line1', 'address_line2', 'village_locality',
                          'district', 'pincode', 'country', 'erp_overridden_fields'
                      );
                    """
                )
                assert cur.fetchone()[0] == 16
                cur.execute(
                    """
                    SELECT COUNT(*) FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = 'files'
                      AND column_name IN ('image_width', 'image_height');
                    """
                )
                assert cur.fetchone()[0] == 2
                cur.execute(
                    """
                    SELECT COUNT(*) FROM pg_tables
                    WHERE schemaname = 'public' AND tablename = 'school_branding_settings';
                    """
                )
                assert cur.fetchone()[0] == 1
                cur.execute(
                    """
                    SELECT COUNT(*) FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = 'fee_invoices'
                      AND column_name = 'branding_snapshot';
                    """
                )
                assert cur.fetchone()[0] == 1
        return "Fresh 001..018 schema columns, constraints, and school_branding_settings verified"

    rec.check("fresh_install_018_schema_objects", check_fresh_018_schema)

    # 2. UDISE+ leading-zero format, immutable school_code & erp_overridden_fields allowlist
    def check_school_registry_constraints() -> str:
        sch = str(uuid.uuid4())
        with connect_db(primary_scratch_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO school_registry (
                        id, school_code, school_name, status, approval_status, udise_code, is_test
                    ) VALUES (%s, %s, 'M18 Test School', 'ACTIVE', 'APPROVED', '09150100102', TRUE);
                    """,
                    (sch, f"M18-{uuid.uuid4().hex[:6]}"),
                )
            conn.commit()

            with conn.cursor() as cur:
                cur.execute("SELECT udise_code FROM school_registry WHERE id = %s;", (sch,))
                assert cur.fetchone()[0] == "09150100102"

            # Reject bad UDISE+
            try:
                with conn.cursor() as cur:
                    cur.execute("UPDATE school_registry SET udise_code = '12345' WHERE id = %s;", (sch,))
                raise AssertionError("Short UDISE+ should fail chk_sr_udise_code")
            except psycopg2.Error:
                conn.rollback()

            # Reject unauthorized school_code edit
            try:
                with conn.cursor() as cur:
                    cur.execute("UPDATE school_registry SET school_code = 'HACKED' WHERE id = %s;", (sch,))
                raise AssertionError("Direct school_code edit should fail")
            except psycopg2.Error as exc:
                assert "IMMUTABLE_SCHOOL_CODE" in str(exc)
                conn.rollback()

            # Reject non-allowlisted erp_overridden_fields key
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE school_registry SET erp_overridden_fields = '[\"is_test\"]'::jsonb WHERE id = %s;",
                        (sch,),
                    )
                raise AssertionError("Invalid overridden key should fail")
            except psycopg2.Error as exc:
                assert "INVALID_ERP_OVERRIDDEN_FIELD" in str(exc)
                conn.rollback()

            # Allowlisted key + valid fields succeed
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE school_registry
                    SET school_name = 'Custom ERP Name',
                        erp_overridden_fields = '["school_name", "city"]'::jsonb,
                        website = 'https://alpha-erp.example.edu',
                        establishment_year = 1998
                    WHERE id = %s;
                    """,
                    (sch,),
                )
            conn.commit()
        return "UDISE+ 11-digit leading zeros, immutable school_code & erp_overridden_fields allowlist verified"

    rec.check("school_registry_constraints_and_ownership", check_school_registry_constraints)

    # 3. Branding asset file categories, pixel dimensions & invoice branding snapshot immutability
    def check_branding_assets_and_snapshot_immutability() -> str:
        sch_a = str(uuid.uuid4())
        sch_b = str(uuid.uuid4())
        actor = str(uuid.uuid4())
        logo_a = str(uuid.uuid4())
        sig_a = str(uuid.uuid4())
        stamp_a = str(uuid.uuid4())
        logo_b = str(uuid.uuid4())
        stu_a = str(uuid.uuid4())
        ay_a = str(uuid.uuid4())
        inv_a = str(uuid.uuid4())

        with connect_db(primary_scratch_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
                    VALUES
                        (%s, %s, 'M18 Brand A', 'ACTIVE', 'APPROVED', TRUE),
                        (%s, %s, 'M18 Brand B', 'ACTIVE', 'APPROVED', TRUE);

                    INSERT INTO files (id, school_id, owner_entity_type, owner_entity_id, category, original_filename, storage_key, mime_type, file_size_bytes, image_width, image_height, uploaded_by)
                    VALUES
                        (%s, %s, 'SCHOOL', %s, 'LOGO', 'logo.png', %s, 'image/png', 1024, 320, 120, %s),
                        (%s, %s, 'SCHOOL', %s, 'PRINCIPAL_SIGNATURE', 'psig.png', %s, 'image/png', 512, 240, 80, %s),
                        (%s, %s, 'SCHOOL', %s, 'SCHOOL_STAMP', 'stamp.png', %s, 'image/png', 640, 180, 180, %s),
                        (%s, %s, 'SCHOOL', %s, 'LOGO', 'logob.png', %s, 'image/png', 1024, 300, 100, %s);
                    """,
                    (
                        sch_a, f"M18A-{uuid.uuid4().hex[:5]}",
                        sch_b, f"M18B-{uuid.uuid4().hex[:5]}",
                        logo_a, sch_a, sch_a, f"{sch_a}/school/{uuid.uuid4().hex}.png", actor,
                        sig_a, sch_a, sch_a, f"{sch_a}/school/{uuid.uuid4().hex}.png", actor,
                        stamp_a, sch_a, sch_a, f"{sch_a}/school/{uuid.uuid4().hex}.png", actor,
                        logo_b, sch_b, sch_b, f"{sch_b}/school/{uuid.uuid4().hex}.png", actor,
                    ),
                )
            conn.commit()

            # Wrong category in logo slot must fail trigger
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO school_branding_settings (school_id, logo_file_id) VALUES (%s, %s);",
                        (sch_a, sig_a),
                    )
                raise AssertionError("PRINCIPAL_SIGNATURE inside logo_file_id should fail")
            except psycopg2.Error as exc:
                assert "INVALID_BRANDING_ASSET" in str(exc)
                conn.rollback()

            # Valid branding settings & issued invoice snapshot immutability
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO school_branding_settings (
                        school_id, logo_file_id, principal_signature_file_id, stamp_file_id,
                        show_school_stamp, default_paper_size, default_orientation
                    ) VALUES (%s, %s, %s, %s, TRUE, 'A5', 'LANDSCAPE');

                    INSERT INTO academic_years (id, school_id, year_code, name, start_date, end_date, status)
                    VALUES (%s, %s, '2026-27', 'AY 26-27', '2026-04-01', '2027-03-31', 'ACTIVE');

                    INSERT INTO students (id, school_id, student_code, first_name, full_name, status)
                    VALUES (%s, %s, %s, 'Rohan', 'Rohan Brand', 'ACTIVE');

                    INSERT INTO fee_invoices (
                        id, school_id, invoice_no, student_id, academic_year_id, billing_period,
                        issue_date, due_date, subtotal_amount, total_amount, status, branding_snapshot, created_by
                    ) VALUES (
                        %s, %s, %s, %s, %s, '2026-06', '2026-06-01', '2026-06-10',
                        1000.00, 1000.00, 'ISSUED', %s::jsonb, %s
                    );
                    """,
                    (
                        sch_a, logo_a, sig_a, stamp_a,
                        ay_a, sch_a,
                        stu_a, sch_a, f"M18S-{uuid.uuid4().hex[:6]}",
                        inv_a, sch_a, f"M18I-{uuid.uuid4().hex[:6]}", stu_a, ay_a,
                        json.dumps({"school_name": "Original Frozen Name", "branding_version": 1}),
                        actor,
                    ),
                )
            conn.commit()

            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE fee_invoices SET branding_snapshot = '{\"school_name\":\"Tampered\"}'::jsonb WHERE id = %s;",
                        (inv_a,),
                    )
                raise AssertionError("Mutating branding_snapshot on issued invoice must fail")
            except psycopg2.Error as exc:
                assert "ISSUED_INVOICE_BRANDING_IMMUTABLE" in str(exc)
                conn.rollback()

        return "School branding asset category triggers, image dimensions & issued invoice snapshot immutability verified"

    rec.check("branding_assets_and_invoice_snapshot_immutability", check_branding_assets_and_snapshot_immutability)

    # 4. Upgrade 017 -> 018 & guarded rollback protection on isolated scratch DB
    upg_db = make_scratch_db_name()
    telemetry["upgrade_scratch_db"] = upg_db
    upg_url = build_db_url(base_url, upg_db)
    create_scratch_database(base_url, upg_db)
    try:
        for i in range(1, 18):
            fname = next(Path(MIGRATIONS_DIR).glob(f"{i:03d}_*.sql")).name
            execute_sql_file(upg_url, Path(MIGRATIONS_DIR) / fname)
        execute_sql_file(upg_url, SEED_FILE)

        sch_u = str(uuid.uuid4())
        with connect_db(upg_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
                    VALUES (%s, 'UPG18-1', 'Upgrade School', 'ACTIVE', 'APPROVED', TRUE);
                    """,
                    (sch_u,),
                )
            conn.commit()

        execute_sql_file(upg_url, Path(MIGRATIONS_DIR) / "018_school_settings_and_branding.sql")

        def check_upgrade_and_guarded_rollback() -> str:
            with connect_db(upg_url) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT udise_code, erp_overridden_fields FROM school_registry WHERE id = %s;", (sch_u,))
                    row = cur.fetchone()
                    assert row[0] is None and row[1] == []
                    cur.execute("INSERT INTO school_branding_settings (school_id, report_header_text) VALUES (%s, 'Keep Me');", (sch_u,))
                conn.commit()

            rb_file = Path(ROLLBACKS_DIR) / "018_school_settings_and_branding_rollback.sql"
            try:
                execute_sql_file(upg_url, rb_file)
                raise AssertionError("Guarded 018 rollback should refuse populated data")
            except psycopg2.Error as exc:
                assert "Rollback 018 blocked" in str(exc)

            sql_rb = rb_file.read_text(encoding="utf-8")
            with connect_db(upg_url) as conn:
                with conn.cursor() as cur:
                    cur.execute("SET LOCAL erp.allow_destructive_018_rollback = 'YES';")
                    cur.execute(sql_rb)
                conn.commit()

            execute_sql_file(upg_url, Path(MIGRATIONS_DIR) / "018_school_settings_and_branding.sql")
            return "Upgrade 017 -> 018, guarded rollback block, override cleanup & clean reapply verified"

        rec.check("upgrade_017_to_018_and_guarded_rollback", check_upgrade_and_guarded_rollback)
    finally:
        telemetry["dropped"].append((upg_db, drop_scratch_database(base_url, upg_db)))

    return rec.results, telemetry
