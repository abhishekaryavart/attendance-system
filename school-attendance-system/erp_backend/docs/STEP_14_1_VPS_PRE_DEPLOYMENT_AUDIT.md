# IndicPro ERP — Step 14.1 VPS Pre-Deployment Audit (Updated with Manual VPS Findings)

**Status:** MANUAL VPS SERVER & DB AUDIT COMPLETED — AUTHENTICATED LEGACY COMPATIBILITY & MIGRATION CHECKSUM VERIFICATION PENDING  
**Target Host:** `118.139.164.30` (SSH user `yogmath`, manual password SSH confirmed; non-interactive agent SSH fails)

---

## 1. Confirmed Manual VPS Server & Database Audit Findings

Manual inspection on `118.139.164.30` confirmed:
- **OS & Python:** Ubuntu `24.04.4 LTS`; Conda Python `3.13.13` and system Python `3.12.3`.
- **Compute & Storage:** `1` CPU, `1.9 GiB` RAM (`1 GiB` available), `24 GB` free storage, no swap.
- **Ports & Services:** Existing legacy attendance Gunicorn service active on port `5000`; existing Yogmath application on port `8000`; port `5001` available; PostgreSQL `16` bound to `localhost` (`127.0.0.1`); Nginx ports `80`/`443` active with valid configuration; UFW inactive.
- **Databases & Schema State:**
  - `erp_db`: `0` public tables (untouched).
  - `erp_test_db`: `19` applied migrations.
  - `erp_test_scratch_9d7`: `75` tables (existing scratch DB — preserve untouched).
- **Database Role Isolation:** `erp_user` and `erp_test_user` both have connection limit `5`, no privileged roles, and **zero `SELECT` access** to all `13` tables in `attendance_db`.
- **Legacy Introspection Route:** `GET /api/auth/me` returns `HTTP 401` without authentication (confirming the production route exists).

---

## 2. Pending Read-Only Checks

1. **Authenticated Legacy Compatibility:** Verify `GET /api/auth/me` response payload with an authenticated session (and compare live `backend/routes/auth_routes.py` / `services/auth_service.py` against local workspace for code drift).
2. **Migration Checksum Verification:** Compare `erp_schema_migrations` checksums on `erp_test_db` (`19` rows) against local `erp_database/migrations/001`–`019` SHA-256 checksums without modifying `erp_test_db`.
3. **Least-Privilege Legacy Reader Provisioning:** Configure read-only PostgreSQL access strictly for `LEGACY_DB_READONLY_URL` (`schools`, `teachers`, `admin_users` columns only) when approved — keep `erp_user` / `erp_test_user` isolated and never alter `attendance_db` table data.

---

## 3. Verified Local Contracts & Staging Deployment Architecture

Audit of `erp_backend/app/config.py`, `erp_backend/app/legacy/identity_provider.py`, `erp_backend/app/legacy/connection.py`, `backend/routes/auth_routes.py`, and `erp_backend/requirements.txt` confirmed:

1. **Legacy Introspection Contract (`GET /api/auth/me`):**
   - Local `backend/routes/auth_routes.py` returns `{"success": true, "user": {"id": ..., "role": ..., "user_type": ..., "claims": ...}}`.
   - `LegacyAuthIntrospectionProvider` (`erp_backend/app/legacy/identity_provider.py`) calls `ERP_LEGACY_AUTH_INTROSPECT_URL` (`http://127.0.0.1:5000/api/auth/me` locally behind loopback) with `Bearer <legacy_token>`, blocks HTTP redirects (`_NoRedirectHandler`), caps body at `64 KB`, parses `user.id` UUID, `user.role`, `user.user_type`, and optional `claims.school_id`.
2. **Legacy Read-Only Registry Sync (`LEGACY_DB_READONLY_URL`):**
   - `LegacyDatabaseManager` (`erp_backend/app/legacy/connection.py`) initializes lazily (pool `1`–`2`), forces `-c default_transaction_read_only=on -c statement_timeout=5000` + `SET TRANSACTION READ ONLY;`, and rejects non-`SELECT` or DDL/write SQL keywords (`assert_read_only_select`).
   - Provision a dedicated PostgreSQL role (`SELECT` only on legacy `schools`, `teachers`, `admin_users` / staff tables) with separate credentials from `ERP_DATABASE_URL`.
3. **Resolved in Step 14.2 — Dedicated Staging Profile for `erp_test_db`:**
   - `ProductionConfig` (`erp_backend/app/config.py`) continues to forbid any `erp_test_*` database.
   - Added explicit `StagingConfig` (`ERP_ENV=staging`) in Step 14.2 targeting `erp_test_db` (with `1` worker / `2` threads, DB pool `1`–`2`, mandatory test-school isolation, and production-grade secret rules) while preserving `erp_db` exclusively for `ProductionConfig`.
