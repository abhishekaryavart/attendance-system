# Permanent Project Rules — Multi-School ERP Upgrade

These rules are mandatory for Step 2D and all future implementation stages.

---

## 1. Project Context

- This is an incremental upgrade of the existing **IndicPro School Attendance System** into a comprehensive modular Multi-School ERP System.
- This is an existing production application, **NOT** a greenfield project.

---

## 2. Existing Application Preservation

- Do not rebuild the existing attendance application from scratch.
- Do not redesign any existing UI screen.
- Preserve existing layouts, dashboards, themes, colours, fonts, buttons, components, and workflows.
- Preserve existing QR Attendance and Face Attendance functionality.
- Preserve existing login screens and attendance management functionality.
- Do not replace the existing frontend framework.
- Future ERP screens must follow the existing application's design system.
- Extend existing navigation only when necessary and after approval.
- The final desktop application must remain a single unified EXE.

---

## 3. Backend and Database Architecture

- Existing attendance backend must remain unchanged.
- Existing production attendance database must remain unchanged.
- Create a separate ERP backend in future implementation stages.
- Existing attendance backend uses port `5000`.
- New ERP backend will use port `5001`.
- New ERP database (`erp_db`) will be separate from `attendance_db`.
- Preserve the existing `DATABASE_URL` configuration.
- Use `ERP_DATABASE_URL` for the new ERP backend.
- Use `LEGACY_DB_READONLY_URL` for authorized legacy synchronization.
- Legacy database access must be strictly **read-only**.
- Never perform `INSERT`, `UPDATE`, `DELETE`, or schema modifications against the legacy database.

---

## 4. Client Application Security

- Desktop and mobile applications must communicate exclusively through authenticated backend APIs.
- Direct database connectivity from desktop or mobile applications is strictly prohibited.
- Never include PostgreSQL drivers, database credentials, connection URLs, SQL queries, or database service-role keys in client applications.
- All business logic, database operations, authorization, and school-level access validation must remain on the backend.

---

## 5. Confirmed Test Data (`is_test`)

- The school records matching `ES*-1002` through `ES*-1008` have been confirmed by the project owner as fake/test schools.
- During future legacy registry synchronization:
  - Mark these confirmed records as `is_test = TRUE`.
  - Maintain an explicit configurable list of confirmed test schools.
  - Do not delete or modify these records in the legacy database.
  - Do not classify other schools as test schools without confirmation.
  - Exclude test schools from production business reports by default.

---

## 6. Desktop Application Build and Packaging Rules

- The existing desktop application source directory is `desktop_app/`.
- The executable output directory is `dist/`, located at the project root, outside `desktop_app/`.
- Preserve the existing build and packaging configuration.
- The final unified application executable must be generated at `dist/AttendanceSystem.exe`.
- Do not create a separate ERP executable.
- Integrate all ERP modules into the existing desktop application.
- Do not overwrite the existing working executable without approval.
- Never package database credentials, database drivers, connection strings, or backend secrets into the executable.
- All client-server communication must use authenticated backend APIs.
- Do not rebuild the executable until the relevant implementation and regression testing are completed.

---

## 7. Attendance Module Control & Independent Subscription Scopes (Migration 012)

- `STAFF_ATTENDANCE` is the unified parent module for Teacher & Staff Attendance (`ATTENDANCE` subscription scope) with 6 child features: `DYNAMIC_QR_ATTENDANCE`, `FACE_RECOGNITION_ATTENDANCE`, `ATTENDANCE_HISTORY`, `ATTENDANCE_REPORTS`, `ATTENDANCE_EXPORT`, and `ATTENDANCE_SETTINGS`.
- Legacy split modules `QR_ATTENDANCE` and `FACE_ATTENDANCE` are deprecated (`is_active = FALSE`, rows retained for audit/FK integrity).
- `STUDENT_ATTENDANCE` remains a separate ERP module (`ERP` subscription scope).
- `is_core = TRUE` is catalog metadata only and must never prevent an authorized Super Admin from disabling a module for a specific school.
- `school_subscriptions` enforces independent `ATTENDANCE` and `ERP` live subscription scopes (`uq_school_active_subscription_scope`); an expired `ERP` subscription must not disable a separately entitled `ATTENDANCE` system.

---

## 8. Configurable Class Progression & Historical Class Teacher Assignments (Migration 014)

- `classes.next_class_id` and `classes.is_terminal` store explicit per-school promotion targets; promotion targets must never be inferred from `classes.name`, codes, or `numeric_order + 1`, and non-terminal unconfigured classes must never be auto-treated as terminal.
- Circular class progression (self-reference or multi-node cycles), inactive/foreign targets, terminal classes with `next_class_id`, and deactivating referenced target classes are rejected at both service and database trigger (`erp_validate_class_progression()`) layers.
- `class_teacher_assignments` is the authoritative academic-session-scoped historical record per `(school_id, academic_year_id, section_id)`; `sections.class_teacher_id` is preserved only as a compatibility projection synced for the active current session without silently fabricating historical/ambiguous assignments.
- Closed `academic_years` sessions are immutable (`SESSION_CLOSED`), and `014_academic_progression_rollback.sql` refuses destructive rollback if progression configuration or assignment history is populated.

