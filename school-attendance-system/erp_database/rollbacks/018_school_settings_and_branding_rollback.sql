-- ============================================================================
-- ERP Database Rollback 018: School Settings, Branding & Photo Metadata
-- Refuses destructive rollback when 018 branding settings, extended profile
-- fields, signature/stamp files, image dimensions, or invoice branding snapshots
-- exist unless SET LOCAL erp.allow_destructive_018_rollback = 'YES' is set.
-- ============================================================================

DO $$
DECLARE
    v_allow TEXT;
    v_cnt   BIGINT := 0;
    v_tmp   BIGINT := 0;
BEGIN
    v_allow := current_setting('erp.allow_destructive_018_rollback', TRUE);

    IF to_regclass('public.school_branding_settings') IS NOT NULL THEN
        SELECT COUNT(*) INTO v_tmp FROM school_branding_settings;
        v_cnt := v_cnt + v_tmp;
    END IF;

    SELECT COUNT(*) INTO v_tmp FROM school_registry
    WHERE udise_code IS NOT NULL
       OR registration_no IS NOT NULL
       OR affiliation_board IS NOT NULL
       OR affiliation_no IS NOT NULL
       OR tagline IS NOT NULL
       OR principal_name IS NOT NULL
       OR address_line1 IS NOT NULL
       OR jsonb_array_length(erp_overridden_fields) > 0;
    v_cnt := v_cnt + v_tmp;

    SELECT COUNT(*) INTO v_tmp FROM files
    WHERE category IN ('PRINCIPAL_SIGNATURE', 'AUTHORIZED_SIGNATURE', 'SCHOOL_STAMP')
       OR image_width IS NOT NULL
       OR image_height IS NOT NULL;
    v_cnt := v_cnt + v_tmp;

    SELECT COUNT(*) INTO v_tmp FROM fee_invoices
    WHERE branding_snapshot <> '{}'::jsonb;
    v_cnt := v_cnt + v_tmp;

    IF v_cnt > 0 AND COALESCE(v_allow, '') <> 'YES' THEN
        RAISE EXCEPTION
            'Rollback 018 blocked: % Step 8I school settings/branding record(s) exist. Set erp.allow_destructive_018_rollback = YES to override.',
            v_cnt;
    END IF;
END $$;

DROP TRIGGER IF EXISTS trg_protect_invoice_branding_snapshot ON fee_invoices;
DROP FUNCTION IF EXISTS erp_protect_invoice_branding_snapshot();
ALTER TABLE fee_invoices DROP COLUMN IF EXISTS branding_snapshot;

DROP TRIGGER IF EXISTS trg_validate_school_branding_files ON school_branding_settings;
DROP FUNCTION IF EXISTS erp_validate_school_branding_files();
DROP TRIGGER IF EXISTS trg_school_branding_settings_updated_at ON school_branding_settings;
DROP TABLE IF EXISTS school_branding_settings;

-- Remove rows using 018 categories only under explicit destructive override
DELETE FROM files
WHERE category IN ('PRINCIPAL_SIGNATURE', 'AUTHORIZED_SIGNATURE', 'SCHOOL_STAMP');

ALTER TABLE files
    DROP COLUMN IF EXISTS image_height,
    DROP COLUMN IF EXISTS image_width;

DO $$
DECLARE
    v_con_name TEXT;
BEGIN
    FOR v_con_name IN
        SELECT conname
        FROM pg_constraint
        WHERE conrelid = 'files'::regclass
          AND contype = 'c'
          AND (pg_get_constraintdef(oid) ILIKE '%category%'
               OR conname = 'chk_files_category')
    LOOP
        EXECUTE format('ALTER TABLE files DROP CONSTRAINT IF EXISTS %I;', v_con_name);
    END LOOP;
END $$;

ALTER TABLE files
    ADD CONSTRAINT chk_files_category
    CHECK (category IN (
        'PHOTO', 'DOCUMENT', 'ID_PROOF', 'BIRTH_CERT', 'TC',
        'PREVIOUS_MARKSHEET', 'ADDRESS_PROOF',
        'RECEIPT_PDF', 'INVOICE_PDF', 'ADMIT_CARD_PDF',
        'LOGO', 'OTHER'
    ));

DROP TRIGGER IF EXISTS trg_validate_school_registry_018 ON school_registry;
DROP FUNCTION IF EXISTS erp_validate_school_registry_018();

ALTER TABLE school_registry
    DROP CONSTRAINT IF EXISTS chk_sr_udise_code,
    DROP CONSTRAINT IF EXISTS chk_sr_est_year,
    DROP CONSTRAINT IF EXISTS chk_sr_website,
    DROP CONSTRAINT IF EXISTS chk_sr_overridden_is_array,
    DROP COLUMN IF EXISTS erp_overridden_fields,
    DROP COLUMN IF EXISTS country,
    DROP COLUMN IF EXISTS pincode,
    DROP COLUMN IF EXISTS district,
    DROP COLUMN IF EXISTS village_locality,
    DROP COLUMN IF EXISTS address_line2,
    DROP COLUMN IF EXISTS address_line1,
    DROP COLUMN IF EXISTS website,
    DROP COLUMN IF EXISTS alternate_phone,
    DROP COLUMN IF EXISTS principal_name,
    DROP COLUMN IF EXISTS tagline,
    DROP COLUMN IF EXISTS establishment_year,
    DROP COLUMN IF EXISTS affiliation_no,
    DROP COLUMN IF EXISTS affiliation_board,
    DROP COLUMN IF EXISTS registration_no,
    DROP COLUMN IF EXISTS udise_code;
