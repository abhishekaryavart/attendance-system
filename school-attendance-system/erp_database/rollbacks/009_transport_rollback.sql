-- ============================================================================
-- Rollback for ERP Migration 009: Transport
-- ============================================================================

DROP TABLE IF EXISTS student_transport_assignments CASCADE;
DROP TABLE IF EXISTS route_stops CASCADE;
DROP TABLE IF EXISTS transport_routes CASCADE;
DROP TABLE IF EXISTS vehicles CASCADE;

