-- ============================================================================
-- ERP Database Migration 005: Admissions, Students, Guardians, Import & Attendance
-- Target Database: erp_db (Configured via ERP_DATABASE_URL)
-- Depends on: 001_core.sql, 003_files.sql, 004_academics.sql
-- ============================================================================

-- Ensure files supports composite FK (school_id, id) without modifying 003_files.sql
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'uq_files_school_id'
          AND conrelid = 'files'::regclass
    ) THEN
        ALTER TABLE files
            ADD CONSTRAINT uq_files_school_id UNIQUE (school_id, id);
    END IF;
END $$;

-- ============================================================================
-- 1. admission_applications
-- ============================================================================

CREATE TABLE IF NOT EXISTS admission_applications (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id               UUID           NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    application_no          VARCHAR(40)    NOT NULL UNIQUE,
    academic_year_id        UUID           NOT NULL,
    applied_class_id        UUID           NOT NULL,
    student_name            VARCHAR(150)   NOT NULL,
    date_of_birth           DATE,
    gender                  VARCHAR(20)    CHECK (gender IS NULL OR gender IN ('MALE', 'FEMALE', 'OTHER')),
    guardian_name           VARCHAR(120)   NOT NULL,
    guardian_phone          VARCHAR(20)    NOT NULL,
    guardian_email          VARCHAR(255),
    address                 TEXT,
    previous_school         VARCHAR(200),
    admission_status        VARCHAR(30)    NOT NULL DEFAULT 'APPLIED'
                                CHECK (admission_status IN (
                                    'INQUIRY', 'APPLIED', 'DOCUMENTS_VERIFIED',
                                    'APPROVED', 'ENROLLED', 'REJECTED', 'WITHDRAWN'
                                )),
    application_fee_amount  NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (application_fee_amount >= 0),
    reviewed_by             UUID,
    reviewed_at             TIMESTAMPTZ,
    remarks                 TEXT,
    created_at              TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at              TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_admission_apps_school_id UNIQUE (school_id, id),
    CONSTRAINT uq_admission_apps_school_no UNIQUE (school_id, application_no),
    CONSTRAINT fk_admission_academic_year
        FOREIGN KEY (school_id, academic_year_id) REFERENCES academic_years(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_admission_applied_class
        FOREIGN KEY (school_id, applied_class_id) REFERENCES classes(school_id, id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_admission_apps_school_status
    ON admission_applications (school_id, admission_status);

DROP TRIGGER IF EXISTS trg_admission_applications_updated_at ON admission_applications;
CREATE TRIGGER trg_admission_applications_updated_at
    BEFORE UPDATE ON admission_applications
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 2. students (Generated Student ID: {SCHOOL_CODE}-S-0001)
-- ============================================================================

CREATE TABLE IF NOT EXISTS students (
    id                        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id                 UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    student_code              VARCHAR(40)  NOT NULL UNIQUE,   -- {SCHOOL_CODE}-S-0001
    admission_application_id  UUID,
    first_name                VARCHAR(80)  NOT NULL,
    middle_name               VARCHAR(80),
    last_name                 VARCHAR(80),
    full_name                 VARCHAR(200) NOT NULL,
    date_of_birth             DATE,
    gender                    VARCHAR(20)  CHECK (gender IS NULL OR gender IN ('MALE', 'FEMALE', 'OTHER')),
    blood_group               VARCHAR(10),
    category                  VARCHAR(30),
    religion                  VARCHAR(40),
    aadhaar_last4             VARCHAR(4)   CHECK (aadhaar_last4 IS NULL OR aadhaar_last4 ~ '^[0-9]{4}$'),
    address                   TEXT,
    city                      VARCHAR(100),
    state                     VARCHAR(100),
    pincode                   VARCHAR(10),
    admission_date            DATE         NOT NULL DEFAULT CURRENT_DATE,
    photo_file_id             UUID,
    status                    VARCHAR(20)  NOT NULL DEFAULT 'ACTIVE'
                                  CHECK (status IN ('ACTIVE', 'INACTIVE', 'TC_ISSUED', 'PASSED_OUT', 'DROPPED')),
    is_test                   BOOLEAN      NOT NULL DEFAULT FALSE,
    created_at                TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at                TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_students_school_id UNIQUE (school_id, id),
    CONSTRAINT uq_students_school_code UNIQUE (school_id, student_code),
    CONSTRAINT fk_students_admission_app
        FOREIGN KEY (school_id, admission_application_id) REFERENCES admission_applications(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_students_photo_file
        FOREIGN KEY (school_id, photo_file_id) REFERENCES files(school_id, id) ON DELETE SET NULL
);

COMMENT ON COLUMN students.student_code IS
    'Generated sequentially via id_counters (STUDENT -> {SCHOOL_CODE}-S-0001).';

CREATE INDEX IF NOT EXISTS idx_students_school_status
    ON students (school_id, status);
CREATE INDEX IF NOT EXISTS idx_students_school_name
    ON students (school_id, full_name);

DROP TRIGGER IF EXISTS trg_students_updated_at ON students;
CREATE TRIGGER trg_students_updated_at
    BEFORE UPDATE ON students
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 3. guardians (Parents / Family Payers — shared across siblings)
-- ============================================================================

CREATE TABLE IF NOT EXISTS guardians (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id         UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    full_name         VARCHAR(120) NOT NULL,
    mobile            VARCHAR(20)  NOT NULL,
    alternate_mobile  VARCHAR(20),
    email             VARCHAR(255),
    occupation        VARCHAR(100),
    address           TEXT,
    is_active         BOOLEAN      NOT NULL DEFAULT TRUE,
    created_at        TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_guardians_school_id UNIQUE (school_id, id)
);

CREATE INDEX IF NOT EXISTS idx_guardians_school_mobile
    ON guardians (school_id, mobile);

DROP TRIGGER IF EXISTS trg_guardians_updated_at ON guardians;
CREATE TRIGGER trg_guardians_updated_at
    BEFORE UPDATE ON guardians
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 4. student_guardians (Many-to-Many Student <-> Guardian / Family Link)
-- ============================================================================

CREATE TABLE IF NOT EXISTS student_guardians (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id           UUID        NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    student_id          UUID        NOT NULL,
    guardian_id         UUID        NOT NULL,
    relationship        VARCHAR(30) NOT NULL CHECK (relationship IN ('FATHER', 'MOTHER', 'GUARDIAN', 'OTHER')),
    is_primary_contact  BOOLEAN     NOT NULL DEFAULT FALSE,
    is_fee_payer        BOOLEAN     NOT NULL DEFAULT FALSE,
    can_pickup          BOOLEAN     NOT NULL DEFAULT TRUE,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_student_guardians_pair UNIQUE (school_id, student_id, guardian_id),
    CONSTRAINT fk_sg_student
        FOREIGN KEY (school_id, student_id) REFERENCES students(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_sg_guardian
        FOREIGN KEY (school_id, guardian_id) REFERENCES guardians(school_id, id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_student_guardians_guardian
    ON student_guardians (school_id, guardian_id);

DROP TRIGGER IF EXISTS trg_student_guardians_updated_at ON student_guardians;
CREATE TRIGGER trg_student_guardians_updated_at
    BEFORE UPDATE ON student_guardians
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 5. student_enrollments (Academic year + class + section + roll number)
-- ============================================================================

CREATE TABLE IF NOT EXISTS student_enrollments (
    id                            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id                     UUID        NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    student_id                    UUID        NOT NULL,
    academic_year_id              UUID        NOT NULL,
    class_id                      UUID        NOT NULL,
    section_id                    UUID,
    roll_no                       VARCHAR(20),
    enrollment_status             VARCHAR(20) NOT NULL DEFAULT 'ACTIVE'
                                      CHECK (enrollment_status IN ('ACTIVE', 'PROMOTED', 'DETAINED', 'TRANSFERRED', 'COMPLETED')),
    enrolled_date                 DATE        NOT NULL DEFAULT CURRENT_DATE,
    promoted_from_enrollment_id   UUID,
    created_at                    TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at                    TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_enrollments_school_id UNIQUE (school_id, id),
    CONSTRAINT uq_enrollments_student_year UNIQUE (school_id, student_id, academic_year_id),
    CONSTRAINT fk_enrollments_student
        FOREIGN KEY (school_id, student_id) REFERENCES students(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_enrollments_year
        FOREIGN KEY (school_id, academic_year_id) REFERENCES academic_years(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_enrollments_class
        FOREIGN KEY (school_id, class_id) REFERENCES classes(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_enrollments_section
        FOREIGN KEY (school_id, section_id) REFERENCES sections(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_enrollments_prev
        FOREIGN KEY (school_id, promoted_from_enrollment_id) REFERENCES student_enrollments(school_id, id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_enrollments_class_section
    ON student_enrollments (school_id, academic_year_id, class_id, section_id);

DROP TRIGGER IF EXISTS trg_student_enrollments_updated_at ON student_enrollments;
CREATE TRIGGER trg_student_enrollments_updated_at
    BEFORE UPDATE ON student_enrollments
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 6. student_import_batches & student_import_rows (Bulk Excel/CSV import tracking)
-- ============================================================================

CREATE TABLE IF NOT EXISTS student_import_batches (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id       UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    source_file_id  UUID,
    filename        VARCHAR(255) NOT NULL,
    total_rows      INTEGER      NOT NULL DEFAULT 0 CHECK (total_rows >= 0),
    success_rows    INTEGER      NOT NULL DEFAULT 0 CHECK (success_rows >= 0),
    failed_rows     INTEGER      NOT NULL DEFAULT 0 CHECK (failed_rows >= 0),
    status          VARCHAR(20)  NOT NULL DEFAULT 'PENDING'
                        CHECK (status IN ('PENDING', 'PROCESSING', 'COMPLETED', 'PARTIAL', 'FAILED')),
    error_summary   JSONB        NOT NULL DEFAULT '[]'::jsonb,
    uploaded_by     UUID         NOT NULL,
    completed_at    TIMESTAMPTZ,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_import_batches_school_id UNIQUE (school_id, id),
    CONSTRAINT fk_import_batches_file
        FOREIGN KEY (school_id, source_file_id) REFERENCES files(school_id, id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_import_batches_school_created
    ON student_import_batches (school_id, created_at DESC);

DROP TRIGGER IF EXISTS trg_student_import_batches_updated_at ON student_import_batches;
CREATE TRIGGER trg_student_import_batches_updated_at
    BEFORE UPDATE ON student_import_batches
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

CREATE TABLE IF NOT EXISTS student_import_rows (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id           UUID        NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    batch_id            UUID        NOT NULL,
    row_number          INTEGER     NOT NULL CHECK (row_number >= 1),
    raw_payload         JSONB       NOT NULL,
    status              VARCHAR(20) NOT NULL DEFAULT 'PENDING'
                            CHECK (status IN ('PENDING', 'IMPORTED', 'FAILED', 'SKIPPED')),
    created_student_id  UUID,
    error_message       TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_import_rows_batch_row UNIQUE (school_id, batch_id, row_number),
    CONSTRAINT fk_import_rows_batch
        FOREIGN KEY (school_id, batch_id) REFERENCES student_import_batches(school_id, id) ON DELETE CASCADE,
    CONSTRAINT fk_import_rows_student
        FOREIGN KEY (school_id, created_student_id) REFERENCES students(school_id, id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_import_rows_batch_status
    ON student_import_rows (school_id, batch_id, status);

DROP TRIGGER IF EXISTS trg_student_import_rows_updated_at ON student_import_rows;
CREATE TRIGGER trg_student_import_rows_updated_at
    BEFORE UPDATE ON student_import_rows
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 7. student_attendance (Future Module: Daily Student Attendance)
-- ============================================================================

CREATE TABLE IF NOT EXISTS student_attendance (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id         UUID        NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    student_id        UUID        NOT NULL,
    academic_year_id  UUID        NOT NULL,
    class_id          UUID        NOT NULL,
    section_id        UUID,
    attendance_date   DATE        NOT NULL,
    status            VARCHAR(20) NOT NULL
                          CHECK (status IN ('PRESENT', 'ABSENT', 'LATE', 'HALF_DAY', 'LEAVE')),
    marked_by         UUID,
    remarks           TEXT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_student_attendance_date UNIQUE (school_id, student_id, attendance_date),
    CONSTRAINT fk_sa_student
        FOREIGN KEY (school_id, student_id) REFERENCES students(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_sa_year
        FOREIGN KEY (school_id, academic_year_id) REFERENCES academic_years(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_sa_class
        FOREIGN KEY (school_id, class_id) REFERENCES classes(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_sa_section
        FOREIGN KEY (school_id, section_id) REFERENCES sections(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_sa_marked_by
        FOREIGN KEY (school_id, marked_by) REFERENCES staff_registry(school_id, id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_student_attendance_class_date
    ON student_attendance (school_id, class_id, section_id, attendance_date);

DROP TRIGGER IF EXISTS trg_student_attendance_updated_at ON student_attendance;
CREATE TRIGGER trg_student_attendance_updated_at
    BEFORE UPDATE ON student_attendance
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

