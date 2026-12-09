# IndicPro ERP — Step 13A.1: Desktop Application Integration Audit & Plan

> **Status:** AUDIT & ARCHITECTURE PLAN ONLY — ZERO APPLICATION, DATABASE, OR PACKAGING FILES MODIFIED.

---

## 1. Existing Desktop Application Architecture Audit

### 1.1 Entry Point, Runtime & UI Framework
- **Canonical Entry Point**: `run_desktop.py` (project root), which configures `sys.path` (dev and PyInstaller `sys._MEIPASS`), skips local backend startup when `_USE_REMOTE_BACKEND = True`, and calls `desktop_app.main.run_desktop_app()`.
- **UI Framework**: Local loopback **Flask** server (`http://127.0.0.1:5050`, `threaded=True`) rendered inside a native Windows **PyWebView** (`webview` WinForms / Edge WebView2, `1280x820`, min `900x600`) window with a Python-to-JS bridge (`JsApi.save_base64_file`), plus automatic system-browser fallback if `pywebview` is unavailable.
- **Configuration (`desktop_app/config.py`)**: `DesktopConfig` defines `SECRET_KEY`, `API_BASE_URL = 'http://118.139.164.30:5000'`, window dimensions, and `APP_TITLE`.

### 1.2 Existing Authentication, Session & API Proxy Pattern
- **Login Flow (`POST /login` in `desktop_app/main.py` + `templates/login.html`)**:
  - Submits `{username, password}` to legacy `POST {API_BASE_URL}/api/admin/login`.
  - Stores `session['admin_jwt']`, `session['admin_user']`, `session['role']`, and `session['school_id']` inside an HTTP-only, `SameSite='Strict'` loopback Flask session cookie (JWTs are never stored in browser `localStorage`).
  - Routes by role: `SUPER_ADMIN` -> `/schools`, `QR_OPERATOR` / `QR_STAFF` -> `/qr`, `TEACHER_ADMIN` -> `/` (`dashboard`).
- **Request Handling**:
  - Frontend templates use full-page Flask navigation (`main.js` loading overlay) + same-origin `fetch('/api/desktop/...')` calls.
  - Local Flask proxy routes attach `Authorization: Bearer <admin_jwt>` via Python `requests` (`timeout=20..30s`; `ThreadPoolExecutor(max_workers=2)` on `/`).
  - Loopback & Origin/Referer guard `check_local_origin()` protects `/api/desktop/face/*`.

