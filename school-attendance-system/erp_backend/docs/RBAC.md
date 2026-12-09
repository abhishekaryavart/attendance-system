# IndicPro ERP Role-Based Access Control (RBAC)

## 1. Architecture & Enforcement Flow

Every protected endpoint in `erp_backend/` enforces four layered checks on the **server side**:

1. **JWT Verification (`@require_erp_auth`):** Verifies `PyJWT` `HS256` signature, `iss`, `aud`, `exp`, `token_use="erp_access"`, and `identity_type`.
2. **Live Account & School Verification (`verify_active_erp_identity`):**
   - For school identities (`LEGACY_STAFF`, `ERP_CASHIER`), queries `school_registry` and `staff_registry`/`erp_users` on **every request** so deactivated users or inactive schools are rejected immediately (`401`). Client-supplied role headers or forged claims are overridden by the live database role.
   - **Platform Super Admin (`PLATFORM_SUPER_ADMIN`):** Verified per request against `platform_super_admins` (`Migration 013`, including `status = 'active'` and monotonic `token_version`); legacy token exchange is rejected (`403 PLATFORM_LOGIN_REQUIRED`).
3. **Tenant Scope Isolation (`enforce_tenant_school_scope`):**
   - Rejects platform identities attempting school endpoints (`403 SCHOOL_SCOPE_REQUIRED`).
   - Rejects any mismatched `school_id` in path, query string, or JSON body (`403 CROSS_TENANT_FORBIDDEN` + `CROSS_TENANT_ACCESS_BLOCKED` audit entry).
4. **Default-Deny Role & Granular Permission Check (`@require_permissions(..., scope=...)`):**
   - Defined centrally in [permissions.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/auth/permissions.py).
   - Unknown roles fail closed (`403 UNKNOWN_ROLE`).
   - Unknown permissions fail closed (`403 UNKNOWN_PERMISSION`).
   - Platform scope permissions strictly require `PLATFORM_SUPER_ADMIN` (`school_id IS NULL`).
   - School scope permissions strictly require school-scoped identities (`LEGACY_STAFF` or `ERP_CASHIER`).
5. **Module, Feature & Scoped Subscription Gate (`@require_entitlement`):** Enforced after RBAC via `EntitlementService`.

---

## 2. Active Step 5 Role-Permission Matrix

| Permission Identifier | Scope | `SUPER_ADMIN` | `TEACHER_ADMIN` | `QR_OPERATOR` | `TEACHER` | `QR_STAFF` | `CASHIER` | `ACCOUNTANT` | `TRANSPORT_MANAGER` | `LIBRARIAN` | Unknown Role |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `platform:schools:read` | Platform | YES | - | - | - | - | - | - | - | - | DENY |
| `platform:schools:write` | Platform | YES | - | - | - | - | - | - | - | - | DENY |
| `platform:subscriptions:read` | Platform | YES | - | - | - | - | - | - | - | - | DENY |
| `platform:subscriptions:write` | Platform | YES | - | - | - | - | - | - | - | - | DENY |
| `platform:modules:read` | Platform | YES | - | - | - | - | - | - | - | - | DENY |
| `platform:modules:write` | Platform | YES | - | - | - | - | - | - | - | - | DENY |
| `platform:features:read` | Platform | YES | - | - | - | - | - | - | - | - | DENY |
| `platform:features:write` | Platform | YES | - | - | - | - | - | - | - | - | DENY |
| `platform:access:read` | Platform | YES | - | - | - | - | - | - | - | - | DENY |
| `platform:audit:read` | Platform | YES | - | - | - | - | - | - | - | - | DENY |
| `school:access:read` | School | - | YES | YES | YES | YES | YES | YES | YES | YES | DENY |
| `school:cashiers:read` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `school:cashiers:create` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `school:cashiers:update` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `school:cashiers:status` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `school:cashiers:password_reset` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `school:audit:read` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `academics:sessions:read` | School | - | YES | - | YES | - | YES | - | - | - | DENY |
| `academics:sessions:create` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `academics:sessions:update` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `academics:sessions:activate` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `academics:sessions:close` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `academics:classes:read` | School | - | YES | - | YES | - | YES | - | - | - | DENY |
| `academics:classes:manage` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `academics:sections:read` | School | - | YES | - | YES | - | YES | - | - | - | DENY |
| `academics:sections:manage` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `academics:subjects:read` | School | - | YES | - | YES | - | YES | - | - | - | DENY |
| `academics:subjects:manage` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `academics:assignments:read` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `academics:assignments:manage` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `academics:assignments:read_own` | School | - | YES | - | YES | - | - | - | - | - | DENY |
| `academics:configuration:read` | School | - | YES | - | YES | - | YES | - | - | - | DENY |
| `admissions:read` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `admissions:create` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `admissions:review` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `admissions:approve` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `admissions:reject` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `students:read` | School | - | YES | - | SCOPED | - | MINIMAL | - | - | - | DENY |
| `students:update` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `students:medical:read` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `students:medical:manage` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `students:identifiers:read` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `students:identifiers:manage` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `students:documents:manage` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `students:guardians:read` | School | - | YES | - | - | - | MINIMAL | - | - | - | DENY |
| `students:guardians:manage` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `students:enrollments:read` | School | - | YES | - | SCOPED | - | MINIMAL | - | - | - | DENY |
| `students:enrollments:manage` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `students:import:preview` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `students:import:execute` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `students:promotion:preview` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `students:promotion:execute` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `students:lifecycle:manage` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `files:read` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `files:upload` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `files:delete` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `fees:heads:read`, `fees:structures:read`, `fees:assignments:read`, `fees:concessions:read`, `fees:policies:read`, `billing:periods:read`, `billing:late_fees:read` | School | - | YES | - | - | - | YES | - | - | - | DENY |
| `fees:heads:write`, `fees:structures:write`, `fees:assignments:write`, `fees:concessions:write`, `fees:concessions:approve`, `fees:policies:write`, `billing:periods:write`, `billing:late_fees:write`, `billing:late_fees:apply`, `billing:invoices:bulk_generate`, `billing:invoices:void`, `reports:finance:read` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `billing:invoices:read`, `billing:invoices:preview`, `billing:invoices:generate`, `billing:invoices:pdf` | School | - | YES | - | - | - | MINIMAL_STMT | - | - | - | DENY |
| `school:settings:read`, `school:settings:write`, `school:branding:read`, `school:branding:write`, `school:signatories:manage` | School | - | YES | - | - | - | - | - | - | - | DENY |
| `payments:read`, `payments:preview`, `payments:collect` | School | - | YES | - | - | - | OWN_COLLECTIONS | - | - | - | DENY |

