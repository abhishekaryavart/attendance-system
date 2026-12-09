# IndicPro ERP — Step 14.2: Staging Configuration and Migration Validation Preparation

**Status:** STAGING CONFIGURATION & DEPLOYMENT TEMPLATES COMPLETE — OFFLINE VERIFIED — MANUAL VPS VALIDATION & SCRATCH MIGRATION CHECKS PENDING (STOPPING BEFORE STEP 14.3)  
**Target VPS:** `118.139.164.30` (SSH user `yogmath`, manual password SSH only; no files uploaded, no VPS services or DBs modified)

---

## 1. Updated Step 14.1 Audit Summary

Updated [STEP_14_1_VPS_PRE_DEPLOYMENT_AUDIT.md](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/docs/STEP_14_1_VPS_PRE_DEPLOYMENT_AUDIT.md) with manual VPS findings:
- **Host & Compute:** Ubuntu `24.04.4 LTS`, Conda Python `3.13.13`, system Python `3.12.3`, `1` CPU, `1.9 GiB` RAM (`1 GiB` available), `24 GB` free disk, no swap, UFW inactive.
- **Ports & Proxy:** Legacy attendance Gunicorn on `:5000`, Yogmath app on `:8000`, port `5001` free, PostgreSQL `16` bound to `localhost`, Nginx `80`/`443` active & valid.
- **Databases & Isolation:** `erp_db` (`0` tables), `erp_test_db` (`19` applied migrations), `erp_test_scratch_9d7` (`75` tables — preserved), `erp_user`/`erp_test_user` conn limit `5` with zero `SELECT` access on all `13` `attendance_db` tables, `GET /api/auth/me` returning `HTTP 401` unauthenticated.
- **Still Pending (Manual VPS Commands in Section 6):** Authenticated `GET /api/auth/me` payload compatibility check + legacy code drift check, and `erp_test_db` migration checksum comparison against `001`–`019`.

---

## 2. Implemented Staging Configuration & Isolation

1. **`StagingConfig` in [config.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/config.py):**
   - Registered `"staging": StagingConfig` in `_CONFIG_MAP` (`ERP_ENV=staging`, `DEBUG=False`, `TESTING=False`).
   - Targets `erp_test_db` **only** (rejects `erp_db`, `erp_test_scratch_*`, `attendance_db`, or any other DB).
   - Defaults `ERP_DB_POOL_MIN=1`, `ERP_DB_POOL_MAX=2` and enforces `ERP_DB_POOL_MAX <= 2` for the `1` CPU VPS and PostgreSQL connection limit `5`.
   - Enforces production-grade secret hygiene via shared `_validate_strict_secret_key`: `>= 32` chars, non-default secrets, `ERP_SECRET_KEY != ERP_JWT_SECRET_KEY`, `ERP_JWT_SECRET_KEY != SECRET_KEY`, and `LEGACY_DB_READONLY_URL != ERP_DATABASE_URL`.
   - Requires non-empty `ERP_CONFIRMED_TEST_SCHOOL_CODES` on startup.
2. **`ProductionConfig` Preserved Unchanged:**
   - Continues to reject any `erp_test_*` DB name or `ERP_TEST_DATABASE_URL` cleanly (`load_config(config_name="production")`).
3. **Staging Test-School Isolation ([authentication_service.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/auth/authentication_service.py), [__init__.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/__init__.py)):**
   - When `cfg.ERP_ENV == "staging"`, `create_app()` passes `cfg.ERP_CONFIRMED_TEST_SCHOOL_CODES` into `AuthenticationService(..., allowed_school_codes=...)`.
   - Real school accounts outside `allowed_school_codes` are rejected with HTTP `403` (`STAGING_REAL_SCHOOL_BLOCKED`) and audited as `SECURITY` / `BLOCKED` across legacy token exchange, cashier login, and per-request `verify_active_erp_identity()`.

---

## 3. Staged Migrations `020` & `021` Review & Baseline Checksums

