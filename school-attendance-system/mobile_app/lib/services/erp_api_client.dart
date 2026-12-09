import 'dart:async';
import 'dart:convert';
import 'dart:developer' as developer;
import 'package:http/http.dart' as http;
import '../utils/constants.dart';

class ErpApiResult {
  final bool ok;
  final int statusCode;
  final dynamic data;
  final String? errorCode;
  final String? errorMessage;

  const ErpApiResult({
    required this.ok,
    required this.statusCode,
    this.data,
    this.errorCode,
    this.errorMessage,
  });

  bool get isUnauthorized => statusCode == 401;
  bool get isForbidden => statusCode == 403;
  bool get isConflict => statusCode == 409;
  bool get isUnavailable => statusCode == 503 || statusCode == 408 || statusCode >= 500;
}

class ErpApiClient {
  static const Set<String> _safeRetryMethods = {'GET', 'HEAD', 'OPTIONS'};
  static const Set<String> _sensitiveKeys = {
    'access_token',
    'legacy_token',
    'device_credential',
    'claim_token',
    'credential_sha256',
    'claim_token_sha256',
    'password',
    'password_hash',
  };

  final String baseUrl;
  final bool requireHttps;
  final http.Client _client;

  ErpApiClient({
    String? customBaseUrl,
    bool? requireHttps,
    http.Client? client,
  })  : baseUrl = normalizeErpUrl(customBaseUrl ?? AppConstants.erpBaseUrl),
        requireHttps = requireHttps ?? AppConstants.erpRequireHttps,
        _client = client ?? http.Client();

  static String normalizeErpUrl(String rawUrl) {
    var trimmed = rawUrl.trim();
    while (trimmed.endsWith('/')) {
      trimmed = trimmed.substring(0, trimmed.length - 1);
    }
    if (!trimmed.endsWith('/api/erp')) {
      if (trimmed.endsWith('/api')) {
        trimmed = '$trimmed/erp';
      } else {
        trimmed = '$trimmed/api/erp';
      }
    }
    return trimmed;
  }

  static String? validateBaseUrl(String rawUrl, {bool requireHttps = false}) {
    final trimmed = rawUrl.trim();
    if (trimmed.isEmpty) return 'ERP backend URL is missing.';
    final lower = trimmed.toLowerCase();
    if (lower.startsWith('postgres://') ||
        lower.startsWith('postgresql://') ||
        lower.startsWith('sqlite://') ||
        lower.startsWith('mysql://') ||
        lower.startsWith('file://')) {
      return 'Direct database URLs are not permitted on mobile clients.';
    }
    final uri = Uri.tryParse(trimmed);
    if (uri == null || uri.host.isEmpty || (uri.scheme != 'http' && uri.scheme != 'https')) {
      return 'ERP backend URL must be a valid http:// or https:// address.';
    }
    if (requireHttps && uri.scheme != 'https') {
      return 'HTTPS is strictly required for production ERP connections.';
    }
    return null;
  }

  static dynamic scrubSensitiveFields(dynamic payload) {
    if (payload is Map) {
      final clean = <String, dynamic>{};
      payload.forEach((k, v) {
        if (!_sensitiveKeys.contains(k.toString())) {
          clean[k.toString()] = scrubSensitiveFields(v);
        }
      });
      return clean;
    }
    if (payload is List) {
      return payload.map(scrubSensitiveFields).toList();
    }
    return payload;
  }

