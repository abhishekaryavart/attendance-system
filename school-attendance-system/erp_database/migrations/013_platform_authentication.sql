-- ============================================================================
-- ERP Database Migration 013: Platform Super Admins, Token Versioning & Revocation
-- Target Database: erp_db (Configured via ERP_DATABASE_URL)
-- Depends on: 001_core.sql
--
-- Additive changes:
--   1. Dedicated platform_super_admins table (school_id-free, case-normalized username).
--   2. Monotonic token_version & password_changed_at columns on erp_users.
--   3. Lightweight erp_revoked_tokens table storing jti + expiration + reason (never raw JWTs).
--   4. Database trigger preventing token_version rollback/decrement.
-- ============================================================================

-- ============================================================================
-- 1. Monotonic token_version Guard Function
-- ============================================================================

CREATE OR REPLACE FUNCTION erp_enforce_monotonic_token_version()
RETURNS TRIGGER AS $$
BEGIN
    IF NEW.token_version < OLD.token_version THEN
        RAISE EXCEPTION
            'token_version cannot be decremented (attempted % -> %)',
            OLD.token_version, NEW.token_version;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION erp_enforce_monotonic_token_version() IS
    'Prevents token_version from ever decreasing on erp_users or platform_super_admins.';

-- ============================================================================
-- 2. platform_super_admins (Independent Platform Administrators — No school_id)
-- ============================================================================

CREATE TABLE IF NOT EXISTS platform_super_admins (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    username            VARCHAR(40)  NOT NULL,
    display_name        VARCHAR(100) NOT NULL,
    email               VARCHAR(255),
    password_hash       VARCHAR(255) NOT NULL,          -- PBKDF2-HMAC-SHA256 (600000 iterations)
    role                VARCHAR(30)  NOT NULL DEFAULT 'SUPER_ADMIN'
                            CHECK (role IN ('SUPER_ADMIN')),
    status              VARCHAR(20)  NOT NULL DEFAULT 'active'
                            CHECK (status IN ('active', 'inactive', 'suspended')),
    token_version       BIGINT       NOT NULL DEFAULT 1
                            CHECK (token_version >= 1),
    last_login_at       TIMESTAMPTZ,
    password_changed_at TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by          UUID,
    created_at          TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at          TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_platform_super_admins_username UNIQUE (username),
    CONSTRAINT chk_platform_super_admins_username_norm
        CHECK (username = LOWER(BTRIM(username)) AND LENGTH(username) >= 3),
    CONSTRAINT chk_platform_super_admins_display_name
        CHECK (LENGTH(BTRIM(display_name)) > 0)
);

COMMENT ON TABLE platform_super_admins IS
    'Independent platform Super Admin accounts with zero school_id association.';

CREATE UNIQUE INDEX IF NOT EXISTS uq_platform_super_admins_email_lower
    ON platform_super_admins (LOWER(email))
    WHERE email IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_platform_super_admins_status
    ON platform_super_admins (status);

DROP TRIGGER IF EXISTS trg_platform_super_admins_updated_at ON platform_super_admins;
CREATE TRIGGER trg_platform_super_admins_updated_at
    BEFORE UPDATE ON platform_super_admins
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

DROP TRIGGER IF EXISTS trg_platform_super_admins_monotonic_tv ON platform_super_admins;
CREATE TRIGGER trg_platform_super_admins_monotonic_tv
    BEFORE UPDATE OF token_version ON platform_super_admins
    FOR EACH ROW EXECUTE FUNCTION erp_enforce_monotonic_token_version();

-- ============================================================================
-- 3. ERP Users Token Versioning (Preserves Existing erp_users Rows)
-- ============================================================================

ALTER TABLE erp_users
    ADD COLUMN IF NOT EXISTS token_version BIGINT NOT NULL DEFAULT 1;

ALTER TABLE erp_users
    ADD COLUMN IF NOT EXISTS password_changed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP;

ALTER TABLE erp_users
    DROP CONSTRAINT IF EXISTS chk_erp_users_token_version;

ALTER TABLE erp_users
    ADD CONSTRAINT chk_erp_users_token_version
    CHECK (token_version >= 1);

DROP TRIGGER IF EXISTS trg_erp_users_monotonic_tv ON erp_users;
CREATE TRIGGER trg_erp_users_monotonic_tv
    BEFORE UPDATE OF token_version ON erp_users
    FOR EACH ROW EXECUTE FUNCTION erp_enforce_monotonic_token_version();

-- ============================================================================
-- 4. erp_revoked_tokens (Lightweight Individual JWT jti Revocation Registry)
-- ============================================================================

CREATE TABLE IF NOT EXISTS erp_revoked_tokens (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    jti                 VARCHAR(64)  NOT NULL,
    subject_id          UUID         NOT NULL,
    identity_type       VARCHAR(30)  NOT NULL
                            CHECK (identity_type IN ('PLATFORM_SUPER_ADMIN', 'ERP_CASHIER', 'LEGACY_STAFF')),
    expires_at          TIMESTAMPTZ  NOT NULL,
    revoked_at          TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    revoked_by          UUID,
    reason              VARCHAR(64)  NOT NULL DEFAULT 'LOGOUT',
    CONSTRAINT uq_erp_revoked_tokens_jti UNIQUE (jti)
);

COMMENT ON TABLE erp_revoked_tokens IS
    'Bounded registry of revoked ERP JWT jti identifiers until token expiration + clock tolerance.';

CREATE INDEX IF NOT EXISTS idx_erp_revoked_tokens_expires_at
    ON erp_revoked_tokens (expires_at);

CREATE INDEX IF NOT EXISTS idx_erp_revoked_tokens_subject
    ON erp_revoked_tokens (subject_id, revoked_at DESC);

