import 'package:flutter/material.dart';
import '../models/erp_models.dart';
import '../services/auth_service.dart';
import '../services/erp_auth_service.dart';
import '../utils/constants.dart';

class DeviceEnrollmentScreen extends StatefulWidget {
  final AuthService? authService;

  const DeviceEnrollmentScreen({super.key, this.authService});

  @override
  State<DeviceEnrollmentScreen> createState() => _DeviceEnrollmentScreenState();
}

class _DeviceEnrollmentScreenState extends State<DeviceEnrollmentScreen> {
  late final AuthService _authService;
  late final ErpAuthService _erpAuth;
  final TextEditingController _labelCtrl = TextEditingController();

  bool _loading = true;
  bool _busy = false;
  String? _statusMsg;
  bool _isError = false;
  ErpIdentity? _identity;
  ErpReadinessState _readiness = ErpReadinessState.unavailable();
  MobileDeviceState _deviceState = const MobileDeviceState();

  @override
  void initState() {
    super.initState();
    _authService = widget.authService ?? AuthService();
    _erpAuth = _authService.erpAuthService;
    _refreshState();
  }

  @override
  void dispose() {
    _labelCtrl.dispose();
    super.dispose();
  }

  Future<void> _refreshState() async {
    setState(() {
      _loading = true;
      _statusMsg = null;
      _isError = false;
    });
    final readiness = await _erpAuth.refreshReadinessAndAccess();
    final ident = await _erpAuth.getStoredIdentity();
    final dev = await _erpAuth.getDeviceState();
    if (!mounted) return;
    setState(() {
      _readiness = readiness;
      _identity = ident;
      _deviceState = dev;
      _loading = false;
    });
  }

