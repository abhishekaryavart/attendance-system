# Step 9E.1 — Receipt Architecture, Branding Retention, Website Integration & API Audit

> **Status:** **AUDIT COMPLETE — AWAITING APPROVAL FOR STEP 9E.2+ (NO CODE OR SCHEMA CHANGES MADE)**  
> **Scope:** Source-code and schema audit for Step 9E (Receipt Document Data, Receipt History, Reprint Integrity, Historical Branding Retention, and School Website Branding Integration)  
> **Schema Baseline:** `erp_db (001-019)` — Migrations & rollbacks `001`–`019` remain frozen  
> **Pre-Requisite Context:** [STEP_9_PROGRESS.md](STEP_9_PROGRESS.md), [STEP_9D_DEFERRED_VALIDATION_REPORT.md](STEP_9D_DEFERRED_VALIDATION_REPORT.md)

---

## 1. Existing Implementation Inventory

| Area | Implemented Component & Location | Current Capability |
| :--- | :--- | :--- |
| **Receipt Table & Triggers** | `erp_database/migrations/007_payments.sql` (`L187-222`), `019_payment_and_financial_extensions.sql` (`L514-601`, `L1181`) | `receipts` table with `receipt_no` (`{SCHOOL_CODE}-RCP-000001`), `uq_receipts_school_id`, `uq_receipts_school_no`, `uq_receipts_one_per_payment`, `idx_receipts_school_issued (school_id, issued_at DESC)`, `status IN ('ACTIVE','VOID')`, `allocation_snapshot JSONB`, `branding_snapshot JSONB`, `payment_snapshot JSONB`, `trg_protect_receipt_immutability` (blocks `DELETE`, blocks mutation of identity/financial/`branding_snapshot`/`payment_snapshot`, allows only `ACTIVE -> VOID` with reason/actor), and pre-clearance cheque `PENDING` guard. |
| **Payment & Allocation Tables** | `007_payments.sql` (`L38-181`), `019` (`L648-670`, `L947-1278`) | `payments` (`academic_year_id`, `is_family_payment`, `payer_guardian_id`, `primary_student_id`, `advance_student_id`, `total_amount`, `allocated_amount`, `advance_amount`, `refunded_amount`, manual modes + `NEFT`/`RTGS`/`IMPS`/`OTHER`, `ONLINE_GATEWAY` trigger block), `payment_allocations` (append-only, `trg_validate_payment_allocation` excludes `DRAFT`/`VOID`). |
| **Advance Tables & Reclassification** | `019` (`L209-506`), `payment_service.py` (`L5085-5270`) | `student_advance_credits` (`original/utilized/refunded/reversed_amount`, `AVAILABLE`/`EXHAUSTED`/`REFUNDED`/`REVERSED`) & append-only `advance_credit_applications`. Advance utilization issues an immutable `{SCHOOL_CODE}-ADVSTL-...` settlement acknowledgment (`fresh_collection_amount = "0.00"`) and records **zero** `PAYMENT` or `RECEIPT` ID. |
| **Receipt Snapshot Capture** | `payment_service.py` (`L2057-2117`, `L3945-4007`), `payment_repository.py` (`L940-983`) | Individual payments (invoice + optional advance or advance-only) and multi-sibling family payments (`is_family_payment = True`) already persist full `branding_snapshot`, `allocation_snapshot`, and `payment_snapshot` atomically via `SchoolBrandingService.build_invoice_snapshot_in_cursor` (`include_signatory_assets=False`). |
| **Payment History Receipt Exposure** | `api/payments.py` (`L139-205`), `payment_service.py` (`L957-968`, `L2336-2481`), `payment_repository.py` (`L1007-1288`) | Existing `/api/erp/payments` and `/api/erp/payments/<payment_id>` join `receipts` and return `receipt: {receipt_id, receipt_no, status, issued_at}` plus `receipt_no` substring filter, SQL cashier isolation, and batched allocation metadata (`no N+1`). |
| **Invoice Document-Data Pattern** | `api/billing.py` (`L488-502`), `invoice_document_service.py` (`L129-287`) | Established Desktop-EXE JSON contract: `@require_entitlement("BILLING", feature_key="PDF_INVOICE", domain_scope="ERP")`, separates immutable snapshot from `current_account_summary`, handles missing historical branding without fabrication (`MISSING_HISTORICAL_SNAPSHOT`), logs audit access, excludes PHI & sensitive gov IDs. |
| **Centralized Branding & Website** | `018_school_settings_and_branding.sql` (`L35-56`, `L133-175`), `school_branding_service.py` (`L56-156`), `school_settings_service.py` (`L80`, `L262-266`, `L474-510`) | `school_registry.website VARCHAR(255)` with `chk_sr_website` (`^https?://[^\s/$.?#].[^\s]*$`) already exists; `PATCH /api/erp/school/settings` validates `INVALID_WEBSITE_URL` and allows add/update/clear (`null`/empty). `SchoolBrandingService` already embeds `"website": school.website` in live branding payloads and `branding_snapshot` captured on receipts/invoices. |
| **Asset Retention & File Auth** | `school_settings_service.py` (`L554-750`), `api/students.py` (`L293-422`) | Private storage under `ERP_STORAGE_ROOT` with MIME/image verification and checksums. `signatory` assets (`PRINCIPAL_SIGNATURE`, `AUTHORIZED_SIGNATURE`, `SCHOOL_STAMP`) require `files:read` + `school:signatories:manage` (`TEACHER_ADMIN` only). |
| **Permissions & Entitlements** | `permissions.py` (`L111-149`, `L208-238`), `seed.sql` (`L74`), `entitlement_service.py` (`L356-367`) | Entitlement module `PAYMENTS` and feature `PDF_RECEIPT` exist in `seed.sql`. `"payments:receipts:read"` is currently staged in `FUTURE_PERMISSION_NAMESPACES["payments"]`. `READ_ONLY` and `BLOCK_BILLING` grace modes permit `GET` while blocking writes; `LOCKED`/`EXPIRED` blocks all. |

