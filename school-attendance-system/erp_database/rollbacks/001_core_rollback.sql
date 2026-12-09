-- ============================================================================
-- Rollback for ERP Migration 001: Core Registry, ERP Users, ID Counters & Audit
-- WARNING: Destructive — drops Phase A Core tables in reverse dependency order.
-- ============================================================================

DROP TABLE IF EXISTS platform_audit_logs CASCADE;
DROP TABLE IF EXISTS erp_audit_logs CASCADE;
DROP TABLE IF EXISTS id_counters CASCADE;
DROP TABLE IF EXISTS id_entity_types CASCADE;
DROP TABLE IF EXISTS erp_users CASCADE;
DROP TABLE IF EXISTS staff_registry CASCADE;
DROP TABLE IF EXISTS school_registry CASCADE;

DROP FUNCTION IF EXISTS erp_set_updated_at() CASCADE;
