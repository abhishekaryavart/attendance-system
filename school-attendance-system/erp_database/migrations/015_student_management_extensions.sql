-- ============================================================================
-- ERP Database Migration 015: Student Management Extensions (Step 7)
-- Target Database: erp_db (Configured via ERP_DATABASE_URL)
-- Depends on: 001_core.sql, 003_files.sql, 004_academics.sql,
--             005_students.sql, 014_academic_progression.sql
--
-- Additive changes only (migrations 001-014 untouched):
--   1. students: admission_no, mobile, email, previous_school,
--      lifecycle_effective_date, lifecycle_reason + school-scoped uniqueness
--      for admission_no & admission_application_id + immutability trigger.
--   2. student_guardians: soft-end history (is_active, ended_at, ended_by,
--      end_reason) + active-only partial unique index preserving history.
--   3. student_enrollments: roll_no uniqueness within section/class +
--      promotion_decision / remarks / timestamps + Option A closed-session guard
--      and promotion lineage cycle/backward-session validation trigger.
--   4. student_import_batches: preview_hash, preview_expires_at, idempotency_key.
-- ============================================================================

-- ============================================================================
-- 0. Pre-Migration Conflict Detection (Never silently delete, merge, or renumber)
-- ============================================================================

DO $$
DECLARE
    v_dup_apps      BIGINT;
    v_blank_rolls   BIGINT;
    v_dup_sec_rolls BIGINT;
    v_dup_cls_rolls BIGINT;
    v_bad_lineage   BIGINT;
BEGIN
    SELECT COUNT(*) INTO v_dup_apps
    FROM (
        SELECT school_id, admission_application_id
        FROM students
        WHERE admission_application_id IS NOT NULL
        GROUP BY school_id, admission_application_id
        HAVING COUNT(*) > 1
    ) d;
    IF v_dup_apps > 0 THEN
        RAISE EXCEPTION 'Migration 015 aborted: % duplicate students.admission_application_id group(s) detected.', v_dup_apps;
    END IF;

    SELECT COUNT(*) INTO v_blank_rolls
    FROM student_enrollments
    WHERE roll_no IS NOT NULL AND (LENGTH(BTRIM(roll_no)) = 0 OR roll_no <> BTRIM(roll_no));
    IF v_blank_rolls > 0 THEN
        RAISE EXCEPTION 'Migration 015 aborted: % blank or untrimmed student_enrollments.roll_no row(s) detected.', v_blank_rolls;
    END IF;

    SELECT COUNT(*) INTO v_dup_sec_rolls
    FROM (
        SELECT school_id, academic_year_id, class_id, section_id, roll_no
        FROM student_enrollments
        WHERE section_id IS NOT NULL AND roll_no IS NOT NULL
        GROUP BY school_id, academic_year_id, class_id, section_id, roll_no
        HAVING COUNT(*) > 1
    ) ds;
    IF v_dup_sec_rolls > 0 THEN
        RAISE EXCEPTION 'Migration 015 aborted: % duplicate section roll_no conflict(s) detected.', v_dup_sec_rolls;
    END IF;

    SELECT COUNT(*) INTO v_dup_cls_rolls
    FROM (
        SELECT school_id, academic_year_id, class_id, roll_no
        FROM student_enrollments
        WHERE section_id IS NULL AND roll_no IS NOT NULL
        GROUP BY school_id, academic_year_id, class_id, roll_no
        HAVING COUNT(*) > 1
    ) dc;
    IF v_dup_cls_rolls > 0 THEN
        RAISE EXCEPTION 'Migration 015 aborted: % duplicate class-level roll_no conflict(s) detected.', v_dup_cls_rolls;
    END IF;

    SELECT COUNT(*) INTO v_bad_lineage
    FROM student_enrollments cur
    JOIN student_enrollments prev
      ON prev.school_id = cur.school_id AND prev.id = cur.promoted_from_enrollment_id
    JOIN academic_years ay_cur
      ON ay_cur.school_id = cur.school_id AND ay_cur.id = cur.academic_year_id
    JOIN academic_years ay_prev
      ON ay_prev.school_id = prev.school_id AND ay_prev.id = prev.academic_year_id
    WHERE cur.promoted_from_enrollment_id = cur.id
       OR prev.student_id <> cur.student_id
       OR ay_prev.start_date >= ay_cur.start_date;
    IF v_bad_lineage > 0 THEN
        RAISE EXCEPTION 'Migration 015 aborted: % invalid student_enrollments promotion lineage row(s) detected.', v_bad_lineage;
    END IF;
