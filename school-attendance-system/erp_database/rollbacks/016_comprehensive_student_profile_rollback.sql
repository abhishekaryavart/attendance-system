-- ============================================================================
-- Rollback for ERP Migration 016: Comprehensive Student Profile & Case-Insensitive
-- Roll Uniqueness
--
-- SAFE DESTRUCTIVE ROLLBACK GUARD:
-- Refuses to silently discard populated permanent/structured addresses,
-- student_medical_profiles, restricted PEN/APAAR identifiers, guardian photos,
-- or PREVIOUS_MARKSHEET/ADDRESS_PROOF/GUARDIAN files unless explicitly cleared
-- first or SET LOCAL erp.allow_destructive_016_rollback = 'YES'.
-- ============================================================================

DO $$
DECLARE
    v_allow      TEXT;
    v_med_cnt    BIGINT := 0;
    v_stu_cnt    BIGINT := 0;
    v_app_cnt    BIGINT := 0;
    v_grd_cnt    BIGINT := 0;
    v_sg_cnt     BIGINT := 0;
    v_file_cnt   BIGINT := 0;
BEGIN
    v_allow := COALESCE(current_setting('erp.allow_destructive_016_rollback', true), '');

    IF v_allow <> 'YES' THEN
        IF to_regclass('public.student_medical_profiles') IS NOT NULL THEN
            SELECT COUNT(*) INTO v_med_cnt FROM student_medical_profiles;
        END IF;

        IF EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'students' AND column_name = 'permanent_address_line1'
        ) THEN
            SELECT COUNT(*) INTO v_stu_cnt
            FROM students
            WHERE nationality IS NOT NULL
               OR identification_mark IS NOT NULL
               OR current_address_line2 IS NOT NULL
               OR current_village_locality IS NOT NULL
               OR current_district IS NOT NULL
               OR current_country IS NOT NULL
               OR permanent_address_line1 IS NOT NULL
               OR permanent_city IS NOT NULL
               OR permanent_pincode IS NOT NULL
               OR previous_school_address IS NOT NULL
               OR previous_class IS NOT NULL
               OR previous_education_board IS NOT NULL
               OR tc_number IS NOT NULL
               OR tc_date IS NOT NULL
               OR pen_number IS NOT NULL
               OR apaar_id IS NOT NULL
               OR admission_type <> 'NEW'
               OR transport_required = TRUE
               OR hostel_required = TRUE;
        END IF;

        IF EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'admission_applications' AND column_name = 'permanent_address_line1'
        ) THEN
            SELECT COUNT(*) INTO v_app_cnt
            FROM admission_applications
            WHERE blood_group IS NOT NULL
               OR nationality IS NOT NULL
               OR religion IS NOT NULL
               OR category IS NOT NULL
               OR identification_mark IS NOT NULL
               OR student_mobile IS NOT NULL
               OR student_email IS NOT NULL
               OR current_city IS NOT NULL
               OR permanent_address_line1 IS NOT NULL
               OR previous_school_address IS NOT NULL
               OR tc_number IS NOT NULL
               OR pen_number IS NOT NULL
               OR apaar_id IS NOT NULL
               OR admission_type <> 'NEW'
               OR transport_required = TRUE
               OR hostel_required = TRUE;
        END IF;

        IF EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'guardians' AND column_name = 'photo_file_id'
        ) THEN
            SELECT COUNT(*) INTO v_grd_cnt FROM guardians WHERE photo_file_id IS NOT NULL;
        END IF;

        IF EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'student_guardians' AND column_name = 'is_emergency_contact'
        ) THEN
            SELECT COUNT(*) INTO v_sg_cnt FROM student_guardians WHERE is_emergency_contact = TRUE;
        END IF;

        SELECT COUNT(*) INTO v_file_cnt
        FROM files
        WHERE owner_entity_type = 'GUARDIAN'
           OR category IN ('PREVIOUS_MARKSHEET', 'ADDRESS_PROOF');

        IF v_med_cnt > 0 OR v_stu_cnt > 0 OR v_app_cnt > 0 OR v_grd_cnt > 0 OR v_sg_cnt > 0 OR v_file_cnt > 0 THEN
            RAISE EXCEPTION
                'Refusing destructive rollback of Migration 016: populated medical(%), student_016(%), admission_016(%), guardian_photo(%), sg_emergency(%), or files_016(%) rows exist.',
                v_med_cnt, v_stu_cnt, v_app_cnt, v_grd_cnt, v_sg_cnt, v_file_cnt;
        END IF;
    END IF;
