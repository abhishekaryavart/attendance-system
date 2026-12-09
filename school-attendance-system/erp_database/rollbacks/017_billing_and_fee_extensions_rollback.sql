-- ============================================================================
-- ERP Database Rollback 017: Step 8 Billing & Fee Structure Extensions
-- Refuses destructive rollback when new 017 financial data or extensions exist
-- unless SET LOCAL erp.allow_destructive_017_rollback = 'YES' is explicitly set.
-- ============================================================================

DO $$
DECLARE
    v_allow      TEXT;
    v_cnt        BIGINT := 0;
    v_tmp        BIGINT := 0;
BEGIN
    v_allow := current_setting('erp.allow_destructive_017_rollback', TRUE);

    IF to_regclass('public.student_fee_assignments') IS NOT NULL THEN
        SELECT COUNT(*) INTO v_tmp FROM student_fee_assignments;
        v_cnt := v_cnt + v_tmp;
    END IF;
    IF to_regclass('public.invoice_late_fee_applications') IS NOT NULL THEN
        SELECT COUNT(*) INTO v_tmp FROM invoice_late_fee_applications;
        v_cnt := v_cnt + v_tmp;
    END IF;
    IF to_regclass('public.invoice_generation_batches') IS NOT NULL THEN
        SELECT COUNT(*) INTO v_tmp FROM invoice_generation_batches;
        v_cnt := v_cnt + v_tmp;
    END IF;
    IF to_regclass('public.late_fee_rules') IS NOT NULL THEN
        SELECT COUNT(*) INTO v_tmp FROM late_fee_rules;
        v_cnt := v_cnt + v_tmp;
    END IF;
    IF to_regclass('public.billing_periods') IS NOT NULL THEN
        SELECT COUNT(*) INTO v_tmp FROM billing_periods;
        v_cnt := v_cnt + v_tmp;
    END IF;
    IF to_regclass('public.school_billing_policies') IS NOT NULL THEN
        SELECT COUNT(*) INTO v_tmp FROM school_billing_policies;
        v_cnt := v_cnt + v_tmp;
    END IF;
    IF to_regclass('public.fee_structure_sets') IS NOT NULL THEN
        SELECT COUNT(*) INTO v_tmp FROM fee_structure_sets;
        v_cnt := v_cnt + v_tmp;
    END IF;

    SELECT COUNT(*) INTO v_tmp FROM fee_heads
    WHERE category IN ('COMPUTER', 'DEVELOPMENT', 'SPORTS', 'HOSTEL', 'LATE_FEE')
       OR frequency IN ('EXAM_SPECIFIC', 'CUSTOM');
    v_cnt := v_cnt + v_tmp;

    SELECT COUNT(*) INTO v_tmp FROM fee_invoice_items
    WHERE billing_obligation_key IS NOT NULL OR source_structure_id IS NOT NULL;
    v_cnt := v_cnt + v_tmp;

    SELECT COUNT(*) INTO v_tmp FROM student_fee_discounts
    WHERE concession_category <> 'SPECIAL' OR status <> 'APPROVED';
    v_cnt := v_cnt + v_tmp;

    IF v_cnt > 0 AND COALESCE(v_allow, '') <> 'YES' THEN
        RAISE EXCEPTION
            'Rollback 017 blocked: % Step 8 billing/extension record(s) exist. Set erp.allow_destructive_017_rollback = YES to override.',
            v_cnt;
    END IF;
END $$;

-- Drop triggers & functions introduced by 017
DROP TRIGGER IF EXISTS trg_protect_immutable_fee_structure_line ON fee_structures;
DROP FUNCTION IF EXISTS erp_protect_immutable_fee_structure_line();

DROP TRIGGER IF EXISTS trg_propagate_invoice_void_items ON fee_invoices;
DROP FUNCTION IF EXISTS erp_propagate_invoice_void_items();

DROP TRIGGER IF EXISTS trg_enforce_fee_invoice_immutability ON fee_invoices;
DROP FUNCTION IF EXISTS erp_enforce_fee_invoice_immutability();

DROP TRIGGER IF EXISTS trg_sync_fee_invoice_item_scope ON fee_invoice_items;
DROP FUNCTION IF EXISTS erp_sync_fee_invoice_item_scope();

DROP TRIGGER IF EXISTS trg_validate_late_fee_application ON invoice_late_fee_applications;
DROP FUNCTION IF EXISTS erp_validate_late_fee_application();

DROP TRIGGER IF EXISTS trg_validate_student_fee_assignment ON student_fee_assignments;
DROP FUNCTION IF EXISTS erp_validate_student_fee_assignment();

DROP TRIGGER IF EXISTS trg_validate_fee_structure_set ON fee_structure_sets;
DROP FUNCTION IF EXISTS erp_validate_fee_structure_set();

DROP TRIGGER IF EXISTS trg_validate_billing_period ON billing_periods;
DROP FUNCTION IF EXISTS erp_validate_billing_period();

