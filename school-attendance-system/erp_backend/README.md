# IndicPro ERP Backend (`erp_backend`)

Modular monolith backend foundation for the Multi-School ERP upgrade, running independently from the existing attendance backend (`backend/` on port `5000`) and legacy database (`attendance_db`).

---

## Architecture & Scope

- **API Prefix:** `/api/erp/`
- **Default Bind:** `127.0.0.1:5001`
- **Database:** Separate PostgreSQL database configured via `ERP_DATABASE_URL`
- **Legacy Sync DB:** Read-only PostgreSQL access via `LEGACY_DB_READONLY_URL` (`scripts/sync_legacy.py` only)
- **Resource Profile:** Tuned for `1 CPU`, `2 GB RAM`, `40 GB storage`

---

## Local Setup

```powershell
python -m venv erp_backend\.venv
.\erp_backend\.venv\Scripts\python.exe -m pip install -r erp_backend\requirements-dev.txt
```

Copy `erp_backend/.env.example` to `erp_backend/.env` for local runs (never commit real `.env` files).

---

## Migration & Sync Commands (Explicit Only)

```powershell
# Schema migrations & seed
.\erp_backend\.venv\Scripts\python.exe erp_backend\scripts\migrate.py status
.\erp_backend\.venv\Scripts\python.exe erp_backend\scripts\migrate.py apply
.\erp_backend\.venv\Scripts\python.exe erp_backend\scripts\migrate.py seed
.\erp_backend\.venv\Scripts\python.exe erp_backend\scripts\migrate.py verify

# Legacy registry synchronization (read-only against LEGACY_DB_READONLY_URL)
.\erp_backend\.venv\Scripts\python.exe erp_backend\scripts\sync_legacy.py --dry-run
.\erp_backend\.venv\Scripts\python.exe erp_backend\scripts\sync_legacy.py --schools
.\erp_backend\.venv\Scripts\python.exe erp_backend\scripts\sync_legacy.py --staff
.\erp_backend\.venv\Scripts\python.exe erp_backend\scripts\sync_legacy.py --all

# Independent Platform Super Admin provisioning & management (interactive getpass only)
.\erp_backend\.venv\Scripts\python.exe erp_backend\scripts\create_super_admin.py
.\erp_backend\.venv\Scripts\python.exe erp_backend\scripts\manage_super_admin.py list

# Bounded expired JWT revocation cleanup
.\erp_backend\.venv\Scripts\python.exe erp_backend\scripts\purge_revoked_tokens.py
```

---

## Startup & Test Commands

```powershell
# Local dev server (127.0.0.1:5001)
.\erp_backend\.venv\Scripts\python.exe erp_backend\run.py

# Backend pytest suite (240 tests, schema 001-019)
.\erp_backend\.venv\Scripts\python.exe -m pytest erp_backend\tests -v

# Step 2D + Migration 012–019 DB regression suite (173 PASS, 5 historical PENDING)
C:\Python314\python.exe erp_database\tests\run_all_tests.py

# Migration 019 dedicated financial tests (55 checks) & unconditional rollback guards (9 checks)
C:\Python314\python.exe erp_database\tests\test_13_migration_019.py
C:\Python314\python.exe erp_database\tests\test_rollback_019_guards.py
```

---

## Documentation Index

