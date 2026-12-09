# Step 9G Implementation & Deferred Validation Report

> **Status:** **`IMPLEMENTED — OFFLINE VERIFIED — FINAL LIVE VALIDATION DEFERRED`**  
> **Scope:** Step `9G` — Basic Collection Reports & Cashier Daily Closing (simplified Phase 1 scope, structured JSON only)  
> **Schema Target:** `erp_db (001-019)` — Migrations & rollbacks `001`–`019` remain frozen (`0` new migrations, `0` new dependencies, `0` live DB changes)  
> **Validation Boundary:** Functional checks executed **offline** with in-memory repositories and fake DB fixtures; live PostgreSQL validation remains deferred.

---

## 1. Files Created / Modified

| File | Purpose |
| :--- | :--- |
| [permissions.py](../../erp_backend/app/auth/permissions.py) | Activated `"payments:reports:read"`, `"payments:closings:read"`, `"payments:closings:submit"`, and `"payments:closings:approve"` (`TEACHER_ADMIN` holds all four; `CASHIER` holds `reports:read`, `closings:read`, `closings:submit` only); preserved `FUTURE_PERMISSION_NAMESPACES["payments"]`. |
| [payment_reporting_repository.py](../../erp_backend/app/repositories/payment_reporting_repository.py) | Parameterized SQL repository (`CashierClosingRow`, `PaymentReportingRepository`) for daily/cashier/mode/student/class reports, outstanding dues, available advances, refunds/reversals/cheques lifecycle summaries, and `cashier_daily_closings` queries/mutations. |
| [payment_reporting_service.py](../../erp_backend/app/services/payment_reporting_service.py) | Lightweight report aggregation (`PaymentReportingService`) and physical cash reconciliation closing workflow (`preview_cash_closing`, `submit_cash_closing`, `list_closings`, `get_closing_detail`, `approve_cash_closing`). |
| [`__init__.py`](../../erp_backend/app/__init__.py) | Registered `app.extensions["payment_reporting_service"]`. |
| [payments.py](../../erp_backend/app/api/payments.py) | Registered `GET /api/erp/payments/reports/<report_name>`, `GET /api/erp/payments/cashier-closings/preview`, `GET/POST /api/erp/payments/cashier-closings`, `GET /api/erp/payments/cashier-closings/<closing_id>`, and `POST /api/erp/payments/cashier-closings/<closing_id>/approve` above `/<payment_id>` (`Cache-Control: private, no-store`, `X-Content-Type-Options: nosniff`). |
| [test_step9g_reports_and_closing.py](../../erp_backend/tests/test_step9g_reports_and_closing.py) | Offline regression suite covering permissions, route registration, double-count prevention, cheque clearance/bounce timing, cashier cash-only closing math, duplicate prevention, RBAC/tenant isolation, rollback, plus deferred online DB placeholder. |
| [STEP_9_PROGRESS.md](STEP_9_PROGRESS.md) | Updated Checkpoint `9G` status to `IMPLEMENTED — OFFLINE VERIFIED — FINAL LIVE VALIDATION DEFERRED`. |

---

## 2. Implemented Capabilities Summary

1. **Collection Reports (`GET /api/erp/payments/reports/<report_name>`, `PAYMENTS` `ERP`):**
   - Reports: `daily` (`daily_collections`), `cashiers` (`cashier_wise`), `payment_modes` (`modes`), `students` (`student_wise`), `classes` (`class_wise`), `outstanding` (`outstanding_fees`, `TEACHER_ADMIN` only), `advances` (`available_advances`, `TEACHER_ADMIN` only), and `refunds_reversals_cheques` (`exceptions`).
   - Returns `gross_collection`, `refunds_amount`, `reversals_amount`, `bounced_amount`, `net_collection`, `payment_count`, `refund_count`, `reversal_count`, `bounced_count`, and excluded `pending_cheques_excluded`.
   - Recognizes cheques on `cleared_date` (`PENDING`, `FAILED`, and pre-clearance `BOUNCED` excluded from gross/net collections). Attributes refunds to `rf.processed_at` and reversals/post-clearance bounces to `reversed_at` / `bounced_date` while preserving historical daily gross collections.
   - Splits family payments per `payment_allocations` + `advance_amount` without header duplication and excludes `advance_credit_applications`.
   - `TEACHER_ADMIN` sees school-wide data; `CASHIER` is strictly limited to `OWN_COLLECTIONS_ONLY` (`403` on `cashier_id` filter or school-wide `outstanding`/`advances`).
