import 'dart:convert';
import 'dart:math';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import '../models/erp_models.dart';
import '../models/teacher.dart';
import '../utils/constants.dart';
import 'erp_api_client.dart';

class ErpSyncOutcome {
  final bool connected;
  final bool unavailableFallback;
  final String? errorCode;
  final String? errorMessage;

  const ErpSyncOutcome({
    required this.connected,
    this.unavailableFallback = false,
    this.errorCode,
    this.errorMessage,
  });
}

class DeviceOpResult {
  final bool ok;
  final MobileDeviceState? state;
  final String? errorCode;
  final String? errorMessage;

  const DeviceOpResult({
    required this.ok,
    this.state,
    this.errorCode,
    this.errorMessage,
  });
}

class ErpAuthService {
  static const Set<String> _revocationCodes = {
    'MOBILE_DEVICE_REVOKED',
    'MOBILE_DEVICE_NOT_APPROVED',
    'MOBILE_DEVICE_CREDENTIAL_INVALID',
    'MOBILE_DEVICE_UNAUTHORIZED',
    'MOBILE_DEVICE_STAFF_MISMATCH',
  };

  final FlutterSecureStorage _storage;
  final ErpApiClient _erpClient;
  final Random _secureRandom;

  ErpAuthService({
    FlutterSecureStorage? storage,
    ErpApiClient? erpClient,
    Random? random,
  })  : _storage = storage ?? const FlutterSecureStorage(),
        _erpClient = erpClient ?? ErpApiClient(),
        _secureRandom = random ?? _initRandom();

  static Random _initRandom() {
    try {
      return Random.secure();
    } catch (_) {
      return Random();
    }
  }

  ErpApiClient get apiClient => _erpClient;

  String generateOneTimeNonce([int byteLength = 24]) {
    const chars = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-';
    return List.generate(byteLength, (_) => chars[_secureRandom.nextInt(chars.length)]).join();
  }

  Future<String?> getErpToken() => _storage.read(key: AppConstants.keyErpToken);

  Future<ErpIdentity?> getStoredIdentity() async {
    final raw = await _storage.read(key: AppConstants.keyErpIdentity);
    if (raw == null || raw.isEmpty) return null;
    try {
      final map = jsonDecode(raw);
      if (map is Map<String, dynamic>) {
        return ErpIdentity.fromJson(map);
      }
    } catch (_) {}
    return null;
  }

  Future<ErpReadinessState> getStoredReadiness() async {
    final raw = await _storage.read(key: AppConstants.keyErpReadiness);
    if (raw == null || raw.isEmpty) return ErpReadinessState.unavailable();
    try {
      final map = jsonDecode(raw);
      if (map is Map<String, dynamic>) {
        return ErpReadinessState.fromJson(map);
      }
    } catch (_) {}
    return ErpReadinessState.unavailable();
  }

  Future<ErpEffectiveAccess?> getStoredEffectiveAccess() async {
    final raw = await _storage.read(key: AppConstants.keyErpAccess);
    if (raw == null || raw.isEmpty) return null;
    try {
      final map = jsonDecode(raw);
      if (map is Map<String, dynamic>) {
        return ErpEffectiveAccess.fromJson(map);
      }
    } catch (_) {}
    return null;
  }

  Future<MobileDeviceState> getDeviceState({String? schoolId, String? staffId}) async {
    final readiness = await getStoredReadiness();
    final ident = await getStoredIdentity();
    final effSchool = (schoolId ?? ident?.schoolId ?? '').trim();
    final effStaff = (staffId ?? ident?.userId ?? '').trim();
    if (effSchool.isEmpty || effStaff.isEmpty) {
      return MobileDeviceState(
        status: 'UNREGISTERED',
        migration021Ready: readiness.migration021Applied,
      );
    }

    final deviceId = await _storage.read(key: AppConstants.scopedDeviceKey(effSchool, effStaff, 'id'));
    final status =
        (await _storage.read(key: AppConstants.scopedDeviceKey(effSchool, effStaff, 'status'))) ??
            'UNREGISTERED';
    final label = await _storage.read(key: AppConstants.scopedDeviceKey(effSchool, effStaff, 'label'));
    final claimTok =
        await _storage.read(key: AppConstants.scopedDeviceKey(effSchool, effStaff, 'claim_token'));
    final claimExp =
        await _storage.read(key: AppConstants.scopedDeviceKey(effSchool, effStaff, 'claim_exp'));
    final cred =
        await _storage.read(key: AppConstants.scopedDeviceKey(effSchool, effStaff, 'credential'));

    return MobileDeviceState(
      schoolId: effSchool,
      staffId: effStaff,
      deviceId: deviceId,
      deviceLabel: label,
      status: status.toUpperCase(),
      hasClaimToken: claimTok != null && claimTok.isNotEmpty,
      claimExpiresAt: claimExp,
      hasCredential: cred != null && cred.isNotEmpty,
      migration021Ready: readiness.migration021Applied,
    );
  }

