# Step 7I — Migration 016 Database Validation Report

> **Date:** 2026-12-03  
> **Scope:** Approved additive Migration `016` ([016_comprehensive_student_profile.sql](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/migrations/016_comprehensive_student_profile.sql) + guarded [016_comprehensive_student_profile_rollback.sql](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/rollbacks/016_comprehensive_student_profile_rollback.sql) + [test_10_migration_016.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/tests/test_10_migration_016.py)) in `erp_database/` only.  
> **Status:** **PASS (Isolated PostgreSQL 18.4 Scratch Database)** — `102 PASS`, `0 FAIL`, `0 SKIPPED`, `5 PENDING` (pre-existing Step 3/5/9 SQL-runner markers). Migrations `001`–`015` and `attendance_db` remain completely unmodified.

---

## 1. Approved Schema Extensions Validated (`016_comprehensive_student_profile.sql`)

1. **Pre-Migration Conflict & Normalization Guard (`DO $$`):**
   - Safely normalizes case/whitespace on valid `students.blood_group` values (`'a+' -> 'A+'`, `' Unknown ' -> 'UNKNOWN'`) and aborts cleanly if any unmapped invalid `blood_group` exists.
   - Detects any pre-existing case-insensitive duplicates across `(school_id, academic_year_id, class_id, section_id, LOWER(BTRIM(roll_no)))` and `(school_id, academic_year_id, class_id, LOWER(BTRIM(roll_no))) WHERE section_id IS NULL` without auto-renumbering or losing records.
2. **Files Constraint Extensions (`files`):**
   - Adds `'GUARDIAN'` to `chk_files_owner_entity_type` and `'PREVIOUS_MARKSHEET'`, `'ADDRESS_PROOF'` to `chk_files_category` without modifying `003_files.sql`.
3. **Comprehensive Personal, Structured Addresses, Previous School, Gov IDs & Preferences (`admission_applications`, `students`):**
   - Adds optional `blood_group` (`CHECK IN ('A+','A-','B+','B-','AB+','AB-','O+','O-','UNKNOWN')`), `nationality`, `religion`, `category`, `identification_mark`, mobile/email, structured Current & Permanent address columns (`same_as_current_address`), previous school/TC details, optional `pen_number` / `apaar_id` (unique school-scoped partial indexes on `students`), and preference flags (`admission_type`, `transport_required`, `hostel_required`).
   - Preserves existing `address`, `city`, `state`, `pincode` (expanded to `VARCHAR(20)`), seeds `current_address_line1` non-destructively from existing `address`, and never assumes current address equals permanent address or fabricates missing locality/district/country values.
4. **Restricted Medical Profile (`student_medical_profiles`):**
   - Stores optional allergies, existing conditions, regular medication, special/disability requirements, and emergency contact details in an isolated table supporting pre-conversion admission linkage and 1:1 per-student linkage without duplicating `blood_group`.
5. **Guardian & Emergency Contact Extensions (`guardians`, `student_guardians`):**
   - Adds `guardians.photo_file_id` with same-school composite FK to `files(school_id, id)` and `student_guardians.is_emergency_contact`.
6. **Case-Insensitive Roll Number Integrity (`student_enrollments`):**
   - Replaces exact-case `015` indexes with `uq_enrollments_section_roll_no_ci` and `uq_enrollments_class_roll_no_ci` on `LOWER(BTRIM(roll_no))`, verified with concurrent `'r05'`/`'R05'` races both with and without sections.

---

## 2. Database Suite Results (`erp_database/tests/run_all_tests.py`)

| Suite | Passed | Failed | Skipped | Pending | Scope |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `lifecycle` | 36 | 0 | 0 | 0 | Fresh `001`..`016` apply, seed x2, inventory (`56` tables, `9` `erp_*` functions), rollback x16, reapply |
| `id_counters` | 6 | 0 | 0 | 1 | Parallel ID counters + Step 3 marker |
| `isolation` | 6 | 0 | 0 | 0 | Composite FK & multi-school isolation |
| `financial` | 7 | 0 | 0 | 2 | Append-only ledger + Step 9 markers |
| `module_control` | 8 | 0 | 0 | 2 | Module/feature scope + Step 4/5 markers |
| `migration_012` | 6 | 0 | 0 | 0 | `STAFF_ATTENDANCE`, `ATTENDANCE`/`ERP` scopes |
| `migration_013` | 9 | 0 | 0 | 0 | `platform_super_admins`, `token_version`, `erp_revoked_tokens` |
| `migration_014` | 9 | 0 | 0 | 0 | Class progression cycles, concurrency & historical teachers |
| `migration_015` | 7 | 0 | 0 | 0 | Migration 015 triggers, Option A, concurrent conversion & rollback guard |
| `migration_016` | 8 | 0 | 0 | 0 | Fresh 016, CI roll & BG conflict guards, 015->016 preservation, CI roll concurrency, medical/files & guarded rollback |
| **Total** | **102** | **0** | **0** | **5** | `SCRATCH_DB=erp_test_20261203_132236_d27d63`, `DROPPED=True` |
