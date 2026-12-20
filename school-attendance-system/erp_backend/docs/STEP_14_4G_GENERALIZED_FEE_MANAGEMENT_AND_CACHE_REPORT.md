# Step 14.4G — Generalized School Fee Management & Central Desktop Data Cache Report

**Date:** 2026-12-10  
**Scope:** IndicPro School ERP Phase 1 — Unified Desktop Fee UI, Central Session Cache & Search Contracts  
**Status:** IMPLEMENTED — OFFLINE VERIFIED — LIVE POSTGRESQL / HARDWARE STAGING PENDING

---

## 1. Existing Issues & Confirmed Root Causes

Auditing the prior `desktop_app/templates/erp_billing.html`, `desktop_app/templates/erp_payments.html`, and ERP backend services confirmed the following bugs and limitations:

1. **Invalid Pagination Limits (`limit=200`):** Both `erp_billing.html` and `erp_payments.html` requested `/api/desktop/erp/students?limit=200` (`erp_academics.html` also used `limit=200`), violating backend `ERP_API_MAX_LIMIT = 100`.
2. **Broken Fee Setup Contracts:** `erp_billing.html` omitted required `structure_code`, used invalid `MISC`/`EXAM_WISE` enums (backend requires `OTHER`/`EXAM_SPECIFIC`), sent `assignment_mode`/`custom_amount` instead of `assignment_type`/`override_amount`, sent `category`/`FINANCIAL_AID`/`MERIT` instead of `concession_category`/`SPECIAL`, and sent `billing_period_code`/`preview_token` to invoice generation instead of `billing_period`/`preview_id`+`preview_hash`.
3. **Broken Payment & Settlement Contracts:** `erp_payments.html` pre-checked the manual confirmation box by default, read `data.invoices` on guardian family outstanding instead of `data.students[].invoices`, used `i.id`/`i.outstanding_amount` instead of `i.invoice_id`/`i.remaining_amount`, sent `received_amount`/`guardian_id` to preview instead of `total_amount`/`payer_guardian_id`, leaked forbidden fields (`preview_token`, `manual_payment_confirmed`) into `POST /payments` (strict `ALLOWED_COLLECT_FIELDS`), sent wrong keys to advance utilization (`applications` instead of `allocations`, missing `confirmed_utilization: true`), omitted `allocations` on cheque intake, sent `manual_refund_confirmed` instead of `confirmed_refund_paid`, sent `accounting_correction_confirmed` instead of `confirmed_accounting_reversal`, and sent `opening_cash` without `confirmed: true` on daily closing.
4. **Fragmented Technical UI & Repeated Lookups:** Cashiers had plain student dropdowns without mobile/guardian/admission search, saw raw UUID inputs for advances/refunds/reversals, and every module fetched master dropdown data independently without desktop session caching.

---

## 2. Final Generalized UI Workflow (10 Sections)

Both `/erp/billing` (opening on `setup`) and `/erp/payments` (opening on `collect`) now render the shared 10-section generalized workspace (`desktop_app/templates/_erp_fee_management.html` + `desktop_app/static/js/erp_fee_management.js`) with role-gated sections (`BILL_CAPS` / `PAY_CAPS`), preserving the existing IndicPro theme and hiding raw technical UUIDs:

1. **Fee Dashboard (`dashboard`):** Today's gross/net collections, receipt count, pending cheques, students with dues, recent receipts, cache readiness badge, and quick shortcuts.
2. **Fee Setup & Bills (`setup`):** Guided first-time setup with Academic Session, Class, preset standard heads (`Admission`, `Monthly Tuition`, `Annual`, `Examination`, `Computer`, `Transport` + custom heads, optional toggle, due day), preview before saving, structure Activate/Finalize/Revision workflow, billing periods, and duplicate-safe Single/Bulk bill generation.
3. **Collect Fee (`collect`):** Debounced (`280 ms`, zero per-keystroke API calls) unified Student & Guardian search across Student ID, Admission No, Name, Guardian Name, normalized mobile (`+91`, spaces, `-`), Session, Class, Section, Roll No, and Status; selected student card (photo gated by `files:read`), Individual vs Family/Siblings toggle (`2`, `3`, or more siblings via `guardian_id` — separate groups for shared mobiles), live session/month/head breakdown, quick-select buttons (`All Outstanding`, `Previous Dues Only`, `Current Month Only`, `Custom`, `Auto-Fill Oldest Due First`), excess advance student selection, mode-specific reference/Cheque intake, unchecked-by-default manual confirmation, stale preview invalidation, offline disablement, and manual transaction reconciliation without auto-retry.
4. **Fee History (`history`):** Student-wise (`student_allocated_amount` + combined receipt reference) and school payment history.
5. **Fee Receipts (`receipts`):** Search, Original PDF & Reprint PDF using desktop jsPDF with family multi-sibling breakdown, fee heads, guardian, cashier details, immutable snapshots, and watermarks.
6. **Due Fees (`dues`):** Outstanding student dues with Session/Class filters, PDF/Excel export, and one-click `Collect Fee`.
7. **Discount & Concession (`concessions`):** Unified searchable student picker, student fee overrides (`OPT_IN`, `OVERRIDE`, `EXEMPT`), and concessions (`SCHOLARSHIP`, `SIBLING`, `STAFF_CHILD`, `EXEMPTION`, `SPECIAL`, `GENERAL`) with Admin approval.
8. **Advance Fees (`advance`):** Searchable student picker with friendly credit and unpaid bill dropdowns (`confirmed_utilization: true`).
9. **Refund & Cancellation (`exceptions`):** Payment dropdown for Refund Requests/Approvals/Returns Outside ERP and Admin Payment Reversals, plus Cheque Clearance and Bounce actions.
10. **Daily Collection (`closing`):** Physical cash preview (`opening_cash_amount`, `actual_counted_cash`, variance remarks), Admin approval, and Collection Reports with PDF/Excel export.

---

## 3. Existing Services Reused

- **Backend Services Reused Without Rebuilding Core Accounting:** `FeeConfigurationService`, `ConcessionAssignmentService`, `InvoiceService`, `PaymentService`, `ReceiptService`, `RefundService`, `PaymentReversalService`, `ChequeService`, `PaymentReportingService`, `StudentService`, and `GuardianService`.
- **Desktop Reused Infrastructure:** `ERPApiClient`, `desktop_app/face/memory_cache.py` RAM-only isolation pattern, `ErpDocs` (`erp_documents.js`), `export_helper.js` (jsPDF/AutoTable/SheetJS), Flask server-side sessions, and desktop CSRF enforcement.

---

## 4. Files Changed & Created

- **Created:**
  - `desktop_app/erp_cache.py`
  - `desktop_app/templates/_erp_fee_management.html`
  - `desktop_app/static/js/erp_fee_management.js`
  - `erp_backend/tests/test_step14_4g_guardian_search_and_links.py`
  - `desktop_app/tests/test_step14_4g_fee_mgmt_and_cache.py`
- **Modified (Backend):**
  - `erp_backend/app/repositories/guardian_repository.py` (normalized phone search + `list_links_by_school`)
  - `erp_backend/app/services/guardian_service.py` (`list_guardian_links`)
  - `erp_backend/app/api/guardians.py` (`GET /api/erp/guardians/links`)
  - `erp_backend/app/repositories/student_repository.py` (roll no + guardian name/normalized mobile search + `guardian_id` filter)
  - `erp_backend/app/services/student_service.py` & `erp_backend/app/api/students.py` (`guardian_id` pass-through)
  - `erp_backend/app/repositories/payment_repository.py` & `erp_backend/app/services/payment_service.py` (`hasattr`-guarded fee-head `items` enrichment on outstanding invoices)
- **Modified (Desktop):**
  - `desktop_app/config.py`, `desktop_app/erp_client.py`, `desktop_app/erp_routes.py`, `desktop_app/main.py`
  - `desktop_app/static/js/main.js`, `desktop_app/static/js/erp_documents.js`
  - `desktop_app/templates/erp_billing.html`, `erp_payments.html`, `erp_academics.html`, `erp_exams.html`, `erp_transport.html`

---

## 5. Cache Architecture & Synchronization Policy

- **Storage:** Exclusively process RAM (`ERPCentralCache._buckets`), zero disk/SQLite/cookie/`localStorage` persistence, keyed strictly by `(school_id, user_id, role)`.
- **Preloading:**
  - **Stage 1 (Login-time Essential):** School profile/branding (role-permitted), effective access, payment modes, academic sessions, classes, sections, fee heads, billing periods.
  - **Stage 2 (Background Progressive `limit=100` batches):** Sanitized basic students, guardians, active student–guardian links, and fee structures — stripping sensitive medical/PEN/APAAR/Aadhaar/document/photo fields when unauthorized (`files:read`).
