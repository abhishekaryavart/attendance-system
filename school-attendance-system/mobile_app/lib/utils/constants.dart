class AppConstants {
  static const String appName = 'School Teacher Attendance';
  static const String appVersion = '1.0.0';

  // Centralized Flask API Base URL (Change for local network/production deployment)
  static const String apiBaseUrl = 'http://10.145.66.13:5000/api';

  // HTTP Configuration
  static const int apiTimeoutSeconds = 15;

  // Secure Storage Keys
  static const String keyAuthToken = 'auth_token';
  static const String keyTeacherProfile = 'teacher_profile';

  // Named App Routes
  static const String routeLogin = '/login';
  static const String routeDashboard = '/dashboard';
  static const String routeQrScanner = '/qr-scanner';
  static const String routeAttendanceResult = '/result';
  static const String routeAttendanceHistory = '/history';
}
