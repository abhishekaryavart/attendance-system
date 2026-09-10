import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:mobile_app/screens/login_screen.dart';
import 'package:mobile_app/screens/qr_scanner_screen.dart';
import 'package:mobile_app/screens/attendance_result_screen.dart';
import 'package:mobile_app/screens/attendance_history_screen.dart';
import 'package:mobile_app/widgets/status_badge.dart';
import 'package:mobile_app/models/attendance.dart';
import 'package:mobile_app/services/auth_service.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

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
}

void main() {
  testWidgets('LoginScreen displays title, input fields, and Sign In button', (WidgetTester tester) async {
    final fakeStorage = FakeSecureStorage();
    final authService = AuthService(storage: fakeStorage);

    await tester.pumpWidget(MaterialApp(
      home: LoginScreen(authService: authService),
    ));

    expect(find.text('Teacher Sign In'), findsOneWidget);
    expect(find.text('Teacher Code'), findsOneWidget);
    expect(find.text('Password'), findsOneWidget);
    expect(find.widgetWithText(ElevatedButton, 'Sign In'), findsOneWidget);
  });

  testWidgets('StatusBadge renders correctly for different statuses', (WidgetTester tester) async {
    await tester.pumpWidget(const MaterialApp(
      home: Scaffold(
        body: Column(
          children: [
            StatusBadge(status: 'ON_TIME'),
            StatusBadge(status: 'LATE_IN'),
            StatusBadge(status: 'EARLY_OUT'),
            StatusBadge(status: 'MISSING_OUT'),
          ],
        ),
      ),
    ));

    expect(find.text('ON TIME'), findsOneWidget);
    expect(find.text('LATE IN'), findsOneWidget);
    expect(find.text('EARLY OUT'), findsOneWidget);
    expect(find.text('MISSING OUT'), findsOneWidget);
  });

  testWidgets('AttendanceResultScreen renders confirmation details', (WidgetTester tester) async {
    final record = AttendanceRecord(
      id: 'att-1',
      attendanceDate: '2026-09-04',
      inTime: '2026-09-04T08:45:00Z',
      inStatus: 'ON_TIME',
    );

    await tester.pumpWidget(MaterialApp(
      home: AttendanceResultScreen(
        message: 'Check-in recorded successfully',
        record: record,
      ),
    ));

    expect(find.text('Check-in recorded successfully'), findsOneWidget);
    expect(find.text('ON TIME'), findsOneWidget);
    expect(find.text('Back to Dashboard'), findsOneWidget);
  });

  testWidgets('AttendanceHistoryScreen displays title and filter dropdown', (WidgetTester tester) async {
    await tester.pumpWidget(const MaterialApp(
      home: AttendanceHistoryScreen(),
    ));

    expect(find.text('Attendance History'), findsOneWidget);
    expect(find.text('Filter Month:'), findsOneWidget);
  });

  testWidgets('QrScannerScreen renders IN and OUT titles correctly', (WidgetTester tester) async {
    await tester.pumpWidget(const MaterialApp(
      home: QrScannerScreen(mode: 'IN'),
    ));

    expect(find.text('Scan IN QR Code'), findsOneWidget);

    await tester.pumpWidget(const MaterialApp(
      home: QrScannerScreen(mode: 'OUT'),
    ));

    expect(find.text('Scan OUT QR Code'), findsOneWidget);
  });
}
