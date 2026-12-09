# Step 8I Final Acceptance Report — School Settings, Centralized Branding, Identity Quarantine & Private Asset Security

> **Scope:** Step 8I (`Migration 018` + Final Security & Integrity Verification on `erp_database/` and `erp_backend/`)  
> **Status:** **COMPLETE & VERIFIED AT LOCAL DEVELOPMENT LEVEL (STOPPED BEFORE STEP 9)**  
> **Backups Verified:** `step8i_backup_20261203_222020` (`185` backend files + `58` database files = `243` files) and `step8_backup_20261203_201042` (`159` files).  
> **Protected Baseline:** `7,428 / 7,428` SHA-256 hashes verified (`0` missing, `0` mismatched); finalized migrations & rollbacks `001`–`018` unmodified (`0` diffs on `001`–`017`).

---

## 1. Recovery of Interrupted Modifications

Inspected the four files modified immediately prior to the model quota interruption against `step8i_backup_20261203_222020`:
- [school_registry_repository.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/repositories/school_registry_repository.py): `update_legacy_fields` removed `school_code` mutation and removed `erp.allow_legacy_school_code_sync`, ensuring `erp_validate_school_registry_018()` unconditionally blocks `school_code` renames (`IMMUTABLE_SCHOOL_CODE`).
- [school_sync_service.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/school_sync_service.py): Quarantines any `existing.school_code != raw_code` mismatch (`SCHOOL_CODE_MISMATCH_QUARANTINED`, `action: MANUAL_REVIEW_REQUIRED`) without renaming the school or misreporting it in `missing_from_source`.
- [staff_registry_repository.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/repositories/staff_registry_repository.py) & [staff_sync_service.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/staff_sync_service.py): Completed with `FOR UPDATE` locking on live sync (`list_all(cur, for_update=not dry_run)`), immutable `staff_code` & `source_table` in `update_legacy_fields`, and explicit quarantine of both `STAFF_CODE_MISMATCH_QUARANTINED` and `STAFF_SOURCE_TABLE_MISMATCH_QUARANTINED` across `TEACHER_ADMIN`, `TEACHER`, `QR_STAFF`, and `QR_OPERATOR`.

---

## 2. Focused Security & Integrity Verification Results

### A. Permanent School & Staff Identity Protection
- **Verified Permanent Identifiers:** `school_registry.school_code` (`IMMUTABLE_SCHOOL_CODE` trigger + sync quarantine), `staff_registry.staff_code` & `source_table` (Teacher ID, Staff ID, QR Staff ID quarantined on mismatch), `students.student_code` & `admission_no` (`erp_protect_student_identifiers` trigger), `erp_users.user_code` (Cashier code never updated in [erp_user_repository.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/repositories/erp_user_repository.py)), and historical `fee_invoices.invoice_no` / `admission_applications.application_no` (write-once at `INSERT`).
- **Legitimate Profile Sync & Idempotency:** Verified in [test_legacy_sync.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/tests/test_legacy_sync.py) (`5/5` PASS) that editable legacy fields (`status`, `approval_status`, `department`, `designation`, non-overridden school contact fields) synchronize cleanly, `erp_overridden_fields` remain protected, repeated runs report `unchanged`, and 3-thread concurrent `LegacySyncService` execution is safely serialized by `LEGACY_SYNC_ADVISORY_LOCK_ID`.

