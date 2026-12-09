-- ============================================================================
-- ERP Database Migration 016: Comprehensive Student Profile, Structured
-- Addresses, Restricted Medical Profile, Guardian Photo, Private Doc Types &
-- Case-Insensitive Roll Number Integrity (Step 7I)
-- Target Database: erp_db (Configured via ERP_DATABASE_URL)
-- Depends on: 001_core.sql, 003_files.sql, 004_academics.sql,
--             005_students.sql, 015_student_management_extensions.sql
--
-- Additive & backward-compatible (migrations 001-015 untouched):
--   1. Normalizes & validates existing blood_group values cleanly without
--      inventing medical info; detects case-insensitive roll_no collisions.
--   2. Extends admission_applications & students with comprehensive optional
--      personal details, independent structured Current & Permanent addresses,
--      previous school details, optional restricted government identifiers
--      (PEN, APAAR ID), and admission preference indicators (NEW/TRANSFER,
--      transport_required, hostel_required).
--   3. Creates restricted student_medical_profiles table (no conflicting
--      duplicate blood_group; supports admission -> student carry-over).
--   4. Extends guardians (photo_file_id) & student_guardians
--      (is_emergency_contact).
--   5. Extends files CHECK constraints to support GUARDIAN owner and
--      PREVIOUS_MARKSHEET / ADDRESS_PROOF categories.
--   6. Upgrades student_enrollments roll uniqueness to LOWER(BTRIM(roll_no)).
-- ============================================================================

-- ============================================================================
-- 0. Pre-Migration Normalization & Conflict Detection
-- ============================================================================

-- Safely normalize valid case/whitespace variants of existing blood_group first
UPDATE students
SET blood_group = CASE
    WHEN UPPER(BTRIM(blood_group)) = 'UNKNOWN' THEN 'UNKNOWN'
    ELSE UPPER(REPLACE(BTRIM(blood_group), ' ', ''))
END
WHERE blood_group IS NOT NULL
  AND UPPER(REPLACE(BTRIM(blood_group), ' ', '')) IN (
      'A+', 'A-', 'B+', 'B-', 'AB+', 'AB-', 'O+', 'O-', 'UNKNOWN'
  );

DO $$
DECLARE
    v_bad_bg          BIGINT;
    v_bad_bg_sample   TEXT;
    v_dup_sec_ci      BIGINT;
    v_dup_cls_ci      BIGINT;
BEGIN
    SELECT COUNT(*), STRING_AGG(DISTINCT blood_group, ', ')
    INTO v_bad_bg, v_bad_bg_sample
    FROM students
    WHERE blood_group IS NOT NULL
      AND blood_group NOT IN ('A+', 'A-', 'B+', 'B-', 'AB+', 'AB-', 'O+', 'O-', 'UNKNOWN');
    IF v_bad_bg > 0 THEN
        RAISE EXCEPTION
            'Migration 016 aborted: % invalid students.blood_group row(s) detected (%). Reconcile before applying.',
            v_bad_bg, COALESCE(v_bad_bg_sample, 'unknown');
    END IF;

    SELECT COUNT(*) INTO v_dup_sec_ci
    FROM (
        SELECT school_id, academic_year_id, class_id, section_id, LOWER(BTRIM(roll_no))
        FROM student_enrollments
        WHERE section_id IS NOT NULL AND roll_no IS NOT NULL
        GROUP BY school_id, academic_year_id, class_id, section_id, LOWER(BTRIM(roll_no))
        HAVING COUNT(*) > 1
    ) ds;
    IF v_dup_sec_ci > 0 THEN
        RAISE EXCEPTION
            'Migration 016 aborted: % case-insensitive duplicate section roll_no conflict(s) detected.',
            v_dup_sec_ci;
    END IF;

    SELECT COUNT(*) INTO v_dup_cls_ci
    FROM (
        SELECT school_id, academic_year_id, class_id, LOWER(BTRIM(roll_no))
        FROM student_enrollments
        WHERE section_id IS NULL AND roll_no IS NOT NULL
        GROUP BY school_id, academic_year_id, class_id, LOWER(BTRIM(roll_no))
        HAVING COUNT(*) > 1
    ) dc;
    IF v_dup_cls_ci > 0 THEN
        RAISE EXCEPTION
            'Migration 016 aborted: % case-insensitive duplicate class-level roll_no conflict(s) detected.',
            v_dup_cls_ci;
    END IF;
END $$;

-- ============================================================================
-- 1. Extend files CHECK Constraints (GUARDIAN, PREVIOUS_MARKSHEET, ADDRESS_PROOF)
-- ============================================================================

