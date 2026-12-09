# Step 9B Database Validation Report — Migration 019 (`erp_database`)

> **Database Engine Tested:** PostgreSQL `18.4` (`127.0.0.1:5432`, isolated `erp_test_*` scratch DBs)  
> **Schema Target:** `erp_db (001-019)` + `seed.sql`  
> **Status:** **COMPLETE — `173 PASS, 0 FAIL, 0 SKIPPED, 5 historical PENDING`**

---

## 1. Permanent Database Test Locations & Commands

| Suite | Purpose | Execution Command (Project Root) |
| :--- | :--- | :--- |
| Full DB Regression | Runs `test_01`..`test_13` in isolated scratch DB | `C:\Python314\python.exe erp_database\tests\run_all_tests.py` |
| Dedicated 019 Financial Suite | 55 checks across Sections `A`–`G` + `018->019` upgrade DB | `C:\Python314\python.exe erp_database\tests\test_13_migration_019.py` |
| Unconditional Rollback Guards | Verifies `007` restoration & 9 refusal categories with `override=YES` | `C:\Python314\python.exe erp_database\tests\test_rollback_019_guards.py` |
| Apply/Rollback/Reapply Smoke | Clean `001`–`019` apply -> rollback -> reapply cycle | `C:\Python314\python.exe .\check_migration_019.py` |
| Backend MigrationManager Suite | Advisory lock, SHA-256 checksums, `018->019` readiness (`4/4` PASS) | `.\erp_backend\.venv\Scripts\python.exe -m pytest erp_backend\tests\test_migrations.py -v` |

---

## 2. Final Database Regression Summary (`run_all_tests.py`)

Observed on scratch DB `erp_test_20261204_014418_f296f4` (`DROPPED=True`, `last_validation_results.json`):
- **Total Counts:** `PASS = 173`, `FAIL = 0`, `SKIPPED = 0`, `PENDING = 5`.
- **Lifecycle (`test_01_lifecycle.py`, `44/44` PASS):** Applies `001`–`019`, verifies `seed.sql` idempotency (`13` active `id_entity_types` including `CASHIER_CLOSING`, `16` modules, `14` features), verifies full table/view/function/no-float inventory, executes reverse rollbacks `019`–`001` cleanly to `0` objects, and recreates identical inventory.
- **ID Counters (`test_02_id_counters.py`):** Verified atomic serials, 20-thread concurrency, `CASHIER_CLOSING`, and zero duplicates (`python_id_generator_service` remains historical `PENDING` in DB runner).
- **Multi-School Isolation (`test_03_isolation.py`):** Verified school scoping across all schemas, including `reject_cross_school_payment_allocation` enforcing `P0001 ALLOCATION_INVOICE_NOT_FOUND` via `erp_validate_payment_allocation()` with `0` committed rows.
- **Core Financial Integrity (`test_04_financial.py`):** Verified post-019 receipt snapshots, zero/negative `CHECK` enforcement (`refunds_amount_check` `23514`), ledger immutability, concurrent invoice balance protection (`chk_invoice_paid_cap`).
- **Migration 019 Suite (`test_13_migration_019.py`, `55/55` PASS):**
  - `A1`–`A9` (`9/9` PASS): Full/partial payments (`NEFT`/`RTGS`/`IMPS`/`OTHER`), multi-invoice & sibling allocations, cross-school & student/invoice mismatch rejection, `DRAFT`/`VOID` rejection, deferred `COMMIT` sum check, idempotency keys, and `trg_reject_new_online_gateway`.
  - `B1`–`B9` (`9/9` PASS): Advance credit creation, source ownership, cross-student/school block, cumulative overutilization block, `erp_verify_advance_utilization_sum()` deferred `COMMIT` consistency, 2-thread `FOR UPDATE` double-spend serialization, append-only `advance_credit_applications`, and source immutability.
  - `C1`–`C7` (`7/7` PASS): One receipt per payment, required/immutable `payment_snapshot`, immutable amount/identity, unconditional `branding_snapshot` immutability (including `{}` historical rows), deletion rejection, and cross-school block.
  - `D1`–`D10` (`10/10` PASS): Partial refunds, payment & invoice allocation caps, advance-only (`invoice_id IS NULL`) owner/available-balance guard without double-subtracting processed refunds, 2-thread `FOR UPDATE` race block, identity immutability, refund transitions, idempotency, active-refund/reversal overlap block (`AFTER UPDATE`), and ledger/allocation preservation.
  - `E1`–`E7` (`7/7` PASS): Pending/failed cheque isolation, cleared cheque posting, pre- & post-clearance `BOUNCED` workflows preserving history, explicit status transition matrix rejecting terminal reactivation (`BOUNCED -> COMPLETED`) & unsafe reverts, and clearance/bounce idempotency.
  - `F1`–`F8` (`8/8` PASS): Physical cash reconciliation (`non_cash_summary_snapshot` excluded), `NULL` unknown opening cash preservation, math `CHECK`s, cashier/date uniqueness, rejection of direct `APPROVED` `INSERT` & self-approval, `SUBMITTED -> APPROVED`, `APPROVED`/financial immutability, and same-school active actor verification.
  - `G1`–`G5` (`5/5` PASS): Unconditional rollback refusal with `override='YES'`, schema objects check, clean rollback restoring exact `007` constraints/`erp_verify_payment_allocation_sum()`/triggers + reapply, `018 -> 019` historical `ONLINE_GATEWAY` & `{}` receipt preservation, and non-executed `payment_preview_batches` rollback guard.

---

## 3. Permanent Rollback Guard Validation (`test_rollback_019_guards.py`)

Observed (`SCRATCH_DB=erp_test_20261204_013758_a3769d`, `SCRATCH_DROPPED=True`):
- Empty `019` rollback restored exact `007` constraints (`payments_payment_mode_check`, `payments_status_check`, `refunds_refund_mode_check`), `erp_verify_payment_allocation_sum()`, and deferred triggers.
- With `SET erp.allow_destructive_019_rollback = 'YES'`, rollback unconditionally blocked (`Rollback 019 unconditionally blocked`) across all 9 populated categories (`payment_preview_batches` `PREVIEWED`, `id_counters` `CASHIER_CLOSING`, `payments` 019 metadata/`refunded_amount`/`NEFT`, `receipts.payment_snapshot`, `refunds.idempotency_key`, `fee_adjustments.idempotency_key`, `cashier_daily_closings`), leaving all 4 tables and records intact.

---

## 4. Frozen Hashes & Cleanup

- `019_payment_and_financial_extensions.sql` SHA-256: `b73c76bf9ddf35eb8f17e83c843acebdcb75710117bb202fae5f21b290eaa48f`
- `019_payment_and_financial_extensions_rollback.sql` SHA-256: `903fe1a6bf87f085188aa1f093b378b4db6c39eda822a9e7d0c94107cd64d50b`
- Protected files verified: `7,432 / 7,432` matched (`0` missing, `0` mismatched).
- Remaining PostgreSQL `erp_test_*` scratch databases: `[]` (none).
