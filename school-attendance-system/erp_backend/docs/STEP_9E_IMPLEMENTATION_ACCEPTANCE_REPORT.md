# Step 9E Implementation Acceptance & Deferred Validation Report

> **Status:** **`IMPLEMENTED — OFFLINE VERIFIED — FINAL LIVE VALIDATION DEFERRED`**  
> **Scope:** Steps `9E.1`–`9E.6` (Receipt Lookup, Search, History, `document-data` API, Historical Branding/Logo Preservation, Reprint/VOID/Privacy Security Hardening, and Staged Migration `020` Proposal)  
> **Schema Target:** `erp_db (001-019)` — Migrations & rollbacks `001`–`019` remain frozen (`0` live DB changes; proposed Migration `020` staged in `erp_database/proposals/`)  
> **Validation Boundary:** All functional checks below executed **offline using temporary filesystem storage and in-memory SQL/repository fixtures**; live PostgreSQL execution remains explicitly deferred (deferred tests are **not** marked as passed).

---

## 1. Consolidated Implementation Inventory

| Area | Files Created / Modified | Implemented Capability |
| :--- | :--- | :--- |
| **Permissions** | [permissions.py](../../erp_backend/app/auth/permissions.py) | Activated `"payments:receipts:read"` in `SCHOOL_ACTIVE_PERMISSIONS` and `ROLE_PERMISSIONS["CASHIER"]` (`TEACHER_ADMIN` inherits school active permissions); kept `FUTURE_PERMISSION_NAMESPACES["payments"]` cleanly (`payments:refunds:create`, `payments:reversals:create`). |
| **Receipt Repository** | [receipt_repository.py](../../erp_backend/app/repositories/receipt_repository.py) | Read-only SQL repository (`ReceiptRecordRow`, `count_receipts`, `list_receipts`, `get_receipt_detail`, batched `list_invoice_items_by_invoice_ids`, batched `get_advance_available_by_students`, `get_logo_file_status`). Uses `EXISTS` to prevent duplicate sibling rows and excludes `advance_credit_applications` (`ADVSTL-*`). |
| **Receipt Service** | [receipt_service.py](../../erp_backend/app/services/receipt_service.py) | Read-only `ReceiptService` (`list_receipts`, `get_receipt_detail`, `get_receipt_document_data`), `ORIGINAL` vs `REPRINT` metadata, `VOID` status presentation without claiming active payment confirmation, explicit nested field allowlists across detail and `document-data`, HTTP/HTTPS URL sanitization (`_sanitize_safe_http_url`), control-character stripping (`_sanitize_payload_strings`), and 6 logo availability states. |
| **Payment Receipt Routes** | [payments.py](../../erp_backend/app/api/payments.py) | Registered `GET /api/erp/payments/receipts`, `GET /api/erp/payments/receipts/<receipt_id>`, and `GET /api/erp/payments/receipts/<receipt_id>/document-data` above `/<payment_id>`, returning `Cache-Control: private, no-store` and `X-Content-Type-Options: nosniff`. |
| **App Wiring** | [`__init__.py`](../../erp_backend/app/__init__.py) | Registered `app.extensions["receipt_service"] = ReceiptService(db=db_manager, file_storage=file_storage_service)`. |
| **Historical Branding Retention & Locking** | [school_settings_service.py](../../erp_backend/app/services/school_settings_service.py), [school_branding_service.py](../../erp_backend/app/services/school_branding_service.py), [school_registry_repository.py](../../erp_backend/app/repositories/school_registry_repository.py), [school_branding_repository.py](../../erp_backend/app/repositories/school_branding_repository.py) | Extended `_is_branding_asset_referenced_in_history` to check both `fee_invoices.branding_snapshot` and `receipts.branding_snapshot` (including `VOID` receipts); added `FOR SHARE` snapshot locking (`lock_for_snapshot=True`) to serialize concurrent `upload_logo`/`delete_logo` (`FOR UPDATE`) behind in-flight snapshot transactions. |
| **Logo Download Auth** | [students.py](../../erp_backend/app/api/students.py) | Extended `GET /api/erp/files/<file_id>/download` for `SCHOOL` `LOGO` assets: `CASHIER` authorized for own-collection historical receipt logos (`payments:receipts:read` + `FILES` + `PAYMENTS` + `PDF_RECEIPT`) while preserving independent invoice-logo access (`BILLING` + `PDF_INVOICE`) and blocking signatures, stamps, other-cashier logos, orphan logos, and student/guardian photos. |
| **Staged Migration 020 Proposal** | [020_school_branding_website_visibility.sql](../../erp_database/proposals/020_school_branding_website_visibility.sql), [020_school_branding_website_visibility_rollback.sql](../../erp_database/proposals/020_school_branding_website_visibility_rollback.sql), [test_020_website_visibility.py](../../erp_database/proposals/test_020_website_visibility.py), [STEP_9E_MIGRATION_020_PROPOSAL.md](STEP_9E_MIGRATION_020_PROPOSAL.md) | Prepared transactional `school_branding_settings.show_website BOOLEAN NOT NULL DEFAULT TRUE` + guarded rollback (refuses on `show_website = FALSE`, zero destructive force override); staged in `proposals/`, **not** promoted or applied. |
| **Offline Tests & Audit Docs** | [test_step9e_receipts.py](../../erp_backend/tests/test_step9e_receipts.py), [test_step9e_branding_retention.py](../../erp_backend/tests/test_step9e_branding_retention.py), [STEP_9E_ARCHITECTURE_AUDIT_AND_API_CONTRACT.md](STEP_9E_ARCHITECTURE_AUDIT_AND_API_CONTRACT.md) | `9` receipt/security/document-data offline tests + `2` branding-retention/logo-download offline tests + audit contract & progress docs. |

