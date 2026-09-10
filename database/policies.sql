-- ============================================================================
-- School Teacher Attendance System - Supabase Row Level Security (RLS) Policies
-- Target Database: Supabase PostgreSQL
-- Version: 1.1.0
-- ============================================================================

-- Security Architecture:
-- 1. Mobile (Flutter) and Desktop clients connect ONLY to the Flask REST API, NOT directly to Supabase DB tables.
-- 2. The Flask API backend connects to Supabase using the Service Role Key (bypassing RLS safely on server).
-- 3. All direct client access via Supabase REST API (anon / authenticated roles) is strictly revoked and denied.
-- 4. This prevents clients from bypassing business rules, QR validation, or attendance verification.

-- ============================================================================
-- 1. Enable RLS on All Tables
-- ============================================================================

ALTER TABLE admin_users ENABLE ROW LEVEL SECURITY;
ALTER TABLE teachers ENABLE ROW LEVEL SECURITY;
ALTER TABLE qr_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE attendance ENABLE ROW LEVEL SECURITY;
ALTER TABLE school_settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_logs ENABLE ROW LEVEL SECURITY;

-- ============================================================================
-- 2. Revoke Direct Public / Anonymous / Authenticated Permissions
-- ============================================================================

REVOKE ALL ON admin_users FROM anon, authenticated, public;
REVOKE ALL ON teachers FROM anon, authenticated, public;
REVOKE ALL ON qr_sessions FROM anon, authenticated, public;
REVOKE ALL ON attendance FROM anon, authenticated, public;
REVOKE ALL ON school_settings FROM anon, authenticated, public;
REVOKE ALL ON audit_logs FROM anon, authenticated, public;

-- Grant database access ONLY to service_role (used exclusively by Flask REST API backend)
GRANT ALL ON admin_users TO service_role;
GRANT ALL ON teachers TO service_role;
GRANT ALL ON qr_sessions TO service_role;
GRANT ALL ON attendance TO service_role;
GRANT ALL ON school_settings TO service_role;
GRANT ALL ON audit_logs TO service_role;

-- ============================================================================
-- 3. Explicit RLS Policies for Anonymous / Public Access (Deny All)
-- ============================================================================

CREATE POLICY "Deny anon access to admin_users" ON admin_users FOR ALL TO anon USING (false) WITH CHECK (false);
CREATE POLICY "Deny anon access to teachers" ON teachers FOR ALL TO anon USING (false) WITH CHECK (false);
CREATE POLICY "Deny anon access to qr_sessions" ON qr_sessions FOR ALL TO anon USING (false) WITH CHECK (false);
CREATE POLICY "Deny anon access to attendance" ON attendance FOR ALL TO anon USING (false) WITH CHECK (false);
CREATE POLICY "Deny anon access to school_settings" ON school_settings FOR ALL TO anon USING (false) WITH CHECK (false);
CREATE POLICY "Deny anon access to audit_logs" ON audit_logs FOR ALL TO anon USING (false) WITH CHECK (false);

-- ============================================================================
-- 4. Explicit RLS Policies for Authenticated Clients (Deny Direct Access)
-- ============================================================================

CREATE POLICY "Deny direct client access to admin_users" ON admin_users FOR ALL TO authenticated USING (false) WITH CHECK (false);
CREATE POLICY "Deny direct client access to teachers" ON teachers FOR ALL TO authenticated USING (false) WITH CHECK (false);
CREATE POLICY "Deny direct client access to qr_sessions" ON qr_sessions FOR ALL TO authenticated USING (false) WITH CHECK (false);
CREATE POLICY "Deny direct client access to attendance" ON attendance FOR ALL TO authenticated USING (false) WITH CHECK (false);
CREATE POLICY "Deny direct client access to school_settings" ON school_settings FOR ALL TO authenticated USING (false) WITH CHECK (false);
CREATE POLICY "Deny direct client access to audit_logs" ON audit_logs FOR ALL TO authenticated USING (false) WITH CHECK (false);

-- ============================================================================
-- 5. Service Role Policies (Backend API Privileged Access)
-- ============================================================================

CREATE POLICY "Service role full access to admin_users" ON admin_users FOR ALL TO service_role USING (true) WITH CHECK (true);
CREATE POLICY "Service role full access to teachers" ON teachers FOR ALL TO service_role USING (true) WITH CHECK (true);
CREATE POLICY "Service role full access to qr_sessions" ON qr_sessions FOR ALL TO service_role USING (true) WITH CHECK (true);
CREATE POLICY "Service role full access to attendance" ON attendance FOR ALL TO service_role USING (true) WITH CHECK (true);
CREATE POLICY "Service role full access to school_settings" ON school_settings FOR ALL TO service_role USING (true) WITH CHECK (true);
CREATE POLICY "Service role full access to audit_logs" ON audit_logs FOR ALL TO service_role USING (true) WITH CHECK (true);
