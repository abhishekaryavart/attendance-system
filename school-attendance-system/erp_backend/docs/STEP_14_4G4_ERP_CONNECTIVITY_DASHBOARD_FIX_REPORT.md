# IndicPro ERP — Step 14.4G.4 Connectivity, Dashboard & Billing Period Fix Report

**Date:** 2026-12-16  
**Verification Scope:** Offline source verification + simulated DB/HTTP/Node.js regression suites (no VPS deployment, no Git push, no live DB execution, no EXE/APK build).

---

## 1. Connectivity & Dashboard (`/api/erp/school/dashboard`) Fixes

1. **Error A — Incorrect ERP URL Fallback (`desktop_app/config.py`)**
   - Removed the hardcoded `'http://118.139.164.30:5001'` fallback.
   - `DesktopConfig.get_erp_api_url()` now respects explicit `INDICPRO_ERP_API_URL` > `ERP_API_BASE_URL` overrides, defaults to `http://127.0.0.1:15001` (`DEFAULT_STAGING_ERP_API_URL`) in staging/development, and fails closed (`ERP_URL_NOT_CONFIGURED` / `HTTPS_REQUIRED_IN_PRODUCTION`) in `production` unless an explicit `https://` endpoint is configured.

2. **Error B — Connection Refused (`WinError 10061`) Recovery & Launchers**
   - Added centralized `ERPApiClient._format_connection_error()` (`desktop_app/erp_client.py`) returning structured `ERP_BACKEND_UNAVAILABLE` / `ERP_REQUEST_TIMEOUT` guidance without raw socket tracebacks.
   - Added non-destructive `ERPApiClient.reconnect_school_erp()` and CSRF/role-protected `POST /api/desktop/erp/reconnect` (`desktop_app/erp_routes.py`), plus **Reconnect ERP** buttons in `dashboard.html` and `erp_workspace.html` while keeping Staff Attendance operational.
   - Added non-fatal ERP startup probe in `desktop_app/main.py` and reusable staging launchers [start_staging_desktop.ps1](file:///E:/school%20attendance%20app/school-attendance-system/start_staging_desktop.ps1) and [start_staging_desktop.bat](file:///E:/school%20attendance%20app/school-attendance-system/start_staging_desktop.bat).

3. **Error C — Dashboard HTTP 500 Root Cause (`erp_backend/app/services/centralized_report_service.py`)**
   - Confirmed exact `TypeError` against real repositories: `CentralizedReportService.get_school_dashboard()` invoked `self._payment_reporting_repo.query_outstanding_fees(cur, school_id=school_id, limit=1, offset=0)` without the 4 keyword-only filter arguments (`academic_year_id`, `class_id`, `student_id`, `overdue_only`), causing `error_handlers.py` to return HTTP `500 INTERNAL_SERVER_ERROR`.
   - Fixed the call in `centralized_report_service.py` and added safe default values (`None` / `False`) to `PaymentReportingRepository.query_outstanding_fees()` (`erp_backend/app/repositories/payment_reporting_repository.py`).

### Read-Only VPS Diagnostic Commands (For Existing Manual Gunicorn Inspection)

```bash
ps -ef | grep -E "gunicorn|5001" | grep -v grep
sudo ss -ltnp | grep 5001
# Replace <PID> with the Gunicorn worker/master PID from ps:
ls -l /proc/<PID>/fd
grep -rn "1fcb8fec09ef4a88ab0e83e2f70dcd53" /home/yogmath/ /var/log/ /tmp/ 2>/dev/null
```

---

## 2. Billing Period Creation Fix (`Step 14.4G.4`)

1. **Root Cause (`Field 'start_date' must be an ISO YYYY-MM-DD date string.`)**
   - `desktop_app/static/js/erp_fee_management.js` (`createBillingPeriod`) previously sent only `{ academic_year_id, period_code, name, period_type: 'MONTHLY', due_date }` without `start_date` or `end_date`.
   - Additionally, `gen_period` in `desktop_app/templates/_erp_fee_management.html` was a free-text `<input>` rather than a dropdown backed by configured billing periods.

2. **Changes Implemented**
   - **Desktop Template (`desktop_app/templates/_erp_fee_management.html`)**:
     - Added Period Type selector (`MONTHLY`, `ANNUAL`, `QUARTERLY`, `HALF_YEARLY`, `EXAM_SPECIFIC`, `CUSTOM`), Month (`01`–`12`) and Year (`bp_year`) selectors, auto-populated read-only Period Code / Display Name / Start Date / End Date fields (editable for non-monthly types), configurable Due Date (`bp_due`), and session date-window hint (`#bp_bounds_hint`).
     - Converted `gen_period` from `<input>` to `<select id="gen_period">` bound to `#gen_ay` and `#gen_due`.
   - **Desktop JS (`desktop_app/static/js/erp_fee_management.js`)**:
     - Added UTC-safe month/year calculation (`_computeMonthlyPeriodFields`) producing exact codes, names, start/end dates (including leap-year Feb 29), and default `YYYY-MM-10` due date (e.g., December 2026 -> `2026-12`, `December 2026`, `2026-12-01`, `2026-12-31`, `2026-12-10`).
     - Defaults all setup/generation session dropdowns to the single `ACTIVE` academic session without resetting back to option 0 after creation.
     - Enforces client-side ISO date validation, academic session boundary checks (`start_date..end_date`), duplicate `period_code` checks, and overlapping active schedule checks; disables submit button during POST; refreshes billing periods list (`#bp-list`) and Generate Fee Bills dropdown (`#gen_period`) on success; passes `billing_period_id` + `billing_period` in invoice preview.
   - **Backend Validation (`erp_backend/app/services/fee_configuration_service.py`)**:
     - Added explicit service-layer checks inside `FeeConfigurationService.create_billing_period()` for session boundaries (`DATES_OUT_OF_SESSION`, HTTP 400), duplicate `period_code` within an academic session (`DUPLICATE_BILLING_PERIOD`, HTTP 409), and overlapping active schedule windows (`BILLING_PERIOD_OVERLAP`, HTTP 409), matching `017_billing_and_fee_extensions.sql` trigger rules while preserving all DB constraints and tenant isolation.

---

## 3. Regression Verification Results

- **Compile & JS Syntax Check:**
  - `.venv312\Scripts\python.exe -m compileall -q desktop_app erp_backend\app run_desktop.py` -> **PASS**
  - `node --check desktop_app/static/js/erp_fee_management.js` -> **PASS**
- **Desktop Focused Suite (`desktop_app/tests`):**
  - Command: `.venv312\Scripts\python.exe -m pytest --noconftest -p no:cacheprovider desktop_app\tests\test_step14_4g4_billing_periods.py desktop_app\tests\test_step14_4g4_connectivity_and_dashboard.py desktop_app\tests\test_step14_4g_fee_mgmt_and_cache.py -v`
  - Result: **17 passed** in 1.82s (includes Flask HTML rendering check, proxy forwarding, mocked HTTP reconnect & URL config tests, and Node.js DOM-mocked execution of `erp_fee_management.js`).
- **Backend Focused Suite (`erp_backend/tests`):**
  - Command: `.venv\Scripts\python.exe -m pytest -p no:cacheprovider tests\test_step14_4g4_billing_periods.py tests\test_step14_4g4_dashboard_audit.py tests\test_step12_communication_reports_dashboard.py -k "not configured_online" -v`
  - Result: **8 passed, 1 deselected** (`test_step12_live_postgres_views_and_notices_configured_online`) in 3.32s (simulated non-nested fake DB repositories + real service/API routing).
- **Deferred Live Validation Baseline Preserved:** `erp_backend/.pytest_cache/v/cache/lastfailed` count = **29** (unchanged).