---

## 2. API Contracts Summary (`/api/erp/payments/receipts*` & Logo Download)

1. **`GET /api/erp/payments/receipts`** (`payments:receipts:read`, `@require_entitlement("PAYMENTS", domain_scope="ERP")`)
   - Supports exact normalized `receipt_no` (`r.receipt_no = %s`), `payment_no`, `student_id`, `student_code`, `admission_no`, `cashier_id` (`TEACHER_ADMIN` only; `403` for `CASHIER`), `academic_year_id` (including mixed-session attribution), `payment_mode`, `receipt_status` / `status` (`ACTIVE` | `VOID`), `payment_status`, `is_family_payment`, `is_advance_only`, `from_date`, `to_date`, bounded `limit` (`1..100`) & `offset` (`0..100000`).
   - Returns `student_attribution` when filtered by `student_id` distinguishing full receipt totals from single-student allocation/advance amounts, plus `status_presentation` and separated `original_receipt_data` vs `current_payment_status`.

2. **`GET /api/erp/payments/receipts/<receipt_id>`** (`payments:receipts:read`, `@require_entitlement("PAYMENTS", domain_scope="ERP")`)
   - Returns full header, `status_presentation`, allowlisted `original_snapshot` (`payment_snapshot`, `allocation_snapshot`, `branding_snapshot`), `current_payment_status`, and `reprint_policy`. Cross-school or other-collector access returns `404 RECEIPT_NOT_FOUND`.

3. **`GET /api/erp/payments/receipts/<receipt_id>/document-data`** (`payments:receipts:read`, `@require_entitlement("PAYMENTS", feature_key="PDF_RECEIPT", domain_scope="ERP")`)
   - Accepts optional `?reprint=true|false` (`ORIGINAL` vs `REPRINT / DUPLICATE COPY`; invalid boolean -> `400`).
   - Returns desktop-ready JSON containing `document_metadata` (`render_mode="DESKTOP_CLIENT"`, `physical_print_confirmed=False`, `generates_new_receipt_id_on_reprint=False`), allowlisted `school` & `branding` (with logo & website status), allowlisted `receipt` (`total_received_amount`, `fresh_payment_amount`, `allocated_amount`, `newly_collected_advance_amount`, `family_students[]`, batched `fee_invoice_items` `fee_particulars` without fabricating fee-head payment splits, `snapshot_availability`), live `current_status` (`refund_status`, `reversal_refund_details`, batched `student_account_summaries`), and `reprint_policy`.

