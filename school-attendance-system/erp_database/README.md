# ERP Database Schema — Complete Design (`erp_db`)

> **Status:** Validated & Frozen SQL Schema & Rollback Files (`001`–`019` + `seed.sql`) — Tested against isolated `erp_test_*` PostgreSQL `18.4` scratch databases (`173 PASS, 0 FAIL, 0 SKIPPED, 5 historical PENDING`).
> **Target Database:** Separate PostgreSQL database (`erp_db`) configured via `ERP_DATABASE_URL`.
> **Legacy Isolation:** `attendance_db` (`DATABASE_URL`) is untouched; `school_registry` and `staff_registry` are synced read-only via `LEGACY_DB_READONLY_URL` (`SELECT` only).

---

## Global Design Rules

- **Multi-Tenant Isolation:** Every school-scoped table enforces `school_id UUID NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT`, plus **composite foreign keys `(school_id, x_id)`** across parent/child tables so cross-school links are rejected by PostgreSQL.
  - Platform-global exceptions: `school_registry`, `platform_audit_logs`, `id_entity_types`, `modules`, `features`.
- **ID Columns:** All human-readable business IDs use `VARCHAR(40)`.
- **Money Type:** All monetary amounts use `NUMERIC(12,2)`.
- **Append-Only Financial Immutability:** `student_fee_ledger` and `payment_allocations` block `UPDATE` and `DELETE` via `erp_prevent_ledger_mutation()`. Corrections happen via `refunds`, `fee_adjustments`, and new reversal/adjustment ledger entries.
- **Family Payment & Advance Payment Design:**
  - One `payments` row (`{SCHOOL_CODE}-PAY-000001`) -> multiple `payment_allocations` rows across siblings/invoices -> one consolidated `receipts` row (`{SCHOOL_CODE}-RCP-000001`, `UNIQUE (school_id, payment_id)`).
  - **Strict `payment_allocations` + Deferred Verification:** `payment_allocations` only allocates against real `fee_invoices` (`allocated_amount > 0`). Deferred constraint trigger `erp_verify_payment_allocation_sum()` verifies at `COMMIT` that `SUM(payment_allocations.allocated_amount) = payments.allocated_amount` and `allocated_amount + advance_amount = total_amount`.
  - **Advance Credit via Ledger:** Any overpayment beyond due invoices is stored in `payments.advance_amount` (requiring `advance_student_id`) and posted as `ADVANCE_CREDIT` (`CREDIT`) in `student_fee_ledger`; future invoices consume it via `ADVANCE_APPLIED` (`DEBIT`).
- **Sequential Non-Reusable IDs (`id_counters` + `id_entity_types`):**
  - `STUDENT` -> `{SCHOOL_CODE}-S-0001` (4-digit)
  - `CASHIER` -> `{SCHOOL_CODE}-C-001` (3-digit, `erp_users.user_code`)
  - `INVOICE` -> `{SCHOOL_CODE}-INV-000001` (6-digit)
  - `PAYMENT` -> `{SCHOOL_CODE}-PAY-000001` (6-digit)
  - `RECEIPT` -> `{SCHOOL_CODE}-RCP-000001` (6-digit)
  - `ADMIT_CARD` -> `{SCHOOL_CODE}-ADM-000001` (6-digit)
  - `REFUND` -> `{SCHOOL_CODE}-REF-000001` (6-digit)
  - `ADJUSTMENT` -> `{SCHOOL_CODE}-ADJ-000001` (6-digit)
  - `APPLICATION` -> `{SCHOOL_CODE}-APP-000001` (6-digit)
  - `EXAM` -> `{SCHOOL_CODE}-EXM-0001` (4-digit)
  - `VEHICLE` -> `{SCHOOL_CODE}-VEH-001` (3-digit)
  - `ROUTE` -> `{SCHOOL_CODE}-RTE-001` (3-digit)
  - `CASHIER_CLOSING` -> `{SCHOOL_CODE}-CLS-000001` (6-digit, seeded by Migration `019`)

