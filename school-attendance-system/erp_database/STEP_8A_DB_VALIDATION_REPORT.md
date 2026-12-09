# Step 8A Database Validation Report — Migration 017 (`erp_db`)

> **Date:** 2026-12-03  
> **Scope:** Additive Migration `017` (`017_billing_and_fee_extensions.sql`), guarded rollback (`017_billing_and_fee_extensions_rollback.sql`), and `test_11_migration_017.py`.  
> **Result:** **`110 PASS`, `0 FAIL`, `0 SKIPPED`, `5` tracked historical `PENDING`** (`SCRATCH_DB=erp_test_20261203_150633_c4cc24`, `DROPPED=True`).

---

## 1. Validated Migration 017 Objects
- **Extended `fee_heads`:** Categories (`COMPUTER`, `DEVELOPMENT`, `SPORTS`, `HOSTEL`, `LATE_FEE`) and frequencies (`EXAM_SPECIFIC`, `CUSTOM`) plus `description`.
- **`school_billing_policies`:** Per-school explicit rules (`mid_session_policy`, `allow_discount_stacking` default `FALSE`, `discount_stacking_mode` default `'HIGHEST_ONLY'`, `rounding_mode` default `'HALF_UP'`, `allow_fine_compounding` default `FALSE`, `max_total_discount_percent`, `default_grace_days`).
- **`billing_periods`:** Session-bounded periods validated against `academic_years(start_date..end_date)` via `erp_validate_billing_period()`, allowing coexisting schedules (`MONTHLY` + `ANNUAL` + `EXAM_SPECIFIC` + `CUSTOM`) while blocking same-frequency overlaps.
- **`fee_structure_sets` & Versioned `fee_structures`:** `DRAFT`/`ACTIVE`/`FINALIZED`/`ARCHIVED` revisions with overlap locks, issued-invoice immutability triggers (`erp_protect_immutable_fee_structure_line()`), and unambiguous-only historical backfill (never inventing dates or merging mixed active/inactive groups).
- **`student_fee_assignments`:** Explicit per-student `DEFAULT`/`OPT_IN`/`OVERRIDE`/`EXEMPT` assignments with advisory-locked effective-date overlap prevention (`erp_validate_student_fee_assignment()`).
- **Extended `student_fee_discounts`:** Concession categories (`SCHOLARSHIP`, `SIBLING`, `STAFF_CHILD`, `SPECIAL`, `EXEMPTION`, `GENERAL`), approval states (`PENDING`, `APPROVED`, `REJECTED`, `REVOKED`), composite guardian/sibling/staff FKs, stacking & max cap metadata.
- **`late_fee_rules` & `invoice_late_fee_applications`:** `FIXED`/`PERCENTAGE`/`PER_DAY` rules, grace days, max cap, and advisory-locked non-overlapping overdue date-window duplicate prevention (`erp_validate_late_fee_application()`).
- **`invoice_generation_batches`, Extended `fee_invoices` & `fee_invoice_items`:** Preview/execute batch idempotency, invoice idempotency key, `pdf_file_id`, issued header immutability + pre-payment `VOID` guard (`REQUIRES_STEP9_PAYMENT_REVERSAL` when `paid_amount + adjusted_amount > 0`), single-table duplicate charge protection (`uq_fii_active_obligation`, `uq_fii_active_one_time_head`), and automatic void status sync.

## 2. Fresh Install, Upgrade, Downstream Compatibility & Rollback Results
- **Lifecycle (`001`–`017` apply + `seed.sql` + reverse rollback + reapply):** Verified (`PASS`). All `7` new Step 8 tables, `8` new trigger functions, `6` existing reporting views, and payment/exam/transport foreign keys validated cleanly.
- **Pre-Migration Conflict Abort:** Verified Migration `017` aborts cleanly on blank `fee_heads.head_code` without modifying/deleting existing rows.
- **Upgrade `016` -> `017`:** Verified unambiguous class structures backfill `ACTIVE` without invented dates, ambiguous mixed structures preserve `structure_set_id = NULL`, and existing invoices/items sync cleanly.
- **Concurrency & Ledger Compatibility:** Verified 2-thread concurrent duplicate `billing_obligation_key` yields strictly `1` commit / `1` conflict; `all_financial_columns_numeric` and append-only `student_fee_ledger` immutability checks in `test_04_financial.py` pass without assertion relaxation.
- **Guarded Rollback:** Verified `017_billing_and_fee_extensions_rollback.sql` refuses when populated and executes cleanly under `SET LOCAL erp.allow_destructive_017_rollback = 'YES'`, followed by clean reapply.
