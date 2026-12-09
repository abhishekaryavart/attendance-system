import 'package:flutter/material.dart';
import 'utils/constants.dart';
import 'services/auth_service.dart';
import 'services/push_notification_service.dart';
import 'screens/login_screen.dart';
import 'screens/dashboard_screen.dart';
import 'screens/qr_scanner_screen.dart';
import 'screens/attendance_result_screen.dart';
import 'screens/attendance_history_screen.dart';
import 'screens/attendance_report_screen.dart';
import 'screens/notifications_screen.dart';
import 'screens/device_enrollment_screen.dart';
import 'screens/student_attendance_screen.dart';
import 'screens/erp_notices_screen.dart';

void main() async {
  WidgetsFlutterBinding.ensureInitialized();

  // Initialize local notifications + workmanager for background push
  await PushNotificationService.initialize();

  runApp(const TeacherAttendanceApp());
}

class TeacherAttendanceApp extends StatelessWidget {
  final AuthService? authService;

  const TeacherAttendanceApp({
    super.key,
    this.authService,
  });

  @override
  Widget build(BuildContext context) {
    final effectiveAuthService = authService ?? AuthService();

    return MaterialApp(
      title: AppConstants.appName,
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        useMaterial3: true,
        colorScheme: ColorScheme.fromSeed(
          seedColor: Colors.indigo,
          brightness: Brightness.light,
        ),
        appBarTheme: const AppBarTheme(
          centerTitle: true,
          elevation: 0,
          backgroundColor: Colors.indigo,
          foregroundColor: Colors.white,
        ),
      ),
      home: AuthCheckScreen(authService: effectiveAuthService),
      routes: {
        AppConstants.routeLogin: (context) => LoginScreen(authService: effectiveAuthService),
        AppConstants.routeDashboard: (context) => DashboardScreen(authService: effectiveAuthService),
        AppConstants.routeQrScanner: (context) => const QrScannerScreen(),
        AppConstants.routeAttendanceResult: (context) => const AttendanceResultScreen(),
        AppConstants.routeAttendanceHistory: (context) => const AttendanceHistoryScreen(),
        AppConstants.routeAttendanceReport: (context) => const AttendanceReportScreen(),
        AppConstants.routeNotifications: (context) => const NotificationsScreen(),
        AppConstants.routeDeviceEnrollment: (context) => DeviceEnrollmentScreen(authService: effectiveAuthService),
        AppConstants.routeStudentAttendance: (context) => StudentAttendanceScreen(authService: effectiveAuthService),
        AppConstants.routeErpNotices: (context) => ErpNoticesScreen(authService: effectiveAuthService),
      },
    );
  }
}

class AuthCheckScreen extends StatefulWidget {
  final AuthService authService;

  const AuthCheckScreen({
    super.key,
    required this.authService,
  });

  @override
  State<AuthCheckScreen> createState() => _AuthCheckScreenState();
}

class _AuthCheckScreenState extends State<AuthCheckScreen> {
  @override
  void initState() {
    super.initState();
    _checkAuthSession();
  }

  Future<void> _checkAuthSession() async {
    final isLoggedIn = await widget.authService.isLoggedIn();
    if (!mounted) return;

    if (isLoggedIn) {
      Navigator.pushReplacementNamed(context, AppConstants.routeDashboard);
    } else {
      Navigator.pushReplacementNamed(context, AppConstants.routeLogin);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: Colors.white,
      body: Center(
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            const Icon(Icons.school, size: 80, color: Colors.indigo),
            const SizedBox(height: 24),
            const Text(
              'IndicPro',
              style: TextStyle(
                fontSize: 36,
                fontWeight: FontWeight.bold,
                color: Colors.indigo,
                letterSpacing: 1.2,
              ),
            ),
            const SizedBox(height: 8),
            Text(
              'Teacher Attendance System',
              style: TextStyle(
                fontSize: 16,
                fontWeight: FontWeight.w600,
                color: Colors.amber.shade700,
                letterSpacing: 0.5,
              ),
            ),
            const SizedBox(height: 48),
            const CircularProgressIndicator(
              valueColor: AlwaysStoppedAnimation<Color>(Colors.indigo),
            ),
          ],
        ),
      ),
      bottomNavigationBar: const Padding(
        padding: EdgeInsets.all(16.0),
        child: Text(
          '© IndicPro.com | In Collaboration with NGAS | All Rights Reserved',
          textAlign: TextAlign.center,
          style: TextStyle(fontSize: 10, color: Colors.grey),
        ),
      ),
    );
  }
}