- **Sync, Dedup & Invalidation:** Single-flight deduplication locks prevent duplicate concurrent loads; default TTL is `300s` (`INDICPRO_ERP_CACHE_TTL_SECONDS`); bounded `limit<=100` API fallback triggers when cache is incomplete; manual Refresh (`POST /api/desktop/erp/cache/refresh`); targeted invalidation fires automatically on successful desktop writes (`academics`, `students`, `guardians`, `fee_config`, `access`); full wipe runs on `/logout`, `/api/desktop/erp/auth/logout-all`, and platform entitlement changes.

---

## 6. Financial Safety Verification

- Live backend calls always execute on student/guardian selection, outstanding lookup, payment preview, confirmation, advance utilization, refunds, reversals, cheques, and closing.
- Offline / `503` responses display the offline banner and disable `#cf_confirm_btn`.
- Manual confirmation checkbox starts unchecked (`false`) and resets after completion; changing mode, allocations, student selection, or received amount immediately clears `state.preview`; network errors surface manual transaction reconciliation while retaining `Idempotency-Key` without auto-retrying financial writes.

---

## 7. Performance Measurements (Synthetic 255 Students + 150 Guardians)

Measured inside `test_central_cache_preload_255_students_search_normalization_and_benchmarks`:
- **Initial Preload Request Count (Stage 1 + Stage 2 bounded `limit=100` pages):** `12` HTTP `GET` requests total (`sessions`, `classes`, `sections`, `fee_heads`, `billing_periods`, `fee_structures`, `3` student pages, `2` guardian pages, `1` links page).
- **Repeated Search Request Count (10 searches across ID/admission/name/normalized mobile/status/class/master/status):** `0` backend requests (`100%` served from RAM cache).
- **Estimated Cache RAM Footprint:** `179,566` bytes (~`175.4 KB`) JSON-serialized master footprint for `255` students + `150` guardians.

---

## 8. Test Results Summary (After Final Edits)

| Suite / Check | Scope | Result | Environment |
| --- | --- | --- | --- |
| `compileall` & `node --check` | Backend Python + `main.js`, `erp_documents.js`, `erp_fee_management.js` | **PASS** (exit `0`) | Static |
| Desktop Step `14.4G` + Core/Hardening/Parity/Fee/Camera (`13A.2`, `13A.4`, `13A.6`, `14.4A`, `14.4D`, `14.4F*`, `14.4G`) | `41` tests incl. Node VM end-to-end UI + attendance (`FaceMemoryCache`) + benchmarks | **41 PASSED, 0 FAILED** | Mocked HTTP / Node VM (`.venv312`) |
| Backend Step `14.4F` + `14.4G` Contracts | `14` tests (`guardian_repository`, `student_repository`, `guardian_service`, `guardians/links`, `payment_service`, `14.4F/2`) | **14 PASSED, 0 FAILED** | Mocked DB / Flask (`Python 3.14.6`) |
| Step `13A.5` Exams & Transport (`test_step13a5_exam_transport.py`) | `5` tests verifying cache-reuse edits didn't regress Exams/Transport | **5 PASSED, 0 FAILED** | Mocked HTTP (`.venv312`) |
| Step `13A.3` (`test_step13a3_academic_student_comm.py`) | `5` tests (`erp_academics` cache-reuse passes; `erp_students` has pre-existing heading text change from prior Step `14.4F`) | **4 PASSED, 1 pre-existing FAIL** | Mocked HTTP (`.venv312`) |
| Deferred Live Cache | `erp_backend/.pytest_cache/v/cache/lastfailed` | **29 preserved** | Live DB pending |

---

## 9. Remaining Limitations & Required Backend Redeployment

- **Pending Manual & Live Validation:** End-to-end live PostgreSQL staging verification on school `ES5-1002`, real SQL query execution for normalized `regexp_replace` phone search & `GET /api/erp/guardians/links`, physical desktop WebView2 interaction & receipt PDF visual inspection, plus the `29` preserved deferred PostgreSQL tests remain pending live execution.
- **Required Backend Redeployment Changes:** Backend redeployment (alongside desktop restart) is **required** before using the new Step 14.4G backend read enhancements in staging/production:
  1. `GET /api/erp/guardians/links` (`guardians.py`, `guardian_service.py`, `guardian_repository.py`) for zero-N+1 guardian-link cache preloading.
  2. Normalized phone / guardian / roll number search SQL in `guardian_repository.py` and `student_repository.py` (`+ optional guardian_id` parameter in `student_service.py` / `students.py`).
  3. Fee-head `items` attachment in `payment_repository.py` / `payment_service.py` (`list_invoice_items_by_invoice_ids`).
  - No database migrations or schema changes were added or required (`001–019` frozen, `020–021` untouched).
