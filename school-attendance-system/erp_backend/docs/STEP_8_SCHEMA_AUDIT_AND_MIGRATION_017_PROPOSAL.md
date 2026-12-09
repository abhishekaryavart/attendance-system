# Step 8 Pre-Implementation Schema Audit & Migration 017 Proposal

> **Date:** 2026-12-03  
> **Baseline Preserved:** `138` backend pytest tests PASS, `102` DB validation checks PASS (`5` historical pending), `11/11` HTTP smoke checks PASS, Migrations `001`–`016` untouched (`7,428` Step 8 baseline protected files captured at `step8_protected_hashes_before.json`; backup at `step8_backup_20261203_201042`).  
> **Audit Conclusion:** Existing `006_billing.sql`, `007_payments.sql`, `011_reports_views.sql`, and `seed.sql` provide a strong financial core (`fee_heads`, flat `fee_structures`, `student_fee_discounts`, `fee_invoices`, `fee_invoice_items`, immutable `student_fee_ledger`, `payments`, `payment_allocations`, `receipts`, `refunds`, `fee_adjustments`, and `INVOICE`/`ADJUSTMENT`/`REFUND` `IDGenerator` types), **but lack mandatory Step 8 capabilities** for billing frequency extensions, revisioned multi-head fee structures, student-specific assignments/overrides/exemptions, structured concession categories/approval/stacking, configurable billing periods/policies, late-fee rule & duplicate-application prevention, and DB-level non-VOID duplicate charge & idempotency enforcement.  
> **Action Required Before Coding Step 8 Features:** Approval of additive **Migration `017`**, RBAC permission additions, and PDF generation dependency choice.

---

## 1. Schema-to-Requirement Mapping (Actual Existing Schema)

