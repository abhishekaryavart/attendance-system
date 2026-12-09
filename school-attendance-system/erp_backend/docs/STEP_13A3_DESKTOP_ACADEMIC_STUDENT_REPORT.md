# IndicPro ERP — Step 13A.3: Academic, Student, Attendance Reports & Communication UI Report

> **Status:** IMPLEMENTED — OFFLINE VERIFIED — LIVE END-TO-END VALIDATION DEFERRED
> **Date:** 2026-12-09
> **Backup Created:** `C:\Users\abhis\.gemini\antigravity\scratch\backups\step13a3_desktop_app_20261209_202815` (SHA-256 snapshot: `step13a3_desktop_before_20261209_202815.json`)

---

## 1. Authorized Files Modified & Created

### Modified (`desktop_app/`)
- `desktop_app/erp_client.py` — Promoted `academics`, `students`, `student-attendance`, `communication`, and `reports` to `ACTIVE_ERP_WORKSPACES`; retained `billing`, `payments`, `exams`, `transport` in `PENDING_ERP_MODULES`; added optional `params` forwarding to `ERPApiClient.download_binary()`.
- `desktop_app/erp_routes.py` — Added strict UUID validator `_valid_uuid()`, shared proxy helpers (`_forward_school_json`, `_stream_school_binary`), Step 13A.3 views (`/erp/academics`, `/erp/students`, `/erp/student-attendance`, `/erp/communication`, `/erp/reports`), and allowlisted ERP API proxies with full CSRF + role + module checks.
- `desktop_app/image_utils.py` — Added `optimize_student_photo()` using bundled OpenCV (`cv2` + `numpy`) targeting `<=400x400` JPEG and `<=80 KB`.
- `desktop_app/static/js/main.js` — Added Step 13A.3 route labels in `PAGE_LABEL_MAP`.
- `desktop_app/templates/_sidebar.html` — Dynamically renders active Step 13A.3 ERP modules (`Read-Only` badge on Student Attendance) and remaining pending modules (`Pending`).
- `desktop_app/templates/erp_workspace.html` — Renders active ERP workspace cards alongside pending Step 13A.4–13A.5 modules.

### Created (`desktop_app/`)
- `desktop_app/static/js/erp_documents.js` — Client-side branded PDF (`jsPDF` + `autoTable`), Excel (`SheetJS`), `<canvas>` student photo compressor (~400x400, <=80 KB JPEG), and SheetJS spreadsheet validator (`parseImportSpreadsheetLocal`) reusing `export_helper.js`.
- `desktop_app/templates/erp_academics.html` — First-time setup checklist, Academic Sessions (`create/activate/close`), Classes & Progression (`next_class_id`/`is_terminal`/validation), Sections, Subjects & Class-Subjects, Class Teacher & Subject Teacher assignment UI + branded PDF/Excel export.
- `desktop_app/templates/erp_students.html` — Student Directory & Profile modal (addresses, previous school/TC, restricted medical/PEN/APAAR, private photo & document upload/download, linked guardians & siblings, enrollment history, transfer/withdraw/graduate lifecycle, Profile/Directory PDF & Excel), grouped Admissions workflow (`submit/verify-documents/approve/convert` with server-generated IDs), Guardians directory, SheetJS + two-phase Bulk Import, and Annual Promotion (`PROMOTE`/`REPEAT`/`HOLD`/`COMPLETE`) preview/execute.
- `desktop_app/templates/erp_student_attendance.html` — Strictly **Read-Only** Daily, Monthly, Class Summary, Student Percentage, and Attendance History reports with client-side PDF/Excel/print and zero marking/correction buttons or write proxy routes.
- `desktop_app/templates/erp_communication.html` — Draft/Edit/Target (`SCHOOL_WIDE`, `CLASS`, `SECTION`, `ALL_TEACHERS`, `SPECIFIC_TEACHERS`), Category (`GENERAL`, `EXAMINATION`, `HOLIDAY`, `FEE`), Publish & Archive UI (`TEACHER_ADMIN`) and Published-only read view (`TEACHER`).
- `desktop_app/templates/erp_reports.html` — Centralized Reports Hub catalog runner with branded PDF/Excel export, link to legacy `/reports` Staff Attendance, and transparent pending notices for Step 13A.4–13A.5 domain reports.
- `desktop_app/tests/test_step13a3_academic_student_comm.py` — Focused Step 13A.3 mocked-API offline test suite.

---

## 2. Actual Offline Verification Results

| Check / Suite | Command / Runtime | Outcome |
| :--- | :--- | :--- |
| `compileall` on `desktop_app/` | `.venv312\Scripts\python.exe -m compileall -q desktop_app` | **PASS** (exit `0`) |
| Step 13A.3 Functional & Security Tests | `.venv312\Scripts\python.exe -m pytest --noconftest desktop_app/tests/test_step13a3_academic_student_comm.py -v -p no:cacheprovider` | **5 PASSED, 0 FAILED, 0 SKIPPED** |
| Step 13A.2 Core Regression Tests | `.venv312\Scripts\python.exe -m pytest --noconftest desktop_app/tests/test_step13a2_desktop_core.py -v -p no:cacheprovider` | **13 PASSED, 0 FAILED, 0 SKIPPED** |
| Existing Desktop Regression Suite | `.venv312\Scripts\python.exe -m pytest --noconftest backend/tests/test_desktop_app.py -v -p no:cacheprovider` | **10 PASSED, 0 FAILED, 0 SKIPPED** |
| Combined Offline Run | All 3 suites together (`--noconftest -p no:cacheprovider`) | **28 PASSED, 0 FAILED, 0 SKIPPED** (`1.65s`) |
| Live Desktop-to-VPS & DB Validation | Live `:5000` / `:5001` PostgreSQL integration | **DEFERRED** *(offline restriction)* |

---

## 3. Protected-File SHA-256 & Evidence Verification

- **Protected Non-Desktop Baseline (`step12_protected_hashes_before.json`):** `NON_DESKTOP_DIFFS = ['dist\\pyinst_debug.txt']` (0 unexpected modifications across `backend/`, `database/`, `mobile_app/`, `deployment/`, `build/`, `dist/AttendanceSystem.exe`, `erp_database/migrations/`, `erp_database/proposals/`, `AttendanceSystem.spec`).
- **Migrations & Staged Proposals:** **19** active SQL migrations (`001`–`019`) and **5** staged proposals (`020` & `021`) untouched.
- **Deferred Live Test Evidence:** `erp_backend/.pytest_cache/v/cache/lastfailed` (**29** entries) preserved.