4. **Target Lightweight Staging Architecture (1 CPU / 1.9 GiB RAM / 24 GB Free Disk):**
   - **Directory & Venv:** Separate `/home/yogmath/school/indicpro_erp/` with isolated `.venv` + separate private storage outside webroot.
   - **Process Server:** Gunicorn binding `127.0.0.1:5001` only (`--workers 1 --threads 2 --timeout 30 --max-requests 1000 --max-requests-jitter 100`), bounded DB pool (`ERP_DB_POOL_MIN=1`, `ERP_DB_POOL_MAX=2`, `LEGACY_DB_POOL_MAX=2`), separate `indicpro-erp-staging.service` systemd unit.
   - **Network & Proxy:** PostgreSQL `5432` and ERP `5001` never exposed publicly (localhost only; UFW should restrict inbound to `22/80/443` when firewall is enabled); Nginx reverse proxy terminates HTTPS forwarding `/api/erp/` to `http://127.0.0.1:5001`.
   - **Test-School Isolation:** Mandatory `ERP_CONFIRMED_TEST_SCHOOL_CODES` in staging blocks real school logins/token exchanges by default.
   - **Safe Rollback:** Stop `indicpro-erp-staging.service`, remove Nginx `/api/erp/` staging location block & reload Nginx (`nginx -t`), restore `erp_test_db` snapshot if needed — zero impact on `:5000` / `:8000` / `attendance_db` / `erp_db` / `erp_test_scratch_9d7`.

---

## 4. Consolidated Deferred Pre-Production Validation Checklist

1. **Backend Live PostgreSQL Tests (`erp_backend/.pytest_cache/v/cache/lastfailed` — `29` entries):**
   - `test_step5i_platform_auth.py` (`3`), `test_step7_admissions_students_guardians.py` (`1`), `test_step7_enrollments_import_promotion.py` (`2`), `test_step7h_security_regression.py` (`3`), `test_step7i_comprehensive_profile.py` (`3`), `test_step8_billing_and_fees.py` (`12`), `test_step8i_school_settings_and_branding.py` (`5`), plus Step 9D–12 deferred live SQL/trigger/concurrency/cashier-closing/ledger-balance checks documented in `STEP_9_FINAL_IMPLEMENTATION_REPORT.md` & Step 10–12 reports.
2. **Staged Migration `020` & `021` Validation (Isolated DB Only First):**
   - Promote/test `020_school_branding_website_visibility.sql` (+ rollback) and `021_mobile_attendance_devices_and_transport_sync.sql` (+ rollback) on an isolated scratch DB, verifying triggers (`erp_validate_mobile_device_transition`, `erp_validate_transport_billing_link`) and migration runner compatibility.
3. **Financial Reconciliation & Concurrency:**
   - Live transaction rollback, concurrent refund/payment/utilization/reversal/cheque locking, and historical academic-session attribution.
4. **Desktop Final Verification & Packaging (`desktop_app/`, `AttendanceSystem.spec`):**
   - Interactive WebView2 UI walkthrough + jsPDF/AutoTable/SheetJS/Chart.js export verification.
   - Technical error-message sanitization check across desktop error banners (hide raw exception/host strings).
   - Add `'desktop_app.erp_client'`, `'desktop_app.erp_routes'`, and `'desktop_app.image_utils'` to `hiddenimports` in `AttendanceSystem.spec` and build clean `dist/AttendanceSystem.exe`.
5. **Mobile Final Verification & Packaging (`mobile_app/`):**
   - Run full `flutter analyze` and `flutter test` (`unit_test.dart`, `widget_test.dart`, `step13b1`–`13b3` tests) outside Windows sandbox.
   - Physical Android device/emulator walkthrough (QR IN/OUT, legacy/admin auth, device registration/claim/`MOBILE` exchange, student attendance bulk submit/correction, notices).
   - Set production `AndroidManifest.xml` (`usesCleartextTraffic="false"`), pass `--dart-define=ERP_REQUIRE_HTTPS=true`, sign release APK.

---

## 5. Proposed Deployment Sequence (Step 14.2 Staging Config -> Manual VPS Checks -> Step 14.3)

1. Complete Step 14.2 local staging configuration, test-school isolation, least-privilege legacy reader SQL, and deployment templates (without touching VPS or uploading code).
2. Run remaining manual read-only VPS checks (checksum verification against `erp_test_db`, authenticated `GET /api/auth/me` test, and scratch-DB Migration `020`/`021` + rollback validation on a **new** isolated scratch database — preserving `erp_test_scratch_9d7`, `erp_test_db`, `erp_db`, `attendance_db`).
3. Provision `/home/yogmath/school/indicpro_erp/`, `.venv`, read-only legacy DB role, `erp_test_db` dump baseline, staging `.env`, systemd unit, and Nginx HTTPS route (**Step 14.3**, upon approval).
4. Execute deferred live backend tests (`29` + Step 9–12) on staging, followed by Desktop WebView2/EXE & Mobile Flutter/Android live validation (**Step 14.4**).
5. Approve Migration `020`/`021` promotion and production cutover (`erp_db` backup first).
