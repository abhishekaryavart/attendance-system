# Step 9C.6 Validation Report — Manual Payment Collection API (`9C.1–9C.5`)

> **Checkpoint Date:** 2026-12-06  
> **Scope:** Validation-only comprehensive review of Steps `9C.1`–`9C.5` (Read-Only Outstanding Dues, Expiring Preview, Atomic Confirmation, and Payment History/RBAC/Security). No new features or silent bugfixes applied.  
> **Project Root:** `E:\school attendance app\school-attendance-system`

---

## 1. Source & Security Review Findings

Reviewed [payment_repository.py](../app/repositories/payment_repository.py), [payment_service.py](../app/services/payment_service.py), [payments.py](../app/api/payments.py), and [permissions.py](../app/auth/permissions.py):

- **Endpoints Verified (`7` Routes):**
  1. `GET /api/erp/payments/students/<student_id>/outstanding` (`payments:read`)
  2. `GET /api/erp/payments/students/<student_id>/history` (`payments:read`)
  3. `GET /api/erp/payments` (`payments:read`)
  4. `GET /api/erp/payments/<payment_id>` (`payments:read`)
  5. `GET /api/erp/payments/<payment_id>/allocations` (`payments:read`)
  6. `POST /api/erp/payments/preview` (`payments:preview`)
  7. `POST /api/erp/payments` (`payments:collect`)
- **Tenant & Actor Isolation:** All queries bind `school_id = %s` inside parameterized SQL and enforce `enforce_tenant_school_scope`. `CASHIER` history/detail/allocation SQL clauses strictly append `collected_by = %s AND collected_by_role = 'CASHIER'`, deny explicit `cashier_id` filtering (`403 INSUFFICIENT_PERMISSION`), and return safe `404` on inaccessible records without revealing cross-school or other-cashier existence.
- **Entitlement & Grace Enforcement:** Every route uses `@require_entitlement("PAYMENTS", domain_scope="ERP")` (never `ANY`). `MODULE_DISABLED`, `SUBSCRIPTION_INACTIVE` (`EXPIRED` / `LOCKED`), `SUBSCRIPTION_GRACE_READ_ONLY`, and `SUBSCRIPTION_GRACE_BILLING_BLOCKED` block payment writes while preserving authorized `READ_ONLY`/`BLOCK_BILLING` history reads.
- **Input & Manual-Only Controls:** Uses finite `Decimal` (`NUMERIC(12,2)`, rejects floats, `NaN`, `Infinity`, overflow, and `> 2` decimal places without rounding), caps JSON body at `64 KB`, allocations at `100`, and pagination at `50`/`100`, enforces manual confirmation (`confirmed_received is True`), rejects `ONLINE_GATEWAY`/`CHEQUE`/card PAN/`CVV`/`PIN`/`OTP`/credentials, and leaks zero PHI/government identifiers.
- **Transaction Revalidation:** `confirm_payment` re-verifies active actor inside the DB transaction, validates creator binding on `payment_preview_batches FOR UPDATE`, locks `fee_invoices` in ascending UUID order, and verifies live `state_fingerprint` before committing.

---

## 2. Full Backend Pytest Results & Step 9C.6H Correction

- **Initial Step 9C.6 Run:** `238 passed, 1 failed, 0 skipped` (`239` collected).
  - **Root Cause:** Early Step 1–2 test `erp_backend/tests/test_api_infrastructure.py::test_json_404_405_no_duplicate_v1_or_business_endpoints` (`L105–L117`) included `"/api/erp/payments"` in its tuple of intentionally unregistered paths expecting `404 NOT_FOUND`. Step 9C.5 intentionally registered `GET /api/erp/payments` behind `@require_permissions("payments:read", scope="school")`, causing unauthenticated `GET /api/erp/payments` to return HTTP `401 AUTHENTICATION_REQUIRED`.
- **Approved Step 9C.6H Infrastructure Test Correction (Backup: `step9c6h_backup_20261206_053000`):**
  1. In `test_json_404_405_no_duplicate_v1_or_business_endpoints`, replaced `"/api/erp/payments"` with `"/api/erp/transport"` (verified absent from `app.url_map`), preserved all 404/405 JSON envelope assertions, and added explicit checks asserting zero `/api/v1/` routes and zero duplicate `(rule, method)` pairs across `app.url_map`.
  2. Added `test_payment_routes_registered_unique_and_require_auth` verifying all `7` Step 9C payment `(method, route)` pairs are registered uniquely without duplicates, and unauthenticated `GET /api/erp/payments` and `POST /api/erp/payments` return HTTP `401` with standard JSON error envelopes (`success=False`, `error.code="AUTHENTICATION_REQUIRED"`, non-empty `error.message` and `request_id`).
