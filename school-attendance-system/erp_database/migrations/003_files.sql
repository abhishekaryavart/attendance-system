-- ============================================================================
-- ERP Database Migration 003: School-Scoped Files Metadata
-- Target Database: erp_db (Configured via ERP_DATABASE_URL)
-- Phase: Phase A (Files)
-- Depends on: 001_core.sql (school_registry, erp_set_updated_at)
-- ============================================================================

CREATE TABLE IF NOT EXISTS files (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id           UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    owner_entity_type   VARCHAR(40)  NOT NULL
                            CHECK (owner_entity_type IN (
                                'SCHOOL', 'STAFF', 'ERP_USER', 'STUDENT',
                                'ADMISSION', 'ADMIT_CARD', 'INVOICE', 'PAYMENT',
                                'RECEIPT', 'EXAM', 'VEHICLE', 'OTHER'
                            )),
    owner_entity_id     UUID         NOT NULL,
    owner_entity_code   VARCHAR(40),                    -- Optional ERP ID (e.g. DSVV-1009-S-0001)
    category            VARCHAR(40)  NOT NULL DEFAULT 'DOCUMENT'
                            CHECK (category IN (
                                'PHOTO', 'DOCUMENT', 'ID_PROOF', 'BIRTH_CERT',
                                'TC', 'RECEIPT_PDF', 'INVOICE_PDF', 'ADMIT_CARD_PDF',
                                'LOGO', 'OTHER'
                            )),
    original_filename   VARCHAR(255) NOT NULL,
    storage_provider    VARCHAR(30)  NOT NULL DEFAULT 'LOCAL'
                            CHECK (storage_provider IN ('LOCAL', 'S3', 'MINIO', 'SUPABASE')),
    storage_key         VARCHAR(500) NOT NULL UNIQUE,   -- e.g. <school_id>/<entity_type>/<uuid>_<ext>
    mime_type           VARCHAR(120) NOT NULL,
    file_size_bytes     BIGINT       NOT NULL CHECK (file_size_bytes > 0),
    checksum_sha256     VARCHAR(64),
    visibility          VARCHAR(20)  NOT NULL DEFAULT 'PRIVATE'
                            CHECK (visibility IN ('PRIVATE', 'SCHOOL', 'PUBLIC')),
    uploaded_by         UUID         NOT NULL,
    uploaded_by_role    VARCHAR(30),
    is_deleted          BOOLEAN      NOT NULL DEFAULT FALSE,
    deleted_at          TIMESTAMPTZ,
    deleted_by          UUID,
    created_at          TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at          TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_files_soft_delete CHECK (
        (is_deleted = FALSE AND deleted_at IS NULL)
        OR (is_deleted = TRUE AND deleted_at IS NOT NULL)
    )
);

COMMENT ON TABLE files IS
    'Centralized school-scoped metadata registry for uploaded documents, student photos, and generated PDFs.';
COMMENT ON COLUMN files.storage_key IS
    'Server-controlled object/path key prefixed by school_id for tenant isolation.';

CREATE INDEX IF NOT EXISTS idx_files_school_owner_active
    ON files (school_id, owner_entity_type, owner_entity_id)
    WHERE is_deleted = FALSE;
CREATE INDEX IF NOT EXISTS idx_files_school_category
    ON files (school_id, category)
    WHERE is_deleted = FALSE;
CREATE INDEX IF NOT EXISTS idx_files_school_uploaded_by
    ON files (school_id, uploaded_by);
CREATE INDEX IF NOT EXISTS idx_files_school_created_at
    ON files (school_id, created_at DESC);

DROP TRIGGER IF EXISTS trg_files_updated_at ON files;
CREATE TRIGGER trg_files_updated_at
    BEFORE UPDATE ON files
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();
