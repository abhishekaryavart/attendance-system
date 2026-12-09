-- ============================================================================
-- ERP Database Migration 019: Payment & Financial Extensions
-- Target Database: erp_db (Configured via ERP_DATABASE_URL)
-- Depends on: 001_core.sql, 005_students.sql, 006_billing.sql, 007_payments.sql,
--             017_billing_and_fee_extensions.sql, 018_school_settings_and_branding.sql
--
-- Tracking: erp_schema_migrations (managed exclusively by MigrationManager).
--           Do NOT insert into erp_migrations (table does not exist in this schema).
--
-- Scope (all additive; Migrations 001-018 untouched):
--   Part A — Conditionally Approved
--     A0. Pre-migration integrity guard
--     A1. payment_preview_batches
--     A2. student_advance_credits & advance_credit_applications
--     A3. receipts: branding_snapshot + payment_snapshot + immutability trigger
--     A4. erp_validate_payment_allocation() — BEFORE INSERT trigger on payment_allocations
--     A5. payments: refunded_amount, reversal cols, academic_year_id
--         refunds + fee_adjustments: idempotency + rejection metadata
--         erp_validate_refund_integrity() (INSERT + UPDATE)
--   Part B — Explicitly Approved
--     B1. payments.payment_mode extended CHECK (NEFT/RTGS/IMPS/OTHER; recording-only)
--         ONLINE_GATEWAY rejected for NEW rows; historical rows preserved
--         refunds.refund_mode extended CHECK
--     B2. payments: BOUNCED status + cheque lifecycle columns + pending_allocation_plan
--         chk_payments_refund_reversal_exclusive
--         erp_guard_cheque_state() — blocks confirmed allocations/advance-credits/receipts
--             on PENDING/FAILED/pre-clearance-BOUNCED payments
--         erp_verify_payment_allocation_sum() updated for pre-clearance BOUNCED exemption
--     B3. cashier_daily_closings (new immutable table with math CHECK constraints)
--         id_entity_types seed row for CASHIER_CLOSING / CLS
--
-- PERMANENT RULE: All payment modes are manual recording options only.
-- No payment gateway, banking API, or automatic verification is implemented.
-- See erp_database/PROJECT_RULES.md Section 12.
-- ============================================================================

-- ============================================================================
-- PART A0 — Pre-migration integrity guard
-- Aborts if incompatible financial data exists. Never silently repairs data.
-- ============================================================================

DO $$
DECLARE
    v_count BIGINT;
BEGIN
    -- Guard 1: erp_migrations must NOT exist; MigrationManager uses erp_schema_migrations only
    IF EXISTS (
        SELECT 1 FROM information_schema.tables
        WHERE table_schema = 'public' AND table_name = 'erp_migrations'
    ) THEN
        RAISE EXCEPTION 'PRE_019_GUARD: Unexpected table erp_migrations found. '
            'MigrationManager exclusively uses erp_schema_migrations.';
    END IF;

    -- Guard 2: Dependency — payments, receipts, fee_invoices, student_fee_ledger must exist
    IF NOT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='payments') THEN
        RAISE EXCEPTION 'PRE_019_GUARD: payments table missing; migration 007 must be applied first.';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='receipts') THEN
        RAISE EXCEPTION 'PRE_019_GUARD: receipts table missing; migration 007 must be applied first.';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='fee_invoices') THEN
        RAISE EXCEPTION 'PRE_019_GUARD: fee_invoices table missing; migration 006 must be applied first.';
    END IF;

    -- Guard 3: Abort on allocation sum mismatches for COMPLETED payments
    -- (payment_allocations sum must equal payments.allocated_amount for non-exempt statuses)
    SELECT COUNT(*) INTO v_count
    FROM payments p
    WHERE p.status NOT IN ('PENDING', 'FAILED')
      AND p.allocated_amount > 0
      AND p.allocated_amount <> (
          SELECT COALESCE(SUM(pa.allocated_amount), 0.00)
          FROM payment_allocations pa
          WHERE pa.payment_id = p.id
      );
    IF v_count > 0 THEN
        RAISE EXCEPTION 'PRE_019_GUARD: % COMPLETED payment(s) have allocation sum mismatches. '
            'Resolve financial inconsistencies before applying migration 019.',
            v_count;
    END IF;

    -- Guard 4: Abort on refunds whose cumulative amount exceeds the parent payment total
    SELECT COUNT(*) INTO v_count
    FROM (
        SELECT payment_id, SUM(amount) AS total_refunded
        FROM refunds
        WHERE status IN ('REQUESTED', 'APPROVED', 'PROCESSED')
        GROUP BY payment_id
    ) r
    JOIN payments p ON p.id = r.payment_id
    WHERE r.total_refunded > p.total_amount;
    IF v_count > 0 THEN
        RAISE EXCEPTION 'PRE_019_GUARD: % payment(s) have cumulative refund totals exceeding the payment total. '
            'Resolve before applying migration 019.',
            v_count;
    END IF;

    -- Guard 5: Abort on payment_allocations rows where invoice.student_id <> allocation.student_id
    SELECT COUNT(*) INTO v_count
    FROM payment_allocations pa
    JOIN fee_invoices fi ON fi.school_id = pa.school_id AND fi.id = pa.invoice_id
    WHERE fi.student_id <> pa.student_id;
    IF v_count > 0 THEN
        RAISE EXCEPTION 'PRE_019_GUARD: % payment_allocations rows have student/invoice ownership mismatches. '
            'Resolve before applying migration 019.',
            v_count;
    END IF;

    -- Guard 6: Abort if any PENDING or FAILED payment already has confirmed payment_allocations
    SELECT COUNT(*) INTO v_count
    FROM payment_allocations pa
    JOIN payments p ON p.id = pa.payment_id
    WHERE p.status IN ('PENDING', 'FAILED');
    IF v_count > 0 THEN
        RAISE EXCEPTION 'PRE_019_GUARD: % PENDING/FAILED payment(s) have confirmed payment_allocations rows. '
            'These are incompatible financial records. Resolve before applying migration 019.',
            v_count;
    END IF;

    -- Guard 7: Idempotency — if student_advance_credits already exists, raise NOTICE only
    IF EXISTS (SELECT 1 FROM information_schema.tables
               WHERE table_schema = 'public' AND table_name = 'student_advance_credits') THEN
        RAISE NOTICE 'PRE_019: student_advance_credits already exists — CREATE TABLE IF NOT EXISTS will skip.';
    END IF;

    -- Guard 8: Idempotency — if cashier_daily_closings already exists, raise NOTICE only
    IF EXISTS (SELECT 1 FROM information_schema.tables
               WHERE table_schema = 'public' AND table_name = 'cashier_daily_closings') THEN
        RAISE NOTICE 'PRE_019: cashier_daily_closings already exists — CREATE TABLE IF NOT EXISTS will skip.';
    END IF;
END $$;

-- ============================================================================
-- PART A1 — payment_preview_batches
-- Actor-bound two-phase preview for payment collection.
-- A preview can only be executed by the same actor (created_by) who created it.
-- Opportunistic bounded cleanup (LIMIT 200) runs at preview creation time
-- without background workers — this is a backend responsibility, not SQL.
-- ============================================================================

