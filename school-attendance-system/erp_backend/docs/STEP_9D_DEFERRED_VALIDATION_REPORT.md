# Step 9D Deferred Validation Report — Online PostgreSQL Validation & Controlled Pause

> **Status:** **`IMPLEMENTED — FINAL VALIDATION DEFERRED`**  
> **Scope:** Step 9D — Sibling Payments & Advance Fee (`9D.1`–`9D.6` implemented and locally accepted; `9D.7H` online PostgreSQL `16.15` validation paused by project owner approval)  
> **Schema Target:** `erp_db (001-019)` — Migrations & rollbacks `001`–`019` remain frozen (**zero** Migration `020` created)  
> **Next Milestone Prepared:** **Step 9E — Receipt Document Data and Management**

---

## 1. Executive Summary

Step 9D (`9D.1`–`9D.6`) family discovery, multi-sibling preview/collection, advance collection, and advance utilization APIs are **implemented** and previously passed full **local** Step 9D validation ([STEP_9D_VALIDATION_REPORT.md](STEP_9D_VALIDATION_REPORT.md): `427` backend PASS, `173` DB PASS / `5` historical PENDING, `55/55` Migration `019` integrity PASS, `9/9` rollback guard PASS).

During **Step 9D.7H** validation against the provisioned online PostgreSQL `16.15` environment over SSH tunnel (`127.0.0.1:15432`, `rolconnlimit = 5`, VPS `1 vCPU / 1.9 GiB RAM / 38 GB disk / no swap`), database migrations, batched DB regression, unconditional rollback guards, centralized pool stress tests, targeted concurrency tests, and combined Step 9 financial API suites passed, while full security/feature regression hit repeated SSH tunnel timeouts (`timeout expired` / `10061 Connection refused`) across multi-hour runs.

With explicit project owner approval, remaining Step `9D.7H` online validation is formally **paused and deferred**. Pending tests are **not** marked as passed. Preserved logs, `.pytest_cache`, backups, migration checksums, and scratch/permanent database boundaries remain intact so validation can resume cleanly or finalize during Step `9H` pre-production acceptance.

---

## 2. Verified Test Results

### 2.1 Permanent Online Database Readiness (`erp_db` & `erp_test_db`)

| Target | Result | Reference |
| :--- | :--- | :--- |
| `erp_db` (`erp_user`) | `AUTH_OK`, `0` tables preserved untouched, `PUBLIC` revoked | [ONLINE_POSTGRESQL_VALIDATION_REPORT.md](ONLINE_POSTGRESQL_VALIDATION_REPORT.md) |
| `erp_test_db` (`erp_test_user`) | `AUTH_OK`, forward migrations `001`–`019` + `seed.sql` PASS (`69` tables, `6` views, `303` indexes, `596` constraints, `99` triggers, `67` functions); `19/19` SHA-256 checksums matched | `%LOCALAPPDATA%\Temp\online_erp_test_migration_result.json` |
| `attendance_db` / `attendance_test_db` | Untouched | [ONLINE_POSTGRESQL_VALIDATION_REPORT.md](ONLINE_POSTGRESQL_VALIDATION_REPORT.md) |

### 2.2 Online Scratch Database (`erp_test_scratch_9d7`) — Completed Runs

