# STEP 7H — Comprehensive Admission Fields and Final Acceptance Audit

> **Date:** 2026-12-03  
> **Scope:** Independent schema, service, API, bulk import, file storage, RBAC, and regression-test audit of Step 7 Student Management (`003_files.sql`, `005_students.sql`, `015_student_management_extensions.sql`, `erp_backend/app/`, and `erp_backend/tests/`) against the comprehensive Step 7H student admission specification.  
> **Status:** **AUDIT COMPLETE — Migration `016` Proposal Prepared (NOT Created or Applied; Step 8 NOT Started)**

---

## 1. Exact Database & Code Schema Inventory

The following tables document every column currently present in `003_files.sql`, `005_students.sql`, and `015_student_management_extensions.sql`, verified line-by-line against `AdmissionRepository`, `StudentRepository`, `GuardianRepository`, `EnrollmentRepository`, `FileRepository`, `StudentService`, `AdmissionService`, `GuardianService`, `EnrollmentService`, `StudentImportService`, `FileStorageService`, and Step 7 blueprints.

### 1.1 `admission_applications` (`005_students.sql`)

| Table | Column | Data Type | Null / Req | Default | DB / Service Validation Rules | API Input Support | API Response Support | CSV/XLSX Import |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `admission_applications` | `id` | `UUID` | NOT NULL (PK) | `gen_random_uuid()` | Server-generated PK | No | Yes | No |
| `admission_applications` | `school_id` | `UUID` | NOT NULL | None | FK `school_registry(id)` + tenant isolation | Enforced from JWT | Yes | From JWT |
| `admission_applications` | `application_no` | `VARCHAR(40)` | NOT NULL | None | Unique (`uq_admission_apps_school_no`), generated via `IDGenerator('APPLICATION')` | No (server-gen) | Yes | No |
| `admission_applications` | `academic_year_id` | `UUID` | NOT NULL | None | Composite FK `(school_id, academic_year_id)`, non-closed session | Yes (POST/PATCH) | Yes (`+ code`) | N/A (`academic_year_code`) |
| `admission_applications` | `applied_class_id` | `UUID` | NOT NULL | None | Composite FK `(school_id, applied_class_id)`, active class | Yes (POST/PATCH) | Yes (`+ code/name`) | N/A (`class_code`) |
| `admission_applications` | `student_name` | `VARCHAR(150)` | NOT NULL | None | Non-empty string `1..150` chars | Yes (POST/PATCH) | Yes | Maps via `full_name` |
| `admission_applications` | `date_of_birth` | `DATE` | Nullable | `NULL` | ISO `YYYY-MM-DD` date parse | Yes (POST/PATCH) | Yes | Yes |
| `admission_applications` | `gender` | `VARCHAR(20)` | Nullable | `NULL` | `IN ('MALE', 'FEMALE', 'OTHER')` | Yes (POST/PATCH) | Yes | Yes |
| `admission_applications` | `guardian_name` | `VARCHAR(120)` | NOT NULL | None | Non-empty string `1..120` chars | Yes (POST/PATCH) | Yes | Yes |
| `admission_applications` | `guardian_phone` | `VARCHAR(20)` | NOT NULL | None | Non-empty string `1..20` chars | Yes (POST/PATCH) | Yes | Yes |
| `admission_applications` | `guardian_email` | `VARCHAR(255)` | Nullable | `NULL` | Non-empty string `<= 255` when supplied | Yes (POST/PATCH) | Yes | Yes |
| `admission_applications` | `address` | `TEXT` | Nullable | `NULL` | Free-text flat address | Yes (POST/PATCH) | Yes | Yes |
| `admission_applications` | `previous_school` | `VARCHAR(200)` | Nullable | `NULL` | String `<= 200` chars | Yes (POST/PATCH) | Yes | Yes |
| `admission_applications` | `admission_status` | `VARCHAR(30)` | NOT NULL | `'APPLIED'` | `IN ('INQUIRY','APPLIED','DOCUMENTS_VERIFIED','APPROVED','ENROLLED','REJECTED','WITHDRAWN')` | POST (`INQUIRY`/`APPLIED` only) + state actions | Yes | No |
| `admission_applications` | `application_fee_amount` | `NUMERIC(12,2)` | NOT NULL | `0.00` | `>= 0` (Step 8 fee scope — intentionally excluded from Step 7 API writes) | No | No (`AdmissionRow` holds only) | No |
| `admission_applications` | `reviewed_by` | `UUID` | Nullable | `NULL` | Populated server-side from JWT actor | No | Yes | No |
| `admission_applications` | `reviewed_at` | `TIMESTAMPTZ` | Nullable | `NULL` | Set to `CURRENT_TIMESTAMP` on status change | No | Yes | No |
| `admission_applications` | `remarks` | `TEXT` | Nullable | `NULL` | `<= 500` chars; mandatory for `/reject` | Yes (POST/PATCH/transitions) | Yes | No |
| `admission_applications` | `created_at` | `TIMESTAMPTZ` | NOT NULL | `CURRENT_TIMESTAMP` | Server timestamp | No | Yes | No |
| `admission_applications` | `updated_at` | `TIMESTAMPTZ` | NOT NULL | `CURRENT_TIMESTAMP` | Trigger `erp_set_updated_at()` | No | Yes | No |

### 1.2 `students` (`005_students.sql` + `015_student_management_extensions.sql`)

