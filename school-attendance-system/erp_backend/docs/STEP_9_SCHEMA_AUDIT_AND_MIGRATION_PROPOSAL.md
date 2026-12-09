# Step 9 Reconciled Schema Audit & Consolidated Migration 019 Proposal

> **Date:** 2026-12-03  
> **Phase:** Step 9B Financial Schema Reconciliation (Consolidating Sections 2–10 & 11 into Single Additive Migration `019`)  
> **Baseline Preserved:** `157` backend pytest PASS, `116` DB checks PASS (`5` historical `PENDING`), `18` finalized migrations (`001`–`018` untouched), `7,432` protected file hashes verified in `step9_protected_hashes_before.json`.  
> **Decision Gate (Per Section 16):** Sections 9 (Cheque Lifecycle), 10 (Cashier Closing), and 11 (Payment Modes `NEFT`/`RTGS`/`IMPS`/`OTHER`) require schema additions beyond the initial Section 2 list, and **Migration `020` is prohibited**. Execution is **paused prior to finalizing `019_payment_and_financial_extensions.sql`** so all Step 9 schema additions are approved together for a single clean Migration `019`.

---

## 1. Existing Schema Audit Summary (`001`–`018` & `seed.sql`)

| Domain Requirement | Existing Schema Object(s) | What Already Exists | Missing Schema / Constraint Found |
| :--- | :--- | :--- | :--- |
| **Payment Idempotency** | `payment_idempotency_keys` (`007`), `payments.idempotency_key` | `(school_id, idempotency_key)` unique, `request_hash`, `payment_id`, `response_status`, `response_body`, `expires_at` | Complete for collection; `refunds`, `fee_adjustments`, and cheque clear/bounce lack idempotency keys. |
| **Payment Preview** | *None* (`invoice_generation_batches` in `017` is invoice-only) | Pattern established in `017` | Needs `payment_preview_batches` with actor ownership (`created_by`), `preview_hash`, `state_fingerprint`, `preview_expires_at`, and `executed_payment_id` (Conditionallly Approved in Sec. 2). |
| **Payment Modes** | `payments.payment_mode` (`007` L50), `refunds.refund_mode` (`007` L236) | `payments`: `CASH`, `UPI`, `CARD`, `BANK_TRANSFER`, `CHEQUE`, `ONLINE_GATEWAY`. `refunds`: `CASH`, `BANK_TRANSFER`, `UPI`, `CHEQUE_REVERSAL`. | **Missing Step 9C modes:** `NEFT`, `RTGS`, `IMPS`, `OTHER` in `payments.payment_mode` (and `NEFT`, `RTGS`, `IMPS`, `OTHER` in `refunds.refund_mode`). Note: `ONLINE_GATEWAY` kept in DB CHECK only for `007` rollback compatibility; rejected at service layer. |
| **Payment Allocations & Multi-Session** | `payment_allocations` (`007`), `erp_verify_payment_allocation_sum()` | Append-only `(school_id, payment_id, invoice_id)` + deferred `COMMIT` sum trigger; supports invoices across multiple `academic_year_id`s. | Needs `BEFORE INSERT` trigger `erp_validate_payment_allocation()` verifying `student_id = fee_invoices.student_id` and `fee_invoices.status NOT IN ('DRAFT', 'VOID')` (Approved in Sec. 2). |
| **Advance Credit Accounting** | `payments.advance_amount` & `advance_student_id` (`007`), `student_fee_ledger` (`006`) | `ADVANCE_CREDIT` & `ADVANCE_APPLIED` ledger entry types. | Needs `student_advance_credits` (`FOR UPDATE` row-lock target reconciled 1:1 with `student_fee_ledger`, enforcing `utilized + refunded + reversed <= original_amount`) & append-only `advance_credit_applications` (Approved in Sec. 2). |
| **Refunds & Reversals** | `refunds` (`007`), `payments.status` (`007`), `student_fee_ledger` (`006`) | `refunds` statuses `REQUESTED`, `APPROVED`, `PROCESSED`, `REJECTED`; `payments` statuses `REVERSED`, `REFUNDED`, `PARTIALLY_REFUNDED`. | Needs `payments.refunded_amount`, `reversed_at`, `reversed_by`, `reversal_reason`; `refunds` `idempotency_key`, `completed_by`, `rejected_by`, `rejected_at`, `rejection_reason` + trigger guard preventing simultaneous refund+reversal over-deduction (Approved in Sec. 2). |
| **Receipt Snapshots** | `receipts` (`007`), `files` (`003`, `018`) | `receipt_no`, `payment_id` (1 per payment), `allocation_snapshot JSONB`, `pdf_file_id` (`NULL`). | Needs `branding_snapshot JSONB` & `payment_snapshot JSONB` + `erp_protect_receipt_immutability()` trigger (Approved in Sec. 2). |
| **Cheque Lifecycle (Sec. 9 Audit)** | `payments` (`007`), `erp_verify_payment_allocation_sum()` (`007` L133) | Has `instrument_ref` (cheque no), `bank_name`, `instrument_date` (cheque date), `status = 'PENDING'`. | **Unapproved Gaps Found:** Missing `'BOUNCED'` in `payments.status` CHECK; missing `deposit_date`, `cleared_date`, `cleared_at`, `cleared_by`, `clearance_idempotency_key`, `bounced_date`, `bounced_at`, `bounced_by`, `bounce_reason`, `bounce_idempotency_key`, and `pending_allocation_plan JSONB`. **Critical Trigger Finding:** `erp_verify_payment_allocation_sum()` currently checks all statuses except `('PENDING', 'FAILED')`; if a `PENDING` cheque (which has `0` `payment_allocations` rows before clearance) transitions `PENDING -> BOUNCED`, the trigger would fail unless updated to also exempt pre-clearance `'BOUNCED'` (`cleared_at IS NULL`)! |
| **Cashier Daily Closing (Sec. 10 Audit)** | *None across `001`–`018`* | `v_daily_collection_summary` (`011`) aggregates gross collections only; zero reconciliation/closing table exists. | **Unapproved Gap Found:** Requires new immutable `cashier_daily_closings` table + `CASHIER_CLOSING` (`CLS`) seed row in `id_entity_types` (or school-scoped closing number). |

