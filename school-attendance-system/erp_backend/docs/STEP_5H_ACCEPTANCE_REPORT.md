# Step 5H — Final Security Hardening and Acceptance Report

> **Date:** 2026-12-03  
> **Scope:** Security hardening, verification, and acceptance audit for Step 5 (`Migration 012`, Super Admin auth, centralized RBAC, subscriptions, `STAFF_ATTENDANCE` entitlement isolation, Cashier lifecycle, rate limiting, legacy introspection hardening, and PyJWT warning remediation).  
> **Overall Status:** **PARTIAL PASS / NOT YET FULLY ACCEPTED FOR STEP 6** — `44/44` backend pytest checks **PASS** (`0` warnings), `72/72` database validation checks **PASS**, Step 5H live HTTP smoke **PASS**, `7,418/7,418` protected files **PASS** (0 mismatches); **2 mandatory security items remain BLOCKED by existing database schema limitations (`001`–`012`) requiring project owner approval for Migration `013`.**

---

## 1. Previous Implementation Gaps (Found During Step 5H Audit)

1. **Super Admin DB Account & Standalone Login Missing (`BLOCKED BY SCHEMA`):** `erp_db` (`001`–`012`) contains no `platform_super_admins` table (`staff_registry` and `erp_users` enforce `school_id NOT NULL` and exclude `SUPER_ADMIN`). Super Admin auth previously worked only via legacy `/api/erp/auth/exchange` without an `erp_db` account status check or `POST /api/erp/auth/super-admin/login`.
2. **Granular RBAC Permission Matrix Missing:** Platform and school routes previously relied only on coarse role decorators (`@require_super_admin`, `@require_school_roles`), without granular permission keys, default-deny unknown-permission/unknown-role checks, or documented future module namespaces.
3. **Incomplete Cashier Operations:** `CashierService` / `/api/erp/school/cashiers` lacked `GET /cashiers/<id>`, `PATCH /cashiers/<id>` (permitted profile updates), `POST /cashiers/<id>/activate`, `POST /cashiers/<id>/deactivate`, and `POST /cashiers/<id>/reset-password`.
4. **Immediate JWT Revocation on Active Password Reset Unsupported (`BLOCKED BY SCHEMA`):** `erp_users` has no `token_version` or revocation table, so password resets invalidate old passwords immediately on login but cannot revoke already-minted active `<=15m` JWTs.
5. **Authentication Rate Limiting Missing:** `/api/erp/auth/exchange` and `/api/erp/auth/cashier/login` had no bounded throttling (`429`) or trusted-proxy IP resolution.
6. **Legacy Introspection Redirect & Size Bounds:** `LegacyAuthIntrospectionProvider` used default `urllib.request.urlopen`, which permits HTTP redirects (`302`), had no response size cap, and did not verify `role`/`user_type` fields strictly.
7. **PyJWT `InsecureKeyLengthWarning`:** `test_authentication.py` used a 49-byte `ERP_JWT_SECRET_KEY` while testing wrong-algorithm `HS512` token rejection, triggering RFC 7518's `64`-byte recommendation warning for SHA-512.
8. **Missing Requested Docs:** `SUPER_ADMIN.md`, `RBAC.md`, and `CASHIER_MANAGEMENT.md` did not exist.

---

## 2. Requirements Verified Without Changes

- Migration `012_attendance_module_control.sql` (`STAFF_ATTENDANCE`, 6 attendance features, independent `ATTENDANCE` and `ERP` subscription scopes, deprecated `QR_ATTENDANCE`/`FACE_ATTENDANCE`, `is_core` non-blocking toggle policy, safe rollback and safe refusal when multiple live scopes exist).
- Separate `STUDENT_ATTENDANCE` (`ERP` scope) and `SHARED` module (`SCHOOL`, `STAFF`, `REPORTS`, `FILES`) explicit `domain_scope` enforcement in `EntitlementService`.
- Cross-tenant spoofing protection (`enforce_tenant_school_scope`) and dual immutable audit logs (`platform_audit_logs`, `erp_audit_logs`).
- Legacy application preservation (`backend/`, `database/`, `desktop_app/`, `mobile_app/`, `deployment/`, `dist/`, `001`–`011`).

---

## 3. Missing Requirements Implemented