| Step 8 Area | Existing Schema Objects Inspected | Matches Step 8? | Identified Gaps Requiring Additive Migration `017` |
| :--- | :--- | :---: | :--- |
| **Fee Heads (Sec. 3)** | `006_billing.sql`: `fee_heads` (`id`, `school_id`, `head_code`, `name`, `category`, `frequency`, `is_optional`, `is_active`, `uq_fee_heads_school_code`, `uq_fee_heads_school_name`). | Partial | `category` CHECK lacks `COMPUTER`, `DEVELOPMENT`, `SPORTS`, `HOSTEL`, `LATE_FEE`; `frequency` CHECK lacks `EXAM_SPECIFIC` and `CUSTOM`; missing optional `description TEXT`. |
| **Fee Structures (Sec. 4)** | `006_billing.sql`: `fee_structures` (`school_id`, `academic_year_id`, `class_id`, `fee_head_id`, `amount`, `due_day`, `late_fee_per_day`, `is_active`, `uq_fee_structures_unique`). | **Gap** | Flat single-row model lacks parent `fee_structure_sets` header, lifecycle (`DRAFT`/`ACTIVE`/`FINALIZED`/`ARCHIVED`), revision history (`version_no`), `effective_from`/`effective_to`, per-structure `is_optional`, installment config, and immutability once finalized. Existing `UNIQUE (school_id, academic_year_id, class_id, fee_head_id)` blocks revisions. |
| **Student Fee Config (Sec. 5)** | `students.transport_required`, `students.hostel_required` (`016`); `student_enrollments` (`005`). | **Gap** | No `student_fee_assignments` table exists to represent explicit optional fee opt-in, individual fee overrides, exemptions, effective dates, or assignment history. |
| **Concessions & Scholarships (Sec. 6)** | `006_billing.sql`: `student_fee_discounts` (`student_id`, `academic_year_id`, `fee_head_id`, `discount_type ['PERCENTAGE','FIXED']`, `discount_value`, `reason`, `approved_by`, `is_active`, `chk_discount_pct`). `student_guardians` (`005`). | **Gap** | Lacks `concession_category` (`SCHOLARSHIP`, `SIBLING`, `STAFF_CHILD`, `SPECIAL`, `EXEMPTION`), approval workflow (`PENDING`/`APPROVED`/`REJECTED`/`REVOKED`, `approved_at`), sibling/staff links, calculation/stacking rules, `max_discount_amount`, and effective date window. |
| **Billing Periods & Policies (Sec. 7)** | `fee_invoices.billing_period VARCHAR(30)` (`006`); `academic_years` (`004`). | **Gap** | No `billing_periods` table tied to each school's `academic_years` bounds; no `school_billing_policies` table for explicit mid-session admission billing policy (`FULL_PERIOD`, `NEXT_PERIOD`, `PRORATE_BY_DAYS`), rounding mode, or discount stacking rules. |
| **Invoice Generation & PDF (Sec. 8)** | `fee_invoices`, `fee_invoice_items` (`006`); `id_entity_types` (`INVOICE` -> `-INV-000001`, `seed.sql`); `files` (`INVOICE`, `INVOICE_PDF`, `003`); feature `BILLING.PDF_INVOICE` (`seed.sql`). | **Gap** | `fee_invoices` lacks `idempotency_key`, `billing_period_id`, `structure_set_id`, `pdf_file_id`, `generation_batch_id`, and issued immutability trigger. `fee_invoice_items` lacks historical structure/concession snapshots and DB unique guard preventing duplicate active `(student, academic_year, billing_period, fee_head)` charges across concurrent non-VOID invoices. No bulk preview/execute batch table (`invoice_generation_batches`). No PDF Python library is in `requirements.txt`. |
| **Previous Dues & Ledger (Sec. 9 & 11)** | `student_fee_ledger` (append-only trigger `erp_prevent_ledger_mutation()`), `fee_invoices` (`chk_invoice_paid_cap`, all `NUMERIC(12,2)`), `v_student_fee_summary`, `v_class_fee_dues` (`011`). | **Ready** | Append-only ledger & multi-year invoice summary schema already distinguish `academic_year_id` invoices and `ADVANCE_CREDIT`/`ADVANCE_APPLIED` ledger rows cleanly without duplicating prior dues. |
| **Late Fee Rules (Sec. 10)** | Only `fee_structures.late_fee_per_day NUMERIC(12,2)` (`006`). | **Gap** | Lacks `late_fee_rules` (`FIXED`, `PERCENTAGE`, `PER_DAY`, grace days, `max_late_fee`, effective dates, applicable `fee_head_id`, `allow_compounding`) and duplicate late-fee application guard (`invoice_late_fee_applications`). |
| **Corrections / Adjustments (Sec. 11)** | `007_payments.sql`: `fee_adjustments` (`ADJUSTMENT` ID type seeded in `seed.sql`). `006`: `fee_invoices.adjusted_amount`, `status='VOID'`. | **Partial (Step 9 split)** | Cancellation/`VOID` (pre-payment) works in Step 8; post-payment payment reversal/refund/adjustment settlement depends cleanly on Step 9 and will be explicitly documented rather than implemented prematurely. |
| **RBAC & Module Control (Sec. 13)** | `modules`: `BILLING`, `REPORTS`, `FILES`; `features`: `BILLING.PDF_INVOICE`; `permissions.py`: `FUTURE_PERMISSION_NAMESPACES["fees"]`, `["billing"]`, `["reports"]`. | Needs Activation | Step 8 permissions need to be promoted to `SCHOOL_ACTIVE_PERMISSIONS` with explicit `TEACHER_ADMIN`, `CASHIER` (restricted reference + operational billing), and `ACCOUNTANT` / deny (`TEACHER`, `QR_STAFF`, `QR_OPERATOR`, `SUPER_ADMIN`) mappings. |

---

## 2. Additive Migration `017` Proposal (`017_billing_and_fee_extensions.sql`)

All changes are **strictly additive**, preserve 100% compatibility with Migrations `001`–`016` and existing database tests (`test_04_financial.py` direct SQL inserts remain valid), and never create duplicate parallel financial tables.

