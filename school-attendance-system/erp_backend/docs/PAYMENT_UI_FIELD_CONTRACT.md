# Step 9C Payment UI & Desktop Field Contract

> **Intended Consumer:** Future Desktop ERP Application (`desktop_app/` -> `dist/AttendanceSystem.exe`, **Step 13**).  
> **Scope Notice:** **Do NOT implement desktop UI in Step 9C.** Receipt PDF rendering executes **desktop-side only** in Step 13 (`GET /api/erp/payments/receipts/<receipt_id>/document-data` comes in **Step 9E**); server sends strict JSON with fixed 2-decimal string amounts (`"NUMERIC(12,2)"`).  
> **Permanent Rule:** Manual payment recording only — zero gateway buttons, payment links, dynamic payment QR generation, or auto bank verification.

---

## 1. Student Selection & Outstanding Dues Loading

| Screen Flow | Backend Endpoint | Request / Params | Consumed JSON Fields |
| :--- | :--- | :--- | :--- |
| Student Search | `GET /api/erp/students?search=...` | `?search=...&status=ACTIVE&limit=50` | `id`, `student_code`, `admission_no`, `full_name`, `class_name`, `section_name` (minimal fields; never expects medical PHI or PEN/APAAR) |
| Load Outstanding Dues | `GET /api/erp/payments/students/<student_id>/outstanding` | Path `student_id`, `?limit=50&offset=0` | `student`, `summary.total_outstanding`, `summary.current_session_outstanding`, `summary.previous_session_outstanding`, `invoices[]`, `pagination.has_more` |

- **Current vs Previous Session Display:** Show separate badges/totals for `current_session_outstanding` vs `previous_session_outstanding`, using `invoice.is_previous_session`, `invoice.academic_year_code`, `invoice.due_date`, `invoice.is_overdue`, and `invoice.remaining_amount`.

---

## 2. Invoice Allocation & Manual Payment Method Entry

| UI Control | API Field | Client Type / Rule | Notes |
| :--- | :--- | :--- | :--- |
| Invoice Checkbox + Amount | `allocations[]` | `[{"invoice_id": uuid, "amount": "123.45"}]` | Allow full (`remaining_amount`) or partial (`0.01 <= amount <= remaining_amount`) entry; **disable** `DRAFT`/`VOID`/`PAID`; **never** auto-apply without user visibility; send exact string formatted to 2 decimal places (`<= 100` lines). |
| Total Payment Amount | `total_amount` | String `"NUMERIC(12,2)"` | Must exactly match sum of selected `allocations[].amount` (`ALLOCATION_TOTAL_MISMATCH` otherwise). |
| Payment Mode Selector | `payment_mode` | `CASH`, `UPI`, `BANK_TRANSFER`, `NEFT`, `RTGS`, `IMPS`, `CARD`, `OTHER` | Do **not** offer `ONLINE_GATEWAY`; keep `CHEQUE` disabled/hidden until Step 9F (`PAYMENT_MODE_UNAVAILABLE`). |
| Transaction / UTR / Slip Ref | `instrument_ref` | String (`4..100` safe chars; optional `3..100` for `CASH`) | **Required** for `UPI`, `BANK_TRANSFER`, `NEFT`, `RTGS`, `IMPS`, `CARD`, `OTHER`. **Never collect full card PAN (13–19 digits), CVV, PIN, OTP, or banking passwords.** |
| Other Mode Label | `other_mode_description` | String (`<=120`, >=3 alnum chars) | Shown & required **only** when `payment_mode == "OTHER"`; omit (`null`) for all other modes. |
| Optional Reference Metadata | `payer_name`, `instrument_date`, `bank_name`, `remarks` | Strings / ISO `YYYY-MM-DD` (`>= 2000`, `<= today+1d`) | Strip empty whitespace or omit unset fields instead of sending empty strings `""`. |

---

## 3. Two-Phase Preview, Expiration, Confirmation & Idempotency Retry Contract

