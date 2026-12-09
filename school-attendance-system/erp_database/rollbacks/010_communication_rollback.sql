-- ============================================================================
-- Rollback for ERP Migration 010: Communication
-- ============================================================================

DROP TABLE IF EXISTS communication_deliveries CASCADE;
DROP TABLE IF EXISTS communication_messages CASCADE;
DROP TABLE IF EXISTS message_templates CASCADE;

