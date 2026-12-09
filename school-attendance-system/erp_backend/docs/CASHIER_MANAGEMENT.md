# IndicPro ERP Cashier Account Management

## 1. Account Storage & Isolation

Cashiers are ERP-native accounts stored exclusively in `erp_db.erp_users` (`role = 'CASHIER'`, `school_id NOT NULL`). They do **not** exist in legacy `attendance_db`.

- **Centralized User Codes:** Assigned atomically inside the caller transaction via `IDGenerator.next_id(..., "CASHIER")` in `{SCHOOL_CODE}-C-001` format (`username = user_code`).
- **Password Security:** Hashed with `PBKDF2-HMAC-SHA256` (`600,000` iterations via `PasswordService`, minimum 8 characters); plaintext passwords and hashes are never returned in API responses or written to logs.
- **Uniqueness:** `user_code` and `username` are globally unique; `(school_id, mobile)` is unique per school (duplicate mobile within the same school returns `409 DUPLICATE_RECORD`, while independent schools do not collide).

---

## 2. Implemented Operations & Endpoints

All cashier management endpoints require:
- `@require_permissions(..., scope="school")` (`TEACHER_ADMIN` role)
- `@require_entitlement("STAFF", domain_scope="ERP")` (active `ERP` subscription and enabled `STAFF` module; `GRACE` `READ_ONLY` permits `GET` and blocks mutations)

| Operation | Method & Path | Permission | Details & Security Rules |
| :--- | :--- | :--- | :--- |
| Create Cashier | `POST /api/erp/school/cashiers` | `school:cashiers:create` | Required: `full_name`, `mobile`, `password`; optional `email`. Generates `{SCHOOL_CODE}-C-###`, logs `CASHIER_ACCOUNT_CREATED`. |
| List Cashiers | `GET /api/erp/school/cashiers` | `school:cashiers:read` | Returns cashiers filtered strictly by `g.erp_identity.school_id` (`password_hash` omitted). |
| Get Cashier | `GET /api/erp/school/cashiers/<cashier_id>` | `school:cashiers:read` | School-scoped (`WHERE school_id = %s AND id = %s`); cross-school IDs return `404`. |
| Update Profile | `PATCH /api/erp/school/cashiers/<cashier_id>` | `school:cashiers:update` | Updates only permitted fields (`full_name`, `mobile`, `email`). Rejects immutable/escalation fields (`role`, `school_id`, `user_code`, `username`, `status`, `password_hash`) with `400`. Logs `CASHIER_PROFILE_UPDATED`. |
| Update Status | `PATCH /api/erp/school/cashiers/<cashier_id>/status` | `school:cashiers:status` | Sets `active`, `inactive`, or `suspended`. Logs `CASHIER_STATUS_UPDATED`. |
| Activate | `POST /api/erp/school/cashiers/<cashier_id>/activate` | `school:cashiers:status` | Convenience activation action (`status = 'active'`). |
| Deactivate | `POST /api/erp/school/cashiers/<cashier_id>/deactivate` | `school:cashiers:status` | Deactivates cashier (`status = 'inactive'`). Subsequent requests using existing JWTs immediately fail with `401 ACCOUNT_INACTIVE`. |
| Reset Password | `POST /api/erp/school/cashiers/<cashier_id>/reset-password` | `school:cashiers:password_reset` | Required: `new_password` (>= 8 chars). Hashes with PBKDF2, atomically increments `token_version` inside the same transaction so pre-reset JWTs fail immediately (`401 TOKEN_VERSION_MISMATCH`), rejects old password on login (`401`), logs `CASHIER_PASSWORD_RESET`. |

---

## 3. Token Versioning & Session Invalidation (`013_platform_authentication.sql`)

- **Password Reset & Status Changes:** Both password reset and account activation/deactivation atomically increment `erp_users.token_version` (guarded against decrement by `erp_enforce_monotonic_token_version()`), immediately invalidating all previously issued cashier access tokens (`401 TOKEN_VERSION_MISMATCH` / `401 ACCOUNT_INACTIVE`).
- **Single Session vs All Sessions:** A cashier can revoke only their current token via `POST /api/erp/auth/logout` (`erp_revoked_tokens`) or revoke all active sessions for their cashier account via `POST /api/erp/auth/logout-all` (`token_version` increment).

