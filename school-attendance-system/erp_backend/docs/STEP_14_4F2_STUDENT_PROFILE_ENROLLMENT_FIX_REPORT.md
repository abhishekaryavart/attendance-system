# IndicPro ERP — Step 14.4F.2: Student & Admission Retrieval, Enrollment & Document Fix Report

## 1. Confirmed Root Causes (ES5-1002 End-to-End Audit)

1. **Blank Student Profile Modal (`openStudentProfile`)**
   - `GET /api/erp/students/<student_id>` returns `data = row` directly (`id`, `student_code`, `admission_no`, `first_name`, `full_name`, `current_enrollment`, etc.), **not** `{"student": row}`.
   - `desktop_app/templates/erp_students.html` extracted `const stu = stuD.student || {};`, producing an empty object `{}` on every load, leaving all form inputs blank, losing `stu.id`, and omitting `photo_file_id`.
   - `saveStudentProfileEdit` and `saveApplicationEdit` also contained a null/undefined coercion hazard (`(oldV || '').trim ? oldV.trim() : ...`) and missing structured address / previous-school inputs that risked `TypeError` or partial blanking when editing records.

2. **Missing Class / Section / Roll Number in Student Directory & Profile**
   - Live staging VPS backend was still running pre-Step-14.4F code without batched `current_enrollment` enrichment in `StudentService.list_students()`.
   - Additionally, `EnrollmentRepository.get_current_for_student` and `list_current_by_student_ids` filtered strictly on `ay.is_current = TRUE`, ignoring selected `academic_year_id` filters as well as `ACTIVE` or `UPCOMING` sessions whose `is_current` flag had not been toggled.

3. **Admission Applications View/Edit Data-Loading Issues**
   - `openApplicationModal` rendered only 7 fields, lacked structured address, gender, nationality, category, religion, mobile/email, previous school/TC, and flags, and did not display or link converted student photos/IDs for `ENROLLED` / Direct Admission applications.

4. **Missing Uploaded Admission Photographs & False `"No admission files uploaded yet."`**
   - Direct Admission uploaded photos under `owner_entity_type = 'STUDENT'` (`students.photo_file_id`), while `openApplicationModal` queried only `ADMISSION` documents (`GET /admissions/applications/<id>/documents`), showing no photo for Direct-Admitted applications.
   - `GET /students/<id>/documents` queried only `STUDENT` documents and omitted preserved `ADMISSION` files (including pre-Step-14.4F converted records whose `students.photo_file_id` remained `NULL`).
   - Replacing a converted student's photo in `FileStorageService.upload_student_file` previously soft-deleted `students.photo_file_id` blindly even when that `file_id` belonged to `ADMISSION`, risking loss of original application photo history.
   - `openApplicationModal` and `openStudentProfile` wrapped `/documents` (and secondary fetches) with `.catch(() => ({ documents: [] }))`, silently masking `403` (e.g. `FILES` module disabled for school `ES5-1002`), `401`, or `503` errors and rendering `"No admission files uploaded yet."`.

---

## 2. Files Modified & Corrected Contracts

### Backend (`erp_backend/`)
- [enrollment_repository.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/repositories/enrollment_repository.py)
  - Updated `get_current_for_student` and `list_current_by_student_ids` to accept optional `academic_year_id` (returning exact enrollment when filtered) and otherwise resolve `DISTINCT ON (se.student_id)` ordered by `ay.is_current DESC, (ay.status = 'ACTIVE') DESC, (ay.status = 'UPCOMING') DESC, (se.enrollment_status = 'ACTIVE') DESC, ay.start_date DESC, se.created_at DESC` — supporting `ACTIVE` and `UPCOMING` sessions without auto-activating sessions or creating duplicates.
- [student_service.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/student_service.py) & [students.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/api/students.py)
  - `GET /api/erp/students/<student_id>` accepts `?academic_year_id=`.
  - `StudentService.list_students` and `get_student` pass `academic_year_id` cleanly, retain flat `data=row` envelope on `get_student`, and perform read-only recovery of `photo_file_id` / `photo_download_url` from linked active `ADMISSION` `'PHOTO'` files on pre-fix records without mutating database state.
  - `GET /api/erp/students/<student_id>/documents` calls `FileStorageService.list_student_documents_with_admission()` (`include_admission=true` default), returning both `STUDENT` and origin `ADMISSION` documents in one tenant-scoped list without duplicating files or metadata.
