# Academic Session Rollover Policy (Option A — Approved)

## Closed-Session Rollover Safeguards (`Migration 015`)
Real schools routinely close an academic year (`academic_years.status = 'CLOSED'`) once finals end, and finalize next-year promotions shortly thereafter. Step 7 implements the approved **Option A** policy enforced at **both** database trigger (`erp_validate_student_enrollment_integrity`) and backend service layers:

1. **Ordinary Edits Remain Strictly Blocked:** Regular `POST /api/erp/enrollments` and `PATCH /api/erp/enrollments/<id>` against a `CLOSED` session continue to raise `409 SESSION_CLOSED`.
2. **Closed Destinations Never Accept New Enrollments:** Inserting into a `CLOSED` destination session is unconditionally blocked (`409 CLOSED_DESTINATION_SESSION`), even inside rollover.
3. **Authorized Rollover Transition Only:** `StudentPromotionService.execute_promotion()` and `StudentService.transition_lifecycle()` explicitly activate transaction-local context `SET LOCAL erp.rollover_context = 'AUTHORIZED'`. Under that local context:
   - Source `ACTIVE` enrollments in a `CLOSED` session may transition **strictly forward** to `PROMOTED`, `DETAINED`, `COMPLETED`, or `TRANSFERRED` (along with `promotion_decision`, `promotion_remarks`, `promoted_at`, `promoted_by`).
   - Source placement columns (`academic_year_id`, `class_id`, `section_id`, `roll_no`, `enrolled_date`, `promoted_from_enrollment_id`) remain strictly immutable.
   - Historical enrollment rows are never deleted or overwritten; destination rows link back via `promoted_from_enrollment_id`.