### B. Historical Branding Asset Retention & Snapshot Immutability
- **Physical Retention of Referenced Branding Files:** Updated [school_settings_service.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/school_settings_service.py) (`_is_branding_asset_referenced_in_history`) so replacing or deleting a school logo referenced by any `fee_invoices.branding_snapshot` retains both the active metadata row (`is_deleted = FALSE`) and the physical image file in `ERP_STORAGE_ROOT` (`retained_for_history = true`), while unreferenced mistake uploads are still soft-deleted and unlinked.
- **End-to-End Verification ([test_step8i_school_settings_and_branding.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/tests/test_step8i_school_settings_and_branding.py) & [http_smoke_step8i.py](file:///C:/Users/abhis/.gemini/antigravity/brain/33e8b08a-9edc-47c1-a906-d9dda8e6f58a/scratch/http_smoke_step8i.py)):**
  - Issued Invoice A with Logo A -> replaced Logo A with Logo B -> issued Invoice B with Logo B -> deleted current active logo (`DELETE /api/erp/school/settings/logo`).
  - Confirmed physical file existence on disk and `200 OK` byte-for-byte SHA-256 retrieval of Logo A via Invoice A's `logo_download_url` and Logo B via Invoice B's `logo_download_url` for both `TEACHER_ADMIN` and `CASHIER`.
  - Confirmed `erp_protect_invoice_branding_snapshot()` rejects direct SQL mutation of issued invoice snapshots (`ISSUED_INVOICE_BRANDING_IMMUTABLE`).
  - Confirmed [invoice_document_service.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/invoice_document_service.py) explicitly marks pre-Migration-018 invoices (`branding_snapshot = {}`) with `has_historical_branding_snapshot = false`, `snapshot_source = "MISSING_HISTORICAL_SNAPSHOT"`, and `logo_file_id = null` without fabricating historical branding.

### C. Restricted Asset Authorization
- Verified in [students.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/api/students.py) (`download_private_file`) and [school_admin.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/api/school_admin.py):
  - `CASHIER` is denied (`403`) on student photos, guardian photos, unrelated `SCHOOL` files (`category = 'OTHER'`), orphan unreferenced `LOGO` files, and restricted `PRINCIPAL_SIGNATURE`, `AUTHORIZED_SIGNATURE`, and `SCHOOL_STAMP` assets.
  - `CASHIER` (`billing:invoices:pdf` + `BILLING.PDF_INVOICE` + `FILES` `ERP`) can download strictly the school's active or invoice-referenced `LOGO` only.
  - Cross-school asset retrieval returns `404`.
  - General `/api/erp/school/settings`, `/report-branding`, and `/document-data` responses omit `signatory_assets`, signature `file_id`s, and signature/stamp download URLs.

### D. Shared Entitlement Safety (`domain_scope="ANY"`)
- Audited all `domain_scope="ANY"` usages across the repository: confined strictly to [school_admin.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/api/school_admin.py) (`/api/erp/school/settings*`), [students.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/api/students.py) (`SCHOOL` branding categories `LOGO` / `PRINCIPAL_SIGNATURE` / `AUTHORIZED_SIGNATURE` / `SCHOOL_STAMP` only), and [entitlement_service.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/entitlement_service.py).
- Hardened `EntitlementService.assert_access` so passing `domain_scope="ANY"` for any module other than `SCHOOL` or `FILES` (including `REPORTS`, `BILLING`, `STUDENTS`, `ADMISSION`, `STAFF`) raises `ValidationError`.
- Verified Attendance-only schools remain `403` on `BILLING`, `STUDENTS`, `ADMISSION`, and non-branding `SCHOOL` files, and verified `SUBSCRIPTION_GRACE_READ_ONLY` (`GET` `200`, `PATCH` `403`) and `GRACE_LOCKED` (`403`) are preserved.

---

## 3. Permanent Architecture & Final Test Matrix

- **Lightweight Server (`1 CPU / 2 GB RAM / 40 GB Disk`):** `fpdf2`, `reportlab`, and `fonttools` absent from `requirements.txt`; `0` `.pdf` and `0` `.ttf` files under `erp_backend/`; `0` `BYTEA` columns in PostgreSQL; desktop client (`Step 13`) handles local PDF/Excel rendering via authenticated APIs only (`desktop_app/` untouched).

| Verification Suite | Command | Observed Result |
| :--- | :--- | :--- |
| **Targeted Sync Identity Suite** | `C:\Python314\python.exe -m pytest erp_backend\tests\test_legacy_sync.py -q` | **`5 passed`** (`0 failed`) |
| **Targeted Step 8I Security Suite** | `C:\Python314\python.exe -m pytest erp_backend\tests\test_step8i_school_settings_and_branding.py -q` | **`5 passed`** (`0 failed`) |
| **Full Backend Pytest Suite** | `C:\Python314\python.exe -m pytest erp_backend\tests -q` | **`157 passed` in `179.28s`** (`0 failed`, `0 skipped`, `0 warnings`) |
| **Full Database Validation Suite** | `C:\Python314\python.exe erp_database\tests\run_all_tests.py` | **`116 PASS`**, `0 FAIL`, `0 SKIPPED`, `5` historical `PENDING` (`DROPPED=True`) |
| **Live HTTP Smoke (`127.0.0.1:5001`)** | `C:\Python314\python.exe ...\scratch\http_smoke_step8i.py` | **`8/8` check groups PASS** (`SMOKE_OK: true`; port `5001` freed) |
| **Protected File & Cleanup Audit** | `C:\Python314\python.exe ...\scratch\verify_step8_integrity.py` | **`7,428 / 7,428` matched** (`0` missing/mismatched, `0` scratch DBs/roles/storage/PDF/font leftovers) |

---

## 4. Documentation & Remaining Boundaries

- Verified and completed [SCHOOL_SETTINGS_UI_FIELD_CONTRACT.md](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/docs/SCHOOL_SETTINGS_UI_FIELD_CONTRACT.md), [STEP_8I_DB_VALIDATION_REPORT.md](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/STEP_8I_DB_VALIDATION_REPORT.md), [SCHOOL_SETTINGS_MANAGEMENT.md](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/docs/SCHOOL_SETTINGS_MANAGEMENT.md), [SCHOOL_BRANDING_MANAGEMENT.md](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/docs/SCHOOL_BRANDING_MANAGEMENT.md), [PRIVATE_FILE_STORAGE_POLICY.md](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/docs/PRIVATE_FILE_STORAGE_POLICY.md), and [STEP_8_PROGRESS.md](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/docs/STEP_8_PROGRESS.md).
- **Remaining Deferred Scope:** Step 9 (Payments, Receipts, Refunds, Advance Utilization), Step 13 (Desktop ERP UI & client-side PDF/Excel bundling), `5` historical DB `PENDING` items tracked in [PENDING_BACKEND_CHECKS.md](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/docs/PENDING_BACKEND_CHECKS.md), and production `LEGACY_DB_READONLY_URL` deployment provisioning.
