# Step 7A-DB — Migration 015 Database Validation Report

> **Date:** 2026-12-03  
> **Scope:** Approved additive Migration `015` (`015_student_management_extensions.sql` + guarded `015_student_management_extensions_rollback.sql`) in `erp_database/` only.  
> **Status:** **PASS (Isolated PostgreSQL 18.4 Scratch Database)** — `94 PASS`, `0 FAIL`, `0 SKIPPED`, `5 PENDING` (pre-existing Step 3/5/9 SQL-runner markers). Migrations `001`–`014` and `attendance_db` remain completely unmodified.

---

## 1. Approved Schema Extensions Validated (`015_student_management_extensions.sql`)

1. **Pre-Migration Conflict Detection (`DO $$` Guard):**
   - Verifies zero duplicate `admission_application_id` rows on `students`, zero blank/untrimmed/duplicate `roll_no` conflicts in `student_enrollments`, and zero invalid/backward/cyclic `promoted_from_enrollment_id` lineage before applying indexes; refuses to silently renumber, merge, or delete existing data.
2. **`students` Profile, Admission Number & Lifecycle Extensions:**
   - Added `admission_no VARCHAR(40)`, `mobile VARCHAR(20)`, `email VARCHAR(255)`, `previous_school VARCHAR(200)`, `lifecycle_effective_date DATE`, `lifecycle_reason VARCHAR(255)`.
   - Added `chk_students_admission_no_nonblank`, school-scoped case-insensitive `uq_students_school_admission_no (school_id, UPPER(BTRIM(admission_no))) WHERE admission_no IS NOT NULL`, `uq_students_school_application (school_id, admission_application_id) WHERE admission_application_id IS NOT NULL`, and immutability trigger `trg_students_immutable_ids` (`student_code` forever immutable; `admission_no` immutable once assigned while permitting `NULL -> value` reconciliation).
3. **`student_guardians` Soft-End Relationship History:**
   - Replaced unconditional `uq_student_guardians_pair` with active-only `uq_student_guardians_active_pair (school_id, student_id, guardian_id) WHERE is_active = TRUE`.
   - Added `is_active BOOLEAN NOT NULL DEFAULT TRUE`, `ended_at TIMESTAMPTZ`, `ended_by UUID`, `end_reason VARCHAR(200)` with `chk_sg_ended_consistency` and `chk_sg_inactive_not_active_contact` (guaranteeing inactive links cannot retain `is_primary_contact` or `is_fee_payer`).
4. **`student_enrollments` Roll Uniqueness, Promotion Decisions & Option A Trigger:**
   - Added `promotion_decision` (`PENDING`, `HOLD`, `PROMOTE`, `REPEAT`, `COMPLETE`), `promotion_remarks`, `promoted_by`, `promoted_at`, `decision_updated_at`.
   - Added `uq_enrollments_section_roll_no` and `uq_enrollments_class_roll_no`, `chk_enrollments_roll_no_nonblank`, and `chk_enrollments_decision_consistency`.
   - Trigger `trg_student_enrollments_integrity` enforces Option A closed-session protection (`CLOSED` academic sessions forbid deletes, inserts, placement modifications, and non-rollover updates without `SET LOCAL erp.rollover_context = 'AUTHORIZED'`) plus same-student, forward-session, cycle-free promotion lineage.
5. **`student_import_batches` Preview & Idempotency Metadata:**
   - Added `preview_hash VARCHAR(64)`, `preview_expires_at TIMESTAMPTZ`, `idempotency_key VARCHAR(80)`, and `uq_import_batches_school_idempotency`.

---

## 2. Database Suite Results (`erp_database/tests/run_all_tests.py`)

| Suite | Passed | Failed | Skipped | Pending | Scope |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `lifecycle` | 36 | 0 | 0 | 0 | Fresh `001`..`015` apply, seed x2, inventory (`55` tables, `9` `erp_*` functions), rollback x15, reapply |
| `id_counters` | 6 | 0 | 0 | 1 | Parallel ID counters + Step 3 stub marker |
| `isolation` | 6 | 0 | 0 | 0 | Composite FK & multi-school isolation |
| `financial` | 7 | 0 | 0 | 2 | Append-only ledger + 2 Step 9 backend markers |
| `module_control` | 8 | 0 | 0 | 2 | Module/feature scope + 2 Step 4/5 backend markers |
| `migration_012` | 6 | 0 | 0 | 0 | `STAFF_ATTENDANCE`, `ATTENDANCE`/`ERP` scopes |
| `migration_013` | 9 | 0 | 0 | 0 | `platform_super_admins`, `token_version`, `erp_revoked_tokens` |
| `migration_014` | 9 | 0 | 0 | 0 | Class progression cycles, concurrency & historical teachers |
| `migration_015` | 7 | 0 | 0 | 0 | Fresh 015, conflict abort, 014->015 upgrade, concurrent app/roll, guardian history, Option A, guarded rollback |
| **Total** | **94** | **0** | **0** | **5** | `SCRATCH_DB=erp_test_20261203_122811_0dd509`, `DROPPED=True` |