  Future<ErpApiResult> request(
    String method,
    String endpoint, {
    String? bearerToken,
    Map<String, String>? queryParameters,
    Map<String, dynamic>? body,
    Future<String?> Function()? onRenewToken,
  }) async {
    final urlErr = validateBaseUrl(baseUrl, requireHttps: requireHttps);
    if (urlErr != null) {
      return ErpApiResult(
        ok: false,
        statusCode: 400,
        errorCode: requireHttps ? 'HTTPS_REQUIRED_IN_PRODUCTION' : 'INVALID_ERP_URL',
        errorMessage: urlErr,
      );
    }

    final cleanMethod = method.trim().toUpperCase();
    final cleanEndpoint = endpoint.startsWith('/') ? endpoint : '/$endpoint';
    final timeoutSeconds = _safeRetryMethods.contains(cleanMethod)
        ? AppConstants.erpReadTimeoutSeconds
        : AppConstants.erpWriteTimeoutSeconds;

    var res = await _sendOnce(
      cleanMethod,
      cleanEndpoint,
      bearerToken: bearerToken,
      queryParameters: queryParameters,
      body: body,
      timeoutSeconds: timeoutSeconds,
    );

    if (res.statusCode == 401 && onRenewToken != null) {
      final freshToken = await onRenewToken();
      if (freshToken != null && freshToken.isNotEmpty) {
        if (!_safeRetryMethods.contains(cleanMethod)) {
          return const ErpApiResult(
            ok: false,
            statusCode: 409,
            errorCode: 'AUTH_RENEWED_PLEASE_RETRY',
            errorMessage: 'ERP session renewed safely. Review and submit again without duplicating writes.',
          );
        }
        res = await _sendOnce(
          cleanMethod,
          cleanEndpoint,
          bearerToken: freshToken,
          queryParameters: queryParameters,
          body: body,
          timeoutSeconds: timeoutSeconds,
        );
      }
    }

    return res;
  }

  Future<ErpApiResult> _sendOnce(
    String method,
    String endpoint, {
    String? bearerToken,
    Map<String, String>? queryParameters,
    Map<String, dynamic>? body,
    required int timeoutSeconds,
  }) async {
    try {
      var uri = Uri.parse('$baseUrl$endpoint');
      if (queryParameters != null && queryParameters.isNotEmpty) {
        uri = uri.replace(queryParameters: queryParameters);
      }
      final headers = <String, String>{
        'Accept': 'application/json',
        'Content-Type': 'application/json',
      };
      if (bearerToken != null && bearerToken.isNotEmpty) {
        headers['Authorization'] = 'Bearer $bearerToken';
      }

      developer.log('ERP HTTP [$method] $endpoint');
      late final http.Response response;
      final duration = Duration(seconds: timeoutSeconds);
      if (method == 'GET') {
        response = await _client.get(uri, headers: headers).timeout(duration);
      } else if (method == 'POST') {
        response = await _client
            .post(uri, headers: headers, body: body != null ? jsonEncode(body) : null)
            .timeout(duration);
      } else if (method == 'PATCH') {
        response = await _client
            .patch(uri, headers: headers, body: body != null ? jsonEncode(body) : null)
            .timeout(duration);
      } else if (method == 'PUT') {
        response = await _client
            .put(uri, headers: headers, body: body != null ? jsonEncode(body) : null)
            .timeout(duration);
      } else if (method == 'DELETE') {
        response = await _client.delete(uri, headers: headers).timeout(duration);
      } else {
        return ErpApiResult(
          ok: false,
          statusCode: 400,
          errorCode: 'UNSUPPORTED_METHOD',
          errorMessage: 'Unsupported HTTP method: $method',
        );
      }
      return _parseResponse(response);
    } on TimeoutException {
      return const ErpApiResult(
        ok: false,
        statusCode: 503,
        errorCode: 'ERP_BACKEND_UNAVAILABLE',
        errorMessage: 'ERP request timed out. Staff QR Attendance remains available.',
      );
    } catch (_) {
      return const ErpApiResult(
        ok: false,
        statusCode: 503,
        errorCode: 'ERP_BACKEND_UNAVAILABLE',
        errorMessage: 'ERP service unavailable. Staff QR Attendance remains available.',
      );
    }
  }

