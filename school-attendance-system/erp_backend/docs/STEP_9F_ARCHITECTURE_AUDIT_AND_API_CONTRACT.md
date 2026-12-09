# Step 9F.1 — Refund, Payment Reversal, Cheque Lifecycle & Receipt Integration Audit

> **Status:** **AUDIT COMPLETE — AWAITING APPROVAL FOR STEP 9F.2+ (NO CODE, TESTS, OR MIGRATIONS MODIFIED)**  
> **Scope:** Schema, trigger, RBAC, concurrency, API contract, and Step 9F.2–9F.8 roadmap audit for Manual Refunds, Payment Reversals, and Cheque Lifecycle (`PENDING` / `DEPOSIT` / `CLEARANCE` / `BOUNCE`)  
> **Schema Target:** `erp_db (001-019)` — Migrations `001`–`019` remain frozen; Migration `020` remains reserved for staged website visibility (`erp_database/proposals/`). **Zero new migrations required for Step 9F.**  
> **Pre-Requisites Reviewed:** [STEP_9_PROGRESS.md](STEP_9_PROGRESS.md), [STEP_9D_DEFERRED_VALIDATION_REPORT.md](STEP_9D_DEFERRED_VALIDATION_REPORT.md), [STEP_9E_IMPLEMENTATION_ACCEPTANCE_REPORT.md](STEP_9E_IMPLEMENTATION_ACCEPTANCE_REPORT.md), `erp_database/PROJECT_RULES.md`.

---

## 1. Existing Schema & Trigger Inventory (`006`, `007`, `019`, `seed.sql`)

| Object / Component | Source Location | Existing Capability & Enforced Constraints |
| :--- | :--- | :--- |
| **`payments`** | `007_payments.sql` (`L38-89`), `019` (`L648-670`, `L914-1012`) | Stores `payment_no`, `payer_guardian_id`, `primary_student_id`, `advance_student_id`, `is_family_payment`, `total_amount`, `allocated_amount`, `advance_amount`, `refunded_amount`, `payment_mode` (`CASH`, `UPI`, `CARD`, `BANK_TRANSFER`, `NEFT`, `RTGS`, `IMPS`, `CHEQUE`, `OTHER`, legacy `ONLINE_GATEWAY` blocked by `trg_reject_new_online_gateway`), `status` (`COMPLETED`, `PENDING`, `FAILED`, `REVERSED`, `REFUNDED`, `PARTIALLY_REFUNDED`, `BOUNCED`), `reversal_*` + `reversal_idempotency_key` (`uq_payments_reversal_idemp`), cheque columns (`deposit_date`, `cleared_date/at/by`, `clearance_idempotency_key`, `bounced_date/at/by`, `bounce_reason`, `bounce_idempotency_key`, `pending_allocation_plan JSONB`), `chk_payments_refund_amount` (`refunded_amount <= total_amount`), `chk_payments_refund_reversal_exclusive` (`status <> 'REVERSED' OR refunded_amount = 0.00`). |
| **`payment_allocations`** | `007` (`L95-181`), `019` (`L610-642`, `L1169-1280`) | Append-only per-`(payment_id, invoice_id)` student/invoice splits. `trg_validate_payment_allocation` enforces school/student/non-DRAFT/non-VOID. `erp_verify_payment_allocation_sum()` (deferred `COMMIT`) enforces sum equality for all post-clearance/non-PENDING statuses (including `REVERSED` & post-clearance `BOUNCED`, meaning original allocations are **never deleted**). |
| **`receipts`** | `007` (`L187-222`), `019` (`L514-601`, `L1179`) | `receipt_no`, `status IN ('ACTIVE', 'VOID')`, `void_reason`, `voided_by`, `voided_at`, immutable `allocation_snapshot`, `payment_snapshot`, `branding_snapshot`. `erp_protect_receipt_immutability()` allows **only** `ACTIVE -> VOID` with mandatory `void_reason` & `voided_by`. `trg_guard_cheque_state_receipts` forbids inserting a receipt against `PENDING`, `FAILED`, `REVERSED`, or pre-clearance `BOUNCED`. |
| **`refunds`** | `007` (`L228-261`), `019` (`L676-856`, `L950-961`) | `refund_no`, `payment_id`, `student_id`, `invoice_id` (nullable for advance-only), `amount > 0`, `refund_mode` (`CASH`, `BANK_TRANSFER`, `NEFT`, `RTGS`, `IMPS`, `UPI`, `CHEQUE_REVERSAL`, `OTHER`), `reference_no`, `reason`, `status IN ('REQUESTED', 'APPROVED', 'PROCESSED', 'REJECTED')`, `requested_by`, `approved_by`, `completed_by`, `rejected_by/at/reason`, `processed_at`, `idempotency_key` (`uq_refunds_school_idemp`). `erp_validate_refund_integrity()` locks `payments` & `student_advance_credits` (`FOR UPDATE`), blocks `PENDING/FAILED/REVERSED/BOUNCED`, blocks mutation of `payment_id/student_id/amount/invoice_id`, enforces cumulative payment/allocation/advance caps (reserving `REQUESTED` + `APPROVED` + `PROCESSED`). |
| **`student_advance_credits` & `advance_credit_applications`** | `019` (`L209-506`), `payment_repository.py` (`L2103`) | `student_advance_credits` (`original_amount`, `utilized_amount`, `refunded_amount`, `reversed_amount`, `status IN ('AVAILABLE','EXHAUSTED','REFUNDED','REVERSED')`, `chk_sac_balance_cap`). Deferred `erp_verify_advance_utilization_sum()` verifies utilization/refund/reversal invariants. Step 9D.6 (`get_reserved_advance_refunds_by_payment`) already deducts `REQUESTED`/`APPROVED` refunds from available advance utilization. |
| **`fee_invoices` & `student_fee_ledger`** | `006_billing.sql` (`L124-243`) | `fee_invoices` enforces `paid_amount + adjusted_amount <= total_amount`. `student_fee_ledger` is append-only (`UPDATE`/`DELETE` blocked), already supporting `entry_type IN (..., 'REFUND', 'REVERSAL')` and `reference_type IN (..., 'REFUND', 'PAYMENT', 'ADVANCE')`. |
| **`payment_preview_batches` & `payment_idempotency_keys`** | `007` (`L12-32`), `019` (`L142-191`) | Atomic DB-backed idempotency (`payment_idempotency_keys`, `uq_payments_reversal_idemp`, `uq_refunds_school_idemp`, `uq_payments_clearance_idemp`, `uq_payments_bounce_idemp`). `payment_preview_batches` already accepts `CHEQUE` only if extended for cheque intake; existing collection rejects `CHEQUE` (`PAYMENT_MODE_UNAVAILABLE`). |
| **`fee_adjustments`** | `007` (`L267-298`), `019` (`L862-904`) | Independent invoice adjustment ledger (`WAIVER`, `DISCOUNT`, `CREDIT_NOTE`, `FINE_ADDITION`, `WRITE_OFF`) — **outside** Step 9F cash refunds/reversals/cheques; remains untouched except preserving schema integrity. |
| **`IDGenerator` & RBAC/Entitlements** | `seed.sql` (`L24-25`, `L47`, `L74`), `id_generator.py`, `permissions.py` | `REFUND` (`REF` -> `{SCHOOL_CODE}-REF-000001`) and `ADJUSTMENT` (`ADJ`) are already seeded in `id_entity_types`. `PAYMENTS` module & `PDF_RECEIPT` feature exist. Note: `test_step5h_security.py:191` requires `len(FUTURE_PERMISSION_NAMESPACES["payments"]) >= 2` and `test_step9c_payments.py:1021` asserts `"payments:refunds:create" in FUTURE_PERMISSION_NAMESPACES["payments"]`. |

