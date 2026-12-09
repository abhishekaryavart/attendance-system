# Legacy Registry Synchronization Guide (`sync_legacy.py`)

`erp_backend` synchronizes school and staff identities from the legacy `attendance_db` (`LEGACY_DB_READONLY_URL`) into `erp_db` (`ERP_DATABASE_URL`) using a strictly **read-only**, explicit CLI workflow.

---

## 1. Field Ownership Rules

### `schools` -> `school_registry`

- **Legacy-owned (synced):** `id`, `school_code`, `school_name`, `status`, `approval_status`, `official_email`, `official_phone`, `city`, `state`, `legacy_updated_at`, `synced_at`.
- **ERP-owned (never overwritten on update):** `is_test` (set on insert from `ERP_CONFIRMED_TEST_SCHOOL_CODES`, preserved on update), plus all ERP configuration tables (`school_modules`, `school_features`, `school_subscriptions`, `id_counters`, etc.).

### `teachers` & `admin_users` -> `staff_registry`

- **Synced:** `id`, `school_id`, `staff_code`, `source_table`, `full_name`, `role`, `department`, `designation`, `status`, `legacy_updated_at`, `synced_at`.
- **Skipped:** Platform-level `SUPER_ADMIN` / `super_admin` accounts (`school_id IS NULL` or `SUPER_ADMIN` role).
- **NEVER Copied:** `password_hash`, `admin_users.email`, `face_embedding` / biometric data, face images, QR secrets, `attendance` records, session tokens.

---

## 2. Test School Classification Policy

- Configured strictly via `ERP_CONFIRMED_TEST_SCHOOL_CODES` (comma-separated exact `school_code` values).
- **No prefix inference:** Schools starting with `ES` that are not in the explicit confirmed list are treated as `is_test = FALSE`.
- Missing source records are reported in `missing_from_source` and **never hard-deleted**.
- Disabled ERP access is **never silently reactivated** during synchronization.

---

## 3. CLI Commands

```powershell
# Evaluate sync without writing to erp_db (genuinely non-mutating)
.\erp_backend\.venv\Scripts\python.exe erp_backend\scripts\sync_legacy.py --dry-run

# Sync schools only
.\erp_backend\.venv\Scripts\python.exe erp_backend\scripts\sync_legacy.py --schools

# Sync staff only (rejects staff whose school_id is missing from school_registry)
.\erp_backend\.venv\Scripts\python.exe erp_backend\scripts\sync_legacy.py --staff

# Sync schools first, then staff inside one atomic transaction
.\erp_backend\.venv\Scripts\python.exe erp_backend\scripts\sync_legacy.py --all
```

---

## 4. Production Read-Only Database Role Setup (Reference Only)

Before enabling production synchronization, create a dedicated `SELECT`-only PostgreSQL role on the legacy database (never use a superuser or owner):

```sql
CREATE ROLE erp_sync_readonly WITH LOGIN PASSWORD '<strong-password>' NOSUPERUSER NOCREATEDB NOCREATEROLE;
GRANT CONNECT ON DATABASE attendance_db TO erp_sync_readonly;
GRANT USAGE ON SCHEMA public TO erp_sync_readonly;
GRANT SELECT ON public.schools, public.teachers, public.admin_users TO erp_sync_readonly;
```