Migrations `001`–`019` and staged proposals `020`–`021` remain untouched:
- **`020_school_branding_website_visibility.sql`** (depends on `018_school_settings_and_branding.sql`): Adds `school_branding_settings.show_website`; rollback refuses if any row has `show_website = FALSE`.
- **`021_mobile_attendance_devices_and_transport_sync.sql`** (depends on `001`, `004`, `006`, `009`, `017`): Creates `mobile_attendance_devices`, `mobile_auth_nonces`, adds `fee_head_id` / `synced_fee_assignment_id` to `student_transport_assignments`, plus validation triggers (`erp_validate_mobile_device_transition`, `erp_validate_transport_billing_link`) with `ON DELETE RESTRICT` composite FK; rollback acquires `ACCESS EXCLUSIVE` locks and refuses if device rows, nonce rows, or synced transport links exist.
- **Migration Runner & Readiness ([migrations.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/database/migrations.py)):** Discovers SQL files numerically (`^\d{3}_.*\.sql$`), tolerates version gaps (verified `019` -> `021`), locks concurrently via `pg_advisory_lock`, and verifies SHA-256 checksums. Current `check_readiness()` checks `001`–`019` core tables and `id_entity_types >= 13`; mobile device write / transport billing features remain safely gated off until `021` is promoted and applied.

| File | Verified SHA-256 Checksum |
| :--- | :--- |
| `migrations/001_core.sql` | `acc97f3f188e2ba5ecec6616981d306c07716e575c91129ccf4e3677e3598fc1` |
| `migrations/002_module_control.sql` | `a142b324851721a1d6c9f72b97e5add494acc728e0e470b9d168ba54b9586f19` |
| `migrations/003_files.sql` | `62d1688d85ed05a5aef4611f1e19dc473672e360cd662d4a2c09ae208ced67c1` |
| `migrations/004_academics.sql` | `8c7636bf6c15df67a8a8b7262664d858f72031c8ebcea4fb3d4adc4248684e4c` |
| `migrations/005_students.sql` | `66f13f3d7e971e87991e10cb6bcaeaa6db15e073cc506c5f8c742cd6b0dda3bc` |
| `migrations/006_billing.sql` | `c9871ac09928ad3713452fc84c941da0e6bef68ce970a9d0e35807fc2281cef2` |
| `migrations/007_payments.sql` | `4c46d503652a5c8eaf0d1d1c0449e2b93b1c47ed4e9b61bdc28de25899e2d487` |
| `migrations/008_exams.sql` | `926c9c9ae91bdff6a9d04ef23a97c0d30063e538c810073b3f7bbd62ce69fa7d` |
| `migrations/009_transport.sql` | `e7bfe46f4892d8a11a9914f020cc689bc88ac08fb696615a6150e206f88ff332` |
| `migrations/010_communication.sql` | `26846b04cfda41167f594c0b7ee33dcf1432a3e02c7290158ce9d32d4b0c5419` |
| `migrations/011_reports_views.sql` | `946f2bc2d65ee58455ff12c867568cac41b63bff94e82df6b07e003f7e1adc4e` |
| `migrations/012_attendance_module_control.sql` | `d3cba38e472f6b2eef36682863635095a617bda2282a261ef05018e514c1678c` |
| `migrations/013_platform_authentication.sql` | `a9d5cf2af4737cda5a36ce81a813f3c70e43c36e1a44a6807045649c42dea10e` |
| `migrations/014_academic_progression.sql` | `7ce234a4836588bb03f3b996e4884f3cd961a920f6b1ed2dab82bdf7a8dd262a` |
| `migrations/015_student_management_extensions.sql` | `8e100f61f18f21d5e7af45fa66e3be1bbb69bc4e84501e0ad5692b5fb5af9d9a` |
| `migrations/016_comprehensive_student_profile.sql` | `3a9c8802c2856c2dc172d4d4cd2fac48c1a16fd6ecabdbf509c928a69b4cc128` |
| `migrations/017_billing_and_fee_extensions.sql` | `c8ed3c1912ccc06cfc99a88206a0126055479b3fbfdce376938ec548bcef0165` |
| `migrations/018_school_settings_and_branding.sql` | `df22120da27a93235d353280ef458a1d509ef9d0e12f205e3ebfb20deb3dabd0` |
| `migrations/019_payment_and_financial_extensions.sql` | `b73c76bf9ddf35eb8f17e83c843acebdcb75710117bb202fae5f21b290eaa48f` |
| `proposals/020_school_branding_website_visibility.sql` | `2f940dce91aa70097ad1e2abee0c9a88840466aa6fa198f43cc708625ba3bc5e` |
| `proposals/020_school_branding_website_visibility_rollback.sql` | `f7f05daafd8e6dae9f4a759f6e1fbede917ac42bd21854390801dd83e006b8dc` |
| `proposals/021_mobile_attendance_devices_and_transport_sync.sql` | `9abbd46c3ca65a14509a5ee693d5fce5faf3a49dc9a90dbbfa32702a3367f68d` |
| `proposals/021_mobile_attendance_devices_and_transport_sync_rollback.sql` | `8587766983f92d82da5c5636e1de223d5e3e9ac49104f1879c663b57f5d2d394` |

