-- ============================================================================
-- Rollback for ERP Migration 006: Billing & Append-Only Fee Ledger
-- ============================================================================

DROP TABLE IF EXISTS student_fee_ledger CASCADE;
DROP TABLE IF EXISTS fee_invoice_items CASCADE;
DROP TABLE IF EXISTS fee_invoices CASCADE;
DROP TABLE IF EXISTS student_fee_discounts CASCADE;
DROP TABLE IF EXISTS fee_structures CASCADE;
DROP TABLE IF EXISTS fee_heads CASCADE;

DROP FUNCTION IF EXISTS erp_prevent_ledger_mutation() CASCADE;

