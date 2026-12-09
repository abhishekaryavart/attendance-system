-- ============================================================================
-- ERP Database Migration 008: Exams, Grading, Marks & Admit Cards
-- Target Database: erp_db (Configured via ERP_DATABASE_URL)
-- Depends on: 001_core.sql, 003_files.sql, 004_academics.sql, 005_students.sql
-- ============================================================================

-- ============================================================================
-- 1. grading_scales
-- ============================================================================

CREATE TABLE IF NOT EXISTS grading_scales (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id    UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    scale_name   VARCHAR(60)  NOT NULL DEFAULT 'DEFAULT',
    min_percent  NUMERIC(5,2) NOT NULL CHECK (min_percent >= 0 AND min_percent <= 100),
    max_percent  NUMERIC(5,2) NOT NULL CHECK (max_percent >= min_percent AND max_percent <= 100),
    grade        VARCHAR(10)  NOT NULL,
    grade_point  NUMERIC(4,2),
    remarks      VARCHAR(100),
    created_at   TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at   TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_grading_scales_grade UNIQUE (school_id, scale_name, grade)
);

CREATE INDEX IF NOT EXISTS idx_grading_scales_school
    ON grading_scales (school_id, scale_name);

DROP TRIGGER IF EXISTS trg_grading_scales_updated_at ON grading_scales;
CREATE TRIGGER trg_grading_scales_updated_at
    BEFORE UPDATE ON grading_scales
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 2. exams
-- ============================================================================