  Future<void> _saveErpTokenEnvelope(Map<String, dynamic> data, ErpIdentity identity) async {
    final token = data['access_token']?.toString() ?? '';
    final expiresIn = int.tryParse(data['expires_in']?.toString() ?? '') ?? 900;
    final expEpoch = (DateTime.now().millisecondsSinceEpoch ~/ 1000) + expiresIn;
    await _storage.write(key: AppConstants.keyErpToken, value: token);
    await _storage.write(key: AppConstants.keyErpTokenExp, value: expEpoch.toString());
    await _storage.write(key: AppConstants.keyErpIdentity, value: jsonEncode(identity.toJson()));
    await _storage.write(key: AppConstants.keyErpChannel, value: identity.sessionChannel);
  }

  /// Exchanges an authenticated legacy JWT for a STANDARD ERP session.
  /// Never throws or clears legacy session when ERP is unavailable (503).
  Future<ErpSyncOutcome> syncStandardSessionFromLegacy({
    required String legacyToken,
    required Teacher expectedTeacher,
  }) async {
    if (legacyToken.isEmpty || !expectedTeacher.isMobileErpSupportedRole) {
      return const ErpSyncOutcome(
        connected: false,
        errorCode: 'MOBILE_ROLE_NOT_SUPPORTED',
        errorMessage: AppConstants.unauthorizedMobileRoleMessage,
      );
    }

    final exRes = await _erpClient.exchangeLegacyToken(
      legacyToken: legacyToken,
      sessionChannel: 'STANDARD',
    );
    if (!exRes.ok || exRes.data is! Map<String, dynamic>) {
      if (exRes.isUnavailable) {
        await _saveReadiness(ErpReadinessState.unavailable(exRes.errorMessage));
        return ErpSyncOutcome(
          connected: false,
          unavailableFallback: true,
          errorCode: exRes.errorCode ?? 'ERP_BACKEND_UNAVAILABLE',
          errorMessage: exRes.errorMessage,
        );
      }
      await clearErpSession(revokeRemote: false);
      return ErpSyncOutcome(
        connected: false,
        errorCode: exRes.errorCode ?? 'ERP_EXCHANGE_FAILED',
        errorMessage: exRes.errorMessage,
      );
    }

    final data = exRes.data as Map<String, dynamic>;
    final token = data['access_token']?.toString();
    final identMap = data['identity'];
    if (token == null || token.isEmpty || identMap is! Map<String, dynamic>) {
      return const ErpSyncOutcome(
        connected: false,
        unavailableFallback: true,
        errorCode: 'INVALID_EXCHANGE_PAYLOAD',
        errorMessage: 'ERP auth exchange returned an invalid envelope.',
      );
    }

    final identity = ErpIdentity.fromJson(identMap);
    final roleOk = identity.role == 'TEACHER' || identity.role == 'TEACHER_ADMIN';
    final schoolMatches =
        expectedTeacher.schoolId == null || expectedTeacher.schoolId == identity.schoolId;
    if (!roleOk || !schoolMatches || identity.schoolId == null || identity.schoolId!.isEmpty) {
      await _erpClient.logoutSession(erpToken: token);
      await clearErpSession(revokeRemote: false);
      return const ErpSyncOutcome(
        connected: false,
        errorCode: 'IDENTITY_SCOPE_MISMATCH',
        errorMessage: 'ERP session school or role did not match authenticated legacy account.',
      );
    }

    await _saveErpTokenEnvelope(data, identity);
    await refreshReadinessAndAccess(erpToken: token);
    return const ErpSyncOutcome(connected: true);
  }

