import 'dart:convert';
import 'dart:async';
import 'dart:developer' as developer;
import 'package:http/http.dart' as http;
import '../utils/constants.dart';

class ApiResponse {
  final int statusCode;
  final bool isSuccess;
  final dynamic data;
  final String? errorMessage;
  final String? url;

  ApiResponse({
    required this.statusCode,
    required this.isSuccess,
    this.data,
    this.errorMessage,
    this.url,
  });
}

class ApiService {
  final String baseUrl;
  final http.Client _client;

  ApiService({
    String? customBaseUrl,
    http.Client? client,
  })  : baseUrl = normalizeUrl(customBaseUrl ?? AppConstants.apiBaseUrl),
        _client = client ?? http.Client();

  static String normalizeUrl(String rawUrl) {
    String trimmed = rawUrl.trim();
    if (trimmed.endsWith('/')) {
      trimmed = trimmed.substring(0, trimmed.length - 1);
    }
    if (!trimmed.endsWith('/api')) {
      trimmed = '$trimmed/api';
    }
    return trimmed;
  }

  Map<String, String> _buildHeaders({String? token}) {
    final headers = <String, String>{
      'Content-Type': 'application/json',
      'Accept': 'application/json',
    };
    if (token != null && token.isNotEmpty) {
      headers['Authorization'] = 'Bearer $token';
    }
    return headers;
  }

  Future<ApiResponse> get(
    String endpoint, {
    String? token,
    Map<String, String>? queryParameters,
  }) async {
    try {
      Uri uri = Uri.parse('$baseUrl$endpoint');
      if (queryParameters != null && queryParameters.isNotEmpty) {
        uri = uri.replace(queryParameters: queryParameters);
      }

      developer.log('API Request: [GET] $uri');
      final response = await _client
          .get(uri, headers: _buildHeaders(token: token))
          .timeout(const Duration(seconds: AppConstants.apiTimeoutSeconds));

      developer.log('API Response: [GET] $uri -> Status: ${response.statusCode}');
      return _processResponse(response);
    } on TimeoutException {
      developer.log('API Timeout: [GET] $endpoint');
      return ApiResponse(
        statusCode: 408,
        isSuccess: false,
        errorMessage: 'Server connection failed',
      );
    } catch (e) {
      return ApiResponse(
        statusCode: 500,
        isSuccess: false,
        errorMessage: 'Server connection failed',
      );
    }
  }

  Future<ApiResponse> post(
    String endpoint, {
    dynamic body,
    String? token,
  }) async {
    try {
      final uri = Uri.parse('$baseUrl$endpoint');
      final encodedBody = body != null ? jsonEncode(body) : null;

      developer.log('API Request URL: $uri\\nMethod: POST');
      final response = await _client
          .post(uri, headers: _buildHeaders(token: token), body: encodedBody)
          .timeout(const Duration(seconds: AppConstants.apiTimeoutSeconds));

      final safeResponseBody = endpoint.contains('/auth/login') 
          ? response.body.replaceAll(RegExp(r'"token"\s*:\s*"[^"]*"'), '"token":"***"')
          : response.body;

      developer.log('API Response Status: ${response.statusCode}\\nAPI Response Body: $safeResponseBody');
      return _processResponse(response);
    } on TimeoutException {
      developer.log('API Timeout: [POST] $endpoint');
      return ApiResponse(
        statusCode: 408,
        isSuccess: false,
        errorMessage: 'Server connection failed',
      );
    } catch (e) {
      return ApiResponse(
        statusCode: 500,
        isSuccess: false,
        errorMessage: 'Server connection failed',
      );
    }
  }

  Future<ApiResponse> put(
    String endpoint, {
    dynamic body,
    String? token,
  }) async {
    try {
      final uri = Uri.parse('$baseUrl$endpoint');
      final encodedBody = body != null ? jsonEncode(body) : null;

      developer.log('API Request: [PUT] $uri');
      final response = await _client
          .put(uri, headers: _buildHeaders(token: token), body: encodedBody)
          .timeout(const Duration(seconds: AppConstants.apiTimeoutSeconds));

      developer.log('API Response: [PUT] $uri -> Status: ${response.statusCode}');
      return _processResponse(response);
    } on TimeoutException {
      developer.log('API Timeout: [PUT] $endpoint');
      return ApiResponse(
        statusCode: 408,
        isSuccess: false,
        errorMessage: 'Server connection failed',
      );
    } catch (e) {
      return ApiResponse(
        statusCode: 500,
        isSuccess: false,
        errorMessage: 'Server connection failed',
      );
    }
  }

  ApiResponse _processResponse(http.Response response) {
    dynamic decodedData;
    try {
      if (response.body.isNotEmpty) {
        decodedData = jsonDecode(response.body);
      }
    } catch (_) {
      decodedData = response.body;
    }

    final isSuccess = response.statusCode >= 200 && response.statusCode < 300;
    String? message;

    if (!isSuccess && decodedData is Map) {
      message = decodedData['message']?.toString() ?? decodedData['error']?.toString();
      if (response.statusCode == 401 && decodedData['error'] == 'invalid_credentials') {
        message = 'Invalid Teacher ID or Password';
      }
    }

    return ApiResponse(
      statusCode: response.statusCode,
      isSuccess: isSuccess,
      data: decodedData,
      errorMessage: message ?? (isSuccess ? null : 'Server returned status ${response.statusCode}'),
    );
  }
}
