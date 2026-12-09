-- ============================================================================
-- ERP Database Migration 014: Class Progression & Historical Class Teacher Assignments
-- Target Database: erp_db (Configured via ERP_DATABASE_URL)
-- Depends on: 001_core.sql, 004_academics.sql, 013_platform_authentication.sql
--
-- Additive changes only (migrations 001-013 untouched):
--   1. Extend classes with next_class_id UUID NULL & is_terminal BOOLEAN NOT NULL DEFAULT FALSE.
--   2. Enforce same-school composite FK, no self-reference, terminal consistency,
--      active-target safeguard, referenced-target deactivation guard, and
--      advisory-locked database cycle prevention via trigger.
--   3. Add uq_sections_school_class_id on sections for normalized composite FK.
--   4. Create class_teacher_assignments for session-scoped historical class teacher
--      ownership, preventing overlapping intervals & concurrent duplicate actives,
--      and blocking mutations on CLOSED academic sessions.
--   5. Preserve sections.class_teacher_id for compatibility; backfill ONLY when
--      exact single ACTIVE current academic_year exists for the school (otherwise
--      leave sections.class_teacher_id untouched for authorized reconciliation).
-- ============================================================================

-- ============================================================================
-- 1. Configurable Class Progression Columns & Constraints on classes
-- ============================================================================

ALTER TABLE classes
    ADD COLUMN IF NOT EXISTS next_class_id UUID NULL;

ALTER TABLE classes
    ADD COLUMN IF NOT EXISTS is_terminal BOOLEAN NOT NULL DEFAULT FALSE;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'fk_classes_next_class'
          AND conrelid = 'classes'::regclass
    ) THEN
        ALTER TABLE classes
            ADD CONSTRAINT fk_classes_next_class
            FOREIGN KEY (school_id, next_class_id)
            REFERENCES classes(school_id, id)
            ON DELETE RESTRICT;
    END IF;
END $$;

ALTER TABLE classes
    DROP CONSTRAINT IF EXISTS chk_classes_no_self_next;
ALTER TABLE classes
    ADD CONSTRAINT chk_classes_no_self_next
    CHECK (next_class_id IS NULL OR next_class_id <> id);

ALTER TABLE classes
    DROP CONSTRAINT IF EXISTS chk_classes_terminal_no_next;
ALTER TABLE classes
    ADD CONSTRAINT chk_classes_terminal_no_next
    CHECK (NOT (is_terminal = TRUE AND next_class_id IS NOT NULL));

CREATE INDEX IF NOT EXISTS idx_classes_school_next_class
    ON classes (school_id, next_class_id)
    WHERE next_class_id IS NOT NULL;

COMMENT ON COLUMN classes.next_class_id IS
    'Explicit same-school next class for student promotion; NULL when terminal or unconfigured.';
COMMENT ON COLUMN classes.is_terminal IS
    'TRUE only for explicit terminal/graduating classes (cannot set next_class_id).';

-- ============================================================================
-- 2. Database-Level Progression Integrity, Cycle & Concurrency Safeguard
-- ============================================================================

CREATE OR REPLACE FUNCTION erp_validate_class_progression()
RETURNS TRIGGER AS $$
DECLARE
    v_target_active BOOLEAN;
    v_has_cycle     BOOLEAN;
    v_dep_code      VARCHAR(40);
