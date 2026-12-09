# IndicPro ERP Module & Feature Control

## 1. Catalog Overview (`erp_database` Migration `012` + `seed.sql`)

### Active Modules (14 Active + 2 Deprecated Legacy Keys)
| Scope | Module Keys | Notes |
| :--- | :--- | :--- |
| **`ATTENDANCE`** | `STAFF_ATTENDANCE` | Unified Teacher & Staff Attendance (`is_core = TRUE`, `default_enabled = TRUE`, `sort_order = 50`). Separate from `STUDENT_ATTENDANCE`. |
| **`SHARED`** | `SCHOOL`, `STAFF`, `REPORTS`, `FILES` | Available when caller checks domain access against a valid `ATTENDANCE` or `ERP` subscription (`domain_scope` must be specified explicitly by endpoint decorators). |
| **`ERP`** | `STUDENT_ATTENDANCE`, `STUDENTS`, `ACADEMICS`, `EXAMS`, `ADMIT_CARD`, `FEES`, `BILLING`, `PAYMENTS`, `ACCOUNTS`, `TRANSPORT`, `LIBRARY` | Independent of `STAFF_ATTENDANCE`. |
| *(Deprecated / Inactive)* | `QR_ATTENDANCE`, `FACE_ATTENDANCE` | `is_active = FALSE`. Hidden from active catalog unless `?include_deprecated=true`, and rejected (`400 DEPRECATED_MODULE`) on direct toggle attempts. |

### Policy Decision on `modules.is_core`
- `modules.is_core` is informational metadata distinguishing baseline platform capabilities (such as `SCHOOL`, `STAFF`, `STAFF_ATTENDANCE`, `STUDENTS`, `FEES`, etc.) from add-on modules (`EXAMS`, `ADMIT_CARD`, `TRANSPORT`, `LIBRARY`, etc.).
- **Explicit Policy:** `is_core = TRUE` **does NOT prevent** an authorized `PLATFORM_SUPER_ADMIN` from disabling a module (including `STAFF_ATTENDANCE`) for a specific school via `PUT /api/erp/platform/schools/<school_id>/modules/<module_key>`.

---

## 2. Feature Catalog (14 Features)

### Under `STAFF_ATTENDANCE` (6 Features)
| Feature Key | Default for New Schools | Purpose |
| :--- | :--- | :--- |
| `DYNAMIC_QR_ATTENDANCE` | `TRUE` | QR code generation, display, and mobile QR scanning |
| `FACE_RECOGNITION_ATTENDANCE` | `TRUE` | Face recognition attendance marking |
| `ATTENDANCE_HISTORY` | `TRUE` | Today/history/summary attendance views |
| `ATTENDANCE_REPORTS` | `TRUE` | Daily/range/monthly reports & stats |
| `ATTENDANCE_EXPORT` | `TRUE` | Excel/PDF attendance and audit exports |
| `ATTENDANCE_SETTINGS` | `TRUE` | School & teacher timing configuration |

### Other ERP Features (8 Features)
`FEE_CONCESSION`, `ADVANCE_CREDIT`, `LATE_FEE`, `PARTIAL_PAYMENT`, `PAYMENT_REFUND`, `ADMIT_CARD_FEE_GATE`, `REPORT_EXPORT_PDF`, `REPORT_EXPORT_EXCEL` (parented under `FEES`, `BILLING`, `PAYMENTS`, `ADMIT_CARD`, and `REPORTS`).

---

## 3. Effective Access Evaluation Precedence

`EntitlementService.get_effective_access(school_id)` and `@require_entitlement(module_key, feature_key=..., domain_scope=...)` enforce strict layered gating:

1. **School Status:** `school_registry.status == 'ACTIVE'` (`403 SCHOOL_INACTIVE` otherwise).
2. **Module Active Flag:** Module must exist and have `is_active = TRUE` (`403 MODULE_UNAVAILABLE` otherwise).
3. **School Module Override:** `COALESCE(school_modules.is_enabled, modules.default_enabled) == TRUE` (`403 MODULE_DISABLED` otherwise).
4. **Scoped Subscription & Grace Policy:**
   - `ATTENDANCE` modules require valid `ATTENDANCE` subscription.
   - `ERP` modules require valid `ERP` subscription.
   - `SHARED` modules require an explicit `domain_scope` (`"ATTENDANCE"` or `"ERP"`) and valid subscription in that domain.
   - Active grace policies (`READ_ONLY`, `BLOCK_BILLING`, `LOCKED`) are checked against HTTP method and module key.
5. **Feature Parent-Child Rule:**
   - Feature must belong to the requested active parent module.
   - If the parent module is disabled or lacks a valid subscription, **every child feature under it effectively evaluates to `effective_enabled = FALSE`** (with `blocked_reason = PARENT_MODULE_DISABLED:<module_key>` or the parent subscription block reason), even if `school_features.is_enabled = TRUE`.
   - Finally, `COALESCE(school_features.is_enabled, features.default_enabled)` must be `TRUE` (`403 FEATURE_DISABLED` otherwise).

This allows Super Admins to cleanly configure:
- Attendance-only schools (`ATTENDANCE` sub only, `STAFF_ATTENDANCE` enabled)
- QR-only (`DYNAMIC_QR_ATTENDANCE = TRUE`, `FACE_RECOGNITION_ATTENDANCE = FALSE`)
- Face-only (`FACE_RECOGNITION_ATTENDANCE = TRUE`, `DYNAMIC_QR_ATTENDANCE = FALSE`)
- Both QR & Face enabled
- Selected ERP modules (toggle `school_modules` per module)
- Complete ERP + Attendance access (`ATTENDANCE` + `ERP` subscriptions)

---

## 4. Module & Feature Management Endpoints (`@require_super_admin`)

- `GET /api/erp/platform/catalog?include_deprecated=false`
- `GET /api/erp/platform/schools/<school_id>/modules`
- `PUT /api/erp/platform/schools/<school_id>/modules/<module_key>` (`{"is_enabled": bool}`)
- `PUT /api/erp/platform/schools/<school_id>/features/<feature_key>` (`{"is_enabled": bool, "config": {...}}`)
- `GET /api/erp/platform/schools/<school_id>/effective-access`
- `GET /api/erp/school/effective-access` *(available to any authenticated school-scoped ERP user for UI adaptation via `@require_erp_auth` + strict `enforce_tenant_school_scope`)*

