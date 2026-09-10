-- ============================================================================
-- School Teacher Attendance System - Database Stored Functions (Future Functionality)
-- Target Database: Supabase PostgreSQL
-- Version: 1.1.0
-- ============================================================================
-- NOTE:
-- This file contains helper stored functions for automated operations (e.g. daily absence processing).
-- In Step 2 (Database Layer Foundation), these functions ARE NOT executed automatically or required
-- for baseline schema initialization. They are provided as future database utility routines for Step 3+.
-- ============================================================================

-- Function to mark absent teachers automatically for a given date
-- (Future Functionality - Not executed automatically during database setup)
CREATE OR REPLACE FUNCTION mark_absent_teachers_for_date(p_date DATE)
RETURNS INT AS $$
DECLARE
    v_inserted_count INT := 0;
BEGIN
    INSERT INTO attendance (
        teacher_id,
        attendance_date,
        in_status
    )
    SELECT 
        t.id,
        p_date,
        'ABSENT'
    FROM teachers t
    WHERE t.status = 'active'
      AND NOT EXISTS (
          SELECT 1 
          FROM attendance a 
          WHERE a.teacher_id = t.id 
            AND a.attendance_date = p_date
      );

    GET DIAGNOSTICS v_inserted_count = ROW_COUNT;
    RETURN v_inserted_count;
END;
$$ LANGUAGE plpgsql;