---

## 2. Gap Analysis

1. **No Dedicated Receipt Endpoints:** There are no `/api/erp/payments/receipts`, `/api/erp/payments/receipts/<receipt_id>`, or `/api/erp/payments/receipts/<receipt_id>/document-data` routes. Cashiers/Admins cannot query receipt-centric history or retrieve printable receipt payloads cleanly.
2. **Missing Batched Fee Particulars in Receipt Output:** `receipts.allocation_snapshot` captures invoice-level allocations (`invoice_id`, `invoice_no`, `billing_period`, `due_date`, `invoice_total_amount`, `paid_before/after`, `allocated_amount`, `remaining_before/after`) but omits line-level fee head breakdowns (`fee_invoice_items`). `ReceiptDocumentService` must enrich allocated invoices via a single batched query (`WHERE invoice_id = ANY(%s)`) on immutable issued `fee_invoice_items` without mutating stored receipt snapshots or introducing N+1 queries.
3. **Mandatory Historical Logo Retention Gap:** `SchoolSettingsService._is_branding_asset_referenced_in_history` (`school_settings_service.py:L554-571`) inspects **only** `fee_invoices.branding_snapshot`. When an admin replaces or deletes a logo referenced only by `receipts.branding_snapshot` (e.g., advance-only or post-invoice payment receipt), the file is soft-deleted and physically unlinked from `ERP_STORAGE_ROOT`.
4. **Cashier Receipt Logo Download Authorization Gap:** In `/api/erp/files/<file_id>/download` (`students.py:L304-353`), non-admin logo access checks only `"billing:invoices:pdf"` (`BILLING` + `PDF_INVOICE`) against `school_branding_settings` and `fee_invoices.branding_snapshot`. A cashier (or a school with `PAYMENTS` + `PDF_RECEIPT` enabled without matching invoice reference, or with `"payments:receipts:read"`) is denied `403` when downloading a historical receipt logo.
5. **Inactive Permission Activation:** `"payments:receipts:read"` remains in `FUTURE_PERMISSION_NAMESPACES` (`permissions.py:L147`) and is not yet promoted to `SCHOOL_ACTIVE_PERMISSIONS` / `ROLE_PERMISSIONS["CASHIER"]`.
6. **Pre-019 / Missing Snapshot Handling & Current Status Separation:** Receipt `document-data` must cleanly separate immutable `receipt_snapshot` (including historical `student` / `students[]` / `academic_session_attribution` / `allocations` / `advance_credit` / `branding_snapshot`) from live `current_status` (payment status, refunded/reversed amounts, live invoice balances, live student/family outstanding & available advance), and return `MISSING_HISTORICAL_SNAPSHOT` without fabricating branding when `branding_snapshot == {}`.
7. **School Website Toggle Gap (`show_website`):** While `school_registry.website` and `branding_snapshot["website"]` already exist, `school_branding_settings` (`018`), `SchoolBrandingRepository.EDITABLE_BRANDING_PREF_COLUMNS`, and `SchoolSettingsService.update_report_branding` lack a `show_website BOOLEAN` preference flag. Additionally, `invoice_document_service.py` fallback (`L166-195`) omits `website`.
8. **Route Matching Consideration (`payments_bp`):** `api/payments.py` defines `@payments_bp.route("/<payment_id>", methods=["GET"])` with an untyped `<payment_id>` converter. In Werkzeug, static `/receipts` takes precedence over `/<payment_id>`, and placing `/receipts*` routes cleanly above `/<payment_id>` plus verifying route order prevents ambiguity.

