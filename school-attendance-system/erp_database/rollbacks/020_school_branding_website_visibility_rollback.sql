-- ============================================================================
-- ERP Proposed Rollback 020: School Branding Website Visibility Toggle
-- Status: PROPOSAL ONLY — NOT APPLIED OR PROMOTED TO erp_database/rollbacks/
-- Guard Policy:
--   - Refuses rollback unconditionally if any school has configured show_website = FALSE.
--   - No destructive force override is permitted.
--   - Preserves school_registry.website, chk_sr_website, historical
--     receipts.branding_snapshot, and fee_invoices.branding_snapshot intact.
-- ============================================================================

BEGIN;

DO $$
DECLARE
    v_disabled_count BIGINT := 0;
    v_col_exists     BOOLEAN := FALSE;
BEGIN
    SELECT EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name = 'school_branding_settings'
          AND column_name = 'show_website'
    )
    INTO v_col_exists;

    IF NOT v_col_exists THEN
        RAISE NOTICE 'ROLLBACK_020_NOOP: school_branding_settings.show_website does not exist.';
        RETURN;
    END IF;

    SELECT COUNT(*)
    INTO v_disabled_count
    FROM school_branding_settings
    WHERE show_website IS FALSE;

    IF v_disabled_count > 0 THEN
        RAISE EXCEPTION
            'MIGRATION_020_ROLLBACK_REFUSED: % school(s) have show_website = FALSE configured in school_branding_settings. Guarded rollback refuses to drop explicit visibility preferences (no force override permitted).',
            v_disabled_count;
    END IF;
END
$$;

ALTER TABLE school_branding_settings
    DROP COLUMN IF EXISTS show_website;

COMMIT;