DO $$
DECLARE
    v_con_name TEXT;
BEGIN
    FOR v_con_name IN
        SELECT conname
        FROM pg_constraint
        WHERE conrelid = 'files'::regclass
          AND contype = 'c'
          AND (pg_get_constraintdef(oid) ILIKE '%owner_entity_type%'
               OR conname = 'chk_files_owner_entity_type')
    LOOP
        EXECUTE format('ALTER TABLE files DROP CONSTRAINT IF EXISTS %I;', v_con_name);
    END LOOP;

    FOR v_con_name IN
        SELECT conname
        FROM pg_constraint
        WHERE conrelid = 'files'::regclass
          AND contype = 'c'
          AND (pg_get_constraintdef(oid) ILIKE '%category%'
               OR conname = 'chk_files_category')
    LOOP
        EXECUTE format('ALTER TABLE files DROP CONSTRAINT IF EXISTS %I;', v_con_name);
    END LOOP;
END $$;

ALTER TABLE files
    ADD CONSTRAINT chk_files_owner_entity_type
    CHECK (owner_entity_type IN (
        'SCHOOL', 'STAFF', 'ERP_USER', 'STUDENT', 'GUARDIAN',
        'ADMISSION', 'ADMIT_CARD', 'INVOICE', 'PAYMENT',
        'RECEIPT', 'EXAM', 'VEHICLE', 'OTHER'
    ));

ALTER TABLE files
    ADD CONSTRAINT chk_files_category
    CHECK (category IN (
        'PHOTO', 'DOCUMENT', 'ID_PROOF', 'BIRTH_CERT', 'TC',
        'PREVIOUS_MARKSHEET', 'ADDRESS_PROOF',
        'RECEIPT_PDF', 'INVOICE_PDF', 'ADMIT_CARD_PDF',
        'LOGO', 'OTHER'
    ));

-- ============================================================================
-- 2. Comprehensive Personal, Address, Previous School, Gov IDs & Preferences
--    on admission_applications & students (Preserving Existing Data)
-- ============================================================================

ALTER TABLE admission_applications
    ADD COLUMN IF NOT EXISTS blood_group               VARCHAR(10),
    ADD COLUMN IF NOT EXISTS nationality               VARCHAR(80),
    ADD COLUMN IF NOT EXISTS religion                  VARCHAR(40),
    ADD COLUMN IF NOT EXISTS category                  VARCHAR(30),
    ADD COLUMN IF NOT EXISTS identification_mark       VARCHAR(200),
    ADD COLUMN IF NOT EXISTS student_mobile            VARCHAR(20),
    ADD COLUMN IF NOT EXISTS student_email             VARCHAR(255),
    ADD COLUMN IF NOT EXISTS current_address_line1     VARCHAR(200),
    ADD COLUMN IF NOT EXISTS current_address_line2     VARCHAR(200),
    ADD COLUMN IF NOT EXISTS current_village_locality  VARCHAR(120),
    ADD COLUMN IF NOT EXISTS current_city              VARCHAR(100),
    ADD COLUMN IF NOT EXISTS current_district          VARCHAR(100),
    ADD COLUMN IF NOT EXISTS current_state             VARCHAR(100),
    ADD COLUMN IF NOT EXISTS current_pincode           VARCHAR(20),
    ADD COLUMN IF NOT EXISTS current_country           VARCHAR(80),
    ADD COLUMN IF NOT EXISTS same_as_current_address   BOOLEAN      NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS permanent_address_line1   VARCHAR(200),
    ADD COLUMN IF NOT EXISTS permanent_address_line2   VARCHAR(200),
    ADD COLUMN IF NOT EXISTS permanent_village_locality VARCHAR(120),
    ADD COLUMN IF NOT EXISTS permanent_city            VARCHAR(100),
    ADD COLUMN IF NOT EXISTS permanent_district        VARCHAR(100),
    ADD COLUMN IF NOT EXISTS permanent_state           VARCHAR(100),
    ADD COLUMN IF NOT EXISTS permanent_pincode         VARCHAR(20),
    ADD COLUMN IF NOT EXISTS permanent_country         VARCHAR(80),
    ADD COLUMN IF NOT EXISTS previous_school_address   VARCHAR(300),
    ADD COLUMN IF NOT EXISTS previous_class            VARCHAR(60),
    ADD COLUMN IF NOT EXISTS previous_education_board  VARCHAR(100),
    ADD COLUMN IF NOT EXISTS tc_number                 VARCHAR(60),
    ADD COLUMN IF NOT EXISTS tc_date                   DATE,
    ADD COLUMN IF NOT EXISTS pen_number                VARCHAR(30),
    ADD COLUMN IF NOT EXISTS apaar_id                  VARCHAR(30),
    ADD COLUMN IF NOT EXISTS admission_type            VARCHAR(20)  NOT NULL DEFAULT 'NEW',
    ADD COLUMN IF NOT EXISTS transport_required        BOOLEAN      NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS hostel_required           BOOLEAN      NOT NULL DEFAULT FALSE;