  ErpApiResult _parseResponse(http.Response response) {
    dynamic decoded;
    try {
      if (response.body.isNotEmpty) {
        decoded = jsonDecode(response.body);
      }
    } catch (_) {
      decoded = null;
    }

    if (decoded is Map<String, dynamic>) {
      final isOk = response.statusCode >= 200 && response.statusCode < 300 && decoded['success'] != false;
      if (isOk) {
        return ErpApiResult(
          ok: true,
          statusCode: response.statusCode,
          data: decoded['data'] ?? decoded,
        );
      }
      final errObj = decoded['error'];
      if (errObj is Map) {
        return ErpApiResult(
          ok: false,
          statusCode: response.statusCode,
          data: decoded['data'],
          errorCode: errObj['code']?.toString(),
          errorMessage: errObj['message']?.toString() ?? 'ERP request failed.',
        );
      }
      return ErpApiResult(
        ok: false,
        statusCode: response.statusCode,
        errorCode: decoded['error']?.toString(),
        errorMessage: decoded['message']?.toString() ?? 'ERP request failed.',
      );
    }

    return ErpApiResult(
      ok: false,
      statusCode: response.statusCode >= 400 ? response.statusCode : 503,
      errorCode: response.statusCode >= 500 || response.statusCode == 0 ? 'ERP_BACKEND_UNAVAILABLE' : 'INVALID_ERP_RESPONSE',
      errorMessage: 'Invalid response received from ERP backend.',
    );
  }

  Future<ErpApiResult> fetchReadiness() => request('GET', '/ready');

  Future<ErpApiResult> exchangeLegacyToken({
    required String legacyToken,
    String sessionChannel = 'STANDARD',
    String? deviceId,
    String? deviceCredential,
    String? exchangeNonce,
  }) {
    final payload = <String, dynamic>{
      'legacy_token': legacyToken,
      'session_channel': sessionChannel,
    };
    if (sessionChannel.toUpperCase() == 'MOBILE') {
      if (deviceId != null) payload['device_id'] = deviceId;
      if (deviceCredential != null) payload['device_credential'] = deviceCredential;
      if (exchangeNonce != null) payload['exchange_nonce'] = exchangeNonce;
    }
    return request('POST', '/auth/exchange', body: payload);
  }

  Future<ErpApiResult> fetchEffectiveAccess({
    required String erpToken,
    Future<String?> Function()? onRenewToken,
  }) {
    return request('GET', '/school/effective-access', bearerToken: erpToken, onRenewToken: onRenewToken);
  }

  Future<ErpApiResult> logoutSession({required String erpToken}) {
    return request('POST', '/auth/logout', bearerToken: erpToken);
  }

  // Step 11H Device Registration & Claim Structure (Strictly fail-closed until Migration 021 active)
  Future<ErpApiResult> registerMobileDevice({
    required String erpToken,
    required bool migration021Applied,
    required String registrationNonce,
    String? deviceLabel,
  }) async {
    if (!migration021Applied) {
      return const ErpApiResult(
        ok: false,
        statusCode: 503,
        errorCode: 'MIGRATION_021_STAGED',
        errorMessage: 'Mobile device authorization requires staged database Migration 021 to be promoted and applied.',
      );
    }
    return request(
      'POST',
      '/mobile-devices/register',
      bearerToken: erpToken,
      body: {
        'registration_nonce': registrationNonce,
        if (deviceLabel != null && deviceLabel.trim().isNotEmpty) 'device_label': deviceLabel.trim(),
      },
    );
  }

  Future<ErpApiResult> claimMobileDeviceCredential({
    required String erpToken,
    required bool migration021Applied,
    required String deviceId,
    required String claimToken,
    required String claimNonce,
  }) async {
    if (!migration021Applied) {
      return const ErpApiResult(
        ok: false,
        statusCode: 503,
        errorCode: 'MIGRATION_021_STAGED',
        errorMessage: 'Mobile device credential claim requires staged database Migration 021 to be active.',
      );
    }
    return request(
      'POST',
      '/mobile-devices/$deviceId/claim-credential',
      bearerToken: erpToken,
      body: {
        'claim_token': claimToken,
        'claim_nonce': claimNonce,
      },
    );
  }

  // Step 11 Student Attendance & Academic Sessions APIs
  Future<ErpApiResult> listAcademicSessions({
    required String erpToken,
    Future<String?> Function()? onRenewToken,
  }) {
    return request(
      'GET',
      '/academics/sessions',
      bearerToken: erpToken,
      queryParameters: const {'limit': '50', 'offset': '0'},
      onRenewToken: onRenewToken,
    );
  }

