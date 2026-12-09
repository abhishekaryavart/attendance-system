# IndicPro ERP Student Exit Lifecycle Management

## Supported Terminal Lifecycle Operations
Implemented in [student_service.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/student_service.py) (`Migration 015` adds `lifecycle_effective_date` and `lifecycle_reason` to `students`):

1. **Transfer Out (`POST /api/erp/students/<student_id>/transfer`):**
   - Requires `ACTIVE` student status and mandatory `reason`.
   - Sets `students.status = 'TC_ISSUED'`, records `lifecycle_effective_date` / `lifecycle_reason`, transitions active enrollment to `TRANSFERRED` (Option A authorized context if session was recently closed), and writes `STUDENT_TRANSFERRED_OUT` to `erp_audit_logs`.
2. **Withdrawal / Drop (`POST /api/erp/students/<student_id>/withdraw`):**
   - Requires `ACTIVE` student status and mandatory `reason`.
   - Sets `students.status = 'DROPPED'`, transitions active enrollment to `TRANSFERRED`, and writes `STUDENT_WITHDRAWN` audit record.
3. **Graduation (`POST /api/erp/students/<student_id>/graduate`):**
   - Requires `ACTIVE` student status, mandatory `reason`, and an active enrollment in a configured **terminal class** (`classes.is_terminal = TRUE`); non-terminal students are rejected with `409 TERMINAL_CLASS_REQUIRED_FOR_GRADUATION`.
   - Sets `students.status = 'PASSED_OUT'`, transitions active enrollment to `COMPLETED`, and writes `STUDENT_GRADUATED` audit record.

## Audit & Promotion History
- `GET /api/erp/students/<student_id>/promotion-history` returns ordered historical `student_enrollments` plus immutable `erp_audit_logs` lifecycle events (`STUDENT_CREATED`, `STUDENT_PROMOTED`, `STUDENT_REPEATED`, `STUDENT_HELD`, `STUDENT_GRADUATED`, `STUDENT_TRANSFERRED_OUT`, `STUDENT_WITHDRAWN`).
- `TEACHER` access to `/promotion-history` enforces section/subject assignment scoping.