### Reusable Foundations vs Identified Gaps & Limitations

- **Zero Missing Tables / Zero Migration Needed:** `refunds`, `payments` reversal/cheque columns, `uq_*_idemp` indexes, triggers (`erp_validate_refund_integrity`, `erp_guard_cheque_state`, `erp_prevent_payment_reversal_refund_overlap`, `erp_verify_payment_allocation_sum`, `erp_protect_receipt_immutability`), `student_fee_ledger` entry types, and `REFUND` ID counters are **already built** in `006`, `007`, and `019`.
- **Schema Nuance 1 — `refunds.status` Lacks `'CANCELLED'` Literal:** `007` CHECK restricts `refunds.status` to `('REQUESTED', 'APPROVED', 'PROCESSED', 'REJECTED')`. Cancellation of uncompleted `REQUESTED`/`APPROVED` refunds by an authorized actor uses `status = 'REJECTED'` with normalized `rejection_reason` (e.g., `CANCELLED_BY_REQUESTER: ...`) + audit `action = 'REFUND_CANCELLED'`, preserving freeze on `001`–`019`.
- **Schema Nuance 2 — Cheque Workflow Transitions:** `erp_guard_cheque_state` permits `PENDING -> COMPLETED | FAILED | BOUNCED` and `COMPLETED -> PARTIALLY_REFUNDED | REFUNDED | REVERSED | BOUNCED`, while `PARTIALLY_REFUNDED` permits only `REFUNDED | REVERSED` (so partially refunded cleared cheques cannot directly bounce). Pre-clearance `BOUNCED` allows zero allocations/credits/receipts; post-clearance `BOUNCED` requires allocations/receipts preservation (`cleared_at IS NOT NULL`) and blocks on unresolved utilization/refund conflicts at service layer.
- **Schema Nuance 3 — Separation of Duties:** Database triggers do not enforce `approved_by <> requested_by`; RBAC (`CASHIER` requests only, `TEACHER_ADMIN` approves/rejects/completes) + optional configurable self-approval rules live in the service layer.
- **Application Gaps:** Currently zero refund, payment reversal, or cheque intake/deposit/clearance/bounce repositories, services, endpoints, or Step 9F RBAC permissions exist, and `payment_service.py:376` explicitly blocks `CHEQUE`.

