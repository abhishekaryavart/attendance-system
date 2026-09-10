import 'package:flutter/material.dart';
import 'utils/constants.dart';
import 'services/auth_service.dart';
import 'screens/login_screen.dart';
import 'screens/dashboard_screen.dart';
import 'screens/qr_scanner_screen.dart';
import 'screens/attendance_result_screen.dart';
import 'screens/attendance_history_screen.dart';

void main() {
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
    return const Scaffold(
      body: Center(
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            Icon(Icons.school, size: 72, color: Colors.indigo),
            SizedBox(height: 24),
            CircularProgressIndicator(),
            SizedBox(height: 16),
            Text('Verifying session...', style: TextStyle(color: Colors.grey)),
          ],
        ),
      ),
    );
  }
}
