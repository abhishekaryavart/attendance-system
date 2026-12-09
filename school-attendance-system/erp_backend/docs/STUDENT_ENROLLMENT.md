# IndicPro ERP Student Session Enrollments

## Session-Scoped Placement (`student_enrollments`)
Implemented in [enrollment_service.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/enrollment_service.py) and [enrollment_repository.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/repositories/enrollment_repository.py):
- Preserves one authoritative enrollment per `(school_id, student_id, academic_year_id)` (`uq_enrollments_student_year`), keeping historical years intact.
- Supports nullable `section_id` initially and enforces section ownership against `class_id` and active school tenant references.
- **Roll Number Uniqueness (`Migration 015` -> Strengthened Case-Insensitive in `Migration 016`):** Enforced per `(school_id, academic_year_id, class_id, section_id, LOWER(BTRIM(roll_no)))` where `section_id IS NOT NULL` (`uq_enrollments_section_roll_no_ci`) and per `(school_id, academic_year_id, class_id, LOWER(BTRIM(roll_no)))` where `section_id IS NULL` (`uq_enrollments_class_roll_no_ci`), blocking trimmed/case variants such as `'A01'` vs `' a01 '` in both sectioned and unsectioned classes.
- **Concurrency Safety:** Uses transactional advisory section-slot locking (`pg_advisory_xact_lock`) so concurrent assignments cannot overflow `sections.capacity`.
- **Closed Session Guard:** Ordinary `POST`/`PATCH /api/erp/enrollments/*` calls are blocked (`409 SESSION_CLOSED`) against `CLOSED` sessions at both service and PostgreSQL trigger (`Migration 015`) layers.

## Endpoints
- `GET /api/erp/enrollments`, `POST /api/erp/enrollments`, `GET/PATCH /api/erp/enrollments/<enrollment_id>`
- `GET /api/erp/students/<student_id>/enrollments?academic_year_id=...&current_only=true|false`
