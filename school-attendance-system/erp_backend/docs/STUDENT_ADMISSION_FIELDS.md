# IndicPro ERP Student & Admission Comprehensive Field Dictionary (Step 7I)

Authoritative field-level contract matching `erp_database/migrations/003_files.sql`, `005_students.sql`, `015_student_management_extensions.sql`, `016_comprehensive_student_profile.sql`, and `erp_backend` services/endpoints for future UI integration (Step 13).

> **Legend — Sensitivity Classification:** `PUBLIC_TENANT` (tenant directory / basic academic identity), `STANDARD_PII` (standard demographic/contact/academic history), `RESTRICTED_PII` (masked in detail view; raw access restricted to `students:identifiers:*`), `RESTRICTED_PHI` (isolated in `student_medical_profiles`; never exposed in general lists/exports/logs).

---

## 1. Personal Information (`admission_applications` & `students`)

| Display Label | Database Table(s) | Database Column(s) | Data Type | Req / Opt | Default Value | Validation Rules | API Support | Import Support | Role-Based Visibility | Sensitivity Classification |
| :--- | :--- | :--- | :--- | :---: | :--- | :--- | :--- | :---: | :--- | :--- |
| Student Code | `students` | `student_code` | `VARCHAR(40)` | System | Auto (`{SCHOOL}-S-0001`) | Immutable trigger (`IDGenerator`) | Detail/List `GET` | Auto | `TEACHER_ADMIN`, `TEACHER` (scoped), `CASHIER` (minimal) | `PUBLIC_TENANT` |
| Application Number | `admission_applications` | `application_no` | `VARCHAR(40)` | System | Auto (`{SCHOOL}-APP-000001`) | Immutable (`IDGenerator`) | Admissions `GET` | N/A | `TEACHER_ADMIN` | `PUBLIC_TENANT` |
| Full Name / Student Name | `admission_applications`, `students` | `student_name` / `full_name` | `VARCHAR(200)` / `VARCHAR(200)` | Required | — | Non-blank trimmed, single-spaced, max 200 chars | Admissions/Students `POST`/`PATCH`/`GET` | Yes (`full_name`) | `TEACHER_ADMIN`, `TEACHER`, `CASHIER` | `STANDARD_PII` |
| First / Middle / Last Name | `students` | `first_name`, `middle_name`, `last_name` | `VARCHAR(80)` each | System-derived | Split from `full_name` | `first_name` NOT NULL | Students `GET` | Auto-split | `TEACHER_ADMIN` | `STANDARD_PII` |
| Date of Birth | `admission_applications`, `students` | `date_of_birth` | `DATE` | Optional | `NULL` | ISO `YYYY-MM-DD` date | Admissions/Students `POST`/`PATCH`/`GET` | Yes | `TEACHER_ADMIN` (omitted in `minimal` Teacher/Cashier) | `STANDARD_PII` |
| Gender | `admission_applications`, `students` | `gender` | `VARCHAR(20)` | Optional | `NULL` | `MALE \| FEMALE \| OTHER` | Admissions/Students `POST`/`PATCH`/`GET` | Yes | `TEACHER_ADMIN` | `STANDARD_PII` |
| Blood Group | `admission_applications`, `students` | `blood_group` | `VARCHAR(10)` | Optional | `NULL` | Case/space normalized to `A+, A-, B+, B-, AB+, AB-, O+, O-, UNKNOWN` | Profile + `/medical-profile` `PUT`/`GET` | Yes | `TEACHER_ADMIN` (omitted in `minimal` Teacher/Cashier) | `STANDARD_PII` |
| Nationality | `admission_applications`, `students` | `nationality` | `VARCHAR(80)` | Optional | `NULL` | Trimmed string max 80 chars | Detail `POST`/`PATCH`/`GET` | Yes | `TEACHER_ADMIN` (detail only) | `STANDARD_PII` |
| Category | `admission_applications`, `students` | `category` | `VARCHAR(30)` / `VARCHAR(40)` | Optional | `NULL` | Trimmed string max 30/40 chars | Detail `POST`/`PATCH`/`GET` | Yes | `TEACHER_ADMIN` (detail only; excluded from lists) | `STANDARD_PII` |
| Religion | `admission_applications`, `students` | `religion` | `VARCHAR(40)` / `VARCHAR(60)` | Optional | `NULL` | Trimmed string max 40/60 chars | Detail `POST`/`PATCH`/`GET` | Yes | `TEACHER_ADMIN` (detail only; excluded from lists) | `STANDARD_PII` |
| Identification Mark | `admission_applications`, `students` | `identification_mark` | `VARCHAR(200)` | Optional | `NULL` | Trimmed string max 200 chars | Detail `POST`/`PATCH`/`GET` | Yes | `TEACHER_ADMIN` (detail only) | `STANDARD_PII` |
| Student Mobile | `admission_applications`, `students` | `student_mobile` / `mobile` | `VARCHAR(20)` | Optional | `NULL` | Trimmed string max 20 chars | Admissions/Students `POST`/`PATCH`/`GET` | Yes (`mobile`) | `TEACHER_ADMIN` | `STANDARD_PII` |
| Student Email | `admission_applications`, `students` | `student_email` / `email` | `VARCHAR(255)` | Optional | `NULL` | Trimmed string max 255 chars | Admissions/Students `POST`/`PATCH`/`GET` | Yes (`email`) | `TEACHER_ADMIN` | `STANDARD_PII` |

