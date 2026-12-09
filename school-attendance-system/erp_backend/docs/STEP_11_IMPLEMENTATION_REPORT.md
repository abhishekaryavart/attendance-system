# IndicPro ERP — Step 11 Implementation Report (Transport & Mobile-First Student Attendance)

## 1. Scope & Baseline Integrity

- **Approach**: Simplified Phase 1 backend-only implementation reusing existing migrations (`001_core.sql`, `002_module_control.sql`, `004_academics.sql`, `005_students.sql`, `006_billing.sql`, `009_transport.sql`, `014_academic_progression.sql`, `017_billing_and_fee_extensions.sql`), `IDGenerator` (`VEHICLE`, `ROUTE`), `AuditRepository`, and `EntitlementService`.
- **Zero New Migrations / Zero New Dependencies**: `0` database migrations added; `0` Python packages added (on Windows without optional `tzdata`, `Asia/Kolkata` uses fixed `UTC+05:30` `IST` fallback cleanly).
- **Protected-File Baseline (`step11_protected_hashes_before.json`)**: `7631/7631` files matched (`DIFF_COUNT=0` across legacy `backend/`, `desktop_app/`, `mobile_app/`, `erp_database/`, `deployment/`, `.spec`/binaries); `erp_backend/.pytest_cache/v/cache/lastfailed` preserved (`LASTFAILED_ENTRIES=29`).

---

## 2. Authentication Audit & Mobile-Only Attendance Write Design

### Legacy Authentication Audit Finding (Limitation)
- Legacy `backend/` auth introspection (`LEGACY_STAFF`) returns only `{id, claims.school_id, role, user_type}` with no platform/client channel indicator, and `backend/` is frozen/protected.
- Relying on client-supplied `User-Agent` or `X-Platform` headers alone is trivial to spoof from desktop HTTP clients.

### Minimal Server-Signed Session Solution
- **Server-Signed Token Claim (`ch`)**: Extended `ERPTokenClaims` and `ERPTokenService` (`app/auth/token_service.py`) with `session_channel` (`"STANDARD"` default, or `"MOBILE"`), encoded in HS256 JWT as `"ch"`.
- **Cryptographic Attestation on Exchange (`POST /api/erp/auth/exchange`)**: Extended `AuthenticationService.exchange_legacy_token` (`app/auth/authentication_service.py`) and `app/config.py` (`ERP_MOBILE_CLIENT_SECRET`):
  - Upgrading a legacy exchange to `"MOBILE"` requires:
    1. Server `ERP_MOBILE_CLIENT_SECRET` configured (fails closed `403 MOBILE_SESSION_NOT_CONFIGURED` otherwise).
    2. Staff role in `("TEACHER", "TEACHER_ADMIN")` (fails closed `403 MOBILE_ROLE_NOT_ALLOWED`).
    3. Valid `mobile_timestamp` within `+-300s` and matching HMAC-SHA256 `mobile_proof` over `MOBILE_EXCHANGE:{timestamp}:{sha256(legacy_token)}` (verified via `hmac.compare_digest`).
- **Route Enforcement (`@require_mobile_attendance_session`)**: Applied strictly to attendance write endpoints (`/mark`, `/correct`). Desktop `STANDARD` sessions, cashiers, or requests carrying spoofed `User-Agent`/`X-Platform`/`X-ERP-Session-Channel` headers are rejected with `403 MOBILE_ATTENDANCE_SESSION_REQUIRED` and audited (`DESKTOP_ATTENDANCE_WRITE_BLOCKED`).
- **Desktop Read-Only Contract**: Read/report endpoints (`/authorized-classes`, `/roster`, `/history`, `/reports/<report_name>`) accept both `STANDARD` (desktop) and `MOBILE` sessions, returning lightweight JSON only (`Cache-Control: private, no-store`; no server-side PDF/Excel generation).

---

## 3. API Summary (19 Routes)

