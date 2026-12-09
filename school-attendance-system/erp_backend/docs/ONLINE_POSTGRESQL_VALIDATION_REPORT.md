# IndicPro ERP — Online PostgreSQL Readiness & Controlled Migration Validation Report

> **Date:** `2026-12-06`  
> **Scope:** Online database readiness audit (`erp_db`, `erp_test_db`), test-harness online safeguards (`5432` local + `15432` SSH tunnel), and controlled forward migration/seed validation on `erp_test_db` ONLY.  
> **Hard Gate Preserved:** Main `erp_db` remains completely uninitialized (`0` tables), frozen migrations/rollbacks `001`–`019` are unmodified, Migration `020` was not created, `attendance_db` / `attendance_test_db` permissions and data were untouched, and Step 9D.7H online financial testing was not executed without approval.

---

## 1. Final Online Readiness Audit

Verified from `C:\Users\abhis\AppData\Local\Temp\online_erp_pg_audit_report.json` (`2026-12-06T13:48:14Z`) and masked Windows `HKCU\Environment` inspection (zero passwords or full URLs printed):

### Environment Configuration (`HKCU\Environment`)

| Variable | Registry Type | Scheme | Host & Port | Target DB | User / Password Set | Query |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `ERP_DATABASE_URL` | `REG_SZ` (`1`) | `postgresql` | `127.0.0.1:15432` | `erp_db` | `True` / `True` | `sslmode=prefer` |
| `ERP_TEST_DATABASE_URL` | `REG_SZ` (`1`) | `postgresql` | `127.0.0.1:15432` | `erp_test_db` | `True` / `True` | `sslmode=prefer` |
| `ERP_TEST_DATABASE_URL_LOCAL_BACKUP` | `REG_SZ` (`1`) | `postgresql` | `127.0.0.1:5432` | `postgres` | `True` / `True` | `(none)` |

### PostgreSQL 16.15 Server & Role Readiness

- **Engine Version:** `PostgreSQL 16.15 (Ubuntu 16.15-0ubuntu0.24.04.1) on x86_64-pc-linux-gnu` (`server_version_num = 160015`, `pg_is_in_recovery() = FALSE`, UTF-8 / `C.UTF-8`).
- **Database Ownership & Privileges:**
  - `erp_db`: owned by `erp_user` (`datacl = erp_user=CTc/erp_user`, `CONNECT/CREATE/TEMP = TRUE`, `public` schema `USAGE/CREATE = TRUE`, pre-migration `base_table_count = 0`).
  - `erp_test_db`: owned by `erp_test_user` (`datacl = erp_test_user=CTc/erp_test_user`, `CONNECT/CREATE/TEMP = TRUE`, `public` schema `USAGE/CREATE = TRUE`, pre-migration `base_table_count = 0`).
- **Least-Privilege Role Checks (Both `erp_user` and `erp_test_user`):**
  - `rolsuper = FALSE`, `rolcreatedb = FALSE`, `rolcreaterole = FALSE`, `rolreplication = FALSE`, `rolbypassrls = FALSE`, `rolconnlimit = 5`.
- **PostgreSQL 16 Extension & Schema Pre-Flight:**
  - `pgcrypto` `1.3` marked `trusted = TRUE` in `pg_available_extension_versions` (`gen_random_uuid()` verified working natively).
  - Pre-migration `erp_db` verified **still empty** (`0` tables in `public`, `erp_schema_migrations = FALSE`) after `erp_test_db` validation.

---

## 2. Database Isolation Verification

### ERP Databases (`erp_db` & `erp_test_db`)

| Source Role | Target DB | `PUBLIC` `CONNECT` | Role `CONNECT` | Runtime Connect Probe Result | Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `erp_user` | `erp_db` | `FALSE` | `TRUE` | `AUTH_OK` (`current_database = erp_db`) | PASS |
| `erp_user` | `erp_test_db` | `FALSE` | `FALSE` | Denied (`FATAL: permission denied for database "erp_test_db"`) | PASS |
| `erp_test_user` | `erp_test_db` | `FALSE` | `TRUE` | `AUTH_OK` (`current_database = erp_test_db`) | PASS |
| `erp_test_user` | `erp_db` | `FALSE` | `FALSE` | Denied (`FATAL: permission denied for database "erp_db"`) | PASS |