---

## 2. Reconciled Single-Migration Specification (`019_payment_and_financial_extensions.sql`)

### Part A — Conditionally Approved Scope (Reconciled with Sections 3–8)

1. **`payment_preview_batches` (Section 3):**
   ```sql
   CREATE TABLE IF NOT EXISTS payment_preview_batches (
       id                   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
       school_id            UUID           NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
       created_by           UUID           NOT NULL,
       created_by_role      VARCHAR(30)    NOT NULL,
       payer_guardian_id    UUID,
       primary_student_id   UUID,
       advance_student_id   UUID,
       is_family_payment    BOOLEAN        NOT NULL DEFAULT FALSE,
       payment_mode         VARCHAR(30)    NOT NULL,
       total_amount         NUMERIC(12, 2) NOT NULL CHECK (total_amount > 0),
       allocated_amount     NUMERIC(12, 2) NOT NULL CHECK (allocated_amount >= 0),
       advance_amount       NUMERIC(12, 2) NOT NULL CHECK (advance_amount >= 0),
       preview_hash         VARCHAR(64)    NOT NULL,
       state_fingerprint    VARCHAR(64)    NOT NULL,
       preview_payload      JSONB          NOT NULL,
       preview_expires_at   TIMESTAMPTZ    NOT NULL,
       status               VARCHAR(20)    NOT NULL DEFAULT 'PREVIEWED'
                                CHECK (status IN ('PREVIEWED', 'EXECUTED', 'EXPIRED', 'CANCELLED')),
       idempotency_key      VARCHAR(120),
       executed_payment_id  UUID,
       executed_at          TIMESTAMPTZ,
       created_at           TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
       updated_at           TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
       CONSTRAINT chk_ppb_split CHECK (allocated_amount + advance_amount = total_amount),
       CONSTRAINT uq_ppb_school_id UNIQUE (school_id, id),
       CONSTRAINT fk_ppb_guardian FOREIGN KEY (school_id, payer_guardian_id) REFERENCES guardians(school_id, id) ON DELETE RESTRICT,
       CONSTRAINT fk_ppb_student FOREIGN KEY (school_id, primary_student_id) REFERENCES students(school_id, id) ON DELETE RESTRICT,
       CONSTRAINT fk_ppb_adv_student FOREIGN KEY (school_id, advance_student_id) REFERENCES students(school_id, id) ON DELETE RESTRICT,
       CONSTRAINT fk_ppb_exec_payment FOREIGN KEY (school_id, executed_payment_id) REFERENCES payments(school_id, id) ON DELETE RESTRICT
   );
   ```
   - Bounded cleanup helper deletes/marks expired `PREVIEWED` rows (`preview_expires_at < CURRENT_TIMESTAMP - INTERVAL '24 hours'`, `LIMIT 200`) opportunistically during preview creation without background workers.
   - Confirmation enforces `created_by = current_actor_id` (preventing another actor or school from executing an unauthorized preview).