### 2.1 `fee_heads` Extensions (`006_billing.sql`)
- Drop & recreate `fee_heads.category` CHECK to add: `'COMPUTER'`, `'DEVELOPMENT'`, `'SPORTS'`, `'HOSTEL'`, `'LATE_FEE'` (alongside existing `'TUITION'`, `'ADMISSION'`, `'EXAM'`, `'TRANSPORT'`, `'LAB'`, `'LIBRARY'`, `'ANNUAL'`, `'OTHER'`).
- Drop & recreate `fee_heads.frequency` CHECK to add: `'EXAM_SPECIFIC'`, `'CUSTOM'` (alongside `'MONTHLY'`, `'QUARTERLY'`, `'HALF_YEARLY'`, `'ANNUAL'`, `'ONE_TIME'`).
- Add `description TEXT`.

### 2.2 Revisioned `fee_structure_sets` + Additive Columns on Existing `fee_structures`
- New parent table **`fee_structure_sets`**:
  - `id UUID PRIMARY KEY`, `school_id UUID NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT`, `structure_code VARCHAR(40) NOT NULL`, `name VARCHAR(120) NOT NULL`, `academic_year_id UUID NOT NULL`, `class_id UUID NOT NULL`, `version_no INTEGER NOT NULL DEFAULT 1 CHECK (version_no >= 1)`, `previous_revision_id UUID`, `status VARCHAR(20) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'ACTIVE', 'FINALIZED', 'ARCHIVED'))`, `effective_from DATE`, `effective_to DATE`, `installment_config JSONB NOT NULL DEFAULT '[]'::jsonb`, `notes TEXT`, `activated_at TIMESTAMPTZ`, `activated_by UUID`, `finalized_at TIMESTAMPTZ`, `finalized_by UUID`, `created_by UUID NOT NULL`, `created_at TIMESTAMPTZ`, `updated_at TIMESTAMPTZ`.
  - Unique constraints: `(school_id, id)`, `UNIQUE (school_id, academic_year_id, class_id, version_no)`, `UNIQUE (school_id, structure_code, version_no)`, plus partial unique index `uq_fee_structure_sets_one_live` on `(school_id, academic_year_id, class_id) WHERE status IN ('ACTIVE', 'FINALIZED')` (publishing a new revision transitions the prior live revision to `'ARCHIVED'`).
- Extend existing **`fee_structures`** additively:
  - `structure_set_id UUID` (FK `(school_id, structure_set_id) REFERENCES fee_structure_sets(school_id, id)`), `is_optional BOOLEAN NOT NULL DEFAULT FALSE`, `installment_count SMALLINT CHECK (installment_count IS NULL OR installment_count >= 1)`, `installment_config JSONB NOT NULL DEFAULT '[]'::jsonb`, `effective_from DATE`, `effective_to DATE`.
  - Replace `uq_fee_structures_unique` with two partial unique indexes so **multi-revision structures work cleanly AND legacy single-row SQL inserts in `test_04_financial.py` still work unchanged**:
    - `uq_fee_structures_set_head` on `(school_id, structure_set_id, fee_head_id) WHERE structure_set_id IS NOT NULL`
    - `uq_fee_structures_legacy_unique` on `(school_id, academic_year_id, class_id, fee_head_id) WHERE structure_set_id IS NULL`
  - Add trigger blocking direct mutation of lines belonging to a `FINALIZED` or `ARCHIVED` `fee_structure_sets` parent (`FINALIZED_STRUCTURE_IMMUTABLE`).

