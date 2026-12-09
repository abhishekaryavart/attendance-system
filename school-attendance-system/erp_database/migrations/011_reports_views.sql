-- ============================================================================
-- ERP Database Migration 011: School-Scoped Reporting Views
-- Target Database: erp_db (Configured via ERP_DATABASE_URL)
-- Note: Every view exposes school_id so API queries always filter by school_id.
-- ============================================================================

-- 1. Active Student Directory with current enrollment & primary guardian
CREATE OR REPLACE VIEW v_student_directory AS
SELECT
    s.school_id,
    s.id AS student_id,
    s.student_code,
    s.full_name,
    s.gender,
    s.date_of_birth,
    s.status AS student_status,
    s.admission_date,
    s.is_test,
    ay.id AS academic_year_id,
    ay.name AS academic_year,
    c.id AS class_id,
    c.name AS class_name,
    sec.id AS section_id,
    sec.name AS section_name,
    se.roll_no,
    se.enrollment_status,
    g.full_name AS primary_guardian_name,
    g.mobile AS primary_guardian_mobile
FROM students s
LEFT JOIN student_enrollments se
    ON se.school_id = s.school_id
   AND se.student_id = s.id
   AND se.enrollment_status = 'ACTIVE'
LEFT JOIN academic_years ay
    ON ay.school_id = se.school_id
   AND ay.id = se.academic_year_id
   AND ay.is_current = TRUE
LEFT JOIN classes c
    ON c.school_id = se.school_id
   AND c.id = se.class_id
LEFT JOIN sections sec
    ON sec.school_id = se.school_id
   AND sec.id = se.section_id
LEFT JOIN LATERAL (
    SELECT g_inner.full_name, g_inner.mobile
    FROM student_guardians sg
    JOIN guardians g_inner
      ON g_inner.school_id = sg.school_id
     AND g_inner.id = sg.guardian_id
    WHERE sg.school_id = s.school_id
      AND sg.student_id = s.id
    ORDER BY sg.is_primary_contact DESC, sg.is_fee_payer DESC, sg.created_at ASC
    LIMIT 1
) g ON TRUE;

-- 2. Student Fee Summary (Invoice Totals vs Outstanding Balance)
CREATE OR REPLACE VIEW v_student_fee_summary AS
SELECT
    fi.school_id,
    fi.student_id,
    s.student_code,
    s.full_name AS student_name,
    fi.academic_year_id,
    COUNT(fi.id) FILTER (WHERE fi.status <> 'VOID') AS invoice_count,
    COALESCE(SUM(fi.subtotal_amount) FILTER (WHERE fi.status <> 'VOID'), 0.00)::NUMERIC(12,2) AS total_billed,
    COALESCE(SUM(fi.discount_amount) FILTER (WHERE fi.status <> 'VOID'), 0.00)::NUMERIC(12,2) AS total_discount,
    COALESCE(SUM(fi.fine_amount) FILTER (WHERE fi.status <> 'VOID'), 0.00)::NUMERIC(12,2) AS total_fine,
    COALESCE(SUM(fi.total_amount) FILTER (WHERE fi.status <> 'VOID'), 0.00)::NUMERIC(12,2) AS net_payable,
    COALESCE(SUM(fi.paid_amount) FILTER (WHERE fi.status <> 'VOID'), 0.00)::NUMERIC(12,2) AS total_paid,
    COALESCE(SUM(fi.adjusted_amount) FILTER (WHERE fi.status <> 'VOID'), 0.00)::NUMERIC(12,2) AS total_adjusted,
    COALESCE(SUM(fi.total_amount - fi.paid_amount - fi.adjusted_amount) FILTER (WHERE fi.status <> 'VOID'), 0.00)::NUMERIC(12,2) AS outstanding_balance
FROM fee_invoices fi
JOIN students s
  ON s.school_id = fi.school_id
 AND s.id = fi.student_id
GROUP BY fi.school_id, fi.student_id, s.student_code, s.full_name, fi.academic_year_id;

-- 3. Daily Cashier / Mode Collection Summary
CREATE OR REPLACE VIEW v_daily_collection_summary AS
SELECT
    p.school_id,
    (p.paid_at AT TIME ZONE 'Asia/Kolkata')::DATE AS collection_date,
    p.payment_mode,
    p.collected_by,
    p.collected_by_role,
    COUNT(p.id) AS payment_count,
    SUM(p.total_amount)::NUMERIC(12,2) AS total_collected