BEGIN
    -- Serialize concurrent class progression edits per school within transaction
    PERFORM pg_advisory_xact_lock(hashtext('erp_class_progression:' || NEW.school_id::text));

    -- Safeguard 1: Prevent deactivating a class referenced as a next_class_id target
    IF TG_OP = 'UPDATE' AND OLD.is_active = TRUE AND NEW.is_active = FALSE THEN
        SELECT c.class_code
        INTO v_dep_code
        FROM classes c
        WHERE c.school_id = NEW.school_id
          AND c.next_class_id = NEW.id
          AND c.id <> NEW.id
        LIMIT 1;

        IF v_dep_code IS NOT NULL THEN
            RAISE EXCEPTION
                'Cannot deactivate class % while class % references it as next_class_id (PROGRESSION_TARGET_REFERENCED)',
                NEW.class_code, v_dep_code
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;

    -- Safeguard 2: Terminal class cannot have next_class_id (reinforced beyond CHECK)
    IF NEW.is_terminal = TRUE AND NEW.next_class_id IS NOT NULL THEN
        RAISE EXCEPTION
            'Terminal class cannot reference next_class_id (TERMINAL_WITH_NEXT_CLASS)'
            USING ERRCODE = 'check_violation';
    END IF;

    -- Safeguard 3: Validate target status & cycle freedom when next_class_id is set
    IF NEW.next_class_id IS NOT NULL THEN
        IF NEW.next_class_id = NEW.id THEN
            RAISE EXCEPTION
                'Class cannot reference itself as next_class_id (SELF_PROGRESSION_CYCLE)'
                USING ERRCODE = 'check_violation';
        END IF;

        IF TG_OP = 'INSERT' OR (OLD.next_class_id IS DISTINCT FROM NEW.next_class_id) THEN
            SELECT is_active
            INTO v_target_active
            FROM classes
            WHERE school_id = NEW.school_id
              AND id = NEW.next_class_id;

            IF v_target_active IS NULL THEN
                RAISE EXCEPTION
                    'Target next_class_id not found within school (INVALID_PROGRESSION_TARGET)'
                    USING ERRCODE = 'foreign_key_violation';
            END IF;

            IF v_target_active = FALSE THEN
                RAISE EXCEPTION
                    'Cannot configure an inactive class as next_class_id (INACTIVE_PROGRESSION_TARGET)'
                    USING ERRCODE = 'check_violation';
            END IF;
        END IF;

        -- Walk forward graph from NEW.next_class_id to ensure NEW.id is never reached
        WITH RECURSIVE walk AS (
            SELECT
                c.id,
                c.next_class_id,
                ARRAY[NEW.id, c.id] AS visited,
                1 AS depth
            FROM classes c
            WHERE c.school_id = NEW.school_id
              AND c.id = NEW.next_class_id

            UNION ALL

            SELECT
                nxt.id,
                nxt.next_class_id,
                w.visited || nxt.id,
                w.depth + 1
            FROM walk w
            JOIN classes nxt
              ON nxt.school_id = NEW.school_id
             AND nxt.id = w.next_class_id
            WHERE w.next_class_id IS NOT NULL
              AND NOT (nxt.id = ANY(w.visited))
              AND w.depth < 200
        )
        SELECT EXISTS (
            SELECT 1
            FROM walk
            WHERE id = NEW.id
               OR next_class_id = NEW.id
        )
        INTO v_has_cycle;

        IF v_has_cycle THEN
            RAISE EXCEPTION
                'Circular class progression cycle detected for class % (PROGRESSION_CYCLE_DETECTED)',
                NEW.class_code
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION erp_validate_class_progression() IS
    'Enforces cycle-free, active-target, school-isolated class progression with per-school advisory locks.';

DROP TRIGGER IF EXISTS trg_classes_validate_progression ON classes;
CREATE TRIGGER trg_classes_validate_progression
    BEFORE INSERT OR UPDATE OF next_class_id, is_terminal, is_active
    ON classes
    FOR EACH ROW EXECUTE FUNCTION erp_validate_class_progression();

-- ============================================================================
-- 3. Normalized Composite Key on sections for Class-Section Ownership
-- ============================================================================

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'uq_sections_school_class_id'
          AND conrelid = 'sections'::regclass
    ) THEN
        ALTER TABLE sections
            ADD CONSTRAINT uq_sections_school_class_id UNIQUE (school_id, class_id, id);
    END IF;
END $$;

-- ============================================================================
-- 4. class_teacher_assignments (Session-Scoped Historical Ownership)
-- ============================================================================

CREATE TABLE IF NOT EXISTS class_teacher_assignments (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id         UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    academic_year_id  UUID         NOT NULL,
    class_id          UUID         NOT NULL,
    section_id        UUID         NOT NULL,
    teacher_id        UUID         NOT NULL,
    assigned_from     DATE         NOT NULL,
    assigned_until    DATE,
    status            VARCHAR(20)  NOT NULL DEFAULT 'ACTIVE'
                          CHECK (status IN ('ACTIVE', 'REPLACED', 'ENDED')),
    end_reason        VARCHAR(120),
    created_by        UUID,
    created_at        TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_cta_school_id UNIQUE (school_id, id),
    CONSTRAINT chk_cta_dates CHECK (assigned_until IS NULL OR assigned_until >= assigned_from),
    CONSTRAINT fk_cta_academic_year
        FOREIGN KEY (school_id, academic_year_id)
        REFERENCES academic_years(school_id, id)
        ON DELETE RESTRICT,
    CONSTRAINT fk_cta_section
        FOREIGN KEY (school_id, class_id, section_id)
        REFERENCES sections(school_id, class_id, id)
        ON DELETE RESTRICT,
    CONSTRAINT fk_cta_teacher
        FOREIGN KEY (school_id, teacher_id)
        REFERENCES staff_registry(school_id, id)
        ON DELETE RESTRICT
);

