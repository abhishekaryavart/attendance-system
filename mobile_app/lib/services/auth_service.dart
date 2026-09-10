import 'dart:convert';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import '../utils/constants.dart';
import '../models/teacher.dart';
import 'api_service.dart';

class AuthResult {
  final bool isSuccess;
  final String? errorMessage;
  final Teacher? teacher;

  AuthResult({
    required this.isSuccess,
    this.errorMessage,
    this.teacher,
  });
}

class AuthService {
  final FlutterSecureStorage _storage;
  final ApiService _apiService;

  AuthService({
    FlutterSecureStorage? storage,
    ApiService? apiService,
  })  : _storage = storage ?? const FlutterSecureStorage(),
        _apiService = apiService ?? ApiService();

  /// Authenticates teacher with backend REST API
  Future<AuthResult> login(String teacherCode, String password) async {
    final cleanCode = teacherCode.trim();
    if (cleanCode.isEmpty || password.isEmpty) {
      return AuthResult(
        isSuccess: false,
        errorMessage: 'Both teacher code and password are required.',
      );
    }

    final response = await _apiService.post(
      '/auth/login',
      body: {
        'teacher_code': cleanCode,
        'password': password,
      },
    );

    if (!response.isSuccess || response.data == null) {
      return AuthResult(
        isSuccess: false,
        errorMessage: response.errorMessage ?? 'Invalid teacher code or password.',
      );
    }

    final data = response.data;
    if (data is! Map<String, dynamic>) {
      return AuthResult(
        isSuccess: false,
        errorMessage: 'Unexpected server response format.',
      );
    }

    final token = data['token']?.toString();
    final userData = data['user'];

    if (token == null || token.isEmpty || userData is! Map<String, dynamic>) {
      return AuthResult(
        isSuccess: false,
        errorMessage: 'Authentication payload missing required fields.',
      );
    }

    final teacher = Teacher.fromJson(userData);

    // Save token and profile securely
    await saveToken(token);
    await saveTeacherProfile(teacher);

    return AuthResult(
      isSuccess: true,
      teacher: teacher,
    );
  }

  /// Validates existing stored session with backend GET /api/auth/me
  Future<bool> isLoggedIn() async {
    final token = await getToken();
    if (token == null || token.isEmpty) {
      return false;
    }

    // Validate token with backend /auth/me
    final response = await _apiService.get('/auth/me', token: token);
    if (!response.isSuccess) {
      // Session invalid or expired - clear stored credentials
      await logout();
      return false;
    }

    return true;
  }

  /// Logs out current user and clears stored session
  Future<void> logout() async {
    await _storage.delete(key: AppConstants.keyAuthToken);
    await _storage.delete(key: AppConstants.keyTeacherProfile);
  }

  Future<void> saveToken(String token) async {
    await _storage.write(key: AppConstants.keyAuthToken, value: token);
  }

  Future<String?> getToken() async {
    return await _storage.read(key: AppConstants.keyAuthToken);
  }

  Future<void> saveTeacherProfile(Teacher teacher) async {
    final jsonStr = jsonEncode(teacher.toJson());
    await _storage.write(key: AppConstants.keyTeacherProfile, value: jsonStr);
  }

  Future<Teacher?> getStoredTeacher() async {
    final jsonStr = await _storage.read(key: AppConstants.keyTeacherProfile);
    if (jsonStr == null || jsonStr.isEmpty) return null;
    try {
      final map = jsonDecode(jsonStr) as Map<String, dynamic>;
      return Teacher.fromJson(map);
    } catch (_) {
      return null;
    }
  }

  Future<void> clearAll() async {
    await _storage.deleteAll();
  }
}
