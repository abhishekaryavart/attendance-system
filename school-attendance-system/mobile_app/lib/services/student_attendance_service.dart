import '../models/erp_models.dart';
import 'auth_service.dart';
import 'erp_api_client.dart';
import 'erp_auth_service.dart';

class StudentAttendanceOpResult<T> {
  final bool ok;
  final T? data;
  final String? errorCode;
  final String? errorMessage;
  final bool requiresReconcileReload;

  const StudentAttendanceOpResult({
    required this.ok,
    this.data,
    this.errorCode,
    this.errorMessage,
    this.requiresReconcileReload = false,
  });
}

class StudentAttendanceService {
  final AuthService _authService;
  final ErpAuthService _erpAuth;
  final ErpApiClient _client;

  StudentAttendanceService({
    required AuthService authService,
    ErpAuthService? erpAuthService,
  })  : _authService = authService,
        _erpAuth = erpAuthService ?? authService.erpAuthService,
        _client = (erpAuthService ?? authService.erpAuthService).apiClient;

  Future<String?> _renewStandardCallback() async {
    final legacyTok = await _authService.getToken();
    final teacher = await _authService.getStoredTeacher();
    return _erpAuth.ensureValidStandardToken(
      legacyTokenProvider: () => legacyTok,
      expectedTeacher: teacher,
    );
  }

  Future<String?> _requireErpToken() async {
    final existing = await _erpAuth.getErpToken();
    if (existing != null && existing.isNotEmpty) return existing;
    return _renewStandardCallback();
  }

  Future<StudentAttendanceOpResult<List<Map<String, dynamic>>>> listAcademicSessions() async {
    final tok = await _requireErpToken();
    if (tok == null) {
      return const StudentAttendanceOpResult(
        ok: false,
        errorCode: 'ERP_AUTH_REQUIRED',
        errorMessage: 'ERP session is unavailable.',
      );
    }
    final res = await _client.listAcademicSessions(
      erpToken: tok,
      onRenewToken: _renewStandardCallback,
    );
    if (!res.ok || res.data is! Map<String, dynamic>) {
      return StudentAttendanceOpResult(
        ok: false,
        errorCode: res.errorCode,
        errorMessage: res.errorMessage ?? 'Unable to load academic sessions.',
      );
    }
    final items = ((res.data['sessions'] ?? res.data['items']) as List?) ?? const [];
    return StudentAttendanceOpResult(
      ok: true,
      data: items.whereType<Map<String, dynamic>>().toList(),
    );
  }

  Future<StudentAttendanceOpResult<List<AttendanceClassOption>>> getAuthorizedClasses({
    String? academicYearId,
  }) async {
    final tok = await _requireErpToken();
    if (tok == null) {
      return const StudentAttendanceOpResult(
        ok: false,
        errorCode: 'ERP_AUTH_REQUIRED',
        errorMessage: 'ERP session is unavailable.',
      );
    }
    final res = await _client.getAuthorizedAttendanceClasses(
      erpToken: tok,
      academicYearId: academicYearId,
      onRenewToken: _renewStandardCallback,
    );
    if (!res.ok || res.data is! Map<String, dynamic>) {
      return StudentAttendanceOpResult(
        ok: false,
        errorCode: res.errorCode,
        errorMessage: res.errorMessage ?? 'Unable to load authorized classes.',
      );
    }
    final rawList = ((res.data['classes'] ?? res.data['items']) as List?) ?? const [];
    return StudentAttendanceOpResult(
      ok: true,
      data: rawList.whereType<Map<String, dynamic>>().map(AttendanceClassOption.fromJson).toList(),
    );
  }

