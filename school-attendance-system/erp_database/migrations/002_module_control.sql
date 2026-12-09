-- ============================================================================
-- ERP Database Migration 002: Module Control, Feature Flags & Subscriptions
-- Target Database: erp_db (Configured via ERP_DATABASE_URL)
-- Phase: Phase A (Control)
-- Depends on: 001_core.sql (school_registry, erp_set_updated_at)
-- ============================================================================

-- ============================================================================
-- 1. modules (Platform-wide catalog of ERP modules)
-- ============================================================================

CREATE TABLE IF NOT EXISTS modules (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    module_key          VARCHAR(40)  NOT NULL UNIQUE,   -- e.g. SCHOOL, STAFF, STUDENTS, BILLING
    name                VARCHAR(100) NOT NULL,
    description         TEXT,
    is_core             BOOLEAN      NOT NULL DEFAULT FALSE,
    default_enabled     BOOLEAN      NOT NULL DEFAULT FALSE,
    sort_order          INTEGER      NOT NULL DEFAULT 100,
    is_active           BOOLEAN      NOT NULL DEFAULT TRUE,
    created_at          TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at          TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP
);

COMMENT ON TABLE modules IS
    'Global catalog of ERP modules (SCHOOL, STAFF, ADMISSION, STUDENTS, QR_ATTENDANCE, FACE_ATTENDANCE, STUDENT_ATTENDANCE, BILLING, PAYMENTS, EXAMS, ADMIT_CARDS, TRANSPORT, REPORTS, COMMUNICATION, FILES).';

CREATE INDEX IF NOT EXISTS idx_modules_active_order
    ON modules (is_active, sort_order);

DROP TRIGGER IF EXISTS trg_modules_updated_at ON modules;
CREATE TRIGGER trg_modules_updated_at
    BEFORE UPDATE ON modules
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 2. features (Platform-wide catalog of controllable feature keys)
-- ============================================================================

CREATE TABLE IF NOT EXISTS features (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    module_id           UUID         REFERENCES modules(id) ON DELETE RESTRICT,
    feature_key         VARCHAR(60)  NOT NULL UNIQUE,   -- e.g. WHATSAPP, EMAIL, SMS, PDF_INVOICE
    name                VARCHAR(100) NOT NULL,
    description         TEXT,
    default_enabled     BOOLEAN      NOT NULL DEFAULT FALSE,
    is_active           BOOLEAN      NOT NULL DEFAULT TRUE,
    created_at          TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at          TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP
);

COMMENT ON TABLE features IS
    'Global catalog of controllable ERP feature keys (WHATSAPP, EMAIL, SMS, AUTO_NOTIFY, MANUAL_SEND, PDF_INVOICE, PDF_RECEIPT).';

CREATE INDEX IF NOT EXISTS idx_features_module_id
    ON features (module_id);

DROP TRIGGER IF EXISTS trg_features_updated_at ON features;
CREATE TRIGGER trg_features_updated_at
    BEFORE UPDATE ON features
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 3. school_modules (Per-school module activation state)
-- ============================================================================

CREATE TABLE IF NOT EXISTS school_modules (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id           UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    module_id           UUID         NOT NULL REFERENCES modules(id) ON DELETE RESTRICT,
    is_enabled          BOOLEAN      NOT NULL DEFAULT FALSE,
    enabled_at          TIMESTAMPTZ,
    disabled_at         TIMESTAMPTZ,
    updated_by          UUID,                           -- SUPER_ADMIN / actor UUID
    created_at          TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at          TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_school_modules_school_module UNIQUE (school_id, module_id)
);

COMMENT ON TABLE school_modules IS
    'Controls which ERP modules are enabled for each school.';

CREATE INDEX IF NOT EXISTS idx_school_modules_school_enabled
    ON school_modules (school_id, is_enabled);
CREATE INDEX IF NOT EXISTS idx_school_modules_module_id
    ON school_modules (module_id);

DROP TRIGGER IF EXISTS trg_school_modules_updated_at ON school_modules;
CREATE TRIGGER trg_school_modules_updated_at
    BEFORE UPDATE ON school_modules
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 4. school_features (Per-school granular feature flags & JSON settings)
-- ============================================================================

