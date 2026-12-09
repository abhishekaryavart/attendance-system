# IndicPro ERP — Step 13B.1 Mobile Audit & ERP Authentication Report

**Status:** IMPLEMENTED — DART SYNTAX & PURE-MODEL STATIC CHECK PASSED — FULL `flutter analyze` & `flutter test` EXECUTION DEFERRED  
**Checkpoint:** Step 13B.1 only (stopped cleanly before Step 13B.2)

---

## 1. Existing Mobile Application Audit Summary

- **Installed SDK (`C:\src\flutter\bin\cache\flutter.version.json`):** Flutter `3.47.2` (`stable`), Dart `3.13.2`, DevTools `2.60.0` (Windows x64, `C:\src\flutter`).
- **`pubspec.yaml` Constraints:** `sdk: ">=3.0.0 <4.0.0"`; existing dependencies already include `http: ^1.2.0`, `flutter_secure_storage: ^9.0.0`, `mobile_scanner: ^5.0.0`, `fl_chart: ^0.68.0`, `pdf: ^3.11.0`, `printing: ^5.11.0`, `intl: ^0.19.0`, `flutter_local_notifications: ^17.2.4`, `workmanager: ^0.10.10`, `shared_preferences: ^2.3.2`, `flutter_test`, `flutter_lints: ^3.0.0`. Zero new dependencies added.
- **Architecture & Existing Features:**
  - `lib/main.dart`: `TeacherAttendanceApp` (`MaterialApp` with Indigo Material 3 theme), `AuthCheckScreen`, routes for `/login`, `/dashboard`, `/qr-scanner`, `/result`, `/history`, `/report`, `/notifications`.
  - `lib/services/api_service.dart` & `lib/services/auth_service.dart`: Legacy attendance REST client targeting `AppConstants.apiBaseUrl` (`http://118.139.164.30:5000/api`), storing legacy `auth_token` and `teacher_profile` in `FlutterSecureStorage` (note: legacy background worker in `PushNotificationService` reads background polling token via `SharedPreferences`; all new ERP tokens and device credentials use `FlutterSecureStorage` strictly).
  - `lib/screens/dashboard_screen.dart` & `lib/screens/qr_scanner_screen.dart`: Staff QR IN/OUT check-in/out, today attendance card, history, reports, and notifications preserved intact.
  - `android/app/src/main/AndroidManifest.xml` & `build.gradle.kts`: `com.school.mobile_app`, Java 17 + `coreLibraryDesugaring`, camera/internet/notification permissions (`usesCleartextTraffic="true"` present for LAN/dev testing; `ErpApiClient` enforces HTTPS when `ERP_REQUIRE_HTTPS=true`).

---

## 2. Backup & Protected File Verification

- **Timestamped Backup (`92` pre-edit `mobile_app` files):**
  `C:\Users\abhis\.gemini\antigravity\scratch\backups\step13b1_mobile_app_20261209_205917`
- **SHA-256 Verification:**
  - Non-client protected diffs vs `step12_protected_hashes_before.json`: `['dist\\pyinst_debug.txt']` (documented runtime-log exception only; zero changes to `desktop_app/`, `backend/`, `erp_backend/` code, `AttendanceSystem.spec`, `dist/` EXE, or `deployment/`).
  - Mobile files modified (`4` of `92`): `mobile_app/lib/utils/constants.dart`, `mobile_app/lib/models/teacher.dart`, `mobile_app/lib/services/auth_service.dart`, `mobile_app/lib/screens/dashboard_screen.dart` (`88` unchanged baseline files).
  - Migrations preserved: `19` (`001_core.sql` – `019_payment_and_financial_extensions.sql`); staged proposals preserved: `4` (`020_*` and `021_*`); deferred backend `lastfailed` entries preserved: `29`.

---

## 3. Step 13B.1 Implementation Summary

