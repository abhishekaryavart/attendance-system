# Fee Head Management (`fee_heads` & `/api/erp/billing/fee-heads`)

- **School Customizability:** Each school manages its own fee heads (`TUITION`, `COMPUTER`, `LAB`, `DEVELOPMENT`, `SPORTS`, `TRANSPORT`, `HOSTEL`, `ADMISSION`, `EXAM`, `LIBRARY`, `ANNUAL`, `LATE_FEE`, `OTHER`) without shared cross-school defaults.
- **Billing Frequencies:** Supports `MONTHLY`, `QUARTERLY`, `HALF_YEARLY`, `ANNUAL`, `ONE_TIME`, `EXAM_SPECIFIC`, and `CUSTOM`.
- **Deactivation Protection:** `PATCH /api/erp/billing/fee-heads/<head_id>` can toggle `is_active: false`. Deactivated heads cannot be added to new active fee structures or new student assignments while preserving historical `fee_invoice_items` snapshots untouched.
- **RBAC & Tenant Isolation:** `TEACHER_ADMIN` (`fees:heads:read|write`), `CASHIER` (`fees:heads:read` only). Cross-school queries return `404`.
