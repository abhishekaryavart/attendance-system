# IndicPro ERP Backend API Reference (Steps 3–9C)

- **Base URL (Development):** `http://127.0.0.1:5001`
- **Approved API Prefix:** `/api/erp/`
- **Legacy Attendance Backend:** Unchanged on port `5000`

---

## Standard JSON Envelopes

### Success Response
```json
{
  "success": true,
  "message": "Operation successful",
  "data": {},
  "request_id": "generated-or-echoed-request-id"
}
```

### Error Response
```json
{
  "success": false,
  "error": {
    "code": "ERROR_CODE",
    "message": "Safe error message"
  },
  "request_id": "generated-or-echoed-request-id"
}
```

---

## Infrastructure Endpoints (Step 3)

- `GET /api/erp/health` — Database-independent liveness (`200 OK`)
- `GET /api/erp/ready` — Database + migration + core schema readiness (`200 OK` / `503 Service Unavailable`)
- `GET /api/erp/version` — Centralized version metadata (`0.1.0`, `200 OK`)

---

## Authentication Endpoints (Step 4 + Step 5I)

### 1. `POST /api/erp/auth/super-admin/login`

Authenticates an independent `platform_super_admins` account (`{"username", "password"}`) and issues a 15-minute `PLATFORM_SUPER_ADMIN` ERP JWT carrying mandatory `tv` (`token_version`) and `school_id: null`. Protected by `BoundedAuthRateLimiter` (`429 RATE_LIMIT_EXCEEDED`).

- **Responses:** `200 OK`, `401 INVALID_CREDENTIALS`, `429 RATE_LIMIT_EXCEEDED`.

### 2. `POST /api/erp/auth/exchange`

Exchanges a verified **school-scoped** legacy attendance JWT (`TEACHER`, `QR_STAFF`, `TEACHER_ADMIN`, `QR_OPERATOR`) for a 15-minute `LEGACY_STAFF` ERP access token. Rejects legacy `SUPER_ADMIN` / `school_id=None` privilege escalation with `403 PLATFORM_LOGIN_REQUIRED`. Protected by `BoundedAuthRateLimiter`.

### 3. `POST /api/erp/auth/cashier/login`

Authenticates an ERP-native cashier (`erp_users`) with JSON `{"username": "...", "password": "..."}`. Issues an `ERP_CASHIER` JWT carrying `tv` (`token_version`). Protected by bounded per-IP and composite `(ip, username)` rate limiting (`429 RATE_LIMIT_EXCEEDED` with `Retry-After`).

- **Responses:**
  - `200 OK`: `{ "access_token": "...", "token_type": "Bearer", "expires_in": 900, "identity": { "user_id", "school_id", "school_code", "identity_type": "ERP_CASHIER", "role", "user_code", "full_name", "token_version" } }`
  - `401 Unauthorized`: Generic `{"code": "INVALID_CREDENTIALS", "message": "Invalid username or password."}` (prevents enumeration)
  - `429 Too Many Requests`: `RATE_LIMIT_EXCEEDED`

### 4. `GET /api/erp/auth/me`

Protected by `@require_erp_auth`. Returns minimal authenticated ERP identity (`identity`) across `PLATFORM_SUPER_ADMIN`, `ERP_CASHIER`, and `LEGACY_STAFF` after checking revocation, live DB status, and `token_version`.

### 5. `POST /api/erp/auth/logout`

Protected by `@require_erp_auth`. Revokes **only** the verified currently presented ERP JWT (`jti` stored in `erp_revoked_tokens`), leaving other active sessions unaffected. Repeated logout with the same token returns `401 TOKEN_REVOKED`.

### 6. `POST /api/erp/auth/logout-all`

Protected by `@require_erp_auth`. Atomically increments `token_version` for versioned self-managed ERP accounts (`PLATFORM_SUPER_ADMIN`, `ERP_CASHIER`), invalidating all active sessions for that account. Rejects `LEGACY_STAFF` (`400 LOGOUT_ALL_UNSUPPORTED_FOR_LEGACY_IDENTITY`).

---

## Platform Super Admin Endpoints (Step 5)