2. **`student_advance_credits` & Append-Only `advance_credit_applications` (Section 5):**
   - **Single Authoritative Reconciliation Rule:** `student_fee_ledger` remains the immutable chronological journal (`ADVANCE_CREDIT` on creation, `ADVANCE_APPLIED` on invoice utilization, `REFUND` on unused advance refund, `REVERSAL` on bounced/reversed advance payment). `student_advance_credits` is the row-lockable (`SELECT ... FOR UPDATE`) per-payment advance sub-account whose balances (`original_amount`, `utilized_amount`, `refunded_amount`, `reversed_amount`) are updated **strictly in the same transaction** as the corresponding `student_fee_ledger` entries and never backfilled/fabricated for historical rows.
   ```sql
   CREATE TABLE IF NOT EXISTS student_advance_credits (
       id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
       school_id          UUID           NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
       student_id         UUID           NOT NULL,
       source_payment_id  UUID           NOT NULL,
       academic_year_id   UUID,          -- Informational origin session only; balance carries forward across sessions
       original_amount    NUMERIC(12, 2) NOT NULL CHECK (original_amount > 0),
       utilized_amount    NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (utilized_amount >= 0),
       refunded_amount    NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (refunded_amount >= 0),
       reversed_amount    NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (reversed_amount >= 0),
       status             VARCHAR(20)    NOT NULL DEFAULT 'AVAILABLE'
                              CHECK (status IN ('AVAILABLE', 'EXHAUSTED', 'REFUNDED', 'REVERSED')),
       created_by         UUID           NOT NULL,
       created_at         TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
       updated_at         TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
       CONSTRAINT chk_sac_balance_cap
           CHECK (utilized_amount + refunded_amount + reversed_amount <= original_amount),
       CONSTRAINT uq_sac_school_id UNIQUE (school_id, id),
       CONSTRAINT uq_sac_source_payment UNIQUE (school_id, source_payment_id),
       CONSTRAINT fk_sac_student FOREIGN KEY (school_id, student_id) REFERENCES students(school_id, id) ON DELETE RESTRICT,
       CONSTRAINT fk_sac_payment FOREIGN KEY (school_id, source_payment_id) REFERENCES payments(school_id, id) ON DELETE RESTRICT,
       CONSTRAINT fk_sac_year FOREIGN KEY (school_id, academic_year_id) REFERENCES academic_years(school_id, id) ON DELETE RESTRICT
   );

   CREATE TABLE IF NOT EXISTS advance_credit_applications (
       id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
       school_id          UUID           NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
       advance_credit_id  UUID           NOT NULL,
       student_id         UUID           NOT NULL,
       invoice_id         UUID           NOT NULL,
       applied_amount     NUMERIC(12, 2) NOT NULL CHECK (applied_amount > 0),
       idempotency_key    VARCHAR(120),
       remarks            TEXT,
       applied_by         UUID           NOT NULL,
       applied_at         TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
       created_at         TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
       updated_at         TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
       CONSTRAINT uq_aca_school_id UNIQUE (school_id, id),
       CONSTRAINT fk_aca_credit FOREIGN KEY (school_id, advance_credit_id) REFERENCES student_advance_credits(school_id, id) ON DELETE RESTRICT,
       CONSTRAINT fk_aca_student FOREIGN KEY (school_id, student_id) REFERENCES students(school_id, id) ON DELETE RESTRICT,
       CONSTRAINT fk_aca_invoice FOREIGN KEY (school_id, invoice_id) REFERENCES fee_invoices(school_id, id) ON DELETE RESTRICT
   );
   ```
   - `trg_advance_credit_applications_immutable` (`erp_prevent_ledger_mutation()`) blocks `UPDATE` and `DELETE`.
   - `trg_validate_advance_application` (`BEFORE INSERT`) enforces `NEW.student_id = student_advance_credits.student_id = fee_invoices.student_id` (blocking automatic or cross-sibling advance transfers!) and `fee_invoices.status NOT IN ('DRAFT', 'VOID', 'PAID')`.

