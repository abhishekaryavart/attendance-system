# Comprehensive API Documentation

## Overview

The **School Teacher Attendance System REST API** provides secure endpoints for dynamic QR generation, mobile attendance scanning, teacher management, daily/monthly attendance reporting, and administrator analytics dashboard summary.

---

## Authorization & Security Policy

All administrative routes require an Admin JWT token passed via the HTTP `Authorization` header:

```http
Authorization: Bearer <admin_jwt>
```

- **Role Verification**: Enforced via `@require_role('admin')`.
- **Teacher Access Block**: Teacher JWTs receive `403 Forbidden` (`{"error": "forbidden"}`).
- **Unauthenticated**: Missing or expired tokens receive `401 Unauthorized`.
- **Sanitization**: Password hashes, JWT tokens, and QR raw keys are **never** returned in API responses or written to audit logs.

---

## Summary of Step 8 Endpoints

| Endpoint | Method | Role | Description |
| :--- | :--- | :--- | :--- |
| `/api/teachers` | `GET` | Admin | Paginated teacher directory list (`page`, `limit`, filters). |
| `/api/teachers/<teacher_id>` | `GET` | Admin | Detailed single teacher profile. |
| `/api/teachers` | `POST` | Admin | Create new teacher account. |
| `/api/teachers/<teacher_id>` | `PUT` | Admin | Update teacher profile or password. |
| `/api/reports/daily` | `GET` | Admin | Daily attendance report for date `YYYY-MM-DD` with statistics. |
| `/api/reports/monthly` | `GET` | Admin | Monthly teacher summary for `YYYY-MM` or specific `teacher_id`. |
| `/api/admin/attendance/summary` | `GET` | Admin | Quick daily status counters for Admin Dashboard. |

---

## Detailed Endpoint Specifications

### 1. Paginated Teacher List
`GET /api/teachers?page=1&limit=20&status=active&department=Science&search=Smith`

- **Response (200 OK)**:
```json
{
  "data": [
    {
      "id": "22222222-2222-2222-2222-222222222222",
      "teacher_code": "TCH-1001",
      "name": "Robert Smith",
      "mobile": "9876543210",
      "department": "Mathematics",
      "designation": "Senior Teacher",
      "status": "active"
    }
  ],
  "pagination": {
    "page": 1,
    "limit": 20,
    "total": 1,
    "total_pages": 1
  }
}
```

### 2. Create Teacher Account
`POST /api/teachers`

- **Payload**:
```json
{
  "teacher_code": "TCH-1003",
  "name": "David Miller",
  "mobile": "9876543212",
  "password": "TempTeacherPass123!",
  "department": "Physics",
  "designation": "Head of Department"
}
```
- **Response (201 Created)**:
```json
{
  "status": "success",
  "message": "Teacher created successfully",
  "teacher": {
    "id": "44444444-4444-4444-4444-444444444444",
    "teacher_code": "TCH-1003",
    "name": "David Miller",
    "mobile": "9876543212",
    "department": "Physics",
    "designation": "Head of Department",
    "status": "active"
  }
}
```

### 3. Daily Attendance Report
`GET /api/reports/daily?date=2026-09-04&department=Mathematics`

- **Response (200 OK)**:
```json
{
  "date": "2026-09-04",
  "summary": {
    "total_teachers": 100,
    "present": 92,
    "absent": 8,
    "checked_in": 92,
    "checked_out": 88,
    "missing_out": 4,
    "early_in": 10,
    "on_time_in": 70,
    "late_in": 12,
    "early_out": 5,
    "on_time_out": 80,
    "late_out": 3
  },
  "records": [
    {
      "teacher_id": "22222222-2222-2222-2222-222222222222",
      "teacher_code": "TCH-1001",
      "teacher_name": "Robert Smith",
      "department": "Mathematics",
      "designation": "Senior Teacher",
      "attendance_date": "2026-09-04",
      "in_time": "2026-09-04T03:30:00.000000+00:00",
      "in_status": "ON_TIME",
      "out_time": "2026-09-04T10:30:00.000000+00:00",
      "out_status": "ON_TIME_OUT"
    }
  ]
}
```

### 4. Monthly Attendance Report
`GET /api/reports/monthly?month=2026-09`

- **Response (200 OK)**:
```json
{
  "month": "2026-09",
  "teachers": [
    {
      "teacher_id": "22222222-2222-2222-2222-222222222222",
      "teacher_code": "TCH-1001",
      "teacher_name": "Robert Smith",
      "working_days": 30,
      "present_days": 28,
      "absent_days": 2,
      "late_in_days": 3,
      "early_in_days": 5,
      "missing_out_days": 1,
      "early_out_days": 2
    }
  ]
}
```