END $$;

-- 1. Restore Migration 015 exact-case roll_no indexes
DROP INDEX IF EXISTS uq_enrollments_section_roll_no_ci;
DROP INDEX IF EXISTS uq_enrollments_class_roll_no_ci;

CREATE UNIQUE INDEX IF NOT EXISTS uq_enrollments_section_roll_no
    ON student_enrollments (school_id, academic_year_id, class_id, section_id, roll_no)
    WHERE section_id IS NOT NULL AND roll_no IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_enrollments_class_roll_no
    ON student_enrollments (school_id, academic_year_id, class_id, roll_no)
    WHERE section_id IS NULL AND roll_no IS NOT NULL;

-- 2. Revert student_guardians & guardians
ALTER TABLE IF EXISTS student_guardians
    DROP CONSTRAINT IF EXISTS chk_sg_inactive_not_active_contact;
ALTER TABLE IF EXISTS student_guardians
    DROP COLUMN IF EXISTS is_emergency_contact;
ALTER TABLE IF EXISTS student_guardians
    ADD CONSTRAINT chk_sg_inactive_not_active_contact
    CHECK (is_active = TRUE OR (is_primary_contact = FALSE AND is_fee_payer = FALSE));

ALTER TABLE IF EXISTS guardians
    DROP CONSTRAINT IF EXISTS fk_guardians_photo_file;
ALTER TABLE IF EXISTS guardians
    DROP COLUMN IF EXISTS photo_file_id;

-- 3. Drop student_medical_profiles
DROP TRIGGER IF EXISTS trg_student_medical_profiles_updated_at ON student_medical_profiles;
DROP TABLE IF EXISTS student_medical_profiles CASCADE;

-- 4. Revert students & admission_applications columns
DROP INDEX IF EXISTS uq_students_school_apaar;
DROP INDEX IF EXISTS uq_students_school_pen;
ALTER TABLE IF EXISTS students
    DROP CONSTRAINT IF EXISTS chk_students_blood_group,
    DROP CONSTRAINT IF EXISTS chk_students_admission_type,
    DROP CONSTRAINT IF EXISTS chk_students_pen_nonblank,
    DROP CONSTRAINT IF EXISTS chk_students_apaar_nonblank;

ALTER TABLE IF EXISTS students
    DROP COLUMN IF EXISTS hostel_required,
    DROP COLUMN IF EXISTS transport_required,
    DROP COLUMN IF EXISTS admission_type,
    DROP COLUMN IF EXISTS apaar_id,
    DROP COLUMN IF EXISTS pen_number,
    DROP COLUMN IF EXISTS tc_date,
    DROP COLUMN IF EXISTS tc_number,
    DROP COLUMN IF EXISTS previous_education_board,
    DROP COLUMN IF EXISTS previous_class,
    DROP COLUMN IF EXISTS previous_school_address,
    DROP COLUMN IF EXISTS permanent_country,
    DROP COLUMN IF EXISTS permanent_pincode,
    DROP COLUMN IF EXISTS permanent_state,
    DROP COLUMN IF EXISTS permanent_district,
    DROP COLUMN IF EXISTS permanent_city,
    DROP COLUMN IF EXISTS permanent_village_locality,
    DROP COLUMN IF EXISTS permanent_address_line2,
    DROP COLUMN IF EXISTS permanent_address_line1,
    DROP COLUMN IF EXISTS same_as_current_address,
    DROP COLUMN IF EXISTS current_country,
    DROP COLUMN IF EXISTS current_district,
    DROP COLUMN IF EXISTS current_village_locality,
    DROP COLUMN IF EXISTS current_address_line2,
    DROP COLUMN IF EXISTS current_address_line1,
    DROP COLUMN IF EXISTS identification_mark,
    DROP COLUMN IF EXISTS nationality;