| Validation Suite | Evidence Log / Telemetry | Exact Observed Result |
| :--- | :--- | :--- |
| **DB Regression — Batch Core** | `db_batch_core.json` | `81 PASS, 0 FAIL, 1 SKIPPED` (`id_counter_20_parallel_connections` deferred under `rolconnlimit = 5`), `5 historical PENDING` (`3m 56s`) |
| **DB Regression — Batch Mig1 (`012`–`015`)** | `db_batch_mig1.json` | `20 PASS, 0 FAIL, 0 SKIPPED, 0 PENDING` (`4m 53s`) |
| **DB Regression — Batch Mig2 (`016`–`019`)** | `01_db_mig2.log`, `db_batch_mig2.json` | `71 PASS, 0 FAIL, 0 SKIPPED, 0 PENDING`; `SCRATCH_DB=erp_test_scratch_9d7 DROPPED=True` |
| **DB Regression — Merged Online Total** | `01b_db_merge.log` | **`172 PASS, 0 FAIL, 1 SKIPPED, 5 historical PENDING`** |
| **Migration 019 Rollback Guards** | `test_rollback_019_guards.py` | **`9/9 PASS_REFUSAL`** + clean `007` schema restoration (`0 FAIL`, `1m 44s`) |
| **Step 9 Financial APIs (Initial Run)** | `02_backend_step9_financial.log` | `201 PASS, 40 FAIL, 27 ERROR` (`3682.94s`; failures traced to 15-min JWT expiry during long online RTTs) |
| **Auth Expiry Fix Targeted Check** | `02a_targeted_auth_fix.log` | **`11 PASS`** (`410.96s`) |
| **Step 9 Financial APIs (`--lf` Retry)** | `02b_backend_step9_lf_67.log` | **`67 PASS`** (`1879.27s`) -> **Combined online financial API coverage: `268/268`** (`201 + 67`; unified single-pass run deferred) |
| **Pool Exhaustion & Keepalive Suite** | `test_db_pool.py` | **`5 PASS`** (`44.60s`), `LEAKED_ERP_TEST_USER_CONNS: []` |
| **Targeted Concurrency Batch (Post Pool Fix)** | `03d_targeted_concurrency.log` | **`4/4 PASS`** (`618.96s`): admission conversion, enrollment capacity/roll race, duplicate promotion hold, billing generation concurrency |
| **Security Regression (Partial Online Passes)** | `03a_backend_security_regression.log`, `03a_backend_security_retry.log`, `03a_backend_security_lf_44.log`, `03a_backend_security_remaining_27.log` | Partial passes recorded (`21`, `6`, `13`, `5` passed across attempts) before SSH tunnel timeouts / `10061` interrupted remaining items |
| **Offline Pool/Safeguard/Config Verification & Compile** | Post-`pool.py` verification (`compileall` + offline unit suite) | `compileall` exit `0` (`16` modified `.py` files); offline unit run `21 PASS, 1 deselected` (`0.25s`, online readiness test excluded when run offline) |

---

## 3. Deferred & Pending Items (Explicitly Not Marked as Passed)

### 3.1 Remaining `25` Security & Feature Regression Tests

Derived from `erp_backend/.pytest_cache/v/cache/lastfailed` (`29` entries recorded prior to pause) minus the `4` concurrency tests already verified passing in `03d_targeted_concurrency.log` (`29 - 4 = 25`):

1. `tests/test_step5i_platform_auth.py::test_independent_super_admin_login_token_version_and_legacy_escalation_blocked`
2. `tests/test_step5i_platform_auth.py::test_individual_logout_logout_all_and_revoked_token_cleanup`
3. `tests/test_step5i_platform_auth.py::test_super_admin_cli_provisioning_management_and_last_admin_guard`
4. `tests/test_step7_enrollments_import_promotion.py::test_student_transfer_withdraw_graduate_and_pagination_bounds`
5. `tests/test_step7h_security_regression.py::test_class_without_section_roll_uniqueness_race_and_historical_roll_preservation`
6. `tests/test_step7h_security_regression.py::test_import_expiry_idempotency_conflict_file_limits_and_teacher_list_scoping`
7. `tests/test_step7i_comprehensive_profile.py::test_case_insensitive_roll_uniqueness_promotion_and_concurrency`
8. `tests/test_step7i_comprehensive_profile.py::test_comprehensive_admission_transfer_addresses_medical_identifiers_and_rollback`
9. `tests/test_step7i_comprehensive_profile.py::test_extended_bulk_import_csv_xlsx_and_backward_compatibility`
10. `tests/test_step8_billing_and_fees.py::test_billing_reports_and_rbac_entitlement_isolation_matrix`
11. `tests/test_step8_billing_and_fees.py::test_concessions_fixed_percentage_stacking_and_eligibility`
12. `tests/test_step8_billing_and_fees.py::test_custom_billing_periods_non_april_session_and_explicit_policy`
13. `tests/test_step8_billing_and_fees.py::test_fee_head_creation_update_deactivation_and_isolation`
14. `tests/test_step8_billing_and_fees.py::test_fee_structure_revision_lifecycle_and_overlap_protection`
15. `tests/test_step8_billing_and_fees.py::test_historical_invoice_preserved_on_revision_and_concession_revoke`
16. `tests/test_step8_billing_and_fees.py::test_invoice_document_data_authorization_precision_privacy_and_no_server_pdf`
17. `tests/test_step8_billing_and_fees.py::test_late_fee_modes_caps_duplicates_non_compounding_and_proration`
18. `tests/test_step8_billing_and_fees.py::test_one_time_fee_promotion_previous_dues_and_void_rules`
19. `tests/test_step8_billing_and_fees.py::test_preview_non_mutation_stale_expiry_and_zero_invoice_paid`
20. `tests/test_step8_billing_and_fees.py::test_student_overrides_opt_in_exempt_and_no_transport_hostel_autocharge`
21. `tests/test_step8i_school_settings_and_branding.py::test_attendance_only_school_can_manage_branding_but_blocked_from_erp_modules`
22. `tests/test_step8i_school_settings_and_branding.py::test_branding_logo_signatories_rbac_isolation_and_audit`
23. `tests/test_step8i_school_settings_and_branding.py::test_invoice_document_data_uses_centralized_branding_and_preserves_historical_snapshot`
24. `tests/test_step8i_school_settings_and_branding.py::test_restricted_school_files_and_shared_entitlement_grace_and_scope_guards`
25. `tests/test_step8i_school_settings_and_branding.py::test_school_settings_udise_validation_immutability_and_legacy_reset`