END $$;

-- ============================================================================
-- 1. students Extensions & Immutable Identifier Safeguards
-- ============================================================================

ALTER TABLE students
    ADD COLUMN IF NOT EXISTS admission_no             VARCHAR(40),
    ADD COLUMN IF NOT EXISTS mobile                   VARCHAR(20),
    ADD COLUMN IF NOT EXISTS email                    VARCHAR(255),
    ADD COLUMN IF NOT EXISTS previous_school          VARCHAR(200),
    ADD COLUMN IF NOT EXISTS lifecycle_effective_date DATE,
    ADD COLUMN IF NOT EXISTS lifecycle_reason         VARCHAR(255);

ALTER TABLE students
    DROP CONSTRAINT IF EXISTS chk_students_admission_no_nonblank;
ALTER TABLE students
    ADD CONSTRAINT chk_students_admission_no_nonblank
    CHECK (admission_no IS NULL OR (LENGTH(BTRIM(admission_no)) > 0 AND admission_no = BTRIM(admission_no)));

CREATE UNIQUE INDEX IF NOT EXISTS uq_students_school_admission_no
    ON students (school_id, UPPER(BTRIM(admission_no)))
    WHERE admission_no IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_students_school_application
    ON students (school_id, admission_application_id)
    WHERE admission_application_id IS NOT NULL;

CREATE OR REPLACE FUNCTION erp_enforce_student_immutable_ids()
RETURNS TRIGGER AS $$
BEGIN
    IF NEW.student_code IS DISTINCT FROM OLD.student_code THEN
        RAISE EXCEPTION
            'Permanent student_code cannot be modified once generated (STUDENT_CODE_IMMUTABLE)'
            USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.admission_no IS NOT NULL AND NEW.admission_no IS DISTINCT FROM OLD.admission_no THEN
        RAISE EXCEPTION
            'Assigned admission_no cannot be modified (ADMISSION_NO_IMMUTABLE)'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_students_immutable_ids ON students;
CREATE TRIGGER trg_students_immutable_ids
    BEFORE UPDATE OF student_code, admission_no
    ON students
    FOR EACH ROW EXECUTE FUNCTION erp_enforce_student_immutable_ids();

-- ============================================================================
-- 2. student_guardians Soft-End Relationship History
-- ============================================================================

ALTER TABLE student_guardians
    DROP CONSTRAINT IF EXISTS uq_student_guardians_pair;

ALTER TABLE student_guardians
    ADD COLUMN IF NOT EXISTS is_active  BOOLEAN     NOT NULL DEFAULT TRUE,
    ADD COLUMN IF NOT EXISTS ended_at   TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS ended_by   UUID,
    ADD COLUMN IF NOT EXISTS end_reason VARCHAR(200);

ALTER TABLE student_guardians
    DROP CONSTRAINT IF EXISTS chk_sg_ended_consistency;
ALTER TABLE student_guardians
    ADD CONSTRAINT chk_sg_ended_consistency
    CHECK ((is_active = TRUE AND ended_at IS NULL) OR (is_active = FALSE AND ended_at IS NOT NULL));

ALTER TABLE student_guardians
    DROP CONSTRAINT IF EXISTS chk_sg_inactive_not_active_contact;
ALTER TABLE student_guardians
    ADD CONSTRAINT chk_sg_inactive_not_active_contact
    CHECK (is_active = TRUE OR (is_primary_contact = FALSE AND is_fee_payer = FALSE));

CREATE UNIQUE INDEX IF NOT EXISTS uq_student_guardians_active_pair
    ON student_guardians (school_id, student_id, guardian_id)
    WHERE is_active = TRUE;

CREATE INDEX IF NOT EXISTS idx_student_guardians_student_history
    ON student_guardians (school_id, student_id, is_active, created_at DESC);

-- ============================================================================
-- 3. student_enrollments Roll Number Uniqueness, Decisions & Option A Guard
-- ============================================================================

