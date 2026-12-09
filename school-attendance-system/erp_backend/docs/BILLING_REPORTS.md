# School-Scoped Billing Reports (`/api/erp/billing/reports/<report_name>`)

All 7 billing reports enforce `@require_permissions("reports:finance:read")` (`TEACHER_ADMIN` permitted; `CASHIER`, `TEACHER`, `QR_STAFF`, `QR_OPERATOR`, `SUPER_ADMIN` -> `403`) + `BILLING` & `REPORTS` entitlements, `school_id` tenant scoping, bounded pagination, `Decimal` formatting, **zero medical PHI/PEN/APAAR exposure**, and explicit separation between billed demand and Step 9 collected revenue (`demand_vs_collection_note`).

| Report Name | Data Source | Key Returned Aggregates |
| :--- | :--- | :--- |
| `student_demand` | `fee_invoices` (`status <> 'VOID'`), `students`, `academic_years`, `student_enrollments` | `gross_billed_demand`, `concession_discount_total`, `late_fine_total`, `net_billed_demand`, `collected_recorded`, `adjusted_amount`, `outstanding_balance` |
| `class_outstanding` | `v_class_fee_dues` (`011_reports_views.sql`) + `academic_years` | `student_count`, `net_billed_demand`, `collected_recorded`, `total_outstanding_due`, `overdue_invoice_count` |
| `fee_head_demand` | `fee_invoice_items` (`is_active_charge = TRUE`) + `fee_heads` | `line_item_count`, `gross_billed_demand`, `discount_granted`, `net_billed_demand` |
| `session_outstanding` | `fee_invoices` (`status <> 'VOID'`) grouped by `academic_years` | `student_count`, `invoice_count`, `gross_billed_demand`, `concession_discount_total`, `late_fine_total`, `net_billed_demand`, `collected_recorded`, `adjusted_amount`, `outstanding_balance` |
| `student_outstanding` | `v_student_fee_summary` (`011_reports_views.sql`) + `academic_years` | `invoice_count`, `gross_billed_demand`, `total_discount`, `total_fine`, `net_billed_demand`, `collected_recorded`, `total_adjusted`, `outstanding_balance` (`?only_with_dues=true` supported) |
| `concession_summary` | `student_fee_discounts` + `academic_years` | Grouped by `academic_year_id`, `concession_category`, `status`, `discount_type` -> `concession_count`, `distinct_student_count`, `total_fixed_configured` |
| `invoice_status_summary` | `fee_invoices` grouped by `academic_year_id`, `status` | `invoice_count`, `gross_amount`, `discount_amount`, `fine_amount`, `total_amount`, `paid_amount`, `outstanding_amount` |
