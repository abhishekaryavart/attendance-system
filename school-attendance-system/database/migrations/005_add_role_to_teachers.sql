-- ============================================================================
-- Migration 005: Add role to teachers table
-- Target: Supabase PostgreSQL
-- Run ONCE. Safe to re-run (IF NOT EXISTS / IF EXISTS guards throughout).
-- ============================================================================

ALTER TABLE teachers ADD COLUMN IF NOT EXISTS role VARCHAR(20) NOT NULL DEFAULT 'TEACHER' CHECK (role IN ('TEACHER', 'QR_STAFF'));