- [file_repository.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/repositories/file_repository.py) & [file_storage_service.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/file_storage_service.py)
  - Added `list_active_photos_for_admissions` and `list_student_and_admission_files` with strict `school_id` scoping.
  - Fixed `upload_student_file` photo replacement so superseded `soft_delete` runs only when `old_row.owner_entity_type == clean_type`, preserving original `ADMISSION` document/photo history.
- [admission_service.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/admission_service.py)
  - `AdmissionService.get_application` now includes `converted_admission_no` and `converted_student_photo_file_id` alongside `converted_student_id` and `converted_student_code`.

### Desktop (`desktop_app/`)
- [erp_students.html](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/templates/erp_students.html)
  - Fixed student envelope extraction (`stuD.id ? stuD : stuD.student`) and failed-load handling (never opens an empty editable form on retrieval failure; provides Retry button).
  - Replaced silent `.catch()` document/medical/guardian wrappers with `safeOptionalApi()`, displaying real API errors (e.g. disabled `FILES` module) separately from true empty `[]` responses.
  - Added academic session badge (`[year_code]`) in Student Directory `Class / Sec / Roll` column and `?academic_year_id=` propagation on profile open.
  - Expanded both Student Profile Edit and Application Detail/Edit modals with full editable fields and strict diff-only `PATCH` payloads (`_buildAddrDiff`, safe `normOld`) to prevent blank overwrites.
  - Merged admission + converted student documents (deduplicated by `id`) and fallback image recovery in `openApplicationModal` while preserving Step 14.4F.1 camera capture/upload/compression/release workflows.

### Offline Test Suites Added
- [test_step14_4f2_retrieval_enrollment_documents.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/tests/test_step14_4f2_retrieval_enrollment_documents.py)
- [test_step14_4f2_retrieval_and_ui_flows.py](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/tests/test_step14_4f2_retrieval_and_ui_flows.py)

---

## 3. Offline Verification Results

| Check | Result |
|---|---|
| `compileall -q erp_backend\app desktop_app\erp_client.py desktop_app\erp_routes.py` | **PASS** (exit 0) |
| `node --check desktop_app\static\js\erp_documents.js` & inline `erp_students.html` JS | **PASS** (exit 0) |
| Backend: `test_step14_4f_admission_student_contracts.py` + `test_step14_4f2_retrieval_enrollment_documents.py` | **9 PASSED, 0 FAILED** (mocked repos/cursor) |
| Desktop: `test_step14_4f2_retrieval_and_ui_flows.py` + `test_step14_4f1_student_camera.py` + `test_step14_4f_admission_student_ui.py` + `test_step14_4d_permission_and_subscription_parity.py` + `test_step14_4a_platform_and_sidebar.py` | **14 PASSED, 0 FAILED** (Flask test client + mocked Node VM DOM/fetch/camera harness) |
| `erp_backend/.pytest_cache/v/cache/lastfailed` count | **29 preserved** |

**Deferred / Live Staging Validation Pending:**
- Actual live staging PostgreSQL & API end-to-end testing with `ES5-1002` in the Windows WebView2 desktop runtime (including physical webcam capture, PDF/Excel export of live records, and checking whether the `FILES` module is enabled for `ES5-1002` in staging Platform Console).

---

## 4. Backend Redeployment Requirement

- **YES — Backend redeployment (plus local Desktop restart) is required before retesting staging `ES5-1002`.**
- Reason: Even though desktop bug #1 (blank student profile unwrap) and #4 (merging converted student docs & surfacing `FILES` errors instead of swallowing them) were client/template fixes, the backend updates in `erp_backend/app/repositories/enrollment_repository.py`, `file_repository.py`, `services/student_service.py`, `services/file_storage_service.py`, `services/admission_service.py`, and `api/students.py` provide:
  1. Batched `ACTIVE` / `UPCOMING` / session-filtered Class/Section/Roll numbers in Student Directory and Profile (`list_current_by_student_ids`, `get_current_for_student`),
  2. Read-only recovery of pre-existing converted students' admission photos,
  3. Merged `ADMISSION` + `STUDENT` document listing without deleting original `ADMISSION` photo history, and
  4. `converted_student_photo_file_id` & `converted_admission_no` on `GET /api/erp/admissions/applications/<id>`.
- Also ensure in staging Platform Console for school `ES5-1002` that the **`FILES`** module is enabled alongside **`ADMISSION`** and **`STUDENTS`**, because file upload, listing, and photo download endpoints enforce `@require_entitlement("FILES", domain_scope="ERP")`.
