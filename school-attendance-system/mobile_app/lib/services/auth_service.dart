import 'dart:convert';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import '../utils/constants.dart';
import '../models/teacher.dart';
import 'api_service.dart';
import 'push_notification_service.dart';

class AuthResult {
  final bool isSuccess;
  final String? errorMessage;
  final String? errorCode;
  final Teacher? teacher;

  AuthResult({
    required this.isSuccess,
    this.errorMessage,
    this.errorCode,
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

    // Handle HTTP 403 Forbidden responses (inactive school or inactive teacher)
    if (response.statusCode == 403) {
      final data = response.data;
      String errCode = 'forbidden';
      String msg = response.errorMessage ?? 'Access forbidden.';

      if (data is Map<String, dynamic>) {
        errCode = data['error']?.toString() ?? errCode;
        msg = data['message']?.toString() ?? msg;
      }

      if (errCode == 'school_inactive' || msg.toLowerCase().contains('school account is currently inactive') || msg.toLowerCase().contains('school_inactive')) {
        return AuthResult(
          isSuccess: false,
          errorCode: 'school_inactive',
          errorMessage: AppConstants.inactiveSchoolMessage,
        );
      }

      if (errCode == 'teacher_inactive' || msg.toLowerCase().contains('teacher account is currently inactive') || msg.toLowerCase().contains('teacher_inactive')) {
        return AuthResult(
          isSuccess: false,
          errorCode: 'teacher_inactive',
          errorMessage: AppConstants.inactiveTeacherMessage,
        );
      }

      return AuthResult(
        isSuccess: false,
        errorCode: errCode,
        errorMessage: msg,
      );
    }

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

    // Role Enforcement: Mobile app is for TEACHER only
    if (!teacher.isRoleTeacher) {
      return AuthResult(
        isSuccess: false,
        errorCode: 'unauthorized_role',
        errorMessage: AppConstants.unauthorizedRoleMessage,
      );
    }

    // Teacher Account Status Enforcement
    if (!teacher.isAccountActive) {
      return AuthResult(
        isSuccess: false,
        errorCode: 'teacher_inactive',
        errorMessage: AppConstants.inactiveTeacherMessage,
      );
    }

    // School Status Enforcement
    if (!teacher.isSchoolActive) {
      return AuthResult(
        isSuccess: false,
        errorCode: 'school_inactive',
        errorMessage: AppConstants.inactiveSchoolMessage,
      );
    }

    // Save token and profile securely
    await saveToken(token);
    await saveTeacherProfile(teacher);

    // Save token for background polling + start background task
    await PushNotificationService.saveTokenForBackground(token);
    await PushNotificationService.startBackgroundPolling();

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

    final response = await _apiService.get('/auth/me', token: token);
    if (!response.isSuccess) {
      // Session invalid or expired - clear stored credentials
      await logout();
      return false;
    }

    if (response.data is Map<String, dynamic> && response.data['user'] is Map<String, dynamic>) {
      final teacher = Teacher.fromJson(response.data['user'] as Map<String, dynamic>);
      if (!teacher.isRoleTeacher || !teacher.isAccountActive || !teacher.isSchoolActive) {
        await logout();
        return false;
      }
      await saveTeacherProfile(teacher);
    }

    return true;
  }

  /// Logs out current user and clears stored session
  Future<void> logout() async {
    await _storage.delete(key: AppConstants.keyAuthToken);
    await _storage.delete(key: AppConstants.keyTeacherProfile);
    // Stop background polling and clear saved token
    await PushNotificationService.stopBackgroundPolling();
    await PushNotificationService.clearTokenForBackground();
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

  /// Self-service password change for logged-in teacher
  Future<AuthResult> changePassword({
    required String oldPassword,
    required String newPassword,
  }) async {
    final token = await getToken();
    if (token == null || token.isEmpty) {
      return AuthResult(
        isSuccess: false,
        errorMessage: 'Not authenticated. Please log in again.',
      );
    }

    final response = await _apiService.post(
      '/auth/change-password',
      token: token,
      body: {
        'old_password': oldPassword,
        'new_password': newPassword,
      },
    );

    if (!response.isSuccess) {
      return AuthResult(
        isSuccess: false,
        errorMessage: response.errorMessage ?? 'Failed to change password.',
      );
    }

    return AuthResult(isSuccess: true);
  }

  /// Forgot password request
  Future<AuthResult> forgotPassword(String teacherCodeOrEmail) async {
    final cleanInput = teacherCodeOrEmail.trim();
    if (cleanInput.isEmpty) {
      return AuthResult(
        isSuccess: false,
        errorMessage: 'Please enter your teacher code or email address.',
      );
    }

    final response = await _apiService.post(
      '/auth/forgot-password',
      body: {
        'teacher_code': cleanInput,
      },
    );

    if (!response.isSuccess) {
      return AuthResult(
        isSuccess: false,
        errorMessage: response.errorMessage ?? 'Failed to send password reset request.',
      );
    }

    return AuthResult(isSuccess: true);
  }

  /// Confirm reset password with OTP / Token
  Future<AuthResult> confirmResetPassword({
    required String resetToken,
    required String newPassword,
  }) async {
    final response = await _apiService.post(
      '/auth/reset-password',
      body: {
        'reset_token': resetToken,
        'new_password': newPassword,
      },
    );

    if (!response.isSuccess) {
      return AuthResult(
        isSuccess: false,
        errorMessage: response.errorMessage ?? 'Failed to reset password.',
      );
    }

    return AuthResult(isSuccess: true);
  }

  /// Fetches the school profile for the currently logged-in teacher
  Future<Map<String, dynamic>?> getMySchoolProfile() async {
    final token = await getToken();
    if (token == null || token.isEmpty) return null;
    final response = await _apiService.get('/schools/profile', token: token);
    if (response.isSuccess && response.data is Map<String, dynamic>) {
      final data = response.data as Map<String, dynamic>;
      if (data.containsKey('school') && data['school'] is Map) {
        return data['school'] as Map<String, dynamic>;
      }
      return data;
    }
    return null;
  }
}