---

## Migrations & Rollbacks Inventory

| Migration | Rollback | Scope |
| :--- | :--- | :--- |
| `migrations/001_core.sql` | `rollbacks/001_core_rollback.sql` | `school_registry`, `staff_registry`, `erp_users`, `id_entity_types`, `id_counters`, `erp_audit_logs`, `platform_audit_logs` |
| `migrations/002_module_control.sql` | `rollbacks/002_module_control_rollback.sql` | `modules`, `features`, `school_modules`, `school_features`, `school_subscriptions` |
| `migrations/003_files.sql` | `rollbacks/003_files_rollback.sql` | `files` |
| `migrations/004_academics.sql` | `rollbacks/004_academics_rollback.sql` | `academic_years`, `classes`, `sections`, `subjects`, `class_subjects`, `staff_profiles` |
| `migrations/005_students.sql` | `rollbacks/005_students_rollback.sql` | `admission_applications`, `students`, `guardians`, `student_guardians`, `student_enrollments`, `student_import_batches`, `student_import_rows`, `student_attendance` |
| `migrations/006_billing.sql` | `rollbacks/006_billing_rollback.sql` | `fee_heads`, `fee_structures`, `student_fee_discounts`, `fee_invoices`, `fee_invoice_items`, `student_fee_ledger` (append-only) |
| `migrations/007_payments.sql` | `rollbacks/007_payments_rollback.sql` | `payment_idempotency_keys`, `payments`, `payment_allocations` (append-only), `receipts`, `refunds`, `fee_adjustments` |
| `migrations/008_exams.sql` | `rollbacks/008_exams_rollback.sql` | `grading_scales`, `exams`, `exam_schedules`, `exam_marks`, `eligibility_rules`, `admit_cards` |
| `migrations/009_transport.sql` | `rollbacks/009_transport_rollback.sql` | `vehicles`, `transport_routes`, `route_stops`, `student_transport_assignments` |
| `migrations/010_communication.sql` | `rollbacks/010_communication_rollback.sql` | `message_templates`, `communication_messages`, `communication_deliveries` |
| `migrations/011_reports_views.sql` | `rollbacks/011_reports_views_rollback.sql` | `v_student_directory`, `v_student_fee_summary`, `v_daily_collection_summary`, `v_class_fee_dues`, `v_exam_student_results`, `v_transport_route_occupancy` |
| `migrations/012_attendance_module_control.sql` | `rollbacks/012_attendance_module_control_rollback.sql` | Unified `STAFF_ATTENDANCE` module, 6 attendance features, deprecated `QR_ATTENDANCE`/`FACE_ATTENDANCE`, `modules.subscription_scope`, `school_subscriptions.subscription_scope` |
| `migrations/013_platform_authentication.sql` | `rollbacks/013_platform_authentication_rollback.sql` | `platform_super_admins` (no `school_id`), `erp_users.token_version` & `password_changed_at`, monotonic `token_version` triggers, `erp_revoked_tokens` |
| `migrations/014_academic_progression.sql` | `rollbacks/014_academic_progression_rollback.sql` | `classes.next_class_id` & `classes.is_terminal`, advisory-locked progression cycle guard, `class_teacher_assignments` history table, safe rollback guard |
| `migrations/015_student_management_extensions.sql` | `rollbacks/015_student_management_extensions_rollback.sql` | Immutable `student_code`/`admission_no`, `student_guardians` relationship history & active-pair unique index, Option A closed-session rollover trigger, `student_import_batches` preview/idempotency tracking |
| `migrations/016_comprehensive_student_profile.sql` | `rollbacks/016_comprehensive_student_profile_rollback.sql` | Comprehensive student & admission fields, independent dual structured addresses, isolated `student_medical_profiles`, restricted `pen_number`/`apaar_id` unique constraints, `guardians.photo_file_id` & `is_emergency_contact`, `GUARDIAN`/`PREVIOUS_MARKSHEET`/`ADDRESS_PROOF` file extensions, case-insensitive `LOWER(BTRIM(roll_no))` unique indexes |
| `migrations/017_billing_and_fee_extensions.sql` | `rollbacks/017_billing_and_fee_extensions_rollback.sql` | Extended `fee_heads` categories/frequencies, `school_billing_policies`, `billing_periods`, revisioned `fee_structure_sets` & immutable finalized triggers, `student_fee_assignments`, extended `student_fee_discounts`, `late_fee_rules`, `invoice_late_fee_applications`, `invoice_generation_batches`, `fee_invoices`/`fee_invoice_items` snapshots & active-obligation/one-time partial unique indexes |
| `migrations/018_school_settings_and_branding.sql` | `rollbacks/018_school_settings_and_branding_rollback.sql` | `school_registry` profile columns + `udise_code` + `erp_overridden_fields` + immutable `school_code` trigger, `files` image dimensions & branding asset categories, `school_branding_settings`, immutable `fee_invoices.branding_snapshot` |
| `migrations/019_payment_and_financial_extensions.sql` | `rollbacks/019_payment_and_financial_extensions_rollback.sql` | `payment_preview_batches`, `student_advance_credits`, `advance_credit_applications` (`erp_verify_advance_utilization_sum()`), `cashier_daily_closings` (`erp_protect_cashier_daily_closing()`), `receipts` snapshots (`erp_protect_receipt_immutability()`), `payments` manual modes (`trg_reject_new_online_gateway`), cheque lifecycle (`erp_guard_cheque_state()`), `refunds`/`fee_adjustments` guards & reversal overlap prevention (FROZEN SHA-256) |
| `seed.sql` | — | Idempotent seed for `id_entity_types` (12 seeded + `CASHIER_CLOSING` in `019` = 13 active), `modules` (16: 14 active + 2 deprecated), `features` (14) |

