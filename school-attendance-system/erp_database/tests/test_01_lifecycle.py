"""Lifecycle tests: migrations 001-011, seed idempotency, object inventory, rollbacks, recreation."""

from __future__ import annotations

import time
from pathlib import Path

from db_helpers import (
    MIGRATION_FILES,
    MIGRATIONS_DIR,
    ROLLBACK_FILES,
    ROLLBACKS_DIR,
    SEED_FILE,
    TestSuiteRecorder,
    connect_db,
    execute_sql_file,
)

EXPECTED_TABLES = {
    "school_registry",
    "school_branding_settings",
    "staff_registry",
    "erp_users",
    "platform_super_admins",
    "erp_revoked_tokens",
    "id_entity_types",
    "id_counters",
    "erp_audit_logs",
    "platform_audit_logs",
    "modules",
    "features",
    "school_modules",
    "school_features",
    "school_subscriptions",
    "files",
    "academic_years",
    "classes",
    "sections",
    "subjects",
    "class_subjects",
    "class_teacher_assignments",
    "staff_profiles",
    "admission_applications",
    "students",
    "guardians",
    "student_guardians",
    "student_enrollments",
    "student_import_batches",
    "student_import_rows",
    "student_attendance",
    "student_medical_profiles",
    "fee_heads",
    "school_billing_policies",
    "billing_periods",
    "fee_structure_sets",
    "fee_structures",
    "student_fee_assignments",
    "student_fee_discounts",
    "late_fee_rules",
    "invoice_late_fee_applications",
    "invoice_generation_batches",
    "fee_invoices",
    "fee_invoice_items",
    "student_fee_ledger",
    "payment_idempotency_keys",
    "payments",
    "payment_allocations",
    "receipts",
    "refunds",
    "fee_adjustments",
    "payment_preview_batches",
    "student_advance_credits",
    "advance_credit_applications",
    "cashier_daily_closings",
    "grading_scales",
    "exams",
    "exam_schedules",
    "exam_marks",
    "eligibility_rules",
    "admit_cards",
    "vehicles",
    "transport_routes",
    "route_stops",
    "student_transport_assignments",
    "mobile_attendance_devices",
    "mobile_auth_nonces",
    "message_templates",
    "communication_messages",
    "communication_deliveries",
}

EXPECTED_VIEWS = {
    "v_student_directory",
    "v_student_fee_summary",
    "v_daily_collection_summary",
    "v_class_fee_dues",
    "v_exam_student_results",
    "v_transport_route_occupancy",
}

EXPECTED_FUNCTIONS = {
    "erp_set_updated_at",
    "erp_prevent_ledger_mutation",
    "erp_verify_payment_allocation_sum",
    "erp_set_module_subscription_scope",
    "erp_enforce_monotonic_token_version",
    "erp_validate_class_progression",
    "erp_validate_class_teacher_assignment",
    "erp_enforce_student_immutable_ids",
    "erp_validate_student_enrollment_integrity",
    "erp_validate_billing_period",
    "erp_validate_fee_structure_set",
    "erp_validate_student_fee_assignment",
    "erp_validate_late_fee_application",
    "erp_sync_fee_invoice_item_scope",
    "erp_enforce_fee_invoice_immutability",
    "erp_propagate_invoice_void_items",
    "erp_protect_immutable_fee_structure_line",
    "erp_validate_school_registry_018",
    "erp_validate_school_branding_files",
    "erp_protect_invoice_branding_snapshot",
    "erp_validate_advance_credit_creation",
    "erp_validate_advance_application",
    "erp_verify_advance_utilization_sum",
    "erp_protect_receipt_immutability",
    "erp_validate_payment_allocation",
    "erp_validate_refund_integrity",
    "erp_validate_fee_adjustment",
    "erp_reject_new_online_gateway",
    "erp_guard_cheque_state",
    "erp_prevent_payment_reversal_refund_overlap",
    "erp_protect_cashier_daily_closing",
    "erp_validate_mobile_device_transition",
    "erp_validate_transport_billing_link",
}


