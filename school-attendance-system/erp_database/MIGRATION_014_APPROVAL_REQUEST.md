# Migration 014 Approval Request
## Configurable Class Progression for Student Promotion

**Status:** PENDING APPROVAL  
**Requested by:** Step 6 Implementation (Academic Management)  
**Prerequisite for:** Step 7 — Student Promotion & Session Rollover  
**Migration number:** 014 (next after 013_platform_authentication.sql)

---

## 1. Schema Gap: What the Current Schema Cannot Do

### Current `classes` table (Migration 004)

```sql
CREATE TABLE classes (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id     UUID        NOT NULL,
    class_code    VARCHAR(40) NOT NULL,
    name          VARCHAR(60) NOT NULL,
    numeric_order INTEGER     NOT NULL DEFAULT 0,   -- sort order only
    is_active     BOOLEAN     NOT NULL DEFAULT TRUE,
    ...
    CONSTRAINT uq_classes_school_id  UNIQUE (school_id, id),
    CONSTRAINT uq_classes_school_code UNIQUE (school_id, class_code),
    CONSTRAINT uq_classes_school_name UNIQUE (school_id, name)
);
```

**`numeric_order` is a sort hint, NOT a progression graph.**

The current schema has no mechanism to represent:

| Requirement | Current Support | Gap |
|---|---|---|
| "After Class 5, student goes to Class 6" | ❌ No | No `next_class_id` FK |
| Terminal class (Class 12 — no next class) | ❌ No | NULL next_class_id needed |
| Non-linear / branching progressions (Arts/Science streams) | ❌ No | No branching support |
| Per-school custom progression (Nursery→LKG→UKG→1→...12) | ❌ No | numeric_order not a FK |
| Cycle prevention (Class A → Class B → Class A) | ❌ No | No DB-level constraint |
| Cross-school progression isolation | ✅ Partial | school_id on classes exists, but no progression FK to enforce it |
| Session-specific student enrollment records | ❌ No | No `student_enrollments` table |
| Enrollment history preserved across sessions | ❌ No | No historical enrollment table |
| New session configurable before previous closes | ✅ Yes | academic_years supports UPCOMING status |
| Student IDs unchanged during promotion | N/A (Step 7) | students table in Migration 005 |
| Admission numbers unchanged during promotion | N/A (Step 7) | students table in Migration 005 |

---

## 2. What Migration 014 Would Add

### 2a. `class_progressions` table

```sql
CREATE TABLE class_progressions (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id       UUID NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    from_class_id   UUID NOT NULL,
    to_class_id     UUID,            -- NULL = terminal class (e.g. Class 12)
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_class_progressions_school_id    UNIQUE (school_id, id),
    CONSTRAINT uq_class_progressions_from_class   UNIQUE (school_id, from_class_id),
    CONSTRAINT fk_cp_from_class
        FOREIGN KEY (school_id, from_class_id) REFERENCES classes(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_cp_to_class
        FOREIGN KEY (school_id, to_class_id) REFERENCES classes(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT chk_cp_no_self_loop
        CHECK (from_class_id != to_class_id)
);
-- Partial index: each class has at most one active progression rule per school
CREATE UNIQUE INDEX IF NOT EXISTS uq_class_progressions_active
    ON class_progressions (school_id, from_class_id)
    WHERE is_active = TRUE;
```

**Why `UNIQUE (school_id, from_class_id)`?**  
Each class belongs to exactly one progression chain. No class can have two "next" classes.

**Why `to_class_id` nullable?**  
Terminal classes (Class 12, UKG in some systems) have no next class. `NULL` explicitly marks them terminal.

**Cross-school isolation:** Both `from_class_id` and `to_class_id` use composite FKs `(school_id, class_id)` → `classes(school_id, id)`. School B cannot reference School A's classes.

**Cycle prevention:** Enforced at the application service layer (DFS/path traversal on `class_progressions` before INSERT). The DB-level `chk_cp_no_self_loop` prevents immediate self-reference. Multi-step cycles (A→B→C→A) are caught by service-layer validation.

### 2b. `student_enrollments` table