  Future<void> _registerDevice() async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _statusMsg = null;
      _isError = false;
    });
    final res = await _erpAuth.registerDevice(deviceLabel: _labelCtrl.text);
    final dev = await _erpAuth.getDeviceState();
    if (!mounted) return;
    setState(() {
      _busy = false;
      _deviceState = dev;
      _isError = !res.ok;
      _statusMsg = res.ok
          ? 'Device registered as PENDING. Ask your Teacher Admin to approve this device on Desktop ERP, then tap "Claim Approved Credential".'
          : (res.errorMessage ?? 'Device registration failed.');
    });
  }

  Future<void> _claimCredential() async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _statusMsg = null;
      _isError = false;
    });
    final res = await _erpAuth.claimApprovedCredential();
    final dev = await _erpAuth.getDeviceState();
    if (!mounted) return;
    setState(() {
      _busy = false;
      _deviceState = dev;
      _isError = !res.ok;
      _statusMsg = res.ok
          ? 'Single-use device credential claimed and stored securely. Tap "Activate MOBILE Session" to unlock Student Attendance marking.'
          : (res.errorMessage ?? 'Unable to claim device credential.');
    });
  }

  Future<void> _activateMobileSession() async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _statusMsg = null;
      _isError = false;
    });
    final legacyTok = await _authService.getToken();
    final teacher = await _authService.getStoredTeacher();
    final res = await _erpAuth.establishMobileSession(
      legacyToken: legacyTok ?? '',
      expectedTeacher: teacher,
    );
    final ident = await _erpAuth.getStoredIdentity();
    final dev = await _erpAuth.getDeviceState();
    if (!mounted) return;
    setState(() {
      _busy = false;
      _identity = ident;
      _deviceState = dev;
      _isError = !res.connected;
      _statusMsg = res.connected
          ? 'MOBILE attendance session is now active.'
          : (res.errorMessage ?? 'Unable to establish MOBILE session.');
    });
  }

  Future<void> _unlinkLocalDevice() async {
    final ident = _identity;
    if (ident == null || ident.schoolId == null) return;
    await _erpAuth.clearScopedDevice(schoolId: ident.schoolId!, staffId: ident.userId);
    await _refreshState();
  }

  @override
  Widget build(BuildContext context) {
    final ready021 = _readiness.ready && _readiness.migration021Applied;
    return Scaffold(
      appBar: AppBar(
        title: const Text('Mobile Device Authorization'),
        actions: [
          IconButton(
            icon: const Icon(Icons.refresh),
            onPressed: _loading || _busy ? null : _refreshState,
          ),
        ],
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : SingleChildScrollView(
              padding: const EdgeInsets.all(16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  if (!ready021)
                    Container(
                      padding: const EdgeInsets.all(12),
                      margin: const EdgeInsets.only(bottom: 14),
                      decoration: BoxDecoration(
                        color: Colors.amber.shade50,
                        border: Border.all(color: Colors.amber.shade700),
                        borderRadius: BorderRadius.circular(10),
                      ),
                      child: Text(
                        'Pending Staged Migration 021: Student attendance mobile device authorization is disabled until Migration 021 is promoted and applied on the ERP backend (applied migrations: ${_readiness.appliedMigrations}). Existing Staff QR Attendance stays active.',
                        style: TextStyle(color: Colors.amber.shade900, fontSize: 13, fontWeight: FontWeight.w600),
                      ),
                    ),
                  if (_statusMsg != null)
                    Container(
                      padding: const EdgeInsets.all(12),
                      margin: const EdgeInsets.only(bottom: 14),
                      decoration: BoxDecoration(
                        color: _isError ? Colors.red.shade50 : Colors.green.shade50,
                        border: Border.all(color: _isError ? Colors.red.shade400 : Colors.green.shade500),
                        borderRadius: BorderRadius.circular(10),
                      ),
                      child: Text(
                        _statusMsg!,
                        style: TextStyle(color: _isError ? Colors.red.shade900 : Colors.green.shade900, fontSize: 13),
                      ),
                    ),
                  Card(
                    child: Padding(
                      padding: const EdgeInsets.all(14),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text('Staff Identity: ${_identity?.userCode ?? "N/A"} (${_identity?.role ?? "—"})',
                              style: const TextStyle(fontWeight: FontWeight.bold)),
                          const SizedBox(height: 6),
                          Text('ERP Session Channel: ${_identity?.sessionChannel ?? "NONE"}'),
                          Text('Device Status: ${_deviceState.status}'),
                          if (_deviceState.deviceId != null)
                            Text('Device ID: ${_deviceState.deviceId}', style: const TextStyle(fontSize: 12, color: Colors.grey)),
                          const SizedBox(height: 8),
                          Text(
                            'Security Note: One active approved device per staff account is allowed by policy. Software credentials stored in FlutterSecureStorage do not claim hardware attestation.',
                            style: TextStyle(fontSize: 11, color: Colors.grey.shade700),
                          ),
                        ],
                      ),
                    ),
                  ),
                  const SizedBox(height: 16),
                  if (!_deviceState.isPendingApproval && !_deviceState.isApprovedAndClaimed) ...[
                    TextField(
                      controller: _labelCtrl,
                      enabled: ready021 && !_busy,
                      decoration: const InputDecoration(
                        labelText: 'Device Label (Optional, e.g. Teacher Phone)',
                        border: OutlineInputBorder(),
                      ),
                    ),
                    const SizedBox(height: 12),
                    ElevatedButton.icon(
                      icon: const Icon(Icons.app_registration),
                      label: const Text('Register This Device'),
                      onPressed: ready021 && !_busy ? _registerDevice : null,
                    ),
                  ],
                  if (_deviceState.isPendingApproval) ...[
                    Card(
                      color: Colors.blue.shade50,
                      child: Padding(
                        padding: const EdgeInsets.all(14),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            const Text('Awaiting Teacher Admin Approval', style: TextStyle(fontWeight: FontWeight.bold)),
                            const SizedBox(height: 4),
                            Text('Claim Expires: ${_deviceState.claimExpiresAt ?? "—"}'),
                            if (_deviceState.isClaimExpired)
                              const Text('Registration expired. Reset and register again.', style: TextStyle(color: Colors.red)),
                          ],
                        ),
                      ),
                    ),
                    const SizedBox(height: 12),
                    ElevatedButton.icon(
                      icon: const Icon(Icons.verified_user),
                      label: const Text('Check Approval & Claim Credential'),
                      onPressed: ready021 && !_busy && !_deviceState.isClaimExpired ? _claimCredential : null,
                    ),
                    const SizedBox(height: 8),
                    OutlinedButton(
                      onPressed: !_busy ? _unlinkLocalDevice : null,
                      child: const Text('Reset Pending Device'),
                    ),
                  ],
                  if (_deviceState.isApprovedAndClaimed) ...[
                    ElevatedButton.icon(
                      icon: const Icon(Icons.security),
                      label: Text(_identity?.isMobileSession == true ? 'Refresh MOBILE Session' : 'Activate MOBILE Session'),
                      onPressed: ready021 && !_busy ? _activateMobileSession : null,
                    ),
                    const SizedBox(height: 10),
                    if (_identity?.isMobileSession == true)
                      ElevatedButton.icon(
                        style: ElevatedButton.styleFrom(backgroundColor: Colors.green.shade700, foregroundColor: Colors.white),
                        icon: const Icon(Icons.fact_check),
                        label: const Text('Open Student Attendance'),
                        onPressed: () => Navigator.pushReplacementNamed(context, AppConstants.routeStudentAttendance),
                      ),
                    const SizedBox(height: 8),
                    OutlinedButton(
                      onPressed: !_busy ? _unlinkLocalDevice : null,
                      child: const Text('Unlink Local Device Credential'),
                    ),
                  ],
                ],
              ),
            ),
    );
  }
}
