-- Migration 009: Add Auto Absent Settings
-- Target: Supabase PostgreSQL

ALTER TABLE school_settings
    ADD COLUMN IF NOT EXISTS auto_absent_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS auto_absent_cutoff_time TIME NOT NULL DEFAULT '12:00:00';