ALTER TABLE student_enrollments
    ADD COLUMN IF NOT EXISTS promotion_decision  VARCHAR(20),
    ADD COLUMN IF NOT EXISTS promotion_remarks   VARCHAR(255),
    ADD COLUMN IF NOT EXISTS promoted_by         UUID,
    ADD COLUMN IF NOT EXISTS promoted_at         TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS decision_updated_at TIMESTAMPTZ;

ALTER TABLE student_enrollments
    DROP CONSTRAINT IF EXISTS chk_enrollments_promotion_decision;
ALTER TABLE student_enrollments
    ADD CONSTRAINT chk_enrollments_promotion_decision
    CHECK (promotion_decision IS NULL OR promotion_decision IN ('PENDING', 'HOLD', 'PROMOTE', 'REPEAT', 'COMPLETE'));

ALTER TABLE student_enrollments
    DROP CONSTRAINT IF EXISTS chk_enrollments_roll_no_nonblank;
ALTER TABLE student_enrollments
    ADD CONSTRAINT chk_enrollments_roll_no_nonblank
    CHECK (roll_no IS NULL OR (LENGTH(BTRIM(roll_no)) > 0 AND roll_no = BTRIM(roll_no)));

ALTER TABLE student_enrollments
    DROP CONSTRAINT IF EXISTS chk_enrollments_decision_consistency;
ALTER TABLE student_enrollments
    ADD CONSTRAINT chk_enrollments_decision_consistency
    CHECK (NOT (promotion_decision IN ('PENDING', 'HOLD') AND (enrollment_status = 'PROMOTED' OR promoted_at IS NOT NULL)));

CREATE UNIQUE INDEX IF NOT EXISTS uq_enrollments_section_roll_no
    ON student_enrollments (school_id, academic_year_id, class_id, section_id, roll_no)
    WHERE section_id IS NOT NULL AND roll_no IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_enrollments_class_roll_no
    ON student_enrollments (school_id, academic_year_id, class_id, roll_no)
    WHERE section_id IS NULL AND roll_no IS NOT NULL;

CREATE OR REPLACE FUNCTION erp_validate_student_enrollment_integrity()
RETURNS TRIGGER AS $$
DECLARE
    v_year_status   VARCHAR(20);
    v_year_start    DATE;
    v_prev_student  UUID;
    v_prev_start    DATE;
    v_cycle_found   BOOLEAN;
    v_rollover_ctx  TEXT;
