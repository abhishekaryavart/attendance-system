# Step 8I School Settings, Branding & Signatory UI Field Contract

> **Intended Consumer:** Future Unified Desktop Application (`desktop_app/`, Step 13).  
> **Architecture Rule:** Desktop renders all PDFs, Excel exports, ID cards, receipts, and print previews locally from these authenticated, school-scoped JSON contracts and private binary download routes. PostgreSQL stores metadata and foreign-key pointers only (zero `BYTEA`/`BLOB` binary payloads).

---

## 1. School Profile Settings (`GET / PATCH /api/erp/school/settings`)

- **Permissions:** `school:settings:read` (`GET`), `school:settings:write` (`PATCH`) — `TEACHER_ADMIN` only (`403` for `CASHIER`, `TEACHER`, `QR_STAFF`, `QR_OPERATOR`, `SUPER_ADMIN`).
- **Shared Entitlement:** `SCHOOL` (`domain_scope="ANY"` — accessible under active `ATTENDANCE` **or** `ERP` subscription; respects `SUBSCRIPTION_GRACE_READ_ONLY` and `GRACE_LOCKED`).

| UI Label | API Field | Type / Constraint | Mutability | Legacy Ownership |
| :--- | :--- | :--- | :---: | :--- |
| School UUID | `school_id` | UUID string | Read-only | Permanent primary identity |
| Permanent School Code | `school_code` | `VARCHAR(40)` | **Read-only (`400` if sent)** | Permanent (`IMMUTABLE_SCHOOL_CODE`; mismatches quarantined as `SCHOOL_CODE_MISMATCH_QUARANTINED`) |
| Registry Status | `status`, `approval_status` | `ACTIVE\|INACTIVE...`, `APPROVED...` | **Read-only (`400` if sent)** | Legacy/platform governed |
| School Name | `school_name` | Non-empty string (`1..200`) | Editable | Tracks in `erp_overridden_fields` |
| UDISE+ Code | `udise_code` | Exact 11-digit string (`^[0-9]{11}$`) or `null` | Editable | ERP-owned; **must be sent as string** preserving leading zeros |
| Registration No. | `registration_no` | String (`<= 80`/`100`) or `null` | Editable | ERP-owned |
| Affiliation Board | `affiliation_board` | String (`<= 100`) or `null` | Editable | ERP-owned |
| Affiliation No. | `affiliation_no` | String (`<= 80`/`100`) or `null` | Editable | ERP-owned |
| Establishment Year | `establishment_year` | Integer (`1800..2100`) or `null` | Editable | ERP-owned |
| School Tagline | `tagline` | String (`<= 200`/`250`) or `null` | Editable | ERP-owned |
| Principal Name | `principal_name` | String (`<= 120`/`150`) or `null` | Editable | ERP-owned |
| Official Phone | `official_phone` | Phone string (`6..20` chars) or `null` | Editable | Tracks in `erp_overridden_fields` |
| Alternate Phone | `alternate_phone` | Phone string (`6..20` chars) or `null` | Editable | ERP-owned |
| Official Email | `official_email` | Email string (`<= 255`) or `null` | Editable | Tracks in `erp_overridden_fields` |
| Website | `website` | `http://` or `https://` URL (`<= 255`) or `null` | Editable | ERP-owned |
| Address Line 1 | `address_line1` | String (`<= 200`) or `null` | Editable | ERP-owned |
| Address Line 2 | `address_line2` | String (`<= 200`) or `null` | Editable | ERP-owned |
| Village / Locality | `village_locality` | String (`<= 120`) or `null` | Editable | ERP-owned |
| City | `city` | String (`<= 100`) or `null` | Editable | Tracks in `erp_overridden_fields` |
| District | `district` | String (`<= 100`) or `null` | Editable | ERP-owned |
| State | `state` | String (`<= 100`) or `null` | Editable | Tracks in `erp_overridden_fields` |
| Postal Pincode | `pincode` | Alphanumeric/digits (`4..20`) or `null` | Editable | ERP-owned |
| Country | `country` | String (`<= 80`/`100`) or `null` | Editable | ERP-owned |
| Formatted Address | `address_display` | Computed comma-joined string or `null` | Read-only | Computed |
| Overridden Legacy Fields | `erp_overridden_fields` | Array of strings (`<= 5` allowlisted keys) | **Read-only (`400` if sent)** | Cleared via `POST /api/erp/school/settings/reset-legacy` |

### Reset Overridden Fields (`POST /api/erp/school/settings/reset-legacy`)
- **Request JSON:** `{ "fields": ["school_name", "official_email", "official_phone", "city", "state"] }` (optional `fields`; defaults to all allowlisted fields).
- **Guarantee:** Queries read-only `LEGACY_DB_READONLY_URL`; returns `503 LEGACY_DB_UNCONFIGURED` / `LEGACY_DB_UNAVAILABLE` or `404 LEGACY_SCHOOL_NOT_FOUND` rather than fabricating reset values.

