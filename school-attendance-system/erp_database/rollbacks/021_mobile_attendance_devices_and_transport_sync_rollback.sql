-- ============================================================================
-- ERP Proposed Rollback 021: Mobile Attendance Devices & Transport Sync Link
-- Status: PROPOSAL ONLY — STAGED IN erp_database/proposals/ (NOT APPLIED)
-- Guard Policy:
--   - Acquires ACCESS EXCLUSIVE table locks prior to guard checks.
--   - Refuses rollback unconditionally if any mobile_attendance_devices rows,
--     mobile_auth_nonces rows, or student_transport_assignments billing links exist.
--   - No destructive force override is permitted.
-- ============================================================================

BEGIN;

DO $$
DECLARE
    v_has_devices BOOLEAN := FALSE;
    v_has_nonces  BOOLEAN := FALSE;
    v_has_sta_col BOOLEAN := FALSE;
    v_device_cnt  BIGINT  := 0;
    v_nonce_cnt   BIGINT  := 0;
    v_linked_cnt  BIGINT  := 0;
BEGIN
    SELECT EXISTS (
        SELECT 1 FROM information_schema.tables
        WHERE table_schema = 'public' AND table_name = 'mobile_attendance_devices'
    ) INTO v_has_devices;

    SELECT EXISTS (
        SELECT 1 FROM information_schema.tables
        WHERE table_schema = 'public' AND table_name = 'mobile_auth_nonces'
    ) INTO v_has_nonces;

    SELECT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name = 'student_transport_assignments'
          AND column_name IN ('fee_head_id', 'synced_fee_assignment_id')
    ) INTO v_has_sta_col;

    -- Acquire ACCESS EXCLUSIVE locks prior to counting so no concurrent tx can insert during guard checks
    IF v_has_sta_col THEN
        EXECUTE 'LOCK TABLE student_transport_assignments IN ACCESS EXCLUSIVE MODE';
    END IF;
    IF v_has_devices THEN
        EXECUTE 'LOCK TABLE mobile_attendance_devices IN ACCESS EXCLUSIVE MODE';
    END IF;
    IF v_has_nonces THEN
        EXECUTE 'LOCK TABLE mobile_auth_nonces IN ACCESS EXCLUSIVE MODE';
    END IF;

    IF v_has_devices THEN
        EXECUTE 'SELECT COUNT(*) FROM mobile_attendance_devices' INTO v_device_cnt;
        IF v_device_cnt > 0 THEN
            RAISE EXCEPTION
                'MIGRATION_021_ROLLBACK_REFUSED: % record(s) exist in mobile_attendance_devices.',
                v_device_cnt;
        END IF;
    END IF;

    IF v_has_nonces THEN
        EXECUTE 'SELECT COUNT(*) FROM mobile_auth_nonces' INTO v_nonce_cnt;
        IF v_nonce_cnt > 0 THEN
            RAISE EXCEPTION
                'MIGRATION_021_ROLLBACK_REFUSED: % record(s) exist in mobile_auth_nonces.',
                v_nonce_cnt;
        END IF;
    END IF;

    IF v_has_sta_col THEN
        EXECUTE 'SELECT COUNT(*) FROM student_transport_assignments WHERE fee_head_id IS NOT NULL OR synced_fee_assignment_id IS NOT NULL'
            INTO v_linked_cnt;
        IF v_linked_cnt > 0 THEN
            RAISE EXCEPTION
                'MIGRATION_021_ROLLBACK_REFUSED: % student_transport_assignments row(s) hold billing ownership links.',
                v_linked_cnt;
        END IF;
    END IF;
END
$$;

DROP TRIGGER IF EXISTS trg_validate_transport_billing_link ON student_transport_assignments;
DROP FUNCTION IF EXISTS erp_validate_transport_billing_link();
DROP INDEX IF EXISTS uq_sta_synced_fee_assignment;

ALTER TABLE student_transport_assignments
    DROP CONSTRAINT IF EXISTS fk_sta_synced_sfa,
    DROP CONSTRAINT IF EXISTS fk_sta_fee_head,
    DROP COLUMN IF EXISTS synced_fee_assignment_id,
    DROP COLUMN IF EXISTS fee_head_id;

DROP TABLE IF EXISTS mobile_auth_nonces;
DROP TRIGGER IF EXISTS trg_validate_mobile_device_transition ON mobile_attendance_devices;
DROP FUNCTION IF EXISTS erp_validate_mobile_device_transition();
DROP TABLE IF EXISTS mobile_attendance_devices;

COMMIT;