> `SCOPED`: `TEACHER` sees minimal fields strictly for students in assigned sections/subjects. `MINIMAL`: `CASHIER` sees minimal non-document profile/guardian fields only. `MINIMAL_STMT`: `CASHIER` accesses read-only fee references, single invoice preview/generate, authorized `/invoices/<id>/document-data`, and limited `/students/<id>/statement` (omitting internal ledger & school financial reports). `OWN_COLLECTIONS`: `CASHIER` can view student outstanding dues, preview/collect payments (`PAYMENTS` `ERP` scope), and read **only their own** payment history/details/allocations (`403` on explicit `cashier_id` filter; `404` on another cashier's payment). Platform identities (`SUPER_ADMIN`) have **no automatic access** to school endpoints or school business data (`/api/erp/school/*`, `/api/erp/academics/*`, `/api/erp/admissions/*`, `/api/erp/students/*`, `/api/erp/guardians/*`, `/api/erp/enrollments/*`, `/api/erp/files/*`, `/api/erp/billing/*`, `/api/erp/payments/*` return `403`). Platform administrators inspect entitlements solely through `/api/erp/platform/schools/<school_id>/effective-access`.

---

## 3. Reserved Future Permission Namespaces (Unimplemented Business Modules)

Defined in `FUTURE_PERMISSION_NAMESPACES` inside `app/auth/permissions.py` for upcoming roadmap steps (no business endpoints implemented yet):
- `student_attendance`: `attendance:student:read`, `attendance:student:mark`
- `exams`: `exams:schedules:read`, `exams:schedules:write`, `exams:marks:read`, `exams:marks:write`
- `admit_cards`: `admit_cards:read`, `admit_cards:issue`, `admit_cards:override_fee_gate`
- `fees`: `fees:adjustments:write`, `fees:writeoffs:approve`
- `billing`: `billing:credit_notes:write`, `billing:reversals:create`
- `payments`: `payments:receipts:read` (Step 9E), `payments:refunds:create` (Step 9F), `payments:advance:utilize` (Step 9D) *(Note: `payments:read`, `payments:preview`, and `payments:collect` moved into `SCHOOL_ACTIVE_PERMISSIONS` in Step 9C; legacy `payments:collect` entry remains listed in `FUTURE_PERMISSION_NAMESPACES` only until Step 9D–9F cleanup if needed).*
- `accounts`: `accounts:ledger:read`, `accounts:reconcile`
- `transport`: `transport:routes:read`, `transport:routes:write`, `transport:assignments:write`
- `library`: `library:catalog:read`, `library:circulation:write`
- `reports`: `reports:attendance:read`, `reports:export`

---

## 4. Schema Gap Note (Dynamic DB-Backed Custom Permissions)

The current `erp_database` schema (`001`–`019`, frozen) contains no `roles`, `permissions`, or `role_permissions` tables; RBAC policies are code-defined and version-controlled in `app/auth/permissions.py`. Step 7 activated `admissions:*`, `students:*`, and `files:*`; Step 8/8H activated `fees:*`, `billing:*` (except Step 9 credit-notes/reversals), and `reports:finance:read`; Step 8I activated `school:settings:*`, `school:branding:*`, and `school:signatories:manage`; Step 9C activated `payments:read`, `payments:preview`, and `payments:collect` inside `SCHOOL_ACTIVE_PERMISSIONS`. If runtime per-school custom permission overrides are needed in future phases, an additive migration (`roles` / `permissions` / `role_permissions`) must be approved first.

