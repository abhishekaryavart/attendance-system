# Pre-Implementation Schema Audit & Migration 018 Proposal — School Settings, Centralized Branding & Photo Metadata

> **Date:** 2026-12-03  
> **Trigger:** Additional Project Owner Requirements (`School Settings`, `School Branding Assets`, `Report Customization Settings`, `Centralized School Branding Service`, `Student/Guardian Photo Metadata & Security`, `Subscription-Scope Access Rules`).  
> **Step 8/8H Verified Baseline (Preserved Intact):** `150` backend pytest PASS, `110` DB validation PASS (`0` FAIL, `0` SKIPPED, `5` historical `PENDING`), `17/17` live `127.0.0.1:5001` HTTP smoke PASS, `7,428/7,428` protected file SHA-256 checks PASS.  
> **Gate Status:** **PENDING EXPLICIT APPROVAL FOR ADDITIVE MIGRATION 018** (no `018_*.sql` file or backend code has been modified yet; Migrations `001`–`017` remain intact).

---

## 1. Inspected Existing Files & Architecture

- `erp_database/migrations/001_core.sql` (`school_registry`)
- `erp_database/migrations/003_files.sql` & `016_comprehensive_student_profile.sql` (`files` constraints & indexes)
- `erp_database/migrations/005_students.sql` (`students.photo_file_id` & `guardians.photo_file_id` via `016`)
- `erp_database/migrations/006_billing.sql` & `017_billing_and_fee_extensions.sql` (`fee_invoices` snapshot columns)
- `erp_database/migrations/012_attendance_module_control.sql` (`SCHOOL` & `FILES` as `SHARED` modules)
- `erp_backend/app/api/school_admin.py`, `app/repositories/school_registry_repository.py`, `app/services/school_sync_service.py`, `app/legacy/school_repository.py`
- `erp_backend/app/services/file_storage_service.py`, `app/services/entitlement_service.py`, `app/auth/permissions.py`

---

## 2. Exact Requirement-to-Schema Mapping & Identified Gaps

| Requirement Domain | Existing Inspected Schema / Service | Status | Exact Gap Requiring Approval |
| :--- | :--- | :---: | :--- |
| **1. Extended School Profile (`school_registry`)** | `001_core.sql`: `school_registry` only stores `id`, `school_code`, `school_name`, `status`, `approval_status`, `official_email`, `official_phone`, `city`, `state`, `is_test`, `legacy_updated_at`, `synced_at`. | **Gap** | Missing columns for statutory/profile fields (`udise_code`, `registration_no`, `affiliation_board`, `affiliation_no`, `establishment_year`, `tagline`, `principal_name`, `alternate_phone`, `website`) and full structured address (`address_line1`, `address_line2`, `village_locality`, `district`, `pincode`, `country`). `school_code` must stay permanent/read-only. |
| **2. Legacy Sync vs ERP Field Ownership** | `SchoolSyncService.update_legacy_fields()` currently overwrites `school_name`, `official_email`, `official_phone`, `city`, `state` from `attendance_db.schools` on every sync. | **Gap** | No ownership column tracks which shared columns were customized by ERP `TEACHER_ADMIN`; without `erp_overridden_fields JSONB`, legacy sync would overwrite School Admin changes to `school_name`, `official_email`, `official_phone`, `city`, or `state`. |
| **3. School Branding Assets (`LOGO`, Signatures, Stamp)** | `files` (`003` + `016`): `owner_entity_type` already allows `'SCHOOL'`; `category` only allows `'LOGO'` (`PHOTO`, `DOCUMENT`, `ID_PROOF`, `BIRTH_CERT`, `TC`, `PREVIOUS_MARKSHEET`, `ADDRESS_PROOF`, `RECEIPT_PDF`, `INVOICE_PDF`, `ADMIT_CARD_PDF`, `LOGO`, `OTHER`). | **Gap** | `chk_files_category` lacks dedicated restricted categories **`'PRINCIPAL_SIGNATURE'`**, **`'AUTHORIZED_SIGNATURE'`**, and **`'SCHOOL_STAMP'`**. No DB `BYTEA`/`BLOB`/Base64 will be stored (strictly `files` FKs + private disk storage). |
| **4. Student / Guardian / Asset Photo Metadata** | `005` (`students.photo_file_id`) & `016` (`guardians.photo_file_id`) reference `files(school_id, id)`. `files` stores ID, owner ref, `storage_key`, `mime_type`, `file_size_bytes`, `checksum_sha256`, `uploaded_by`, `is_deleted`, `created_at`. `Pillow` decodes `w, h` in `FileStorageService`. | **Partial Gap** | `files` lacks optional nullable `image_width INTEGER` and `image_height INTEGER` columns to persist verified pixel dimensions alongside size & SHA-256 checksum. Student & guardian `files` FKs and binary-free storage ALREADY conform cleanly and require **zero** duplicate tables. |
| **5. Report Customization & Branding Config** | Currently `InvoiceDocumentService` reads basic `school_registry` + `LOGO` from `files`. No table exists for report toggles, paper size/orientation, declarations, or asset slot pointers. | **Gap** | Missing per-school `school_branding_settings` (`UNIQUE (school_id)`) storing branding FKs (`logo_file_id`, `principal_signature_file_id`, `authorized_signature_file_id`, `stamp_file_id`), display toggles (`show_logo`, `show_udise_code`, `show_affiliation_details`, `show_contact_info`, `show_principal_signature`, `show_authorized_signature`, `show_school_stamp`), texts (`report_header_text`, `report_footer_text`, `receipt_declaration`, `authorized_signatory_designation`), `default_paper_size` (`A4`/`A5`), `default_orientation` (`PORTRAIT`/`LANDSCAPE`), and monotonic `branding_version INTEGER`. |
| **6. Historical Document Branding Immortality** | `fee_invoices` (`017`) already stores `calculation_policy_snapshot JSONB`, `previous_outstanding_snapshot`, and `items`, but stores no school branding snapshot at issuance. | **Gap** | `fee_invoices` lacks additive `branding_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb` so issued invoices preserve the exact school name/address/UDISE+/logo version active when issued despite later School Settings edits. |
| **7. RBAC & Attendance-Only Settings Access** | `permissions.py` has no `school:settings:*` or `school:branding:*` keys. `EntitlementService.assert_access()` currently rejects `SHARED` modules (`SCHOOL`, `FILES`) unless `domain_scope` is strictly `'ATTENDANCE'` OR `'ERP'` (not either valid subscription). | **Gap** | Need granular permissions separating ordinary logo/branding (`school:settings:read|write`, `school:branding:read|write`) from stricter signature/stamp operations (`school:signatories:read|manage`) NEVER exposed on general `/school/settings`; plus `"ANY"` (`ATTENDANCE` or `ERP`) `SHARED` module evaluation strictly on `/api/erp/school/settings/*` & branding file routes without unlocking ERP-only modules (`BILLING`, `STUDENTS`, `ADMISSION`). |

