# Step 9D Implementation Handoff — Sibling Payments & Advance Fee Management

> **Prerequisite Baseline:** Step 9C locally accepted (`240/240` backend pytest PASS, `81/81` payment API PASS, `173` DB checks PASS + `5` historical `PENDING`, `9/9` rollback guards PASS, `7,432/7,432` protected hashes matched, Migrations `001`–`019` frozen).  
> **Workflow Gate:** Begins only upon explicit approval for Step `9D.1` (Architecture Audit). **Do NOT create Migration 020** unless a verified, blocking schema limitation is proven during the `9D.1` audit.

---

## 1. Reusable Step 9C & Migration 019 Infrastructure

| Component | Location / Table | Reuse Notes for Step 9D |
| :--- | :--- | :--- |
| **`PaymentRepository`** | [payment_repository.py](../app/repositories/payment_repository.py) | Extend parameterized SQL methods on caller cursor; reuse student summary, `FOR UPDATE OF fi` UUID-ordered locking, bounded `expire_stale_previews(..., limit=200)`, idempotency reservation, allocation inserts, ledger appends, and immutable receipt inserts. |
| **`PaymentService`** | [payment_service.py](../app/services/payment_service.py) | Reuse `_parse_strict_positive_money`, `_validate_manual_mode_and_references`, `_is_sensitive_key`, `_compute_state_fingerprint`, `_compute_preview_hash`, `confirm_payment` transaction skeleton, `_serialize_payment_record`, and `_serialize_allocation_detail`. |
| **`payment_preview_batches`** | Migration `019` (`142`–`185`) | Already includes `payer_guardian_id`, `primary_student_id`, `advance_student_id`, `is_family_payment`, `allocated_amount`, `advance_amount` (`chk_ppb_split`, `chk_ppb_adv_student`), `preview_hash`, `state_fingerprint`, `preview_payload`. |
| **`payment_idempotency_keys`** | Migration `007` (`12`–`24`) | Atomic `INSERT ... ON CONFLICT DO NOTHING` + `FOR UPDATE` reservation & `24h` cached replay (`200`) / conflict (`409`) / actor check (`403`). |
| **`payments` & `payment_allocations`** | Migration `007` + `019` | `payments` already includes `payer_guardian_id`, `primary_student_id`, `advance_student_id`, `is_family_payment`, `allocated_amount`, `advance_amount` (`allocated + advance = total`). `payment_allocations` links `1` payment across `N` students & invoices (`uq_payment_alloc_pair`). |
| **`receipts`** | Migration `007` + `019` | Generates `1` immutable consolidated receipt (`{SCHOOL_CODE}-RCP-000001`) per payment (`uq_receipts_one_per_payment` — verify index/constraint) with `allocation_snapshot`, `payment_snapshot`, `branding_snapshot`, `pdf_file_id=NULL`. |
| **`IDGenerator`** | [id_generator.py](../app/services/id_generator.py) | Transactional cursor-bound `PAYMENT` (`PAY`) & `RECEIPT` (`RCP`) ID allocation. |
| **Ledger Conventions** | `student_fee_ledger` | Append-only journal; per-student running `balance_after`; per-invoice `academic_year_id`. Verify exact `entry_type`/`reference_type`/`direction` CHECK values in `006_billing.sql` & `019` during `9D.1`. |
| **Guardian & Sibling Graph** | `guardians`, `student_guardians`, [guardian_service.py](../app/services/guardian_service.py) | Verified active `student_guardians` relationships (`guardians.is_active = TRUE`, `ended_at IS NULL`) define eligible siblings inside the same `school_id`. |
| **`student_advance_credits`** | Migration `019` (`209`–`312`) | One lockable advance sub-account per advance-creating payment (`original_amount`, `utilized_amount`, `refunded_amount`, `reversed_amount`, `status`: `AVAILABLE`, `EXHAUSTED`, `REFUNDED`, `REVERSED`; `academic_year_id` informational only). Enforces `uq_sac_source_payment` and `erp_validate_advance_credit_creation()`. |
| **`advance_credit_applications`** | Migration `019` (`322`–`420+`) | Append-only utilization journal (`advance_credit_id`, `student_id`, `invoice_id`, `applied_amount`, `idempotency_key`). Trigger `erp_validate_advance_application()` locks `student_advance_credits FOR UPDATE`, blocks cross-student application (`ADVANCE_CREDIT_STUDENT_MISMATCH`), and `erp_verify_advance_utilization_sum()` verifies counters at `COMMIT`. |

---

## 2. Required Step 9D Functional & Security Capabilities