CREATE TABLE IF NOT EXISTS payment_preview_batches (
    id                   UUID           PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id            UUID           NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    created_by           UUID           NOT NULL,
    created_by_role      VARCHAR(30)    NOT NULL,
    payer_guardian_id    UUID,
    primary_student_id   UUID,
    advance_student_id   UUID,
    is_family_payment    BOOLEAN        NOT NULL DEFAULT FALSE,
    payment_mode         VARCHAR(30)    NOT NULL,
    total_amount         NUMERIC(12, 2) NOT NULL CHECK (total_amount > 0),
    allocated_amount     NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (allocated_amount >= 0),
    advance_amount       NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (advance_amount >= 0),
    preview_hash         VARCHAR(64)    NOT NULL,
    state_fingerprint    VARCHAR(64)    NOT NULL,
    preview_payload      JSONB          NOT NULL DEFAULT '{}'::jsonb,
    preview_expires_at   TIMESTAMPTZ    NOT NULL,
    status               VARCHAR(20)    NOT NULL DEFAULT 'PREVIEWED'
                             CHECK (status IN ('PREVIEWED', 'EXECUTED', 'EXPIRED', 'CANCELLED')),
    idempotency_key      VARCHAR(120),
    executed_payment_id  UUID,
    executed_at          TIMESTAMPTZ,
    created_at           TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at           TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_ppb_split CHECK (allocated_amount + advance_amount = total_amount),
    CONSTRAINT chk_ppb_adv_student CHECK (advance_amount = 0 OR advance_student_id IS NOT NULL),
    CONSTRAINT uq_ppb_school_id UNIQUE (school_id, id),
    CONSTRAINT fk_ppb_guardian
        FOREIGN KEY (school_id, payer_guardian_id)
        REFERENCES guardians(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_ppb_student
        FOREIGN KEY (school_id, primary_student_id)
        REFERENCES students(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_ppb_adv_student
        FOREIGN KEY (school_id, advance_student_id)
        REFERENCES students(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_ppb_exec_payment
        FOREIGN KEY (school_id, executed_payment_id)
        REFERENCES payments(school_id, id) ON DELETE RESTRICT
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_ppb_school_idemp
    ON payment_preview_batches (school_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_ppb_school_status_expires
    ON payment_preview_batches (school_id, status, preview_expires_at);

CREATE INDEX IF NOT EXISTS idx_ppb_created_by
    ON payment_preview_batches (school_id, created_by);

DROP TRIGGER IF EXISTS trg_payment_preview_batches_updated_at ON payment_preview_batches;
CREATE TRIGGER trg_payment_preview_batches_updated_at
    BEFORE UPDATE ON payment_preview_batches
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- PART A2 — student_advance_credits
-- One row per advance-amount payment. Tracks utilized/refunded/reversed balances.
-- SELECT ... FOR UPDATE on this row (issued by the service layer) prevents
-- concurrent double-spend. student_fee_ledger remains the immutable chronological
-- journal; this table is the lockable sub-account updated in the SAME transaction
-- as ledger entries. Zero automatic sibling transfer.
-- Balance counters (utilized_amount etc.) are updated by the SERVICE LAYER in
-- the same transaction as ledger entries — never by a trigger double-update.
-- ============================================================================

CREATE TABLE IF NOT EXISTS student_advance_credits (
    id                 UUID           PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id          UUID           NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    student_id         UUID           NOT NULL,
    source_payment_id  UUID           NOT NULL,
    academic_year_id   UUID,                      -- Informational origin; balance carries forward
    original_amount    NUMERIC(12, 2) NOT NULL CHECK (original_amount > 0),
    utilized_amount    NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (utilized_amount >= 0),
    refunded_amount    NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (refunded_amount >= 0),
    reversed_amount    NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (reversed_amount >= 0),
    status             VARCHAR(20)    NOT NULL DEFAULT 'AVAILABLE'
                           CHECK (status IN ('AVAILABLE', 'EXHAUSTED', 'REFUNDED', 'REVERSED')),
    created_by         UUID           NOT NULL,
    created_at         TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at         TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_sac_balance_cap
        CHECK (utilized_amount + refunded_amount + reversed_amount <= original_amount),
    CONSTRAINT uq_sac_school_id UNIQUE (school_id, id),
    CONSTRAINT uq_sac_source_payment UNIQUE (school_id, source_payment_id),
    CONSTRAINT fk_sac_student
        FOREIGN KEY (school_id, student_id)
        REFERENCES students(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_sac_payment
        FOREIGN KEY (school_id, source_payment_id)
        REFERENCES payments(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_sac_year
        FOREIGN KEY (school_id, academic_year_id)
        REFERENCES academic_years(school_id, id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_sac_student_status
    ON student_advance_credits (school_id, student_id, status);

DROP TRIGGER IF EXISTS trg_student_advance_credits_updated_at ON student_advance_credits;
CREATE TRIGGER trg_student_advance_credits_updated_at
    BEFORE UPDATE ON student_advance_credits
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- Validate that student_advance_credits rows are only created for COMPLETED payments
-- whose advance_student_id matches the credit's student_id.
-- Balance counter updates on UPDATE are intentional (by service layer) — only INSERTs
-- are validated here to enforce source payment ownership.
CREATE OR REPLACE FUNCTION erp_validate_advance_credit_creation()
RETURNS TRIGGER AS $$
DECLARE
    v_pay RECORD;
BEGIN
    IF TG_OP = 'INSERT' THEN
        SELECT id, school_id, advance_student_id, advance_amount, status
        INTO v_pay
        FROM payments
        WHERE school_id = NEW.school_id AND id = NEW.source_payment_id
        FOR SHARE;   -- shared lock: payment must not be reversed mid-creation

        IF NOT FOUND THEN
            RAISE EXCEPTION 'ADVANCE_CREDIT_SOURCE_NOT_FOUND: source_payment_id % not found in school %.',
                NEW.source_payment_id, NEW.school_id;
        END IF;

        IF v_pay.status NOT IN ('COMPLETED', 'PARTIALLY_REFUNDED') THEN
            RAISE EXCEPTION 'ADVANCE_CREDIT_INVALID_PAYMENT_STATUS: Cannot create advance credit for a % payment.',
                v_pay.status;
        END IF;

        IF v_pay.advance_student_id IS DISTINCT FROM NEW.student_id THEN
            RAISE EXCEPTION 'ADVANCE_CREDIT_STUDENT_MISMATCH: payment advance_student_id % does not match credit student_id %.',
                v_pay.advance_student_id, NEW.student_id;
        END IF;

        IF v_pay.advance_amount <= 0 THEN
            RAISE EXCEPTION 'ADVANCE_CREDIT_ZERO_AMOUNT: source payment has no advance_amount.';
        END IF;

        IF NEW.original_amount > v_pay.advance_amount THEN
            RAISE EXCEPTION 'ADVANCE_CREDIT_AMOUNT_EXCEEDS_PAYMENT: credit original_amount % exceeds payment advance_amount %.',
                NEW.original_amount, v_pay.advance_amount;
        END IF;
    END IF;

    -- On UPDATE: protect source identity and original_amount
    IF TG_OP = 'UPDATE' THEN
        IF NEW.source_payment_id IS DISTINCT FROM OLD.source_payment_id THEN
            RAISE EXCEPTION 'ADVANCE_CREDIT_SOURCE_IMMUTABLE: source_payment_id cannot be changed after creation.';
        END IF;
        IF NEW.student_id IS DISTINCT FROM OLD.student_id THEN
            RAISE EXCEPTION 'ADVANCE_CREDIT_STUDENT_IMMUTABLE: student_id cannot be changed after creation.';
        END IF;
        IF NEW.original_amount IS DISTINCT FROM OLD.original_amount THEN
            RAISE EXCEPTION 'ADVANCE_CREDIT_AMOUNT_IMMUTABLE: original_amount cannot be changed after creation.';
        END IF;
        -- Deferred consistency: utilized_amount must not exceed (original - refunded - reversed)
        IF (NEW.utilized_amount + NEW.refunded_amount + NEW.reversed_amount) > NEW.original_amount THEN
            RAISE EXCEPTION 'ADVANCE_CREDIT_BALANCE_OVERFLOW: utilized + refunded + reversed exceeds original_amount.';
        END IF;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_validate_advance_credit_creation ON student_advance_credits;
CREATE TRIGGER trg_validate_advance_credit_creation
    BEFORE INSERT OR UPDATE ON student_advance_credits
    FOR EACH ROW EXECUTE FUNCTION erp_validate_advance_credit_creation();

-- ============================================================================
-- PART A2b — advance_credit_applications (append-only)
-- Records each application of advance credit to a specific invoice.
-- Trigger enforces: student ownership, remaining balance, invoice eligibility.
-- Balance counters on student_advance_credits are updated by the SERVICE LAYER
-- in the same transaction — the trigger does NOT double-update them.
-- ============================================================================

CREATE TABLE IF NOT EXISTS advance_credit_applications (
    id                 UUID           PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id          UUID           NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    advance_credit_id  UUID           NOT NULL,
    student_id         UUID           NOT NULL,
    invoice_id         UUID           NOT NULL,
    applied_amount     NUMERIC(12, 2) NOT NULL CHECK (applied_amount > 0),
    idempotency_key    VARCHAR(120),
    remarks            TEXT,
    applied_by         UUID           NOT NULL,
    applied_at         TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_at         TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at         TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_aca_school_id UNIQUE (school_id, id),
    CONSTRAINT fk_aca_credit
        FOREIGN KEY (school_id, advance_credit_id)
        REFERENCES student_advance_credits(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_aca_student
        FOREIGN KEY (school_id, student_id)
        REFERENCES students(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_aca_invoice
        FOREIGN KEY (school_id, invoice_id)
        REFERENCES fee_invoices(school_id, id) ON DELETE RESTRICT
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_aca_idemp
    ON advance_credit_applications (school_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_aca_credit
    ON advance_credit_applications (school_id, advance_credit_id);

CREATE INDEX IF NOT EXISTS idx_aca_student_invoice
    ON advance_credit_applications (school_id, student_id, invoice_id);

-- Append-only: prevent UPDATE and DELETE
DROP TRIGGER IF EXISTS trg_advance_credit_applications_immutable ON advance_credit_applications;
CREATE TRIGGER trg_advance_credit_applications_immutable
    BEFORE UPDATE OR DELETE ON advance_credit_applications
    FOR EACH ROW EXECUTE FUNCTION erp_prevent_ledger_mutation();

-- Validate cross-ownership, remaining balance, and invoice eligibility.
-- Does NOT update student_advance_credits balance counters — that is the
-- exclusive responsibility of the service layer within the same transaction.
CREATE OR REPLACE FUNCTION erp_validate_advance_application()
RETURNS TRIGGER AS $$
DECLARE
    v_credit    RECORD;
    v_inv       RECORD;
    v_cum_applied NUMERIC(12, 2);
    v_available   NUMERIC(12, 2);
BEGIN
    -- Lock the advance credit row to prevent concurrent double-spend
    SELECT student_id, school_id, original_amount,
           utilized_amount, refunded_amount, reversed_amount, status
    INTO v_credit
    FROM student_advance_credits
    WHERE school_id = NEW.school_id AND id = NEW.advance_credit_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'ADVANCE_CREDIT_NOT_FOUND: advance_credit_id % not found in school %.',
            NEW.advance_credit_id, NEW.school_id;
    END IF;

    IF v_credit.status NOT IN ('AVAILABLE') THEN
        RAISE EXCEPTION 'ADVANCE_CREDIT_NOT_AVAILABLE: credit % has status %; only AVAILABLE credits can be applied.',
            NEW.advance_credit_id, v_credit.status;
    END IF;

    IF v_credit.student_id <> NEW.student_id THEN
        RAISE EXCEPTION 'ADVANCE_CREDIT_STUDENT_MISMATCH: advance credit belongs to student %; '
            'automatic cross-student transfer is prohibited.',
            v_credit.student_id;
    END IF;

    -- Cumulative already-applied amount for this credit (confirms service layer has not over-applied)
    SELECT COALESCE(SUM(applied_amount), 0.00)
    INTO v_cum_applied
    FROM advance_credit_applications
    WHERE school_id = NEW.school_id
      AND advance_credit_id = NEW.advance_credit_id;

    v_available := v_credit.original_amount
                 - v_credit.utilized_amount
                 - v_credit.refunded_amount
                 - v_credit.reversed_amount;

    -- Use the more conservative of balance-counter-derived and application-sum-derived availability
    IF NEW.applied_amount > v_available THEN
        RAISE EXCEPTION 'ADVANCE_CREDIT_INSUFFICIENT_BALANCE: requested % exceeds available balance % (from counters).',
            NEW.applied_amount, v_available;
    END IF;

    IF (v_cum_applied + NEW.applied_amount) > v_credit.original_amount THEN
        RAISE EXCEPTION 'ADVANCE_CREDIT_CUMULATIVE_OVERFLOW: cumulative applications % + % exceed original_amount %.',
            v_cum_applied, NEW.applied_amount, v_credit.original_amount;
    END IF;

    SELECT student_id, school_id, status
    INTO v_inv
    FROM fee_invoices
    WHERE school_id = NEW.school_id AND id = NEW.invoice_id;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'INVOICE_NOT_FOUND: invoice_id % not found in school %.',
            NEW.invoice_id, NEW.school_id;
    END IF;

    IF v_inv.student_id <> NEW.student_id THEN
        RAISE EXCEPTION 'INVOICE_STUDENT_MISMATCH: invoice does not belong to student %; '
            'automatic cross-student advance application is prohibited.', NEW.student_id;
    END IF;

    IF v_inv.status IN ('DRAFT', 'VOID', 'PAID') THEN
        RAISE EXCEPTION 'INVALID_INVOICE_STATUS: Advance cannot be applied to a % invoice.',
            v_inv.status;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_validate_advance_application ON advance_credit_applications;
CREATE TRIGGER trg_validate_advance_application
    BEFORE INSERT ON advance_credit_applications
    FOR EACH ROW EXECUTE FUNCTION erp_validate_advance_application();

-- Enforce at COMMIT that SUM(advance_credit_applications.applied_amount) equals
-- student_advance_credits.utilized_amount and total outflow stays within original_amount.
CREATE OR REPLACE FUNCTION erp_verify_advance_utilization_sum()
RETURNS TRIGGER AS $$
DECLARE
    v_credit_id  UUID;
    v_credit     RECORD;
    v_app_sum    NUMERIC(12, 2);
BEGIN
    IF TG_TABLE_NAME = 'student_advance_credits' THEN
        v_credit_id := NEW.id;
    ELSE
        v_credit_id := COALESCE(NEW.advance_credit_id, OLD.advance_credit_id);
    END IF;

    SELECT id, original_amount, utilized_amount, refunded_amount, reversed_amount
    INTO v_credit
    FROM student_advance_credits
    WHERE id = v_credit_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN NULL;
    END IF;

    SELECT COALESCE(SUM(applied_amount), 0.00)
    INTO v_app_sum
    FROM advance_credit_applications
    WHERE advance_credit_id = v_credit_id;

    IF v_app_sum <> v_credit.utilized_amount THEN
        RAISE EXCEPTION
            'ADVANCE_CREDIT_UTILIZATION_MISMATCH: advance credit % has sum(applications)=%, but utilized_amount=%.',
            v_credit_id, v_app_sum, v_credit.utilized_amount;
    END IF;

    IF (v_app_sum + v_credit.refunded_amount + v_credit.reversed_amount) > v_credit.original_amount THEN
        RAISE EXCEPTION
            'ADVANCE_CREDIT_BALANCE_OVERFLOW: advance credit % cumulative applied (%) + refunded (%) + reversed (%) exceeds original (%).',
            v_credit_id, v_app_sum, v_credit.refunded_amount, v_credit.reversed_amount, v_credit.original_amount;
    END IF;

    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_verify_advance_sum_on_app ON advance_credit_applications;
CREATE CONSTRAINT TRIGGER trg_verify_advance_sum_on_app
    AFTER INSERT OR UPDATE OR DELETE ON advance_credit_applications
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION erp_verify_advance_utilization_sum();

DROP TRIGGER IF EXISTS trg_verify_advance_sum_on_credit ON student_advance_credits;
CREATE CONSTRAINT TRIGGER trg_verify_advance_sum_on_credit
    AFTER INSERT OR UPDATE OF utilized_amount, refunded_amount, reversed_amount, original_amount, status ON student_advance_credits
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION erp_verify_advance_utilization_sum();

-- ============================================================================
-- PART A3 — receipts: branding_snapshot + payment_snapshot + immutability
-- Snapshots are captured at receipt issuance; they cannot be altered afterwards.
-- Pre-019 receipts have empty {} snapshots and are NEVER fabricated.
-- ============================================================================

ALTER TABLE receipts
    ADD COLUMN IF NOT EXISTS branding_snapshot  JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS payment_snapshot   JSONB NOT NULL DEFAULT '{}'::jsonb;

CREATE OR REPLACE FUNCTION erp_protect_receipt_immutability()
RETURNS TRIGGER AS $$
BEGIN
    -- Block DELETE unconditionally
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'RECEIPT_DELETE_PROHIBITED: Receipt % cannot be deleted; void it instead.',
            OLD.receipt_no;
    END IF;

    -- Validate new receipts: issued_by and issued_at must be set
    IF TG_OP = 'INSERT' THEN
        IF NEW.issued_by IS NULL THEN
            RAISE EXCEPTION 'RECEIPT_ISSUANCE_ACTOR_REQUIRED: issued_by must be set for new receipts.';
        END IF;
        IF NEW.issued_at IS NULL THEN
            RAISE EXCEPTION 'RECEIPT_ISSUANCE_TIME_REQUIRED: issued_at must be set for new receipts.';
        END IF;
        -- payment_snapshot must be provided for new receipts (not empty)
        -- branding_snapshot may be empty for legacy-compatible receipts (pre-018 branding)
        IF NEW.payment_snapshot = '{}'::jsonb THEN
            RAISE EXCEPTION 'RECEIPT_PAYMENT_SNAPSHOT_REQUIRED: payment_snapshot must be populated for new receipts.';
        END IF;
        RETURN NEW;
    END IF;

    IF TG_OP = 'UPDATE' THEN

        -- Block mutation of core identity and financial fields regardless of status
        IF NEW.receipt_no IS DISTINCT FROM OLD.receipt_no
           OR NEW.school_id IS DISTINCT FROM OLD.school_id
           OR NEW.payment_id IS DISTINCT FROM OLD.payment_id
           OR NEW.payer_name IS DISTINCT FROM OLD.payer_name
           OR NEW.total_amount IS DISTINCT FROM OLD.total_amount
           OR NEW.allocation_snapshot IS DISTINCT FROM OLD.allocation_snapshot
           OR NEW.issued_by IS DISTINCT FROM OLD.issued_by
           OR NEW.issued_at IS DISTINCT FROM OLD.issued_at THEN
            RAISE EXCEPTION 'RECEIPT_FIELD_IMMUTABLE: Core receipt fields cannot be modified after issuance (receipt %).',
                OLD.receipt_no;
        END IF;

        -- Block any branding_snapshot mutation (empty '{}' historical records remain immutable; never backfill/fabricate)
        IF NEW.branding_snapshot IS DISTINCT FROM OLD.branding_snapshot THEN
            RAISE EXCEPTION 'RECEIPT_BRANDING_SNAPSHOT_IMMUTABLE: branding_snapshot cannot be changed after issuance (receipt %).',
                OLD.receipt_no;
        END IF;

        -- payment_snapshot is always immutable once set (empty or not)
        IF NEW.payment_snapshot IS DISTINCT FROM OLD.payment_snapshot THEN
            RAISE EXCEPTION 'RECEIPT_PAYMENT_SNAPSHOT_IMMUTABLE: payment_snapshot cannot be changed after issuance (receipt %).',
                OLD.receipt_no;
        END IF;

        -- Block any mutation once already VOID
        IF OLD.status = 'VOID' THEN
            RAISE EXCEPTION 'RECEIPT_ALREADY_VOID: Voided receipt % cannot be modified.', OLD.receipt_no;
        END IF;

        -- Only allow ACTIVE -> VOID with valid void metadata
        IF NEW.status = 'VOID' AND OLD.status = 'ACTIVE' THEN
            IF NEW.void_reason IS NULL OR btrim(NEW.void_reason) = '' THEN
                RAISE EXCEPTION 'RECEIPT_VOID_REASON_REQUIRED: void_reason must be set when voiding a receipt.';
            END IF;
            IF NEW.voided_by IS NULL THEN
                RAISE EXCEPTION 'RECEIPT_VOID_ACTOR_REQUIRED: voided_by must be set when voiding a receipt.';
            END IF;
        END IF;

        -- Block any other status change
        IF NEW.status IS DISTINCT FROM OLD.status
           AND NOT (OLD.status = 'ACTIVE' AND NEW.status = 'VOID') THEN
            RAISE EXCEPTION 'RECEIPT_STATUS_TRANSITION_INVALID: Only ACTIVE -> VOID is permitted (receipt %).',
                OLD.receipt_no;
        END IF;

    END IF;

    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_protect_receipt_immutability ON receipts;
CREATE TRIGGER trg_protect_receipt_immutability
    BEFORE INSERT OR UPDATE OR DELETE ON receipts
    FOR EACH ROW EXECUTE FUNCTION erp_protect_receipt_immutability();

-- ============================================================================
-- PART A4 — erp_validate_payment_allocation()
-- BEFORE INSERT trigger on payment_allocations.
-- Verifies invoice belongs to the correct (school_id, student_id) pair
-- and rejects DRAFT / VOID invoices.
-- ============================================================================

CREATE OR REPLACE FUNCTION erp_validate_payment_allocation()
RETURNS TRIGGER AS $$
DECLARE
    v_inv RECORD;
BEGIN
    SELECT student_id, school_id, status
    INTO v_inv
    FROM fee_invoices
    WHERE school_id = NEW.school_id AND id = NEW.invoice_id;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'ALLOCATION_INVOICE_NOT_FOUND: invoice_id % not found in school %.',
            NEW.invoice_id, NEW.school_id;
    END IF;

    IF v_inv.student_id <> NEW.student_id THEN
        RAISE EXCEPTION 'ALLOCATION_STUDENT_MISMATCH: invoice % belongs to student %, not %.',
            NEW.invoice_id, v_inv.student_id, NEW.student_id;
    END IF;

    IF v_inv.status IN ('DRAFT', 'VOID') THEN
        RAISE EXCEPTION 'ALLOCATION_INVALID_INVOICE_STATUS: Cannot allocate payment to a % invoice.',
            v_inv.status;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_validate_payment_allocation ON payment_allocations;
CREATE TRIGGER trg_validate_payment_allocation
    BEFORE INSERT ON payment_allocations
    FOR EACH ROW EXECUTE FUNCTION erp_validate_payment_allocation();

-- ============================================================================
-- PART A5 — payments: refund/reversal tracking columns
-- ============================================================================

ALTER TABLE payments
    ADD COLUMN IF NOT EXISTS academic_year_id          UUID,
    ADD COLUMN IF NOT EXISTS refunded_amount           NUMERIC(12, 2) NOT NULL DEFAULT 0.00,
    ADD COLUMN IF NOT EXISTS reversed_at               TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS reversed_by               UUID,
    ADD COLUMN IF NOT EXISTS reversal_reason           TEXT,
    ADD COLUMN IF NOT EXISTS reversal_idempotency_key  VARCHAR(120);

ALTER TABLE payments
    DROP CONSTRAINT IF EXISTS chk_payments_refund_amount,
    DROP CONSTRAINT IF EXISTS fk_payments_academic_year;

ALTER TABLE payments
    ADD CONSTRAINT chk_payments_refund_amount
        CHECK (refunded_amount >= 0 AND refunded_amount <= total_amount),
    ADD CONSTRAINT fk_payments_academic_year
        FOREIGN KEY (school_id, academic_year_id)
        REFERENCES academic_years(school_id, id) ON DELETE RESTRICT;

CREATE UNIQUE INDEX IF NOT EXISTS uq_payments_reversal_idemp
    ON payments (school_id, reversal_idempotency_key)
    WHERE reversal_idempotency_key IS NOT NULL;

-- ============================================================================
-- PART A5b — refunds: idempotency + rejection metadata + integrity trigger
-- Trigger fires on INSERT and on UPDATE (for status transitions).
-- ============================================================================

ALTER TABLE refunds
    ADD COLUMN IF NOT EXISTS idempotency_key   VARCHAR(120),
    ADD COLUMN IF NOT EXISTS completed_by      UUID,
    ADD COLUMN IF NOT EXISTS rejected_by       UUID,
    ADD COLUMN IF NOT EXISTS rejected_at       TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS rejection_reason  TEXT;

CREATE UNIQUE INDEX IF NOT EXISTS uq_refunds_school_idemp
    ON refunds (school_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;

CREATE OR REPLACE FUNCTION erp_validate_refund_integrity()
RETURNS TRIGGER AS $$
DECLARE
    v_pay                 RECORD;
    v_credit              RECORD;
    v_total_active        NUMERIC(12, 2);
    v_invoice_refunded    NUMERIC(12, 2);
    v_alloc_amount        NUMERIC(12, 2);
    v_adv_active_refunds  NUMERIC(12, 2);
    v_adv_pending_refunds NUMERIC(12, 2);
    v_adv_proc_refunds    NUMERIC(12, 2);
    v_adv_already_used    NUMERIC(12, 2);
    v_adv_available       NUMERIC(12, 2);
BEGIN
    -- Lock the parent payment to prevent concurrent over-refund and reversal races
    SELECT id, total_amount, advance_amount, advance_student_id, primary_student_id, status, school_id, refunded_amount
    INTO v_pay
    FROM payments
    WHERE school_id = NEW.school_id AND id = NEW.payment_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'REFUND_PAYMENT_NOT_FOUND: payment_id % not found in school %.',
            NEW.payment_id, NEW.school_id;
    END IF;

    -- Block refunds on ineligible payment statuses
    IF v_pay.status IN ('PENDING', 'FAILED', 'REVERSED', 'BOUNCED') THEN
        RAISE EXCEPTION 'REFUND_INVALID_PAYMENT_STATUS: Cannot refund a % payment.',
            v_pay.status;
    END IF;

    -- Protect refund identity fields and transitions on UPDATE
    IF TG_OP = 'UPDATE' THEN
        IF NEW.payment_id IS DISTINCT FROM OLD.payment_id THEN
            RAISE EXCEPTION 'REFUND_PAYMENT_IMMUTABLE: payment_id cannot be changed after refund creation.';
        END IF;
        IF NEW.student_id IS DISTINCT FROM OLD.student_id THEN
            RAISE EXCEPTION 'REFUND_STUDENT_IMMUTABLE: student_id cannot be changed after refund creation.';
        END IF;
        IF NEW.amount IS DISTINCT FROM OLD.amount THEN
            RAISE EXCEPTION 'REFUND_AMOUNT_IMMUTABLE: amount cannot be changed after refund creation.';
        END IF;
        IF NEW.invoice_id IS DISTINCT FROM OLD.invoice_id THEN
            RAISE EXCEPTION 'REFUND_INVOICE_IMMUTABLE: invoice_id cannot be changed after refund creation.';
        END IF;
        -- Terminal state block
        IF OLD.status IN ('PROCESSED', 'REJECTED') THEN
            RAISE EXCEPTION 'REFUND_TERMINAL_STATE: Refund % is in terminal state % and cannot be modified.',
                OLD.id, OLD.status;
        END IF;
        -- Valid status transitions
        IF OLD.status = 'REQUESTED' AND NEW.status NOT IN ('APPROVED', 'REJECTED') THEN
            RAISE EXCEPTION 'REFUND_INVALID_TRANSITION: REQUESTED can only transition to APPROVED or REJECTED.';
        END IF;
        IF OLD.status = 'APPROVED' AND NEW.status NOT IN ('PROCESSED', 'REJECTED') THEN
            RAISE EXCEPTION 'REFUND_INVALID_TRANSITION: APPROVED can only transition to PROCESSED or REJECTED.';
        END IF;
    END IF;

    -- Cumulative total refund cap across all active refunds for this payment
    SELECT COALESCE(SUM(amount), 0.00) INTO v_total_active
    FROM refunds
    WHERE school_id = NEW.school_id
      AND payment_id = NEW.payment_id
      AND status IN ('REQUESTED', 'APPROVED', 'PROCESSED')
      AND id <> COALESCE(NEW.id, '00000000-0000-0000-0000-000000000000'::uuid);

    IF (v_total_active + NEW.amount) > v_pay.total_amount THEN
        RAISE EXCEPTION 'REFUND_EXCEEDS_PAYMENT: cumulative active refunds % + % exceed payment total %.',
            v_total_active, NEW.amount, v_pay.total_amount;
    END IF;

    -- Verify student/invoice ownership & allocation cap for invoice-linked refunds,
    -- OR validate advance ownership & available unused advance balance for advance-only refunds.
    IF NEW.invoice_id IS NOT NULL THEN
        SELECT pa.allocated_amount INTO v_alloc_amount
        FROM payment_allocations pa
        WHERE pa.school_id = NEW.school_id
          AND pa.payment_id = NEW.payment_id
          AND pa.invoice_id = NEW.invoice_id
          AND pa.student_id = NEW.student_id;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'REFUND_ALLOCATION_MISMATCH: invoice % was not part of payment % for student %.',
                NEW.invoice_id, NEW.payment_id, NEW.student_id;
        END IF;

        -- Cumulative invoice-specific refund cap: cannot exceed the allocated amount for this invoice
        SELECT COALESCE(SUM(r.amount), 0.00) INTO v_invoice_refunded
        FROM refunds r
        WHERE r.school_id = NEW.school_id
          AND r.payment_id = NEW.payment_id
          AND r.invoice_id = NEW.invoice_id
          AND r.status IN ('REQUESTED', 'APPROVED', 'PROCESSED')
          AND r.id <> COALESCE(NEW.id, '00000000-0000-0000-0000-000000000000'::uuid);
        IF (v_invoice_refunded + NEW.amount) > v_alloc_amount THEN
            RAISE EXCEPTION 'REFUND_EXCEEDS_INVOICE_ALLOCATION: cumulative refunds % + % for this invoice exceed allocated %.',
                v_invoice_refunded, NEW.amount, v_alloc_amount;
        END IF;
    ELSE
        -- Advance-only refund (invoice_id IS NULL): must target a valid advance-bearing payment & owner
        IF v_pay.advance_amount <= 0 OR v_pay.advance_student_id IS NULL THEN
            RAISE EXCEPTION 'REFUND_NO_ADVANCE_BALANCE: Payment % has no refundable advance amount (advance_amount=%).',
                NEW.payment_id, v_pay.advance_amount;
        END IF;

        IF v_pay.advance_student_id IS DISTINCT FROM NEW.student_id THEN
            RAISE EXCEPTION 'REFUND_ADVANCE_STUDENT_MISMATCH: advance on payment % belongs to student %, not %.',
                NEW.payment_id, v_pay.advance_student_id, NEW.student_id;
        END IF;

        -- Lock child advance credit row consistently after parent payment lock
        SELECT id, student_id, original_amount, utilized_amount, refunded_amount, reversed_amount, status
        INTO v_credit
        FROM student_advance_credits
        WHERE school_id = NEW.school_id
          AND source_payment_id = NEW.payment_id
        FOR UPDATE;

        SELECT COALESCE(SUM(r.amount), 0.00) INTO v_adv_pending_refunds
        FROM refunds r
        WHERE r.school_id = NEW.school_id
          AND r.payment_id = NEW.payment_id
          AND r.invoice_id IS NULL
          AND r.status IN ('REQUESTED', 'APPROVED')
          AND r.id <> COALESCE(NEW.id, '00000000-0000-0000-0000-000000000000'::uuid);

        SELECT COALESCE(SUM(r.amount), 0.00) INTO v_adv_proc_refunds
        FROM refunds r
        WHERE r.school_id = NEW.school_id
          AND r.payment_id = NEW.payment_id
          AND r.invoice_id IS NULL
          AND r.status = 'PROCESSED'
          AND r.id <> COALESCE(NEW.id, '00000000-0000-0000-0000-000000000000'::uuid);

        IF FOUND THEN
            IF v_credit.student_id IS DISTINCT FROM NEW.student_id THEN
                RAISE EXCEPTION 'REFUND_ADVANCE_STUDENT_MISMATCH: advance credit belongs to student %, not %.',
                    v_credit.student_id, NEW.student_id;
            END IF;
            IF v_credit.status = 'REVERSED' THEN
                RAISE EXCEPTION 'REFUND_ADVANCE_REVERSED: advance credit % is REVERSED and cannot be refunded.',
                    v_credit.id;
            END IF;
            -- Use GREATEST(v_credit.refunded_amount, v_adv_proc_refunds) so already PROCESSED refunds
            -- reflected on student_advance_credits.refunded_amount are never double-subtracted.
            v_adv_already_used := v_credit.utilized_amount
                                + v_credit.reversed_amount
                                + GREATEST(v_credit.refunded_amount, v_adv_proc_refunds)
                                + v_adv_pending_refunds;
            v_adv_available := v_credit.original_amount - v_adv_already_used;
        ELSE
            v_adv_active_refunds := v_adv_pending_refunds + v_adv_proc_refunds;
            v_adv_available := v_pay.advance_amount - v_adv_active_refunds;
        END IF;

        IF NEW.amount > v_adv_available THEN
            RAISE EXCEPTION 'REFUND_EXCEEDS_AVAILABLE_ADVANCE: requested advance refund % exceeds remaining refundable advance balance %.',
                NEW.amount, v_adv_available;
        END IF;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_validate_refund_integrity ON refunds;
CREATE TRIGGER trg_validate_refund_integrity
    BEFORE INSERT OR UPDATE ON refunds
    FOR EACH ROW EXECUTE FUNCTION erp_validate_refund_integrity();

-- ============================================================================
-- PART A5c — fee_adjustments: idempotency + rejection metadata + guard trigger
-- ============================================================================

ALTER TABLE fee_adjustments
    ADD COLUMN IF NOT EXISTS idempotency_key   VARCHAR(120),
    ADD COLUMN IF NOT EXISTS rejected_by       UUID,
    ADD COLUMN IF NOT EXISTS rejected_at       TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS rejection_reason  TEXT;

CREATE UNIQUE INDEX IF NOT EXISTS uq_fee_adjustments_school_idemp
    ON fee_adjustments (school_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;

CREATE OR REPLACE FUNCTION erp_validate_fee_adjustment()
RETURNS TRIGGER AS $$
DECLARE
    v_inv RECORD;
BEGIN
    SELECT student_id, school_id, status
    INTO v_inv
    FROM fee_invoices
    WHERE school_id = NEW.school_id AND id = NEW.invoice_id;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'ADJUSTMENT_INVOICE_NOT_FOUND: invoice_id % not found in school %.',
            NEW.invoice_id, NEW.school_id;
    END IF;

    IF v_inv.student_id <> NEW.student_id THEN
        RAISE EXCEPTION 'ADJUSTMENT_STUDENT_MISMATCH: invoice % does not belong to student %.',
            NEW.invoice_id, NEW.student_id;
    END IF;

    IF v_inv.status IN ('DRAFT', 'VOID') THEN
        RAISE EXCEPTION 'ADJUSTMENT_INVALID_INVOICE_STATUS: Cannot adjust a % invoice.',
            v_inv.status;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_validate_fee_adjustment ON fee_adjustments;
CREATE TRIGGER trg_validate_fee_adjustment
    BEFORE INSERT ON fee_adjustments
    FOR EACH ROW EXECUTE FUNCTION erp_validate_fee_adjustment();

-- ============================================================================
-- PART B1 — Extended payment_mode and refund_mode CHECK constraints
-- All modes are manual recording options only. No gateway integration.
-- ONLINE_GATEWAY retained in SQL CHECK for 007 rollback compatibility.
-- New ONLINE_GATEWAY inserts MUST be rejected by the service layer (backend
-- responsibility — cannot be enforced purely in SQL without breaking 007 compat).
-- ============================================================================

ALTER TABLE payments
    DROP CONSTRAINT IF EXISTS payments_payment_mode_check,
    DROP CONSTRAINT IF EXISTS chk_payments_payment_mode;

ALTER TABLE payments
    ADD CONSTRAINT chk_payments_payment_mode
        CHECK (payment_mode IN (
            'CASH', 'UPI', 'CARD', 'BANK_TRANSFER',
            'NEFT', 'RTGS', 'IMPS',
            'CHEQUE', 'OTHER',
            'ONLINE_GATEWAY'   -- legacy compat only; rejected at DB layer for new records (see trigger below)
        ));

-- Reject new ONLINE_GATEWAY inserts and mode-changes at DB layer.
-- Historical rows that already exist with payment_mode = 'ONLINE_GATEWAY' are preserved.
CREATE OR REPLACE FUNCTION erp_reject_new_online_gateway()
RETURNS TRIGGER AS $$
BEGIN
    IF TG_OP = 'INSERT' AND NEW.payment_mode = 'ONLINE_GATEWAY' THEN
        RAISE EXCEPTION 'PAYMENT_MODE_GATEWAY_PROHIBITED: payment_mode ONLINE_GATEWAY is not permitted. '
            'All payment recording is manual. Use CASH, UPI, BANK_TRANSFER, NEFT, RTGS, IMPS, CHEQUE, CARD, or OTHER.';
    END IF;
    IF TG_OP = 'UPDATE'
       AND NEW.payment_mode = 'ONLINE_GATEWAY'
       AND OLD.payment_mode <> 'ONLINE_GATEWAY' THEN
        RAISE EXCEPTION 'PAYMENT_MODE_GATEWAY_PROHIBITED: Cannot change payment_mode to ONLINE_GATEWAY.';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_reject_new_online_gateway ON payments;
CREATE TRIGGER trg_reject_new_online_gateway
    BEFORE INSERT OR UPDATE OF payment_mode ON payments
    FOR EACH ROW EXECUTE FUNCTION erp_reject_new_online_gateway();

ALTER TABLE refunds
    DROP CONSTRAINT IF EXISTS refunds_refund_mode_check,
    DROP CONSTRAINT IF EXISTS chk_refunds_refund_mode;

ALTER TABLE refunds
    ADD CONSTRAINT chk_refunds_refund_mode
        CHECK (refund_mode IN (
            'CASH', 'BANK_TRANSFER',
            'NEFT', 'RTGS', 'IMPS',
            'UPI', 'CHEQUE_REVERSAL',
            'OTHER'
        ));

-- ============================================================================
-- PART B2 — payments: BOUNCED status + cheque lifecycle columns
-- ============================================================================

-- B2a: Add BOUNCED to payments.status CHECK
ALTER TABLE payments
    DROP CONSTRAINT IF EXISTS payments_status_check,
    DROP CONSTRAINT IF EXISTS chk_payments_status;

ALTER TABLE payments
    ADD CONSTRAINT chk_payments_status
        CHECK (status IN (
            'COMPLETED', 'PENDING', 'FAILED',
            'REVERSED', 'REFUNDED', 'PARTIALLY_REFUNDED',
            'BOUNCED'
        ));

-- B2b: Cheque lifecycle columns (all nullable; relevant only for payment_mode = 'CHEQUE')
ALTER TABLE payments
    ADD COLUMN IF NOT EXISTS deposit_date              DATE,
    ADD COLUMN IF NOT EXISTS cleared_date              DATE,
    ADD COLUMN IF NOT EXISTS cleared_at                TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS cleared_by                UUID,
    ADD COLUMN IF NOT EXISTS clearance_idempotency_key VARCHAR(120),
    ADD COLUMN IF NOT EXISTS bounced_date              DATE,
    ADD COLUMN IF NOT EXISTS bounced_at                TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS bounced_by                UUID,
    ADD COLUMN IF NOT EXISTS bounce_reason             TEXT,
    ADD COLUMN IF NOT EXISTS bounce_idempotency_key    VARCHAR(120),
    ADD COLUMN IF NOT EXISTS pending_allocation_plan   JSONB;

CREATE UNIQUE INDEX IF NOT EXISTS uq_payments_clearance_idemp
    ON payments (school_id, clearance_idempotency_key)
    WHERE clearance_idempotency_key IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_payments_bounce_idemp
    ON payments (school_id, bounce_idempotency_key)
    WHERE bounce_idempotency_key IS NOT NULL;

-- B2c: Prevent a reversed payment from also having refunded_amount > 0
ALTER TABLE payments
    DROP CONSTRAINT IF EXISTS chk_payments_refund_reversal_exclusive;

ALTER TABLE payments
    ADD CONSTRAINT chk_payments_refund_reversal_exclusive
        CHECK (
            status <> 'REVERSED'
            OR refunded_amount = 0.00
        );

-- B2d: Guard trigger — prevents confirmed allocations, advance credits, and receipts
-- from being created against PENDING, FAILED, REVERSED, or pre-clearance BOUNCED payments.
-- Post-clearance BOUNCED (cleared_at IS NOT NULL) historical data is preserved.
-- Also prevents payment status changes that would leave confirmed financial records
-- attached to a now-unconfirmed payment state.
CREATE OR REPLACE FUNCTION erp_guard_cheque_state()
RETURNS TRIGGER AS $$
DECLARE
    v_pay                 RECORD;
    v_target_payment_id   UUID;
    v_has_allocations     BIGINT;
    v_has_receipts        BIGINT;
    v_has_advance_credits BIGINT;
BEGIN
    -- ---- Part 1: Guard financial child rows on INSERT ----
    IF TG_OP = 'INSERT' THEN
        IF TG_TABLE_NAME = 'payment_allocations' THEN
            v_target_payment_id := NEW.payment_id;
        ELSIF TG_TABLE_NAME = 'student_advance_credits' THEN
            v_target_payment_id := NEW.source_payment_id;
        ELSIF TG_TABLE_NAME = 'receipts' THEN
            v_target_payment_id := NEW.payment_id;
        ELSE
            RETURN NEW;
        END IF;

        SELECT id, status, cleared_at
        INTO v_pay
        FROM payments
        WHERE id = v_target_payment_id;

        IF NOT FOUND THEN
            RETURN NEW;  -- FK will catch missing payment
        END IF;

        IF v_pay.status = 'PENDING' THEN
            RAISE EXCEPTION 'CHEQUE_STATE_GUARD: Cannot create % for a PENDING payment %. '
                'Cheque must be cleared first.',
                TG_TABLE_NAME, v_target_payment_id;
        END IF;

        IF v_pay.status = 'FAILED' THEN
            RAISE EXCEPTION 'CHEQUE_STATE_GUARD: Cannot create % for a FAILED payment %.',
                TG_TABLE_NAME, v_target_payment_id;
        END IF;

        IF v_pay.status = 'REVERSED' THEN
            RAISE EXCEPTION 'CHEQUE_STATE_GUARD: Cannot create % for a REVERSED payment %.',
                TG_TABLE_NAME, v_target_payment_id;
        END IF;

        IF v_pay.status = 'BOUNCED' AND v_pay.cleared_at IS NULL THEN
            RAISE EXCEPTION 'CHEQUE_STATE_GUARD: Cannot create % for a pre-clearance BOUNCED payment %. '
                'No financial records were confirmed before the bounce.',
                TG_TABLE_NAME, v_target_payment_id;
        END IF;

        RETURN NEW;
    END IF;

    -- ---- Part 2: Enforce explicit payment status transition matrix on UPDATE ----
    -- Allowed transitions:
    --   PENDING            -> COMPLETED | FAILED | BOUNCED (CHEQUE only)
    --   COMPLETED          -> PARTIALLY_REFUNDED | REFUNDED | REVERSED | BOUNCED (CHEQUE only)
    --                         | PENDING | FAILED (only when allocations, receipts, and advance credits are all absent)
    --   PARTIALLY_REFUNDED -> REFUNDED | REVERSED (REVERSED remains blocked by chk_payments_refund_reversal_exclusive
    --                         and erp_prevent_payment_reversal_refund_overlap when refunded_amount > 0 or active refunds exist)
    --   FAILED             -> terminal (no transitions allowed)
    --   BOUNCED            -> terminal (no transitions allowed)
    --   REVERSED           -> terminal (no transitions allowed)
    --   REFUNDED           -> terminal (no transitions allowed)
    IF TG_OP = 'UPDATE' AND TG_TABLE_NAME = 'payments' THEN
        IF NEW.status IS NOT DISTINCT FROM OLD.status THEN
            RETURN NEW;
        END IF;

        IF OLD.status IN ('FAILED', 'BOUNCED', 'REVERSED', 'REFUNDED') THEN
            RAISE EXCEPTION 'PAYMENT_STATUS_TRANSITION_INVALID: Terminal payment status % cannot transition to % (payment %).',
                OLD.status, NEW.status, NEW.id;
        END IF;

        IF OLD.status IN ('COMPLETED', 'PARTIALLY_REFUNDED')
           AND NEW.status IN ('PENDING', 'FAILED') THEN
            SELECT COUNT(*) INTO v_has_allocations
            FROM payment_allocations WHERE payment_id = NEW.id;
            SELECT COUNT(*) INTO v_has_receipts
            FROM receipts WHERE payment_id = NEW.id;
            SELECT COUNT(*) INTO v_has_advance_credits
            FROM student_advance_credits WHERE source_payment_id = NEW.id;
            IF v_has_allocations > 0 OR v_has_receipts > 0 OR v_has_advance_credits > 0 THEN
                RAISE EXCEPTION 'PAYMENT_STATUS_GUARD: Cannot revert payment % from % to % status; '
                    'confirmed allocations, receipts, or advance credits already exist.',
                    NEW.id, OLD.status, NEW.status;
            END IF;
        END IF;

        IF OLD.status = 'PENDING' THEN
            IF NEW.status NOT IN ('COMPLETED', 'FAILED', 'BOUNCED') THEN
                RAISE EXCEPTION 'PAYMENT_STATUS_TRANSITION_INVALID: PENDING payment cannot transition to % (payment %).',
                    NEW.status, NEW.id;
            END IF;
            IF NEW.status = 'BOUNCED' AND NEW.payment_mode <> 'CHEQUE' THEN
                RAISE EXCEPTION 'PAYMENT_STATUS_TRANSITION_INVALID: Only CHEQUE payments can transition to BOUNCED (payment %).',
                    NEW.id;
            END IF;
            RETURN NEW;
        END IF;

        IF OLD.status = 'COMPLETED' THEN
            IF NEW.status IN ('PENDING', 'FAILED') THEN
                SELECT COUNT(*) INTO v_has_allocations
                FROM payment_allocations WHERE payment_id = NEW.id;
                SELECT COUNT(*) INTO v_has_receipts
                FROM receipts WHERE payment_id = NEW.id;
                SELECT COUNT(*) INTO v_has_advance_credits
                FROM student_advance_credits WHERE source_payment_id = NEW.id;
                IF v_has_allocations > 0 OR v_has_receipts > 0 OR v_has_advance_credits > 0 THEN
                    RAISE EXCEPTION 'PAYMENT_STATUS_GUARD: Cannot revert payment % to % status; '
                        'confirmed allocations, receipts, or advance credits already exist.',
                        NEW.id, NEW.status;
                END IF;
                RETURN NEW;
            END IF;

            IF NEW.status = 'BOUNCED' THEN
                IF NEW.payment_mode <> 'CHEQUE' THEN
                    RAISE EXCEPTION 'PAYMENT_STATUS_TRANSITION_INVALID: Only CHEQUE payments can transition to BOUNCED (payment %).',
                        NEW.id;
                END IF;
                RETURN NEW;
            END IF;

            IF NEW.status NOT IN ('PARTIALLY_REFUNDED', 'REFUNDED', 'REVERSED') THEN
                RAISE EXCEPTION 'PAYMENT_STATUS_TRANSITION_INVALID: COMPLETED payment cannot transition to % (payment %).',
                    NEW.status, NEW.id;
            END IF;
            RETURN NEW;
        END IF;

        IF OLD.status = 'PARTIALLY_REFUNDED' THEN
            IF NEW.status NOT IN ('REFUNDED', 'REVERSED') THEN
                RAISE EXCEPTION 'PAYMENT_STATUS_TRANSITION_INVALID: PARTIALLY_REFUNDED payment cannot transition to % (payment %).',
                    NEW.status, NEW.id;
            END IF;
            RETURN NEW;
        END IF;

        RAISE EXCEPTION 'PAYMENT_STATUS_TRANSITION_INVALID: Disallowed payment status transition % -> % (payment %).',
            OLD.status, NEW.status, NEW.id;
    END IF;

    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;

-- Apply cheque state guard on the three child tables (INSERT) and payments (UPDATE)
DROP TRIGGER IF EXISTS trg_guard_cheque_state_alloc ON payment_allocations;
CREATE TRIGGER trg_guard_cheque_state_alloc
    BEFORE INSERT ON payment_allocations
    FOR EACH ROW EXECUTE FUNCTION erp_guard_cheque_state();

DROP TRIGGER IF EXISTS trg_guard_cheque_state_sac ON student_advance_credits;
CREATE TRIGGER trg_guard_cheque_state_sac
    BEFORE INSERT ON student_advance_credits
    FOR EACH ROW EXECUTE FUNCTION erp_guard_cheque_state();

DROP TRIGGER IF EXISTS trg_guard_cheque_state_receipts ON receipts;
CREATE TRIGGER trg_guard_cheque_state_receipts
    BEFORE INSERT ON receipts
    FOR EACH ROW EXECUTE FUNCTION erp_guard_cheque_state();

DROP TRIGGER IF EXISTS trg_guard_payment_status_revert ON payments;
CREATE TRIGGER trg_guard_payment_status_revert
    BEFORE UPDATE OF status ON payments
    FOR EACH ROW EXECUTE FUNCTION erp_guard_cheque_state();

-- AFTER UPDATE trigger runs after CHECK constraints (chk_payments_refund_reversal_exclusive)
-- so payments with active REQUESTED, APPROVED, or PROCESSED refunds cannot be reversed even
-- when payments.refunded_amount has not yet been incremented.
CREATE OR REPLACE FUNCTION erp_prevent_payment_reversal_refund_overlap()
RETURNS TRIGGER AS $$
BEGIN
    IF NEW.status = 'REVERSED' AND OLD.status IS DISTINCT FROM 'REVERSED' THEN
        IF EXISTS (
            SELECT 1
            FROM refunds r
            WHERE r.school_id = NEW.school_id
              AND r.payment_id = NEW.id
              AND r.status IN ('REQUESTED', 'APPROVED', 'PROCESSED')
        ) THEN
            RAISE EXCEPTION 'PAYMENT_REVERSAL_REFUND_OVERLAP: Cannot reverse payment % while REQUESTED, APPROVED, or PROCESSED refunds exist.',
                NEW.id;
        END IF;
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_prevent_payment_reversal_refund_overlap ON payments;
CREATE TRIGGER trg_prevent_payment_reversal_refund_overlap
    AFTER UPDATE OF status ON payments
    FOR EACH ROW EXECUTE FUNCTION erp_prevent_payment_reversal_refund_overlap();

-- B2e: Update erp_verify_payment_allocation_sum() — exempt pre-clearance BOUNCED
-- A PENDING or pre-clearance BOUNCED cheque (cleared_at IS NULL) has zero allocation
-- rows. Post-clearance states enforce sum equality.
CREATE OR REPLACE FUNCTION erp_verify_payment_allocation_sum()
RETURNS TRIGGER AS $$
DECLARE
    v_payment_id UUID;
    v_pay        RECORD;
    v_alloc_sum  NUMERIC(12, 2);
BEGIN
    IF TG_TABLE_NAME = 'payments' THEN
        v_payment_id := NEW.id;
    ELSE
        v_payment_id := COALESCE(NEW.payment_id, OLD.payment_id);
    END IF;

    SELECT id, total_amount, allocated_amount, advance_amount, status, cleared_at
    INTO v_pay
    FROM payments
    WHERE id = v_payment_id;

    IF NOT FOUND THEN
        RETURN NULL;
    END IF;

    -- Exempt statuses with no confirmed allocations
    IF v_pay.status IN ('PENDING', 'FAILED') THEN
        RETURN NULL;
    END IF;

    -- Pre-clearance BOUNCED: allocations were never posted
    IF v_pay.status = 'BOUNCED' AND v_pay.cleared_at IS NULL THEN
        RETURN NULL;
    END IF;

    SELECT COALESCE(SUM(allocated_amount), 0.00)
    INTO v_alloc_sum
    FROM payment_allocations
    WHERE payment_id = v_payment_id;

    IF v_alloc_sum <> v_pay.allocated_amount
       OR (v_alloc_sum + v_pay.advance_amount) <> v_pay.total_amount THEN
        RAISE EXCEPTION
            'Payment % allocation sum mismatch: sum(allocations)=%, '
            'declared_allocated=%, advance=%, total=%',
            v_payment_id, v_alloc_sum,
            v_pay.allocated_amount, v_pay.advance_amount, v_pay.total_amount;
    END IF;

    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

-- Recreate deferred constraint triggers (function body updated above)
DROP TRIGGER IF EXISTS trg_verify_payment_sum_on_alloc ON payment_allocations;
CREATE CONSTRAINT TRIGGER trg_verify_payment_sum_on_alloc
    AFTER INSERT OR UPDATE OR DELETE ON payment_allocations
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION erp_verify_payment_allocation_sum();

DROP TRIGGER IF EXISTS trg_verify_payment_sum_on_payment ON payments;
CREATE CONSTRAINT TRIGGER trg_verify_payment_sum_on_payment
    AFTER INSERT OR UPDATE OF total_amount, allocated_amount, advance_amount, status ON payments
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION erp_verify_payment_allocation_sum();

-- ============================================================================
-- PART B3 — cashier_daily_closings (new immutable table)
-- Records physical CASH reconciliation per cashier per business date.
-- UPI / Card / NEFT / RTGS / IMPS / Bank Transfer / Cheque are stored only in
-- non_cash_summary_snapshot (informational JSONB) and are NEVER added to cash totals.
-- opening_cash_amount is NULL when unknown — COALESCE(opening_cash_amount, 0.00)
-- is used only in the CHECK constraint math expression, NOT as a confirmed zero.
-- Only SUBMITTED -> APPROVED transition is permitted after creation.
-- ============================================================================

INSERT INTO id_entity_types (entity_type, default_prefix_code, default_pad_length, description)
VALUES (
    'CASHIER_CLOSING',
    'CLS',
    6,
    'Cashier Daily Closing ID: {SCHOOL_CODE}-CLS-000001'
)
ON CONFLICT (entity_type) DO NOTHING;

CREATE TABLE IF NOT EXISTS cashier_daily_closings (
    id                           UUID           PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id                    UUID           NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    closing_no                   VARCHAR(40)    NOT NULL,
    cashier_id                   UUID           NOT NULL,
    cashier_role                 VARCHAR(30)    NOT NULL
                                     CHECK (cashier_role IN ('CASHIER', 'TEACHER_ADMIN')),
    cashier_code                 VARCHAR(40),
    business_date                DATE           NOT NULL,
    -- NULL means opening cash was not tracked. Never fabricated as zero.
    -- When NULL, expected_closing_cash and difference_amount must also be NULL.
    opening_cash_amount          NUMERIC(12, 2) CHECK (opening_cash_amount IS NULL OR opening_cash_amount >= 0),
    confirmed_cash_collections   NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (confirmed_cash_collections >= 0),
    cash_refunds_outflow         NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (cash_refunds_outflow >= 0),
    authorized_cash_corrections  NUMERIC(12, 2) NOT NULL DEFAULT 0.00,
    correction_reason            TEXT,
    correction_authorized_by     UUID,
    -- NULL when opening_cash_amount is NULL; computed otherwise.
    -- Do NOT use COALESCE to treat unknown opening as zero.
    expected_closing_cash        NUMERIC(12, 2),
    actual_counted_cash          NUMERIC(12, 2) NOT NULL CHECK (actual_counted_cash >= 0),
    -- NULL when expected_closing_cash is NULL
    difference_amount            NUMERIC(12, 2),
    -- Informational non-cash breakdown. NEVER added to cash totals.
    non_cash_summary_snapshot    JSONB          NOT NULL DEFAULT '{}'::jsonb,
    status                       VARCHAR(20)    NOT NULL DEFAULT 'SUBMITTED'
                                     CHECK (status IN ('SUBMITTED', 'APPROVED')),
    closing_remarks              TEXT,
    closed_at                    TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    approved_by                  UUID,
    approved_at                  TIMESTAMPTZ,
    approval_remarks             TEXT,
    idempotency_key              VARCHAR(120),
    created_at                   TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at                   TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    -- Math constraints: only enforced when opening cash is known
    CONSTRAINT chk_cdc_null_consistency CHECK (
        (opening_cash_amount IS NULL AND expected_closing_cash IS NULL AND difference_amount IS NULL)
        OR
        (opening_cash_amount IS NOT NULL AND expected_closing_cash IS NOT NULL AND difference_amount IS NOT NULL)
    ),
    CONSTRAINT chk_cdc_expected_math CHECK (
        expected_closing_cash IS NULL
        OR expected_closing_cash = opening_cash_amount
                                 + confirmed_cash_collections
                                 - cash_refunds_outflow
                                 + authorized_cash_corrections
    ),
    CONSTRAINT chk_cdc_diff_math CHECK (
        difference_amount IS NULL
        OR difference_amount = actual_counted_cash - expected_closing_cash
    ),
    CONSTRAINT chk_cdc_correction_auth CHECK (
        authorized_cash_corrections = 0.00
        OR (
            correction_reason IS NOT NULL
            AND btrim(correction_reason) <> ''
            AND correction_authorized_by IS NOT NULL
        )
    ),
    CONSTRAINT uq_cdc_school_id UNIQUE (school_id, id),
    CONSTRAINT uq_cdc_school_no UNIQUE (school_id, closing_no),
    CONSTRAINT uq_cdc_school_cashier_date UNIQUE (school_id, cashier_id, business_date)
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_cdc_school_idemp
    ON cashier_daily_closings (school_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_cdc_school_date
    ON cashier_daily_closings (school_id, business_date DESC);

CREATE INDEX IF NOT EXISTS idx_cdc_school_cashier
    ON cashier_daily_closings (school_id, cashier_id, business_date DESC);

CREATE OR REPLACE FUNCTION erp_protect_cashier_daily_closing()
RETURNS TRIGGER AS $$
DECLARE
    v_actor    RECORD;
    v_approver RECORD;
    v_corr_auth RECORD;
BEGIN
    -- Validate new closings on INSERT
    IF TG_OP = 'INSERT' THEN
        IF NEW.closing_no IS NULL OR btrim(NEW.closing_no) = '' THEN
            RAISE EXCEPTION 'CASHIER_CLOSING_NO_REQUIRED: closing_no must be set.';
        END IF;
        IF NEW.cashier_id IS NULL THEN
            RAISE EXCEPTION 'CASHIER_CLOSING_ACTOR_REQUIRED: cashier_id must be set.';
        END IF;

        -- Enforce initial workflow state: never allow direct APPROVED insertion
        IF NEW.status IS DISTINCT FROM 'SUBMITTED' THEN
            RAISE EXCEPTION 'CASHIER_CLOSING_INVALID_INITIAL_STATUS: New closing % must be inserted with status SUBMITTED (got %).',
                NEW.closing_no, NEW.status;
        END IF;
        IF NEW.approved_by IS NOT NULL THEN
            RAISE EXCEPTION 'CASHIER_CLOSING_APPROVER_FORBIDDEN_ON_INSERT: approved_by must be NULL on initial INSERT (closing %).',
                NEW.closing_no;
        END IF;
        IF NEW.approved_at IS NOT NULL THEN
            RAISE EXCEPTION 'CASHIER_CLOSING_APPROVED_AT_FORBIDDEN_ON_INSERT: approved_at must be NULL on initial INSERT (closing %).',
                NEW.closing_no;
        END IF;

        -- Let table FK / NOT NULL reject NULL or nonexistent school_id directly
        IF NEW.school_id IS NULL OR NOT EXISTS (SELECT 1 FROM school_registry WHERE id = NEW.school_id) THEN
            RETURN NEW;
        END IF;

        -- Validate cashier actor exists in the same school, has matching active role
        IF NEW.cashier_role = 'CASHIER' THEN
            SELECT id, school_id, role, status
            INTO v_actor
            FROM erp_users
            WHERE id = NEW.cashier_id;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'CASHIER_CLOSING_ACTOR_NOT_FOUND: cashier_id % not found in erp_users.', NEW.cashier_id;
            END IF;
            IF v_actor.school_id IS DISTINCT FROM NEW.school_id THEN
                RAISE EXCEPTION 'CASHIER_CLOSING_CROSS_SCHOOL_ACTOR: cashier_id % belongs to a different school.', NEW.cashier_id;
            END IF;
            IF v_actor.role <> 'CASHIER' THEN
                RAISE EXCEPTION 'CASHIER_CLOSING_ACTOR_ROLE_MISMATCH: erp_user % has role %, expected CASHIER.',
                    NEW.cashier_id, v_actor.role;
            END IF;
            IF v_actor.status <> 'active' THEN
                RAISE EXCEPTION 'CASHIER_CLOSING_ACTOR_INACTIVE: cashier_id % is not active (status=%).',
                    NEW.cashier_id, v_actor.status;
            END IF;
        ELSIF NEW.cashier_role = 'TEACHER_ADMIN' THEN
            SELECT id, school_id, role, status
            INTO v_actor
            FROM staff_registry
            WHERE id = NEW.cashier_id;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'CASHIER_CLOSING_ACTOR_NOT_FOUND: teacher-admin cashier_id % not found in staff_registry.', NEW.cashier_id;
            END IF;
            IF v_actor.school_id IS DISTINCT FROM NEW.school_id THEN
                RAISE EXCEPTION 'CASHIER_CLOSING_CROSS_SCHOOL_ACTOR: cashier_id % belongs to a different school.', NEW.cashier_id;
            END IF;
            IF v_actor.role <> 'TEACHER_ADMIN' THEN
                RAISE EXCEPTION 'CASHIER_CLOSING_ACTOR_ROLE_MISMATCH: staff % has role %, expected TEACHER_ADMIN.',
                    NEW.cashier_id, v_actor.role;
            END IF;
            IF v_actor.status <> 'active' THEN
                RAISE EXCEPTION 'CASHIER_CLOSING_ACTOR_INACTIVE: cashier_id % is not active (status=%).',
                    NEW.cashier_id, v_actor.status;
            END IF;
        ELSE
            RAISE EXCEPTION 'CASHIER_CLOSING_INVALID_ROLE: Unsupported cashier_role %.', NEW.cashier_role;
        END IF;

        -- Validate correction_authorized_by when supplied
        IF NEW.correction_authorized_by IS NOT NULL THEN
            SELECT id, school_id, role, status INTO v_corr_auth
            FROM staff_registry WHERE id = NEW.correction_authorized_by;
            IF NOT FOUND THEN
                SELECT id, school_id, role, status INTO v_corr_auth
                FROM erp_users WHERE id = NEW.correction_authorized_by;
            END IF;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'CASHIER_CLOSING_CORRECTION_AUTH_NOT_FOUND: correction_authorized_by % not found.',
                    NEW.correction_authorized_by;
            END IF;
            IF v_corr_auth.school_id IS DISTINCT FROM NEW.school_id THEN
                RAISE EXCEPTION 'CASHIER_CLOSING_CORRECTION_AUTH_CROSS_SCHOOL: correction_authorized_by % belongs to a different school.',
                    NEW.correction_authorized_by;
            END IF;
            IF v_corr_auth.status <> 'active' OR v_corr_auth.role NOT IN ('TEACHER_ADMIN', 'ACCOUNTANT') THEN
                RAISE EXCEPTION 'CASHIER_CLOSING_CORRECTION_AUTH_UNAUTHORIZED: correction_authorized_by % must be an active TEACHER_ADMIN or ACCOUNTANT.',
                    NEW.correction_authorized_by;
            END IF;
        END IF;

        -- Consistency: NULL opening requires NULL expected and difference
        IF NEW.opening_cash_amount IS NULL AND NEW.expected_closing_cash IS NOT NULL THEN
            RAISE EXCEPTION 'CASHIER_CLOSING_NULL_INCONSISTENCY: expected_closing_cash must be NULL when opening_cash_amount is NULL.';
        END IF;
        IF NEW.opening_cash_amount IS NULL AND NEW.difference_amount IS NOT NULL THEN
            RAISE EXCEPTION 'CASHIER_CLOSING_NULL_INCONSISTENCY: difference_amount must be NULL when opening_cash_amount is NULL.';
        END IF;
        -- Known opening: expected and difference must both be provided
        IF NEW.opening_cash_amount IS NOT NULL AND NEW.expected_closing_cash IS NULL THEN
            RAISE EXCEPTION 'CASHIER_CLOSING_EXPECTED_REQUIRED: expected_closing_cash must be provided when opening_cash_amount is known.';
        END IF;
        IF NEW.opening_cash_amount IS NOT NULL AND NEW.difference_amount IS NULL THEN
            RAISE EXCEPTION 'CASHIER_CLOSING_DIFFERENCE_REQUIRED: difference_amount must be provided when opening_cash_amount is known.';
        END IF;
        RETURN NEW;
    END IF;

    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'CASHIER_CLOSING_DELETE_PROHIBITED: Closing % is an immutable record.',
            OLD.closing_no;
    END IF;

    IF TG_OP = 'UPDATE' THEN

        -- Block all updates once APPROVED (full immutability after approval)
        IF OLD.status = 'APPROVED' THEN
            RAISE EXCEPTION 'CASHIER_CLOSING_APPROVED_IMMUTABLE: Approved closing % cannot be modified.',
                OLD.closing_no;
        END IF;

        -- Block mutation of all financial, identity, and date fields
        IF NEW.closing_no IS DISTINCT FROM OLD.closing_no
           OR NEW.school_id IS DISTINCT FROM OLD.school_id
           OR NEW.cashier_id IS DISTINCT FROM OLD.cashier_id
           OR NEW.cashier_role IS DISTINCT FROM OLD.cashier_role
           OR NEW.business_date IS DISTINCT FROM OLD.business_date
           OR NEW.opening_cash_amount IS DISTINCT FROM OLD.opening_cash_amount
           OR NEW.confirmed_cash_collections IS DISTINCT FROM OLD.confirmed_cash_collections
           OR NEW.cash_refunds_outflow IS DISTINCT FROM OLD.cash_refunds_outflow
           OR NEW.authorized_cash_corrections IS DISTINCT FROM OLD.authorized_cash_corrections
           OR NEW.correction_reason IS DISTINCT FROM OLD.correction_reason
           OR NEW.correction_authorized_by IS DISTINCT FROM OLD.correction_authorized_by
           OR NEW.expected_closing_cash IS DISTINCT FROM OLD.expected_closing_cash
           OR NEW.actual_counted_cash IS DISTINCT FROM OLD.actual_counted_cash
           OR NEW.difference_amount IS DISTINCT FROM OLD.difference_amount
           OR NEW.closed_at IS DISTINCT FROM OLD.closed_at
           OR NEW.non_cash_summary_snapshot IS DISTINCT FROM OLD.non_cash_summary_snapshot THEN
            RAISE EXCEPTION 'CASHIER_CLOSING_FIELD_IMMUTABLE: Financial fields in closing % cannot be modified.',
                OLD.closing_no;
        END IF;

        -- Only SUBMITTED -> APPROVED is permitted
        IF NEW.status IS DISTINCT FROM OLD.status THEN
            IF NOT (OLD.status = 'SUBMITTED' AND NEW.status = 'APPROVED') THEN
                RAISE EXCEPTION 'CASHIER_CLOSING_STATUS_INVALID: Only SUBMITTED -> APPROVED is permitted (closing %).',
                    OLD.closing_no;
            END IF;
            IF NEW.approved_by IS NULL THEN
                RAISE EXCEPTION 'CASHIER_CLOSING_APPROVER_REQUIRED: approved_by must be set when approving closing %.',
                    OLD.closing_no;
            END IF;
            IF NEW.approved_at IS NULL THEN
                RAISE EXCEPTION 'CASHIER_CLOSING_APPROVED_AT_REQUIRED: approved_at must be set when approving closing %.',
                    OLD.closing_no;
            END IF;
            IF NEW.approved_by = OLD.cashier_id THEN
                RAISE EXCEPTION 'CASHIER_CLOSING_SELF_APPROVAL_PROHIBITED: Actor % cannot approve their own closing %.',
                    NEW.approved_by, OLD.closing_no;
            END IF;

            -- Validate approver belongs to the same school, is active, and holds TEACHER_ADMIN or ACCOUNTANT role
            SELECT id, school_id, role, status INTO v_approver
            FROM staff_registry WHERE id = NEW.approved_by;
            IF NOT FOUND THEN
                SELECT id, school_id, role, status INTO v_approver
                FROM erp_users WHERE id = NEW.approved_by;
            END IF;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'CASHIER_CLOSING_APPROVER_NOT_FOUND: approved_by % not found in staff_registry or erp_users.',
                    NEW.approved_by;
            END IF;
            IF v_approver.school_id IS DISTINCT FROM NEW.school_id THEN
                RAISE EXCEPTION 'CASHIER_CLOSING_APPROVER_CROSS_SCHOOL: approved_by % belongs to a different school.',
                    NEW.approved_by;
            END IF;
            IF v_approver.status <> 'active' THEN
                RAISE EXCEPTION 'CASHIER_CLOSING_APPROVER_INACTIVE: approved_by % is not active (status=%).',
                    NEW.approved_by, v_approver.status;
            END IF;
            IF v_approver.role NOT IN ('TEACHER_ADMIN', 'ACCOUNTANT') THEN
                RAISE EXCEPTION 'CASHIER_CLOSING_APPROVER_UNAUTHORIZED: Actor % with role % cannot approve closing %.',
                    NEW.approved_by, v_approver.role, OLD.closing_no;
            END IF;
        END IF;

    END IF;

    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_protect_cashier_daily_closing ON cashier_daily_closings;
CREATE TRIGGER trg_protect_cashier_daily_closing
    BEFORE INSERT OR UPDATE OR DELETE ON cashier_daily_closings
    FOR EACH ROW EXECUTE FUNCTION erp_protect_cashier_daily_closing();

DROP TRIGGER IF EXISTS trg_cashier_daily_closings_updated_at ON cashier_daily_closings;
CREATE TRIGGER trg_cashier_daily_closings_updated_at
    BEFORE UPDATE ON cashier_daily_closings
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- Migration tracking is managed exclusively by MigrationManager via
-- erp_schema_migrations. No INSERT here.
-- ============================================================================
