# IndicPro ERP Payment Method & Reference Policy (Step 9C)

> **Permanent Architecture Rule:** IndicPro ERP is a **fee collection and financial record management system**, not a payment processor. Payment modes classify funds **already received offline or externally** and confirmed manually by authorized staff.

---

## 1. Supported & Prohibited Payment Modes

| `payment_mode` | Step 9C Status | Reference Rules | Description / Operational Semantics |
| :--- | :---: | :--- | :--- |
| `CASH` | **Supported** | `instrument_ref` optional (`3..100` safe chars if provided) | Physical cash collected at counter and manually confirmed. |
| `UPI` | **Supported** | `instrument_ref` **required** (`4..100` safe chars) | Parent paid school's *external* UPI QR; cashier manually records UTR reference. |
| `BANK_TRANSFER` | **Supported** | `instrument_ref` **required** (`4..100` safe chars) | External bank transfer manually verified and recorded with reference. |
| `NEFT` | **Supported** | `instrument_ref` **required** (`4..100` safe chars) | Manual NEFT reference recording (`Migration 019`). |
| `RTGS` | **Supported** | `instrument_ref` **required** (`4..100` safe chars) | Manual RTGS reference recording (`Migration 019`). |
| `IMPS` | **Supported** | `instrument_ref` **required** (`4..100` safe chars) | Manual IMPS reference recording (`Migration 019`). |
| `CARD` | **Supported** | `instrument_ref` **required** (`4..100` safe chars); **rejects raw 13–19 digit card PAN** | Physical POS slip/RRN reference only (`SENSITIVE_PAYMENT_DATA_REJECTED` on PAN patterns). |
| `OTHER` | **Supported** | `instrument_ref` **required** (`4..100` safe chars) + `other_mode_description` (`<=120`, >=3 alnum chars) | Manually described external method stored in `payments.remarks` (`[Mode: ...]`). |
| `CHEQUE` | **Deferred (`400 PAYMENT_MODE_UNAVAILABLE`)** | Planned for Step 9F | Deferred to Step 9F (`PENDING` / clearance / bounce workflow). |
| `ONLINE_GATEWAY` | **Prohibited (`400 ONLINE_GATEWAY_PROHIBITED`)** | Rejected in service **and** DB (`trg_reject_new_online_gateway`) | New gateway payments blocked permanently; legacy history filters may still query pre-019 rows. |

---

## 2. Strictly Prohibited Sensitive Fields & Integrations

`payment_service.py` rejects top-level or nested keys matching `_FORBIDDEN_SENSITIVE_FIELDS` / `_SENSITIVE_KEY_TOKENS` with `400 SENSITIVE_PAYMENT_DATA_REJECTED`, including:
- Card data: `card_number`, `card_pan`, `pan`, `card_no`, `cvv`, `cvc`, `cvv2`, `card_expiry`, `expiry_month`, `expiry_year`.
- PIN/OTP/auth secrets: `pin`, `mpin`, `upi_pin`, `atm_pin`, `account_pin`, `otp`, `password`, `bank_password`, `netbanking_password`, `netbanking_pin`, `credentials`, `secret`, `secret_key`, `merchant_key`, `gateway_token`.
- **Prohibited Integrations:** Razorpay, PhonePe, Paytm, Cashfree, Stripe, UPI payment APIs, banking APIs, payment links, dynamic payment QR generation, webhooks, automatic payment verification/polling, and automatic refunds.
- **Unrelated Attendance QR:** `POST /api/qr/generate` (`backend/` on port `5000`) generates attendance tokens and stays untouched.

---

## 3. Optional Safe Metadata Fields & Confirmation Declaration

- `payer_name` (`<=120` chars, stripped, no control characters; defaults to student full name on receipt).
- `instrument_date` (`YYYY-MM-DD`, year `>= 2000` and `<= today + 1 day`; rejected otherwise with `INVALID_INSTRUMENT_DATE`).
- `bank_name` (`<=100` chars, clean text only).
- `remarks` (`<=500` chars, clean text only).
- `other_mode_description` (`<=120` chars, forbidden on non-`OTHER` modes with `400 DISALLOWED_FIELD`).
- **Explicit Manual Notice:** Confirmed records persist and emit `_MANUAL_VERIFICATION_DECLARATION` confirming entered transaction references do not imply automated bank/gateway verification.