2. **Basic Cashier Daily Closing (`/api/erp/payments/cashier-closings*`, `PAYMENTS` `ERP`):**
   - Reuses Migration `019` `cashier_daily_closings` (`IDGenerator` `CASHIER_CLOSING` / `CLS`).
   - Tracks `opening_cash_amount` only when explicitly provided (`NULL` opening keeps `expected_closing_cash = None` and `difference_amount = None` without fabricating zero).
   - Separates physical `CASH` inflows and `CASH` outflows (`PROCESSED` cash refunds + same-day cash reversals) + authorized cash corrections (`TEACHER_ADMIN` / `ACCOUNTANT` + reason) from informational `non_cash_summary_snapshot` (`UPI`, `CARD`, `BANK_TRANSFER`, `NEFT`, `RTGS`, `IMPS`, `OTHER`, `CHEQUE`).
   - Requires remarks on cash differences (`CASH_DIFFERENCE_REMARKS_REQUIRED`), blocks duplicate `(school_id, cashier_id, business_date)` submissions (`409 DUPLICATE_CASHIER_CLOSING`), blocks self-approval (`403 SELF_APPROVAL_FORBIDDEN`), restricts approval to `TEACHER_ADMIN`, and keeps `APPROVED` records immutable (`409 CLOSING_ALREADY_APPROVED`).

---

## 3. Verification Results (Offline / Mocked)

Checks executed in isolated pytest cache `C:\Users\abhis\AppData\Local\Temp\pytest_cache_step9g_offline`, leaving Step `9D.7H` `.pytest_cache` (`29` `lastfailed` entries) and logs untouched:
- **`compileall`:** Passed (exit `0`).
- **Focused Offline Step 9E/9F/9G Pytest (`-k "not configured_online"`):** **`60 passed, 0 failed, 0 skipped, 6 deselected in 5.74s`**:
  - `test_step9g_reports_and_closing.py`: `4 passed, 1 deselected` (`*_configured_online`)
  - `test_step9f_receipt_integration_and_security.py`: `3 passed`
  - `test_step9f_cheques.py`: `4 passed, 1 deselected` (`*_configured_online`)
  - `test_step9f_reversals.py`: `5 passed, 1 deselected` (`*_configured_online`)
  - `test_step9f_refunds.py`: `13 passed, 2 deselected` (`*_configured_online`)
  - `test_step9e_receipts.py`: `9 passed`
  - `test_step9e_branding_retention.py`: `2 passed`
  - `test_config.py`: `6 passed`
  - `test_online_db_safeguards.py`: `14 passed, 1 deselected` (`*_configured_online`)
- **Protected-File SHA-256 Baseline (`step9g_protected_hashes_before.json`):** Verified intact (`0` missing, `0` mismatched).

---

## 4. Final Live Validation Checklist (Deferred Before Production Release)

1. **Unresolved Historical Academic-Session Fallback Checks:** Validate live behavior when historical advance credits or un-enrolled/legacy invoices have `NULL` session/enrollment attribution across `refund_repository.get_fallback_academic_year_id`, `reversal_repository.get_fallback_academic_year_id`, `cheque_service.clear_cheque`, and `payment_reporting_repository` `COALESCE(fi.academic_year_id, sac.academic_year_id, p.academic_year_id)` queries.
2. **Live Financial Reconciliation:** Reconcile `GET /api/erp/payments/reports/*` totals (`gross`, `refunds`, `reversals`, `bounced`, `net`, `outstanding`, `advances`) directly against live PostgreSQL `payments`, `payment_allocations`, `fee_invoices`, `refunds`, `student_advance_credits`, and `student_fee_ledger` across family payments, advance utilizations, partial/full refunds, reversals, and cleared/bounced cheques.
3. **Live Closing Trigger & Concurrency Execution:** Execute `test_step9g_live_postgres_reports_and_closing_triggers_configured_online` alongside Steps `9D.7H`, `9E`, and `9F` live tests to verify `erp_protect_cashier_daily_closing()`, `chk_cdc_null_consistency`, `chk_cdc_expected_math`, `chk_cdc_diff_math`, `chk_cdc_correction_auth`, and all deferred Step `9C`–`9F` trigger/concurrency checks on PostgreSQL `16.15`.
