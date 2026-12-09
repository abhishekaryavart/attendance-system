# IndicPro ERP Authentication, Token Versioning & Revocation

## 1. Three Isolated Authentication Paths

1. **Platform Super Admin Login (`POST /api/erp/auth/super-admin/login`):**
   - Authenticates against `erp_db.platform_super_admins` (case-normalized username + `PBKDF2-HMAC-SHA256`).
   - Rejects inactive/suspended accounts with generic `401 INVALID_CREDENTIALS` and dummy timing equalization.
   - Issues short-lived `PLATFORM_SUPER_ADMIN` JWT carrying mandatory `tv` (`token_version`) claim and `school_id=None`.
2. **ERP Cashier Login (`POST /api/erp/auth/cashier/login`):**
   - Authenticates against `erp_db.erp_users` (`{SCHOOL_CODE}-C-001` via `IDGenerator`), issuing `ERP_CASHIER` JWT carrying mandatory `school_id` and `tv` (`token_version`).
3. **Legacy Staff Token Exchange (`POST /api/erp/auth/exchange`):**
   - Exchanges verified **school-scoped** legacy JWTs (`TEACHER`, `QR_STAFF`, `TEACHER_ADMIN`, `QR_OPERATOR`) via `LegacyAuthIntrospectionProvider` (`GET /api/auth/me`) for `LEGACY_STAFF` ERP JWTs.
   - **Intentional Security Change (Step 5I):** Legacy credentials claiming `SUPER_ADMIN` or missing `school_id` are **strictly rejected (`403 PLATFORM_LOGIN_REQUIRED`)** and audited (`LEGACY_PLATFORM_ESCALATION_BLOCKED`).

---

## 2. Centralized 12-Step Request Verification Pipeline (`@require_erp_auth` + `@require_permissions` + `@require_entitlement`)

Every protected endpoint evaluates:
1. JWT HMAC-SHA256 (`HS256`) signature and required claims (`iss`, `aud`, `jti`, `sub`, `identity_type`, `role`, `token_use`, `iat`, `exp`).
2. Expiration (`exp` check -> `401 TOKEN_EXPIRED`).
3. Issuer & audience verification.
4. Token purpose (`token_use == "erp_access"`).
5. Individual revocation lookup (`erp_revoked_tokens` by `jti` -> `401 TOKEN_REVOKED`).
6. Live DB account resolution & active status check (`platform_super_admins`, `erp_users`, or `school_registry` + `staff_registry`).
7. Token version verification (`tv == db.token_version` required for `PLATFORM_SUPER_ADMIN` and `ERP_CASHIER`; tokens missing `tv` rejected with `401 TOKEN_VERSION_REQUIRED`).
8. Platform (`school_id=None`) vs. school scope isolation.
9. Centralized RBAC default-deny role & granular permission verification (`permissions.py`).
10. Scoped subscription & grace policy (`ATTENDANCE` vs `ERP`) — **skipped on platform operations**.
11. Module & parent-module feature enablement (`STAFF_ATTENDANCE`, etc.).
12. Tenant resource ownership (`enforce_tenant_school_scope`).

---

## 3. Token Versioning, Logout & Maintenance

- **Atomic Version Bumps:** `token_version` increments monotonically (protected by DB trigger `erp_enforce_monotonic_token_version()`) on password reset, activation, deactivation, suspension, and `/api/erp/auth/logout-all`.
  - **Deployment Upgrade Impact:** Upgrading `012 -> 013` backfills existing `erp_users` to `token_version = 1`; previously issued pre-5I JWTs without the `tv` claim are rejected (`401 TOKEN_VERSION_REQUIRED`), requiring existing ERP users and legacy-exchanged Super Admins to re-authenticate cleanly.
- **Individual Logout (`POST /api/erp/auth/logout`):**
  - Requires valid `@require_erp_auth` session; uses ONLY server-verified `claims.jti` (never accepts client-supplied token identifiers).
  - Revokes **only** the presented token (`erp_revoked_tokens` stores `jti`, `subject_id`, `identity_type`, `expires_at`, `revoked_by`, `reason` — never complete JWTs). Other active sessions for the same account remain valid.
  - Repeated logout on the same revoked token fails closed with `401 TOKEN_REVOKED` without disclosing status to unauthorized callers.
  - Does **not** modify or terminate legacy `attendance_db` / port `5000` sessions.
- **Logout All (`POST /api/erp/auth/logout-all`):**
  - Atomically increments `token_version` for self-managed versioned accounts (`PLATFORM_SUPER_ADMIN`, `ERP_CASHIER`).
  - Explicitly rejects `LEGACY_STAFF` (`400 LOGOUT_ALL_UNSUPPORTED_FOR_LEGACY_IDENTITY`) because legacy-exchanged identities rely on legacy registry/session state.
- **Bounded Cleanup CLI (`scripts/purge_revoked_tokens.py`):**
  - Deletes expired revocation records past `expires_at + clock_tolerance_seconds` (`60s` default) in bounded batches (`1000` rows/batch) without a permanent background worker.

---

## 4. Rate Limiting & Legacy Introspection Boundaries

- **`BoundedAuthRateLimiter`:** Guards `/api/erp/auth/super-admin/login`, `/api/erp/auth/cashier/login`, and `/api/erp/auth/exchange` (`429 RATE_LIMIT_EXCEEDED` + `Retry-After`). Bounded `OrderedDict` LRU (`max_keys=4096`), thread-safe, `ERP_TRUST_PROXY_HOPS=0` ignores spoofed `X-Forwarded-For`, composite `(ip, username_hash)` avoids permanent unauthenticated account lockouts. Process-local per WSGI worker — pair with Nginx `limit_req_zone` in multi-worker production.
- **`LegacyAuthIntrospectionProvider`:** Fixed configured URL, `_NoRedirectHandler` blocking 3xx redirects, `ssl.create_default_context()` TLS check, `3s` timeout, `65536`-byte read limit, strict JSON validation.
- **Legacy Deactivation & Prod Status:** Legacy `staff_registry` changes sync periodically via `scripts/sync_legacy.py` rather than instant push (except individual ERP token `/logout`). Production legacy `/api/auth/me` remains **NOT VERIFIED**.
