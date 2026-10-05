-- ============================================================================
-- School Teacher Attendance System - PostgreSQL Database Schema
-- Target Database: Supabase PostgreSQL
-- Version: 1.2.0 (Added early_in_before to School Settings & Status Rules)
-- ============================================================================

-- Enable required extensions
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS "pgcrypto";

-- ============================================================================
-- 1. Helper Functions & Triggers
-- ============================================================================

-- Trigger function to automatically update updated_at timestamp columns
CREATE OR REPLACE FUNCTION update_updated_at_column()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = CURRENT_TIMESTAMP;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- ============================================================================
-- 2. Tables Creation
-- ============================================================================

-- Table: admin_users
-- Stores administrative and staff credentials for backend authentication
CREATE TABLE IF NOT EXISTS admin_users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    username VARCHAR(50) NOT NULL UNIQUE,
    email VARCHAR(255) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    full_name VARCHAR(100) NOT NULL,
    role VARCHAR(20) NOT NULL DEFAULT 'admin' CHECK (role IN ('super_admin', 'admin', 'staff')),
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive', 'suspended')),
    last_login_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Table: teachers
-- Stores teacher profiles and hashed mobile app login authentication credentials
CREATE TABLE IF NOT EXISTS teachers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    teacher_code VARCHAR(20) NOT NULL UNIQUE,
    name VARCHAR(100) NOT NULL,
    mobile VARCHAR(20) NOT NULL UNIQUE,
    email VARCHAR(255) UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    department VARCHAR(100) NOT NULL,
    designation VARCHAR(100) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive', 'on_leave', 'archived')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Table: qr_sessions
-- Stores dynamic QR code session token hashes issued by backend API
CREATE TABLE IF NOT EXISTS qr_sessions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id UUID REFERENCES schools(id) ON DELETE CASCADE,
    mode VARCHAR(5) NOT NULL CHECK (mode IN ('IN', 'OUT')),
    token_hash VARCHAR(64) NOT NULL UNIQUE,
    issued_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at TIMESTAMPTZ NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_by UUID REFERENCES admin_users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_qr_expiry CHECK (expires_at > issued_at)
);

-- Table: attendance
-- Stores daily teacher check-in and check-out attendance records
CREATE TABLE IF NOT EXISTS attendance (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    -- Multi-tenant separation: Attendance belongs to a specific school
    school_id UUID REFERENCES schools(id) ON DELETE CASCADE,
    -- Historical Data Protection: ON DELETE RESTRICT prevents accidental teacher record deletion if attendance history exists
    teacher_id UUID NOT NULL REFERENCES teachers(id) ON DELETE RESTRICT,
    attendance_date DATE NOT NULL,
    in_time TIMESTAMPTZ,
    out_time TIMESTAMPTZ,
    -- Updated Attendance Status Model: IN (EARLY_IN, ON_TIME, LATE_IN, ABSENT, SP)
    in_status VARCHAR(20) CHECK (in_status IN ('EARLY_IN', 'ON_TIME', 'LATE_IN', 'ABSENT', 'SP')),
    -- Updated Attendance Status Model: OUT (EARLY_OUT, ON_TIME_OUT, LATE_OUT, MISSING_OUT)
    out_status VARCHAR(20) CHECK (out_status IN ('EARLY_OUT', 'ON_TIME_OUT', 'LATE_OUT', 'MISSING_OUT')),
    reason TEXT,
    marked_by TEXT,
    in_qr_session_id UUID REFERENCES qr_sessions(id) ON DELETE SET NULL,
    out_qr_session_id UUID REFERENCES qr_sessions(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    -- Data-Integrity Rule 1: A teacher can have only ONE attendance record per date
    CONSTRAINT uq_teacher_attendance_date UNIQUE (teacher_id, attendance_date),
    -- Data-Integrity Rule 7: Prevent invalid attendance states (out_time cannot precede in_time)
    CONSTRAINT chk_attendance_times CHECK (out_time IS NULL OR in_time IS NULL OR out_time >= in_time)
);

-- Table: school_settings
-- Global configuration parameters for attendance timing and late rules
CREATE TABLE IF NOT EXISTS school_settings (
    id INT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    early_in_before TIME NOT NULL DEFAULT '08:50:00',
    school_start_time TIME NOT NULL DEFAULT '09:00:00',
    late_after TIME NOT NULL DEFAULT '09:10:00',
    school_end_time TIME NOT NULL DEFAULT '16:00:00',
    early_out_before TIME NOT NULL DEFAULT '15:50:00',
    timezone VARCHAR(50) NOT NULL DEFAULT 'Asia/Kolkata',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_early_in_late CHECK (early_in_before <= late_after),
    CONSTRAINT chk_school_start_late CHECK (late_after >= school_start_time),
    CONSTRAINT chk_school_end_start CHECK (school_end_time >= school_start_time),
    CONSTRAINT chk_early_out_end CHECK (early_out_before <= school_end_time)
);

-- Table: audit_logs
-- Immutable security and activity log for administrative and system operations
CREATE TABLE IF NOT EXISTS audit_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_type VARCHAR(20) NOT NULL CHECK (user_type IN ('ADMIN', 'TEACHER', 'SYSTEM')),
    user_id UUID NOT NULL,
    action VARCHAR(100) NOT NULL,
    details JSONB,
    ip_address VARCHAR(45),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- ============================================================================
-- 3. Database Triggers
-- ============================================================================

CREATE TRIGGER trg_update_admin_users_updated_at
    BEFORE UPDATE ON admin_users
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();

CREATE TRIGGER trg_update_teachers_updated_at
    BEFORE UPDATE ON teachers
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();

CREATE TRIGGER trg_update_attendance_updated_at
    BEFORE UPDATE ON attendance
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();

CREATE TRIGGER trg_update_school_settings_updated_at
    BEFORE UPDATE ON school_settings
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();

-- ============================================================================
-- 4. Database Indexes
-- ============================================================================

-- Indexes for teachers table
CREATE INDEX IF NOT EXISTS idx_teachers_teacher_code ON teachers(teacher_code);
CREATE INDEX IF NOT EXISTS idx_teachers_mobile ON teachers(mobile);
CREATE INDEX IF NOT EXISTS idx_teachers_status ON teachers(status);

-- Indexes for attendance table
CREATE INDEX IF NOT EXISTS idx_attendance_teacher_date ON attendance(teacher_id, attendance_date);
CREATE INDEX IF NOT EXISTS idx_attendance_date ON attendance(attendance_date);
CREATE INDEX IF NOT EXISTS idx_attendance_in_status ON attendance(in_status);
CREATE INDEX IF NOT EXISTS idx_attendance_out_status ON attendance(out_status);

-- Indexes for qr_sessions table
CREATE INDEX IF NOT EXISTS idx_qr_sessions_token_hash ON qr_sessions(token_hash);
CREATE INDEX IF NOT EXISTS idx_qr_sessions_active_expires ON qr_sessions(is_active, expires_at);

-- Indexes for audit_logs table
CREATE INDEX IF NOT EXISTS idx_audit_logs_user ON audit_logs(user_type, user_id);
CREATE INDEX IF NOT EXISTS idx_audit_logs_created_at ON audit_logs(created_at);
