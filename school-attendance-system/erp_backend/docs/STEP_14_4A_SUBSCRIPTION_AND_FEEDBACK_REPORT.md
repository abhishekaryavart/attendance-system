# IndicPro ERP — Step 14.4A ERP Subscription Management & UI Feedback Fix Report

**Status:** IMPLEMENTED & OFFLINE/MOCK VERIFIED — LIVE VPS STAGING DEPLOYMENT & LIVE `ES5-1002` WALKTHROUGH PENDING USER DEPLOY  
**Scope:** Subscription edit/duplicate protection, school timezone (`Asia/Kolkata`) validity handling, Teacher Admin sidebar module visibility, and reusable Platform Console toast/confirm feedback.

---

## 1. Root Causes Identified

1. **Future `starts_at` Blocking Active Subscriptions (`Asia/Kolkata` vs UTC):**
   - `erp_platform.html` appended hardcoded `'T00:00:00Z'` to local `<input type="date">` values (`YYYY-MM-DD`). For an Indian school (`Asia/Kolkata`, `UTC+05:30`), selecting today's local date between `00:00` and `05:30` IST (or interpreting naive dates as UTC) produced a UTC `starts_at` in the future, so `entitlement_service.py` evaluated the `ACTIVE` subscription as `NOT_STARTED` (`is_valid: false`).
   - Additionally, `erp_platform.html` displayed raw DB `status` (`ACTIVE`) and UTC timestamps without distinguishing effective state (`ACTIVE`, `NOT YET STARTED`, `GRACE PERIOD`, `EXPIRED`).
2. **Duplicate Subscription Error & Missing Edit UI (`uq_school_active_subscription_scope`):**
   - `erp_platform.html` only offered an `Add Subscription` POST form with no `Edit / Manage` button or in-flight request lock, and `SubscriptionRepository.update_subscription()` / `SubscriptionService.update_subscription()` could not edit `starts_at`, `plan_code`, `plan_name`, `billing_cycle`, `amount`, or `grace_days`.
   - `pool.py`'s `sanitize_db_error()` surfaced raw PostgreSQL constraint names `(uq_school_active_subscription_scope)` in API error text.
3. **Teacher Admin Sidebar ERP Modules Missing:**
   - Primary cause: `NOT_STARTED` ERP subscription (`is_valid: false`) hid the `School ERP` sidebar block (`show_erp_school_nav = False`).
   - Secondary gaps: `ERPApiClient.fetch_effective_access()` returned `None` early whenever `erp_jwt` was absent even if `admin_jwt` could re-exchange cleanly, `/erp/workspace` did not force-refresh `effective-access`, and platform subscription/module updates did not clear cached desktop access.
4. **Missing Reusable Notifications & Confirmations:**
   - `desktop_app/static/js/main.js` lacked a reusable toast stack (`success` green / `error` red / `warning` orange / `info` blue) and confirmation modal, and technical constraint strings were not sanitized client-side.

---

## 2. Files Changed & Fixes Implemented

### Backend (`erp_backend`)
- Created [timezone.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/utils/timezone.py): `resolve_school_tz()` (`Asia/Kolkata` default with `UTC+05:30` fallback on minimal Windows hosts), `parse_school_datetime()` (converts calendar `YYYY-MM-DD` and naive ISO dates using school timezone to UTC `00:00:00`/`23:59:59`), `format_local_iso()`, and `evaluate_subscription_validity()` distinguishing `ACTIVE`, `NOT YET STARTED`, `GRACE PERIOD`, and `EXPIRED`.
- Updated [config.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/config.py) & [__init__.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/__init__.py): Added `ERP_DEFAULT_SCHOOL_TIMEZONE` (`Asia/Kolkata`) and wired it to `SubscriptionService` and `EntitlementService`.
- Updated [pool.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/database/pool.py): Removed raw constraint identifier leaks from `sanitize_db_error()` and mapped `uq_school_active_subscription_scope` to a safe conflict message (preserving the PostgreSQL constraint intact).
- Updated [subscription_repository.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/repositories/subscription_repository.py) & [subscription_service.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/subscription_service.py):
  - Pre-checks `get_live_for_scope` before `INSERT`/`PATCH` activation (`DUPLICATE_ACTIVE_SUBSCRIPTION`, HTTP `409`), keeping `ATTENDANCE` and `ERP` scopes independent.
  - Extended `update_subscription()` to edit `starts_at`, `ends_at`, `grace_days`, `grace_ends_at`, `plan_code`, `plan_name`, `status`, `grace_policy`, `billing_cycle`, `amount`, `auto_renew`, and `notes`.
  - Serializes `timezone`, `starts_at_local`, `ends_at_local`, `grace_ends_at_local`, `effective_state`, and `is_currently_valid`.
