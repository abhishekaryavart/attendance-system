-- ============================================================================
-- ERP Database Migration 017: Step 8 Fee Structures, Student Assignments,
--                             Concessions, Billing Policies, Periods, Late Fees,
--                             Invoice Batches & Duplicate Charge Integrity
-- Target Database: erp_db (Configured via ERP_DATABASE_URL)
-- Depends on: 001_core.sql, 003_files.sql, 004_academics.sql,
--             005_students.sql, 006_billing.sql, 007_payments.sql
--
-- Additive & backward-compatible (migrations 001-016 untouched):
--   1. Pre-migration validation of existing financial rows (stop on conflict).
--   2. Extends fee_heads categories (COMPUTER, DEVELOPMENT, SPORTS, HOSTEL,
--      LATE_FEE) & frequencies (EXAM_SPECIFIC, CUSTOM).
--   3. Adds school_billing_policies (no auto stacking/proration/compounding).
--   4. Adds academic-year-bounded billing_periods supporting coexisting schedules.
--   5. Adds fee_structure_sets revisions + extends fee_structures safely with
--      unambiguous-only backfill (never inventing dates or revisions).
--   6. Adds student_fee_assignments with effective date overlap prevention.
--   7. Extends student_fee_discounts with concession categories, approval state,
--      guardian/sibling/staff links & stacking caps.
--   8. Adds late_fee_rules & invoice_late_fee_applications (overlap-safe).
--   9. Adds invoice_generation_batches, extends fee_invoices & fee_invoice_items
--      with canonical billing_obligation_key duplicate charge protection &
--      immutable financial snapshots.
-- ============================================================================

-- ============================================================================
-- 0. Pre-Migration Financial Data Integrity Audit (Stop Safely on Conflicts)
-- ============================================================================

DO $$
DECLARE
    v_bad_heads       BIGINT;
    v_bad_structures  BIGINT;
    v_bad_discounts   BIGINT;
    v_bad_invoices    BIGINT;
    v_bad_items       BIGINT;
BEGIN
    SELECT COUNT(*) INTO v_bad_heads
    FROM fee_heads
    WHERE head_code IS NULL OR BTRIM(head_code) = '' OR name IS NULL OR BTRIM(name) = '';
    IF v_bad_heads > 0 THEN
        RAISE EXCEPTION 'Migration 017 aborted: % blank fee_heads row(s) detected.', v_bad_heads;
    END IF;

    SELECT COUNT(*) INTO v_bad_structures
    FROM fee_structures
    WHERE amount < 0 OR late_fee_per_day < 0;
    IF v_bad_structures > 0 THEN
        RAISE EXCEPTION 'Migration 017 aborted: % negative fee_structures amount(s) detected.', v_bad_structures;
    END IF;

    SELECT COUNT(*) INTO v_bad_discounts
    FROM student_fee_discounts
    WHERE discount_value < 0 OR (discount_type = 'PERCENTAGE' AND discount_value > 100);
    IF v_bad_discounts > 0 THEN
        RAISE EXCEPTION 'Migration 017 aborted: % invalid student_fee_discounts row(s) detected.', v_bad_discounts;
    END IF;

    SELECT COUNT(*) INTO v_bad_invoices
    FROM fee_invoices
    WHERE subtotal_amount < 0 OR discount_amount < 0 OR fine_amount < 0 OR total_amount < 0
       OR paid_amount + adjusted_amount > total_amount OR due_date < issue_date;
    IF v_bad_invoices > 0 THEN
        RAISE EXCEPTION 'Migration 017 aborted: % invalid fee_invoices row(s) detected.', v_bad_invoices;
    END IF;

    SELECT COUNT(*) INTO v_bad_items
    FROM fee_invoice_items
    WHERE quantity < 1 OR unit_amount < 0 OR discount_amount < 0 OR net_amount < 0;
    IF v_bad_items > 0 THEN
        RAISE EXCEPTION 'Migration 017 aborted: % invalid fee_invoice_items row(s) detected.', v_bad_items;
    END IF;
END $$;

-- ============================================================================
-- 1. Extend fee_heads Categories & Frequencies
-- ============================================================================

DO $$
DECLARE
    v_con_name TEXT;
BEGIN
    FOR v_con_name IN
        SELECT conname FROM pg_constraint
        WHERE conrelid = 'fee_heads'::regclass AND contype = 'c'
          AND (pg_get_constraintdef(oid) ILIKE '%category%' OR pg_get_constraintdef(oid) ILIKE '%frequency%')
    LOOP
        EXECUTE format('ALTER TABLE fee_heads DROP CONSTRAINT IF EXISTS %I;', v_con_name);
    END LOOP;
END $$;

ALTER TABLE fee_heads
    ADD COLUMN IF NOT EXISTS description TEXT;

ALTER TABLE fee_heads
    ADD CONSTRAINT chk_fee_heads_category
        CHECK (category IN (
            'TUITION', 'ADMISSION', 'EXAM', 'COMPUTER', 'DEVELOPMENT',
            'SPORTS', 'TRANSPORT', 'HOSTEL', 'LATE_FEE', 'LAB', 'LIBRARY', 'ANNUAL', 'OTHER'
        )),
    ADD CONSTRAINT chk_fee_heads_frequency
        CHECK (frequency IN (
            'MONTHLY', 'QUARTERLY', 'HALF_YEARLY', 'ANNUAL', 'ONE_TIME', 'EXAM_SPECIFIC', 'CUSTOM'
        ));

-- ============================================================================
-- 2. school_billing_policies (Explicit School Financial Rules)
-- ============================================================================