---

## 9. Comprehensive Student Profile, Medical Isolation & Case-Insensitive Roll Numbers (Migrations 015–016)

- Restricted medical/emergency PHI resides exclusively in `student_medical_profiles` (never in `students`, general list endpoints, CSV/XLSX bulk exports, or audit log values); `blood_group` (`A+..UNKNOWN`, nullable) lives strictly once on `students`/`admission_applications`.
- Restricted government identifiers (`pen_number`, `apaar_id`) store raw strings preserving leading zeros (`VARCHAR(30)`), enforce school-scoped partial uniqueness on `students`, return masked previews (`*_masked`) only in authorized detail responses, and require dedicated `students:identifiers:read`/`manage` permissions for unmasked access.
- Dual `current_address` and `permanent_address` columns remain independent after initial write-time copying via `same_as_current_address`.
- `student_enrollments` enforces trimmed case-insensitive roll uniqueness (`LOWER(BTRIM(roll_no))`) via `uq_enrollments_section_roll_no_ci` and `uq_enrollments_class_roll_no_ci`.
- Migrations `001`–`015` and their rollbacks remain frozen; Step 7I rollback (`016_comprehensive_student_profile_rollback.sql`) is blocked when populated unless `erp.allow_destructive_016_rollback = 'YES'`.

---

## 10. Lightweight Server + Feature-Rich Desktop Policy & Billing Architecture (Migration 017 / Step 8H)

- **Server Resource Discipline (`1 CPU`, `2 GB RAM`, `40 GB Storage`):** The ERP backend (`erp_backend/`) must retain authoritative authentication, RBAC, entitlement enforcement, database operations, and exact `Decimal` (`NUMERIC(12,2)`) financial calculations while **prohibiting** server-side PDF/report rendering, charting libraries, presentation TTF font bundles (`fpdf2`, `fonttools`, `reportlab`, `weasyprint`, `matplotlib`, etc.), temporary presentation files, or auto-generated invoice PDFs.
- **Desktop Client Offloading (`desktop_app/` -> `dist/AttendanceSystem.exe`):** All safely offloadable PDF generation, Excel export formatting, rich report layout, charts, and print previews execute inside the unified desktop application using authenticated, school-scoped JSON endpoints such as `GET /api/erp/billing/invoices/<invoice_id>/document-data` and `GET /api/erp/billing/reports/<report_name>`. Client-generated PDFs are strictly **presentation copies** of authoritative backend records and are not inherently tamper-proof.
- **Billing & Fee Integrity (Migration `017`):** Explicit school billing policies (`school_billing_policies`), revisioned structures (`fee_structure_sets` with immutable `FINALIZED`/`ARCHIVED` versions), explicit student assignments (`student_fee_assignments` — never auto-charging `transport_required`/`hostel_required`), verification-gated concessions (`student_fee_discounts`), two-phase stale/expiry-guarded invoice preview & execution, single-table duplicate charge protection (`uq_fii_active_obligation`, `uq_fii_active_one_time_head`), optional nullable `fee_invoices.pdf_file_id`, append-only `student_fee_ledger` (`amount > 0`), and non-mutating supplementary late fee invoices (`invoice_late_fee_applications`). See `erp_backend/docs/DEPENDENCY_AND_RESOURCE_POLICY.md`.

---

## 11. School Settings, Centralized Branding, Legacy Sync Ownership & Private Asset Separation (Migration 018 / Step 8I)

- **Legacy Sync vs ERP Customization (`school_registry` & `staff_registry`):** Permanent identifiers (`school_code`, `staff_code`, `student_code`, `admission_no`, `user_code`, `invoice_no`) are never silently renamed. Trigger `erp_validate_school_registry_018` blocks `school_code` edits (`IMMUTABLE_SCHOOL_CODE`), and `SchoolSyncService` / `StaffSyncService` quarantine any conflicting legacy `school_code`, `staff_code`, or `source_table` mapping (`SCHOOL_CODE_MISMATCH_QUARANTINED`, `STAFF_CODE_MISMATCH_QUARANTINED`, `STAFF_SOURCE_TABLE_MISMATCH_QUARANTINED`) for manual review. Shared fields (`school_name`, `official_email`, `official_phone`, `city`, `state`) track admin customization in `erp_overridden_fields` so subsequent legacy syncs preserve ERP edits, while `POST /api/erp/school/settings/reset-legacy` reads real read-only legacy data (`LEGACY_DB_READONLY_URL`) without ever fabricating dummy reset values.
- **UDISE+ Text Preservation:** `udise_code` is strictly validated and persisted as an 11-digit text string (`^[0-9]{11}$`) preserving leading zeros.
- **Centralized Branding & Zero Database Blobs (`school_branding_settings` & `files`):** All logos, signatures, stamps, and student photos live strictly in `ERP_STORAGE_ROOT` referenced by `files` metadata rows (`image_width`, `image_height`; zero `BYTEA`/`BLOB`/base64 columns in PostgreSQL).
- **Strict Signatory Separation & Shared Entitlements:** `PRINCIPAL_SIGNATURE`, `AUTHORIZED_SIGNATURE`, and `SCHOOL_STAMP` require dedicated `school:signatories:manage` permission (`TEACHER_ADMIN` only) and are never leaked in general settings or billing responses. `SCHOOL` and `FILES` (`SHARED` modules) support `domain_scope="ANY"` on `/api/erp/school/settings/*` so Attendance-only schools can manage school settings & branding without unlocking ERP-only modules.
- **Immutable Invoice Branding Snapshot (`fee_invoices.branding_snapshot`):** Captures school profile & non-signatory branding at invoice issuance (`erp_protect_invoice_branding_snapshot`) so subsequent profile or logo edits never alter historical invoices.





