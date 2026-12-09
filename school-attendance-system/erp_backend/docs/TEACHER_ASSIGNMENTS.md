# Teacher Assignments (`Step 6F`)

## Architecture & Synchronized Staff Reuse

Teacher assignments do **not** duplicate teacher accounts or recreate legacy staff credentials. All assignments reference synchronized UUIDs in `staff_registry(school_id, id)` while preserving legacy staff codes verbatim (for example `NGAS-1001-1001`).

Two assignment types are managed under `/api/erp/academics/teacher-assignments`:

1. **`CLASS_TEACHER`** (authoritative table: `class_teacher_assignments`; compatibility projection: `sections.class_teacher_id`)
   - Academic-session-scoped (`academic_year_id`, defaulting to the school's current `ACTIVE` session when omitted) with `assigned_from`, `assigned_until`, and `status IN ('ACTIVE', 'REPLACED', 'ENDED')`.
   - Supports configuring `UPCOMING` sessions ahead of time without overwriting the active current session's `sections.class_teacher_id` projection; when an upcoming session is activated, `sections.class_teacher_id` syncs automatically.
   - Enforces at most one `ACTIVE` class teacher per `(school_id, academic_year_id, section_id)` (`uq_cta_one_active_per_section_year`) and blocks overlapping dates (`409 OVERLAPPING_CLASS_TEACHER_ASSIGNMENT`), out-of-session dates (`400 ASSIGNMENT_OUTSIDE_SESSION`), and closed-session changes (`409 SESSION_CLOSED`).
   - Mid-year replacement via `PATCH /teacher-assignments/<assignment_id>` marks the prior row `REPLACED` (preserving full assignment history) and creates a new `ACTIVE` row; ending (`teacher_id = null`) marks the row `ENDED` while preserving historical teacher IDs for audit/history queries (`?include_history=true`).
   - Legacy `sections.class_teacher_id` values present before Migration `014` are backfilled only when a single unambiguous `ACTIVE` + `is_current` session exists; ambiguous records are preserved intact and surfaced via `GET /api/erp/academics/teacher-assignments/reconciliation`.

2. **`SUBJECT_TEACHER`** (stored in `class_subjects.teacher_id`)
   - Scoped to an existing `(academic_year_id, class_id, section_id, subject_id)` mapping (`400 SUBJECT_NOT_MAPPED_TO_CLASS` if not mapped).
   - Blocked if the target session is `CLOSED` (`409 SESSION_CLOSED`).
   - Rejects creation if a subject teacher is already assigned (`409 SUBJECT_TEACHER_ALREADY_ASSIGNED`); admins use `PATCH /teacher-assignments/<mapping_id>` to update or end (`teacher_id = null`).

---

## Eligibility Validation (`validate_eligible_academic_teacher`)

Before creating or updating any class-teacher or subject-teacher assignment:
1. Teacher must exist in the caller's `school_id` within `staff_registry` (`404` otherwise, enforcing tenant isolation).
2. `staff_registry.status` must be `'active'` (`400 TEACHER_INACTIVE`). Historical assignments created before a teacher was later deactivated remain visible in read endpoints without breaking history, while any *new* assignment to an inactive teacher is rejected.
3. `staff_registry.role` must be in `{'TEACHER', 'TEACHER_ADMIN'}` (`400 INELIGIBLE_TEACHER_ROLE` — blocks `QR_STAFF`, `QR_OPERATOR`, `CASHIER`, etc.).
4. If an extended `staff_profiles` row exists for the staff member, `staff_profiles.is_active` must not be `FALSE` (`400 TEACHER_INACTIVE`) and `employee_type` must be in `{'TEACHING', 'ADMIN'}` (`400 INELIGIBLE_TEACHER_ROLE` — blocks `NON_TEACHING` / `SUPPORT`).

---

## Visibility & Access Control

- `TEACHER_ADMIN`: Full read (`GET /teacher-assignments`) and write (`POST` / `PATCH`) access (`academics:assignments:read`, `academics:assignments:manage`).
- `TEACHER`: Denied `GET /teacher-assignments` (`403`) and all write routes (`403`). Allowed `GET /teacher-assignments/me` (`academics:assignments:read_own`), which forces `teacher_id = g.erp_identity.user_id`. In `GET /configuration`, receives `my_assignments` instead of `teacher_assignments`.
- `CASHIER`: Denied both `GET /teacher-assignments` and `GET /teacher-assignments/me` (`403`). In `GET /sections`, `GET /class-subjects`, and `GET /configuration`, `class_teacher_*`, `teacher_*`, `teacher_assignments`, and `my_assignments` fields are omitted.
- `QR_STAFF` / `QR_OPERATOR`: Denied all `/api/erp/academics/*` endpoints (`403`).