- **Centralized Granular RBAC ([permissions.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/auth/permissions.py), `@require_permissions`):** Active platform/school permissions, reserved `FUTURE_PERMISSION_NAMESPACES`, default-deny unknown role/permission handling, and scope enforcement wired to every route in `platform_admin.py` and `school_admin.py`.
- **Full Cashier Lifecycle ([cashier_service.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/cashier_service.py), [school_admin.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/api/school_admin.py)):** Added individual retrieval (`GET`), permitted-field profile update (`PATCH`, rejecting immutable/role escalation fields), convenience `/activate` & `/deactivate`, and `/reset-password` with audit events.
- **Bounded Authentication Rate Limiting ([rate_limiter.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/auth/rate_limiter.py), [auth.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/api/auth.py)):** `BoundedAuthRateLimiter` (`OrderedDict` LRU capped at `ERP_AUTH_RATE_LIMIT_MAX_KEYS=4096`), trusted proxy handling (`ERP_TRUST_PROXY_HOPS=0` default ignores spoofed `X-Forwarded-For`), composite `(ip, sha256(username))` throttling preventing unauthenticated permanent account lockout, and HTTP `429 RATE_LIMIT_EXCEEDED` + `Retry-After` header.
- **Legacy Introspection Hardening ([identity_provider.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/legacy/identity_provider.py)):** Added `_NoRedirectHandler` blocking 3xx redirects (`503`), explicit `ssl.create_default_context()` TLS verification, `65536`-byte payload cap, strict JSON user field checks, and URL scheme validation.
- **PyJWT Key Warning Remediation ([test_authentication.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/tests/test_authentication.py)):** Updated test signing secret fixtures to `>= 64` bytes cleanly without warning suppression.
- **Documentation Added/Updated:** [SUPER_ADMIN.md](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/docs/SUPER_ADMIN.md), [RBAC.md](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/docs/RBAC.md), [CASHIER_MANAGEMENT.md](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/docs/CASHIER_MANAGEMENT.md), [AUTHENTICATION.md](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/docs/AUTHENTICATION.md), [API_REFERENCE.md](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/docs/API_REFERENCE.md), [PENDING_BACKEND_CHECKS.md](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/docs/PENDING_BACKEND_CHECKS.md), and [STEP_5_IMPLEMENTATION_REPORT.md](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/docs/STEP_5_IMPLEMENTATION_REPORT.md).

---

## 4. Super Admin Provisioning and Login Results

| Requirement | Status | Details |
| :--- | :--- | :--- |
| Legacy token exchange for `SUPER_ADMIN` -> `PLATFORM_SUPER_ADMIN` | **PASS (Mock / HTTP Stub)** | Verified via `/api/erp/auth/exchange` + `platform_audit_logs` entry; live production `backend/` not tested (`NOT VERIFIED`). |
| Interactive CLI Super Admin provisioning (`getpass`, PBKDF2, no CLI password args) | **BLOCKED** | No `platform_super_admins` table in approved schema `001`–`012`; `erp_users` & `staff_registry` forbid `school_id IS NULL` and `SUPER_ADMIN`. |
| Standalone login `POST /api/erp/auth/super-admin/login` | **BLOCKED** | Endpoint intentionally absent (`404 NOT_FOUND` verified in HTTP smoke test) pending `platform_super_admins` table approval (Migration `013`). |
| Per-request `erp_db` active status verification for `PLATFORM_SUPER_ADMIN` | **BLOCKED** | Requires `platform_super_admins` table; currently relies on `PLATFORM_SUPER_ADMIN` token claims alone. |

---

## 5. Final Role-Permission Matrix

Summary (full table in [RBAC.md](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/docs/RBAC.md)):
- **`SUPER_ADMIN` (`PLATFORM_SUPER_ADMIN`, `school_id=None`):** `platform:schools:read/write`, `platform:subscriptions:read/write`, `platform:modules:read/write`, `platform:features:read/write`, `platform:access:read`, `platform:audit:read`. Explicitly **DENIED** on `/api/erp/school/*`.
- **`TEACHER_ADMIN` (`LEGACY_STAFF`, school-scoped):** `school:access:read`, `school:cashiers:read/create/update/status/password_reset`, `school:audit:read`. Explicitly **DENIED** on `/api/erp/platform/*`.
- **Other School Roles (`QR_OPERATOR`, `TEACHER`, `QR_STAFF`, `CASHIER`, `ACCOUNTANT`, `TRANSPORT_MANAGER`, `LIBRARIAN`):** `school:access:read` only in Step 5; denied cashier admin, audit logs, and platform endpoints.
- **Unknown Roles / Unknown Permissions:** Strictly **DENIED** (`403 UNKNOWN_ROLE` / `UNKNOWN_PERMISSION`).
- **Schema Gap Note:** Dynamic per-school DB custom permission overrides would require `roles` / `permissions` tables; currently RBAC is code-defined and version-controlled.