All `/api/erp/platform/*` endpoints require a `PLATFORM_SUPER_ADMIN` ERP JWT (`@require_super_admin`); school-scoped users receive `403 Forbidden`.

- `GET /api/erp/platform/catalog?include_deprecated=false`
  - Returns ERP modules (including `subscription_scope`) and features (`STAFF_ATTENDANCE` + 6 features, plus ERP modules/features).
- `GET /api/erp/platform/schools/<school_id>/subscriptions?scope=ATTENDANCE|ERP`
  - Lists subscriptions for a school, optionally filtered by `ATTENDANCE` or `ERP` scope.
- `POST /api/erp/platform/schools/<school_id>/subscriptions`
  - Creates a scoped subscription (`subscription_scope`, `plan_code`, `plan_name`, `starts_at`, `ends_at`, optional `status`, `grace_ends_at`, `grace_policy`, `max_students`, `max_staff`, `notes`). Enforces one live (`TRIAL`/`ACTIVE`/`GRACE`) subscription per `(school_id, subscription_scope)`.
- `PATCH /api/erp/platform/schools/<school_id>/subscriptions/<subscription_id>`
  - Updates subscription status, windows, `grace_policy`, limits, or notes.
- `GET /api/erp/platform/schools/<school_id>/modules`
  - Lists school module configuration (effective and override state).
- `PUT /api/erp/platform/schools/<school_id>/modules/<module_key>`
  - Enables or disables a module for a school (`{"is_enabled": bool}`). Allows toggling `is_core = TRUE` modules (`STAFF_ATTENDANCE`, etc.); rejects deprecated modules (`QR_ATTENDANCE`, `FACE_ATTENDANCE`) with `400`.
- `PUT /api/erp/platform/schools/<school_id>/features/<feature_key>`
  - Enables or disables a feature and optional `config` (`{"is_enabled": bool, "config": {...}}`).
- `GET /api/erp/platform/schools/<school_id>/effective-access`
  - Computes combined effective access across `ATTENDANCE`, `ERP`, modules, and child features for administrative inspection.
- `GET /api/erp/platform/audit-logs?limit=50&offset=0`
  - Retrieves paginated `platform_audit_logs` (`limit` 1..200, `offset` 0..100000).

---

## School-Scoped Endpoints (Step 5 + Step 5H)

All `/api/erp/school/*` endpoints require a school-scoped ERP JWT (`LEGACY_STAFF` or `ERP_CASHIER`), enforce granular permissions via `@require_permissions(..., scope="school")`, and enforce tenant isolation (`enforce_tenant_school_scope` rejects cross-tenant `school_id` spoofing with `403 CROSS_TENANT_FORBIDDEN` + audit log).

- `GET /api/erp/school/effective-access` *(`school:access:read`)*
  - Returns effective access across `ATTENDANCE` and `ERP` subscription scopes, modules (`STAFF_ATTENDANCE`, `STUDENT_ATTENDANCE`, etc.), and features for the authenticated caller's school.
- `GET /api/erp/school/cashiers` *(`school:cashiers:read` + `@require_entitlement("STAFF", domain_scope="ERP")`)*
  - Lists school cashier accounts in `erp_users`.
- `GET /api/erp/school/cashiers/<cashier_id>` *(`school:cashiers:read` + `@require_entitlement("STAFF", domain_scope="ERP")`)*
  - Retrieves an individual cashier strictly within the caller's school (`404` across schools; never returns `password_hash`).
- `POST /api/erp/school/cashiers` *(`school:cashiers:create` + `@require_entitlement("STAFF", domain_scope="ERP")`)*
  - Provisions a cashier account (`{"full_name", "mobile", "password", "email"?}`) with `IDGenerator` `CASHIER` user code.
- `PATCH /api/erp/school/cashiers/<cashier_id>` *(`school:cashiers:update` + `@require_entitlement("STAFF", domain_scope="ERP")`)*
  - Updates permitted profile fields (`full_name`, `mobile`, `email`). Rejects disallowed/escalation fields (`role`, `school_id`, `user_code`, `status`, etc.) with `400`.
- `PATCH /api/erp/school/cashiers/<cashier_id>/status` *(`school:cashiers:status` + `@require_entitlement("STAFF", domain_scope="ERP")`)*
  - Updates cashier status (`active`, `inactive`, `suspended`) strictly within the caller's school.
