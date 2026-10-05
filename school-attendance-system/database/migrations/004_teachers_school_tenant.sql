-- ============================================================================
-- Migration 004: Add school_id to teachers table + teacher_code uniqueness
--                per school + schools.school_code index
-- Target: Supabase PostgreSQL
-- Run ONCE. Safe to re-run (IF NOT EXISTS / IF EXISTS guards throughout).
-- ============================================================================

-- ── 1. teachers: add school_id FK ────────────────────────────────────────────
ALTER TABLE teachers
    ADD COLUMN IF NOT EXISTS school_id UUID REFERENCES schools(id) ON DELETE CASCADE;

-- ── 2. teachers: drop the old platform-wide UNIQUE on teacher_code ───────────
--   The old constraint made teacher_code unique across ALL schools.
--   We need it unique only WITHIN a school (school_id, teacher_code).
ALTER TABLE teachers
    DROP CONSTRAINT IF EXISTS teachers_teacher_code_key;

DROP INDEX IF EXISTS idx_teachers_teacher_code;

-- ── 3. teachers: composite unique (school_id, teacher_code) ──────────────────
CREATE UNIQUE INDEX IF NOT EXISTS uq_teachers_school_teacher_code
    ON teachers (school_id, teacher_code);

-- ── 4. teachers: keep teacher_code still unique platform-wide as a safety net
--   (school_code is embedded in teacher_code, e.g. NGAS-1001-1001, so it is
--    naturally unique platform-wide already — this index makes the DB enforce it)
CREATE UNIQUE INDEX IF NOT EXISTS uq_teachers_teacher_code
    ON teachers (teacher_code);

-- ── 5. teachers: mobile unique per school (not platform-wide) ────────────────
ALTER TABLE teachers
    DROP CONSTRAINT IF EXISTS teachers_mobile_key;

DROP INDEX IF EXISTS idx_teachers_mobile;

CREATE UNIQUE INDEX IF NOT EXISTS uq_teachers_school_mobile
    ON teachers (school_id, mobile);

-- ── 6. Helpful indexes ────────────────────────────────────────────────────────
CREATE INDEX IF NOT EXISTS idx_teachers_school_id
    ON teachers (school_id);

CREATE INDEX IF NOT EXISTS idx_teachers_school_status
    ON teachers (school_id, status);

-- ── 7. schools: ensure school_code has a unique index (may already exist) ─────
CREATE UNIQUE INDEX IF NOT EXISTS uq_schools_school_code
    ON schools (school_code);