---

## 6. Authentication Security Results

- **Pytest Auth & Introspection:** **PASS** — `test_authentication.py` (`4/4`) + `test_step5h_security.py::test_auth_rate_limiting_and_trusted_proxy_handling` + `test_legacy_introspection_hardening_no_redirects_or_leakage`.
- **Rate Limiting:** Confirmed HTTP `429 RATE_LIMIT_EXCEEDED` with `Retry-After` on `/cashier/login` and `/exchange`, bounded LRU cap (`<= max_keys`), spoofed `X-Forwarded-For` ignored when `ERP_TRUST_PROXY_HOPS = 0`, and non-locking across distinct IPs.
- **Legacy Introspection:** Confirmed 302 redirect blocked (`503`), oversized response (`>64KB`) blocked (`503`), missing user fields blocked (`503`), timeout fail-closed (`503`), and zero token leakage in logs.
- **Production Legacy Verification:** **NOT VERIFIED** (did not connect to production `backend/` or `sdc_sso`).

---

## 7. Subscription and Attendance Entitlement Results

- **Status:** **PASS** (Database migration + Backend service + Test HTTP routes + Live smoke).
- Verified active Attendance + expired ERP, expired Attendance + active ERP, both active, both expired, suspended Attendance + active ERP, active Attendance + suspended ERP, missing, future (`NOT_STARTED`), exact `starts_at`/`ends_at`/`grace_ends_at` boundaries, QR-only vs Face-only per school, disabled parent `STAFF_ATTENDANCE`, globally inactive `QR_ATTENDANCE`/`FACE_ATTENDANCE` (`403 MODULE_UNAVAILABLE`), `SHARED` module explicit `domain_scope` enforcement, and `READ_ONLY` (`GET` ok, `POST` 403), `BLOCK_BILLING` (`STUDENTS POST` ok, `BILLING GET` ok, `BILLING POST` 403), and `LOCKED` (`GET`/`POST` 403) grace policies via test-only routes.
- **Legacy Port 5000 Runtime Gating:** **PENDING** future step (design documented in [ATTENDANCE_ENTITLEMENT_INTEGRATION_PLAN.md](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/docs/ATTENDANCE_ENTITLEMENT_INTEGRATION_PLAN.md); existing `backend/` not modified).

---

## 8. Cashier Management Results

| Operation / Check | Status | Evidence |
| :--- | :--- | :--- |
| Create (`{SCHOOL_CODE}-C-001`), list, get, duplicate school-mobile reject (`409`), cross-school allow | **PASS** | `test_cashier_full_lifecycle_security_and_password_reset`, live HTTP smoke |
| Permitted profile update (`PATCH`) + immutable/role field escalation rejection (`400`) | **PASS** | `test_cashier_full_lifecycle_security_and_password_reset` |
| Unauthorized `TEACHER`/`CASHIER`/`ACCOUNTANT` & cross-school isolation (`403`/`404`) | **PASS** | `test_step5_authorization.py`, `test_step5h_security.py`, live HTTP smoke |
| Activate / Deactivate + immediate rejection (`401`) of deactivated JWTs | **PASS** | Verified on `/api/erp/school/cashiers/<id>/deactivate` -> `/api/erp/auth/me` returns `401` |
| Authorized password reset -> old password `401`, new password `200`, zero hash/plaintext in logs/API | **PASS** | `test_cashier_full_lifecycle_security_and_password_reset`, live HTTP smoke |
| Immediate revocation of active `<=15m` JWTs upon active-account password reset | **BLOCKED (SCHEMA LIMITATION)** | Unsupported without `token_version` or revocation table (`erp_users` schema `001_core.sql`); not claimed as implemented. |

---

## 9. Requirement-to-Test Coverage Matrix