  Future<void> _saveReadiness(ErpReadinessState readiness) async {
    await _storage.write(key: AppConstants.keyErpReadiness, value: jsonEncode(readiness.toJson()));
  }

  Future<ErpReadinessState> refreshReadinessAndAccess({String? erpToken}) async {
    ErpReadinessState currentReadiness = ErpReadinessState.unavailable();
    final readyRes = await _erpClient.fetchReadiness();
    if (readyRes.ok && readyRes.data is Map<String, dynamic>) {
      currentReadiness = ErpReadinessState.fromJson(readyRes.data as Map<String, dynamic>);
      await _saveReadiness(currentReadiness);
    } else if (readyRes.isUnavailable) {
      currentReadiness = ErpReadinessState.unavailable(readyRes.errorMessage);
      await _saveReadiness(currentReadiness);
    }

    final tok = erpToken ?? await getErpToken();
    if (tok != null && tok.isNotEmpty) {
      final accRes = await _erpClient.fetchEffectiveAccess(erpToken: tok);
      if (accRes.ok && accRes.data is Map<String, dynamic>) {
        final parsed = ErpEffectiveAccess.fromJson(accRes.data as Map<String, dynamic>);
        await _storage.write(key: AppConstants.keyErpAccess, value: jsonEncode(parsed.toJson()));
      }
    }
    return currentReadiness;
  }

  Future<String?> ensureValidStandardToken({
    required String? Function() legacyTokenProvider,
    required Teacher? expectedTeacher,
  }) async {
    final tok = await getErpToken();
    final rawExp = await _storage.read(key: AppConstants.keyErpTokenExp);
    final exp = int.tryParse(rawExp ?? '') ?? 0;
    final nowSec = DateTime.now().millisecondsSinceEpoch ~/ 1000;

    if (tok != null && tok.isNotEmpty && (exp == 0 || nowSec < exp - AppConstants.erpRenewSkewSeconds)) {
      return tok;
    }

    final legacyTok = legacyTokenProvider();
    if (legacyTok == null || legacyTok.isEmpty || expectedTeacher == null) {
      return null;
    }
    final res = await syncStandardSessionFromLegacy(
      legacyToken: legacyTok,
      expectedTeacher: expectedTeacher,
    );
    if (!res.connected) return null;
    return getErpToken();
  }

  // ---------------------------------------------------------------------------
  // Step 11H Device Registration, Credential Claim & MOBILE Session Exchange
  // ---------------------------------------------------------------------------

  Future<DeviceOpResult> registerDevice({
    required String? deviceLabel,
  }) async {
    final readiness = await refreshReadinessAndAccess();
    if (!readiness.ready || !readiness.migration021Applied) {
      return const DeviceOpResult(
        ok: false,
        errorCode: 'MIGRATION_021_STAGED',
        errorMessage: 'Mobile device authorization requires staged Migration 021 to be promoted and applied.',
      );
    }
    final tok = await getErpToken();
    final ident = await getStoredIdentity();
    if (tok == null || tok.isEmpty || ident == null || ident.schoolId == null) {
      return const DeviceOpResult(
        ok: false,
        errorCode: 'ERP_AUTH_REQUIRED',
        errorMessage: 'Authenticated ERP session is required to register this device.',
      );
    }

    final res = await _erpClient.registerMobileDevice(
      erpToken: tok,
      migration021Applied: readiness.migration021Applied,
      registrationNonce: generateOneTimeNonce(),
      deviceLabel: deviceLabel,
    );
    if (!res.ok || res.data is! Map<String, dynamic>) {
      return DeviceOpResult(
        ok: false,
        errorCode: res.errorCode ?? 'DEVICE_REGISTER_FAILED',
        errorMessage: res.errorMessage ?? 'Device registration failed.',
      );
    }

    final payload = res.data as Map<String, dynamic>;
    final dev = payload['device'] is Map<String, dynamic> ? payload['device'] as Map<String, dynamic> : const <String, dynamic>{};
    final devId = dev['id']?.toString() ?? '';
    final claimTok = payload['claim_token']?.toString() ?? '';
    final claimExp = payload['claim_expires_at']?.toString() ?? dev['claim_expires_at']?.toString();
    if (devId.isEmpty || claimTok.isEmpty) {
      return const DeviceOpResult(
        ok: false,
        errorCode: 'INVALID_REGISTER_PAYLOAD',
        errorMessage: 'Server did not return a valid device registration receipt.',
      );
    }

    final sid = ident.schoolId!;
    final uid = ident.userId;
    await _storage.write(key: AppConstants.scopedDeviceKey(sid, uid, 'id'), value: devId);
    await _storage.write(key: AppConstants.scopedDeviceKey(sid, uid, 'status'), value: 'PENDING');
    await _storage.write(key: AppConstants.scopedDeviceKey(sid, uid, 'label'), value: deviceLabel?.trim() ?? '');
    await _storage.write(key: AppConstants.scopedDeviceKey(sid, uid, 'claim_token'), value: claimTok);
    if (claimExp != null) {
      await _storage.write(key: AppConstants.scopedDeviceKey(sid, uid, 'claim_exp'), value: claimExp);
    }
    await _storage.delete(key: AppConstants.scopedDeviceKey(sid, uid, 'credential'));

    final st = await getDeviceState(schoolId: sid, staffId: uid);
    return DeviceOpResult(ok: true, state: st);
  }

