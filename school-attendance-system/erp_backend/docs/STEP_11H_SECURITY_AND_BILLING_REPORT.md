# IndicPro ERP — Step 11H Security & Transport Billing Report

## 1. Staged Migration 021 & Activation Requirement

- **Staged Files (Not Promoted or Applied Online)**:
  - Forward migration: `erp_database/proposals/021_mobile_attendance_devices_and_transport_sync.sql`
  - Guarded rollback: `erp_database/proposals/021_mobile_attendance_devices_and_transport_sync_rollback.sql`
- **Preserved Schema Baseline**:
  - Active `erp_database/migrations/` remains strictly `001`–`019` (`MIG_SQL_COUNT=19`, `0` byte diffs).
  - Staged `020_school_branding_website_visibility.sql` and `020_school_branding_website_visibility_rollback.sql` remain byte-for-byte unchanged (`test_020_website_visibility.py` passes).
- **Mandatory Activation Notice**:
  - **Because Migration 021 is currently staged in `erp_database/proposals/`, the new per-device mobile authentication endpoints (`/api/erp/mobile-devices/*`, `MOBILE` token exchange) and ownership-linked transport billing columns (`student_transport_assignments.fee_head_id`, `synced_fee_assignment_id`) CANNOT be activated against a live PostgreSQL database until Migration 021 is promoted to `erp_database/migrations/` and applied via `MigrationManager.apply_all()`.**
- **Migration Runner Gap & Pending-020 Compatibility**:
  - Verified offline against `MigrationManager`: promoting `021` while `020` stays staged (`019 -> 021` numbering gap) discovers, applies, and verifies cleanly; promoting `020` later detects `020` as `PENDING`, applies `020`, and skips already-applied `021` without checksum conflict.
- **Essential Schema Safeguards in Migration 021**:
  - Composite foreign key `fk_sta_synced_sfa` uses `ON DELETE RESTRICT` (replacing `ON DELETE SET NULL` to protect `NOT NULL school_id`).
  - Unique partial index `uq_sta_synced_fee_assignment` enforces 1:1 transport billing ownership.
  - Trigger `erp_validate_transport_billing_link()` verifies `fee_head_id` has category `TRANSPORT` in the same school and verifies `synced_fee_assignment_id` matches `(school_id, student_id, academic_year_id, fee_head_id)` and is never an `EXEMPT` row. Zero historical ownership links are fabricated.
  - Partial unique indexes `uq_mad_one_approved_per_staff` and `uq_mad_one_pending_per_staff` plus trigger `erp_validate_mobile_device_transition()` enforce valid transitions (`PENDING -> APPROVED | REVOKED`, `APPROVED -> APPROVED [one-time claim or last_used_at] | REVOKED`, terminal `REVOKED`) and safe replacement of expired `PENDING` requests.
  - Rollback acquires `ACCESS EXCLUSIVE` locks on `student_transport_assignments`, `mobile_attendance_devices`, and `mobile_auth_nonces` prior to guard count checks and refuses rollback if any device rows, nonce rows, or transport billing links exist.

---

## 2. Per-Device Mobile Authentication Architecture