ALTER TABLE admission_applications
    DROP CONSTRAINT IF EXISTS chk_admission_blood_group,
    DROP CONSTRAINT IF EXISTS chk_admission_type;
ALTER TABLE admission_applications
    ADD CONSTRAINT chk_admission_blood_group
        CHECK (blood_group IS NULL OR blood_group IN ('A+', 'A-', 'B+', 'B-', 'AB+', 'AB-', 'O+', 'O-', 'UNKNOWN')),
    ADD CONSTRAINT chk_admission_type
        CHECK (admission_type IN ('NEW', 'TRANSFER'));

-- Preserve existing admission_applications.address as current_address_line1 basis without touching permanent_*
UPDATE admission_applications
SET current_address_line1 = LEFT(BTRIM(address), 200)
WHERE address IS NOT NULL
  AND LENGTH(BTRIM(address)) > 0
  AND current_address_line1 IS NULL;

-- Expand students.pincode to VARCHAR(20) cleanly to match international/extended postal codes
ALTER TABLE students
    ALTER COLUMN pincode TYPE VARCHAR(20);

ALTER TABLE students
    ADD COLUMN IF NOT EXISTS nationality                VARCHAR(80),
    ADD COLUMN IF NOT EXISTS identification_mark        VARCHAR(200),
    ADD COLUMN IF NOT EXISTS current_address_line1      VARCHAR(200),
    ADD COLUMN IF NOT EXISTS current_address_line2      VARCHAR(200),
    ADD COLUMN IF NOT EXISTS current_village_locality   VARCHAR(120),
    ADD COLUMN IF NOT EXISTS current_district           VARCHAR(100),
    ADD COLUMN IF NOT EXISTS current_country            VARCHAR(80),
    ADD COLUMN IF NOT EXISTS same_as_current_address    BOOLEAN      NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS permanent_address_line1    VARCHAR(200),
    ADD COLUMN IF NOT EXISTS permanent_address_line2    VARCHAR(200),
    ADD COLUMN IF NOT EXISTS permanent_village_locality VARCHAR(120),
    ADD COLUMN IF NOT EXISTS permanent_city             VARCHAR(100),
    ADD COLUMN IF NOT EXISTS permanent_district         VARCHAR(100),
    ADD COLUMN IF NOT EXISTS permanent_state            VARCHAR(100),
    ADD COLUMN IF NOT EXISTS permanent_pincode          VARCHAR(20),
    ADD COLUMN IF NOT EXISTS permanent_country          VARCHAR(80),
    ADD COLUMN IF NOT EXISTS previous_school_address    VARCHAR(300),
    ADD COLUMN IF NOT EXISTS previous_class             VARCHAR(60),
    ADD COLUMN IF NOT EXISTS previous_education_board   VARCHAR(100),
    ADD COLUMN IF NOT EXISTS tc_number                  VARCHAR(60),
    ADD COLUMN IF NOT EXISTS tc_date                    DATE,
    ADD COLUMN IF NOT EXISTS pen_number                 VARCHAR(30),
    ADD COLUMN IF NOT EXISTS apaar_id                   VARCHAR(30),
    ADD COLUMN IF NOT EXISTS admission_type             VARCHAR(20)  NOT NULL DEFAULT 'NEW',
    ADD COLUMN IF NOT EXISTS transport_required         BOOLEAN      NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS hostel_required            BOOLEAN      NOT NULL DEFAULT FALSE;

ALTER TABLE students
    DROP CONSTRAINT IF EXISTS chk_students_blood_group,
    DROP CONSTRAINT IF EXISTS chk_students_admission_type,
    DROP CONSTRAINT IF EXISTS chk_students_pen_nonblank,
    DROP CONSTRAINT IF EXISTS chk_students_apaar_nonblank;
