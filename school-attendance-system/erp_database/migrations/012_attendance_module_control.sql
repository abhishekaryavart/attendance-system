-- ============================================================================
-- ERP Database Migration 012: Unified Attendance Module Control & Subscription Scopes
-- Target Database: erp_db (Configured via ERP_DATABASE_URL)
-- Depends on: 001_core.sql, 002_module_control.sql
--
-- Additive changes:
--   1. Adds modules.subscription_scope ('ATTENDANCE', 'ERP', 'SHARED') for DB-backed
--      module-to-subscription-scope mapping.
--   2. Adds school_subscriptions.subscription_scope ('ATTENDANCE', 'ERP') and replaces
--      uq_school_active_subscription with scope-aware uq_school_active_subscription_scope.
--   3. Ensures STAFF_ATTENDANCE parent module and its 6 attendance features exist.
--   4. Safely preserves & migrates any existing school_modules / school_features
--      entitlements from legacy QR_ATTENDANCE / FACE_ATTENDANCE before marking
--      those split modules is_active = FALSE (without deleting records).
-- ============================================================================

-- ============================================================================
-- 1. Database-Backed Module-to-Subscription Scope Mapping
-- ============================================================================

ALTER TABLE modules
    ADD COLUMN IF NOT EXISTS subscription_scope VARCHAR(20) NOT NULL DEFAULT 'ERP';

ALTER TABLE modules
    DROP CONSTRAINT IF EXISTS chk_modules_subscription_scope;

ALTER TABLE modules
    ADD CONSTRAINT chk_modules_subscription_scope
    CHECK (subscription_scope IN ('ATTENDANCE', 'ERP', 'SHARED'));

-- ============================================================================
-- 2. Independent Subscription Scopes on school_subscriptions
-- ============================================================================

ALTER TABLE school_subscriptions
    ADD COLUMN IF NOT EXISTS subscription_scope VARCHAR(20) NOT NULL DEFAULT 'ERP';

ALTER TABLE school_subscriptions
    DROP CONSTRAINT IF EXISTS chk_school_subscriptions_scope;

ALTER TABLE school_subscriptions
    ADD CONSTRAINT chk_school_subscriptions_scope
    CHECK (subscription_scope IN ('ATTENDANCE', 'ERP'));

-- Replace single-live-subscription-per-school constraint with scope-aware constraint
DROP INDEX IF EXISTS uq_school_active_subscription;

CREATE UNIQUE INDEX IF NOT EXISTS uq_school_active_subscription_scope
    ON school_subscriptions (school_id, subscription_scope)
    WHERE status IN ('TRIAL', 'ACTIVE', 'GRACE');

CREATE INDEX IF NOT EXISTS idx_school_subscriptions_school_scope_status
    ON school_subscriptions (school_id, subscription_scope, status);

COMMENT ON COLUMN school_subscriptions.subscription_scope IS
    'Independent entitlement domain: ATTENDANCE (Teacher/Staff Attendance) or ERP (ERP business modules).';

-- ============================================================================
-- 3. Unified Teacher & Staff Attendance Module (STAFF_ATTENDANCE) + 6 Features
-- ============================================================================

INSERT INTO modules (
    module_key, name, description, is_core, default_enabled, sort_order, is_active, subscription_scope
)
VALUES
    ('STAFF_ATTENDANCE', 'Teacher & Staff Attendance', 'Centralized teacher and staff QR/Face attendance module (replaces split QR_ATTENDANCE/FACE_ATTENDANCE)', TRUE, TRUE, 50, TRUE, 'ATTENDANCE'),
    ('QR_ATTENDANCE', 'QR Staff Attendance', 'DEPRECATED: Replaced by STAFF_ATTENDANCE -> DYNAMIC_QR_ATTENDANCE', TRUE, TRUE, 55, FALSE, 'ATTENDANCE'),
    ('FACE_ATTENDANCE', 'Face Staff Attendance', 'DEPRECATED: Replaced by STAFF_ATTENDANCE -> FACE_RECOGNITION_ATTENDANCE', FALSE, FALSE, 60, FALSE, 'ATTENDANCE')
ON CONFLICT (module_key) DO NOTHING;