CREATE TABLE IF NOT EXISTS school_billing_policies (
    id                           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id                    UUID          NOT NULL UNIQUE REFERENCES school_registry(id) ON DELETE RESTRICT,
    mid_session_policy           VARCHAR(30)   NOT NULL DEFAULT 'FULL_PERIOD'
                                     CHECK (mid_session_policy IN ('FULL_PERIOD', 'NEXT_PERIOD', 'PRORATE_BY_DAYS')),
    allow_discount_stacking      BOOLEAN       NOT NULL DEFAULT FALSE,
    discount_stacking_mode       VARCHAR(30)   NOT NULL DEFAULT 'HIGHEST_ONLY'
                                     CHECK (discount_stacking_mode IN ('HIGHEST_ONLY', 'SEQUENTIAL_HEAD_FIRST', 'ADDITIVE_CAPPED')),
    rounding_mode                VARCHAR(20)   NOT NULL DEFAULT 'HALF_UP'
                                     CHECK (rounding_mode IN ('HALF_UP', 'FLOOR', 'CEILING')),
    allow_fine_compounding       BOOLEAN       NOT NULL DEFAULT FALSE,
    max_total_discount_percent   NUMERIC(5, 2) NOT NULL DEFAULT 100.00
                                     CHECK (max_total_discount_percent >= 0 AND max_total_discount_percent <= 100),
    default_grace_days           SMALLINT      NOT NULL DEFAULT 0 CHECK (default_grace_days >= 0),
    updated_by                   UUID,
    created_at                   TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at                   TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP
);

DROP TRIGGER IF EXISTS trg_school_billing_policies_updated_at ON school_billing_policies;
CREATE TRIGGER trg_school_billing_policies_updated_at
    BEFORE UPDATE ON school_billing_policies
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 3. billing_periods (Session-Bounded Period Definitions)
-- ============================================================================

