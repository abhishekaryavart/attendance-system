# IndicPro ERP Subscription Management (Independent `ATTENDANCE` & `ERP` Scopes)

## 1. Dual Independent Subscription Scopes

Migration `012_attendance_module_control.sql` separates `school_subscriptions` into two independent licensing scopes per school (`uq_school_active_subscription_scope` on `(school_id, subscription_scope) WHERE status IN ('TRIAL', 'ACTIVE', 'GRACE')`):

| Scope | Covered Modules | Supported School Configurations |
| :--- | :--- | :--- |
| **`ATTENDANCE`** | `STAFF_ATTENDANCE` (Teacher & Staff QR/Face Attendance, History, Reports, Exports, Settings) + Attendance-scoped use of `SHARED` modules (`SCHOOL`, `STAFF`, `REPORTS`, `FILES`) | Attendance-only schools (`ATTENDANCE` active, `ERP` absent) |
| **`ERP`** | 11 ERP modules (`STUDENT_ATTENDANCE`, `STUDENTS`, `ACADEMICS`, `EXAMS`, `ADMIT_CARD`, `FEES`, `BILLING`, `PAYMENTS`, `ACCOUNTS`, `TRANSPORT`, `LIBRARY`) + ERP-scoped use of `SHARED` modules | Selected/full ERP schools with or without `ATTENDANCE` |

- Neither scope implies the other.
- An Attendance-only school retains access to `STAFF_ATTENDANCE` (subject to feature toggles) while all ERP endpoints (`STUDENT_ATTENDANCE`, `STAFF` ERP cashier operations, Fees, Billing, etc.) reject with `403 SUBSCRIPTION_INACTIVE`.
- Conversely, disabling/cancelling `ATTENDANCE` does not revoke `ERP` access.

---

## 2. Subscription Statuses & Time-Window Evaluation

`EntitlementService` evaluates each scope against current UTC timestamp (`now`) and `starts_at`, `ends_at`, `grace_ends_at`, `grace_policy`:

| DB `status` | Time Condition | Effective Status | Access Result |
| :--- | :--- | :--- | :--- |
| `TRIAL` / `ACTIVE` | `starts_at <= now <= ends_at` | `TRIAL` / `ACTIVE` | Full access (subject to module/feature enables) |
| `TRIAL` / `ACTIVE` | `ends_at < now <= grace_ends_at` | `GRACE` | Evaluated via `grace_policy` |
| `GRACE` | `grace_ends_at IS NULL` or `now <= grace_ends_at` | `GRACE` | Evaluated via `grace_policy` |
| `TRIAL` / `ACTIVE` / `GRACE` | `now < starts_at` | `NOT_STARTED` | Denied (`403 SUBSCRIPTION_INACTIVE`) |
| `TRIAL` / `ACTIVE` / `GRACE` | Past `ends_at` and `grace_ends_at` | `EXPIRED` | Denied (`403 SUBSCRIPTION_INACTIVE`) |
| `EXPIRED` / `SUSPENDED` / `CANCELLED` | Any | Same DB status | Denied (`403 SUBSCRIPTION_INACTIVE`) |

---

## 3. Grace Policies (`grace_policy`)

| `grace_policy` | Allowed Behavior During `GRACE` Window |
| :--- | :--- |
| **`READ_ONLY`** | `GET` / `HEAD` / `OPTIONS` reads permitted; all `POST` / `PUT` / `PATCH` / `DELETE` writes blocked (`403 SUBSCRIPTION_GRACE_READ_ONLY`). |
| **`BLOCK_BILLING`** | General ERP reads/writes permitted; writes (`POST`/`PUT`/`PATCH`/`DELETE`) targeting `BILLING` or `PAYMENTS` blocked (`403 SUBSCRIPTION_GRACE_BILLING_BLOCKED`). |
| **`LOCKED`** | All access blocked immediately (`403 SUBSCRIPTION_INACTIVE`, `blocked_reason = <SCOPE>_SUBSCRIPTION_GRACE_LOCKED`). |

---

## 4. Super Admin Management Endpoints

All subscription endpoints require `PLATFORM_SUPER_ADMIN` (`@require_super_admin`):
- `GET /api/erp/platform/schools/<school_id>/subscriptions?scope=ATTENDANCE|ERP`
- `POST /api/erp/platform/schools/<school_id>/subscriptions`
  - Required JSON fields: `subscription_scope` (`ATTENDANCE` | `ERP`), `plan_code`, `plan_name`, `starts_at`, `ends_at`
  - Optional: `status` (`TRIAL` | `ACTIVE` | `GRACE`, default `ACTIVE`), `grace_ends_at`, `grace_policy` (`READ_ONLY` | `BLOCK_BILLING` | `LOCKED`), `max_students`, `max_staff`, `notes`
  - Rejects creation of a second live (`TRIAL`/`ACTIVE`/`GRACE`) subscription in the same `(school_id, subscription_scope)` with `409 DUPLICATE_ACTIVE_SUBSCRIPTION` (and DB constraint backup).
- `PATCH /api/erp/platform/schools/<school_id>/subscriptions/<subscription_id>`
  - Mutable fields: `status`, `plan_code`, `plan_name`, `starts_at`, `ends_at`, `grace_ends_at`, `grace_policy`, `max_students`, `max_staff`, `notes`.

Every create/update emits an immutable entry in `platform_audit_logs`.

