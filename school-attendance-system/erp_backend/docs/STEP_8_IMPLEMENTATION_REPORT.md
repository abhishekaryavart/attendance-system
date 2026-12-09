# Step 8 & Step 8H Implementation Report — Fee Structure, Billing & Client Document-Data (`erp_db` + `erp_backend`)

> **Date:** 2026-12-03  
> **Scope:** Step 8 (`Migration 017` + Fee Configuration, Assignments, Concessions, Billing Policies/Periods, Invoice Preview/Generation, Late Fees & Reports) + Step 8H Architecture Correction (`fpdf2` Removal + Lightweight Server / Desktop-First `document-data` API, Test Recovery & Coverage Hardening).  
> **Final Status:** **ACCEPTED AT LOCAL DEVELOPMENT LEVEL (PENDING STEP 9 PAYMENTS)** — `150/150` backend `pytest` tests PASS (`0 FAIL`, `0 SKIPPED`, `0 WARNINGS`), `110/110` DB validation checks PASS (`0 FAIL`, `0 SKIPPED`, `5` tracked historical `PENDING`), `17/17` live `127.0.0.1:5001` HTTP smoke checks PASS (`DROPPED=True`), `7,428/7,428` protected file SHA-256 checks PASS (`0` missing, `0` mismatches), and zero server PDF/font leftovers.

---

## 1. Mandatory Step 8H Architecture Correction (Lightweight Server + Desktop Client)

Per owner policy (**`1 CPU / 2 GB RAM / 40 GB Disk` lightweight server** vs unrestricted feature-rich desktop client in Step 13):

1. **Removed Server-Side PDF Rendering:**
   - Removed [invoice_pdf_service.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/invoice_pdf_service.py), `POST /invoices/<id>/pdf`, `GET /invoices/<id>/pdf`, `fpdf2==2.9.0`, `fonttools==4.69.1` from [requirements.txt](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/requirements.txt) & `.venv`, and all `DejaVuSans*.ttf` server assets.
   - See [DEPENDENCY_AND_RESOURCE_POLICY.md](DEPENDENCY_AND_RESOURCE_POLICY.md) & [PROJECT_RULES.md](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/PROJECT_RULES.md).
2. **Added Authorized Client Document-Data Service:**
   - Created [invoice_document_service.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/invoice_document_service.py) exposing **`GET /api/erp/billing/invoices/<invoice_id>/document-data`**.
   - Returns exact 2-decimal fixed string money values (`Decimal`), authorized school branding metadata & address, student billing profile (`student_code`, `admission_no`, class/section, session), immutable invoice snapshot & concessions separated clearly from live `current_account_summary`, and `presentation_copy_notice` stating client-rendered PDFs are non-tamper-proof presentation copies.
   - Enforces `@require_erp_auth`, school ownership, `billing:invoices:pdf`, `BILLING` module, and `BILLING.PDF_INVOICE` feature gates while excluding all medical PHI and restricted PEN/APAAR identifiers.
   - Writes zero PDF files under `ERP_STORAGE_ROOT` and keeps `fee_invoices.pdf_file_id = NULL` upon issuance (`Migration 017` preserved intact).

---

## 2. Step 8 Components & Failure Recovery Summary

### 2.1 Implemented Backend & Database Components
- **Database (`Migration 017`):** [017_billing_and_fee_extensions.sql](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/migrations/017_billing_and_fee_extensions.sql), [017_billing_and_fee_extensions_rollback.sql](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/rollbacks/017_billing_and_fee_extensions_rollback.sql), [test_11_migration_017.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/tests/test_11_migration_017.py), and [STEP_8A_DB_VALIDATION_REPORT.md](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/STEP_8A_DB_VALIDATION_REPORT.md).
- **Repositories:** [fee_config_repository.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/repositories/fee_config_repository.py), [student_fee_repository.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/repositories/student_fee_repository.py), [invoice_repository.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/repositories/invoice_repository.py).
- **Services:** [billing_math.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/billing_math.py), [fee_configuration_service.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/fee_configuration_service.py), [concession_assignment_service.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/concession_assignment_service.py), [invoice_service.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/invoice_service.py), [late_fee_service.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/late_fee_service.py), [invoice_document_service.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/invoice_document_service.py), [billing_report_service.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/billing_report_service.py).
- **API, RBAC & Readiness:** [billing.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/api/billing.py), [permissions.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/auth/permissions.py), [version.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/version.py) (`erp_db (001-017)`), [migrations.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/database/migrations.py).

### 2.2 Failure Diagnosis & Classification During Test Recovery
During billing test recovery and decomposition, every failure encountered was analyzed and classified accurately:
1. **API Contract Defects (Fixed in Production Code):**
   - `parse_optional_bool_param("is_active")` in `api/billing.py` omitted `(request.args.get(key), key)` across 5 list/report routes (`TypeError` fixed).
   - `GET /api/erp/billing/invoices/<invoice_id>` returned unwrapped serialized dict vs `data={"invoice": row}` used across sibling endpoints (`billing.py` aligned).
2. **Service SQL Defect (Fixed in Production Code):**
   - `BillingReportService._report_concession_summary` initially referenced `fee_concessions.approval_status` instead of the real schema table `student_fee_discounts.status` (`42P01` fixed cleanly).