---

## 2. Current Address (`admission_applications` & `students`)

| Display Label | Database Table(s) | Database Column(s) | Data Type | Req / Opt | Default Value | Validation Rules | API Support | Import Support | Role-Based Visibility | Sensitivity Classification |
| :--- | :--- | :--- | :--- | :---: | :--- | :--- | :--- | :---: | :--- | :--- |
| Flat Address Compatibility | `admission_applications`, `students` | `address` | `TEXT` | Optional | `NULL` | Maps to/from `current_address.address_line_1` | `POST`/`PATCH`/`GET` | Yes (`address`) | `TEACHER_ADMIN` (detail; omitted in `minimal`) | `STANDARD_PII` |
| Current Address Line 1 | `admission_applications`, `students` | `current_address_line1` | `VARCHAR(200)` | Optional | `NULL` | Max 200 chars; seeded from `address` on Migration 016 | `current_address.address_line_1` | Yes (`current_address_line_1`) | `TEACHER_ADMIN` | `STANDARD_PII` |
| Current Address Line 2 | `admission_applications`, `students` | `current_address_line2` | `VARCHAR(200)` | Optional | `NULL` | Max 200 chars | `current_address.address_line_2` | Yes (`current_address_line_2`) | `TEACHER_ADMIN` | `STANDARD_PII` |
| Current Village / Locality | `admission_applications`, `students` | `current_village_locality` | `VARCHAR(120)` | Optional | `NULL` | Max 120 chars | `current_address.village_or_locality` | Yes (`current_village_or_locality`) | `TEACHER_ADMIN` | `STANDARD_PII` |
| Current City | `admission_applications`, `students` | `current_city` / `city` | `VARCHAR(100)` | Optional | `NULL` | Max 100 chars | `current_address.city` or top-level `city` | Yes (`current_city`) | `TEACHER_ADMIN` | `STANDARD_PII` |
| Current District | `admission_applications`, `students` | `current_district` | `VARCHAR(100)` | Optional | `NULL` | Max 100 chars | `current_address.district` | Yes (`current_district`) | `TEACHER_ADMIN` | `STANDARD_PII` |
| Current State | `admission_applications`, `students` | `current_state` / `state` | `VARCHAR(100)` | Optional | `NULL` | Max 100 chars | `current_address.state` or top-level `state` | Yes (`current_state`) | `TEACHER_ADMIN` | `STANDARD_PII` |
| Current Pincode / Postal | `admission_applications`, `students` | `current_pincode` / `pincode` | `VARCHAR(20)` | Optional | `NULL` | Max 20 chars | `current_address.pincode` or `pincode` | Yes (`current_pincode`) | `TEACHER_ADMIN` | `STANDARD_PII` |
| Current Country | `admission_applications`, `students` | `current_country` | `VARCHAR(80)` | Optional | `NULL` | Max 80 chars | `current_address.country` | Yes (`current_country`) | `TEACHER_ADMIN` | `STANDARD_PII` |
| Same as Current Address | `admission_applications`, `students` | `same_as_current_address` | `BOOLEAN` | Optional | `FALSE` | Copies `current_address` -> `permanent_address` at write time only; later updates remain independent | Top-level `same_as_current_address` | Yes (`same_as_current_address`) | `TEACHER_ADMIN` | `STANDARD_PII` |

