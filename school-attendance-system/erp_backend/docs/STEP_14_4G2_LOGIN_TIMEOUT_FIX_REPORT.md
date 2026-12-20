# IndicPro ERP — Step 14.4G.2 Login Timeout Diagnosis & Fix Report

**Status:** **COMPLETE (OFFLINE / MOCKED / THREADED REGRESSION VERIFIED)** — Ready for local desktop testing against staging tunnel (`http://127.0.0.1:15001`). No push, VPS deployment, database change, or EXE/APK build executed.

---

## 1. Confirmed Root Causes

1. **Synchronous Blocking Stage 1 Cache Preload at Login (`main.py:194`, `erp_client.py:858`) + Duplicate `effective-access` Call:**
   - **Before Step 14.4G:** `POST /login` executed legacy login, `/api/erp/auth/exchange`, `/api/erp/school/effective-access`, and `/api/erp/ready` before redirecting cleanly.
   - **After Step 14.4G:** Both `POST /login` ([main.py](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/main.py#L191-L199)) and `login_cashier()` ([erp_client.py](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/erp_client.py#L855-L865)) called `preload_central_cache(force=True)`, which:
     1) Re-fetched `GET /api/erp/school/effective-access` redundantly because the just-fetched access dictionary was not passed into `preload_central_cache()`.
     2) Ran `ERPCentralCache.preload_essential()` **synchronously on the login HTTP thread**, making up to 7 sequential blocking endpoints (plus pagination pages) with `(3.0, 15.0)`s timeouts before returning HTTP 302.
     3) Immediately launched Stage 2 directory pagination (`/students`, `/guardians`, `/guardians/links`, `/billing/fee-structures`) concurrently with the browser's immediate redirect to `/dashboard` (`GET /api/erp/school/dashboard`) or `/erp/workspace` (which also repeated `fetch_effective_access(force=True)`), contending over the 1-CPU VPS (`1 worker, 2 threads`, DB pool `max=2`) behind SSH tunnel `127.0.0.1:15001`.
2. **Older Staging Backend Compatibility (`/api/erp/guardians/links`) & False Global `offline_mode`:**
   - Because Step 14.4G backend changes are not yet deployed on staging, `GET /api/erp/guardians/links` hits `@guardians_bp.route("/<guardian_id>")` and fails UUID validation with `400` (`404`/`500` on older builds).
   - Previously, a single optional endpoint error or timeout in `preload_essential()` (`report-branding`, `billing-periods`, etc.) or Stage 2 (`fee-structures`, `guardians/links`) set `bucket["offline_mode"] = True` and `stage1_ready = False`, triggering repeated synchronous Stage 1 retries on page renders and causing `erp_fee_management.js` to show the unavailable/offline banner even when `/api/erp/ready` returned `200` in `0.174s`.
3. **Lock Audit & Missing Timing Diagnostics:**
   - Verified `ERPCentralCache._lock` is `threading.RLock()` (no reentrant mutex deadlock in `get_master_bundle -> get_status`), while synchronous Stage 1 single-flight waits (`15s`) amplified blocking under slow responses.
   - Added sanitized `[ERP_RUNTIME]` base URL logs and `[ERP_TIMING]` endpoint latency logs (stripping query params, credentials, and tokens).

---

## 2. Files Modified & Fix Applied

- [config.py](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/config.py#L131-L139): Added bounded `ERP_PRELOAD_READ_TIMEOUT = 6.0` (kept existing connect/read limits intact rather than raising timeouts) and `ERP_PRELOAD_STAGE2_DELAY_SECONDS = 1.5` pacing before heavy background directory pagination.
- [erp_cache.py](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/erp_cache.py#L365-L785):
  - Bounded preload read timeout to `min(ERP_READ_TIMEOUT, ERP_PRELOAD_READ_TIMEOUT)`.
  - Added `preload_progressive_background()` so login triggers Stage 1 -> settle pause -> Stage 2 asynchronously without blocking authentication.
  - Updated `_fetch_paginated()`, `preload_essential()`, and `preload_directory_background()` to handle `400`/`404`/`405`/`501`/`403` and single optional sub-endpoint failures gracefully via `unsupported_endpoints` & `category_errors`, reserving `offline_mode = True` only when zero preload calls succeed and transport/`5xx` failures occur. Preserved fail-closed `401` handling.
- [erp_client.py](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/erp_client.py#L36-L70):
  - Added `_sanitize_url_for_log()` and `log_erp_timing()` (`indicpro.erp` logger) inside `_raw_http()`.
  - Updated `preload_central_cache()` with `async_stage1` support and reuse of passed `access` envelope without duplicate `/effective-access` calls; updated `login_cashier()` accordingly.
- [main.py](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/main.py#L150-L200) & [erp_routes.py](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/erp_routes.py#L250-L258):
  - Logged sanitized runtime `legacy_base` & `erp_base` at startup and login; switched `/login` and `_fee_management_context()` to non-blocking `async_stage1=True`; switched `erp_workspace()` to cached `fetch_effective_access()`.
- [test_step14_4g2_login_timeout_fix.py](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/tests/test_step14_4g2_login_timeout_fix.py): Added focused offline regression tests for non-blocking slow cache at login, duplicate `/effective-access` removal, older staging backend `400/404/500/503` degradation, fail-closed `401` + full outage handling, and sanitized `[ERP_TIMING]` / `[ERP_RUNTIME]` logs.

---

## 3. Verification Results (Post-Final-Edit)

- **Focused Desktop & Step 14.4G.2 Regression Suite** (`.venv312\Scripts\python.exe -m pytest --noconftest -p no:cacheprovider ...`):
  - `test_step14_4g2_login_timeout_fix.py`: **4 passed**
  - Existing desktop suites (`13A.2`, `13A.3`, `13A.4`, `13A.5`, `13A.6`, `14.4A`, `14.4D`, `14.4F.3`, `14.4G/G.1`): **47 passed**
  - **Total:** **51 passed, 0 failed, 0 skipped** in 4.72s (mocked HTTP / Flask test client; live VPS tunnel test not run from sandbox).
- **`compileall`:** Passed (exit `0`).
- **Deferred Backend Validation State:** `lastfailed_count= 29` preserved intact in `erp_backend/.pytest_cache/v/cache/lastfailed`.
