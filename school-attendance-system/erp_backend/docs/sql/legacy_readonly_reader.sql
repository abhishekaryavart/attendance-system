-- IndicPro ERP — Step 14.2 Least-Privilege Legacy Registry Reader Role (REFERENCE TEMPLATE ONLY)
-- DO NOT EXECUTE AUTOMATICALLY. Review on VPS and run manually against attendance_db (or attendance_test_db for staging) as a PostgreSQL superuser.
-- Keeps existing erp_user / erp_test_user isolated (zero SELECT on attendance_db tables).
-- Replace <CHANGE_WITH_STRONG_RANDOM_PASSWORD> before running.

BEGIN;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'erp_legacy_reader') THEN
        CREATE ROLE erp_legacy_reader WITH
            LOGIN
            NOSUPERUSER
            NOCREATEDB
            NOCREATEROLE
            NOREPLICATION
            CONNECTION LIMIT 5
            PASSWORD '<CHANGE_WITH_STRONG_RANDOM_PASSWORD>';
    END IF;
END
$$;

-- Enforce read-only transactions for this role at role level as defense in depth
ALTER ROLE erp_legacy_reader SET default_transaction_read_only = on;

-- Database connect + schema USAGE only
GRANT CONNECT ON DATABASE attendance_db TO erp_legacy_reader;
GRANT USAGE ON SCHEMA public TO erp_legacy_reader;

-- Defense in depth: ensure no broad table privileges exist
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM erp_legacy_reader;

-- Exact columns required by erp_backend/app/legacy/school_repository.py
GRANT SELECT (
    id,
    school_code,
    school_name,
    status,
    approval_status,
    official_email,
    official_phone,
    city,
    state,
    updated_at,
    created_at
) ON public.schools TO erp_legacy_reader;

-- Exact columns required by erp_backend/app/legacy/staff_repository.py (teachers)
GRANT SELECT (
    id,
    school_id,
    teacher_code,
    name,
    role,
    department,
    designation,
    status,
    updated_at,
    created_at
) ON public.teachers TO erp_legacy_reader;

-- Exact columns required by erp_backend/app/legacy/staff_repository.py (admin_users)
-- Password hashes and unrelated legacy attendance tables remain completely inaccessible.
GRANT SELECT (
    id,
    school_id,
    username,
    full_name,
    role,
    status,
    updated_at,
    created_at
) ON public.admin_users TO erp_legacy_reader;

COMMIT;

-- Post-creation verification (run while connected to attendance_db):
-- SELECT table_name, column_name, privilege_type
-- FROM information_schema.column_privileges
-- WHERE grantee = 'erp_legacy_reader'
-- ORDER BY table_name, column_name;