### A. Combined Multi-Sibling Family Payments
1. **Verified Guardian & Sibling Validation:** Require verified, currently active shared guardian link in `student_guardians` (`payer_guardian_id`) across all allocated sibling `student_id`s inside `school_id`; reject unlinked or ended guardian relationships (`400`/`403`/`404`).
2. **Single Payment & Single Receipt:** A combined sibling payment creates **one** `payments` header (`is_family_payment = TRUE`, `payer_guardian_id` set, `primary_student_id` optional/null or first student per `9D.1` contract) and **one** consolidated `receipts` row (`1` `receipt_no`) capturing student-wise & invoice-wise breakdowns in `payment_snapshot` and `allocation_snapshot`.
3. **Explicit Student-Wise & Invoice-Wise Allocation:** Every allocation line identifies target `(student_id, invoice_id, amount)`; zero automatic greedy allocation across siblings. Mixed sessions/multiple students continue attributing `payments.academic_year_id` conservatively (`NULL` on mixed sessions).
4. **Cross-Student Locking:** Lock all target `fee_invoices` across all included siblings in deterministic ascending UUID order (`ORDER BY fi.id ASC FOR UPDATE OF fi`) after locking any `payment_preview_batches` and computing state fingerprint across **all** included siblings' invoices.

### B. Student Advance Collection & Explicit Utilization
1. **Advance Collection (`advance_amount > 0`):** Requires explicit `advance_student_id` (validated within `school_id`, and linked to `payer_guardian_id` if combined with sibling family payment). Creates `payments` (`allocated_amount + advance_amount = total_amount`), `payment_allocations` (if `allocated_amount > 0`), `student_advance_credits` (`original_amount = advance_amount`, `status = 'AVAILABLE'`), `student_fee_ledger` entries, and `receipts`.
2. **Explicit Partial & Full Advance Utilization (`payments:advance:utilize`):** Separate explicit action/endpoint(s) (preview/confirm or idempotent execute per `9D.1` audit) using `advance_credit_applications` (`idempotency_key` deduplicated).
   - **Carry-Forward Across Sessions:** Credits created in prior academic years (`student_advance_credits.academic_year_id`) remain eligible for future-session invoices of **the same `student_id` only**.
   - **Concurrent Double-Spend Prevention:** Lock `student_advance_credits` row(s) (`FOR UPDATE` in ascending credit UUID order) + target `fee_invoices` (`FOR UPDATE`), update `student_advance_credits.utilized_amount` (and `status = 'EXHAUSTED'` when remaining balance hits `0.00`), update `fee_invoices` (`adjusted_amount` or `paid_amount` — **verify `006_billing.sql` & `test_04_financial.py` / `test_13_migration_019.py` accounting rules carefully in `9D.1`!**), and insert `advance_credit_applications`.
3. **Strict Accounting Separation (No Double-Counting / No Duplicate Credits):**
   - Collecting an advance records fresh cash/transfer received **once** (on the source `payments` row + ledger).
   - Later **applying** existing advance credit is **not** new money received today: never create a second `payments` cash collection row or duplicate `PAYMENT` money-received ledger credit (`student_fee_ledger` conventions verified in `9D.1`), and preserve original advance creation receipts intact.
4. **Zero Automatic Side Effects:** Never auto-transfer unused advance balances from Sibling A to Sibling B, and never auto-apply stored advances to new invoices without explicit authorized action.

---

## 3. Known Schema / API Considerations for Step 9D.1 Architecture Audit

Inspect these concrete boundaries in **Step 9D.1** before coding (do **not** assume or propose Migration `020` prematurely):
1. **Step 9C Guard Rails in `PaymentService`:** Lines `1177–1178` of [payment_service.py](../app/services/payment_service.py#L1177-L1178) explicitly guard single-student Step 9C mode (`if batch.is_family_payment or batch.advance_amount != ZERO: raise ValidationError(...)`). Step 9D cleanly generalizes preview/confirm & history serialization (`_serialize_payment_record` student array vs `primary_student_id = NULL` on family payments).
2. **`payments.advance_student_id` Singularity:** Migrations `007`/`019` allow `1` `advance_student_id` per `payments` row (`uq_sac_source_payment` enforces at most 1 `student_advance_credits` row per `source_payment_id`). Verify whether Step 9D excess-advance split stays strictly 1 explicit target `advance_student_id` per payment (likely cleanly supported by existing `007`/`019` schema without Migration `020`).
3. **`fee_invoices.adjusted_amount` vs `paid_amount` & Ledger Semantics:** Inspect `erp_database/migrations/006_billing.sql`, `erp_database/tests/test_04_financial.py`, and `erp_database/tests/test_13_migration_019.py` (`B1`–`B9`) during `9D.1` to confirm exact column & `student_fee_ledger` update rules expected by frozen `019` triggers when advance credit is utilized against an invoice.
4. **History Filtering & Pagination on Family / Advance Payments:** Verify `GET /api/erp/payments`, `/students/<id>/history`, and `/allocations` cleanly surface family payments for every allocated sibling AND advance-only payments (`primary_student_id IS NULL, advance_student_id = <id>`) — notice `_build_payment_where_clause` in `payment_repository.py` already checks `p.primary_student_id`, `p.advance_student_id`, and `EXISTS (... payment_allocations ...)`!
5. **Permission Activation:** Activate `payments:advance:utilize` (already reserved in `FUTURE_PERMISSION_NAMESPACES["payments"]` in `permissions.py`) cleanly in `SCHOOL_ACTIVE_PERMISSIONS` and clarify `TEACHER_ADMIN` vs `CASHIER` permissions during `9D.1`.