---

## 3. Proposed API Contracts (`/api/erp/payments/*`)

No duplicate routes exist under `/api/erp/payments`. All three routes sit on `payments_bp` (`/api/erp/payments`), enforce `@require_erp_auth`, `enforce_tenant_school_scope`, bounded query validation, JSON envelopes (`success_response`), and zero N+1 queries.

### 3.1 `GET /api/erp/payments/receipts`
- **Auth / Entitlement:** `@require_permissions("payments:receipts:read", scope="school")` + `@require_entitlement("PAYMENTS", domain_scope="ERP")`
- **Query Params (all optional, strictly bounded):**
  - `receipt_no` (str <= 60; escaped `LIKE` or exact school-scoped lookup; exact prefix/full `{CODE}-RCP-...` supported cleanly)
  - `payment_no` (str <= 60)
  - `student_id` (UUID — matches `primary_student_id`, `advance_student_id`, or `payment_allocations.student_id`, so both individual & family receipts involving the student are returned)
  - `student_code` (str <= 40), `admission_no` (str <= 40)
  - `cashier_id` (UUID; allowed for `TEACHER_ADMIN`, `403` for `CASHIER` matching Step 9C.5 rule `CASHIER_FILTER_FORBIDDEN`)
  - `academic_year_id` (UUID — matches allocation invoice session or `payments.academic_year_id`)
  - `receipt_status` (`ACTIVE` | `VOID`), `payment_mode` (`CASH` | `UPI` | `CARD` | `BANK_TRANSFER` | `NEFT` | `RTGS` | `IMPS` | `OTHER` | `CHEQUE` | `ONLINE_GATEWAY`), `is_family_payment` (`true`/`false`), `is_advance_only` (`true`/`false`)
  - `from_date`, `to_date` (`YYYY-MM-DD`, filtering `r.issued_at`)
  - `limit` (`1..100`, default `50`), `offset` (`0..100000`, default `0`)
- **200 Response Shape (`data`):**
  ```json
  {
    "scope": "OWN_COLLECTIONS_ONLY | SCHOOL_WIDE",
    "receipts": [
      {
        "receipt_id": "uuid",
        "receipt_no": "SCH-RCP-000001",
        "status": "ACTIVE",
        "issued_at": "2026-12-07T03:00:00+00:00",
        "payer_name": "Parent Name",
        "total_amount": "1500.00",
        "allocated_amount": "1200.00",
        "advance_amount": "300.00",
        "is_family_payment": false,
        "is_advance_only": false,
        "payment": {
          "payment_id": "uuid",
          "payment_no": "SCH-PAY-000001",
          "payment_mode": "UPI",
          "payment_status": "COMPLETED",
          "refunded_amount": "0.00",
          "net_settled_amount": "1500.00",
          "paid_at": "2026-12-07T03:00:00+00:00"
        },
        "collected_by": {"actor_id": "uuid", "actor_code": "CSH-01", "actor_name": "Cashier Name", "actor_role": "CASHIER"},
        "student_count": 1,
        "primary_student": {"student_id": "uuid", "student_code": "STU-001", "admission_no": "ADM-1", "student_name": "Student Name"},
        "academic_session_attribution": {"academic_year_id": "uuid", "academic_year_code": "2026-27", "is_mixed_session": false, "distinct_sessions": []}
      }
    ],
    "pagination": {"limit": 50, "offset": 0, "total_count": 1, "returned_count": 1, "has_more": false}
  }
  ```

