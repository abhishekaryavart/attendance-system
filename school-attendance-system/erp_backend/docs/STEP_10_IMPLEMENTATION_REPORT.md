# IndicPro ERP — Step 10 Implementation & Deferred Validation Report

> **Status:** **`IMPLEMENTED — OFFLINE VERIFIED — FINAL LIVE VALIDATION DEFERRED`**  
> **Scope:** Step `10` — Basic Examination Management (Exam Setup, Subject Schedules, Eligibility Rules, Individual/Bulk Admit Cards, Grading Rules, Marks Entry/Corrections, Publication, and Report Card Document-Data JSON — simplified Phase 1 scope)  
> **Schema Target:** `erp_db (001-019)` — Migrations `001`–`019` remain frozen (`0` new migrations, `0` new dependencies, `0` live DB modifications)  
> **Validation Boundary:** Functional tests executed **offline** using in-memory repositories and fake DB fixtures; live PostgreSQL validation remains explicitly deferred.

---

## 1. Files Created / Modified

| Area | File | Capability |
| :--- | :--- | :--- |
| **Permissions** | [permissions.py](../../erp_backend/app/auth/permissions.py) | Activated `exams:read`, `exams:manage`, `exams:schedules:read`, `exams:schedules:write`, `exams:marks:read`, `exams:marks:write`, `exams:results:read`, `exams:results:publish`, `exams:grading:manage`, `admit_cards:read`, `admit_cards:issue`, `admit_cards:override_fee_gate` (`TEACHER_ADMIN` all; `TEACHER` assigned `exams:read`, `exams:schedules:read`, `exams:marks:read`, `exams:marks:write`, `exams:results:read` only; `CASHIER` & other roles denied); kept `FUTURE_PERMISSION_NAMESPACES` >= 2 entries across `exams` & `admit_cards`. |
| **Exam Repository** | [exam_repository.py](../../erp_backend/app/repositories/exam_repository.py) | Created `ExamRepository` (`exams`, `exam_schedules`, `grading_scales`, `eligibility_rules`, `admit_cards`, `exam_marks`) reusing `student_enrollments`, `class_subjects`, `class_teacher_assignments`, `fee_invoices`, and `staff_registry`. |
| **Exam Service** | [exam_service.py](../../erp_backend/app/services/exam_service.py) | Created `ExamService` (`IDGenerator` `EXAM` / `EXM` & `ADMIT_CARD` / `ADM`, `ADMIT_CARD_FEE_GATE` optional fee eligibility, duplicate admit card number preservation, marks validation & absent handling, school/fallback grading, authorized corrections audit history, draft/published report cards, desktop JSON branding integration). |
| **API Blueprint & Wiring** | [examinations.py](../../erp_backend/app/api/examinations.py), [`api/__init__.py`](../../erp_backend/app/api/__init__.py), [`app/__init__.py`](../../erp_backend/app/__init__.py) | Registered `exams_bp` under `/api/erp/exams*` (`Cache-Control: private, no-store`, `X-Content-Type-Options: nosniff`) enforcing `EXAMS` / `ADMIT_CARDS` (`domain_scope="ERP"`) and wired `app.extensions["exam_service"]`. |
| **Offline Tests** | [test_step10_examinations.py](../../erp_backend/tests/test_step10_examinations.py) | Added `4` offline tests covering permissions, entitlements, exam setup/schedules, optional fee-gate & bulk admit cards, reprint preservation, marks/absent/grading/corrections, teacher assignment restrictions, cross-school isolation, and rollback, plus `1` deferred `*_configured_online` placeholder. |

---

## 2. API Summary (`/api/erp/exams*`)

- **Grading Rules (`EXAMS` `ERP`):**
  - `GET /api/erp/exams/grading-scales` (`exams:read`)
  - `PUT /api/erp/exams/grading-scales` (`exams:grading:manage` — `TEACHER_ADMIN`)
- **Examinations & Schedules (`EXAMS` `ERP`):**
  - `GET /api/erp/exams` (`exams:read`), `POST /api/erp/exams` (`exams:manage` — `TEACHER_ADMIN`)
  - `GET /api/erp/exams/<exam_id>` (`exams:read`), `PATCH /api/erp/exams/<exam_id>` (`exams:manage` — `TEACHER_ADMIN`)
  - `GET /api/erp/exams/<exam_id>/schedules` (`exams:schedules:read` — `TEACHER` scoped to assigned classes/subjects)
  - `POST /api/erp/exams/<exam_id>/schedules` & `PATCH /api/erp/exams/<exam_id>/schedules/<schedule_id>` (`exams:schedules:write` — `TEACHER_ADMIN`)