| Table | Column | Data Type | Null / Req | Default | DB / Service Validation Rules | API Input Support | API Response Support | CSV/XLSX Import |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `students` | `id` | `UUID` | NOT NULL (PK) | `gen_random_uuid()` | Server-generated PK | No | Yes | No |
| `students` | `school_id` | `UUID` | NOT NULL | None | FK `school_registry(id)` + tenant isolation | Enforced from JWT | Yes | From JWT |
| `students` | `student_code` | `VARCHAR(40)` | NOT NULL | None | Unique (`uq_students_school_code`), `IDGenerator('STUDENT')`, immutable trigger (`trg_students_immutable_ids`) | No | Yes (`minimal` + full) | Server-generated |
| `students` | `admission_no` (`015`) | `VARCHAR(40)` | Nullable | `NULL` | `chk_students_admission_no_nonblank`, `uq_students_school_admission_no`, immutable once non-NULL (`trg_students_immutable_ids`) | Yes on convert/direct; one-time backfill if NULL | Yes (`minimal` + full) | Yes (mandatory in CSV/XLSX) |
| `students` | `admission_application_id` | `UUID` | Nullable | `NULL` | Composite FK + partial unique `uq_students_school_application` (`015`) | Server-linked on conversion | Yes (full only) | No (`NULL`) |
| `students` | `first_name` | `VARCHAR(80)` | NOT NULL | None | `1..80` chars (auto-split from `student_name`/`full_name` on convert/import) | Yes (PATCH) | Yes (full only) | Derived from `full_name` |
| `students` | `middle_name` | `VARCHAR(80)` | Nullable | `NULL` | `<= 80` chars | Yes (PATCH) | Yes (full only) | Derived from `full_name` |
| `students` | `last_name` | `VARCHAR(80)` | Nullable | `NULL` | `<= 80` chars | Yes (PATCH) | Yes (full only) | Derived from `full_name` |
| `students` | `full_name` | `VARCHAR(200)` | NOT NULL | None | `1..200` chars | Yes (PATCH) | Yes (`minimal` + full) | Yes (mandatory) |
| `students` | `date_of_birth` | `DATE` | Nullable | `NULL` | ISO `YYYY-MM-DD` date | Yes (PATCH) | Yes (full only) | Yes |
| `students` | `gender` | `VARCHAR(20)` | Nullable | `NULL` | `IN ('MALE','FEMALE','OTHER')` | Yes (PATCH) | Yes (full only) | Yes |
| `students` | `blood_group` | `VARCHAR(10)` | Nullable | `NULL` | **GAP:** No enum CHECK or value allowlist (`<= 10` chars only) | Yes (PATCH) | Yes (full only) | No |
| `students` | `category` | `VARCHAR(30)` | Nullable | `NULL` | String `<= 30` chars | Yes (PATCH) | Yes (full only) | No |
| `students` | `religion` | `VARCHAR(40)` | Nullable | `NULL` | String `<= 40` chars | Yes (PATCH) | Yes (full only) | No |
| `students` | `aadhaar_last4` | `VARCHAR(4)` | Nullable | `NULL` | `~ '^[0-9]{4}$'` | **No** | **No** (`StudentRow` reads only) | No |
| `students` | `mobile` (`015`) | `VARCHAR(20)` | Nullable | `NULL` | String `<= 20` chars | Yes (convert/PATCH) | Yes (full only) | Yes |
| `students` | `email` (`015`) | `VARCHAR(255)` | Nullable | `NULL` | String `<= 255` chars | Yes (convert/PATCH) | Yes (full only) | Yes |
| `students` | `previous_school` (`015`) | `VARCHAR(200)` | Nullable | `NULL` | String `<= 200` chars | Yes (convert/PATCH) | Yes (full only) | Yes |
| `students` | `address` | `TEXT` | Nullable | `NULL` | Free-text flat address | Yes (PATCH/from app) | Yes (full only) | Yes |
| `students` | `city` | `VARCHAR(100)` | Nullable | `NULL` | String `<= 100` chars | Yes (convert/PATCH) | Yes (full only) | No |
| `students` | `state` | `VARCHAR(100)` | Nullable | `NULL` | String `<= 100` chars | Yes (convert/PATCH) | Yes (full only) | No |
| `students` | `pincode` | `VARCHAR(10)` | Nullable | `NULL` | String `<= 10` chars | Yes (convert/PATCH) | Yes (full only) | No |
| `students` | `admission_date` | `DATE` | NOT NULL | `CURRENT_DATE` | ISO date on convert | Yes (convert) | Yes (`minimal` + full) | Default `CURRENT_DATE` |
| `students` | `photo_file_id` | `UUID` | Nullable | `NULL` | Composite FK `(school_id, photo_file_id) -> files` | Updated via `/photo` upload | Yes (full only) | No |
| `students` | `status` | `VARCHAR(20)` | NOT NULL | `'ACTIVE'` | `IN ('ACTIVE','INACTIVE','TC_ISSUED','PASSED_OUT','DROPPED')` | Via `/transfer`,`/withdraw`,`/graduate` or `COMPLETE` only | Yes (`minimal` + full) | Default `'ACTIVE'` |
| `students` | `lifecycle_effective_date` (`015`) | `DATE` | Nullable | `NULL` | ISO date on exit lifecycle | Yes on exit actions | Yes (full only) | No |
| `students` | `lifecycle_reason` (`015`) | `VARCHAR(255)` | Nullable | `NULL` | Mandatory `1..255` chars on exit lifecycle | Yes on exit actions | Yes (full only) | No |
| `students` | `is_test` | `BOOLEAN` | NOT NULL | `FALSE` | Mirrored from `school_registry.is_test` | No | No (`StudentRow` internal) | Mirrored |
| `students` | `created_at` / `updated_at` | `TIMESTAMPTZ` | NOT NULL | `CURRENT_TIMESTAMP` | `erp_set_updated_at()` trigger | No | Yes (full only) | No |

### 1.3 `guardians` and `student_guardians` (`005_students.sql` + `015_student_management_extensions.sql`)