```sql
CREATE TABLE student_enrollments (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id        UUID NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    student_id       UUID NOT NULL,                  -- FK to students (Migration 005)
    academic_year_id UUID NOT NULL,
    class_id         UUID NOT NULL,
    section_id       UUID,
    roll_number      VARCHAR(20),
    enrollment_date  DATE NOT NULL,
    status           VARCHAR(20) NOT NULL DEFAULT 'ACTIVE'
                         CHECK (status IN ('ACTIVE', 'TRANSFERRED', 'WITHDRAWN', 'GRADUATED')),
    created_at       TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_student_enrollments_school_id UNIQUE (school_id, id),
    CONSTRAINT uq_student_enrollments_year_student
        UNIQUE (school_id, academic_year_id, student_id),
    CONSTRAINT fk_se_academic_year
        FOREIGN KEY (school_id, academic_year_id) REFERENCES academic_years(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_se_class
        FOREIGN KEY (school_id, class_id) REFERENCES classes(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_se_section
        FOREIGN KEY (school_id, section_id) REFERENCES sections(school_id, id) ON DELETE RESTRICT
);
-- Note: FK to students added after Migration 005 students table confirmed
CREATE INDEX IF NOT EXISTS idx_student_enrollments_school_year
    ON student_enrollments (school_id, academic_year_id);
CREATE INDEX IF NOT EXISTS idx_student_enrollments_school_class
    ON student_enrollments (school_id, class_id, section_id);
```

**Why `UNIQUE (school_id, academic_year_id, student_id)`?**  
A student is enrolled in exactly one class per academic year. This enforces that at the DB level.

**Historical preservation:** Old enrollment rows are never deleted or overwritten. `status` is updated to `TRANSFERRED`/`WITHDRAWN`/`GRADUATED` on session rollover. The student's admission number and `student_id` UUID remain unchanged.

---

## 3. What Step 6 Has Already Implemented (No Migration Needed)

The following works today without Migration 014:

| Feature | Status |
|---|---|
| Create/update/list/get classes (custom names per school) | ✅ LIVE |
| `numeric_order` for display sorting | ✅ LIVE |
| `is_active` flag on classes | ✅ LIVE |
| Session-specific class-subject mappings (`class_subjects`) | ✅ LIVE |
| Historical session records preserved after close | ✅ LIVE |
| New session in UPCOMING status before previous closes | ✅ LIVE |
| Cross-school class isolation | ✅ LIVE |

---

## 4. What Step 7 Needs Migration 014 For

Step 7 (Student Promotion & Session Rollover) requires:

1. **`class_progressions`** to determine where each class's students promote to — without hardcoding or inferring from `numeric_order` or name.
2. **`student_enrollments`** to record per-session enrollment history — so that re-running promotion does not destroy historical data.

Step 7 cannot be safely implemented without these two tables.

---

## 5. What Migration 014 Does NOT Do

- Does NOT auto-promote students (that is Step 7 logic).
- Does NOT close the previous session automatically.
- Does NOT affect fees, examinations, or attendance records.
- Does NOT modify any existing table (additive only).
- Does NOT require changes to Migrations 001–013.

---

## 6. Impact Analysis

| Concern | Assessment |
|---|---|
| Existing 47 + 50 tests | ZERO impact — additive migration only |
| Existing API endpoints | ZERO impact — no existing columns changed |
| ERP subscription required | YES — `class_progressions` is ERP-scoped (Step 7 service will enforce) |
| Rollback safe | YES — `DROP TABLE class_progressions; DROP TABLE student_enrollments;` is complete rollback |
| Data migration required | NO — tables start empty, populated by Step 7 UI |

---

## 7. Approval Request

**Project owner approval is requested to:**

1. Create `erp_database/migrations/014_class_progression.sql` with:
   - `class_progressions` table
   - `student_enrollments` table
   - Associated indexes, triggers, and FK constraints as specified above

2. Create `erp_database/rollbacks/014_class_progression_rollback.sql`

3. Add `class_progressions` and `student_enrollments` management endpoints in Step 7

**This migration will NOT be created until approval is received.**

---

## 8. Summary Table

| Requirement from Step 6 Spec | Schema Support | Action Needed |
|---|---|---|
| Configurable next-class relationships | ❌ Not in 004 | Migration 014 `class_progressions` |
| Custom class names | ✅ `classes.name` VARCHAR(60) | None — already supported |
| Terminal classes (no next class) | ❌ Not in 004 | Migration 014 `to_class_id` nullable |
| Session-specific enrollment records | ❌ Not in 004 | Migration 014 `student_enrollments` |
| Historical enrollment preservation | ❌ Not in 004 | Migration 014 `student_enrollments.status` |
| New session config before old closes | ✅ `academic_years.status = 'UPCOMING'` | None — already supported |
| Stable class identifiers | ✅ UUID primary key on `classes` | None — already supported |
| Prevent invalid progression cycles | ❌ Not in 004 | Migration 014 + service-layer DFS |
| Prevent cross-school progression | ✅ Partial (school_id on classes) | Migration 014 composite FK on `class_progressions` |
| Student IDs unchanged during promotion | N/A (students table, Step 7) | No action in Step 6 |
| Admission numbers unchanged | N/A (students table, Step 7) | No action in Step 6 |
| Session closure ≠ auto-promotion | ✅ `close_session` does NOT touch student data | None — already enforced |
| Exam-result-based promotion recommendations | N/A (Step 10) | No action in Step 6 |
