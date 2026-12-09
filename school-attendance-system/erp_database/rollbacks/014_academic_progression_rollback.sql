-- ============================================================================
-- Rollback for ERP Migration 014: Class Progression & Historical Teacher Assignments
--
-- SAFE DESTRUCTIVE ROLLBACK GUARD:
-- Refuses to silently discard populated progression configuration (next_class_id
-- or is_terminal = TRUE) or class_teacher_assignments history unless explicit
-- maintenance reconciliation clears them first (or session sets
-- SET LOCAL erp.allow_destructive_014_rollback = 'YES').
-- ============================================================================

DO $$
DECLARE
    v_allow          TEXT;
    v_prog_count     BIGINT := 0;
    v_cta_count      BIGINT := 0;
BEGIN
    v_allow := COALESCE(current_setting('erp.allow_destructive_014_rollback', true), '');

    IF v_allow <> 'YES' THEN
        IF EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'classes' AND column_name = 'next_class_id'
        ) THEN
            SELECT COUNT(*) INTO v_prog_count
            FROM classes
            WHERE next_class_id IS NOT NULL OR is_terminal = TRUE;
        END IF;

        IF to_regclass('public.class_teacher_assignments') IS NOT NULL THEN
            SELECT COUNT(*) INTO v_cta_count
            FROM class_teacher_assignments;
        END IF;

        IF v_prog_count > 0 OR v_cta_count > 0 THEN
            RAISE EXCEPTION
                'Refusing destructive rollback of Migration 014: populated class progression rows (%) or class_teacher_assignments rows (%) exist. Reconcile/export before rollback.',
                v_prog_count, v_cta_count;
        END IF;
    END IF;
END $$;

DROP TRIGGER IF EXISTS trg_cta_validate_assignment ON class_teacher_assignments;
DROP TRIGGER IF EXISTS trg_cta_updated_at ON class_teacher_assignments;
DROP INDEX IF EXISTS idx_cta_school_teacher_year;
DROP INDEX IF EXISTS idx_cta_school_year_section;
DROP INDEX IF EXISTS uq_cta_one_active_per_section_year;
DROP TABLE IF EXISTS class_teacher_assignments;
DROP FUNCTION IF EXISTS erp_validate_class_teacher_assignment() CASCADE;

ALTER TABLE IF EXISTS sections
    DROP CONSTRAINT IF EXISTS uq_sections_school_class_id;

DROP TRIGGER IF EXISTS trg_classes_validate_progression ON classes;
DROP INDEX IF EXISTS idx_classes_school_next_class;
ALTER TABLE IF EXISTS classes
    DROP CONSTRAINT IF EXISTS chk_classes_terminal_no_next;
ALTER TABLE IF EXISTS classes
    DROP CONSTRAINT IF EXISTS chk_classes_no_self_next;
ALTER TABLE IF EXISTS classes
    DROP CONSTRAINT IF EXISTS fk_classes_next_class;
ALTER TABLE IF EXISTS classes
    DROP COLUMN IF EXISTS is_terminal,
    DROP COLUMN IF EXISTS next_class_id;
DROP FUNCTION IF EXISTS erp_validate_class_progression() CASCADE;