- **Global Shared Secret Removed**: `ERP_MOBILE_CLIENT_SECRET` and HMAC `mobile_proof` have been completely removed from `app/config.py`, `app/__init__.py`, `app/auth/authentication_service.py`, and `app/api/auth.py`. No shared secrets are packaged in APK or EXE clients.
- **Approved Device Lifecycle (`/api/erp/mobile-devices`, `STUDENT_ATTENDANCE` module)**:
  1. `POST /api/erp/mobile-devices/register` (`attendance:mobile_devices:register`) — authenticated `TEACHER` or `TEACHER_ADMIN` registers their own device (`PENDING`) using single-use `registration_nonce`. Expired `PENDING` requests for that staff member are safely transitioned to `REVOKED` (`EXPIRED_PENDING_SUPERSEDED`) before creating the new `PENDING` record. Returns single-use 256-bit `claim_token` once over HTTPS; stores only `claim_token_sha256`.
  2. `GET /api/erp/mobile-devices` (`attendance:mobile_devices:manage`, `TEACHER_ADMIN`) — lists school devices (`status`, `staff_id` filters) returning public metadata only (never exposing token/credential values or SHA-256 hashes).
  3. `POST /api/erp/mobile-devices/<device_id>/approve` (`attendance:mobile_devices:manage`, `TEACHER_ADMIN`, **desktop `STANDARD` session required**) — approves a `PENDING` device (including self-approval of a `TEACHER_ADMIN`'s own pending device from an authenticated desktop session) while enforcing 1 active `APPROVED` device per staff member.
  4. `POST /api/erp/mobile-devices/<device_id>/claim-credential` (`attendance:mobile_devices:register`) — atomic, authenticated, single-use credential claim by the owning staff member presenting `claim_token` + single-use `claim_nonce`. Mints a 384-bit opaque `device_credential` (`secrets.token_urlsafe(48)`), stores only `credential_sha256`, clears `claim_token_sha256 = NULL`, and returns `device_credential` once over HTTPS.
  5. `POST /api/erp/mobile-devices/<device_id>/revoke` (`attendance:mobile_devices:manage`, `TEACHER_ADMIN`, **desktop `STANDARD` session required**) — transitions `PENDING` or `APPROVED` device to terminal `REVOKED` with mandatory `reason`, clearing stored hashes.
- **Device-Bound 15-Minute `MOBILE` JWT & Immediate Revocation**:
  - `POST /api/erp/auth/exchange` (`session_channel="MOBILE"`) requires `(legacy_token, device_id, device_credential, exchange_nonce)`, consumes `exchange_nonce` atomically (`TOKEN_EXCHANGE`, bounded cleanup of `<= 200` expired nonces per write), verifies `hmac.compare_digest(sha256(device_credential), credential_sha256)` on an `APPROVED` device bound to `(school_id, staff_id)`, and issues a 15-minute (`900s`) JWT carrying `"ch": "MOBILE"` and `"did": "<device_id>"`.
  - `@require_mobile_attendance_session` (`app/auth/decorators.py`) verifies both JWT device binding and live DB `APPROVED` status on every `/api/erp/student-attendance/mark` and `/correct` call so revoked devices immediately fail with `403 MOBILE_DEVICE_REVOKED`.
  - `STANDARD` desktop sessions remain 100% compatible with existing auth flows and strictly read-only for student attendance.
- **Documented Security Limitation**:
  - High-entropy opaque software credentials bind an approved mobile app storage instance to `(school_id, staff_id, device_id)` and allow instant per-device server-side revocation, **but do not cryptographically attest physical Android hardware identity** (for example, if a rooted device's app storage is extracted).

---

## 3. Ownership-Scoped Transport Billing Synchronization

- Updated `TransportRepository.sync_transport_billing_assignment` (`app/repositories/transport_repository.py`) and `TransportService` (`app/services/transport_service.py`):
  - **Explicit Fee Head Selection**: Uses explicit `fee_head_id`, persisted `assignment.fee_head_id`, or auto-selects only when the school has **exactly one** active `TRANSPORT` fee head. When multiple active `TRANSPORT` fee heads exist and none is specified, fails closed with `400 AMBIGUOUS_TRANSPORT_FEE_HEAD`.
  - **Strict Ownership Deactivation**: Updates/deactivates **only** `assignment.synced_fee_assignment_id` owned by that transport assignment (`is_exempt = FALSE`), leaving all other `TRANSPORT` fee heads and non-transport categories untouched.
  - **Manual Configuration Preservation**: If an active manual row (`EXEMPT`, `OVERRIDE`, `OPT_IN`, or `DEFAULT`) already exists on the selected `fee_head_id`, synchronization preserves it untouched (`MANUAL_EXEMPTION_PRESERVED` / `MANUAL_FEE_ASSIGNMENT_PRESERVED`), sets `synced_fee_assignment_id = NULL`, and creates zero duplicate active assignments.
  - **Invoice Immutability**: Never queries for write or modifies `fee_invoices` or `fee_invoice_items`.

---

## 4. Verification Results & Deferred Validation Evidence

### Offline Checks Executed
1. **`compileall`**:
   - `.venv/Scripts/python.exe -m compileall -q erp_backend/app erp_backend/tests/test_step11_transport_and_attendance.py erp_backend/tests/test_step11h_mobile_devices_and_billing.py` -> Exit code `0`.
2. **Step 11 + Step 11H + Proposal 020 Offline Suite**:
   - `.venv/Scripts/python.exe -m pytest -q erp_backend/tests/test_step11_transport_and_attendance.py erp_backend/tests/test_step11h_mobile_devices_and_billing.py erp_database/proposals/test_020_website_visibility.py -k "not configured_online" -o cache_dir=".../step11h_pytest_cache"`
   - Result: **`15 passed, 3 deselected`** (0 failed, 0 warnings).
   - Covered: Migration 021 DDL & locked rollback guards, `MigrationManager` numbering-gap (`019 -> 021`) & late-promoted `020` compatibility, global secret removal, device registration/list/desktop approval/admin self-approval/atomic single-use claim/zero secret logging, nonce replay & bounded cleanup, expired pending replacement, cross-school & cross-teacher rejection, immediate attendance write cutoff upon device revocation, `STANDARD` write rejection, multi-head transport ambiguity & isolation, manual `EXEMPT`/`OVERRIDE` preservation, and issued invoice immutability.
3. **Step 9 & Step 10 Offline Regressions**:
   - `.venv/Scripts/python.exe -m pytest -q erp_backend/tests/test_step10_examinations.py erp_backend/tests/test_step9f_receipt_integration_and_security.py erp_backend/tests/test_step9g_reports_and_closing.py -k "not configured_online" -o cache_dir=".../step11h_pytest_cache"`
   - Result: **`11 passed, 2 deselected`**.
4. **Flask Route Uniqueness**:
   - **`ROUTE_COUNT=24`** unique Step 11 / 11H routes (`13` transport + `6` student attendance + `5` mobile devices), zero endpoint collisions.
5. **Protected-File Baseline (`step11_protected_hashes_before.json`)**:
   - **`BASE_COUNT=7631 DIFF_COUNT=0 MIG_SQL_COUNT=19 LASTFAILED_ENTRIES=29`** (all 7,631 baseline files unchanged; only the two approved `021_*` proposal files added under `erp_database/proposals/`).

### Pre-Existing Windows Test Observation & Skipped / Deferred Live PostgreSQL Regressions
- **Windows Python 3.14 Introspection Socket Observation**: `test_step5h_security.py::test_legacy_introspection_hardening_no_redirects_or_leakage` (line 596) fails offline on Windows Python 3.14 because `BaseHTTPRequestHandler` resets the local socket on the oversized 70 KB test response before client read completion, raising `OSError` -> `503 LEGACY_AUTH_UNAVAILABLE` instead of `503 LEGACY_AUTH_INVALID_RESPONSE`. `app/legacy/identity_provider.py` was not modified in Step 11 or Step 11H.
- **Skipped DB-Backed Authentication & Academic Regressions (Require `ERP_TEST_DATABASE_URL` / `migrated_scratch_db_url`)**:
  - `test_authentication.py`: 4 skipped (`test_mock_provider_legacy_exchange_and_security_rejections`, `test_http_legacy_introspection_provider_and_fail_closed`, `test_erp_jwt_validation_edge_cases`, `test_cashier_provisioning_login_isolation_and_log_redaction`).
  - `test_step5h_security.py`: 4 skipped (`test_rbac_matrix_granular_permissions_and_default_deny`, `test_subscription_boundaries_grace_policies_and_domain_routes`, `test_cashier_full_lifecycle_security_and_password_reset`, `test_auth_rate_limiting_and_trusted_proxy_handling`) and 1 deselected (`test_migration_012_repeated_seed_preserves_entitlements`).
  - `test_step6_academics.py` (69 skipped) and `test_step6i_progression_history.py` (7 skipped) = 76 skipped DB-backed academic tests.
- **Deferred Live PostgreSQL Staging Validation (After Promoting Migration 021)**:
  - `test_step11_live_postgres_constraints_configured_online`
  - `test_step11_live_postgres_attendance_rls_and_trigger_configured_online`
  - `test_step11h_live_postgres_migration_021_and_triggers_configured_online` (validating Migration 021 forward DDL, `erp_validate_mobile_device_transition`, `erp_validate_transport_billing_link`, partial unique indexes, `ctid` bounded nonce cleanup, and locked rollback refusal against real PostgreSQL).
