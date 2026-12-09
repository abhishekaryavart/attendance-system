# IndicPro ERP — Step 14.2B Final Migration Validation Report

**Status:** BLOCKED ON SSH TUNNEL FOR ITEMS 1–8 — ITEMS 9–10 STAGING ISOLATION HARDENING & OFFLINE VERIFICATION COMPLETED  
**Tunnel Endpoint Checked:** `127.0.0.1:15432` (`ERP_TEST_DATABASE_URL` target `erp_test_db`)  
**Protected Databases Untouched:** `erp_db`, `erp_test_db`, `attendance_db`, `attendance_test_db`, `erp_test_scratch_9d7`

---

## 1. Live SSH Tunnel Blocker (Items 1–8 Pending)

Read-only connectivity checks from both sandboxed and host (`BypassSandbox: true`) execution confirmed:
- `psycopg2.connect` to `127.0.0.1:15432` (`erp_test_db`) failed with `Connection refused (0x0000274D/10061)`.
- `Get-NetTCPConnection -State Listen` showed local PostgreSQL on `5432` only (`PID 6928`) with **no listener on port `15432`** and **no running `ssh.exe` tunnel process**.
- Because `yogmath@118.139.164.30` requires manual password authentication (non-interactive SSH fails), the live scratch-DB checks (**Items 1–8**: `001`–`019` server checksum comparison, scratch DB `erp_test_scratch_020_021` verification, `001`–`019` + seed apply, staged Migration `020` validation, staged Migration `021` validation, rollback/re-apply checks, and live readiness detection) remain **PENDING** until the SSH tunnel is opened manually.

---

## 2. Completed Staging Isolation Audit & Fixes (Items 9–10 — PASS)

Audited all authentication paths, active session validation, platform super admin routes, registry synchronization, and background CLI scripts for staging leakage against real schools:

1. **Registry Synchronization (`LegacySyncService` & `scripts/sync_legacy.py`) — FIXED & VERIFIED OFFLINE:**
   - Added `allowed_school_codes` filtering to [legacy_sync_service.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/legacy_sync_service.py) and wired `cfg.ERP_CONFIRMED_TEST_SCHOOL_CODES` in [sync_legacy.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/scripts/sync_legacy.py) whenever `cfg.ERP_ENV == "staging"`.
   - Staging sync now filters out real `schools` and real `staff` (across both `--all` and `--staff` modes) before `SchoolSyncService` / `StaffSyncService` run, emitting only integer counts (`filtered_non_allowed_schools`, `filtered_non_allowed_staff`) with zero real-school PII.
2. **Authentication & Active Session Checks ([authentication_service.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/auth/authentication_service.py), [__init__.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/__init__.py)) — VERIFIED OFFLINE:**
   - `exchange_legacy_token()`, `login_cashier()`, and per-request `verify_active_erp_identity()` all enforce `allowed_school_codes` in staging and reject real schools with HTTP `403` (`STAGING_REAL_SCHOOL_BLOCKED`).
3. **Platform Administration & Legacy Reset ([platform_admin.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/api/platform_admin.py), [school_settings_service.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/school_settings_service.py)) — FIXED & VERIFIED OFFLINE:**
   - Added `platform_bp.before_request` hook `_enforce_staging_platform_school_scope` blocking any `school_id` route targeting a non-test school on staging (`STAGING_REAL_SCHOOL_BLOCKED`).
   - Added `allowed_school_codes` check in `SchoolSettingsService.reset_overridden_fields_from_legacy()` prior to calling `_fetch_authoritative_legacy_record()`, preventing staging from querying legacy records for real schools.
4. **Background Scripts Checked:**
   - `run.py` / `create_app()` perform no auto-sync or background workers (`is_initialized is False`); `scripts/migrate.py` and `scripts/purge_revoked_tokens.py` act strictly on `cfg.ERP_DATABASE_URL` (`erp_test_db` in staging).

---

## 3. Actual Verification Summary (Items 11–12)

| Check / Scope | Status | Details |
| :--- | :--- | :--- |
| `compileall` (`erp_backend/app`, `erp_backend/scripts`) | **PASS** | Exit code `0` |
| Offline config, staging isolation & migration discovery (`test_config.py`, `test_step14_2_staging_config.py`, `test_step11h_mobile_devices_and_billing.py`) | **25 PASS, 1 SKIP** | `25` offline unit tests passed with `-p no:cacheprovider`; `1` online DB test (`test_step11h_live_postgres_migration_021_and_triggers_configured_online`) skipped |
| Deferred failure baseline (`erp_backend/.pytest_cache/v/cache/lastfailed`) | **PASS** | `29` deferred test entries preserved intact |
| Items 1–8 (Server checksums `001`–`019`, `erp_test_scratch_020_021` apply/seed, `020`/`021` validation, rollbacks, readiness) | **PENDING (BLOCKED)** | Port `127.0.0.1:15432` has no active SSH tunnel |

---

## 4. Action Required to Complete Items 1–8

Start the manual SSH tunnel from your terminal and confirm `erp_test_scratch_020_021` exists on the VPS (keeping `erp_db`, `erp_test_db`, `attendance_db`, `attendance_test_db`, and `erp_test_scratch_9d7` untouched):

```powershell
ssh -N -L 15432:127.0.0.1:5432 yogmath@118.139.164.30
```

Once the tunnel is active on `127.0.0.1:15432`, instruct to resume Step 14.2B online validation against `erp_test_scratch_020_021`. Stopping before Step 14.3.
