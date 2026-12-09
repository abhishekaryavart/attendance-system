import 'dart:convert';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:mobile_app/services/auth_service.dart';
import 'package:mobile_app/services/erp_api_client.dart';
import 'package:mobile_app/services/erp_auth_service.dart';
import 'package:mobile_app/services/erp_notice_service.dart';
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

  const schoolId = '11111111-1111-1111-1111-111111111111';
  const teacherId = '22222222-2222-2222-2222-222222222222';

  group('Step 13B.3 Published School Notices & Final Mobile Verification', () {
    test('lists authorized published notices with category filter and filters out non-PUBLISHED records', () async {
      final storage = FakeSecureStorage();
      await storage.write(key: AppConstants.keyErpToken, value: 'STD-JWT');
      await storage.write(
        key: AppConstants.keyErpReadiness,
        value: jsonEncode({'reachable': true, 'ready': true, 'applied_migrations': 19}),
      );
      await storage.write(
        key: AppConstants.keyErpIdentity,
        value: jsonEncode({
          'user_id': teacherId,
          'school_id': schoolId,
          'role': 'TEACHER',
          'identity_type': 'LEGACY_STAFF',
          'user_code': 'TCH-1001',
          'full_name': 'Teacher One',
          'session_channel': 'STANDARD',
        }),
      );
      await storage.write(
        key: AppConstants.keyErpAccess,
        value: jsonEncode({
          'school_id': schoolId,
          'subscriptions': {'ERP': {'is_valid': true}},
          'modules': {
            'COMMUNICATION': {'module_key': 'COMMUNICATION', 'effective_enabled': true},
            'STUDENT_ATTENDANCE': {'module_key': 'STUDENT_ATTENDANCE', 'effective_enabled': true},
          },
        }),
      );

      final erpHttp = MockClient((req) async {
        expect(req.url.path.endsWith('/communication/notices'), true);
        expect(req.url.queryParameters['state'], 'PUBLISHED');
        expect(req.url.queryParameters['category'], 'EXAMINATION');
        return http.Response(
          jsonEncode({
            'success': true,
            'data': {
              'notices': [
                {
                  'id': 'n-1',
                  'title': 'Half Yearly Exam Schedule',
                  'body': 'Starts Monday 9 AM',
                  'category': 'EXAMINATION',
                  'audience_scope': 'ALL_TEACHERS',
                  'state': 'PUBLISHED',
                },
                {
                  'id': 'n-draft',
                  'title': 'Hidden Draft',
                  'body': 'Should never display',
                  'category': 'EXAMINATION',
                  'audience_scope': 'SCHOOL_WIDE',
                  'state': 'DRAFT',
                },
              ],
            },
          }),
          200,
        );
      });

      final erpAuth = ErpAuthService(
        storage: storage,
        erpClient: ErpApiClient(customBaseUrl: 'https://erp.example.com', requireHttps: true, client: erpHttp),
      );
      final svc = ErpNoticeService(
        authService: AuthService(storage: storage, erpAuthService: erpAuth),
        erpAuthService: erpAuth,
      );

      final res = await svc.listPublishedNotices(category: 'EXAMINATION');
      expect(res.ok, true);
      expect(res.data?.length, 1);
      expect(res.data?.first.title, 'Half Yearly Exam Schedule');
    });

    test('denies notices when COMMUNICATION module is disabled on school entitlement', () async {
      final storage = FakeSecureStorage();
      await storage.write(key: AppConstants.keyErpToken, value: 'STD-JWT');
      await storage.write(
        key: AppConstants.keyErpReadiness,
        value: jsonEncode({'reachable': true, 'ready': true, 'applied_migrations': 19}),
      );
      await storage.write(
        key: AppConstants.keyErpIdentity,
        value: jsonEncode({
          'user_id': teacherId,
          'school_id': schoolId,
          'role': 'TEACHER',
          'identity_type': 'LEGACY_STAFF',
          'user_code': 'TCH-1001',
          'full_name': 'Teacher One',
          'session_channel': 'STANDARD',
        }),
      );
      await storage.write(
        key: AppConstants.keyErpAccess,
        value: jsonEncode({
          'school_id': schoolId,
          'subscriptions': {'ERP': {'is_valid': true}},
          'modules': {
            'COMMUNICATION': {'module_key': 'COMMUNICATION', 'effective_enabled': false},
          },
        }),
      );

      final erpAuth = ErpAuthService(
        storage: storage,
        erpClient: ErpApiClient(
          customBaseUrl: 'https://erp.example.com',
          requireHttps: true,
          client: MockClient((_) async => throw StateError('Must fail closed before network call')),
        ),
      );
      final svc = ErpNoticeService(
        authService: AuthService(storage: storage, erpAuthService: erpAuth),
        erpAuthService: erpAuth,
      );

      final res = await svc.listPublishedNotices();
      expect(res.ok, false);
      expect(res.errorCode, 'COMMUNICATION_MODULE_DISABLED');
    });
  });
}
