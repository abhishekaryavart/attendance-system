# School Settings Management (`erp_db.school_registry`)

## Overview
IndicPro ERP provides centralized school profile management for each school's `TEACHER_ADMIN` (School Admin) while preserving strict tenant isolation and safe bidirectional boundaries with the legacy attendance registry (`attendance_db.schools`).

## Database Extensions (Migration `018`)
Additive nullable columns on `erp_db.school_registry`:
- `udise_code VARCHAR(11)` — stored strictly as a string preserving leading zeros (`CHECK (udise_code ~ '^[0-9]{11}$')`).
- `registration_no VARCHAR(100)`
- `affiliation_board VARCHAR(100)`
- `affiliation_no VARCHAR(100)`
- `establishment_year SMALLINT` (`1800..2100`)
- `tagline VARCHAR(250)`
- `principal_name VARCHAR(150)`
- `alternate_phone VARCHAR(20)`
- `website VARCHAR(255)` (`CHECK (website ~ '^https?://')`)
- `address_line1 VARCHAR(200)`, `address_line2 VARCHAR(200)`, `village_locality VARCHAR(120)`, `district VARCHAR(100)`, `pincode VARCHAR(20)`, `country VARCHAR(100)`
- `erp_overridden_fields JSONB NOT NULL DEFAULT '[]'::jsonb`

### Trigger & Sync Identity Protection (`erp_validate_school_registry_018`)
- Blocks updates to permanent `school_code` (`IMMUTABLE_SCHOOL_CODE`). Neither `SchoolSettingsService` nor `SchoolRegistryRepository.update_legacy_fields` ever mutates `school_code`; if `SchoolSyncService` detects a legacy `school_code` mismatch for an existing school UUID, it quarantines the record (`SCHOOL_CODE_MISMATCH_QUARANTINED`, `MANUAL_REVIEW_REQUIRED`) without renaming the school. Similarly, `StaffSyncService` quarantines `staff_code` and `source_table` mismatches (`STAFF_CODE_MISMATCH_QUARANTINED`, `STAFF_SOURCE_TABLE_MISMATCH_QUARANTINED`).
- Validates that `erp_overridden_fields` is a JSON array containing only allowlisted legacy-overridable fields (`school_name`, `official_email`, `official_phone`, `city`, `state`).

## Field Ownership & Legacy Synchronization Rules
1. **Immutable / Legacy- or Platform-Governed Columns** (rejected with `400 IMMUTABLE_FIELD_REJECTED` on `PATCH /api/erp/school/settings`):
   - `school_code`, `status`, `approval_status`, `is_test`, `legacy_updated_at`, `erp_overridden_fields`.
2. **Legacy-Overridable Shared Fields** (`school_name`, `official_email`, `official_phone`, `city`, `state`):
   - Initialized from legacy synchronization.
   - Updating any of these in ERP adds its key to `erp_overridden_fields` and records `before`/`after` values in `erp_audit_logs`.
   - Subsequent `SchoolSyncService.sync_records` / `SchoolRegistryRepository.update_legacy_fields` runs skip columns present in `erp_overridden_fields` so ERP customizations are never silently overwritten.
3. **ERP-Only Profile Columns**:
   - `udise_code`, `registration_no`, `affiliation_board`, `affiliation_no`, `establishment_year`, `tagline`, `principal_name`, `alternate_phone`, `website`, `address_line1`, `address_line2`, `village_locality`, `district`, `pincode`, `country`.

## Legacy Reset (`POST /api/erp/school/settings/reset-legacy`)
- Reads authoritative values strictly from the configured read-only legacy database (`LEGACY_DB_READONLY_URL` via `LegacyDatabaseManager` and `LegacySchoolRepository.fetch_school_by_id`).
- Never fabricates fallback defaults if the legacy database is unconfigured (`503 LEGACY_DB_UNCONFIGURED`) or unavailable (`503 LEGACY_DB_UNAVAILABLE`).
- Clears requested fields from `erp_overridden_fields` and logs `SCHOOL_SETTINGS_RESET_TO_LEGACY` in `erp_audit_logs`.

## Access Control & Shared Entitlements
- Permissions (`TEACHER_ADMIN` only): `school:settings:read`, `school:settings:write`.
- Shared Module Entitlement: `SCHOOL` checked with `domain_scope="ANY"` — active `ATTENDANCE` **or** active `ERP` subscription grants access to centralized school settings without unlocking ERP-only modules (`STUDENTS`, `ADMISSION`, `BILLING`).