### 2.3 `student_fee_assignments` (Student-Specific Config, Overrides, Optional Opt-Ins & Exemptions)
- New table **`student_fee_assignments`**:
  - `id UUID PRIMARY KEY`, `school_id UUID NOT NULL`, `student_id UUID NOT NULL`, `academic_year_id UUID NOT NULL`, `enrollment_id UUID`, `fee_head_id UUID NOT NULL`, `assignment_type VARCHAR(20) NOT NULL CHECK (assignment_type IN ('DEFAULT', 'OPT_IN', 'OVERRIDE', 'EXEMPT'))`, `override_amount NUMERIC(12,2) CHECK (override_amount IS NULL OR override_amount >= 0)`, `is_exempt BOOLEAN NOT NULL DEFAULT FALSE`, `effective_from DATE`, `effective_to DATE`, `reason TEXT`, `approved_by UUID NOT NULL`, `is_active BOOLEAN NOT NULL DEFAULT TRUE`, `ended_at TIMESTAMPTZ`, `ended_by UUID`, `created_at TIMESTAMPTZ`, `updated_at TIMESTAMPTZ`.
  - Partial unique index `uq_sfa_active_student_year_head` on `(school_id, student_id, academic_year_id, fee_head_id) WHERE is_active = TRUE` (allows historical deactivated overrides/opt-ins cleanly).
  - Never auto-populated from `students.transport_required` or `students.hostel_required`.

### 2.4 `student_fee_discounts` Extensions + `school_billing_policies`
- Extend **`student_fee_discounts`** additively:
  - `concession_category VARCHAR(30) NOT NULL DEFAULT 'SPECIAL' CHECK (concession_category IN ('SCHOLARSHIP', 'SIBLING', 'STAFF_CHILD', 'SPECIAL', 'EXEMPTION', 'GENERAL'))`
  - `status VARCHAR(20) NOT NULL DEFAULT 'APPROVED' CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED', 'REVOKED'))` (default `'APPROVED'` preserves legacy direct SQL tests; service creates API requests as `'PENDING'` or `'APPROVED'` per role & approval rule)
  - `requested_by UUID`, `approved_at TIMESTAMPTZ`, `rejected_reason TEXT`
  - `linked_guardian_id UUID`, `sibling_student_id UUID`, `linked_staff_id UUID` (composite FKs to `guardians`, `students`, `staff_registry`)
  - `stacking_order INTEGER NOT NULL DEFAULT 100`, `is_stackable BOOLEAN NOT NULL DEFAULT TRUE`, `max_discount_amount NUMERIC(12,2) CHECK (max_discount_amount IS NULL OR max_discount_amount >= 0)`, `effective_from DATE`, `effective_to DATE`.
- New table **`school_billing_policies`** (`UNIQUE (school_id)`):
  - `id UUID PRIMARY KEY`, `school_id UUID NOT NULL UNIQUE`, `mid_session_policy VARCHAR(30) NOT NULL DEFAULT 'FULL_PERIOD' CHECK (mid_session_policy IN ('FULL_PERIOD', 'NEXT_PERIOD', 'PRORATE_BY_DAYS'))`, `discount_stacking_mode VARCHAR(30) NOT NULL DEFAULT 'SEQUENTIAL_HEAD_FIRST' CHECK (discount_stacking_mode IN ('SEQUENTIAL_HEAD_FIRST', 'ADDITIVE_CAPPED', 'HIGHEST_ONLY'))`, `rounding_mode VARCHAR(20) NOT NULL DEFAULT 'HALF_UP' CHECK (rounding_mode IN ('HALF_UP', 'FLOOR', 'CEILING'))`, `allow_late_fee_compounding BOOLEAN NOT NULL DEFAULT FALSE`, `max_total_discount_percent NUMERIC(5,2) NOT NULL DEFAULT 100.00 CHECK (max_total_discount_percent BETWEEN 0 AND 100)`.