| Step | Endpoint | UI Behavior & Mandatory Safeguards |
| :--- | :--- | :--- |
| **1. Preview** | `POST /api/erp/payments/preview` | Display `projection_notice` (`balances_are_estimates: true`), projected invoice statuses, `academic_session_attribution.is_mixed_session` notice (`NULL` session on payment header if mixed), and `manual_confirmation.notice`. Store `preview_id`, `preview_hash`, and `expires_at` (`preview_ttl_seconds=900`). |
| **2. Manual Gate** | Local UI Confirmation Modal | Render explicit confirmation checkbox/dialog stating funds were physically/externally verified by staff (`confirmed_received: true`). |
| **3. Generate Idempotency Key** | Client-side UUIDv4 (`idempotency_key`) | Generate **once** per confirmation click for a given `(preview_id, preview_hash)` and retain it in memory/retry state until a definitive HTTP `201`, `200`, or non-retryable `4xx` response is received. |
| **4. Confirm** | `POST /api/erp/payments` | Send `{ preview_id, preview_hash, idempotency_key, confirmed_received: true }`. **Mandatory Retry Rule:** On network timeout, socket drop, HTTP `502`/`503`/`504`, or uncertain response, the client **MUST retry using the exact same `idempotency_key`, `preview_id`, and `preview_hash`**. Never create a new preview or new `idempotency_key` merely because the response was lost! |
| **5. Stale / Expired Preview** | `409 PREVIEW_EXPIRED` / `409 STALE_PAYMENT_PREVIEW` | Clear old preview, reload `GET /students/<id>/outstanding`, notify user that dues changed or preview expired, and require a fresh preview + manual confirmation. |

---

## 4. Success Display, History Filters & Permission Controls

- **Confirmation Success State (`201 Created` or `200` Replay):** Prominently display `payment_no` (`{SCHOOL_CODE}-PAY-000001`), `receipt_no` (`{SCHOOL_CODE}-RCP-000001`), `confirmed_at`, `total_received_amount`, `updated_invoices[]`, `updated_student_outstanding`, `manual_verification_notice`, and `idempotent_replay` badge if `true` (noting `replay_note`: returned balances reflect original commit time). *Receipt PDF generation/reprint will connect in Step 9E/13 using `PDF_RECEIPT` entitlement.*
- **Payment History & Filters (`GET /api/erp/payments`, `/<id>`, `/<id>/allocations`, `/students/<id>/history`):**
  - Search controls: `payment_no`, `receipt_no`, `student_code`, `admission_no`, `payment_mode`, `status` (`payment_status`), `academic_year_id`, `from_date`, `to_date`. Always combine substring search inputs with date/session filters for responsiveness.
  - Display `original_amounts` separately from `current_financial_state` (`net_settled_amount`, `refunded_amount`, `reversal_reason`).
- **Permission & Role Controls (Fail-Closed UI Gating; Backend Remains Authoritative):**
  - `TEACHER_ADMIN`: All views + `cashier_id` filter (`history_scope: "SCHOOL_WIDE"`).
  - `CASHIER`: Outstanding, preview, confirm, and own payment history only (`scope: "OWN_COLLECTIONS_ONLY"`; hide `cashier_id` filter because server rejects it with `403 INSUFFICIENT_PERMISSION`; do **not** show void/refund/adjustment buttons).
  - `TEACHER`, `QR_STAFF`, `QR_OPERATOR`, `SUPER_ADMIN`: Hide payment module navigation entirely.
  - **Entitlement & Grace States:** Disable Write/Preview/Confirm controls cleanly when subscription state is `GRACE_READ_ONLY` or `BLOCK_BILLING` while allowing history reads; hide module if `PAYMENTS` module is disabled (`403 MODULE_DISABLED`) or subscription `LOCKED`/`EXPIRED`.
- **Error Envelope Handling:** Parse `{ success: false, error: { code, message }, request_id }`; surface `error.message` and display `request_id` in support details on `409`/`403`/`404`/`500`.
