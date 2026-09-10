# Reports & Admin Analytics Specification

## Overview

The **Reporting & Admin Analytics Module** provides administrative APIs for querying teacher directories, generating daily & monthly attendance summaries, filtering attendance metrics by department/designation/status, and powering executive dashboard analytics.

---

## 1. Daily Reports Architecture

- **Endpoint**: `GET /api/reports/daily?date=YYYY-MM-DD`
- **Timezone**: Evaluates dates in the configured `school_settings.timezone` (`Asia/Kolkata`).
- **Summary Metrics**:
  - `total_teachers`: Total active teacher profiles evaluated.
  - `present`: Teachers with recorded check-in timestamp (`in_time IS NOT NULL`).
  - `absent`: Teachers with no check-in on a finalized attendance date.
  - `checked_in`: Total check-in scans recorded.
  - `checked_out`: Total check-out scans recorded.
  - `missing_out`: Teachers who checked in but failed to check out after day finalization.
  - `early_in`, `on_time_in`, `late_in`: Status break-down for check-ins.
  - `early_out`, `on_time_out`, `late_out`: Status break-down for check-outs.

- **Supported Filters**:
  - `department`: Filter records by teacher department.
  - `designation`: Filter records by designation.
  - `status`: Filter by teacher account status (`active`, `inactive`).
  - `attendance_status`: Filter by specific status (`EARLY_IN`, `ON_TIME`, `LATE_IN`, `ABSENT`, `EARLY_OUT`, `ON_TIME_OUT`, `LATE_OUT`, `MISSING_OUT`).

---

## 2. Monthly Reports Architecture

- **Endpoint**: `GET /api/reports/monthly?month=YYYY-MM`
- **Optional Parameter**: `teacher_id=<uuid>` (returns day-by-day attendance breakdown for the specific teacher).
- **Working Days Definition**: `working_days` represents total calendar/attendance-eligible days in the specified month.
- **Teacher Metrics**:
  - `working_days`
  - `present_days`
  - `absent_days`
  - `late_in_days`
  - `early_in_days`
  - `missing_out_days`
  - `early_out_days`

---

## 3. Admin Dashboard Summary

- **Endpoint**: `GET /api/admin/attendance/summary`
- **Default Date**: Today's school-local date (`get_attendance_date()`).
- **Response**: Lightweight JSON summary statistics payload designed for fast dashboard rendering.
