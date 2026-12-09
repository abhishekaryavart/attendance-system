# Step 2D — Final ERP Database Schema Validation Report

> **Date:** 2026-12-03 (UTC run: `2026-12-02 19:08 UTC`)  
> **Scope:** Schema validation, migration lifecycle, rollback/recreation, ID concurrency, multi-school isolation, financial integrity, and module/feature control (`erp_database/` only).  
> **Status:** **PASSED (Database Level)** — `66 PASS`, `0 FAIL`, `0 SKIPPED`, `5 PENDING BACKEND IMPLEMENTATION`.

---

## 1. Executive Summary

All 11 ERP SQL migrations (`001_core.sql` through `011_reports_views.sql`), `seed.sql`, and all 11 reverse rollback scripts (`011` down to `001`) executed cleanly against an isolated local PostgreSQL 18.4 scratch database (`erp_test_20261202_190837_b1deef`).

- Zero SQL schema defects were encountered; all 52 tables, 6 reporting views, 3 PL/pgSQL functions, 217 indexes, and 52 triggers created cleanly, rolled back to zero objects, and recreated identically.
- `seed.sql` is verified idempotent across repeated runs (`12` ID entity types, `15` modules, `8` features).
- 20 parallel database connections generated 300 atomic, non-reusable business IDs across two independent schools and multiple entity types with zero duplicates and zero gaps.
- Multi-school composite foreign keys, append-only ledger/allocation immutability triggers, deferred payment-allocation sum verification, and `NUMERIC(12,2)` constraints all enforced expected rejections at the PostgreSQL layer.
- Five behaviors requiring application/service code (`IDGenerator` Python class, advance double-spend guard, cumulative refund cap, JWT RBAC/module-gate middleware, and legacy read-only sync) are explicitly classified as **PENDING BACKEND IMPLEMENTATION** for Step 3.

---

## 2. Local Environment Verification

| Item | Verified Value |
| :--- | :--- |
| Operating System | Windows |
| Python Executable | `C:\Python314\python.exe` (Python 3.14.6) |
| PostgreSQL Driver | `psycopg2` 2.9.12 (pre-installed in `C:\Python314`) |
| Git Repository Status | Not a Git repository (no `.git` directory) |
| `ERP_TEST_DATABASE_URL` Source | Windows User Environment (`HKEY_CURRENT_USER\Environment`) |
| URL Host / Port Verification | `host=127.0.0.1`, `port=5432`, `scheme=postgresql`, `db=postgres` (credentials masked) |
| Existing App Venv (`.venv312`) | Untouched |

---

## 3. Database Connection Status

Verified via `SELECT version(), current_database(), host(inet_server_addr()), inet_server_port();`:

- **Server Version:** `PostgreSQL 18.4 on x86_64-windows, compiled by msvc-19.44.35227, 64-bit`
- **Maintenance Database:** `postgres`
- **Server Address / Port:** `127.0.0.1:5432` (direct local instance, not SSH tunnel)
- **Scratch Database Used:** `erp_test_20261202_190837_b1deef`

---

## 4. Migration-Wise Execution Results

All 11 migrations executed sequentially on the fresh scratch database (`erp_test_20261202_190837_b1deef`):

| Order | Migration File | Initial Apply Status | Initial Time (ms) | Reapply Status | Reapply Time (ms) |
| :---: | :--- | :---: | :---: | :---: | :---: |
| 1 | `migrations/001_core.sql` | PASS | 228.32 | PASS | 120.59 |
| 2 | `migrations/002_module_control.sql` | PASS | 212.64 | PASS | 90.66 |
| 3 | `migrations/003_files.sql` | PASS | 73.97 | PASS | 71.53 |
| 4 | `migrations/004_academics.sql` | PASS | 113.03 | PASS | 107.73 |
| 5 | `migrations/005_students.sql` | PASS | 247.33 | PASS | 143.03 |
| 6 | `migrations/006_billing.sql` | PASS | 216.81 | PASS | 114.78 |
| 7 | `migrations/007_payments.sql` | PASS | 238.34 | PASS | 125.50 |
| 8 | `migrations/008_exams.sql` | PASS | 211.53 | PASS | 104.78 |
| 9 | `migrations/009_transport.sql` | PASS | 198.57 | PASS | 88.62 |
| 10 | `migrations/010_communication.sql` | PASS | 85.91 | PASS | 88.14 |
| 11 | `migrations/011_reports_views.sql` | PASS | 84.78 | PASS | 158.21 |