def collect_schema_inventory(db_url: str) -> dict:
    with connect_db(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT tablename
                FROM pg_tables
                WHERE schemaname = 'public'
                ORDER BY tablename;
                """
            )
            tables = [r[0] for r in cur.fetchall()]

            cur.execute(
                """
                SELECT viewname
                FROM pg_views
                WHERE schemaname = 'public'
                ORDER BY viewname;
                """
            )
            views = [r[0] for r in cur.fetchall()]

            cur.execute(
                """
                SELECT p.proname
                FROM pg_proc p
                JOIN pg_namespace n ON n.oid = p.pronamespace
                WHERE n.nspname = 'public'
                  AND p.proname LIKE 'erp_%'
                ORDER BY p.proname;
                """
            )
            functions = [r[0] for r in cur.fetchall()]

            cur.execute(
                """
                SELECT indexname
                FROM pg_indexes
                WHERE schemaname = 'public'
                ORDER BY indexname;
                """
            )
            indexes = [r[0] for r in cur.fetchall()]

            cur.execute(
                """
                SELECT DISTINCT t.tgname, c.relname
                FROM pg_trigger t
                JOIN pg_class c ON c.oid = t.tgrelid
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public'
                  AND NOT t.tgisinternal
                ORDER BY c.relname, t.tgname;
                """
            )
            triggers = [f"{r[1]}.{r[0]}" for r in cur.fetchall()]

            cur.execute(
                """
                SELECT table_name, column_name, data_type, numeric_precision, numeric_scale
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND data_type IN ('real', 'double precision');
                """
            )
            float_cols = cur.fetchall()

    return {
        "tables": tables,
        "views": views,
        "functions": functions,
        "indexes": indexes,
        "triggers": triggers,
        "float_columns": float_cols,
    }


def run_lifecycle_tests(db_url: str) -> tuple[list[dict], dict]:
    rec = TestSuiteRecorder("lifecycle")
    telemetry: dict = {
        "migrations_run1": [],
        "seed_run1": {},
        "seed_run2": {},
        "inventory_after_apply": {},
        "rollbacks": [],
        "inventory_after_rollback": {},
        "migrations_reapply": [],
        "seed_reapply": {},
        "inventory_after_reapply": {},
    }

    # 1. Apply migrations 001-011
    for fname in MIGRATION_FILES:
        fpath = Path(MIGRATIONS_DIR) / fname
        t0 = time.perf_counter()
        try:
            execute_sql_file(db_url, fpath)
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
            telemetry["migrations_run1"].append({"file": fname, "status": "PASS", "ms": elapsed_ms})
            rec.record(f"migration_apply:{fname}", "PASS", f"{elapsed_ms} ms")
        except Exception as exc:  # noqa: BLE001
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
            telemetry["migrations_run1"].append({"file": fname, "status": "FAIL", "ms": elapsed_ms, "error": str(exc)})
            rec.record(f"migration_apply:{fname}", "FAIL", str(exc))
            return rec.results, telemetry

    # 2. Seed run 1 & run 2 (idempotency)
    def _seed_counts() -> dict:
        with connect_db(db_url) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM id_entity_types;")
                id_types = cur.fetchone()[0]
                cur.execute("SELECT COUNT(*) FROM modules;")
                mods = cur.fetchone()[0]
                cur.execute("SELECT COUNT(*) FROM features;")
                feats = cur.fetchone()[0]
                return {"id_entity_types": id_types, "modules": mods, "features": feats}

    def run_seed_1() -> str:
        execute_sql_file(db_url, SEED_FILE)
        counts = _seed_counts()
        telemetry["seed_run1"] = counts
        assert counts == {"id_entity_types": 13, "modules": 16, "features": 14}, f"Unexpected counts: {counts}"
        return f"Seeded counts: {counts}"

    def run_seed_2() -> str:
        execute_sql_file(db_url, SEED_FILE)
        counts = _seed_counts()
        telemetry["seed_run2"] = counts
        assert counts == telemetry["seed_run1"], f"Not idempotent: {counts} vs {telemetry['seed_run1']}"
        return f"Idempotent counts preserved: {counts}"

    rec.check("seed_run_1", run_seed_1)
    rec.check("seed_idempotency_run_2", run_seed_2)

    # 3. Verify database objects
    def verify_objects() -> str:
        inv = collect_schema_inventory(db_url)
        telemetry["inventory_after_apply"] = {
            "table_count": len(inv["tables"]),
            "view_count": len(inv["views"]),
            "function_count": len(inv["functions"]),
            "index_count": len(inv["indexes"]),
            "trigger_count": len(inv["triggers"]),
            "float_columns": inv["float_columns"],
        }
        missing_tables = sorted(EXPECTED_TABLES - set(inv["tables"]))
        extra_tables = sorted(set(inv["tables"]) - EXPECTED_TABLES)
        missing_views = sorted(EXPECTED_VIEWS - set(inv["views"]))
        missing_funcs = sorted(EXPECTED_FUNCTIONS - set(inv["functions"]))
        assert not missing_tables, f"Missing tables: {missing_tables}"
        assert not extra_tables, f"Unexpected tables: {extra_tables}"
        assert not missing_views, f"Missing views: {missing_views}"
        assert not missing_funcs, f"Missing functions: {missing_funcs}"
        assert not inv["float_columns"], f"Float columns found: {inv['float_columns']}"
        return (
            f"tables={len(inv['tables'])}, views={len(inv['views'])}, "
            f"functions={len(inv['functions'])}, indexes={len(inv['indexes'])}, "
            f"triggers={len(inv['triggers'])}"
        )

    rec.check("verify_schema_objects_after_apply", verify_objects)

    # 4. Execute rollbacks in reverse order
    for fname in ROLLBACK_FILES:
        fpath = Path(ROLLBACKS_DIR) / fname
        t0 = time.perf_counter()
        try:
            execute_sql_file(db_url, fpath)
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
            telemetry["rollbacks"].append({"file": fname, "status": "PASS", "ms": elapsed_ms})
            rec.record(f"rollback:{fname}", "PASS", f"{elapsed_ms} ms")
        except Exception as exc:  # noqa: BLE001
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
            telemetry["rollbacks"].append({"file": fname, "status": "FAIL", "ms": elapsed_ms, "error": str(exc)})
            rec.record(f"rollback:{fname}", "FAIL", str(exc))
            return rec.results, telemetry

    def verify_clean_after_rollback() -> str:
        inv = collect_schema_inventory(db_url)
        telemetry["inventory_after_rollback"] = {
            "table_count": len(inv["tables"]),
            "view_count": len(inv["views"]),
            "function_count": len(inv["functions"]),
            "index_count": len(inv["indexes"]),
            "trigger_count": len(inv["triggers"]),
            "remaining_tables": inv["tables"],
            "remaining_views": inv["views"],
            "remaining_functions": inv["functions"],
        }
        assert len(inv["tables"]) == 0, f"Remaining tables: {inv['tables']}"
        assert len(inv["views"]) == 0, f"Remaining views: {inv['views']}"
        assert len(inv["functions"]) == 0, f"Remaining functions: {inv['functions']}"
        assert len(inv["triggers"]) == 0, f"Remaining triggers: {inv['triggers']}"
        return "All ERP tables, views, functions, and triggers removed cleanly."

    rec.check("verify_clean_after_rollback", verify_clean_after_rollback)

    # 5. Reapply all migrations and seed data
    for fname in MIGRATION_FILES:
        fpath = Path(MIGRATIONS_DIR) / fname
        t0 = time.perf_counter()
        execute_sql_file(db_url, fpath)
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
        telemetry["migrations_reapply"].append({"file": fname, "status": "PASS", "ms": elapsed_ms})

    rec.check(
        "reapply_migrations_001_019",
        lambda: f"Reapplied {len(telemetry['migrations_reapply'])} migrations cleanly",
    )

    def reapply_seed() -> str:
        execute_sql_file(db_url, SEED_FILE)
        counts = _seed_counts()
        telemetry["seed_reapply"] = counts
        assert counts == {"id_entity_types": 13, "modules": 16, "features": 14}
        inv = collect_schema_inventory(db_url)
        telemetry["inventory_after_reapply"] = {
            "table_count": len(inv["tables"]),
            "view_count": len(inv["views"]),
            "function_count": len(inv["functions"]),
            "index_count": len(inv["indexes"]),
            "trigger_count": len(inv["triggers"]),
        }
        assert telemetry["inventory_after_reapply"] == {
            k: v for k, v in telemetry["inventory_after_apply"].items() if k != "float_columns"
        }
        return f"Recreated schema identically: {telemetry['inventory_after_reapply']}"

    rec.check("reapply_seed_and_verify_recreation", reapply_seed)

    return rec.results, telemetry