- `public` schema `CREATE` privilege for `PUBLIC` role (`public_role_schema_create`) is `FALSE` (`pg_database_owner=UC/pg_database_owner, =U/pg_database_owner`).

### Existing Attendance & System Databases (Advisory Isolation Finding)

Observed via `pg_database` ACL metadata and read-only connect probes (existing permissions left untouched per policy):

| Database | Owner | `datacl` | `PUBLIC` `CONNECT` | Notes |
| :--- | :--- | :--- | :--- | :--- |
| `attendance_db` | `yogmath` | `=Tc/yogmath, yogmath=CTc/yogmath` | `TRUE` (`=Tc`) | `CONNECT` not revoked from `PUBLIC` on `attendance_db`; `erp_user` / `erp_test_user` could establish DB-level connections. Table access was not queried and permissions were not modified. |
| `attendance_test_db` | `yogmath` | `(NULL — PostgreSQL default)` | `TRUE` | Default `PUBLIC` `CONNECT` intact; permissions were not modified. |
| `postgres` | `postgres` | `(NULL — PostgreSQL default)` | `TRUE` | Default maintenance database. |

**Recommendation for VPS Administrator (Out of Scope Here):** Revoke `PUBLIC` `CONNECT` on `attendance_db` and `attendance_test_db` (`REVOKE ALL ON DATABASE attendance_db, attendance_test_db FROM PUBLIC;`) if strict cluster-level database connect isolation from ERP roles is required.

---

## 3. VPS Resource Verification

### Read-Only PostgreSQL Resource Telemetry (Observed Live on `127.0.0.1:15432`)

| Metric / Setting | Observed Value | Interpretation / Capacity Impact |
| :--- | :--- | :--- |
| `max_connections` | `100` | Cluster-wide ceiling; pre-migration active sessions: `9` (`current_db_connections = 1`). |
| `rolconnlimit` | `5` per ERP role (`erp_user`, `erp_test_user`) | Test pool bounds capped to `minconn=1`, `maxconn=2` in online mode to remain safely within limit. |
| `shared_buffers` | `16384` x `8kB` (`128 MB`) | Sized conservatively for a `2 GB RAM` VPS. |
| `work_mem` | `4096 kB` (`4 MB`) | Lightweight per-sort allocation. |
| `maintenance_work_mem` | `65536 kB` (`64 MB`) | Adequate for index/FK creation in `001`–`019`. |
| `effective_cache_size` | `524288` x `8kB` (`4 GB`) | Planner hint. |
| `ssl` | `on` | Verified active (`SSLRequest` -> `b'S'`, `sslmode=prefer`). |
| `erp_db` size | `7567 kB` (`7,748,631` bytes) | Uninitialized (`0` tables). |
| `erp_test_db` size | `7567 kB` -> `12 MB` (`13,058,575` bytes) | Post `001`–`019` migrations + `seed.sql` (`~4.5 MB` schema overhead). |

### Host-Level SSH CPU / RAM / Disk Probe

- Read-only non-interactive SSH check (`ssh -o BatchMode=yes -o ConnectTimeout=6 yogmath "nproc; free -m; df -h /; uptime; ..."`) failed with **`Permission denied (publickey,password)`** because unattended SSH key auth is not enabled for `yogmath@118.139.164.30` in this non-interactive session.
- **Result:** VPS host `nproc`, `free -m`, and `df -h` could not be independently retrieved without interactive SSH password entry and remain explicitly flagged under Section 8.

---

## 4. Test Harness Changes and Safety Controls

### Adapted Shared Harness Logic

1. **Dual-Endpoint Port Support (`erp_database/tests/db_helpers.py` & `erp_backend/tests/conftest.py`):**
   - `ALLOWED_TEST_PORTS = frozenset({5432, 15432})` preserves full local PostgreSQL testing on port `5432` while enabling the approved SSH tunnel on `127.0.0.1:15432`.
   - `conftest.py` loads shared validation rules from `erp_database/tests/db_helpers.py` cleanly without duplicating guard logic.
2. **Explicit Protected Database Denylist & Permanent Test DB Guard:**
   - `PROTECTED_DATABASES = {"attendance_db", "attendance_test_db", "erp_db", "yogmath", "sdc_sso", "postgres", "template0", "template1"}` (`postgres` permitted strictly as a local maintenance DB on port `5432` only, and always denied on port `15432` or as any destructive drop target).
   - `validate_destructive_target()` and `drop_scratch_database()` / `drop_scratch_db()` unconditionally reject `PROTECTED_DATABASES` and permanent **`erp_test_db`** (`ValueError` raised before opening any connection).
