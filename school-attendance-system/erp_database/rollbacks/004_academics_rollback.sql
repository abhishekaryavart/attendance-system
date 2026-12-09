-- ============================================================================
-- Rollback for ERP Migration 004: Academics & Staff Profiles
-- ============================================================================

DROP TABLE IF EXISTS staff_profiles CASCADE;
DROP TABLE IF EXISTS class_subjects CASCADE;
DROP TABLE IF EXISTS subjects CASCADE;
DROP TABLE IF EXISTS sections CASCADE;
DROP TABLE IF EXISTS classes CASCADE;
DROP TABLE IF EXISTS academic_years CASCADE;

ALTER TABLE IF EXISTS staff_registry
    DROP CONSTRAINT IF EXISTS uq_staff_registry_school_id;