ALTER TABLE students
    ADD CONSTRAINT chk_students_blood_group
        CHECK (blood_group IS NULL OR blood_group IN ('A+', 'A-', 'B+', 'B-', 'AB+', 'AB-', 'O+', 'O-', 'UNKNOWN')),
    ADD CONSTRAINT chk_students_admission_type
        CHECK (admission_type IN ('NEW', 'TRANSFER')),
    ADD CONSTRAINT chk_students_pen_nonblank
        CHECK (pen_number IS NULL OR (LENGTH(BTRIM(pen_number)) > 0 AND pen_number = BTRIM(pen_number))),
    ADD CONSTRAINT chk_students_apaar_nonblank
        CHECK (apaar_id IS NULL OR (LENGTH(BTRIM(apaar_id)) > 0 AND apaar_id = BTRIM(apaar_id)));

CREATE UNIQUE INDEX IF NOT EXISTS uq_students_school_pen
    ON students (school_id, UPPER(BTRIM(pen_number)))
    WHERE pen_number IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_students_school_apaar
    ON students (school_id, UPPER(BTRIM(apaar_id)))
    WHERE apaar_id IS NOT NULL;

-- Safe non-destructive seed of current_address_line1 from existing flat address; never fabricates district/locality/country or permanent address
UPDATE students
SET current_address_line1 = LEFT(BTRIM(address), 200)
WHERE address IS NOT NULL
  AND LENGTH(BTRIM(address)) > 0
  AND current_address_line1 IS NULL;

-- ============================================================================
-- 3. Restricted Medical & Emergency Profiles (Isolated PHI Table)
--    Maintains one authoritative blood_group on students / admission_applications
-- ============================================================================

CREATE TABLE IF NOT EXISTS student_medical_profiles (
    id                           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id                    UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    student_id                   UUID,
    admission_application_id     UUID,
    allergies                    TEXT,
    existing_medical_conditions  TEXT,
    regular_medication           TEXT,
    special_medical_requirements TEXT,
    disability_requirements      TEXT,
    emergency_contact_name       VARCHAR(120),
    emergency_contact_relationship VARCHAR(40),
    emergency_contact_number     VARCHAR(20),
    created_at                   TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at                   TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_medical_owner_present
        CHECK (student_id IS NOT NULL OR admission_application_id IS NOT NULL),
    CONSTRAINT fk_medical_student
        FOREIGN KEY (school_id, student_id) REFERENCES students(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_medical_admission
        FOREIGN KEY (school_id, admission_application_id) REFERENCES admission_applications(school_id, id) ON DELETE RESTRICT
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_medical_profiles_student
    ON student_medical_profiles (school_id, student_id)
    WHERE student_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_medical_profiles_admission
    ON student_medical_profiles (school_id, admission_application_id)
    WHERE admission_application_id IS NOT NULL;

DROP TRIGGER IF EXISTS trg_student_medical_profiles_updated_at ON student_medical_profiles;
CREATE TRIGGER trg_student_medical_profiles_updated_at
    BEFORE UPDATE ON student_medical_profiles
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 4. Guardian Photo & Emergency Contact Flag
-- ============================================================================

ALTER TABLE guardians
    ADD COLUMN IF NOT EXISTS photo_file_id UUID;

ALTER TABLE guardians
    DROP CONSTRAINT IF EXISTS fk_guardians_photo_file;
ALTER TABLE guardians
    ADD CONSTRAINT fk_guardians_photo_file
    FOREIGN KEY (school_id, photo_file_id) REFERENCES files(school_id, id) ON DELETE SET NULL;

ALTER TABLE student_guardians
    ADD COLUMN IF NOT EXISTS is_emergency_contact BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE student_guardians
    DROP CONSTRAINT IF EXISTS chk_sg_inactive_not_active_contact;
ALTER TABLE student_guardians
    ADD CONSTRAINT chk_sg_inactive_not_active_contact
    CHECK (is_active = TRUE OR (is_primary_contact = FALSE AND is_fee_payer = FALSE AND is_emergency_contact = FALSE));

-- ============================================================================
-- 5. Case-Insensitive Roll Number Integrity (LOWER(BTRIM(roll_no)))
-- ============================================================================

DROP INDEX IF EXISTS uq_enrollments_section_roll_no;
DROP INDEX IF EXISTS uq_enrollments_class_roll_no;

CREATE UNIQUE INDEX IF NOT EXISTS uq_enrollments_section_roll_no_ci
    ON student_enrollments (school_id, academic_year_id, class_id, section_id, LOWER(BTRIM(roll_no)))
    WHERE section_id IS NOT NULL AND roll_no IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_enrollments_class_roll_no_ci
    ON student_enrollments (school_id, academic_year_id, class_id, LOWER(BTRIM(roll_no)))
    WHERE section_id IS NULL AND roll_no IS NOT NULL;
