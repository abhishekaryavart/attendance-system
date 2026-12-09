# Step 9B Final Acceptance Report — Migration 019 Financial Extensions & Security Hardening

> **Scope:** Steps 9B.1–9B.8 (`Migration 019` schema, triggers, rollback hardening, `MigrationManager` integration, full DB & backend regression, documentation, and schema freeze)  
> **Status:** **ACCEPTED & FROZEN AT LOCAL DEVELOPMENT LEVEL (STOPPED BEFORE STEP 9C)**  
> **Schema Target:** `erp_db (001-019)`  
> **Protected Baseline:** `7,432 / 7,432` SHA-256 hashes matched (`0` missing, `0` mismatched) against `step9_protected_hashes_before.json`; migrations & rollbacks `001`–`019` frozen.

---

## 1. Migration 019 Schema Summary (Manual Recording Only)

1. **`payment_preview_batches`:** Actor-bound two-phase payment preview (`preview_hash`, `state_fingerprint`, `preview_expires_at`, `PREVIEWED` -> `EXECUTED`/`EXPIRED`/`CANCELLED`, `uq_ppb_school_idemp`).
2. **`student_advance_credits` & `advance_credit_applications`:** Lockable student advance sub-account and append-only utilization journal (`utilized_amount + refunded_amount + reversed_amount <= original_amount`, zero automatic sibling transfer).
3. **`receipts`:** Immutable `payment_snapshot` (mandatory on `INSERT`) and `branding_snapshot` (always immutable including historical `{}` rows via `erp_protect_receipt_immutability()`), deletion blocked.
4. **`payments`:** Extended manual recording `payment_mode` (`NEFT`, `RTGS`, `IMPS`, `OTHER`; new `ONLINE_GATEWAY` rejected at DB layer by `trg_reject_new_online_gateway` while preserving legacy rows), cheque lifecycle columns (`deposit_date`, `cleared_*`, `bounced_*`, `pending_allocation_plan`, `'BOUNCED'` status), `academic_year_id`, `refunded_amount`, reversal metadata, and `chk_payments_refund_reversal_exclusive`.
5. **`refunds` & `fee_adjustments`:** Added `idempotency_key`, rejection/completion metadata, `erp_validate_refund_integrity()`, and `erp_validate_fee_adjustment()`.
6. **`cashier_daily_closings` & `id_entity_types`:** Immutable physical cash reconciliation (`opening_cash_amount = NULL` preserved as unknown without zero fabrication, math CHECKs, `uq_cdc_school_cashier_date`) and `CASHIER_CLOSING` (`CLS`, 6-digit).

---

## 2. Seven Financial Integrity Corrections Verified (Step 9B.5)

1. **B6 — Advance Utilization Consistency:** Added `erp_verify_advance_utilization_sum()` (`trg_verify_advance_sum_on_app`, `trg_verify_advance_sum_on_credit`) enforcing `SUM(applied_amount) = utilized_amount` and balance cap at `COMMIT` under `FOR UPDATE`.
2. **C5 — Historical Receipt Immutability:** Updated `erp_protect_receipt_immutability()` so any `NEW.branding_snapshot IS DISTINCT FROM OLD.branding_snapshot` (including `{}`) raises `RECEIPT_BRANDING_SNAPSHOT_IMMUTABLE`.
3. **D4 — Advance-Only Refund Validation:** Updated `erp_validate_refund_integrity()` (`invoice_id IS NULL`) to enforce `advance_amount > 0`, `advance_student_id` ownership, `student_advance_credits` `FOR UPDATE` locking, and remaining unused advance cap without double-subtracting processed refunds.
4. **D9 — Refund/Reversal Overlap Prevention:** Added `erp_prevent_payment_reversal_refund_overlap()` (`AFTER UPDATE OF status ON payments`) blocking `REVERSED` while `REQUESTED`, `APPROVED`, or `PROCESSED` refunds exist.
5. **E6 — Payment Status Transition Matrix:** Hardened `erp_guard_cheque_state()` (`trg_guard_payment_status_revert`) rejecting terminal reactivation (`FAILED`, `BOUNCED`, `REVERSED`, `REFUNDED` -> `*`) and blocking `COMPLETED`/`PARTIALLY_REFUNDED` -> `PENDING`/`FAILED` when allocations, receipts, or `student_advance_credits` exist.
6. **F5 — Cashier Closing Approval Integrity:** Enforced `status = 'SUBMITTED'`, `approved_by IS NULL`, `approved_at IS NULL` on `INSERT`, `SUBMITTED -> APPROVED` transition rules, and self-approval block in `erp_protect_cashier_daily_closing()`.
7. **F8 — Cross-School Cashier & Approver Isolation:** Validated `cashier_id` (`erp_users` `CASHIER` / `staff_registry` `TEACHER_ADMIN`), `correction_authorized_by`, and `approved_by` as active same-school authorized actors.

