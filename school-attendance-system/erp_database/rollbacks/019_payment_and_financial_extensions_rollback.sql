-- ============================================================================
-- ERP Database Rollback 019: Payment & Financial Extensions
-- Reverses all schema changes introduced by Migration 019 in dependency-safe
-- reverse order inside a single transaction.
-- Unconditionally refuses rollback if any Migration 019 financial record or
-- metadata exists (no override flag).
-- Migration tracking remains exclusively managed by MigrationManager.
-- ============================================================================

BEGIN;

-- ============================================================================
-- LOCK & UNCONDITIONAL GUARD — Lock tables before inspecting financial state,
-- then abort unconditionally if any committed 019 financial history exists.
-- ============================================================================

DO $$
DECLARE
    v_cnt    BIGINT := 0;
    v_tmp    BIGINT := 0;
BEGIN
    -- Acquire ACCESS EXCLUSIVE locks in consistent order inside this transaction
    -- before evaluating guards so concurrent financial writes cannot slip in
    -- between guard checks and DDL drops/alters.
    IF to_regclass('public.advance_credit_applications') IS NOT NULL THEN
        LOCK TABLE public.advance_credit_applications IN ACCESS EXCLUSIVE MODE;
    END IF;
    IF to_regclass('public.cashier_daily_closings') IS NOT NULL THEN
        LOCK TABLE public.cashier_daily_closings IN ACCESS EXCLUSIVE MODE;
    END IF;
    IF to_regclass('public.fee_adjustments') IS NOT NULL THEN
        LOCK TABLE public.fee_adjustments IN ACCESS EXCLUSIVE MODE;
    END IF;
    IF to_regclass('public.id_counters') IS NOT NULL THEN
        LOCK TABLE public.id_counters IN ACCESS EXCLUSIVE MODE;
    END IF;
    IF to_regclass('public.id_entity_types') IS NOT NULL THEN
        LOCK TABLE public.id_entity_types IN ACCESS EXCLUSIVE MODE;
    END IF;
    IF to_regclass('public.payment_allocations') IS NOT NULL THEN
        LOCK TABLE public.payment_allocations IN ACCESS EXCLUSIVE MODE;
    END IF;
    IF to_regclass('public.payment_preview_batches') IS NOT NULL THEN
        LOCK TABLE public.payment_preview_batches IN ACCESS EXCLUSIVE MODE;
    END IF;
    IF to_regclass('public.payments') IS NOT NULL THEN
        LOCK TABLE public.payments IN ACCESS EXCLUSIVE MODE;
    END IF;
    IF to_regclass('public.receipts') IS NOT NULL THEN
        LOCK TABLE public.receipts IN ACCESS EXCLUSIVE MODE;
    END IF;
    IF to_regclass('public.refunds') IS NOT NULL THEN
        LOCK TABLE public.refunds IN ACCESS EXCLUSIVE MODE;
    END IF;
    IF to_regclass('public.student_advance_credits') IS NOT NULL THEN
        LOCK TABLE public.student_advance_credits IN ACCESS EXCLUSIVE MODE;
    END IF;

    -- Guard 1: advance credit applications (any row)
    IF to_regclass('public.advance_credit_applications') IS NOT NULL THEN
        SELECT COUNT(*) INTO v_tmp FROM advance_credit_applications;
        v_cnt := v_cnt + v_tmp;
    END IF;

    -- Guard 2: student advance credits (any row)
    IF to_regclass('public.student_advance_credits') IS NOT NULL THEN
        SELECT COUNT(*) INTO v_tmp FROM student_advance_credits;
        v_cnt := v_cnt + v_tmp;
    END IF;

    -- Guard 3: payment preview batches (all rows regardless of status)
    IF to_regclass('public.payment_preview_batches') IS NOT NULL THEN
        SELECT COUNT(*) INTO v_tmp FROM payment_preview_batches;
        v_cnt := v_cnt + v_tmp;
    END IF;

    -- Guard 4: cashier daily closings (any row)
    IF to_regclass('public.cashier_daily_closings') IS NOT NULL THEN
        SELECT COUNT(*) INTO v_tmp FROM cashier_daily_closings;
        v_cnt := v_cnt + v_tmp;
    END IF;

    -- Guard 5: receipts with populated 019 snapshots
    IF to_regclass('public.receipts') IS NOT NULL
       AND (
           SELECT COUNT(*) FROM information_schema.columns
           WHERE table_schema = 'public'
             AND table_name = 'receipts'
             AND column_name IN ('payment_snapshot', 'branding_snapshot')
       ) = 2 THEN
        SELECT COUNT(*) INTO v_tmp FROM receipts
        WHERE payment_snapshot IS DISTINCT FROM '{}'::jsonb
           OR branding_snapshot IS DISTINCT FROM '{}'::jsonb;
        v_cnt := v_cnt + v_tmp;
    END IF;

    -- Guard 6: payments using 019-only modes (NEFT, RTGS, IMPS, OTHER) or status (BOUNCED)
    IF to_regclass('public.payments') IS NOT NULL THEN
        SELECT COUNT(*) INTO v_tmp FROM payments
        WHERE payment_mode IN ('NEFT', 'RTGS', 'IMPS', 'OTHER')
           OR status = 'BOUNCED';
        v_cnt := v_cnt + v_tmp;
    END IF;

    -- Guard 7: payments with any populated 019 column
    IF to_regclass('public.payments') IS NOT NULL
       AND (
           SELECT COUNT(*) FROM information_schema.columns
           WHERE table_schema = 'public'
             AND table_name = 'payments'
             AND column_name IN (
                 'academic_year_id',
                 'refunded_amount',
                 'reversed_at',
                 'reversed_by',
                 'reversal_reason',
                 'reversal_idempotency_key',
                 'deposit_date',
                 'cleared_date',
                 'cleared_at',
                 'cleared_by',
                 'clearance_idempotency_key',
                 'bounced_date',
                 'bounced_at',
                 'bounced_by',
                 'bounce_reason',
                 'bounce_idempotency_key',
                 'pending_allocation_plan'
             )
       ) = 17 THEN
        SELECT COUNT(*) INTO v_tmp FROM payments
        WHERE academic_year_id IS NOT NULL
           OR refunded_amount IS DISTINCT FROM 0.00
           OR reversed_at IS NOT NULL
           OR reversed_by IS NOT NULL
           OR reversal_reason IS NOT NULL
           OR reversal_idempotency_key IS NOT NULL
           OR deposit_date IS NOT NULL
           OR cleared_date IS NOT NULL
           OR cleared_at IS NOT NULL
           OR cleared_by IS NOT NULL
           OR clearance_idempotency_key IS NOT NULL
           OR bounced_date IS NOT NULL
           OR bounced_at IS NOT NULL
           OR bounced_by IS NOT NULL
           OR bounce_reason IS NOT NULL
           OR bounce_idempotency_key IS NOT NULL
           OR pending_allocation_plan IS NOT NULL;
        v_cnt := v_cnt + v_tmp;
    END IF;

    -- Guard 8: refunds using 019-only modes (NEFT, RTGS, IMPS, OTHER)
    IF to_regclass('public.refunds') IS NOT NULL THEN
        SELECT COUNT(*) INTO v_tmp FROM refunds
        WHERE refund_mode IN ('NEFT', 'RTGS', 'IMPS', 'OTHER');
        v_cnt := v_cnt + v_tmp;
    END IF;

    -- Guard 9: refunds with any populated 019 column
    IF to_regclass('public.refunds') IS NOT NULL
       AND (
           SELECT COUNT(*) FROM information_schema.columns
           WHERE table_schema = 'public'
             AND table_name = 'refunds'
             AND column_name IN (
                 'idempotency_key',
                 'completed_by',
                 'rejected_by',
                 'rejected_at',
                 'rejection_reason'
             )
       ) = 5 THEN
        SELECT COUNT(*) INTO v_tmp FROM refunds
        WHERE idempotency_key IS NOT NULL
           OR completed_by IS NOT NULL
           OR rejected_by IS NOT NULL
           OR rejected_at IS NOT NULL
           OR rejection_reason IS NOT NULL;
        v_cnt := v_cnt + v_tmp;
    END IF;

    -- Guard 10: fee_adjustments with any populated 019 column
    IF to_regclass('public.fee_adjustments') IS NOT NULL
       AND (
           SELECT COUNT(*) FROM information_schema.columns
           WHERE table_schema = 'public'
             AND table_name = 'fee_adjustments'
             AND column_name IN (
                 'idempotency_key',
                 'rejected_by',
                 'rejected_at',
                 'rejection_reason'
             )
       ) = 4 THEN
        SELECT COUNT(*) INTO v_tmp FROM fee_adjustments
        WHERE idempotency_key IS NOT NULL
           OR rejected_by IS NOT NULL
           OR rejected_at IS NOT NULL
           OR rejection_reason IS NOT NULL;
        v_cnt := v_cnt + v_tmp;
    END IF;

    -- Guard 11: CASHIER_CLOSING IDs already allocated (id_counters row exists)
    IF to_regclass('public.id_counters') IS NOT NULL THEN
        SELECT COUNT(*) INTO v_tmp FROM id_counters
        WHERE entity_type = 'CASHIER_CLOSING';
        v_cnt := v_cnt + v_tmp;
    END IF;

    IF v_cnt > 0 THEN
        RAISE EXCEPTION
            'Rollback 019 unconditionally blocked: % Migration 019 financial record(s) or metadata item(s) exist.',
            v_cnt;
    END IF;
