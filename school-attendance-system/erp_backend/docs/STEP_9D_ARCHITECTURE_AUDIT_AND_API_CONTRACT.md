# Step 9D.1 — Sibling Payments & Advance Fee Architecture Audit & API Contract

> **Checkpoint:** Step `9D.1` (Architecture Audit & API Contract Preparation Only — **Zero Application Code or Migration Changes**)  
> **Baseline:** Step 9C locally accepted (`240/240` backend pytest PASS, `81/81` payment API PASS, `173` DB PASS + `5` historical `PENDING`, `9/9` rollback guards PASS, `20/20` live HTTP smoke PASS, `7,432/7,432` protected hashes matched, Migrations/Rollbacks `001`–`019` frozen).  
> **Backup & Protected Baseline:** `step9d_backup_20261206_054946` (`12` target files) and `step9d_protected_hashes_before.json` (`7,439` total hashes, listing approved future `9D` extension files while locking frozen `001`–`019`, Step 3–8I, `test_step9c_payments.py`, legacy `backend/`, `desktop_app/`, and `mobile_app/`).

---

## 1. Existing Schema Compatibility & Sibling Relationship Audit

### 1.1 Guardian & Sibling Graph (`005_students.sql`, `015`, `016`, [guardian_repository.py](../app/repositories/guardian_repository.py))
- **Verified Many-to-Many Schema:** `guardians` (`uq_guardians_school_id`) links to `students` (`uq_students_school_id`) via `student_guardians` carrying composite FKs `(school_id, student_id)` and `(school_id, guardian_id)` — database constraints guarantee **same-school** relationships only.
- **Relationship History Preserved:** Migration `015` supports soft-ending (`is_active`, `ended_at`, `ended_by`, `end_reason`), enforces `(is_active = TRUE AND ended_at IS NULL) OR (is_active = FALSE AND ended_at IS NOT NULL)`, clears `is_primary_contact` & `is_fee_payer` on ended links, and preserves historical rows cleanly alongside `uq_student_guardians_active_pair WHERE is_active = TRUE`.
- **Anti-Inference Guarantee:** [guardian_service.py](../app/services/guardian_service.py) derives siblings strictly from active `student_guardians` sharing an active `guardian_id` (no merging/inference by surname, phone number, address, or `payer_name`).
- **Observed Repository Gap (Safe Backend Query Fix in `9D.2`):** `GuardianRepository.list_links_for_student` checks `sg.is_active = TRUE AND g.is_active = TRUE`, whereas `GuardianRepository.list_links_for_guardian` (`L234`) omits `g.is_active = TRUE` and student status eligibility (`ACTIVE` / collectible dues). Step `9D.2` family discovery queries must explicitly filter `g.is_active = TRUE AND sg.is_active = TRUE` and scope returned guardian metadata to minimal safe billing fields (`id`, `full_name`, `mobile`, `is_active`, link `relationship`, `is_fee_payer`, `is_primary_contact` — omitting `alternate_mobile`, `email`, `occupation`, `address`, `photo_file_id` for Cashiers).

### 1.2 Combined Family Payment Compatibility (`007_payments.sql`, `019`)
| Table / Constraint | Existing Support | Step 9D Verdict |
| :--- | :--- | :--- |
| `payments` | `payer_guardian_id UUID` (`fk_payments_guardian`), nullable `primary_student_id`, `is_family_payment BOOLEAN`, nullable `academic_year_id` (`019`), `allocated_amount + advance_amount = total_amount`. | **Fully compatible** — set `is_family_payment=TRUE`, `payer_guardian_id=<uuid>`, `primary_student_id=NULL` (when >=2 siblings), `academic_year_id=NULL` on mixed sessions. Zero migration needed. |
| `payment_allocations` | `(school_id, payment_id, student_id, invoice_id, allocated_amount)`, `uq_payment_alloc_pair`, composite FKs, `erp_validate_payment_allocation()` (checks same school, invoice `student_id == allocation.student_id`, non-`DRAFT`/`VOID`), deferred sum check `erp_verify_payment_allocation_sum()`. | **Fully compatible** — supports 1 `payment_id` allocated across multiple verified siblings and invoices. |
| `receipts` | `uq_receipts_one_per_payment` (1 permanent receipt per payment), `allocation_snapshot JSONB`, `payment_snapshot JSONB`, immutable `erp_protect_receipt_immutability()`. | **Fully compatible** — 1 consolidated `RECEIPT` ID captures student-wise & invoice-wise breakdowns. |
| `payment_preview_batches` | Includes `payer_guardian_id`, `primary_student_id`, `advance_student_id`, `is_family_payment`, `total_amount`, `allocated_amount`, `advance_amount` (`chk_ppb_split`, `chk_ppb_adv_student`). | **Fully compatible** — Step 9C `confirm_payment` (`L1177`) simply has an intentional single-student guard that Step `9D.4` will generalize cleanly. |