4. **`GET /api/erp/files/<file_id>/download`**
   - Streams private school logos (`Cache-Control: private, no-store`, `X-Content-Type-Options: nosniff`) using independent `TEACHER_ADMIN`, `PDF_INVOICE`, and `PDF_RECEIPT` (cashier own-receipt) guards.

All 3 `/receipts*` JSON routes return `Cache-Control: private, no-store` and `X-Content-Type-Options: nosniff`.

---

## 3. RBAC & Entitlement Matrix

| Role / Policy State | `GET /receipts` | `GET /receipts/<id>` | `GET /receipts/<id>/document-data` | Receipt Logo Download (`/files/<id>/download`) | Signatories & Stamps |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`TEACHER_ADMIN`** (`ACTIVE`/`TRIAL`) | `200` (School-wide; `cashier_id` allowed) | `200` (Any school receipt) | `200` (`PAYMENTS` + `PDF_RECEIPT`) | `200` (`school:branding:read`) | `200` (`school:signatories:manage`) |
| **`CASHIER`** (`ACTIVE`/`TRIAL`) | `200` (`OWN_COLLECTIONS_ONLY`; `cashier_id` -> `403`) | `200` own / `404` other | `200` own / `404` other (`PAYMENTS` + `PDF_RECEIPT`) | `200` own-receipt (`FILES` + `PAYMENTS` + `PDF_RECEIPT`) / `403` other/orphan | `403` Denied |
| **`TEACHER` / `QR_STAFF` / `QR_OPERATOR` / `ACCOUNTANT` / `TRANSPORT_MANAGER` / `LIBRARIAN` / `SUPER_ADMIN`** | `403` | `403` | `403` | `403` | `403` |
| **Cross-School Target** | `403` (`?school_id=`) | `404` | `404` | `404` | `404` |
| **`GRACE` (`READ_ONLY` or `BLOCK_BILLING`)** | `200` | `200` | `200` (with `PDF_RECEIPT` enabled) | `200` | `200` (Admin only) |
| **`GRACE` (`LOCKED`) / `EXPIRED` / `MODULE_DISABLED`** | `403` | `403` | `403` | `403` | `403` |
| **`PDF_RECEIPT` Disabled (`PAYMENTS` Enabled)** | `200` | `200` | `403 FEATURE_DISABLED` | `403 FEATURE_DISABLED` (receipt-only logo) | Unauthorized for Cashier |

---

## 4. Financial Integrity, Privacy & Branding Safeguards

- **Strictly Read-Only Endpoints:** Receipt lookup, detail, and `document-data` open `self._db.connection()` only (`0` write transactions, `0` `IDGenerator` calls, `0` payment/allocation/ledger/advance-credit mutations). No server-side PDF rendering, payment gateways, or standalone receipt void routes exist.
- **`VOID` Receipt Protection:** Voided receipts retain immutable issue metadata while setting `is_active_payment_confirmation: false`, `watermark_label: "VOID RECEIPT"`, void banner declaration, and authentic `reversal_refund_details` without fabricating missing reversal timestamps/reasons.
- **Explicit Nested Allowlists & Sanitization:** Uniform allowlists strip PHI (`blood_group`, allergies), `PEN`/`APAAR`/`Aadhaar`, guardian contact PII, credentials/PAN/CVV, storage paths (`storage_key`, `abs_path`), and signatory asset fields across list, detail, and `document-data`; unsafe URLs (`javascript:`, `file:`) are rejected (`website: null`) and ASCII control characters are stripped.
- **Historical Logo & Website Preservation:** Existing physical logo files are never overwritten (`uuid4` storage keys) and remain retained whenever referenced by either `fee_invoices.branding_snapshot` or `receipts.branding_snapshot` (including `VOID` receipts). `document-data` distinguishes `AVAILABLE`, `VISIBILITY_DISABLED`, `FILE_MISSING`, `NOT_CONFIGURED`, and `MISSING_SNAPSHOT` without substituting live branding or live website URLs, while defaulting pre-020 snapshots with a `website` to `show_website: true`.

---

## 5. Actual Offline Verification Results *(No Live PostgreSQL Executed)*

