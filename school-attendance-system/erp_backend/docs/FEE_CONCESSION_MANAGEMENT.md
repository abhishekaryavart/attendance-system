# Fee Concessions & Scholarships (`student_fee_discounts`)

- **Categories:** `SCHOLARSHIP`, `SIBLING`, `STAFF_CHILD`, `SPECIAL`, `EXEMPTION`, `GENERAL`.
- **Approval Workflow:** `PENDING` concessions yield `0.00` discount during billing until explicitly approved (`POST /concessions/<id>/approve` or `approve_immediately: true` with `fees:concessions:approve`). `CASHIER` is denied concession writes/approvals (`403`).
- **Explicit Verification Rules:**
  - `SIBLING`: Requires explicit `sibling_student_id` and `linked_guardian_id` verified against active `student_guardians` for both students (`409 SIBLING_ELIGIBILITY_FAILED` otherwise); never auto-granted onto the sibling.
  - `STAFF_CHILD`: Requires `linked_staff_id` matching an `active` record in `staff_registry` (`409 STAFF_ELIGIBILITY_FAILED` otherwise).
- **Stacking & Rounding:** Governed strictly by `school_billing_policies` (`allow_discount_stacking`, `discount_stacking_mode`: `HIGHEST_ONLY` | `SEQUENTIAL_HEAD_FIRST` | `ADDITIVE_CAPPED`, `max_total_discount_percent`, `rounding_mode`: `HALF_UP` | `FLOOR` | `CEILING`). All calculations use `Decimal` (`NUMERIC(12,2)`).
- **Revocation:** `POST /concessions/<id>/revoke` leaves previously issued invoice `concession_snapshot` and totals intact while applying cleanly to future billing periods.