### 1.3 Advance Fee Schema & Ledger Audit (`006`, `007`, `019`, [invoice_repository.py](../app/repositories/invoice_repository.py))
- **Authoritative Balance Sources (Single Source of Truth):**
  - `student_advance_credits` (`019`):
    - **Original:** `original_amount` (immutable via `trg_validate_advance_credit_creation`).
    - **Utilized:** `utilized_amount` (verified at `COMMIT` by `erp_verify_advance_utilization_sum()` against `SUM(advance_credit_applications.applied_amount)`).
    - **Refunded / Reversed:** `refunded_amount`, `reversed_amount` (`chk_sac_balance_cap`: `utilized + refunded + reversed <= original_amount`).
    - **Available Balance:** `original_amount - utilized_amount - refunded_amount - reversed_amount` (when `status = 'AVAILABLE'`). **No second authoritative advance balance table is created.**
- **Genuine Schema Limitations Found (No Migration 020 Needed):**
  1. **Single Advance Owner Per Payment:** `payments` has one scalar `advance_student_id`, `student_advance_credits` enforces `uq_sac_source_payment UNIQUE (school_id, source_payment_id)`, and `erp_validate_advance_credit_creation()` requires `v_pay.advance_student_id = NEW.student_id`. **One payment cannot split advance across multiple siblings.** *Supported Workflow:* Allow at most one explicit `advance_student_id` per payment (validated as linked to `payer_guardian_id` if combined with a sibling payment); fund advances for different siblings via separate student-specific advance payments.
  2. **Advance-Only Utilization vs `payments` / `payment_allocations` / `receipts`:** `payments` requires `total_amount > 0`; `payment_allocations` requires `payment_id NOT NULL`; `receipts` requires `payment_id NOT NULL` (`uq_receipts_one_per_payment`). **Advance-only utilization must NEVER insert a fake cash or zero-value row into `payments`, `payment_allocations`, or `receipts`.** Instead, it records append-only `advance_credit_applications`, increments `fee_invoices.adjusted_amount` (`paid_amount + adjusted_amount <= total_amount`, matching [test_04_financial.py](../../erp_database/tests/test_04_financial.py) and preserving `total_collected = SUM(paid_amount)`), appends `student_fee_ledger` (`entry_type='ADVANCE_APPLIED'`), and issues an immutable **Advance Utilization Settlement Acknowledgment** (`application_ids`, `idempotency_key`, source `payment_no`/`receipt_no` references, `audit_id`, `request_id`).
  3. **Ledger `balance_after` Reclassification & `invoice_repository` Sync:** When advance is collected (`ADVANCE_CREDIT`, `CREDIT`), `student_fee_ledger.balance_after` already decreases (`-= advance_amount`). When existing advance is later utilized (`ADVANCE_APPLIED`), `invoice_repository.get_student_account_summary()` (`L473–474`) computes unapplied ledger advance via `SUM(ADVANCE_CREDIT) - SUM(ADVANCE_APPLIED)` while net receivable `total_out - advance_credit` stays unchanged (`fee_invoices` due drops by `X`, unapplied advance drops by `X`). Posting `ADVANCE_APPLIED` (`amount = X`, `reference_type = 'ADVANCE'`, preserving `balance_after` unchanged as a sub-account reclassification — see Section 6 Decision #1) avoids double-reducing `balance_after` while keeping `invoice_repository` accurate until advance balances query `student_advance_credits` directly.

---

## 2. Combined Sibling & Advance Architecture

### 2.1 Family Dues & Sibling Payments (`9D.2`–`9D.4`)
- **Verified Family Discovery & Outstanding Dues:** Query `guardians` (`is_active = TRUE`) + `student_guardians` (`is_active = TRUE`) + `students` + active enrollments + collectible `fee_invoices` (`ISSUED`/`PARTIAL`/`OVERDUE`) + `student_advance_credits` summaries in batched SQL (no N+1). Returns guardian summary (minimal PII), per-student collectible invoices, `current_session_outstanding`, `previous_session_outstanding`, student total due, available student advance summary, and combined `family_total_outstanding`.
- **Combined Sibling Payment Execution:** Preserves `1` `PAYMENT` ID, `1` consolidated `RECEIPT` ID, explicit `allocations: [{"student_id", "invoice_id", "amount"}]`, full & partial settlement, mixed-session attribution (`payments.academic_year_id = NULL` on mixed sessions; per-invoice `academic_year_id` on ledger `PAYMENT` `CREDIT` rows), zero auto-allocation across siblings, and zero sibling credit transfer.

### 2.2 Advance Collection & Advance Utilization (`9D.5`–`9D.6`)
- **Advance Collection (`allocated_amount >= 0`, `advance_amount > 0`):** Requires explicit `advance_student_id`, positive `advance_amount`, manual `confirmed_received: true`, and valid manual mode/reference. Never silently converts overpayment into advance without explicit preview & operator confirmation. Inserts `payments`, `student_advance_credits`, `student_fee_ledger` (`ADVANCE_CREDIT`, `CREDIT`), optional `payment_allocations` (if `allocated_amount > 0`), and `1` consolidated `receipts` record capturing explicit `allocated_amount`, `advance_amount`, and `advance_student` in `payment_snapshot`.
- **Advance Utilization & Carry-Forward (`payments:advance:utilize`):**
  - Supports partial & full utilization across **one or more `AVAILABLE` credit rows** (`student_advance_credits` in oldest-first FIFO or explicit `credit_ids` order, **strictly matching the same `student_id`**) against one or more collectible invoices of that student across any academic session (`student_advance_credits.academic_year_id` is informational only).
  - **Fresh Cash + Existing Advance Combined Visit:** Because `payment_preview_batches` (`allocated_amount + advance_amount = total_amount`) and `receipts` (`uq_receipts_one_per_payment`) model fresh receipted money exclusively, using existing advance alongside fresh cash executes in **two explicit sequential atomic operations** (or UI orchestration): Step 1 applies existing advance (`POST /advances/utilize` -> lowers `fee_invoices` remaining via `adjusted_amount`, zero fake cash receipt); Step 2 collects fresh manual payment (`POST /preview` -> `POST /payments` -> receipts only fresh funds received today).

---

## 3. Financial Invariants & Deterministic Concurrency Strategy

1. **Money Conservation Invariants:**
   - Fresh payment confirmation: `allocated_amount + advance_amount == total_received_amount`; `SUM(payment_allocations.allocated_amount) == payments.allocated_amount`; `advance_amount == student_advance_credits.original_amount`.
   - Advance utilization confirmation: `SUM(advance_credit_applications.applied_amount) == SUM(delta student_advance_credits.utilized_amount) == SUM(delta fee_invoices.adjusted_amount) <= sum of remaining invoice balances` and `utilized + refunded + reversed <= original_amount`.
   - Cross-session / combined visit invariant: `fresh_received_funds + existing_advance_utilized == total_invoice_settlement + newly_created_advance` (with zero duplicate `PAYMENT` ledger credits or double-counted collection totals).
2. **Deterministic Deadlock-Free Lock Ordering (Single `db.transaction()`):**
   1. Re-verify active actor within `school_id`.
   2. Reserve `payment_idempotency_keys` (`INSERT ... ON CONFLICT DO NOTHING` + `FOR UPDATE` on conflict; also enforce `advance_credit_applications` idempotency key).
   3. Lock `payment_preview_batches` (`FOR UPDATE`).
   4. Validate active `guardians` & `student_guardians` (`FOR SHARE`).
   5. Lock `student_advance_credits` rows (`ORDER BY id ASC FOR UPDATE`).
   6. Lock target `fee_invoices` across all included student(s) (`ORDER BY fi.id ASC FOR UPDATE OF fi`).
   7. Execute counters, `IDGenerator`, ledger (`student_fee_ledger` running `balance_after`), `receipts` snapshots, audit logs, and deferred PostgreSQL commit triggers (`erp_verify_payment_allocation_sum`, `erp_verify_advance_utilization_sum`).

---

## 4. Proposed Step 9D API Contracts & RBAC Matrix

> **Backward Compatibility:** All 7 Step 9C endpoints remain 100% compatible; optional fields extend existing `/preview` & `/payments` payloads cleanly. **New permissions (`payments:advance:utilize`) are NOT activated in Step 9D.1.**

| Endpoint | Method | Role / Permission Gate | Purpose & Key Contract Fields |
| :--- | :---: | :--- | :--- |
| `/api/erp/payments/students/<student_id>/family` | `GET` | `TEACHER_ADMIN`, `CASHIER` (`payments:read`) | Lists verified active guardians (`is_fee_payer`, relationship) & verified same-school siblings for fee collection (`404 STUDENT_NOT_FOUND`). |
| `/api/erp/payments/guardians/<guardian_id>/outstanding` | `GET` | `TEACHER_ADMIN`, `CASHIER` (`payments:read`) | Paginated read-only family dues: guardian summary (minimal PII), per-student enrollments/invoices, session breakdown, student advance balance summary, `family_total_outstanding`. Error codes: `GUARDIAN_NOT_FOUND`, `GUARDIAN_INACTIVE`, `NO_ACTIVE_STUDENTS`. |
| `/api/erp/payments/preview` *(extended)* | `POST` | `TEACHER_ADMIN`, `CASHIER` (`payments:preview`) | Accepts existing Step 9C single-student payload **OR** Step 9D optional `is_family_payment` (`payer_guardian_id`), `allocations: [{student_id?, invoice_id, amount}]`, optional `advance_student_id` + `advance_amount` (`>= 0`, allowing advance-only when `allocations=[]` and `advance_amount == total_amount`). Error codes: `GUARDIAN_STUDENT_MISMATCH`, `INVALID_ADVANCE_TARGET`, `FAMILY_PAYMENT_SINGLE_ADVANCE_OWNER_ONLY`. |
| `/api/erp/payments` *(extended)* | `POST` | `TEACHER_ADMIN`, `CASHIER` (`payments:collect`) | Confirms persisted single-student, family sibling, and/or advance-creating `payment_preview_batches` under `idempotency_key`; issues 1 `PAYMENT` ID, 1 consolidated `RECEIPT` ID, optional `student_advance_credits` row + `ADVANCE_CREDIT` ledger entry. |
| `/api/erp/payments/students/<student_id>/advances` | `GET` | `TEACHER_ADMIN`, `CASHIER` (`payments:read`) | Authoritative student advance summary (`total_original`, `total_utilized`, `total_refunded`, `total_reversed`, `available_balance` from `student_advance_credits`), paginated credits, and application history (scoped cleanly; never exposes other cashiers' full payment receipts). |
| `/api/erp/payments/advances/preview` | `POST` | `TEACHER_ADMIN`, `CASHIER` (`payments:advance:utilize`) | Preview explicit utilization of a single student's `student_advance_credits` (`source_credit_ids?`, `allocations: [{invoice_id, amount}]`) under `REPEATABLE READ` + `state_fingerprint` over both credit balances and target invoices (`INSUFFICIENT_ADVANCE_BALANCE`, `CROSS_STUDENT_ADVANCE_PROHIBITED`). |
| `/api/erp/payments/advances/utilize` | `POST` | `TEACHER_ADMIN`, `CASHIER` (`payments:advance:utilize`) | Idempotent atomic utilization (`preview_id`/`preview_hash` or direct idempotent execute per Decision #2); locks credits + invoices, inserts `advance_credit_applications`, increments `student_advance_credits.utilized_amount` & `fee_invoices.adjusted_amount`, writes `ADVANCE_APPLIED` ledger & `ADVANCE_UTILIZED` audit, returns immutable settlement acknowledgment (no fake `payments`/`receipts` row). |

- **Entitlements & Denial Rules:** All routes enforce `@require_entitlement("PAYMENTS", domain_scope="ERP")`, block writes during `GRACE_READ_ONLY`/`BLOCK_BILLING`, deny `TEACHER`, `QR_STAFF`, `QR_OPERATOR`, and `SUPER_ADMIN` (`403`), and maintain `CASHIER` own-collection history restrictions (`403`/`404`). Zero background workers, zero PDF/Excel libs, bounded pagination (`50`/`100`), reusing `DatabaseManager` pool (`minconn=1`, `maxconn=3`).

---

## 5. Step 9D Implementation Roadmap (`9D.2`–`9D.8`)

1. **`9D.2` — Verified Sibling Discovery & Family Dues:** Safe active guardian/sibling query (`g.is_active = TRUE`), `GET .../family`, `GET .../guardians/<id>/outstanding`. Mandatory tests: cross-school denial, inactive/ended guardian exclusion, no phone/surname inference, pagination totals, cashier minimal PII.
2. **`9D.3` — Combined Sibling Payment Preview:** Multi-sibling validation against verified guardian, `state_fingerprint` across sibling invoices, zero mutation. Mandatory tests: unlinked child rejection, duplicate invoice rejection, cross-school rejection, partial/multi-session projection.
3. **`9D.4` — Atomic Sibling Payment Confirmation:** Single `PAYMENT` + `RECEIPT` snapshot for sibling splits, UUID-ordered locking, sibling history filters. Mandatory tests: concurrency race, atomic rollback, `1` receipt per family payment, cashier own-history isolation.
4. **`9D.5` — Advance Fee Collection & Student Balance APIs:** Advance-only + invoice+advance flows, `student_advance_credits` creation, `GET .../students/<id>/advances`, single advance owner enforcement. Mandatory tests: excess not auto-treated as advance, single advance owner check, immutable snapshots, rollback safety.
5. **`9D.6` — Advance Utilization & Carry-Forward:** Activate `payments:advance:utilize`, `POST .../advances/preview` & `.../utilize`, cross-session utilization, FIFO/explicit credits, zero duplicate ledger credits. Mandatory tests: concurrent double-spend `[201/200, 409]` / insufficient balance, cross-sibling utilization block, carry-forward across closed/new sessions, `paid_amount` vs `adjusted_amount` accounting check.
6. **`9D.7` — Full Financial Integrity, Concurrency, Security & Regression:** Live `127.0.0.1:5001` HTTP smoke, full backend pytest, full DB suite + rollback guards, query plan check, protected hashes, scratch cleanup.
7. **`9D.8` — Final Acceptance & Step 9E Handoff:** Docs, UI field contracts, pending check updates, preserving mandatory **Step 9E** historical `receipts.branding_snapshot` retention blocker.

---

## 6. Unresolved Decisions Requiring Explicit Approval Before Step `9D.2`

1. **`student_fee_ledger` Sign Convention on `ADVANCE_APPLIED` (`9D.6`):** Keeping `ADVANCE_APPLIED` `direction='DEBIT'` increases `balance_after` back upward (matching `invoice_repository.py:438`), whereas keeping `balance_after` unchanged on `ADVANCE_APPLIED` (reclassification from unapplied advance to invoice `adjusted_amount`) keeps `balance_after == net_account_balance`. Recommend **preserving `balance_after` unchanged (`reclassification` semantic) and sourcing advance balances directly from `student_advance_credits`** rather than ledger differences.
2. **Advance Utilization Two-Phase Preview Persistence (`9D.6`):** `payment_preview_batches` currently has `payment_mode VARCHAR(30) NOT NULL` and `total_amount > 0` CHECK. Options: (a) store utilization previews cleanly using `payment_mode = 'ADVANCE_UTILIZATION'` (`total_amount = total_applied_amount`, `advance_amount = 0.00`, `allocated_amount = total_applied_amount`, `EXECUTED` without linking `executed_payment_id`) OR (b) use direct atomic idempotent `POST /advances/utilize` with live `expected_available_balance` / `idempotency_key` (`uq_aca_idemp`). Confirm preferred approach for `9D.6`.
3. **Guardian Family Ownership of `advance_student_id` (`9D.5`):** When combining a sibling payment (`payer_guardian_id = G`) with excess advance (`advance_student_id = S`), confirm requiring `S` to be an active linked child of `G` (`student_guardians`), AND confirm rejecting multi-sibling advance splitting in one payment with an explicit guidance error (`400 SINGLE_ADVANCE_STUDENT_PER_PAYMENT`).
4. **Student Eligibility Statuses for Family Payments (`9D.2`):** Confirm whether inactive/graduated/TC students (`INACTIVE`, `TC_ISSUED`, `PASSED_OUT`, `DROPPED`) who still hold unpaid historical `ISSUED`/`OVERDUE` invoices remain eligible for family dues clearance (recommended: **Yes** for clearing remaining unpaid historical invoices, **No** for collecting new advance payments on non-`ACTIVE` students).
5. **Cashier Scope on Advance Balances vs Source Receipts (`9D.5`):** Confirm `CASHIER` may view any student's aggregate `student_advance_credits` available balance & application summary (needed to apply prior advance at the counter) while hiding payment receipt references/details collected by *other* cashiers (`payments` isolation preserved).