---

## 2. Refund Architecture (`refunds` Lifecycle)

### 2.1 State Machine
- **`REQUESTED`** (created on `POST /refunds` — cashiers or admins; **zero** financial/ledger/invoice/advance mutation; acts as active reservation deducting from refundable balance & advance utilization via `REQUESTED` + `APPROVED` + `PROCESSED` sums in `erp_validate_refund_integrity` & Step 9D.6).
- **`REQUESTED -> APPROVED`** (`POST /refunds/<id>/approve`, `TEACHER_ADMIN` only; still zero ledger/payment/invoice mutation).
- **`APPROVED -> PROCESSED`** (`POST /refunds/<id>/complete`, `TEACHER_ADMIN` only; atomic manual settlement confirmation after school returns money externally — accepts `refund_mode`, `reference_no`, `processed_date`/timestamp if provided).
- **`REQUESTED | APPROVED -> REJECTED`** (`POST /refunds/<id>/reject` by `TEACHER_ADMIN`, or `POST /refunds/<id>/cancel` mapped to `REJECTED` with `REFUND_CANCELLED` audit by requester/admin before completion; releases reservation cleanly).
- **Terminal States:** `PROCESSED`, `REJECTED` (immutable per trigger `erp_validate_refund_integrity`).

### 2.2 Financial Rules on Refund Completion (`PROCESSED`)
1. **No Direct Jump without Approval (`REQUESTED -> PROCESSED` blocked by trigger):** Enforce two-step `REQUESTED -> APPROVED -> PROCESSED` (admin may optionally submit request then approve separately; `CASHIER` can never approve or complete).
2. **Maximum Refundable Cap:**
   - Invoice-allocated refund (`invoice_id IS NOT NULL`): `amount <= payment_allocations.allocated_amount - SUM(other REQUESTED/APPROVED/PROCESSED refunds on same (payment_id, invoice_id))`. Also validate `fee_invoices.paid_amount >= amount` (never let `paid_amount < 0`!). Family payments **require** explicit `(student_id, invoice_id)` attribution matching a row in `payment_allocations`.
   - Advance refund (`invoice_id IS NULL`): `amount <= student_advance_credits.original_amount - utilized_amount - reversed_amount - GREATEST(refunded_amount, processed_advance_refunds) - pending_advance_refunds`. Never refund utilized advance unless Step 9D utilization doesn't apply to that portion.
   - Total payment cap: cumulative active refunds `<= payments.total_amount`. Multiple partial refunds against one payment supported cleanly.
3. **Atomic Mutations on Completion (`PROCESSED`):**
   - Lock `payments FOR UPDATE` -> `student_advance_credits FOR UPDATE` (if advance) -> `fee_invoices FOR UPDATE` (if invoice-linked) -> `refunds FOR UPDATE`.
   - Update `payments.refunded_amount += amount`; update `payments.status` to `'REFUNDED'` if `refunded_amount == total_amount` else `'PARTIALLY_REFUNDED'`.
   - If `invoice_id IS NOT NULL`: decrement `fee_invoices.paid_amount -= amount`; recompute invoice `status` (`PAID` -> `PARTIAL`, or `ISSUED` if `paid_amount == 0 and adjusted_amount == 0`).
   - If `invoice_id IS NULL`: increment `student_advance_credits.refunded_amount += amount`; update `student_advance_credits.status` (`'REFUNDED'` if remaining `== 0` and `utilized == 0`, `'EXHAUSTED'` if remaining `== 0` and `utilized > 0`, else `'AVAILABLE'`).
   - Append compensating `student_fee_ledger` entry: `entry_type='REFUND'`, `direction='DEBIT'`, `amount=amount`, `balance_after = latest_bal + amount`, `reference_type='REFUND'`, `reference_id=refund.id`, `reference_code=refund.refund_no`, `academic_year_id = invoice.academic_year_id` (or `credit.academic_year_id` / school fallback year).
   - **Original `payment_allocations`, `payments.total_amount`, `payments.allocated_amount`, `payments.advance_amount`, and `receipts` snapshots stay untouched.**