BEGIN
    IF TG_OP = 'DELETE' THEN
        SELECT status INTO v_year_status
        FROM academic_years
        WHERE school_id = OLD.school_id AND id = OLD.academic_year_id;
        IF v_year_status = 'CLOSED' THEN
            RAISE EXCEPTION
                'Closed academic session enrollment history cannot be deleted (SESSION_CLOSED)'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN OLD;
    END IF;

    SELECT status, start_date
    INTO v_year_status, v_year_start
    FROM academic_years
    WHERE school_id = NEW.school_id AND id = NEW.academic_year_id;

    IF v_year_status IS NULL THEN
        RAISE EXCEPTION 'Academic session not found for school (INVALID_ACADEMIC_YEAR)'
            USING ERRCODE = 'foreign_key_violation';
    END IF;

    IF TG_OP = 'INSERT' AND v_year_status = 'CLOSED' THEN
        RAISE EXCEPTION
            'Cannot create operational enrollments inside a closed academic session (CLOSED_DESTINATION_SESSION)'
            USING ERRCODE = 'check_violation';
    END IF;

    IF NEW.promoted_from_enrollment_id IS NOT NULL THEN
        IF NEW.promoted_from_enrollment_id = NEW.id THEN
            RAISE EXCEPTION 'Enrollment cannot link to itself as promoted_from_enrollment_id (LINEAGE_CYCLE)'
                USING ERRCODE = 'check_violation';
        END IF;

        SELECT se.student_id, ay.start_date
        INTO v_prev_student, v_prev_start
        FROM student_enrollments se
        JOIN academic_years ay ON ay.school_id = se.school_id AND ay.id = se.academic_year_id
        WHERE se.school_id = NEW.school_id AND se.id = NEW.promoted_from_enrollment_id;

        IF v_prev_student IS NULL OR v_prev_student <> NEW.student_id THEN
            RAISE EXCEPTION
                'promoted_from_enrollment_id must belong to the same student within the same school (LINEAGE_MISMATCH)'
                USING ERRCODE = 'check_violation';
        END IF;

        IF v_prev_start >= v_year_start THEN
            RAISE EXCEPTION
                'Destination academic session must start strictly after source enrollment session (BACKWARD_SESSION_PROMOTION)'
                USING ERRCODE = 'check_violation';
        END IF;

        WITH RECURSIVE lineage AS (
            SELECT promoted_from_enrollment_id AS parent_id, ARRAY[NEW.id] AS visited, 1 AS depth
            FROM student_enrollments
            WHERE school_id = NEW.school_id AND id = NEW.promoted_from_enrollment_id
            UNION ALL
            SELECT p.promoted_from_enrollment_id, l.visited || p.id, l.depth + 1
            FROM lineage l
            JOIN student_enrollments p ON p.school_id = NEW.school_id AND p.id = l.parent_id
            WHERE l.parent_id IS NOT NULL AND NOT (p.id = ANY(l.visited)) AND l.depth < 100
        )
        SELECT EXISTS (SELECT 1 FROM lineage WHERE parent_id = NEW.id) INTO v_cycle_found;

        IF v_cycle_found THEN
            RAISE EXCEPTION 'Circular student enrollment promotion lineage detected (LINEAGE_CYCLE)'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;

    -- Option A Closed-Session Protection on UPDATE
    IF TG_OP = 'UPDATE' AND v_year_status = 'CLOSED' THEN
        IF NEW.school_id IS DISTINCT FROM OLD.school_id
           OR NEW.student_id IS DISTINCT FROM OLD.student_id
           OR NEW.academic_year_id IS DISTINCT FROM OLD.academic_year_id
           OR NEW.class_id IS DISTINCT FROM OLD.class_id
           OR NEW.section_id IS DISTINCT FROM OLD.section_id
           OR NEW.roll_no IS DISTINCT FROM OLD.roll_no
           OR NEW.enrolled_date IS DISTINCT FROM OLD.enrolled_date
           OR NEW.promoted_from_enrollment_id IS DISTINCT FROM OLD.promoted_from_enrollment_id THEN
            RAISE EXCEPTION
                'Historical class/section/roll placement in a closed session is immutable (CLOSED_SESSION_PLACEMENT_IMMUTABLE)'
                USING ERRCODE = 'check_violation';
        END IF;

        v_rollover_ctx := COALESCE(current_setting('erp.rollover_context', true), '');
        IF v_rollover_ctx <> 'AUTHORIZED' THEN
            RAISE EXCEPTION
                'Closed-session enrollment status changes require authorized promotion/rollover service (CLOSED_SESSION_REQUIRES_PROMOTION_SERVICE)'
                USING ERRCODE = 'check_violation';
        END IF;

        IF OLD.enrollment_status <> 'ACTIVE' THEN
            RAISE EXCEPTION
                'Finalized closed-session enrollment status (%) cannot be modified (FINALIZED_ENROLLMENT_IMMUTABLE)',
                OLD.enrollment_status
                USING ERRCODE = 'check_violation';
        END IF;

        IF NEW.enrollment_status NOT IN ('ACTIVE', 'PROMOTED', 'DETAINED', 'COMPLETED', 'TRANSFERRED') THEN
            RAISE EXCEPTION 'Invalid closed-session enrollment transition (INVALID_LIFECYCLE_TRANSITION)'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_student_enrollments_integrity ON student_enrollments;
CREATE TRIGGER trg_student_enrollments_integrity
    BEFORE INSERT OR UPDATE OR DELETE
    ON student_enrollments
    FOR EACH ROW EXECUTE FUNCTION erp_validate_student_enrollment_integrity();

-- ============================================================================
-- 4. student_import_batches Preview & Idempotency Metadata
-- ============================================================================

ALTER TABLE student_import_batches
    ADD COLUMN IF NOT EXISTS preview_hash       VARCHAR(64),
    ADD COLUMN IF NOT EXISTS preview_expires_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS idempotency_key    VARCHAR(80);

CREATE UNIQUE INDEX IF NOT EXISTS uq_import_batches_school_idempotency
    ON student_import_batches (school_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
