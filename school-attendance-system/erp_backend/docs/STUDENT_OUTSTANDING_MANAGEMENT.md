# Student Outstanding & Promotion Dues Continuity (`student_fee_ledger`)

- **Multi-Session Separation:** `GET /api/erp/billing/students/<student_id>/statement` distinguishes:
  - `current_session_demand` & `current_session_outstanding`
  - `previous_sessions_outstanding` (unpaid balances accumulated prior to `current_academic_year_id`)
  - `total_account_outstanding`, `advance_credit`, and `net_account_balance`
- **Promotion Continuity:** Closing AY1 and promoting a student into AY2 preserves all AY1 invoices and unpaid dues unmodified, records `previous_outstanding_snapshot` on newly generated AY2 invoices for historical print clarity, and carries chronological `balance_after` entries across `student_fee_ledger`.
- **Cashier Minimal View:** When requested by `CASHIER`, `/students/<id>/statement` returns concise student account summary and invoice balances while omitting detailed internal ledger histories (`minimal=True`).
- **One-Time Head Guard:** `ONE_TIME` charges billed on a non-VOID invoice remain blocked across future promoted classes/sessions unless that invoice is voided (`VOID` restores `is_active_charge = FALSE`).