FROM payments p
WHERE p.status IN ('COMPLETED', 'PARTIALLY_REFUNDED')
GROUP BY p.school_id, (p.paid_at AT TIME ZONE 'Asia/Kolkata')::DATE, p.payment_mode, p.collected_by, p.collected_by_role;

-- 4. Class-wise Fee Dues Summary
CREATE OR REPLACE VIEW v_class_fee_dues AS
SELECT
    fi.school_id,
    fi.academic_year_id,
    se.class_id,
    c.name AS class_name,
    COUNT(DISTINCT fi.student_id) AS student_count,
    COALESCE(SUM(fi.total_amount) FILTER (WHERE fi.status <> 'VOID'), 0.00)::NUMERIC(12,2) AS total_net_payable,
    COALESCE(SUM(fi.paid_amount) FILTER (WHERE fi.status <> 'VOID'), 0.00)::NUMERIC(12,2) AS total_paid,
    COALESCE(SUM(fi.total_amount - fi.paid_amount - fi.adjusted_amount) FILTER (WHERE fi.status <> 'VOID'), 0.00)::NUMERIC(12,2) AS total_due,
    COUNT(fi.id) FILTER (WHERE fi.status = 'OVERDUE') AS overdue_invoice_count
FROM fee_invoices fi
LEFT JOIN student_enrollments se
  ON se.school_id = fi.school_id
 AND se.id = fi.enrollment_id
LEFT JOIN classes c
  ON c.school_id = se.school_id
 AND c.id = se.class_id
GROUP BY fi.school_id, fi.academic_year_id, se.class_id, c.name;

-- 5. Exam Results Summary per Student
CREATE OR REPLACE VIEW v_exam_student_results AS
SELECT
    em.school_id,
    es.exam_id,
    e.name AS exam_name,
    es.class_id,
    em.student_id,
    s.student_code,
    s.full_name AS student_name,
    COUNT(es.id) AS subject_count,
    COUNT(em.id) FILTER (WHERE em.is_absent = TRUE) AS absent_count,
    COALESCE(SUM(es.max_marks), 0.00)::NUMERIC(8,2) AS total_max_marks,
    COALESCE(SUM(COALESCE(em.marks_obtained, 0.00)), 0.00)::NUMERIC(8,2) AS total_obtained_marks,
    CASE
        WHEN COALESCE(SUM(es.max_marks), 0) > 0
        THEN ROUND((SUM(COALESCE(em.marks_obtained, 0.00)) / SUM(es.max_marks)) * 100.0, 2)
        ELSE 0.00
    END AS percentage
FROM exam_marks em
JOIN exam_schedules es
  ON es.school_id = em.school_id
 AND es.id = em.exam_schedule_id
JOIN exams e
  ON e.school_id = es.school_id
 AND e.id = es.exam_id
JOIN students s
  ON s.school_id = em.school_id
 AND s.id = em.student_id
GROUP BY em.school_id, es.exam_id, e.name, es.class_id, em.student_id, s.student_code, s.full_name;

-- 6. Transport Route Occupancy Summary
CREATE OR REPLACE VIEW v_transport_route_occupancy AS
SELECT
    tr.school_id,
    tr.id AS route_id,
    tr.route_code,
    tr.route_name,
    v.vehicle_code,
    v.registration_no,
    COALESCE(v.capacity, 0) AS vehicle_capacity,
    COUNT(sta.id) FILTER (WHERE sta.status = 'ACTIVE') AS active_students,
    GREATEST(COALESCE(v.capacity, 0) - COUNT(sta.id) FILTER (WHERE sta.status = 'ACTIVE'), 0) AS available_seats,
    COALESCE(SUM(COALESCE(sta.custom_monthly_fee, rs.monthly_fee, tr.default_monthly_fee))
        FILTER (WHERE sta.status = 'ACTIVE'), 0.00)::NUMERIC(12,2) AS expected_monthly_revenue
FROM transport_routes tr
LEFT JOIN vehicles v
  ON v.school_id = tr.school_id
 AND v.id = tr.vehicle_id
LEFT JOIN student_transport_assignments sta
  ON sta.school_id = tr.school_id
 AND sta.route_id = tr.id
LEFT JOIN route_stops rs
  ON rs.school_id = sta.school_id
 AND rs.id = sta.stop_id
GROUP BY tr.school_id, tr.id, tr.route_code, tr.route_name, v.vehicle_code, v.registration_no, v.capacity;