CREATE TABLE IF NOT EXISTS exams (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id         UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    exam_code         VARCHAR(40)  NOT NULL,
    academic_year_id  UUID         NOT NULL,
    name              VARCHAR(120) NOT NULL,
    exam_type         VARCHAR(30)  NOT NULL DEFAULT 'MIDTERM'
                          CHECK (exam_type IN ('UNIT_TEST', 'MIDTERM', 'FINAL', 'PRACTICAL', 'OTHER')),
    start_date        DATE         NOT NULL,
    end_date          DATE         NOT NULL,
    status            VARCHAR(20)  NOT NULL DEFAULT 'DRAFT'
                          CHECK (status IN ('DRAFT', 'SCHEDULED', 'ONGOING', 'MARKS_LOCKED', 'PUBLISHED')),
    created_at        TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_exams_dates CHECK (end_date >= start_date),
    CONSTRAINT uq_exams_school_id UNIQUE (school_id, id),
    CONSTRAINT uq_exams_school_code UNIQUE (school_id, exam_code),
    CONSTRAINT fk_exams_year
        FOREIGN KEY (school_id, academic_year_id) REFERENCES academic_years(school_id, id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_exams_school_year_status
    ON exams (school_id, academic_year_id, status);

DROP TRIGGER IF EXISTS trg_exams_updated_at ON exams;
CREATE TRIGGER trg_exams_updated_at
    BEFORE UPDATE ON exams
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 3. exam_schedules
-- ============================================================================

CREATE TABLE IF NOT EXISTS exam_schedules (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id   UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    exam_id     UUID         NOT NULL,
    class_id    UUID         NOT NULL,
    subject_id  UUID         NOT NULL,
    exam_date   DATE         NOT NULL,
    start_time  TIME,
    end_time    TIME,
    room_no     VARCHAR(30),
    max_marks   NUMERIC(6,2) NOT NULL CHECK (max_marks > 0),
    pass_marks  NUMERIC(6,2) NOT NULL CHECK (pass_marks >= 0 AND pass_marks <= max_marks),
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at  TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_es_times CHECK (start_time IS NULL OR end_time IS NULL OR end_time > start_time),
    CONSTRAINT uq_exam_schedules_school_id UNIQUE (school_id, id),
    CONSTRAINT uq_exam_schedules_unique UNIQUE (school_id, exam_id, class_id, subject_id),
    CONSTRAINT fk_es_exam
        FOREIGN KEY (school_id, exam_id) REFERENCES exams(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_es_class
        FOREIGN KEY (school_id, class_id) REFERENCES classes(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_es_subject
        FOREIGN KEY (school_id, subject_id) REFERENCES subjects(school_id, id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_exam_schedules_lookup
    ON exam_schedules (school_id, exam_id, class_id);

DROP TRIGGER IF EXISTS trg_exam_schedules_updated_at ON exam_schedules;
CREATE TRIGGER trg_exam_schedules_updated_at
    BEFORE UPDATE ON exam_schedules
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 4. exam_marks
-- ============================================================================

CREATE TABLE IF NOT EXISTS exam_marks (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id         UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    exam_schedule_id  UUID         NOT NULL,
    student_id        UUID         NOT NULL,
    marks_obtained    NUMERIC(6,2) CHECK (marks_obtained IS NULL OR marks_obtained >= 0),
    is_absent         BOOLEAN      NOT NULL DEFAULT FALSE,
    grade             VARCHAR(10),
    remarks           VARCHAR(200),
    entered_by        UUID         NOT NULL,
    verified_by       UUID,
    is_locked         BOOLEAN      NOT NULL DEFAULT FALSE,
    created_at        TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_marks_absent CHECK (
        (is_absent = TRUE AND marks_obtained IS NULL)
        OR (is_absent = FALSE)
    ),
    CONSTRAINT uq_exam_marks_unique UNIQUE (school_id, exam_schedule_id, student_id),
    CONSTRAINT fk_em_schedule
        FOREIGN KEY (school_id, exam_schedule_id) REFERENCES exam_schedules(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_em_student
        FOREIGN KEY (school_id, student_id) REFERENCES students(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_em_entered_by
        FOREIGN KEY (school_id, entered_by) REFERENCES staff_registry(school_id, id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_exam_marks_student
    ON exam_marks (school_id, student_id);

DROP TRIGGER IF EXISTS trg_exam_marks_updated_at ON exam_marks;
CREATE TRIGGER trg_exam_marks_updated_at
    BEFORE UPDATE ON exam_marks
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 5. eligibility_rules (School-wise Admit Card & Exam Eligibility Rules)
-- ============================================================================

CREATE TABLE IF NOT EXISTS eligibility_rules (
    id                          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id                   UUID           NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    rule_code                   VARCHAR(40)    NOT NULL,
    rule_type                   VARCHAR(30)    NOT NULL DEFAULT 'ADMIT_CARD'
                                    CHECK (rule_type IN ('ADMIT_CARD', 'EXAM_RESULT', 'PROMOTION')),
    academic_year_id            UUID,
    exam_id                     UUID,
    feature_key                 VARCHAR(60)    NOT NULL DEFAULT 'ADMIT_CARD_FEE_GATE',
    max_allowed_due_amount      NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (max_allowed_due_amount >= 0),
    max_allowed_overdue_months  SMALLINT       NOT NULL DEFAULT 0 CHECK (max_allowed_overdue_months >= 0),
    min_attendance_percent      NUMERIC(5, 2)  NOT NULL DEFAULT 0.00
                                    CHECK (min_attendance_percent >= 0 AND min_attendance_percent <= 100),
    block_on_overdue_invoice    BOOLEAN        NOT NULL DEFAULT TRUE,
    allow_manual_override       BOOLEAN        NOT NULL DEFAULT TRUE,
    is_active                   BOOLEAN        NOT NULL DEFAULT TRUE,
    created_by                  UUID,
    created_at                  TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at                  TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_eligibility_rules_school_id UNIQUE (school_id, id),
    CONSTRAINT uq_eligibility_rules_school_code UNIQUE (school_id, rule_code),
    CONSTRAINT fk_er_year
        FOREIGN KEY (school_id, academic_year_id) REFERENCES academic_years(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_er_exam
        FOREIGN KEY (school_id, exam_id) REFERENCES exams(school_id, id) ON DELETE RESTRICT
);

COMMENT ON TABLE eligibility_rules IS
    'School-wise fee due / overdue months / attendance eligibility rules gated by school_features (ADMIT_CARD_FEE_GATE).';

CREATE INDEX IF NOT EXISTS idx_eligibility_rules_lookup
    ON eligibility_rules (school_id, rule_type, is_active, exam_id);

DROP TRIGGER IF EXISTS trg_eligibility_rules_updated_at ON eligibility_rules;
CREATE TRIGGER trg_eligibility_rules_updated_at
    BEFORE UPDATE ON eligibility_rules
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 6. admit_cards (Generated ID: {SCHOOL_CODE}-ADM-000001)
-- ============================================================================

CREATE TABLE IF NOT EXISTS admit_cards (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id       UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    admit_card_no   VARCHAR(40)  NOT NULL UNIQUE,        -- {SCHOOL_CODE}-ADM-000001
    exam_id         UUID         NOT NULL,
    student_id      UUID         NOT NULL,
    enrollment_id   UUID         NOT NULL,
    roll_no         VARCHAR(20),
    seat_no         VARCHAR(20),
    exam_center     VARCHAR(120),
    status          VARCHAR(20)  NOT NULL DEFAULT 'GENERATED'
                        CHECK (status IN ('GENERATED', 'ISSUED', 'REVOKED')),
    eligibility_rule_id    UUID,
    eligibility_overridden BOOLEAN NOT NULL DEFAULT FALSE,
    override_reason        TEXT,
    pdf_file_id     UUID,
    generated_by    UUID         NOT NULL,
    generated_at    TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_admit_cards_school_id UNIQUE (school_id, id),
    CONSTRAINT uq_admit_cards_school_no UNIQUE (school_id, admit_card_no),
    CONSTRAINT uq_admit_cards_exam_student UNIQUE (school_id, exam_id, student_id),
    CONSTRAINT fk_ac_exam
        FOREIGN KEY (school_id, exam_id) REFERENCES exams(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_ac_student
        FOREIGN KEY (school_id, student_id) REFERENCES students(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_ac_enrollment
        FOREIGN KEY (school_id, enrollment_id) REFERENCES student_enrollments(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_ac_eligibility_rule
        FOREIGN KEY (school_id, eligibility_rule_id) REFERENCES eligibility_rules(school_id, id) ON DELETE SET NULL,
    CONSTRAINT fk_ac_pdf_file
        FOREIGN KEY (school_id, pdf_file_id) REFERENCES files(school_id, id) ON DELETE SET NULL
);

COMMENT ON COLUMN admit_cards.admit_card_no IS
    'Generated sequentially via id_counters (ADMIT_CARD -> {SCHOOL_CODE}-ADM-000001).';

CREATE INDEX IF NOT EXISTS idx_admit_cards_exam_status
    ON admit_cards (school_id, exam_id, status);

DROP TRIGGER IF EXISTS trg_admit_cards_updated_at ON admit_cards;
CREATE TRIGGER trg_admit_cards_updated_at
    BEFORE UPDATE ON admit_cards
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