4. **Refund History & `document-data`:** Paginated list `GET /api/erp/payments/refunds`, `GET /api/erp/payments/refunds/<refund_id>`, and `GET /api/erp/payments/refunds/<refund_id>/document-data` (desktop JSON, strict allowlists, `PAYMENTS` + `PDF_RECEIPT` / read-only no-store).

---

## 3. Payment Reversal Architecture (`COMPLETED -> REVERSED`)

Distinction from Refund: **Reversal** voids an erroneous confirmed payment entry in full (e.g., wrong student/amount/mode entered by mistake where no cash settlement remains valid), whereas **Refund** returns part or all of a valid collected payment back to the parent.

1. **Eligibility & Preconditions (`TEACHER_ADMIN` only, mandatory `reason` & `idempotency_key`):**
   - `payments.status` MUST be `'COMPLETED'`.
   - **Zero active refunds (`REQUESTED`, `APPROVED`, `PROCESSED`)** and `refunded_amount == 0.00` (enforced by `chk_payments_refund_reversal_exclusive` + `erp_prevent_payment_reversal_refund_overlap`).
   - **Zero advance credit utilizations (`utilized_amount == 0.00`)** on linked `student_advance_credits` (`utilized > 0` rejected with `409 CONFLICT` — must resolve dependencies separately; never delete utilization history).
2. **Atomic Execution:**
   - Idempotent replay if matching `uq_payments_reversal_idemp` (`school_id, reversal_idempotency_key`) already succeeded -> return existing reversed payment state (`200`), or `409` on key reuse mismatch.
   - Lock `payments FOR UPDATE` -> `student_advance_credits FOR UPDATE` (if any) -> target `fee_invoices FOR UPDATE` (ascending UUID) -> `receipts FOR UPDATE`.
   - For each row in `payment_allocations` (ordered canonically): restore `fee_invoices.paid_amount -= alloc.allocated_amount` (recompute status `PARTIAL`/`ISSUED`), and append compensating `student_fee_ledger` entry (`entry_type='REVERSAL'`, `direction='DEBIT'`, `reference_type='PAYMENT'`, `reference_id=payment.id`, `reference_code=payment.payment_no`, `academic_year_id=invoice.academic_year_id`).
   - If advance credit created (`student_advance_credits`): set `reversed_amount = original_amount`, `status = 'REVERSED'`, and append `student_fee_ledger` `REVERSAL` (`DEBIT`, `academic_year_id = credit.academic_year_id` or fallback).
   - **Keep `payment_allocations`, `payments.total_amount`, `allocated_amount`, and `advance_amount` untouched** (satisfies `erp_verify_payment_allocation_sum()`!).
   - Update `payments.status = 'REVERSED'`, `reversed_at = NOW()`, `reversed_by = actor_id`, `reversal_reason = reason`, `reversal_idempotency_key = idem_key`.
   - Transition linked `receipts.status`: `ACTIVE -> VOID` (`void_reason`, `voided_by`, `voided_at`) — snapshots & `receipt_no` stay 100% immutable!

---

## 4. Cheque Lifecycle Architecture (`payment_mode = 'CHEQUE'`)

1. **Manual Cheque Intake (`POST /api/erp/payments/cheques` or `/payments` `CHEQUE` branch):**
   - Requires `payment_mode = 'CHEQUE'`, `instrument_ref` (cheque number, safe alphanumeric `4..100`), `instrument_date` (cheque date), `bank_name` (required for `CHEQUE`), `idempotency_key`, optional `deposit_date`, and validated invoice allocations and/or advance plan (supporting individual, family, advance-only, and invoice+advance).
   - Because `007` `chk_payments_amount_split` requires `allocated_amount + advance_amount = total_amount` while `019` `erp_verify_payment_allocation_sum()` exempts `'PENDING'` and pre-clearance `'BOUNCED'`, a `PENDING` cheque stores its planned `allocated_amount` and `advance_amount` on `payments` alongside full canonical allocation/advance splits in `pending_allocation_plan JSONB`, while creating **zero** `payment_allocations`, **zero** `fee_invoices` updates, **zero** `student_advance_credits`, **zero** `student_fee_ledger` rows, and **zero** `receipts` (`trg_guard_cheque_state_*` blocks accidental child inserts).
   - Returns **Pending Cheque Acknowledgment** (`acknowledgment_type="PENDING_CHEQUE_INTAKE"`, `receipt_issued=false`, `payment_status="PENDING"`).
2. **Deposit Recording (`POST /api/erp/payments/cheques/<payment_id>/deposit`, `TEACHER_ADMIN` or `CASHIER` collection permission):**
   - Only valid while `payment_mode = 'CHEQUE'` and `status = 'PENDING'`. Sets `deposit_date` (`>= instrument_date` or validated reasonable date) and audit event `CHEQUE_DEPOSITED`. Still `PENDING` with zero settlement!