CREATE TABLE IF NOT EXISTS billing_periods (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id         UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    academic_year_id  UUID         NOT NULL,
    period_code       VARCHAR(30)  NOT NULL,
    name              VARCHAR(100) NOT NULL,
    period_type       VARCHAR(20)  NOT NULL
                          CHECK (period_type IN ('MONTHLY', 'QUARTERLY', 'HALF_YEARLY', 'ANNUAL', 'EXAM_SPECIFIC', 'CUSTOM')),
    start_date        DATE         NOT NULL,
    end_date          DATE         NOT NULL,
    due_date          DATE         NOT NULL,
    is_active         BOOLEAN      NOT NULL DEFAULT TRUE,
    created_by        UUID         NOT NULL,
    created_at        TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_bp_dates CHECK (end_date >= start_date AND due_date >= start_date),
    CONSTRAINT uq_bp_school_id UNIQUE (school_id, id),
    CONSTRAINT uq_bp_school_year_code UNIQUE (school_id, academic_year_id, period_code),
    CONSTRAINT fk_bp_year
        FOREIGN KEY (school_id, academic_year_id) REFERENCES academic_years(school_id, id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_billing_periods_lookup
    ON billing_periods (school_id, academic_year_id, period_type, is_active);

DROP TRIGGER IF EXISTS trg_billing_periods_updated_at ON billing_periods;
CREATE TRIGGER trg_billing_periods_updated_at
    BEFORE UPDATE ON billing_periods
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

CREATE OR REPLACE FUNCTION erp_validate_billing_period()
RETURNS TRIGGER AS $$
DECLARE
    v_ay RECORD;
    v_overlap UUID;
BEGIN
    SELECT start_date, end_date INTO v_ay
    FROM academic_years
    WHERE school_id = NEW.school_id AND id = NEW.academic_year_id;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Referenced academic_year_id % not found for school %.', NEW.academic_year_id, NEW.school_id;
    END IF;

    IF NEW.start_date < v_ay.start_date OR NEW.end_date > v_ay.end_date THEN
        RAISE EXCEPTION 'BILLING_PERIOD_OUT_OF_SESSION: Billing period dates (%..%) must fall inside academic year (%..%).',
            NEW.start_date, NEW.end_date, v_ay.start_date, v_ay.end_date;
    END IF;

    IF NEW.is_active = TRUE AND NEW.period_type IN ('MONTHLY', 'QUARTERLY', 'HALF_YEARLY', 'ANNUAL') THEN
        PERFORM pg_advisory_xact_lock(
            hashtext('billing_period:' || NEW.school_id::text || ':' || NEW.academic_year_id::text || ':' || NEW.period_type)
        );
        SELECT id INTO v_overlap
        FROM billing_periods
        WHERE school_id = NEW.school_id
          AND academic_year_id = NEW.academic_year_id
          AND period_type = NEW.period_type
          AND is_active = TRUE
          AND id <> NEW.id
          AND daterange(start_date, end_date, '[]') && daterange(NEW.start_date, NEW.end_date, '[]')
        LIMIT 1;
        IF FOUND THEN
            RAISE EXCEPTION 'BILLING_PERIOD_OVERLAP: Overlapping active % period already exists in this academic year.',
                NEW.period_type;
        END IF;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_validate_billing_period ON billing_periods;
CREATE TRIGGER trg_validate_billing_period
    BEFORE INSERT OR UPDATE ON billing_periods
    FOR EACH ROW EXECUTE FUNCTION erp_validate_billing_period();

-- ============================================================================
-- 4. fee_structure_sets & Versioned fee_structures
-- ============================================================================

CREATE TABLE IF NOT EXISTS fee_structure_sets (
    id                    UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id             UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    structure_code        VARCHAR(40)  NOT NULL,
    name                  VARCHAR(120) NOT NULL,
    academic_year_id      UUID         NOT NULL,
    class_id              UUID         NOT NULL,
    version_no            INTEGER      NOT NULL DEFAULT 1 CHECK (version_no >= 1),
    previous_revision_id  UUID,
    status                VARCHAR(20)  NOT NULL DEFAULT 'DRAFT'
                              CHECK (status IN ('DRAFT', 'ACTIVE', 'FINALIZED', 'ARCHIVED')),
    effective_from        DATE,
    effective_to          DATE,
    installment_config    JSONB        NOT NULL DEFAULT '[]'::jsonb,
    notes                 TEXT,
    activated_at          TIMESTAMPTZ,
    activated_by          UUID,
    finalized_at          TIMESTAMPTZ,
    finalized_by          UUID,
    created_by            UUID         NOT NULL,
    created_at            TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at            TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_fss_dates CHECK (effective_to IS NULL OR effective_from IS NULL OR effective_to >= effective_from),
    CONSTRAINT uq_fss_school_id UNIQUE (school_id, id),
    CONSTRAINT uq_fss_year_class_version UNIQUE (school_id, academic_year_id, class_id, version_no),
    CONSTRAINT uq_fss_code_version UNIQUE (school_id, structure_code, version_no),
    CONSTRAINT fk_fss_year
        FOREIGN KEY (school_id, academic_year_id) REFERENCES academic_years(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_fss_class
        FOREIGN KEY (school_id, class_id) REFERENCES classes(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_fss_prev_revision
        FOREIGN KEY (school_id, previous_revision_id) REFERENCES fee_structure_sets(school_id, id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_fss_lookup
    ON fee_structure_sets (school_id, academic_year_id, class_id, status);

DROP TRIGGER IF EXISTS trg_fee_structure_sets_updated_at ON fee_structure_sets;
CREATE TRIGGER trg_fee_structure_sets_updated_at
    BEFORE UPDATE ON fee_structure_sets
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

CREATE OR REPLACE FUNCTION erp_validate_fee_structure_set()
RETURNS TRIGGER AS $$
DECLARE
    v_ay RECORD;
    v_overlap UUID;
BEGIN
    SELECT start_date, end_date INTO v_ay
    FROM academic_years
    WHERE school_id = NEW.school_id AND id = NEW.academic_year_id;

    IF FOUND AND NEW.effective_from IS NOT NULL AND NEW.effective_to IS NOT NULL THEN
        IF NEW.effective_from < v_ay.start_date OR NEW.effective_to > v_ay.end_date THEN
            RAISE EXCEPTION 'STRUCTURE_DATES_OUT_OF_SESSION: Effective dates must fall inside academic year.';
        END IF;
    END IF;

    IF TG_OP = 'UPDATE' THEN
        IF OLD.status = 'ARCHIVED' THEN
            RAISE EXCEPTION 'ARCHIVED_STRUCTURE_IMMUTABLE: Archived fee structure revision cannot be modified.';
        END IF;
        IF OLD.status = 'FINALIZED' AND NEW.status <> 'ARCHIVED' THEN
            RAISE EXCEPTION 'FINALIZED_STRUCTURE_IMMUTABLE: Finalized fee structure terms cannot be modified or reopened; create a new revision.';
        END IF;
        IF OLD.status IN ('ACTIVE', 'FINALIZED') AND (
            NEW.academic_year_id <> OLD.academic_year_id OR NEW.class_id <> OLD.class_id
            OR NEW.version_no <> OLD.version_no OR NEW.installment_config <> OLD.installment_config
        ) THEN
            RAISE EXCEPTION 'LIVE_STRUCTURE_IMMUTABLE: Live/finalized structure key terms cannot be edited directly.';
        END IF;
    END IF;

    IF NEW.status IN ('ACTIVE', 'FINALIZED') THEN
        PERFORM pg_advisory_xact_lock(
            hashtext('fss:' || NEW.school_id::text || ':' || NEW.academic_year_id::text || ':' || NEW.class_id::text)
        );
        SELECT id INTO v_overlap
        FROM fee_structure_sets
        WHERE school_id = NEW.school_id
          AND academic_year_id = NEW.academic_year_id
          AND class_id = NEW.class_id
          AND status IN ('ACTIVE', 'FINALIZED')
          AND id <> NEW.id
          AND daterange(COALESCE(effective_from, '1900-01-01'::date), COALESCE(effective_to, '2999-12-31'::date), '[]')
              && daterange(COALESCE(NEW.effective_from, '1900-01-01'::date), COALESCE(NEW.effective_to, '2999-12-31'::date), '[]')
        LIMIT 1;
        IF FOUND THEN
            RAISE EXCEPTION 'OVERLAPPING_ACTIVE_FEE_STRUCTURE: An active/finalized fee structure revision already covers this class/session effective window.';
        END IF;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_validate_fee_structure_set ON fee_structure_sets;
CREATE TRIGGER trg_validate_fee_structure_set
    BEFORE INSERT OR UPDATE ON fee_structure_sets
    FOR EACH ROW EXECUTE FUNCTION erp_validate_fee_structure_set();

ALTER TABLE fee_structures
    DROP CONSTRAINT IF EXISTS uq_fee_structures_unique;

ALTER TABLE fee_structures
    ADD COLUMN IF NOT EXISTS structure_set_id   UUID,
    ADD COLUMN IF NOT EXISTS is_optional        BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS installment_count  SMALLINT CHECK (installment_count IS NULL OR installment_count >= 1),
    ADD COLUMN IF NOT EXISTS installment_config JSONB   NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS effective_from     DATE,
    ADD COLUMN IF NOT EXISTS effective_to       DATE;

ALTER TABLE fee_structures
    DROP CONSTRAINT IF EXISTS chk_fs_dates,
    DROP CONSTRAINT IF EXISTS fk_fs_structure_set;
ALTER TABLE fee_structures
    ADD CONSTRAINT chk_fs_dates
        CHECK (effective_to IS NULL OR effective_from IS NULL OR effective_to >= effective_from),
    ADD CONSTRAINT fk_fs_structure_set
        FOREIGN KEY (school_id, structure_set_id) REFERENCES fee_structure_sets(school_id, id) ON DELETE RESTRICT;

CREATE UNIQUE INDEX IF NOT EXISTS uq_fee_structures_set_head
    ON fee_structures (school_id, structure_set_id, fee_head_id)
    WHERE structure_set_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_fee_structures_legacy_unique
    ON fee_structures (school_id, academic_year_id, class_id, fee_head_id)
    WHERE structure_set_id IS NULL;

-- Unambiguous backfill only: groups where all existing flat rows share one consistent is_active state.
-- Mixed is_active groups remain structure_set_id = NULL for manual reconciliation; never invents dates.
DO $$
DECLARE
    v_grp RECORD;
    v_set_id UUID;
    v_code VARCHAR(40);
BEGIN
    FOR v_grp IN
        SELECT fs.school_id, fs.academic_year_id, fs.class_id,
               BOOL_AND(fs.is_active) AS all_active,
               COUNT(DISTINCT fs.is_active) AS state_cnt,
               MIN(fs.created_at) AS min_created,
               c.class_code, ay.year_code
        FROM fee_structures fs
        JOIN classes c ON c.school_id = fs.school_id AND c.id = fs.class_id
        JOIN academic_years ay ON ay.school_id = fs.school_id AND ay.id = fs.academic_year_id
        WHERE fs.structure_set_id IS NULL
        GROUP BY fs.school_id, fs.academic_year_id, fs.class_id, c.class_code, ay.year_code
    LOOP
        IF v_grp.state_cnt = 1 THEN
            v_set_id := gen_random_uuid();
            v_code := LEFT('FS-' || v_grp.year_code || '-' || v_grp.class_code, 40);
            INSERT INTO fee_structure_sets (
                id, school_id, structure_code, name, academic_year_id, class_id,
                version_no, status, effective_from, effective_to, created_by
            ) VALUES (
                v_set_id,
                v_grp.school_id,
                v_code,
                LEFT(v_grp.class_code || ' ' || v_grp.year_code || ' Fee Structure', 120),
                v_grp.academic_year_id,
                v_grp.class_id,
                1,
                CASE WHEN v_grp.all_active THEN 'ACTIVE' ELSE 'ARCHIVED' END,
                NULL,
                NULL,
                v_grp.school_id
            );
            UPDATE fee_structures
            SET structure_set_id = v_set_id
            WHERE school_id = v_grp.school_id
              AND academic_year_id = v_grp.academic_year_id
              AND class_id = v_grp.class_id
              AND structure_set_id IS NULL;
        END IF;
    END LOOP;
END $$;

-- ============================================================================
-- 5. student_fee_assignments (Individual Overrides, Optional Opt-Ins & Exemptions)
-- ============================================================================

CREATE TABLE IF NOT EXISTS student_fee_assignments (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id         UUID           NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    student_id        UUID           NOT NULL,
    academic_year_id  UUID           NOT NULL,
    enrollment_id     UUID,
    fee_head_id       UUID           NOT NULL,
    assignment_type   VARCHAR(20)    NOT NULL CHECK (assignment_type IN ('DEFAULT', 'OPT_IN', 'OVERRIDE', 'EXEMPT')),
    override_amount   NUMERIC(12, 2) CHECK (override_amount IS NULL OR override_amount >= 0),
    is_exempt         BOOLEAN        NOT NULL DEFAULT FALSE,
    effective_from    DATE,
    effective_to      DATE,
    reason            TEXT,
    approved_by       UUID           NOT NULL,
    is_active         BOOLEAN        NOT NULL DEFAULT TRUE,
    ended_at          TIMESTAMPTZ,
    ended_by          UUID,
    created_at        TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_sfa_type_values CHECK (
        (assignment_type = 'EXEMPT' AND is_exempt = TRUE AND override_amount IS NULL)
        OR (assignment_type = 'OVERRIDE' AND is_exempt = FALSE AND override_amount IS NOT NULL)
        OR (assignment_type IN ('DEFAULT', 'OPT_IN') AND is_exempt = FALSE)
    ),
    CONSTRAINT chk_sfa_dates CHECK (effective_to IS NULL OR effective_from IS NULL OR effective_to >= effective_from),
    CONSTRAINT uq_sfa_school_id UNIQUE (school_id, id),
    CONSTRAINT fk_sfa_student
        FOREIGN KEY (school_id, student_id) REFERENCES students(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_sfa_year
        FOREIGN KEY (school_id, academic_year_id) REFERENCES academic_years(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_sfa_enrollment
        FOREIGN KEY (school_id, enrollment_id) REFERENCES student_enrollments(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_sfa_head
        FOREIGN KEY (school_id, fee_head_id) REFERENCES fee_heads(school_id, id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_sfa_student_lookup
    ON student_fee_assignments (school_id, student_id, academic_year_id, is_active);

DROP TRIGGER IF EXISTS trg_student_fee_assignments_updated_at ON student_fee_assignments;
CREATE TRIGGER trg_student_fee_assignments_updated_at
    BEFORE UPDATE ON student_fee_assignments
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

CREATE OR REPLACE FUNCTION erp_validate_student_fee_assignment()
RETURNS TRIGGER AS $$
DECLARE
    v_overlap UUID;
    v_enr RECORD;
BEGIN
    IF NEW.enrollment_id IS NOT NULL THEN
        SELECT student_id, academic_year_id INTO v_enr
        FROM student_enrollments
        WHERE school_id = NEW.school_id AND id = NEW.enrollment_id;
        IF NOT FOUND OR v_enr.student_id <> NEW.student_id OR v_enr.academic_year_id <> NEW.academic_year_id THEN
            RAISE EXCEPTION 'ENROLLMENT_SCOPE_MISMATCH: enrollment_id does not belong to student and academic year.';
        END IF;
    END IF;

    IF NEW.is_active = TRUE THEN
        PERFORM pg_advisory_xact_lock(
            hashtext('sfa:' || NEW.school_id::text || ':' || NEW.student_id::text || ':' || NEW.academic_year_id::text || ':' || NEW.fee_head_id::text)
        );
        SELECT id INTO v_overlap
        FROM student_fee_assignments
        WHERE school_id = NEW.school_id
          AND student_id = NEW.student_id
          AND academic_year_id = NEW.academic_year_id
          AND fee_head_id = NEW.fee_head_id
          AND is_active = TRUE
          AND id <> NEW.id
          AND daterange(COALESCE(effective_from, '1900-01-01'::date), COALESCE(effective_to, '2999-12-31'::date), '[]')
              && daterange(COALESCE(NEW.effective_from, '1900-01-01'::date), COALESCE(NEW.effective_to, '2999-12-31'::date), '[]')
        LIMIT 1;
        IF FOUND THEN
            RAISE EXCEPTION 'OVERLAPPING_STUDENT_FEE_ASSIGNMENT: Active fee assignment already covers an overlapping period for this student and fee head.';
        END IF;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_validate_student_fee_assignment ON student_fee_assignments;
CREATE TRIGGER trg_validate_student_fee_assignment
    BEFORE INSERT OR UPDATE ON student_fee_assignments
    FOR EACH ROW EXECUTE FUNCTION erp_validate_student_fee_assignment();

-- ============================================================================
-- 6. Extend student_fee_discounts (Concession Categories & Approval States)
-- ============================================================================

ALTER TABLE student_fee_discounts
    ADD COLUMN IF NOT EXISTS concession_category  VARCHAR(30)   NOT NULL DEFAULT 'SPECIAL',
    ADD COLUMN IF NOT EXISTS status               VARCHAR(20)   NOT NULL DEFAULT 'APPROVED',
    ADD COLUMN IF NOT EXISTS requested_by         UUID,
    ADD COLUMN IF NOT EXISTS approved_at          TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS rejected_reason      TEXT,
    ADD COLUMN IF NOT EXISTS linked_guardian_id   UUID,
    ADD COLUMN IF NOT EXISTS sibling_student_id   UUID,
    ADD COLUMN IF NOT EXISTS linked_staff_id      UUID,
    ADD COLUMN IF NOT EXISTS stacking_order       INTEGER       NOT NULL DEFAULT 100,
    ADD COLUMN IF NOT EXISTS is_stackable         BOOLEAN       NOT NULL DEFAULT TRUE,
    ADD COLUMN IF NOT EXISTS max_discount_amount  NUMERIC(12,2) CHECK (max_discount_amount IS NULL OR max_discount_amount >= 0),
    ADD COLUMN IF NOT EXISTS effective_from       DATE,
    ADD COLUMN IF NOT EXISTS effective_to         DATE;

ALTER TABLE student_fee_discounts
    DROP CONSTRAINT IF EXISTS chk_sfd_category,
    DROP CONSTRAINT IF EXISTS chk_sfd_status,
    DROP CONSTRAINT IF EXISTS chk_sfd_dates,
    DROP CONSTRAINT IF EXISTS chk_sfd_no_self_sibling,
    DROP CONSTRAINT IF EXISTS uq_sfd_school_id,
    DROP CONSTRAINT IF EXISTS fk_sfd_guardian,
    DROP CONSTRAINT IF EXISTS fk_sfd_sibling,
    DROP CONSTRAINT IF EXISTS fk_sfd_staff;

ALTER TABLE student_fee_discounts
    ADD CONSTRAINT chk_sfd_category
        CHECK (concession_category IN ('SCHOLARSHIP', 'SIBLING', 'STAFF_CHILD', 'SPECIAL', 'EXEMPTION', 'GENERAL')),
    ADD CONSTRAINT chk_sfd_status
        CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED', 'REVOKED')),
    ADD CONSTRAINT chk_sfd_dates
        CHECK (effective_to IS NULL OR effective_from IS NULL OR effective_to >= effective_from),
    ADD CONSTRAINT chk_sfd_no_self_sibling
        CHECK (sibling_student_id IS NULL OR sibling_student_id <> student_id),
    ADD CONSTRAINT uq_sfd_school_id UNIQUE (school_id, id),
    ADD CONSTRAINT fk_sfd_guardian
        FOREIGN KEY (school_id, linked_guardian_id) REFERENCES guardians(school_id, id) ON DELETE RESTRICT,
    ADD CONSTRAINT fk_sfd_sibling
        FOREIGN KEY (school_id, sibling_student_id) REFERENCES students(school_id, id) ON DELETE RESTRICT,
    ADD CONSTRAINT fk_sfd_staff
        FOREIGN KEY (school_id, linked_staff_id) REFERENCES staff_registry(school_id, id) ON DELETE RESTRICT;

CREATE INDEX IF NOT EXISTS idx_sfd_status_lookup
    ON student_fee_discounts (school_id, student_id, academic_year_id, status, is_active);

-- ============================================================================
-- 7. late_fee_rules & invoice_late_fee_applications
-- ============================================================================

CREATE TABLE IF NOT EXISTS late_fee_rules (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id         UUID           NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    rule_code         VARCHAR(40)    NOT NULL,
    name              VARCHAR(120)   NOT NULL,
    academic_year_id  UUID,
    fee_head_id       UUID,
    calculation_type  VARCHAR(20)    NOT NULL CHECK (calculation_type IN ('FIXED', 'PERCENTAGE', 'PER_DAY')),
    rate_value        NUMERIC(12, 2) NOT NULL CHECK (rate_value >= 0),
    grace_days        SMALLINT       NOT NULL DEFAULT 0 CHECK (grace_days >= 0),
    max_late_fee      NUMERIC(12, 2) CHECK (max_late_fee IS NULL OR max_late_fee >= 0),
    effective_from    DATE,
    effective_to      DATE,
    allow_compounding BOOLEAN        NOT NULL DEFAULT FALSE,
    is_active         BOOLEAN        NOT NULL DEFAULT TRUE,
    created_by        UUID           NOT NULL,
    created_at        TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_lfr_pct CHECK (calculation_type <> 'PERCENTAGE' OR rate_value <= 100),
    CONSTRAINT chk_lfr_dates CHECK (effective_to IS NULL OR effective_from IS NULL OR effective_to >= effective_from),
    CONSTRAINT uq_lfr_school_id UNIQUE (school_id, id),
    CONSTRAINT uq_lfr_school_code UNIQUE (school_id, rule_code),
    CONSTRAINT fk_lfr_year
        FOREIGN KEY (school_id, academic_year_id) REFERENCES academic_years(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_lfr_head
        FOREIGN KEY (school_id, fee_head_id) REFERENCES fee_heads(school_id, id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_late_fee_rules_active
    ON late_fee_rules (school_id, is_active, academic_year_id);

DROP TRIGGER IF EXISTS trg_late_fee_rules_updated_at ON late_fee_rules;
CREATE TRIGGER trg_late_fee_rules_updated_at
    BEFORE UPDATE ON late_fee_rules
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

CREATE TABLE IF NOT EXISTS invoice_late_fee_applications (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id               UUID           NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    source_invoice_id       UUID           NOT NULL,
    fine_invoice_id         UUID           NOT NULL,
    fine_rule_id            UUID           NOT NULL,
    application_period_key  VARCHAR(60)    NOT NULL,
    charge_start_date       DATE           NOT NULL,
    charge_end_date         DATE           NOT NULL,
    overdue_days            INTEGER        NOT NULL CHECK (overdue_days >= 0),
    base_amount             NUMERIC(12, 2) NOT NULL CHECK (base_amount >= 0),
    fine_amount             NUMERIC(12, 2) NOT NULL CHECK (fine_amount > 0),
    applied_by              UUID           NOT NULL,
    applied_at              TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_ilfa_dates CHECK (charge_end_date >= charge_start_date),
    CONSTRAINT uq_ilfa_rule_period UNIQUE (school_id, source_invoice_id, fine_rule_id, application_period_key),
    CONSTRAINT uq_ilfa_late_invoice UNIQUE (school_id, fine_invoice_id),
    CONSTRAINT fk_ilfa_source_inv
        FOREIGN KEY (school_id, source_invoice_id) REFERENCES fee_invoices(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_ilfa_late_inv
        FOREIGN KEY (school_id, fine_invoice_id) REFERENCES fee_invoices(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_ilfa_rule
        FOREIGN KEY (school_id, fine_rule_id) REFERENCES late_fee_rules(school_id, id) ON DELETE RESTRICT
);

CREATE OR REPLACE FUNCTION erp_validate_late_fee_application()
RETURNS TRIGGER AS $$
DECLARE
    v_overlap UUID;
BEGIN
    PERFORM pg_advisory_xact_lock(
        hashtext('latefee:' || NEW.school_id::text || ':' || NEW.source_invoice_id::text || ':' || NEW.fine_rule_id::text)
    );
    SELECT id INTO v_overlap
    FROM invoice_late_fee_applications
    WHERE school_id = NEW.school_id
      AND source_invoice_id = NEW.source_invoice_id
      AND fine_rule_id = NEW.fine_rule_id
      AND id <> NEW.id
      AND daterange(charge_start_date, charge_end_date, '[]') && daterange(NEW.charge_start_date, NEW.charge_end_date, '[]')
    LIMIT 1;
    IF FOUND THEN
        RAISE EXCEPTION 'DUPLICATE_LATE_FEE_WINDOW: Late fee already applied for overlapping overdue days (%..%).',
            NEW.charge_start_date, NEW.charge_end_date;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_validate_late_fee_application ON invoice_late_fee_applications;
CREATE TRIGGER trg_validate_late_fee_application
    BEFORE INSERT ON invoice_late_fee_applications
    FOR EACH ROW EXECUTE FUNCTION erp_validate_late_fee_application();

-- ============================================================================
-- 8. invoice_generation_batches, Extended fee_invoices & fee_invoice_items
-- ============================================================================

CREATE TABLE IF NOT EXISTS invoice_generation_batches (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id           UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    academic_year_id    UUID         NOT NULL,
    class_id            UUID,
    billing_period      VARCHAR(30)  NOT NULL,
    billing_period_id   UUID,
    preview_hash        VARCHAR(64)  NOT NULL,
    preview_payload     JSONB        NOT NULL,
    preview_expires_at  TIMESTAMPTZ  NOT NULL,
    idempotency_key     VARCHAR(120),
    status              VARCHAR(20)  NOT NULL DEFAULT 'PREVIEWED'
                            CHECK (status IN ('PREVIEWED', 'EXECUTED', 'EXPIRED', 'FAILED')),
    generated_count     INTEGER      NOT NULL DEFAULT 0 CHECK (generated_count >= 0),
    skipped_count       INTEGER      NOT NULL DEFAULT 0 CHECK (skipped_count >= 0),
    created_by          UUID         NOT NULL,
    executed_at         TIMESTAMPTZ,
    created_at          TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at          TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_igb_school_id UNIQUE (school_id, id),
    CONSTRAINT fk_igb_year
        FOREIGN KEY (school_id, academic_year_id) REFERENCES academic_years(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_igb_class
        FOREIGN KEY (school_id, class_id) REFERENCES classes(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_igb_period
        FOREIGN KEY (school_id, billing_period_id) REFERENCES billing_periods(school_id, id) ON DELETE RESTRICT
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_igb_school_idemp
    ON invoice_generation_batches (school_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;

DROP TRIGGER IF EXISTS trg_invoice_generation_batches_updated_at ON invoice_generation_batches;
CREATE TRIGGER trg_invoice_generation_batches_updated_at
    BEFORE UPDATE ON invoice_generation_batches
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

ALTER TABLE fee_invoices
    ADD COLUMN IF NOT EXISTS billing_period_id              UUID,
    ADD COLUMN IF NOT EXISTS structure_set_id               UUID,
    ADD COLUMN IF NOT EXISTS generation_batch_id            UUID,
    ADD COLUMN IF NOT EXISTS idempotency_key                VARCHAR(120),
    ADD COLUMN IF NOT EXISTS pdf_file_id                    UUID,
    ADD COLUMN IF NOT EXISTS calculation_policy_snapshot    JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS previous_outstanding_snapshot  NUMERIC(12, 2) CHECK (previous_outstanding_snapshot IS NULL OR previous_outstanding_snapshot >= 0);

ALTER TABLE fee_invoices
    DROP CONSTRAINT IF EXISTS fk_fi_billing_period,
    DROP CONSTRAINT IF EXISTS fk_fi_structure_set,
    DROP CONSTRAINT IF EXISTS fk_fi_gen_batch,
    DROP CONSTRAINT IF EXISTS fk_fi_pdf_file;

ALTER TABLE fee_invoices
    ADD CONSTRAINT fk_fi_billing_period
        FOREIGN KEY (school_id, billing_period_id) REFERENCES billing_periods(school_id, id) ON DELETE RESTRICT,
    ADD CONSTRAINT fk_fi_structure_set
        FOREIGN KEY (school_id, structure_set_id) REFERENCES fee_structure_sets(school_id, id) ON DELETE RESTRICT,
    ADD CONSTRAINT fk_fi_gen_batch
        FOREIGN KEY (school_id, generation_batch_id) REFERENCES invoice_generation_batches(school_id, id) ON DELETE RESTRICT,
    ADD CONSTRAINT fk_fi_pdf_file
        FOREIGN KEY (school_id, pdf_file_id) REFERENCES files(school_id, id) ON DELETE SET NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_fee_invoices_school_idemp
    ON fee_invoices (school_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;

ALTER TABLE fee_invoice_items
    ADD COLUMN IF NOT EXISTS student_id                UUID,
    ADD COLUMN IF NOT EXISTS academic_year_id          UUID,
    ADD COLUMN IF NOT EXISTS fee_head_code             VARCHAR(40),
    ADD COLUMN IF NOT EXISTS fee_head_name             VARCHAR(100),
    ADD COLUMN IF NOT EXISTS fee_frequency             VARCHAR(20),
    ADD COLUMN IF NOT EXISTS billing_obligation_key    VARCHAR(80),
    ADD COLUMN IF NOT EXISTS is_one_time_charge        BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS is_active_charge          BOOLEAN NOT NULL DEFAULT TRUE,
    ADD COLUMN IF NOT EXISTS source_structure_id       UUID,
    ADD COLUMN IF NOT EXISTS source_structure_set_id   UUID,
    ADD COLUMN IF NOT EXISTS source_assignment_id      UUID,
    ADD COLUMN IF NOT EXISTS concession_snapshot       JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS calculation_snapshot      JSONB NOT NULL DEFAULT '{}'::jsonb;

ALTER TABLE fee_invoice_items
    DROP CONSTRAINT IF EXISTS fk_fii_source_structure,
    DROP CONSTRAINT IF EXISTS fk_fii_source_structure_set,
    DROP CONSTRAINT IF EXISTS fk_fii_source_assignment;
ALTER TABLE fee_invoice_items
    ADD CONSTRAINT fk_fii_source_structure
        FOREIGN KEY (school_id, source_structure_id) REFERENCES fee_structures(school_id, id) ON DELETE RESTRICT,
    ADD CONSTRAINT fk_fii_source_structure_set
        FOREIGN KEY (school_id, source_structure_set_id) REFERENCES fee_structure_sets(school_id, id) ON DELETE RESTRICT,
    ADD CONSTRAINT fk_fii_source_assignment
        FOREIGN KEY (school_id, source_assignment_id) REFERENCES student_fee_assignments(school_id, id) ON DELETE RESTRICT;

UPDATE fee_invoice_items fii
SET student_id = fi.student_id,
    academic_year_id = fi.academic_year_id,
    is_active_charge = (fi.status <> 'VOID')
FROM fee_invoices fi
WHERE fi.school_id = fii.school_id AND fi.id = fii.invoice_id
  AND (fii.student_id IS NULL OR fii.academic_year_id IS NULL);

-- Single-table partial unique indexes (NO cross-table queries in predicates)
CREATE UNIQUE INDEX IF NOT EXISTS uq_fii_active_obligation
    ON fee_invoice_items (school_id, student_id, billing_obligation_key, fee_head_id)
    WHERE is_active_charge = TRUE AND billing_obligation_key IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_fii_active_one_time_head
    ON fee_invoice_items (school_id, student_id, fee_head_id)
    WHERE is_active_charge = TRUE AND is_one_time_charge = TRUE;

-- Sync student_id/academic_year_id/is_active_charge + issued invoice immutability
CREATE OR REPLACE FUNCTION erp_sync_fee_invoice_item_scope()
RETURNS TRIGGER AS $$
DECLARE
    v_inv RECORD;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'ISSUED_INVOICE_ITEM_IMMUTABLE: Deleting fee_invoice_items is forbidden.';
    END IF;

    IF TG_OP = 'UPDATE' THEN
        IF current_setting('erp.invoice_void_sync', TRUE) = 'AUTHORIZED' THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'ISSUED_INVOICE_ITEM_IMMUTABLE: Issued invoice items cannot be edited directly.';
    END IF;

    SELECT student_id, academic_year_id, status INTO v_inv
    FROM fee_invoices
    WHERE school_id = NEW.school_id AND id = NEW.invoice_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Parent fee_invoices row not found for fee_invoice_items.';
    END IF;

    NEW.student_id := v_inv.student_id;
    NEW.academic_year_id := v_inv.academic_year_id;
    NEW.is_active_charge := (v_inv.status <> 'VOID');
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_sync_fee_invoice_item_scope ON fee_invoice_items;
CREATE TRIGGER trg_sync_fee_invoice_item_scope
    BEFORE INSERT OR UPDATE OR DELETE ON fee_invoice_items
    FOR EACH ROW EXECUTE FUNCTION erp_sync_fee_invoice_item_scope();

CREATE OR REPLACE FUNCTION erp_enforce_fee_invoice_immutability()
RETURNS TRIGGER AS $$
BEGIN
    IF OLD.status <> 'DRAFT' THEN
        IF NEW.student_id IS DISTINCT FROM OLD.student_id
           OR NEW.academic_year_id IS DISTINCT FROM OLD.academic_year_id
           OR NEW.enrollment_id IS DISTINCT FROM OLD.enrollment_id
           OR NEW.billing_period IS DISTINCT FROM OLD.billing_period
           OR NEW.issue_date IS DISTINCT FROM OLD.issue_date
           OR NEW.due_date IS DISTINCT FROM OLD.due_date
           OR NEW.subtotal_amount IS DISTINCT FROM OLD.subtotal_amount
           OR NEW.discount_amount IS DISTINCT FROM OLD.discount_amount
           OR NEW.fine_amount IS DISTINCT FROM OLD.fine_amount
           OR NEW.total_amount IS DISTINCT FROM OLD.total_amount
           OR NEW.structure_set_id IS DISTINCT FROM OLD.structure_set_id THEN
            RAISE EXCEPTION 'ISSUED_INVOICE_IMMUTABLE: Financial terms on issued/paid/voided invoice % cannot be edited.', OLD.invoice_no;
        END IF;

        IF NEW.status = 'VOID' AND OLD.status <> 'VOID' THEN
            IF OLD.paid_amount > 0 OR OLD.adjusted_amount > 0 THEN
                RAISE EXCEPTION 'REQUIRES_STEP9_PAYMENT_REVERSAL: Cannot VOID invoice % with existing payments or adjustments.', OLD.invoice_no;
            END IF;
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_enforce_fee_invoice_immutability ON fee_invoices;
CREATE TRIGGER trg_enforce_fee_invoice_immutability
    BEFORE UPDATE ON fee_invoices
    FOR EACH ROW EXECUTE FUNCTION erp_enforce_fee_invoice_immutability();

CREATE OR REPLACE FUNCTION erp_propagate_invoice_void_items()
RETURNS TRIGGER AS $$
BEGIN
    IF NEW.status = 'VOID' AND OLD.status <> 'VOID' THEN
        PERFORM set_config('erp.invoice_void_sync', 'AUTHORIZED', TRUE);
        UPDATE fee_invoice_items
        SET is_active_charge = FALSE
        WHERE school_id = NEW.school_id AND invoice_id = NEW.id AND is_active_charge = TRUE;
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_propagate_invoice_void_items ON fee_invoices;
CREATE TRIGGER trg_propagate_invoice_void_items
    AFTER UPDATE OF status ON fee_invoices
    FOR EACH ROW EXECUTE FUNCTION erp_propagate_invoice_void_items();

-- Protect fee structure lines once parent revision is FINALIZED/ARCHIVED or referenced by active issued invoices
CREATE OR REPLACE FUNCTION erp_protect_immutable_fee_structure_line()
RETURNS TRIGGER AS $$
DECLARE
    v_set_id UUID;
    v_status VARCHAR(20);
    v_used   INTEGER;
BEGIN
    v_set_id := COALESCE(NEW.structure_set_id, OLD.structure_set_id);
    IF v_set_id IS NULL THEN
        RETURN COALESCE(NEW, OLD);
    END IF;

    SELECT status INTO v_status
    FROM fee_structure_sets
    WHERE school_id = COALESCE(NEW.school_id, OLD.school_id) AND id = v_set_id;

    IF v_status IN ('FINALIZED', 'ARCHIVED') THEN
        RAISE EXCEPTION 'FINALIZED_STRUCTURE_IMMUTABLE: Lines in % structure revision cannot be changed.', v_status;
    END IF;

    SELECT COUNT(*) INTO v_used
    FROM fee_invoice_items
    WHERE school_id = COALESCE(NEW.school_id, OLD.school_id)
      AND (source_structure_set_id = v_set_id OR source_structure_id = COALESCE(OLD.id, NEW.id))
      AND is_active_charge = TRUE
    LIMIT 1;

    IF v_used > 0 THEN
        IF TG_OP = 'DELETE' OR (
            TG_OP = 'UPDATE' AND (
                NEW.amount IS DISTINCT FROM OLD.amount
                OR NEW.fee_head_id IS DISTINCT FROM OLD.fee_head_id
                OR NEW.is_optional IS DISTINCT FROM OLD.is_optional
                OR NEW.due_day IS DISTINCT FROM OLD.due_day
                OR NEW.late_fee_per_day IS DISTINCT FROM OLD.late_fee_per_day
            )
        ) THEN
            RAISE EXCEPTION 'STRUCTURE_IN_USE_IMMUTABLE: Fee structure line has already been used for issued invoices; create a new revision.';
        END IF;
    END IF;

    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_protect_immutable_fee_structure_line ON fee_structures;
CREATE TRIGGER trg_protect_immutable_fee_structure_line
    BEFORE INSERT OR UPDATE OR DELETE ON fee_structures
    FOR EACH ROW EXECUTE FUNCTION erp_protect_immutable_fee_structure_line();