| Table | Column | Data Type | Null / Req | Default | DB / Service Validation Rules | API Input Support | API Response Support | CSV/XLSX Import |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `guardians` | `id` | `UUID` | NOT NULL (PK) | `gen_random_uuid()` | Server-generated | No | Yes | No |
| `guardians` | `school_id` | `UUID` | NOT NULL | None | FK `school_registry(id)` | From JWT | Yes | From JWT |
| `guardians` | `full_name` | `VARCHAR(120)` | NOT NULL | None | Non-empty `1..120` chars | Yes (POST/PATCH) | Yes (`minimal` + full) | Yes (`guardian_name`) |
| `guardians` | `mobile` | `VARCHAR(20)` | NOT NULL | None | Non-empty `1..20` chars (never auto-merged) | Yes (POST/PATCH) | Yes (`minimal` + full) | Yes (`guardian_phone`) |
| `guardians` | `alternate_mobile` | `VARCHAR(20)` | Nullable | `NULL` | `<= 20` chars | Yes (POST/PATCH) | Yes (full only) | No |
| `guardians` | `email` | `VARCHAR(255)` | Nullable | `NULL` | `<= 255` chars | Yes (POST/PATCH) | Yes (full only) | Yes (`guardian_email`) |
| `guardians` | `occupation` | `VARCHAR(100)` | Nullable | `NULL` | `<= 100` chars | Yes (POST/PATCH) | Yes (full only) | No |
| `guardians` | `address` | `TEXT` | Nullable | `NULL` | Text address | Yes (POST/PATCH) | Yes (full only) | Reuses student `address` |
| `guardians` | `is_active` | `BOOLEAN` | NOT NULL | `TRUE` | Boolean; inactive excluded from siblings/new links | Yes (PATCH) | Yes (`minimal` + full) | Default `TRUE` |
| `guardians` | `created_at` / `updated_at` | `TIMESTAMPTZ` | NOT NULL | `CURRENT_TIMESTAMP` | Server timestamp / trigger | No | Yes (full only) | No |
| `student_guardians` | `id` | `UUID` | NOT NULL (PK) | `gen_random_uuid()` | Server-generated | No | Yes | No |
| `student_guardians` | `school_id`, `student_id`, `guardian_id` | `UUID` | NOT NULL | None | Composite FKs + `uq_student_guardians_active_pair` (`WHERE is_active=TRUE`) | `guardian_id` + `confirm_existing_guardian` | Yes | Linked on execute |
| `student_guardians` | `relationship` | `VARCHAR(30)` | NOT NULL | None | `IN ('FATHER','MOTHER','GUARDIAN','OTHER')` | Yes (POST/PATCH) | Yes (`minimal` + full) | Yes (`guardian_relationship`) |
| `student_guardians` | `is_primary_contact` | `BOOLEAN` | NOT NULL | `FALSE` | Forced `FALSE` when `is_active = FALSE` | Yes (POST/PATCH) | Yes (`minimal` + full) | `TRUE` on import |
| `student_guardians` | `is_fee_payer` | `BOOLEAN` | NOT NULL | `FALSE` | Forced `FALSE` when `is_active = FALSE` | Yes (POST/PATCH) | Yes (`minimal` + full) | `TRUE` on import |
| `student_guardians` | `can_pickup` | `BOOLEAN` | NOT NULL | `TRUE` | Boolean | Yes (POST/PATCH) | Yes (full only) | Default `TRUE` |
| `student_guardians` | `is_active` (`015`) | `BOOLEAN` | NOT NULL | `TRUE` | Soft-end history preservation (`chk_sg_ended_consistency`) | Yes (PATCH) | Yes (`minimal` + full) | Default `TRUE` |
| `student_guardians` | `ended_at`, `ended_by`, `end_reason` (`015`) | `TIMESTAMPTZ` / `UUID` / `VARCHAR(200)` | Nullable | `NULL` | `ended_at` required iff `is_active = FALSE` | `end_reason` (PATCH) | Yes (full only) | No |
| `student_guardians` | `created_at` / `updated_at` | `TIMESTAMPTZ` | NOT NULL | `CURRENT_TIMESTAMP` | Server timestamp / trigger | No | `created_at` | No |

### 1.4 `student_enrollments` (`005_students.sql` + `015_student_management_extensions.sql`) & `files` (`003_files.sql`)

