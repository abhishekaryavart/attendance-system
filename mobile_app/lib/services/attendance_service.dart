import '../models/attendance.dart';
import 'api_service.dart';
import 'auth_service.dart';

class AttendanceResult {
  final bool isSuccess;
  final bool isUnauthorized;
  final AttendanceRecord? attendance;
  final String? errorMessage;

  AttendanceResult({
    required this.isSuccess,
    this.isUnauthorized = false,
    this.attendance,
    this.errorMessage,
  });
}

class AttendanceScanResult {
  final bool isSuccess;
  final bool isUnauthorized;
  final String? message;
  final String? errorCode;
  final AttendanceRecord? attendance;

  AttendanceScanResult({
    required this.isSuccess,
    this.isUnauthorized = false,
    this.message,
    this.errorCode,
    this.attendance,
  });
}

class AttendanceHistoryResult {
  final bool isSuccess;
  final bool isUnauthorized;
  final List<AttendanceRecord> history;
  final Map<String, dynamic>? pagination;
  final String? errorMessage;

  AttendanceHistoryResult({
    required this.isSuccess,
    this.isUnauthorized = false,
    this.history = const [],
    this.pagination,
    this.errorMessage,
  });
}

class AttendanceService {
  final ApiService _apiService;
  final AuthService _authService;

  AttendanceService({
    ApiService? apiService,
    AuthService? authService,
  })  : _apiService = apiService ?? ApiService(),
        _authService = authService ?? AuthService();

  /// Fetches today's attendance record for the authenticated teacher from GET /api/attendance/today
  Future<AttendanceResult> getTodayAttendance() async {
    final token = await _authService.getToken();
    if (token == null || token.isEmpty) {
      return AttendanceResult(
        isSuccess: false,
        isUnauthorized: true,
        errorMessage: 'Authentication token missing. Please log in again.',
      );
    }

    final response = await _apiService.get('/attendance/today', token: token);

    if (response.statusCode == 401) {
      await _authService.logout();
      return AttendanceResult(
        isSuccess: false,
        isUnauthorized: true,
        errorMessage: 'Session expired. Please sign in again.',
      );
    }

    if (!response.isSuccess || response.data == null) {
      return AttendanceResult(
        isSuccess: false,
        errorMessage: response.errorMessage ?? 'Failed to load today\'s attendance record.',
      );
    }

    final data = response.data;
    if (data is Map<String, dynamic> && data['attendance'] != null) {
      final attMap = data['attendance'] as Map<String, dynamic>;
      final record = AttendanceRecord.fromJson(attMap);
      return AttendanceResult(
        isSuccess: true,
        attendance: record,
      );
    }

    // No attendance marked yet today
    return AttendanceResult(
      isSuccess: true,
      attendance: null,
    );
  }

  /// Sends scanned QR token to Flask REST API: POST /api/attendance/scan
  Future<AttendanceScanResult> scanAttendance(String qrToken) async {
    final cleanToken = qrToken.trim();
    if (cleanToken.isEmpty) {
      return AttendanceScanResult(
        isSuccess: false,
        message: 'Scanned QR token cannot be empty.',
        errorCode: 'invalid_request',
      );
    }

    final token = await _authService.getToken();
    if (token == null || token.isEmpty) {
      return AttendanceScanResult(
        isSuccess: false,
        isUnauthorized: true,
        message: 'Authentication token missing. Please log in again.',
        errorCode: 'unauthorized',
      );
    }

    final response = await _apiService.post(
      '/attendance/scan',
      token: token,
      body: {
        'token': cleanToken,
      },
    );

    if (response.statusCode == 401) {
      await _authService.logout();
      return AttendanceScanResult(
        isSuccess: false,
        isUnauthorized: true,
        message: 'Session expired. Please sign in again.',
        errorCode: 'unauthorized',
      );
    }

    if (!response.isSuccess || response.data == null) {
      final data = response.data;
      String? errCode;
      String? msg = response.errorMessage;

      if (data is Map<String, dynamic>) {
        errCode = data['error']?.toString();
        msg = data['message']?.toString() ?? msg;
      }

      return AttendanceScanResult(
        isSuccess: false,
        errorCode: errCode ?? 'scan_failed',
        message: msg ?? 'Failed to record attendance. Please try again.',
      );
    }

    final data = response.data as Map<String, dynamic>;
    final msg = data['message']?.toString() ?? 'Attendance recorded successfully';
    AttendanceRecord? record;

    if (data['attendance'] is Map<String, dynamic>) {
      record = AttendanceRecord.fromJson(data['attendance'] as Map<String, dynamic>);
    }

    return AttendanceScanResult(
      isSuccess: true,
      message: msg,
      attendance: record,
    );
  }

  /// Fetches historical attendance records for the authenticated teacher from GET /api/attendance/history
  Future<AttendanceHistoryResult> getAttendanceHistory({
    int page = 1,
    int limit = 20,
    String? month,
  }) async {
    final token = await _authService.getToken();
    if (token == null || token.isEmpty) {
      return AttendanceHistoryResult(
        isSuccess: false,
        isUnauthorized: true,
        errorMessage: 'Authentication token missing. Please log in again.',
      );
    }

    final queryParams = <String, String>{
      'page': page.toString(),
      'limit': limit.toString(),
    };
    if (month != null && month.isNotEmpty) {
      queryParams['month'] = month;
    }

    final uri = Uri(path: '/attendance/history', queryParameters: queryParams);
    final response = await _apiService.get(uri.toString(), token: token);

    if (response.statusCode == 401) {
      await _authService.logout();
      return AttendanceHistoryResult(
        isSuccess: false,
        isUnauthorized: true,
        errorMessage: 'Session expired. Please sign in again.',
      );
    }

    if (!response.isSuccess || response.data == null) {
      return AttendanceHistoryResult(
        isSuccess: false,
        errorMessage: response.errorMessage ?? 'Failed to load attendance history.',
      );
    }

    final data = response.data;
    if (data is Map<String, dynamic>) {
      final List<AttendanceRecord> records = [];
      if (data['history'] is List) {
        for (final item in (data['history'] as List)) {
          if (item is Map<String, dynamic>) {
            records.add(AttendanceRecord.fromJson(item));
          }
        }
      }

      Map<String, dynamic>? pagination;
      if (data['pagination'] is Map<String, dynamic>) {
        pagination = data['pagination'] as Map<String, dynamic>;
      }

      return AttendanceHistoryResult(
        isSuccess: true,
        history: records,
        pagination: pagination,
      );
    }

    return AttendanceHistoryResult(
      isSuccess: true,
      history: const [],
    );
  }
}
