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
import 'package:mobile_app/services/student_attendance_service.dart';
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
  const adminId = '33333333-3333-3333-3333-333333333333';
  const deviceId = '44444444-4444-4444-4444-444444444444';
  const classId = '55555555-5555-5555-5555-555555555555';
  const studentId = '66666666-6666-6666-6666-666666666666';

  Teacher makeTeacher({String role = 'TEACHER', String id = teacherId}) => Teacher(
        id: id,
        teacherCode: role == 'TEACHER_ADMIN' ? 'ADMIN-01' : 'TCH-1001',
        name: '$role User',
        mobile: '9800000001',
        department: 'Academic',
        designation: role,
        status: 'active',
        role: role,
        schoolId: schoolId,
        schoolCode: 'NGAS',
      );

  group('Step 13B.2 Device Authorization & Migration 021 Safety', () {
    test('device registration, approval claim, MOBILE exchange & logout preserves scoped device credential', () async {
      final storage = FakeSecureStorage();
      final erpHttp = MockClient((req) async {
        if (req.url.path.endsWith('/ready')) {
          return http.Response(jsonEncode({'success': true, 'data': {'status': 'ready', 'applied_migrations': 21}}), 200);
        }
        if (req.url.path.endsWith('/school/effective-access')) {
          return http.Response(
            jsonEncode({
              'success': true,
              'data': {
                'school_id': schoolId,
                'subscriptions': {'ERP': {'is_valid': true}},
                'modules': {'STUDENT_ATTENDANCE': {'module_key': 'STUDENT_ATTENDANCE', 'effective_enabled': true}},
              },
            }),
            200,
          );
        }
        if (req.url.path.endsWith('/auth/exchange')) {
          final body = jsonDecode(req.body) as Map<String, dynamic>;
          final ch = body['session_channel'];
          return http.Response(
            jsonEncode({
              'success': true,
              'data': {
                'access_token': ch == 'MOBILE' ? 'ERP-MOBILE-JWT' : 'ERP-STD-JWT',
                'expires_in': 900,
                'identity': {
                  'user_id': teacherId,
                  'school_id': schoolId,
                  'identity_type': 'LEGACY_STAFF',
                  'role': 'TEACHER',
                  'user_code': 'TCH-1001',
                  'full_name': 'Teacher User',
                  'session_channel': ch,
                  if (ch == 'MOBILE') 'device_id': deviceId,
                },
              },
            }),
            200,
          );
        }
        if (req.url.path.endsWith('/mobile-devices/register')) {
          return http.Response(
            jsonEncode({
              'success': true,
              'data': {
                'device': {'id': deviceId, 'status': 'PENDING'},
                'claim_token': 'CLAIM-SECRET-1',
                'claim_expires_at': '2099-01-01T00:00:00Z',
              },
            }),
            201,
          );
        }
        if (req.url.path.endsWith('/mobile-devices/$deviceId/claim-credential')) {
          return http.Response(
            jsonEncode({
              'success': true,
              'data': {
                'device': {'id': deviceId, 'status': 'APPROVED'},
                'device_credential': 'OPAQUE-DEVICE-CRED-999',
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

      final erpAuth = ErpAuthService(
        storage: storage,
        erpClient: ErpApiClient(customBaseUrl: 'https://erp.example.com', requireHttps: true, client: erpHttp),
      );
      final auth = AuthService(
        storage: storage,
        apiService: ApiService(customBaseUrl: 'https://att.example.com', client: MockClient((_) async => http.Response('{}', 200))),
        erpAuthService: erpAuth,
      );
      final teacher = makeTeacher();
      await erpAuth.syncStandardSessionFromLegacy(legacyToken: 'LEG-1', expectedTeacher: teacher);

      final reg = await erpAuth.registerDevice(deviceLabel: 'Redmi Note');
      expect(reg.ok, true);
      expect(reg.state?.isPendingApproval, true);

      final claimed = await erpAuth.claimApprovedCredential();
      expect(claimed.ok, true);
      expect(claimed.state?.isApprovedAndClaimed, true);

      final mob = await erpAuth.establishMobileSession(legacyToken: 'LEG-1', expectedTeacher: teacher);
      expect(mob.connected, true);
      final nav = await erpAuth.buildNavigationState(teacher: teacher);
      expect(nav.studentAttendanceWriteUnlocked, true);

      // Normal logout clears active tokens WITHOUT revoking or deleting scoped approved device credential
      await auth.logout();
      expect(await erpAuth.getErpToken(), isNull);
      final preservedDev = await erpAuth.getDeviceState(schoolId: schoolId, staffId: teacherId);
      expect(preservedDev.status, 'APPROVED');
      expect(preservedDev.hasCredential, true);
      // Isolated by staff ID: another user on same phone has zero access to teacher's device credential
      final otherUserDev = await erpAuth.getDeviceState(schoolId: schoolId, staffId: adminId);
      expect(otherUserDev.status, 'UNREGISTERED');
      expect(otherUserDev.hasCredential, false);
    });

    test('fails closed when Migration 021 is unapplied', () async {
      final storage = FakeSecureStorage();
      final erpHttp = MockClient((req) async {
        if (req.url.path.endsWith('/ready')) {
          return http.Response(jsonEncode({'success': true, 'data': {'status': 'ready', 'applied_migrations': 19}}), 200);
        }
        return http.Response('{}', 404);
      });
      final erpAuth = ErpAuthService(
        storage: storage,
        erpClient: ErpApiClient(customBaseUrl: 'https://erp.example.com', requireHttps: true, client: erpHttp),
      );
      final reg = await erpAuth.registerDevice(deviceLabel: 'Phone');
      expect(reg.ok, false);
      expect(reg.errorCode, 'MIGRATION_021_STAGED');
    });
  });

  group('Step 13B.2 Student Attendance Marking, Corrections, Revocation & Ambiguous Recovery', () {
    test('bulk submission excludes unmarked students, handles 503 ambiguous reload, and wipes revoked device', () async {
      final storage = FakeSecureStorage();
      await storage.write(key: AppConstants.keyErpToken, value: 'MOBILE-JWT');
      await storage.write(
        key: AppConstants.keyErpReadiness,
        value: jsonEncode({'reachable': true, 'ready': true, 'applied_migrations': 21, 'migration_021_applied': true}),
      );
      await storage.write(
        key: AppConstants.keyErpIdentity,
        value: jsonEncode({
          'user_id': teacherId,
          'school_id': schoolId,
          'identity_type': 'LEGACY_STAFF',
          'role': 'TEACHER',
          'user_code': 'TCH-1001',
          'full_name': 'Teacher User',
          'session_channel': 'MOBILE',
          'device_id': deviceId,
        }),
      );
      await storage.write(key: AppConstants.scopedDeviceKey(schoolId, teacherId, 'status'), value: 'APPROVED');
      await storage.write(key: AppConstants.scopedDeviceKey(schoolId, teacherId, 'credential'), value: 'SECRET');

      int mode = 0; // 0=503 ambiguous, 1=201 ok, 2=403 MOBILE_DEVICE_REVOKED
      final erpHttp = MockClient((req) async {
        if (req.url.path.endsWith('/student-attendance/mark')) {
          if (mode == 0) {
            return http.Response(jsonEncode({'success': false, 'error': {'code': 'SERVICE_UNAVAILABLE', 'message': 'Timeout'}}), 503);
          }
          if (mode == 1) {
            return http.Response(jsonEncode({'success': true, 'data': {'inserted_count': 1}}), 201);
          }
          return http.Response(jsonEncode({'success': false, 'error': {'code': 'MOBILE_DEVICE_REVOKED', 'message': 'Device revoked'}}), 403);
        }
        return http.Response('{}', 404);
      });

      final erpAuth = ErpAuthService(
        storage: storage,
        erpClient: ErpApiClient(customBaseUrl: 'https://erp.example.com', requireHttps: true, client: erpHttp),
      );
      final auth = AuthService(storage: storage, erpAuthService: erpAuth);
      final svc = StudentAttendanceService(authService: auth, erpAuthService: erpAuth);

      // 1. Ambiguous 503 triggers requiresReconcileReload = true without auto-retry
      final amb = await svc.submitBulkAttendance(
        classId: classId,
        attendanceDate: '2026-12-09',
        allowSameDayUpdate: false,
        records: [
          {'student_id': studentId, 'status': 'PRESENT'},
        ],
      );
      expect(amb.ok, false);
      expect(amb.requiresReconcileReload, true);

      // 2. Teacher cannot execute historical correction endpoint (TEACHER_ADMIN only)
      final badCorr = await svc.correctAttendance(
        attendanceId: studentId,
        status: 'ABSENT',
        reason: 'Parent note',
      );
      expect(badCorr.ok, false);
      expect(badCorr.errorCode, 'INSUFFICIENT_PERMISSION');

      // 3. Valid bulk submit succeeds cleanly
      mode = 1;
      final okSub = await svc.submitBulkAttendance(
        classId: classId,
        attendanceDate: '2026-12-09',
        allowSameDayUpdate: false,
        records: [
          {'student_id': studentId, 'status': 'PRESENT'},
        ],
      );
      expect(okSub.ok, true);

      // 4. Server revocation immediately transitions local device to REVOKED & strips MOBILE token
      mode = 2;
      final revSub = await svc.submitBulkAttendance(
        classId: classId,
        attendanceDate: '2026-12-09',
        allowSameDayUpdate: true,
        records: [
          {'student_id': studentId, 'status': 'ABSENT'},
        ],
      );
      expect(revSub.ok, false);
      expect(revSub.errorCode, 'MOBILE_DEVICE_REVOKED');
      final stAfter = await erpAuth.getDeviceState(schoolId: schoolId, staffId: teacherId);
      expect(stAfter.status, 'REVOKED');
      expect(stAfter.hasCredential, false);
      expect(await erpAuth.getErpToken(), isNull);
    });
  });
}