---

## 3. Proposed Additive Migration `018` (`018_school_settings_branding_and_photo_metadata.sql`)

All changes strictly extend existing tables (`school_registry`, `files`, `fee_invoices`) plus add one normalized 1:1 `school_branding_settings` configuration table (no duplicate school master or duplicate file registry).

### 3.1 Extend `school_registry` (`001_core.sql`)
- `udise_code VARCHAR(30)` (`CHECK (udise_code IS NULL OR BTRIM(udise_code) <> '')` — preserves leading zeros such as `"09150100102"`)
- `registration_no VARCHAR(80)`
- `affiliation_board VARCHAR(100)`
- `affiliation_no VARCHAR(80)`
- `establishment_year SMALLINT CHECK (establishment_year IS NULL OR establishment_year BETWEEN 1800 AND 2100)`
- `tagline VARCHAR(200)`
- `principal_name VARCHAR(120)`
- `alternate_phone VARCHAR(20)`
- `website VARCHAR(255)`
- `address_line1 VARCHAR(200)`, `address_line2 VARCHAR(200)`, `village_locality VARCHAR(120)`, `district VARCHAR(100)`, `pincode VARCHAR(20)`, `country VARCHAR(80)`
- `erp_overridden_fields JSONB NOT NULL DEFAULT '[]'::jsonb` (array of edited overlapping column names, e.g. `["school_name", "official_phone"]`)
- Add trigger preventing mutation of `school_code` from API updates unless explicitly authorized via legacy sync (`school_code` remains permanent/read-only in `/school/settings`).

### 3.2 Extend `files` (`003_files.sql` + `016`)
- Drop & recreate `chk_files_category` to add **`'PRINCIPAL_SIGNATURE'`**, **`'AUTHORIZED_SIGNATURE'`**, and **`'SCHOOL_STAMP'`** alongside all existing Step 3/7/8 categories.
- Add nullable `image_width INTEGER CHECK (image_width IS NULL OR image_width > 0)` and `image_height INTEGER CHECK (image_height IS NULL OR image_height > 0)`.

### 3.3 New 1:1 Table `school_branding_settings`
- `school_id UUID PRIMARY KEY REFERENCES school_registry(id) ON DELETE RESTRICT` (`CONSTRAINT uq_sbs_school_id UNIQUE (school_id)`).
- Private branding file references (composite FK `(school_id, *_file_id) REFERENCES files(school_id, id) ON DELETE SET NULL`):
  - `logo_file_id UUID`, `principal_signature_file_id UUID`, `authorized_signature_file_id UUID`, `stamp_file_id UUID`.