  Future<DeviceOpResult> claimApprovedCredential() async {
    final readiness = await refreshReadinessAndAccess();
    if (!readiness.ready || !readiness.migration021Applied) {
      return const DeviceOpResult(
        ok: false,
        errorCode: 'MIGRATION_021_STAGED',
        errorMessage: 'Migration 021 is not active on ERP backend.',
      );
    }
    final tok = await getErpToken();
    final ident = await getStoredIdentity();
    if (tok == null || tok.isEmpty || ident == null || ident.schoolId == null) {
      return const DeviceOpResult(
        ok: false,
        errorCode: 'ERP_AUTH_REQUIRED',
        errorMessage: 'Authenticated ERP session required.',
      );
    }

    final sid = ident.schoolId!;
    final uid = ident.userId;
    final devId = await _storage.read(key: AppConstants.scopedDeviceKey(sid, uid, 'id'));
    final claimTok = await _storage.read(key: AppConstants.scopedDeviceKey(sid, uid, 'claim_token'));
    if (devId == null || devId.isEmpty || claimTok == null || claimTok.isEmpty) {
      return const DeviceOpResult(
        ok: false,
        errorCode: 'NO_PENDING_CLAIM',
        errorMessage: 'No pending device registration claim token found on this phone.',
      );
    }

    final res = await _erpClient.claimMobileDeviceCredential(
      erpToken: tok,
      migration021Applied: readiness.migration021Applied,
      deviceId: devId,
      claimToken: claimTok,
      claimNonce: generateOneTimeNonce(),
    );

    if (!res.ok || res.data is! Map<String, dynamic>) {
      if (res.errorCode == 'DEVICE_REGISTRATION_EXPIRED' || _revocationCodes.contains(res.errorCode)) {
        await markScopedDeviceRevokedOrExpired(
          schoolId: sid,
          staffId: uid,
          newStatus: res.errorCode == 'DEVICE_REGISTRATION_EXPIRED' ? 'EXPIRED' : 'REVOKED',
        );
      }
      return DeviceOpResult(
        ok: false,
        state: await getDeviceState(schoolId: sid, staffId: uid),
        errorCode: res.errorCode ?? 'CREDENTIAL_CLAIM_FAILED',
        errorMessage: res.errorMessage ?? 'Device credential claim failed.',
      );
    }

    final payload = res.data as Map<String, dynamic>;
    final cred = payload['device_credential']?.toString() ?? '';
    if (cred.isEmpty) {
      return const DeviceOpResult(
        ok: false,
        errorCode: 'MISSING_DEVICE_CREDENTIAL',
        errorMessage: 'Server did not issue a device credential.',
      );
    }

    await _storage.write(key: AppConstants.scopedDeviceKey(sid, uid, 'credential'), value: cred);
    await _storage.write(key: AppConstants.scopedDeviceKey(sid, uid, 'status'), value: 'APPROVED');
    await _storage.delete(key: AppConstants.scopedDeviceKey(sid, uid, 'claim_token'));
    await _storage.delete(key: AppConstants.scopedDeviceKey(sid, uid, 'claim_exp'));

    final st = await getDeviceState(schoolId: sid, staffId: uid);
    return DeviceOpResult(ok: true, state: st);
  }

