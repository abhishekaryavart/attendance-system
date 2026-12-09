-- ============================================================================
-- ERP Database Seed Data (Idempotent — Safe to Re-run)
-- Target Database: erp_db (Configured via ERP_DATABASE_URL)
-- Seeds:
--   1. id_entity_types (12 IDGenerator reference rows)
--   2. modules (16 catalog rows: 14 active incl. STAFF_ATTENDANCE + 2 deprecated legacy)
--   3. features (14 controllable feature keys)
-- Note: Uses ON CONFLICT DO NOTHING so deprecated modules are never reactivated
--       and existing administrator overrides are never overwritten.
-- ============================================================================

-- ============================================================================
-- 1. id_entity_types (No hardcoded CHECK on id_counters)
-- ============================================================================

INSERT INTO id_entity_types (entity_type, default_prefix_code, default_pad_length, description)
VALUES
    ('STUDENT',     'S',   4, 'Student ID: {SCHOOL_CODE}-S-0001'),
    ('CASHIER',     'C',   3, 'Cashier ID (erp_users.user_code): {SCHOOL_CODE}-C-001'),
    ('INVOICE',     'INV', 6, 'Fee Invoice Number: {SCHOOL_CODE}-INV-000001'),
    ('PAYMENT',     'PAY', 6, 'Payment Reference ID: {SCHOOL_CODE}-PAY-000001'),
    ('RECEIPT',     'RCP', 6, 'Fee Receipt Number: {SCHOOL_CODE}-RCP-000001'),
    ('ADMIT_CARD',  'ADM', 6, 'Exam Admit Card Number: {SCHOOL_CODE}-ADM-000001'),
    ('REFUND',      'REF', 6, 'Fee Refund Number: {SCHOOL_CODE}-REF-000001'),
    ('ADJUSTMENT',  'ADJ', 6, 'Fee Adjustment Number: {SCHOOL_CODE}-ADJ-000001'),
    ('APPLICATION', 'APP', 6, 'Admission Application Number: {SCHOOL_CODE}-APP-000001'),
    ('EXAM',        'EXM', 4, 'Exam Code: {SCHOOL_CODE}-EXM-0001'),
    ('VEHICLE',     'VEH', 3, 'Vehicle Code: {SCHOOL_CODE}-VEH-001'),
    ('ROUTE',       'RTE', 3, 'Transport Route Code: {SCHOOL_CODE}-RTE-001')
ON CONFLICT (entity_type) DO NOTHING;

-- ============================================================================
-- 2. modules (14 Active + 2 Deprecated Legacy Catalog Rows)
-- ============================================================================

INSERT INTO modules (module_key, name, description, is_core, default_enabled, sort_order, is_active)
VALUES
    ('SCHOOL',             'School Profile & Settings',    'School profile, academic year, and core ERP settings',                         TRUE,  TRUE,  10,  TRUE),
    ('STAFF',              'Staff & Roles',                'Staff directory, legacy sync, and ERP user accounts',                          TRUE,  TRUE,  20,  TRUE),
    ('ADMISSION',          'Admissions',                   'Student admission inquiries, forms, and enrollment',                             FALSE, TRUE,  30,  TRUE),
    ('STUDENTS',           'Students Directory',           'Student profiles, classes, sections, and guardians',                           FALSE, TRUE,  40,  TRUE),
    ('STAFF_ATTENDANCE',   'Teacher & Staff Attendance',   'Centralized teacher and staff QR/Face attendance module',                      TRUE,  TRUE,  50,  TRUE),
    ('QR_ATTENDANCE',      'QR Staff Attendance',          'DEPRECATED: Replaced by STAFF_ATTENDANCE -> DYNAMIC_QR_ATTENDANCE',            TRUE,  TRUE,  55,  FALSE),
    ('FACE_ATTENDANCE',    'Face Staff Attendance',        'DEPRECATED: Replaced by STAFF_ATTENDANCE -> FACE_RECOGNITION_ATTENDANCE',      FALSE, FALSE, 60,  FALSE),
    ('STUDENT_ATTENDANCE', 'Student Attendance',           'Daily class/section student attendance tracking',                              FALSE, TRUE,  70,  TRUE),
    ('BILLING',            'Fee Billing & Invoices',       'Fee heads, fee structures, dues, and invoices',                                FALSE, FALSE, 80,  TRUE),
    ('PAYMENTS',           'Payments & Receipts',          'Cashier collections, payment modes, and receipts',                             FALSE, FALSE, 90,  TRUE),
    ('EXAMS',              'Exams & Marks',                'Exam schedules, marks entry, grading, report cards',                           FALSE, FALSE, 100, TRUE),
    ('ADMIT_CARDS',        'Admit Cards',                  'Exam hall ticket / admit card generation',                                     FALSE, FALSE, 110, TRUE),
    ('TRANSPORT',          'Transport Management',         'Vehicles, routes, stops, and student transport',                               FALSE, FALSE, 120, TRUE),
    ('REPORTS',            'ERP Reports & Exports',        'Academic, fee collection, and register exports',                               TRUE,  TRUE,  130, TRUE),
    ('COMMUNICATION',      'Communication & Alerts',       'WhatsApp, Email, SMS, and parent/staff alerts',                              FALSE, FALSE, 140, TRUE),
    ('FILES',              'Documents & File Storage',     'School-scoped file uploads and generated PDFs',                                TRUE,  TRUE,  150, TRUE)