| Table | Column | Data Type | Null / Req | Default | DB / Service Validation Rules | API Input Support | API Response Support | CSV/XLSX Import |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `student_enrollments` | `id` | `UUID` | NOT NULL (PK) | `gen_random_uuid()` | Server-generated | No | Yes | No |
| `student_enrollments` | `school_id` | `UUID` | NOT NULL | None | FK `school_registry(id)` | From JWT | Yes | From JWT |
| `student_enrollments` | `student_id` | `UUID` | NOT NULL | None | Composite FK `students` | Yes (POST) | Yes | Created/linked |
| `student_enrollments` | `academic_year_id` | `UUID` | NOT NULL | None | `uq_enrollments_student_year`, trigger blocks `CLOSED` inserts | Yes (POST) | Yes (`+ code/status`) | Via `academic_year_code` |
| `student_enrollments` | `class_id` | `UUID` | NOT NULL | None | Active class FK | Yes (POST/PATCH) | Yes (`+ code/name`) | Via `class_code` |
| `student_enrollments` | `section_id` | `UUID` | Nullable | `NULL` | Active section belonging to `class_id`, capacity lock | Yes (POST/PATCH/promo) | Yes (`+ name`) | Via `section_name` |
| `student_enrollments` | `roll_no` | `VARCHAR(20)` | Nullable | `NULL` | Non-blank trimmed (`chk_enrollments_roll_no_nonblank`); `uq_enrollments_section_roll_no` & `uq_enrollments_class_roll_no` (`015`, exact-case) | Yes (POST/PATCH/promo) | Yes | Yes |
| `student_enrollments` | `enrollment_status` | `VARCHAR(20)` | NOT NULL | `'ACTIVE'` | `IN ('ACTIVE','PROMOTED','DETAINED','TRANSFERRED','COMPLETED')`; Option A trigger guards CLOSED transitions | Via promotion/lifecycle only | Yes | `'ACTIVE'` |
| `student_enrollments` | `enrolled_date` | `DATE` | NOT NULL | `CURRENT_DATE` | Immutable in `CLOSED` session | Yes (POST) | Yes | Default `CURRENT_DATE` |
| `student_enrollments` | `promoted_from_enrollment_id` | `UUID` | Nullable | `NULL` | Trigger validates same student/school, acyclic lineage, strictly later session start | Set by promotion engine | Yes | No (`NULL`) |
| `student_enrollments` | `promotion_decision` (`015`) | `VARCHAR(20)` | Nullable | `NULL` | `IN ('PENDING','HOLD','PROMOTE','REPEAT','COMPLETE')` + consistency constraint | Via promotion API | Yes (full only) | No |
| `student_enrollments` | `promotion_remarks` (`015`) | `VARCHAR(255)` | Nullable | `NULL` | `<= 255` chars | Via promotion API | Yes (full only) | No |
| `student_enrollments` | `promoted_by`, `promoted_at`, `decision_updated_at` (`015`) | `UUID` / `TIMESTAMPTZ` | Nullable | `NULL` | Populated server-side on promotion actions | No | Yes (full only) | No |
| `student_enrollments` | `created_at` / `updated_at` | `TIMESTAMPTZ` | NOT NULL | `CURRENT_TIMESTAMP` | Server timestamp / trigger | No | Yes (full only) | No |
| `files` (`003`) | `id`..`updated_at` (19 cols) | Mixed | `PRIVATE` | `LOCAL` | `owner_entity_type IN ('STUDENT','ADMISSION',...)` (no `'GUARDIAN'`), `category IN ('PHOTO','DOCUMENT','ID_PROOF','BIRTH_CERT','TC',...,'OTHER')` (no `PREVIOUS_MARKSHEET`/`ADDRESS_PROOF`); `storage_key` never exposed | Upload multipart `file` | Safe metadata + `/api/erp/files/<id>/download` | No |

---

## 2. Step 7H Field Completeness Matrix (Existing vs Missing)

### 2.1 Comprehensive Personal Information (Prompt Section 3)

| Requirement | Status | Current Implementation & Gaps |
| :--- | :---: | :--- |
| Student full name | **PASS** | `admission_applications.student_name`, `students.(first_name, middle_name, last_name, full_name)`, CSV/XLSX `full_name`. |
| Date of birth | **PASS** | `admission_applications.date_of_birth`, `students.date_of_birth`, CSV/XLSX `date_of_birth`. |
| Gender | **PASS** | `MALE \| FEMALE \| OTHER` validated across admissions, students, and bulk import. |
| Blood group (`A+, A-, B+, B-, AB+, AB-, O+, O-, Unknown`) | **PARTIAL** | Column exists on `students` only (`VARCHAR(10)`); missing on `admission_applications`; lacks DB/API enum validation restricting values to the 9 approved labels. |
| Nationality | **MISSING** | Not present on `admission_applications` or `students`. |
| Religion (optional) | **PARTIAL** | Optional on `students` (excluded from `TEACHER`/`CASHIER` minimal views), missing on `admission_applications`. |
| Social category (optional) | **PARTIAL** | Optional on `students` (excluded from `TEACHER`/`CASHIER` minimal views), missing on `admission_applications`. |
| Identification mark | **MISSING** | Not present on `admission_applications` or `students`. |
| Student mobile number & email | **PARTIAL** | Implemented on `students` (`015`) + CSV/XLSX import; missing on `admission_applications`. |
| Student photograph | **PASS** | Validated Pillow EXIF-stripped upload (`PHOTO`, `<= 800x800`) stored privately in `files` + linked via `students.photo_file_id`. |

### 2.2 Current & Permanent Address (Prompt Section 4)

| Requirement | Status | Current Implementation & Gaps |
| :--- | :---: | :--- |
| Two independent structured addresses (Current & Permanent) | **MISSING** | `admission_applications` has only flat `address`; `students` has flat `address`, `city`, `state`, `pincode`. Neither supports structured `address_line_1`, `address_line_2`, `village_or_locality`, `city`, `district`, `state`, `pincode`, `country` for both Current and Permanent addresses. |
| `same_as_current_address` copy-and-keep-independent behavior | **MISSING** | No `same_as_current_address` flag or copy-on-save API support. |

### 2.3 Parent & Guardian Information (Prompt Section 5)

| Requirement | Status | Current Implementation & Gaps |
| :--- | :---: | :--- |
| Name, relationship, occupation, mobile, alternate_mobile, email, address | **PASS** | Implemented cleanly in `guardians` + `student_guardians` without duplicating parent columns on `students`; preserves sibling links and relationship history. |
| `is_primary_contact`, `is_fee_payer`, `can_pickup` | **PASS** | Implemented in `student_guardians` with soft-end deactivation constraint `chk_sg_inactive_not_active_contact`. |
| Guardian emergency contact flag | **MISSING** | `student_guardians` lacks `is_emergency_contact` boolean flag. |
| Guardian photograph | **MISSING** | `003_files.sql` `owner_entity_type` lacks `'GUARDIAN'`, `guardians` has no `photo_file_id`, and `FileStorageService` accepts only `STUDENT`/`ADMISSION`. |

### 2.4 Medical & Emergency Information (Prompt Section 6)

| Requirement | Status | Current Implementation & Gaps |
| :--- | :---: | :--- |
| Allergies, conditions, regular medication, special requirements, disability/accessibility | **MISSING** | None of these columns or restricted medical profile storage exist. |
| Emergency contact name, relationship, number | **MISSING** | Not implemented on medical/emergency profile. |
| Dedicated medical authorization & exclusion from general lists/exports/cashiers | **MISSING** | No `students:medical:read`/`manage` RBAC permissions or dedicated isolated medical table; `blood_group` currently returns in standard `GET /students/<id>` for `TEACHER_ADMIN`. |