### Seed Execution & Idempotency

| Execution | `id_entity_types` | `modules` | `features` | Status |
| :--- | :---: | :---: | :---: | :---: |
| `seed.sql` (Run 1) | 12 | 15 | 8 | PASS |
| `seed.sql` (Run 2 — Idempotency) | 12 | 15 | 8 | PASS |
| `seed.sql` (Post-Recreation) | 12 | 15 | 8 | PASS |

---

## 5. Rollback and Recreation Results

All 11 rollback scripts executed in reverse order (`011` -> `001`), leaving 0 ERP tables, 0 views, 0 `erp_*` functions, 0 indexes, and 0 triggers:

| Order | Rollback File | Status | Time (ms) |
| :---: | :--- | :---: | :---: |
| 1 | `rollbacks/011_reports_views_rollback.sql` | PASS | 48.23 |
| 2 | `rollbacks/010_communication_rollback.sql` | PASS | 64.61 |
| 3 | `rollbacks/009_transport_rollback.sql` | PASS | 69.49 |
| 4 | `rollbacks/008_exams_rollback.sql` | PASS | 81.70 |
| 5 | `rollbacks/007_payments_rollback.sql` | PASS | 95.22 |
| 6 | `rollbacks/006_billing_rollback.sql` | PASS | 81.81 |
| 7 | `rollbacks/005_students_rollback.sql` | PASS | 210.54 |
| 8 | `rollbacks/004_academics_rollback.sql` | PASS | 83.54 |
| 9 | `rollbacks/003_files_rollback.sql` | PASS | 57.16 |
| 10 | `rollbacks/002_module_control_rollback.sql` | PASS | 78.96 |
| 11 | `rollbacks/001_core_rollback.sql` | PASS | 200.50 |

Post-rollback check (`pg_tables`, `pg_views`, `pg_proc`, `pg_indexes`, `pg_trigger` in `public` schema): **0 / 0 / 0 / 0 / 0** (PASS).  
Post-recreation check (`001`–`011` + `seed.sql`): **52 tables, 6 views, 3 functions, 217 indexes, 52 triggers** — identical to initial apply (PASS).

---

## 6. Module-Wise Schema Validation