3. **Manual Clearance Confirmation (`POST /api/erp/payments/cheques/<payment_id>/clear`, `TEACHER_ADMIN` only):**
   - Idempotent via `uq_payments_clearance_idemp (school_id, clearance_idempotency_key)`.
   - Locks `payments FOR UPDATE` (`status` must be `'PENDING'`, `payment_mode = 'CHEQUE'`) -> locks target `students` & `fee_invoices` (`FOR UPDATE`, ascending UUID) -> revalidates invoice `status` (`not DRAFT/VOID/PAID`) & `remaining_balance >= planned_alloc`!
   - *Conflict Safety:* If invoices were already settled/voided by another fresh cash payment while cheque was `PENDING`, clearance **fails cleanly with `409 CHEQUE_CLEARANCE_ALLOCATION_CONFLICT`** (admin can resolve via bounce/reconciliation, never over-paying an invoice!).
   - Atomically sets `payments.status = 'COMPLETED'`, `cleared_date`, `cleared_at = NOW()`, `cleared_by = actor_id`, inserts `payment_allocations`, updates `fee_invoices.paid_amount`, inserts `student_advance_credits` (if advance planned), appends `student_fee_ledger` `PAYMENT`/`ADVANCE_CREDIT` entries, and generates the single permanent **`RECEIPT` ID + immutable `receipts` record**!
4. **Pre-Clearance Bounce (`POST /api/erp/payments/cheques/<payment_id>/bounce`, `TEACHER_ADMIN` only):**
   - While `status = 'PENDING'`: transitions `PENDING -> BOUNCED` (idempotent via `bounce_idempotency_key`), sets `bounced_date`, `bounced_at = NOW()`, `bounced_by = actor_id`, `bounce_reason`. `cleared_at` stays `NULL`. Zero `receipts`, allocations, credits, or ledger entries exist.
5. **Post-Clearance Bounce (`POST /api/erp/payments/cheques/<payment_id>/bounce`, `TEACHER_ADMIN` only):**
   - Allowed **only** when `payment_mode = 'CHEQUE'`, `status = 'COMPLETED'`, and `cleared_at IS NOT NULL`. (`PARTIALLY_REFUNDED` -> `BOUNCED` blocked by `erp_guard_cheque_state`.)
   - Rejects (`409`) if active/processed `refunds` exist or linked `student_advance_credits.utilized_amount > 0`!
   - Executes exact compensating reversal mechanics (`COMPLETED -> BOUNCED`, restores `fee_invoices.paid_amount`, sets `student_advance_credits.reversed_amount = original_amount` & `status = 'REVERSED'`, appends compensating `REVERSAL` `DEBIT` ledger entries, preserves original `payment_allocations`, transitions `receipts` `ACTIVE -> VOID` with bounce reason, and records `CHEQUE_BOUNCED_POST_CLEARANCE` audit).

---

## 5. Receipt Integration Matrix (Building on Step 9E)

| Scenario | `payments.status` | `receipts` Row Exists? | `receipts.status` | Step 9E `document-data` / Detail Presentation |
| :--- | :--- | :---: | :---: | :--- |
| **Partial Refund** | `PARTIALLY_REFUNDED` | Yes | **`ACTIVE`** | Original receipt amount & snapshot preserved; `is_active_payment_confirmation=True`; `current_status.refund_status="PARTIALLY_REFUNDED"`, `refunded_amount`, reduced `net_settled_amount`, linked `refunds[]` summaries (`ReceiptRepository` query in 9F.6). |
| **Full Refund** | `REFUNDED` | Yes | **`ACTIVE`** | Original receipt proves valid initial collection; `current_status.refund_status="REFUNDED"`, `net_settled_amount="0.00"`, linked `refunds[]` summaries shown clearly. |
| **Payment Reversal** | `REVERSED` | Yes | **`VOID`** (`ACTIVE -> VOID`) | `status_presentation.is_void=True`, `watermark_label="VOID RECEIPT"`, `is_active_payment_confirmation=False`, `void_info` + `reversal_refund_details` populated (`net_settled_amount="0.00"`), original snapshot & historical branding preserved. |
| **Cheque Pending / Pre-Clearance Bounce** | `PENDING` / `BOUNCED` (`cleared_at IS NULL`) | **No** | N/A | Cheque acknowledgment returned instead; absent from `/api/erp/payments/receipts*`. |
| **Cheque Cleared** | `COMPLETED` | Yes (issued on clear) | **`ACTIVE`** | Standard Step 9E receipt with historical branding snapshot captured at clearance. |
| **Cheque Post-Clearance Bounce** | `BOUNCED` (`cleared_at IS NOT NULL`) | Yes | **`VOID`** (`ACTIVE -> VOID`) | Marked `VOID RECEIPT`, `is_active_payment_confirmation=False`, `void_info` cites bounce reason/actor, `reversal_refund_details` shows bounce timestamp/reason, historical snapshot/branding intact. |

