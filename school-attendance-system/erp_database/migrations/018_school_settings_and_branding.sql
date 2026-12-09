-- ============================================================================
-- ERP Database Migration 018: School Settings, Centralized Branding, Ownership
-- Tracking, File Dimension Metadata & Historical Invoice Branding Snapshots
-- Target Database: erp_db (Configured via ERP_DATABASE_URL)
-- Depends on: 001_core.sql, 003_files.sql, 006_billing.sql,
--             016_comprehensive_student_profile.sql,
--             017_billing_and_fee_extensions.sql
--
-- Additive & backward-compatible (Migrations 001-017 remain untouched):
--   1. Extends school_registry with UDISE+ (11-digit string preserving leading
--      zeros), registration/affiliation metadata, structured address lines,
--      and allowlisted erp_overridden_fields JSONB ownership tracking.
--   2. Enforces immutable school_code via trigger unless explicitly authorized
--      for read-only legacy sync identity reconciliation.
--   3. Extends files CHECK category allowlist with PRINCIPAL_SIGNATURE,
--      AUTHORIZED_SIGNATURE, and SCHOOL_STAMP plus optional image_width/height.
--   4. Creates normalized 1:1 school_branding_settings referencing files(school_id, id)
--      without binary image storage, validating owner & asset categories.
--   5. Adds immutable-once-issued fee_invoices.branding_snapshot JSONB.
-- ============================================================================

-- ============================================================================
-- 1. Extend school_registry (Extended School Profile, Address & Field Ownership)
-- ============================================================================

ALTER TABLE school_registry
    ADD COLUMN IF NOT EXISTS udise_code             VARCHAR(11),
    ADD COLUMN IF NOT EXISTS registration_no        VARCHAR(80),
    ADD COLUMN IF NOT EXISTS affiliation_board      VARCHAR(100),
    ADD COLUMN IF NOT EXISTS affiliation_no         VARCHAR(80),
    ADD COLUMN IF NOT EXISTS establishment_year     SMALLINT,
    ADD COLUMN IF NOT EXISTS tagline                VARCHAR(200),
    ADD COLUMN IF NOT EXISTS principal_name         VARCHAR(120),
    ADD COLUMN IF NOT EXISTS alternate_phone        VARCHAR(20),
    ADD COLUMN IF NOT EXISTS website                VARCHAR(255),
    ADD COLUMN IF NOT EXISTS address_line1          VARCHAR(200),
    ADD COLUMN IF NOT EXISTS address_line2          VARCHAR(200),
    ADD COLUMN IF NOT EXISTS village_locality       VARCHAR(120),
    ADD COLUMN IF NOT EXISTS district               VARCHAR(100),
    ADD COLUMN IF NOT EXISTS pincode                VARCHAR(20),
    ADD COLUMN IF NOT EXISTS country                VARCHAR(80),
    ADD COLUMN IF NOT EXISTS erp_overridden_fields  JSONB NOT NULL DEFAULT '[]'::jsonb;

ALTER TABLE school_registry
    DROP CONSTRAINT IF EXISTS chk_sr_udise_code,
    DROP CONSTRAINT IF EXISTS chk_sr_est_year,
    DROP CONSTRAINT IF EXISTS chk_sr_website,
    DROP CONSTRAINT IF EXISTS chk_sr_overridden_is_array;

ALTER TABLE school_registry
    ADD CONSTRAINT chk_sr_udise_code
        CHECK (udise_code IS NULL OR udise_code ~ '^[0-9]{11}$'),
    ADD CONSTRAINT chk_sr_est_year
        CHECK (establishment_year IS NULL OR establishment_year BETWEEN 1800 AND 2100),
    ADD CONSTRAINT chk_sr_website
        CHECK (website IS NULL OR website ~* '^https?://[^\s/$.?#].[^\s]*$'),
    ADD CONSTRAINT chk_sr_overridden_is_array
        CHECK (jsonb_typeof(erp_overridden_fields) = 'array');

COMMENT ON COLUMN school_registry.udise_code IS
    'Optional statutory 11-digit UDISE+ school code stored strictly as string preserving leading zeros.';
COMMENT ON COLUMN school_registry.erp_overridden_fields IS
    'Allowlisted JSONB array of overlapping legacy fields customized by ERP School Admin so legacy sync will not overwrite them.';