3. **Immutable `receipts` Snapshots (`branding_snapshot` & `payment_snapshot`, Section 8):**
   - Adds `branding_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb` and `payment_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb` on `receipts`.
   - Trigger `erp_protect_receipt_immutability()` prevents modifying `receipt_no`, `payment_id`, `payer_name`, `total_amount`, `allocation_snapshot`, `branding_snapshot`, `payment_snapshot`, `issued_by`, or `issued_at` after insert, and prevents mutating `branding_snapshot`/`payment_snapshot` once non-empty (only `ACTIVE -> VOID` with non-empty `void_reason`, `voided_by`, `voided_at` is permitted). Historical pre-019 receipts with `{}` snapshots are never fabricated.

4. **Allocation, Refund & Adjustment Integrity Triggers (Sections 4 & 6):**
   - `erp_validate_payment_allocation()` (`BEFORE INSERT ON payment_allocations`): verifies invoice belongs to `(NEW.school_id, NEW.student_id)` and `status NOT IN ('DRAFT', 'VOID')`.
   - `refunds` additions: `idempotency_key VARCHAR(120)` (partial unique index), `completed_by UUID`, `rejected_by UUID`, `rejected_at TIMESTAMPTZ`, `rejection_reason TEXT`. Trigger `erp_validate_refund_integrity()` locks the parent `payments` row (`FOR UPDATE`), blocks refunds on `PENDING`/`FAILED`/`REVERSED`/`BOUNCED` payments, verifies `SUM(processed/approved refunds) <= payments.total_amount`, and verifies invoice/advance ownership.
   - `fee_adjustments` additions: `idempotency_key VARCHAR(120)` (partial unique index), `rejected_by UUID`, `rejected_at TIMESTAMPTZ`, `rejection_reason TEXT`, and `erp_validate_fee_adjustment()` verifying student-invoice ownership.

---

### Part B — Additional Schema Extensions Requiring Explicit Approval Before Finalizing Migration 019

#### Proposal Item B1 — Extended Manual Payment & Refund Modes (Section 11 Step 9C)
- Replace `payments` `payment_mode` CHECK constraint with:
  `CHECK (payment_mode IN ('CASH', 'UPI', 'CARD', 'BANK_TRANSFER', 'NEFT', 'RTGS', 'IMPS', 'CHEQUE', 'OTHER', 'ONLINE_GATEWAY'))`
  *(Note: `'ONLINE_GATEWAY'` retained in SQL CHECK solely so `007` compatibility tests never break, while Step 9 backend validation allowlists strictly `('CASH', 'UPI', 'CHEQUE', 'BANK_TRANSFER', 'NEFT', 'RTGS', 'IMPS', 'CARD', 'OTHER')` with zero payment gateway integration).*
- Replace `refunds` `refund_mode` CHECK constraint with:
  `CHECK (refund_mode IN ('CASH', 'BANK_TRANSFER', 'NEFT', 'RTGS', 'IMPS', 'UPI', 'CHEQUE_REVERSAL', 'OTHER'))`.

#### Proposal Item B2 — Complete Cheque Lifecycle Columns, Status & Trigger Reconciliation (Section 9)
- Extend `payments.status` CHECK constraint to include `'BOUNCED'`:
  `CHECK (status IN ('COMPLETED', 'PENDING', 'FAILED', 'REVERSED', 'REFUNDED', 'PARTIALLY_REFUNDED', 'BOUNCED'))`.
- Add nullable columns to `payments`:
  - `academic_year_id UUID` (optional informational FK; never overrides invoice/allocation session attribution)
  - `refunded_amount NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (refunded_amount >= 0 AND refunded_amount <= total_amount)`
  - `reversed_at TIMESTAMPTZ`, `reversed_by UUID`, `reversal_reason TEXT`, `reversal_idempotency_key VARCHAR(120)`
  - `deposit_date DATE`
  - `cleared_date DATE`, `cleared_at TIMESTAMPTZ`, `cleared_by UUID`, `clearance_idempotency_key VARCHAR(120)`
  - `bounced_date DATE`, `bounced_at TIMESTAMPTZ`, `bounced_by UUID`, `bounce_reason TEXT`, `bounce_idempotency_key VARCHAR(120)`
  - `pending_allocation_plan JSONB` (stores requested invoice/advance breakdown while a cheque is `PENDING`, without touching `fee_invoices.paid_amount`, `payment_allocations`, `receipts`, `student_advance_credits`, or `student_fee_ledger`).
