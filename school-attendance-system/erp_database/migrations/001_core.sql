-- ============================================================================
-- ERP Database Migration 001: Core Registry, ERP Users, ID Counters & Audit
-- Target Database: erp_db (Configured via ERP_DATABASE_URL — Separate from attendance_db)
-- Phase: Phase A (Core)
-- Note: Legacy attendance_db tables are NEVER modified; school_registry and
--       staff_registry are populated via read-only SELECT from LEGACY_DB_READONLY_URL.
-- ============================================================================

CREATE EXTENSION IF NOT EXISTS "pgcrypto";

-- ============================================================================
-- 1. Shared Trigger Helper
-- ============================================================================

CREATE OR REPLACE FUNCTION erp_set_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = CURRENT_TIMESTAMP;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION erp_set_updated_at() IS
    'Automatically sets updated_at = CURRENT_TIMESTAMP before UPDATE on ERP tables.';

-- ============================================================================
-- 2. school_registry (Read-only mirror of attendance_db.public.schools)
-- ============================================================================

CREATE TABLE IF NOT EXISTS school_registry (
    id                  UUID PRIMARY KEY,  -- Mirrored 1:1 from attendance_db.schools.id
    school_code         VARCHAR(40)  NOT NULL UNIQUE,
    school_name         VARCHAR(200) NOT NULL,
    status              VARCHAR(20)  NOT NULL DEFAULT 'INACTIVE'
                            CHECK (status IN ('ACTIVE', 'INACTIVE', 'DEACTIVATED', 'REJECTED')),
    approval_status     VARCHAR(20)  NOT NULL DEFAULT 'PENDING'
                            CHECK (approval_status IN ('PENDING', 'APPROVED', 'REJECTED')),
    official_email      VARCHAR(255),
    official_phone      VARCHAR(20),
    city                VARCHAR(100),
    state               VARCHAR(100),
    is_test             BOOLEAN      NOT NULL DEFAULT FALSE,
    legacy_updated_at   TIMESTAMPTZ,
    synced_at           TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_at          TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at          TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP
);

COMMENT ON TABLE school_registry IS
    'Tenant root table in erp_db mirrored via read-only SELECT from attendance_db.schools. Preserves 1:1 UUIDs.';
COMMENT ON COLUMN school_registry.is_test IS
    'TRUE for legacy test/seed schools (e.g. SCHA, SCHB, ES*-1002..1008) synced for safe testing/isolation.';

CREATE INDEX IF NOT EXISTS idx_school_registry_status
    ON school_registry (status);
CREATE INDEX IF NOT EXISTS idx_school_registry_is_test
    ON school_registry (is_test);

DROP TRIGGER IF EXISTS trg_school_registry_updated_at ON school_registry;
CREATE TRIGGER trg_school_registry_updated_at
    BEFORE UPDATE ON school_registry
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 3. staff_registry (Read-only mirror of attendance_db.teachers & admin_users)
-- ============================================================================

CREATE TABLE IF NOT EXISTS staff_registry (
    id                  UUID PRIMARY KEY,  -- Mirrored 1:1 from attendance_db.teachers.id or admin_users.id
    school_id           UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    staff_code          VARCHAR(40)  NOT NULL,
    source_table        VARCHAR(20)  NOT NULL CHECK (source_table IN ('teachers', 'admin_users')),
    full_name           VARCHAR(100) NOT NULL,
    role                VARCHAR(30)  NOT NULL
                            CHECK (role IN ('TEACHER', 'QR_STAFF', 'TEACHER_ADMIN', 'QR_OPERATOR')),
    department          VARCHAR(100),
    designation         VARCHAR(100),
    status              VARCHAR(20)  NOT NULL DEFAULT 'active'
                            CHECK (status IN ('active', 'inactive', 'on_leave', 'archived', 'suspended')),
    is_test             BOOLEAN      NOT NULL DEFAULT FALSE,
    legacy_updated_at   TIMESTAMPTZ,
    synced_at           TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_at          TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at          TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_staff_registry_school_code UNIQUE (school_id, staff_code)
);

COMMENT ON TABLE staff_registry IS
    'School-scoped mirror of teachers and school admins from attendance_db for ERP FKs and JWT validation.';
COMMENT ON COLUMN staff_registry.staff_code IS
    'Mirrored teacher_code (e.g. DSVV-1009-1001) or admin_users.username (e.g. DSVV-1009).';

