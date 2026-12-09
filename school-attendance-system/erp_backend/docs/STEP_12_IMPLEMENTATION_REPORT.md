# IndicPro ERP — Step 12 Implementation Report (Communication, Centralized Reports & School Dashboard)

## 1. Schema & Infrastructure Audit

- **Zero New Migrations / Zero New Dependencies / Zero Background Workers**:
  - Audited `010_communication.sql`, `011_reports_views.sql`, `seed.sql`, RBAC permissions, module entitlements, and existing reporting services (`BillingReportService`, `PaymentReportingService`, `ReceiptService`, `StudentAttendanceService`).
  - All Step 12 requirements map cleanly onto existing schema tables and views with `0` new SQL migrations and `0` third-party packages.
- **Protected Baseline Preserved (`step12_protected_hashes_before.json`)**:
  - `BASE_COUNT=7425 DIFF_COUNT=0 MIG_SQL_COUNT=19 PROP_COUNT=5 LASTFAILED_ENTRIES=29` (Migrations `001`–`019`, staged proposals `020` and `021`, legacy `backend/`, `desktop_app/`, `mobile_app/`, `deployment/`, and `.spec`/binaries untouched).

---

## 2. Basic School Notice Communication (`/api/erp/communication`)

- **Schema Mapping (`010_communication.sql`)**:
  - Uses `communication_messages` (`channel = 'IN_APP'`, `trigger_mode = 'MANUAL'`) and `communication_deliveries` (`recipient_type = 'STAFF'` for teacher-targeted notices). No SMS, WhatsApp, or automated bulk email gateways are used.
  - **Categories**: `EXAMINATION`, `HOLIDAY`, `FEE`, `GENERAL` (stored in `event_type` as `NOTICE:<CATEGORY>` when active and `NOTICE_ARCHIVED:<CATEGORY>` when archived).
  - **Lifecycle States**:
    - `DRAFT`: `status = 'QUEUED'`, `sent_at IS NULL`, `event_type = 'NOTICE:<CATEGORY>'` (editable by `TEACHER_ADMIN`; never visible to `TEACHER`).
    - `PUBLISHED`: `status = 'SENT'`, `sent_at IS NOT NULL`, `event_type = 'NOTICE:<CATEGORY>'` (immutable content; visible in published history, dashboard recent notices, and authorized Teacher Mobile / Desktop sessions).
    - `ARCHIVED`: `event_type = 'NOTICE_ARCHIVED:<CATEGORY>'` (preserves historical `sent_at` and `status`; hidden from `TEACHER` feeds and dashboard recent notices; viewable in `TEACHER_ADMIN` archived filter).
  - **Audience Scopes**:
    - `SCHOOL_WIDE` (`audience_type = 'ALL_PARENTS'`), `CLASS` (`audience_type = 'CLASS'`), `SECTION` (`audience_type = 'SECTION'`), `ALL_TEACHERS` (`audience_type = 'STAFF'`, 0 delivery rows), and `SPECIFIC_TEACHERS` (`audience_type = 'STAFF'` + `communication_deliveries` rows for selected active school teachers).
- **Endpoints (`COMMUNICATION` module; writes additionally require `MANUAL_SEND` feature)**:
  - `GET /api/erp/communication/notices` (`communication:notices:read`) — `TEACHER_ADMIN` filters by `state`, `category`, `class_id`, `section_id`; `TEACHER` (desktop `STANDARD` or mobile `MOBILE` session) receives strictly `PUBLISHED` notices matching their school, role, targeted teacher ID, or active `class_teacher_assignments` / `class_subjects` classes and sections.
  - `GET /api/erp/communication/notices/<notice_id>` (`communication:notices:read`) — notice detail (`403` for `TEACHER` on drafts, archived notices, or unauthorized audiences).
  - `POST /api/erp/communication/notices` (`communication:notices:manage`, `TEACHER_ADMIN`) — create draft (or immediate publish with `publish_now: true`).
  - `PATCH /api/erp/communication/notices/<notice_id>` (`communication:notices:manage`, `TEACHER_ADMIN`) — edit `DRAFT` notice (`409` once published/archived).
  - `POST /api/erp/communication/notices/<notice_id>/publish` (`communication:notices:manage`, `TEACHER_ADMIN`) — publish `DRAFT` notice.
  - `POST /api/erp/communication/notices/<notice_id>/archive` (`communication:notices:manage`, `TEACHER_ADMIN`) — archive `DRAFT` or `PUBLISHED` notice.

---

## 3. Centralized Reports Hub (`/api/erp/reports`)

