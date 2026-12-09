-- ============================================================================
-- Rollback for ERP Migration 011: Reporting Views
-- ============================================================================

DROP VIEW IF EXISTS v_transport_route_occupancy;
DROP VIEW IF EXISTS v_exam_student_results;
DROP VIEW IF EXISTS v_class_fee_dues;
DROP VIEW IF EXISTS v_daily_collection_summary;
DROP VIEW IF EXISTS v_student_fee_summary;
DROP VIEW IF EXISTS v_student_directory;

