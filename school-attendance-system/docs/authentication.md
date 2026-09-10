# Authentication & Role-Based Authorization Guide

## Overview

The **School Teacher Attendance System** implements a dual-role authentication system for:
1. **Teachers** (Mobile App access via `POST /api/auth/login`)
2. **Administrators / Staff** (Desktop Admin Portal access via `POST /api/admin/login`)

```
Teacher Mobile App ──> POST /api/auth/login ──> JWT Token ──> Protected Teacher APIs
Desktop Admin App  ──> POST /api/admin/login ──> JWT Token ──> Protected Admin APIs
```

---

## 1. Teacher Login (`POST /api/auth/login`)

- **Payload Request**:
  ```json
  {
    "teacher_code": "TCH-1001",
    "password": "TeacherPassword123!"
  }
  ```

- **Successful Response** (`HTTP 200 OK`):
  ```json
  {
    "token": "eyJhbGciOiJIUzI1Ni...",
    "user": {
      "id": "22222222-2222-2222-2222-222222222222",
      "teacher_code": "TCH-1001",
      "name": "Robert Smith",
      "department": "Mathematics",
      "designation": "Senior Teacher",
      "role": "teacher"
    }
  }
  ```

---

## 2. Admin Login (`POST /api/admin/login`)

- **Payload Request**:
  ```json
  {
    "username": "admin_dev",
    "password": "AdminPassword123!"
  }
  ```

- **Successful Response** (`HTTP 200 OK`):
  ```json
  {
    "token": "eyJhbGciOiJIUzI1Ni...",
    "user": {
      "id": "11111111-1111-1111-1111-111111111111",
      "username": "admin_dev",
      "full_name": "System Administrator",
      "role": "super_admin"
    }
  }
  ```

---

## 3. Password Security & Hashing

- Plaintext passwords are strictly forbidden.
- Passwords are encrypted using **PBKDF2:SHA256** with 600,000 salt iterations (`werkzeug.security.generate_password_hash`).
- Password verification is performed server-side using constant-time comparison checks (`verify_password()`).

---

## 4. JWT Token Lifecycle & Security

- **Signature**: HMAC SHA-256 (`HS256`) signed with server-side `SECRET_KEY`.
- **Expiration**: Standard 24-hour expiration (`exp` claim).
- **Payload Claims**:
  ```json
  {
    "sub": "22222222-2222-2222-2222-222222222222",
    "role": "teacher",
    "user_type": "TEACHER",
    "iat": 1756958400,
    "exp": 1757044800
  }
  ```

---

## 5. Role-Based Access Control (RBAC)

Authorization is enforced via Flask route decorators:

- **`@require_auth`**: Validates the `Authorization: Bearer <token>` header, checks expiration and cryptographic signature, and attaches `g.current_user`.
- **`@require_role("teacher")`**: Restricts access exclusively to authenticated Teacher accounts.
- **`@require_role("admin")`**: Restricts access exclusively to authenticated Administrators / Staff.

### Error Codes

| Scenario | HTTP Status | Error Payload |
| :--- | :--- | :--- |
| **Invalid Credentials** | `401 Unauthorized` | `{"error": "invalid_credentials"}` |
| **Account Deactivated** | `401 Unauthorized` | `{"error": "account_inactive"}` |
| **Missing Auth Header** | `401 Unauthorized` | `{"error": "authentication_required"}` |
| **Expired / Invalid Token** | `401 Unauthorized` | `{"error": "invalid_or_expired_token"}` |
| **Forbidden Role Access** | `403 Forbidden` | `{"error": "forbidden"}` |

---

## 6. Audit Logging (`audit_logs`)

All authentication actions trigger automatic audit events logged into `audit_logs`:
- `LOGIN_SUCCESS`: Captures `user_type`, `user_id`, and client IP.
- `LOGIN_FAILED`: Captures failed login attempts.
- `LOGIN_INACTIVE_ATTEMPT`: Logs login attempts against deactivated accounts.

> **CRITICAL**: Plaintext passwords, password hashes, and JWT tokens are **NEVER** stored in audit logs.