UPDATE students SET pincode = LEFT(pincode, 10) WHERE pincode IS NOT NULL AND LENGTH(pincode) > 10;
ALTER TABLE IF EXISTS students
    ALTER COLUMN pincode TYPE VARCHAR(10);

ALTER TABLE IF EXISTS admission_applications
    DROP CONSTRAINT IF EXISTS chk_admission_blood_group,
    DROP CONSTRAINT IF EXISTS chk_admission_type;

ALTER TABLE IF EXISTS admission_applications
    DROP COLUMN IF EXISTS hostel_required,
    DROP COLUMN IF EXISTS transport_required,
    DROP COLUMN IF EXISTS admission_type,
    DROP COLUMN IF EXISTS apaar_id,
    DROP COLUMN IF EXISTS pen_number,
    DROP COLUMN IF EXISTS tc_date,
    DROP COLUMN IF EXISTS tc_number,
    DROP COLUMN IF EXISTS previous_education_board,
    DROP COLUMN IF EXISTS previous_class,
    DROP COLUMN IF EXISTS previous_school_address,
    DROP COLUMN IF EXISTS permanent_country,
    DROP COLUMN IF EXISTS permanent_pincode,
    DROP COLUMN IF EXISTS permanent_state,
    DROP COLUMN IF EXISTS permanent_district,
    DROP COLUMN IF EXISTS permanent_city,
    DROP COLUMN IF EXISTS permanent_village_locality,
    DROP COLUMN IF EXISTS permanent_address_line2,
    DROP COLUMN IF EXISTS permanent_address_line1,
    DROP COLUMN IF EXISTS same_as_current_address,
    DROP COLUMN IF EXISTS current_country,
    DROP COLUMN IF EXISTS current_pincode,
    DROP COLUMN IF EXISTS current_state,
    DROP COLUMN IF EXISTS current_district,
    DROP COLUMN IF EXISTS current_city,
    DROP COLUMN IF EXISTS current_village_locality,
    DROP COLUMN IF EXISTS current_address_line2,
    DROP COLUMN IF EXISTS current_address_line1,
    DROP COLUMN IF EXISTS student_email,
    DROP COLUMN IF EXISTS student_mobile,
    DROP COLUMN IF EXISTS identification_mark,
    DROP COLUMN IF EXISTS category,
    DROP COLUMN IF EXISTS religion,
    DROP COLUMN IF EXISTS nationality,
    DROP COLUMN IF EXISTS blood_group;

-- 5. Restore original Migration 003 files CHECK constraints
ALTER TABLE IF EXISTS files
    DROP CONSTRAINT IF EXISTS chk_files_owner_entity_type,
    DROP CONSTRAINT IF EXISTS chk_files_category;

ALTER TABLE files
    ADD CONSTRAINT files_owner_entity_type_check
    CHECK (owner_entity_type IN (
        'SCHOOL', 'STAFF', 'ERP_USER', 'STUDENT',
        'ADMISSION', 'ADMIT_CARD', 'INVOICE', 'PAYMENT',
        'RECEIPT', 'EXAM', 'VEHICLE', 'OTHER'
    ));

ALTER TABLE files
    ADD CONSTRAINT files_category_check
    CHECK (category IN (
        'PHOTO', 'DOCUMENT', 'ID_PROOF', 'BIRTH_CERT',
        'TC', 'RECEIPT_PDF', 'INVOICE_PDF', 'ADMIT_CARD_PDF',
        'LOGO', 'OTHER'
    ));