END $$;

-- ============================================================================
-- Step 1 — Drop 019-specific triggers (child tables first; functions after tables)
-- ============================================================================

-- payment_allocations: guard + deferred sum (restore 007 version below)
DROP TRIGGER IF EXISTS trg_guard_cheque_state_alloc ON payment_allocations;
DROP TRIGGER IF EXISTS trg_validate_payment_allocation ON payment_allocations;
DROP TRIGGER IF EXISTS trg_verify_payment_sum_on_alloc ON payment_allocations;

-- student_advance_credits
DROP TRIGGER IF EXISTS trg_verify_advance_sum_on_credit ON student_advance_credits;
DROP TRIGGER IF EXISTS trg_guard_cheque_state_sac ON student_advance_credits;
DROP TRIGGER IF EXISTS trg_validate_advance_credit_creation ON student_advance_credits;
DROP TRIGGER IF EXISTS trg_student_advance_credits_updated_at ON student_advance_credits;

-- advance_credit_applications
DROP TRIGGER IF EXISTS trg_verify_advance_sum_on_app ON advance_credit_applications;
DROP TRIGGER IF EXISTS trg_advance_credit_applications_immutable ON advance_credit_applications;
DROP TRIGGER IF EXISTS trg_validate_advance_application ON advance_credit_applications;

