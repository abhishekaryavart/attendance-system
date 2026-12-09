-- ============================================================================
-- Rollback for ERP Migration 015: Student Management Extensions
--
-- SAFE DESTRUCTIVE ROLLBACK GUARD:
-- Refuses to silently discard populated student extensions (admission_no,
-- contact/lifecycle fields), ended guardian relationship history, promotion
-- decisions, or import preview/idempotency metadata unless explicitly
-- cleared/archived first or SET LOCAL erp.allow_destructive_015_rollback = 'YES'.
-- ============================================================================

DO $$
DECLARE
    v_allow      TEXT;
    v_stu_cnt    BIGINT := 0;
    v_sg_cnt     BIGINT := 0;
    v_enr_cnt    BIGINT := 0;
    v_imp_cnt    BIGINT := 0;
    v_sg_dup     BIGINT := 0;
BEGIN
    v_allow := COALESCE(current_setting('erp.allow_destructive_015_rollback', true), '');

    IF v_allow <> 'YES' THEN
        IF EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'students' AND column_name = 'admission_no'
        ) THEN
            SELECT COUNT(*) INTO v_stu_cnt
            FROM students
            WHERE admission_no IS NOT NULL
               OR mobile IS NOT NULL
               OR email IS NOT NULL
               OR previous_school IS NOT NULL
               OR lifecycle_effective_date IS NOT NULL
               OR lifecycle_reason IS NOT NULL;
        END IF;

        IF EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'student_guardians' AND column_name = 'is_active'
        ) THEN
            SELECT COUNT(*) INTO v_sg_cnt FROM student_guardians WHERE is_active = FALSE OR end_reason IS NOT NULL;
            SELECT COUNT(*) INTO v_sg_dup FROM (
                SELECT school_id, student_id, guardian_id
                FROM student_guardians
                GROUP BY school_id, student_id, guardian_id
                HAVING COUNT(*) > 1
            ) d;
        END IF;

        IF EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'student_enrollments' AND column_name = 'promotion_decision'
        ) THEN
            SELECT COUNT(*) INTO v_enr_cnt
            FROM student_enrollments
            WHERE promotion_decision IS NOT NULL
               OR promotion_remarks IS NOT NULL
               OR promoted_by IS NOT NULL
               OR promoted_at IS NOT NULL
               OR decision_updated_at IS NOT NULL;
        END IF;

        IF EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'student_import_batches' AND column_name = 'preview_hash'
        ) THEN
            SELECT COUNT(*) INTO v_imp_cnt
            FROM student_import_batches
            WHERE preview_hash IS NOT NULL OR preview_expires_at IS NOT NULL OR idempotency_key IS NOT NULL;
        END IF;

        IF v_stu_cnt > 0 OR v_sg_cnt > 0 OR v_sg_dup > 0 OR v_enr_cnt > 0 OR v_imp_cnt > 0 THEN
            RAISE EXCEPTION
                'Refusing destructive rollback of Migration 015: populated student(%), guardian_history(%/dup:%), enrollment_decisions(%), or import_meta(%) rows exist.',
                v_stu_cnt, v_sg_cnt, v_sg_dup, v_enr_cnt, v_imp_cnt;
        END IF;
    END IF;
END $$;

DROP INDEX IF EXISTS uq_import_batches_school_idempotency;
ALTER TABLE IF EXISTS student_import_batches
    DROP COLUMN IF EXISTS idempotency_key,
    DROP COLUMN IF EXISTS preview_expires_at,
    DROP COLUMN IF EXISTS preview_hash;

DROP TRIGGER IF EXISTS trg_student_enrollments_integrity ON student_enrollments;
DROP FUNCTION IF EXISTS erp_validate_student_enrollment_integrity() CASCADE;
DROP INDEX IF EXISTS uq_enrollments_class_roll_no;
DROP INDEX IF EXISTS uq_enrollments_section_roll_no;
ALTER TABLE IF EXISTS student_enrollments
    DROP CONSTRAINT IF EXISTS chk_enrollments_decision_consistency,
    DROP CONSTRAINT IF EXISTS chk_enrollments_roll_no_nonblank,
    DROP CONSTRAINT IF EXISTS chk_enrollments_promotion_decision;
ALTER TABLE IF EXISTS student_enrollments
    DROP COLUMN IF EXISTS decision_updated_at,
    DROP COLUMN IF EXISTS promoted_at,
    DROP COLUMN IF EXISTS promoted_by,
    DROP COLUMN IF EXISTS promotion_remarks,
    DROP COLUMN IF EXISTS promotion_decision;

DROP INDEX IF EXISTS idx_student_guardians_student_history;
DROP INDEX IF EXISTS uq_student_guardians_active_pair;
ALTER TABLE IF EXISTS student_guardians
    DROP CONSTRAINT IF EXISTS chk_sg_inactive_not_active_contact,
    DROP CONSTRAINT IF EXISTS chk_sg_ended_consistency;
ALTER TABLE IF EXISTS student_guardians
    DROP COLUMN IF EXISTS end_reason,
    DROP COLUMN IF EXISTS ended_by,
    DROP COLUMN IF EXISTS ended_at,
    DROP COLUMN IF EXISTS is_active;

DO $$
BEGIN
    IF to_regclass('public.student_guardians') IS NOT NULL
       AND NOT EXISTS (
           SELECT 1 FROM pg_constraint WHERE conname = 'uq_student_guardians_pair' AND conrelid = 'student_guardians'::regclass
       ) THEN
        ALTER TABLE student_guardians
            ADD CONSTRAINT uq_student_guardians_pair UNIQUE (school_id, student_id, guardian_id);
    END IF;
END $$;

DROP TRIGGER IF EXISTS trg_students_immutable_ids ON students;
DROP FUNCTION IF EXISTS erp_enforce_student_immutable_ids() CASCADE;
DROP INDEX IF EXISTS uq_students_school_application;
DROP INDEX IF EXISTS uq_students_school_admission_no;
ALTER TABLE IF EXISTS students
    DROP CONSTRAINT IF EXISTS chk_students_admission_no_nonblank;
ALTER TABLE IF EXISTS students
    DROP COLUMN IF EXISTS lifecycle_reason,
    DROP COLUMN IF EXISTS lifecycle_effective_date,
    DROP COLUMN IF EXISTS previous_school,
    DROP COLUMN IF EXISTS email,
    DROP COLUMN IF EXISTS mobile,
    DROP COLUMN IF EXISTS admission_no;