### 2.5 Previous School & Government Identifiers (Prompt Section 7)

| Requirement | Status | Current Implementation & Gaps |
| :--- | :---: | :--- |
| Previous school name | **PASS** | Implemented across `admission_applications`, `students`, and CSV/XLSX import. |
| Previous school address, previous class, previous board, TC number, TC date | **MISSING** | Not present on `admission_applications` or `students`. |
| PEN number (UDISE+), APAAR ID (optional & restricted) | **MISSING** | Not present; `aadhaar_last4` exists in `005` only and is neither writable nor returned. |

### 2.6 Additional Admission Information (Prompt Section 8)

| Requirement | Status | Current Implementation & Gaps |
| :--- | :---: | :--- |
| Admission remarks | **PASS** | Implemented on `admission_applications.remarks`. |
| Admission type (`NEW` \| `TRANSFER`), `transport_required`, `hostel_required` | **MISSING** | Preference flags and `admission_type` not present on `admission_applications` or `students`. |

### 2.7 Document Management (Prompt Section 9)

| Requirement | Status | Current Implementation & Gaps |
| :--- | :---: | :--- |
| Student photo, birth certificate, TC, identity proof, other approved docs | **PASS** | Enforced private storage (`ERP_STORAGE_ROOT`), owner validation, cross-school `404`, authenticated download (`nosniff`). |
| Guardian photograph | **MISSING** | `'GUARDIAN'` missing from `files.owner_entity_type`. |
| Previous school marksheet & address proof | **MISSING** | `'PREVIOUS_MARKSHEET'` and `'ADDRESS_PROOF'` missing from `files.category` CHECK constraint and `FileStorageService.ALLOWED_STUDENT_CATEGORIES`. |

---

## 3. Requirement-to-Test Coverage Matrix (Prompt Section 10)

