# Student Fee Assignments (`student_fee_assignments`)

- **Assignment Types:**
  - `OPT_IN`: Explicit student enrollment in an optional fee head (`TRANSPORT`, `HOSTEL`, etc.).
  - `OVERRIDE`: Per-student custom fee amount replacing the class fee structure default.
  - `EXEMPT`: Exempts the student from billing for that head in the configured effective window.
  - `DEFAULT`: Explicit baseline activation record.
- **No Implicit Preference Charges:** Student admission/profile flags (`transport_required`, `hostel_required`) NEVER auto-generate transport or hostel charges without an active `OPT_IN`/`OVERRIDE` assignment or explicit preview `selected_optional_head_ids`.
- **Effective Date & History:** Only one active overlapping assignment per `(school_id, student_id, academic_year_id, fee_head_id)` is allowed (`uq_sfa_active_student_year_head`); deactivation (`POST /student-fee-assignments/<id>/deactivate`) sets `is_active = FALSE` and `ended_at` while preserving historical audit trails (`?include_history=true`).
