# IndicPro ERP Backend Architecture (Steps 3–9C)

## 1. Modular Monolith Design

`erp_backend/` implements a layered Flask modular monolith separated from `backend/` (`port 5000`) and `attendance_db`:

```text
HTTP Request -> Middleware (Request ID, Duration Logging, Error Handlers, MAX_CONTENT_LENGTH)
             -> Blueprints (/api/erp/*, /api/erp/auth/*, /api/erp/platform/*, /api/erp/school/*,
                            /api/erp/academics/*, /api/erp/admissions/*, /api/erp/students/*,
                             /api/erp/guardians/*, /api/erp/enrollments/*, /api/erp/files/*, /api/erp/billing/*,
                             /api/erp/payments/*)
             -> Rate Limiter & Auth Pipeline (@require_erp_auth, erp_revoked_tokens, status, token_version)
             -> RBAC & Entitlements (@require_permissions, enforce_tenant_school_scope, @require_entitlement)
             -> Services (AuthenticationService, SuperAdminService, CashierService, SubscriptionService,
                          ModuleControlService, EntitlementService, IDGenerator, LegacySyncService,
                          AcademicSessionService, ClassService, SectionService, SubjectService,
                          AcademicMappingService, TeacherAssignmentService, AcademicConfigurationService,
                          FileStorageService, AdmissionService, StudentService, GuardianService,
                          MedicalProfileService, EnrollmentService, StudentImportService, StudentPromotionService,
                          FeeConfigurationService, ConcessionAssignmentService, InvoiceService,
                          LateFeeService, InvoiceDocumentService, BillingReportService,
                          SchoolBrandingService, SchoolSettingsService, PaymentService)
             -> Repositories (Parameterized SQL on Caller Cursor)
             -> DatabaseManager (Lazy ThreadedConnectionPool -> erp_db)
             -> LegacyDatabaseManager (CLI-only Lazy Read-Only Pool -> attendance_db via LEGACY_DB_READONLY_URL)
```

---

## 2. Transaction Ownership & Connection Pools

1. **`DatabaseManager`** (`erp_db`, `minconn=1`, `maxconn=3` per worker): lazy initialization, bounded semaphore wait (`ERP_DB_CONNECT_TIMEOUT`), explicit `transaction()` commit/rollback ownership, and automatic rollback/discard of broken sockets.
2. **`LegacyDatabaseManager`** (`attendance_db`, `minconn=1`, `maxconn=2`): used **only** by `scripts/sync_legacy.py` (never initialized on Flask startup), enforces `default_transaction_read_only=on`, `statement_timeout`, `SET TRANSACTION READ ONLY`, and SQL `SELECT`-only checks.
3. **Repositories & `IDGenerator.next_id(cur, ...)`:** operate strictly on the caller's cursor without committing independently.

---

## 3. Migration Management & Crash Safety

- `MigrationManager` dynamically discovers `^\d{3}_.*\.sql$` (`001`..`019`, all frozen) in `../erp_database/migrations/` and `../erp_database/seed.sql`, applying them with `pg_advisory_lock` and SHA-256 checksum verification in `erp_schema_migrations`.
- `SCHEMA_TARGET` (`app/version.py`) is `erp_db (001-019)`.
- `check_readiness()` validates all `19` discovered migrations, expected tables (including Migration `019` tables `payment_preview_batches`, `student_advance_credits`, `advance_credit_applications`, `cashier_daily_closings`), `school_subscriptions.subscription_scope`, `erp_users.token_version`, `classes.next_class_id` / `classes.is_terminal`, Migration `015`–`016` profile columns, Migration `017` billing schema, Migration `018` school settings/branding/snapshot columns, Migration `019` payment/receipt/refund extension columns (`MISSING_STEP9B_PAYMENT_COLUMNS`), and `active_entity_types >= 13` (12 seeded + `CASHIER_CLOSING`).

---

## 4. Production Compatibility & Prerequisites

| Item | Local Observed / Configured | Notes |
| :--- | :--- | :--- |
| Target Server Constraints | 1 CPU, 2 GB RAM, 40 GB storage | Lightweight modular monolith |
| Local Python Version | `3.14.6` (`erp_backend/.venv`) | Remote production Python version **NOT VERIFIED** |
| Dependencies (`requirements.txt`) | `Flask>=3.1.0,<4.0.0`, `psycopg2-binary>=2.9.9,<3.0.0`, `python-dotenv>=1.0.0,<2.0.0`, `PyJWT>=2.8.0,<3.0.0`, `openpyxl==3.1.5`, `Pillow==13.0.0`, `gunicorn>=22.0.0,<24.0.0` (Linux) | Lightweight server policy (`fpdf2` / PDF rendering offloaded to `desktop_app/`, see [DEPENDENCY_AND_RESOURCE_POLICY.md](DEPENDENCY_AND_RESOURCE_POLICY.md)) |
| Proposed Gunicorn Config | `-w 2 -k gthread --threads 4 -b 127.0.0.1:5001 wsgi:app` | Lazy pools avoid pre-fork socket sharing |
| Max DB Connections / Worker | `ERP_DB_POOL_MIN=1`, `ERP_DB_POOL_MAX=3` | Max 6 ERP DB connections across 2 workers |
| Legacy Prerequisites | `SELECT`-only role, reconciled local/prod drift (`app_sessions`, Face endpoints), Nginx HTTPS, rate limiting, exact `ERP_CONFIRMED_TEST_SCHOOL_CODES` | Required before production sync/cutover |


---

## Permanent Rule — Manual Payment Recording Only (Step 9+)

IndicPro School ERP is a **fee collection and financial record management system, not a payment processing platform.**

### Payment Modes (Recording-Only Options)

| Mode | Description |
| :--- | :--- |
| `CASH` | Parent pays cash to school. Cashier records manually. |
| `UPI` | Parent pays via school's external QR. Cashier manually confirms receipt and enters UTR. |
| `CHEQUE` | Physical cheque handed to school. Recorded in `PENDING` state; cleared/bounced after bank processing. |
| `BANK_TRANSFER`, `NEFT`, `RTGS`, `IMPS` | Manual bank transfer modes. Cashier records after confirming funds received. |
| `CARD` | Card terminal at school. Cashier records after physical terminal confirmation. |
| `OTHER` | Any other manual method. |

**None of these modes represent integrations.** They are human-entered records of payments already received through external channels.

### Strictly Prohibited in erp_backend/

- Payment gateways, gateway SDKs, merchant credentials (Razorpay, PhonePe, Paytm, Cashfree, Stripe, etc.)
- UPI payment APIs, banking APIs, card-network APIs
- Dynamic payment QR generation (attendance QR is a separate, unrelated system on `port 5000`)
- Payment webhooks, automated payment verification, automatic bank reconciliation
- Automatic online refund processing
- Any third-party payment processing dependency

### Architecture Boundary

```text
Parent pays school (external)
  → Cashier verifies receipt manually
    → Cashier records in IndicPro ERP (authenticated API)
      → Backend validates → records → allocates → issues receipt identifier
        → Desktop app renders PDF receipt (Step 13, client-side only)
```