---

## 3. Permanent Address (`admission_applications` & `students`)

| Display Label | Database Table(s) | Database Column(s) | Data Type | Req / Opt | Default Value | Validation Rules | API Support | Import Support | Role-Based Visibility | Sensitivity Classification |
| :--- | :--- | :--- | :--- | :---: | :--- | :--- | :--- | :---: | :--- | :--- |
| Permanent Address Line 1 | `admission_applications`, `students` | `permanent_address_line1` | `VARCHAR(200)` | Optional | `NULL` | Max 200 chars | `permanent_address.address_line_1` | Yes (`permanent_address_line_1`) | `TEACHER_ADMIN` | `STANDARD_PII` |
| Permanent Address Line 2 | `admission_applications`, `students` | `permanent_address_line2` | `VARCHAR(200)` | Optional | `NULL` | Max 200 chars | `permanent_address.address_line_2` | Yes (`permanent_address_line_2`) | `TEACHER_ADMIN` | `STANDARD_PII` |
| Permanent Village / Locality | `admission_applications`, `students` | `permanent_village_locality` | `VARCHAR(120)` | Optional | `NULL` | Max 120 chars | `permanent_address.village_or_locality` | Yes (`permanent_village_or_locality`) | `TEACHER_ADMIN` | `STANDARD_PII` |
| Permanent City | `admission_applications`, `students` | `permanent_city` | `VARCHAR(100)` | Optional | `NULL` | Max 100 chars | `permanent_address.city` | Yes (`permanent_city`) | `TEACHER_ADMIN` | `STANDARD_PII` |
| Permanent District | `admission_applications`, `students` | `permanent_district` | `VARCHAR(100)` | Optional | `NULL` | Max 100 chars | `permanent_address.district` | Yes (`permanent_district`) | `TEACHER_ADMIN` | `STANDARD_PII` |
| Permanent State | `admission_applications`, `students` | `permanent_state` | `VARCHAR(100)` | Optional | `NULL` | Max 100 chars | `permanent_address.state` | Yes (`permanent_state`) | `TEACHER_ADMIN` | `STANDARD_PII` |
| Permanent Pincode | `admission_applications`, `students` | `permanent_pincode` | `VARCHAR(20)` | Optional | `NULL` | Max 20 chars | `permanent_address.pincode` | Yes (`permanent_pincode`) | `TEACHER_ADMIN` | `STANDARD_PII` |
| Permanent Country | `admission_applications`, `students` | `permanent_country` | `VARCHAR(80)` | Optional | `NULL` | Max 80 chars | `permanent_address.country` | Yes (`permanent_country`) | `TEACHER_ADMIN` | `STANDARD_PII` |

---

## 4. Parent & Guardian Information (`guardians`, `student_guardians`, `admission_applications`)