3. **Least-Privilege Verification & Controlled Administrator-Provisioned Scratch Lifecycle:**
   - `verify_local_postgres()` verifies `rolsuper = FALSE`, `rolcreatedb = FALSE`, `server_addr in ("127.0.0.1", "::1", None)`, and `server_port == 5432` over the tunnel (`mode = "ONLINE_SSH_TUNNEL"`).
   - `create_scratch_database()` / `create_scratch_db()` / `resolve_scratch_target()` do **not** run `CREATE DATABASE` or `DROP DATABASE` in online mode (`port == 15432`). Instead, destructive/rollback suites require **both**:
     1. Explicit opt-in environment variable `ERP_ALLOW_ONLINE_DESTRUCTIVE_TESTS=1`, and
     2. An administrator-provisioned disposable scratch DB configured in `ERP_ONLINE_SCRATCH_DATABASE_URL` whose name starts with `erp_test_scratch` or `erp_scratch_` (never `erp_test_db` or any protected DB), verified owned by the current role, whose `public` schema objects are reset (`reset_online_scratch_schema`) cleanly without ever executing `DROP DATABASE`.
   - Without those two explicit controls, destructive runners raise `OnlineScratchDatabaseRequiredError` before connecting or modifying any data (pytest session fixture skips safely).
4. **VPS Connection & Timeout Bounds:**
   - `get_recommended_test_pool_bounds()` sets `minconn=1, maxconn=2, connect_timeout=8` when `port == 15432` (respecting `rolconnlimit = 5` and `1 CPU / 2 GB RAM`), versus `(1, 4, 5)` locally.

### Safeguard Test Verification

- `erp_backend/tests/test_online_db_safeguards.py` + `erp_backend/tests/test_config.py`: **`18 passed, 1 deselected`** offline unit run (`test_online_db_safeguards.py` live full run reading `HKCU\Environment`: **`13/13 passed` in `1.75s`**).
- Live negative guard check (`python erp_database/tests/run_all_tests.py` against `ERP_TEST_DATABASE_URL` without `ERP_ALLOW_ONLINE_DESTRUCTIVE_TESTS`): exited **`1`** immediately with `OnlineScratchDatabaseRequiredError` and left all **`69`** tables and **`19`** migration rows in `erp_test_db` untouched.

> [!NOTE]
> When running tests from an already-open shell created before running `configure_online_erp_postgres.py`, stale process environment variables (`ERP_TEST_DATABASE_URL`) take precedence over `HKCU\Environment` until cleared or started in a fresh shell session.

---

## 5. PostgreSQL 16 Migration Validation Results (`erp_test_db`)

Executed sequentially against `erp_test_db` (`127.0.0.1:15432`, user `erp_test_user`, `minconn=1`, `maxconn=2`) using `MigrationManager.apply_all()` and `MigrationManager.run_seed()`:

- **Initial Pre-Migration State:** `19` pending migrations, `0` tables, `erp_schema_migrations` absent.
- **Sequential Forward Execution (`001`–`019`):** `19/19` applied with `0` errors (`execution_ms` range: `321 ms` – `653 ms`).
- **PostgreSQL 16 Extensions Installed:** `pgcrypto` (`1.3`), `plpgsql` (`1.0`).
- **Idempotency Verification:** Second `MigrationManager.apply_all()` applied `0` and skipped all `19` migrations; second `MigrationManager.run_seed()` completed in `297 ms` with identical seed counts.
- **Migration Verification & Readiness:**
  - `MigrationManager.verify()`: `verified = True`, `applied_count = 19`, `pending_count = 0`.
  - `MigrationManager.check_readiness()`: `ready = True`, `reason = "OK"`, `applied_migrations = 19`, `active_id_entity_types = 13`.

### Verified Database Object Summary (`public` schema, `erp_test_db`)

