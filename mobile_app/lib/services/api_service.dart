import 'dart:convert';
import 'dart:async';
import 'package:http/http.dart' as http;
import '../utils/constants.dart';

class ApiResponse {
  final int statusCode;
  final bool isSuccess;
  final dynamic data;
  final String? errorMessage;

  ApiResponse({
    required this.statusCode,
    required this.isSuccess,
    this.data,
    this.errorMessage,
  });
}

class ApiService {
  final String baseUrl;
  final http.Client _client;

  ApiService({
    String? customBaseUrl,
    http.Client? client,
  })  : baseUrl = customBaseUrl ?? AppConstants.apiBaseUrl,
        _client = client ?? http.Client();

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

      final response = await _client
          .get(uri, headers: _buildHeaders(token: token))
          .timeout(const Duration(seconds: AppConstants.apiTimeoutSeconds));

      return _processResponse(response);
    } on TimeoutException {
      return ApiResponse(
        statusCode: 408,
        isSuccess: false,
        errorMessage: 'Request timed out. Please check server connection.',
      );
    } catch (e) {
      return ApiResponse(
        statusCode: 500,
        isSuccess: false,
        errorMessage: 'Network error: ${e.toString()}',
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

      final response = await _client
          .post(uri, headers: _buildHeaders(token: token), body: encodedBody)
          .timeout(const Duration(seconds: AppConstants.apiTimeoutSeconds));

      return _processResponse(response);
    } on TimeoutException {
      return ApiResponse(
        statusCode: 408,
        isSuccess: false,
        errorMessage: 'Request timed out. Please check server connection.',
      );
    } catch (e) {
      return ApiResponse(
        statusCode: 500,
        isSuccess: false,
        errorMessage: 'Network error: ${e.toString()}',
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

      final response = await _client
          .put(uri, headers: _buildHeaders(token: token), body: encodedBody)
          .timeout(const Duration(seconds: AppConstants.apiTimeoutSeconds));

      return _processResponse(response);
    } on TimeoutException {
      return ApiResponse(
        statusCode: 408,
        isSuccess: false,
        errorMessage: 'Request timed out. Please check server connection.',
      );
    } catch (e) {
      return ApiResponse(
        statusCode: 500,
        isSuccess: false,
        errorMessage: 'Network error: ${e.toString()}',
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
    }

    return ApiResponse(
      statusCode: response.statusCode,
      isSuccess: isSuccess,
      data: decodedData,
      errorMessage: message ?? (isSuccess ? null : 'Server returned status ${response.statusCode}'),
    );
  }
}