- `POST /api/erp/school/cashiers/<cashier_id>/activate` & `/deactivate` *(`school:cashiers:status` + `@require_entitlement("STAFF", domain_scope="ERP")`)*
  - Convenience actions to activate or deactivate a cashier; deactivation immediately causes existing access tokens to fail `@require_erp_auth` (`401`).
- `POST /api/erp/school/cashiers/<cashier_id>/reset-password` *(`school:cashiers:password_reset` + `@require_entitlement("STAFF", domain_scope="ERP")`)*
  - Resets cashier password (`{"new_password": "..."}`, >= 8 chars), immediately rejecting the old password on login (`401`). *(Immediate revocation of pre-reset active JWTs requires an approved `token_version` migration.)*
- `GET /api/erp/school/audit-logs?limit=50&offset=0` *(`school:audit:read`)*
  - Retrieves school-scoped `erp_audit_logs` (`limit` 1..200, `offset` 0..100000).

---

## Academic Management Endpoints (Step 6)

All `/api/erp/academics/*` endpoints require a school-scoped ERP JWT, granular `@require_permissions(..., scope="school")`, `enforce_tenant_school_scope`, and `@require_entitlement("SCHOOL", domain_scope="ERP")`.

### Academic Sessions (`academic_years`)
- `GET /api/erp/academics/sessions?status=UPCOMING|ACTIVE|CLOSED|HISTORICAL&limit=50&offset=0` *(`academics:sessions:read`)*
- `POST /api/erp/academics/sessions` *(`academics:sessions:create`)* — Requires `year_code`, `name`, `start_date`, `end_date` (`end_date > start_date`); optional `status` (`UPCOMING` or `ACTIVE`, `is_current` always starts `FALSE`).
- `GET /api/erp/academics/sessions/current` *(`academics:sessions:read`)* — Returns current active session (`404 NO_CURRENT_SESSION` if unset).
- `GET /api/erp/academics/sessions/<session_id>` *(`academics:sessions:read`)*
- `PATCH /api/erp/academics/sessions/<session_id>` *(`academics:sessions:update`)* — Updates `year_code`, `name`, `start_date`, `end_date`; rejects `CLOSED` sessions (`409 SESSION_CLOSED`) and mass-assigned `is_current`/`status`.
- `POST /api/erp/academics/sessions/<session_id>/activate` *(`academics:sessions:activate`)* — Atomically sets `status='ACTIVE', is_current=TRUE` with school row lock; returns `409 ACTIVE_SESSION_ALREADY_EXISTS`, `409 SESSION_ALREADY_ACTIVE`, or `409 SESSION_CLOSED`.
- `POST /api/erp/academics/sessions/<session_id>/close` *(`academics:sessions:close`)* — Sets `status='CLOSED', is_current=FALSE` while preserving historical records.