---

## 3. Freeze, SHA-256 Hashes & Rollback Limitations

Migrations and rollbacks **`001`–`019` are frozen**. Future schema changes require separately approved additive migrations (never create Migration `020` for Step 9B work or tamper with frozen files).

- **`erp_database/migrations/019_payment_and_financial_extensions.sql` SHA-256:**  
  `b73c76bf9ddf35eb8f17e83c843acebdcb75710117bb202fae5f21b290eaa48f`
- **`erp_database/rollbacks/019_payment_and_financial_extensions_rollback.sql` SHA-256:**  
  `903fe1a6bf87f085188aa1f093b378b4db6c39eda822a9e7d0c94107cd64d50b`

**Rollback Limitations:** Rollback `019` runs inside `BEGIN; ... COMMIT;`, acquires `ACCESS EXCLUSIVE` locks before guard checks, and **unconditionally refuses** execution (zero override variables) whenever any Migration `019` table row, `CASHIER_CLOSING` counter, `receipts` snapshot, `019` payment/refund mode, `BOUNCED` status, or populated `019` column exists. Rollback is permitted only on pre-production/scratch databases with zero `019` financial history.

---

## 4. Acceptance Regression Evidence

| Suite | Command | Final Observed Result |
| :--- | :--- | :--- |
| **Backend Pytest Regression** | `.\erp_backend\.venv\Scripts\python.exe -m pytest erp_backend\tests -v` | **`158 PASS, 0 FAIL, 0 SKIPPED`** (`190.40s`) |
| **Database Full Regression** | `C:\Python314\python.exe erp_database\tests\run_all_tests.py` | **`173 PASS, 0 FAIL, 0 SKIPPED, 5 historical PENDING`** (`DROPPED=True`) |
| **Migration 019 Financial Suite** | `C:\Python314\python.exe erp_database\tests\test_13_migration_019.py` | **`55 PASS, 0 FAIL, 0 SKIPPED, 0 PENDING`** |
| **Permanent Rollback Guards** | `C:\Python314\python.exe erp_database\tests\test_rollback_019_guards.py` | **`9/9 guard PASS`** + `007` restoration (`ALL_UNCONDITIONAL_GUARD_TESTS=PASS`) |
| **Apply / Rollback / Reapply** | `C:\Python314\python.exe .\check_migration_019.py` | **`MIGRATION_019_SMOKE_TEST=PASS`** |
| **Compile & Live HTTP Smoke** | `compileall` + `127.0.0.1:5001` scratch HTTP probe | **`compileall` exit 0**; `/health` `200`, `/version` `001-019`, `/ready` `503` (`018`) / `200` (`019`), unauth `401` |
| **Protected File Verification** | Hash compare vs `step9_protected_hashes_before.json` | **`7,432 / 7,432` matched** (`0` missing, `0` mismatched) |
| **Cleanup Verification** | PostgreSQL & socket check | `LEFTOVER_ERP_TEST_DBS=[]`, `port_5001_open=False`, zero gateway/PDF deps |

---

## 5. Historical Pending Checks & Remaining Responsibilities

See [PENDING_BACKEND_CHECKS.md](PENDING_BACKEND_CHECKS.md):
- `python_id_generator_service`: **`VERIFIED`** in `erp_backend` (consumable by Steps 9C–9G).
- `prevent_duplicate_advance_utilization_business_guard`: **`PARTIALLY_VERIFIED`** (DB verified; Step 9D backend API pending).
- `refund_cap_against_payment_total`: **`PARTIALLY_VERIFIED`** (DB verified; Step 9F backend refund/reversal APIs pending).
- `api_permission_and_module_gate_enforcement`: **`PARTIALLY_VERIFIED`** (Steps 3–8I verified; Step 9C–9E `PAYMENTS`/`PDF_RECEIPT`, Step 10 `ADMIT_CARD_FEE_GATE`, & legacy `port 5000` attendance hook pending).
- `legacy_registry_sync_is_test_mapping`: **`PARTIALLY_VERIFIED`** (isolated tests `5/5` PASS; production `LEGACY_DB_READONLY_URL` & confirmed codes pending).

**Next Approved Milestone:** [STEP_9C_IMPLEMENTATION_HANDOFF.md](STEP_9C_IMPLEMENTATION_HANDOFF.md) (Payment Preview & Collection APIs).
