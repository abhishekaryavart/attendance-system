# IndicPro ERP — Step 13B.2 Mobile Device Authorization & Student Attendance Report

**Status:** IMPLEMENTED — DART SYNTAX & PURE-MODEL STATIC CHECK PASSED — FULL `flutter analyze` & `flutter test` EXECUTION DEFERRED  
**Checkpoint:** Step 13B.2 only (stopped cleanly before Step 13B.3 School Notices and Final Mobile Verification)

---

## 1. Backup & Protected File Verification

- **Timestamped Backup (`96` pre-Step-13B.2 `mobile_app` files):**
  `C:\Users\abhis\.gemini\antigravity\scratch\backups\step13b2_mobile_app_20261209_211826`
- **SHA-256 Verification:**
  - Non-client diffs vs `step12_protected_hashes_before.json`: `['dist\\pyinst_debug.txt']` only (documented runtime-log exception; zero changes to `desktop_app/`, `backend/`, `erp_backend/` code, `AttendanceSystem.spec`, `dist/` EXE, or `deployment/`).
  - Pre-Step-13B.2 baseline files modified (`6` of `96`): `mobile_app/lib/main.dart`, `mobile_app/lib/models/erp_models.dart`, `mobile_app/lib/screens/dashboard_screen.dart`, `mobile_app/lib/services/erp_api_client.dart`, `mobile_app/lib/services/erp_auth_service.dart`, `mobile_app/lib/utils/constants.dart` (`90` baseline files unchanged).
  - Migrations preserved: `19` (`001_core.sql` – `019_payment_and_financial_extensions.sql`); staged proposals preserved: `4` (`020_*` and `021_*`); deferred backend `lastfailed` cache preserved: `29`.

---

## 2. Files Created & Modified

### Created (`4` files)
- `mobile_app/lib/services/student_attendance_service.dart`: Student attendance workflow layer reusing `ErpApiClient` and `ErpAuthService` for academic sessions, `/student-attendance/authorized-classes`, `/roster`, atomic bulk `/mark` (`allow_same_day_update`, duplicate submit guard, ambiguous error `requiresReconcileReload` requiring authoritative reload before resubmission, zero auto-retry on writes), `TEACHER_ADMIN`-only `/correct` with mandatory reason, `/history`, and `/reports/<daily|monthly|class_summary|student_percentage>`.
- `mobile_app/lib/screens/device_enrollment_screen.dart`: Step 11H Device Authorization UI (Migration 021 readiness gate banner, register device with label & random nonce, pending approval + manual claim refresh, single-use credential claim, `MOBILE` channel activation, expired/revoked reset, zero embedded secrets, explicit non-attestation disclosure).
- `mobile_app/lib/screens/student_attendance_screen.dart`: Mobile-first Student Attendance Dashboard, Marking & History/Reports UI (session selector, `TEACHER` assigned vs `TEACHER_ADMIN` all classes, school-local attendance date, Present/Absent/Leave/Unmarked counts never counting unmarked as absent, Mark All Present, Reset, Review confirmation dialog before bulk submit, `TEACHER_ADMIN` correction modal, daily/monthly/class/percentage history/report viewer).
- `mobile_app/test/step13b2_device_attendance_test.dart`: Offline unit tests using `MockClient` + `FakeSecureStorage` covering device registration/claim/`MOBILE` exchange, logout preserving school+staff-scoped approved device credentials while isolating across staff accounts, Migration 021 fail-closed block, bulk submission & ambiguous `503` recovery flag, `TEACHER` correction denial, and instant revocation cleanup.

### Modified (`6` files)
- `mobile_app/lib/utils/constants.dart`: Added `scopedDeviceKey(schoolId, staffId, field)` helper for strict school+teacher device credential isolation in `FlutterSecureStorage`.
- `mobile_app/lib/models/erp_models.dart`: Added `isMobileSession`, extended `MobileDeviceState` (`isPendingApproval`, `isClaimExpired`, `isApprovedAndClaimed`), `mobileChannelActive` on `ErpMobileNavigation`, plus `AttendanceClassOption`, `StudentRosterEntry`, and `StudentAttendanceSheet`.
- `mobile_app/lib/services/erp_api_client.dart`: Added Migration 021-gated `claimMobileDeviceCredential` plus Student Attendance endpoints (`/academics/sessions`, `/student-attendance/authorized-classes`, `/roster`, `/mark`, `/correct`, `/history`, `/reports/<name>`).
- `mobile_app/lib/services/erp_auth_service.dart`: Implemented scoped per-identity device registration, single-use credential claim, `MOBILE` channel session exchange, automatic local `REVOKED` wiping on server revocation rejections, Migration 021 fail-closed guards, and `clearErpSession` clearing active tokens while preserving approved device credentials on normal logout.
- `mobile_app/lib/main.dart`: Registered named routes `/erp/device-enrollment` and `/erp/student-attendance`.
- `mobile_app/lib/screens/dashboard_screen.dart`: Activated navigation to Device Authorization and Student Attendance when authorized by role & `STUDENT_ATTENDANCE` module entitlement while preserving existing Staff QR attendance, history, reports, and notifications cleanly (School Notices remains marked for Step 13B.3).

---

## 3. Verification Results & Deferred Items

| Check | Tool / Scope | Actual Result |
|---|---|---|
| Pure-Dart analysis (`constants.dart`, `teacher.dart`, `erp_models.dart`) | `C:\src\flutter\bin\cache\dart-sdk\bin\dart.exe analyze --suppress-analytics` (`20s` timeout, scratch `LOCALAPPDATA`) | **PASS** (`0` issues found) |
| Dart syntax scan (`erp_api_client.dart`, `erp_auth_service.dart`, `student_attendance_service.dart`, `device_enrollment_screen.dart`, `student_attendance_screen.dart`, `dashboard_screen.dart`, `main.dart`, `step13b2_device_attendance_test.dart`) | `dart.exe analyze --suppress-analytics` (`25s` timeout) | **PASS — 0 syntax errors** (`SYNTAX_ERRORS_COUNT: 0 []`; `package:flutter`/`http`/`flutter_secure_storage` resolution unavailable inside sandbox) |
| Full `flutter analyze` & `flutter test` (`unit_test.dart`, `widget_test.dart`, `step13b1_erp_auth_test.dart`, `step13b2_device_attendance_test.dart`) | Flutter `3.47.2` / Dart `3.13.2` outside sandbox | **DEFERRED** (pub cache & Flutter SDK packages lie outside sandbox; `flutter.BAT` hangs on initial SDK check — do not claim executed) |
| Live ERP `:5001` API + Migration 021 PostgreSQL & Android device walkthrough | Live backend + physical Android/emulator testing | **DEFERRED** (Migration 021 remains staged in `erp_database/proposals/`) |

*Stopped cleanly after Step 13B.2. Awaiting approval before Step 13B.3 School Notices and Final Mobile Verification.*