3. **Test Fixture & Expectation Adjustments (Fixed in Tests Without Weakening Security):**
   - Fixture `step8_env`: Added explicit `confirm_existing_guardian=True` when sharing a parent between siblings; explicitly enabled opt-in `BILLING` module (`seed.sql` defaults `BILLING.default_enabled = FALSE`); used `PATCH /subscriptions/<id>` (`SUSPENDED`) rather than creating a second subscription row; used real Option-A promotion endpoint (`/api/erp/students/promotion/preview` + `execute`) after closing `ay_1`.
   - Test expectations: Aligned error-code strings (`OVERLAPPING_ACTIVE_FEE_STRUCTURE`, `STALE_BILLING_PREVIEW`, `EXPIRED_BILLING_PREVIEW`, `NOT_OVERDUE_YET` [`400`]), explicit `issue_date` vs historical `due_date`, explicit distinction between late fee rule head filter (`rule.fee_head_id`) vs charge head (`late_fee_head_id`), verified `EXEMPT` skip behavior separately from `100%` scholarship `0.00` `PAID` invoice edge case, asserted `CASHIER` statement omits `ledger`, and matched Flask error-handler `500` on simulated rollback failure before inspecting DB row counts (`0` invoices, `0` ledger entries).

---

## 3. Requirement-to-Test Coverage Matrix

Verified across [test_step8_billing_and_fees.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/tests/test_step8_billing_and_fees.py) (`12` targeted tests), [test_11_migration_017.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/tests/test_11_migration_017.py), and `http_smoke_step8h.py` (`17` live checks):

| Step 8 / 8H Requirement | Test Function(s) & Verification Evidence |
| :--- | :--- |
| Fee head customization, deactivation & tenant isolation | `test_fee_head_creation_update_deactivation_and_isolation`, `http_smoke_step8h.py` |
| Fee structure revisions, overlaps, archiving & finalized immutability | `test_fee_structure_revision_lifecycle_and_overlap_protection`, `test_11_migration_017.py`, `http_smoke_step8h.py` |
| Custom non-April academic year periods & mandatory explicit policy | `test_custom_billing_periods_non_april_session_and_explicit_policy` |
| Historical invoice snapshot preserved on structure revision & concession revoke | `test_historical_invoice_preserved_on_revision_and_concession_revoke` |
| Concessions (`FIXED`/`PERCENTAGE`), pending ignore, stacking rules, `SIBLING`/`STAFF_CHILD` | `test_concessions_fixed_percentage_stacking_and_eligibility`, `http_smoke_step8h.py` |
| Student opt-in, overrides, exemptions & NO auto transport/hostel charge | `test_student_overrides_opt_in_exempt_and_no_transport_hostel_autocharge`, `http_smoke_step8h.py` |
| Preview non-mutation, hash tamper, stale/expired preview & `0.00` `PAID` invoice | `test_preview_non_mutation_stale_expiry_and_zero_invoice_paid`, `http_smoke_step8h.py` |
| Single/bulk generation, idempotency replay/conflict, concurrency & rollback | `test_generation_concurrency_idempotency_and_rollback`, `test_11_migration_017.py`, `http_smoke_step8h.py` |
| `ONE_TIME` cross-year guard, promotion dues preservation & pre-payment `VOID` | `test_one_time_fee_promotion_previous_dues_and_void_rules` |
| Late fees (`FIXED`/`PERCENTAGE`/`PER_DAY`), caps, grace, non-compounding, proration, `CLOSED` session | `test_late_fee_modes_caps_duplicates_non_compounding_and_proration`, `http_smoke_step8h.py` |
| Authorized `/document-data`, exact Decimal JSON, no PHI/PEN/APAAR, zero server PDFs, `PDF_INVOICE` gate | `test_invoice_document_data_authorization_precision_privacy_and_no_server_pdf`, `http_smoke_step8h.py` |
| All 7 billing reports, `CASHIER` limits, role denials, disabled `BILLING` & attendance-only block | `test_billing_reports_and_rbac_entitlement_isolation_matrix`, `http_smoke_step8h.py` |

---

## 4. Verification Results & Explicitly Deferred Step 9+ Scope

- **Backend Compilation:** `erp_backend\.venv\Scripts\python.exe -m compileall -q erp_backend\app erp_backend\scripts` -> `0` errors.
- **Full Backend Pytest:** `150 passed in 247.97s` (`0 FAIL`, `0 SKIPPED`, `0 WARNINGS`).
- **Full Database Suite (`run_all_tests.py`):** `PASS=110`, `FAIL=0`, `SKIPPED=0`, `PENDING=5` (`DROPPED=True`).
- **Live HTTP Smoke (`127.0.0.1:5001`):** `17/17` checks PASSED (`0` server PDFs created, scratch DB dropped).
- **Protected Integrity:** `7,428` hashes checked (`0` missing, `0` mismatched), zero leftover scratch DBs/roles/PDFs/font TTFs.
- **Deferred to Step 9 / Step 10 / Step 13 (Not Implemented Here):** Payment collection, cashier shift/mode settlement, multi-invoice family payment allocations, receipts, advance credit utilization, refunds, post-payment adjustments/writeoffs, admit card fee eligibility gate (`ADMIT_CARD_FEE_GATE`), and desktop-side client PDF/XLSX/report rendering (`desktop_app/`).