### 3.2 `GET /api/erp/payments/receipts/<receipt_id>`
- **Auth / Entitlement:** `@require_permissions("payments:receipts:read", scope="school")` + `@require_entitlement("PAYMENTS", domain_scope="ERP")`
- **Isolation:** Cross-school or `CASHIER` requesting another collector's receipt -> `404 RECEIPT_NOT_FOUND` (zero existence oracle).
- **200 Response Shape (`data`):** Full receipt summary header + `original_snapshot` (verbatim `payment_snapshot`, `allocation_snapshot`, `branding_snapshot` summary without private storage paths) + `current_payment_state` (live payment status, `refunded_amount`, `net_settled_amount`, `reversed_at`, `void_reason`/`voided_at` if `VOID`, live `advance_credit` status if applicable) + `reprint_policy: {generates_new_receipt_no: false, mutates_ledger_or_payment: false}`.

### 3.3 `GET /api/erp/payments/receipts/<receipt_id>/document-data`
- **Auth / Entitlement:** `@require_permissions("payments:receipts:read", scope="school")` + `@require_entitlement("PAYMENTS", feature_key="PDF_RECEIPT", domain_scope="ERP")`
- **Audit Side-Effect (Read-Only Financials):** Inserts `RECEIPT_DOCUMENT_DATA_ACCESSED` (`category="PAYMENTS"`, `entity_type="RECEIPT"`, `render_mode="DESKTOP_CLIENT"`, `is_reprint_copy=True/False`) **without** touching `receipts`, `payments`, `payment_allocations`, `fee_invoices`, `student_advance_credits`, `student_fee_ledger`, or `id_counters`.
- **200 Document-Data JSON Contract (`data`):**
  ```json
  {
    "document_metadata": {
      "document_type": "FEE_PAYMENT_RECEIPT",
      "render_mode": "DESKTOP_CLIENT",
      "authoritative_source": "ERP_BACKEND",
      "currency": "INR",
      "currency_symbol": "₹",
      "is_immutable_receipt_snapshot": true,
      "generates_new_receipt_id_on_reprint": false,
      "reprint_label": "REPRINT / PRESENTATION COPY",
      "pdf_file_id": null,
      "generated_at_utc": "2026-12-07T03:10:00+00:00",
      "presentation_copy_notice": "Desktop client PDF/print output is a presentation copy of authoritative ERP backend records."
    },
    "school": {
      "school_id": "uuid",
      "school_code": "SCH01",
      "school_name": "School Name",
      "tagline": "Tagline",
      "udise_code": "12345678901",
      "registration_no": "REG-1",
      "affiliation_board": "CBSE",
      "affiliation_no": "AFF-1",
      "official_email": "office@school.edu",
      "official_phone": "9999999999",
      "alternate_phone": null,
      "website": "https://school.example.org",
      "address": {"address_line1": "...", "city": "...", "state": "...", "pincode": "...", "display": "..."},
      "branding": {
        "branding_version": 1,
        "logo_file_id": "uuid",
        "logo_checksum_sha256": "sha256...",
        "logo_download_url": "/api/erp/files/<logo_file_id>/download",
        "logo": {"id": "uuid", "mime_type": "image/png", "checksum_sha256": "..."},
        "show_logo": true,
        "show_udise_code": true,
        "show_affiliation_details": true,
        "show_contact_info": true,
        "show_website": true,
        "effective_show_website": true,
        "show_principal_signature": false,
        "show_authorized_signature": false,
        "show_school_stamp": false,
        "authorized_signatory_designation": "Principal",
        "report_header_text": "...",
        "report_footer_text": "...",
        "receipt_declaration": "...",
        "default_paper_size": "A4",
        "default_orientation": "PORTRAIT",
        "has_historical_branding_snapshot": true,
        "snapshot_source": "RECEIPT_FROZEN_SNAPSHOT"
      }
    },
    "receipt": {
      "receipt_id": "uuid",
      "receipt_no": "SCH-RCP-000001",
      "status": "ACTIVE",
      "issued_at": "2026-12-07T03:00:00+00:00",
      "payer_name": "Guardian / Student Name",
      "is_family_payment": false,
      "is_advance_only": false,
      "void_info": null,
      "academic_session_attribution": {
        "academic_year_id": "uuid",
        "academic_year_code": "2026-27",
        "academic_year_name": "2026-27",
        "is_mixed_session": false,
        "distinct_sessions": []
      },
      "payment_summary": {
        "payment_id": "uuid",
        "payment_no": "SCH-PAY-000001",
        "payment_mode": "UPI",
        "reference_summary": {
          "payer_name": null,
          "instrument_ref": "UTR123456",
          "instrument_date": "2026-12-07",
          "bank_name": "SBI",
          "other_mode_description": null,
          "remarks": "Term 2"
        },
        "total_received_amount": "1500.00",
        "fresh_allocated_amount": "1200.00",
        "fresh_advance_collected_amount": "300.00",
        "confirmed_at": "2026-12-07T03:00:00+00:00",
        "manual_verification_declaration": "Recorded manually in ERP by authorized staff; no online gateway settlement was performed.",
        "collected_by": {"actor_id": "uuid", "actor_code": "CSH-01", "actor_name": "Cashier Name", "actor_role": "CASHIER"}
      },
      "student": {
        "student_id": "uuid",
        "student_code": "STU-001",
        "admission_no": "ADM-1",
        "student_name": "Student Name",
        "student_status": "ACTIVE",
        "class_code": "CLS-05",
        "class_name": "Class V",
        "section_name": "A",
        "academic_year_code": "2026-27"
      },
      "guardian": null,
      "family_students": [],
      "allocations": [
        {
          "invoice_id": "uuid",
          "invoice_no": "SCH-INV-000001",
          "student_id": "uuid",
          "student_code": "STU-001",
          "student_name": "Student Name",
          "academic_year_id": "uuid",
          "academic_year_code": "2026-27",
          "academic_year_name": "2026-27",
          "billing_period": "2026-Q3",
          "due_date": "2026-11-15",
          "invoice_total_amount": "1200.00",
          "paid_before": "0.00",
          "adjusted_before": "0.00",
          "remaining_before": "1200.00",
          "allocated_amount": "1200.00",
          "paid_after": "1200.00",
          "remaining_after": "0.00",
          "status_before": "ISSUED",
          "status_after": "PAID",
          "fee_particulars": [
            {
              "fee_head_code": "TUI",
              "fee_head_name": "Tuition Fee",
              "fee_frequency": "QUARTERLY",
              "description": "Q3 Tuition",
              "quantity": 1,
              "original_amount": "1200.00",
              "discount_amount": "0.00",
              "net_amount": "1200.00"
            }
          ]
        }
      ],
      "advance_credit": {
        "credit_id": "uuid",
        "student_id": "uuid",
        "student_code": "STU-001",
        "admission_no": "ADM-1",
        "student_name": "Student Name",
        "newly_collected_advance_amount": "300.00",
        "snapshot_status_at_issue": "AVAILABLE"
      }
    },
    "current_status": {
      "is_live_balance": true,
      "as_of_utc": "2026-12-07T03:10:00+00:00",
      "receipt_status": "ACTIVE",
      "payment_status": "COMPLETED",
      "refunded_amount": "0.00",
      "net_settled_amount": "1500.00",
      "reversed_at": null,
      "advance_credit_current": {
        "credit_id": "uuid",
        "status": "AVAILABLE",
        "utilized_amount": "0.00",
        "refunded_amount": "0.00",
        "reversed_amount": "0.00",
        "available_amount": "300.00"
      },
      "account_summaries": [
        {
          "student_id": "uuid",
          "student_code": "STU-001",
          "current_session_outstanding": "0.00",
          "previous_sessions_outstanding": "0.00",
          "total_account_outstanding": "0.00",
          "available_advance_credit": "300.00",
          "net_account_balance": "-300.00"
        }
      ]
    }
  }
  ```