- **Targeted Re-run (`pytest erp_backend\tests\test_api_infrastructure.py -v`):** **`8 passed, 0 failed`** (`7.49s`).
- **Final Full Backend Re-run (`.\erp_backend\.venv\Scripts\python.exe -m pytest erp_backend\tests -v`):** **`240 passed, 0 failed, 0 skipped`** (`240` collected in `300.94s`; `test_step9c_payments.py`: `81/81` PASS, `test_api_infrastructure.py`: `8/8` PASS).

---

## 3. Database Regression & Rollback Guard Results

- **Database Validation (`C:\Python314\python.exe erp_database\tests\run_all_tests.py`):**
  - `173` **PASS**, `0` **FAIL**, `0` **SKIPPED**, `5` historical `PENDING` (`SCRATCH_DROPPED=True`).
  - Historical `PENDING` items remain unchanged from Step 3–9B: `id_counters::python_id_generator_service`, `financial_integrity::prevent_duplicate_advance_utilization_business_guard`, `financial_integrity::refund_cap_against_payment_total`, `module_and_feature_control::api_permission_and_module_gate_enforcement`, `module_and_feature_control::legacy_registry_sync_is_test_mapping`.
- **Migration 019 Rollback Guards (`C:\Python314\python.exe erp_database\tests\test_rollback_019_guards.py`):**
  - **9/9** unconditional guard checks **PASS** (`override=YES` cannot bypass), plus clean 019 rollback to exact 007 constraints/function/triggers verified (`ALL_UNCONDITIONAL_GUARD_TESTS=PASS`, `SCRATCH_DROPPED=True`).

---

## 4. Financial Integrity, Concurrency & Atomic Rollback Evidence

- **Financial Integrity:** Full/partial/multi-invoice/previous-session collections verified. Mixed-session payments persist `payments.academic_year_id = NULL` (`test_collect_24`), while allocations and `student_fee_ledger` `PAYMENT`/`CREDIT` rows retain per-invoice academic years (`test_collect_05`). Preview incurs zero financial mutations (`test_preview_22`), allocation sums match `payments.allocated_amount`, 1 immutable `receipts` row (`pdf_file_id IS NULL`) is generated per payment (`test_collect_08`), and history APIs separate `original_amounts` from `current_financial_state` (`net_settled_amount = 0.00` for unsettled/reversed rows).
- **Concurrency & Idempotency (`ThreadPoolExecutor` + `threading.Barrier` on independent pooled connections):**
  - Concurrent identical confirmation (`test_collect_12`): `[200, 201]`, `1` payment, `1` receipt.
  - Concurrent overpayment previews (`test_collect_13`): `[201, 409]`, `fee_invoices.paid_amount` capped cleanly.
  - Concurrent duplicate preview execution (`test_collect_14`): `[201, 409]`, `1` payment, failed branch leaves `0` reserved `payment_idempotency_keys`.
  - Stale/expired/mismatched preview/unauthorized replay rejected cleanly (`test_collect_15`–`19`); replay preserves cache `replay_note` and succeeds post-expiry (`test_collect_10`).
  - Two distinct previews targeting different invoices of the same student remain serialized safely via student-level `state_fingerprint` (`total_outstanding_before` + `outstanding_invoice_count`).
- **Atomic Rollbacks (Test-only `monkeypatch` injection):**
  - Failures after payment insert (`test_collect_25`), after allocation+ledger insert (`test_collect_26`), after receipt insert (`test_collect_27`), and during PostgreSQL deferred constraint validation at `COMMIT` (`test_collect_28`, `409 DB_RULE_VIOLATION`) roll back `payments`, `payment_allocations`, `student_fee_ledger`, `fee_invoices`, `receipts`, `erp_audit_logs`, `id_counters`, preview state (`PREVIEWED`), and `payment_idempotency_keys`.

---