-- Ensure scope mappings for all catalog modules (both existing and future seed inserts)
CREATE OR REPLACE FUNCTION erp_set_module_subscription_scope()
RETURNS TRIGGER AS $$
BEGIN
    IF NEW.module_key IN ('STAFF_ATTENDANCE', 'QR_ATTENDANCE', 'FACE_ATTENDANCE') THEN
        NEW.subscription_scope := 'ATTENDANCE';
    ELSIF NEW.module_key IN ('SCHOOL', 'STAFF', 'REPORTS', 'FILES') THEN
        NEW.subscription_scope := 'SHARED';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_modules_default_scope ON modules;
CREATE TRIGGER trg_modules_default_scope
    BEFORE INSERT ON modules
    FOR EACH ROW EXECUTE FUNCTION erp_set_module_subscription_scope();

UPDATE modules
SET subscription_scope = CASE
    WHEN module_key IN ('STAFF_ATTENDANCE', 'QR_ATTENDANCE', 'FACE_ATTENDANCE') THEN 'ATTENDANCE'
    WHEN module_key IN ('SCHOOL', 'STAFF', 'REPORTS', 'FILES') THEN 'SHARED'
    ELSE 'ERP'
END;

INSERT INTO features (module_id, feature_key, name, description, default_enabled)
VALUES
    ((SELECT id FROM modules WHERE module_key = 'STAFF_ATTENDANCE'), 'DYNAMIC_QR_ATTENDANCE',       'Dynamic QR Attendance',       'Dynamic QR generation and QR check-in/out attendance', TRUE),
    ((SELECT id FROM modules WHERE module_key = 'STAFF_ATTENDANCE'), 'FACE_RECOGNITION_ATTENDANCE', 'Face Recognition Attendance', 'Biometric face recognition staff attendance',           FALSE),
    ((SELECT id FROM modules WHERE module_key = 'STAFF_ATTENDANCE'), 'ATTENDANCE_HISTORY',          'Attendance History',          'Staff attendance history and daily logs',               TRUE),
    ((SELECT id FROM modules WHERE module_key = 'STAFF_ATTENDANCE'), 'ATTENDANCE_REPORTS',          'Attendance Reports',          'Daily, range, and monthly staff attendance reports',    TRUE),
    ((SELECT id FROM modules WHERE module_key = 'STAFF_ATTENDANCE'), 'ATTENDANCE_EXPORT',           'Excel/PDF Export',            'Export staff attendance and audit data to Excel/PDF',   TRUE),
    ((SELECT id FROM modules WHERE module_key = 'STAFF_ATTENDANCE'), 'ATTENDANCE_SETTINGS',         'Attendance Settings',         'School and per-teacher attendance timing rules',        TRUE)
ON CONFLICT (feature_key) DO NOTHING;

-- ============================================================================
-- 4. Safe Legacy QR_ATTENDANCE & FACE_ATTENDANCE Entitlement Migration
--    - Preserves all existing school-specific enabled/disabled states.
--    - Never overwrites already-configured STAFF_ATTENDANCE / new feature rows.
--    - Logs any conflicting configurations to platform_audit_logs.
--    - Deactivates QR_ATTENDANCE & FACE_ATTENDANCE only after migration.
-- ============================================================================

DO $$
DECLARE
    v_staff_att_id    UUID;
    v_qr_mod_id       UUID;
    v_face_mod_id     UUID;
    v_feat_qr_id      UUID;
    v_feat_face_id    UUID;
    v_school_rec      RECORD;
    v_qr_row          RECORD;
    v_face_row        RECORD;
    v_existing_parent RECORD;
    v_existing_feat   RECORD;
    v_parent_enabled  BOOLEAN;
    v_enabled_at      TIMESTAMPTZ;
    v_disabled_at     TIMESTAMPTZ;
    v_updated_by      UUID;
    v_migrated_count  INTEGER := 0;
    v_conflict_count  INTEGER := 0;
    v_actor_system    CONSTANT UUID := '00000000-0000-0000-0000-000000000012';
