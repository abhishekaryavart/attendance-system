# IndicPro ERP — Step 13A.5 Desktop Examination and Transport Management Report

**Status:** IMPLEMENTED — OFFLINE VERIFIED — LIVE API & POSTGRESQL VALIDATION DEFERRED  
**Checkpoint:** Step 13A.5 only (stopped cleanly before Step 13A.6)

---

## 1. Backup & Protected File Verification

- **Timestamped Backup (`77` pre-edit `desktop_app` files):**
  `C:\Users\abhis\.gemini\antigravity\scratch\backups\step13a5_desktop_app_20261209_204419`
- **SHA-256 Baseline Snapshots:**
  `C:\Users\abhis\.gemini\antigravity\scratch\step13a5_desktop_before_20261209_204419.json` and `C:\Users\abhis\.gemini\antigravity\scratch\step12_protected_hashes_before.json`
- **Verification Results:**
  - Non-desktop protected diffs vs `step12_protected_hashes_before.json`: `['dist\\pyinst_debug.txt']` (previously documented runtime-log exception only; zero modifications to `backend/`, `erp_backend/` application code, `mobile_app/`, `AttendanceSystem.spec`, `dist/` EXE, `deployment/`, or existing attendance/face/QR modules).
  - Pre-edit desktop files unchanged: `72` of `77` (`5` modified in place).
  - Migrations preserved: `19` files (`001_core.sql` – `019_payment_and_financial_extensions.sql`).
  - Staged proposals preserved: `4` files (`020_school_branding_website_visibility.sql`, `020_school_branding_website_visibility_rollback.sql`, `021_mobile_attendance_devices_and_transport_sync.sql`, `021_mobile_attendance_devices_and_transport_sync_rollback.sql`).
  - Deferred backend test cache preserved: `erp_backend/.pytest_cache/v/cache/lastfailed` (`29` entries intact).

---

## 2. Files Modified & Created

### Modified (`5` existing desktop files)
- `desktop_app/erp_client.py`: Promoted `exams` (`/erp/exams`) and `transport` (`/erp/transport`) from `PENDING_ERP_MODULES` to `ACTIVE_ERP_WORKSPACES` (`PENDING_ERP_MODULES` is now empty).
- `desktop_app/erp_routes.py`:
  - Added `/erp/exams` (`TEACHER_ADMIN`, `TEACHER`) and `/erp/transport` (`TEACHER_ADMIN`).
  - Updated `/erp/pending/<module_slug>` to keep role enforcement intact (`403` for unauthorized roles) and redirect authorized visitors of promoted modules to their active workspace route.
  - Scoped centralized reports proxy (`exam_results_summary` -> `TEACHER_ADMIN`, `TEACHER`; `transport_route_occupancy` -> `TEACHER_ADMIN`).
  - Added allowlisted CSRF/UUID/role-enforced proxies under `/api/desktop/erp/exams/*` (grading scales, eligibility rules, exams, schedules, admit card eligibility/issue/revoke/document-data, marks, publish, student/class report cards) and `/api/desktop/erp/transport/*` (vehicles, routes, stops, and Migration 021-gated student transport assignments returning `409 MIGRATION_021_REQUIRED` before any outbound call when `migration_021_applied` is `False`).
- `desktop_app/static/js/main.js`: Added `/erp/exams` and `/erp/transport` breadcrumb labels in `PAGE_LABEL_MAP`.
- `desktop_app/static/js/erp_documents.js`: Added client-side `exportAdmitCardPDF` and `exportReportCardPDF` (single & bulk multi-page layouts, preserving original admit card numbers, `REPRINT` / `REVOKED ADMIT CARD` / `DRAFT (...)` watermarks, student photos, school branding/signatures from server `document-data` without fabricating unsupported fields).
- `desktop_app/templates/erp_reports.html`: Activated `exam_results_summary` and `transport_route_occupancy` in the Centralized Reports Hub (`SUPPORTED_13A5_KEYS`) and cleared `PENDING_WORKSPACE_NOTES`.

