-- ============================================================================
-- ERP Database Migration 006: Fee Heads, Structures, Invoices & Append-Only Ledger
-- Target Database: erp_db (Configured via ERP_DATABASE_URL)
-- Depends on: 001_core.sql, 004_academics.sql, 005_students.sql
-- ============================================================================

-- ============================================================================
-- 1. Append-Only Immutability Trigger Function (Blocks UPDATE & DELETE)
-- ============================================================================

CREATE OR REPLACE FUNCTION erp_prevent_ledger_mutation()
RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION 'Append-only ledger table "%" cannot be modified (% is forbidden). Post a reversal or adjustment entry instead.',
        TG_TABLE_NAME, TG_OP;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION erp_prevent_ledger_mutation() IS
    'Enforces strict append-only immutability on financial ledger tables (blocks UPDATE and DELETE).';

-- ============================================================================
-- 2. fee_heads
-- ============================================================================

CREATE TABLE IF NOT EXISTS fee_heads (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id   UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    head_code   VARCHAR(40)  NOT NULL,
    name        VARCHAR(100) NOT NULL,
    category    VARCHAR(30)  NOT NULL DEFAULT 'TUITION'
                    CHECK (category IN ('TUITION', 'ADMISSION', 'EXAM', 'TRANSPORT', 'LAB', 'LIBRARY', 'ANNUAL', 'OTHER')),
    frequency   VARCHAR(20)  NOT NULL DEFAULT 'MONTHLY'
                    CHECK (frequency IN ('MONTHLY', 'QUARTERLY', 'HALF_YEARLY', 'ANNUAL', 'ONE_TIME')),
    is_optional BOOLEAN      NOT NULL DEFAULT FALSE,
    is_active   BOOLEAN      NOT NULL DEFAULT TRUE,
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at  TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_fee_heads_school_id UNIQUE (school_id, id),
    CONSTRAINT uq_fee_heads_school_code UNIQUE (school_id, head_code),
    CONSTRAINT uq_fee_heads_school_name UNIQUE (school_id, name)
);

CREATE INDEX IF NOT EXISTS idx_fee_heads_school_active
    ON fee_heads (school_id, is_active);

DROP TRIGGER IF EXISTS trg_fee_heads_updated_at ON fee_heads;
CREATE TRIGGER trg_fee_heads_updated_at
    BEFORE UPDATE ON fee_heads
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 3. fee_structures
-- ============================================================================