### 3.2 Pending Suites, HTTP Validation, Reconciliation & Audits

- **Pending Academic / API / Migration / Financial Suites (Online Scratch DB):**
  - `test_step6_academics.py`, `test_step6i_progression_history.py`
  - `test_api_infrastructure.py`, `test_authentication.py`, `test_migrations.py`
  - Safe non-20-thread subset of `test_id_generator.py` (`2` high-concurrency `20`-thread tests explicitly deferred under `rolconnlimit = 5`)
  - `test_legacy_sync.py` (explicitly deferred — legacy schema boundary)
  - Single-pass unified execution of Step 9 financial suites (`test_step9c_payments.py` + `test_step9d_*.py`) without `--lf` split
- **Live HTTP Validation:** `%LOCALAPPDATA%\Temp\http_smoke_step9d7h_online.py` against running `erp_backend` + `erp_test_scratch_9d7` not yet executed online.
- **Online Financial Reconciliation & Integrity Audit:** End-to-end online ledger/advance/payment/allocation reconciliation audit on `erp_test_scratch_9d7` deferred.
- **Protected File Hash & Host Metrics Refresh:** Final post-`9D.7H` protected SHA-256 verification and read-only SSH host telemetry (`CPU` / `RAM` / `disk` / `pg_stat_activity`) deferred. Pre-online baseline (`step9d_protected_hashes_before.json`: `7,439` hashes, `0` missing; frozen `001`–`019` migrations/rollbacks, `backend/`, `database/`, `desktop_app/`, `mobile_app/`, `deployment/` unchanged) remains intact.
- **Pre-Production Legacy Advisory (Preserved):** `attendance_db` / `attendance_test_db` `PUBLIC` schema privilege audit noted in [ONLINE_POSTGRESQL_VALIDATION_REPORT.md](ONLINE_POSTGRESQL_VALIDATION_REPORT.md).

---

## 4. SSH Tunnel Connectivity, Scratch DB Configuration & Timeout Safeguards

### 4.1 Observed Connectivity & Infrastructure Issues

- **SSH Tunnel Instability (`127.0.0.1:15432`):** Multi-hour test runs over SSH port forwarding experienced repeated `psycopg2.OperationalError: connection to server at "127.0.0.1", port 15432 failed: timeout expired` (including at `5315.81s` during `test_student_transfer_withdraw_graduate_and_pagination_bounds` setup/teardown and `20.19s` in `03a_backend_security_regression.log`) and `Connection refused (0x0000274D/10061)` (`03a_backend_security_lf_44.log`).
- **Resolved Test-Harness & Pool Root Causes During `9D.7H`:**
  - *JWT Expiry Under Slow Online RTT:* Production `15`-minute JWT lifetime was preserved while eliminating mid-suite `401 TOKEN_EXPIRED` errors via `FreshTokenDict` / `FreshEnvDict` / `build_step9_token_store` in `erp_backend/tests/conftest.py`.
  - *Connection Pool Budget vs `rolconnlimit = 5`:* `erp_backend/app/database/pool.py` now separates `pool_acquire_timeout` from `connect_timeout`, sets TCP keepalives (`keepalives=1`, `keepalives_idle=30`, `keepalives_interval=10`, `keepalives_count=3`), and translates `pgcode == "53300"` / `OperationalError` into `503 DATABASE_UNAVAILABLE`. Centralized test harness helpers (`ERP_DB_POOL_MAX <= 4`, `concurrent_auxiliary_conns`, `get_test_db_manager_kwargs`, `get_test_app_pool_overrides`, `get_test_thread_join_timeout`) and `try/yield/finally: close_all()` cleanup (`test_step8i_school_settings_and_branding.py`) eliminate pool leaks and role-limit contention (`03d_targeted_concurrency.log`: `4/4 PASS`).

