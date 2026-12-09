# IndicPro ERP Student Management (`erp_backend`)

## Overview
Step 7 introduces the core Student Management domain on `erp_backend` (`http://127.0.0.1:5001/api/erp/`), isolated from the legacy Attendance system (`backend/` on port `5000`, `attendance_db`). All records are strictly tenant-isolated by `school_id`, protected by layered JWT authentication, centralized default-deny RBAC, and scoped `ERP` subscription + `ADMISSION`/`STUDENTS`/`FILES` module entitlements.

## Core Modules & Blueprints
- [admissions.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/api/admissions.py) — `/api/erp/admissions/*`
- [students.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/api/students.py) — `/api/erp/students/*` and `/api/erp/files/<file_id>/download`
- [guardians.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/api/guardians.py) — `/api/erp/guardians/*`
- [enrollments.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/api/enrollments.py) — `/api/erp/enrollments/*`

## Private File & Photograph Storage
- Managed by [file_storage_service.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/file_storage_service.py) and `erp_db.files`.
- Stored privately under `ERP_STORAGE_ROOT` (`visibility = 'PRIVATE'`); metadata responses never expose `storage_key` or server paths.
- Photographs (`PHOTO`) and scan images undergo `Pillow` magic-signature decoding, decompression-bomb protection (`ERP_IMAGE_MAX_DECODED_PIXELS`, warnings promoted to errors), EXIF/GPS stripping via clean re-encoding, and dimension clamping (`<= 800x800`).
- PDF uploads verify `%PDF-` header and `%%EOF` trailer and reject disguised executables (`MZ`, etc.).
- Downloads stream through `/api/erp/files/<file_id>/download` requiring `files:read`, tenant match, `FILES` + owner module entitlements, `X-Content-Type-Options: nosniff`, and `Cache-Control: private, no-store`.

## Student Profiles & Scoping
- Maintained in [student_service.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/student_service.py), [medical_profile_service.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/medical_profile_service.py), and [student_profile_helpers.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/student_profile_helpers.py) (`Migration 016`).
- Permanent `student_code` generated via `IDGenerator` (`STUDENT`).
- `admission_no` is immutable once assigned (`Migration 015` DB trigger `erp_enforce_student_immutable_ids` + `409 ADMISSION_NO_IMMUTABLE`).
- Comprehensive non-sensitive profile details include `blood_group` (`A+..UNKNOWN`), `nationality`, `category`, `religion`, `identification_mark`, dual structured `current_address` & independent `permanent_address`, previous schooling/TC details, `admission_type` (`NEW|TRANSFER`), and `transport_required` / `hostel_required` preferences ([STUDENT_ADMISSION_FIELDS.md](STUDENT_ADMISSION_FIELDS.md), [STUDENT_ADDRESS_MANAGEMENT.md](STUDENT_ADDRESS_MANAGEMENT.md)).
- Restricted government identifiers (`pen_number`, `apaar_id`) appear masked (`pen_number_masked`, `apaar_id_masked`) in `TEACHER_ADMIN` detail responses only, and raw values require `students:identifiers:read`/`manage` via `/api/erp/students/<id>/identifiers` ([STUDENT_MEDICAL_PRIVACY.md](STUDENT_MEDICAL_PRIVACY.md)).
- Restricted PHI/medical fields reside exclusively in `student_medical_profiles` via `/api/erp/students/<id>/medical-profile` (`students:medical:read`/`manage`) and are never included in general student lists or bulk exports.
- Extended private document categories (`GUARDIAN` photos/docs, `PREVIOUS_MARKSHEET`, `ADDRESS_PROOF`) are validated and served exclusively through private downloads.
- `TEACHER` reads are scoped solely to students in their assigned sections/subjects (`minimal` serialization, no documents/guardians/medical/gov-IDs).
- `CASHIER` receives minimal read-only student identity and guardian contact fields (`403` on profile edits, medical profiles, government IDs, or private documents).
- All Step 7/7I list endpoints bound pagination to default `50`, max `100`.
