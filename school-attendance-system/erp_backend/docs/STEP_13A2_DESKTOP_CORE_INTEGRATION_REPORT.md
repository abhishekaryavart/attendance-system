# IndicPro ERP — Step 13A.2: Desktop Core Integration Report

> **Status:** IMPLEMENTED — OFFLINE VERIFIED — LIVE END-TO-END DESKTOP-TO-VPS VALIDATION DEFERRED
> **Date:** 2026-12-09
> **Backup Created:** `C:\Users\abhis\.gemini\antigravity\scratch\backups\step13a2_desktop_app_20261209_200132` (SHA-256 snapshot: `step13a2_desktop_before_20261209_200132.json`)

---

## 1. Authorized Files Modified & Created

### Modified Existing Files (`desktop_app/`)
- `desktop_app/config.py` — Added `LEGACY_API_BASE_URL` / `ERP_API_BASE_URL` env resolution, forbidden DB/file URL scheme rejection (`postgresql`, `sqlite`, `file`, etc.), and mandatory HTTPS enforcement in production mode (`INDICPRO_DESKTOP_ENV=production` / `INDICPRO_REQUIRE_HTTPS=true`).
- `desktop_app/main.py` — Integrated unified login (`POST /login`: legacy `/api/admin/login` -> school-scoped `STANDARD` exchange + access/readiness fetch; `401` fallback to `/api/erp/auth/cashier/login` strictly guarded against unsupported roles such as `TRANSPORT_MANAGER`, and `/api/erp/auth/super-admin/login`), ERP token revocation on `/logout`, Jinja entitlement context injection, School Dashboard ERP overview fetch (`GET /api/erp/school/dashboard`), and `desktop_erp_bp` blueprint registration. Preserved all existing QR, Face Attendance, Teachers, Reports, Settings, and Schools routes.
- `desktop_app/static/js/main.js` — Added `PAGE_LABEL_MAP` entries for `/erp/*` and installed `_setupDesktopCsrfFetch()` to attach `X-CSRF-Token` from `<meta name="desktop-csrf-token">` on same-origin non-GET requests.
- `desktop_app/templates/dashboard.html` — Adopted shared `_sidebar.html` partial and integrated authoritative ERP School Overview widgets (`active_students`, `active_teachers`, `classes_and_sections`, `recorded_student_attendance` read-only summary + `Chart.js` doughnut, `current_month_fee_collection`, `outstanding_fees`, `upcoming_examinations`, `recent_published_notices`) with explicit `Unavailable` module states and API error banners (zero fabricated metrics).
- `desktop_app/templates/settings.html` — Adopted `_sidebar.html` and added navigation links to `/erp/settings` and `/erp/mobile-devices` while preserving all existing Attendance Timing controls.
- `desktop_app/templates/schools.html` — Adopted `_sidebar.html` and added navigation links to `/erp/platform` while preserving all legacy Super Admin school lifecycle controls.

### New Modular Files (`desktop_app/`)
- `desktop_app/erp_client.py` — Thread-safe `ERPApiClient`, response credential scrubbing (`scrub_sensitive_fields`), safe token renewal, role-to-navigation gating (`ROLE_DESKTOP_PERMISSIONS`, `PENDING_ERP_MODULES`, `build_erp_navigation_context`), and per-session CSRF synchronizer token generation (`_desktop_csrf_token`).
- `desktop_app/erp_routes.py` — `desktop_erp_bp` Blueprint serving `/erp/workspace`, `/erp/settings`, `/erp/mobile-devices`, `/erp/platform`, `/erp/pending/<module_slug>`, `/api/desktop/erp/*` proxies, and defense-in-depth `403 DESKTOP_STUDENT_ATTENDANCE_READ_ONLY` blocks on `/api/desktop/erp/student-attendance/mark|correct`.
- `desktop_app/image_utils.py` — Pure-OpenCV (`cv2` + `numpy`) PNG/JPEG magic-byte validation and in-memory downscaling for branding uploads without adding `Pillow`.
- `desktop_app/templates/_sidebar.html` — Shared entitlement- & role-gated sidebar partial carrying `<meta name="desktop-csrf-token">`.
- `desktop_app/templates/erp_workspace.html` — Session summary and authorized ERP modules overview (`TEACHER_ADMIN`, `TEACHER`, `CASHIER`).
- `desktop_app/templates/erp_settings.html` — School Profile/UDISE/Contact/Address, Report Header/Footer/Signatory preferences (suppressing `show_website` unless Migration `020` is active), Client-side `<canvas>` + `cv2` Logo/Signature/Stamp upload & preview, and ERP Cashier Account management.
- `desktop_app/templates/erp_mobile_devices.html` — Teacher mobile device list/approval/revocation UI, authoritatively gated by `GET /api/erp/ready` Migration `021` readiness (gracefully disabled while staged; credentials scrubbed from responses).
- `desktop_app/templates/erp_platform.html` — Isolated ERP Platform Super Admin Console (Non-Test Business Summary, Subscriptions, Modules, Features, Platform Audit Logs) with explicit platform unlock form (`_csrf_token` protected).
- `desktop_app/templates/erp_pending_module.html` — Honest status page for upcoming Step `13A.3`–`13A.5` modules (and Read-Only Desktop policy notice for Student Attendance) with zero misleading input forms.
- `desktop_app/tests/test_step13a2_desktop_core.py` — Focused offline pytest suite with mocked HTTP responses.