  Future<ErpApiResult> getAuthorizedAttendanceClasses({
    required String erpToken,
    String? academicYearId,
    Future<String?> Function()? onRenewToken,
  }) {
    final params = <String, String>{};
    if (academicYearId != null && academicYearId.isNotEmpty) {
      params['academic_year_id'] = academicYearId;
    }
    return request(
      'GET',
      '/student-attendance/authorized-classes',
      bearerToken: erpToken,
      queryParameters: params.isNotEmpty ? params : null,
      onRenewToken: onRenewToken,
    );
  }

  Future<ErpApiResult> getStudentAttendanceRoster({
    required String erpToken,
    required String classId,
    String? sectionId,
    String? academicYearId,
    String? attendanceDate,
    Future<String?> Function()? onRenewToken,
  }) {
    final params = <String, String>{'class_id': classId};
    if (sectionId != null && sectionId.isNotEmpty) params['section_id'] = sectionId;
    if (academicYearId != null && academicYearId.isNotEmpty) params['academic_year_id'] = academicYearId;
    if (attendanceDate != null && attendanceDate.isNotEmpty) params['attendance_date'] = attendanceDate;
    return request(
      'GET',
      '/student-attendance/roster',
      bearerToken: erpToken,
      queryParameters: params,
      onRenewToken: onRenewToken,
    );
  }

  Future<ErpApiResult> markStudentAttendance({
    required String erpMobileToken,
    required bool migration021Applied,
    required Map<String, dynamic> payload,
  }) async {
    if (!migration021Applied) {
      return const ErpApiResult(
        ok: false,
        statusCode: 503,
        errorCode: 'MIGRATION_021_STAGED',
        errorMessage: 'Student attendance writes require staged Migration 021 and an approved MOBILE device session.',
      );
    }
    // Never automatically retry write mutations
    return request('POST', '/student-attendance/mark', bearerToken: erpMobileToken, body: payload);
  }

  Future<ErpApiResult> correctStudentAttendance({
    required String erpMobileToken,
    required bool migration021Applied,
    required Map<String, dynamic> payload,
  }) async {
    if (!migration021Applied) {
      return const ErpApiResult(
        ok: false,
        statusCode: 503,
        errorCode: 'MIGRATION_021_STAGED',
        errorMessage: 'Attendance corrections require staged Migration 021 and an approved MOBILE device session.',
      );
    }
    // Never automatically retry write mutations
    return request('POST', '/student-attendance/correct', bearerToken: erpMobileToken, body: payload);
  }

  Future<ErpApiResult> getStudentAttendanceHistory({
    required String erpToken,
    Map<String, String>? filters,
    Future<String?> Function()? onRenewToken,
  }) {
    return request(
      'GET',
      '/student-attendance/history',
      bearerToken: erpToken,
      queryParameters: filters,
      onRenewToken: onRenewToken,
    );
  }

  Future<ErpApiResult> getStudentAttendanceReport({
    required String erpToken,
    required String reportName,
    Map<String, String>? filters,
    Future<String?> Function()? onRenewToken,
  }) {
    return request(
      'GET',
      '/student-attendance/reports/$reportName',
      bearerToken: erpToken,
      queryParameters: filters,
      onRenewToken: onRenewToken,
    );
  }

  // Step 12 Communication / Published School Notices
  Future<ErpApiResult> listPublishedNotices({
    required String erpToken,
    String? category,
    int limit = 50,
    int offset = 0,
    Future<String?> Function()? onRenewToken,
  }) {
    final params = <String, String>{
      'state': 'PUBLISHED',
      'limit': limit.toString(),
      'offset': offset.toString(),
    };
    if (category != null && category.isNotEmpty && category != 'ALL') {
      params['category'] = category.toUpperCase();
    }
    return request(
      'GET',
      '/communication/notices',
      bearerToken: erpToken,
      queryParameters: params,
      onRenewToken: onRenewToken,
    );
  }

  Future<ErpApiResult> getNoticeDetail({
    required String erpToken,
    required String noticeId,
    Future<String?> Function()? onRenewToken,
  }) {
    return request(
      'GET',
      '/communication/notices/$noticeId',
      bearerToken: erpToken,
      onRenewToken: onRenewToken,
    );
  }
}