| Object Category | Count | Details / Verified Breakdown |
| :--- | :--- | :--- |
| **Base Tables (`pg_tables`)** | `69` | All ERP core, module control, files, academics, students, billing, payments, exams, transport, communication, progression, branding, and Step 9 financial extension tables present (plus `erp_schema_migrations`). |
| **Views (`pg_views`)** | `6` | `v_class_fee_dues`, `v_daily_collection_summary`, `v_exam_student_results`, `v_student_directory`, `v_student_fee_summary`, `v_transport_route_occupancy`. |
| **Indexes (`pg_indexes`)** | `303` | Created without error on PG 16.15. |
| **Constraints (`pg_constraint`)** | `596` total | Primary keys (`p`): `69`, Foreign keys (`f`): `192`, Unique (`u`): `109`, Check (`c`): `222`, Trigger/deferrable (`t`): `4`. |
| **Non-Internal Triggers (`pg_trigger`)** | `99` | All triggers use PG 16 `EXECUTE FUNCTION` syntax cleanly. |
| **Functions (`pg_proc`)** | `67` | All `plpgsql` / `pgcrypto` functions loaded in `public`. |
| **Seed Data (`seed.sql`)** | Idempotent (`239 ms` / `297 ms`) | `id_entity_types = 13`, `modules = 16`, `features = 14`. |
| **Destructive Rollback Validation (`019` -> `001`)** | Not executed on VPS (Blocked Safely) | No separate disposable `erp_test_scratch_*` database exists on the VPS; permanent `erp_test_db` was protected from destructive rollback/wipe. |

---

## 6. Migration Checksum Verification

All `19` applied migrations in `erp_test_db.public.erp_schema_migrations` matched the frozen local SHA-256 baseline `19/19` (`100%` match; rollback scripts `001`–`019` and `seed.sql` hashes also verified intact on disk):

| Version | Filename | Applied Checksum (SHA-256) | Exec (ms) | Status |
| :--- | :--- | :--- | :--- | :--- |
| `001` | `001_core.sql` | `acc97f3f188e2ba5ecec6616981d306c07716e575c91129ccf4e3677e3598fc1` | `324` | MATCHED |
| `002` | `002_module_control.sql` | `a142b324851721a1d6c9f72b97e5add494acc728e0e470b9d168ba54b9586f19` | `321` | MATCHED |
| `003` | `003_files.sql` | `62d1688d85ed05a5aef4611f1e19dc473672e360cd662d4a2c09ae208ced67c1` | `438` | MATCHED |
| `004` | `004_academics.sql` | `8c7636bf6c15df67a8a8b7262664d858f72031c8ebcea4fb3d4adc4248684e4c` | `375` | MATCHED |
| `005` | `005_students.sql` | `66f13f3d7e971e87991e10cb6bcaeaa6db15e073cc506c5f8c742cd6b0dda3bc` | `368` | MATCHED |
| `006` | `006_billing.sql` | `c9871ac09928ad3713452fc84c941da0e6bef68ce970a9d0e35807fc2281cef2` | `355` | MATCHED |
| `007` | `007_payments.sql` | `4c46d503652a5c8eaf0d1d1c0449e2b93b1c47ed4e9b61bdc28de25899e2d487` | `580` | MATCHED |
| `008` | `008_exams.sql` | `926c9c9ae91bdff6a9d04ef23a97c0d30063e538c810073b3f7bbd62ce69fa7d` | `653` | MATCHED |
| `009` | `009_transport.sql` | `e7bfe46f4892d8a11a9914f020cc689bc88ac08fb696615a6150e206f88ff332` | `408` | MATCHED |
| `010` | `010_communication.sql` | `26846b04cfda41167f594c0b7ee33dcf1432a3e02c7290158ce9d32d4b0c5419` | `370` | MATCHED |
| `011` | `011_reports_views.sql` | `946f2bc2d65ee58455ff12c867568cac41b63bff94e82df6b07e003f7e1adc4e` | `410` | MATCHED |
| `012` | `012_attendance_module_control.sql` | `d3cba38e472f6b2eef36682863635095a617bda2282a261ef05018e514c1678c` | `404` | MATCHED |
| `013` | `013_platform_authentication.sql` | `a9d5cf2af4737cda5a36ce81a813f3c70e43c36e1a44a6807045649c42dea10e` | `388` | MATCHED |
| `014` | `014_academic_progression.sql` | `7ce234a4836588bb03f3b996e4884f3cd961a920f6b1ed2dab82bdf7a8dd262a` | `356` | MATCHED |
| `015` | `015_student_management_extensions.sql` | `8e100f61f18f21d5e7af45fa66e3be1bbb69bc4e84501e0ad5692b5fb5af9d9a` | `373` | MATCHED |
| `016` | `016_comprehensive_student_profile.sql` | `3a9c8802c2856c2dc172d4d4cd2fac48c1a16fd6ecabdbf509c928a69b4cc128` | `352` | MATCHED |
| `017` | `017_billing_and_fee_extensions.sql` | `c8ed3c1912ccc06cfc99a88206a0126055479b3fbfdce376938ec548bcef0165` | `463` | MATCHED |
| `018` | `018_school_settings_and_branding.sql` | `df22120da27a93235d353280ef458a1d509ef9d0e12f205e3ebfb20deb3dabd0` | `386` | MATCHED |
| `019` | `019_payment_and_financial_extensions.sql` | `b73c76bf9ddf35eb8f17e83c843acebdcb75710117bb202fae5f21b290eaa48f` | `379` | MATCHED |