---

## 6. Proposed Endpoints & RBAC Matrix

### 6.1 Endpoints (under `/api/erp/payments`)
- **Refunds:**
  - `POST /api/erp/payments/refunds` — request manual refund (`REQUESTED`)
  - `POST /api/erp/payments/refunds/<refund_id>/approve` — approve (`TEACHER_ADMIN`)
  - `POST /api/erp/payments/refunds/<refund_id>/reject` — reject (`TEACHER_ADMIN`)
  - `POST /api/erp/payments/refunds/<refund_id>/cancel` — cancel requester-owned uncompleted refund (`REJECTED` DB state + `REFUND_CANCELLED` audit)
  - `POST /api/erp/payments/refunds/<refund_id>/complete` — confirm manual payout (`PROCESSED`)
  - `GET /api/erp/payments/refunds`, `GET /api/erp/payments/refunds/<refund_id>`, `GET /api/erp/payments/refunds/<refund_id>/document-data` (`PDF_RECEIPT` / `PAYMENTS` read-only desktop JSON)
- **Payment Reversal:**
  - `POST /api/erp/payments/<payment_id>/reverse` (`TEACHER_ADMIN` only)
- **Cheque Lifecycle:**
  - `POST /api/erp/payments/cheques` (or enabling `CHEQUE` intake returning `PENDING` acknowledgment; also support `GET /api/erp/payments/cheques` or `?payment_mode=CHEQUE` history filter)
  - `POST /api/erp/payments/cheques/<payment_id>/deposit`
  - `POST /api/erp/payments/cheques/<payment_id>/clear` (`TEACHER_ADMIN`)
  - `POST /api/erp/payments/cheques/<payment_id>/bounce` (`TEACHER_ADMIN`)
  - `GET /api/erp/payments/cheques/<payment_id>` (detail + `pending_allocation_plan` + clearance/bounce status)

### 6.2 Compact Request / Response Examples
- **Refund Request (`POST /api/erp/payments/refunds`, `201`):**
  ```json
  // Request (invoice_id null for advance-only refund)
  {"payment_id": "uuid", "student_id": "uuid", "invoice_id": "uuid", "amount": "500.00", "refund_mode": "UPI", "reason": "Duplicate term payment", "idempotency_key": "ref-req-001"}
  // Response (data)
  {"refund": {"refund_id": "uuid", "refund_no": "SCHA-REF-000001", "status": "REQUESTED", "amount": "500.00", "financial_mutation_applied": false, "reserved_against_balance": true}}
  ```
- **Manual Refund Completion (`POST /api/erp/payments/refunds/<refund_id>/complete`, `200`, `TEACHER_ADMIN`):**
  ```json
  // Request
  {"refund_mode": "BANK_TRANSFER", "reference_no": "NEFT-998812", "idempotency_key": "ref-comp-001"}
  // Response (data)
  {"refund": {"refund_id": "uuid", "refund_no": "SCHA-REF-000001", "status": "PROCESSED", "amount": "500.00"}, "payment": {"payment_id": "uuid", "status": "PARTIALLY_REFUNDED", "refunded_amount": "500.00", "net_settled_amount": "1000.00"}, "ledger_entry_type": "REFUND"}
  ```
- **Payment Reversal (`POST /api/erp/payments/<payment_id>/reverse`, `200`, `TEACHER_ADMIN`):**
  ```json
  // Request
  {"reason": "Posted under wrong student code", "idempotency_key": "rev-001"}
  // Response (data)
  {"payment": {"payment_id": "uuid", "payment_no": "SCHA-PAY-000004", "status": "REVERSED", "net_settled_amount": "0.00"}, "receipt": {"receipt_id": "uuid", "status": "VOID"}, "ledger_entry_type": "REVERSAL"}
  ```
- **Cheque Intake & Clearance (`POST /api/erp/payments/cheques`, `201`; `/clear`, `200`):**
  ```json
  // Intake Response (data) — zero receipt issued
  {"acknowledgment_type": "PENDING_CHEQUE_INTAKE", "payment_id": "uuid", "payment_no": "SCHA-PAY-000009", "payment_status": "PENDING", "receipt_issued": false, "total_amount": "1500.00"}
  // Clear Request / Response (data) — atomic settlement + receipt issued
  {"cleared_date": "2026-12-07", "idempotency_key": "clr-001"} -> {"payment_status": "COMPLETED", "receipt_issued": true, "receipt": {"receipt_id": "uuid", "receipt_no": "SCHA-RCP-000009", "status": "ACTIVE"}}
  ```