All checks ran cleanly in an isolated pytest cache (`C:\Users\abhis\AppData\Local\Temp\pytest_cache_step9e6_offline`), keeping Step `9D.7H` `.pytest_cache\v\cache\lastfailed` (`29` entries) and logs untouched:

- **`compileall`:** `& ".\.venv\Scripts\python.exe" -m compileall -q app tests\test_step9e_receipts.py tests\test_step9e_branding_retention.py ..\erp_database\proposals\test_020_website_visibility.py` -> **Exit `0`**.
- **Focused Offline Pytest:** `& ".\.venv\Scripts\python.exe" -m pytest tests\test_step9e_receipts.py tests\test_step9e_branding_retention.py tests\test_config.py tests\test_online_db_safeguards.py ..\erp_database\proposals\test_020_website_visibility.py -k "not configured_online" -o cache_dir=C:\Users\abhis\AppData\Local\Temp\pytest_cache_step9e6_offline -v`
  - **`PASS`:** **`32`** (`9` `test_step9e_receipts.py`, `2` `test_step9e_branding_retention.py`, `6` `test_config.py`, `14` `test_online_db_safeguards.py`, `1` `test_020_website_visibility.py`)
  - **`FAIL`:** **`0`**
  - **`SKIPPED`:** **`0`**
  - **`DESELECTED`:** **`1`** (`test_configured_online_test_database_read_only_readiness` excluded via `-k "not configured_online"`)
  - **Duration:** `2.63s`

> [!IMPORTANT]
> Mocked/offline tests verify code paths, HTTP envelopes, RBAC/entitlement rules, SQL strings, allowlists, and physical file byte preservation in temporary storage, and do **not** constitute live PostgreSQL execution or concurrent DB lock proof.

---

## 6. Protected-File Baseline Verification & Backups Preserved