### 2.5 `billing_periods`
- New table **`billing_periods`**:
  - `id UUID PRIMARY KEY`, `school_id UUID NOT NULL`, `academic_year_id UUID NOT NULL`, `period_code VARCHAR(30) NOT NULL`, `name VARCHAR(100) NOT NULL`, `period_type VARCHAR(20) NOT NULL CHECK (period_type IN ('MONTHLY', 'QUARTERLY', 'HALF_YEARLY', 'ANNUAL', 'EXAM_SPECIFIC', 'CUSTOM'))`, `start_date DATE NOT NULL`, `end_date DATE NOT NULL`, `due_date DATE NOT NULL`, `is_active BOOLEAN NOT NULL DEFAULT TRUE`, `created_by UUID NOT NULL`, `created_at TIMESTAMPTZ`, `updated_at TIMESTAMPTZ`.
  - Unique constraints: `(school_id, id)`, `UNIQUE (school_id, academic_year_id, period_code)`. Trigger verifying `start_date >= ay.start_date AND end_date <= ay.end_date` and `due_date >= start_date`.

### 2.6 `late_fee_rules` & `invoice_late_fee_applications`
- New table **`late_fee_rules`**:
  - `id UUID PRIMARY KEY`, `school_id UUID NOT NULL`, `rule_code VARCHAR(40) NOT NULL`, `name VARCHAR(120) NOT NULL`, `academic_year_id UUID`, `fee_head_id UUID`, `calculation_type VARCHAR(20) NOT NULL CHECK (calculation_type IN ('FIXED', 'PERCENTAGE', 'PER_DAY'))`, `rate_value NUMERIC(12,2) NOT NULL CHECK (rate_value >= 0)`, `grace_days SMALLINT NOT NULL DEFAULT 0 CHECK (grace_days >= 0)`, `max_late_fee NUMERIC(12,2) CHECK (max_late_fee IS NULL OR max_late_fee >= 0)`, `effective_from DATE`, `effective_to DATE`, `allow_compounding BOOLEAN NOT NULL DEFAULT FALSE`, `is_active BOOLEAN NOT NULL DEFAULT TRUE`, `created_by UUID NOT NULL`.
- New table **`invoice_late_fee_applications`**:
  - `id UUID PRIMARY KEY`, `school_id UUID NOT NULL`, `invoice_id UUID NOT NULL`, `late_fee_rule_id UUID NOT NULL`, `application_period_key VARCHAR(40) NOT NULL`, `base_amount NUMERIC(12,2) NOT NULL`, `fine_amount NUMERIC(12,2) NOT NULL CHECK (fine_amount > 0)`, `applied_by UUID NOT NULL`, `applied_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP`.
  - `UNIQUE (school_id, invoice_id, late_fee_rule_id, application_period_key)` preventing duplicate late fee charges for the same invoice/rule/period.

### 2.7 `invoice_generation_batches`, `fee_invoices` & `fee_invoice_items` Hardening
- New table **`invoice_generation_batches`** (two-phase bulk preview/confirm + single/bulk idempotency tracking):
  - `id UUID PRIMARY KEY`, `school_id UUID NOT NULL`, `academic_year_id UUID NOT NULL`, `class_id UUID`, `billing_period VARCHAR(30) NOT NULL`, `billing_period_id UUID`, `preview_hash VARCHAR(64) NOT NULL`, `preview_payload JSONB NOT NULL`, `preview_expires_at TIMESTAMPTZ NOT NULL`, `idempotency_key VARCHAR(120)`, `status VARCHAR(20) NOT NULL DEFAULT 'PREVIEWED' CHECK (status IN ('PREVIEWED', 'EXECUTED', 'EXPIRED', 'FAILED'))`, `generated_count INTEGER NOT NULL DEFAULT 0`, `skipped_count INTEGER NOT NULL DEFAULT 0`, `created_by UUID NOT NULL`, `executed_at TIMESTAMPTZ`, `created_at TIMESTAMPTZ`, `updated_at TIMESTAMPTZ`.
  - Partial `UNIQUE (school_id, idempotency_key) WHERE idempotency_key IS NOT NULL`.
- Extend **`fee_invoices`**:
  - `billing_period_id UUID`, `structure_set_id UUID`, `generation_batch_id UUID`, `idempotency_key VARCHAR(120)`, `pdf_file_id UUID REFERENCES files(school_id, id)` (`UNIQUE (school_id, idempotency_key) WHERE idempotency_key IS NOT NULL`).
