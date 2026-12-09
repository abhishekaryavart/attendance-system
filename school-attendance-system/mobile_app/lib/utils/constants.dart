class AppConstants {
  static const String appName = 'School Teacher Attendance';
  static const String appVersion = '1.0.0';

  // Base URL for physical mobile testing
  static const String baseUrl = 'http://118.139.164.30:5000';

  // Centralized Flask API Base URL (Legacy Attendance Backend :5000)
  static const String apiBaseUrl = String.fromEnvironment(
    'API_BASE_URL',
    defaultValue: '$baseUrl/api',
  );

  // Separate Centralized ERP Backend Base URL (:5001)
  static const String defaultErpOrigin = 'http://118.139.164.30:5001';
  static const String erpBaseUrl = String.fromEnvironment(
    'ERP_BASE_URL',
    defaultValue: '$defaultErpOrigin/api/erp',
  );
  static const bool erpRequireHttps = bool.fromEnvironment(
    'ERP_REQUIRE_HTTPS',
    defaultValue: false,
  );

  // HTTP Configuration
  static const int apiTimeoutSeconds = 15;
  static const int erpReadTimeoutSeconds = 12;
  static const int erpWriteTimeoutSeconds = 15;
  static const int erpRenewSkewSeconds = 90;

  // Secure Storage Keys (FlutterSecureStorage only — never SharedPreferences)
  static const String keyAuthToken = 'auth_token';
  static const String keyTeacherProfile = 'teacher_profile';
  static const String keyErpToken = 'erp_access_token';
  static const String keyErpTokenExp = 'erp_access_exp';
  static const String keyErpIdentity = 'erp_identity';
  static const String keyErpChannel = 'erp_session_channel';
  static const String keyErpAccess = 'erp_effective_access';
  static const String keyErpReadiness = 'erp_readiness';
  static const String keyMobileDeviceId = 'erp_mobile_device_id';
  static const String keyMobileDeviceCredential = 'erp_mobile_device_credential';
  static const String keyMobileDeviceStatus = 'erp_mobile_device_status';
  static const String keyScopedDevicePrefix = 'erp_dev_v1';

  static String scopedDeviceKey(String schoolId, String staffId, String field) =>
      '${keyScopedDevicePrefix}_${schoolId.trim()}_${staffId.trim()}_$field';

  // Exact Multi-Tenant & Status Error Messages
  static const String inactiveSchoolMessage =
      'Your school account is currently inactive. Please contact the IndicPro administrator.';
  static const String inactiveTeacherMessage =
      'Your teacher account is currently inactive. Please contact your school administrator.';
  static const String unauthorizedRoleMessage =
      'Mobile app access is restricted to Teachers only.';
  static const String unauthorizedMobileRoleMessage =
      'Mobile app access is restricted to Teachers and School Administrators.';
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
  static const String routeStudentAttendance = '/erp/student-attendance';
  static const String routeErpNotices = '/erp/notices';
  static const String routeDeviceEnrollment = '/erp/device-enrollment';
  static const String apiEndpointNotifications = '/notifications';
}
