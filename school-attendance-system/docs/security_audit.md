# Security Audit & Hardening Document

## Executive Summary

The **School Teacher Attendance System Flask REST API** has undergone a comprehensive security audit and hardening phase (Step 9). This document outlines the security architecture, controls implemented, automated test coverage, and production deployment recommendations.

---

## 1. Authentication Security

- **Password Storage**: Passwords are **never** stored in plaintext. Hashing is enforced via `werkzeug.security.generate_password_hash(method='pbkdf2:sha256:600000')`.
- **Response Sanitization**: All API responses (logins, teacher CRUD, directory lists, reports) sanitize user objects and strip `password_hash` and `password`.
- **Enumeration Protection**: Login endpoints return uniform error messages (`Invalid teacher code or password` / `Invalid username or password`) for both non-existent users and incorrect passwords.
- **Account Inactive Guard**: Inactive teacher (`status != 'active'`) and admin accounts are rejected during login (`401 account_inactive`) and during attendance scans.

---

## 2. JWT Security & Claim Validation

- **Algorithm Enforcement**: Explicitly requires `HS256` signature verification in PyJWT (`algorithms=['HS256']`).
- **Signature Verification**: Mandatory signature verification (`verify_signature=True`, `verify_exp=True`).
- **Required Claims**: Rejects tokens missing `sub`, `role`, or `user_type`.
- **Expiration**: Standard token lifetime is 24 hours. Expired tokens return `401 invalid_or_expired_token`.
- **Secret Key Protection**: In production (`FLASK_ENV=production`), application startup safely aborts if `SECRET_KEY` is not explicitly set to a custom secret.

---

## 3. Role-Based Access Control (RBAC)

- **Decorator Enforcement**: All protected endpoints use `@require_role('admin')` or `@require_role('teacher')`.
- **Access Boundary**:
  - **Teacher JWT**: Access limited to `/api/auth/me` and `POST /api/attendance/scan`. Access to admin endpoints (Teacher CRUD, Reports, Admin Summary, QR Generation) is blocked with `403 Forbidden`.
  - **Admin JWT**: Access granted to Teacher CRUD, Daily/Monthly Reports, Dashboard Summary, and QR Generation. Attempting teacher-only attendance scan with an Admin JWT returns `403 Forbidden`.

---

## 4. Dynamic QR Security (60-Second Short-Lived Tokens)

- **Token Generation**: Generates 256-bit cryptographically secure random tokens using `secrets.token_urlsafe(32)`.
- **Hash-Only Storage**: Raw QR tokens are **never** stored in the database or written to audit logs. Only `SHA-256` hashes are saved.
- **60-Second Expiry**: Token expiry is strictly checked server-side (`expires_at < now_utc`). Expired tokens return `400 qr_expired`.
- **Single Active Session**: Generating a new QR code for a given mode (`IN` or `OUT`) automatically deactivates prior QR sessions of that mode.
- **Mode Isolation**: Scanning an `IN` QR token during an `OUT` check-out flow is rejected with `409 check_in_required` or mode mismatch.
- **Replay Protection**: Scanning a QR code after attendance has already been recorded returns `409 already_checked_in` or `409 already_checked_out`.

---

## 5. Attendance Parameter Tampering Immunity

- Client request payloads to `POST /api/attendance/scan` accept **only** the `token` parameter.
- The server ignores/overrides any client attempts to tamper with `teacher_id`, `attendance_date`, `mode`, `in_time`, `out_time`, or `in_status`/`out_status`.
- `teacher_id` is derived exclusively from the verified JWT payload (`g.current_user['user_id']`).
- Timestamps and attendance dates are calculated on the server using `get_current_utc_timestamp()` and `get_attendance_date(school_tz)`.

---

## 6. Input Validation & SQL Injection Safety

- **Data Types**: Enforces strict UUID formatting, integer bounds for pagination (`page >= 1`, `1 <= limit <= 100`), and date/month string format validation (`YYYY-MM-DD` and `YYYY-MM`).
- **SQL Safety**: All database interactions use Supabase PostgreSQL parameterized client queries. No SQL queries are constructed via raw string concatenation.
- **Malicious Input Safety**: Special characters (`'`, `"`, `;`, `--`, `OR 1=1`, `UNION SELECT`) in search parameters are safely sanitized or parameterized by the query builder.

---

## 7. Global Error Handling & Security Headers

- **Centralized Handlers**: Standard HTTP exceptions return structured JSON error payloads (`{"error": "...", "message": "..."}`).
- **Information Leakage**: Generic 500 handler logs stack traces internally while returning sanitized generic messages to clients.
- **HTTP Security Headers**:
  - `X-Content-Type-Options: nosniff`
  - `X-Frame-Options: DENY`
  - `X-XSS-Protection: 1; mode=block`
  - `Referrer-Policy: strict-origin-when-cross-origin`

---

## 8. Sensitive Data & Audit Logging Security

- **Audit Logs**: Events (`LOGIN_SUCCESS`, `LOGIN_FAILED`, `TEACHER_CREATED`, `TEACHER_UPDATED`, `ATTENDANCE_IN`, `ATTENDANCE_OUT`) are recorded in `audit_logs`.
- **Secret Sanitization**: Audit log function automatically strips sensitive keys (`password`, `password_hash`, `token`, `secret`, `key`).
- **Application Logging**: Debug and info loggers never emit plaintext passwords, JWTs, or raw QR tokens.

---

## 9. Final Security Verification Checklist

| Security Area | Status | Evidence File(s) |
| :--- | :--- | :--- |
| Authentication | **PASS** | `services/auth_service.py`, `tests/test_auth.py` |
| JWT Security | **PASS** | `utils/security.py`, `tests/test_security.py` |
| RBAC Controls | **PASS** | `utils/security.py`, `tests/test_security.py` |
| Dynamic QR Security | **PASS** | `services/qr_service.py`, `tests/test_qr.py`, `tests/test_security.py` |
| Attendance Tampering | **PASS** | `services/attendance_service.py`, `tests/test_security.py` |
| Input Validation | **PASS** | `services/teacher_service.py`, `services/report_service.py` |
| SQL Injection Safety | **PASS** | `services/teacher_service.py`, `tests/test_security.py` |
| CORS Configuration | **PASS** | `app.py`, `config.py` |
| Error Handling | **PASS** | `utils/error_handlers.py`, `app.py` |
| Sensitive Logging | **PASS** | `services/auth_service.py`, `tests/test_security.py` |
| Database RLS | **PASS** | `database/policies.sql`, `database/schema.sql` |
| Concurrency Protection | **PASS** | `database/schema.sql` (UNIQUE `teacher_id`, `attendance_date`) |
| Timezone Handling | **PASS** | `utils/time_utils.py`, `services/attendance_rules.py` |
| Production Config | **PASS** | `config.py`, `utils/security.py` |
| Automated Test Suite | **PASS** | `python -m pytest tests/ -v` (**106 PASSED**) |

---

## 10. Production Deployment Recommendations

1. **Reverse Proxy & SSL/TLS**: Deploy Flask behind Nginx or AWS ALB with HTTPS enforced (`TLS 1.3`).
2. **Environment Secrets**: Ensure production `.env` contains strong random values for `SECRET_KEY` and `SUPABASE_SERVICE_ROLE_KEY`.
3. **Database Environment**: Run database migrations (`database/schema.sql`, `database/policies.sql`, `database/functions.sql`) on production Supabase instance.
4. **Rate Limiting**: Configure Nginx rate limiting (`limit_req_zone`) for `/api/auth/login` and `/api/admin/login` to prevent brute-force attacks in high-traffic deployments.