CREATE TABLE IF NOT EXISTS school_features (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id           UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    module_id           UUID         REFERENCES modules(id) ON DELETE RESTRICT,
    feature_id          UUID         REFERENCES features(id) ON DELETE RESTRICT,
    feature_key         VARCHAR(60)  NOT NULL,
    is_enabled          BOOLEAN      NOT NULL DEFAULT FALSE,
    config              JSONB        NOT NULL DEFAULT '{}'::jsonb,
    updated_by          UUID,
    created_at          TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at          TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_school_features_school_key UNIQUE (school_id, feature_key)
);

COMMENT ON TABLE school_features IS
    'Per-school feature toggles and module-level configuration overrides.';

CREATE INDEX IF NOT EXISTS idx_school_features_school_id
    ON school_features (school_id);
CREATE INDEX IF NOT EXISTS idx_school_features_module_id
    ON school_features (module_id);
CREATE INDEX IF NOT EXISTS idx_school_features_feature_id
    ON school_features (feature_id);

DROP TRIGGER IF EXISTS trg_school_features_updated_at ON school_features;
CREATE TRIGGER trg_school_features_updated_at
    BEFORE UPDATE ON school_features
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 5. school_subscriptions (Per-school SaaS plan, lifecycle & grace policy)
-- ============================================================================

CREATE TABLE IF NOT EXISTS school_subscriptions (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id           UUID           NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    plan_code           VARCHAR(40)    NOT NULL,        -- e.g. PLAN-STARTER, PLAN-ERP-PRO
    plan_name           VARCHAR(100)   NOT NULL,
    status              VARCHAR(20)    NOT NULL DEFAULT 'TRIAL'
                            CHECK (status IN ('TRIAL', 'ACTIVE', 'GRACE', 'SUSPENDED', 'EXPIRED', 'CANCELLED')),
    billing_cycle       VARCHAR(20)    NOT NULL DEFAULT 'YEARLY'
                            CHECK (billing_cycle IN ('MONTHLY', 'QUARTERLY', 'YEARLY', 'CUSTOM')),
    amount              NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (amount >= 0),
    currency            VARCHAR(10)    NOT NULL DEFAULT 'INR',
    starts_at           TIMESTAMPTZ    NOT NULL,
    ends_at             TIMESTAMPTZ    NOT NULL,
    grace_days          INTEGER        NOT NULL DEFAULT 7 CHECK (grace_days >= 0),
    grace_ends_at       TIMESTAMPTZ,
    grace_policy        VARCHAR(30)    NOT NULL DEFAULT 'READ_ONLY'
                            CHECK (grace_policy IN ('FULL_ACCESS', 'READ_ONLY', 'BLOCK_BILLING', 'LOCKED')),
    auto_renew          BOOLEAN        NOT NULL DEFAULT FALSE,
    notes               TEXT,
    created_by          UUID,
    created_at          TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at          TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_sub_dates CHECK (ends_at >= starts_at),
    CONSTRAINT chk_sub_grace_dates CHECK (grace_ends_at IS NULL OR grace_ends_at >= ends_at)
);

COMMENT ON TABLE school_subscriptions IS
    'Tracks each school ERP subscription window, billing amount (NUMERIC(12,2)), and grace period enforcement policy.';
COMMENT ON COLUMN school_subscriptions.grace_policy IS
    'Behavior during GRACE status: FULL_ACCESS, READ_ONLY (view/export only), BLOCK_BILLING, or LOCKED.';

CREATE INDEX IF NOT EXISTS idx_school_subscriptions_school_status
    ON school_subscriptions (school_id, status);
CREATE INDEX IF NOT EXISTS idx_school_subscriptions_ends_at
    ON school_subscriptions (ends_at);

-- Prevent more than one live (TRIAL/ACTIVE/GRACE) subscription per school at a time
CREATE UNIQUE INDEX IF NOT EXISTS uq_school_active_subscription
    ON school_subscriptions (school_id)
    WHERE status IN ('TRIAL', 'ACTIVE', 'GRACE');

DROP TRIGGER IF EXISTS trg_school_subscriptions_updated_at ON school_subscriptions;
CREATE TRIGGER trg_school_subscriptions_updated_at
    BEFORE UPDATE ON school_subscriptions
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();