- **Rollback `019` SHA-256:** `903fe1a6bf87f085188aa1f093b378b4db6c39eda822a9e7d0c94107cd64d50b` (unchanged).
- **`seed.sql` SHA-256:** `0c0d3c619f87386c644b1173690b6d9ba3a2054e8379a936270aefada7fcee81` (unchanged).

---

## 7. Existing Attendance Backend Health

Checked via strictly read-only HTTP `GET` before and after `erp_test_db` migrations (no attendance service restarts, no attendance DB modifications):

- **Endpoint:** `http://118.139.164.30:5000/api/health`
- **Status (Pre- & Post-Migration):** `200 OK`
- **Response Summary:** `{"status": "healthy", "service": "School Teacher Attendance System Backend API", "version": "1.0.0", "environment": "development", "success": true}`

---

## 8. Modified Files and Remaining Blockers

### Modified / Created Files (Workspace)

- [db_helpers.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_database/tests/db_helpers.py) — Online tunnel port `15432` support, protected DB denials, `erp_test_db` non-drop safeguard, VPS pool bounds, controlled `ERP_ONLINE_SCRATCH_DATABASE_URL` + `ERP_ALLOW_ONLINE_DESTRUCTIVE_TESTS=1` scratch lifecycle.
- [run_all_tests.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_database/tests/run_all_tests.py) — Uses `resolve_scratch_target()` to respect online admin-provisioned scratch gating.
- [conftest.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/tests/conftest.py) — Shares `db_helpers.py` safeguards, skips cleanly when online destructive scratch DB is unprovisioned, and caps online test pool sizes to `minconn=1, maxconn=2`.
- [test_online_db_safeguards.py](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/tests/test_online_db_safeguards.py) — Automated tests covering ports, protected/permanent DB rejection, online opt-in guard, pool limits, credential redaction, and live read-only `erp_test_db` privilege checks.
- [ONLINE_POSTGRESQL_VALIDATION_REPORT.md](file:///E:/school%20attendance%20app/school-attendance-system/erp_backend/docs/ONLINE_POSTGRESQL_VALIDATION_REPORT.md) — This validation report.

*(Temporary backups saved outside repository under `%LOCALAPPDATA%\Temp\erp_online_db_backups\` and `%LOCALAPPDATA%\Temp\configure_online_erp_postgres.py.bak_*`.)*

### Remaining Blockers / Pending Approvals

1. **Destructive Online Rollback Scratch DB Not Provisioned:** No separate `erp_test_scratch_*` database currently exists on the VPS (`DATABASES` only has `attendance_db`, `attendance_test_db`, `erp_db`, `erp_test_db`, `postgres`), so online rollback (`019` -> `001`) validation in PostgreSQL `16.15` was safely gated and not run against `erp_test_db`.
2. **Host-Level VPS CPU/RAM/Disk Telemetry Unverified via Unattended SSH:** Non-interactive SSH (`BatchMode=yes`) to `yogmath` returned `Permission denied (publickey,password)`; live host `nproc`, `free -m`, and `df -h` must be checked directly on the VPS by the administrator if needed.
3. **Advisory Cluster ACL Hardening on Attendance DBs:** `attendance_db` (`=Tc/yogmath`) and `attendance_test_db` (`NULL` ACL) still grant `CONNECT` to `PUBLIC`. Left untouched per policy; administrator should review revoking `PUBLIC` `CONNECT` on attendance DBs.
4. **Main Database & Financial Testing Hold:** `erp_db` remains intentionally uninitialized (`0` tables), and Step 9D.7H online financial testing remains stopped pending explicit approval.