- **Privacy Exclusions (Strictly Enforced):** Zero Aadhaar, PEN, APAAR, PAN/CVV/PIN/OTP, medical profile (`blood_group`, allergies, conditions), host filesystem paths (`storage_key`), credential hashes, or guardian phone/email/address leakage; no signatory binary URLs (`signatory_assets`) exposed.

---

## 4. Receipt Snapshot, Historical Branding Retention & School Website Design

### 4.1 Mandatory `_is_branding_asset_referenced_in_history` Update
Extend `SchoolSettingsService._is_branding_asset_referenced_in_history` (`school_settings_service.py:L554-571`) to preserve files referenced by **either** `fee_invoices.branding_snapshot` **or** `receipts.branding_snapshot`:
```sql
SELECT (
    EXISTS (
        SELECT 1 FROM fee_invoices
        WHERE school_id = %s
          AND (branding_snapshot -> 'branding' ->> 'logo_file_id' = %s
               OR branding_snapshot #>> '{branding,logo,id}' = %s)
    )
    OR EXISTS (
        SELECT 1 FROM receipts
        WHERE school_id = %s
          AND (branding_snapshot -> 'branding' ->> 'logo_file_id' = %s
               OR branding_snapshot #>> '{branding,logo,id}' = %s)
    )
);
```
This prevents soft-deletion and disk unlinking when a school replaces or deletes an active logo previously captured on a receipt.