### Created Files (`4`)
- `mobile_app/lib/models/erp_models.dart`: Immutable models `ErpIdentity`, `ErpReadinessState`, `ErpModuleAccess`, `ErpEffectiveAccess`, `MobileDeviceState`, and `ErpMobileNavigation`.
- `mobile_app/lib/services/erp_api_client.dart`: Separate `erpBaseUrl` (`http://118.139.164.30:5001/api/erp` default, `ERP_BASE_URL` configurable), production HTTPS validation (`ERP_REQUIRE_HTTPS`), rejection of direct database URLs (`postgres://`, `sqlite://`, etc.), secret scrubbing, bounded timeouts, safe `401` token renewal (`GET`/`HEAD`/`OPTIONS` retry only — never retries `POST`/`PATCH`/`PUT`/`DELETE`, returning `409 AUTH_RENEWED_PLEASE_RETRY`), `403`/`503` handling, `/ready`, `/auth/exchange`, `/school/effective-access`, `/auth/logout`, and Migration 021-gated `/mobile-devices/register` fail-closed helper.
- `mobile_app/lib/services/erp_auth_service.dart`: `FlutterSecureStorage`-backed ERP token/expiry/identity/access/readiness/device credential store; unified `STANDARD` exchange from legacy JWT with school/role match validation & instant remote revocation on mismatch; non-blocking `503` fallback keeping staff QR attendance active; role + subscription + module navigation state builder (Attendance-only schools stay clean; student attendance marking stays locked until Step 13B.2 + Migration 021 + `APPROVED` `MOBILE` device session); full logout cleanup.
- `mobile_app/test/step13b1_erp_auth_test.dart`: Focused `MockClient` offline tests for URL/HTTPS checks, safe `401` GET-only renewal vs `409` write protection, `503` fallback preserving legacy QR login, `STANDARD` exchange + module navigation + `MIGRATION_021_STAGED` block, cross-school mismatch revocation, and logout cleanup.

### Updated Files (`4`)
- `mobile_app/lib/utils/constants.dart`: Added separate ERP constants, secure storage keys, and Step 13B.2 route names without modifying existing legacy constants.
- `mobile_app/lib/models/teacher.dart`: Preserved `isRoleTeacher => role == 'TEACHER'` while adding `isRoleTeacherAdmin` and `isMobileErpSupportedRole` (`TEACHER` / `TEACHER_ADMIN`).
- `mobile_app/lib/services/auth_service.dart`: Preserved `/auth/login`, added safe `TEACHER_ADMIN` `/admin/login` fallback, wired non-blocking `STANDARD` ERP exchange and proactive renewal, and coordinated full ERP/device logout cleanup.
- `mobile_app/lib/screens/dashboard_screen.dart`: Preserved QR IN/OUT attendance & legacy UI while adding a compact ERP Modules status card and gated Step 13B.2 drawer placeholders when authorized (disabled on Attendance-only schools and when Migration 021/device auth is inactive; zero student attendance marking UI).

---

## 4. Verification Results & Deferred Items

| Check | Tool / Scope | Actual Result |
|---|---|---|
| Pure-Dart static analysis (`constants.dart`, `teacher.dart`, `erp_models.dart`) | `C:\src\flutter\bin\cache\dart-sdk\bin\dart.exe analyze --suppress-analytics` (`20s` timeout, scratch `LOCALAPPDATA`) | **PASS** (`0` issues found) |
| Dart syntax scan (`erp_api_client.dart`, `erp_auth_service.dart`, `auth_service.dart`, `dashboard_screen.dart`, `step13b1_erp_auth_test.dart`) | `dart.exe analyze --suppress-analytics` (`25s` timeout) | **ZERO syntax/parse errors** (`uri_does_not_exist` on `package:flutter` / pub cache due to sandbox boundary) |
| Secret & SharedPreferences check (`mobile_app/lib`) | Automated scan across all Dart source files | **PASS** (zero shared secrets, zero `ERP_MOBILE_CLIENT_SECRET`, zero DB URL connections outside validator blocklist, zero `SharedPreferences` ERP token writes) |
| Full `flutter analyze` & `flutter test` (`unit_test.dart`, `widget_test.dart`, `step13b1_erp_auth_test.dart`) | Flutter wrapper & pub cache (`C:\src\flutter\packages\flutter` + `AppData\Local\Pub\Cache`) | **DEFERRED** (`flutter.BAT` hangs on initial SDK check; Pub cache & Flutter packages live outside workspace sandbox — run manually outside sandbox in Step 13B.1 verification / Step 13B.2) |
| Live ERP API & Migration 021 device tests | Live `:5001` Flask + PostgreSQL | **DEFERRED** |

*Stopped cleanly after Step 13B.1. Awaiting approval before Step 13B.2.*