| Migration / Module | Tables / Views Verified | Key Constraints & Triggers Verified | Status |
| :--- | :--- | :--- | :---: |
| `001_core.sql` (`SCHOOL`, `STAFF`, Core) | `school_registry`, `staff_registry`, `erp_users`, `id_entity_types`, `id_counters`, `erp_audit_logs`, `platform_audit_logs` (7 tables) | `erp_set_updated_at()`, `uq_id_counters_school_entity`, unique `school_code`/`user_code`/`username` | PASS |
| `002_module_control.sql` (Control & SaaS) | `modules`, `features`, `school_modules`, `school_features`, `school_subscriptions` (5 tables) | `uq_school_active_subscription`, `chk_sub_dates`, `chk_sub_grace_dates` | PASS |
| `003_files.sql` (`FILES`) | `files` (1 table) | `storage_key` unique, `file_size_bytes > 0`, `chk_files_soft_delete` | PASS |
| `004_academics.sql` (Academics & Staff HR) | `academic_years`, `classes`, `sections`, `subjects`, `class_subjects`, `staff_profiles` (6 tables) | Composite FKs `(school_id, x_id)`, `uq_academic_years_one_current`, `uq_staff_registry_school_id` | PASS |
| `005_students.sql` (`ADMISSION`, `STUDENTS`, `STUDENT_ATTENDANCE`) | `admission_applications`, `students`, `guardians`, `student_guardians`, `student_enrollments`, `student_import_batches`, `student_import_rows`, `student_attendance` (8 tables) | `student_code` unique, `uq_files_school_id`, composite FKs across `students`/`guardians`/`enrollments`/`attendance` | PASS |
| `006_billing.sql` (`BILLING`) | `fee_heads`, `fee_structures`, `student_fee_discounts`, `fee_invoices`, `fee_invoice_items`, `student_fee_ledger` (6 tables) | `erp_prevent_ledger_mutation()` on `student_fee_ledger`, `chk_invoice_paid_cap`, `chk_discount_pct` | PASS |
| `007_payments.sql` (`PAYMENTS`) | `payment_idempotency_keys`, `payments`, `payment_allocations`, `receipts`, `refunds`, `fee_adjustments` (6 tables) | `erp_prevent_ledger_mutation()` on `payment_allocations`, deferred `erp_verify_payment_allocation_sum()`, `uq_receipts_one_per_payment`, `uq_payments_school_idemp` | PASS |
| `008_exams.sql` (`EXAMS`, `ADMIT_CARDS`) | `grading_scales`, `exams`, `exam_schedules`, `exam_marks`, `eligibility_rules`, `admit_cards` (6 tables) | `chk_marks_absent`, `uq_admit_cards_exam_student`, composite FK to `eligibility_rules` and `files` | PASS |
| `009_transport.sql` (`TRANSPORT`) | `vehicles`, `transport_routes`, `route_stops`, `student_transport_assignments` (4 tables) | `uq_route_stops_order`, `uq_sta_student_year`, composite school-scoped FKs | PASS |
| `010_communication.sql` (`COMMUNICATION`) | `message_templates`, `communication_messages`, `communication_deliveries` (3 tables) | `uq_msg_templates_key_channel`, cascade delete on deliveries with composite `(school_id, message_id)` FK | PASS |
| `011_reports_views.sql` (`REPORTS`) | `v_student_directory`, `v_student_fee_summary`, `v_daily_collection_summary`, `v_class_fee_dues`, `v_exam_student_results`, `v_transport_route_occupancy` (6 views) | Every view exposes `school_id` and enforces school-scoped joins | PASS |

---

## 7. Total Database Object Counts

Verified directly from PostgreSQL system catalogs (`pg_tables`, `pg_views`, `pg_proc`, `pg_indexes`, `pg_trigger` in `public` schema):

| Object Type | Initial Apply | After Rollback (`011`->`001`) | After Recreation |
| :--- | :---: | :---: | :---: |
| Tables | 52 | 0 | 52 |
| Views | 6 | 0 | 6 |
| Functions (`erp_*`) | 3 | 0 | 3 |
| Indexes (incl. PK/unique indexes) | 217 | 0 | 217 |
| Triggers (non-internal) | 52 | 0 | 52 |
| Floating-point columns (`real` / `double precision`) | 0 | 0 | 0 |

---

## 8. ID Counter & Concurrency Test Results

1. **Seeded Entity Configuration (`id_entity_types`):** Verified all 12 entity types match required prefix and digit lengths (`STUDENT:S:4`, `CASHIER:C:3`, `INVOICE:INV:6`, `PAYMENT:PAY:6`, `RECEIPT:RCP:6`, `ADMIT_CARD:ADM:6`, `REFUND:REF:6`, `ADJUSTMENT:ADJ:6`, `APPLICATION:APP:6`, `EXAM:EXM:4`, `VEHICLE:VEH:3`, `ROUTE:RTE:3`) and expected ID formats (`DSVV-1009-S-0001`, `DSVV-1009-C-001`, `DSVV-1009-INV-000001`, `DSVV-1009-PAY-000001`, `DSVV-1009-RCP-000001`). **PASS**
2. **20-Connection Concurrency Test:** 20 simultaneous `psycopg2` connections synchronized with `threading.Barrier(20)`, each executing 5 atomic `INSERT ... ON CONFLICT (school_id, entity_type) DO UPDATE SET last_serial = id_counters.last_serial + 1 RETURNING ...` increments across 3 counters:
   - `DSVV-1009:STUDENT`: `100` generated (`DSVV-1009-S-0001` .. `DSVV-1009-S-0100`), 0 duplicates, 0 gaps.
   - `DSVV-1009:INVOICE`: `100` generated (`DSVV-1009-INV-000001` .. `DSVV-1009-INV-000100`), 0 duplicates, 0 gaps.
   - `ALPH-2001:STUDENT`: `100` generated (`ALPH-2001-S-0001` .. `ALPH-2001-S-0100`), 0 duplicates, 0 gaps.
   - Total: 300 atomic increments, 0 errors/deadlocks. **PASS**