  Future<StudentAttendanceOpResult<StudentAttendanceSheet>> getClassRoster({
    required String classId,
    String? sectionId,
    String? academicYearId,
    String? attendanceDate,
  }) async {
    final tok = await _requireErpToken();
    if (tok == null) {
      return const StudentAttendanceOpResult(
        ok: false,
        errorCode: 'ERP_AUTH_REQUIRED',
        errorMessage: 'ERP session is unavailable.',
      );
    }
    final res = await _client.getStudentAttendanceRoster(
      erpToken: tok,
      classId: classId,
      sectionId: sectionId,
      academicYearId: academicYearId,
      attendanceDate: attendanceDate,
      onRenewToken: _renewStandardCallback,
    );
    if (!res.ok || res.data is! Map<String, dynamic>) {
      return StudentAttendanceOpResult(
        ok: false,
        errorCode: res.errorCode,
        errorMessage: res.errorMessage ?? 'Unable to load student attendance roster.',
      );
    }
    return StudentAttendanceOpResult(
      ok: true,
      data: StudentAttendanceSheet.fromJson(res.data as Map<String, dynamic>),
    );
  }

  Future<StudentAttendanceOpResult<Map<String, dynamic>>> submitBulkAttendance({
    required String classId,
    String? sectionId,
    String? academicYearId,
    required String attendanceDate,
    required bool allowSameDayUpdate,
    required List<Map<String, dynamic>> records,
  }) async {
    final readiness = await _erpAuth.getStoredReadiness();
    if (!readiness.ready || !readiness.migration021Applied) {
      return const StudentAttendanceOpResult(
        ok: false,
        errorCode: 'MIGRATION_021_STAGED',
        errorMessage: 'Student attendance submission is disabled until Migration 021 is active.',
      );
    }

    final ident = await _erpAuth.getStoredIdentity();
    final tok = await _erpAuth.getErpToken();
    if (tok == null || tok.isEmpty || ident == null || !ident.isMobileSession) {
      return const StudentAttendanceOpResult(
        ok: false,
        errorCode: 'MOBILE_SESSION_REQUIRED',
        errorMessage: 'Activate your approved MOBILE device session before submitting attendance.',
      );
    }

    if (records.isEmpty) {
      return const StudentAttendanceOpResult(
        ok: false,
        errorCode: 'EMPTY_RECORDS',
        errorMessage: 'Select status for at least one student (unmarked students are not auto-marked absent).',
      );
    }

    final payload = <String, dynamic>{
      'class_id': classId,
      if (sectionId != null && sectionId.isNotEmpty) 'section_id': sectionId,
      if (academicYearId != null && academicYearId.isNotEmpty) 'academic_year_id': academicYearId,
      'attendance_date': attendanceDate,
      'allow_same_day_update': allowSameDayUpdate,
      'records': records,
    };

    final res = await _client.markStudentAttendance(
      erpMobileToken: tok,
      migration021Applied: readiness.migration021Applied,
      payload: payload,
    );

    if (!res.ok) {
      await _erpAuth.handlePotentialRevocationError(res.errorCode);
      final ambiguous = res.isUnavailable || res.statusCode == 409 || res.statusCode >= 500;
      return StudentAttendanceOpResult(
        ok: false,
        errorCode: res.errorCode ?? 'ATTENDANCE_MARK_FAILED',
        errorMessage: ambiguous
            ? '${res.errorMessage ?? "Submission status unclear."} Reloading authoritative attendance is required before retrying.'
            : (res.errorMessage ?? 'Attendance submission failed.'),
        requiresReconcileReload: ambiguous,
      );
    }

    return StudentAttendanceOpResult(
      ok: true,
      data: res.data is Map<String, dynamic> ? res.data as Map<String, dynamic> : const {},
    );
  }