- [LEGACY_INTEGRATION_AUDIT.md](docs/LEGACY_INTEGRATION_AUDIT.md)
- [LEGACY_SYNC.md](docs/LEGACY_SYNC.md)
- [SUPER_ADMIN.md](docs/SUPER_ADMIN.md)
- [RBAC.md](docs/RBAC.md)
- [CASHIER_MANAGEMENT.md](docs/CASHIER_MANAGEMENT.md)
- [AUTHENTICATION.md](docs/AUTHENTICATION.md)
- [SUBSCRIPTION_MANAGEMENT.md](docs/SUBSCRIPTION_MANAGEMENT.md)
- [MODULE_FEATURE_CONTROL.md](docs/MODULE_FEATURE_CONTROL.md)
- [ATTENDANCE_ENTITLEMENT_INTEGRATION_PLAN.md](docs/ATTENDANCE_ENTITLEMENT_INTEGRATION_PLAN.md)
- [API_REFERENCE.md](docs/API_REFERENCE.md)
- [ARCHITECTURE.md](docs/ARCHITECTURE.md)
- [ID_GENERATOR.md](docs/ID_GENERATOR.md)
- [PENDING_BACKEND_CHECKS.md](docs/PENDING_BACKEND_CHECKS.md)
- [STEP_3_IMPLEMENTATION_REPORT.md](docs/STEP_3_IMPLEMENTATION_REPORT.md)
- [STEP_4_IMPLEMENTATION_REPORT.md](docs/STEP_4_IMPLEMENTATION_REPORT.md)
- [STEP_5_IMPLEMENTATION_REPORT.md](docs/STEP_5_IMPLEMENTATION_REPORT.md)
- [STEP_5H_ACCEPTANCE_REPORT.md](docs/STEP_5H_ACCEPTANCE_REPORT.md)
- [STEP_5I_ACCEPTANCE_REPORT.md](docs/STEP_5I_ACCEPTANCE_REPORT.md)
- [ACADEMIC_MANAGEMENT.md](docs/ACADEMIC_MANAGEMENT.md)
- [ACADEMIC_SESSION_LIFECYCLE.md](docs/ACADEMIC_SESSION_LIFECYCLE.md)
- [TEACHER_ASSIGNMENTS.md](docs/TEACHER_ASSIGNMENTS.md)
- [STEP_6_IMPLEMENTATION_REPORT.md](docs/STEP_6_IMPLEMENTATION_REPORT.md)
- [CLASS_PROGRESSION.md](docs/CLASS_PROGRESSION.md)
- [STEP_6I_FINAL_ACCEPTANCE_REPORT.md](docs/STEP_6I_FINAL_ACCEPTANCE_REPORT.md)
- [STUDENT_MANAGEMENT.md](docs/STUDENT_MANAGEMENT.md)
- [ADMISSION_MANAGEMENT.md](docs/ADMISSION_MANAGEMENT.md)
- [GUARDIAN_MANAGEMENT.md](docs/GUARDIAN_MANAGEMENT.md)
- [STUDENT_ENROLLMENT.md](docs/STUDENT_ENROLLMENT.md)
- [STUDENT_IMPORT.md](docs/STUDENT_IMPORT.md)
- [STUDENT_PROMOTION.md](docs/STUDENT_PROMOTION.md)
- [ACADEMIC_SESSION_ROLLOVER.md](docs/ACADEMIC_SESSION_ROLLOVER.md)
- [STUDENT_LIFECYCLE.md](docs/STUDENT_LIFECYCLE.md)
- [STEP_7_IMPLEMENTATION_REPORT.md](docs/STEP_7_IMPLEMENTATION_REPORT.md)
- [STEP_7H_ADMISSION_SCHEMA_AUDIT.md](docs/STEP_7H_ADMISSION_SCHEMA_AUDIT.md)
- [STUDENT_ADDRESS_MANAGEMENT.md](docs/STUDENT_ADDRESS_MANAGEMENT.md)
- [STUDENT_MEDICAL_PRIVACY.md](docs/STUDENT_MEDICAL_PRIVACY.md)
- [STUDENT_ADMISSION_FIELDS.md](docs/STUDENT_ADMISSION_FIELDS.md)
- [STEP_7I_FINAL_ACCEPTANCE_REPORT.md](docs/STEP_7I_FINAL_ACCEPTANCE_REPORT.md)
- [DEPENDENCY_AND_RESOURCE_POLICY.md](docs/DEPENDENCY_AND_RESOURCE_POLICY.md)
- [SCHOOL_SETTINGS_MANAGEMENT.md](docs/SCHOOL_SETTINGS_MANAGEMENT.md)
- [SCHOOL_BRANDING_MANAGEMENT.md](docs/SCHOOL_BRANDING_MANAGEMENT.md)
- [SCHOOL_SETTINGS_UI_FIELD_CONTRACT.md](docs/SCHOOL_SETTINGS_UI_FIELD_CONTRACT.md)
- [PRIVATE_FILE_STORAGE_POLICY.md](docs/PRIVATE_FILE_STORAGE_POLICY.md)
- [FEE_HEAD_MANAGEMENT.md](docs/FEE_HEAD_MANAGEMENT.md)
- [FEE_STRUCTURE_MANAGEMENT.md](docs/FEE_STRUCTURE_MANAGEMENT.md)
- [STUDENT_FEE_ASSIGNMENT.md](docs/STUDENT_FEE_ASSIGNMENT.md)
- [FEE_CONCESSION_MANAGEMENT.md](docs/FEE_CONCESSION_MANAGEMENT.md)
- [BILLING_AND_INVOICE_MANAGEMENT.md](docs/BILLING_AND_INVOICE_MANAGEMENT.md)
- [STUDENT_OUTSTANDING_MANAGEMENT.md](docs/STUDENT_OUTSTANDING_MANAGEMENT.md)
- [BILLING_REPORTS.md](docs/BILLING_REPORTS.md)
- [INVOICE_PDF_MANAGEMENT.md](docs/INVOICE_PDF_MANAGEMENT.md)
- [BILLING_UI_FIELD_CONTRACT.md](docs/BILLING_UI_FIELD_CONTRACT.md)
- [STEP_8_IMPLEMENTATION_REPORT.md](docs/STEP_8_IMPLEMENTATION_REPORT.md)
- [STEP_8I_FINAL_ACCEPTANCE_REPORT.md](docs/STEP_8I_FINAL_ACCEPTANCE_REPORT.md)
- [STEP_9_PROGRESS.md](docs/STEP_9_PROGRESS.md)
- [STEP_9B_FINAL_ACCEPTANCE_REPORT.md](docs/STEP_9B_FINAL_ACCEPTANCE_REPORT.md)
- [STEP_9B_DB_VALIDATION_REPORT.md](docs/STEP_9B_DB_VALIDATION_REPORT.md)
- [STEP_9C_IMPLEMENTATION_HANDOFF.md](docs/STEP_9C_IMPLEMENTATION_HANDOFF.md)
- [PAYMENT_COLLECTION_MANAGEMENT.md](docs/PAYMENT_COLLECTION_MANAGEMENT.md)
- [PAYMENT_ALLOCATION_MANAGEMENT.md](docs/PAYMENT_ALLOCATION_MANAGEMENT.md)
- [PAYMENT_METHOD_MANAGEMENT.md](docs/PAYMENT_METHOD_MANAGEMENT.md)
- [PAYMENT_HISTORY_MANAGEMENT.md](docs/PAYMENT_HISTORY_MANAGEMENT.md)
- [PAYMENT_UI_FIELD_CONTRACT.md](docs/PAYMENT_UI_FIELD_CONTRACT.md)
- [STEP_9C_IMPLEMENTATION_REPORT.md](docs/STEP_9C_IMPLEMENTATION_REPORT.md)
- [STEP_9C_VALIDATION_REPORT.md](docs/STEP_9C_VALIDATION_REPORT.md)
- [STEP_9C_FINAL_ACCEPTANCE_REPORT.md](docs/STEP_9C_FINAL_ACCEPTANCE_REPORT.md)
- [STEP_9D_IMPLEMENTATION_HANDOFF.md](docs/STEP_9D_IMPLEMENTATION_HANDOFF.md)
