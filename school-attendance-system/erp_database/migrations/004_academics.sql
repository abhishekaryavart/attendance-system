-- ============================================================================
-- ERP Database Migration 004: Academics & Staff Profiles
-- Target Database: erp_db (Configured via ERP_DATABASE_URL)
-- Depends on: 001_core.sql (school_registry, staff_registry, erp_set_updated_at)
-- ============================================================================

-- Ensure staff_registry supports composite FK (school_id, id) without editing 001_core.sql
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'uq_staff_registry_school_id'
          AND conrelid = 'staff_registry'::regclass
    ) THEN
        ALTER TABLE staff_registry
            ADD CONSTRAINT uq_staff_registry_school_id UNIQUE (school_id, id);
    END IF;
END $$;

-- ============================================================================
-- 1. academic_years
-- ============================================================================

CREATE TABLE IF NOT EXISTS academic_years (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id       UUID        NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    year_code       VARCHAR(40) NOT NULL,               -- e.g. AY-2026-27
    name            VARCHAR(50) NOT NULL,               -- e.g. 2026-27
    start_date      DATE        NOT NULL,
    end_date        DATE        NOT NULL,
    is_current      BOOLEAN     NOT NULL DEFAULT FALSE,
    status          VARCHAR(20) NOT NULL DEFAULT 'ACTIVE'
                        CHECK (status IN ('UPCOMING', 'ACTIVE', 'CLOSED')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_academic_year_dates CHECK (end_date > start_date),
    CONSTRAINT uq_academic_years_school_id UNIQUE (school_id, id),
    CONSTRAINT uq_academic_years_school_code UNIQUE (school_id, year_code),
    CONSTRAINT uq_academic_years_school_name UNIQUE (school_id, name)
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_academic_years_one_current
    ON academic_years (school_id)
    WHERE is_current = TRUE;

CREATE INDEX IF NOT EXISTS idx_academic_years_school_status
    ON academic_years (school_id, status);

DROP TRIGGER IF EXISTS trg_academic_years_updated_at ON academic_years;
CREATE TRIGGER trg_academic_years_updated_at
    BEFORE UPDATE ON academic_years
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 2. classes
-- ============================================================================

CREATE TABLE IF NOT EXISTS classes (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id       UUID        NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    class_code      VARCHAR(40) NOT NULL,               -- e.g. CLS-1, CLS-10
    name            VARCHAR(60) NOT NULL,               -- e.g. Class 1, Nursery
    numeric_order   INTEGER     NOT NULL DEFAULT 0,
    is_active       BOOLEAN     NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_classes_school_id UNIQUE (school_id, id),
    CONSTRAINT uq_classes_school_code UNIQUE (school_id, class_code),
    CONSTRAINT uq_classes_school_name UNIQUE (school_id, name)
);

CREATE INDEX IF NOT EXISTS idx_classes_school_order
    ON classes (school_id, numeric_order);

DROP TRIGGER IF EXISTS trg_classes_updated_at ON classes;
CREATE TRIGGER trg_classes_updated_at
    BEFORE UPDATE ON classes
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 3. sections
-- ============================================================================

CREATE TABLE IF NOT EXISTS sections (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id         UUID        NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    class_id          UUID        NOT NULL,
    name              VARCHAR(30) NOT NULL,             -- e.g. A, B, Science
    capacity          INTEGER     CHECK (capacity IS NULL OR capacity > 0),
    class_teacher_id  UUID,
    is_active         BOOLEAN     NOT NULL DEFAULT TRUE,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_sections_school_id UNIQUE (school_id, id),
    CONSTRAINT uq_sections_school_class_name UNIQUE (school_id, class_id, name),
    CONSTRAINT fk_sections_class
        FOREIGN KEY (school_id, class_id) REFERENCES classes(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_sections_class_teacher
        FOREIGN KEY (school_id, class_teacher_id) REFERENCES staff_registry(school_id, id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_sections_school_class
    ON sections (school_id, class_id);

DROP TRIGGER IF EXISTS trg_sections_updated_at ON sections;
CREATE TRIGGER trg_sections_updated_at
    BEFORE UPDATE ON sections
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 4. subjects
-- ============================================================================

CREATE TABLE IF NOT EXISTS subjects (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id       UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    subject_code    VARCHAR(40)  NOT NULL,              -- e.g. SUB-MATH
    name            VARCHAR(100) NOT NULL,
    subject_type    VARCHAR(20)  NOT NULL DEFAULT 'CORE'
                        CHECK (subject_type IN ('CORE', 'ELECTIVE', 'LAB', 'ACTIVITY')),
    is_active       BOOLEAN      NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_subjects_school_id UNIQUE (school_id, id),
    CONSTRAINT uq_subjects_school_code UNIQUE (school_id, subject_code),
    CONSTRAINT uq_subjects_school_name UNIQUE (school_id, name)
);

CREATE INDEX IF NOT EXISTS idx_subjects_school_active
    ON subjects (school_id, is_active);

DROP TRIGGER IF EXISTS trg_subjects_updated_at ON subjects;
CREATE TRIGGER trg_subjects_updated_at
    BEFORE UPDATE ON subjects
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 5. class_subjects (Academic year + class/section + subject + teacher map)
-- ============================================================================

CREATE TABLE IF NOT EXISTS class_subjects (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id         UUID        NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    academic_year_id  UUID        NOT NULL,
    class_id          UUID        NOT NULL,
    section_id        UUID,                             -- NULL means applies to all sections of class
    subject_id        UUID        NOT NULL,
    teacher_id        UUID,
    is_mandatory      BOOLEAN     NOT NULL DEFAULT TRUE,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_cs_academic_year
        FOREIGN KEY (school_id, academic_year_id) REFERENCES academic_years(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_cs_class
        FOREIGN KEY (school_id, class_id) REFERENCES classes(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_cs_section
        FOREIGN KEY (school_id, section_id) REFERENCES sections(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_cs_subject
        FOREIGN KEY (school_id, subject_id) REFERENCES subjects(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_cs_teacher
        FOREIGN KEY (school_id, teacher_id) REFERENCES staff_registry(school_id, id) ON DELETE RESTRICT
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_class_subjects_with_section
    ON class_subjects (school_id, academic_year_id, class_id, section_id, subject_id)
    WHERE section_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_class_subjects_no_section
    ON class_subjects (school_id, academic_year_id, class_id, subject_id)
    WHERE section_id IS NULL;

CREATE INDEX IF NOT EXISTS idx_class_subjects_teacher
    ON class_subjects (school_id, teacher_id);

DROP TRIGGER IF EXISTS trg_class_subjects_updated_at ON class_subjects;
CREATE TRIGGER trg_class_subjects_updated_at
    BEFORE UPDATE ON class_subjects
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 6. staff_profiles (Extended ERP HR/academic metadata for staff_registry)
-- ============================================================================

CREATE TABLE IF NOT EXISTS staff_profiles (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id               UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    staff_id                UUID         NOT NULL,
    staff_code              VARCHAR(40)  NOT NULL,
    employee_type           VARCHAR(20)  NOT NULL DEFAULT 'TEACHING'
                                CHECK (employee_type IN ('TEACHING', 'NON_TEACHING', 'ADMIN', 'SUPPORT')),
    qualification           VARCHAR(150),
    experience_years        NUMERIC(4,1) CHECK (experience_years IS NULL OR experience_years >= 0),
    joining_date            DATE,
    date_of_birth           DATE,
    gender                  VARCHAR(20)  CHECK (gender IS NULL OR gender IN ('MALE', 'FEMALE', 'OTHER')),
    blood_group             VARCHAR(10),
    emergency_contact_name  VARCHAR(100),
    emergency_contact_phone VARCHAR(20),
    address                 TEXT,
    pan_masked              VARCHAR(20),
    bank_account_last4      VARCHAR(4),
    salary_grade            VARCHAR(40),
    is_active               BOOLEAN      NOT NULL DEFAULT TRUE,
    created_at              TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at              TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_staff_profiles_school_id UNIQUE (school_id, id),
    CONSTRAINT uq_staff_profiles_school_staff UNIQUE (school_id, staff_id),
    CONSTRAINT fk_staff_profiles_staff
        FOREIGN KEY (school_id, staff_id) REFERENCES staff_registry(school_id, id) ON DELETE RESTRICT
);

COMMENT ON TABLE staff_profiles IS
    'Extended HR and academic profile details for mirrored staff_registry members.';

CREATE INDEX IF NOT EXISTS idx_staff_profiles_school_type
    ON staff_profiles (school_id, employee_type, is_active);

DROP TRIGGER IF EXISTS trg_staff_profiles_updated_at ON staff_profiles;
CREATE TRIGGER trg_staff_profiles_updated_at
    BEFORE UPDATE ON staff_profiles
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

