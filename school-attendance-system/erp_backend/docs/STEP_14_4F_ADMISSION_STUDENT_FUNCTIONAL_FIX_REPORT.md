# IndicPro ERP — Step 14.4F: Complete Admission & Student Management Functional Fix Report

## 1. Confirmed Contract Root Causes Resolved

1. **Missing `admission_no` & `admission_date` in Direct Admission & Conversion**
   - Direct admission (`POST /api/erp/admissions/applications` with `direct_admit: true`) failed with `Field 'admission_no' must be a string.` because `erp_students.html` had no manual `admission_no` input.
   - `Convert to Student` sent `{}` instead of prompting for required `admission_no` and optional `admission_date`, `section_id`, `roll_no`, `guardian_id`, `relationship`, and `is_emergency_contact`.
   - `ALLOWED_CREATE_FIELDS` in `erp_backend/app/services/admission_service.py` omitted `"admission_date"` and `create_application()` did not forward `admission_date` into `_convert_locked`.

2. **Broken Serialization Keys, Enums, and Address Display in Desktop UI**
   - `erp_students.html` read `a.application_code` and `a.status`, whereas `serialize_admission()` returns `application_no` and `admission_status`, hiding all admission workflow actions and showing `'—'`.
   - `adm_type` included invalid `"READMISSION"` (backend `VALID_ADMISSION_TYPES = {"NEW", "TRANSFER"}`).
   - `dir_status` filter used mismatched statuses (`TRANSFERRED`, `WITHDRAWN`, `GRADUATED`) instead of backend `VALID_STUDENT_STATUSES` (`ACTIVE`, `INACTIVE`, `TC_ISSUED`, `PASSED_OUT`, `DROPPED`).
   - `openStudentProfile` and `erp_documents.js` (`exportStudentProfilePDF`) read `.display` on `current_address`/`permanent_address` objects that use `address_line_1..country`.
   - Student exit lifecycle buttons invoked non-existent `/issue-tc`, `/drop`, `/activate` instead of backend routes `/transfer`, `/withdraw`, `/graduate`.
   - Annual Promotion UI sent incompatible flat keys instead of `source_enrollment_id` items and `preview_token` from `/api/desktop/erp/enrollments`.

3. **Multipart Category Forwarding & Admission Photo Carry-Over**
   - `desktop_app/erp_client.py` (`_raw_http`, `request`) now accepts `data=` alongside `files=`.
   - `desktop_app/erp_routes.py` (`proxy_admission_documents`, `proxy_student_documents`) forwards `category` and `set_as_student_photo`.
   - `StudentRepository.attach_admission_photo_from_files` links uploaded admission `PHOTO` files onto `students.photo_file_id` during application conversion.
   - `EnrollmentRepository.list_current_by_student_ids` + `StudentService.list_students` enriches directory rows with `current_enrollment` in a single batch query.

---

## 2. Files Modified / Added

- `erp_backend/app/services/admission_service.py` — Added `admission_date` to `ALLOWED_CREATE_FIELDS`, pre-validated `admission_no` / `admission_date`, forwarded `admission_date` on `direct_admit`, and linked admission `PHOTO` files on conversion.
- `erp_backend/app/repositories/student_repository.py` — Added `attach_admission_photo_from_files()`.
- `erp_backend/app/repositories/enrollment_repository.py` — Added `list_current_by_student_ids()`.
- `erp_backend/app/services/student_service.py` — Enriched `list_students()` with batched `current_enrollment`.
- `desktop_app/erp_client.py` — Added `data=` parameter to `_raw_http()` and `request()`.
- `desktop_app/erp_routes.py` — Forwarded `category` and `set_as_student_photo` in `proxy_admission_documents()` and `proxy_student_documents()`.
- `desktop_app/static/js/erp_documents.js` — Added `ErpDocs.formatAddress()`, updated `exportStudentProfilePDF()`, extended JPEG compression step `[0.82, 0.72, 0.60, 0.48, 0.36]`.
- `desktop_app/templates/erp_students.html` — Upgraded complete Admission, Application Edit/Convert, Student Directory, Student Profile View/Edit, Photo compression/upload & retry-without-duplicate-create, Document upload/download, Guardian Link/Create/Edit, Medical/Identifier gated editing, Lifecycle exits, Bulk Import & Promotion UI.
- `erp_backend/tests/test_step14_4f_admission_student_contracts.py` — Added 5 offline backend unit/contract tests.
- `desktop_app/tests/test_step14_4f_admission_student_ui.py` — Added 3 offline desktop proxy, HTML contract, and Node JS syntax tests.

---

## 3. Offline Verification Results

| Check | Result |
|---|---|
| `erp_backend\.venv\Scripts\python.exe -m compileall -q erp_backend\app desktop_app\erp_client.py desktop_app\erp_routes.py` | **PASS** (exit 0) |
| `node --check desktop_app\static\js\erp_documents.js` & inline `erp_students.html` JS | **PASS** |
| `erp_backend\.venv\Scripts\python.exe -m pytest -p no:cacheprovider erp_backend\tests\test_step14_4f_admission_student_contracts.py -v` | **5 PASSED, 0 FAILED** |
| `.venv312\Scripts\python.exe -m pytest --noconftest -p no:cacheprovider desktop_app\tests\test_step14_4f_admission_student_ui.py desktop_app\tests\test_step14_4d_permission_and_subscription_parity.py desktop_app\tests\test_step14_4a_platform_and_sidebar.py -v` | **10 PASSED, 0 FAILED** |
| `erp_backend\.pytest_cache\v\cache\lastfailed` count | **29 preserved** |

**Deferred / Not Run in This Checkpoint:**
- Live PostgreSQL execution and VPS staging end-to-end UI interaction with WebView2 / ES5-1002 test school remain deferred for manual staging testing.
- No migrations were modified or executed; no EXE/APK build or VPS deployment was performed.