| Display Label | Database Table(s) | Database Column(s) | Data Type | Req / Opt | Default Value | Validation Rules | API Support | Import Support | Role-Based Visibility | Sensitivity Classification |
| :--- | :--- | :--- | :--- | :---: | :--- | :--- | :--- | :---: | :--- | :--- |
| Guardian Full Name | `guardians`, `admission_applications` | `full_name` / `guardian_name` | `VARCHAR(200)` | Required | — | Non-blank trimmed string | `/api/erp/guardians`, Admissions | Yes (`guardian_name`) | `TEACHER_ADMIN`, `CASHIER` (minimal); `403` for `TEACHER`/`QR_STAFF` | `STANDARD_PII` |
| Guardian Mobile | `guardians`, `admission_applications` | `mobile` / `guardian_phone` | `VARCHAR(20)` | Required | — | Non-blank trimmed, max 20 chars; no silent auto-merge across people | `/api/erp/guardians`, Admissions | Yes (`guardian_phone`) | `TEACHER_ADMIN`, `CASHIER` (minimal) | `STANDARD_PII` |
| Guardian Alternate Mobile | `guardians` | `alternate_mobile` | `VARCHAR(20)` | Optional | `NULL` | Max 20 chars | `/api/erp/guardians` | Yes (`guardian_alternate_mobile`) | `TEACHER_ADMIN` | `STANDARD_PII` |
| Guardian Email | `guardians`, `admission_applications` | `email` / `guardian_email` | `VARCHAR(255)` | Optional | `NULL` | Max 255 chars | `/api/erp/guardians`, Admissions | Yes (`guardian_email`) | `TEACHER_ADMIN` | `STANDARD_PII` |
| Guardian Occupation | `guardians` | `occupation` | `VARCHAR(100)` | Optional | `NULL` | Max 100 chars | `/api/erp/guardians` | Yes (`guardian_occupation`) | `TEACHER_ADMIN` | `STANDARD_PII` |
| Guardian Address | `guardians` | `address` | `TEXT` | Optional | `NULL` | Free text | `/api/erp/guardians` | Inherited from `address` | `TEACHER_ADMIN` | `STANDARD_PII` |
| Guardian Photo File | `guardians` | `photo_file_id` | `UUID -> files(id)` | Optional | `NULL` | Validated private `PHOTO` via `POST /api/erp/guardians/<id>/photo`; EXIF stripped | `/api/erp/guardians/<id>/photo`, `photo_download_url` | No | `TEACHER_ADMIN` (omitted in `CASHIER` minimal) | `STANDARD_PII` |
| Relationship Type | `student_guardians` | `relationship` | `VARCHAR(30)` | Required on link | `'GUARDIAN'` | `FATHER \| MOTHER \| GUARDIAN \| OTHER` | `/api/erp/students/<id>/guardians`, `/convert` | Yes (`guardian_relationship`) | `TEACHER_ADMIN`, `CASHIER` (minimal) | `STANDARD_PII` |
| Primary Contact / Fee Payer / Pickup Flags | `student_guardians` | `is_primary_contact`, `is_fee_payer`, `can_pickup` | `BOOLEAN` | Optional | `FALSE` (`TRUE` on conversion for primary/payer) | Cleared on soft-ended links (`chk_sg_inactive_not_active_contact`) | `/api/erp/students/<id>/guardians` | Primary & payer defaulted on import | `TEACHER_ADMIN`, `CASHIER` (minimal) | `STANDARD_PII` |
| Emergency Contact Designation | `student_guardians` | `is_emergency_contact` | `BOOLEAN` | Optional | `FALSE` | Cleared when `is_active = FALSE` | `/convert`, `POST`/`PATCH /students/<id>/guardians` | Yes (`guardian_is_emergency_contact`) | `TEACHER_ADMIN`, `CASHIER` (minimal) | `STANDARD_PII` |
| Relationship Active & End Metadata | `student_guardians` | `is_active`, `ended_at`, `ended_by`, `end_reason` | `BOOLEAN`, `TIMESTAMPTZ`, `UUID`, `TEXT` | System / On soft-end | `TRUE` / `NULL` | Preserves history (`uq_student_guardians_active_pair`) | `PATCH .../guardians/<link_id>`, `?include_history=true` | N/A | `TEACHER_ADMIN` | `STANDARD_PII` |