### 4.2 Historical Logo Download & Restricted Signatory Guard (`api/students.py:L304-353`)
- Extend `download_private_file` for `row.owner_entity_type == "SCHOOL" and row.category == "LOGO"`:
  - `school:branding:read` (`TEACHER_ADMIN`) continues to pass (`SCHOOL`, `ANY`).
  - `payments:receipts:read` (`CASHIER` or `TEACHER_ADMIN`) -> verify `FILES` (`ERP`) + `PAYMENTS` (`PDF_RECEIPT`, `ERP`) and verify the requested `file_id` matches either `school_branding_settings.logo_file_id` OR `receipts.branding_snapshot` for `row.school_id` (plus existing `billing:invoices:pdf` check against `fee_invoices.branding_snapshot` and `school_branding_settings`).
  - For `CASHIER`, optionally further scope or verify same-school `receipts.branding_snapshot` existence (active/own-collected receipt if tightened, or school-level historical receipt logo reference matching the billing invoice logo rule).
  - `PRINCIPAL_SIGNATURE`, `AUTHORIZED_SIGNATURE`, and `SCHOOL_STAMP` MUST stay gated by `["files:read", "school:signatories:manage"]` (`TEACHER_ADMIN` only; `CASHIER` gets `403`).

### 4.3 Missing Snapshot Non-Fabrication
When `receipts.branding_snapshot == {}` (pre-019/legacy receipts), `ReceiptDocumentService` mirrors `InvoiceDocumentService` (`invoice_document_service.py:L166-195`): emit minimal school identification from `school_registry` (including `website` if configured) with `logo_file_id: null`, `has_historical_branding_snapshot: false`, and `snapshot_source: "MISSING_HISTORICAL_SNAPSHOT"`. Live branding/logo is **never** retroactively written into `receipts`.

### 4.4 School Website Integration Across School Documents
1. **Single Canonical Field (`school_registry.website`):** Reuse existing `school_registry.website VARCHAR(255)` (`018`, `chk_sr_website` allowing `NULL` or `http://`/`https://`) and `SchoolSettingsService` (`PATCH /api/erp/school/settings`, `INVALID_WEBSITE_URL`). Zero duplicate columns.
2. **Snapshots:** `SchoolBrandingService.build_branding_payload_in_cursor` (`L117`) already stores `"website": school.website` into `branding_snapshot` on receipt & invoice issuance.
3. **Configurable Toggle (`show_website`):**
   - `school_branding_settings` (`018`) currently defines `show_logo`, `show_udise_code`, `show_affiliation_details`, `show_contact_info`, `show_principal_signature`, `show_authorized_signature`, `show_school_stamp`, but **does not define `show_website`**.
   - **Behavior Until Approved Schema Update:** If `show_website` is deferred (no Migration `020`), `document-data` computes `show_website: branding.get("show_website", True)` and `effective_show_website: bool(website and branding.get("show_website", True))` (hiding website automatically when `website` is `NULL`/empty).
   - **If Schema Update Approved:** Add `show_website BOOLEAN NOT NULL DEFAULT TRUE` to `school_branding_settings` via an approved migration and whitelist `"show_website"` in `EDITABLE_BRANDING_PREF_COLUMNS`.
4. **Desktop & Cross-Document Consistency:** Include `school.website`, `branding.show_website`, and `branding.effective_show_website` across `receipt` `document-data` (Step 9E), `invoice` `document-data` (Step 8 patch including fallback block), and Step 10/11+ admission documents, admit cards, and report cards. In Step 13 Desktop EXE PDFs, render clickable `http://`/`https://` hyperlinks when `effective_show_website == true` and omit the row when `false`.

---

## 5. RBAC & Entitlement Matrix