  Future<StudentAttendanceOpResult<Map<String, dynamic>>> correctAttendance({
    String? attendanceId,
    String? studentId,
    String? attendanceDate,
    required String status,
    required String reason,
  }) async {
    final readiness = await _erpAuth.getStoredReadiness();
    if (!readiness.ready || !readiness.migration021Applied) {
      return const StudentAttendanceOpResult(
        ok: false,
        errorCode: 'MIGRATION_021_STAGED',
        errorMessage: 'Attendance corrections require staged Migration 021.',
      );
    }
    final ident = await _erpAuth.getStoredIdentity();
    final tok = await _erpAuth.getErpToken();
    if (tok == null || tok.isEmpty || ident == null || !ident.isMobileSession) {
      return const StudentAttendanceOpResult(
        ok: false,
        errorCode: 'MOBILE_SESSION_REQUIRED',
        errorMessage: 'Approved MOBILE device session required.',
      );
    }
    if (ident.role != 'TEACHER_ADMIN') {
      return const StudentAttendanceOpResult(
        ok: false,
        errorCode: 'INSUFFICIENT_PERMISSION',
        errorMessage: 'Historical attendance corrections are restricted to Teacher Admin.',
      );
    }
    final cleanReason = reason.trim();
    if (cleanReason.isEmpty) {
      return const StudentAttendanceOpResult(
        ok: false,
        errorCode: 'REASON_REQUIRED',
        errorMessage: 'Mandatory reason is required for attendance corrections.',
      );
    }

    final payload = <String, dynamic>{
      if (attendanceId != null && attendanceId.isNotEmpty) 'attendance_id': attendanceId,
      if (studentId != null && studentId.isNotEmpty) 'student_id': studentId,
      if (attendanceDate != null && attendanceDate.isNotEmpty) 'attendance_date': attendanceDate,
      'status': status,
      'reason': cleanReason,
    };

    final res = await _client.correctStudentAttendance(
      erpMobileToken: tok,
      migration021Applied: readiness.migration021Applied,
      payload: payload,
    );
    if (!res.ok) {
      await _erpAuth.handlePotentialRevocationError(res.errorCode);
      return StudentAttendanceOpResult(
        ok: false,
        errorCode: res.errorCode ?? 'CORRECTION_FAILED',
        errorMessage: res.errorMessage ?? 'Attendance correction failed.',
        requiresReconcileReload: res.isUnavailable || res.statusCode >= 500,
      );
    }
    return StudentAttendanceOpResult(
      ok: true,
      data: res.data is Map<String, dynamic> ? res.data as Map<String, dynamic> : const {},
    );
  }

  Future<StudentAttendanceOpResult<List<Map<String, dynamic>>>> getHistory({
    Map<String, String>? filters,
  }) async {
    final tok = await _requireErpToken();
    if (tok == null) {
      return const StudentAttendanceOpResult(ok: false, errorCode: 'ERP_AUTH_REQUIRED', errorMessage: 'ERP session unavailable.');
    }
    final res = await _client.getStudentAttendanceHistory(
      erpToken: tok,
      filters: filters,
      onRenewToken: _renewStandardCallback,
    );
    if (!res.ok || res.data is! Map<String, dynamic>) {
      return StudentAttendanceOpResult(ok: false, errorCode: res.errorCode, errorMessage: res.errorMessage);
    }
    final items = ((res.data['items'] ?? res.data['records'] ?? res.data['history']) as List?) ?? const [];
    return StudentAttendanceOpResult(ok: true, data: items.whereType<Map<String, dynamic>>().toList());
  }

  Future<StudentAttendanceOpResult<Map<String, dynamic>>> getReport({
    required String reportName,
    Map<String, String>? filters,
  }) async {
    final tok = await _requireErpToken();
    if (tok == null) {
      return const StudentAttendanceOpResult(ok: false, errorCode: 'ERP_AUTH_REQUIRED', errorMessage: 'ERP session unavailable.');
    }
    final res = await _client.getStudentAttendanceReport(
      erpToken: tok,
      reportName: reportName,
      filters: filters,
      onRenewToken: _renewStandardCallback,
    );
    if (!res.ok || res.data is! Map<String, dynamic>) {
      return StudentAttendanceOpResult(ok: false, errorCode: res.errorCode, errorMessage: res.errorMessage);
    }
    return StudentAttendanceOpResult(ok: true, data: res.data as Map<String, dynamic>);
  }
}
