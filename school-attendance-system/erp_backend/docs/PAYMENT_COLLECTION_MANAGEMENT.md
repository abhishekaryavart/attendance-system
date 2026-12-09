# IndicPro ERP Manual Payment Collection Management (Step 9C)

> **Status:** Accepted at Local Development Level (Step 9C) — Production deployment pending remaining financial lifecycle & production verification.  
> **Scope:** Single-student, multi-invoice manual fee collection (`CASH`, `UPI`, `BANK_TRANSFER`, `NEFT`, `RTGS`, `IMPS`, `CARD`, `OTHER`).  
> **Permanent Rule:** Manual payment recording only. Zero payment gateways, bank APIs, payment links, dynamic payment QR generation, or server-side PDF rendering.

---

## 1. Architecture & Components

- **Blueprint:** [payments.py](../app/api/payments.py) (`erp_payments`, prefix `/api/erp/payments`, JSON body limit `64 KB`)
- **Service:** [payment_service.py](../app/services/payment_service.py) (`PaymentService`)
- **Repository:** [payment_repository.py](../app/repositories/payment_repository.py) (`PaymentRepository`, parameterized caller-cursor SQL)
- **RBAC Permissions:** `payments:read`, `payments:preview`, `payments:collect` granted to `TEACHER_ADMIN` and `CASHIER` in [permissions.py](../app/auth/permissions.py)
- **Entitlements:** Every route enforces `@require_entitlement("PAYMENTS", domain_scope="ERP")` (strictly `ERP` subscription scope; never `domain_scope="ANY"`).

---

## 2. Two-Phase Collection Workflow

1. **Inspect Student Outstanding Dues:** `GET /api/erp/payments/students/<student_id>/outstanding`
   - Fetches school-scoped student identity, current active session/enrollment, pagination-independent outstanding totals (`total_outstanding`, `current_session_outstanding`, `previous_session_outstanding`), and paginated collectible invoices (`ISSUED`, `PARTIAL`, `OVERDUE`; excluding `DRAFT`, `VOID`, `PAID`).
   - Orders deterministically by `academic_years.start_date ASC, fee_invoices.due_date ASC, issue_date ASC, invoice_no ASC, id ASC`.
2. **Create Expiring Actor-Bound Preview:** `POST /api/erp/payments/preview`
   - Validates manual mode, safe reference fields, strictly positive `Decimal` (`NUMERIC(12,2)`, <=2 decimal places) totals, and explicit invoice allocation lines (`1..100` unique `invoice_id`s whose sum equals `total_amount`).
   - Runs under `SET TRANSACTION ISOLATION LEVEL REPEATABLE READ;` to compute `state_fingerprint` and `preview_hash` without mutating any invoice or ledger balances.
   - Runs opportunistic cleanup (`expire_stale_previews(..., limit=200)` without touching `EXECUTED` rows), persists `payment_preview_batches` (`status='PREVIEWED'`, default `preview_ttl_seconds=900`), and records `PAYMENT_PREVIEW_CREATED` audit log.
3. **Atomic Confirmation & Receipt Issuance:** `POST /api/erp/payments`
   - Accepts `{ preview_id, preview_hash, idempotency_key, confirmed_received: true }` (also honors matching `Idempotency-Key` header; mismatch raises `400 IDEMPOTENCY_KEY_MISMATCH`).
   - Executes inside a single `db.transaction()`:
     1. Re-verifies active actor inside the caller's school (`ACTOR_INACTIVE` if deactivated).
     2. Atomically reserves `(school_id, idempotency_key)` in `payment_idempotency_keys` (`ON CONFLICT DO NOTHING` + `FOR UPDATE` on conflict; returns cached `200` with `idempotent_replay=True` and `replay_note` for the same collector/request, `403 IDEMPOTENCY_ACTOR_MISMATCH` for another actor, or `409 IDEMPOTENCY_CONFLICT` on hash mismatch).
     3. Locks `payment_preview_batches` (`FOR UPDATE`), verifies creator match (`PREVIEW_ACTOR_MISMATCH`), status `PREVIEWED`, expiry against DB `CURRENT_TIMESTAMP`, and `preview_hash`.
     4. Locks target `fee_invoices` rows `FOR UPDATE` in ascending UUID order, recalculates live balances and `state_fingerprint` (`409 STALE_PAYMENT_PREVIEW` if changed).
     5. Allocates `{SCHOOL_CODE}-PAY-000001` (`PAYMENT`) and `{SCHOOL_CODE}-RCP-000001` (`RECEIPT`) via `IDGenerator` on the transaction cursor.
     6. Inserts `payments` (`status='COMPLETED'`, `academic_year_id=NULL` if allocations span multiple sessions), `payment_allocations`, `student_fee_ledger` (`entry_type='PAYMENT'`, `direction='CREDIT'`), updates `fee_invoices` (`paid_amount`, `status='PARTIAL'|'PAID'`), and inserts immutable `receipts` (`payment_snapshot`, `allocation_snapshot`, `branding_snapshot`, `pdf_file_id=NULL`).
     7. Records `PAYMENT_COLLECTED` and `RECEIPT_ISSUED` in `erp_audit_logs`, marks `payment_preview_batches` `EXECUTED`, recomputes live post-payment outstanding balances, and saves `201` payload in `payment_idempotency_keys`.
   - Any exception or PostgreSQL `COMMIT`-time deferred constraint violation (`409 DB_RULE_VIOLATION`) rolls back all rows cleanly.

