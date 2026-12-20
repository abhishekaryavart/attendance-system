# IndicPro ERP — Step 14.4G.3 Dashboard Internal Server Error Report

**Status:** **DESKTOP TELEMETRY & STAGING HARDENING COMPLETE (OFFLINE VERIFIED) — REMOTE STAGING BACKEND INVESTIGATION REQUIRED**  
No GitHub push, VPS deployment, database change, or EXE/APK build executed.

---

## 1. Error Origin & Trace

- **UI Banner Source:** Rendered by [dashboard.html](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/templates/dashboard.html#L378-L388):
  `ERP Dashboard Status ({{ erp_dashboard_error.get('code') }}): {{ erp_dashboard_error.get('message') }}`
- **Desktop Request Flow (`main.py:346-360` & `erp_client.py`):**
  - During `TEACHER_ADMIN` login (`POST /login` -> `302` -> `GET /` `dashboard()`), `erp_dashboard_error` is populated **only** from one of two remote ERP API calls:
    1. `GET /api/erp/school/dashboard` ([main.py](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/main.py#L351)), OR
    2. `POST /api/erp/auth/exchange` failure stored in `session["erp_last_error"]` ([erp_client.py](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/erp_client.py#L818-L824)).
- **Origin of `INTERNAL_SERVER_ERROR` / `"An internal server error occurred."`:**
  - Local `desktop_app` never generates `INTERNAL_SERVER_ERROR` or `"An internal server error occurred."`.
  - Searching the entire workspace confirms those exact strings come exclusively from the **remote ERP backend** unhandled exception handler in [error_handlers.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/middleware/error_handlers.py#L71-L78):
    `code="INTERNAL_SERVER_ERROR"`, `message="An internal server error occurred."`, HTTP `500`, paired with `request_id` from [responses.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/utils/responses.py#L32-L45).
- **Step 14.4G.2 Audit Result:**
  - Verified function arguments (`preload_central_cache`, `preload_progressive_background`), `requests.Session` thread isolation (`threading.local()`), `ERPCentralCache._lock` (`RLock`), and Flask session handling: no local Python `Exception` or HTTP payload bug was introduced by Step 14.4G.2.
  - **Confirmed Desktop Diagnostic Gap Fixed:** `_parse_erp_response()` previously discarded `body.get("request_id")` / `X-Request-ID`, `log_erp_timing()` omitted `code=` and `request_id=`, and Stage 1 preload began immediately (`0s` delay) concurrently with `/dashboard`.

---

## 2. Changes Applied (Diagnostic Preservation + Stage 1 Stagger)

1. **Preserve Error `endpoint` and `request_id` Telemetry (Never Suppressing 500s):**
   - [erp_client.py](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/erp_client.py#L57-L76): Updated `log_erp_timing()` and `_raw_http()` to extract and log sanitized `code=<error_code>` and `request_id=<id>` for all HTTP `>= 400` responses without logging tokens, passwords, or query strings.
   - Updated `_parse_erp_response()`, `exchange_legacy_token()`, and `request()` to preserve `request_id` and sanitized `endpoint` on error envelopes.
   - [dashboard.html](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/templates/dashboard.html#L378-L388): Displays `Endpoint` and `Request ID` under `ERP Dashboard Status` when returned by the backend.
2. **Stagger Background Stage 1 Preload:**
   - [config.py](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/config.py#L135-L143) & [erp_cache.py](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/erp_cache.py#L853-L885): Added `ERP_PRELOAD_STAGE1_DELAY_SECONDS = 0.5` (`0.0` in offline tests) so `GET /api/erp/school/dashboard` executes before background Stage 1 cache loading starts.

---

## 3. Verification Results (Post-Final-Edit)

- **Desktop & Step 14.4G.2/G.3 Suite (10 test files):** **52 passed, 0 failed, 0 skipped** in `5.13s` (mocked HTTP / Flask test client; includes new `test_dashboard_surfaces_remote_internal_server_error_with_endpoint_and_request_id` in [test_step14_4g2_login_timeout_fix.py](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/tests/test_step14_4g2_login_timeout_fix.py)).
- **Backend Dashboard & Step 14.4G Unit Tests (`test_step12_communication_reports_dashboard.py`, `test_step14_4g_guardian_search_and_links.py`):** **9 passed, 1 skipped** (`test_step12_live_postgres_views_and_notices_configured_online` skipped offline without live `TEST_DATABASE_URL`).
- **`compileall`:** Passed (exit `0`).
- **Deferred Validation State:** `lastfailed_count= 29` preserved intact in `erp_backend/.pytest_cache/v/cache/lastfailed`.
- **Actual Staging Runtime Check From Sandbox:** Sandbox network isolation prevented direct loopback reachability to host tunnel `http://127.0.0.1:15001` (`ConnectTimeout` after 2s); remote VPS staging logs (`118.139.164.30`) and staging credentials are outside sandbox access.

---

## 4. Manual Diagnostic Commands (Verify Exact Remote Exception)

1. **Restart the local desktop portal cleanly and inspect console/banner for `Endpoint` & `Request ID`:**
   ```pwsh
   $env:INDICPRO_API_URL = "http://118.139.164.30:5000"
   $env:INDICPRO_ERP_API_URL = "http://127.0.0.1:15001"
   .venv312\Scripts\python.exe desktop_app\main.py
   ```
   After logging in, look for the exact warning line in terminal:
   `[ERP_TIMING] ... status=500 code=INTERNAL_SERVER_ERROR request_id=<REQ_ID>` (and visible on `dashboard.html`).

2. **Test each endpoint individually against the staging tunnel (`http://127.0.0.1:15001`):**
   ```pwsh
   # Readiness (confirm 200)
   curl.exe -sS -i http://127.0.0.1:15001/api/erp/ready

   # Login to legacy to obtain temporary token, then test exchange -> effective-access -> dashboard individually:
   $leg = Invoke-RestMethod -Method Post -Uri "http://118.139.164.30:5000/api/admin/login" -ContentType "application/json" -Body '{"username":"<ADMIN_USER>","password":"<PASSWORD>"}'
   $ex  = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:15001/api/erp/auth/exchange" -ContentType "application/json" -Body (@{legacy_token=$leg.token; session_channel="STANDARD"} | ConvertTo-Json)
   $hdr = @{ Authorization = "Bearer $($ex.data.access_token)" }
   Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:15001/api/erp/school/effective-access" -Headers $hdr
   Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:15001/api/erp/school/dashboard" -Headers $hdr
   ```

3. **Retrieve the exact Python traceback from VPS staging logs (via manual SSH to `118.139.164.30`):**
   ```bash
   sudo journalctl -u indicpro_erp -n 150 --no-pager | grep -A 30 -E "Unhandled server exception|<REQ_ID>"
   ```