- **`step9e2_protected_hashes_before.json`:** `7,568 / 7,568` matched (`0` missing, `0` mismatched)
- **`step9e3_protected_hashes_before.json`:** `7,568 / 7,568` matched (`0` missing, `0` mismatched)
- **`step9e4_protected_hashes_before.json`:** `7,571 / 7,571` matched (`0` missing, `0` mismatched — includes staged `erp_database/proposals/`)
- **`step9e5_protected_hashes_before.json`:** `7,571 / 7,571` matched (`0` missing, `0` mismatched)
- **Preserved Backups (`C:\Users\abhis\.gemini\antigravity\scratch\`):** `step9e2_backup_20261207_082104`, `step9e3_backup_20261207_082824`, `step9e4_backup_20261207_083652`, `step9e5_backup_20261207_084704`.
- **Untouched Scopes:** Migrations/rollbacks `001`–`019`, staged Migration `020` in `erp_database/proposals/`, legacy attendance `backend/`, `database/`, `desktop_app/`, `mobile_app/`, `deployment/`, `build/`, `dist/`, `dist_debug/`, `.spec`, Step `9D.7H` logs and `.pytest_cache`.

---

## 7. Migration 020 Staged Status (`erp_database/proposals/`)

- Reuses canonical `school_registry.website VARCHAR(255)` (`chk_sr_website` HTTP/HTTPS check from `018`).
- `020_school_branding_website_visibility.sql` adds `school_branding_settings.show_website BOOLEAN NOT NULL DEFAULT TRUE` transactionally without rewriting snapshots.
- `020_school_branding_website_visibility_rollback.sql` refuses unconditionally (`MIGRATION_020_ROLLBACK_REFUSED`) if any row has `show_website = FALSE` (zero destructive force override) and preserves `school_registry.website` + snapshots.
- Pending until approved: promoting `020` SQL/rollback/tests to `erp_database/migrations/` + `rollbacks/` + `tests/`, wiring `SchoolBrandingRepository` / `SchoolSettingsService` / `SchoolBrandingService` `show_website` writes, updating `InvoiceDocumentService` `website` fallback, and applying/testing on scratch DB.

---

## 8. Deferred Live Validation Checklist

1. Execute `ReceiptRepository` lookup SQL & all query filters (`receipt_no`, `payment_no`, `student_id`, `student_code`, `admission_no`, `cashier_id`, `academic_year_id`, `from_date`/`to_date`, statuses, booleans) against real PostgreSQL `16.15` (`001`–`019`).
2. Verify `GET /api/erp/payments/receipts/<id>/document-data` SQL queries (`list_invoice_items_by_invoice_ids`, `get_outstanding_summaries_for_students`, `get_advance_available_by_students`, `get_logo_file_status`).
3. Reconcile real individual, combined sibling family, advance-only, and invoice+advance receipts against `payments`, `payment_allocations`, `fee_invoices`, `student_advance_credits`, and `student_fee_ledger`.
4. Verify historical logo byte + SHA-256 preservation in PostgreSQL + `ERP_STORAGE_ROOT` across active upload, replacement, `VOID` receipt retention, removal, and unreferenced deletion.
5. Verify actual authenticated HTTP `GET /api/erp/files/<file_id>/download` for Admin vs Cashier (`own` receipt vs `other` cashier vs invoice vs orphan vs cross-school vs signatory/student files).
6. Stress-test concurrent receipt/invoice issuance vs logo replacement/deletion under real PostgreSQL `READ COMMITTED`.
7. Measure real `FOR SHARE` (`school_registry`, `school_branding_settings`) vs `FOR UPDATE` lock wait/contention with zero deadlocks.
8. Verify DB transaction rollback vs disk unlink consistency (confirming referenced logos survive rollbacks and document **residual post-commit orphan-file risk**: if the server crashes right after `files.is_deleted = TRUE` commits before `unlink_storage_key_safe` runs, an unreachable orphan file can remain on disk without financial or DB corruption; automatic background cleanup jobs are intentionally not added).
9. Verify live RBAC, cross-tenant `404`/`403`, `PAYMENTS`/`PDF_RECEIPT`/`FILES`, and `GRACE` policies (`READ_ONLY`/`BLOCK_BILLING`/`LOCKED`).
10. Benchmark PostgreSQL `EXPLAIN ANALYZE` query plans (`idx_receipts_school_issued`, `uq_receipts_school_no`) and memory/connection usage under `rolconnlimit = 5`.
11. Execute promoted Migration `020` lifecycle & guarded rollback refusal tests (`test_020_website_visibility.py`) on scratch PostgreSQL once approved.
12. Complete deferred Step `9D.7H` online tests (remaining `25` security tests in [STEP_9D_DEFERRED_VALIDATION_REPORT.md](STEP_9D_DEFERRED_VALIDATION_REPORT.md), pending academic/API/migration/unified financial runs, HTTP smoke, reconciliation, and hash refresh).

---

## 9. Step 9F Readiness & Unresolved Risks

**Step 9F Integration Requirements (Refunding, Reversal & Cheque Lifecycle — Not Implemented Here):**
- Support manual refund recording (partial and full refunds), payment reversals, and cheque `PENDING -> COMPLETED / BOUNCED` workflows.
- Transition linked `receipts.status` (`ACTIVE -> VOID` with mandatory `void_reason`, `voided_by`, `voided_at` per `erp_protect_receipt_immutability`) atomically alongside payment reversal or post-clearance cheque bounce without modifying `receipt_no`, `total_amount`, `allocation_snapshot`, `payment_snapshot`, or `branding_snapshot`.
- Append compensating `student_fee_ledger` entries (`REFUND`, `REVERSAL`), update invoice balances (`fee_invoices`), and enforce `student_advance_credits` refund reservation guards (`utilized + refunded + reversed <= original_amount`).
- Existing Step `9E` endpoints (`current_status.refund_status`, `current_status.reversal_refund_details`, `status_presentation`, and `VOID` receipt logo retention) are already structurally ready to reflect Step `9F` transitions safely.

**Unresolved Decisions / Risks:**
- Approval required for Migration `020` (`show_website`) promotion and admin settings integration (`SchoolSettingsService` / `SchoolBrandingService` / Desktop Step `13`).
- `GET /receipts` substring `student_code`/`admission_no` filtering relies on `LIKE '%...%'` inside `EXISTS`; high-volume tuning (e.g., trigram index) remains deferred alongside live benchmarks.
- Live PostgreSQL validation across Steps `9D.7H` and `9E.2`–`9E.5` remains deferred until environment availability and owner approval.