CREATE OR REPLACE FUNCTION erp_validate_school_registry_018()
RETURNS TRIGGER AS $$
DECLARE
    v_bad_key TEXT;
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.school_code IS DISTINCT FROM OLD.school_code THEN
        IF COALESCE(current_setting('erp.allow_legacy_school_code_sync', TRUE), '') <> 'YES' THEN
            RAISE EXCEPTION 'IMMUTABLE_SCHOOL_CODE: Permanent school_code cannot be modified.';
        END IF;
    END IF;

    IF NEW.erp_overridden_fields IS NOT NULL AND jsonb_array_length(NEW.erp_overridden_fields) > 0 THEN
        SELECT elem INTO v_bad_key
        FROM jsonb_array_elements_text(NEW.erp_overridden_fields) AS elem
        WHERE elem NOT IN ('school_name', 'official_email', 'official_phone', 'city', 'state')
        LIMIT 1;
        IF FOUND THEN
            RAISE EXCEPTION 'INVALID_ERP_OVERRIDDEN_FIELD: Field % is not an allowlisted legacy-synchronized column.', v_bad_key;
        END IF;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_validate_school_registry_018 ON school_registry;
CREATE TRIGGER trg_validate_school_registry_018
    BEFORE INSERT OR UPDATE ON school_registry
    FOR EACH ROW EXECUTE FUNCTION erp_validate_school_registry_018();

-- ============================================================================
-- 2. Extend files Categories & Image Dimension Metadata
-- ============================================================================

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
        'LOGO', 'PRINCIPAL_SIGNATURE', 'AUTHORIZED_SIGNATURE', 'SCHOOL_STAMP',
        'OTHER'
    ));

ALTER TABLE files
    ADD COLUMN IF NOT EXISTS image_width  INTEGER CHECK (image_width IS NULL OR image_width > 0),
    ADD COLUMN IF NOT EXISTS image_height INTEGER CHECK (image_height IS NULL OR image_height > 0);

-- ============================================================================
-- 3. Centralized School Report & Document Branding Configuration
-- ============================================================================

CREATE TABLE IF NOT EXISTS school_branding_settings (
    school_id                         UUID         PRIMARY KEY REFERENCES school_registry(id) ON DELETE RESTRICT,
    logo_file_id                      UUID,
    principal_signature_file_id       UUID,
    authorized_signature_file_id      UUID,
    stamp_file_id                     UUID,
    show_logo                         BOOLEAN      NOT NULL DEFAULT TRUE,
    show_udise_code                   BOOLEAN      NOT NULL DEFAULT TRUE,
    show_affiliation_details          BOOLEAN      NOT NULL DEFAULT TRUE,
    show_contact_info                 BOOLEAN      NOT NULL DEFAULT TRUE,
    show_principal_signature          BOOLEAN      NOT NULL DEFAULT FALSE,
    show_authorized_signature         BOOLEAN      NOT NULL DEFAULT FALSE,
    show_school_stamp                 BOOLEAN      NOT NULL DEFAULT FALSE,
    report_header_text                VARCHAR(300),
    report_footer_text                VARCHAR(300),
    receipt_declaration               TEXT,
    authorized_signatory_designation  VARCHAR(120),
    default_paper_size                VARCHAR(10)  NOT NULL DEFAULT 'A4'
                                          CHECK (default_paper_size IN ('A4', 'A5')),
    default_orientation               VARCHAR(15)  NOT NULL DEFAULT 'PORTRAIT'
                                          CHECK (default_orientation IN ('PORTRAIT', 'LANDSCAPE')),
    branding_version                  INTEGER      NOT NULL DEFAULT 1 CHECK (branding_version >= 1),
    updated_by                        UUID,
    created_at                        TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at                        TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_sbs_school_id UNIQUE (school_id),
    CONSTRAINT fk_sbs_logo_file
        FOREIGN KEY (school_id, logo_file_id) REFERENCES files(school_id, id) ON DELETE SET NULL,
    CONSTRAINT fk_sbs_principal_sig_file
        FOREIGN KEY (school_id, principal_signature_file_id) REFERENCES files(school_id, id) ON DELETE SET NULL,
    CONSTRAINT fk_sbs_auth_sig_file
        FOREIGN KEY (school_id, authorized_signature_file_id) REFERENCES files(school_id, id) ON DELETE SET NULL,
    CONSTRAINT fk_sbs_stamp_file
        FOREIGN KEY (school_id, stamp_file_id) REFERENCES files(school_id, id) ON DELETE SET NULL
);

COMMENT ON TABLE school_branding_settings IS
    'Centralized school branding asset pointers (files FKs only, zero DB blobs) and report layout configuration.';

