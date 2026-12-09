# Step 9C Implementation Report — Manual Payment Collection API (`erp_db` + `erp_backend`)

> **Completed:** 2026-12-06  
> **Checkpoints Covered:** `9C.1` (Architecture Audit) → `9C.2` (Outstanding Dues) → `9C.3` (Expiring Preview) → `9C.4` (Atomic Confirmation & Receipts) → `9C.5` (History, RBAC & Security) → `9C.6` & `9C.6H` (Full Regression & Infrastructure Test Update) → `9C.7` (Documentation & Step 9D Handoff).  
> **Final Local Status:** **ACCEPTED AT LOCAL DEVELOPMENT LEVEL (STOPPED BEFORE STEP 9D)** — `240/240` backend `pytest` PASS (`0` FAIL, `0` SKIPPED), `81/81` dedicated payment tests PASS, `8/8` infrastructure tests PASS, `173` DB checks PASS (`0` FAIL, `5` historical `PENDING`), `9/9` rollback guards PASS, `20/20` live HTTP smoke checks PASS, `7,432/7,432` protected file hashes matched, zero leftover scratch DBs.

---

## 1. Delivered Components (`9C.1`–`9C.7`)

1. **Repository (`[payment_repository.py](../app/repositories/payment_repository.py)`):** Parameterized school-scoped queries running strictly on caller cursors for student identity, current session/enrollment, pagination-independent outstanding summaries, deterministic `ORDER BY` outstanding invoices, `FOR UPDATE OF fi` locking, bounded `expire_stale_previews(..., limit=200)`, `payment_preview_batches` persistence, atomic `reserve_idempotency_key` (`ON CONFLICT DO NOTHING`), `payments`, append-only `payment_allocations`, `student_fee_ledger`, immutable `receipts` (`pdf_file_id=NULL`), batched allocation metadata, and SQL-level `CASHIER` history isolation.
2. **Service (`[payment_service.py](../app/services/payment_service.py)`):**
   - Strict `Decimal` (`NUMERIC(12,2)`) validation rejecting floats, excess decimals, `<=0`, overflow, sensitive fields (`PAN`/`CVV`/`PIN`/`OTP`/credentials), `ONLINE_GATEWAY`, and deferred `CHEQUE`.
   - `REPEATABLE READ` preview with `state_fingerprint` & `preview_hash`.
   - Atomic single-transaction confirmation revalidating active actor, reservation/replay idempotency (`200`/`201`/`403`/`409`), UUID-ordered invoice locks, `IDGenerator` (`PAYMENT`, `RECEIPT`), `SchoolBrandingService.build_invoice_snapshot_in_cursor` (`payment_snapshot`, `branding_snapshot`), mixed-session `academic_year_id=NULL` handling with per-invoice session ledger credits, and `erp_audit_logs`.
   - Actor-isolated history & allocation views separating immutable `original_amounts` / `original_allocated_amount` from live `current_financial_state` / `invoice_current_state`.
3. **API & RBAC Wiring:**
   - [payments.py](../app/api/payments.py): 7 routes under `/api/erp/payments` with `64 KB` body cap, `PAYMENTS` (`ERP`) entitlement, and granular `@require_permissions`.
   - [permissions.py](../app/auth/permissions.py) & [__init__.py](../app/__init__.py): Activated `payments:read`, `payments:preview`, `payments:collect` for `TEACHER_ADMIN` and `CASHIER`, wired `PaymentService` and `erp_payments` blueprint.
4. **Step 9C.6H Infrastructure Test Alignment:** Backed up (`step9c6h_backup_20261206_053000`) and updated [test_api_infrastructure.py](../tests/test_api_infrastructure.py) to replace outdated `"/api/erp/payments"` 404 placeholder with `"/api/erp/transport"`, assert zero `/api/v1/` or duplicate `(rule, method)` routes, and assert `401 AUTHENTICATION_REQUIRED` JSON envelopes on unauthenticated `GET`/`POST /api/erp/payments`.

---

## 2. Requirement-to-Test Traceability (`test_step9c_payments.py` `81/81` PASS + Smoke `20/20`)

| Area | Verified Scenarios |
| :--- | :--- |
| **Outstanding Dues (`9C.2`)** | Previous & current session totals (`test_outstanding_01`–`02`), pagination-independent summary, `DRAFT`/`VOID`/`PAID` exclusion, deterministic ordering, cross-school `404`, unauthorized roles `403`, disabled module `403`. |
| **Payment Preview (`9C.3`)** | Full/partial/multi-invoice/mixed-session preview, zero financial mutations (`test_preview_22`), bounded expiry cleanup (`LIMIT 200`), strict decimal & mode/reference validation, PAN/PIN/CVV/OTP rejection, `ONLINE_GATEWAY` & `CHEQUE` rejection, stale/cross-school/unowned invoice rejection. |
| **Atomic Confirmation (`9C.4`)** | Commit `201` + `{SCHOOL_CODE}-PAY`/`RCP` IDs (`pdf_file_id=NULL`), immutable `receipts` snapshots (`test_collect_08`), mixed-session `payments.academic_year_id=NULL` + per-invoice ledger credits (`test_collect_05`, `test_collect_24`), idempotent `200` replay + `replay_note` (`test_collect_10`), concurrent `[200, 201]` / `[201, 409]` (`test_collect_12`–`14`), stale/expired/actor/hash rejection (`test_collect_15`–`19`), collection without `PDF_RECEIPT` (`test_collect_22`), 4 mid-tx/deferred-commit rollbacks (`test_collect_25`–`28`), zero advance/sibling side effects (`test_collect_30`). |
| **History, RBAC & Security (`9C.5`)** | Admin school-wide vs Cashier own-only isolation (`test_history_01`–`06`), `403` on cashier `cashier_id` filter, `404` on other-cashier/cross-school detail & allocations, student history (`test_history_09`), search & session filters without duplicates (`test_history_10`–`17`), SQLi resistance (`test_history_26`), grace `READ_ONLY`/`BLOCK_BILLING` reads vs blocked writes (`test_history_23`). |

---

## 3. Resource & Compliance Verification

- **Database Query Plans (`EXPLAIN (ANALYZE, BUFFERS)`):** Outstanding dues (`0.129 ms`, `idx_fee_invoices_due_date`, `25 kB` sort memory); Payment list (`0.083 ms`, `idx_payments_school_paid_at` + `Incremental Sort`, `25 kB`).
- **Lightweight Server Budget:** `minconn=1`, `maxconn=3` bounded pool; zero background workers; zero PDF/Excel/gateway libs added (`requirements.txt` unchanged).
- **Mandatory Step 9E Production Blocker Documented:** `SchoolSettingsService._is_branding_asset_referenced_in_history` must check `receipts.branding_snapshot` (metadata + disk files) prior to production deployment.
