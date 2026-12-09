# Legacy Integration Audit (`attendance_db` & `backend/` -> `erp_backend/`)

> **Step:** 4A (Read-Only Inspection — No modifications made to `backend/`, `database/`, or live `attendance_db`)  
> **Date:** 2026-12-03

---

## 1. Discovered Legacy Schema (`database/`)

Inspected [schema.sql](file:///e:/school%20attendance%20app/school-attendance-system/database/schema.sql) and migrations `001`–`005`:

### A. `schools` (`001_schools_table.sql`, `002_school_username_and_approval.sql`, `003_schools_full_schema.sql`)
- `id` (`UUID PRIMARY KEY`)
- `school_code` (`VARCHAR(50) UNIQUE`, e.g., `NGAS-1001`, `DSVV-1009`)
- `school_name` (`VARCHAR(200) NOT NULL`)
- `status` (`VARCHAR(20)`, `ACTIVE`, `INACTIVE`, `DEACTIVATED`, `REJECTED`)
- `approval_status` (`VARCHAR(20)`, `PENDING`, `APPROVED`, `REJECTED`)
- `contact_person_name`, `official_email`, `official_phone`, `address`, `city`, `state`, `pincode`
- `created_at`, `updated_at` (`TIMESTAMPTZ`)

### B. `teachers` (`schema.sql`, `004_teachers_school_tenant.sql`, `005_add_role_to_teachers.sql`)
- `id` (`UUID PRIMARY KEY`)
- `school_id` (`UUID REFERENCES schools(id)`)
- `teacher_code` (`VARCHAR(20)`, unique `(school_id, teacher_code)` and `teacher_code`; format `{SCHOOL_CODE}-{SERIAL}` e.g. `NGAS-1001-1001`, or `{SCHOOL_CODE}-QRS-{SERIAL}` e.g. `NGAS-1001-QRS-1001`)
- `name` (`VARCHAR(100) NOT NULL`)
- `mobile` (`VARCHAR(20)`), `email` (`VARCHAR(255)`)
- `password_hash` (`VARCHAR(255) NOT NULL` — **NEVER synced**)
- `department` (`VARCHAR(100)`), `designation` (`VARCHAR(100)`)
- `role` (`VARCHAR(20) NOT NULL DEFAULT 'TEACHER' CHECK (role IN ('TEACHER', 'QR_STAFF'))`)
- `status` (`VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive', 'on_leave', 'archived'))`)
- `created_at`, `updated_at` (`TIMESTAMPTZ`)

### C. `admin_users` (`schema.sql`, `003_schools_full_schema.sql`)
- `id` (`UUID PRIMARY KEY`)
- `school_id` (`UUID REFERENCES schools(id)` — nullable for platform `super_admin` / `SUPER_ADMIN`)
- `username` (`VARCHAR(50) NOT NULL UNIQUE` — for school admins, typically matches `school_code` e.g. `NGAS-1001`)
- `email` (`VARCHAR(255) NOT NULL UNIQUE`)
- `password_hash` (`VARCHAR(255) NOT NULL` — **NEVER synced**)
- `full_name` (`VARCHAR(100) NOT NULL`)
- `role` (`VARCHAR(20)` — `CHECK (role IN ('super_admin', 'admin', 'staff', 'TEACHER_ADMIN', 'QR_OPERATOR'))`)
- `status` (`VARCHAR(20) CHECK (status IN ('active', 'inactive', 'suspended'))`)
- `last_login_at`, `created_at`, `updated_at`

---

## 2. Legacy Authentication Flow & API Contracts

Inspected [security.py](file:///e:/school%20attendance%20app/school-attendance-system/backend/utils/security.py), [auth_service.py](file:///e:/school%20attendance%20app/school-attendance-system/backend/services/auth_service.py), [auth_routes.py](file:///e:/school%20attendance%20app/school-attendance-system/backend/routes/auth_routes.py), and [admin_routes.py](file:///e:/school%20attendance%20app/school-attendance-system/backend/routes/admin_routes.py):

- **Password Hashing:** `werkzeug.security.generate_password_hash(..., method='pbkdf2:sha256:600000')` (`check_password_hash`).
- **Login Endpoints:**
  - `POST /api/auth/login` (teachers; accepts `teacher_code` + `password`)
  - `POST /api/admin/login` (admins, `TEACHER_ADMIN`, `QR_OPERATOR`, and `QR_STAFF` rows in `teachers`; accepts `username` + `password`)
- **JWT Signing & Claims:**
  - **Algorithm:** Symmetric `HS256` signed with legacy `SECRET_KEY` (no asymmetric public key).
  - **Lifetime:** 24 hours (`expires_in_hours=24`).
  - **Claims:** `sub`, `user_id`, `role` (normalized: `SUPER_ADMIN`, `TEACHER_ADMIN`, `QR_OPERATOR`, `TEACHER`, `QR_STAFF`), `user_type` (`TEACHER` or `ADMIN`), `school_id`, `iat`, `exp`, plus `teacher_code`/`name` or `username`/`full_name`.
- **Existing Token Verification / Introspection Capability:**
  - `GET /api/auth/me` (`auth_routes.py:30-56`), guarded by `@require_auth`, verifies the legacy `HS256` signature and `exp`, checks `verify_active_user(user_id, user_type)`, and returns:
    ```json
    {
      "success": true,
      "user": {
        "id": "<uuid>",
        "role": "<ROLE>",
        "user_type": "<TEACHER|ADMIN>",
        "claims": { "sub": "...", "school_id": "...", ... }
      }
    }
    ```

---

## 3. Source-to-Target Field Mapping

### A. `attendance_db.schools` -> `erp_db.school_registry`

| Legacy Column (`schools`) | ERP Column (`school_registry`) | Ownership & Rule |
| :--- | :--- | :--- |
| `id` | `id` | Legacy-owned 1:1 UUID preserved |
| `school_code` | `school_code` | Legacy-owned (reject if null/empty/`> 40` chars) |
| `school_name` | `school_name` | Legacy-owned |
| `status` | `status` | Legacy-owned (`ACTIVE`, `INACTIVE`, `DEACTIVATED`, `REJECTED`) |
| `approval_status` | `approval_status` | Legacy-owned (`PENDING`, `APPROVED`, `REJECTED`) |
| `official_email` | `official_email` | Legacy-owned |
| `official_phone` | `official_phone` | Legacy-owned |
| `city` | `city` | Legacy-owned |
| `state` | `state` | Legacy-owned |
| `updated_at` | `legacy_updated_at` | Legacy-owned timestamp |
| *(explicit config)* | `is_test` | ERP-owned; set on insert via explicit exact `ERP_CONFIRMED_TEST_SCHOOL_CODES`, preserved on update |
| *(sync runtime)* | `synced_at` | ERP-owned sync timestamp |

### B. `attendance_db.teachers` & `admin_users` -> `erp_db.staff_registry`

| Source Table | Source Columns | ERP Column (`staff_registry`) | Rule |
| :--- | :--- | :--- | :--- |
| `teachers` | `id` | `id` | 1:1 UUID preserved |
| `teachers` | `school_id` | `school_id` | Must exist in `school_registry`; never transfer schools |
| `teachers` | `teacher_code` | `staff_code` | Preserved (`NGAS-1001-1001`, `NGAS-1001-QRS-1001`) |
| `teachers` | `'teachers'` | `source_table` | Literal `'teachers'` |
| `teachers` | `name` | `full_name` | Synced |
| `teachers` | `role` | `role` | `'TEACHER'` or `'QR_STAFF'` |
| `teachers` | `department`, `designation`, `status`, `updated_at` | `department`, `designation`, `status`, `legacy_updated_at` | Synced |
| `admin_users` | `id`, `school_id`, `username`, `full_name`, `status`, `updated_at` | `id`, `school_id`, `staff_code`, `full_name`, `status`, `legacy_updated_at` | Only school-scoped rows (`school_id IS NOT NULL`); platform `SUPER_ADMIN` rows skipped |
| `admin_users` | `'admin_users'` | `source_table` | Literal `'admin_users'` |
| `admin_users` | `role` | `role` | Mapped: `admin`/`TEACHER_ADMIN` -> `TEACHER_ADMIN`; `staff`/`QR_OPERATOR` -> `QR_OPERATOR` |

---

## 4. Compatibility Limitations, Drift Risks & Selected Strategies

1. **Local vs. Production Drift Risk:**
   - The production attendance backend may contain uncommitted changes (`Face Attendance` endpoints, `app_sessions`, `attendance.method`).
   - Production schema and `GET /api/auth/me` behavior against `app_sessions` are **NOT VERIFIED** locally (no production connection in Step 4).
2. **Legacy Token Verification Strategy:**
   - **Selected:** Server-side verification against the legacy backend's `GET /api/auth/me` (`ERP_LEGACY_AUTH_INTROSPECT_URL`), followed by strict resolution against `staff_registry` and `school_registry` in `erp_db`.
   - **Why:** Avoids modifying `backend/` AND avoids sharing the legacy symmetric `HS256` `SECRET_KEY` between services.
   - **Limitation:** For `QR_STAFF` rows stored in `teachers` that logged in via `/api/admin/login` (`user_type="ADMIN"`), `verify_active_user` in the local legacy code checks `admin_users`; therefore `erp_backend` MUST always verify `staff_registry.status == 'active'` and `school_registry.status == 'ACTIVE'` in `erp_db` after legacy verification.
   - **Fail-Closed:** If `ERP_LEGACY_AUTH_INTROSPECT_URL` is unconfigured or unreachable, `POST /api/erp/auth/exchange` fails closed (`503`).
3. **Test School Exact Codes (`ES*-1002..1008`):**
   - Local docs only mention the pattern `ES*-1002..1008`; exact confirmed codes are **not present in local files**.
   - **Strategy:** Implement `ERP_CONFIRMED_TEST_SCHOOL_CODES` as an explicit comma-separated exact-match allowlist defaulting to empty (`""`) until the project owner provides the exact confirmed school codes. Never infer `is_test` from an `ES` prefix.
4. **Database Role Permissions (Future Production Setup):**
   - Production sync must use a dedicated `SELECT`-only PostgreSQL role on `schools`, `teachers`, and `admin_users` (never a superuser or owner), with `default_transaction_read_only = on` enforced as an extra safeguard in `LegacyDatabaseManager`.
5. **Logout / Revocation Limitation:**
   - `erp_db` (`001_core.sql`) has no ERP session/revocation table; therefore `POST /api/erp/auth/logout` is deferred, and ERP access tokens use a short 15-minute lifetime (`ERP_ACCESS_TOKEN_TTL_SECONDS = 900`).