| Role | `GET /receipts` | `GET /receipts/<id>` | `GET /receipts/<id>/document-data` | Logo Download (`/files/<id>/download`) | Signatures & Stamp |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`TEACHER_ADMIN`** | `200` (School-wide; supports `cashier_id` filter) | `200` (Any school receipt) | `200` (`PAYMENTS` + `PDF_RECEIPT`) | `200` (`school:branding:read`) | `200` (`school:signatories:manage`) |
| **`CASHIER`** | `200` (Own collections only; `cashier_id` filter -> `403`) | `200` own / `404` other cashier | `200` own / `404` other (`PAYMENTS` + `PDF_RECEIPT`) | `200` (School/receipt/invoice logo only) | `403` Denied |
| **`TEACHER` / `QR_STAFF` / `QR_OPERATOR` / `ACCOUNTANT` / `TRANSPORT_MANAGER` / `LIBRARIAN`** | `403` | `403` | `403` | `403` | `403` |
| **`SUPER_ADMIN`** | `403` (`SCHOOL_SCOPE_REQUIRED`) | `403` | `403` | `403` | `403` |

- **Entitlement Lifecycle Enforcement (`domain_scope="ERP"`):**
  - `ACTIVE` / `TRIAL`: `200` when `PAYMENTS` enabled (list/detail) and `PAYMENTS` + `PDF_RECEIPT` enabled (`document-data`).
  - `GRACE` (`READ_ONLY` or `BLOCK_BILLING`): **All `GET` receipt endpoints remain `200`** (read/reprint permitted while mutations remain `403`).
  - `GRACE` (`LOCKED`), `EXPIRED`, `NOT_STARTED`, missing `ERP` subscription, disabled `PAYMENTS`, or disabled `PDF_RECEIPT`: `403`.

---

## 6. Financial Integrity Safeguards

1. **Zero Receipt-ID Generation on Reprint:** `document-data` NEVER calls `IDGenerator.next_id(..., "RECEIPT")`; permanent `receipt_no` is reused indefinitely.
2. **Strict Immutability:** Trigger `trg_protect_receipt_immutability` forbids altering `receipt_no`, `total_amount`, `allocation_snapshot`, `payment_snapshot`, `branding_snapshot`, `issued_by`, `issued_at`.
3. **Zero Ledger / Balance Mutation on Read/Reprint:** Reprinting never creates rows in `payments`, `payment_allocations`, `student_fee_ledger`, or `student_advance_credits`.
4. **Advance Utilization Boundary:** Advance applications (`ADVANCE_UTILIZATION_SETTLEMENT` / `{SCHOOL_CODE}-ADVSTL-...`) carry `fresh_collection_amount = "0.00"`, do not generate `receipts`, and never appear in `/api/erp/payments/receipts`. Advance utilization acknowledgment stays on Step 9D.6 routes.
5. **Voiding Boundary:** No standalone receipt void endpoint is added in Step 9E; receipt `ACTIVE -> VOID` transitions remain tied atomically to payment reversal / post-clearance cheque bounce / refund lifecycle in **Step 9F**.
6. **Manual Recording Enforcement:** Preserve payment mode disclosures (`manual_verification_declaration`); reject server-side PDF rendering (`fpdf2`/`reportlab`/`fonttools`) and `receipts.pdf_file_id` automatic storage writes.

---

## 7. Migration Requirement Assessment

| Item | Requires New Migration? | Notes |
| :--- | :--- | :--- |
| `receipts` read/detail/`document-data` APIs | **NO** | All columns (`branding_snapshot`, `payment_snapshot`, `allocation_snapshot`) and base indexes (`uq_receipts_school_id`, `uq_receipts_school_no`, `uq_receipts_one_per_payment`, `idx_receipts_school_issued`) already exist in `007` + `019`. |
| Historical logo retention & cashier download | **NO** | Pure service/API query changes on existing `files`, `receipts`, and `fee_invoices` tables. |
| `school_registry.website` capture & validation | **NO** | `website` + `chk_sr_website` already exist in `018`. |
| Configurable `school_branding_settings.show_website` boolean column *(Optional/Requested)* | **YES (If Persisted Flag Required)** | Requires owner approval for an additive migration (e.g., `ALTER TABLE school_branding_settings ADD COLUMN IF NOT EXISTS show_website BOOLEAN NOT NULL DEFAULT TRUE;`), since `001`–`019` are frozen and Migration `020` must not be created without explicit approval. Also note: optional `trgm`/date-search indexes on `receipts` can be evaluated alongside if needed, or deferred cleanly. |

---

## 8. File-Wise Implementation Plan (Steps 9E.2–9E.6)