COMMENT ON TABLE class_teacher_assignments IS
    'Authoritative academic-session-scoped historical class teacher assignments per section.';

CREATE UNIQUE INDEX IF NOT EXISTS uq_cta_one_active_per_section_year
    ON class_teacher_assignments (school_id, academic_year_id, section_id)
    WHERE status = 'ACTIVE';

CREATE INDEX IF NOT EXISTS idx_cta_school_year_section
    ON class_teacher_assignments (school_id, academic_year_id, section_id, status);

CREATE INDEX IF NOT EXISTS idx_cta_school_teacher_year
    ON class_teacher_assignments (school_id, teacher_id, academic_year_id, status);

DROP TRIGGER IF EXISTS trg_cta_updated_at ON class_teacher_assignments;
CREATE TRIGGER trg_cta_updated_at
    BEFORE UPDATE ON class_teacher_assignments
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- Database-level trigger preventing concurrent duplicate actives, overlapping date ranges,
-- and mutations on CLOSED academic sessions.
CREATE OR REPLACE FUNCTION erp_validate_class_teacher_assignment()
RETURNS TRIGGER AS $$
DECLARE
    v_year_status VARCHAR(20);
    v_year_start  DATE;
    v_year_end    DATE;
    v_overlap     BOOLEAN;
    v_sec_active  BOOLEAN;
BEGIN
    IF TG_OP = 'DELETE' THEN
        SELECT status INTO v_year_status
        FROM academic_years
        WHERE school_id = OLD.school_id AND id = OLD.academic_year_id;
        IF v_year_status = 'CLOSED' THEN
            RAISE EXCEPTION
                'Closed academic session teacher assignment history cannot be deleted (SESSION_CLOSED)'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN OLD;
    END IF;

    -- Serialize concurrent section-year assignments
    PERFORM pg_advisory_xact_lock(
        hashtext('erp_cta:' || NEW.school_id::text || ':' || NEW.academic_year_id::text || ':' || NEW.section_id::text)
    );

    SELECT status, start_date, end_date
    INTO v_year_status, v_year_start, v_year_end
    FROM academic_years
    WHERE school_id = NEW.school_id AND id = NEW.academic_year_id;

    IF v_year_status IS NULL THEN
        RAISE EXCEPTION
            'Academic session not found for school (INVALID_ACADEMIC_YEAR)'
            USING ERRCODE = 'foreign_key_violation';
    END IF;

    IF v_year_status = 'CLOSED' THEN
        RAISE EXCEPTION
            'Closed academic session teacher assignments are immutable (SESSION_CLOSED)'
            USING ERRCODE = 'check_violation';
    END IF;

    IF NEW.assigned_from < v_year_start OR NEW.assigned_from > v_year_end THEN
        RAISE EXCEPTION
            'assigned_from (%) falls outside academic session bounds [% .. %] (ASSIGNMENT_OUTSIDE_SESSION)',
            NEW.assigned_from, v_year_start, v_year_end
            USING ERRCODE = 'check_violation';
    END IF;

    IF NEW.assigned_until IS NOT NULL AND (NEW.assigned_until < v_year_start OR NEW.assigned_until > v_year_end) THEN
        RAISE EXCEPTION
            'assigned_until (%) falls outside academic session bounds [% .. %] (ASSIGNMENT_OUTSIDE_SESSION)',
            NEW.assigned_until, v_year_start, v_year_end
            USING ERRCODE = 'check_violation';
    END IF;

    IF TG_OP = 'INSERT' AND NEW.status = 'ACTIVE' THEN
        SELECT is_active INTO v_sec_active
        FROM sections
        WHERE school_id = NEW.school_id AND id = NEW.section_id;
        IF v_sec_active IS DISTINCT FROM TRUE THEN
            RAISE EXCEPTION
                'Cannot create active class teacher assignment for an inactive section (INACTIVE_REFERENCE)'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;

    -- Overlap guard across non-trivial intervals within the same (school, academic_year, section):
    -- Rejects:
    --   1. Any second ACTIVE assignment (also backed by partial unique index).
    --   2. Strict interior date overlap with existing assignments, OR overlapping any other ACTIVE window
    --      (allowing an old REPLACED/ENDED row whose end boundary meets the new start boundary cleanly,
    --      and allowing zero-day same-date immediate replacement where old.assigned_from = old.assigned_until).
    SELECT EXISTS (
        SELECT 1
        FROM class_teacher_assignments o
        WHERE o.school_id = NEW.school_id
          AND o.academic_year_id = NEW.academic_year_id
          AND o.section_id = NEW.section_id
          AND o.id <> NEW.id
          AND (
              (NEW.status = 'ACTIVE' AND o.status = 'ACTIVE')
              OR (
                  COALESCE(o.assigned_until, v_year_end) > o.assigned_from
                  AND COALESCE(NEW.assigned_until, v_year_end) > NEW.assigned_from
                  AND NEW.assigned_from < COALESCE(o.assigned_until, v_year_end)
                  AND COALESCE(NEW.assigned_until, v_year_end) > o.assigned_from
              )
              OR (
                  NEW.status = 'ACTIVE'
                  AND o.status IN ('REPLACED', 'ENDED')
                  AND NEW.assigned_from < COALESCE(o.assigned_until, o.assigned_from)
              )
          )
    )
    INTO v_overlap;

    IF v_overlap THEN
        RAISE EXCEPTION
            'Overlapping class teacher assignment in same section and academic year (OVERLAPPING_CLASS_TEACHER_ASSIGNMENT)'
            USING ERRCODE = 'check_violation';
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION erp_validate_class_teacher_assignment() IS
    'Prevents overlapping/concurrent duplicate section class teacher assignments and closed-session mutations.';

