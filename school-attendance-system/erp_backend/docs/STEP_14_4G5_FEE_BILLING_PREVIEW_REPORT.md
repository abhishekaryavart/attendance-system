# IndicPro ERP — Step 14.4G.5 Fee Bill Generation & Student Selection Report

**Date:** 2026-12-16  
**Verification Scope:** Offline source verification + simulated DB/HTTP/Node.js regression tests (no VPS deployment, no Git push, no live DB modification, no EXE/APK build).

---

## 1. Confirmed Root Causes

1. **`"Pick a student first for individual bill generation."`**
   - `quickSearchPicker()` in `desktop_app/static/js/erp_fee_management.js` did not store fetched students in `state.pickerStudentsById` or `state.lastSearchResults.students` and had no `/api/desktop/erp/students` fallback when central RAM cache returned zero rows.
   - `pickGenStudent(sid)` looked up `state.lastSearchResults.students`, leaving the visible input unchanged, and `previewInvoiceGen()` could not resolve an exact typed student code (`ES5-1002-S-0001`) when clicked directly without picking the dropdown.
2. **`"due_date cannot precede issue_date."`**
   - The Generate Fee Bills form had no `Issue Date` field (`issue_date` defaulted server-side to `today`), while billing periods with past due dates (e.g., `2026-12-10` when `today` is `2026-12-16`) prefilled `gen_due` < `today`, violating `due_date >= issue_date` (`fee_invoices.chk_invoice_dates`).
3. **`"Bill preview fails even after selecting the student and changing the due date."`**
   - **Missing School Billing Policy UI/Setup:** `desktop_app` had no UI calling `GET/PUT /api/desktop/erp/billing/policy`, causing `InvoiceService` to fail with `BILLING_POLICY_NOT_CONFIGURED` on new schools (e.g., `ES5-1002`).
   - **One-Time Admission Fee & Proration Guard (`erp_backend/app/services/invoice_service.py`):**
     - `ONE_TIME` charges previously passed through `compute_mid_session_amount()`, which could day-prorate or skip a new student's admission fee under `PRORATE_BY_DAYS` / `NEXT_PERIOD`.
     - Added explicit duplicate-admission guards across promoted enrollments (`promoted_from_enrollment_id IS NOT NULL`) and existing active `ADMISSION` one-time items across sessions.

---

## 2. Implemented Corrections

- **Desktop Template ([_erp_fee_management.html](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/templates/_erp_fee_management.html#L168-L214)):**
  - Added **School Billing Policy** panel (`#pol_form`) using `GET/PUT /api/desktop/erp/billing/policy`.
  - Added `#gen_stu_selected_badge`, `Issue Date` (`#gen_issue`), `Due Date` (`#gen_due`), and `#gen_date_hint` explaining previous-month / post-due date handling cleanly.
- **Desktop JS ([erp_fee_management.js](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/static/js/erp_fee_management.js)):**
  - Upgraded `quickSearchPicker()` with central RAM cache lookup + `/api/desktop/erp/students?search=...` fallback, caching matched students in `state.pickerStudentsById` / `state.lastSearchResults.students`, clearing stale student UUIDs on input edit, and resolving exact typed codes in `previewInvoiceGen()`.
  - Added `localTodayIso()`, honest `issue_date` tracking (`#gen_issue`), automatic `max(period.due_date, issue_date)` defaulting without backdating `issue_date`, and explicit `due_date >= issue_date` validation.
  - Added `saveBillingPolicy()` and `ensureBillingPolicyIfMissing()` during `saveGuidedSetup()`.
  - Upgraded `#gen-preview-box` (`_renderInvoicePreviewBox`) to render student, session, class, line-item fee heads, concessions, due date, total, previous dues, and separate existing advance balance (`INR 500.00`), plus clear skipped/error reasons.
- **Backend Service ([invoice_service.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/invoice_service.py)):**
  - Exempted `is_one_time_charge` lines from mid-session day proration/deferral while keeping recurring fees governed by `school_billing_policies`.
  - Strengthened cross-session/promotion admission fee deduplication (`active_admission_one_time_students` and `promoted_from_enrollment_id` check).
  - Enriched preview candidate output with `academic_year_code`, `class_code`, `class_name`, `available_advance`, and readable skip messages.

---

## 3. Verification Results

- **Compile & JS Syntax:**
  - `.venv312\Scripts\python.exe -m compileall -q desktop_app erp_backend\app run_desktop.py` -> **PASS**
  - `node --check desktop_app/static/js/erp_fee_management.js` -> **PASS**
- **Backend Focused Suite (`erp_backend/tests`):**
  - `.venv\Scripts\python.exe -m pytest -p no:cacheprovider tests\test_step14_4g5_invoice_preview_generation.py tests\test_step14_4g4_billing_periods.py tests\test_step14_4g4_dashboard_audit.py tests\test_step12_communication_reports_dashboard.py -k "not configured_online" -v` -> **10 passed, 1 deselected** (`5.20s`).
  - Verified `ES5-1002-S-0001` (`2026-27`, `CLASS1`): `ADMISSION` (`INR 1500.00`) + `TUITION` (`INR 1200.00`) = `INR 2700.00` total, `available_advance: "500.00"` untouched for separate utilization, duplicate prevention on replay/next month/promotion, non-proration of admission fee under `PRORATE_BY_DAYS`, and strict `due_date >= issue_date` enforcement.
- **Desktop Focused Suite (`desktop_app/tests`):**
  - `.venv312\Scripts\python.exe -m pytest --noconftest -p no:cacheprovider desktop_app\tests\test_step14_4g5_fee_billing_preview.py desktop_app\tests\test_step14_4g4_billing_periods.py desktop_app\tests\test_step14_4g4_connectivity_and_dashboard.py desktop_app\tests\test_step14_4g_fee_mgmt_and_cache.py desktop_app\tests\test_step13a4_fee_payment.py -q` -> **24 passed** (`3.17s`), including Node.js DOM execution of student picker fallback, `2026-12` date handling, and `INR 2700.00` + `INR 500.00` preview rendering.
- **Deferred Live Baseline Preserved:** `erp_backend/.pytest_cache/v/cache/lastfailed` count = **29** (unchanged).