-- payments
DROP TRIGGER IF EXISTS trg_reject_new_online_gateway ON payments;
DROP TRIGGER IF EXISTS trg_guard_payment_status_revert ON payments;
DROP TRIGGER IF EXISTS trg_prevent_payment_reversal_refund_overlap ON payments;
DROP TRIGGER IF EXISTS trg_verify_payment_sum_on_payment ON payments;

-- receipts
DROP TRIGGER IF EXISTS trg_guard_cheque_state_receipts ON receipts;
DROP TRIGGER IF EXISTS trg_protect_receipt_immutability ON receipts;

-- refunds
DROP TRIGGER IF EXISTS trg_validate_refund_integrity ON refunds;

-- fee_adjustments
DROP TRIGGER IF EXISTS trg_validate_fee_adjustment ON fee_adjustments;

-- payment_preview_batches
DROP TRIGGER IF EXISTS trg_payment_preview_batches_updated_at ON payment_preview_batches;

-- cashier_daily_closings
DROP TRIGGER IF EXISTS trg_protect_cashier_daily_closing ON cashier_daily_closings;
DROP TRIGGER IF EXISTS trg_cashier_daily_closings_updated_at ON cashier_daily_closings;

-- ============================================================================
-- Step 2 — Drop 019-specific tables (child-to-parent order)
-- ============================================================================

DROP TABLE IF EXISTS advance_credit_applications;
DROP TABLE IF EXISTS student_advance_credits;
DROP TABLE IF EXISTS payment_preview_batches;
DROP TABLE IF EXISTS cashier_daily_closings;

-- ============================================================================
-- Step 3 — Drop 019-specific functions
-- ============================================================================

DROP FUNCTION IF EXISTS erp_verify_advance_utilization_sum();
DROP FUNCTION IF EXISTS erp_validate_advance_application();
DROP FUNCTION IF EXISTS erp_validate_advance_credit_creation();
DROP FUNCTION IF EXISTS erp_validate_payment_allocation();
DROP FUNCTION IF EXISTS erp_validate_refund_integrity();
DROP FUNCTION IF EXISTS erp_validate_fee_adjustment();
DROP FUNCTION IF EXISTS erp_prevent_payment_reversal_refund_overlap();
DROP FUNCTION IF EXISTS erp_guard_cheque_state();
DROP FUNCTION IF EXISTS erp_reject_new_online_gateway();
DROP FUNCTION IF EXISTS erp_protect_cashier_daily_closing();

-- erp_protect_receipt_immutability: drop 019 version — receipts table remains
DROP FUNCTION IF EXISTS erp_protect_receipt_immutability();

-- erp_verify_payment_allocation_sum: drop 019 version — restored to 007 below
DROP FUNCTION IF EXISTS erp_verify_payment_allocation_sum();

-- ============================================================================
-- Step 4 — Drop 019-specific indexes
-- ============================================================================

DROP INDEX IF EXISTS uq_payments_clearance_idemp;
DROP INDEX IF EXISTS uq_payments_bounce_idemp;
DROP INDEX IF EXISTS uq_payments_reversal_idemp;

-- ============================================================================
-- Step 5 — Remove 019 columns from payments
-- (Must drop constraints that reference them first)
-- ============================================================================