ON CONFLICT (module_key) DO NOTHING;

-- ============================================================================
-- 3. features (14 Controllable Feature Keys)
-- ============================================================================

INSERT INTO features (module_id, feature_key, name, description, default_enabled)
VALUES
    ((SELECT id FROM modules WHERE module_key = 'STAFF_ATTENDANCE'), 'DYNAMIC_QR_ATTENDANCE',       'Dynamic QR Attendance',       'Dynamic QR generation and QR check-in/out attendance', TRUE),
    ((SELECT id FROM modules WHERE module_key = 'STAFF_ATTENDANCE'), 'FACE_RECOGNITION_ATTENDANCE', 'Face Recognition Attendance', 'Biometric face recognition staff attendance',           FALSE),
    ((SELECT id FROM modules WHERE module_key = 'STAFF_ATTENDANCE'), 'ATTENDANCE_HISTORY',          'Attendance History',          'Staff attendance history and daily logs',               TRUE),
    ((SELECT id FROM modules WHERE module_key = 'STAFF_ATTENDANCE'), 'ATTENDANCE_REPORTS',          'Attendance Reports',          'Daily, range, and monthly staff attendance reports',    TRUE),
    ((SELECT id FROM modules WHERE module_key = 'STAFF_ATTENDANCE'), 'ATTENDANCE_EXPORT',           'Excel/PDF Export',            'Export staff attendance and audit data to Excel/PDF',   TRUE),
    ((SELECT id FROM modules WHERE module_key = 'STAFF_ATTENDANCE'), 'ATTENDANCE_SETTINGS',         'Attendance Settings',         'School and per-teacher attendance timing rules',        TRUE),
    ((SELECT id FROM modules WHERE module_key = 'COMMUNICATION'),    'WHATSAPP',                    'WhatsApp Messaging',          'Send alerts and receipts via WhatsApp',                 FALSE),
    ((SELECT id FROM modules WHERE module_key = 'COMMUNICATION'),    'EMAIL',                       'Email Notifications',         'Send notices, invoices, and receipts via Email',        FALSE),
    ((SELECT id FROM modules WHERE module_key = 'COMMUNICATION'),    'SMS',                         'SMS Alerts',                  'Send transactional SMS alerts',                         FALSE),
    ((SELECT id FROM modules WHERE module_key = 'COMMUNICATION'),    'AUTO_NOTIFY',                 'Automated Triggers',          'Auto-send alerts on fee due/payment/absence',           FALSE),
    ((SELECT id FROM modules WHERE module_key = 'COMMUNICATION'),    'MANUAL_SEND',                 'Manual Broadcasts',           'Allow admins/staff to send manual notices',             TRUE),
    ((SELECT id FROM modules WHERE module_key = 'BILLING'),          'PDF_INVOICE',                 'PDF Fee Invoices',            'Generate downloadable/printable invoice PDFs',          TRUE),
    ((SELECT id FROM modules WHERE module_key = 'PAYMENTS'),         'PDF_RECEIPT',                 'PDF Fee Receipts',            'Generate downloadable/printable receipt PDFs',          TRUE),
    ((SELECT id FROM modules WHERE module_key = 'ADMIT_CARDS'),      'ADMIT_CARD_FEE_GATE',         'Admit Card Fee Eligibility',  'Enforce school eligibility_rules on admit card issue',  FALSE)
ON CONFLICT (feature_key) DO NOTHING;
