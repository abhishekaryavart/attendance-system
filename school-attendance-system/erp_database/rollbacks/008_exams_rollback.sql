-- ============================================================================
-- Rollback for ERP Migration 008: Exams, Grading, Marks & Admit Cards
-- ============================================================================

DROP TABLE IF EXISTS admit_cards CASCADE;
DROP TABLE IF EXISTS eligibility_rules CASCADE;
DROP TABLE IF EXISTS exam_marks CASCADE;
DROP TABLE IF EXISTS exam_schedules CASCADE;
DROP TABLE IF EXISTS exams CASCADE;
DROP TABLE IF EXISTS grading_scales CASCADE;