### 4.2 Current Database & Environment Configuration

| Key / Resource | Configured Value / Role | Safety Boundary |
| :--- | :--- | :--- |
| PostgreSQL Engine | `16.15` (Ubuntu `24.04` via SSH tunnel `127.0.0.1:15432`) | Constrained role `rolconnlimit = 5`, `rolcreatedb = False` |
| `ERP_DATABASE_URL` | `erp_db` (owner `erp_user`, `PUBLIC` revoked) | `0` tables; protected against test writes/drops |
| `ERP_TEST_DATABASE_URL` | `erp_test_db` (owner `erp_test_user`, `PUBLIC` revoked) | Protected by `PROTECTED_DATABASES` & non-drop guards |
| `ERP_TEST_DATABASE_URL_LOCAL_BACKUP` | Local `127.0.0.1:5432/postgres` preserved | Local fallback preserved unchanged |
| `ERP_ONLINE_SCRATCH_DATABASE_URL` | Derived process-scoped target for `erp_test_scratch_9d7` | Requires explicit `ERP_ALLOW_ONLINE_DESTRUCTIVE_TESTS=1` |
| `erp_database/tests/run_all_tests.py` | Supports `--batch {all,core,mig1,mig2}` (`db_helpers.py`) | Auto-skips `20`-thread counter test in online mode |

---

## 5. Preserved Artifacts

All diagnostic logs, caches, backups, and checksums remain untouched:
- Manual execution logs: `%LOCALAPPDATA%\Temp\step9d7h_manual_logs\` (`01_db_mig2.log`, `01b_db_merge.log`, `02_backend_step9_financial.log`, `02a_targeted_auth_fix.log`, `02b_backend_step9_lf_67.log`, `03a_backend_security_regression.log`, `03a_backend_security_retry.log`, `03a_backend_security_lf_44.log`, `03d_targeted_concurrency.log`, `03a_backend_security_remaining_27.log`)
- Pytest failure cache: `erp_backend/.pytest_cache/v/cache/lastfailed` (`29` cached entries -> `25` remaining after `03d_targeted_concurrency.log`) and `%LOCALAPPDATA%\Temp\pytest_cache_step9d7h_target`
- DB batch JSON results: `%LOCALAPPDATA%\Temp\db_batch_core.json`, `db_batch_mig1.json`, `db_batch_mig2.json`
- Online audits & HTTP harness: `%LOCALAPPDATA%\Temp\online_erp_pg_audit_report.json`, `%LOCALAPPDATA%\Temp\online_erp_test_migration_result.json`, `%LOCALAPPDATA%\Temp\http_smoke_step9d7h_online.py`
- Config & rollback backups: `%LOCALAPPDATA%\Temp\erp_online_db_backups\` (`task2_20261206_192222`, `step9d7h_auth_fix_20261207_034729`, `step9d7h_pool_fix_20261207_051726`, `step9d7h_infra_audit_20261207_054310`)
- Frozen Migration `019` SHA-256: `b73c76bf9ddf35eb8f17e83c843acebdcb75710117bb202fae5f21b290eaa48f`; Rollback `019` SHA-256: `903fe1a6bf87f085188aa1f093b378b4db6c39eda822a9e7d0c94107cd64d50b`

---

## 6. Readiness for Step 9E — Receipt Document Data and Management

The repository is clean and ready to begin **Step 9E — Receipt Document Data and Management** without modifying schema migrations (`001`–`019` stay frozen):

1. **Scope Ready for Implementation:** Receipt structured `document-data` API (`GET /api/erp/payments/receipts/<receipt_id>/document-data`), receipt lookup/reprint metadata, and authorized receipt voiding/reissue workflows consuming immutable `receipts.payment_snapshot`, `allocation_snapshot`, and `branding_snapshot` (desktop-first rendering; zero server-side PDF/Excel generation).
2. **Mandatory Step 9E Security Dependency (Carry-Over from Task 7 / Step 9C):** Extend `SchoolSettingsService._is_branding_asset_referenced_in_history` (`erp_backend/app/services/school_settings_service.py`) to check `receipts.branding_snapshot` alongside `fee_invoices.branding_snapshot` so logos referenced on issued receipts remain retained on disk.
3. **Validation Guidance Going Forward:** Use local PostgreSQL (`127.0.0.1:5432`) for iterative Step `9E` development/security suites and run targeted/online scratch validation only when the SSH tunnel (`127.0.0.1:15432`) is stable or during consolidated Step `9H` acceptance.
