# Step 9C Final Acceptance Report — Single-Student Manual Payment Collection & History APIs

> **Scope:** Steps `9C.1`–`9C.7` (`erp_backend/` manual payment collection APIs + validation + documentation freeze)  
> **Acceptance Level:** **ACCEPTED AT LOCAL DEVELOPMENT LEVEL (STOPPED BEFORE STEP 9D — NOT PRODUCTION VERIFIED)**  
> **Schema Target:** `erp_db (001-019)` — Migrations & rollbacks `001`–`019` remain frozen (`0` schema changes in Step 9C)  
> **Backups Preserved (Scratch Storage):** `step9_backup_20261203_234201`, `step9c_backup_20261204_072330`, `step9c4_backup_20261206_044613`, `step9c5_backup_20261206_050025`, `step9c6h_backup_20261206_053000`

---

## 1. Final Accepted Verification Matrix

| Suite / Check | Command / Evidence | Final Observed Result |
| :--- | :--- | :--- |
| **Full Backend Pytest (`9C.6H`)** | `.\erp_backend\.venv\Scripts\python.exe -m pytest erp_backend\tests -v` | **`240 passed, 0 failed, 0 skipped`** (`240` collected in `300.94s`) |
| **Payment API Suite** | Subset of full backend run (`test_step9c_payments.py`) | **`81 passed, 0 failed, 0 skipped`** |
| **Infrastructure Suite (`9C.6H`)** | `.\erp_backend\.venv\Scripts\python.exe -m pytest erp_backend\tests\test_api_infrastructure.py -v` | **`8 passed, 0 failed`** (`7.49s`; `404`/`405`/`401` + unique route registration) |
| **Database Full Regression** | `C:\Python314\python.exe erp_database\tests\run_all_tests.py` *(prior unchanged DB schema)* | **`173 PASS, 0 FAIL, 0 SKIPPED, 5 historical PENDING`** (`SCRATCH_DROPPED=True`) |
| **Migration 019 Rollback Guards** | `C:\Python314\python.exe erp_database\tests\test_rollback_019_guards.py` *(unchanged)* | **`9/9` guard PASS** + exact 007 restoration |
| **Live HTTP Smoke (`127.0.0.1:5001`)** | `smoke_step9c6.py` + local legacy auth stub *(prior unchanged app code)* | **`20/20` scenarios PASS**; DB matched HTTP (`payments=3`, `sum=1100.00`, `receipts=3`) |
| **Concurrency & Atomic Rollback** | `ThreadPoolExecutor`+`Barrier` & commit-time fault injection (`test_collect_12`–`14`, `25`–`28`) | **PASS** (`[200, 201]`, `[201, 409]`, `409 DB_RULE_VIOLATION` full rollback) |
| **Python Compilation (`9C.6H`)** | `.\erp_backend\.venv\Scripts\python.exe -m compileall -q erp_backend\app erp_backend\tests` | **Exit `0`** |
| **Protected Baseline (`9C.6H`)** | SHA-256 compare vs `step9_protected_hashes_before.json` | **`7,432 / 7,432` matched** (`0` missing, `0` mismatched) |
| **Frozen Migration `019` SHA-256** | `019_payment_and_financial_extensions.sql` | `b73c76bf9ddf35eb8f17e83c843acebdcb75710117bb202fae5f21b290eaa48f` (MATCHED) |
| **Frozen Rollback `019` SHA-256** | `019_payment_and_financial_extensions_rollback.sql` | `903fe1a6bf87f085188aa1f093b378b4db6c39eda822a9e7d0c94107cd64d50b` (MATCHED) |
| **Scratch DB Cleanup (`9C.6H`)** | PostgreSQL `pg_database WHERE datname LIKE 'erp_test_%'` | **`0` leftover scratch DBs (`[]`)** |

---

## 2. Implemented & Verified Step 9C Endpoints (`7` Routes)

1. `GET /api/erp/payments/students/<student_id>/outstanding` (`payments:read`)
2. `POST /api/erp/payments/preview` (`payments:preview`)
3. `POST /api/erp/payments` (`payments:collect`)
4. `GET /api/erp/payments` (`payments:read`)
5. `GET /api/erp/payments/<payment_id>` (`payments:read`)
6. `GET /api/erp/payments/<payment_id>/allocations` (`payments:read`)
7. `GET /api/erp/payments/students/<student_id>/history` (`payments:read`)

All 7 routes enforce `@require_erp_auth`, `enforce_tenant_school_scope`, `@require_entitlement("PAYMENTS", domain_scope="ERP")`, manual recording policies (no gateways, no server PDFs), and cashier own-collection isolation (`TEACHER_ADMIN` school-wide; `CASHIER` own collections + student outstanding summary).

---

## 3. Known Limitations (Approved Scope Boundaries)

- Substring search filters (`payment_no`, `receipt_no`, `student_code`, `admission_no`) execute escaped case-insensitive `LIKE '%...%'` queries; UI should pair them with date/session filters above ~50k rows/school (no unapproved Migration `020` trigram indexes created).
- `CHEQUE` collection (`PAYMENT_MODE_UNAVAILABLE`), bounce, and clearance workflows belong to **Step 9F**.
- Receipt `document-data`, reprints, and receipt voiding belong to **Step 9E**.
- Multi-sibling combined payments and `student_advance_credits` collection/utilization belong to **Step 9D**.
- Local HTTP smoke tests used an isolated localhost legacy introspection stub; **not** a substitute for production verification against live `sdc_sso`.

---

## 4. Mandatory Production Blockers (Preserved)

1. **Mandatory Step 9E Historical Receipt Branding Retention Blocker:**  
   `SchoolSettingsService._is_branding_asset_referenced_in_history` (`erp_backend/app/services/school_settings_service.py:554–571`) checks only `fee_invoices.branding_snapshot` and **not** `receipts.branding_snapshot`. Before production cutover, Step 9E **must** preserve both database metadata (`is_deleted = FALSE`) and physical asset files in `ERP_STORAGE_ROOT` for logos referenced by historical receipts.
2. **Production Integration Blockers:**
   - Actual legacy authentication (`LEGACY_AUTH_INTROSPECTION_URL` against `sdc_sso` / `backend/`).
   - Production read-only legacy registry synchronization (`LEGACY_DB_READONLY_URL` + owner-confirmed test school codes).
   - Legacy attendance backend (`port 5000`) entitlement integration verification.
   - HTTPS, Nginx/Gunicorn production deployment & rate-limit validation.
   - Completion of remaining Step 9 financial lifecycle milestones (**9D** sibling/advance, **9E** receipts, **9F** cheques/refunds/reversals, **9G** reports/cashier closing, **9H** Step 9 acceptance).

---

## 5. Step 9D Readiness & Closeout Signoff

- Changes in Step `9C.7` are **strictly documentation-only** (zero edits to Python code, tests, migrations, rollbacks, `desktop_app/`, `mobile_app/`, `backend/`, or `attendance_db`).
- **Next Approved Milestone:** [STEP_9D_IMPLEMENTATION_HANDOFF.md](STEP_9D_IMPLEMENTATION_HANDOFF.md) (Step 9D — Sibling Payments & Advance Fee Management; awaits explicit user approval before starting `9D.1`).