3. **Rollback & Independence Behavior:** Rolled-back increments did not advance committed state; committed `DSVV-1009-PAY-000001` followed by rolled-back serial 2 yielded `DSVV-1009-PAY-000002` on next commit (no reuse of committed IDs); `DSVV-1009-C-001` remained independent. **PASS**
4. **Python `IDGenerator` Service:** **PENDING BACKEND IMPLEMENTATION** (Step 3).

---

## 9. Multi-School Isolation Test Results

Tested with two independent synthetic schools (`ISO-A-1009`, `is_test=FALSE`; `ISO-B-1002`, `is_test=TRUE`):

- **NULL `school_id` rejection (`23502`):** Verified on `students`, `fee_invoices`, `erp_audit_logs`. **PASS**
- **Invalid `school_id` FK rejection (`23503`):** Verified on `classes` (`classes_school_id_fkey`). **PASS**
- **Cross-school composite FK rejections (`23503`):**
  - `student_enrollments` (`fk_enrollments_student`) — **PASS**
  - `student_guardians` (`fk_sg_guardian`) — **PASS**
  - `fee_invoices` (`fk_fi_student`) — **PASS**
  - `fee_invoice_items` (`fk_fii_head`) — **PASS**
  - `payment_allocations` (`fk_pa_student`) — **PASS**
  - `class_subjects` (`fk_cs_subject`) — **PASS**
  - `sections` (`fk_sections_class_teacher`) — **PASS**
  - `student_transport_assignments` (`fk_sta_route`) — **PASS**
  - `admit_cards` (`fk_ac_exam`) — **PASS**
  - `communication_deliveries` (`fk_cd_message`) — **PASS**
- **Duplicate identifier rejections (`23505`):** `school_registry.school_code`, `students.student_code`, `classes(school_id, class_code)`. **PASS**
- **Overlapping live subscription rejection (`23505`):** Second `TRIAL`/`ACTIVE`/`GRACE` row on same school blocked by `uq_school_active_subscription`. **PASS**
- **Report view separation:** All 6 views (`v_student_directory`, `v_student_fee_summary`, `v_daily_collection_summary`, `v_class_fee_dues`, `v_exam_student_results`, `v_transport_route_occupancy`) verified to expose `school_id` and return strictly school-scoped rows. **PASS**

---

## 10. Financial Integrity Test Results

