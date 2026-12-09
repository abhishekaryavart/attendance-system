# IndicPro ERP — Step 13B.3 School Notices & Final Mobile Verification Report

**Status:** STEP 13B MOBILE IMPLEMENTATION COMPLETE (PURE-DART STATIC & SYNTAX VERIFIED) — FULL `flutter analyze`, `flutter test`, APK BUILD & LIVE INTEGRATION DEFERRED TO STEP 14  
**Checkpoint:** Step 13B.3 complete (stopped after Step 13B.3)

---

## 1. Step 13B.3 Implementation Summary (School Notices)

### Created (`3` files)
- `mobile_app/lib/services/erp_notice_service.dart`: Notice service reusing `AuthService`, `ErpAuthService`, and `ErpApiClient` to fetch authorized `PUBLISHED` school notices (`COMMUNICATION` module gated, safe `401` GET token renewal, defensive client filter retaining `state == 'PUBLISHED'` only).
- `mobile_app/lib/screens/erp_notices_screen.dart`: Responsive read-only mobile notices viewer supporting category filter chips (`ALL`, `GENERAL`, `EXAMINATION`, `HOLIDAY`, `FEE`), refresh, category/audience metadata, and full notice detail dialog.
- `mobile_app/test/step13b3_notices_verification_test.dart`: Offline `MockClient` + `FakeSecureStorage` unit tests verifying published notice filtering, draft exclusion, and fail-closed `COMMUNICATION_MODULE_DISABLED` behavior.

### Modified (`4` files)
- `mobile_app/lib/models/erp_models.dart`: Added immutable `ErpNotice` model.
- `mobile_app/lib/services/erp_api_client.dart`: Added `listPublishedNotices` (`GET /api/erp/communication/notices?state=PUBLISHED`) and `getNoticeDetail` (`GET /api/erp/communication/notices/<id>`).
- `mobile_app/lib/main.dart`: Registered `AppConstants.routeErpNotices` (`ErpNoticesScreen`).
- `mobile_app/lib/screens/dashboard_screen.dart`: Enabled Drawer and Dashboard navigation to `School Notices` when `COMMUNICATION` is enabled, while preserving existing QR IN/OUT staff attendance and Student Attendance navigation cleanly.

---

## 2. Final Mobile Verification Matrix

| Area | Checks Performed | Status |
|---|---|---|
| Pure-Dart static analysis (`constants.dart`, `teacher.dart`, `erp_models.dart`) | `C:\src\flutter\bin\cache\dart-sdk\bin\dart.exe analyze --suppress-analytics` (`20s` timeout, scratch `LOCALAPPDATA`) | **PASS** (`0` issues found) |
| Dart syntax scan across all `12` Step 13B source & test files (`erp_api_client`, `erp_auth_service`, `student_attendance_service`, `erp_notice_service`, `device_enrollment_screen`, `student_attendance_screen`, `erp_notices_screen`, `dashboard_screen`, `main.dart`, `step13b1`–`13b3` tests) | `dart.exe analyze --suppress-analytics` (`25s` timeout) | **PASS** (`SYNTAX_ERRORS_COUNT: 0 []`; cross-package Flutter/pub imports unresolved in sandbox) |
| Credential storage, role isolation & secrets audit | Automated scan across `mobile_app/lib/**/*.dart` + code inspection of `ErpAuthService` & `ErpApiClient` | **PASS** (zero shared secrets, zero `ERP_MOBILE_CLIENT_SECRET`, zero DB URLs, zero `SharedPreferences` ERP token writes; device credentials isolated in `FlutterSecureStorage` under `erp_dev_v1_<school>_<staff>_*` and preserved across normal logout while cleared immediately on server revocation) |
| Legacy preservation & zero unauthorized scope | Verified Staff QR IN/OUT, history, reports, and notifications remain intact; zero backend/desktop modifications | **PASS** |
| Full `flutter analyze` & `flutter test` (`unit_test.dart`, `widget_test.dart`, `step13b1`–`13b3` tests) | Flutter `3.47.2` / Dart `3.13.2` outside sandbox | **DEFERRED** (pub cache & Flutter SDK packages lie outside sandbox; `flutter.BAT` hangs on initial check — do not claim executed) |
| Android APK build & physical/emulator UI verification | `flutter build apk` / `flutter run` | **DEFERRED** |

---

## 3. Protected Files & Evidence Integrity

- **Non-client protected SHA-256 diffs vs `step12_protected_hashes_before.json`:** `['dist\\pyinst_debug.txt']` only (documented runtime-log exception; zero edits to `desktop_app/`, `backend/`, `erp_backend/` code, `AttendanceSystem.spec`, `dist/` EXE, or `deployment/`).
- **Migrations preserved:** `19` (`001_core.sql` – `019_payment_and_financial_extensions.sql`).
- **Staged proposals preserved:** `4` (`020_school_branding_website_visibility*.sql` and `021_mobile_attendance_devices_and_transport_sync*.sql`).
- **Deferred backend validation cache preserved:** `erp_backend/.pytest_cache/v/cache/lastfailed` (`29` entries intact).

---

## 4. Consolidated Step 14 Pre-Production Validation Checklist

1. **Mobile Outside-Sandbox Verification (`mobile_app/`):**
   - Run `flutter analyze` and `flutter test` (`unit_test.dart`, `widget_test.dart`, `step13b1_erp_auth_test.dart`, `step13b2_device_attendance_test.dart`, `step13b3_notices_verification_test.dart`) with `ERP_REQUIRE_HTTPS=true` production config verified.
   - Verify Android device/emulator UI flows: legacy login (`TEACHER` + `TEACHER_ADMIN` fallback), Staff QR IN/OUT during ERP `503` outage, device registration -> desktop admin approval -> single-use credential claim -> `MOBILE` session exchange, logout keeping scoped device binding while wiping session JWTs, bulk student attendance marking & ambiguous reload, admin historical correction, immediate `REVOKED` wipe, and published category-filtered notices.
   - Verify `AndroidManifest.xml` (`usesCleartextTraffic="false"` for HTTPS production builds) and release APK signing/build (`flutter build apk --release`).
2. **Desktop Packaging & WebView2 Walkthrough (`desktop_app/`, `AttendanceSystem.spec`):**
   - Add explicit `hiddenimports` (`desktop_app.erp_client`, `desktop_app.erp_routes`, `desktop_app.image_utils`) to `AttendanceSystem.spec`, build unified `dist/AttendanceSystem.exe`, and perform interactive WebView2 UI + jsPDF/AutoTable/SheetJS/Chart.js export checks.
3. **Database & Live Backend Validation (`erp_backend/`, `erp_database/`):**
   - Execute PostgreSQL live validation for all `29` deferred Step 9D–12 backend tests (`erp_backend/.pytest_cache/v/cache/lastfailed`), triggers, ledger balances, concurrency locks, and RLS/tenant isolation.
   - Explicitly promote, test, and apply staged Migration `020` (`show_website`) and Migration `021` (`mobile_attendance_devices`, `mobile_auth_nonces`, and ownership-scoped `student_transport_assignments`) before activating mobile device registration, mobile attendance marking, or transport assignment billing sync in production.
4. **VPS & Environment Deployment Readiness:**
   - Verify HTTPS reverse proxy, CORS/CSP headers, bounded resource usage (1 CPU / 2 GB RAM target), and isolated runtime connectivity between legacy (`:5000`) and ERP (`:5001`) services.

*Stopped cleanly after Step 13B.3 as requested.*