---

## Module-to-Table Mapping

| Seeded Module (`modules.module_key`) | Primary Tables & Views in `erp_db` |
| :--- | :--- |
| `SCHOOL` | `school_registry`, `school_branding_settings`, `academic_years`, `classes`, `sections`, `subjects`, `class_subjects`, `class_teacher_assignments`, `school_modules`, `school_features`, `school_subscriptions`, `erp_audit_logs`, `platform_audit_logs` |
| `STAFF` | `staff_registry`, `staff_profiles`, `erp_users`, `id_counters` |
| `ADMISSION` | `admission_applications` |
| `STUDENTS` | `students`, `guardians`, `student_guardians`, `student_enrollments`, `student_import_batches`, `student_import_rows` |
| `STAFF_ATTENDANCE` | Unified Teacher & Staff Attendance (`ATTENDANCE` scope; replaces deprecated `QR_ATTENDANCE`/`FACE_ATTENDANCE`; features: `DYNAMIC_QR_ATTENDANCE`, `FACE_RECOGNITION_ATTENDANCE`, `ATTENDANCE_HISTORY`, `ATTENDANCE_REPORTS`, `ATTENDANCE_EXPORT`, `ATTENDANCE_SETTINGS`) |
| `STUDENT_ATTENDANCE` | `student_attendance` (`ERP` scope — separate from `STAFF_ATTENDANCE`) |
| `BILLING` | `fee_heads`, `fee_structures`, `student_fee_discounts`, `fee_invoices`, `fee_invoice_items`, `student_fee_ledger` (+ `PDF_INVOICE` feature) |
| `PAYMENTS` | `payment_idempotency_keys`, `payment_preview_batches`, `payments`, `payment_allocations`, `student_advance_credits`, `advance_credit_applications`, `receipts`, `refunds`, `fee_adjustments`, `cashier_daily_closings`, `student_fee_ledger` (+ `PDF_RECEIPT` feature) |
| `EXAMS` | `grading_scales`, `exams`, `exam_schedules`, `exam_marks` |
| `ADMIT_CARDS` | `eligibility_rules`, `admit_cards` (+ `ADMIT_CARD_FEE_GATE` feature) |
| `TRANSPORT` | `vehicles`, `transport_routes`, `route_stops`, `student_transport_assignments` |
| `REPORTS` | `v_student_directory`, `v_student_fee_summary`, `v_daily_collection_summary`, `v_class_fee_dues`, `v_exam_student_results`, `v_transport_route_occupancy` |
| `COMMUNICATION` | `message_templates`, `communication_messages`, `communication_deliveries` (+ `WHATSAPP`, `EMAIL`, `SMS`, `AUTO_NOTIFY`, `MANUAL_SEND` features) |
| `FILES` | `files` |

