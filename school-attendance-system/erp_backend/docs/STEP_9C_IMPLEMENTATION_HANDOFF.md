# Step 9C Implementation Handoff — Payment Preview & Manual Payment Collection APIs

> **Prerequisite Baseline:** Migration `019` frozen (`erp_db (001-019)`), `158` backend pytest PASS, `173` DB checks PASS (`0` FAIL), `55/55` Migration `019` financial checks PASS.  
> **Scope Boundary:** Step 9C covers single-student / multi-invoice manual payment preview and atomic collection. Multi-sibling combined family payments and explicit `student_advance_credits` utilization belong to **Step 9D**; receipt `document-data`, reprints, and receipt voiding belong to **Step 9E**.

---

## 1. Mandatory Architecture & Policy Constraints

- **Manual Recording Only:** Accept human-entered confirmation of payments received via `CASH`, `UPI` (external school QR/UTR), `CHEQUE`, `BANK_TRANSFER`, `NEFT`, `RTGS`, `IMPS`, `CARD`, and `OTHER`. Strictly reject `ONLINE_GATEWAY` (`422`/`400`), never implement gateway SDKs, payment links, webhooks, dynamic payment QR generation, bank APIs, or store PINs/CVV/full card numbers.
- **No Server PDF Rendering:** Never generate or auto-store receipt PDFs on `erp_backend/` (`receipts.pdf_file_id` stays `NULL`; zero `fpdf2`/`reportlab`/`fonttools` dependencies). Desktop renders PDFs client-side in Step 13.
- **Server Budget (`1 CPU / 2 GB RAM / 40 GB Disk`):** Use caller-cursor repositories, bounded pagination, and `Decimal` (`NUMERIC(12,2)`) arithmetic only (never `float`).

---

## 2. Step 9C Functional & Security Requirements

### A. Two-Phase Payment Preview & Confirmation
1. **Preview Endpoint (e.g., `POST /api/erp/payments/preview`):**
   - Validates student ownership (`school_id`, `student_id`), active/collectible `fee_invoices` (`ISSUED`/`PARTIAL`/`OVERDUE`; reject `DRAFT`/`VOID`/`PAID`), and requested allocation lines (`Decimal > 0`, `<= remaining_due`).
   - Computes authoritative totals (`allocated_amount`, `total_amount`; full & partial payments, multiple invoices for the student), `preview_hash`, `state_fingerprint` (capturing current invoice `paid_amount`/`adjusted_amount`/`status`/`updated_at`), and `preview_expires_at`.
   - Persists `payment_preview_batches` (`status = 'PREVIEWED'`, `created_by`, `created_by_role`, bounded `LIMIT 200` opportunistic expiry cleanup without background workers).
2. **Confirm / Execute Endpoint (e.g., `POST /api/erp/payments` or `/confirm`):**
   - Requires matching authenticated `created_by` actor (same-actor preview execution), unexpired batch (`PREVIEWED` and not expired), and re-verifies live invoice `state_fingerprint` under `SELECT ... FOR UPDATE` on target `fee_invoices` rows inside `db.transaction()`.
   - Rejects stale state (`409 Conflict`) if invoices changed after preview, without mutating financial balances.

### B. Atomic Database Execution (Inside Single Transaction)
1. **Locking & Concurrency Guard:** Lock target `fee_invoices` rows `FOR UPDATE` in consistent UUID order before checking remaining balance (`total_amount - paid_amount - adjusted_amount`) to prevent concurrent double-payment (`chk_invoice_paid_cap`).
2. **Idempotency Protection:** Support `Idempotency-Key` / `idempotency_key` in both `payment_idempotency_keys` (`request_hash`, replay response for identical payload, `409` on payload conflict) and `payments.idempotency_key` (`uq_payments_school_idemp`).
3. **Transactional Business IDs:** Call `IDGenerator.next_id(cur, school_id, "PAYMENT")` (`{SCHOOL_CODE}-PAY-000001`) and `IDGenerator.next_id(cur, school_id, "RECEIPT")` (`{SCHOOL_CODE}-RCP-000001`) on the caller's cursor — never consume IDs before transaction validation or reset failed counters.
4. **Confirmed Non-Cheque Collection vs Pending Cheque Split:**
   - For confirmed manual modes (`CASH`, `UPI`, `BANK_TRANSFER`, `NEFT`, `RTGS`, `IMPS`, `CARD`, `OTHER`): insert `payments` (`status = 'COMPLETED'`), insert `payment_allocations`, update `fee_invoices.paid_amount` & `status` (`PARTIAL`/`PAID`), insert `student_fee_ledger` `PAYMENT` (`CREDIT`) entries with exact running `balance_after`, insert `receipts` with populated immutable `payment_snapshot` and non-signatory `branding_snapshot` (`SchoolBrandingService` + `school_registry`), mark `payment_preview_batches` `EXECUTED` (`executed_payment_id`, `executed_at`).
   - *Note:* Do not include `PRINCIPAL_SIGNATURE`, `AUTHORIZED_SIGNATURE`, or `SCHOOL_STAMP` in `branding_snapshot` or payment API responses.
5. **Audit Trail:** Write immutable `erp_audit_logs` records (`actor_user_id`, `actor_role`, `action`, `school_id`, `entity_id`, `request_id`).

### C. Authorization, Tenant Isolation & Read APIs
- Decorators: `@require_erp_auth`, `enforce_tenant_school_scope`, `@require_permissions(...)`, `@require_entitlement(module_key="PAYMENTS", domain_scope="ERP")` (**never** `domain_scope="ANY"`).
- Authorized Roles: `TEACHER_ADMIN` and `CASHIER` (`403` for `TEACHER`, `QR_STAFF`, `QR_OPERATOR`, and `SUPER_ADMIN` on school financial data).
- Cross-school `student_id` or `invoice_id` returns `404`/`403` via strict `school_id` scoping.
- Read/List APIs (`GET /api/erp/payments`, `GET /api/erp/payments/<payment_id>`) use bounded pagination and tenant isolation.

---

## 3. Required Step 9C Verification Coverage

1. Preview happy path (full, partial, multi-invoice), non-mutation guarantee, expired preview rejection, cross-actor rejection, and stale `state_fingerprint` rejection.
2. Atomic confirmation: exact `NUMERIC(12,2)` math, `IDGenerator` serial allocation (`PAY` & `RCP`), `payment_allocations`, `fee_invoices.paid_amount`/`status`, `student_fee_ledger`, `receipts` snapshots (`payment_snapshot` + `branding_snapshot`), and `erp_audit_logs`.
3. Replay & conflict idempotency (`idempotency_key` same payload -> idempotent replay; different payload -> `409`).
4. Concurrency test (`ThreadPoolExecutor` + `Barrier`): two simultaneous full-payment requests against the same invoice commit exactly once and reject the second without `paid_amount > total_amount`.
5. Negative checks: `ONLINE_GATEWAY` rejection, overpayment rejection, `DRAFT`/`VOID`/`PAID` invoice rejection, RBAC (`TEACHER`/`SUPER_ADMIN` `403`), cross-school `403`/`404`, and `GRACE_READ_ONLY` / expired `ERP` subscription blocking writes.