## 5. Actual HTTP Integration Smoke Results (`127.0.0.1:5001`)

Executed real localhost TCP HTTP requests against a child-process ERP server on `127.0.0.1:5001` backed by an isolated `erp_test_*` scratch DB and a local legacy introspection HTTP stub (note: production uses real `sdc_sso` legacy auth):

- **All 20 Smoke Scenarios PASSED:** Health/ready/version (`erp_db (001-019)`), Admin exchange, Cashier create & login, Outstanding lookup (`1600.00`), Mixed-session UPI preview (`800.00`), Confirm (`SMK9A-*-PAY-000001` / `RCP-000001`), Updated balance (`800.00`), Idempotent replay (`200`), List/Detail/Allocations/History, Mixed-session `academic_year_id` filtering, Cross-school `404`, Cross-cashier `404`/`403`, Unauthorized roles `403`, Disabled module `403`, Stale preview `409 STALE_PAYMENT_PREVIEW`, Collection without `PDF_RECEIPT` (`201`, `RCP-000003`).
- **DB State Verified vs HTTP:** `payments=3`, `SUM(total_amount)=1100.00`, `receipts=3`, `pdf_file_id IS NULL=3`, remaining `fee_invoices` balance `500.00`.

---

## 6. Lightweight Server Resource Review (`1 CPU / 2 GB RAM / 40 GB Disk`)

- **Runtime Profile:** Bounded psycopg2 `ThreadedConnectionPool` (`minconn=1`, `maxconn=3` default with bounded timeout), zero background workers/queues, zero PDF/Excel/gateway packages in `requirements.txt`, bounded API pagination (`50`/`100`) and batched O(1) allocation metadata fetching (no N+1 queries).
- **Local Query Plans (`EXPLAIN (ANALYZE, BUFFERS)`):**
  - Outstanding query: `Index Scan` via `idx_fee_invoices_due_date` + `uq_academic_years_school_id` (`0.129 ms`, `25 kB` sort memory).
  - Payment list query: `Index Scan` via `idx_payments_school_paid_at` with `Incremental Sort` on `(paid_at DESC, id DESC)` + `uq_receipts_one_per_payment` (`0.083 ms`, `25 kB` sort memory).
- **Potential Bottleneck Note:** Substring `LIKE '%...%'` text filters (`payment_no`, `receipt_no`, `student_code`, `admission_no`) cannot use standard B-tree equality indexes at high scale (>50k rows/school); pair with date/session filters in UI without adding unapproved Migration 020 indexes.

---

## 7. Mandatory Step 9E Production Blocker — Historical Branding Retention

- `SchoolSettingsService._is_branding_asset_referenced_in_history` (`erp_backend/app/services/school_settings_service.py:554–571`) checks only `fee_invoices.branding_snapshot`, **not** `receipts.branding_snapshot`.
- **Production-Readiness Blocker:** Step **9E** must extend retention (DB reference checks + physical file preservation) to `receipts.branding_snapshot` before production deployment so replaced or deleted school logos referenced by past receipts remain intact.

---

## 8. Protected Hashes, Compilation & Scratch Cleanup

- **Python Compilation (`9C.6H`):** `compileall -q erp_backend\app erp_backend\tests` exited `0`.
- **Protected Baseline (`step9_protected_hashes_before.json`, verified post-`9C.6H`):** **`7,432 / 7,432` matched** (`0` missing, `0` mismatched).
- **Frozen Migration 019 SHA-256 (verified post-`9C.6H`):**
  - `erp_database\migrations\019_payment_and_financial_extensions.sql`: `b73c76bf9ddf35eb8f17e83c843acebdcb75710117bb202fae5f21b290eaa48f` (MATCHED)
  - `erp_database\rollbacks\019_payment_and_financial_extensions_rollback.sql`: `903fe1a6bf87f085188aa1f093b378b4db6c39eda822a9e7d0c94107cd64d50b` (MATCHED)
- **Scratch Cleanup (`9C.6H`):** All temporary HTTP servers stopped, temporary storage deleted, and PostgreSQL `erp_test_%` database count = `0` (`[]`). Prior unchanged DB regression (`173` PASS, `5` historical `PENDING`), rollback guards (`9/9` PASS), and live HTTP smoke (`20/20` PASS) results remain valid because zero application logic or schema changes occurred.
