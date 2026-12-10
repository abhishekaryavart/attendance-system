# IndicPro ERP — Step 14.4D Desktop ERP Permission & Subscription Management Correction Report

**Status:** IMPLEMENTED & LOCALLY VERIFIED (OFFLINE / MOCKED) — AWAITING APPROVAL FOR STAGING DEPLOYMENT & LIVE DESKTOP WALKTHROUGH  
**Scope:** Synchronized desktop permission matrix, end-to-end Platform Super Admin subscription management, IST (`Asia/Kolkata`) date handling, UI toast feedback, and focused parity/regression verification.

---

## 1. Confirmed Root Causes

1. **Incomplete `ROLE_DESKTOP_PERMISSIONS` Matrix (`desktop_app/erp_client.py`):**
   - `ROLE_DESKTOP_PERMISSIONS` only held a tiny read-only subset (`15` permissions for `TEACHER_ADMIN`, `5` for `TEACHER`, `5` for `CASHIER`), omitting nearly all write/action permissions (`admissions:create`, `admissions:approve`, `students:guardians:read`, `students:guardians:manage`, `students:import:execute`, `students:promotion:execute`, `fees:*:write`, `billing:invoices:generate`, `billing:invoices:void`, `payments:*`, etc.).
   - Consequently `erp_students_view()`, `erp_billing_view()`, and `erp_payments_view()` passed `False` in `stu_caps`, `bill_caps`, and `pay_caps`, hiding New Admission Application, Guardians, Bulk Import, Annual Promotion, Fee Setup, Invoice Generation, Payments, Refunds, Cheques, and Closing actions for `TEACHER_ADMIN` (and Cashier billing/collection/closing actions).
   - Meanwhile, `erp_exams_view()` and `erp_transport_view()` bypassed `ROLE_DESKTOP_PERMISSIONS` with hardcoded booleans (`role == "TEACHER_ADMIN"` / `True`).
2. **Subscription Edit, Date Boundary, Notes Clearing & Duplicate Constraints:**
   - `SubscriptionRepository.update_subscription()` used `notes = COALESCE(%s, notes)` (preventing clearing notes) and originally lacked editable fields (`starts_at`, `plan_code`, `plan_name`, `billing_cycle`, `amount`, `grace_days`, `auto_renew`).
   - `erp_platform.html` lacked inputs for `billing_cycle`, `amount`, `auto_renew`, remaining-validity display, `+30 Days` / `+1 Year` extension shortcuts, `Renew` workflow preserving historical `EXPIRED`/`CANCELLED` rows, and `no-store` cache busting on governance reloads.
   - `pool.py` previously surfaced raw PostgreSQL unique constraint names (`uq_school_active_subscription_scope`).

---

## 2. Files Changed

### Backend (`erp_backend`)
- [timezone.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/utils/timezone.py): `resolve_school_tz()` (`Asia/Kolkata` default + fixed `UTC+05:30` fallback), `parse_school_datetime()`, `format_local_date()`, `format_local_iso()`, `compute_remaining_days()`, and `evaluate_subscription_validity()`.
- [config.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/config.py) & [__init__.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/__init__.py): `ERP_DEFAULT_SCHOOL_TIMEZONE` wired to `SubscriptionService` & `EntitlementService`.
- [pool.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/database/pool.py): Masked internal constraint names (`uq_school_active_subscription_scope` mapped to user-safe conflict message; database constraint preserved intact).
- [subscription_repository.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/repositories/subscription_repository.py): Supports full editable columns (`plan_code`, `plan_name`, `status`, `billing_cycle`, `amount`, `currency`, `starts_at`, `ends_at`, `grace_days`, `grace_ends_at`, `grace_policy`, `auto_renew`, `notes = %s`).
- [subscription_service.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/subscription_service.py) & [entitlement_service.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/entitlement_service.py): School-local date-to-UTC conversion, pre-check duplicate live subscription blocking (`DUPLICATE_ACTIVE_SUBSCRIPTION`), explicit `notes` clearing, `remaining_days` / `grace_remaining_days`, `starts_at_local_date` / `ends_at_local_date`, and `ACTIVE` / `NOT YET STARTED` / `GRACE PERIOD` / `EXPIRED` effective states.