-- Drop unique indexes & columns on fee_invoice_items & fee_invoices
DROP INDEX IF EXISTS uq_fii_active_obligation;
DROP INDEX IF EXISTS uq_fii_active_one_time_head;
ALTER TABLE fee_invoice_items
    DROP CONSTRAINT IF EXISTS fk_fii_source_structure,
    DROP CONSTRAINT IF EXISTS fk_fii_source_structure_set,
    DROP CONSTRAINT IF EXISTS fk_fii_source_assignment,
    DROP COLUMN IF EXISTS student_id,
    DROP COLUMN IF EXISTS academic_year_id,
    DROP COLUMN IF EXISTS fee_head_code,
    DROP COLUMN IF EXISTS fee_head_name,
    DROP COLUMN IF EXISTS fee_frequency,
    DROP COLUMN IF EXISTS billing_obligation_key,
    DROP COLUMN IF EXISTS is_one_time_charge,
    DROP COLUMN IF EXISTS is_active_charge,
    DROP COLUMN IF EXISTS source_structure_id,
    DROP COLUMN IF EXISTS source_structure_set_id,
    DROP COLUMN IF EXISTS source_assignment_id,
    DROP COLUMN IF EXISTS concession_snapshot,
    DROP COLUMN IF EXISTS calculation_snapshot;

DROP INDEX IF EXISTS uq_fee_invoices_school_idemp;
ALTER TABLE fee_invoices
    DROP CONSTRAINT IF EXISTS fk_fi_billing_period,
    DROP CONSTRAINT IF EXISTS fk_fi_structure_set,
    DROP CONSTRAINT IF EXISTS fk_fi_gen_batch,
    DROP CONSTRAINT IF EXISTS fk_fi_pdf_file,
    DROP COLUMN IF EXISTS billing_period_id,
    DROP COLUMN IF EXISTS structure_set_id,
    DROP COLUMN IF EXISTS generation_batch_id,
    DROP COLUMN IF EXISTS idempotency_key,
    DROP COLUMN IF EXISTS pdf_file_id,
    DROP COLUMN IF EXISTS calculation_policy_snapshot,
    DROP COLUMN IF EXISTS previous_outstanding_snapshot;

DROP TABLE IF EXISTS invoice_generation_batches;
DROP TABLE IF EXISTS invoice_late_fee_applications;
DROP TABLE IF EXISTS late_fee_rules;

DROP INDEX IF EXISTS idx_sfd_status_lookup;
ALTER TABLE student_fee_discounts
    DROP CONSTRAINT IF EXISTS chk_sfd_category,
    DROP CONSTRAINT IF EXISTS chk_sfd_status,
    DROP CONSTRAINT IF EXISTS chk_sfd_dates,
    DROP CONSTRAINT IF EXISTS chk_sfd_no_self_sibling,
    DROP CONSTRAINT IF EXISTS uq_sfd_school_id,
    DROP CONSTRAINT IF EXISTS fk_sfd_guardian,
    DROP CONSTRAINT IF EXISTS fk_sfd_sibling,
    DROP CONSTRAINT IF EXISTS fk_sfd_staff,
    DROP COLUMN IF EXISTS concession_category,
    DROP COLUMN IF EXISTS status,
    DROP COLUMN IF EXISTS requested_by,
    DROP COLUMN IF EXISTS approved_at,
    DROP COLUMN IF EXISTS rejected_reason,
    DROP COLUMN IF EXISTS linked_guardian_id,
    DROP COLUMN IF EXISTS sibling_student_id,
    DROP COLUMN IF EXISTS linked_staff_id,
    DROP COLUMN IF EXISTS stacking_order,
    DROP COLUMN IF EXISTS is_stackable,
    DROP COLUMN IF EXISTS max_discount_amount,
    DROP COLUMN IF EXISTS effective_from,
    DROP COLUMN IF EXISTS effective_to;

DROP TABLE IF EXISTS student_fee_assignments;

DROP INDEX IF EXISTS uq_fee_structures_set_head;
DROP INDEX IF EXISTS uq_fee_structures_legacy_unique;
ALTER TABLE fee_structures
    DROP CONSTRAINT IF EXISTS chk_fs_dates,
    DROP CONSTRAINT IF EXISTS fk_fs_structure_set,
    DROP COLUMN IF EXISTS structure_set_id,
    DROP COLUMN IF EXISTS is_optional,
    DROP COLUMN IF EXISTS installment_count,
    DROP COLUMN IF EXISTS installment_config,
    DROP COLUMN IF EXISTS effective_from,
    DROP COLUMN IF EXISTS effective_to;

ALTER TABLE fee_structures
    DROP CONSTRAINT IF EXISTS uq_fee_structures_unique;
ALTER TABLE fee_structures
    ADD CONSTRAINT uq_fee_structures_unique UNIQUE (school_id, academic_year_id, class_id, fee_head_id);

DROP TABLE IF EXISTS fee_structure_sets;
DROP TABLE IF EXISTS billing_periods;
DROP TABLE IF EXISTS school_billing_policies;

-- Authorized destructive rollback (`erp.allow_destructive_017_rollback = 'YES'`) removes unreferenced 017 heads
DELETE FROM fee_heads
WHERE category IN ('COMPUTER', 'DEVELOPMENT', 'SPORTS', 'HOSTEL', 'LATE_FEE')
   OR frequency IN ('EXAM_SPECIFIC', 'CUSTOM');

ALTER TABLE fee_heads
    DROP CONSTRAINT IF EXISTS chk_fee_heads_category,
    DROP CONSTRAINT IF EXISTS chk_fee_heads_frequency,
    DROP COLUMN IF EXISTS description;
ALTER TABLE fee_heads
    ADD CONSTRAINT fee_heads_category_check
        CHECK (category IN ('TUITION', 'ADMISSION', 'EXAM', 'TRANSPORT', 'LAB', 'LIBRARY', 'ANNUAL', 'OTHER')),
    ADD CONSTRAINT fee_heads_frequency_check
        CHECK (frequency IN ('MONTHLY', 'QUARTERLY', 'HALF_YEARLY', 'ANNUAL', 'ONE_TIME'));
