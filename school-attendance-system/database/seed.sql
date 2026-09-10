-- ============================================================================
-- School Teacher Attendance System - Development Seed Data
-- ENVIRONMENT: DEVELOPMENT ONLY
-- WARNING: NEVER RUN THIS SCRIPT IN PRODUCTION
-- ============================================================================

-- 1. Insert Initial School Settings
INSERT INTO school_settings (
    id,
    early_in_before,
    school_start_time,
    late_after,
    school_end_time,
    early_out_before,
    timezone
) VALUES (
    1,
    '08:50:00',
    '09:00:00',
    '09:10:00',
    '16:00:00',
    '15:50:00',
    'Asia/Kolkata'
) ON CONFLICT (id) DO UPDATE SET
    early_in_before = EXCLUDED.early_in_before,
    school_start_time = EXCLUDED.school_start_time,
    late_after = EXCLUDED.late_after,
    school_end_time = EXCLUDED.school_end_time,
    early_out_before = EXCLUDED.early_out_before,
    timezone = EXCLUDED.timezone,
    updated_at = CURRENT_TIMESTAMP;

-- 2. Insert Development Admin User
-- Test Credential (DEV ONLY): username='admin_dev', password='DevTestAdmin123!'
-- Password Hash below is a standard hashed version for development testing only.
INSERT INTO admin_users (
    id,
    username,
    email,
    password_hash,
    full_name,
    role,
    status
) VALUES (
    '11111111-1111-1111-1111-111111111111',
    'admin_dev',
    'admin.dev@school.local',
    'pbkdf2:sha256:600000$DEVONLYHASH$6a267f893d56711c29e4d0bcf3b3b482bc26123456789abcdef0123456789abc',
    'System Administrator (DEV)',
    'super_admin',
    'active'
) ON CONFLICT (username) DO NOTHING;

-- 3. Insert Development Sample Teachers
-- Test Credential (DEV ONLY): mobile='9876543210', password='DevTeacherPass123!'
INSERT INTO teachers (
    id,
    teacher_code,
    name,
    mobile,
    email,
    password_hash,
    department,
    designation,
    status
) VALUES (
    '22222222-2222-2222-2222-222222222222',
    'TCH-1001',
    'Robert Smith (DEV TEST)',
    '9876543210',
    'robert.smith@school.local',
    'pbkdf2:sha256:600000$DEVONLYHASH$7b378f994e67822d30f5e1cdg4c4c593cd3723456789abcdef0123456789bcd',
    'Mathematics',
    'Senior Teacher',
    'active'
), (
    '33333333-3333-3333-3333-333333333333',
    'TCH-1002',
    'Alice Johnson (DEV TEST)',
    '9876543211',
    'alice.johnson@school.local',
    'pbkdf2:sha256:600000$DEVONLYHASH$8c489f005f78933e41g6f2deh5d5d604de483456789abcdef0123456789cde',
    'Science',
    'Assistant Teacher',
    'active'
) ON CONFLICT (teacher_code) DO NOTHING;

-- 4. Insert Development Initial Audit Log
INSERT INTO audit_logs (
    user_type,
    user_id,
    action,
    details
) VALUES (
    'SYSTEM',
    '11111111-1111-1111-1111-111111111111',
    'DATABASE_SEED',
    '{"event": "Development seed data loaded", "environment": "development"}'::jsonb
);
