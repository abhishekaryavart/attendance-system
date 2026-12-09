-- ============================================================================
-- ERP Database Migration 010: Communication (Templates, Messages & Deliveries)
-- Target Database: erp_db (Configured via ERP_DATABASE_URL)
-- Depends on: 001_core.sql, 004_academics.sql
-- ============================================================================

-- ============================================================================
-- 1. message_templates
-- ============================================================================

CREATE TABLE IF NOT EXISTS message_templates (
    id                    UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id             UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    template_key          VARCHAR(40)  NOT NULL,
    channel               VARCHAR(20)  NOT NULL CHECK (channel IN ('WHATSAPP', 'EMAIL', 'SMS', 'IN_APP')),
    name                  VARCHAR(100) NOT NULL,
    subject               VARCHAR(200),
    body                  TEXT         NOT NULL,
    variables             JSONB        NOT NULL DEFAULT '[]'::jsonb,
    provider_template_id  VARCHAR(100),
    is_active             BOOLEAN      NOT NULL DEFAULT TRUE,
    created_at            TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at            TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_msg_templates_school_id UNIQUE (school_id, id),
    CONSTRAINT uq_msg_templates_key_channel UNIQUE (school_id, template_key, channel)
);

CREATE INDEX IF NOT EXISTS idx_message_templates_school_channel
    ON message_templates (school_id, channel, is_active);

DROP TRIGGER IF EXISTS trg_message_templates_updated_at ON message_templates;
CREATE TRIGGER trg_message_templates_updated_at
    BEFORE UPDATE ON message_templates
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 2. communication_messages
-- ============================================================================

CREATE TABLE IF NOT EXISTS communication_messages (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id         UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    template_id       UUID,
    channel           VARCHAR(20)  NOT NULL CHECK (channel IN ('WHATSAPP', 'EMAIL', 'SMS', 'IN_APP')),
    trigger_mode      VARCHAR(20)  NOT NULL DEFAULT 'MANUAL' CHECK (trigger_mode IN ('MANUAL', 'AUTO')),
    event_type        VARCHAR(60),                      -- e.g. FEE_RECEIPT, FEE_REMINDER, EXAM_PUBLISHED
    audience_type     VARCHAR(30)  NOT NULL
                          CHECK (audience_type IN ('INDIVIDUAL_STUDENT', 'GUARDIAN', 'CLASS', 'SECTION', 'ALL_PARENTS', 'STAFF')),
    class_id          UUID,
    section_id        UUID,
    subject           VARCHAR(200),
    body              TEXT         NOT NULL,
    total_recipients  INTEGER      NOT NULL DEFAULT 0 CHECK (total_recipients >= 0),
    sent_count        INTEGER      NOT NULL DEFAULT 0 CHECK (sent_count >= 0),
    failed_count      INTEGER      NOT NULL DEFAULT 0 CHECK (failed_count >= 0),
    status            VARCHAR(20)  NOT NULL DEFAULT 'QUEUED'
                          CHECK (status IN ('QUEUED', 'PROCESSING', 'SENT', 'PARTIAL', 'FAILED')),
    created_by        UUID         NOT NULL,
    scheduled_at      TIMESTAMPTZ,
    sent_at           TIMESTAMPTZ,
    created_at        TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_comm_messages_school_id UNIQUE (school_id, id),
    CONSTRAINT fk_cm_template
        FOREIGN KEY (school_id, template_id) REFERENCES message_templates(school_id, id) ON DELETE SET NULL,
    CONSTRAINT fk_cm_class
        FOREIGN KEY (school_id, class_id) REFERENCES classes(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_cm_section
        FOREIGN KEY (school_id, section_id) REFERENCES sections(school_id, id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_comm_messages_school_created
    ON communication_messages (school_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_comm_messages_status
    ON communication_messages (school_id, status);

DROP TRIGGER IF EXISTS trg_communication_messages_updated_at ON communication_messages;
CREATE TRIGGER trg_communication_messages_updated_at
    BEFORE UPDATE ON communication_messages
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 3. communication_deliveries
-- ============================================================================

CREATE TABLE IF NOT EXISTS communication_deliveries (
    id                   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id            UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    message_id           UUID         NOT NULL,
    recipient_type       VARCHAR(20)  NOT NULL CHECK (recipient_type IN ('STUDENT', 'GUARDIAN', 'STAFF', 'ERP_USER')),
    recipient_id         UUID         NOT NULL,
    destination          VARCHAR(255) NOT NULL,         -- phone number / email
    status               VARCHAR(20)  NOT NULL DEFAULT 'PENDING'
                             CHECK (status IN ('PENDING', 'SENT', 'DELIVERED', 'FAILED')),
    provider_message_id  VARCHAR(120),
    error_message        TEXT,
    sent_at              TIMESTAMPTZ,
    delivered_at         TIMESTAMPTZ,
    created_at           TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at           TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_cd_message
        FOREIGN KEY (school_id, message_id) REFERENCES communication_messages(school_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_comm_deliveries_message_status
    ON communication_deliveries (school_id, message_id, status);

DROP TRIGGER IF EXISTS trg_communication_deliveries_updated_at ON communication_deliveries;
CREATE TRIGGER trg_communication_deliveries_updated_at
    BEFORE UPDATE ON communication_deliveries
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