### Created (`4` files)
- `desktop_app/templates/erp_exams.html`: Desktop Examination, Admit Cards, Marks & Publication, and Report Cards UI.
- `desktop_app/templates/erp_transport.html`: Desktop Vehicles, Routes & Stops, Migration 021-gated Student Transport Assignments, and Route Occupancy Report UI.
- `desktop_app/tests/test_step13a5_exam_transport.py`: Focused Step 13A.5 mocked-API offline regression tests.
- `erp_backend/docs/STEP_13A5_DESKTOP_EXAM_TRANSPORT_REPORT.md`: This report.

---

## 3. Verification Results (Offline / Mocked API)

| Check | Scope & Environment | Actual Result |
|---|---|---|
| Python compile check | `.venv312\Scripts\python.exe -m compileall -q desktop_app` | **PASS** (exit code 0) |
| Combined offline pytest run (`-p no:cacheprovider --noconftest`) | `.venv312\Scripts\python.exe -m pytest ...` across 5 test files (`38` total tests) | **38 PASSED, 0 FAILED, 0 SKIPPED** in `1.90s` |
| ↳ `desktop_app/tests/test_step13a5_exam_transport.py` | Exam setup/grading/schedules/lifecycle, admit card eligibility/fee-override/reprint/revoke, `TEACHER` restrictions (`403` on setup/admit/publish, marks read/write + zero write-retry duplication `409 AUTH_RENEWED_PLEASE_RETRY`), report card `DRAFT`/`PUBLISHED` watermarks, PDF helpers + `escHtml`, vehicles/routes/stops/`transport_route_occupancy`, Migration 021 assignment block (`409 MIGRATION_021_REQUIRED` with zero outbound backend requests vs ready pass-through), role & CSRF/UUID guards (mocked APIs) | **5 PASSED** |
| ↳ `desktop_app/tests/test_step13a4_fee_payment.py` | Step 13A.4 fee setup, invoices, manual payments, receipts, refunds, reversals, cheques, closing, reports & CSRF/UUID guards (mocked APIs) | **5 PASSED** |
| ↳ `desktop_app/tests/test_step13a3_academic_student_comm.py` | Step 13A.3 academic setup, admissions, photos, read-only attendance, notices & CSRF/UUID guards (mocked APIs) | **5 PASSED** |
| ↳ `desktop_app/tests/test_step13a2_desktop_core.py` | Step 13A.2 core config/no-DB, legacy/cashier auth isolation, safe token renewal, fallback, settings/devices readiness, CSRF & face compatibility (mocked APIs) | **13 PASSED** |
| ↳ `backend/tests/test_desktop_app.py` | Legacy desktop login, QR operator, Super Admin school management & logout (mocked legacy backend) | **10 PASSED** |

---

## 4. Migration 021 & Deferred Validation Scope

- **Migration 021 Gate:** Because staged Migration 021 (`021_mobile_attendance_devices_and_transport_sync.sql`) adds `fee_head_id` and `synced_fee_assignment_id` to `student_transport_assignments`, the desktop application checks `/api/erp/ready` (`applied_migrations >= 21`) and disables assignment creation/syncing (`409 MIGRATION_021_REQUIRED`, clear pending banner in `erp_transport.html`) while keeping `vehicles`, `routes`, `stops`, and `transport_route_occupancy` (`001–019` schema) functional.
- **Deferred (Not Executed Offline):**
  - Live end-to-end execution against the running ERP Flask service and PostgreSQL database (real teacher assignment scoping queries, admit card fee-rule DB checks, marks publication concurrency, transport vehicle/route/stop CRUD, and post-Migration-021 assignment billing sync preserving manual `EXEMPT` records and issued invoices).
  - Live desktop browser/Electron walkthrough of `exportAdmitCardPDF`, `exportReportCardPDF`, and SheetJS Excel export layouts.
  - Step 13A.6 complete desktop integration verification and mobile UI steps remain pending.
