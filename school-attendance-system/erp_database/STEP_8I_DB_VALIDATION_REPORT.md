# Step 8I Database Validation Report — Migration 018 (`erp_db`)

> **Date:** 2026-12-03  
> **Scope:** Additive Migration `018` ([018_school_settings_and_branding.sql](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/migrations/018_school_settings_and_branding.sql)), guarded rollback ([018_school_settings_and_branding_rollback.sql](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/rollbacks/018_school_settings_and_branding_rollback.sql)), and [test_12_migration_018.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/tests/test_12_migration_018.py).  
> **Frozen Prior Migrations:** `001`–`017` and their rollbacks were **not** modified.  
> **Result:** **`116 PASS`, `0 FAIL`, `0 SKIPPED`, `5` tracked historical `PENDING`** (`DROPPED=True`).

---

## 1. Validated Migration 018 Schema Extensions

1. **Extended `school_registry` (`16` additive columns + constraints + trigger):**
   - Added `udise_code VARCHAR(11)` (`chk_sr_udise_code`: `^[0-9]{11}$`, leading zeros preserved as string), `registration_no`, `affiliation_board`, `affiliation_no`, `establishment_year SMALLINT` (`chk_sr_est_year`: `1800..2100`), `tagline`, `principal_name`, `alternate_phone`, `website` (`chk_sr_website`: `^https?://...`), `address_line1`, `address_line2`, `village_locality`, `district`, `pincode`, `country`, and `erp_overridden_fields JSONB NOT NULL DEFAULT '[]'::jsonb` (`chk_sr_overridden_is_array`).
   - Trigger `erp_validate_school_registry_018()`:
     - Blocks direct modification of permanent `school_code` (`IMMUTABLE_SCHOOL_CODE`). Note: backend legacy synchronization (`SchoolRegistryRepository.update_legacy_fields` & `SchoolSyncService`) never sets `erp.allow_legacy_school_code_sync` and instead quarantines any legacy code mismatch (`SCHOOL_CODE_MISMATCH_QUARANTINED`) for manual review.
     - Restricts `erp_overridden_fields` elements strictly to `('school_name', 'official_email', 'official_phone', 'city', 'state')` (`INVALID_ERP_OVERRIDDEN_FIELD`).

2. **Extended `files` (`chk_files_category` & raster dimensions):**
   - Added branding categories `'LOGO'`, `'PRINCIPAL_SIGNATURE'`, `'AUTHORIZED_SIGNATURE'`, and `'SCHOOL_STAMP'`.
   - Added nullable positive `image_width INTEGER` and `image_height INTEGER`.
   - Verified **zero** `BYTEA` / binary image columns across `files`, `students`, `school_registry`, and `school_branding_settings`.

3. **Centralized `school_branding_settings` (`1:1` per school):**
   - Composite tenant-safe FKs `(school_id, logo_file_id)`, `(school_id, principal_signature_file_id)`, `(school_id, authorized_signature_file_id)`, and `(school_id, stamp_file_id)` -> `files(school_id, id) ON DELETE SET NULL`.
   - Display toggles (`show_logo`, `show_udise_code`, `show_affiliation_details`, `show_contact_info`, `show_principal_signature`, `show_authorized_signature`, `show_school_stamp`), text fields (`report_header_text`, `report_footer_text`, `receipt_declaration`, `authorized_signatory_designation`), page format (`default_paper_size` in `'A4'|'A5'`, `default_orientation` in `'PORTRAIT'|'LANDSCAPE'`), and monotonic `branding_version`.
   - Trigger `erp_validate_school_branding_files()` enforces active (`is_deleted = FALSE`), same-school, `owner_entity_type = 'SCHOOL'`, and exact category matching per slot (`INVALID_BRANDING_ASSET`).

4. **Historical Invoice Snapshot (`fee_invoices.branding_snapshot`):**
   - Added `branding_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb`.
   - Trigger `erp_protect_invoice_branding_snapshot()` blocks mutating a populated `branding_snapshot` once `fee_invoices.status <> 'DRAFT'` (`ISSUED_INVOICE_BRANDING_IMMUTABLE`).

---

## 2. Database Suite Check Breakdown (`test_12_migration_018.py` + Full Suite)

- `fresh_install_018_schema_objects`: Verified all `16` new `school_registry` columns, `2` `files` dimension columns, `school_branding_settings`, and `fee_invoices.branding_snapshot` (`PASS`).
- `school_registry_constraints_and_ownership`: Verified 11-digit leading-zero `udise_code` (`'09150100102'`), short UDISE rejection, `IMMUTABLE_SCHOOL_CODE` trigger rejection, and `INVALID_ERP_OVERRIDDEN_FIELD` trigger rejection (`PASS`).
- `branding_assets_and_invoice_snapshot_immutability`: Verified slot/category enforcement (`INVALID_BRANDING_ASSET`), cross-school FK protection, dimension storage, and `ISSUED_INVOICE_BRANDING_IMMUTABLE` trigger rejection (`PASS`).
- `upgrade_017_to_018_and_guarded_rollback`: Verified clean upgrade from `001`–`017` -> `018`, populated rollback refusal (`Rollback 018 blocked`), authorized rollback under `SET LOCAL erp.allow_destructive_018_rollback = 'YES'`, and clean reapply (`PASS`).
- Full `erp_database/tests/run_all_tests.py` lifecycle (`001`–`018` apply, `seed.sql`, reverse rollback `018`->`001`, reapply, tenant isolation, financial precision, concurrency): **`116 PASS`, `0 FAIL`, `0 SKIPPED`, `5` historical `PENDING`**.