---

## 5. Medical & Emergency Information (`student_medical_profiles` — Isolated PHI Table)

> Accessed exclusively via `/api/erp/students/<id>/medical-profile` and `/api/erp/admissions/applications/<id>/medical-profile`. Never exposed on general student/admission lists, standard detail views, bulk import templates/error CSVs, or audit detail strings.

| Display Label | Database Table(s) | Database Column(s) | Data Type | Req / Opt | Default Value | Validation Rules | API Support | Import Support | Role-Based Visibility | Sensitivity Classification |
| :--- | :--- | :--- | :--- | :---: | :--- | :--- | :--- | :---: | :--- | :--- |
| Allergies | `student_medical_profiles` | `allergies` | `TEXT` | Optional | `NULL` | Trimmed string max 2000 chars | `/medical-profile` `GET`/`PUT` | Rejected (`400 RESTRICTED_IMPORT_COLUMN`) | `TEACHER_ADMIN` (`students:medical:*`) ONLY; `403` others & `SUPER_ADMIN` | `RESTRICTED_PHI` |
| Existing Medical Conditions | `student_medical_profiles` | `existing_medical_conditions` | `TEXT` | Optional | `NULL` | Trimmed string max 2000 chars | `/medical-profile` `GET`/`PUT` | Rejected | `TEACHER_ADMIN` ONLY | `RESTRICTED_PHI` |
| Regular Medication | `student_medical_profiles` | `regular_medication` | `TEXT` | Optional | `NULL` | Trimmed string max 2000 chars | `/medical-profile` `GET`/`PUT` | Rejected | `TEACHER_ADMIN` ONLY | `RESTRICTED_PHI` |
| Special Medical Requirements | `student_medical_profiles` | `special_medical_requirements` | `TEXT` | Optional | `NULL` | Trimmed string max 2000 chars | `/medical-profile` `GET`/`PUT` | Rejected | `TEACHER_ADMIN` ONLY | `RESTRICTED_PHI` |
| Disability Requirements | `student_medical_profiles` | `disability_requirements` | `TEXT` | Optional | `NULL` | Trimmed string max 2000 chars | `/medical-profile` `GET`/`PUT` | Rejected | `TEACHER_ADMIN` ONLY | `RESTRICTED_PHI` |
| Dedicated Emergency Contact Name | `student_medical_profiles` | `emergency_contact_name` | `VARCHAR(120)` | Optional | `NULL` | Trimmed string max 120 chars | `/medical-profile` `GET`/`PUT` | Rejected | `TEACHER_ADMIN` ONLY | `RESTRICTED_PHI` |
| Emergency Contact Relationship | `student_medical_profiles` | `emergency_contact_relationship` | `VARCHAR(40)` | Optional | `NULL` | Trimmed string max 40 chars | `/medical-profile` `GET`/`PUT` | Rejected | `TEACHER_ADMIN` ONLY | `RESTRICTED_PHI` |
| Emergency Contact Phone | `student_medical_profiles` | `emergency_contact_number` | `VARCHAR(20)` | Optional | `NULL` | Trimmed string max 20 chars | `/medical-profile` `GET`/`PUT` | Rejected | `TEACHER_ADMIN` ONLY | `RESTRICTED_PHI` |

---

## 6. Previous School Information (`admission_applications` & `students`)

