-- ============================================================================
-- Rollback for ERP Migration 005: Admissions, Students, Guardians & Attendance
-- ============================================================================

DROP TABLE IF EXISTS student_attendance CASCADE;
DROP TABLE IF EXISTS student_import_rows CASCADE;
DROP TABLE IF EXISTS student_import_batches CASCADE;
DROP TABLE IF EXISTS student_enrollments CASCADE;
DROP TABLE IF EXISTS student_guardians CASCADE;
DROP TABLE IF EXISTS guardians CASCADE;
DROP TABLE IF EXISTS students CASCADE;
DROP TABLE IF EXISTS admission_applications CASCADE;

ALTER TABLE IF EXISTS files
    DROP CONSTRAINT IF EXISTS uq_files_school_id;

