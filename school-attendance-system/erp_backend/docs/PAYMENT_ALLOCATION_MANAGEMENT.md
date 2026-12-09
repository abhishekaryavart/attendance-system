# IndicPro ERP Payment Allocation & Session Attribution Management (Step 9C)

> **Scope:** Explicit single-student invoice allocations (`payment_allocations`), staleness detection, locking guarantees, and cross-session attribution rules implemented in [payment_service.py](../app/services/payment_service.py) and [payment_repository.py](../app/repositories/payment_repository.py).

---

## 1. Core Allocation Policies

1. **Explicit Invoice Allocation Only:** Every preview/collection requires explicit `{ "invoice_id": "<uuid>", "amount": "<decimal>" }` lines (`1..100` unique invoices). The backend never silently auto-allocates funds across unpaid invoices or siblings.
2. **Exact Monetary Equality:** `SUM(allocations[].amount)` must equal `total_amount` with exact `Decimal` (`NUMERIC(12,2)`) arithmetic (`ALLOCATION_TOTAL_MISMATCH` otherwise). Amounts with `> 2` decimal places, floats, `<= 0`, or overflow are rejected (`INVALID_MONETARY_PRECISION`).
3. **Collectible Invoice Rules:** Target invoices must exist inside the caller's `school_id`, belong to `student_id`, have collectible status (`ISSUED`, `PARTIAL`, `OVERDUE`; rejects `DRAFT`, `VOID`, `PAID`), and have `amount <= (total_amount - paid_amount - adjusted_amount)`.
4. **Database Enforcement (`Migration 007` + `Migration 019`):**
   - `payment_allocations` is append-only (`trg_payment_allocations_immutable`) and unique per `(school_id, payment_id, invoice_id)`.
   - `erp_validate_payment_allocation()` blocks cross-student or `DRAFT`/`VOID` invoice allocations at `INSERT`.
   - Deferred `COMMIT` trigger `erp_verify_payment_allocation_sum()` enforces `SUM(payment_allocations.allocated_amount) = payments.allocated_amount` and `allocated_amount + advance_amount = total_amount`.

---

## 2. Deterministic Locking & Anti-Stale Fingerprint

- Preview captures a `REPEATABLE READ` snapshot hash across the student's live outstanding count, `total_outstanding_before`, and sorted target invoices (`id`, `academic_year_id`, `status`, `total_amount`, `paid_amount`, `adjusted_amount`, `remaining_amount`, `updated_at`) into `state_fingerprint`, plus request parameters into `preview_hash`.
- On `POST /api/erp/payments`, `confirm_payment` locks target `fee_invoices` rows in ascending UUID order (`ORDER BY fi.id ASC FOR UPDATE OF fi`), preventing deadlocks and concurrent overpayment (`fee_invoices.paid_amount` cap) while rejecting modified invoice state with `409 STALE_PAYMENT_PREVIEW`.

---

## 3. Mixed-Session Payment Attribution & Ledger Posting

- **Single-Session Allocations:** If all allocated invoices share one `academic_year_id`, `payments.academic_year_id` stores that session (even when it is a prior closed/previous session).
- **Mixed-Session Allocations:** If allocations span two or more academic sessions, `payments.academic_year_id` is stored as **`NULL`** so mixed-session receipts never falsely attribute prior-year arrears to the current active session.
- **Ledger & Allocation Granularity:** `payment_allocations` links each line to its invoice, and `student_fee_ledger` writes one `PAYMENT` (`CREDIT`) entry **per allocated invoice** using `inv.academic_year_id`, preserving session-accurate balances and chronological order (`posted_at + timedelta(microseconds=idx)`).

---

## 4. `GET /api/erp/payments/<payment_id>/allocations`

- **Auth & Gates:** `@require_erp_auth`, `enforce_tenant_school_scope`, `payments:read`, `PAYMENTS` (`ERP`).
- **Actor Scoping:** `TEACHER_ADMIN` sees any school payment's allocations; `CASHIER` only sees allocations for payments where `collected_by = actor_id AND collected_by_role = 'CASHIER'` (`404 PAYMENT_NOT_FOUND` otherwise).
- **Pagination:** `limit` (`1..100`, default `50`), `offset` (`0..100000`, default `0`).
- **Original vs Live Distinction:** Each item returns `original_allocated_amount` + `is_immutable_allocation: true` separately from `invoice_current_state` (`total_amount`, `paid_amount`, `adjusted_amount`, `remaining_amount`, `status`).

### Example Response (`200 OK`)
```json
{
  "success": true,
  "message": "Payment allocations retrieved",
  "data": {
    "payment": {
      "payment_id": "...",
      "payment_no": "SCH-PAY-000001",
      "status": "COMPLETED",
      "payment_mode": "UPI",
      "total_received_amount": "800.00",
      "allocated_amount": "800.00",
      "paid_at": "2026-12-06T00:00:00+00:00",
      "receipt_id": "...",
      "receipt_no": "SCH-RCP-000001",
      "receipt_status": "ACTIVE"
    },
    "allocations": [
      {
        "allocation_id": "...",
        "payment_id": "...",
        "invoice_id": "...",
        "invoice_no": "SCH-INV-000001",
        "student": {"student_id": "...", "student_code": "STU-0001", "admission_no": "ADM-101", "student_name": "Aarav Sharma"},
        "academic_year": {"id": "...", "year_code": "2025-26", "name": "2025-2026"},
        "billing_period": "2026-03",
        "issue_date": "2026-03-01",
        "due_date": "2026-03-10",
        "original_allocated_amount": "600.00",
        "is_immutable_allocation": true,
        "invoice_current_state": {
          "total_amount": "600.00",
          "paid_amount": "600.00",
          "adjusted_amount": "0.00",
          "remaining_amount": "0.00",
          "status": "PAID"
        }
      }
    ],
    "pagination": {"limit": 50, "offset": 0, "total_count": 2, "returned_count": 2, "has_more": false}
  }
}
```
