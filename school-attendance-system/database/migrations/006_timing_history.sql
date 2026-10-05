-- ============================================================================
-- Migration 006: Teacher-wise Timing and Timing History
-- ============================================================================

CREATE TABLE IF NOT EXISTS teacher_timings (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id UUID NOT NULL REFERENCES schools(id) ON DELETE CASCADE,
    teacher_id UUID NOT NULL REFERENCES teachers(id) ON DELETE CASCADE,
    early_in_before TIME NOT NULL DEFAULT '08:50:00',
    school_start_time TIME NOT NULL DEFAULT '09:00:00',
    late_after TIME NOT NULL DEFAULT '09:10:00',
    school_end_time TIME NOT NULL DEFAULT '16:00:00',
    early_out_before TIME NOT NULL DEFAULT '15:50:00',
    timezone VARCHAR(50) NOT NULL DEFAULT 'Asia/Kolkata',
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_tt_early_in_late CHECK (early_in_before <= late_after),
    CONSTRAINT chk_tt_school_start_late CHECK (late_after >= school_start_time),
    CONSTRAINT chk_tt_school_end_start CHECK (school_end_time >= school_start_time),
    CONSTRAINT chk_tt_early_out_end CHECK (early_out_before <= school_end_time),
    CONSTRAINT uq_teacher_timing UNIQUE (school_id, teacher_id)
);

CREATE TRIGGER trg_update_teacher_timings_updated_at
    BEFORE UPDATE ON teacher_timings
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();

CREATE TABLE IF NOT EXISTS timing_history (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id UUID NOT NULL REFERENCES schools(id) ON DELETE CASCADE,
    teacher_id UUID REFERENCES teachers(id) ON DELETE CASCADE,
    teacher_name VARCHAR(100),
    setting_type VARCHAR(50) NOT NULL CHECK (setting_type IN ('SCHOOL_DEFAULT', 'INDIVIDUAL_TEACHER')),
    action VARCHAR(50) NOT NULL CHECK (action IN ('CREATED', 'UPDATED', 'RESET', 'DISABLED', 'ENABLED')),
    previous_values JSONB,
    new_values JSONB,
    changed_by UUID NOT NULL,
    changed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_timing_history_school ON timing_history(school_id);
CREATE INDEX IF NOT EXISTS idx_timing_history_teacher ON timing_history(teacher_id);
CREATE INDEX IF NOT EXISTS idx_timing_history_date ON timing_history(changed_at);