### Desktop (`desktop_app`)
- [erp_client.py](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/erp_client.py): Synchronized `ROLE_DESKTOP_PERMISSIONS` with backend `ROLE_PERMISSIONS` minus `MOBILE_ONLY_DESKTOP_EXCLUDED` (`attendance:student:mark`, `attendance:student:correct`, `attendance:mobile_devices:register`); added `sanitize_client_error_message()`, `invalidate_access_cache()`, and `admin_jwt` recovery in `fetch_effective_access()`.
- [erp_routes.py](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/erp_routes.py): Driven `exam_caps` and `transport_caps` from `ROLE_DESKTOP_PERMISSIONS`, added UUID validation on platform school/subscription proxies, forced access refresh on `/erp/workspace`, added `POST /api/desktop/erp/effective-access/refresh`, and invalidated `erp_access` cache after platform changes.
- [main.js](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/static/js/main.js): Reusable toast notifications (`success` 4s auto-dismiss green, `error` red, `warning` orange, `info` blue + manual close), confirmation dialog modal, and `sanitizeUiErrorMessage()`.
- [erp_platform.html](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/templates/erp_platform.html) & [erp_workspace.html](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/templates/erp_workspace.html): Full `Edit / Manage`, `Extend` (`+30 Days` / `+1 Year`), `Renew` (preserves historical records), `billing_cycle` / `amount` / `auto_renew` / `grace_days` / `grace_policy` / `status` editing, `Asia/Kolkata` local dates, remaining validity labels, in-flight lock, error preservation of form values, `cache: 'no-store'` reload, and manual `Refresh Modules` button on `/erp/workspace`.

### Tests Created
- [test_step14_4a_subscription_timezone.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/tests/test_step14_4a_subscription_timezone.py)
- [test_step14_4a_platform_and_sidebar.py](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/tests/test_step14_4a_platform_and_sidebar.py)
- [test_step14_4d_permission_and_subscription_parity.py](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/tests/test_step14_4d_permission_and_subscription_parity.py)

---

## 3. Permission Corrections

- Verified exact mathematical parity against [permissions.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/auth/permissions.py) (`ROLE_PERMISSIONS`):
  - `TEACHER_ADMIN`: All active school permissions except mobile-only attendance/device-register (`MOBILE_ONLY_DESKTOP_EXCLUDED`). Restores Admissions, Guardians, Bulk Import, Annual Promotion, Student Lifecycle, Fee Heads/Structures/Concessions/Invoices/Void, Payments/Refunds/Reversals/Cheques/Closings Approval, Exams/Admit Cards/Publish, Transport, Notices, Settings/Cashiers, Mobile Device Approval.
  - `TEACHER`: Restored `students:read`, `students:enrollments:read`, `academics:*:read`, `exams:*`, `attendance:student:read`, `attendance:student:reports:read`, `communication:notices:read`, `reports:hub:read` (write still restricted cleanly to scoped exam marks).
  - `CASHIER`: Restored full Cashier subset (`billing:invoices:generate`/`pdf`, `payments:collect`/`advance:utilize`/`refunds:request`/`cheques:collect`/`closings:submit`, read-only fee/student refs); denies approvals, voids, reversals, and admissions.
  - Desktop remains strictly read-only for student attendance (`attendance:student:mark` and `attendance:student:correct` never granted; desktop API paths permanently blocked).

---

## 4. Subscription Operations Fixed

- Create (`POST`), Edit existing by ID (`PATCH`), Extend (`+30 Days` / `+1 Year` + `PATCH`), Renew (`EXPIRED`/`CANCELLED` -> new `ACTIVE` row preserving historical records), Status lifecycle (`ACTIVE`, `TRIAL`, `GRACE`, `SUSPENDED`, `EXPIRED`, `CANCELLED`), Grace days/policy (`FULL_ACCESS`, `READ_ONLY`, `BLOCK_BILLING`, `LOCKED`), Independent `ATTENDANCE` and `ERP` scopes, Invalid `ends_at < starts_at` rejection preserving form state, Duplicate live-scope block (`409` friendly message), `Asia/Kolkata` boundary conversion (`00:00:00+05:30` to `23:59:59+05:30`), Remaining validity display, and Immediate server reload (`no-store`).

