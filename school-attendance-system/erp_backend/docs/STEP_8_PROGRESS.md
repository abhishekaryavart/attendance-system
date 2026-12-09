# Step 8 & Step 8H Implementation Progress Tracker (`erp_backend`)

> **Started:** 2026-12-03  
> **Backups:** `step8_backup_20261203_201042` (`159` files) & `step8i_backup_20261203_222020` (`243` files); `7,428` protected files verified in `step8_protected_hashes_before.json`.  
> **Status:** **STEP 8, STEP 8H & STEP 8I FINAL SECURITY VERIFICATION COMPLETE — ACCEPTED AT LOCAL DEVELOPMENT LEVEL** (`157` backend pytest PASS, `116` DB PASS / `5` historical PENDING, `8/8` Step 8I live `127.0.0.1:5001` HTTP smoke groups PASS + `17/17` prior Step 8H HTTP smoke PASS; **STOPPED BEFORE STEP 9**).

---

## Checkpoints Overview

### Checkpoint 8A — Schema Audit, Migration 017 & Readiness (`COMPLETED`)
- Approved additive [017_billing_and_fee_extensions.sql](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/migrations/017_billing_and_fee_extensions.sql), guarded rollback [017_billing_and_fee_extensions_rollback.sql](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/rollbacks/017_billing_and_fee_extensions_rollback.sql), [test_11_migration_017.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/tests/test_11_migration_017.py), and readiness checks (`17` migrations).

### Checkpoints 8B–8G — Fee Configuration, Assignments, Concessions, Billing, Late Fees & Reports (`COMPLETED`)
- Implemented `billing_math.py`, `fee_config_repository.py`, `fee_configuration_service.py`, `student_fee_repository.py`, `concession_assignment_service.py`, `invoice_repository.py`, `invoice_service.py`, `late_fee_service.py`, `billing_report_service.py`, `api/billing.py`, and Step 8 RBAC permissions.

### Checkpoint 8H — Architecture Correction, PDF Dependency Removal & Final Acceptance (`COMPLETED`)
- Enforced **Lightweight Server (`1 CPU / 2 GB RAM / 40 GB Disk`) + Feature-Rich Desktop Client** owner policy:
  - Removed `invoice_pdf_service.py`, `fpdf2==2.9.0`, `fonttools==4.69.1`, and `app/assets/fonts/DejaVuSans*.ttf` from server.
  - Replaced server PDF endpoints with **`GET /api/erp/billing/invoices/<invoice_id>/document-data`** backed by `InvoiceDocumentService` (`invoice_document_service.py`) enforcing `BILLING`, `BILLING.PDF_INVOICE`, `billing:invoices:pdf`, tenant isolation, exact Decimal precision, PHI/PEN/APAAR exclusion, and zero server-side PDF creation.
- Recovered & decomposed billing test suite into `12` targeted tests in [test_step8_billing_and_fees.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/tests/test_step8_billing_and_fees.py) (all `12/12` PASS; full suite `150/150` PASS).
- Completed live HTTP smoke test (`17/17` PASS), DB suite (`110` PASS, `0` FAIL, `0` SKIPPED, `5` PENDING), permanent resource policy & Step 8 implementation docs (`STEP_8_IMPLEMENTATION_REPORT.md`).

### Checkpoint 8I — Migration 018, School Settings, Centralized Branding, Legacy Sync Ownership & Private Asset Separation (`COMPLETED`)
- Created additive [018_school_settings_and_branding.sql](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/migrations/018_school_settings_and_branding.sql), guarded [018_school_settings_and_branding_rollback.sql](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/rollbacks/018_school_settings_and_branding_rollback.sql), and [test_12_migration_018.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/tests/test_12_migration_018.py) (`116` PASS, `0` FAIL, `0` SKIPPED, `5` historical PENDING).
- Implemented `SchoolBrandingRepository`, `SchoolBrandingService`, `SchoolSettingsService`, `SHARED` `"ANY"` entitlement scope for `SCHOOL`/`FILES`, `school:*` permissions (`TEACHER_ADMIN` only), `erp_overridden_fields` legacy-sync preservation + read-only `reset-legacy`, logo/signatory/photo Pillow dimension tracking (`image_width`/`image_height`, zero DB blobs), signatory asset separation (`school:signatories:manage`), and immutable `fee_invoices.branding_snapshot` integration with `InvoiceService`, `LateFeeService`, and `InvoiceDocumentService`.
- Verified `155/155` backend pytest PASS (`test_legacy_sync.py` + `test_step8i_school_settings_and_branding.py` included) and live `127.0.0.1:5001` HTTP smoke (`7/7` check groups PASS); see [STEP_8I_FINAL_ACCEPTANCE_REPORT.md](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/docs/STEP_8I_FINAL_ACCEPTANCE_REPORT.md).

### Checkpoint 8I-Sec1 & 8I-Sec2 — Interrupted Sync Recovery & Permanent Identity Quarantine (`COMPLETED`)
- Inspected interrupted modifications in `school_sync_service.py`, `school_registry_repository.py`, `staff_sync_service.py`, and `staff_registry_repository.py` against `step8i_backup_20261203_222020`.
- Completed permanent identity quarantine (`SCHOOL_CODE_MISMATCH_QUARANTINED`, `STAFF_CODE_MISMATCH_QUARANTINED`, `STAFF_SOURCE_TABLE_MISMATCH_QUARANTINED` with `MANUAL_REVIEW_REQUIRED`), `FOR UPDATE` row locking on live staff sync, and verified `5/5` targeted `test_legacy_sync.py` PASS (including concurrent multi-threaded sync & DB trigger `IMMUTABLE_SCHOOL_CODE` verification).

### Checkpoint 8I-Sec3 through 8I-Sec6 — Historical Asset Retention, Restricted Assets, `domain_scope="ANY"` Hardening & Final Regression (`COMPLETED`)
- Retained historically referenced school logos physically on disk and active in `files` across logo replacements & deletions (`_is_branding_asset_referenced_in_history`), marked pre-018 invoices as `MISSING_HISTORICAL_SNAPSHOT` without fabricating live branding, restricted Cashier `/files/<id>/download` access strictly to active/invoice-referenced school logos, and confined `domain_scope="ANY"` inside `EntitlementService.assert_access` exclusively to `SCHOOL` and `FILES` while preserving `SUBSCRIPTION_GRACE_READ_ONLY` and `GRACE_LOCKED`.
- Completed [SCHOOL_SETTINGS_UI_FIELD_CONTRACT.md](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/docs/SCHOOL_SETTINGS_UI_FIELD_CONTRACT.md), [STEP_8I_DB_VALIDATION_REPORT.md](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/STEP_8I_DB_VALIDATION_REPORT.md), and [STEP_8I_FINAL_ACCEPTANCE_REPORT.md](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/docs/STEP_8I_FINAL_ACCEPTANCE_REPORT.md).
- Final observed verification: `157/157` backend pytest PASS (`179.28s`), `116` DB PASS / `5` historical PENDING, `8/8` live HTTP `127.0.0.1:5001` smoke check groups PASS, `7,428/7,428` protected hashes matched (`0` missing/mismatched), `0` scratch DBs/roles/storage/PDF/font leftovers, and `0` diffs on frozen migrations `001`–`018`.
