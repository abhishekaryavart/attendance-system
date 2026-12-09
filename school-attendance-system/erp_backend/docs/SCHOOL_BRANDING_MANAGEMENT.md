# School Branding Management (`erp_db.school_branding_settings`)

## Overview
`SchoolBrandingService` provides a single centralized source of truth for school identity, logo metadata, contact & affiliation details, and report/document layout preferences across Billing (`document-data`), Student/Admission reporting, and future modules (receipts, ID cards, mark sheets, admit cards).

## Schema (`school_branding_settings`)
- Primary key: `school_id` (`REFERENCES school_registry(id) ON DELETE RESTRICT`).
- Private image file pointers (`files` FKs only — **zero BYTEA/BLOB columns in PostgreSQL**):
  - `logo_file_id` (`category = 'LOGO'`)
  - `principal_signature_file_id` (`category = 'PRINCIPAL_SIGNATURE'`)
  - `authorized_signature_file_id` (`category = 'AUTHORIZED_SIGNATURE'`)
  - `stamp_file_id` (`category = 'SCHOOL_STAMP'`)
- Database trigger `erp_validate_school_branding_files` guarantees each linked file belongs to the same `school_id`, has `owner_entity_type = 'SCHOOL'`, is not soft-deleted (`is_deleted = FALSE`), and matches its exact expected category.
- Layout & display flags: `show_logo`, `show_udise_code`, `show_affiliation_details`, `show_contact_info`, `show_principal_signature`, `show_authorized_signature`, `show_school_stamp`, `report_header_text`, `report_footer_text`, `receipt_declaration`, `authorized_signatory_designation`, `default_paper_size` (`A4` | `A5`), `default_orientation` (`PORTRAIT` | `LANDSCAPE`), `branding_version`.

## API Endpoints (`/api/erp/school/settings/...`)
- `GET /report-branding` (`school:branding:read`) & `PATCH /report-branding` (`school:branding:write`): manages report display toggles, header/footer text, receipt declaration, signatory designation, and default page format (`branding_version` increments monotonically).
- `POST /logo`, `DELETE /logo` (`school:branding:write` + `FILES` `ANY`), `GET /logo/download` (`school:branding:read` + `FILES` `ANY`): manages the school's private logo with quality-preserving Pillow validation and transparent PNG support.
- `GET/POST/DELETE /branding-assets/<asset_type>` and `GET /branding-assets/<asset_type>/download` (`asset_type` in `principal-signature`, `authorized-signature`, `school-stamp`): strictly guarded by `school:signatories:manage` (`TEACHER_ADMIN` only).

## Signatory Asset Separation
General settings (`GET /api/erp/school/settings`), report branding (`GET /report-branding`), and billing invoice `document-data` payloads return only boolean presence flags (`has_principal_signature`, `has_authorized_signature`, `has_school_stamp`) and display booleans (`show_*`). Signatory file IDs and private download URLs are omitted from general responses and blocked unless the caller possesses `school:signatories:manage`.

## Billing Historical Snapshot Immutability & Asset Retention
- `fee_invoices.branding_snapshot` stores a frozen JSONB snapshot captured at invoice creation (`InvoiceService.execute_generation` and `LateFeeService.apply_late_fee`).
- Trigger `erp_protect_invoice_branding_snapshot` prevents modifying a populated snapshot once an invoice leaves `DRAFT` (`ISSUED_INVOICE_BRANDING_IMMUTABLE`).
- When a school replaces or deletes a logo that is referenced by any historical invoice (`_is_branding_asset_referenced_in_history`), the historical file record (`is_deleted = FALSE`) and physical disk file in `ERP_STORAGE_ROOT` are **retained** so historical invoices continue retrieving their original logo (`200 OK`), while unreferenced draft uploads are cleaned up cleanly.
- Pre-Migration-018 invoices without an original branding snapshot (`branding_snapshot = {}`) are explicitly marked with `has_historical_branding_snapshot = false` and `snapshot_source = "MISSING_HISTORICAL_SNAPSHOT"` without retroactively fabricating live logos or branding.