---

## 2. Report & Document Branding (`GET / PATCH /api/erp/school/settings/report-branding`)

- **Permissions:** `school:branding:read` (`GET`), `school:branding:write` (`PATCH`) — `TEACHER_ADMIN` only.
- **Monotonic Version:** `branding.branding_version` increments on every preference or branding asset change.

| UI Control | API Field | Type / Allowed Values | Default |
| :--- | :--- | :--- | :---: |
| Show School Logo | `show_logo` | Boolean | `true` |
| Show UDISE+ Code | `show_udise_code` | Boolean | `true` |
| Show Affiliation Details | `show_affiliation_details` | Boolean | `true` |
| Show Contact Info | `show_contact_info` | Boolean | `true` |
| Show Principal Signature | `show_principal_signature` | Boolean | `false` |
| Show Authorized Signature | `show_authorized_signature` | Boolean | `false` |
| Show School Stamp | `show_school_stamp` | Boolean | `false` |
| Report Header Text | `report_header_text` | String (`<= 300`) or `null` | `null` |
| Report Footer Text | `report_footer_text` | String (`<= 300`) or `null` | `null` |
| Receipt Declaration | `receipt_declaration` | String (`<= 1000`) or `null` | `null` |
| Signatory Designation | `authorized_signatory_designation` | String (`<= 120`) or `null` | `null` |
| Default Paper Size | `default_paper_size` | `'A4'` \| `'A5'` | `'A4'` |
| Default Orientation | `default_orientation` | `'PORTRAIT'` \| `'LANDSCAPE'` | `'PORTRAIT'` |
| Signatory Presence Flags | `has_principal_signature`, `has_authorized_signature`, `has_school_stamp` | Read-only booleans | `false` |

> **Privacy & Separation Rule:** General `/settings`, `/report-branding`, and `/billing/invoices/<id>/document-data` responses **never** include `signatory_assets`, signature `file_id`s, or signature/stamp download URLs.

---

## 3. Private Branding & Signatory Asset Endpoints

| Asset | Endpoints | Permissions & Entitlements | Upload Policy & Historical Retention |
| :--- | :--- | :--- | :--- |
| **School Logo** (`LOGO`) | `POST / DELETE /api/erp/school/settings/logo`, `GET .../logo/download`, `GET /api/erp/files/<logo_id>/download` | Admin: `school:branding:write\|read` + `SCHOOL`/`FILES` (`ANY`). Cashier (`GET /files/<id>/download` only): `billing:invoices:pdf` + `BILLING.PDF_INVOICE` + `FILES` (`ERP`), **restricted strictly to active or invoice-referenced logos**. | Raster `PNG`/`JPEG`/`WEBP` `<= 2 MB`, max `1600x1600`, preserves PNG alpha, strips EXIF, stores `image_width`/`image_height`. Superseded/deleted logos referenced by historical invoices are **physically retained on disk** so historical invoices continue retrieving their original logo. |
| **Signatories & Stamp** (`principal-signature`, `authorized-signature`, `school-stamp`) | `GET / POST / DELETE /api/erp/school/settings/branding-assets/<asset_type>`, `GET .../download` | `school:signatories:manage` (`TEACHER_ADMIN` ONLY; `403` for `CASHIER` & all other roles) + `SCHOOL`/`FILES` (`ANY`). | Raster `PNG`/`JPEG`/`WEBP` `<= 2 MB`, max `1200x1200`, preserves PNG alpha, strips EXIF, audited in `erp_audit_logs`. |

---

## 4. Invoice Document-Data Historical Branding Contract (`GET /api/erp/billing/invoices/<id>/document-data`)

- **Issued With Migration `018+` Snapshot:**
  - `school.has_historical_branding_snapshot = true`
  - `school.snapshot_source = "INVOICE_FROZEN_SNAPSHOT"`
  - `school.branding.logo_file_id` and `logo_download_url` remain permanently immutable (`ISSUED_INVOICE_BRANDING_IMMUTABLE` DB trigger) and physically retrievable even after later school profile or logo replacements.
- **Pre-Migration `018` Historical Invoices (`branding_snapshot = {}`):**
  - `school.has_historical_branding_snapshot = false`
  - `school.snapshot_source = "MISSING_HISTORICAL_SNAPSHOT"`
  - `school.branding.historical_branding_available = false`, `logo_file_id = null`, `logo_download_url = null` — missing historical branding is explicitly identified and **never retroactively fabricated** from live settings.