  /// Upgrades or renews the ERP session on the trusted MOBILE channel using the claimed per-device credential.
  Future<ErpSyncOutcome> establishMobileSession({
    required String legacyToken,
    Teacher? expectedTeacher,
  }) async {
    final readiness = await refreshReadinessAndAccess();
    if (!readiness.ready || !readiness.migration021Applied) {
      return const ErpSyncOutcome(
        connected: false,
        errorCode: 'MIGRATION_021_STAGED',
        errorMessage: 'MOBILE attendance session requires staged Migration 021.',
      );
    }
    final ident = await getStoredIdentity();
    final effSchool = expectedTeacher?.schoolId ?? ident?.schoolId ?? '';
    final effStaff = expectedTeacher?.id ?? ident?.userId ?? '';
    if (effSchool.isEmpty || effStaff.isEmpty || legacyToken.isEmpty) {
      return const ErpSyncOutcome(
        connected: false,
        errorCode: 'LEGACY_AUTH_REQUIRED',
        errorMessage: 'Legacy authentication and identity scope are required.',
      );
    }

    final devId = await _storage.read(key: AppConstants.scopedDeviceKey(effSchool, effStaff, 'id'));
    final cred = await _storage.read(key: AppConstants.scopedDeviceKey(effSchool, effStaff, 'credential'));
    if (devId == null || devId.isEmpty || cred == null || cred.isEmpty) {
      return const ErpSyncOutcome(
        connected: false,
        errorCode: 'MOBILE_DEVICE_CREDENTIAL_REQUIRED',
        errorMessage: 'Approved & claimed device credential is required.',
      );
    }

    final exRes = await _erpClient.exchangeLegacyToken(
      legacyToken: legacyToken,
      sessionChannel: 'MOBILE',
      deviceId: devId,
      deviceCredential: cred,
      exchangeNonce: generateOneTimeNonce(),
    );

    if (!exRes.ok || exRes.data is! Map<String, dynamic>) {
      if (_revocationCodes.contains(exRes.errorCode) || exRes.isForbidden) {
        await markScopedDeviceRevokedOrExpired(schoolId: effSchool, staffId: effStaff, newStatus: 'REVOKED');
        // Downgrade gracefully back to STANDARD session if available or clear ERP write privilege
        final curTok = await getErpToken();
        final curIdent = await getStoredIdentity();
        if (curIdent != null && curIdent.isMobileSession) {
          await clearErpSession(revokeRemote: curTok != null);
        }
      }
      return ErpSyncOutcome(
        connected: false,
        unavailableFallback: exRes.isUnavailable,
        errorCode: exRes.errorCode ?? 'MOBILE_EXCHANGE_FAILED',
        errorMessage: exRes.errorMessage,
      );
    }

    final data = exRes.data as Map<String, dynamic>;
    final identMap = data['identity'];
    if (data['access_token'] == null || identMap is! Map<String, dynamic>) {
      return const ErpSyncOutcome(
        connected: false,
        errorCode: 'INVALID_MOBILE_EXCHANGE_PAYLOAD',
        errorMessage: 'Invalid MOBILE exchange response.',
      );
    }

    final mobileIdent = ErpIdentity.fromJson(identMap);
    if (!mobileIdent.isMobileSession || mobileIdent.schoolId != effSchool) {
      await clearErpSession(revokeRemote: true);
      return const ErpSyncOutcome(
        connected: false,
        errorCode: 'IDENTITY_SCOPE_MISMATCH',
        errorMessage: 'MOBILE session identity verification failed.',
      );
    }

    await _saveErpTokenEnvelope(data, mobileIdent);
    return const ErpSyncOutcome(connected: true);
  }

  Future<void> markScopedDeviceRevokedOrExpired({
    required String schoolId,
    required String staffId,
    String newStatus = 'REVOKED',
  }) async {
    await _storage.write(key: AppConstants.scopedDeviceKey(schoolId, staffId, 'status'), value: newStatus);
    await _storage.delete(key: AppConstants.scopedDeviceKey(schoolId, staffId, 'credential'));
    await _storage.delete(key: AppConstants.scopedDeviceKey(schoolId, staffId, 'claim_token'));
    await _storage.delete(key: AppConstants.scopedDeviceKey(schoolId, staffId, 'claim_exp'));
  }