### A. Transport Management (`/api/erp/transport`, `TRANSPORT` module)
- `GET /api/erp/transport/vehicles` (`transport:routes:read`) — list school vehicles/drivers (`status`, `vehicle_type` filters).
- `POST /api/erp/transport/vehicles` (`transport:routes:write`) — create vehicle with driver/helper details (`IDGenerator` `VEHICLE`).
- `PATCH /api/erp/transport/vehicles/<vehicle_id>` (`transport:routes:write`) — update vehicle/driver details or status.
- `GET /api/erp/transport/routes` (`transport:routes:read`) — list routes with joined vehicle/driver summary and stop count.
- `POST /api/erp/transport/routes` (`transport:routes:write`) — create route (`IDGenerator` `ROUTE`, `default_monthly_fee`).
- `GET /api/erp/transport/routes/<route_id>` (`transport:routes:read`) — route details plus ordered pickup/drop stops.
- `PATCH /api/erp/transport/routes/<route_id>` (`transport:routes:write`) — update route/vehicle/default fee/status.
- `POST /api/erp/transport/routes/<route_id>/stops` (`transport:routes:write`) — add ordered pickup/drop stop (`pickup_time`, `drop_time`, `monthly_fee`, `landmark`).
- `PATCH /api/erp/transport/routes/<route_id>/stops/<stop_id>` (`transport:routes:write`) — update stop details/order.
- `DELETE /api/erp/transport/routes/<route_id>/stops/<stop_id>` (`transport:routes:write`) — delete unreferenced stop (`409` if referenced by student assignments).
- `GET /api/erp/transport/assignments` (`transport:assignments:read`) — list student transport assignments with resolved `effective_monthly_fee`.
- `POST /api/erp/transport/assignments` (`transport:assignments:write`) — assign student to route/stop for academic year (reactivates previously `CANCELLED` rows; `409` if `ACTIVE`/`PAUSED` exists).
- `PATCH /api/erp/transport/assignments/<assignment_id>` (`transport:assignments:write`) — update route/stop/custom fee/dates/status.
- **Billing Sync (`student_fee_assignments`)**: Fee priority resolves `COALESCE(custom_monthly_fee, stop.monthly_fee, route.default_monthly_fee, 0)`. Active assignments upsert an `OVERRIDE` row against the school's active `TRANSPORT` `fee_heads` category (deactivating prior overlapping rows first per `trg_validate_student_fee_assignment`); `PAUSED`/`CANCELLED` deactivates the transport fee assignment without modifying prior invoices. When no active `TRANSPORT` fee head exists, transport assignment succeeds with `billing_sync.reason = "NO_ACTIVE_TRANSPORT_FEE_HEAD"`.

### B. Student Attendance (`/api/erp/student-attendance`, `STUDENT_ATTENDANCE` module)
- `GET /api/erp/student-attendance/authorized-classes` (`attendance:student:read`) — `TEACHER` sees strictly active `class_teacher_assignments` classes/sections (subject assignments in `class_subjects` grant zero attendance access); `TEACHER_ADMIN` sees all active school classes/sections.
- `GET /api/erp/student-attendance/roster` (`attendance:student:read`) — `ACTIVE` enrolled students (`student_enrollments`) for `(academic_year_id, class_id, section_id)` with `roll_no`, `full_name`, `student_id`, and any existing attendance mark for `attendance_date`.
- `POST /api/erp/student-attendance/mark` (`attendance:student:mark` + `@require_mobile_attendance_session`) — atomic bulk submission (`PRESENT`, `ABSENT`, `LEAVE`) validated against `ACTIVE` class enrollments and advisory-locked `(school, year, class, section, date)`:
  - Rejects future dates (`Asia/Kolkata`), duplicate `student_id`s in batch (`400 DUPLICATE_STUDENT_IN_BATCH`), and duplicate submissions for already-marked student+date (`409 DUPLICATE_ATTENDANCE_EXISTS`).
  - `TEACHER` restricted to assigned classes/sections and `school_local_today` only (`403 ATTENDANCE_HISTORICAL_EDIT_FORBIDDEN` for past dates); supports explicit `allow_same_day_update: true` on `school_local_today` with audit logging (`STUDENT_ATTENDANCE_BULK_MARKED`).
