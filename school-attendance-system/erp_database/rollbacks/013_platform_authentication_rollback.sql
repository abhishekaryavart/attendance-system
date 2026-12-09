-- ============================================================================
-- Rollback for ERP Migration 013: Platform Super Admins, Token Versioning & Revocation
-- ============================================================================

DROP TABLE IF EXISTS erp_revoked_tokens;

DROP TRIGGER IF EXISTS trg_erp_users_monotonic_tv ON erp_users;
ALTER TABLE IF EXISTS erp_users
    DROP CONSTRAINT IF EXISTS chk_erp_users_token_version;
ALTER TABLE IF EXISTS erp_users
    DROP COLUMN IF EXISTS password_changed_at,
    DROP COLUMN IF EXISTS token_version;

DROP TRIGGER IF EXISTS trg_platform_super_admins_monotonic_tv ON platform_super_admins;
DROP TRIGGER IF EXISTS trg_platform_super_admins_updated_at ON platform_super_admins;
DROP INDEX IF EXISTS idx_platform_super_admins_status;
DROP INDEX IF EXISTS uq_platform_super_admins_email_lower;
DROP TABLE IF EXISTS platform_super_admins;

DROP FUNCTION IF EXISTS erp_enforce_monotonic_token_version() CASCADE;

