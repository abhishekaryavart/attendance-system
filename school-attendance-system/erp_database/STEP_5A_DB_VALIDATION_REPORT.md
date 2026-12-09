# Step 5A-DB — Migration 012 Validation Report

> **Date:** 2026-12-03  
> **Scope:** Additive Migration `012_attendance_module_control.sql`, Rollback `012_attendance_module_control_rollback.sql`, `seed.sql` updates, `011->012` entitlement upgrade testing, and full Step 2D regression (`erp_database/`).  
> **Status:** **PASSED (72 PASS, 0 FAIL, 0 SKIPPED, 5 PENDING BACKEND IMPLEMENTATION)**

---

## 1. Schema & Seed Changes Validated

- Added [012_attendance_module_control.sql](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/migrations/012_attendance_module_control.sql) and [012_attendance_module_control_rollback.sql](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/rollbacks/012_attendance_module_control_rollback.sql).
- Updated [seed.sql](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/seed.sql) (`12` ID entity types, `16` modules = `14` active + `2` deprecated, `14` features).
- Migrations `001`–`011` and their rollbacks were **not modified** (checksums preserved).
- **`is_core` Semantics Resolved:** `is_core` on `modules` indicates catalog classification/initial provisioning only and does **not** prevent an authorized Super Admin from disabling `STAFF_ATTENDANCE` (or any core module) for a specific school.
- **Deprecated Module Mapping:**
  - `QR_ATTENDANCE` (`is_active = FALSE`) -> `STAFF_ATTENDANCE` -> `DYNAMIC_QR_ATTENDANCE`
  - `FACE_ATTENDANCE` (`is_active = FALSE`) -> `STAFF_ATTENDANCE` -> `FACE_RECOGNITION_ATTENDANCE`
- **Database-Backed Scope Mapping:** `modules.subscription_scope` (`ATTENDANCE`, `ERP`, `SHARED`) maintained by `erp_set_module_subscription_scope()`.

---

## 2. Schema Object Counts (001–011 vs. 001–012)

| Object Type | Previous (001–011) | Current (001–012) | Delta |
| :--- | :---: | :---: | :--- |
| Tables | 52 | 52 | `0` |
| Views | 6 | 6 | `0` |
| Functions (`erp_*`) | 3 | 4 | `+1` (`erp_set_module_subscription_scope`) |
| Indexes | 217 | 218 | `+1` (`idx_school_subscriptions_school_scope_status`; `uq_school_active_subscription` replaced by `uq_school_active_subscription_scope`) |
| Triggers | 52 | 53 | `+1` (`trg_modules_default_scope`) |
| Seeded `modules` | 15 | 16 | `+1` (`STAFF_ATTENDANCE`; `QR_ATTENDANCE`/`FACE_ATTENDANCE` retained `is_active=FALSE`) |
| Seeded `features` | 8 | 14 | `+6` (`DYNAMIC_QR_ATTENDANCE`, `FACE_RECOGNITION_ATTENDANCE`, `ATTENDANCE_HISTORY`, `ATTENDANCE_REPORTS`, `ATTENDANCE_EXPORT`, `ATTENDANCE_SETTINGS`) |

---

## 3. Executed Validation Checks (`72 PASS, 0 FAIL, 0 SKIPPED`)

- **Fresh Install (`001`–`012`) + `seed.sql` Idempotency:** Applied cleanly (`012` in `86.22 ms`), repeated `seed.sql` preserved exact counts (`12 / 16 / 14`), rolled back `012`->`001` to `0/0/0/0/0`, and recreated identically.
- **Upgrade `011 -> 012` ([test_06_migration_012.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_database/tests/test_06_migration_012.py)):**
  - Preserved QR-only school (`STAFF_ATTENDANCE=TRUE`, `DYNAMIC_QR_ATTENDANCE=TRUE`).
  - Preserved QR + Face `TRUE` school (`FACE_RECOGNITION_ATTENDANCE=TRUE`, not overwritten by `default_enabled=FALSE`).
  - Preserved disabled school (`STAFF_ATTENDANCE=FALSE`, `DYNAMIC_QR_ATTENDANCE=FALSE`, `FACE_RECOGNITION_ATTENDANCE=FALSE`).
  - Preserved existing `STAFF_ATTENDANCE` conflict override and logged `MIGRATION_012_ENTITLEMENT_CONFLICT` to `platform_audit_logs`.
  - Retained `QR_ATTENDANCE` and `FACE_ATTENDANCE` rows (`is_active=FALSE`) and kept them inactive across `seed.sql` and repeated `012` runs.
  - Preserved historical `EXPIRED` and existing `ACTIVE` subscriptions.
- **Independent Subscription Scopes & Concurrency:**
  - Verified simultaneous live `ATTENDANCE` + `ERP` subscriptions for the same school.
  - Verified concurrent duplicate `ATTENDANCE` insertion allows 1 and rejects duplicate (`uq_school_active_subscription_scope`).
- **Safe Rollback & Safe Refusal:**
  - Verified rollback `012` succeeds when each school has at most 1 live subscription.
  - Verified rollback `012` raises an exception and preserves all subscription rows when a school holds live subscriptions in both `ATTENDANCE` and `ERP` scopes.
- **Scratch DB Cleanup:** Both scratch DBs (`erp_test_20261202_195434_173097` and `erp_test_20261202_195443_...`) dropped cleanly (`DROPPED=True`).