### 6.3 RBAC & Entitlement Enforcement (`PAYMENTS`, `domain_scope="ERP"`)
- **New Active Permissions Strategy (Watch Existing Auth Tests!):**
  - Keep `FUTURE_PERMISSION_NAMESPACES["payments"]` with `>= 2` entries AND keep `"payments:refunds:create"` inside it unless `test_step9c_payments.py:1021` is explicitly updated, OR activate granular Step 9F keys cleanly:
    `payments:refunds:request`, `payments:refunds:read`, `payments:refunds:approve`, `payments:refunds:complete`, `payments:reversals:manage`, `payments:cheques:collect`, `payments:cheques:manage`.
- **Role Rules:**
  - **`TEACHER_ADMIN`:** All school-scoped refund request/approve/reject/complete, reversal, cheque deposit/clear/bounce, and history/document-data.
  - **`CASHIER`:** Authorized refund requests (`REQUESTED`), own request cancel, own collection refund/cheque history, cheque `PENDING` intake/deposit (`payments:cheques:collect`) **if** enabled by school policy. Strictly `403` on approve, complete, reject, payment reverse, cheque clear, cheque bounce!
  - All other roles (`TEACHER`, `QR_STAFF`, `QR_OPERATOR`, `ACCOUNTANT`, `TRANSPORT_MANAGER`, `LIBRARIAN`, `SUPER_ADMIN`): `403` denied by default.
  - **Grace Policies:** `GRACE` `READ_ONLY` and `BLOCK_BILLING` allow `GET` history/`document-data` (`200`) and block all Step 9F `POST` writes (`403 SUBSCRIPTION_GRACE_READ_ONLY` / `SUBSCRIPTION_GRACE_BILLING_BLOCKED`); `LOCKED` / `EXPIRED` / disabled `PAYMENTS` block all (`403`).

---

## 7. Concurrency, Lock Order & Reconciliation Invariants

- **Canonical Deterministic Lock Order (Zero Deadlocks Across `9C`–`9F`):**
  1. `id_counters` (inside `IDGenerator.next_id` when generating `REF` / `RECEIPT`) or `idempotency` check -> Wait: remember `IDGenerator` locks `id_counters` row; acquire financial locks in fixed order:
     **`payments FOR UPDATE` -> `student_advance_credits FOR UPDATE` -> `fee_invoices FOR UPDATE` (ascending UUID) -> `refunds FOR UPDATE` -> `receipts FOR UPDATE` -> `id_counters` (`next_id`) -> `student_fee_ledger` append!**
     *(Note: matches trigger `erp_validate_refund_integrity` lock order `payments FOR UPDATE` -> `student_advance_credits FOR UPDATE` AND matches `9D.6` `lock_payments_for_share` -> `credits` -> `fee_invoices FOR UPDATE`!)*
- **Races Covered:**
  - *Concurrent Refund Reservations:* `erp_validate_refund_integrity` locks `payments FOR UPDATE` so two simultaneous refund requests see cumulative `REQUESTED + APPROVED + PROCESSED` accurately.
  - *Refund vs Reversal:* `payments FOR UPDATE` + `erp_prevent_payment_reversal_refund_overlap` prevents reversing any payment with active refunds or vice versa.
  - *Refund vs Advance Utilization (`9D.6`):* Both lock parent `payments` (`FOR UPDATE` vs `FOR SHARE`) and check `student_advance_credits` + `REQUESTED/APPROVED` refunds (`get_reserved_advance_refunds_by_payment`), preventing double-spending the same advance rupee.
  - *Cheque Clearance vs Fresh Cash Collection:* `clear_cheque` locks target `fee_invoices FOR UPDATE` (`remaining_before >= planned_alloc`) and aborts with `409 CHEQUE_CLEARANCE_ALLOCATION_CONFLICT` if cash already paid those invoices.
- **Reconciliation Invariant:**
  - For every student: `SUM(fee_invoices.total_amount - paid_amount - adjusted_amount) - SUM(available student_advance_credits) == latest student_fee_ledger.balance_after` across collections, utilization, refunds, reversals, and cleared/bounced cheques!

---

## 8. Migration Assessment

- **Required New Migrations:** **NONE (`001`–`019` suffice).** Zero overlap with reserved staged Migration `020` (`show_website`).
- **Minor Constraints/Notes to Monitor (Optional Future Proposal `021+` only if requested later):**
  1. Distinct `'CANCELLED'` status literal on `refunds` (avoided cleanly via `'REJECTED'` + `REFUND_CANCELLED` audit + reason prefix).
  2. Dedicated `refunds.other_mode_description` column (description safely stored inside `reason` / `reference_no` cleanly).
  3. Dedicated cheque acknowledgment entity ID (cleanly uses `payment_no` `{SCHOOL_CODE}-PAY-...` already issued on `PENDING` intake without needing a new `id_entity_types` row).

---

## 9. Step 9F.2–9F.8 File-Wise Implementation Plan