- **Endpoints (`REPORTS` module + domain module entitlement enforced per report)**:
  - `GET /api/erp/reports/catalog` (`reports:hub:read`) — returns role-filtered report catalogue with live module availability plus read-only external metadata for `staff_attendance` (`provider: "LEGACY_ATTENDANCE_API"`, zero cross-database queries).
  - `GET /api/erp/reports/<report_key>` (`reports:hub:read`) — executes bounded paginated JSON report (`limit` 1..100, `offset` 0..100000):
    1. `student_directory` (`STUDENTS`; `TEACHER_ADMIN` school-wide, `TEACHER` assigned classes only).
    2. `admission_summary` (`ADMISSION`; `TEACHER_ADMIN` only; status breakdown + paginated applications).
    3. `class_strength` (`STUDENTS`; `TEACHER_ADMIN` school-wide, `TEACHER` assigned classes only; gender & section totals).
    4. `fee_collections` (`PAYMENTS`; **delegated directly to `PaymentReportingService.generate_collection_report`**; `TEACHER_ADMIN` school-wide, `CASHIER` own collections only).
    5. `fee_outstanding` (`BILLING`; **delegated directly to `BillingReportService.generate_report`**; `TEACHER_ADMIN` only).
    6. `fee_demand` (`BILLING`; **delegated directly to `BillingReportService.generate_report`**; `TEACHER_ADMIN` only).
    7. `payment_exceptions` (`PAYMENTS`; **delegated directly to `PaymentReportingService` `refunds_reversals_cheques`**; `TEACHER_ADMIN` school-wide, `CASHIER` own transactions).
    8. `receipt_register` (`PAYMENTS`; **delegated directly to `ReceiptService.list_receipts`**; `TEACHER_ADMIN` school-wide, `CASHIER` own receipts).
    9. `student_attendance` (`STUDENT_ATTENDANCE`; **delegated directly to `StudentAttendanceService.get_report`** for `daily`, `monthly`, `class_summary`, `student_percentage`; `TEACHER_ADMIN` school-wide, `TEACHER` active `class_teacher_assignments` only).
    10. `exam_results_summary` (`EXAMS`; queries `v_exam_student_results` joined with `exams`/`classes`; `TEACHER_ADMIN` school-wide, `TEACHER` assigned classes & non-DRAFT exams).
    11. `transport_route_occupancy` (`TRANSPORT`; queries `v_transport_route_occupancy`; `TEACHER_ADMIN` and `TRANSPORT_MANAGER`).

---

## 4. Consolidated School Admin Dashboard & Platform Summary

- **`GET /api/erp/school/dashboard` (`school:dashboard:read`, `SCHOOL` module, `TEACHER_ADMIN` only)**:
  - Evaluates `EntitlementService.get_effective_access(school_id)` and returns structured widget envelopes (`{"status": "AVAILABLE", "module_key": ..., "data": ...}` or `{"status": "UNAVAILABLE", "module_key": ..., "reason": ..., "data": None}` — **never returning misleading zero values when a module is disabled**):
    1. `active_students` (`STUDENTS`): active student count.
    2. `active_teachers` (`STAFF`): active ERP `staff_registry` teacher count (`TEACHER`, `TEACHER_ADMIN`) and total active staff count.
    3. `classes_and_sections` (`SCHOOL`): active class and section counts.
    4. `recorded_student_attendance` (`STUDENT_ATTENDANCE`): school-local (`Asia/Kolkata`) today's marked attendance counts and percentage (`unmarked_days_counted_as_absent: False`).
    5. `current_month_fee_collection` (`PAYMENTS`): delegates to `PaymentReportingService.generate_collection_report` (`month_start..today`), excluding pending cheques and preventing double-counting of sibling payments, advance utilization, refunds, and reversals.
    6. `outstanding_fees` (`BILLING`): delegates to `PaymentReportingRepository.query_outstanding_fees` over non-VOID `fee_invoices`.
    7. `upcoming_examinations` (`EXAMS`): up to 5 `SCHEDULED` / `ONGOING` exams (`end_date >= school_local_today`).
    8. `recent_published_notices` (`COMMUNICATION`): up to 5 recent `PUBLISHED` notices (`DRAFT` and `ARCHIVED` excluded).
- **`GET /api/erp/platform/summary` (`platform:schools:read`, `SUPER_ADMIN` only)**:
  - Aggregates active non-test schools, students, and staff while **strictly excluding `is_test = TRUE` rows and `ERP_CONFIRMED_TEST_SCHOOL_CODES`**.

---

## 5. Actual Verification Results & Deferred Live PostgreSQL Validation

1. **`compileall`**:
   - `.venv/Scripts/python.exe -m compileall -q erp_backend/app erp_backend/tests/test_step12_communication_reports_dashboard.py` -> Exit code `0`.
2. **Offline Pytest Verification (Step 12 + Steps 9–11H + Proposal 020)**:
   - `.venv/Scripts/python.exe -m pytest -q erp_backend/tests/test_step12_communication_reports_dashboard.py erp_backend/tests/test_step11_transport_and_attendance.py erp_backend/tests/test_step11h_mobile_devices_and_billing.py erp_backend/tests/test_step10_examinations.py erp_backend/tests/test_step9f_receipt_integration_and_security.py erp_backend/tests/test_step9g_reports_and_closing.py erp_database/proposals/test_020_website_visibility.py -k "not configured_online" -o cache_dir=".../step12_pytest_cache"`
   - Result: **`30 passed, 6 deselected`** (0 failed, 0 warnings).
3. **Flask Route Uniqueness**:
   - **`TOTAL_ROUTES=255`** unique Flask endpoints registered (`10` new Step 12 endpoints: `6` communication notice endpoints, `2` centralized report hub endpoints, `1` school dashboard endpoint, `1` platform summary endpoint), zero collisions.
4. **Protected-File Baseline**:
   - **`BASE_COUNT=7425 DIFF_COUNT=0 MIG_SQL_COUNT=19 PROP_COUNT=5 LASTFAILED_ENTRIES=29`**.
5. **Deferred Live PostgreSQL Validation**:
   - `test_step12_live_postgres_views_and_notices_configured_online` (along with previous `*_configured_online` tests and staged proposals `020` and `021`) remains deferred to final live PostgreSQL staging validation to verify `v_exam_student_results`, `v_transport_route_occupancy`, `communication_messages` / `communication_deliveries` SQL execution, and platform `ANY`/`ALL` array exclusion queries against PostgreSQL.