- Boolean presentation flags: `show_logo` (`TRUE`), `show_udise_code` (`TRUE`), `show_affiliation_details` (`TRUE`), `show_contact_info` (`TRUE`), `show_principal_signature` (`FALSE`), `show_authorized_signature` (`FALSE`), `show_school_stamp` (`FALSE`).
- Text & layout fields: `report_header_text VARCHAR(300)`, `report_footer_text VARCHAR(300)`, `receipt_declaration TEXT`, `authorized_signatory_designation VARCHAR(120)`, `default_paper_size VARCHAR(10) NOT NULL DEFAULT 'A4' CHECK (IN ('A4', 'A5'))`, `default_orientation VARCHAR(15) NOT NULL DEFAULT 'PORTRAIT' CHECK (IN ('PORTRAIT', 'LANDSCAPE'))`, `branding_version INTEGER NOT NULL DEFAULT 1 CHECK (branding_version >= 1)`.
- Metadata: `updated_by UUID`, `created_at TIMESTAMPTZ`, `updated_at TIMESTAMPTZ` + `trg_school_branding_settings_updated_at`.

### 3.4 Extend `fee_invoices` (`006_billing.sql` + `017`)
- `ADD COLUMN IF NOT EXISTS branding_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb`.
- Populate cleanly in `InvoiceService.execute_generation` from centralized `SchoolBrandingService` snapshot without altering existing Step 8 invoices or breaking `test_04_financial.py`.

### 3.5 Guarded Rollback (`018_school_settings_branding_and_photo_metadata_rollback.sql`)
- Follows Migration `014`–`017` policy: refuses rollback if `school_branding_settings`, populated `udise_code`/`erp_overridden_fields`, non-empty `fee_invoices.branding_snapshot`, or signature/stamp `files` rows exist unless `SET LOCAL erp.allow_destructive_018_rollback = 'YES'`.

---

## 4. Proposed API, Field Ownership & RBAC Design

### 4.1 Legacy Sync Ownership Matrix
| Column Group | Owner | Behaviour |
| :--- | :--- | :--- |
| `id`, `school_code`, `status`, `approval_status`, `is_test`, `legacy_updated_at`, `synced_at` | **Legacy Registry (`attendance_db`)** | Read-only in ERP School Settings; always synced via `SchoolSyncService`. |
| `school_name`, `official_email`, `official_phone`, `city`, `state` | **Shared with ERP Override Priority** | Synced from legacy **until** customized via `PATCH /api/erp/school/settings`, which adds the edited key to `erp_overridden_fields` so subsequent legacy syncs skip overwriting it. |
| `udise_code`, `registration_no`, `affiliation_*`, `establishment_year`, `tagline`, `principal_name`, `alternate_phone`, `website`, `address_line1..country`, `school_branding_settings.*` | **ERP Admin Exclusively** | Managed strictly by School Admin (`TEACHER_ADMIN`); never touched by legacy sync or legacy DB. |

### 4.2 Proposed Endpoints & RBAC Matrix
- `GET /api/erp/school/settings` & `PATCH /api/erp/school/settings` -> `school:settings:read` / `school:settings:write` (`TEACHER_ADMIN` read/write; `CASHIER`? Wait: keep `CASHIER` blocked on settings writes, optional read-only non-sensitive summary via centralized billing `document-data` service only; `TEACHER`, `QR_STAFF`, `QR_OPERATOR`, `SUPER_ADMIN` -> `403`).
- `POST /api/erp/school/settings/logo` & `DELETE /api/erp/school/settings/logo` -> `school:branding:write` (`TEACHER_ADMIN` only; logo image validation + EXIF strip + safe replacement cleanup).
- `GET /api/erp/school/settings/report-branding` & `PATCH /api/erp/school/settings/report-branding` -> `school:branding:read` / `school:branding:write` (`TEACHER_ADMIN` only; exposes only safe non-secret flags & logo ref — **never** exposes signature/stamp download URLs on general profile endpoints).
- Separate Strict Signature & Stamp Endpoints (`POST/GET/DELETE /api/erp/school/settings/branding-assets/<asset_type>` for `principal_signature`, `authorized_signature`, `school_stamp`):
  - Enforces stricter **`school:signatories:manage`** (`TEACHER_ADMIN` only; blocked `403` for `CASHIER`, `TEACHER`, `QR_STAFF`, `QR_OPERATOR`, `SUPER_ADMIN`), mandatory `erp_audit_logs` tracking on upload/replacement/deletion/download.
- **Subscription Gating:** Settings & logo/branding endpoints require `SCHOOL` (and `FILES` for binary assets) with `domain_scope="ANY"` (active `ATTENDANCE` **or** `ERP` subscription) while never granting access to ERP-only endpoints (`BILLING`, `STUDENTS`, `ADMISSION`) under an attendance-only subscription.
- **Centralized Branding Service (`SchoolBrandingService`):** Single source used by `InvoiceDocumentService` (`GET /api/erp/billing/invoices/<id>/document-data`) and all future Step 9–13 receipts, admit cards, report cards, TCs, and reports (snapshots captured on invoice issuance; live fallback only for legacy invoices with `'{}'::jsonb`).
