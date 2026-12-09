# IndicPro ERP Payment History & Visibility Management (Step 9C)

> **Scope:** Read-only school-scoped and cashier-isolated payment history endpoints implemented in [payments.py](../app/api/payments.py), [payment_service.py](../app/services/payment_service.py), and [payment_repository.py](../app/repositories/payment_repository.py).

---

## 1. Security & Actor Isolation Model

- **Authentication & Entitlements:** All 4 history endpoints require `@require_erp_auth`, `enforce_tenant_school_scope`, `@require_permissions("payments:read", scope="school")`, and `@require_entitlement("PAYMENTS", domain_scope="ERP")`.
- **Grace Mode Availability:** Read endpoints remain accessible during `SUBSCRIPTION_GRACE_READ_ONLY` and `SUBSCRIPTION_GRACE_BILLING_BLOCKED`, while remaining blocked (`403`) on disabled `PAYMENTS` module or `EXPIRED`/`LOCKED` subscriptions.
- **Cashier Row Isolation (Enforced in SQL):**
  - `CASHIER` list/detail/allocation/student-history queries append `p.collected_by = %s AND p.collected_by_role = 'CASHIER'`.
  - Filtering explicitly with `?cashier_id=...` as a `CASHIER` is denied (`403 INSUFFICIENT_PERMISSION`).
  - Accessing another cashier's or another school's `payment_id` returns `404 PAYMENT_NOT_FOUND` (no existence leakage).
  - In `GET /api/erp/payments/students/<student_id>/history`, `outstanding_summary` shows authoritative full student dues across all prior collections, while `payments[]` (`history_scope: "OWN_COLLECTIONS_ONLY"`) lists only that cashier's own collections.
- **Unauthorized Roles:** `TEACHER`, `QR_STAFF`, `QR_OPERATOR`, and `SUPER_ADMIN` receive `403`.
- **No Sensitive Leakage:** History payloads return `payment_id`, `payment_no`, collector summary, non-PHI student identifiers, safe references, and receipt summary—never PIN/PAN/CVV/OTP, medical PHI, or PEN/APAAR.

---

## 2. Query Filters & Pagination

Supported on `GET /api/erp/payments` and `GET /api/erp/payments/students/<student_id>/history`:
- **Pagination:** `limit` (`1..100`, default `50`), `offset` (`0..100000`, default `0`), deterministic ordering `p.paid_at DESC, p.id DESC`. Allocation metadata across page rows is fetched in one batched query (zero N+1 queries).
- **Exact/Range Filters:** `student_id` (UUID; matches `primary_student_id`, `advance_student_id`, or `payment_allocations.student_id`), `cashier_id` (`TEACHER_ADMIN` only), `payment_mode` (any historical/current mode), `status` or `payment_status` (`COMPLETED`, `PENDING`, `FAILED`, `REVERSED`, `REFUNDED`, `PARTIALLY_REFUNDED`, `BOUNCED`), `academic_year_id` (UUID; matches allocation-invoice session OR header `payments.academic_year_id` without duplicate rows), `from_date` & `to_date` (`YYYY-MM-DD`, validated `from_date <= to_date`).
- **Search Filters (Escaped Case-Insensitive Substring `LIKE '%...%' ESCAPE '!'`):** `payment_no`, `receipt_no`, `student_code`, `admission_no`.
  - *Scale Note:* Standard B-tree indexes cover `school_id + paid_at DESC` (`0.083 ms` observed locally); substring `LIKE '%...%'` queries should be paired with date/session filters above ~50k rows/school.

---

## 3. Original Amounts vs Current Financial State

Each serialized payment record preserves immutable original figures alongside live post-refund/reversal status:
- `original_amounts`: `{ total_received_amount, allocated_amount, advance_amount }`
- `current_financial_state`: `{ payment_status, refunded_amount, net_settled_amount, reversed_at, reversal_reason }`
  - `net_settled_amount = "0.00"` when `status` is `REVERSED`, `FAILED`, `PENDING`, or `BOUNCED`; otherwise `max(0.00, total_amount - refunded_amount)`.

---

## 4. History Endpoints & Examples

1. `GET /api/erp/payments` — Returns `{ scope: "SCHOOL_WIDE" | "OWN_COLLECTIONS_ONLY", payments[], pagination }`.
2. `GET /api/erp/payments/<payment_id>` — Returns single serialized payment record plus full `allocations[]` breakdown.
3. `GET /api/erp/payments/<payment_id>/allocations` — Returns paginated allocation breakdown (`limit` `1..100`).
4. `GET /api/erp/payments/students/<student_id>/history` — Returns `student`, `outstanding_summary` (`outstanding_invoice_count`, `total_outstanding`, `current_session_outstanding`, `previous_session_outstanding`), `history_scope`, filtered `payments[]`, and `pagination` (`404 STUDENT_NOT_FOUND` on cross-school student; conflicts between URL and query `student_id` raise `400`).

### Example (`GET /api/erp/payments/<payment_id>`)
```json
{
  "success": true,
  "message": "Payment detail retrieved",
  "data": {
    "payment_id": "...",
    "payment_no": "SCH-PAY-000001",
    "status": "COMPLETED",
    "payment_mode": "UPI",
    "total_received_amount": "800.00",
    "allocated_amount": "800.00",
    "advance_amount": "0.00",
    "refunded_amount": "0.00",
    "net_settled_amount": "800.00",
    "original_amounts": {"total_received_amount": "800.00", "allocated_amount": "800.00", "advance_amount": "0.00"},
    "current_financial_state": {"payment_status": "COMPLETED", "refunded_amount": "0.00", "net_settled_amount": "800.00", "reversed_at": null, "reversal_reason": null},
    "paid_at": "2026-12-06T00:00:00+00:00",
    "confirmed_at": "2026-12-06T00:00:00+00:00",
    "is_family_payment": false,
    "student": {"student_id": "...", "student_code": "STU-0001", "admission_no": "ADM-101", "student_name": "Aarav Sharma"},
    "admission_no": "ADM-101",
    "payer_name": "Ramesh Sharma",
    "reference_summary": {"instrument_ref": "UTR424242999", "instrument_date": null, "bank_name": null, "remarks": null},
    "collected_by": {"actor_id": "...", "actor_code": "CSH-01", "actor_name": "Counter Cashier", "actor_role": "CASHIER"},
    "academic_session_attribution": {"academic_year_id": null, "is_mixed_session": true, "distinct_sessions": [{"id": "...", "year_code": "2025-26", "name": "2025-2026"}, {"id": "...", "year_code": "2026-27", "name": "2026-2027"}]},
    "receipt": {"receipt_id": "...", "receipt_no": "SCH-RCP-000001", "status": "ACTIVE", "issued_at": "2026-12-06T00:00:00+00:00"},
    "allocation_summary": {"allocation_count": 2, "total_allocated_amount": "800.00", "distinct_student_count": 1, "distinct_session_count": 2},
    "allocations": ["..."]
  }
}
```
