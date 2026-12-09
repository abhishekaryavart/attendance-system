# Invoice Document-Data & Client-Side PDF Architecture (Step 8H)

> **Policy:** Authoritative backend records remain on `erp_backend`; invoice PDF formatting and binary generation are offloaded cleanly to the unified Desktop Application (`desktop_app/`, Step 13).

---

## 1. Design Summary

- **No Server-Side PDF Binary Generation:** `erp_backend` does NOT bundle `fpdf2`, `fonttools`, or presentation font TTFs (`DejaVuSans`), creates zero temporary or cached invoice `.pdf` files under `ERP_STORAGE_ROOT`, and leaves `fee_invoices.pdf_file_id = NULL` upon invoice issuance.
- **Authorized Document-Data Endpoint:**
  - **`GET /api/erp/billing/invoices/<invoice_id>/document-data`** (`InvoiceDocumentService.get_invoice_document_data`)
- **Presentation Copy Semantics:** Locally rendered desktop PDFs are **presentation copies** of authoritative backend state (`authoritative_source: "ERP_BACKEND"`) and are **not inherently tamper-proof**. Backend verification always relies on invoice numbers, DB constraints, and append-only `student_fee_ledger` entries.
- **Audit Logging:** Every authorized fetch inserts an `INVOICE_DOCUMENT_DATA_ACCESSED` (`BILLING`) event into `erp_audit_logs`.

---

## 2. Security, RBAC & Entitlement Gates

1. `@require_erp_auth` — Active school-scoped JWT checked against token revocation and `token_version`.
2. `@require_permissions("billing:invoices:pdf", scope="school")` — Permitted strictly for `TEACHER_ADMIN` and `CASHIER` within their own school; `TEACHER`, `QR_STAFF`, `QR_OPERATOR`, and `SUPER_ADMIN` (`403`) are denied.
3. `enforce_tenant_school_scope` + `school_id` query filtering — Cross-school requests receive `404` (or `403 CROSS_TENANT_FORBIDDEN` if `school_id` mismatch supplied).
4. `@require_entitlement("BILLING", feature_key="PDF_INVOICE", domain_scope="ERP")` — Requires active `ERP` subscription (or non-locked grace window), `BILLING` module enabled, and `BILLING.PDF_INVOICE` feature enabled (`403` when disabled).

---

## 3. Privacy & Monetary Precision Contract

- **Exact Fixed-Decimal Formatting:** All amounts (`original_subtotal_amount`, `total_discount_amount`, `fine_amount`, `final_total_amount`, `paid_amount`, `adjusted_amount`, `invoice_balance_due`, `previous_outstanding_snapshot`, item `unit_amount`/`original_amount`/`discount_amount`/`net_amount`, and `current_account_summary.*`) are serialized strictly as 2-decimal fixed strings (`"2625.00"`) derived from PostgreSQL `NUMERIC(12,2)` via `Decimal`.
- **Immutable Snapshot vs Live Account Balance Separation:**
  - `invoice` block contains immutable issuance-time line items (`is_immutable_snapshot: true`), approved concessions, policy snapshot, and `previous_outstanding_snapshot` captured when generated.
  - `current_account_summary` contains live real-time account balances (`is_live_balance: true`, `as_of_utc`, `current_session_demand`, `total_collected`, `current_session_outstanding`, `previous_sessions_outstanding`, `total_account_outstanding`, `advance_credit`, `net_account_balance`).
- **Sensitive Data Exclusion:** Never exposes `student_medical_profiles` (PHI, allergies, conditions, emergency medical contacts), `blood_group`, `pen_number`, `apaar_id`, `aadhaar_last4`, `religion`, or `category`. Includes authorized school branding metadata (`school_name`, `school_code`, city/state address, official email/phone, optional `LOGO` file ID/checksum ref) and student billing identifiers (`student_code`, `admission_no`, `student_name`, `class_name`, `section_name`).
