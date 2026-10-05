-- ============================================================================
-- Migration 007: Add school_id to attendance table
-- Target: Supabase PostgreSQL
-- Run ONCE. Safe to re-run (IF NOT EXISTS / IF EXISTS guards throughout).
-- ============================================================================

-- Add school_id if missing
ALTER TABLE attendance
    ADD COLUMN IF NOT EXISTS school_id UUID REFERENCES schools(id) ON DELETE CASCADE;

-- Create an index for faster queries on school_id
CREATE INDEX IF NOT EXISTS idx_attendance_school_id
    ON attendance (school_id);