- **Step 9E.2 — Permissions, Historical Branding Retention & File Auth:**
  - `erp_backend/app/auth/permissions.py`: Move `"payments:receipts:read"` into `SCHOOL_ACTIVE_PERMISSIONS` and `ROLE_PERMISSIONS["CASHIER"]`.
  - `erp_backend/app/services/school_settings_service.py`: Update `_is_branding_asset_referenced_in_history` to check `fee_invoices` OR `receipts`.
  - `erp_backend/app/api/students.py`: Update `download_private_file` logo guard to authorize `payments:receipts:read` + `PAYMENTS`/`PDF_RECEIPT` + `receipts.branding_snapshot` while preserving strict signature/stamp denial.
  - *(And `invoice_document_service.py` / `school_branding_repository.py` for website fallback consistency + `show_website` if schema addition is approved.)*
- **Step 9E.3 — Repository & Service Layer (`ReceiptDocumentService` + `PaymentRepository`):**
  - `erp_backend/app/repositories/payment_repository.py`: Add SQL-scoped `count_receipts`, `list_receipts`, `get_receipt_detail`, `get_receipt_for_document_data`, and batched `list_invoice_items_by_invoice_ids` (no N+1).
  - `erp_backend/app/services/receipt_document_service.py` (new dedicated service wired in `app/extensions` / `create_app`): Build receipt history/detail/`document-data` separating immutable `receipt` snapshot from `current_status`, supporting single, family, and advance-only receipts + `RECEIPT_DOCUMENT_DATA_ACCESSED` audit log.
- **Step 9E.4 — Payment Receipt API Routes:**
  - `erp_backend/app/api/payments.py`: Add `GET /receipts`, `GET /receipts/<receipt_id>`, `GET /receipts/<receipt_id>/document-data` above `/<payment_id>`, plus `"receipts:document-data"` route tests.
- **Step 9E.5 — Comprehensive Automated Tests:**
  - `erp_backend/tests/test_step9e_receipts.py` & `test_step8i_school_settings_and_branding.py` additions: individual, family, advance-only, invoice+advance, missing snapshot fallback, branding asset retention after logo replace/delete, cashier receipt logo download (`200`) vs signatory denial (`403`), `website` + `http/https` validation + `show_website`/empty hide behavior, reprint zero-mutation/zero-new-ID invariants, grace modes (`READ_ONLY`/`BLOCK_BILLING` `200`, `LOCKED` `403`, missing `PDF_RECEIPT` `403`), and protected route/404 regression (`test_api_infrastructure.py`).
- **Step 9E.6 — Final Step 9E Documentation & Local Verification Report:**
  - Update `RECEIPT_MANAGEMENT.md`, `PAYMENT_UI_FIELD_CONTRACT.md`, `API_REFERENCE.md`, and `STEP_9_PROGRESS.md`.

---

## 9. Risks & Unresolved Decisions Requiring Approval

1. **Migration Approval for `show_website` Column:** Because Migrations `001`–`019` are frozen and *"Do not create Migration 020"* is in force unless explicitly approved, confirm whether to (A) approve a small additive migration for `school_branding_settings.show_website BOOLEAN NOT NULL DEFAULT TRUE`, or (B) omit the DB toggle in Step 9E and control website visibility via `school_registry.website` (`NULL` = hidden, URL present = shown).
2. **Historical Receipt Filtering Performance:** `receipt_no` substring `LIKE '%...%'` works with existing indexes when paired with `from_date`/`to_date`/`student_id`, while exact `{CODE}-RCP-...` match hits `uq_receipts_school_no` directly (`idx_receipts_school_issued` serves recent pages). Decide whether `GET /receipts` `receipt_no` should default to prefix/exact or case-insensitive substring matching consistent with `GET /payments`.
3. **Cashier Historical Logo Download Scope:** Confirm whether a `CASHIER` downloading a superseded logo via `/api/erp/files/<file_id>/download` should be authorized if that `logo_file_id` appears in any school receipt OR restricted to receipts where `issued_by = cashier` (recommended: allow school-wide receipt-referenced logo check matching `fee_invoices` because logos are non-sensitive public school letterhead assets, while signatory images remain `403`).
4. **Permissions Compatibility on Payment History vs Receipts:** Confirm whether existing `GET /api/erp/payments*` callers should keep `"payments:read"` while new `GET /api/erp/payments/receipts*` routes require `"payments:receipts:read"` (and whether both `TEACHER_ADMIN` and `CASHIER` receive `"payments:receipts:read"`).
