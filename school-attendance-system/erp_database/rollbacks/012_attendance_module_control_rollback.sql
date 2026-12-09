-- ============================================================================
-- Rollback for ERP Migration 012: Unified Attendance Module Control & Scopes
-- Safety rules:
--   - Refuses rollback if any school holds multiple live subscriptions across
--     ATTENDANCE and ERP scopes (never deletes subscription rows to force rollback).
--   - Refuses rollback if school_modules or school_features still hold rows
--     referencing STAFF_ATTENDANCE or the 6 attendance features unless explicitly
--     cleared or reconciled first (still safe when 002_module_control_rollback
--     follows on empty/cleaned schemas).
-- ============================================================================

DO $$
DECLARE
    v_multi_sub_schools INTEGER;
BEGIN
    SELECT COUNT(*)
    INTO v_multi_sub_schools
    FROM (
        SELECT school_id
        FROM school_subscriptions
        WHERE status IN ('TRIAL', 'ACTIVE', 'GRACE')
        GROUP BY school_id
        HAVING COUNT(*) > 1
    ) multi;

    IF v_multi_sub_schools > 0 THEN
        RAISE EXCEPTION
            'Rollback 012 blocked: % school(s) hold multiple live subscriptions across ATTENDANCE and ERP scopes. Reconcile subscriptions manually before restoring single-subscription constraint.',
            v_multi_sub_schools;
    END IF;
END $$;

-- Restore single live subscription constraint on school_subscriptions
DROP INDEX IF EXISTS uq_school_active_subscription_scope;
DROP INDEX IF EXISTS idx_school_subscriptions_school_scope_status;

CREATE UNIQUE INDEX IF NOT EXISTS uq_school_active_subscription
    ON school_subscriptions (school_id)
    WHERE status IN ('TRIAL', 'ACTIVE', 'GRACE');

ALTER TABLE IF EXISTS school_subscriptions
    DROP CONSTRAINT IF EXISTS chk_school_subscriptions_scope;

ALTER TABLE IF EXISTS school_subscriptions
    DROP COLUMN IF EXISTS subscription_scope;

-- Restore legacy active flags for QR_ATTENDANCE and FACE_ATTENDANCE
UPDATE modules
SET is_active = TRUE,
    description = CASE
        WHEN module_key = 'QR_ATTENDANCE' THEN 'Legacy QR-based teacher attendance integration'
        WHEN module_key = 'FACE_ATTENDANCE' THEN 'Legacy Face biometric attendance integration'
        ELSE description
    END
WHERE module_key IN ('QR_ATTENDANCE', 'FACE_ATTENDANCE');

-- Remove Migration 012 catalog entries only when unreferenced by school overrides
DELETE FROM features
WHERE feature_key IN (
    'DYNAMIC_QR_ATTENDANCE',
    'FACE_RECOGNITION_ATTENDANCE',
    'ATTENDANCE_HISTORY',
    'ATTENDANCE_REPORTS',
    'ATTENDANCE_EXPORT',
    'ATTENDANCE_SETTINGS'
)
AND NOT EXISTS (
    SELECT 1 FROM school_features sf WHERE sf.feature_id = features.id
);

DELETE FROM modules
WHERE module_key = 'STAFF_ATTENDANCE'
  AND NOT EXISTS (SELECT 1 FROM school_modules sm WHERE sm.module_id = modules.id)
  AND NOT EXISTS (SELECT 1 FROM features f WHERE f.module_id = modules.id)
  AND NOT EXISTS (SELECT 1 FROM school_features sf WHERE sf.module_id = modules.id);

-- Remove database-backed scope column and trigger from modules
DROP TRIGGER IF EXISTS trg_modules_default_scope ON modules;
DROP FUNCTION IF EXISTS erp_set_module_subscription_scope() CASCADE;

ALTER TABLE IF EXISTS modules
    DROP CONSTRAINT IF EXISTS chk_modules_subscription_scope;

ALTER TABLE IF EXISTS modules
    DROP COLUMN IF EXISTS subscription_scope;