---

## Full ERP ER Diagram

```mermaid
erDiagram
    school_registry ||--o{ staff_registry : "has"
    school_registry ||--o{ erp_users : "has"
    school_registry ||--o{ id_counters : "tracks"
    school_registry ||--o{ school_modules : "enables"
    school_registry ||--o{ school_features : "configures"
    school_registry ||--o{ school_subscriptions : "subscribes"
    school_registry ||--o{ files : "owns"
    school_registry ||--o{ academic_years : "defines"
    school_registry ||--o{ classes : "defines"
    school_registry ||--o{ students : "enrolls"
    school_registry ||--o{ fee_invoices : "bills"
    school_registry ||--o{ payments : "collects"
    school_registry ||--o{ exams : "conducts"
    school_registry ||--o{ vehicles : "operates"
    school_registry ||--o{ message_templates : "configures"

    id_entity_types ||--o{ id_counters : "defines"
    modules ||--o{ features : "contains"
    modules ||--o{ school_modules : "mapped"
    features ||--o{ school_features : "toggled"

    staff_registry ||--o| staff_profiles : "extends"
    staff_registry ||--o{ sections : "class_teacher"
    staff_registry ||--o{ class_subjects : "teaches"

    classes ||--o{ sections : "has"
    academic_years ||--o{ class_subjects : "scopes"
    classes ||--o{ class_subjects : "has"
    subjects ||--o{ class_subjects : "taught_in"

    admission_applications ||--o| students : "converts_to"
    students ||--o{ student_guardians : "linked"
    guardians ||--o{ student_guardians : "parent_of"
    students ||--o{ student_enrollments : "enrolled_in"
    academic_years ||--o{ student_enrollments : "year"
    classes ||--o{ student_enrollments : "class"
    sections ||--o{ student_enrollments : "section"
    student_import_batches ||--o{ student_import_rows : "contains"
    students ||--o{ student_attendance : "marks"

    fee_heads ||--o{ fee_structures : "priced_in"
    classes ||--o{ fee_structures : "for_class"
    students ||--o{ fee_invoices : "billed_to"
    fee_invoices ||--o{ fee_invoice_items : "lines"
    fee_heads ||--o{ fee_invoice_items : "charged"
    students ||--o{ student_fee_ledger : "append_only_ledger"

    guardians ||--o{ payments : "family_payer"
    payments ||--o{ payment_allocations : "allocates_to"
    fee_invoices ||--o{ payment_allocations : "settled_by"
    students ||--o{ payment_allocations : "credited_for"
    payments ||--|| receipts : "consolidated_receipt"
    payments ||--o{ refunds : "refunded_by"
    fee_invoices ||--o{ fee_adjustments : "adjusted_by"

    exams ||--o{ exam_schedules : "schedules"
    exam_schedules ||--o{ exam_marks : "scores"
    students ||--o{ exam_marks : "earned_by"
    exams ||--o{ admit_cards : "issues"
    students ||--o{ admit_cards : "issued_to"

    vehicles ||--o{ transport_routes : "assigned_to"
    transport_routes ||--o{ route_stops : "has"
    students ||--o{ student_transport_assignments : "uses"
    route_stops ||--o{ student_transport_assignments : "boards_at"

    message_templates ||--o{ communication_messages : "renders"
    communication_messages ||--o{ communication_deliveries : "delivers"
```