ALTER TABLE payments
    DROP CONSTRAINT IF EXISTS chk_payments_payment_mode,
    DROP CONSTRAINT IF EXISTS chk_payments_status,
    DROP CONSTRAINT IF EXISTS chk_payments_refund_amount,
    DROP CONSTRAINT IF EXISTS chk_payments_refund_reversal_exclusive,
    DROP CONSTRAINT IF EXISTS fk_payments_academic_year;

-- Drop 019-only columns
ALTER TABLE payments
    DROP COLUMN IF EXISTS academic_year_id,
    DROP COLUMN IF EXISTS refunded_amount,
    DROP COLUMN IF EXISTS reversed_at,
    DROP COLUMN IF EXISTS reversed_by,
    DROP COLUMN IF EXISTS reversal_reason,
    DROP COLUMN IF EXISTS reversal_idempotency_key,
    DROP COLUMN IF EXISTS deposit_date,
    DROP COLUMN IF EXISTS cleared_date,
    DROP COLUMN IF EXISTS cleared_at,
    DROP COLUMN IF EXISTS cleared_by,
    DROP COLUMN IF EXISTS clearance_idempotency_key,
    DROP COLUMN IF EXISTS bounced_date,
    DROP COLUMN IF EXISTS bounced_at,
    DROP COLUMN IF EXISTS bounced_by,
    DROP COLUMN IF EXISTS bounce_reason,
    DROP COLUMN IF EXISTS bounce_idempotency_key,
    DROP COLUMN IF EXISTS pending_allocation_plan;

-- Restore original 007 payment_mode CHECK (CASH, UPI, CARD, BANK_TRANSFER, CHEQUE, ONLINE_GATEWAY)
ALTER TABLE payments
    ADD CONSTRAINT payments_payment_mode_check
        CHECK (payment_mode IN ('CASH', 'UPI', 'CARD', 'BANK_TRANSFER', 'CHEQUE', 'ONLINE_GATEWAY'));

-- Restore original 007 status CHECK (without BOUNCED)
ALTER TABLE payments
    ADD CONSTRAINT payments_status_check
        CHECK (status IN ('COMPLETED', 'PENDING', 'FAILED', 'REVERSED', 'REFUNDED', 'PARTIALLY_REFUNDED'));

-- ============================================================================
-- Step 6 — Remove 019 columns from refunds
-- ============================================================================

DROP INDEX IF EXISTS uq_refunds_school_idemp;

ALTER TABLE refunds
    DROP CONSTRAINT IF EXISTS chk_refunds_refund_mode;

ALTER TABLE refunds
    DROP COLUMN IF EXISTS idempotency_key,
    DROP COLUMN IF EXISTS completed_by,
    DROP COLUMN IF EXISTS rejected_by,
    DROP COLUMN IF EXISTS rejected_at,
    DROP COLUMN IF EXISTS rejection_reason;

-- Restore original 007 refund_mode CHECK
ALTER TABLE refunds
    ADD CONSTRAINT refunds_refund_mode_check
        CHECK (refund_mode IN ('CASH', 'BANK_TRANSFER', 'UPI', 'CHEQUE_REVERSAL'));

-- ============================================================================
-- Step 7 — Remove 019 columns from fee_adjustments
-- ============================================================================

DROP INDEX IF EXISTS uq_fee_adjustments_school_idemp;

ALTER TABLE fee_adjustments
    DROP COLUMN IF EXISTS idempotency_key,
    DROP COLUMN IF EXISTS rejected_by,
    DROP COLUMN IF EXISTS rejected_at,
    DROP COLUMN IF EXISTS rejection_reason;

-- ============================================================================
-- Step 8 — Remove 019 snapshot columns from receipts
-- ============================================================================

ALTER TABLE receipts
    DROP COLUMN IF EXISTS branding_snapshot,
    DROP COLUMN IF EXISTS payment_snapshot;

-- ============================================================================
-- Step 9 — Remove CASHIER_CLOSING entity type only if no IDs were allocated
-- (Guard already blocked rollback when id_counters row exists; safe to remove here)
-- ============================================================================

DELETE FROM id_entity_types
WHERE entity_type = 'CASHIER_CLOSING'
  AND NOT EXISTS (
      SELECT 1 FROM id_counters WHERE entity_type = 'CASHIER_CLOSING'
  );

-- ============================================================================
-- Step 10 — Restore original 007 erp_verify_payment_allocation_sum()
-- (Original: exempts only PENDING/FAILED; has no cleared_at column reference)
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

-- Restore 007 deferred constraint triggers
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

COMMIT;

-- ============================================================================
-- Migration tracking remains exclusively managed by MigrationManager via
-- erp_schema_migrations. No INSERT or DELETE here.
-- ============================================================================