| Requirement | Implementation File(s) | Test Function | Key Actual Assertion(s) | Status |
| :--- | :--- | :--- | :--- | :---: |
| Concurrent duplicate admission conversion | `015` (`uq_students_school_application`), `admission_service.py` | `test_09_migration_015::check_admission_no_and_concurrent_conversion`; `test_step7_admissions_students_guardians::test_admission_conversion_idempotency_concurrency_and_direct_admit` | 4-thread `Barrier(4)` expects `sorted(statuses) == [201, 409, 409, 409]`; SQL 2-thread `try_convert` yields `[True, False]`. | **PASS** |
| Admission number immutability | `015` (`trg_students_immutable_ids`), `student_service.py` | `test_09_migration_015::check_admission_no_and_concurrent_conversion`; `test_step7_admissions_students_guardians::test_student_profiles_private_files_exif_bomb_and_scoping` | SQL backfill `NULL->ADM-LEG-01` succeeds, second edit raises `psycopg2.Error`; API `PATCH` returns `409`. | **PASS** |
| Guardian relationship history | `015` (`student_guardians`), `guardian_service.py` | `test_09_migration_015::check_guardian_history_and_roll_concurrency`; `test_step7_admissions_students_guardians::test_guardians_history_duplicate_confirmation_and_siblings` | Soft-end link sets `is_active=FALSE`; relink succeeds without deleting history (`include_history=true` has `+1` row); inactive link rejected `404`. | **PASS** |
| Roll uniqueness WITH & WITHOUT sections | `015` (`uq_enrollments_section_roll_no`, `uq_enrollments_class_roll_no`), `enrollment_service.py` | `test_step7_enrollments_import_promotion::test_enrollment_uniqueness_and_concurrent_capacity_and_roll_races`; `test_step7h_security_regression::test_class_without_section_roll_uniqueness_race_and_historical_roll_preservation` | With-section 3-thread race -> `[201, 409, 409]`; without-section `section_id=None` duplicate -> `409` & 2-thread race -> `[200, 409]`. *(Case-sensitivity mismatch noted in §4.)* | **PARTIAL** |
| Historical roll number preservation | `015`, `enrollment_service.py`, `student_promotion_service.py` | `test_step7h_security_regression::test_class_without_section_roll_uniqueness_race_and_historical_roll_preservation` | After promoting `s1` (`NOSEC-01`) into `ay_dest`, assigning `NOSEC-01` to `s2` in `ay_src` remains blocked `409`. | **PASS** |
| Section capacity concurrency | `enrollment_repository.py` (`lock_section_allocation`), `enrollment_service.py` | `test_step7_enrollments_import_promotion::test_enrollment_uniqueness_and_concurrent_capacity_and_roll_races` | `capacity=2` with 4-thread `Barrier(4)` yields `sorted(statuses) == [200, 200, 409, 409]`. | **PASS** |
| Promotion from closed sessions (Option A) | `015` (`erp_validate_student_enrollment_integrity`), `student_promotion_service.py` | `test_09_migration_015::check_option_a_closed_session_and_lineage`; `test_step7_enrollments_import_promotion::test_promotion_option_a_closed_session_rollover_and_terminal_graduation` | Closing `ay_src` blocks ordinary `PATCH` (`409`), while `/promotion/execute` transitions `PROMOTED`/`COMPLETED` & updates terminal student `PASSED_OUT`. | **PASS** |
| Closed-session placement immutability | `015` (`CLOSED_SESSION_PLACEMENT_IMMUTABLE`), `enrollment_service.py` | `test_09_migration_015::check_option_a_closed_session_and_lineage`; `test_step7h_security_regression::test_class_without_section_roll_uniqueness_race_and_historical_roll_preservation` | Changing `class_id`/`section_id`/`roll_no` in `CLOSED` session fails (`409`/DB error); original placement unchanged after promotion. | **PASS** |
| Persistent `HOLD` decisions | `student_promotion_service.py` | `test_step7h_security_regression::test_concurrent_duplicate_promotion_hold_persistence_expiry_and_stale_preview` | `HOLD` leaves `enrollment_status == 'ACTIVE'`, `promotion_decision == 'HOLD'`, `promoted_at is None`, total student enrollments `== 1`. | **PASS** |
| Promotion lineage & cycle guards | `015`, `student_promotion_service.py` | `test_step7_enrollments_import_promotion::test_promotion_option_a_closed_session_rollover_and_terminal_graduation` | Asserts `dest_enr["promoted_from_enrollment_id"] == s_promo["enrollment_id"]`; SQL `015` validates cycle/same-student/session ordering. | **PASS** |
| Concurrent duplicate promotion | `student_promotion_service.py`, `enrollment_repository.py` (`FOR UPDATE`) | `test_step7h_security_regression::test_concurrent_duplicate_promotion_hold_persistence_expiry_and_stale_preview` | 2-thread `Barrier(2)` with two distinct valid preview tokens yields `sorted(promo_codes) == [200, 409]`. | **PASS** |
| Promotion preview expiry & stale preview | `student_promotion_service.py` (`_verify_preview_token`, `_state_fingerprint`) | `test_step7h_security_regression::test_concurrent_duplicate_promotion_hold_persistence_expiry_and_stale_preview` | Past `exp` token rejected `409`; changing class progression between preview and execute rejected `409`. | **PASS** |
| Import idempotency & conflicts | `student_import_service.py`, `015` (`uq_import_batches_school_idempotency`) | `test_step7_enrollments_import_promotion::test_bulk_import_csv_xlsx_formula_and_idempotency`; `test_step7h_security_regression::test_import_expiry_idempotency_conflict_file_limits_and_teacher_list_scoping` | Replay returns `idempotent_replay=True`; same `idempotency_key` on different batch rejected `409`; re-run without key rejected `409`. | **PASS** |
| Import preview expiry | `student_import_service.py` | `test_step7h_security_regression::test_import_expiry_idempotency_conflict_file_limits_and_teacher_list_scoping` | Expired `preview_expires_at` rejected `409`. | **PASS** |
| CSV formula injection protection | `student_import_service.py` (`_normalize_cell_str`, `_neutralize_csv_cell`) | `test_step7_enrollments_import_promotion::test_bulk_import_csv_xlsx_formula_and_idempotency` | Input `=CMD(...)` rejected `400`; error export neutralizes `+IMP-BAD` to `'+IMP-BAD`. | **PASS** |
| XLSX decompression protection | `student_import_service.py` (`MAX_XLSX_ZIP_ENTRIES`, `MAX_XLSX_UNCOMPRESSED_BYTES`) | `test_step7_enrollments_import_promotion::test_bulk_import_csv_xlsx_formula_and_idempotency` | `>200` ZIP entries rejected `400`. | **PASS** |
| Image validation (EXIF/size/bomb) | `file_storage_service.py` (`warnings.simplefilter('error', DecompressionBombWarning)`) | `test_step7_admissions_students_guardians::test_student_profiles_private_files_exif_bomb_and_scoping`; `test_step7h_security_regression::...` | EXIF camera tags stripped (`len(getexif())==0`), clamped `<= 800x800`, 15MP PNG rejected `400` with 0 warnings, `.exe` rejected `400`, oversized PDF rejected `400`. | **PASS** |
| Private file access & module gates | `students.py`, `admissions.py`, `file_storage_service.py` | `test_step7_admissions_students_guardians::test_student_profiles_private_files_exif_bomb_and_scoping`; `test_step7h_security_regression::...` | `nosniff`, `private` storage, cross-school `404`, `ADMISSION` doc upload/download, `FILES` disabled returns `403`. | **PASS** |
| Lifecycle history preservation | `student_service.py`, `erp_audit_logs` | `test_step7_enrollments_import_promotion::test_student_transfer_withdraw_graduate_and_pagination_bounds` | `TRANSFER`, `WITHDRAW`, `GRADUATE` (terminal enforcement `409`/`200`), `/promotion-history` lists immutable `STUDENT_GRADUATED` events. | **PASS** |
| Teacher access scoped to academic assignments | `student_repository.py`, `enrollment_repository.py`, `student_service.py` | `test_step7_admissions_students_guardians::test_student_profiles_private_files...`; `test_step7h_security_regression::...` | `GET /students` and `GET /enrollments` return strictly assigned section `sec_1a` only; `sec_1b` profile/enrollment/history return `403`; docs `403`. | **PASS** |
| Cashier access restricted to minimal reference | `student_service.py`, `guardian_service.py`, `permissions.py` | `test_step7_admissions_students_guardians::test_student_profiles_private_files...` & `test_guardians_history...` | `GET /students/<id>` omits `blood_group`/`address`; `PATCH` returns `403`; documents/downloads return `403`; guardian writes `403`. | **PASS** |
| Subscription & module enforcement | `decorators.py`, `admissions.py`, `students.py` | `test_step7_admissions_students_guardians::test_step7_rbac_entitlements_subscription_and_isolation` | Disabling `STUDENTS` blocks conversion & `/students` (`403`) while `ADMISSION` works; expired `ERP` sub blocks Step 7 even with active `ATTENDANCE`; `READ_ONLY` allows `GET` & blocks `POST`. | **PASS** |

---

## 4. Security & Integrity Findings (Mismatches Reported Explicitly)