| Test Case | Outcome | Evidence / Constraint |
| :--- | :---: | :--- |
| All monetary columns use `NUMERIC` (no float) | PASS | 27 monetary/amount columns verified `numeric`; 0 `real`/`double precision` columns |
| Opening balance + single invoice + full payment | PASS | `OPENING` ledger entry + `fee_invoices` + `payments` + `payment_allocations` + `receipts` + `PAYMENT` ledger entry |
| Partial payment + 3-sibling family payment + 1 receipt | PASS | 1 `payments` row (`is_family_payment=TRUE`) -> 3 `payment_allocations` -> 1 `receipts` row |
| Duplicate receipt per payment rejected | PASS | `uq_receipts_one_per_payment` |
| Invalid allocation sum rejected at `COMMIT` | PASS | Deferred trigger `erp_verify_payment_allocation_sum()` raised `allocation sum mismatch` |
| Duplicate payment `idempotency_key` rejected | PASS | `uq_payments_school_idemp` |
| Advance payment credit & future invoice adjustment | PASS | `ADVANCE_CREDIT` + `ADVANCE_APPLIED` ledger rows + `fee_invoices.adjusted_amount` |
| Duplicate advance utilization guard | PENDING | **PENDING BACKEND IMPLEMENTATION** (transactional advance-balance service) |
| Discount (>100%) and negative late-fine constraints | PASS | `chk_discount_pct` and `fee_structures.late_fee_per_day >= 0` |
| Refund and fee adjustment records | PASS | `refunds` and `fee_adjustments` validated |
| Cumulative refund cap <= payment total | PENDING | **PENDING BACKEND IMPLEMENTATION** (refund/reversal backend service) |
| Concurrent payments & overpayment prevention | PASS | 2 concurrent `FOR UPDATE` workers -> `['COMMITTED', 'BLOCKED_BY_BALANCE_CHECK']`; direct DB update blocked by `chk_invoice_paid_cap` |
| Invalid negative and zero amounts rejected | PASS | 5 negative/zero inserts blocked by `CHECK` constraints across invoices, payments, ledger, refunds, adjustments |
| Append-only `student_fee_ledger` & `payment_allocations` immutability | PASS | `UPDATE` and `DELETE` on both tables blocked by `erp_prevent_ledger_mutation()` (`P0001`) |

---

## 11. Module and Feature Control Validation

- **Catalogs & School Overrides:** `modules` (15) and `features` (8) seeded; `school_modules` and `school_features` (with JSONB `config`) validated per school. **PASS**
- **Subscriptions & Grace Policy:** `school_subscriptions` validity (`chk_sub_dates`), grace window (`chk_sub_grace_dates`), `grace_policy`, and single live subscription index verified. **PASS**
- **Admit Card Eligibility & Audit Logs:** `eligibility_rules` -> `admit_cards` linkage (`eligibility_rule_id`, `eligibility_overridden`, `override_reason`), school-scoped `erp_audit_logs`, and global `platform_audit_logs` verified. **PASS**
- **Test School Identification:** `school_registry.is_test` verified (`DSVV-1009` `FALSE`, `ES-1003` `TRUE`). **PASS**
- **Runtime API Enforcement & Legacy Sync:**
  - JWT RBAC, module/feature middleware, subscription grace enforcement, admit-card fee-gate logic: **PENDING BACKEND IMPLEMENTATION** (Step 3).
  - Read-only legacy sync mapping `ES*-1002..1008` to `is_test = TRUE`: **PENDING BACKEND IMPLEMENTATION** (Step 3).

---

## 12. Actual Test Counts

| Status | Count |
| :--- | :---: |
| **PASS** | **66** |
| **FAIL** | **0** |
| **SKIPPED** | **0** |
| **PENDING BACKEND IMPLEMENTATION** | **5** |
| **Total Tracked Checks** | **71** |

---

## 13. Files Created and Modified

All files created/modified are strictly inside `erp_database/`:

- Created: [erp_database/PROJECT_RULES.md](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/PROJECT_RULES.md)
- Created: [erp_database/tests/db_helpers.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/tests/db_helpers.py)
- Created: [erp_database/tests/test_01_lifecycle.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/tests/test_01_lifecycle.py)
- Created: [erp_database/tests/test_02_id_counters.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/tests/test_02_id_counters.py)
- Created: [erp_database/tests/test_03_isolation.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/tests/test_03_isolation.py)
- Created: [erp_database/tests/test_04_financial.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/tests/test_04_financial.py)
- Created: [erp_database/tests/test_05_module_control.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/tests/test_05_module_control.py)
- Created: [erp_database/tests/run_all_tests.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/tests/run_all_tests.py)
- Created (test telemetry artifact): [erp_database/tests/last_validation_results.json](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/tests/last_validation_results.json)
- Created: [erp_database/STEP_2D_VALIDATION_REPORT.md](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/STEP_2D_VALIDATION_REPORT.md)
- Existing migrations (`001`–`011`), rollbacks (`001`–`011`), `seed.sql`, and `README.md`: **Unmodified** (no schema bugs found).

