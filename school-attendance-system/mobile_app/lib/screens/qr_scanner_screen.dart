import 'package:flutter/material.dart';
import 'package:mobile_scanner/mobile_scanner.dart';
import '../services/qr_service.dart';
import '../services/attendance_service.dart';
import '../services/auth_service.dart';
import '../utils/constants.dart';
import '../widgets/app_button.dart';

class QrScannerScreen extends StatefulWidget {
  final String mode; // 'IN' or 'OUT'
  final QrService? qrService;
  final AttendanceService? attendanceService;
  final AuthService? authService;

  const QrScannerScreen({
    super.key,
    this.mode = 'IN',
    this.qrService,
    this.attendanceService,
    this.authService,
  });

  @override
  State<QrScannerScreen> createState() => _QrScannerScreenState();
}

class _QrScannerScreenState extends State<QrScannerScreen> with WidgetsBindingObserver {
  late final QrService _qrService;
  late final AttendanceService _attendanceService;
  late final AuthService _authService;
  late final MobileScannerController _controller;

  bool _isProcessingScan = false;
  bool _isSubmitting = false;
  bool _isCameraPermissionDenied = false;
  String? _errorMessage;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _qrService = widget.qrService ?? QrService();
    _authService = widget.authService ?? AuthService();
    _attendanceService = widget.attendanceService ?? AttendanceService(authService: _authService);
    _controller = MobileScannerController(
      detectionSpeed: DetectionSpeed.noDuplicates,
      facing: CameraFacing.back,
      torchEnabled: false,
    );
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _controller.dispose();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      if (!_isSubmitting && !_isProcessingScan && !_isCameraPermissionDenied) {
        _controller.start();
      }
    }
  }

  String _mapErrorMessage(String? errorCode, String? rawMessage) {
    if (errorCode == 'qr_expired' || errorCode == 'qr_invalid') {
      return 'QR Code Expired or Invalid.\nPlease scan the current QR code.';
    }
    if (errorCode == 'already_checked_in') {
      return 'You have already checked in today.';
    }
    if (errorCode == 'check_in_required') {
      return 'Please mark IN before marking OUT.';
    }
    if (errorCode == 'already_checked_out') {
      return 'You have already checked out today.';
    }
    return rawMessage ?? 'Unable to record attendance. Please check your connection and try again.';
  }

  Future<void> _handleBarcodeCapture(BarcodeCapture capture) async {
    if (_isProcessingScan || _isSubmitting) return;

    for (final barcode in capture.barcodes) {
      final rawValue = barcode.rawValue ?? barcode.displayValue;
      if (rawValue == null || rawValue.trim().isEmpty) continue;

      final cleanToken = rawValue.trim();
      if (!_qrService.isValidTokenFormat(cleanToken)) continue;

      setState(() {
        _isProcessingScan = true;
        _isSubmitting = true;
        _errorMessage = null;
      });

      _controller.stop();

      try {
        final result = await _attendanceService.scanAttendance(cleanToken);

        if (!mounted) return;

        if (result.isUnauthorized) {
          await _authService.logout();
          if (!mounted) return;
          Navigator.pushNamedAndRemoveUntil(context, AppConstants.routeLogin, (route) => false);
          return;
        }

        if (result.isSuccess) {
          Navigator.pushReplacementNamed(
            context,
            AppConstants.routeAttendanceResult,
            arguments: {
              'message': result.message,
              'record': result.attendance,
            },
          );
          return;
        }

        // Show error message and allow retry
        setState(() {
          _isSubmitting = false;
          _errorMessage = _mapErrorMessage(result.errorCode, result.message);
        });
      } catch (e) {
        if (!mounted) return;
        setState(() {
          _isSubmitting = false;
          _errorMessage = 'Network connection error. Please try again.';
        });
      }
      break;
    }
  }

  void _resetScanner() {
    setState(() {
      _isProcessingScan = false;
      _isSubmitting = false;
      _errorMessage = null;
      _isCameraPermissionDenied = false;
    });
    _controller.start();
  }

  @override
  Widget build(BuildContext context) {
    final routeArgs = ModalRoute.of(context)?.settings.arguments;
    final effectiveMode = (routeArgs is String && routeArgs.isNotEmpty)
        ? routeArgs.toUpperCase()
        : widget.mode.toUpperCase();

    final isModeIn = effectiveMode == 'IN';
    final accentColor = isModeIn ? Colors.green.shade700 : Colors.red.shade700;

    return Scaffold(
      backgroundColor: Colors.black,
      appBar: AppBar(
        title: Text('Scan $effectiveMode QR Code'),
        backgroundColor: accentColor,
        foregroundColor: Colors.white,
        actions: [
          IconButton(
            icon: ValueListenableBuilder<MobileScannerState>(
              valueListenable: _controller,
              builder: (context, state, child) {
                switch (state.torchState) {
                  case TorchState.off:
                  case TorchState.unavailable:
                    return const Icon(Icons.flash_off, color: Colors.white);
                  case TorchState.on:
                    return const Icon(Icons.flash_on, color: Colors.yellow);
                  case TorchState.auto:
                    return const Icon(Icons.flash_auto, color: Colors.yellow);
                }
              },
            ),
            tooltip: 'Toggle Flashlight',
            onPressed: () => _controller.toggleTorch(),
          ),
          IconButton(
            icon: ValueListenableBuilder<MobileScannerState>(
              valueListenable: _controller,
              builder: (context, state, child) {
                return const Icon(Icons.cameraswitch, color: Colors.white);
              },
            ),
            tooltip: 'Switch Camera',
            onPressed: () => _controller.switchCamera(),
          ),
        ],
      ),
      body: Stack(
        children: [
          // Camera scanner viewfinder
          if (!_isCameraPermissionDenied)
            MobileScanner(
              controller: _controller,
              onDetect: _handleBarcodeCapture,
              placeholderBuilder: (context, child) {
                return ColoredBox(
                  color: Colors.black,
                  child: Center(
                    child: Column(
                      mainAxisAlignment: MainAxisAlignment.center,
                      children: [
                        CircularProgressIndicator(color: accentColor),
                        const SizedBox(height: 16),
                        const Text(
                          'Starting camera...',
                          style: TextStyle(color: Colors.white70, fontSize: 14),
                        ),
                      ],
                    ),
                  ),
                );
              },
              errorBuilder: (context, error, child) {
                if (error.errorCode == MobileScannerErrorCode.permissionDenied) {
                  WidgetsBinding.instance.addPostFrameCallback((_) {
                    if (mounted && !_isCameraPermissionDenied) {
                      setState(() {
                        _isCameraPermissionDenied = true;
                      });
                    }
                  });
                  return const SizedBox.shrink();
                }

                return ColoredBox(
                  color: Colors.black,
                  child: Center(
                    child: Padding(
                      padding: const EdgeInsets.all(24.0),
                      child: Column(
                        mainAxisAlignment: MainAxisAlignment.center,
                        children: [
                          Icon(Icons.videocam_off_outlined, size: 64, color: Colors.red.shade400),
                          const SizedBox(height: 16),
                          const Text(
                            'Camera Error',
                            style: TextStyle(color: Colors.white, fontSize: 18, fontWeight: FontWeight.bold),
                          ),
                          const SizedBox(height: 8),
                          Text(
                            error.errorDetails?.message ?? 'Failed to initialize camera (${error.errorCode.name}).',
                            textAlign: TextAlign.center,
                            style: const TextStyle(color: Colors.white70, fontSize: 13),
                          ),
                          const SizedBox(height: 24),
                          AppButton(
                            text: 'Retry Camera',
                            icon: Icons.refresh,
                            backgroundColor: accentColor,
                            onPressed: _resetScanner,
                          ),
                        ],
                      ),
                    ),
                  ),
                );
              },
            ),

          // Submitting progress overlay
          if (_isSubmitting)
            Container(
              color: Colors.black87,
              child: Center(
                child: Column(
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    CircularProgressIndicator(color: accentColor),
                    const SizedBox(height: 24),
                    const Text(
                      'Submitting Attendance Scan...',
                      style: TextStyle(color: Colors.white, fontSize: 16, fontWeight: FontWeight.bold),
                    ),
                    const SizedBox(height: 8),
                    const Text(
                      'Validating with server...',
                      style: TextStyle(color: Colors.grey, fontSize: 13),
                    ),
                  ],
                ),
              ),
            ),

          // Error State UI Overlay
          if (_errorMessage != null && !_isSubmitting)
            Container(
              color: const Color(0xE6000000),
              child: Center(
                child: Padding(
                  padding: const EdgeInsets.all(24.0),
                  child: Column(
                    mainAxisAlignment: MainAxisAlignment.center,
                    children: [
                      Icon(Icons.error_outline, size: 72, color: Colors.red.shade400),
                      const SizedBox(height: 16),
                      const Text(
                        'Scan Failed',
                        style: TextStyle(color: Colors.white, fontSize: 22, fontWeight: FontWeight.bold),
                      ),
                      const SizedBox(height: 12),
                      Text(
                        _errorMessage!,
                        textAlign: TextAlign.center,
                        style: const TextStyle(color: Colors.white70, fontSize: 15, height: 1.4),
                      ),
                      const SizedBox(height: 32),
                      AppButton(
                        text: 'Scan Again',
                        icon: Icons.refresh,
                        backgroundColor: accentColor,
                        onPressed: _resetScanner,
                      ),
                    ],
                  ),
                ),
              ),
            ),

          // Permission Denied State UI
          if (_isCameraPermissionDenied && _errorMessage == null && !_isSubmitting)
            Center(
              child: Padding(
                padding: const EdgeInsets.all(24.0),
                child: Column(
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    Icon(Icons.no_photography, size: 72, color: Colors.red.shade400),
                    const SizedBox(height: 16),
                    const Text(
                      'Camera Permission Required',
                      style: TextStyle(color: Colors.white, fontSize: 20, fontWeight: FontWeight.bold),
                    ),
                    const SizedBox(height: 12),
                    const Text(
                      'Camera permission is required to scan attendance QR codes displayed on the desktop application.',
                      textAlign: TextAlign.center,
                      style: TextStyle(color: Colors.grey, fontSize: 14),
                    ),
                    const SizedBox(height: 28),
                    AppButton(
                      text: 'Try Again',
                      icon: Icons.refresh,
                      backgroundColor: accentColor,
                      onPressed: _resetScanner,
                    ),
                  ],
                ),
              ),
            ),

          // Viewfinder Frame Overlay (when scanning normally)
          if (!_isCameraPermissionDenied && _errorMessage == null && !_isSubmitting)
            SafeArea(
              child: Column(
                children: [
                  const SizedBox(height: 20),
                  Container(
                    padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
                    decoration: BoxDecoration(
                      color: Colors.black.withValues(alpha: 0.7),
                      borderRadius: BorderRadius.circular(20),
                      border: Border.all(color: accentColor, width: 1.5),
                    ),
                    child: Text(
                      'MODE: $effectiveMode ATTENDANCE',
                      style: TextStyle(
                        color: accentColor,
                        fontWeight: FontWeight.bold,
                        fontSize: 13,
                        letterSpacing: 1.1,
                      ),
                    ),
                  ),
                  const Spacer(),
                  Center(
                    child: Container(
                      width: 260,
                      height: 260,
                      decoration: BoxDecoration(
                        border: Border.all(color: accentColor, width: 3),
                        borderRadius: BorderRadius.circular(20),
                        color: Colors.transparent,
                      ),
                      child: Stack(
                        children: [
                          Positioned(
                            top: 8,
                            left: 8,
                            child: Icon(Icons.crop_free, color: accentColor, size: 32),
                          ),
                        ],
                      ),
                    ),
                  ),
                  const Spacer(),
                  Container(
                    margin: const EdgeInsets.all(24),
                    padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 14),
                    decoration: BoxDecoration(
                      color: Colors.black.withValues(alpha: 0.75),
                      borderRadius: BorderRadius.circular(12),
                    ),
                    child: const Column(
                      children: [
                        Text(
                          'Scan the QR code displayed on the desktop app',
                          textAlign: TextAlign.center,
                          style: TextStyle(color: Colors.white, fontSize: 14, fontWeight: FontWeight.w500),
                        ),
                        SizedBox(height: 4),
                        Text(
                          'Align code within the frame above',
                          style: TextStyle(color: Colors.grey, fontSize: 12),
                        ),
                      ],
                    ),
                  ),
                ],
              ),
            ),
        ],
      ),
    );
  }
}