1. **`uq_enrollments_active_roll_no` vs Actual Migration `015` Indexes (Reported Mismatch):**
   - `STEP_7_IMPLEMENTATION_REPORT.md` and `STUDENT_ENROLLMENT.md` cited an index named `uq_enrollments_active_roll_no` over `(school_id, academic_year_id, class_id, COALESCE(section_id, NIL_UUID), LOWER(BTRIM(roll_no)))`.
   - **Actual `015` SQL:** Created **two** indexes — `uq_enrollments_section_roll_no` (`WHERE section_id IS NOT NULL AND roll_no IS NOT NULL`) and `uq_enrollments_class_roll_no` (`WHERE section_id IS NULL AND roll_no IS NOT NULL`) — on exact-case `roll_no` (**NOT** `LOWER(BTRIM(roll_no))`), covering all enrollment statuses (`ACTIVE`, `PROMOTED`, `DETAINED`, `TRANSFERRED`, `COMPLETED`).
   - **Impact:** Historical roll numbers ARE protected against overwriting within the same session (and `section_id IS NULL` uniqueness is enforced separately), **but** `'r01'` and `'R01'` are not normalized case-insensitively at the DB/import layer, and `STUDENT_IMPORT.md` referenced `section_code` instead of actual `section_name`.
2. **`blood_group` Lack of Allowlist Constraint:** Currently `VARCHAR(10)` without validating the 9 approved labels (`A+, A-, B+, B-, AB+, AB-, O+, O-, Unknown`).
3. **Sensitive Attribute Separation:** `religion` and `category` exist on `students` (hidden from `TEACHER` and `CASHIER`), whereas Step 7H medical fields and government identifiers (`PEN`, `APAAR`) do not exist yet and require dedicated permissions rather than piggybacking on general `students:read` / `students:update`.
4. **Missing Step 7H Schema Coverage:** Structured current/permanent addresses, medical/emergency profile, detailed previous-school/TC/PEN/APAAR fields, `admission_type`/transport/hostel preferences, guardian photo (`GUARDIAN` owner + `photo_file_id`), and document categories `PREVIOUS_MARKSHEET` / `ADDRESS_PROOF` are absent prior to Migration `016`.

---

## 5. Proposed Additive Migration 016 (`016_comprehensive_student_profile.sql`) — Awaiting Approval

> **IMPORTANT:** Not created or applied. Pending explicit project owner approval. Migrations `001`–`015` remain untouched.

### 5.1 Pre-Migration Conflict Detection
- Abort safely with explicit exception if `student_enrollments` contains any duplicate `(school_id, academic_year_id, class_id, COALESCE(section_id, '00000000-0000-0000-0000-000000000000'::uuid), LOWER(BTRIM(roll_no)))` where `roll_no IS NOT NULL`, or any existing `students.blood_group` outside the 9 approved values (`NULL` permitted). Never auto-rewrite existing data silently.

### 5.2 Proposed Schema Additions & Constraints

1. **Extend `admission_applications` (Additive Nullable Columns + Preference Indicators):**
   - Personal (optional): `blood_group VARCHAR(10)` (`CHECK IN ('A+','A-','B+','B-','AB+','AB-','O+','O-','Unknown')`), `nationality VARCHAR(80)`, `religion VARCHAR(40)`, `category VARCHAR(30)`, `identification_mark VARCHAR(200)`, `student_mobile VARCHAR(20)`, `student_email VARCHAR(255)`.
   - Structured Current Address: `current_address_line1 VARCHAR(200)`, `current_address_line2 VARCHAR(200)`, `current_village_locality VARCHAR(120)`, `current_city VARCHAR(100)`, `current_district VARCHAR(100)`, `current_state VARCHAR(100)`, `current_pincode VARCHAR(20)`, `current_country VARCHAR(80)`.
   - Structured Permanent Address: `same_as_current_address BOOLEAN NOT NULL DEFAULT FALSE`, `permanent_address_line1 VARCHAR(200)`, `permanent_address_line2 VARCHAR(200)`, `permanent_village_locality VARCHAR(120)`, `permanent_city VARCHAR(100)`, `permanent_district VARCHAR(100)`, `permanent_state VARCHAR(100)`, `permanent_pincode VARCHAR(20)`, `permanent_country VARCHAR(80)`.
   - Previous School & Gov IDs (optional): `previous_school_address VARCHAR(300)`, `previous_class VARCHAR(60)`, `previous_education_board VARCHAR(100)`, `tc_number VARCHAR(60)`, `tc_date DATE`, `pen_number VARCHAR(30)`, `apaar_id VARCHAR(30)`.
   - Additional Admission Flags: `admission_type VARCHAR(20) NOT NULL DEFAULT 'NEW' CHECK (admission_type IN ('NEW', 'TRANSFER'))`, `transport_required BOOLEAN NOT NULL DEFAULT FALSE`, `hostel_required BOOLEAN NOT NULL DEFAULT FALSE`.

2. **Extend `students` (No Parent Duplication; Existing Data Preserved):**
   - Personal & Blood Group Constraint: `nationality VARCHAR(80)`, `identification_mark VARCHAR(200)`, `CONSTRAINT chk_students_blood_group CHECK (blood_group IS NULL OR blood_group IN ('A+','A-','B+','B-','AB+','AB-','O+','O-','Unknown'))`.
   - Structured Current & Permanent Addresses (preserving existing `address`, `city`, `state`, `pincode` untouched!): `current_address_line1 VARCHAR(200)`, `current_address_line2 VARCHAR(200)`, `current_village_locality VARCHAR(120)`, `district VARCHAR(100)` (current district), `country VARCHAR(80)` (current country), `same_as_current_address BOOLEAN NOT NULL DEFAULT FALSE`, `permanent_address_line1 VARCHAR(200)`, `permanent_address_line2 VARCHAR(200)`, `permanent_village_locality VARCHAR(120)`, `permanent_city VARCHAR(100)`, `permanent_district VARCHAR(100)`, `permanent_state VARCHAR(100)`, `permanent_pincode VARCHAR(20)`, `permanent_country VARCHAR(80)`. *(Note: enlarge `students.pincode` or keep `VARCHAR(10)` -> expand via `ALTER COLUMN pincode TYPE VARCHAR(20)` safely!)*
   - Previous School, Identifiers & Preferences: `previous_school_address VARCHAR(300)`, `previous_class VARCHAR(60)`, `previous_education_board VARCHAR(100)`, `tc_number VARCHAR(60)`, `tc_date DATE`, `pen_number VARCHAR(30)`, `apaar_id VARCHAR(30)`, `admission_type VARCHAR(20) NOT NULL DEFAULT 'NEW' CHECK (admission_type IN ('NEW', 'TRANSFER'))`, `transport_required BOOLEAN NOT NULL DEFAULT FALSE`, `hostel_required BOOLEAN NOT NULL DEFAULT FALSE`.
   - Optional school-scoped partial unique indexes on `pen_number` (`WHERE pen_number IS NOT NULL`) and `apaar_id` (`WHERE apaar_id IS NOT NULL`).