CREATE INDEX IF NOT EXISTS idx_staff_registry_school_id
    ON staff_registry (school_id);
CREATE INDEX IF NOT EXISTS idx_staff_registry_school_role_status
    ON staff_registry (school_id, role, status);
CREATE INDEX IF NOT EXISTS idx_staff_registry_is_test
    ON staff_registry (is_test);

DROP TRIGGER IF EXISTS trg_staff_registry_updated_at ON staff_registry;
CREATE TRIGGER trg_staff_registry_updated_at
    BEFORE UPDATE ON staff_registry
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 4. erp_users (ERP-only staff accounts such as CASHIER, ACCOUNTANT, etc.)
-- ============================================================================

CREATE TABLE IF NOT EXISTS erp_users (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id           UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    user_code           VARCHAR(40)  NOT NULL UNIQUE,   -- Generated via id_counters (CASHIER -> {SCHOOL_CODE}-C-001)
    username            VARCHAR(40)  NOT NULL UNIQUE,   -- Typically matches user_code
    full_name           VARCHAR(100) NOT NULL,
    mobile              VARCHAR(20)  NOT NULL,
    email               VARCHAR(255),
    password_hash       VARCHAR(255) NOT NULL,          -- PBKDF2-HMAC-SHA256 (600000 iterations)
    role                VARCHAR(30)  NOT NULL DEFAULT 'CASHIER'
                            CHECK (role IN ('CASHIER', 'ACCOUNTANT', 'TRANSPORT_MANAGER', 'LIBRARIAN')),
    status              VARCHAR(20)  NOT NULL DEFAULT 'active'
                            CHECK (status IN ('active', 'inactive', 'suspended')),
    last_login_at       TIMESTAMPTZ,
    created_by          UUID,                           -- Actor UUID from staff_registry / legacy super_admin
    created_at          TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at          TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_erp_users_school_user_code UNIQUE (school_id, user_code),
    CONSTRAINT uq_erp_users_school_mobile UNIQUE (school_id, mobile)
);

COMMENT ON TABLE erp_users IS
    'ERP-native authenticated staff accounts (e.g. CASHIER) stored exclusively in erp_db.';
COMMENT ON COLUMN erp_users.user_code IS
    'Generated via id_counters (CASHIER entity_type -> {SCHOOL_CODE}-C-001).';

CREATE INDEX IF NOT EXISTS idx_erp_users_school_id
    ON erp_users (school_id);
CREATE INDEX IF NOT EXISTS idx_erp_users_school_role_status
    ON erp_users (school_id, role, status);

DROP TRIGGER IF EXISTS trg_erp_users_updated_at ON erp_users;
CREATE TRIGGER trg_erp_users_updated_at
    BEFORE UPDATE ON erp_users
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 5. id_entity_types (Reference table for IDGenerator — replaces hardcoded CHECK)
-- ============================================================================

CREATE TABLE IF NOT EXISTS id_entity_types (
    entity_type         VARCHAR(40)  PRIMARY KEY,
    default_prefix_code VARCHAR(20)  NOT NULL,          -- e.g. S, C, INV, PAY, RCP, ADM
    default_pad_length  SMALLINT     NOT NULL CHECK (default_pad_length BETWEEN 1 AND 12),
    description         TEXT,
    is_active           BOOLEAN      NOT NULL DEFAULT TRUE,
    created_at          TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at          TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP
);

COMMENT ON TABLE id_entity_types IS
    'Extensible reference catalog for IDGenerator entity types, prefix codes, and zero-padding widths.';

DROP TRIGGER IF EXISTS trg_id_entity_types_updated_at ON id_entity_types;
CREATE TRIGGER trg_id_entity_types_updated_at
    BEFORE UPDATE ON id_entity_types
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 6. id_counters (Atomic per-school sequential ID generator state)
-- ============================================================================

CREATE TABLE IF NOT EXISTS id_counters (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id           UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    entity_type         VARCHAR(40)  NOT NULL REFERENCES id_entity_types(entity_type) ON DELETE RESTRICT,
    prefix              VARCHAR(40)  NOT NULL,          -- e.g. DSVV-1009-S-, DSVV-1009-C-, DSVV-1009-INV-
    pad_length          SMALLINT     NOT NULL CHECK (pad_length BETWEEN 1 AND 12),
    last_serial         BIGINT       NOT NULL DEFAULT 0 CHECK (last_serial >= 0),
    created_at          TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at          TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_id_counters_school_entity UNIQUE (school_id, entity_type)
);