---

## 2. Environment Diagnosis & Resolved Defects

- **Python Environment Diagnosis:**
  - `.venv312` (`Python 3.12.13`) is the desktop runtime environment (`flask`, `requests`, `cv2`, `numpy`, `pyinstaller`, `pywebview`, `werkzeug`), which does not bundle `pytest` or `flask_cors`.
  - `erp_backend/.venv` (`Python 3.14.6`) is the ERP backend virtualenv (`pytest` 9.2.0, without desktop `requests` or `cv2`).
  - Executing `.venv312\Scripts\python.exe -m pytest --noconftest` with `PYTHONPATH` referencing `erp_backend\.venv\Lib\site-packages` (without installing or altering packages) runs all desktop tests cleanly in the actual desktop runtime.
- **Confirmed Security & Retry Deficiencies Fixed During Audit:**
  1. **Tightened Local Write CSRF Protection (`_check_loopback_origin` + `_verify_desktop_csrf` in `desktop_app/erp_routes.py`):** Removed `remote_ip is None` tolerance, enforced strict effective port `== 5050` (blocking `http://127.0.0.1:80` / `:8080` same-site cross-port origins), and added constant-time synchronizer CSRF token checks (`X-CSRF-Token` / `_csrf_token`) wired automatically through `_sidebar.html`, `main.js`, and `erp_platform.html`.
  2. **Zero Duplicate Write Retries on Auth Renewal (`desktop_app/erp_client.py`):** Restricted automatic reactive `401` retry strictly to `SAFE_RETRY_METHODS` (`GET`, `HEAD`, `OPTIONS`); all HTTP write methods (`POST`, `PUT`, `PATCH`, `DELETE`) — even with an `Idempotency-Key` header — renew the token once and return `409 AUTH_RENEWED_PLEASE_RETRY` after at most 1 backend write transmission.

---

## 3. Actual Offline Verification Results

| Check / Suite | Command / Runtime | Scope & Condition | Outcome |
| :--- | :--- | :--- | :--- |
| `compileall` on `desktop_app/` | `.venv312\Scripts\python.exe -m compileall -q desktop_app` | All desktop Python modules compiled | **PASS** (exit `0`) |
| Step 13A.2 Core Integration Tests | `.venv312\Scripts\python.exe -m pytest --noconftest desktop_app/tests/test_step13a2_desktop_core.py -v -p no:cacheprovider` | Mocked HTTP responses (`requests.*` patched); covers DB/HTTPS config, login/exchange/fallback, anti-escalation, role isolation (`TEACHER_ADMIN`, `TEACHER`, `CASHIER`, `SUPER_ADMIN`, `QR_OPERATOR`), token renewal without write duplication, Migration `020`/`021` gates, `cv2` image optimization, CSRF protection, Face Attendance compatibility | **13 PASSED, 0 FAILED, 0 SKIPPED** |
| Existing Desktop Regression Suite | `.venv312\Scripts\python.exe -m pytest --noconftest backend/tests/test_desktop_app.py -v -p no:cacheprovider` | Legacy Super Admin, Teacher Admin, QR Operator, inactive school, registration, RBAC, and logout compatibility | **10 PASSED, 0 FAILED, 0 SKIPPED** |
| Legacy `test_ui_flow.py` script | `.venv312\Scripts\python.exe test_ui_flow.py` | Imports legacy `backend.app` (`flask_cors`, not installed in `.venv312`; desktop runtime only) | **NOT APPLICABLE / SKIPPED** *(environment dependency outside desktop runtime; `backend/` untouched)* |
| Live Desktop-to-VPS & DB Validation | Online `:5000` / `:5001` PostgreSQL integration | Intentionally skipped per offline-only restriction | **DEFERRED** |

---

## 4. Protected-File SHA-256 Verification & Evidence Preservation

- **Protected Baseline (`step12_protected_hashes_before.json`):** Verified all non-`desktop_app/` paths (`backend/`, `database/`, `mobile_app/`, `deployment/`, `build/`, `dist/AttendanceSystem.exe`, `erp_database/migrations/`, `erp_database/proposals/`, `AttendanceSystem.spec`).
  - **Unexpected diffs:** **0** (`NON_DESKTOP_DIFFS = ['dist\\pyinst_debug.txt']`, the previously documented runtime log exception left untouched).
- **Migrations & Proposals:** **19** active SQL migrations (`001`–`019`) and **5** staged proposals (`020` & `021` + rollbacks/README) preserved unchanged.
- **Deferred Live Test Cache:** `erp_backend/.pytest_cache/v/cache/lastfailed` intact (**29** entries preserved).

---

## 5. Known Scope Boundaries & Next Step Readiness

- Desktop Student Attendance remains strictly read-only (`DESKTOP_STUDENT_ATTENDANCE_READ_ONLY`); interactive report screens (`Academics`, `Admissions & Students`, `Fees & Billing`, `Payments & Receipts`, `Examinations`, `Transport`, `Student Attendance Reports`, `Notices & Reports Hub`) display honest `Pending Desktop UI (Step 13A.3–13A.5)` views when entitled.
- Desktop `Mobile Devices` and `show_website` branding preference remain safely gated until staged Migrations `020` and `021` are approved and applied to the live database.
- Live VPS end-to-end tests against live `:5000` + `:5001` + PostgreSQL remain **deferred** until the pre-release live validation phase.
