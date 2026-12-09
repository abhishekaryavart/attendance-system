-- ============================================================================
-- Rollback for ERP Migration 003: School-Scoped Files Metadata
-- WARNING: Destructive — drops the files metadata table.
-- ============================================================================

DROP TABLE IF EXISTS files CASCADE;

