# IndicPro ERP — Academic Management Module (`Step 6`)

## Overview

The Step 6 Academic Management module provides multi-tenant, database-backed academic configuration APIs under `/api/erp/academics/` while preserving all legacy attendance tables, endpoints, and identifiers.

All academic endpoints enforce:
1. Authenticated ERP JWT validation (`@require_erp_auth`, including `token_version` and `erp_revoked_tokens` checks).
2. Granular colon-delimited RBAC (`@require_permissions(..., scope="school")`) and strict `school_id` tenant isolation (`enforce_tenant_school_scope`).
3. Subscription & module entitlement gating via `@require_entitlement("SCHOOL", domain_scope="ERP")`, tying academic APIs exclusively to the active `ERP` subscription and `SCHOOL` module toggle (never blocked by `ATTENDANCE` subscription state).

---

## Core Academic Entities (`erp_database/migrations/004_academics.sql`)

| Entity | PostgreSQL Table | School-Scoped? | Notes |
| :--- | :--- | :--- | :--- |
| Academic Sessions | `academic_years` | Yes (`school_id`) | Lifecycle `UPCOMING` -> `ACTIVE` (`is_current = TRUE`) -> `CLOSED` (`is_current = FALSE`, read-only). Partial unique index `uq_academic_years_one_current` guarantees at most one current session per school. |
| Classes | `classes` | Yes (`school_id`) | School-defined grades/programs (`class_code` uppercased, `name`, `numeric_order`, `is_active`). Never hardcoded globally; deactivated via `is_active = FALSE`. |
| Sections | `sections` | Yes (`school_id`) | Belongs to a class in the same school (`uq_sections_school_name` on `(school_id, class_id, name)`). Optional `capacity` (`>= 1` or `NULL`), `class_teacher_id`, and `is_active`. |
| Subjects | `subjects` | Yes (`school_id`) | Catalog of school subjects with `subject_code`, `name`, and `subject_type IN ('CORE', 'ELECTIVE', 'LAB', 'ACTIVITY')`. |
| Class-Subject Mappings | `class_subjects` | Yes (`school_id`) | Session-scoped mapping (`academic_year_id`, `class_id`, optional `section_id`, `subject_id`, optional `teacher_id`, `is_mandatory`). Protected against `is_mandatory` flip to `FALSE` if referenced by `exam_schedules`. |

---

## Implemented Service Layer

- `app/services/academic_session_service.py` — Session CRUD, atomic `SELECT ... FOR UPDATE` serialized activation/close, audit trail.
- `app/services/class_service.py` — School-scoped class CRUD and soft activation/deactivation.
- `app/services/section_service.py` — Class-linked section CRUD, capacity bounds (`1..500`), active-parent-class check.
- `app/services/subject_service.py` — School-scoped subject CRUD and `subject_type` validation.
- `app/services/academic_mapping_service.py` — Session/class/section/subject mapping, closed-session read-only lock (`SESSION_CLOSED`), teacher eligibility check, downstream `exam_schedules` protection (`REFERENCED_BY_EXAMS`).
- `app/services/teacher_assignment_service.py` — Unified management over `sections.class_teacher_id` and `class_subjects.teacher_id`.
- `app/services/academic_configuration_service.py` — Bounded (`limit <= 200`) consolidated snapshot (`GET /api/erp/academics/configuration`) with role-filtered teacher visibility.

---

## Student Promotion & Rollover Readiness (Updated for Step 6I / Migration 014)

Migration `014` resolved the two academic architecture prerequisites prior to Step 7:
1. **Explicit Class Progression (`classes.next_class_id`, `classes.is_terminal`):** Schools configure explicit next-class targets (`CONFIGURED`), terminal graduating classes (`TERMINAL`), or leave classes explicitly `UNCONFIGURED` (never inferred from `name` or `numeric_order + 1`, and never auto-treated as terminal). Advisory-locked DB triggers + recursive graph checks prevent self-references, multi-node cycles, inactive/foreign targets, and referenced-class deactivation. See [CLASS_PROGRESSION.md](CLASS_PROGRESSION.md).
2. **Session-Scoped Historical Class Teachers (`class_teacher_assignments`):** Section class teacher assignments now preserve multi-year history, mid-year replacements (`REPLACED`/`ENDED`), and upcoming-session setup while maintaining `sections.class_teacher_id` compatibility projection.
3. **`student_enrollments` Architecture Reused (`005_students.sql`):** Year-scoped student enrollment uniqueness (`uq_enrollments_student_year`), outcomes (`ACTIVE`, `PROMOTED`, `DETAINED`, `TRANSFERRED`, `COMPLETED`), and prior-enrollment lineage (`promoted_from_enrollment_id`) remain untouched and ready for Step 7 student admission, enrollment, and promotion workflows (not implemented in Step 6/6I).
