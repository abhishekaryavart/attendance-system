class AppConstants {
  static const String appName = 'School Teacher Attendance';
  static const String appVersion = '1.0.0';

  // Base URL for physical mobile testing
  static const String baseUrl = 'http://118.139.164.30:5000';

  // Centralized Flask API Base URL
  static const String apiBaseUrl = String.fromEnvironment(
    'API_BASE_URL',
    defaultValue: '$baseUrl/api',
  );

  // HTTP Configuration
  static const int apiTimeoutSeconds = 15;

  // Secure Storage Keys
  static const String keyAuthToken = 'auth_token';
  static const String keyTeacherProfile = 'teacher_profile';

  // Exact Multi-Tenant & Status Error Messages
  static const String inactiveSchoolMessage =
      'Your school account is currently inactive. Please contact the IndicPro administrator.';
  static const String inactiveTeacherMessage =
      'Your teacher account is currently inactive. Please contact your school administrator.';
  static const String unauthorizedRoleMessage =
      'Mobile app access is restricted to Teachers only.';
  static const String wrongSchoolMessage =
      'This QR code belongs to a different school.';

  // Named App Routes
  static const String routeLogin = '/login';
  static const String routeDashboard = '/dashboard';
  static const String routeQrScanner = '/qr-scanner';
  static const String routeAttendanceResult = '/result';
  static const String routeAttendanceHistory = '/history';
  static const String routeAttendanceReport = '/report';
  static const String routeNotifications = '/notifications';
  static const String apiEndpointNotifications = '/notifications';
}