| Display Label | Database Table(s) | Database Column(s) | Data Type | Req / Opt | Default Value | Validation Rules | API Support | Import Support | Role-Based Visibility | Sensitivity Classification |
| :--- | :--- | :--- | :--- | :---: | :--- | :--- | :--- | :---: | :--- | :--- |
| Previous School Name | `admission_applications`, `students` | `previous_school` | `VARCHAR(200)` | Optional | `NULL` | Max 200 chars | `POST`/`PATCH`/`GET` | Yes (`previous_school`) | `TEACHER_ADMIN` | `STANDARD_PII` |
| Previous School Address | `admission_applications`, `students` | `previous_school_address` | `VARCHAR(300)` | Optional | `NULL` | Max 300 chars | `POST`/`PATCH`/`GET` | Yes (`previous_school_address`) | `TEACHER_ADMIN` | `STANDARD_PII` |
| Previous Class Completed | `admission_applications`, `students` | `previous_class` | `VARCHAR(60)` | Optional | `NULL` | Max 60 chars | `POST`/`PATCH`/`GET` | Yes (`previous_class`) | `TEACHER_ADMIN` | `STANDARD_PII` |
| Previous Education Board | `admission_applications`, `students` | `previous_education_board` | `VARCHAR(100)` | Optional | `NULL` | Max 100 chars | `POST`/`PATCH`/`GET` | Yes (`previous_education_board`) | `TEACHER_ADMIN` | `STANDARD_PII` |
| Transfer Certificate Number | `admission_applications`, `students` | `tc_number` | `VARCHAR(60)` | Optional | `NULL` | Max 60 chars | `POST`/`PATCH`/`GET` | Yes (`tc_number`) | `TEACHER_ADMIN` | `STANDARD_PII` |
| Transfer Certificate Issue Date | `admission_applications`, `students` | `tc_date` | `DATE` | Optional | `NULL` | ISO `YYYY-MM-DD` date | `POST`/`PATCH`/`GET` | Yes (`tc_date`) | `TEACHER_ADMIN` | `STANDARD_PII` |

---

## 7. Government Identifiers (`admission_applications` & `students`)

> Stored as text (`VARCHAR(30)`) preserving leading zeros. Partial unique indexes `uq_students_school_pen` and `uq_students_school_apaar` enforce per-school uniqueness cleanly on `students`. Raw values require `students:identifiers:read`/`manage`.

| Display Label | Database Table(s) | Database Column(s) | Data Type | Req / Opt | Default Value | Validation Rules | API Support | Import Support | Role-Based Visibility | Sensitivity Classification |
| :--- | :--- | :--- | :--- | :---: | :--- | :--- | :--- | :---: | :--- | :--- |
| PEN Number (Permanent Education Number) | `admission_applications`, `students` | `pen_number` | `VARCHAR(30)` | Optional | `NULL` | Non-blank trimmed string max 30 chars; preserves leading zeros; unique per school on `students` | Create/Convert (`students:identifiers:manage`); `/identifiers` `GET`/`PATCH` | Rejected (`400 RESTRICTED_IMPORT_COLUMN`) | `TEACHER_ADMIN`: masked (`pen_number_masked`) in detail, raw only via `/identifiers`; omitted in lists & `TEACHER`/`CASHIER` | `RESTRICTED_PII` |
| APAAR ID | `admission_applications`, `students` | `apaar_id` | `VARCHAR(30)` | Optional | `NULL` | Non-blank trimmed string max 30 chars; preserves leading zeros; unique per school on `students` | Create/Convert (`students:identifiers:manage`); `/identifiers` `GET`/`PATCH` | Rejected (`400 RESTRICTED_IMPORT_COLUMN`) | `TEACHER_ADMIN`: masked (`apaar_id_masked`) in detail, raw only via `/identifiers`; omitted in lists & `TEACHER`/`CASHIER` | `RESTRICTED_PII` |

---

## 8. Admission & Academic Enrollment (`admission_applications`, `students`, `student_enrollments`)

