-- ============================================================================
-- ERP Proposed Migration 020: School Branding Website Visibility Toggle
-- Status: PROPOSAL ONLY — NOT APPLIED OR PROMOTED TO erp_database/migrations/
-- Depends on: 018_school_settings_and_branding.sql, 019_payment_and_financial_extensions.sql
-- Reuses:     erp_db.school_registry.website (chk_sr_website)
-- Scope:      Adds school_branding_settings.show_website BOOLEAN NOT NULL DEFAULT TRUE.
--             Preserves all existing historical receipts.branding_snapshot and
--             fee_invoices.branding_snapshot records without rewriting or fabrication.
-- ============================================================================

BEGIN;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM information_schema.tables
        WHERE table_schema = 'public'
          AND table_name = 'school_branding_settings'
    ) THEN
        RAISE EXCEPTION 'MIGRATION_020_PREREQ_MISSING: school_branding_settings (018) must exist before applying Migration 020.';
    END IF;
END
$$;

ALTER TABLE school_branding_settings
    ADD COLUMN IF NOT EXISTS show_website BOOLEAN NOT NULL DEFAULT TRUE;

COMMENT ON COLUMN school_branding_settings.show_website IS
    'Controls whether school_registry.website appears on newly generated document-data payloads and snapshots.';

COMMIT;