---

## 3. Endpoint Contracts

### A. `GET /api/erp/payments/students/<student_id>/outstanding`
- **Auth & Gates:** `@require_erp_auth`, `enforce_tenant_school_scope`, `payments:read`, `PAYMENTS` (`ERP`).
- **Query Params:** `limit` (`1..100`, default `50`), `offset` (`0..100000`, default `0`).
- **Response (`200 OK`):**
```json
{
  "success": true,
  "message": "Student outstanding invoices retrieved",
  "data": {
    "student": {
      "student_id": "...",
      "student_code": "STU-0001",
      "admission_no": "ADM-101",
      "student_name": "Aarav Sharma",
      "current_class": {"id": "...", "class_code": "CLS5", "name": "Class 5"},
      "current_section": {"id": "...", "name": "A"},
      "current_academic_session": {"id": "...", "year_code": "2026-27", "name": "2026-2027"}
    },
    "total_outstanding": "1600.00",
    "summary": {
      "total_outstanding": "1600.00",
      "current_session_outstanding": "1000.00",
      "previous_session_outstanding": "600.00"
    },
    "invoices": [
      {
        "invoice_id": "...",
        "invoice_no": "SCH-INV-000001",
        "academic_year_id": "...",
        "academic_year_code": "2025-26",
        "academic_year_name": "2025-2026",
        "is_previous_session": true,
        "billing_period": "2026-03",
        "issue_date": "2026-03-01",
        "due_date": "2026-03-10",
        "total_amount": "600.00",
        "paid_amount": "0.00",
        "adjusted_amount": "0.00",
        "remaining_amount": "600.00",
        "status": "OVERDUE",
        "is_overdue": true
      }
    ],
    "pagination": {"limit": 50, "offset": 0, "total_count": 2, "returned_count": 2, "has_more": false}
  }
}
```
- **Errors:** `400 VALIDATION_ERROR`, `401 AUTHENTICATION_REQUIRED`, `403 INSUFFICIENT_PERMISSION` / `MODULE_DISABLED` / `SUBSCRIPTION_INACTIVE`, `404 STUDENT_NOT_FOUND`.

