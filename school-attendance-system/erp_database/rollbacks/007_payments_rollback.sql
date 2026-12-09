-- ============================================================================
-- Rollback for ERP Migration 007: Payments, Allocations, Receipts & Refunds
-- ============================================================================

DROP TABLE IF EXISTS fee_adjustments CASCADE;
DROP TABLE IF EXISTS refunds CASCADE;
DROP TABLE IF EXISTS receipts CASCADE;
DROP TABLE IF EXISTS payment_allocations CASCADE;
DROP TABLE IF EXISTS payments CASCADE;
DROP TABLE IF EXISTS payment_idempotency_keys CASCADE;

DROP FUNCTION IF EXISTS erp_verify_payment_allocation_sum() CASCADE;