- Add `chk_payments_refund_reversal_exclusive`: prevents a payment with `status = 'REVERSED'` from having `refunded_amount > 0` (so the same funds are never counted as both refund and reversal).
- Update `erp_verify_payment_allocation_sum()` so pre-clearance cheques (`status IN ('PENDING', 'FAILED') OR (status = 'BOUNCED' AND cleared_at IS NULL)`) are exempted before clearance, while cleared cheques (`COMPLETED`, `PARTIALLY_REFUNDED`, `REFUNDED`, `REVERSED`, and post-clearance `BOUNCED` where `cleared_at IS NOT NULL`) strictly enforce `SUM(payment_allocations) + advance_amount = total_amount`!
  - **Lifecycle Guarantee:**
    1. **Record Cheque (`PENDING`):** Creates `payments` row (`status = 'PENDING'`, `instrument_ref`, `bank_name`, `instrument_date`, optional `deposit_date`, `pending_allocation_plan`). Zero change to `fee_invoices.paid_amount`, zero `receipts` row, zero `student_fee_ledger` reduction.
    2. **Clear Cheque (`PENDING -> COMPLETED`, idempotent via `clearance_idempotency_key`):** Locks `payments` & target `fee_invoices` (`FOR UPDATE`), validates balances, inserts `payment_allocations`, updates `fee_invoices.paid_amount`/`status`, creates `student_advance_credits` (if any), issues official `receipts` row, and posts `PAYMENT`/`ADVANCE_CREDIT` ledger credits — strictly once.
    3. **Pre-Clearance Bounce (`PENDING -> BOUNCED`, idempotent via `bounce_idempotency_key`):** Records `bounced_date`, `bounced_at`, `bounced_by`, `bounce_reason`; authoritative dues were never reduced so no invoice rollback needed.
    4. **Post-Clearance Bounce (`COMPLETED -> BOUNCED`, idempotent via `bounce_idempotency_key`):** Verifies no dependent advance utilization or processed refund exists, posts compensating `REVERSAL` `DEBIT` entries in `student_fee_ledger`, reverses `student_advance_credits` (`reversed_amount`), decrements `fee_invoices.paid_amount` & restores `ISSUED`/`PARTIAL`/`OVERDUE` status, and voids the `receipts` row (`status = 'VOID'`, `void_reason`).

#### Proposal Item B3 — Immutable Daily Cashier Reconciliation Table (`cashier_daily_closings`, Section 10)
- Seed optional `('CASHIER_CLOSING', 'CLS', 6, 'Cashier Daily Closing ID: {SCHOOL_CODE}-CLS-000001')` in `id_entity_types` (`ON CONFLICT DO NOTHING`).
- Create `cashier_daily_closings`:
  ```sql
  CREATE TABLE IF NOT EXISTS cashier_daily_closings (
      id                              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      school_id                       UUID           NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
      closing_no                      VARCHAR(40)    NOT NULL UNIQUE, -- {SCHOOL_CODE}-CLS-000001
      cashier_id                      UUID           NOT NULL,        -- Collector UUID (erp_users.id or staff_registry.id)
      cashier_role                    VARCHAR(30)    NOT NULL CHECK (cashier_role IN ('CASHIER', 'TEACHER_ADMIN')),
      cashier_code                    VARCHAR(40),
      business_date                   DATE           NOT NULL,
      opening_cash_amount             NUMERIC(12, 2) CHECK (opening_cash_amount IS NULL OR opening_cash_amount >= 0),
      confirmed_cash_collections      NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (confirmed_cash_collections >= 0),
      cash_refunds_outflow            NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (cash_refunds_outflow >= 0),
      authorized_cash_corrections     NUMERIC(12, 2) NOT NULL DEFAULT 0.00, -- Signed (+/-) authorized cash adjustment only
      correction_reason               TEXT,
      correction_authorized_by        UUID,
      expected_closing_cash           NUMERIC(12, 2) NOT NULL,
      actual_counted_cash             NUMERIC(12, 2) NOT NULL CHECK (actual_counted_cash >= 0),
      difference_amount               NUMERIC(12, 2) NOT NULL,
      non_cash_summary_snapshot       JSONB          NOT NULL DEFAULT '{}'::jsonb, -- Informational UPI/Card/Bank/Cheque breakdown; NEVER added to physical cash totals
      status                          VARCHAR(20)    NOT NULL DEFAULT 'SUBMITTED'
                                          CHECK (status IN ('SUBMITTED', 'APPROVED')),
      closing_remarks                 TEXT,
      closed_at                       TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
      approved_by                     UUID,          -- School Admin (TEACHER_ADMIN) approval actor
      approved_at                     TIMESTAMPTZ,
      approval_remarks                TEXT,
      idempotency_key                 VARCHAR(120),
      created_at                      TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
      updated_at                      TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
      CONSTRAINT chk_cdc_expected_math CHECK (
          expected_closing_cash = COALESCE(opening_cash_amount, 0.00)
                                + confirmed_cash_collections
                                - cash_refunds_outflow
                                + authorized_cash_corrections
      ),
      CONSTRAINT chk_cdc_diff_math CHECK (
          difference_amount = actual_counted_cash - expected_closing_cash
      ),
      CONSTRAINT chk_cdc_correction_auth CHECK (
          authorized_cash_corrections = 0.00
          OR (correction_reason IS NOT NULL AND btrim(correction_reason) <> '' AND correction_authorized_by IS NOT NULL)
      ),
      CONSTRAINT uq_cdc_school_id UNIQUE (school_id, id),
      CONSTRAINT uq_cdc_school_no UNIQUE (school_id, closing_no),
      CONSTRAINT uq_cdc_school_cashier_date UNIQUE (school_id, cashier_id, business_date)
  );
  ```
