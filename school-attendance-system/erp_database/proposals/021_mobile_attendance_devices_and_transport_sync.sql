-- ============================================================================
-- ERP Proposed Migration 021: Mobile Attendance Device Registration &
--                             Ownership-Scoped Transport Billing Link
-- Status: PROPOSAL ONLY — STAGED IN erp_database/proposals/ (NOT APPLIED)
-- Depends on: 001_core.sql, 004_academics.sql, 006_billing.sql,
--             009_transport.sql, 017_billing_and_fee_extensions.sql
-- Notes:
--   - Does not modify migrations 001–019 or staged proposal 020.
--   - Does not fabricate or backfill historical transport billing ownership links.
--   - Software-level opaque device credentials do NOT attest physical Android hardware identity.
-- ============================================================================

BEGIN;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.tables
        WHERE table_schema = 'public' AND table_name = 'staff_registry'
    ) OR NOT EXISTS (
        SELECT 1 FROM information_schema.tables
        WHERE table_schema = 'public' AND table_name = 'student_transport_assignments'
    ) OR NOT EXISTS (
        SELECT 1 FROM information_schema.tables
        WHERE table_schema = 'public' AND table_name = 'student_fee_assignments'
    ) OR NOT EXISTS (
        SELECT 1 FROM information_schema.tables
        WHERE table_schema = 'public' AND table_name = 'fee_heads'
    ) THEN
        RAISE EXCEPTION 'MIGRATION_021_PREREQ_MISSING: staff_registry, fee_heads, student_transport_assignments, and student_fee_assignments must exist.';
    END IF;
END
$$;

-- ============================================================================
-- 1. mobile_attendance_devices (Admin-approved per-staff opaque credential store)
-- ============================================================================