3. **Dedicated Restricted Table `student_medical_profiles` (PHI Isolation):**
   - Columns: `id UUID PK`, `school_id UUID NOT NULL`, `student_id UUID` (nullable while only application exists; composite FK `(school_id, student_id) -> students`), `admission_application_id UUID` (nullable; composite FK `(school_id, admission_application_id) -> admission_applications`), `allergies TEXT`, `existing_medical_conditions TEXT`, `regular_medication TEXT`, `special_medical_requirements TEXT`, `disability_requirements TEXT`, `emergency_contact_name VARCHAR(120)`, `emergency_contact_relationship VARCHAR(40)`, `emergency_contact_number VARCHAR(20)`, `created_at TIMESTAMPTZ`, `updated_at TIMESTAMPTZ`.
   - Constraints: `CHECK (student_id IS NOT NULL OR admission_application_id IS NOT NULL)`, partial unique indexes `uq_medical_student` on `(school_id, student_id) WHERE student_id IS NOT NULL` and `uq_medical_admission` on `(school_id, admission_application_id) WHERE admission_application_id IS NOT NULL`.

4. **Extend `guardians`, `student_guardians`, and `files`:**
   - `guardians.photo_file_id UUID` (`FOREIGN KEY (school_id, photo_file_id) REFERENCES files(school_id, id) ON DELETE SET NULL`).
   - `student_guardians.is_emergency_contact BOOLEAN NOT NULL DEFAULT FALSE` (forced `FALSE` when `is_active = FALSE` via `chk_sg_inactive_not_active_contact` update).
   - Drop & recreate `files` CHECK constraints cleanly inside `016`: add `'GUARDIAN'` to `owner_entity_type`, and add `'PREVIOUS_MARKSHEET'` and `'ADDRESS_PROOF'` to `category`.

5. **Case-Insensitive Roll Number Index Alignment (`016`):**
   - Replace exact-case `015` indexes cleanly with `uq_enrollments_section_roll_no_ci` (`ON student_enrollments (school_id, academic_year_id, class_id, section_id, LOWER(BTRIM(roll_no))) WHERE section_id IS NOT NULL AND roll_no IS NOT NULL`) and `uq_enrollments_class_roll_no_ci` (`WHERE section_id IS NULL AND roll_no IS NOT NULL`), ensuring `'a01'` and `'A01'` cannot collide.

### 5.3 Migration, Compatibility & Rollback Strategy
- **Existing Data & Address Migration Strategy:** All new columns are nullable or carry safe non-destructive defaults (`'NEW'`, `FALSE`). Existing `address`, `city`, `state`, `pincode` remain untouched in place; API reads fallback cleanly (`current_address_line1 or address`) and `PATCH` with `same_as_current_address=true` copies current fields into `permanent_*` while preserving independent permanent edits afterward.
- **Sensitive Information Access Policy:** Introduce dedicated permissions (`students:medical:read`, `students:medical:manage`, `students:identifiers:read`, `students:identifiers:manage`) granted only to `TEACHER_ADMIN` (never `CASHIER`, `TEACHER`, `QR_STAFF`, or ordinary list endpoints/bulk exports). General student endpoints omit medical/emergency/government-ID fields unless queried through dedicated authorized endpoints/projections.
- **API & Import Integration:** All new Step 7H request fields remain **optional** for full backward compatibility with Step 7 clients/tests; bulk import adds optional non-sensitive personal/structured-address/previous-school columns while strictly **excluding** medical fields from standard exports/templates.
- **Guarded Rollback (`016_comprehensive_student_profile_rollback.sql`):** Requires `SET LOCAL erp.allow_destructive_016_rollback = 'YES'` and refuses destructive drop whenever `student_medical_profiles`, new `016` structured/identifier columns, `GUARDIAN` photos, or `PREVIOUS_MARKSHEET`/`ADDRESS_PROOF` documents are populated.

---

## 6. Remaining Step 7 Acceptance Blockers (`BLOCKED` / Pending Approval)

1. **Step 7H Schema Gaps (`MISSING` / `PARTIAL` prior to Migration `016`):**
   - Structured current & permanent addresses + `same_as_current_address`.
   - Restricted medical/emergency profile storage & RBAC permissions (`students:medical:*`).
   - Personal fields (`nationality`, `identification_mark`, strict `blood_group` enum check, optional personal fields on admissions).
   - Previous school details (`address`, `previous_class`, `board`, `tc_number`, `tc_date`) and restricted government IDs (`pen_number`, `apaar_id`).
   - Admission metadata (`admission_type`, `transport_required`, `hostel_required`).
   - Guardian `photo_file_id` + `is_emergency_contact` + `PREVIOUS_MARKSHEET` / `ADDRESS_PROOF` document categories.
2. **Case-Insensitive Roll-Number SQL Normalization:** Needs Migration `016` upgrade (`LOWER(BTRIM(roll_no))`) and matching normalization in `StudentImportService`.
3. **Documentation Accuracy Alignment:** Update inaccurate `uq_enrollments_active_roll_no` / `section_code` doc strings once Migration `016` is approved and applied.