| Display Label | Database Table(s) | Database Column(s) | Data Type | Req / Opt | Default Value | Validation Rules | API Support | Import Support | Role-Based Visibility | Sensitivity Classification |
| :--- | :--- | :--- | :--- | :---: | :--- | :--- | :--- | :---: | :--- | :--- |
| Admission Type | `admission_applications`, `students` | `admission_type` | `VARCHAR(20)` | Optional | `'NEW'` | `NEW \| TRANSFER` | `POST`/`PATCH`/`GET` | Yes (`admission_type`) | `TEACHER_ADMIN` | `PUBLIC_TENANT` |
| Admission Status | `admission_applications` | `admission_status` | `VARCHAR(30)` | System | `'APPLIED'` | `INQUIRY \| APPLIED \| DOCUMENTS_VERIFIED \| APPROVED \| ENROLLED \| REJECTED \| WITHDRAWN` | Admissions lifecycle endpoints | N/A | `TEACHER_ADMIN` | `PUBLIC_TENANT` |
| Admission Number | `students` | `admission_no` | `VARCHAR(40)` | Req on convert/import | `NULL` | Immutable once assigned (`uq_students_school_admission_no`, DB trigger) | `/convert`, `direct_admit`, import | Yes (`admission_no`) | `TEACHER_ADMIN`, `TEACHER`, `CASHIER` | `PUBLIC_TENANT` |
| Admission Date | `students` | `admission_date` | `DATE` | Optional | `CURRENT_DATE` | ISO `YYYY-MM-DD` date | `/convert`, Students `GET`/`PATCH` | Auto | `TEACHER_ADMIN` | `PUBLIC_TENANT` |
| Student Lifecycle Status | `students` | `status`, `lifecycle_effective_date`, `lifecycle_reason` | `VARCHAR(30)`, `DATE`, `TEXT` | System | `'ACTIVE'` | `ACTIVE \| INACTIVE \| TRANSFERRED \| WITHDRAWN \| DROPPED \| PASSED_OUT` | `/transfer`, `/withdraw`, `/graduate` | Auto (`ACTIVE`) | `TEACHER_ADMIN`, `TEACHER`, `CASHIER` | `PUBLIC_TENANT` |
| Academic Year | `admission_applications`, `student_enrollments` | `academic_year_id` | `UUID -> academic_years(id)` | Required | — | School-scoped; non-`CLOSED` on new admissions/enrollments | Admissions, Enrollments, Promotion | Yes (`academic_year_code`) | `TEACHER_ADMIN`, `TEACHER`, `CASHIER` | `PUBLIC_TENANT` |
| Applied / Enrolled Class | `admission_applications`, `student_enrollments` | `applied_class_id` / `class_id` | `UUID -> classes(id)` | Required | — | Active class in school | Admissions, Enrollments | Yes (`class_code`) | `TEACHER_ADMIN`, `TEACHER`, `CASHIER` | `PUBLIC_TENANT` |
| Enrolled Section | `student_enrollments` | `section_id` | `UUID -> sections(id)` | Optional | `NULL` | Belongs to `class_id`; capacity guarded by `pg_advisory_xact_lock` | Enrollments, `/convert`, `direct_admit` | Yes (`section_name`) | `TEACHER_ADMIN`, `TEACHER`, `CASHIER` | `PUBLIC_TENANT` |
| Roll Number | `student_enrollments` | `roll_no` | `VARCHAR(20)` | Optional | `NULL` | Preserves leading zeros; trimmed CI unique (`LOWER(BTRIM(roll_no))`) per sectioned or unsectioned class | Enrollments, `/convert`, Promotion | Yes (`roll_no`) | `TEACHER_ADMIN`, `TEACHER`, `CASHIER` | `PUBLIC_TENANT` |
| Enrollment Status & Rollover | `student_enrollments` | `enrollment_status`, `promotion_decision`, `promoted_from_enrollment_id` | `VARCHAR(30)`, `VARCHAR(20)`, `UUID` | System | `'ACTIVE'` | `ACTIVE \| PROMOTED \| DETAINED \| TRANSFERRED \| DROPPED \| COMPLETED`; Option A closed rollover guard | Enrollments, Promotion | Auto (`ACTIVE`) | `TEACHER_ADMIN`, `TEACHER`, `CASHIER` | `PUBLIC_TENANT` |