### Classes & Sections (`classes`, `sections`)
- `GET /api/erp/academics/classes?is_active=true|false&limit=50&offset=0` *(`academics:classes:read`)*
- `POST /api/erp/academics/classes` *(`academics:classes:manage`)* — Requires `class_code` (uppercased), `name`; optional `numeric_order`, `is_active`.
- `GET /api/erp/academics/classes/<class_id>` *(`academics:classes:read`)*
- `PATCH /api/erp/academics/classes/<class_id>` *(`academics:classes:manage`)*
- `GET /api/erp/academics/classes/<class_id>/sections?is_active=true|false` *(`academics:sections:read`)*
- `GET /api/erp/academics/class-progression` *(`academics:classes:read`)* — Returns class progression map (`next_class_id`, `is_terminal`, `progression_state`) and graph validation summary.
- `PATCH /api/erp/academics/classes/<class_id>/progression` *(`academics:classes:manage`)* — Updates `next_class_id` and/or `is_terminal` (`409 PROGRESSION_CYCLE_DETECTED`, `400 TERMINAL_WITH_NEXT_CLASS`, `400 INACTIVE_PROGRESSION_TARGET`).
- `POST /api/erp/academics/class-progression/validate` *(`academics:classes:read`)* — Validates complete school progression graph without inferring next classes from `numeric_order` or names.
- `GET /api/erp/academics/sections?class_id=...&is_active=true|false` *(`academics:sections:read`)*
- `POST /api/erp/academics/sections` *(`academics:sections:manage`)* — Requires `class_id` (active class in caller's school), `name`; optional `capacity` (`1..500`), `is_active`.
- `GET /api/erp/academics/sections/<section_id>` *(`academics:sections:read`)*
- `PATCH /api/erp/academics/sections/<section_id>` *(`academics:sections:manage`)*

### Subjects & Class-Subject Mappings (`subjects`, `class_subjects`)
- `GET /api/erp/academics/subjects?subject_type=CORE|ELECTIVE|LAB|ACTIVITY&is_active=true|false` *(`academics:subjects:read`)*
- `POST /api/erp/academics/subjects` *(`academics:subjects:manage`)*
- `GET /api/erp/academics/subjects/<subject_id>` *(`academics:subjects:read`)*
- `PATCH /api/erp/academics/subjects/<subject_id>` *(`academics:subjects:manage`)*
- `GET /api/erp/academics/class-subjects?academic_year_id=...&class_id=...&section_id=...&subject_id=...` *(`academics:classes:read`)*
- `POST /api/erp/academics/class-subjects` *(`academics:classes:manage`)* — Blocks closed sessions (`409 SESSION_CLOSED`) and inactive class/section/subject references (`400 INACTIVE_REFERENCE`).
- `PATCH /api/erp/academics/class-subjects/<mapping_id>` *(`academics:classes:manage`)* — Blocks closed sessions (`409 SESSION_CLOSED`) and prevents setting `is_mandatory=false` when referenced by `exam_schedules` (`409 REFERENCED_BY_EXAMS`).

### Teacher Assignments & Consolidated Configuration
- `GET /api/erp/academics/teacher-assignments` *(`academics:assignments:read`)* — Filterable by `assignment_type`, `academic_year_id`, `class_id`, `section_id`, `subject_id`, `teacher_id`, `status=ACTIVE|REPLACED|ENDED`, `include_history=true|false`.
- `GET /api/erp/academics/teacher-assignments/me` *(`academics:assignments:read_own`)* — Strictly returns authenticated teacher's own assignments & multi-year history (`include_history=true`).
- `GET /api/erp/academics/teacher-assignments/reconciliation` *(`academics:assignments:read`)* — Lists ambiguous legacy `sections.class_teacher_id` values awaiting explicit session reconciliation.
- `POST /api/erp/academics/teacher-assignments` *(`academics:assignments:manage`)* — Supports session-scoped `CLASS_TEACHER` (`academic_year_id` defaults to current session, `assigned_from`/`assigned_until`, supports `ACTIVE` & `UPCOMING`) and `SUBJECT_TEACHER`; enforces `staff_registry`/`staff_profiles` eligibility.
- `PATCH /api/erp/academics/teacher-assignments/<assignment_id>` *(`academics:assignments:manage`)* — Replaces (`REPLACED` history preserved + new `ACTIVE` row) or ends (`ENDED`, `teacher_id: null`) assignment; rejects `CLOSED` sessions (`409 SESSION_CLOSED`).
- `GET /api/erp/academics/configuration?academic_year_id=...` *(`academics:configuration:read`)* — Bounded school academic snapshot; omits teacher assignments for `CASHIER` and scopes `my_assignments` for `TEACHER`.

---

## Student Management Endpoints (Step 7)

All Step 7 endpoints require a school-scoped ERP JWT, granular `@require_permissions(..., scope="school")`, `enforce_tenant_school_scope`, bounded pagination (`default=50`, `max=100`), and `@require_entitlement(..., domain_scope="ERP")`.

### Admissions (`/api/erp/admissions/*`, `ADMISSION`; conversion & `direct_admit` also require `STUDENTS`)
- `GET /api/erp/admissions/applications?status=...&academic_year_id=...&applied_class_id=...&search=...` *(`admissions:read`)*
- `POST /api/erp/admissions/applications` *(`admissions:create`; `direct_admit=true` also checks `admissions:approve` + `students:enrollments:manage` + `STUDENTS`)*
- `GET/PATCH /api/erp/admissions/applications/<application_id>` *(`admissions:read` / `admissions:review`)*
- `POST .../submit`, `.../verify-documents`, `.../approve`, `.../reject` (requires `reason`), `.../withdraw`
- `POST /api/erp/admissions/applications/<application_id>/convert` *(`admissions:approve` + `students:enrollments:manage`)* — Atomic idempotent conversion (`201` created / `200` idempotent replay / `409` duplicate race).
- `GET/POST /api/erp/admissions/applications/<application_id>/documents` *(`admissions:read`/`review` + `files:read`/`upload` + `ADMISSION` + `FILES`)*
- `GET /api/erp/admissions/applications/<application_id>/identifiers` *(`students:identifiers:read`, `ADMISSION`)* — Raw `pen_number` & `apaar_id`.
- `GET/PUT /api/erp/admissions/applications/<application_id>/medical-profile` *(`admissions:read`/`review` + `students:medical:read`/`manage`, `ADMISSION`)*

### Students, Profiles, Photos, Private Files & Lifecycle (`/api/erp/students/*`, `/api/erp/files/*`, `STUDENTS` / `FILES`)
- `GET /api/erp/students?status=...&search=...&academic_year_id=...&class_id=...&section_id=...&sort_by=...&sort_dir=...` *(`students:read`; `TEACHER` scoped to assigned students; `TEACHER`/`CASHIER` minimal fields; general lists exclude medical & government IDs)*
- `GET /api/erp/students/<student_id>` *(`students:read`; masked `pen_number_masked`/`apaar_id_masked` for `TEACHER_ADMIN` only)*, `PATCH /api/erp/students/<student_id>` *(`students:update`; `admission_no` immutable once set)*
- `GET/PATCH /api/erp/students/<student_id>/identifiers` *(`students:identifiers:read`/`manage`, `STUDENTS`)*
- `GET/PUT /api/erp/students/<student_id>/medical-profile` *(`students:medical:read`/`manage`, `STUDENTS`)*
- `GET /api/erp/students/<student_id>/enrollments?academic_year_id=...&current_only=true|false` *(`students:enrollments:read`)*
- `GET/POST /api/erp/students/<student_id>/documents` & `POST /api/erp/students/<student_id>/photo` *(`files:read` / `students:documents:manage` + `files:upload` + `STUDENTS` + `FILES`; supports `PREVIOUS_MARKSHEET`, `ADDRESS_PROOF`, etc.)*
- `GET /api/erp/files/<file_id>/download` *(`files:read` + `FILES` + owner module `ADMISSION`/`STUDENTS`; serves `PRIVATE` files for `STUDENT`, `ADMISSION`, and `GUARDIAN` owners with `X-Content-Type-Options: nosniff` & `Cache-Control: private, no-store`)*
- `GET /api/erp/students/<student_id>/promotion-history` *(`students:read`; teacher-scoped)*
- `POST /api/erp/students/<student_id>/transfer`, `.../withdraw`, `.../graduate` *(`students:lifecycle:manage`; graduation requires configured terminal class `is_terminal=TRUE`)*

### Guardians & Siblings (`/api/erp/guardians/*`, `/api/erp/students/<student_id>/guardians*`, `STUDENTS`)
- `GET/POST /api/erp/guardians`, `GET/PATCH /api/erp/guardians/<guardian_id>` *(`students:guardians:read` / `manage`)*
- `GET /api/erp/guardians/<guardian_id>/documents`, `POST /api/erp/guardians/<guardian_id>/photo` *(`files:read`/`upload` + `students:guardians:manage` + `STUDENTS` + `FILES`)*
- `GET/POST /api/erp/students/<student_id>/guardians?include_history=true|false`, `PATCH /api/erp/students/<student_id>/guardians/<link_id>` *(supports `is_emergency_contact` & soft-end history preservation)*
- `GET /api/erp/students/<student_id>/siblings` *(`students:guardians:read`)*

### Enrollments (`/api/erp/enrollments/*`, `STUDENTS`)
- `GET/POST /api/erp/enrollments`, `GET/PATCH /api/erp/enrollments/<enrollment_id>` *(`students:enrollments:read` / `manage`)*

### Bulk Import & Promotion Rollover (`/api/erp/students/import/*`, `/api/erp/students/promotion/*`, `STUDENTS`)
- `GET /api/erp/students/import/template?format=csv|xlsx` *(`students:import:preview`)*
- `POST /api/erp/students/import/preview` *(`students:import:preview`)*, `POST /api/erp/students/import/execute` *(`students:import:execute`)*
- `GET /api/erp/students/import/<batch_id>`, `GET /api/erp/students/import/<batch_id>/errors` *(formula-neutralized CSV export)*
- `POST /api/erp/students/promotion/preview` *(`students:promotion:preview`)*, `POST /api/erp/students/promotion/execute` *(`students:promotion:execute`; HMAC preview token + Option A closed-source rollover)*

---

## 9. Step 8 — Billing, Concessions, Invoices, Late Fees & Client Document-Data (`/api/erp/billing/*`)

All `/api/erp/billing/*` endpoints enforce `@require_erp_auth`, school isolation, `ERP` subscription + `BILLING` module entitlement; `/reports/*` also enforces `REPORTS`, and `/invoices/<id>/document-data` enforces `BILLING.PDF_INVOICE`.

- **Fee Heads:** `GET /fee-heads`, `POST /fee-heads`, `GET /fee-heads/<id>`, `PATCH /fee-heads/<id>` *(`fees:heads:read|write`)*
- **Policy & Periods:** `GET/PUT /policy` *(`fees:policies:read|write`)*, `GET/POST /billing-periods` *(`billing:periods:read|write`)*
- **Fee Structures (Versioned):** `GET/POST /fee-structures`, `GET/PATCH /fee-structures/<id>`, `POST /fee-structures/<id>/revisions`, `POST /fee-structures/<id>/activate`, `POST /fee-structures/<id>/finalize`, `POST /fee-structures/<id>/archive` *(`fees:structures:read|write`)*
- **Student Assignments:** `GET/POST /student-fee-assignments`, `POST /student-fee-assignments/<id>/deactivate` *(`fees:assignments:read|write`)*
- **Concessions:** `GET/POST /concessions` *(`fees:concessions:read|write`)*, `POST /concessions/<id>/approve|reject|revoke` *(`fees:concessions:approve`)*
- **Late Fee Rules & Supplementary Application:** `GET/POST /late-fee-rules`, `PATCH /late-fee-rules/<id>` *(`billing:late_fees:read|write`)*, `POST /invoices/<id>/apply-late-fee` *(`billing:late_fees:apply`)*
- **Invoices & Statement:** `GET /invoices`, `GET /invoices/<id>`, `GET /students/<id>/statement` *(`billing:invoices:read`)*, `POST /invoices/preview` *(`billing:invoices:preview`)*, `POST /invoices/generate` *(`billing:invoices:generate`)*, `POST /invoices/bulk-preview` & `POST /invoices/bulk-generate` *(`billing:invoices:bulk_generate`)*, `POST /invoices/<id>/void` *(`billing:invoices:void`)*
- **Desktop Invoice Document Data (No Server PDF Rendering):** `GET /invoices/<id>/document-data` *(`billing:invoices:pdf` + `BILLING.PDF_INVOICE`; returns Decimal-safe immutable financial + frozen `branding_snapshot` school profile/logo payload + live outstanding summary for client PDF rendering; omits signatory file IDs/URLs)*
- **Reports:** `GET /reports/<report_name>` (`student_demand`, `class_outstanding`, `fee_head_demand`, `session_outstanding`, `student_outstanding`, `concession_summary`, `invoice_status_summary`; *`reports:finance:read` + `REPORTS` entitlement*)

---

## 10. Step 8I — School Settings, Centralized Branding & Private Signatories (`/api/erp/school/settings/*`)

All endpoints require a school-scoped ERP JWT (`TEACHER_ADMIN` only) and enforce `SHARED` entitlement (`SCHOOL`, `FILES` with `domain_scope="ANY"`, allowing schools with active `ATTENDANCE` **or** `ERP` subscriptions).

- **School Profile Settings:** `GET /api/erp/school/settings` *(`school:settings:read`)*, `PATCH /api/erp/school/settings` *(`school:settings:write`; validates 11-digit string `udise_code` preserving leading zeros, email, phones, `http(s)` website, year, structured address; rejects `school_code`/`status`/`approval_status`; tracks legacy-overridable edits in `erp_overridden_fields`)*
- **Legacy Registry Reset:** `POST /api/erp/school/settings/reset-legacy` *(`school:settings:write`; reads real `attendance_db.schools` via `LEGACY_DB_READONLY_URL`, clears overridden flags; fails safely `503` if unconfigured)*
- **Report Branding & Logo:** `GET/PATCH /api/erp/school/settings/report-branding` *(`school:branding:read|write`)*, `POST/DELETE /api/erp/school/settings/logo`, `GET /api/erp/school/settings/logo/download` *(`FILES` `ANY` + `SCHOOL` `ANY`)*
- **Restricted Signatory & Stamp Assets:** `GET/POST/DELETE /api/erp/school/settings/branding-assets/<asset_type>`, `GET .../download` (`asset_type` in `principal-signature`, `authorized-signature`, `school-stamp`; *strictly guarded by `school:signatories:manage` + full `erp_audit_logs`*)

---

## 11. Step 9C — Manual Payment Collection & History (`/api/erp/payments/*`)

All `/api/erp/payments/*` routes require `@require_erp_auth`, `enforce_tenant_school_scope`, `@require_entitlement("PAYMENTS", domain_scope="ERP")` (**never** `domain_scope="ANY"`), and strict manual recording (`ONLINE_GATEWAY` prohibited; `CHEQUE` deferred to Step 9F; no server-side receipt PDF generation). Allowed roles: `TEACHER_ADMIN` and `CASHIER` (`403` for `TEACHER`, `QR_STAFF`, `QR_OPERATOR`, `SUPER_ADMIN`). See [PAYMENT_COLLECTION_MANAGEMENT.md](PAYMENT_COLLECTION_MANAGEMENT.md), [PAYMENT_ALLOCATION_MANAGEMENT.md](PAYMENT_ALLOCATION_MANAGEMENT.md), [PAYMENT_METHOD_MANAGEMENT.md](PAYMENT_METHOD_MANAGEMENT.md), and [PAYMENT_HISTORY_MANAGEMENT.md](PAYMENT_HISTORY_MANAGEMENT.md).

- **Outstanding Dues (`payments:read`):** `GET /api/erp/payments/students/<student_id>/outstanding?limit=...&offset=...` *(paginated collectible invoices across current & previous sessions + full summary totals; active during `GRACE_READ_ONLY` & `BLOCK_BILLING`)*
- **Expiring Payment Preview (`payments:preview`):** `POST /api/erp/payments/preview` *(validates explicit invoice allocations, manual mode/references & `Decimal(12,2)`, executes under `REPEATABLE READ`, persists actor-bound `payment_preview_batches` with `state_fingerprint` & `preview_hash`, `64 KB` max body, `1..100` allocations; zero DB financial mutations)*
- **Atomic Payment Confirmation (`payments:collect`):** `POST /api/erp/payments` *(requires `preview_id`, `preview_hash`, `idempotency_key` / `Idempotency-Key`, `confirmed_received=true`; atomic `payment_idempotency_keys` reservation, UUID-ordered `FOR UPDATE` invoice lock, live `state_fingerprint` check, `IDGenerator` `PAYMENT`/`RECEIPT`, mixed-session `academic_year_id=NULL`, immutable `receipts` snapshots with `pdf_file_id=NULL`; returns `201` commit / `200` authorized idempotent replay / `409` stale or conflict)*
- **Payment History (`payments:read`):**
  - `GET /api/erp/payments` *(school-wide for `TEACHER_ADMIN`; SQL-enforced own collections only for `CASHIER`, blocking `cashier_id` filter with `403`)*
  - `GET /api/erp/payments/<payment_id>` & `GET /api/erp/payments/<payment_id>/allocations` *(`404` on cross-school or other-cashier records)*
  - `GET /api/erp/payments/students/<student_id>/history` *(full student `outstanding_summary` + actor-scoped `payments[]`)*