- Updated [entitlement_service.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/entitlement_service.py): Shares `evaluate_subscription_validity()` and emits `effective_state_label` and school-local timestamps while preserving existing keys.

### Desktop (`desktop_app`)
- Updated [erp_client.py](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/erp_client.py): Added `sanitize_client_error_message()`, `invalidate_access_cache()`, and `admin_jwt` recovery inside `fetch_effective_access()`.
- Updated [erp_routes.py](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/erp_routes.py): Sanitized proxy error responses, forced access refresh on `/erp/workspace`, added `POST /api/desktop/erp/effective-access/refresh`, and invalidated `erp_access` cache after platform subscription/module/feature writes.
- Updated [main.js](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/static/js/main.js): Added reusable `window.showToast` (Green success 4s auto-dismiss, Red error, Orange warning, Blue info, manual `×` close), `window.showConfirmDialog`, `window.sanitizeUiErrorMessage`, and non-intrusive wrapping of existing `show*Alert`/`show*Banner` functions.
- Updated [erp_platform.html](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/templates/erp_platform.html): Added `Edit / Manage` subscription workflow, `Asia/Kolkata` default local date picking and display, distinct `ACTIVE` / `NOT YET STARTED` / `GRACE PERIOD` / `EXPIRED` badges with future-start warning callout, duplicate active-scope guard, in-flight button/checkbox lock, confirmation dialogs before disabling/cancelling, and toast feedback.
- Created targeted tests: [test_step14_4a_subscription_timezone.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/tests/test_step14_4a_subscription_timezone.py) and [test_step14_4a_platform_and_sidebar.py](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/tests/test_step14_4a_platform_and_sidebar.py).

---

## 3. Actual Verification Results (Offline / Mocked vs Live Pending)

| Check | Mode | Result | Notes |
|---|---|---|---|
| Python `compileall` (`erp_backend/app`, `desktop_app/erp_client.py`, `erp_routes.py`, `main.py`) | Offline static | **PASS** | Exit code `0` under Python `3.12` & `3.14` |
| `node --check` (`main.js` & `erp_platform.html` inline script) | Offline static | **PASS** | Exit code `0` (`rc: 0`, `1` inline script block) |
| Backend targeted tests (`test_db_pool.py`, `test_step14_4a_subscription_timezone.py`) | Mocked unit / Offline | **4 PASSED, 4 SKIPPED** | `4` live DB pool tests skipped; verified IST `02:20` date-to-UTC (`2026-12-10` -> `2026-12-09T18:30:00Z`), independent `ERP`/`ATTENDANCE` scopes, edit, duplicate block, `NOT YET STARTED`/`ACTIVE`/`GRACE PERIOD`/`EXPIRED` states, error masking |
| Desktop targeted tests (`test_step14_4a_platform_and_sidebar.py`, `test_step13a2_desktop_core.py`, `test_step13a6_desktop_hardening.py`) | Mocked HTTP (`--noconftest -p no:cacheprovider`) | **19 PASSED** | Verified `ES5-1002` `TEACHER_ADMIN` login + sidebar ERP modules + legacy `Teachers Directory` intact, `PATCH` edit proxy, `uq_school_active_subscription_scope` sanitization, toast/edit markup |
| Preserved deferred backend cache (`erp_backend/.pytest_cache/v/cache/lastfailed`) | Offline check | **PASS** | `29` entries intact |
| Live VPS staging deploy & live `ES5-1002` WebView2 walkthrough | Live online | **PENDING / NOT EXECUTED** | Blocked until changes are approved/deployed to staging VPS (`118.139.164.30`) and tested live |

---

## 4. Remaining / Pending Issues

1. **Live VPS Deployment & Verification Pending:** Neither `erp_backend` nor `desktop_app` was deployed to the VPS or packaged into EXE/APK per Step 14.4A constraints.
2. **Existing Staging Subscription on `ES5-1002`:** Any `ERP` subscription previously stored on staging `erp_test_db` with a UTC future `starts_at` must be edited via the new **Edit / Manage** button in `/erp/platform` once deployed (after which Teacher Admin re-login or `/erp/workspace` will display the enabled ERP sidebar modules).
3. **Deferred Tests:** Full cross-module regression tests and global non-Platform notification rollouts remain deferred to the final validation phase.
