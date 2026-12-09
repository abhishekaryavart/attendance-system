# IndicPro ERP Admission Management

## Lifecycle States (`admission_applications`)
`INQUIRY` -> `APPLIED` -> `DOCUMENTS_VERIFIED` -> `APPROVED` -> `ENROLLED` (terminal converted state), with controlled transitions to `REJECTED` (mandatory `reason`) and `WITHDRAWN`.

## Key Endpoints
- `GET /api/erp/admissions/applications` (`admissions:read`, `ADMISSION`)
- `POST /api/erp/admissions/applications` (`admissions:create`, `ADMISSION`; `direct_admit=true` additionally enforces `admissions:approve`, `students:enrollments:manage`, and `STUDENTS` entitlement)
- `GET/PATCH /api/erp/admissions/applications/<application_id>` (`admissions:read` / `admissions:review`)
- `POST .../submit`, `.../verify-documents`, `.../approve`, `.../reject`, `.../withdraw`
- `POST /api/erp/admissions/applications/<application_id>/convert` (`admissions:approve` + `students:enrollments:manage`, requires BOTH `ADMISSION` and `STUDENTS` modules)
- `GET/POST /api/erp/admissions/applications/<application_id>/documents` (`admissions:read`/`review` + `files:read`/`upload` + `ADMISSION` + `FILES`)
- `GET /api/erp/admissions/applications/<application_id>/identifiers` (`students:identifiers:read`, `ADMISSION`; raw `pen_number` & `apaar_id`)
- `GET/PUT /api/erp/admissions/applications/<application_id>/medical-profile` (`admissions:read`/`review` + `students:medical:read`/`manage`, `ADMISSION`)

## Atomic & Concurrency-Safe Conversion
Implemented in [admission_service.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/admission_service.py):
1. Locks `admission_applications` row with `SELECT ... FOR UPDATE`.
2. Supports exact idempotent replay (`idempotency_key` matching existing audit record returns `200 already_converted: true`) while rejecting concurrent/duplicate conversions with `409 APPLICATION_ALREADY_CONVERTED`.
3. Atomically generates `STUDENT` code (`IDGenerator`), creates `students` row with all personal, dual-address, previous-schooling, preference (`transport_required`, `hostel_required`, `admission_type`), and restricted government ID (`pen_number`, `apaar_id`) fields, transfers any pre-admission `student_medical_profiles` record atomically via `attach_admission_medical_to_student`, links an explicitly confirmed `guardian_id` or creates a fresh `guardians` + `student_guardians` (`is_emergency_contact`) link, creates the active `student_enrollments` row (checking section capacity and case-insensitive roll uniqueness), transitions application to `ENROLLED`, and writes PHI-free `erp_audit_logs`. Any unique-index violation (`pen_number`, `apaar_id`, `roll_no`, `admission_no`) rolls back the entire transaction cleanly.