- `POST /api/erp/student-attendance/correct` (`attendance:student:correct` + `@require_mobile_attendance_session`) — `TEACHER_ADMIN` mobile-only correction requiring mandatory `reason` (`STUDENT_ATTENDANCE_CORRECTED` audit with `before_status`/`after_status`/`reason`).
- `GET /api/erp/student-attendance/history` (`attendance:student:read`) — filterable history preserving historical marks after student promotion/transfer (`TEACHER` scoped strictly to assigned classes/sections).
- `GET /api/erp/student-attendance/reports/<report_name>` (`attendance:student:reports:read`) — supports `daily`, `monthly`, `class_summary`, and `student_percentage` JSON reports.
- **Calculation Rule**: `attendance_percentage = round((present_days / total_marked_days) * 100, 2)` (`0.00` when `total_marked_days == 0`). Unmarked days have no rows in `student_attendance` and are never counted as absent.

---

## 4. Actual Verification Results (Offline)

1. **`compileall`**:
   - Command: `.venv/Scripts/python.exe -m compileall -q erp_backend/app erp_backend/tests/test_step11_transport_and_attendance.py`
   - Result: Exit code `0`.
2. **Step 11 Offline Unit Suite (`erp_backend/tests/test_step11_transport_and_attendance.py`)**:
   - Command: `.venv/Scripts/python.exe -m pytest -q erp_backend/tests/test_step11_transport_and_attendance.py -k "not configured_online" -o cache_dir=".../step11_pytest_cache"`
   - Result: `8 passed, 2 deselected` (0 failed, 0 warnings).
   - Verified: `MOBILE` exchange HMAC attestation & anti-spoofing, `TEACHER` assigned-class vs subject-only denial, `TEACHER_ADMIN` all-school classes & mandatory-reason corrections, desktop `STANDARD` write blocking vs read-only access, atomic batch rollback & duplicate prevention, same-day teacher update & past-date blocking, historical promotion retention, unmarked-day exclusion & percentage math, cross-tenant `403`, transport CRUD (`VEH-*`, `RTE-*`, stops) & `student_fee_assignments` billing sync, and `BaseRepository` SQL method signatures.
3. **Offline Step 6, Step 9 & Step 10 Regressions**:
   - Command: `.venv/Scripts/python.exe -m pytest -q erp_backend/tests/test_step10_examinations.py erp_backend/tests/test_step9f_receipt_integration_and_security.py erp_backend/tests/test_step9g_reports_and_closing.py erp_backend/tests/test_step6_academics.py erp_backend/tests/test_step6i_progression_history.py -k "not configured_online" -o cache_dir=".../step11_pytest_cache"`
   - Result: `11 passed, 76 skipped, 2 deselected` (76 DB-backed Step 6 tests skipped offline without PostgreSQL).
4. **Flask Route Uniqueness & Endpoint Check**:
   - Result: `ROUTE_COUNT=19` unique Step 11 endpoints registered cleanly without conflicts.
5. **Protected-File Baseline Check**:
   - Result: `BASE_COUNT=7631 DIFF_COUNT=0 LASTFAILED_ENTRIES=29`.

---

## 5. Limitations & Deferred Live PostgreSQL Validation

- **Deferred Online Tests**: `test_step11_live_postgres_constraints_configured_online` and `test_step11_live_postgres_attendance_rls_and_trigger_configured_online` are staged offline and require live online PostgreSQL staging validation to verify:
  - Migration `009` foreign keys, `uq_route_stops_order`, and `uq_sta_student_year` constraints against real PostgreSQL.
  - Migration `017` `trg_validate_student_fee_assignment` trigger interaction when transport fee overrides are updated/paused.
  - Migration `005` `uq_student_attendance_date` constraint, advisory lock concurrency, and timezone SQL expressions under live PostgreSQL.
- **Step 13 Client Rollout Requirement**: During Step 13 mobile UI integration, the Teacher Mobile App must configure shared `ERP_MOBILE_CLIENT_SECRET` (or injected mobile client runtime secret) to compute `mobile_proof` during `POST /api/erp/auth/exchange`; desktop builds must never embed `ERP_MOBILE_CLIENT_SECRET` and must omit attendance mark/correction controls.