COMMENT ON TABLE id_counters IS
    'Atomic monotonic per-school counters for ERP IDs. Sequential, no monthly reset, never reused.';
COMMENT ON COLUMN id_counters.entity_type IS
    'References id_entity_types(entity_type): STUDENT (-S-0001), CASHIER (-C-001), INVOICE (-INV-000001), PAYMENT (-PAY-000001), RECEIPT (-RCP-000001), ADMIT_CARD (-ADM-000001).';

CREATE INDEX IF NOT EXISTS idx_id_counters_school_id
    ON id_counters (school_id);

DROP TRIGGER IF EXISTS trg_id_counters_updated_at ON id_counters;
CREATE TRIGGER trg_id_counters_updated_at
    BEFORE UPDATE ON id_counters
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 7. erp_audit_logs (Immutable school-scoped ERP audit trail)
-- ============================================================================

CREATE TABLE IF NOT EXISTS erp_audit_logs (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id           UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    actor_user_id       UUID         NOT NULL,
    actor_user_code     VARCHAR(40),
    actor_role          VARCHAR(30)  NOT NULL,
    action              VARCHAR(100) NOT NULL,
    category            VARCHAR(50)  NOT NULL DEFAULT 'SYSTEM',
    result              VARCHAR(20)  NOT NULL DEFAULT 'SUCCESS'
                            CHECK (result IN ('SUCCESS', 'FAILURE', 'BLOCKED')),
    severity            VARCHAR(20)  NOT NULL DEFAULT 'INFO'
                            CHECK (severity IN ('INFO', 'WARNING', 'HIGH', 'CRITICAL')),
    entity_type         VARCHAR(40),
    entity_id           UUID,
    entity_code         VARCHAR(40),
    details             JSONB        NOT NULL DEFAULT '{}'::jsonb,
    ip_address          VARCHAR(45),
    request_id          VARCHAR(40),
    created_at          TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP
);

COMMENT ON TABLE erp_audit_logs IS
    'Immutable, school-scoped security and operational audit log for all school ERP actions.';

CREATE INDEX IF NOT EXISTS idx_erp_audit_logs_school_created
    ON erp_audit_logs (school_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_erp_audit_logs_actor
    ON erp_audit_logs (school_id, actor_user_id);
CREATE INDEX IF NOT EXISTS idx_erp_audit_logs_action
    ON erp_audit_logs (school_id, action);
CREATE INDEX IF NOT EXISTS idx_erp_audit_logs_entity
    ON erp_audit_logs (school_id, entity_type, entity_id);

-- ============================================================================
-- 8. platform_audit_logs (Global Super Admin actions without school_id)
-- ============================================================================

CREATE TABLE IF NOT EXISTS platform_audit_logs (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    actor_user_id       UUID         NOT NULL,
    actor_user_code     VARCHAR(40),
    actor_role          VARCHAR(30)  NOT NULL,
    action              VARCHAR(100) NOT NULL,
    category            VARCHAR(50)  NOT NULL DEFAULT 'PLATFORM',
    result              VARCHAR(20)  NOT NULL DEFAULT 'SUCCESS'
                            CHECK (result IN ('SUCCESS', 'FAILURE', 'BLOCKED')),
    severity            VARCHAR(20)  NOT NULL DEFAULT 'INFO'
                            CHECK (severity IN ('INFO', 'WARNING', 'HIGH', 'CRITICAL')),
    target_type         VARCHAR(40),                    -- e.g. MODULE, SUBSCRIPTION, REGISTRY_SYNC, SCHOOL
    target_id           UUID,
    target_code         VARCHAR(40),
    details             JSONB        NOT NULL DEFAULT '{}'::jsonb,
    ip_address          VARCHAR(45),
    request_id          VARCHAR(40),
    created_at          TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP
);

COMMENT ON TABLE platform_audit_logs IS
    'Immutable platform-wide audit log for Super Admin global actions (no school_id).';

CREATE INDEX IF NOT EXISTS idx_platform_audit_logs_created
    ON platform_audit_logs (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_platform_audit_logs_actor
    ON platform_audit_logs (actor_user_id);
CREATE INDEX IF NOT EXISTS idx_platform_audit_logs_action
    ON platform_audit_logs (action);
CREATE INDEX IF NOT EXISTS idx_platform_audit_logs_target
    ON platform_audit_logs (target_type, target_id);