DROP TRIGGER IF EXISTS trg_school_branding_settings_updated_at ON school_branding_settings;
CREATE TRIGGER trg_school_branding_settings_updated_at
    BEFORE UPDATE ON school_branding_settings
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

CREATE OR REPLACE FUNCTION erp_validate_school_branding_files()
RETURNS TRIGGER AS $$
DECLARE
    v_file RECORD;
BEGIN
    IF NEW.logo_file_id IS NOT NULL THEN
        SELECT owner_entity_type, owner_entity_id, category, is_deleted
        INTO v_file
        FROM files
        WHERE school_id = NEW.school_id AND id = NEW.logo_file_id;
        IF NOT FOUND OR v_file.is_deleted OR v_file.owner_entity_type <> 'SCHOOL'
           OR v_file.owner_entity_id <> NEW.school_id OR v_file.category <> 'LOGO' THEN
            RAISE EXCEPTION 'INVALID_BRANDING_ASSET: logo_file_id must reference an active SCHOOL LOGO file.';
        END IF;
    END IF;

    IF NEW.principal_signature_file_id IS NOT NULL THEN
        SELECT owner_entity_type, owner_entity_id, category, is_deleted
        INTO v_file
        FROM files
        WHERE school_id = NEW.school_id AND id = NEW.principal_signature_file_id;
        IF NOT FOUND OR v_file.is_deleted OR v_file.owner_entity_type <> 'SCHOOL'
           OR v_file.owner_entity_id <> NEW.school_id OR v_file.category <> 'PRINCIPAL_SIGNATURE' THEN
            RAISE EXCEPTION 'INVALID_BRANDING_ASSET: principal_signature_file_id must reference an active PRINCIPAL_SIGNATURE file.';
        END IF;
    END IF;

    IF NEW.authorized_signature_file_id IS NOT NULL THEN
        SELECT owner_entity_type, owner_entity_id, category, is_deleted
        INTO v_file
        FROM files
        WHERE school_id = NEW.school_id AND id = NEW.authorized_signature_file_id;
        IF NOT FOUND OR v_file.is_deleted OR v_file.owner_entity_type <> 'SCHOOL'
           OR v_file.owner_entity_id <> NEW.school_id OR v_file.category <> 'AUTHORIZED_SIGNATURE' THEN
            RAISE EXCEPTION 'INVALID_BRANDING_ASSET: authorized_signature_file_id must reference an active AUTHORIZED_SIGNATURE file.';
        END IF;
    END IF;

    IF NEW.stamp_file_id IS NOT NULL THEN
        SELECT owner_entity_type, owner_entity_id, category, is_deleted
        INTO v_file
        FROM files
        WHERE school_id = NEW.school_id AND id = NEW.stamp_file_id;
        IF NOT FOUND OR v_file.is_deleted OR v_file.owner_entity_type <> 'SCHOOL'
           OR v_file.owner_entity_id <> NEW.school_id OR v_file.category <> 'SCHOOL_STAMP' THEN
            RAISE EXCEPTION 'INVALID_BRANDING_ASSET: stamp_file_id must reference an active SCHOOL_STAMP file.';
        END IF;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_validate_school_branding_files ON school_branding_settings;
CREATE TRIGGER trg_validate_school_branding_files
    BEFORE INSERT OR UPDATE ON school_branding_settings
    FOR EACH ROW EXECUTE FUNCTION erp_validate_school_branding_files();

-- ============================================================================
-- 4. Historical Invoice School Branding Snapshot (fee_invoices)
-- ============================================================================

ALTER TABLE fee_invoices
    ADD COLUMN IF NOT EXISTS branding_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb;

CREATE OR REPLACE FUNCTION erp_protect_invoice_branding_snapshot()
RETURNS TRIGGER AS $$
BEGIN
    IF OLD.status <> 'DRAFT' AND OLD.branding_snapshot <> '{}'::jsonb
       AND NEW.branding_snapshot IS DISTINCT FROM OLD.branding_snapshot THEN
        RAISE EXCEPTION 'ISSUED_INVOICE_BRANDING_IMMUTABLE: Branding snapshot on issued invoice % cannot be mutated.', OLD.invoice_no;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_protect_invoice_branding_snapshot ON fee_invoices;
CREATE TRIGGER trg_protect_invoice_branding_snapshot
    BEFORE UPDATE ON fee_invoices
    FOR EACH ROW EXECUTE FUNCTION erp_protect_invoice_branding_snapshot();