---

## 5. Local Verification Results

| Check | Environment | Outcome | Scope / Notes |
|---|---|---|---|
| Desktop parity + Step 14.4 + Step 13A.2–13A.6 regression (`pytest --noconftest -p no:cacheprovider`) | Python `3.12.13` (`.venv312`) | **38 PASSED, 0 FAILED** | Covers permission parity, Teacher Admin admissions/guardians/import/promotion/billing/payments, Teacher & Cashier restrictions, `ES5-1002` login sidebar, refresh endpoint, UUID guards, mocked HTTP |
| Backend subscription, pool & config (`test_step14_4a_subscription_timezone.py`, `test_db_pool.py`, `test_config.py`) | Python `3.14.6` (`erp_backend\.venv`) | **11 PASSED, 4 SKIPPED** | Verified IST date boundaries, duplicate block, independent scopes, edit/extension/renewal/grace `LOCKED`, note clearing, error masking; `4` live DB pool tests skipped offline |
| Python bytecode (`compileall`) | Python `3.12` & `3.14` | **PASS** | Exit code `0` across desktop & backend |
| JavaScript syntax (`node --check`) | Node (`F:\python dsvv\node\node.EXE`) | **PASS** | Exit code `0` (`main.js`, `erp_platform.html`, `erp_workspace.html`) |
| Preserved deferred backend cache | `erp_backend/.pytest_cache/v/cache/lastfailed` | **PASS** | `29` deferred test entries intact |

---

## 6. Remaining Issues & Redeployment Requirement

- **Backend Redeployment Required:** **YES** — `erp_backend` must be updated on staging VPS (`118.139.164.30`) for `Asia/Kolkata` calendar date conversion, extended `PATCH` subscription editing (`starts_at`, `plan_name`, `billing_cycle`, `amount`, `grace_days`, `notes`), duplicate `CONFLICT` pre-checks, `remaining_days`, and sanitized `pool.py` messages. Desktop app source/EXE also needs the updated `desktop_app/` files (`erp_client.py`, `erp_routes.py`, `main.js`, `erp_platform.html`, `erp_workspace.html`).
- **Live Online Staging Verification Pending:** Live VPS staging walkthrough (including `ES5-1002` DB roundtrip and WebView2 rendering) remains pending user deployment approval.

---

## 7. Exact Manual Desktop Verification Steps (Staging School `ES5-1002`)

1. Sign in as **Super Admin** on desktop -> open **ERP Platform Console** -> authenticate -> select `ES5-1002` -> **Load School Entitlements**.
2. Inspect existing subscriptions: verify school timezone `Asia/Kolkata`, local start/end dates, effective status badge (`ACTIVE` / `NOT YET STARTED` / `GRACE PERIOD` / `EXPIRED`), and remaining validity (`Xd left`).
3. Click **Edit / Manage** on the `ERP` subscription -> set `Start Date` to today (IST), `End Date` to `+1 Year`, update `Plan Name` or `Grace Days`, and click **Update Subscription** -> confirm green toast + reloaded server dates showing `ACTIVE`.
4. Attempt to add a duplicate active `ERP` subscription -> confirm orange warning / friendly error (never `uq_school_active_subscription_scope`). Verify adding an independent `ATTENDANCE` subscription succeeds.
5. Toggle a module (e.g., `BILLING`, `STUDENTS`, `ADMISSION`) -> confirm toast & updated `Effective: ON` state (with confirmation prompt when disabling).
6. Log out and sign in as **Teacher Admin** for `ES5-1002` -> verify **School ERP** sidebar modules appear cleanly -> open **Admissions & Students** -> verify **New Admission Application**, **Guardians**, **Bulk Import**, and **Annual Promotion** tabs/forms are visible and functional, while **Student Attendance** remains strictly read-only and **QR/Face Attendance** + **Teachers Directory** remain unaffected.