---

## 9. Transport & Hostel Preferences (`admission_applications` & `students`)

| Display Label | Database Table(s) | Database Column(s) | Data Type | Req / Opt | Default Value | Validation Rules | API Support | Import Support | Role-Based Visibility | Sensitivity Classification |
| :--- | :--- | :--- | :--- | :---: | :--- | :--- | :--- | :---: | :--- | :--- |
| Transport Required Flag | `admission_applications`, `students` | `transport_required` | `BOOLEAN` | Optional | `FALSE` | Boolean flag (`true/false`); preference indicator only (route assignment deferred to Step 10) | `POST`/`PATCH`/`GET` | Yes (`transport_required`) | `TEACHER_ADMIN` | `PUBLIC_TENANT` |
| Hostel Required Flag | `admission_applications`, `students` | `hostel_required` | `BOOLEAN` | Optional | `FALSE` | Boolean flag (`true/false`); preference indicator only | `POST`/`PATCH`/`GET` | Yes (`hostel_required`) | `TEACHER_ADMIN` | `PUBLIC_TENANT` |

---

## 10. Private Documents & Photographs (`files`)

| Display Label | Database Table(s) | Database Column(s) | Data Type | Req / Opt | Default Value | Validation Rules | API Support | Import Support | Role-Based Visibility | Sensitivity Classification |
| :--- | :--- | :--- | :--- | :---: | :--- | :--- | :--- | :---: | :--- | :--- |
| Owner Entity Type | `files` | `owner_entity_type` | `VARCHAR(30)` | Required | — | `STUDENT \| ADMISSION \| GUARDIAN` (+ platform/finance types) | `/students/<id>/documents`, `/admissions/.../documents`, `/guardians/<id>/photo` & `/documents` | N/A | `TEACHER_ADMIN` (`files:read`/`upload` + `STUDENTS`/`ADMISSION` + `FILES`) | `STANDARD_PII` |
| Category & Dimensions | `files` | `category`, `image_width`, `image_height` | `VARCHAR(40)`, `INTEGER`, `INTEGER` | Required (`PHOTO` dims auto) | `'DOCUMENT'` | `PHOTO \| DOCUMENT \| ID_PROOF \| BIRTH_CERT \| TC \| PREVIOUS_MARKSHEET \| ADDRESS_PROOF \| RECEIPT_PDF \| INVOICE_PDF \| ADMIT_CARD_PDF \| LOGO \| PRINCIPAL_SIGNATURE \| AUTHORIZED_SIGNATURE \| SCHOOL_STAMP \| OTHER` | Same + `/school/settings/logo` + `/branding-assets/<asset_type>` | N/A | `TEACHER_ADMIN` (`school:signatories:manage` required for signatures/stamps) | `STANDARD_PII` |
| Original Filename & Checksum | `files` | `original_filename`, `mime_type`, `file_size_bytes`, `checksum_sha256` | `VARCHAR(255)`, `VARCHAR(120)`, `BIGINT`, `CHAR(64)` | System | — | `Pillow` magic verify + EXIF strip + resize (`<=800x800` `PHOTO`, `<=1600x1600` `LOGO`, `<=1200x1200` signatory/stamp), PDF `%PDF-..%%EOF` (`>=32B`), size limits (`5MB` photo / `2MB` branding / `10MB` doc); private download with `nosniff` + `no-store`; never exposes `storage_key` | Document list & `/api/erp/files/<file_id>/download` | N/A | `TEACHER_ADMIN` | `STANDARD_PII` |
