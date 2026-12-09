import '../models/erp_models.dart';
import 'auth_service.dart';
import 'erp_api_client.dart';
import 'erp_auth_service.dart';

class ErpNoticeOpResult<T> {
  final bool ok;
  final T? data;
  final String? errorCode;
  final String? errorMessage;

  const ErpNoticeOpResult({
    required this.ok,
    this.data,
    this.errorCode,
    this.errorMessage,
  });
}

class ErpNoticeService {
  final AuthService _authService;
  final ErpAuthService _erpAuth;
  final ErpApiClient _client;

  ErpNoticeService({
    required AuthService authService,
    ErpAuthService? erpAuthService,
  })  : _authService = authService,
        _erpAuth = erpAuthService ?? authService.erpAuthService,
        _client = (erpAuthService ?? authService.erpAuthService).apiClient;

  Future<String?> _renewStandardToken() async {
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
    return _renewStandardToken();
  }

  Future<ErpNoticeOpResult<List<ErpNotice>>> listPublishedNotices({
    String? category,
    int limit = 50,
    int offset = 0,
  }) async {
    final nav = await _erpAuth.buildNavigationState();
    if (!nav.showSchoolNoticesModule) {
      return const ErpNoticeOpResult(
        ok: false,
        errorCode: 'COMMUNICATION_MODULE_DISABLED',
        errorMessage: 'School notices are not enabled for this school subscription or session.',
      );
    }
    final tok = await _requireErpToken();
    if (tok == null || tok.isEmpty) {
      return const ErpNoticeOpResult(
        ok: false,
        errorCode: 'ERP_AUTH_REQUIRED',
        errorMessage: 'ERP authentication is required to read school notices.',
      );
    }

    final res = await _client.listPublishedNotices(
      erpToken: tok,
      category: category,
      limit: limit,
      offset: offset,
      onRenewToken: _renewStandardToken,
    );
    if (!res.ok || res.data is! Map<String, dynamic>) {
      return ErpNoticeOpResult(
        ok: false,
        errorCode: res.errorCode ?? 'NOTICES_LOAD_FAILED',
        errorMessage: res.errorMessage ?? 'Unable to load published school notices.',
      );
    }

    final rawList = ((res.data['notices'] ?? res.data['items']) as List?) ?? const [];
    final notices = rawList
        .whereType<Map<String, dynamic>>()
        .map(ErpNotice.fromJson)
        .where((n) => n.state == 'PUBLISHED')
        .toList();
    return ErpNoticeOpResult(ok: true, data: notices);
  }
}