CREATE TABLE IF NOT EXISTS mobile_attendance_devices (
    id                      UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id               UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    staff_id                UUID         NOT NULL,
    device_label            VARCHAR(100),
    status                  VARCHAR(20)  NOT NULL DEFAULT 'PENDING'
                                CHECK (status IN ('PENDING', 'APPROVED', 'REVOKED')),
    claim_token_sha256      CHAR(64),
    claim_expires_at        TIMESTAMPTZ,
    claim_token_used_at     TIMESTAMPTZ,
    credential_sha256       CHAR(64),
    credential_issued_at    TIMESTAMPTZ,
    approved_by             UUID,
    approved_at             TIMESTAMPTZ,
    revoked_by              UUID,
    revoked_at              TIMESTAMPTZ,
    revoke_reason           VARCHAR(300),
    last_used_at            TIMESTAMPTZ,
    created_at              TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at              TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_mad_school_id UNIQUE (school_id, id),
    CONSTRAINT fk_mad_staff
        FOREIGN KEY (school_id, staff_id) REFERENCES staff_registry(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_mad_approved_by
        FOREIGN KEY (school_id, approved_by) REFERENCES staff_registry(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_mad_revoked_by
        FOREIGN KEY (school_id, revoked_by) REFERENCES staff_registry(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT chk_mad_state_invariants CHECK (
        (
            status = 'PENDING'
            AND claim_token_sha256 IS NOT NULL
            AND claim_expires_at IS NOT NULL
            AND claim_token_used_at IS NULL
            AND credential_sha256 IS NULL
            AND credential_issued_at IS NULL
            AND approved_by IS NULL
            AND approved_at IS NULL
            AND revoked_by IS NULL
            AND revoked_at IS NULL
        )
        OR (
            status = 'APPROVED'
            AND approved_by IS NOT NULL
            AND approved_at IS NOT NULL
            AND revoked_by IS NULL
            AND revoked_at IS NULL
            AND (
                (
                    credential_sha256 IS NULL
                    AND credential_issued_at IS NULL
                    AND claim_token_used_at IS NULL
                    AND claim_token_sha256 IS NOT NULL
                    AND claim_expires_at IS NOT NULL
                )
                OR (
                    credential_sha256 IS NOT NULL
                    AND credential_issued_at IS NOT NULL
                    AND claim_token_used_at IS NOT NULL
                    AND claim_token_sha256 IS NULL
                )
            )
        )
        OR (
            status = 'REVOKED'
            AND claim_token_sha256 IS NULL
            AND credential_sha256 IS NULL
            AND revoked_by IS NOT NULL
            AND revoked_at IS NOT NULL
            AND revoke_reason IS NOT NULL
        )
    )
);

-- One active APPROVED device and at most one open PENDING request per staff member
CREATE UNIQUE INDEX IF NOT EXISTS uq_mad_one_approved_per_staff
    ON mobile_attendance_devices (school_id, staff_id)
    WHERE status = 'APPROVED';

CREATE UNIQUE INDEX IF NOT EXISTS uq_mad_one_pending_per_staff
    ON mobile_attendance_devices (school_id, staff_id)
    WHERE status = 'PENDING';

CREATE INDEX IF NOT EXISTS idx_mad_school_status
    ON mobile_attendance_devices (school_id, status);

DROP TRIGGER IF EXISTS trg_mobile_attendance_devices_updated_at ON mobile_attendance_devices;
CREATE TRIGGER trg_mobile_attendance_devices_updated_at
    BEFORE UPDATE ON mobile_attendance_devices
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

CREATE OR REPLACE FUNCTION erp_validate_mobile_device_transition()
RETURNS TRIGGER AS $$
BEGIN
    IF NEW.school_id <> OLD.school_id OR NEW.staff_id <> OLD.staff_id THEN
        RAISE EXCEPTION 'MOBILE_DEVICE_IMMUTABLE_IDENTITY: school_id and staff_id cannot be modified.';
    END IF;

    IF OLD.status = 'REVOKED' THEN
        RAISE EXCEPTION 'INVALID_DEVICE_STATE_TRANSITION: REVOKED device records are terminal and immutable.';
    END IF;

    IF OLD.status = 'PENDING' THEN
        IF NEW.status NOT IN ('APPROVED', 'REVOKED') THEN
            RAISE EXCEPTION 'INVALID_DEVICE_STATE_TRANSITION: PENDING device may only transition to APPROVED or REVOKED.';
        END IF;
    ELSIF OLD.status = 'APPROVED' THEN
        IF NEW.status = 'PENDING' THEN
            RAISE EXCEPTION 'INVALID_DEVICE_STATE_TRANSITION: APPROVED device cannot revert to PENDING.';
        END IF;
        IF NEW.status = 'APPROVED' THEN
            -- Allow either one-time atomic credential claim (NULL -> sha256) or last_used_at touch without rotating credential
            IF OLD.credential_sha256 IS NOT NULL AND NEW.credential_sha256 IS DISTINCT FROM OLD.credential_sha256 THEN
                RAISE EXCEPTION 'CREDENTIAL_ALREADY_CLAIMED: Claimed device credential cannot be overwritten without revocation.';
            END IF;
        END IF;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_validate_mobile_device_transition ON mobile_attendance_devices;
CREATE TRIGGER trg_validate_mobile_device_transition
    BEFORE UPDATE ON mobile_attendance_devices
    FOR EACH ROW EXECUTE FUNCTION erp_validate_mobile_device_transition();

-- ============================================================================
-- 2. mobile_auth_nonces (Atomic single-use replay protection with expiry)
-- ============================================================================

CREATE TABLE IF NOT EXISTS mobile_auth_nonces (
    school_id       UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    purpose         VARCHAR(30)  NOT NULL
                        CHECK (purpose IN ('DEVICE_REGISTER', 'CREDENTIAL_CLAIM', 'TOKEN_EXCHANGE')),
    nonce_sha256    CHAR(64)     NOT NULL,
    staff_id        UUID         NOT NULL,
    expires_at      TIMESTAMPTZ  NOT NULL,
    consumed_at     TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (school_id, purpose, nonce_sha256),
    CONSTRAINT chk_man_expiry_window CHECK (expires_at > consumed_at),
    CONSTRAINT fk_man_staff
        FOREIGN KEY (school_id, staff_id) REFERENCES staff_registry(school_id, id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_mobile_auth_nonces_expires_at
    ON mobile_auth_nonces (expires_at);

-- ============================================================================
-- 3. Ownership-Scoped Transport Billing Columns & Integrity Trigger
-- ============================================================================

ALTER TABLE student_transport_assignments
    ADD COLUMN IF NOT EXISTS fee_head_id UUID,
    ADD COLUMN IF NOT EXISTS synced_fee_assignment_id UUID;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'fk_sta_fee_head'
    ) THEN
        ALTER TABLE student_transport_assignments
            ADD CONSTRAINT fk_sta_fee_head
            FOREIGN KEY (school_id, fee_head_id)
            REFERENCES fee_heads(school_id, id) ON DELETE RESTRICT;
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'fk_sta_synced_sfa'
    ) THEN
        ALTER TABLE student_transport_assignments
            ADD CONSTRAINT fk_sta_synced_sfa
            FOREIGN KEY (school_id, synced_fee_assignment_id)
            REFERENCES student_fee_assignments(school_id, id) ON DELETE RESTRICT;
    END IF;
END
$$;

CREATE UNIQUE INDEX IF NOT EXISTS uq_sta_synced_fee_assignment
    ON student_transport_assignments (school_id, synced_fee_assignment_id)
    WHERE synced_fee_assignment_id IS NOT NULL;

CREATE OR REPLACE FUNCTION erp_validate_transport_billing_link()
RETURNS TRIGGER AS $$
DECLARE
    v_head_cat VARCHAR(30);
    v_sfa      RECORD;
BEGIN
    IF NEW.fee_head_id IS NOT NULL THEN
        SELECT category INTO v_head_cat
        FROM fee_heads
        WHERE school_id = NEW.school_id AND id = NEW.fee_head_id;

        IF NOT FOUND OR v_head_cat <> 'TRANSPORT' THEN
            RAISE EXCEPTION 'TRANSPORT_FEE_HEAD_INVALID: fee_head_id must belong to the same school with category TRANSPORT.';
        END IF;
    END IF;

    IF NEW.synced_fee_assignment_id IS NOT NULL THEN
        IF NEW.fee_head_id IS NULL THEN
            RAISE EXCEPTION 'TRANSPORT_FEE_HEAD_REQUIRED: fee_head_id is required when synced_fee_assignment_id is set.';
        END IF;

        SELECT student_id, academic_year_id, fee_head_id, assignment_type, is_exempt
        INTO v_sfa
        FROM student_fee_assignments
        WHERE school_id = NEW.school_id AND id = NEW.synced_fee_assignment_id;

        IF NOT FOUND
           OR v_sfa.student_id <> NEW.student_id
           OR v_sfa.academic_year_id <> NEW.academic_year_id
           OR v_sfa.fee_head_id <> NEW.fee_head_id THEN
            RAISE EXCEPTION 'TRANSPORT_BILLING_SCOPE_MISMATCH: synced_fee_assignment_id must match school, student, academic_year_id, and fee_head_id.';
        END IF;

        IF v_sfa.is_exempt IS TRUE OR v_sfa.assignment_type = 'EXEMPT' THEN
            RAISE EXCEPTION 'TRANSPORT_CANNOT_OWN_EXEMPTION: Manual EXEMPT fee assignments cannot be claimed by transport sync.';
        END IF;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_validate_transport_billing_link ON student_transport_assignments;
CREATE TRIGGER trg_validate_transport_billing_link
    BEFORE INSERT OR UPDATE ON student_transport_assignments
    FOR EACH ROW EXECUTE FUNCTION erp_validate_transport_billing_link();

COMMIT;