- **Eligibility & Admit Cards (`ADMIT_CARDS` `ERP`):**
  - `GET /api/erp/exams/eligibility-rules` (`admit_cards:read`), `POST /api/erp/exams/eligibility-rules` (`admit_cards:issue` — `TEACHER_ADMIN`)
  - `GET /api/erp/exams/<exam_id>/admit-cards/eligibility` (`admit_cards:read`; fee clearance **not** enforced by default unless `ADMIT_CARD_FEE_GATE` is enabled and an active rule exists)
  - `POST /api/erp/exams/<exam_id>/admit-cards/issue` (`admit_cards:issue` — individual `student_id` or class bulk `class_id`; preserves existing `admit_card_no` on reprint/re-issue; supports explicit `override_eligibility` + `override_reason`)
  - `GET /api/erp/exams/<exam_id>/admit-cards` (`admit_cards:read`), `POST /api/erp/exams/<exam_id>/admit-cards/<admit_card_id>/revoke` (`admit_cards:issue`)
  - `GET /api/erp/exams/<exam_id>/admit-cards/<admit_card_id>/document-data` & `GET /api/erp/exams/<exam_id>/admit-cards/bulk-document-data` (`admit_cards:read` — structured JSON with school branding, photo ref, admission no, class/section/roll no, schedule, instructions, and signatory metadata)
- **Marks, Publication & Report Cards (`EXAMS` `ERP`):**
  - `GET /api/erp/exams/<exam_id>/schedules/<schedule_id>/marks` & `POST .../marks` (`exams:marks:read` / `exams:marks:write`; `TEACHER` restricted to assigned class/subject in `class_subjects` / `class_teacher_assignments` and unlocked/unpublished exams; `TEACHER_ADMIN` required for post-lock/post-publish `is_correction=true` with audited `before`/`after` values & `correction_reason`)
  - `POST /api/erp/exams/<exam_id>/publish` (`exams:results:publish` — `TEACHER_ADMIN`)
  - `GET /api/erp/exams/<exam_id>/report-cards/students/<student_id>/document-data` & `GET /api/erp/exams/<exam_id>/report-cards/document-data` (`exams:results:read` — `TEACHER` scoped to assigned class/section; desktop JSON with historical `academic_year` enrollment details, subject marks/absent/pass/fail, percentage, grade, and branding)

---

## 3. Existing Schema Limitations (`008_exams.sql`) Noted Without New Migrations

- **`admit_cards` & `exams` Historical Snapshot Columns:** Migration `008` does not store a frozen JSONB branding/instructions snapshot on `admit_cards` or `exams`. Admit cards and report cards read school branding live (`SchoolBrandingService`) alongside immutable exam metadata and `student_enrollments` (`academic_year`, `class`, `section`, `roll_no`).
- **`exam_marks.entered_by` Staff FK:** Migration `008` enforces `FOREIGN KEY (school_id, entered_by) REFERENCES staff_registry(school_id, id)`, requiring active `staff_registry` actors (`TEACHER_ADMIN` / `TEACHER`) — enforced in `ExamService.submit_schedule_marks`.
- **Single Lock / Publication State at Exam & Mark Level:** Post-publication corrections update `exam_marks` in place with `EXAM_MARKS_CORRECTED` audit records (`marks_before`, `marks_after`, `correction_reason`) since `008` has no separate marks-revision table.
- **No Server PDF/Excel:** PDF, Excel, and printing remain desktop-side in Step 13.

---

## 4. Actual Offline Verification Results *(Post-Final Edit)*

- **`compileall`:** Exit `0` across `erp_backend/app`, `test_step10_examinations.py`, and regression suites.
- **Offline Pytest (`-k "not configured_online"`, isolated cache `C:\Users\abhis\AppData\Local\Temp\pytest_cache_step10_offline`):**
  - Full Step `9E`–`10` + `test_config.py` + `test_online_db_safeguards.py` run cleanly (`test_step10_examinations.py`: `4` PASS, `1` `*_configured_online` deselected).
- **Protected-File SHA-256 Baseline (`step10_protected_hashes_before.json`):** **`7,631 / 7,631`** matched (`0` missing, `0` mismatched); Step `9D.7H` `.pytest_cache\v\cache\lastfailed` (`29` entries) preserved untouched.

---

## 5. Deferred Live PostgreSQL Validation Requirements

1. Execute live Migration `008` queries across `grading_scales`, `exams`, `exam_schedules`, `exam_marks`, `eligibility_rules`, and `admit_cards` (`test_step10_live_postgres_exams_admit_cards_and_marks_configured_online`), including `IDGenerator` (`EXAM`, `ADMIT_CARD`), `fk_em_entered_by`, `chk_marks_absent`, `uq_admit_cards_exam_student`, and `uq_exam_schedules_unique`.
2. Verify live SQL joins in `is_teacher_assigned_for_schedule`, `is_teacher_assigned_for_class_or_section`, `get_students_fee_standing` (`ADMIT_CARD_FEE_GATE` ON vs OFF), `list_admit_cards`, and `list_marks_for_exam_students` (including student photo download authorization via `/api/erp/files/<file_id>/download`).
3. Execute live concurrency/rollback tests (simultaneous bulk admit-card issuance, simultaneous class marks entry, and failed transaction rollbacks) alongside all pending Step `9` deferred checks.
