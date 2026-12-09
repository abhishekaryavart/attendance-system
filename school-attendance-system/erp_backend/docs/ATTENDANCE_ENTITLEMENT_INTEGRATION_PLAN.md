# Legacy Attendance Entitlement Integration Plan (Future Step)

> **IMPLEMENTATION STATUS: DESIGN PLAN ONLY — NOT IMPLEMENTED IN STEP 5**
>
> Per mandatory Step 5 preservation rules, `backend/` (`port 5000`), `database/` (`attendance_db`), and `desktop_app/` were **not modified** in Step 5. Legacy Teacher & Staff Attendance endpoints currently remain ungated on `erp_backend`. This document defines the exact integration plan to connect the legacy Attendance System to `erp_backend`'s Step 5 `STAFF_ATTENDANCE` module and `ATTENDANCE` subscription scope in a future approved phase.

---

## 1. Local Legacy Route Inventory & Target Feature Mapping

Based on inspection of `backend/routes/*.py`:

| Target `STAFF_ATTENDANCE` Feature Key | Discovered Local Legacy Route(s) | Source File | Notes / Future Gate |
| :--- | :--- | :--- | :--- |
| `DYNAMIC_QR_ATTENDANCE` | `POST /api/qr/generate`, `GET /api/qr/current` | `backend/routes/qr_routes.py` | Require `STAFF_ATTENDANCE` + `DYNAMIC_QR_ATTENDANCE` |
| `DYNAMIC_QR_ATTENDANCE` | `POST /api/attendance/scan` | `backend/routes/attendance_routes.py` | Require `STAFF_ATTENDANCE` + `DYNAMIC_QR_ATTENDANCE` (when scan method is QR; coordinate with Face method once reconciled) |
| `DYNAMIC_QR_ATTENDANCE` *(or core `STAFF_ATTENDANCE`)* | `POST /api/admin/attendance/special`, `POST /api/admin/attendance/auto-finalize` | `backend/routes/admin_routes.py` | Require `ATTENDANCE` subscription + `STAFF_ATTENDANCE` module |
| `FACE_RECOGNITION_ATTENDANCE` | **Local/Prod Drift Note:** No dedicated Face Recognition routes exist in local `backend/routes/*.py` | *(Production backend only)* | Reconcile production Face Recognition endpoints and `attendance.method` schema before gating |
| `ATTENDANCE_HISTORY` | `GET /api/attendance/today`, `GET /api/attendance/history` | `backend/routes/attendance_routes.py` | Require `STAFF_ATTENDANCE` + `ATTENDANCE_HISTORY` |
| `ATTENDANCE_HISTORY` | `GET /api/admin/attendance/summary` | `backend/routes/admin_routes.py` | Require `STAFF_ATTENDANCE` + `ATTENDANCE_HISTORY` |
| `ATTENDANCE_REPORTS` | `GET /api/reports/daily`, `GET /api/reports/range`, `GET /api/reports/monthly` | `backend/routes/report_routes.py` | Require `STAFF_ATTENDANCE` + `ATTENDANCE_REPORTS` |
| `ATTENDANCE_REPORTS` | `GET /api/admin/dashboard-stats` | `backend/routes/admin_routes.py` | Require `STAFF_ATTENDANCE` + `ATTENDANCE_REPORTS` (or core `STAFF_ATTENDANCE` for non-chart dashboard summary) |
| `ATTENDANCE_EXPORT` | `GET /api/admin/audit/export/excel`, `GET /api/admin/audit/export/pdf` *(plus any report Excel/PDF export routes in prod & desktop export actions)* | `backend/routes/audit_routes.py`, `desktop_app/` | Require `STAFF_ATTENDANCE` + `ATTENDANCE_EXPORT` (`GET /api/admin/audit/logs` & `/stats` remain auditable or map to `ATTENDANCE_REPORTS` per final admin decision) |
| `ATTENDANCE_SETTINGS` | `GET /api/admin/timing-settings`, `POST /api/admin/timing-settings`, `POST /api/admin/teachers/<teacher_id>/timing`, `DELETE /api/admin/teachers/<teacher_id>/timing`, `GET /api/admin/timing-history` | `backend/routes/admin_routes.py` | Require `STAFF_ATTENDANCE` + `ATTENDANCE_SETTINGS` (and respect `GRACE` `READ_ONLY` write blocking) |