- **`9F.2` Refund Request & Approval/Rejection/Cancellation:**
  - `permissions.py` (activate Step 9F permissions preserving `FUTURE_PERMISSION_NAMESPACES["payments"]` test invariants), `refund_repository.py` (new repo), `refund_service.py` (request, approve, reject, cancel, list, detail), `payments.py` (`/refunds*` endpoints), `app/__init__.py` wiring, offline tests `test_step9f_refunds.py`.
- **`9F.3` Manual Refund Completion & Refund Document-Data:**
  - Extend `refund_repository.py` & `refund_service.py` (`complete_refund`, invoice/advance balance mutations, compensating `REFUND` `DEBIT` ledger writes, `get_refund_document_data` desktop JSON with strict allowlists + branding snapshot), extend `payments.py` (`/complete`, `/document-data`), offline completion & reconciliation tests.
- **`9F.4` Payment Reversal:**
  - Extend `payment_repository.py` & create `reversal_service.py` (or add clean methods on `PaymentReversalService` / `payment_repository.py`) handling `COMPLETED -> REVERSED`, restoring invoice `paid_amount`, reversing unused advance credits, appending `REVERSAL` `DEBIT` ledger rows, transitioning `receipts ACTIVE -> VOID`, adding `POST /api/erp/payments/<id>/reverse`, and offline tests.
- **`9F.5` Cheque Lifecycle (`PENDING` / `DEPOSIT` / `CLEAR` / `BOUNCE`):**
  - Enable `CHEQUE` intake & `pending_allocation_plan` persistence (`payment_service.py` / new `cheque_service.py` + `cheque_repository.py`), implement deposit, clearance (`fee_invoices` revalidation + atomic receipt/allocation/credit/ledger issuance), pre-clearance & post-clearance bounce, routes under `/api/erp/payments/cheques*`, and offline tests.
- **`9F.6` Step 9E Receipt Integration Refresh:**
  - Update `ReceiptRepository` & `ReceiptService` (`receipt_service.py`) to batch-load linked `refunds[]` summaries (`refund_id`, `refund_no`, `amount`, `status`, `refund_mode`, `processed_at`) and cheque bounce/reversal metadata into `get_receipt_detail` and `get_receipt_document_data` `current_status.reversal_refund_details` cleanly.
- **`9F.7` Security, RBAC, Concurrency & Comprehensive Offline Tests:**
  - Full adversarial test suite (`test_step9f_security_and_reconciliation.py`): separation of duties, over-refund/double-refund/overlap races, advance-refund vs 9D utilization conflict checks, cheque clearance conflict, `VOID` receipt safety, privacy allowlists, `compileall`, and protected hashes.
- **`9F.8` Documentation & Step 9F Acceptance / Deferred Validation Freeze:**
  - Sync `PAYMENT_COLLECTION_MANAGEMENT.md`, `PAYMENT_HISTORY_MANAGEMENT.md`, `API_REFERENCE.md`, `STEP_9_PROGRESS.md`, and produce `STEP_9F_IMPLEMENTATION_ACCEPTANCE_REPORT.md`.

---

## 10. Unresolved Risks & Decisions Requiring Approval

1. **Full Refund Receipt Status Rule:** Confirm policy keeping `receipts.status = 'ACTIVE'` for `REFUNDED` payments (`current_status.refund_status = "REFUNDED"`, `net_settled_amount = "0.00"`), reserving `ACTIVE -> VOID` strictly for `REVERSED` and post-clearance `BOUNCED`.
2. **Same-Admin Approve/Complete Policy:** Confirm whether a single school `TEACHER_ADMIN` may both request and approve/complete their own administrative refund request, OR if a separate approver actor (`approved_by <> requested_by`) is strictly required when multiple admins exist (note: Cashiers are always blocked from approving/completing).
3. **Partial Advance Refund + Partial Utilization Interaction:** Confirm `student_advance_credits.status` becomes `'REFUNDED'` when exhausted strictly by refunds (`utilized_amount == 0`) and `'EXHAUSTED'` when exhausted by combined `utilized + refunded == original_amount`, staying `'AVAILABLE'` while positive balance remains.
4. **Permission Naming vs Existing Regression Assertions:** Confirm preserving legacy `"payments:refunds:create"` inside `FUTURE_PERMISSION_NAMESPACES["payments"]` (checked by `test_step9c_payments.py:1021`) vs updating that test when promoting permissions.
5. **Live Database Deferral:** Live PostgreSQL trigger behavior (`erp_validate_refund_integrity`, `erp_guard_cheque_state`, `erp_prevent_payment_reversal_refund_overlap`, `erp_verify_payment_allocation_sum`, `erp_verify_advance_utilization_sum`) remains unexecuted until deferred online validation resumes.