---

## 4. Prepared Reference Templates (Not Uploaded / Not Executed)

- **Least-Privilege Legacy Reader SQL:** [legacy_readonly_reader.sql](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/docs/sql/legacy_readonly_reader.sql) — grants `CONNECT`, `USAGE ON SCHEMA public`, `default_transaction_read_only = on`, and column-level `SELECT` only for the exact fields read by `LegacySchoolRepository` (`public.schools`) and `LegacyStaffRepository` (`public.teachers`, `public.admin_users`). Password hashes and all attendance tables remain inaccessible.
- **Staging Environment Template:** [indicpro-erp-staging.env.example](file:///E:/school%20attendance%20app/school-attendance-system/deployment/server/indicpro-erp-staging.env.example) — `ERP_ENV=staging`, `127.0.0.1:5001`, `ERP_DB_POOL_MIN=1`, `ERP_DB_POOL_MAX=2`, `/home/yogmath/school/indicpro_erp/storage/private`, placeholder secrets only.
- **Systemd Service Template:** [indicpro-erp-staging.service](file:///E:/school%20attendance%20app/school-attendance-system/deployment/server/indicpro-erp-staging.service) — `/home/yogmath/school/indicpro_erp/.venv/bin/gunicorn --workers 1 --threads 2 --bind 127.0.0.1:5001 --timeout 30 --max-requests 1000 --max-requests-jitter 100 wsgi:app`, `MemoryMax=512M`, `CPUQuota=80%`.
- **Nginx HTTPS Snippet:** [nginx_erp_staging.conf.snippet](file:///E:/school%20attendance%20app/school-attendance-system/deployment/server/nginx_erp_staging.conf.snippet) — proxies `/api/erp/` to `http://127.0.0.1:5001` inside existing TLS `443` server block without opening port `5001` or `5432` or modifying `:5000`/`:8000`.

---

## 5. Offline Verification Results

- `compileall` on `erp_backend/app`: **PASSED** (exit code `0`).
- `pytest -p no:cacheprovider` on `tests/test_config.py`, `tests/test_step14_2_staging_config.py`, `tests/test_step11h_mobile_devices_and_billing.py`:
  - **23 PASSED, 1 SKIPPED** (`test_step11h_live_postgres_migration_021_and_triggers_configured_online`, online-only DB test).
  - Covers `StagingConfig`, `ProductionConfig` test-DB block, staging pool bounds, real-school blocking + audit across exchange/cashier/request verification, offline migration `001`–`019` discovery, proposal `020`/`021` presence, and numbering-gap compatibility.
- Deferred failure baseline in `erp_backend/.pytest_cache/v/cache/lastfailed`: **29 entries preserved intact**.

---

## 6. Exact Manual VPS Commands (For Remaining Read-Only & Scratch Validation)

> Do **not** alter `attendance_db`, `erp_db`, `erp_test_db`, or `erp_test_scratch_9d7`.

### A. Verify `erp_test_db` Applied Migration Checksums (Read-Only)

```bash
sudo -u postgres psql -d erp_test_db -c "SELECT version, filename, checksum_sha256, applied_at FROM erp_schema_migrations ORDER BY version;"
```

Compare every `checksum_sha256` against Section 3 above (all 19 rows must match).

### B. Verify Authenticated Legacy `GET /api/auth/me` & Auth Route Drift (Read-Only)

```bash
# 1. Confirm live legacy auth route/service code matches workspace contract
ls -la /home/yogmath/
# Inspect the live legacy backend auth_routes.py & auth_service.py where :5000 runs

# 2. Obtain a temporary token for a test-school user via legacy login, then test introspection:
curl -sS -X POST http://127.0.0.1:5000/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username":"<TEST_USER>","password":"<TEST_PASSWORD>"}'

# Pass the returned token to /api/auth/me and confirm user.id, user.role, user.user_type, claims.school_id:
curl -sS http://127.0.0.1:5000/api/auth/me \
  -H "Authorization: Bearer <LEGACY_JWT>"
```

### C. Validate Migrations `001`–`019` + Staged `020` & `021` (+ Rollbacks) on a **New** Isolated Scratch DB

Replace `<ERP_TEST_USER_PW>` and ensure `erp_test_scratch_9d7`, `erp_test_db`, `erp_db`, and `attendance_db` are never touched:

```bash
# 1. Create clean isolated scratch DB (owned by erp_test_user)
sudo -u postgres psql -c "CREATE DATABASE erp_test_scratch_020_021 OWNER erp_test_user;"

# 2. Copy local migrations (001..019), seed.sql, and proposals (020/021 + rollbacks) to a temp dir on VPS
# Assuming uploaded/staged into /tmp/erp_mig_check/ (no application deploy yet):
for f in /tmp/erp_mig_check/migrations/[0-9][0-9][0-9]_*.sql; do
  echo "Applying $f ..."
  PGPASSWORD='<ERP_TEST_USER_PW>' psql -h 127.0.0.1 -U erp_test_user -d erp_test_scratch_020_021 -v ON_ERROR_STOP=1 -f "$f"
done

# 3. Load seed idempotently
PGPASSWORD='<ERP_TEST_USER_PW>' psql -h 127.0.0.1 -U erp_test_user -d erp_test_scratch_020_021 -v ON_ERROR_STOP=1 -f /tmp/erp_mig_check/seed.sql
PGPASSWORD='<ERP_TEST_USER_PW>' psql -h 127.0.0.1 -U erp_test_user -d erp_test_scratch_020_021 -v ON_ERROR_STOP=1 -f /tmp/erp_mig_check/seed.sql

# 4. Test staged Migration 020 apply -> verify column -> rollback -> verify drop -> re-apply
PGPASSWORD='<ERP_TEST_USER_PW>' psql -h 127.0.0.1 -U erp_test_user -d erp_test_scratch_020_021 -v ON_ERROR_STOP=1 -f /tmp/erp_mig_check/proposals/020_school_branding_website_visibility.sql
PGPASSWORD='<ERP_TEST_USER_PW>' psql -h 127.0.0.1 -U erp_test_user -d erp_test_scratch_020_021 -c "\d school_branding_settings"
PGPASSWORD='<ERP_TEST_USER_PW>' psql -h 127.0.0.1 -U erp_test_user -d erp_test_scratch_020_021 -v ON_ERROR_STOP=1 -f /tmp/erp_mig_check/proposals/020_school_branding_website_visibility_rollback.sql
PGPASSWORD='<ERP_TEST_USER_PW>' psql -h 127.0.0.1 -U erp_test_user -d erp_test_scratch_020_021 -v ON_ERROR_STOP=1 -f /tmp/erp_mig_check/proposals/020_school_branding_website_visibility.sql

# 5. Test staged Migration 021 apply -> verify tables/triggers -> rollback -> verify clean drop -> re-apply
PGPASSWORD='<ERP_TEST_USER_PW>' psql -h 127.0.0.1 -U erp_test_user -d erp_test_scratch_020_021 -v ON_ERROR_STOP=1 -f /tmp/erp_mig_check/proposals/021_mobile_attendance_devices_and_transport_sync.sql
PGPASSWORD='<ERP_TEST_USER_PW>' psql -h 127.0.0.1 -U erp_test_user -d erp_test_scratch_020_021 -c "\d mobile_attendance_devices"
PGPASSWORD='<ERP_TEST_USER_PW>' psql -h 127.0.0.1 -U erp_test_user -d erp_test_scratch_020_021 -v ON_ERROR_STOP=1 -f /tmp/erp_mig_check/proposals/021_mobile_attendance_devices_and_transport_sync_rollback.sql
PGPASSWORD='<ERP_TEST_USER_PW>' psql -h 127.0.0.1 -U erp_test_user -d erp_test_scratch_020_021 -v ON_ERROR_STOP=1 -f /tmp/erp_mig_check/proposals/021_mobile_attendance_devices_and_transport_sync.sql

# 6. Drop ONLY the disposable validation DB once verified
sudo -u postgres psql -c "DROP DATABASE erp_test_scratch_020_021;"
```

*Recommended VPS Security Hygiene (for Step 14.3):* Confirm UFW/firewall denies inbound `5432` and `5001` before public staging exposure (allowing only `22`, `80`, `443`).