---

## 12. Permanent Rule — Manual Payment Recording Only (Step 9+)

IndicPro School ERP is a **fee collection and financial record management system**, not a payment processing platform.

### Payment Workflow

| Mode | What Happens | IndicPro Role |
| :--- | :--- | :--- |
| **CASH** | Parent pays cash directly to school. | Authorized cashier records received amount; backend validates, records transaction, issues receipt. |
| **UPI / QR** | Parent pays via school's *external* QR code entirely outside IndicPro. | Cashier manually confirms school has received the funds, enters amount + UTR reference. Backend records authorized manual entry; receipt issued. |
| **BANK_TRANSFER / CHEQUE / NEFT / RTGS / IMPS / CARD / OTHER** | Optional manual recording modes only. | No integration with any bank, card network, or payment processor. Cashier records mode, reference, and amount after manual verification. |

### Strictly Prohibited

The following must **never** be implemented in `erp_backend/`, `desktop_app/`, or `mobile_app/`:

- Payment gateways (Razorpay, PhonePe, Paytm, Cashfree, Stripe, or any equivalent).
- UPI payment APIs, banking APIs, or merchant APIs.
- Dynamic payment QR generation (attendance QR functionality is completely separate and must remain unchanged).
- Payment links, automated checkout, payment webhooks.
- Automatic payment verification, automatic payment status polling, automatic bank reconciliation.
- Automatic online refunds.
- Payment gateway SDKs or merchant API credentials.

### Existing Attendance QR — Not a Payment QR

`POST /api/qr/generate` (attendance backend, `port 5000`) generates rotating attendance tokens. This is **unrelated** to payment recording and must remain unchanged.

### Manual Verification Requirement

An online payment reference (UTR, transaction ID) alone does not prove money was received by the school. IndicPro ERP always requires authorized manual confirmation before recording a confirmed payment. The record captures: authenticated collector, confirmation timestamp, payment mode, amount, and applicable reference.

### Refunds

Refunds also occur outside the application. Authorized staff manually record completed refunds in IndicPro after the funds have been returned to the parent through the school's own process.

### Backend Responsibility (Exhaustive)

The ERP backend is responsible only for: payment record validation, financial transactions, invoice allocations, outstanding balances, advance fee accounting, receipt identifiers, refund and reversal records, audit logs, and financial reports. PDF receipts and Excel reports are generated inside the desktop application (Step 13).

---

## 13. Migration 019 Financial Safeguards & Schema Freeze (Steps 9B.1–9B.8)

- **Frozen Schema & Rollbacks (`001`–`019`):** Migrations `001`–`019` and rollbacks `001`–`019` are frozen. Never modify frozen SQL files; future schema additions require separately approved additive migrations.
  - Frozen `019_payment_and_financial_extensions.sql` SHA-256: `b73c76bf9ddf35eb8f17e83c843acebdcb75710117bb202fae5f21b290eaa48f`
  - Frozen `019_payment_and_financial_extensions_rollback.sql` SHA-256: `903fe1a6bf87f085188aa1f093b378b4db6c39eda822a9e7d0c94107cd64d50b`
- **Database Financial Safeguards (`019`):**
  - Deferred `COMMIT`-time sum validation on both `payment_allocations` (`erp_verify_payment_allocation_sum()`) and `advance_credit_applications` (`erp_verify_advance_utilization_sum()`), plus `trg_reject_new_online_gateway` blocking new `ONLINE_GATEWAY` rows.
  - Unconditional `receipts.payment_snapshot` & `receipts.branding_snapshot` immutability (including `{}` historical records) via `erp_protect_receipt_immutability()`.
  - Advance-only (`invoice_id IS NULL`) & invoice-linked refund validation under parent payment + advance credit `FOR UPDATE` locking (`erp_validate_refund_integrity()`), explicit payment status transition matrix (`erp_guard_cheque_state()`), and `AFTER UPDATE` active-refund/reversal overlap block (`erp_prevent_payment_reversal_refund_overlap()`).
  - Immutable `cashier_daily_closings` (`SUBMITTED` required on `INSERT`, non-zero-fabricated `NULL` opening cash, active same-school cashier & approver actor verification, self-approval prohibited).
  - Unconditional rollback refusal (`BEGIN; ... COMMIT;` + `ACCESS EXCLUSIVE` locks, zero override flags) when any `019` financial history exists.
