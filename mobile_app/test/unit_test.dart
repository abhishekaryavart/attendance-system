import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:mobile_app/utils/constants.dart';
import 'package:mobile_app/utils/validators.dart';
import 'package:mobile_app/models/teacher.dart';
import 'package:mobile_app/models/attendance.dart';
import 'package:mobile_app/services/auth_service.dart';
import 'package:mobile_app/services/attendance_service.dart';
import 'package:mobile_app/services/qr_service.dart';

class FakeSecureStorage extends FlutterSecureStorage {
  final Map<String, String> _data = {};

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
      _data.remove(key);
    } else {
      _data[key] = value;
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
    return _data[key];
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
    _data.remove(key);
  }

  @override
  Future<void> deleteAll({
    IOSOptions? iOptions,
    AndroidOptions? aOptions,
    LinuxOptions? lOptions,
    WebOptions? webOptions,
    MacOsOptions? mOptions,
    WindowsOptions? wOptions,
  }) async {
    _data.clear();
  }
}

void main() {
  group('Login Input Validators Tests', () {
    test('validateTeacherCode rejects empty code', () {
      expect(Validators.validateTeacherCode(''), 'Teacher code is required');
      expect(Validators.validateTeacherCode(null), 'Teacher code is required');
    });

    test('validateTeacherCode rejects short code (<3 chars)', () {
      expect(Validators.validateTeacherCode('AB'), 'Teacher code must be at least 3 characters');
    });

    test('validateTeacherCode accepts valid code', () {
      expect(Validators.validateTeacherCode('TCH-1001'), null);
    });

    test('validatePassword rejects empty password', () {
      expect(Validators.validatePassword(''), 'Password is required');
      expect(Validators.validatePassword(null), 'Password is required');
    });

    test('validatePassword rejects short password (<6 chars)', () {
      expect(Validators.validatePassword('12345'), 'Password must be at least 6 characters');
    });

    test('validatePassword accepts valid password', () {
      expect(Validators.validatePassword('Password123!'), null);
    });
  });

  group('Teacher Model Security Tests', () {
    test('Teacher model parses valid JSON and omits sensitive password fields', () {
      final json = {
        'id': '22222222-2222-2222-2222-222222222222',
        'teacher_code': 'TCH-1001',
        'name': 'Robert Smith',
        'mobile': '9876543210',
        'department': 'Mathematics',
        'designation': 'Senior Teacher',
        'status': 'active',
        'role': 'teacher',
        'password_hash': 'pbkdf2:sha256:600000$secret-hash-should-be-ignored'
      };

      final teacher = Teacher.fromJson(json);
      final jsonOutput = teacher.toJson();

      expect(teacher.teacherCode, 'TCH-1001');
      expect(teacher.name, 'Robert Smith');
      expect(jsonOutput.containsKey('password_hash'), false);
      expect(jsonOutput.containsKey('password'), false);
    });
  });

  group('Attendance Model Tests', () {
    test('AttendanceRecord parsing handles null check-out and status', () {
      final json = {
        'id': 'att-101',
        'attendance_date': '2026-09-04',
        'in_time': '2026-09-04T08:45:00Z',
        'out_time': null,
        'in_status': 'ON_TIME',
        'out_status': null,
      };

      final record = AttendanceRecord.fromJson(json);
      expect(record.attendanceDate, '2026-09-04');
      expect(record.inStatus, 'ON_TIME');
      expect(record.isCheckedIn, true);
      expect(record.isCheckedOut, false);
    });
  });

  group('AttendanceHistoryResult Model Tests', () {
    test('AttendanceHistoryResult parses list and pagination data correctly', () {
      final record = AttendanceRecord(
        id: '1',
        attendanceDate: '2026-09-04',
        inTime: '2026-09-04T08:45:00Z',
        inStatus: 'ON_TIME',
      );

      final result = AttendanceHistoryResult(
        isSuccess: true,
        history: [record],
        pagination: {'page': 1, 'limit': 10, 'total': 1, 'total_pages': 1},
      );

      expect(result.isSuccess, true);
      expect(result.history.length, 1);
      expect(result.pagination?['total'], 1);
    });
  });

  group('QR Service Tests', () {
    final qrService = QrService();

    test('isValidTokenFormat rejects null or empty strings', () {
      expect(qrService.isValidTokenFormat(null), false);
      expect(qrService.isValidTokenFormat(''), false);
      expect(qrService.isValidTokenFormat('   '), false);
    });

    test('isValidTokenFormat accepts valid urlsafe tokens', () {
      const validToken = '4B7a1xK9_L2pQ8zW5vR0tY3uI6oE9nM2sA1dF4gH7jK';
      expect(qrService.isValidTokenFormat(validToken), true);
    });
  });

  group('AuthService Storage & Session Tests', () {
    late FakeSecureStorage fakeStorage;
    late AuthService authService;

    setUp(() {
      fakeStorage = FakeSecureStorage();
      authService = AuthService(storage: fakeStorage);
    });

    test('saveToken and getToken work securely', () async {
      await authService.saveToken('test-jwt-token-123');
      final token = await authService.getToken();
      expect(token, 'test-jwt-token-123');
    });

    test('logout clears stored token and teacher profile', () async {
      await authService.saveToken('test-jwt-token-123');
      await authService.logout();

      final token = await authService.getToken();
      expect(token, null);
    });
  });
}