CREATE TABLE IF NOT EXISTS fee_structures (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id         UUID           NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    academic_year_id  UUID           NOT NULL,
    class_id          UUID           NOT NULL,
    fee_head_id       UUID           NOT NULL,
    amount            NUMERIC(12, 2) NOT NULL CHECK (amount >= 0),
    due_day           SMALLINT       CHECK (due_day IS NULL OR (due_day BETWEEN 1 AND 31)),
    late_fee_per_day  NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (late_fee_per_day >= 0),
    is_active         BOOLEAN        NOT NULL DEFAULT TRUE,
    created_at        TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_fee_structures_school_id UNIQUE (school_id, id),
    CONSTRAINT uq_fee_structures_unique UNIQUE (school_id, academic_year_id, class_id, fee_head_id),
    CONSTRAINT fk_fs_year
        FOREIGN KEY (school_id, academic_year_id) REFERENCES academic_years(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_fs_class
        FOREIGN KEY (school_id, class_id) REFERENCES classes(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_fs_head
        FOREIGN KEY (school_id, fee_head_id) REFERENCES fee_heads(school_id, id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_fee_structures_lookup
    ON fee_structures (school_id, academic_year_id, class_id, is_active);

DROP TRIGGER IF EXISTS trg_fee_structures_updated_at ON fee_structures;
CREATE TRIGGER trg_fee_structures_updated_at
    BEFORE UPDATE ON fee_structures
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 4. student_fee_discounts
-- ============================================================================

CREATE TABLE IF NOT EXISTS student_fee_discounts (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id         UUID           NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    student_id        UUID           NOT NULL,
    academic_year_id  UUID           NOT NULL,
    fee_head_id       UUID,                             -- NULL means applies across all fee heads
    discount_type     VARCHAR(20)    NOT NULL CHECK (discount_type IN ('PERCENTAGE', 'FIXED')),
    discount_value    NUMERIC(12, 2) NOT NULL CHECK (discount_value >= 0),
    reason            TEXT           NOT NULL,
    approved_by       UUID           NOT NULL,
    is_active         BOOLEAN        NOT NULL DEFAULT TRUE,
    created_at        TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_discount_pct CHECK (discount_type <> 'PERCENTAGE' OR discount_value <= 100),
    CONSTRAINT fk_sfd_student
        FOREIGN KEY (school_id, student_id) REFERENCES students(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_sfd_year
        FOREIGN KEY (school_id, academic_year_id) REFERENCES academic_years(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_sfd_head
        FOREIGN KEY (school_id, fee_head_id) REFERENCES fee_heads(school_id, id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_student_fee_discounts_student
    ON student_fee_discounts (school_id, student_id, academic_year_id, is_active);

DROP TRIGGER IF EXISTS trg_student_fee_discounts_updated_at ON student_fee_discounts;
CREATE TRIGGER trg_student_fee_discounts_updated_at
    BEFORE UPDATE ON student_fee_discounts
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 5. fee_invoices (Generated ID: {SCHOOL_CODE}-INV-000001)
-- ============================================================================

CREATE TABLE IF NOT EXISTS fee_invoices (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id         UUID           NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    invoice_no        VARCHAR(40)    NOT NULL UNIQUE,   -- {SCHOOL_CODE}-INV-000001
    student_id        UUID           NOT NULL,
    academic_year_id  UUID           NOT NULL,
    enrollment_id     UUID,
    billing_period    VARCHAR(30)    NOT NULL,          -- e.g. 2026-12, Q3-2026, ANNUAL-2026
    issue_date        DATE           NOT NULL DEFAULT CURRENT_DATE,
    due_date          DATE           NOT NULL,
    subtotal_amount   NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (subtotal_amount >= 0),
    discount_amount   NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (discount_amount >= 0),
    fine_amount       NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (fine_amount >= 0),
    total_amount      NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (total_amount >= 0),
    paid_amount       NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (paid_amount >= 0),
    adjusted_amount   NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (adjusted_amount >= 0),
    status            VARCHAR(20)    NOT NULL DEFAULT 'ISSUED'
                          CHECK (status IN ('DRAFT', 'ISSUED', 'PARTIAL', 'PAID', 'OVERDUE', 'VOID')),
    notes             TEXT,
    created_by        UUID           NOT NULL,
    created_at        TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_invoice_dates CHECK (due_date >= issue_date),
    CONSTRAINT chk_invoice_paid_cap CHECK (paid_amount + adjusted_amount <= total_amount),
    CONSTRAINT uq_fee_invoices_school_id UNIQUE (school_id, id),
    CONSTRAINT uq_fee_invoices_school_no UNIQUE (school_id, invoice_no),
    CONSTRAINT fk_fi_student
        FOREIGN KEY (school_id, student_id) REFERENCES students(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_fi_year
        FOREIGN KEY (school_id, academic_year_id) REFERENCES academic_years(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_fi_enrollment
        FOREIGN KEY (school_id, enrollment_id) REFERENCES student_enrollments(school_id, id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_fee_invoices_student_status
    ON fee_invoices (school_id, student_id, status);
CREATE INDEX IF NOT EXISTS idx_fee_invoices_due_date
    ON fee_invoices (school_id, due_date, status);

DROP TRIGGER IF EXISTS trg_fee_invoices_updated_at ON fee_invoices;
CREATE TRIGGER trg_fee_invoices_updated_at
    BEFORE UPDATE ON fee_invoices
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 6. fee_invoice_items
-- ============================================================================

CREATE TABLE IF NOT EXISTS fee_invoice_items (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id        UUID           NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    invoice_id       UUID           NOT NULL,
    fee_head_id      UUID           NOT NULL,
    description      VARCHAR(200)   NOT NULL,
    quantity         SMALLINT       NOT NULL DEFAULT 1 CHECK (quantity >= 1),
    unit_amount      NUMERIC(12, 2) NOT NULL CHECK (unit_amount >= 0),
    discount_amount  NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (discount_amount >= 0),
    net_amount       NUMERIC(12, 2) NOT NULL CHECK (net_amount >= 0),
    created_at       TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at       TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_fii_invoice
        FOREIGN KEY (school_id, invoice_id) REFERENCES fee_invoices(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_fii_head
        FOREIGN KEY (school_id, fee_head_id) REFERENCES fee_heads(school_id, id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_fee_invoice_items_invoice
    ON fee_invoice_items (school_id, invoice_id);

DROP TRIGGER IF EXISTS trg_fee_invoice_items_updated_at ON fee_invoice_items;
CREATE TRIGGER trg_fee_invoice_items_updated_at
    BEFORE UPDATE ON fee_invoice_items
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 7. student_fee_ledger (STRICTLY APPEND-ONLY — UPDATE & DELETE BLOCKED)
-- ============================================================================

CREATE TABLE IF NOT EXISTS student_fee_ledger (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id         UUID           NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    student_id        UUID           NOT NULL,
    academic_year_id  UUID           NOT NULL,
    entry_type        VARCHAR(30)    NOT NULL
                          CHECK (entry_type IN (
                              'INVOICE_CHARGE', 'LATE_FINE', 'DISCOUNT', 'WAIVER',
                              'PAYMENT', 'ADVANCE_CREDIT', 'ADVANCE_APPLIED',
                              'REFUND', 'ADJUSTMENT_DEBIT', 'ADJUSTMENT_CREDIT', 'REVERSAL'
                          )),
    direction         VARCHAR(10)    NOT NULL CHECK (direction IN ('DEBIT', 'CREDIT')),
    amount            NUMERIC(12, 2) NOT NULL CHECK (amount > 0),
    balance_after     NUMERIC(12, 2) NOT NULL,
    reference_type    VARCHAR(40)    NOT NULL
                          CHECK (reference_type IN ('INVOICE', 'PAYMENT', 'ADVANCE', 'REFUND', 'ADJUSTMENT', 'OPENING')),
    reference_id      UUID           NOT NULL,
    reference_code    VARCHAR(40),
    description       TEXT,
    posted_by         UUID           NOT NULL,
    posted_at         TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_at        TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_sfl_student
        FOREIGN KEY (school_id, student_id) REFERENCES students(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_sfl_year
        FOREIGN KEY (school_id, academic_year_id) REFERENCES academic_years(school_id, id) ON DELETE RESTRICT
);

COMMENT ON TABLE student_fee_ledger IS
    'Strictly append-only student fee ledger. UPDATE and DELETE are blocked by database trigger.';

CREATE INDEX IF NOT EXISTS idx_student_fee_ledger_student_posted
    ON student_fee_ledger (school_id, student_id, posted_at DESC);
CREATE INDEX IF NOT EXISTS idx_student_fee_ledger_ref
    ON student_fee_ledger (school_id, reference_type, reference_id);

DROP TRIGGER IF EXISTS trg_student_fee_ledger_immutable ON student_fee_ledger;
CREATE TRIGGER trg_student_fee_ledger_immutable
    BEFORE UPDATE OR DELETE ON student_fee_ledger
    FOR EACH ROW EXECUTE FUNCTION erp_prevent_ledger_mutation();