### 1.3 Existing Screens & Role Interfaces (`desktop_app/templates/`)
- **Shared / Public**: `login.html`, `register_school.html`, `change_password.html`.
- **`SUPER_ADMIN`**: `schools.html` (school directory, approve, reject, deactivate, reactivate, reset admin password, view teachers), `notifications.html` (broadcast preview/send/history), `audit.html` (logs, stats, streamed Excel/PDF export), plus access to `dashboard.html`, `qr_display.html`, `teachers.html`, `reports.html`, `settings.html`.
- **`TEACHER_ADMIN`**: `dashboard.html` (today's staff attendance KPIs & recent logs), `qr_display.html` (dynamic staff QR generation via `qr.js` + `qrcode.min.js`), `face.html` (local OpenCV Zoo `YuNet` + `SFace` ONNX face detection, liveness check, enrollment & cache via `desktop_app/face/engine.py`, `liveness.py`, `memory_cache.py` — zero disk I/O), `teachers.html` (staff CRUD & password reset), `reports.html` (staff attendance analytics & exports), `settings.html` (school & per-teacher attendance timing), `teacher_notifications.html`, `attendance.html`.
- **`QR_OPERATOR` / `QR_STAFF`**: Kiosk-only `qr_display.html` and `face.html`.

### 1.4 Reusable Theme, Widgets & Client-Side Processing Assets (`desktop_app/static/`)
- **Design System (`css/style.css`)**: Clean light theme (`--bg-primary: #ffffff`, `--bg-surface: #f1f5f9`, `--accent-primary: #2563eb`, `'Segoe UI', system-ui, sans-serif`), collapsible 260px `.sidebar`, `.nav-list`, `.kpi-grid`, `.kpi-card`, `.filter-row`, modals, badges, and tables.
- **Navigation Overlay (`js/main.js`)**: Reusable top progress bar + spinner (`showNavLoader`, `hideNavLoader`).
- **Client-Side PDF, Excel, Charts & Native Save (Already Bundled — Zero New Dependencies)**:
  - `js/jspdf.umd.min.js` + `js/jspdf.plugin.autotable.min.js`: Client-side PDF rendering (reusable for fee invoices, payment receipts, admit cards, report cards, registers, and bulk multi-page PDFs).
  - `js/xlsx.full.min.js` (SheetJS): Client-side `.xlsx` export and student bulk-import template generation.
  - `js/chart.min.js` (Chart.js): Dashboard and report visualizations.
  - `js/export_helper.js`: PyWebView-safe `safeDownloadPDF(doc, filename)` and `safeDownloadXLSX(wb, filename)` invoking `window.pywebview.api.save_base64_file` native Save dialog (with `/api/desktop/save-file` fallback).
  - **Image / Photo Compression**: Browser HTML5 `<canvas>` (`<= 800x800` JPEG @ `0.82` quality prior to upload) plus bundled Python `cv2` (`cv2.resize` + `cv2.imencode` already packaged for `FaceEngine`; note `PIL` is excluded in `AttendanceSystem.spec`).
  - **Printing**: WebView2 native `window.print()` / print-media CSS templates + saved PDF print preview.

### 1.5 Current EXE Packaging Configuration
- **Canonical Spec**: Project-root `AttendanceSystem.spec` (`python -m PyInstaller --clean AttendanceSystem.spec`), building `run_desktop.py` into **project-root `dist/AttendanceSystem.exe`** (`console=False`, `upx=True`).
- Bundles `desktop_app/templates`, `desktop_app/static`, `desktop_app/assets`, `desktop_app/face/models`, and `certifi` CA bundle.
- Note: `desktop_app/AttendanceSystem.spec` and `desktop_app/dist/AttendanceSystem.exe` are legacy inner-folder artifacts and must not be used; final builds must target project-root `dist/` only. `erp_backend/` is a VPS-only service and is **never** bundled into the client EXE.

---

## 2. Unified Authentication, Session & Reusable ERP API Client Plan

### 2.1 Separate API Base URLs (`desktop_app/config.py`)
- `LEGACY_API_BASE_URL` (retaining `API_BASE_URL` alias): `os.getenv('INDICPRO_API_URL') or os.getenv('API_BASE_URL') or 'http://118.139.164.30:5000'` (existing Staff Attendance, QR, Face, Teachers, Legacy School Approval).
- `ERP_API_BASE_URL`: `os.getenv('INDICPRO_ERP_API_URL') or 'http://118.139.164.30:5001'` (all `/api/erp/*` endpoints).
- Zero database URLs, server signing secrets, or mobile credentials in `desktop_app/`.

### 2.2 Unified Login Flow (Preserving Existing `login.html` Without UI Redesign)
`POST /login` in `desktop_app/main.py` orchestrates authentication transparently across existing and ERP-native accounts:
1. **Step A — Legacy Credential Login (`POST {LEGACY_API_BASE_URL}/api/admin/login`)**:
   - If `200`: stores `session['admin_jwt']`, `session['admin_user']`, `session['role']`, `session['school_id']` (100% unchanged for existing QR, Face, Staff Attendance, and School Management).
   - **School-Scoped Exchange (`TEACHER_ADMIN`, `TEACHER`, `QR_OPERATOR`, `QR_STAFF`)**: Immediately calls `POST {ERP_API_BASE_URL}/api/erp/auth/exchange` with `{"legacy_token": admin_jwt}` (defaults to `session_channel: "STANDARD"`). Stores `session['erp_jwt']`, `session['erp_exp']` (`now + expires_in`), and `session['erp_identity']`, then caches `GET /api/erp/school/effective-access` in `session['erp_access']` (refreshed every 60s or on 403).
   - **Graceful Degradation**: If `:5001` is unreachable or the school has an `ATTENDANCE`-only subscription, legacy login still succeeds so Staff QR/Face Attendance never breaks; ERP sidebar links hide or show an entitlement banner.
   - **Platform `SUPER_ADMIN` ERP Session**: Because `/api/erp/auth/exchange` blocks `SUPER_ADMIN` escalation by design (Step 5I), `POST /login` also attempts `POST {ERP_API_BASE_URL}/api/erp/auth/super-admin/login` (or provides a one-step ERP Platform unlock prompt on `/erp/platform` if platform credentials differ) and stores `session['erp_platform_jwt']`.
2. **Step B — ERP-Native Role Fallback (`POST {ERP_API_BASE_URL}/api/erp/auth/cashier/login`)**:
   - If Step A returns `401` (for `erp_users` accounts: `CASHIER`, `TRANSPORT_MANAGER`, `ACCOUNTANT`, `LIBRARIAN`), `POST /login` calls `/api/erp/auth/cashier/login`.
   - On `200`: stores `session['erp_jwt']`, `session['erp_exp']`, `session['erp_identity']`, `session['role']`, `session['school_id']`, fetches `GET /api/erp/school/effective-access`, and redirects `CASHIER` -> `/erp/payments` and `TRANSPORT_MANAGER` -> `/erp/transport`.
3. **Step C — Standalone ERP Platform Admin Fallback (`POST {ERP_API_BASE_URL}/api/erp/auth/super-admin/login`)**:
   - If Steps A & B return `401`, tries `/api/erp/auth/super-admin/login` and redirects to `/erp/platform`.
4. **Unified Logout (`/logout`)**:
   - Best-effort `POST {ERP_API_BASE_URL}/api/erp/auth/logout` (`timeout=2s`) to revoke current ERP JWT `jti`, clears `FaceMemoryCache`, clears Flask `session`, and redirects to `/login`.

### 2.3 Reusable `ERPApiClient` (`desktop_app/erp_client.py`)
- **Connection Pooling & Bounded Timeouts**: Thread-safe `requests.Session` with `(connect=3.0s, read=15.0s)` default timeout (`(3.0s, 30.0s)` for bulk student import and bulk invoice generation).
- **Automatic ERP Token Renewal**:
  - `LEGACY_STAFF` tokens (`900s` TTL): When `time.time() >= session['erp_exp'] - 60` or an ERP call returns `401 TOKEN_EXPIRED`, `ERPApiClient` automatically re-exchanges `session['admin_jwt']` via `POST /api/erp/auth/exchange` (`STANDARD` channel) and retries once transparently.
  - `ERP_CASHIER` / `PLATFORM_SUPER_ADMIN`: On `401`, clears session and triggers clean re-login.
- **Standardized Error & Entitlement Normalization**: Passes structured `{"success": False, "error": {"code": ..., "message": ...}}` payloads cleanly to frontend toast/banner handlers (`SUBSCRIPTION_GRACE_READ_ONLY` disables write buttons while keeping reads/exports enabled).
- **Zero Direct DB Access & Desktop Read-Only Attendance**: All traffic flows over HTTP/HTTPS JSON to `:5000` / `:5001`. Desktop always holds `session_channel="STANDARD"` and exposes zero student attendance write routes.

---

## 3. Proposed Sidebar Navigation & Role / Entitlement Gating

Existing sidebar layout (`templates/_sidebar.html` extracted partial preserving current `style.css` look & feel) dynamically renders links by `role` and `session['erp_access']['modules']`:

| Navigation Item | Route | Visible Roles | Module Entitlement Gate | Notes |
| :--- | :--- | :--- | :--- | :--- |
| **Dashboard** | `/` | `TEACHER_ADMIN`, `SUPER_ADMIN` | Core (`SCHOOL` + Legacy) | Unified Staff Attendance + Step 12 ERP School Dashboard widgets |
| **QR Code Display** | `/qr` | `TEACHER_ADMIN`, `QR_OPERATOR`, `QR_STAFF`, `SUPER_ADMIN` | Legacy / `STAFF_ATTENDANCE` | Unchanged existing screen |
| **Face Attendance** | `/face` | `TEACHER_ADMIN`, `QR_OPERATOR`, `QR_STAFF` | Legacy / `STAFF_ATTENDANCE` | Unchanged existing screen (`FaceEngine`) |
| **Staff & Teachers** | `/teachers` | `TEACHER_ADMIN`, `SUPER_ADMIN` | Legacy + `STAFF` | Preserves existing teacher CRUD + Cashier management tab (`school:cashiers:*`) |
| **Academics** | `/erp/academics` | `TEACHER_ADMIN` | `SCHOOL` (ERP) | Sessions, Classes, Sections, Subjects, Class-Subjects & Class-Teacher Attendance Assignments |
| **Admissions & Students** | `/erp/students` | `TEACHER_ADMIN`, `CASHIER` *(read-only lookup)* | `ADMISSION` / `STUDENTS` | Inquiries/Admissions, Student Profiles, Guardians, Enrollments, Excel Import, Promotion |
| **Fees & Billing** | `/erp/billing` | `TEACHER_ADMIN`, `CASHIER` *(invoice issue/read)* | `BILLING` | Fee Heads, Structures, Student Assignments, Concessions, Periods, Late Fees, Invoices + jsPDF |
| **Payments & Receipts** | `/erp/payments` | `TEACHER_ADMIN`, `CASHIER` | `PAYMENTS` | Individual/Family Collection, Advance Utilize, Receipts + jsPDF, Refunds, Reversals, Cheques, Daily Closing |
| **Examinations** | `/erp/exams` | `TEACHER_ADMIN`, `TEACHER` *(marks/schedules)* | `EXAMS` / `ADMIT_CARDS` | Grading Scales, Exams, Schedules, Admit Cards + Bulk jsPDF, Marks Entry, Publish, Report Cards + jsPDF |
| **Transport** | `/erp/transport` | `TEACHER_ADMIN`, `TRANSPORT_MANAGER` | `TRANSPORT` | Vehicles/Drivers, Routes, Stops, Student Transport Assignments (Migration 021 readiness-gated) |
| **Student Attendance (Read-Only)** | `/erp/student-attendance` | `TEACHER_ADMIN`, `TEACHER` | `STUDENT_ATTENDANCE` | **Strictly Read-Only**: Daily, Monthly, Class Summary & Student % Reports + jsPDF/XLSX export (zero mark/correct controls) |
| **Notices & Reports Hub** | `/erp/communication`, `/erp/reports` | `TEACHER_ADMIN`, `TEACHER`, `CASHIER` *(finance reports)*, `TRANSPORT_MANAGER` *(occupancy)* | `COMMUNICATION` / `REPORTS` | School Notices (Draft/Publish/Archive) + Centralized Reports Catalogue & Staff Attendance link (`/reports`) |
| **School Settings & Mobile Devices** | `/settings` (extended tabs) | `TEACHER_ADMIN` | `SCHOOL` / `STUDENT_ATTENDANCE` | Preserves Attendance Timing tab + ERP School Profile/Branding/Signatories + Mobile Device Approval/Revocation (Migration 021 readiness-gated) |
| **Platform ERP Control** | `/schools` & `/erp/platform` | `SUPER_ADMIN` | Platform Scope | Preserves legacy `/schools`, `/notifications`, `/audit` + ERP Subscriptions, Module/Feature Toggles, Non-Test Platform Summary & ERP Audit Logs |

---

## 4. Module-to-ERP-API Mapping

| Desktop Workspace | Authoritative `erp_backend` Endpoints (`/api/erp/...`) | Client-Side Processing |
| :--- | :--- | :--- |
| **Auth & Access** | `POST /auth/exchange`, `POST /auth/cashier/login`, `POST /auth/super-admin/login`, `GET /auth/me`, `POST /auth/logout`, `GET /school/effective-access`, `GET /ready` | Session state & module visibility |
| **School Dashboard** | `GET /school/dashboard` (+ existing legacy `/api/admin/attendance/summary` & `/api/reports/daily`) | Chart.js widgets; `UNAVAILABLE` badge for disabled modules |
| **Academics** | `/academics/sessions`, `/academics/classes`, `/academics/sections`, `/academics/subjects`, `/academics/class-subjects`, `/academics/class-teachers`, `/academics/teacher-subjects`, `/academics/configuration` | XLSX class/subject export |
| **Admissions & Students** | `/admissions/*`, `/students/*`, `/guardians/*`, `/enrollments/*`, `/enrollments/import/preview|execute`, `/enrollments/promotions/preview|execute`, `/files/<id>/download` | Canvas/`cv2` student photo compression (`<=800x800` JPEG); SheetJS import template |
| **Fees & Billing** | `/billing/fee-heads`, `/billing/fee-structures`, `/billing/student-fee-assignments`, `/billing/concessions`, `/billing/policies`, `/billing/periods`, `/billing/late-fees/*`, `/billing/invoices/*`, `/billing/invoices/<id>/document-data`, `/billing/reports/<name>` | Single & bulk invoice PDF/print via `jsPDF` + `autoTable` |
| **Payments & Closing** | `/payments/students/<id>/outstanding`, `/payments/guardians/<id>/family-outstanding`, `/payments/preview`, `/payments/collect`, `/payments/advance/utilize`, `/payments/receipts/*`, `/payments/receipts/<id>/document-data`, `/payments/refunds/*`, `/payments/<id>/reverse`, `/payments/cheques/*`, `/payments/reports/<name>`, `/payments/closings/*` | Receipt PDF/print (`ACTIVE` vs `VOID` / `BOUNCED` watermarks) via `jsPDF`; XLSX collection export |
| **Examinations** | `/exams/grading-scales`, `/exams/eligibility-rules`, `/exams`, `/exams/<id>/schedules`, `/exams/<id>/admit-cards/*`, `/exams/<id>/marks/*`, `/exams/<id>/publish`, `/exams/<id>/report-cards/*` | Individual & class-bulk Admit Card and Report Card PDFs via `jsPDF` |
| **Transport** | `/transport/vehicles`, `/transport/routes`, `/transport/routes/<id>/stops`, `/transport/assignments` | Route occupancy & stop list XLSX/PDF export |
| **Student Attendance (Read-Only)** | `GET /student-attendance/history`, `GET /student-attendance/reports/daily|monthly|class_summary|student_percentage` *(NO `/mark` or `/correct` routes)* | Daily/Monthly/Student % PDF & XLSX export + print |
| **Notices & Reports Hub** | `/communication/notices/*`, `/reports/catalog`, `/reports/<report_key>` (+ existing `/reports` for Staff Attendance) | Unified XLSX & PDF table export via `export_helper.js` |
| **School Settings & Cashiers & Devices** | `/school/settings`, `/school/settings/branding`, `/school/settings/logo`, `/school/settings/branding-assets/*`, `/school/cashiers/*`, `/school/audit-logs`, `/mobile-devices`, `/mobile-devices/<id>/approve`, `/mobile-devices/<id>/revoke` | Logo/signature image validation & preview |
| **Platform Super Admin** | `/platform/catalog`, `/platform/summary`, `/platform/schools/<id>/subscriptions`, `/platform/schools/<id>/modules/<key>`, `/platform/schools/<id>/features/<key>`, `/platform/schools/<id>/effective-access`, `/platform/audit-logs` | Non-test platform summary cards |

---

## 5. Staged Migrations (020 & 021) Dependency & Readiness Plan

Migrations `001`–`019` are active in `erp_database/migrations/`, while **`020` and `021` remain staged in `erp_database/proposals/`**:

| Staged Proposal | Schema Objects Introduced | Affected Desktop Features | Safe Pre-Activation Desktop Behavior |
| :--- | :--- | :--- | :--- |
| **Migration `020`** (`020_school_branding_website_visibility.sql`) | `school_branding_settings.show_website` | Optional "Show Website on Documents" toggle in School Branding Settings | Current `erp_backend` operates on `001`–`019` without querying `show_website`; all Branding, Invoices, Receipts, Admit Cards, and Report Cards work today. Desktop only renders the `show_website` toggle if `show_website` is present in the `GET /api/erp/school/settings/branding` response. |
| **Migration `021`** (`021_mobile_attendance_devices_and_transport_sync.sql`) | `mobile_attendance_devices`, `mobile_auth_nonces`, and `student_transport_assignments.(fee_head_id, synced_fee_assignment_id)` | 1. **Mobile Device Approval/Revocation tab** (`/api/erp/mobile-devices*`)<br>2. **Student Transport Assignments tab** (`/api/erp/transport/assignments`, whose repository SELECT reads `sta.fee_head_id` & `sta.synced_fee_assignment_id`) | Transport Vehicles (`/vehicles`) and Routes/Stops (`/routes`) only touch `009_transport.sql` and work on `001`–`019`. For Mobile Devices and Student Transport Assignments, `ERPApiClient` catches schema-unready `500`/`503` responses (and checks `/api/erp/ready`) to display a non-crashing *"Feature pending Database Migration 021 activation"* banner until `021` is promoted and applied. |

---

## 6. Planned File Modifications & Additions for Step 13A.2+

### Files to Modify (Minimal, Additive, Zero Redesign of Existing Screens)
1. `desktop_app/config.py` — Add `ERP_API_BASE_URL` (env-configurable `INDICPRO_ERP_API_URL`, default `:5001`) alongside preserved `API_BASE_URL` (`:5000`).
2. `desktop_app/main.py` — Integrate unified login (Legacy + ERP exchange + Cashier/Platform fallback), ERP logout revocation, Jinja context processor (`erp_access`, `erp_enabled`, `role`), dashboard ERP widget merge, and register modular `desktop_erp_bp` blueprint.
3. `desktop_app/static/js/main.js` — Add `PAGE_LABEL_MAP` labels for `/erp/*` routes and shared JSON fetch/toast helpers.
4. `desktop_app/templates/dashboard.html` & existing templates' sidebar block (or shared included `_sidebar.html`) — Add role- and entitlement-gated ERP navigation items while keeping all existing links/screens intact.
5. `desktop_app/templates/settings.html` — Add ERP School Profile/Branding, Cashier Accounts, and Mobile Device Approval tabs alongside preserved Attendance Timing settings.
6. `AttendanceSystem.spec` *(at final approved packaging step only — NOT during Step 13A.2)* — Add new `desktop_app.erp_*` Python modules to `hiddenimports`; output remains strictly in project-root `dist/AttendanceSystem.exe`.

### New Modular Files to Add Inside `desktop_app/`
1. `desktop_app/erp_client.py` — Reusable `ERPApiClient` (`requests.Session`, bounded timeouts, automatic `LEGACY_STAFF` ERP JWT refresh, structured error/readiness handling).
2. `desktop_app/erp_routes.py` — Flask Blueprint (`desktop_erp_bp`) serving `/erp/*` HTML views and authenticated `/api/desktop/erp/<path>` proxy routes (explicitly blocking `/student-attendance/mark` and `/student-attendance/correct` at the desktop proxy layer as defense-in-depth).
3. `desktop_app/static/js/erp_documents.js` — Client-side `jsPDF` + `autoTable` document renderers (Invoices, Receipts with `VOID`/`BOUNCED` watermarks, Admit Cards, Report Cards, Bulk PDFs), SheetJS `.xlsx` exporters, and `<canvas>` student photo compressor.
4. `desktop_app/templates/_sidebar.html` & focused ERP workspace templates (`erp_academics.html`, `erp_students.html`, `erp_billing.html`, `erp_payments.html`, `erp_exams.html`, `erp_transport.html`, `erp_student_attendance.html`, `erp_communication.html`, `erp_reports.html`, `erp_platform.html`) reusing `static/css/style.css`.

---

## 7. Key Risks & Phased Implementation Sequence

### Key Risks & Mitigations
- **15-Minute ERP JWT Expiry During Long Desktop Sessions**: Mitigated by proactive `ERPApiClient` token re-exchange (`exp - 60s` and reactive `401` retry) using the active legacy `admin_jwt` for staff/admins, and clean session-expired prompt for ERP-native `CASHIER` accounts.
- **Legacy `SUPER_ADMIN` vs ERP `PLATFORM_SUPER_ADMIN` Credential Split**: Mitigated by attempting `/api/erp/auth/super-admin/login` at login and providing an inline platform unlock form if passwords differ, without blocking legacy `/schools` management.
- **Staged Migration 021 Unapplied on Target Database**: Mitigated by isolating Mobile Device Approval and Student Transport Assignment behind clean readiness banners when `:5001` runs against `001`–`019`.
- **Frozen PyInstaller Asset & Import Resolution**: Mitigated by continuing to use `get_bundle_dir()` (`sys._MEIPASS`), keeping zero new Python dependencies (`PIL` avoided; `requests`, `cv2`, `jsPDF`, `SheetJS`, `Chart.js` already bundled), and building strictly from root `AttendanceSystem.spec` -> root `dist/` only when authorized.

### Recommended Phased Implementation Sequence
1. **Step 13A.2 (Core Foundation, Dashboard, Academics, Settings & Super Admin)**: `DesktopConfig` dual URLs, `ERPApiClient` with auto-refresh, unified login (Admin/Teacher/Cashier/Super Admin), shared entitlement-aware sidebar, merged School Dashboard, Academics (including class-teacher attendance assignment), School Settings/Branding/Cashiers/Mobile Device Approval, and Platform Super Admin ERP panel.
2. **Step 13A.3 (Students, Admissions, Billing & Payments + Client PDFs)**: Admissions, Student profiles (with client-side photo compression), Guardians, Enrollments, Excel Import, Promotion, Fee Configuration, Invoices (`jsPDF`), Manual Payments/Family/Advance/Refunds/Reversals/Cheques/Receipts (`jsPDF` watermarks), and Cashier Daily Closing.
3. **Step 13A.4 (Examinations, Transport, Read-Only Student Attendance, Notices & Centralized Reports)**: Exams/Schedules/Marks/Bulk Admit Cards & Report Cards (`jsPDF`), Transport, Read-Only Student Attendance Reports, School Notices, and Centralized Reports Hub (`SheetJS` + `jsPDF`).
4. **Step 13B (Teacher Mobile Application Integration)**: Device registration/claim UI, mobile student attendance marking/same-day correction, and teacher published notices feed.
