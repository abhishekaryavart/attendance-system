-- IndicPro ERP — Step 14.6I Production Database Hardening & Restricted Runtime Role (REFERENCE TEMPLATE ONLY)
-- DO NOT EXECUTE AUTOMATICALLY.
-- Run Step A against postgres (superuser), Step B against erp_db AFTER migrations 001–021 + seed.sql complete,
-- and Step C as read-only verification checks.
-- Preserves attendance_db, erp_test_db, and existing erp_legacy_reader password/permissions untouched.

-- ============================================================================
-- Step A: Harden owner role erp_user and create DML-only runtime role erp_runtime_user
-- (Connect to database: postgres as postgres superuser)
-- ============================================================================
BEGIN;

ALTER ROLE erp_user WITH
    NOSUPERUSER
    NOCREATEDB
    NOCREATEROLE
    NOREPLICATION
    NOBYPASSRLS
    CONNECTION LIMIT 5;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'erp_runtime_user') THEN
        CREATE ROLE erp_runtime_user WITH
            LOGIN
            NOSUPERUSER
            NOCREATEDB
            NOCREATEROLE
            NOREPLICATION
            NOBYPASSRLS
            CONNECTION LIMIT 5
            PASSWORD '<CHANGE_WITH_STRONG_RANDOM_RUNTIME_PASSWORD>';
    END IF;
END
$$;

REVOKE ALL ON DATABASE erp_db FROM PUBLIC;
GRANT CONNECT ON DATABASE erp_db TO erp_user, erp_runtime_user;

COMMIT;

-- ============================================================================
-- Step B: Grant restricted runtime DML privileges ONLY inside erp_db
-- (Connect to database: erp_db AFTER `python scripts/migrate.py apply` and `seed` complete!)
-- erp_runtime_user has zero DDL/DROP/ALTER/TRUNCATE rights, zero write access to
-- erp_schema_migrations, zero UPDATE/DELETE on append-only audit/ledger tables,
-- and zero access to erp_test_db or attendance_db.
-- ============================================================================
BEGIN;

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE CREATE ON SCHEMA public FROM erp_runtime_user;
GRANT USAGE ON SCHEMA public TO erp_runtime_user;

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM erp_runtime_user;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO erp_runtime_user;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO erp_runtime_user;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO erp_runtime_user;

-- Protect migration ledger and append-only audit/financial ledger tables from runtime modification
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public.erp_schema_migrations FROM erp_runtime_user;
GRANT SELECT ON public.erp_schema_migrations TO erp_runtime_user;
REVOKE UPDATE, DELETE, TRUNCATE ON public.erp_audit_logs, public.platform_audit_logs, public.student_fee_ledger FROM erp_runtime_user;

-- Ensure future migrations applied by erp_user automatically extend DML grants (excluding TRUNCATE/DDL)
ALTER DEFAULT PRIVILEGES FOR ROLE erp_user IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO erp_runtime_user;
ALTER DEFAULT PRIVILEGES FOR ROLE erp_user IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO erp_runtime_user;
ALTER DEFAULT PRIVILEGES FOR ROLE erp_user IN SCHEMA public
    GRANT EXECUTE ON FUNCTIONS TO erp_runtime_user;

COMMIT;

-- ============================================================================
-- Step C: Post-hardening read-only verification queries (run manually)
-- ============================================================================
-- 1. Verify database ACLs & role privileges (run in postgres):
-- SELECT datname, pg_get_userbyid(datdba) AS owner, datacl FROM pg_database WHERE datname IN ('erp_db', 'erp_test_db', 'attendance_db');
-- SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls, rolconnlimit
-- FROM pg_roles WHERE rolname IN ('erp_user', 'erp_runtime_user', 'erp_test_user', 'erp_legacy_reader');
--
-- 2. Verify migration ledger protection & zero unnecessary TRUNCATE/TRIGGER/REFERENCES in erp_db (run in erp_db):
-- SELECT table_name, privilege_type
-- FROM information_schema.role_table_grants
-- WHERE grantee = 'erp_runtime_user' AND table_schema = 'public'
--   AND (table_name IN ('erp_schema_migrations', 'erp_audit_logs', 'platform_audit_logs', 'student_fee_ledger')
--        OR privilege_type IN ('TRUNCATE', 'REFERENCES', 'TRIGGER'))
-- ORDER BY table_name, privilege_type;
--
-- 3. Verify zero table access for erp_user / erp_runtime_user AND exact column-only grants for erp_legacy_reader (run in attendance_db):
-- SELECT grantee, table_name, privilege_type FROM information_schema.role_table_grants WHERE grantee IN ('erp_user', 'erp_runtime_user') AND table_schema = 'public';
-- SELECT table_name, column_name, privilege_type FROM information_schema.column_privileges WHERE grantee = 'erp_legacy_reader' ORDER BY table_name, column_name;