BEGIN
    SELECT id INTO v_staff_att_id FROM modules WHERE module_key = 'STAFF_ATTENDANCE';
    SELECT id INTO v_qr_mod_id    FROM modules WHERE module_key = 'QR_ATTENDANCE';
    SELECT id INTO v_face_mod_id  FROM modules WHERE module_key = 'FACE_ATTENDANCE';
    SELECT id INTO v_feat_qr_id   FROM features WHERE feature_key = 'DYNAMIC_QR_ATTENDANCE';
    SELECT id INTO v_feat_face_id FROM features WHERE feature_key = 'FACE_RECOGNITION_ATTENDANCE';

    -- Repoint any custom features/school_features attached directly to deprecated modules
    IF v_qr_mod_id IS NOT NULL OR v_face_mod_id IS NOT NULL THEN
        UPDATE features
        SET module_id = v_staff_att_id
        WHERE module_id IN (v_qr_mod_id, v_face_mod_id);

        UPDATE school_features
        SET module_id = v_staff_att_id
        WHERE module_id IN (v_qr_mod_id, v_face_mod_id);
    END IF;

    -- Migrate school-by-school entitlements for any school having QR_ATTENDANCE or FACE_ATTENDANCE rows
    FOR v_school_rec IN
        SELECT DISTINCT school_id
        FROM school_modules
        WHERE module_id IN (v_qr_mod_id, v_face_mod_id)
    LOOP
        SELECT * INTO v_qr_row
        FROM school_modules
        WHERE school_id = v_school_rec.school_id AND module_id = v_qr_mod_id;

        SELECT * INTO v_face_row
        FROM school_modules
        WHERE school_id = v_school_rec.school_id AND module_id = v_face_mod_id;

        v_parent_enabled := COALESCE(v_qr_row.is_enabled, FALSE) OR COALESCE(v_face_row.is_enabled, FALSE);
        v_enabled_at     := COALESCE(v_qr_row.enabled_at, v_face_row.enabled_at);
        v_disabled_at    := CASE WHEN v_parent_enabled THEN NULL ELSE COALESCE(v_qr_row.disabled_at, v_face_row.disabled_at) END;
        v_updated_by     := COALESCE(v_qr_row.updated_by, v_face_row.updated_by);

        SELECT * INTO v_existing_parent
        FROM school_modules
        WHERE school_id = v_school_rec.school_id AND module_id = v_staff_att_id;

        IF NOT FOUND THEN
            INSERT INTO school_modules (
                school_id, module_id, is_enabled, enabled_at, disabled_at, updated_by
            ) VALUES (
                v_school_rec.school_id, v_staff_att_id, v_parent_enabled, v_enabled_at, v_disabled_at, v_updated_by
            );
        ELSIF v_existing_parent.is_enabled <> v_parent_enabled THEN
            v_conflict_count := v_conflict_count + 1;
            IF NOT EXISTS (
                SELECT 1 FROM platform_audit_logs
                WHERE action = 'MIGRATION_012_ENTITLEMENT_CONFLICT'
                  AND target_id = v_school_rec.school_id
                  AND details->>'conflict' = 'STAFF_ATTENDANCE_PARENT_MISMATCH'
            ) THEN
                INSERT INTO platform_audit_logs (
                    actor_user_id, actor_role, action, category, result, severity,
                    target_type, target_id, details
                ) VALUES (
                    v_actor_system, 'MIGRATION', 'MIGRATION_012_ENTITLEMENT_CONFLICT', 'MIGRATION', 'BLOCKED', 'WARNING',
                    'SCHOOL', v_school_rec.school_id,
                    jsonb_build_object(
                        'conflict', 'STAFF_ATTENDANCE_PARENT_MISMATCH',
                        'preserved_is_enabled', v_existing_parent.is_enabled,
                        'legacy_derived_is_enabled', v_parent_enabled
                    )
                );
            END IF;
        END IF;

        -- Preserve QR_ATTENDANCE enabled/disabled state in DYNAMIC_QR_ATTENDANCE
        IF v_qr_row.id IS NOT NULL THEN
            SELECT * INTO v_existing_feat
            FROM school_features
            WHERE school_id = v_school_rec.school_id AND feature_key = 'DYNAMIC_QR_ATTENDANCE';

            IF NOT FOUND THEN
                INSERT INTO school_features (
                    school_id, module_id, feature_id, feature_key, is_enabled, config, updated_by
                ) VALUES (
                    v_school_rec.school_id, v_staff_att_id, v_feat_qr_id, 'DYNAMIC_QR_ATTENDANCE',
                    v_qr_row.is_enabled, jsonb_build_object('migrated_from', 'QR_ATTENDANCE'), v_qr_row.updated_by
                );
            ELSIF v_existing_feat.is_enabled <> v_qr_row.is_enabled THEN
                v_conflict_count := v_conflict_count + 1;
                INSERT INTO platform_audit_logs (
                    actor_user_id, actor_role, action, category, result, severity,
                    target_type, target_id, details
                ) VALUES (
                    v_actor_system, 'MIGRATION', 'MIGRATION_012_ENTITLEMENT_CONFLICT', 'MIGRATION', 'BLOCKED', 'WARNING',
                    'SCHOOL', v_school_rec.school_id,
                    jsonb_build_object(
                        'conflict', 'DYNAMIC_QR_ATTENDANCE_MISMATCH',
                        'preserved_is_enabled', v_existing_feat.is_enabled,
                        'legacy_qr_is_enabled', v_qr_row.is_enabled
                    )
                );
            END IF;
        END IF;

        -- Preserve FACE_ATTENDANCE enabled/disabled state in FACE_RECOGNITION_ATTENDANCE
        -- (Explicitly preserves TRUE even when catalog default_enabled is FALSE)
        IF v_face_row.id IS NOT NULL THEN
            SELECT * INTO v_existing_feat
            FROM school_features
            WHERE school_id = v_school_rec.school_id AND feature_key = 'FACE_RECOGNITION_ATTENDANCE';

            IF NOT FOUND THEN
                INSERT INTO school_features (
                    school_id, module_id, feature_id, feature_key, is_enabled, config, updated_by
                ) VALUES (
                    v_school_rec.school_id, v_staff_att_id, v_feat_face_id, 'FACE_RECOGNITION_ATTENDANCE',
                    v_face_row.is_enabled, jsonb_build_object('migrated_from', 'FACE_ATTENDANCE'), v_face_row.updated_by
                );
            ELSIF v_existing_feat.is_enabled <> v_face_row.is_enabled THEN
                v_conflict_count := v_conflict_count + 1;
                INSERT INTO platform_audit_logs (
                    actor_user_id, actor_role, action, category, result, severity,
                    target_type, target_id, details
                ) VALUES (
                    v_actor_system, 'MIGRATION', 'MIGRATION_012_ENTITLEMENT_CONFLICT', 'MIGRATION', 'BLOCKED', 'WARNING',
                    'SCHOOL', v_school_rec.school_id,
                    jsonb_build_object(
                        'conflict', 'FACE_RECOGNITION_ATTENDANCE_MISMATCH',
                        'preserved_is_enabled', v_existing_feat.is_enabled,
                        'legacy_face_is_enabled', v_face_row.is_enabled
                    )
                );
            END IF;
        END IF;

        v_migrated_count := v_migrated_count + 1;
    END LOOP;

    -- Deactivate split legacy modules ONLY after entitlement migration succeeds (never delete rows)
    UPDATE modules
    SET is_active = FALSE,
        description = CASE
            WHEN module_key = 'QR_ATTENDANCE' THEN 'DEPRECATED: Replaced by STAFF_ATTENDANCE -> DYNAMIC_QR_ATTENDANCE'
            WHEN module_key = 'FACE_ATTENDANCE' THEN 'DEPRECATED: Replaced by STAFF_ATTENDANCE -> FACE_RECOGNITION_ATTENDANCE'
            ELSE description
        END
    WHERE module_key IN ('QR_ATTENDANCE', 'FACE_ATTENDANCE');

    IF v_migrated_count > 0 OR v_conflict_count > 0 THEN
        INSERT INTO platform_audit_logs (
            actor_user_id, actor_role, action, category, result, severity, target_type, details
        ) VALUES (
            v_actor_system, 'MIGRATION', 'MIGRATION_012_COMPLETED', 'MIGRATION', 'SUCCESS', 'INFO',
            'MODULES',
            jsonb_build_object(
                'schools_migrated', v_migrated_count,
                'conflicts_detected', v_conflict_count
            )
        );
    END IF;
END $$;