- **Immutability Trigger `erp_protect_cashier_daily_closing()`:**
  - Blocks `DELETE` unconditionally.
  - Blocks `UPDATE` of all financial figures (`opening_cash_amount`, `confirmed_cash_collections`, `cash_refunds_outflow`, `authorized_cash_corrections`, `expected_closing_cash`, `actual_counted_cash`, `difference_amount`, `business_date`, `cashier_id`, `closing_no`, `closed_at`).
  - Permits **only** one-way transition `SUBMITTED -> APPROVED` setting `approved_by`, `approved_at`, and optional `approval_remarks` by `TEACHER_ADMIN`!
  - Physical cash totals strictly include `payment_mode = 'CASH'` (`COMPLETED` / `PARTIALLY_REFUNDED` / `REFUNDED` cash inflows on `business_date` minus `PROCESSED` `refund_mode = 'CASH'` outflows on `business_date`); UPI, Card, NEFT/RTGS/IMPS/Bank Transfer, and Cheques are strictly excluded from physical cash totals. Historical opening cash is `NULL` unless explicitly supplied (never fabricated).

---

## 3. Approval Request Summary

Please confirm approval to include **Proposal Items B1, B2, and B3** alongside **Part A** inside finalized **Migration `019`** (`019_payment_and_financial_extensions.sql` + guarded rollback `019_payment_and_financial_extensions_rollback.sql`), so Step 9B database validation and readiness updates can be completed cleanly without ever needing a Migration `020`.


---

## 4. Permanent Rule — Manual Payment Recording Only (Added 2026-12-04)

> **Source:** Explicit project owner instruction during Step 9B resume. This rule supersedes any prior language implying payment integration.

**IndicPro School ERP records payments that have already been received by the school through external means. It does not process, initiate, verify, or settle payments through any payment gateway, banking API, or digital payment infrastructure.**

All `payments.payment_mode` values (`CASH`, `UPI`, `CHEQUE`, `BANK_TRANSFER`, `NEFT`, `RTGS`, `IMPS`, `CARD`, `OTHER`) are human-entered recording classifications only. `ONLINE_GATEWAY` is retained in the DB `CHECK` constraint solely for Migration `007` rollback compatibility and is rejected at the service layer. No gateway SDK, merchant credential, or webhook receiver will ever be installed.

---

## 5. Step 9B Approval Decision — 2026-12-04

**Items B1, B2, and B3 approved.** Migration `019` scope is finalized as:

- **Part A:** `payment_preview_batches`, `student_advance_credits`, `advance_credit_applications`, `receipts` snapshot columns + immutability trigger, allocation validation trigger, refund/adjustment extensions.
- **B1:** Extended `payment_mode` and `refund_mode` CHECK constraints (recording-only, no gateway).
- **B2:** Cheque lifecycle columns on `payments`, `BOUNCED` status, trigger reconciliation.
- **B3:** `cashier_daily_closings` new table.

Proceeding to write `019_payment_and_financial_extensions.sql`.
