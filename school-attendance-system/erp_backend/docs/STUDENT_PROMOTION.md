# IndicPro ERP Student Promotion Management

## Strict Rules (`Migration 014` + `Migration 015`)
Implemented in [student_promotion_service.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/student_promotion_service.py):
- **Never Infers Progression:** Promotions strictly read `classes.next_class_id` and `classes.is_terminal` (`Migration 014`). Unconfigured non-terminal classes (`next_class_id IS NULL` and `is_terminal = FALSE`) are rejected in both preview and execution (`all_valid = false`).
- **Two-Phase State-Bound Preview Token:** `POST /api/erp/students/promotion/preview` signs an HMAC-SHA256 token over `{jti, school_id, dest_ay, fp, exp}` where `fp` fingerprints source enrollment states, progression targets, and section capacity. Any state mutation or token tampering causes `POST /api/erp/students/promotion/execute` to fail cleanly (`409 STALE_PROMOTION_PREVIEW` / `INVALID_PREVIEW_TOKEN`).
- **Supported Decisions:**
  - `PROMOTE` — Transitions source enrollment to `PROMOTED`, creates destination `ACTIVE` enrollment in `next_class_id` with `promoted_from_enrollment_id` link.
  - `REPEAT` — Transitions source enrollment to `DETAINED`, creates destination `ACTIVE` enrollment in the same `class_id`.
  - `HOLD` — Records `promotion_decision = 'HOLD'` on source enrollment without creating a destination enrollment.
  - `COMPLETE` — Strictly restricted to `classes.is_terminal = TRUE`; transitions source enrollment to `COMPLETED`, creates no destination enrollment, and marks `students.status = 'PASSED_OUT'`.
  - `EXCEPTIONAL` — Authorized explicit destination class override with mandatory `allow_exceptional_placement = true` and `remarks`.
- **Atomicity & Bounded Batch:** Single database transaction rolls back the entire batch if any student fails capacity, roll-number uniqueness, or duplicate-session constraints; batch capped at `ERP_PROMOTION_MAX_BATCH` (`500`).
