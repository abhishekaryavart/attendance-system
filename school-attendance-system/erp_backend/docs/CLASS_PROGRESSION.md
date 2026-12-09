# Configurable Class Progression (`Migration 014` & `Step 6I`)

## Overview

Each school in `erp_db` defines its own grades/programs inside `classes(school_id, id)`. Migration `014` extends `classes` with explicit progression columns so future Student Promotion (`Step 7`) never guesses class progression from class names, codes, or `numeric_order + 1`:

- `next_class_id UUID NULL` — Explicit composite FK `(school_id, next_class_id) REFERENCES classes(school_id, id) ON DELETE RESTRICT`.
- `is_terminal BOOLEAN NOT NULL DEFAULT FALSE` — Explicit flag identifying graduating/terminal classes.

---

## Progression States & Validation Rules

| `is_active` | `is_terminal` | `next_class_id` | State | Meaning |
| :---: | :---: | :---: | :--- | :--- |
| `TRUE` | `FALSE` | `UUID` | `CONFIGURED` | Explicitly promotes to `next_class_id` within same school. |
| `TRUE` | `TRUE` | `NULL` | `TERMINAL` | Graduating/final class; cannot set `next_class_id`. |
| `TRUE` | `FALSE` | `NULL` | `UNCONFIGURED` | Non-terminal class not yet configured; emits `MISSING_NEXT_CLASS_CONFIGURATION` warning on validation (never auto-treated as terminal). |
| `FALSE` | `*` | `*` | `INACTIVE` | Deactivated class; cannot be selected as a new `next_class_id` target. |

---

## Integrity, Cycle Prevention & Concurrency Guarantees

Implemented at **both** service layer (`ClassService`) and PostgreSQL layer (`erp_validate_class_progression()` BEFORE INSERT/UPDATE trigger on `classes`):

1. **Per-School Advisory Lock:** `pg_advisory_xact_lock(hashtext('erp_class_progression:' || NEW.school_id::text))` + `SELECT ... FROM school_registry FOR UPDATE` serialize concurrent updates per school so two parallel requests (`A -> B` and `B -> A`) cannot introduce a cycle.
2. **Self-Reference Guard (`chk_classes_no_self_next`):** Rejects `next_class_id = id` (`409 SELF_PROGRESSION_CYCLE`).
3. **Terminal Consistency (`chk_classes_terminal_no_next`):** Rejects `is_terminal = TRUE` with non-null `next_class_id` (`400 TERMINAL_WITH_NEXT_CLASS`).
4. **Cycle Detection (Recursive Graph Walk):** Traverses up to 200 hops from `next_class_id`; rejects 2-node and multi-node cycles (`409 PROGRESSION_CYCLE_DETECTED`).
5. **Same-School Active Target Safeguard:** Rejects foreign `school_id` (`400 INVALID_PROGRESSION_TARGET`) and inactive classes (`400 INACTIVE_PROGRESSION_TARGET`).
6. **Deactivation Protection:** Rejects deactivating (`is_active = FALSE`) a class while another class points to it via `next_class_id` (`409 PROGRESSION_TARGET_REFERENCED`) until progression links are explicitly reconfigured.

---

## API Endpoints (`/api/erp/academics`)

- `GET /api/erp/academics/class-progression` *(`academics:classes:read` + `@require_entitlement("SCHOOL", domain_scope="ERP")`)* — Returns full class progression graph, per-class `progression_state`, summary counters, errors, and configuration warnings.
- `PATCH /api/erp/academics/classes/<class_id>/progression` *(`academics:classes:manage` + `@require_entitlement("SCHOOL", domain_scope="ERP")`)* — Updates `next_class_id` and/or `is_terminal`, transactional & audited (`ACADEMIC_CLASS_PROGRESSION_UPDATED`).
- `POST /api/erp/academics/class-progression/validate` *(`academics:classes:read` + `@require_entitlement("SCHOOL", domain_scope="ERP")`)* — Validates graph consistency, unconfigured non-terminal classes, terminal consistency, inactive/invalid targets, and cycle freedom without inferring progression order.