DROP TRIGGER IF EXISTS trg_cta_validate_assignment ON class_teacher_assignments;
CREATE TRIGGER trg_cta_validate_assignment
    BEFORE INSERT OR UPDATE OR DELETE
    ON class_teacher_assignments
    FOR EACH ROW EXECUTE FUNCTION erp_validate_class_teacher_assignment();

-- ============================================================================
-- 5. Safe Conservative Backfill of Existing sections.class_teacher_id
--    Backfill ONLY when a school has STRICTLY ONE academic_years record and
--    that single record is ACTIVE + is_current = TRUE.
--    Otherwise, preserve sections.class_teacher_id as-is without inventing
--    dates or guessing sessions so admins can reconcile explicitly.
-- ============================================================================

INSERT INTO class_teacher_assignments (
    school_id,
    academic_year_id,
    class_id,
    section_id,
    teacher_id,
    assigned_from,
    assigned_until,
    status
)
SELECT
    s.school_id,
    ay.id,
    s.class_id,
    s.id,
    s.class_teacher_id,
    LEAST(ay.end_date, GREATEST(ay.start_date, (s.created_at AT TIME ZONE 'UTC')::date)),
    NULL,
    'ACTIVE'
FROM sections s
JOIN (
    SELECT school_id,
           (ARRAY_AGG(id))[1] AS id,
           BOOL_AND(status = 'ACTIVE' AND is_current = TRUE) AS is_single_active_current
    FROM academic_years
    GROUP BY school_id
    HAVING COUNT(*) = 1
) single_ay
  ON single_ay.school_id = s.school_id
 AND single_ay.is_single_active_current = TRUE
JOIN academic_years ay
  ON ay.school_id = single_ay.school_id
 AND ay.id = single_ay.id
WHERE s.class_teacher_id IS NOT NULL
  AND s.is_active = TRUE
  AND NOT EXISTS (
      SELECT 1
      FROM class_teacher_assignments existing_cta
      WHERE existing_cta.school_id = s.school_id
        AND existing_cta.academic_year_id = ay.id
        AND existing_cta.section_id = s.id
        AND existing_cta.status = 'ACTIVE'
  );
