import 'dart:convert';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:mobile_app/models/teacher.dart';
import 'package:mobile_app/services/api_service.dart';
import 'package:mobile_app/services/auth_service.dart';
import 'package:mobile_app/services/erp_api_client.dart';
import 'package:mobile_app/services/erp_auth_service.dart';
import 'package:mobile_app/utils/constants.dart';

class FakeSecureStorage extends FlutterSecureStorage {
  final Map<String, String> data = {};

  @override
  Future<void> write({
    required String key,
    required String? value,
    IOSOptions? iOptions,
    AndroidOptions? aOptions,
    LinuxOptions? lOptions,
    WebOptions? webOptions,
    MacOsOptions? mOptions,
    WindowsOptions? wOptions,
  }) async {
    if (value == null) {
      data.remove(key);
    } else {
      data[key] = value;
    }
  }

  @override
  Future<String?> read({
    required String key,
    IOSOptions? iOptions,
    AndroidOptions? aOptions,
    LinuxOptions? lOptions,
    WebOptions? webOptions,
    MacOsOptions? mOptions,
    WindowsOptions? wOptions,
  }) async {
    return data[key];
  }

  @override
  Future<void> delete({
    required String key,
    IOSOptions? iOptions,
    AndroidOptions? aOptions,
    LinuxOptions? lOptions,
    WebOptions? webOptions,
    MacOsOptions? mOptions,
    WindowsOptions? wOptions,
  }) async {
    data.remove(key);
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('Step 13B.1 ErpApiClient Security & Contract Tests', () {
    test('rejects direct DB URLs and enforces HTTPS in production', () {
      expect(
        ErpApiClient.validateBaseUrl('postgresql://user:pass@host/db'),
        isNotNull,
      );
      expect(
        ErpApiClient.validateBaseUrl('http://erp.school.in/api/erp', requireHttps: true),
        isNotNull,
      );
      expect(
        ErpApiClient.validateBaseUrl('https://erp.school.in/api/erp', requireHttps: true),
        isNull,
      );
      expect(
        ErpApiClient.normalizeErpUrl('https://erp.school.in'),
        'https://erp.school.in/api/erp',
      );
    });

    test('reactive 401 retries safe GET cleanly but never retries POST writes', () async {
      int getCount = 0;
      int postCount = 0;
      final client = MockClient((req) async {
        if (req.method == 'GET') {
          getCount++;
          if (getCount == 1) {
            return http.Response(jsonEncode({'success': false, 'error': {'code': 'TOKEN_EXPIRED', 'message': 'Expired'}}), 401);
          }
          expect(req.headers['Authorization'], 'Bearer NEW-TOKEN');
          return http.Response(jsonEncode({'success': true, 'data': {'ok': true}}), 200);
        }
        postCount++;
        return http.Response(jsonEncode({'success': false, 'error': {'code': 'TOKEN_EXPIRED', 'message': 'Expired'}}), 401);
      });

      final erp = ErpApiClient(customBaseUrl: 'https://erp.example.com', requireHttps: true, client: client);
      final getRes = await erp.request(
        'GET',
        '/school/effective-access',
        bearerToken: 'OLD-TOKEN',
        onRenewToken: () async => 'NEW-TOKEN',
      );
      expect(getRes.ok, true);
      expect(getCount, 2);

      final postRes = await erp.request(
        'POST',
        '/mobile-devices/register',
        bearerToken: 'OLD-TOKEN',
        body: {'registration_nonce': 'nonce-123456'},
        onRenewToken: () async => 'NEW-TOKEN',
      );
      expect(postRes.ok, false);
      expect(postRes.statusCode, 409);
      expect(postRes.errorCode, 'AUTH_RENEWED_PLEASE_RETRY');
      expect(postCount, 1);
    });
  });

  group('Step 13B.1 Unified Auth, Fallback, Module Access & Migration 021 Gate', () {
    test('ERP backend unavailable preserves legacy attendance login without clearing session', () async {
      final storage = FakeSecureStorage();
      final legacyHttp = MockClient((req) async {
        if (req.url.path.endsWith('/auth/login')) {
          return http.Response(
            jsonEncode({
              'token': 'LEGACY-JWT-123',
              'user': {
                'id': '22222222-2222-2222-2222-222222222222',
                'teacher_code': 'TCH-1001',
                'name': 'Teacher One',
                'role': 'TEACHER',
                'status': 'active',
                'school_id': '11111111-1111-1111-1111-111111111111',
                'school_status': 'ACTIVE',
              },
            }),
            200,
          );
        }
        return http.Response('{}', 404);
      });
      final erpHttp = MockClient((req) async => http.Response(jsonEncode({'success': false, 'error': {'code': 'UNAVAILABLE', 'message': 'Down'}}), 503));

      final erpAuth = ErpAuthService(
        storage: storage,
        erpClient: ErpApiClient(customBaseUrl: 'https://erp.example.com', requireHttps: true, client: erpHttp),
      );
      final auth = AuthService(
        storage: storage,
        apiService: ApiService(customBaseUrl: 'https://att.example.com', client: legacyHttp),
        erpAuthService: erpAuth,
      );

      final res = await auth.login('TCH-1001', 'Password123!');
      expect(res.isSuccess, true);
      expect(await auth.getToken(), 'LEGACY-JWT-123');
      expect(await erpAuth.getErpToken(), isNull);

      final nav = await erpAuth.buildNavigationState(teacher: res.teacher);
      expect(nav.showStaffAttendance, true);
      expect(nav.erpUnavailableFallback, true);
      expect(nav.studentAttendanceWriteUnlocked, false);
    });

    test('Successful STANDARD exchange computes effective modules, blocks Migration 021 device ops, and revokes on logout', () async {
      final storage = FakeSecureStorage();
      final calledUrls = <String>[];
      final erpHttp = MockClient((req) async {
        calledUrls.add('${req.method} ${req.url.path}');
        if (req.url.path.endsWith('/auth/exchange')) {
          return http.Response(
            jsonEncode({
              'success': true,
              'data': {
                'access_token': 'ERP-JWT-STD-1',
                'expires_in': 900,
                'identity': {
                  'user_id': '22222222-2222-2222-2222-222222222222',
                  'school_id': '11111111-1111-1111-1111-111111111111',
                  'school_code': 'NGAS',
                  'identity_type': 'LEGACY_STAFF',
                  'role': 'TEACHER',
                  'user_code': 'TCH-1001',
                  'full_name': 'Teacher One',
                  'session_channel': 'STANDARD',
                },
              },
            }),
            200,
          );
        }
        if (req.url.path.endsWith('/ready')) {
          return http.Response(
            jsonEncode({
              'success': true,
              'data': {'status': 'ready', 'applied_migrations': 19},
            }),
            200,
          );
        }
        if (req.url.path.endsWith('/school/effective-access')) {
          return http.Response(
            jsonEncode({
              'success': true,
              'data': {
                'school_id': '11111111-1111-1111-1111-111111111111',
                'subscriptions': {
                  'ERP': {'is_valid': true, 'effective_status': 'ACTIVE'}
                },
                'modules': {
                  'STUDENT_ATTENDANCE': {'module_key': 'STUDENT_ATTENDANCE', 'subscription_scope': 'ERP', 'configured_enabled': true, 'subscription_valid': true, 'effective_enabled': true},
                  'COMMUNICATION': {'module_key': 'COMMUNICATION', 'subscription_scope': 'ERP', 'configured_enabled': true, 'subscription_valid': true, 'effective_enabled': true},
                },
              },
            }),
            200,
          );
        }
        if (req.url.path.endsWith('/auth/logout')) {
          return http.Response(jsonEncode({'success': true, 'data': {'revoked': true}}), 200);
        }
        return http.Response('{}', 404);
      });

      final erpClient = ErpApiClient(customBaseUrl: 'https://erp.example.com', requireHttps: true, client: erpHttp);
      final erpAuth = ErpAuthService(storage: storage, erpClient: erpClient);
      final teacher = Teacher(
        id: '22222222-2222-2222-2222-222222222222',
        teacherCode: 'TCH-1001',
        name: 'Teacher One',
        mobile: '9800000001',
        department: 'Math',
        designation: 'Teacher',
        status: 'active',
        role: 'TEACHER',
        schoolId: '11111111-1111-1111-1111-111111111111',
      );

      final outcome = await erpAuth.syncStandardSessionFromLegacy(
        legacyToken: 'LEGACY-JWT-123',
        expectedTeacher: teacher,
      );
      expect(outcome.connected, true);
      expect(storage.data[AppConstants.keyErpToken], 'ERP-JWT-STD-1');

      final nav = await erpAuth.buildNavigationState(teacher: teacher);
      expect(nav.showStaffAttendance, true);
      expect(nav.attendanceOnlySchool, false);
      expect(nav.showStudentAttendanceModule, true);
      expect(nav.showSchoolNoticesModule, true);
      expect(nav.migration021Applied, false);
      expect(nav.studentAttendanceWriteUnlocked, false);

      final regBlocked = await erpClient.registerMobileDevice(
        erpToken: 'ERP-JWT-STD-1',
        migration021Applied: nav.migration021Applied,
        registrationNonce: 'nonce-12345678',
      );
      expect(regBlocked.ok, false);
      expect(regBlocked.errorCode, 'MIGRATION_021_STAGED');

      await erpAuth.clearErpSession(revokeRemote: true);
      expect(calledUrls.any((u) => u.endsWith('/auth/logout')), true);
      expect(storage.data.containsKey(AppConstants.keyErpToken), false);
      expect(storage.data.containsKey(AppConstants.keyErpIdentity), false);
    });

    test('cross-school ERP identity mismatch revokes token immediately and clears storage', () async {
      final storage = FakeSecureStorage();
      bool revoked = false;
      final erpHttp = MockClient((req) async {
        if (req.url.path.endsWith('/auth/exchange')) {
          return http.Response(
            jsonEncode({
              'success': true,
              'data': {
                'access_token': 'MISMATCH-TOKEN',
                'expires_in': 900,
                'identity': {
                  'user_id': '22222222-2222-2222-2222-222222222222',
                  'school_id': '99999999-9999-9999-9999-999999999999',
                  'role': 'TEACHER',
                  'identity_type': 'LEGACY_STAFF',
                  'user_code': 'TCH-1001',
                  'full_name': 'Other School',
                  'session_channel': 'STANDARD',
                },
              },
            }),
            200,
          );
        }
        if (req.url.path.endsWith('/auth/logout')) {
          revoked = true;
          return http.Response(jsonEncode({'success': true, 'data': {'revoked': true}}), 200);
        }
        return http.Response('{}', 404);
      });

      final erpAuth = ErpAuthService(
        storage: storage,
        erpClient: ErpApiClient(customBaseUrl: 'https://erp.example.com', requireHttps: true, client: erpHttp),
      );
      final teacher = Teacher(
        id: '22222222-2222-2222-2222-222222222222',
        teacherCode: 'TCH-1001',
        name: 'Teacher One',
        mobile: '9800000001',
        department: 'Math',
        designation: 'Teacher',
        status: 'active',
        role: 'TEACHER',
        schoolId: '11111111-1111-1111-1111-111111111111',
      );

      final outcome = await erpAuth.syncStandardSessionFromLegacy(
        legacyToken: 'LEGACY-JWT',
        expectedTeacher: teacher,
      );
      expect(outcome.connected, false);
      expect(outcome.errorCode, 'IDENTITY_SCOPE_MISMATCH');
      expect(revoked, true);
      expect(storage.data.containsKey(AppConstants.keyErpToken), false);
    });
  });
}
