# IndicPro ERP Guardian & Sibling Management

## Design Principles
Implemented in [guardian_service.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/guardian_service.py) and `Migration 015`:
- **No Silent Auto-Merge:** Creating guardians (`POST /api/erp/guardians`) always creates a distinct record rather than silently merging distinct people who share a phone number or email.
- **Explicit Duplicate/Sibling Confirmation:** Linking an already-linked `guardian_id` during admission conversion or direct admission requires `confirm_existing_guardian: true` (`409 EXISTING_GUARDIAN_CONFIRMATION_REQUIRED` otherwise).
- **Non-Destructive Relationship History (`Migration 015` + `016`):** Deactivating a student-guardian link (`PATCH /api/erp/students/<id>/guardians/<link_id>` with `is_active: false`) soft-ends the link (`ended_at`, `ended_by`, `end_reason`), clears `is_emergency_contact = FALSE` (`Migration 016`), and allows clean historical inspection (`?include_history=true`) and later re-linking without unique-index collisions (`uq_student_guardians_active_pair`).
- **Guardian Photographs & Emergency Contact Flags (`Migration 016`):** Guardians support optional private photographs (`guardians.photo_file_id` stored under `owner_entity_type = 'GUARDIAN'`, EXIF-stripped & clamped via `Pillow`) and `student_guardians.is_emergency_contact` designation for student links.

## Endpoints
- `GET /api/erp/guardians`, `POST /api/erp/guardians`, `GET/PATCH /api/erp/guardians/<guardian_id>`
- `GET /api/erp/guardians/<guardian_id>/documents`, `POST /api/erp/guardians/<guardian_id>/photo` *(`STUDENTS` + `FILES`)*
- `GET/POST /api/erp/students/<student_id>/guardians`, `PATCH /api/erp/students/<student_id>/guardians/<link_id>`
- `GET /api/erp/students/<student_id>/siblings` — Derives verified siblings strictly across **active** `student_guardians` links where `guardians.is_active = TRUE`.

## Access Scoping
- `TEACHER_ADMIN`: full read/manage within school.
- `CASHIER`: minimal read-only (`students:guardians:read`) for billing contact visibility; blocked (`403`) on all mutations.
- `TEACHER` / `QR_STAFF` / `SUPER_ADMIN`: blocked (`403`) from guardian endpoints.