### B. `POST /api/erp/payments/preview`
- **Auth & Gates:** `@require_erp_auth`, `enforce_tenant_school_scope`, `payments:preview`, `PAYMENTS` (`ERP`); blocked during `GRACE_READ_ONLY` and `BLOCK_BILLING`.
- **Request Fields:** `student_id` (UUID, required), `payment_mode` (required), `total_amount` (positive Decimal string/int <=2dp, required), `allocations` (`1..100` objects of `{invoice_id, amount}`, required), optional `payer_name` (`<=120`), `instrument_ref` (`<=100`), `instrument_date` (`YYYY-MM-DD`), `bank_name` (`<=100`), `other_mode_description` (`<=120`, required iff `OTHER`), `remarks` (`<=500`).
- **Example Request:**
```json
{
  "student_id": "11111111-1111-4111-8111-111111111111",
  "payment_mode": "UPI",
  "total_amount": "800.00",
  "instrument_ref": "UTR424242999",
  "payer_name": "Ramesh Sharma",
  "allocations": [
    {"invoice_id": "22222222-2222-4222-8222-222222222222", "amount": "600.00"},
    {"invoice_id": "33333333-3333-4333-8333-333333333333", "amount": "200.00"}
  ]
}
```
- **Response (`200 OK`):** Returns `preview_id`, `preview_hash`, `state_fingerprint`, `expires_at`, `preview_ttl_seconds`, `status: "PREVIEWED"`, `created_by`, `created_by_role`, `student`, `payment_mode`, `reference_summary`, `is_estimate: true`, `balances_are_estimates: true`, `projection_notice`, `manual_confirmation`, `total_payment_amount`, `total_allocated_amount`, `advance_amount: "0.00"`, `total_outstanding_before`, `projected_outstanding_after`, `summary`, `academic_session_attribution`, and `allocations[]`.
- **Errors:** `400` (`PAYLOAD_TOO_LARGE`, `SENSITIVE_PAYMENT_DATA_REJECTED`, `DISALLOWED_FIELD`, `INVALID_MONETARY_AMOUNT`, `INVALID_MONETARY_PRECISION`, `NON_POSITIVE_AMOUNT`, `MONETARY_OVERFLOW`, `ONLINE_GATEWAY_PROHIBITED`, `PAYMENT_MODE_UNAVAILABLE`, `INVALID_PAYMENT_MODE`, `MISSING_PAYMENT_REFERENCE`, `INVALID_PAYMENT_REFERENCE`, `MISSING_OTHER_MODE_DESCRIPTION`, `EMPTY_ALLOCATIONS`, `TOO_MANY_ALLOCATIONS`, `DUPLICATE_INVOICE_ID`, `ALLOCATION_TOTAL_MISMATCH`, `INVOICE_STUDENT_MISMATCH`, `INVOICE_NOT_COLLECTIBLE`, `INVOICE_ALREADY_SETTLED`, `ALLOCATION_EXCEEDS_BALANCE`), `404` (`STUDENT_NOT_FOUND`, `INVOICE_NOT_FOUND`).

### C. `POST /api/erp/payments`
- **Auth & Gates:** `@require_erp_auth`, `enforce_tenant_school_scope`, `payments:collect`, `PAYMENTS` (`ERP`); blocked during `GRACE_READ_ONLY` and `BLOCK_BILLING`.
- **Request Fields:** `preview_id` (UUID), `preview_hash` (64-char SHA-256 hex), `idempotency_key` (`1..120`, may also come from `Idempotency-Key` header), `confirmed_received` (`true` literal boolean required).
- **Response (`201 Created` on commit, `200 OK` on authorized idempotent replay):** Includes `payment_id`, `payment_no`, `receipt_id`, `receipt_no`, `status: "COMPLETED"`, `payment_mode`, `total_received_amount`, `allocated_amount`, `advance_amount`, `student`, `payer_name`, `reference_summary`, `allocations[]`, `updated_invoices[]`, `updated_student_outstanding`, `academic_session_attribution`, `confirmed_at`, `confirmed_by`, `manual_verification_notice`, `preview_id`, `idempotency_key`, `idempotent_replay` (`false` or `true` + `replay_note`).
- **Errors:** `400 CONFIRMATION_REQUIRED` / `IDEMPOTENCY_KEY_MISMATCH`, `403 ACTOR_INACTIVE` / `PREVIEW_ACTOR_MISMATCH` / `IDEMPOTENCY_ACTOR_MISMATCH`, `404 PREVIEW_NOT_FOUND` / `INVOICE_NOT_FOUND` / `STUDENT_NOT_FOUND`, `409 IDEMPOTENCY_CONFLICT` / `PREVIEW_ALREADY_EXECUTED` / `PREVIEW_EXPIRED` / `PREVIEW_HASH_MISMATCH` / `STALE_PAYMENT_PREVIEW` / `DB_RULE_VIOLATION`.

---

## 4. Known Deferred Scope & Production Blocker

- Sibling combined payments & advance utilization are deferred to **Step 9D**.
- Receipt `document-data` retrieval & reprints are deferred to **Step 9E**.
- Pending cheques, bounce/clearance, refunds, and reversals are deferred to **Step 9F**.
- **Mandatory Step 9E Production Blocker:** `SchoolSettingsService._is_branding_asset_referenced_in_history` checks `fee_invoices.branding_snapshot` only; Step 9E must extend retention to `receipts.branding_snapshot` before production deployment.
