-- ============================================================================
-- ERP Database Migration 007: Payments, Family Allocations, Receipts, Refunds,
--                             Adjustments & Idempotency Keys
-- Target Database: erp_db (Configured via ERP_DATABASE_URL)
-- Depends on: 001_core.sql, 003_files.sql, 005_students.sql, 006_billing.sql
-- ============================================================================

-- ============================================================================
-- 1. payment_idempotency_keys (Prevents duplicate payment submission on retry)
-- ============================================================================

CREATE TABLE IF NOT EXISTS payment_idempotency_keys (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id        UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    idempotency_key  VARCHAR(120) NOT NULL,
    request_hash     VARCHAR(64)  NOT NULL,
    payment_id       UUID,
    response_status  INTEGER,
    response_body    JSONB,
    expires_at       TIMESTAMPTZ  NOT NULL,
    created_at       TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at       TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_payment_idemp_school_key UNIQUE (school_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS idx_payment_idemp_expires
    ON payment_idempotency_keys (expires_at);

DROP TRIGGER IF EXISTS trg_payment_idempotency_keys_updated_at ON payment_idempotency_keys;
CREATE TRIGGER trg_payment_idempotency_keys_updated_at
    BEFORE UPDATE ON payment_idempotency_keys
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 2. payments (Generated ID: {SCHOOL_CODE}-PAY-000001; supports Family Payment)
-- ============================================================================

CREATE TABLE IF NOT EXISTS payments (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id           UUID           NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    payment_no          VARCHAR(40)    NOT NULL UNIQUE, -- {SCHOOL_CODE}-PAY-000001
    payer_guardian_id   UUID,                           -- Set for family/guardian payments
    primary_student_id  UUID,                           -- Optional convenience link for single-student payment
    advance_student_id  UUID,                           -- Required when advance_amount > 0 (credited to student_fee_ledger)
    is_family_payment   BOOLEAN        NOT NULL DEFAULT FALSE,
    total_amount        NUMERIC(12, 2) NOT NULL CHECK (total_amount > 0),
    allocated_amount    NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (allocated_amount >= 0),
    advance_amount      NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (advance_amount >= 0),
    payment_mode        VARCHAR(30)    NOT NULL
                            CHECK (payment_mode IN ('CASH', 'UPI', 'CARD', 'BANK_TRANSFER', 'CHEQUE', 'ONLINE_GATEWAY')),
    instrument_ref      VARCHAR(100),                   -- UPI UTR / cheque no / txn ref
    instrument_date     DATE,
    bank_name           VARCHAR(100),
    status              VARCHAR(25)    NOT NULL DEFAULT 'COMPLETED'
                            CHECK (status IN ('COMPLETED', 'PENDING', 'FAILED', 'REVERSED', 'REFUNDED', 'PARTIALLY_REFUNDED')),
    idempotency_key     VARCHAR(120),
    collected_by        UUID           NOT NULL,        -- Cashier (erp_users.id) or Teacher Admin (staff_registry.id)
    collected_by_role   VARCHAR(30)    NOT NULL,
    paid_at             TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    remarks             TEXT,
    created_at          TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at          TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_payments_amount_split CHECK (allocated_amount + advance_amount = total_amount),
    CONSTRAINT chk_payments_advance_student CHECK (advance_amount = 0 OR advance_student_id IS NOT NULL),
    CONSTRAINT uq_payments_school_id UNIQUE (school_id, id),
    CONSTRAINT uq_payments_school_no UNIQUE (school_id, payment_no),
    CONSTRAINT uq_payments_school_idemp UNIQUE (school_id, idempotency_key),
    CONSTRAINT fk_payments_guardian
        FOREIGN KEY (school_id, payer_guardian_id) REFERENCES guardians(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_payments_student
        FOREIGN KEY (school_id, primary_student_id) REFERENCES students(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_payments_advance_student
        FOREIGN KEY (school_id, advance_student_id) REFERENCES students(school_id, id) ON DELETE RESTRICT
);

COMMENT ON TABLE payments IS
    'Parent/student fee payment header. Supports single-student or multi-sibling family payments allocated via payment_allocations.';

CREATE INDEX IF NOT EXISTS idx_payments_school_paid_at
    ON payments (school_id, paid_at DESC);
CREATE INDEX IF NOT EXISTS idx_payments_school_collector
    ON payments (school_id, collected_by, paid_at DESC);
CREATE INDEX IF NOT EXISTS idx_payments_school_guardian
    ON payments (school_id, payer_guardian_id);

DROP TRIGGER IF EXISTS trg_payments_updated_at ON payments;
CREATE TRIGGER trg_payments_updated_at
    BEFORE UPDATE ON payments
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 3. payment_allocations (1 Payment -> N Students/Invoices; Append-Only)
-- ============================================================================

CREATE TABLE IF NOT EXISTS payment_allocations (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id         UUID           NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    payment_id        UUID           NOT NULL,
    student_id        UUID           NOT NULL,
    invoice_id        UUID           NOT NULL,
    allocated_amount  NUMERIC(12, 2) NOT NULL CHECK (allocated_amount > 0),
    created_at        TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_payment_alloc_school_id UNIQUE (school_id, id),
    CONSTRAINT uq_payment_alloc_pair UNIQUE (school_id, payment_id, invoice_id),
    CONSTRAINT fk_pa_payment
        FOREIGN KEY (school_id, payment_id) REFERENCES payments(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_pa_student
        FOREIGN KEY (school_id, student_id) REFERENCES students(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_pa_invoice
        FOREIGN KEY (school_id, invoice_id) REFERENCES fee_invoices(school_id, id) ON DELETE RESTRICT
);

COMMENT ON TABLE payment_allocations IS
    'Splits one payment across one or more students and invoices (supports sibling/family payments). Append-only.';

CREATE INDEX IF NOT EXISTS idx_payment_alloc_student
    ON payment_allocations (school_id, student_id);
CREATE INDEX IF NOT EXISTS idx_payment_alloc_invoice
    ON payment_allocations (school_id, invoice_id);

DROP TRIGGER IF EXISTS trg_payment_allocations_immutable ON payment_allocations;
CREATE TRIGGER trg_payment_allocations_immutable
    BEFORE UPDATE OR DELETE ON payment_allocations
    FOR EACH ROW EXECUTE FUNCTION erp_prevent_ledger_mutation();

-- ============================================================================
-- 3b. Deferred Constraint Trigger: Strict Allocation + Advance Sum Match
--     Ensures SUM(payment_allocations.allocated_amount) == payments.allocated_amount
--     and SUM(allocations) + advance_amount == payments.total_amount at COMMIT.
-- ============================================================================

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

    SELECT id, total_amount, allocated_amount, advance_amount, status
    INTO v_pay
    FROM payments
    WHERE id = v_payment_id;

    IF NOT FOUND OR v_pay.status IN ('PENDING', 'FAILED') THEN
        RETURN NULL;
    END IF;

    SELECT COALESCE(SUM(allocated_amount), 0.00)
    INTO v_alloc_sum
    FROM payment_allocations
    WHERE payment_id = v_payment_id;

    IF v_alloc_sum <> v_pay.allocated_amount
       OR (v_alloc_sum + v_pay.advance_amount) <> v_pay.total_amount THEN
        RAISE EXCEPTION
            'Payment % allocation sum mismatch: sum(allocations)=%, declared_allocated=%, advance=%, total=%',
            v_payment_id, v_alloc_sum, v_pay.allocated_amount, v_pay.advance_amount, v_pay.total_amount;
    END IF;

    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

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
-- 4. receipts (1 Consolidated Receipt per Payment: {SCHOOL_CODE}-RCP-000001)
-- ============================================================================

CREATE TABLE IF NOT EXISTS receipts (
    id                   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id            UUID           NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    receipt_no           VARCHAR(40)    NOT NULL UNIQUE, -- {SCHOOL_CODE}-RCP-000001
    payment_id           UUID           NOT NULL,
    payer_name           VARCHAR(150)   NOT NULL,
    total_amount         NUMERIC(12, 2) NOT NULL CHECK (total_amount > 0),
    allocation_snapshot  JSONB          NOT NULL DEFAULT '[]'::jsonb,
    pdf_file_id          UUID,
    status               VARCHAR(20)    NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'VOID')),
    void_reason          TEXT,
    voided_by            UUID,
    voided_at            TIMESTAMPTZ,
    issued_by            UUID           NOT NULL,
    issued_at            TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_at           TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at           TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_receipts_school_id UNIQUE (school_id, id),
    CONSTRAINT uq_receipts_school_no UNIQUE (school_id, receipt_no),
    CONSTRAINT uq_receipts_one_per_payment UNIQUE (school_id, payment_id),
    CONSTRAINT fk_receipts_payment
        FOREIGN KEY (school_id, payment_id) REFERENCES payments(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_receipts_pdf_file
        FOREIGN KEY (school_id, pdf_file_id) REFERENCES files(school_id, id) ON DELETE SET NULL
);

COMMENT ON TABLE receipts IS
    'One consolidated receipt per payment (including multi-student family payments).';

CREATE INDEX IF NOT EXISTS idx_receipts_school_issued
    ON receipts (school_id, issued_at DESC);

DROP TRIGGER IF EXISTS trg_receipts_updated_at ON receipts;
CREATE TRIGGER trg_receipts_updated_at
    BEFORE UPDATE ON receipts
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 5. refunds
-- ============================================================================

CREATE TABLE IF NOT EXISTS refunds (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id     UUID           NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    refund_no     VARCHAR(40)    NOT NULL UNIQUE,
    payment_id    UUID           NOT NULL,
    student_id    UUID           NOT NULL,
    invoice_id    UUID,
    amount        NUMERIC(12, 2) NOT NULL CHECK (amount > 0),
    refund_mode   VARCHAR(30)    NOT NULL CHECK (refund_mode IN ('CASH', 'BANK_TRANSFER', 'UPI', 'CHEQUE_REVERSAL')),
    reference_no  VARCHAR(100),
    reason        TEXT           NOT NULL,
    status        VARCHAR(20)    NOT NULL DEFAULT 'REQUESTED'
                      CHECK (status IN ('REQUESTED', 'APPROVED', 'PROCESSED', 'REJECTED')),
    requested_by  UUID           NOT NULL,
    approved_by   UUID,
    processed_at  TIMESTAMPTZ,
    created_at    TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at    TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_refunds_school_no UNIQUE (school_id, refund_no),
    CONSTRAINT fk_refunds_payment
        FOREIGN KEY (school_id, payment_id) REFERENCES payments(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_refunds_student
        FOREIGN KEY (school_id, student_id) REFERENCES students(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_refunds_invoice
        FOREIGN KEY (school_id, invoice_id) REFERENCES fee_invoices(school_id, id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_refunds_school_status
    ON refunds (school_id, status);

DROP TRIGGER IF EXISTS trg_refunds_updated_at ON refunds;
CREATE TRIGGER trg_refunds_updated_at
    BEFORE UPDATE ON refunds
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 6. fee_adjustments (Waivers, post-invoice discounts, write-offs, late fines)
-- ============================================================================

CREATE TABLE IF NOT EXISTS fee_adjustments (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id        UUID           NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    adjustment_no    VARCHAR(40)    NOT NULL UNIQUE,
    student_id       UUID           NOT NULL,
    invoice_id       UUID           NOT NULL,
    adjustment_type  VARCHAR(30)    NOT NULL
                         CHECK (adjustment_type IN ('WAIVER', 'DISCOUNT', 'CREDIT_NOTE', 'FINE_ADDITION', 'WRITE_OFF')),
    direction        VARCHAR(10)    NOT NULL CHECK (direction IN ('DEBIT', 'CREDIT')),
    amount           NUMERIC(12, 2) NOT NULL CHECK (amount > 0),
    reason           TEXT           NOT NULL,
    status           VARCHAR(20)    NOT NULL DEFAULT 'PENDING'
                         CHECK (status IN ('PENDING', 'APPROVED', 'APPLIED', 'REJECTED')),
    created_by       UUID           NOT NULL,
    approved_by      UUID,
    applied_at       TIMESTAMPTZ,
    created_at       TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at       TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_fee_adjustments_school_no UNIQUE (school_id, adjustment_no),
    CONSTRAINT fk_fa_student
        FOREIGN KEY (school_id, student_id) REFERENCES students(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_fa_invoice
        FOREIGN KEY (school_id, invoice_id) REFERENCES fee_invoices(school_id, id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_fee_adjustments_school_invoice
    ON fee_adjustments (school_id, invoice_id, status);

DROP TRIGGER IF EXISTS trg_fee_adjustments_updated_at ON fee_adjustments;
CREATE TRIGGER trg_fee_adjustments_updated_at
    BEFORE UPDATE ON fee_adjustments
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

