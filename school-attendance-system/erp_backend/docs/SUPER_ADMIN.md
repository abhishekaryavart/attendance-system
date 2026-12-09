# IndicPro ERP Platform Super Admin Architecture & CLI Guide

## 1. Storage & Security Boundaries (`013_platform_authentication.sql`)

Platform Super Admin accounts live in `erp_db.platform_super_admins`, completely independent of `school_registry`, `staff_registry`, `erp_users`, and legacy `attendance_db`:
- **No `school_id`:** Zero school association; fake/placeholder school rows are forbidden.
- **No Default Account / No Public Registration:** Zero seeded Super Admin accounts and no HTTP registration endpoint.
- **Case-Normalized Username Uniqueness:** Enforced in both service normalization and SQL (`CHECK (username = LOWER(BTRIM(username)) AND LENGTH(username) >= 3)` + `UNIQUE (username)`).
- **Monotonic Token Versioning (`token_version`):** Trigger `erp_enforce_monotonic_token_version()` guarantees `token_version` can never decrease. Every password reset, activation, deactivation, suspension, or `logout-all` atomically increments `token_version`.
- **Immutable Auditing:** All provisioning, status transitions, password resets, logins (success/failed/blocked), escalation blocks, and revocations log directly into `platform_audit_logs`.

---

## 2. Operator CLI Provisioning & Management

### Create Super Admin (`scripts/create_super_admin.py`)
```powershell
.\erp_backend\.venv\Scripts\python.exe erp_backend\scripts\create_super_admin.py
```
- Accepts optional `--username`, `--display-name`, `--email` ONLY (**no `--password` CLI flag**).
- Prompts for password and confirmation interactively via `getpass`.
- Enforces strong password policy (`>= 12` chars with upper, lower, digit, and special symbol) and `PBKDF2-HMAC-SHA256` (`600,000` iterations).
- Rejects duplicate usernames (`409 DUPLICATE_SUPER_ADMIN`), never runs automatically on startup, and prints sanitized JSON with zero passwords or hashes.

### Manage Super Admins (`scripts/manage_super_admin.py`)
```powershell
# List accounts (sanitized)
.\erp_backend\.venv\Scripts\python.exe erp_backend\scripts\manage_super_admin.py list

# Reset password via getpass (atomically increments token_version)
.\erp_backend\.venv\Scripts\python.exe erp_backend\scripts\manage_super_admin.py reset-password --username <name>

# Activate / Deactivate / Suspend
.\erp_backend\.venv\Scripts\python.exe erp_backend\scripts\manage_super_admin.py activate --username <name>
.\erp_backend\.venv\Scripts\python.exe erp_backend\scripts\manage_super_admin.py deactivate --username <name>
.\erp_backend\.venv\Scripts\python.exe erp_backend\scripts\manage_super_admin.py suspend --username <name>
```
- **Final Active Admin Protection:** `deactivate` and `suspend` reject disabling the **last remaining active** `platform_super_admins` account (`409 LAST_ACTIVE_SUPER_ADMIN`).

---

## 3. Authentication & Legacy Escalation Removal

- **Endpoint:** `POST /api/erp/auth/super-admin/login` (`{"username", "password"}`)
  - Authenticates strictly against `platform_super_admins`, rejects inactive/suspended accounts with generic `401 INVALID_CREDENTIALS`, enforces bounded rate limiting (`429 RATE_LIMIT_EXCEEDED`), and issues a platform ERP JWT (`identity_type="PLATFORM_SUPER_ADMIN"`, `school_id=None`, `tv=admin.token_version`).
- **Legacy Super Admin Escalation Removed:** `POST /api/erp/auth/exchange` **no longer issues** `PLATFORM_SUPER_ADMIN` tokens when legacy credentials claim `SUPER_ADMIN` or `school_id=None` — it blocks the request (`403 PLATFORM_LOGIN_REQUIRED`) and records `LEGACY_PLATFORM_ESCALATION_BLOCKED` in `platform_audit_logs`.
- **Per-Request Re-Validation:** `@require_erp_auth` verifies signature, `erp_revoked_tokens`, `platform_super_admins.status == 'active'`, and `tv == admin.token_version` on every request.
- **No School Business-Data Bypass:** `PLATFORM_SUPER_ADMIN` is denied on `/api/erp/school/*` (`403 SCHOOL_SCOPE_REQUIRED`).

---

## 4. Secure Account Recovery Procedures

1. If all active Super Admins lose credentials (locked out):
   - Have an authorized server operator SSH/console into the host where `erp_backend/` runs and execute `scripts/create_super_admin.py` to provision a temporary recovery Super Admin or `scripts/manage_super_admin.py reset-password --username <existing>` via interactive `getpass`.
2. Immediately audit `platform_audit_logs` (`PLATFORM_SUPER_ADMIN_PASSWORD_RESET`, `PLATFORM_SUPER_ADMIN_CREATED`) after recovery.
3. Because password reset and status changes increment `token_version` atomically inside the same transaction, all prior tokens for the recovered account stop working immediately (`401 TOKEN_VERSION_MISMATCH`).
