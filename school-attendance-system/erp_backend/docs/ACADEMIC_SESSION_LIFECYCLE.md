# Academic Session Lifecycle (`academic_years`)

## State Machine

Every academic session belongs to a single `school_id` in `academic_years` and transitions through the following states:

1. **`UPCOMING`** (or initial **`ACTIVE`** with `is_current = FALSE` on creation)
   - Editable (`year_code`, `name`, `start_date`, `end_date`) via `PATCH /api/erp/academics/sessions/<session_id>`.
   - Enforces `end_date > start_date` at both API validation and PostgreSQL `chk_academic_year_dates`.
   - `is_current` cannot be mass-assigned via `POST` or `PATCH`.

2. **Activation (`POST /api/erp/academics/sessions/<session_id>/activate`)**
   - Acquires a row-level lock on `school_registry` (`SELECT id::text FROM school_registry WHERE id = %s FOR UPDATE`) inside a transaction to serialize concurrent activation requests for the same school.
   - Rejects with `409 Conflict` (`ACTIVE_SESSION_ALREADY_EXISTS`) if another session already has `is_current = TRUE`.
   - Rejects with `409 Conflict` (`SESSION_ALREADY_ACTIVE`) if the target session is already current.
   - Rejects with `409 Conflict` (`SESSION_CLOSED`) if the target session has status `CLOSED`.
   - Sets `status = 'ACTIVE'` and `is_current = TRUE`, reinforced at database level by partial unique index `uq_academic_years_one_current`.
   - Synchronizes `sections.class_teacher_id` compatibility projection from authoritative `class_teacher_assignments` (`status = 'ACTIVE'`) for the newly activated session while preserving any unreconciled legacy `sections` values cleanly.

3. **Closing (`POST /api/erp/academics/sessions/<session_id>/close`)**
   - Acquires the school-level lock (`FOR UPDATE`), sets `status = 'CLOSED'` and `is_current = FALSE`.
   - Historical records (`academic_years`, `class_subjects`, `class_teacher_assignments`, and `student_enrollments`) remain intact and queryable (`GET /api/erp/academics/sessions?status=CLOSED` or `?status=HISTORICAL`) without triggering automatic student promotion.

4. **Closed-Session Immutability (`409 SESSION_CLOSED`)**
   - Closed sessions cannot be updated (`PATCH /sessions/<id>`) or reactivated (`POST /sessions/<id>/activate`).
   - Creating, modifying, or deleting `class_subjects` mappings, `SUBJECT_TEACHER` assignments, or `class_teacher_assignments` inside a `CLOSED` session is blocked with `409 SESSION_CLOSED` at both service and PostgreSQL trigger layers.
   - Reads (`GET`) remain available so historical attendance, curriculum, class teacher history, marks, and enrollment audits stay intact across rollovers.
