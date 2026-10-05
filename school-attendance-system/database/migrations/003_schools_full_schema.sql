-- ============================================================================
-- Migration 003: Add missing columns to schools table and fix role constraints
-- Target: Supabase PostgreSQL
-- Run ONCE against the production database.
-- Safe to run multiple times (IF NOT EXISTS / IF EXISTS guards throughout).
-- ============================================================================

-- ── 1. schools table: add missing registration columns ─────────────────────

ALTER TABLE schools
    ADD COLUMN IF NOT EXISTS approval_status     VARCHAR(20)  NOT NULL DEFAULT 'PENDING',
    ADD COLUMN IF NOT EXISTS contact_person_name VARCHAR(100),
    ADD COLUMN IF NOT EXISTS official_email      VARCHAR(255),
    ADD COLUMN IF NOT EXISTS official_phone      VARCHAR(20),
    ADD COLUMN IF NOT EXISTS address             TEXT,
    ADD COLUMN IF NOT EXISTS city                VARCHAR(100),
    ADD COLUMN IF NOT EXISTS state               VARCHAR(100),
    ADD COLUMN IF NOT EXISTS pincode             VARCHAR(10);

-- Back-fill approval_status for any existing rows whose value is still ''
UPDATE schools
SET approval_status = CASE
    WHEN status = 'ACTIVE'      THEN 'APPROVED'
    WHEN status = 'REJECTED'    THEN 'REJECTED'
    WHEN status = 'DEACTIVATED' THEN 'APPROVED'
    ELSE 'PENDING'
END
WHERE approval_status IS NULL OR approval_status = '';

-- Drop and recreate the check constraint so it is idempotent
ALTER TABLE schools
    DROP CONSTRAINT IF EXISTS chk_schools_approval_status;

ALTER TABLE schools
    ADD CONSTRAINT chk_schools_approval_status
    CHECK (approval_status IN ('PENDING', 'APPROVED', 'REJECTED'));

-- Unique index for school_code (school username) — collision prevention
CREATE UNIQUE INDEX IF NOT EXISTS uq_schools_school_code
    ON schools (school_code);

-- ── 2. admin_users table: widen role check to include TEACHER_ADMIN ─────────
--
-- The original schema only allowed ('super_admin', 'admin', 'staff').
-- Phase 2C adds multi-tenant Teacher Admin accounts (role = 'TEACHER_ADMIN').
-- We widen the constraint to include all current roles.
--
-- NOTE: PostgreSQL does not support ALTER CHECK in-place.
--       We must DROP the old constraint and ADD the new one.

ALTER TABLE admin_users
    DROP CONSTRAINT IF EXISTS admin_users_role_check;

ALTER TABLE admin_users
    ADD CONSTRAINT admin_users_role_check
    CHECK (role IN ('super_admin', 'admin', 'staff', 'TEACHER_ADMIN', 'QR_OPERATOR'));

-- Also ensure school_id FK column exists (added in an earlier migration)
ALTER TABLE admin_users
    ADD COLUMN IF NOT EXISTS school_id UUID REFERENCES schools(id) ON DELETE CASCADE;

-- ── 3. school_settings table: ensure school_id column exists ────────────────
--
-- The original schema had a singleton school_settings row (id INT CHECK id=1).
-- Phase 2C uses per-school settings rows.  This migration converts the table.

-- Add school_id if missing
ALTER TABLE school_settings
    ADD COLUMN IF NOT EXISTS school_id UUID REFERENCES schools(id) ON DELETE CASCADE;

-- Relax the singleton constraint so multiple rows are allowed
ALTER TABLE school_settings
    DROP CONSTRAINT IF EXISTS school_settings_pkey;

-- Re-add a proper UUID primary key if the column was INT before
-- (This block is a no-op if the column is already UUID / already migrated)
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'school_settings' AND column_name = 'id'
          AND data_type = 'integer'
    ) THEN
        -- Remove singleton check
        ALTER TABLE school_settings DROP CONSTRAINT IF EXISTS school_settings_id_check;
        -- Change id to UUID
        ALTER TABLE school_settings ALTER COLUMN id DROP DEFAULT;
        ALTER TABLE school_settings ALTER COLUMN id TYPE UUID USING gen_random_uuid();
        ALTER TABLE school_settings ALTER COLUMN id SET DEFAULT gen_random_uuid();
        ALTER TABLE school_settings ADD PRIMARY KEY (id);
    END IF;
END
$$;

-- Add created_at if missing (original schema didn't have it)
ALTER TABLE school_settings
    ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP;

-- ── 4. Indexes ───────────────────────────────────────────────────────────────

CREATE INDEX IF NOT EXISTS idx_admin_users_school_id
    ON admin_users (school_id);

CREATE INDEX IF NOT EXISTS idx_admin_users_role
    ON admin_users (role);

CREATE UNIQUE INDEX IF NOT EXISTS uq_school_settings_school_id
    ON school_settings (school_id);

CREATE INDEX IF NOT EXISTS idx_schools_status
    ON schools (status);

CREATE INDEX IF NOT EXISTS idx_schools_approval_status
    ON schools (approval_status);