| Requirement | Implementation File(s) | Test File & Function / Case | Primary Assertions & Evidence | Result |
| :--- | :--- | :--- | :--- | :--- |
| Standalone Super Admin CLI & Login | *(Blocked — no schema table)* | [http_smoke_step5h.py](file:///C:/Users/abhis/.gemini/antigravity/brain/33e8b08a-9edc-47c1-a906-d9dda8e6f58a/scratch/http_smoke_step5h.py) (`super_admin_standalone_login`) | `POST /api/erp/auth/super-admin/login` returns `404`; standalone DB provisioning/login absent without `platform_super_admins` | **BLOCKED** |
| Legacy Super Admin Exchange Auth | `app/auth/authentication_service.py`, `token_service.py` | `tests/test_step5_authorization.py::test_super_admin_platform_rbac_and_catalog` | `POST /auth/exchange` -> `200`, `school_id=None`, platform audit logged | **PASS (Mock/Stub)** |
| Centralized RBAC & Default Deny | `app/auth/permissions.py`, `app/auth/decorators.py`, `app/api/platform_admin.py`, `app/api/school_admin.py` | `tests/test_step5h_security.py::test_rbac_matrix_granular_permissions_and_default_deny` | `UNKNOWN_ROLE`, `UNKNOWN_PERMISSION`, `ACCOUNTANT` denied admin ops (`403`), forged claims overridden by DB role, platform blocked from school endpoints (`403`) | **PASS** |
| Subscription Lifecycle & Exact Boundaries | `app/services/subscription_service.py`, `entitlement_service.py` | `tests/test_step5h_security.py::test_subscription_boundaries_grace_policies_and_domain_routes` | `-1s` before start (`NOT_STARTED`), `starts_at`, `ends_at`, `+1s` grace (`READ_ONLY`), `grace_ends_at + 1s` (`EXPIRED`) | **PASS** |
| Attendance vs ERP Scope Independence | `app/services/entitlement_service.py`, `012_attendance_module_control.sql` | `tests/test_step5_authorization.py::test_independent_attendance_and_erp_subscription_access_policies` | Active `ATTENDANCE` + expired/suspended `ERP` (and vice versa), duplicate active scope `409`, `SHARED` explicit `domain_scope` | **PASS** |
| Grace Policies (`READ_ONLY`, `BLOCK_BILLING`, `LOCKED`) | `app/services/entitlement_service.py`, `app/auth/decorators.py` | `tests/test_step5h_security.py::test_subscription_boundaries_grace_policies_and_domain_routes` | HTTP test routes `/api/erp/_test/students` & `/billing` assert exact `200`/`403` per policy without bypassing domain scope | **PASS** |
| Module Gates & Core Non-Blocking | `app/services/module_control_service.py`, `entitlement_service.py` | `tests/test_step5_authorization.py::test_attendance_module_features_parent_restriction_and_school_isolation` | Disabling `is_core=TRUE` `STAFF_ATTENDANCE` returns `200`, blocks child features with `PARENT_MODULE_DISABLED:STAFF_ATTENDANCE`, deprecated modules rejected (`400`/`403`) | **PASS** |
| Feature Gates (QR-only / Face-only Isolation) | `app/services/module_control_service.py`, `entitlement_service.py` | `tests/test_step5_authorization.py::test_attendance_module_features_parent_restriction_and_school_isolation` | School A QR-only vs School B Face-only isolated (`assert_access` passes/raises `ForbiddenError` per school) | **PASS** |
| Cashier Account Full Lifecycle | `app/services/cashier_service.py`, `erp_user_repository.py`, `school_admin.py` | `tests/test_step5h_security.py::test_cashier_full_lifecycle_security_and_password_reset`, `test_authentication.py::test_cashier_provisioning_login_isolation_and_log_redaction` | Create (`{CODE}-C-001`), list, get, duplicate reject (`409`), update, escalation field reject (`400`), password reset (old `401`/new `200`), deactivate (`401` on JWT), activate, zero hash exposure | **PASS** *(token revocation on active reset BLOCKED)* |
| Tenant Cross-School Isolation | `app/auth/decorators.py` (`enforce_tenant_school_scope`) | `tests/test_step5_authorization.py::test_school_rbac_cashier_management_cross_tenant_and_audit_logs` | Query/body `school_id` mismatch returns `403 CROSS_TENANT_FORBIDDEN` + logs `CROSS_TENANT_ACCESS_BLOCKED`; cross-school resource IDs return `404` | **PASS** |
| Immutable Audit Logging | `app/repositories/audit_repository.py`, `platform_admin.py`, `school_admin.py` | `tests/test_step5_authorization.py::test_school_rbac_cashier_management_cross_tenant_and_audit_logs` | Verifies `CASHIER_ACCOUNT_CREATED`, `CASHIER_STATUS_UPDATED`, `CROSS_TENANT_ACCESS_BLOCKED` in `erp_audit_logs` and platform events in `platform_audit_logs` | **PASS** |
| Auth Rate Limiting & Proxy Safety | `app/auth/rate_limiter.py`, `app/api/auth.py` | `tests/test_step5h_security.py::test_auth_rate_limiting_and_trusted_proxy_handling` | Bounded `OrderedDict` LRU (`<=24`), spoofed `X-Forwarded-For` ignored (`hops=0`), HTTP `429` + `Retry-After` on `/cashier/login` & `/exchange`, other IPs unaffected | **PASS** |
| Legacy Introspection Security | `app/legacy/identity_provider.py` | `tests/test_step5h_security.py::test_legacy_introspection_hardening_no_redirects_or_leakage`, `test_authentication.py::test_http_legacy_introspection_provider_and_fail_closed` | Blocks `302` redirects (`503`), >64KB payloads (`503`), missing fields (`503`), timeouts (`503`), zero raw token logs | **PASS (Local HTTP Stub)** |
| JWT Security & Zero Warnings | `app/auth/token_service.py`, `tests/test_authentication.py` | `tests/test_authentication.py::test_erp_jwt_validation_edge_cases` | Rejects expired, wrong sig/iss/aud/alg (`HS512`, `none`), wrong `token_use`; runs with `0` pytest warnings | **PASS** |
| Migration 012 Entitlement Preservation | `012_attendance_module_control.sql`, `seed.sql` | `erp_database/tests/test_06_migration_012.py`, `tests/test_step5h_security.py::test_migration_012_repeated_seed_preserves_entitlements` | QR/Face overrides migrated cleanly to `STAFF_ATTENDANCE` + 6 features, conflicts logged, repeated `seed.sql` preserves custom overrides | **PASS** |
| Safe Rollback Behavior | `012_attendance_module_control_rollback.sql` | `erp_database/tests/test_06_migration_012.py` | Rollback succeeds for single-scope schools; aborts safely preserving all data when >1 live scope exists | **PASS** |

---

## 10. Actual HTTP Smoke Results (`127.0.0.1:5001`)

Executed against real `erp_backend` Flask server on `127.0.0.1:5001` with scratch DB `erp_test_20261202_202611_894d05` (`drop_scratch_db` verified `true`) and local HTTP `/api/auth/me` stub:
- `GET /api/erp/health`, `/ready`, `/version` -> `200`
- `POST /api/erp/auth/exchange` -> valid `200`, invalid `401`
- `POST /api/erp/auth/super-admin/login` -> `404 NOT_FOUND` *(expected while `platform_super_admins` schema is blocked)*
- `GET /api/erp/platform/catalog` -> School Admin `403`, Super Admin `200` (`14` active modules, `14` features)
- `POST .../subscriptions` (`ATTENDANCE`) -> `201`; `PUT .../modules/STAFF_ATTENDANCE` -> `200`; `PUT .../features/DYNAMIC_QR_ATTENDANCE` (`true`) -> `200`; `PUT .../features/FACE_RECOGNITION_ATTENDANCE` (`false`) -> `200`; `GET /api/erp/school/effective-access` -> `200` (`ATTENDANCE=True`, `ERP=False`, QR `True`, Face `False`)
- `POST .../subscriptions` (`ERP`) -> `201`; `POST /api/erp/school/cashiers` -> `201`; `POST /api/erp/auth/cashier/login` -> `200`; `POST .../reset-password` -> `200`; old password login -> `401`; new password login -> `200`; `POST .../deactivate` -> `200`; deactivated cashier JWT on `/api/erp/auth/me` -> `401`
- Cross-tenant `GET /api/erp/school/effective-access?school_id=<school_b>` -> `403` (`CROSS_TENANT_FORBIDDEN`)
- Rate limit sequence on `/api/erp/auth/cashier/login` (`max=3`) -> `[401, 401, 401, 429]` with `Retry-After` header

---

## 11. Final Backend Pytest Counts

- Command: `.\erp_backend\.venv\Scripts\python.exe -m pytest -c erp_backend\pytest.ini erp_backend\tests`
- Result: **`44 passed, 0 failed, 0 skipped, 0 warnings in 42.80s`** (executed after final code and doc edits).

---

## 12. Final Database Validation Counts

- Command: `C:\Python314\python.exe erp_database\tests\run_all_tests.py`
- Result: **`72 PASS, 0 FAIL, 0 SKIPPED, 5 PENDING`** (`DROPPED=True`, scratch DB `erp_test_20261202_202748_594ec6` dropped cleanly).
- Note: The 5 SQL-suite `PENDING` labels represent backend verification stubs inside the database-only test runner; live backend status is tracked in [PENDING_BACKEND_CHECKS.md](PENDING_BACKEND_CHECKS.md).

---

## 13. PyJWT Warning Resolution

- **Root Cause:** `test_erp_jwt_validation_edge_cases` used a 49-byte `ERP_JWT_SECRET_KEY` while generating an intentional wrong-algorithm `HS512` token, whereas RFC 7518 Section 3.2 recommends >= 64 bytes for SHA-512 HMAC keys (`>= 32` bytes for allowed `HS256`).
- **Resolution:** Updated test secret fixtures in `test_authentication.py` (and `test_step5h_security.py`) to `>= 64` bytes without suppressing warnings. Production config continues to require `>= 32`-char non-default `HS256` keys distinct from legacy `SECRET_KEY`. Pytest now reports **0 warnings**.

---

## 14. Protected File Hash Verification

- Verified `backend/`, `database/`, `desktop_app/`, `mobile_app/`, `deployment/`, `build/`, `dist/`, `dist_debug/`, `erp_database/migrations/001`–`011`, and `erp_database/rollbacks/001`–`011` against pre-Step-5 baseline hashes:
  - `protected_baseline_count = 7418`
  - `protected_current_count = 7418`
  - `missing = []`, `extra = []`, `modified = []` (**0 mismatches**)

---

## 15. Scratch Database and Temporary Role Cleanup

- Queried `pg_database` and `pg_roles` after all tests:
  - `existing_dbs = ["postgres", "sdc_sso"]`
  - `remaining_scratch_dbs = []`
  - `remaining_temp_roles = []`

---

## 16. Remaining Blockers

1. **BLOCKED (Schema): Standalone Platform Super Admin Provisioning & Authentication (`Migration 013` Required):** `erp_db` lacks a `platform_super_admins` table, preventing CLI provisioning (`getpass`, PBKDF2), `POST /api/erp/auth/super-admin/login`, and live `erp_db` active-status verification for `PLATFORM_SUPER_ADMIN`.
2. **BLOCKED (Schema): Immediate Token Invalidation on Active Password Reset / Logout (`Migration 013` Required):** `erp_users` lacks `token_version` (and `erp_db` has no token blocklist table), preventing immediate invalidation of previously issued `<=15m` access tokens after an active-account password reset or `/api/erp/auth/logout`.
3. **NOT IMPLEMENTED / DEFERRED (Approved Plan Only):** Legacy Attendance backend (`port 5000`) entitlement gating documented in [ATTENDANCE_ENTITLEMENT_INTEGRATION_PLAN.md](ATTENDANCE_ENTITLEMENT_INTEGRATION_PLAN.md).

---

## 17. Production Prerequisites

- Approve and execute additive Migration `013` (`platform_super_admins` + `token_version`) if full Step 5 Super Admin CLI/login & immediate revocation are required prior to production launch.
- Configure production Nginx HTTPS reverse proxy, `limit_req_zone` gateway throttling across Gunicorn workers (`-w 2`), and matching `ERP_TRUST_PROXY_HOPS`.
- Reconcile local vs. production `backend/` code drift (`app_sessions`, Face Recognition endpoints, Excel/PDF exports) and verify live `/api/auth/me` behavior.
- Provide exact confirmed `ES*-1002..1008` test school codes for `ERP_CONFIRMED_TEST_SCHOOL_CODES` before running production registry synchronization.

---

## 18. Readiness for Step 6

- **Assessment:** Step 5's authorization, independent subscription scopes, `STAFF_ATTENDANCE` module/feature control, RBAC permission framework, rate limiting, and cashier management foundations pass all `44` backend tests and `72` DB checks. However, because standalone Super Admin DB login/CLI (`Section 2`) and immediate token revocation on password reset (`Section 5`) remain **BLOCKED pending schema approval**, Step 5 cannot be marked 100% fully accepted until the project owner either approves additive **Migration `013`** or explicitly waives/defers those two items before **Step 6**.

**Awaiting project owner review and explicit approval.**

