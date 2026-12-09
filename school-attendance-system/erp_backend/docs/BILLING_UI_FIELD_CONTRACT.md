# Step 8 Billing UI & Desktop Field Contract

> **Intended Consumer:** Future Desktop ERP UI & Local Print/PDF Renderer (`desktop_app/`, Step 13).  
> **Architecture Rule:** Desktop renders PDFs, Excel exports, and charts locally from these structured JSON contracts (`render_mode: "DESKTOP_CLIENT"`). All monetary fields are transmitted as fixed 2-decimal strings (`"NUMERIC(12,2)"`).

---

## 1. Fee Heads (`/api/erp/billing/fee-heads`)

| UI Field | API Field | Type / Constraint | Required | Notes |
| :--- | :--- | :--- | :---: | :--- |
| Head Code | `head_code` | String (`1..30`, upper-normalized) | Yes (create) | Unique per school |
| Display Name | `name` | String (`1..100`) | Yes | School-custom label |
| Category | `category` | Enum (`TUITION`, `ADMISSION`, `EXAM`, `COMPUTER`, `DEVELOPMENT`, `SPORTS`, `TRANSPORT`, `HOSTEL`, `LATE_FEE`, `LAB`, `LIBRARY`, `ANNUAL`, `OTHER`) | Yes | Controls reporting & `LATE_FEE` check |
| Frequency | `frequency` | Enum (`MONTHLY`, `QUARTERLY`, `HALF_YEARLY`, `ANNUAL`, `ONE_TIME`, `EXAM_SPECIFIC`, `CUSTOM`) | Yes | Drives canonical obligation keys |
| Optional Flag | `is_optional` | Boolean (`false` default) | No | Optional heads require explicit opt-in/selection |
| Active Flag | `is_active` | Boolean (`true` default) | No | Deactivating preserves historical invoices |

## 2. School Billing Policy (`GET/PUT /api/erp/billing/policy`)

| UI Setting | API Field | Allowed Values / Range | Must Be Set Explicitly |
| :--- | :--- | :--- | :---: |
| Mid-Session Policy | `mid_session_policy` | `FULL_PERIOD`, `NEXT_PERIOD`, `PRORATE_BY_DAYS` | Yes |
| Allow Discount Stacking | `allow_discount_stacking` | Boolean | Yes |
| Stacking Mode | `discount_stacking_mode` | `HIGHEST_ONLY`, `SEQUENTIAL_HEAD_FIRST`, `ADDITIVE_CAPPED` | Yes |
| Rounding Mode | `rounding_mode` | `HALF_UP`, `FLOOR`, `CEILING` | Yes |
| Compound Fines | `allow_fine_compounding` | Boolean (default `false`) | Explicit |
| Max Total Discount % | `max_total_discount_percent` | Decimal string `0.00`..`100.00` | Yes |
| Default Grace Days | `default_grace_days` | Integer `0..180` | Yes |

## 3. Versioned Fee Structures (`/api/erp/billing/fee-structures`)

- Lifecycle: `DRAFT` (editable via `PATCH`) -> `ACTIVE` (`/activate`, `{ "archive_overlapping": bool }`) -> `FINALIZED` (`/finalize`, permanently immutable) / `ARCHIVED` (`/archive`).
- New versions created via `POST /fee-structures/<id>/revisions`. Overlap without `archive_overlapping: true` returns `409 OVERLAPPING_ACTIVE_FEE_STRUCTURE`.

## 4. Two-Phase Invoice Preview & Generation Contract

| Stage | Endpoint | Request Keys | Key Safeguards |
| :--- | :--- | :--- | :--- |
| Preview (Single) | `POST /invoices/preview` | `student_id`, `academic_year_id`, `billing_period` / `billing_period_id`, `issue_date`, `due_date`, `selected_optional_head_ids`, `include_frequencies` | Zero DB invoice mutation; excludes `EXEMPT`, un-opted `TRANSPORT`/`HOSTEL`, pending concessions, billed `ONE_TIME` |
| Generate (Single) | `POST /invoices/generate` | `preview_id`, `preview_hash`, `idempotency_key` (optional), `notes` | Rejects expired (`409 EXPIRED_BILLING_PREVIEW`), changed state (`409 STALE_BILLING_PREVIEW`), dup key (`409 IDEMPOTENCY_CONFLICT`); `pdf_file_id` stays `null` |
| Preview (Bulk) | `POST /invoices/bulk-preview` | `academic_year_id`, `class_id`, `section_id`, `billing_period`, `issue_date`, `due_date`, `student_ids` | Admin-only (`CASHIER` -> `403`); bounded batch limit (`500`) |
| Generate (Bulk) | `POST /invoices/bulk-generate` | `preview_id`, `preview_hash`, `idempotency_key` | Atomic transaction across all candidates |

## 5. Desktop Invoice Document-Data Contract (`GET /invoices/<id>/document-data`)

| JSON Section | Fields | Snapshot vs Live | Security / Privacy Guarantee |
| :--- | :--- | :--- | :--- |
| `document_metadata` | `render_mode="DESKTOP_CLIENT"`, `authoritative_source="ERP_BACKEND"`, `currency="INR"`, `currency_symbol="₹"`, `pdf_file_id`, `presentation_copy_notice` | Metadata | Explicitly states local PDFs are non-tamper-proof presentation copies |
| `school` | `school_id`, `school_code`, `school_name`, `tagline`, `udise_code`, `registration_no`, `affiliation_board`, `affiliation_no`, `establishment_year`, `principal_name`, `address` (`address_line1`..`country`, `display`), `official_email`, `official_phone`, `alternate_phone`, `website`, `branding` (`branding_version`, `logo_file_id`, `logo_checksum_sha256`, `logo_download_url`, `logo`, `show_*`, `report_header_text`, `report_footer_text`, `receipt_declaration`, `authorized_signatory_designation`, `default_paper_size`, `default_orientation`, `has_*`), `snapshot_source` (`INVOICE_FROZEN_SNAPSHOT` or fallback) | **Frozen Snapshot** (`fee_invoices.branding_snapshot`) | School-scoped; requires `BILLING` + `PDF_INVOICE`; historical invoices preserve original school profile/logo even after settings updates; omits private signatory file IDs/URLs |
| `student` | `student_id`, `student_code`, `admission_no`, `student_name`, `class_name`, `section_name` | Student profile | Zero PHI (`blood_group`, allergies, medical) and zero PEN/APAAR |
| `academic_session` | `academic_year_id`, `year_code`, `year_name`, `start_date`, `end_date` | Session | Supports custom non-April schedules |
| `invoice` | `invoice_no`, `billing_period`, `issue_date`, `due_date`, `status`, `is_immutable_snapshot=true`, `original_subtotal_amount`, `total_discount_amount`, `fine_amount`, `final_total_amount`, `paid_amount`, `adjusted_amount`, `invoice_balance_due`, `previous_outstanding_snapshot`, `items[]`, `approved_concessions[]` | **Immutable** | Monetary values formatted strictly as fixed 2dp Decimal strings |
| `current_account_summary` | `is_live_balance=true`, `as_of_utc`, `current_session_demand`, `total_collected`, `current_session_outstanding`, `previous_sessions_outstanding`, `total_account_outstanding`, `advance_credit`, `net_account_balance` | **Live** | Distinguishes point-in-time invoice balance from current student dues |
