# Step 6I — Migration 014 Database Validation Report

> **Date:** 2026-12-03  
> **Scope:** Additive Migration `014` (`014_academic_progression.sql` + guarded `014_academic_progression_rollback.sql`) — Configurable Class Progression, Terminal Classes, and Session-Scoped Historical Class Teacher Assignments (`erp_database/` only).  
> **Status:** **PASS (Isolated PostgreSQL 18.4 Scratch Database)** — `85 PASS`, `0 FAIL`, `0 SKIPPED`, `5 PENDING` (pre-existing Step 3/5/9 runner markers). Migrations `001`–`013` and legacy `attendance_db` remain completely unmodified.

---

## 1. Schema Changes Validated (`014_academic_progression.sql`)

1. **`classes` Extension:**
   - `next_class_id UUID NULL` with same-school composite FK `fk_classes_next_class (school_id, next_class_id) REFERENCES classes(school_id, id) ON DELETE RESTRICT`.
   - `is_terminal BOOLEAN NOT NULL DEFAULT FALSE`.
   - `chk_classes_no_self_next` (`next_class_id IS NULL OR next_class_id <> id`).
   - `chk_classes_terminal_no_next` (`NOT (is_terminal = TRUE AND next_class_id IS NOT NULL)`).
   - Partial index `idx_classes_school_next_class ON classes (school_id, next_class_id) WHERE next_class_id IS NOT NULL`.
   - Trigger `trg_classes_validate_progression` (`erp_validate_class_progression()`): acquires per-school transaction advisory lock (`pg_advisory_xact_lock`), blocks deactivation of referenced target classes, rejects inactive/missing targets, and rejects cycles (2-node and multi-node recursive walk up to 200 hops).
2. **`sections` Composite Unique Key:**
   - Added `uq_sections_school_class_id UNIQUE (school_id, class_id, id)`.
3. **`class_teacher_assignments` Table:**
   - Normalized school-, session-, class-, and section-scoped historical table with composite FKs to `academic_years(school_id, id)`, `sections(school_id, class_id, id)`, and `staff_registry(school_id, id)`.
   - `status IN ('ACTIVE', 'REPLACED', 'ENDED')`, `chk_cta_dates (assigned_until IS NULL OR assigned_until >= assigned_from)`.
   - Partial unique index `uq_cta_one_active_per_section_year (school_id, academic_year_id, section_id) WHERE status = 'ACTIVE'`.
   - Trigger `trg_cta_validate_assignment` (`erp_validate_class_teacher_assignment()`): serializes per `(school_id, academic_year_id, section_id)`, blocks closed-session edits/deletes, validates bounds inside session `[start_date, end_date]`, blocks inactive sections, and prevents overlapping date intervals.
4. **Safe Legacy `sections.class_teacher_id` Compatibility Backfill:**
   - Backfills ONLY when a school has strictly one `academic_years` row that is `ACTIVE` and `is_current = TRUE` (using `sections.created_at` clamped to session dates).
   - Preserves original `sections.class_teacher_id` without fabricating records whenever multiple sessions, upcoming-only sessions, or zero sessions exist.

---

## 2. Guarded Rollback Behavior (`014_academic_progression_rollback.sql`)

- Automatically raises an exception and refuses destructive rollback if any `classes` row has `next_class_id IS NOT NULL` or `is_terminal = TRUE`, OR if any `class_teacher_assignments` row exists (unless maintenance explicitly clears/archives them first or sets `SET LOCAL erp.allow_destructive_014_rollback = 'YES'`).
- Re-rolls cleanly on empty/reconciled schemas and re-applies `014` idempotently.

---

## 3. Suite Results Summary (`erp_database/tests/run_all_tests.py`)

| Suite | Passed | Failed | Skipped | Pending | Notes |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `lifecycle` | 35 | 0 | 0 | 0 | Includes `001`..`014` apply, seed x2, 55 tables, 7 `erp_*` functions, rollback x14, reapply |
| `id_counters` | 6 | 0 | 0 | 1 | Includes 300 parallel IDs + Step 3 Python stub marker |
| `isolation` | 6 | 0 | 0 | 0 | Composite FK & cross-school isolation across 001..014 |
| `financial` | 7 | 0 | 0 | 2 | Append-only ledger & deferred allocation + 2 Step 9 backend markers |
| `module_control` | 8 | 0 | 0 | 2 | Scope gating & 2 Step 4/5 backend markers |
| `migration_012` | 6 | 0 | 0 | 0 | `STAFF_ATTENDANCE`, `ATTENDANCE`/`ERP` scopes, 6 features |
| `migration_013` | 9 | 0 | 0 | 0 | `platform_super_admins`, `token_version`, `erp_revoked_tokens` |
| `migration_014` | 8 | 0 | 0 | 0 | Fresh 014, 013->014 upgrade preservation, cycles, concurrent cycle lock, teacher history, guarded rollback |
| **Total** | **85** | **0** | **0** | **5** | Executed cleanly on isolated `erp_test_*` scratch DB (`DROPPED=True`) |