- Extend **`fee_invoice_items`**:
  - `student_id UUID`, `academic_year_id UUID`, `billing_period VARCHAR(30)`, `source_structure_id UUID`, `source_assignment_id UUID`, `concession_snapshot JSONB NOT NULL DEFAULT '[]'::jsonb`, `is_active_charge BOOLEAN NOT NULL DEFAULT TRUE`.
  - Trigger syncing `(student_id, academic_year_id, billing_period)` from `fee_invoices` automatically when inserted, setting `is_active_charge = FALSE` if invoice status becomes `'VOID'`, and enforcing partial unique index:
    `CREATE UNIQUE INDEX uq_fii_active_student_year_period_head ON fee_invoice_items (school_id, student_id, academic_year_id, billing_period, fee_head_id) WHERE is_active_charge = TRUE;`
    guaranteeing **zero duplicate active charges** per `(student, academic_year, billing_period, fee_head)` even under concurrency, while preserving `test_04_financial.py` cleanly!
- Also create `rollbacks/017_billing_and_fee_extensions_rollback.sql` guarded against populated `017` billing records (`erp.allow_destructive_017_rollback = 'YES'`).

---

## 3. Invoice PDF Library Proposal (Section 8 & Section 15)

`requirements.txt` currently has no PDF generation package (`Pillow==13.0.0`, `openpyxl==3.1.5`, `Flask`, `psycopg2-binary`, `PyJWT`, `python-dotenv`, `gunicorn`).
- **Recommended Option A (`fpdf2`, e.g., `fpdf2>=2.8.0,<3.0.0`):** Pure Python, lightweight (~1 MB, zero native C/Cairo/Pango dependencies), fast (<10 ms per invoice PDF), small vector PDFs stored under `ERP_STORAGE_ROOT` with `files.owner_entity_type='INVOICE'` / `category='INVOICE_PDF'`, well within 1 CPU / 2 GB RAM constraints.
- **Alternative Option B (Zero new dependency):** Render invoice layout using already-installed `Pillow==13.0.0` and save via `Image.save(..., "PDF")`. Produces larger raster PDFs (~250–400 KB/invoice vs ~15 KB/invoice for `fpdf2`).

---

## 4. Proposed Step 8 RBAC Permission Matrix

Promote/add inside `SCHOOL_ACTIVE_PERMISSIONS`:
- `fees:heads:read`, `fees:heads:write`
- `fees:structures:read`, `fees:structures:write`
- `fees:assignments:read`, `fees:assignments:write`
- `fees:concessions:read`, `fees:concessions:write`, `fees:concessions:approve`
- `fees:policies:read`, `fees:policies:write`
- `billing:periods:read`, `billing:periods:write`
- `billing:late_fees:read`, `billing:late_fees:write`, `billing:late_fees:apply`
- `billing:invoices:read`, `billing:invoices:preview`, `billing:invoices:generate`, `billing:invoices:void`
- `reports:finance:read`

Proposed Role Assignments:
- **`TEACHER_ADMIN`:** All Step 8 permissions within school (`BILLING` + `REPORTS` + `FILES` entitlements enforced).
- **`CASHIER`:** Reference & operational billing permissions ONLY (`fees:heads:read`, `fees:structures:read`, `fees:assignments:read`, `fees:concessions:read`, `fees:policies:read`, `billing:periods:read`, `billing:late_fees:read`, `billing:invoices:read`, `billing:invoices:preview`, `billing:invoices:generate`). Blocked (`403`) from fee head/structure writes, student override writes, concession creation/approval, late-fee rule writes, invoice voiding, and restricted financial analytics unless explicitly granted.
- **`TEACHER` / `QR_STAFF` / `QR_OPERATOR`:** All Step 8 endpoints denied (`403`).
- **`SUPER_ADMIN`:** School billing endpoints denied (`403 SCHOOL_SCOPE_REQUIRED`).
