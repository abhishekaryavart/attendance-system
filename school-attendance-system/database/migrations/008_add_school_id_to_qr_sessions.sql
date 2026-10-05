-- ============================================================================
-- Migration 008: Add school_id to qr_sessions table
-- Target: Supabase PostgreSQL
-- ============================================================================

ALTER TABLE qr_sessions
    ADD COLUMN IF NOT EXISTS school_id UUID REFERENCES schools(id) ON DELETE CASCADE;

CREATE INDEX IF NOT EXISTS idx_qr_sessions_school_id
    ON qr_sessions (school_id);