### Endpoints That Must Remain Always Accessible (Un-gated)
- Health & status endpoints on port `5000`.
- Legacy authentication & profile routes (`backend/routes/auth_routes.py`, including `GET /api/auth/me` used by `erp_backend`'s `POST /api/erp/auth/exchange` introspection).
- `SUPER_ADMIN` platform management actions.

---

## 2. Server-to-Server Entitlement Lookup Contract

Instead of allowing legacy `backend/` (`port 5000`) direct DB access to `erp_db`, legacy `backend/` should query a dedicated internal/service endpoint on `erp_backend` (`127.0.0.1:5001`):

- **Proposed Endpoint:** `GET /api/erp/internal/schools/<school_id>/attendance-access`
- **Service Authentication:** Dedicated high-entropy shared secret (`ERP_INTERNAL_SERVICE_TOKEN` or HMAC-SHA256 request signature header `X-ERP-Service-Auth`) verified server-side only; never exposed to `desktop_app/` or clients.
- **Returned Snapshot (already computed cleanly by `EntitlementService.get_effective_access`):**
  - `school.status` (`ACTIVE` / `INACTIVE`)
  - `subscriptions.ATTENDANCE` (`is_valid`, `effective_status`, `grace_policy`, `blocked_reason`)
  - `modules.STAFF_ATTENDANCE` (`configured_enabled`, `effective_enabled`, `blocked_reason`)
  - Six child `features` (`DYNAMIC_QR_ATTENDANCE`, `FACE_RECOGNITION_ATTENDANCE`, `ATTENDANCE_HISTORY`, `ATTENDANCE_REPORTS`, `ATTENDANCE_EXPORT`, `ATTENDANCE_SETTINGS`) with `effective_enabled` and `config`.
  - `cache_ttl_seconds` hint (e.g., `30`).

---

## 3. Bounded Timeouts & Resource Safety (1 CPU / 2 GB RAM)

- Legacy backend HTTP client must enforce strict **connect timeout `<= 1.0s`** and **read timeout `<= 1.5s`** with connection pooling (`requests.Session` / `urllib3.PoolManager` capped at small pool size matching Gunicorn threads).
- Legacy endpoints must never stall indefinitely waiting on `127.0.0.1:5001`.
- Client desktop UI (`desktop_app/`) refreshes visibility on login and periodic background sync via authenticated `GET /api/erp/school/effective-access` using the user's ERP JWT, while legacy `backend/` enforces the authoritative backend gate on every protected route.

---

## 4. Short-Lived Caching Strategy

- **TTL Cache in Legacy Backend:** Cache entitlement snapshots in-memory per `school_id` for **`30 seconds`** (with a bounded LRU/dict cap).
- **HTTP Response Caching Headers:** Not exposed externally; internal cache only.
- **Instant Cache Busting (Optional Enhancement):** When `PLATFORM_SUPER_ADMIN` mutates `ATTENDANCE` subscription, `STAFF_ATTENDANCE`, or its 6 features, `erp_backend` can asynchronously fire a best-effort `POST http://127.0.0.1:5000/api/internal/entitlement-cache/invalidate` webhook with `school_id`, reducing propagation delay from `<=30s` to near-zero when both services are up.

---

## 5. Prompt Revocation Behavior

When a school's `ATTENDANCE` subscription is `SUSPENDED` / `CANCELLED` / `EXPIRED`, `STAFF_ATTENDANCE` is disabled, or a child feature (e.g., `DYNAMIC_QR_ATTENDANCE`) is disabled:
- Subsequent entitlement checks immediately reflect `effective_enabled = false` in `erp_backend`.
- With a 30s TTL cache (and/or internal invalidation webhook), legacy `backend/` blocks gated attendance routes with HTTP `403 Forbidden` and structured machine-readable error codes (`SUBSCRIPTION_INACTIVE`, `SUBSCRIPTION_GRACE_READ_ONLY`, `MODULE_DISABLED`, `FEATURE_DISABLED`).
- Existing QR/Face mobile check-ins cleanly show an entitlement-disabled notice instead of crashing.

---

## 6. Outage & Failure Handling Policy (Fail-Closed vs. Emergency Grace)

1. **Authoritative Denial from `erp_backend` (`403` / `is_valid=false`):** **Always fail closed.** Never allow cached or fallback access once `erp_backend` reports expired/suspended/disabled state.
2. **Unsynchronized School (`404` from `erp_backend`):** Trigger on-demand sync alert or fail closed after initial onboarding.
3. **`erp_backend` Unreachable / Timeout on `127.0.0.1:5001`:**
   - **Recommended Policy (Configurable via `ATTENDANCE_ENTITLEMENT_OUTAGE_MODE`):**
     - **Settings & Exports (`ATTENDANCE_SETTINGS`, `ATTENDANCE_EXPORT`):** **Fail closed** (`503 Service Unavailable`) when `erp_backend` cannot be reached.
     - **Live Check-ins & History (`DYNAMIC_QR_ATTENDANCE`, `FACE_RECOGNITION_ATTENDANCE`, `ATTENDANCE_HISTORY`):** Optional strictly bounded **stale-while-error fallback** (`max_stale_seconds = 300`) *only if* a previously verified valid snapshot existed in cache for that `school_id` within the last 5 minutes; otherwise **fail closed**. Every degraded-mode allow must emit a structured `WARNING` log for monitoring.
     - For strict compliance environments, set `ATTENDANCE_ENTITLEMENT_OUTAGE_MODE=fail_closed` globally.

---

## 7. Pre-Implementation Prerequisites Before Executing This Plan

1. **Reconcile Local vs. Production `backend/` Drift:** Pull and verify production `backend/` routes (especially Face Recognition endpoints and `app_sessions` / `attendance.method`) into source control before patching decorators onto `backend/routes/*.py`.
2. **Production `school_registry` & `staff_registry` Sync Complete:** Every active school in `attendance_db` must be synced to `erp_db` with `ATTENDANCE` subscription rows migrated/seeded so existing schools are never accidentally locked out on cutover.
3. **Desktop Application Readiness:** Update `desktop_app/` in the corresponding UI phase so feature toggles cleanly hide/disable locked QR, Face, Report, Export, and Settings controls based on `GET /api/erp/school/effective-access`.