  Future<void> clearScopedDevice({required String schoolId, required String staffId}) async {
    for (final f in const ['id', 'status', 'label', 'claim_token', 'claim_exp', 'credential']) {
      try {
        await _storage.delete(key: AppConstants.scopedDeviceKey(schoolId, staffId, f));
      } catch (_) {}
    }
  }

  Future<void> handlePotentialRevocationError(String? errorCode) async {
    if (errorCode == null || !_revocationCodes.contains(errorCode)) return;
    final ident = await getStoredIdentity();
    if (ident != null && ident.schoolId != null && ident.userId.isNotEmpty) {
      await markScopedDeviceRevokedOrExpired(
        schoolId: ident.schoolId!,
        staffId: ident.userId,
        newStatus: 'REVOKED',
      );
    }
    if (ident != null && ident.isMobileSession) {
      await clearErpSession(revokeRemote: false);
    }
  }

  /// Computes authorized mobile navigation modules strictly from ERP role, entitlements, and schema readiness.
  Future<ErpMobileNavigation> buildNavigationState({Teacher? teacher}) async {
    final tok = await getErpToken();
    final ident = await getStoredIdentity();
    final readiness = await getStoredReadiness();
    final access = await getStoredEffectiveAccess();

    final hasErpSession = tok != null && tok.isNotEmpty && ident != null;
    final effectiveRole = (ident?.role.isNotEmpty == true ? ident!.role : teacher?.role ?? '').toUpperCase();
    final roleSupported = effectiveRole == 'TEACHER' || effectiveRole == 'TEACHER_ADMIN';

    if (!hasErpSession || !roleSupported) {
      return ErpMobileNavigation(
        showStaffAttendance: true,
        erpConnected: false,
        erpUnavailableFallback: !readiness.reachable,
        attendanceOnlySchool: true,
        migration021Applied: readiness.migration021Applied,
        statusSummary: readiness.reachable
            ? 'Attendance-only mode (ERP session inactive)'
            : 'ERP unavailable — Staff QR Attendance active',
      );
    }

    if (access == null || !access.erpSubscriptionValid) {
      return ErpMobileNavigation(
        showStaffAttendance: true,
        erpConnected: true,
        attendanceOnlySchool: true,
        migration021Applied: readiness.migration021Applied,
        statusSummary: 'Attendance-only school subscription',
      );
    }

    final canStudentAtt = access.isModuleEnabled('STUDENT_ATTENDANCE');
    final canNotices = access.isModuleEnabled('COMMUNICATION');
    final attendanceOnly = !canStudentAtt && !canNotices;
    final devState = await getDeviceState(
      schoolId: ident.schoolId,
      staffId: ident.userId,
    );
    final writesUnlocked = canStudentAtt &&
        readiness.ready &&
        readiness.migration021Applied &&
        ident.isMobileSession &&
        devState.isApprovedAndClaimed;

    return ErpMobileNavigation(
      showStaffAttendance: true,
      erpConnected: true,
      attendanceOnlySchool: attendanceOnly,
      showStudentAttendanceModule: canStudentAtt,
      studentAttendanceWriteUnlocked: writesUnlocked,
      showSchoolNoticesModule: canNotices,
      migration021Applied: readiness.migration021Applied,
      mobileChannelActive: ident.isMobileSession,
      statusSummary: attendanceOnly
          ? 'Attendance-only modules active'
          : !readiness.migration021Applied
              ? 'ERP Connected ($effectiveRole · Migration 021 staged)'
              : writesUnlocked
                  ? 'MOBILE Device Verified ($effectiveRole)'
                  : 'ERP Connected ($effectiveRole · Device Authorization needed for writes)',
    );
  }

  /// Clears ONLY active ERP session tokens on normal logout.
  /// Preserves identity-scoped approved device credentials cleanly across normal logins!
  Future<void> clearErpSession({bool revokeRemote = true}) async {
    if (revokeRemote) {
      final tok = await getErpToken();
      if (tok != null && tok.isNotEmpty) {
        try {
          await _erpClient.logoutSession(erpToken: tok);
        } catch (_) {}
      }
    }
    for (final k in const [
      AppConstants.keyErpToken,
      AppConstants.keyErpTokenExp,
      AppConstants.keyErpIdentity,
      AppConstants.keyErpChannel,
      AppConstants.keyErpAccess,
      AppConstants.keyErpReadiness,
    ]) {
      try {
        await _storage.delete(key: k);
      } catch (_) {}
    }
  }
}