---

## 14. Root Causes and Applied Fixes

- **Schema SQL:** `0` defects encountered during migration, seed, rollback, recreation, concurrency, isolation, financial, and module-control execution; no SQL file edits were required.
- **Test Harness Fixes During Step 2D Execution:**
  1. `db_helpers.py`: Switched `inet_server_addr()::text` (which returned `127.0.0.1/32`) to `host(inet_server_addr())`.
  2. `test_05_module_control.py`: Assigned distinct `school_code` (`MOD-1009` / `ES-1003`) to avoid colliding with `DSVV-1009` inserted earlier by `test_02_id_counters.py` in the same scratch database.
  3. `test_04_financial.py`: Fixed `verify_numeric_types()` filter to check actual monetary table columns (excluding `uuid`/`boolean`/`text` columns with `fee`/`marks` substrings), removed unescaped `%` literal in SQL string, and switched `psycopg2.RaiseException` to `psycopg2.errors.RaiseException`.
- **Minor Non-Blocking Doc Note:** `seed.sql` line 7 comment states `7 controllable feature keys` while `seed.sql` inserts `8` rows (matching `README.md`), and `002_module_control.sql` line 53 comment omits `ADMIT_CARD_FEE_GATE`. Left SQL files untouched to preserve validated checksums.

---

## 15. Remaining Risks and Backend Implementation Requirements

1. **Same-School Cross-Entity Consistency:** Composite FKs prevent all cross-school links (`school_id`), while within a single school, backend services must ensure `payment_allocations.student_id == fee_invoices.student_id` and `route_stops.route_id == student_transport_assignments.route_id`.
2. **Backend Transactional Guarantees (Step 3):**
   - Implement `IDGenerator` service using atomic `INSERT ... ON CONFLICT (school_id, entity_type) DO UPDATE`.
   - Use `SELECT ... FOR UPDATE` on `fee_invoices` and student advance balances before applying payments or advance credits.
   - Enforce cumulative `refunds <= payment.total_amount` and adjust invoice/ledger state via reversal entries.
   - Enforce JWT RBAC, `school_modules`, `school_features`, `school_subscriptions` grace policies, and `ADMIT_CARD_FEE_GATE`.
   - Implement read-only `LEGACY_DB_READONLY_URL` sync marking `ES*-1002..1008` as `is_test = TRUE` and excluding `is_test = TRUE` from default production reports.
3. **Audit Log Immutability:** `erp_audit_logs` and `platform_audit_logs` rely on backend append-only usage (no DB mutation trigger, unlike `student_fee_ledger` and `payment_allocations`).

---

## 16. Scratch Database Cleanup Confirmation

- Created and tested exclusively against `erp_test_20261202_190837_b1deef`.
- Teardown confirmed `DROPPED=True`.
- Post-run `pg_database` verification confirmed:
  - `REMAINING_SCRATCH_DBS: []`
  - `EXISTING_DBS: ['postgres', 'sdc_sso']` (no existing databases dropped or modified).

---

## 17. Existing Application Preservation Confirmation

Verified zero modifications in `backend/`, `database/`, `desktop_app/`, `mobile_app/`, `deployment/`, `build/`, `dist/`, and `dist_debug/` (including `dist/AttendanceSystem.exe` and `dist/AttendanceSystemDebug.exe`). Legacy `attendance_db` and production services were not touched or queried.

---

## 18. Recommended Readiness for Step 3

**READY FOR STEP 3 (with project owner approval):**  
The `erp_db` schema (`001`–`011` + `seed.sql`) is validated end-to-end at the PostgreSQL layer and ready to back `erp_backend/` (port `5001`, `ERP_DATABASE_URL`) in Step 3. Do not start Step 3 until approved.

