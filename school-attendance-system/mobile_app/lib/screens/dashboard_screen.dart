import 'package:flutter/material.dart';
import '../utils/constants.dart';
import '../models/teacher.dart';
import '../models/attendance.dart';
import '../services/auth_service.dart';
import '../services/attendance_service.dart';
import '../widgets/status_badge.dart';

class DashboardScreen extends StatefulWidget {
  final AuthService? authService;
  final AttendanceService? attendanceService;

  const DashboardScreen({
    super.key,
    this.authService,
    this.attendanceService,
  });

  @override
  State<DashboardScreen> createState() => _DashboardScreenState();
}

class _DashboardScreenState extends State<DashboardScreen> {
  late final AuthService _authService;
  late final AttendanceService _attendanceService;

  Teacher? _teacher;
  AttendanceRecord? _todayAttendance;
  bool _isLoading = true;
  String? _errorMessage;

  @override
  void initState() {
    super.initState();
    _authService = widget.authService ?? AuthService();
    _attendanceService = widget.attendanceService ?? AttendanceService(authService: _authService);
    _loadDashboardData();
  }

  Future<void> _loadDashboardData() async {
    setState(() {
      _isLoading = true;
      _errorMessage = null;
    });

    try {
      final teacher = await _authService.getStoredTeacher();
      final attResult = await _attendanceService.getTodayAttendance();

      if (!mounted) return;

      if (attResult.isUnauthorized) {
        await _authService.logout();
        if (!mounted) return;
        Navigator.pushReplacementNamed(context, AppConstants.routeLogin);
        return;
      }

      if (!attResult.isSuccess) {
        setState(() {
          _teacher = teacher;
          _todayAttendance = null;
          _errorMessage = attResult.errorMessage ?? 'Unable to load today\'s attendance.';
          _isLoading = false;
        });
        return;
      }

      setState(() {
        _teacher = teacher;
        _todayAttendance = attResult.attendance;
        _errorMessage = null;
        _isLoading = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _errorMessage = 'Network error occurred. Please check your connection.';
        _isLoading = false;
      });
    }
  }

  Future<void> _handleLogout() async {
    await _authService.logout();
    if (mounted) {
      Navigator.pushReplacementNamed(context, AppConstants.routeLogin);
    }
  }

  Future<void> _navigateToScanner(String mode) async {
    await Navigator.pushNamed(
      context,
      AppConstants.routeQrScanner,
      arguments: mode,
    );

    if (!mounted) return;
    _loadDashboardData();
  }

  String _formatDisplayTime(String? isoTime) {
    if (isoTime == null || isoTime.isEmpty) return 'Not marked';
    try {
      final dt = DateTime.parse(isoTime).toLocal();
      final hour = dt.hour % 12 == 0 ? 12 : dt.hour % 12;
      final minute = dt.minute.toString().padLeft(2, '0');
      final period = dt.hour >= 12 ? 'PM' : 'AM';
      return '$hour:$minute $period';
    } catch (_) {
      return isoTime;
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);

    final hasIn = _todayAttendance?.inTime != null;
    final hasOut = _todayAttendance?.outTime != null;

    final isMarkInEnabled = !hasIn;
    final isMarkOutEnabled = hasIn && !hasOut;

    return Scaffold(
      appBar: AppBar(
        title: const Text(AppConstants.appName),
        actions: [
          IconButton(
            icon: const Icon(Icons.refresh),
            tooltip: 'Refresh',
            onPressed: _loadDashboardData,
          ),
          IconButton(
            icon: const Icon(Icons.logout),
            tooltip: 'Logout',
            onPressed: _handleLogout,
          ),
        ],
      ),
      body: RefreshIndicator(
        onRefresh: _loadDashboardData,
        child: _isLoading
            ? const Center(child: CircularProgressIndicator())
            : SingleChildScrollView(
                physics: const AlwaysScrollableScrollPhysics(),
                padding: const EdgeInsets.all(20.0),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    // Teacher Profile Card
                    Card(
                      elevation: 3,
                      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
                      child: Padding(
                        padding: const EdgeInsets.all(20.0),
                        child: Row(
                          children: [
                            CircleAvatar(
                              radius: 32,
                              backgroundColor: theme.colorScheme.primaryContainer,
                              child: Icon(
                                Icons.person,
                                size: 36,
                                color: theme.colorScheme.onPrimaryContainer,
                              ),
                            ),
                            const SizedBox(width: 16),
                            Expanded(
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Text(
                                    _teacher?.name.isNotEmpty == true ? _teacher!.name : 'Teacher Profile',
                                    style: const TextStyle(
                                      fontSize: 18,
                                      fontWeight: FontWeight.bold,
                                    ),
                                  ),
                                  const SizedBox(height: 4),
                                  Text(
                                    'Code: ${_teacher?.teacherCode.isNotEmpty == true ? _teacher!.teacherCode : "N/A"}',
                                    style: TextStyle(
                                      color: Colors.grey.shade700,
                                      fontSize: 13,
                                      fontWeight: FontWeight.w500,
                                    ),
                                  ),
                                  const SizedBox(height: 2),
                                  Text(
                                    '${_teacher?.designation.isNotEmpty == true ? _teacher!.designation : "Teacher"} • ${_teacher?.department.isNotEmpty == true ? _teacher!.department : "Department Not Specified"}',
                                    style: TextStyle(
                                      color: Colors.grey.shade600,
                                      fontSize: 12,
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                    const SizedBox(height: 20),

                    // Error Message Card with Retry button
                    if (_errorMessage != null) ...[
                      Card(
                        color: Colors.red.shade50,
                        shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(12),
                          side: BorderSide(color: Colors.red.shade200),
                        ),
                        child: Padding(
                          padding: const EdgeInsets.all(16.0),
                          child: Column(
                            children: [
                              Row(
                                children: [
                                  Icon(Icons.warning_amber_rounded, color: Colors.red.shade700),
                                  const SizedBox(width: 12),
                                  Expanded(
                                    child: Text(
                                      _errorMessage!,
                                      style: TextStyle(color: Colors.red.shade900, fontSize: 13),
                                    ),
                                  ),
                                ],
                              ),
                              const SizedBox(height: 12),
                              OutlinedButton.icon(
                                icon: const Icon(Icons.refresh, size: 18),
                                label: const Text('Retry'),
                                onPressed: _loadDashboardData,
                              ),
                            ],
                          ),
                        ),
                      ),
                      const SizedBox(height: 20),
                    ],

                    // Today's Attendance Status Card
                    Card(
                      elevation: 2,
                      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
                      child: Padding(
                        padding: const EdgeInsets.all(20.0),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Row(
                              mainAxisAlignment: MainAxisAlignment.spaceBetween,
                              children: [
                                const Text(
                                  "Today's Attendance",
                                  style: TextStyle(
                                    fontSize: 16,
                                    fontWeight: FontWeight.bold,
                                  ),
                                ),
                                Text(
                                  _todayAttendance?.attendanceDate.isNotEmpty == true
                                      ? _todayAttendance!.attendanceDate
                                      : 'Today',
                                  style: TextStyle(
                                    color: Colors.grey.shade600,
                                    fontSize: 13,
                                    fontWeight: FontWeight.w500,
                                  ),
                                ),
                              ],
                            ),
                            const Divider(height: 24),
                            Row(
                              children: [
                                // Check IN Status Column
                                Expanded(
                                  child: Column(
                                    crossAxisAlignment: CrossAxisAlignment.start,
                                    children: [
                                      const Text(
                                        'CHECK IN',
                                        style: TextStyle(
                                          fontSize: 12,
                                          color: Colors.grey,
                                          fontWeight: FontWeight.bold,
                                        ),
                                      ),
                                      const SizedBox(height: 6),
                                      Text(
                                        _formatDisplayTime(_todayAttendance?.inTime),
                                        style: const TextStyle(
                                          fontSize: 15,
                                          fontWeight: FontWeight.w600,
                                        ),
                                      ),
                                      const SizedBox(height: 8),
                                      if (_todayAttendance?.inStatus != null)
                                        StatusBadge(status: _todayAttendance!.inStatus!)
                                      else
                                        const Text(
                                          '—',
                                          style: TextStyle(color: Colors.grey),
                                        ),
                                    ],
                                  ),
                                ),
                                Container(
                                  height: 60,
                                  width: 1,
                                  color: Colors.grey.shade300,
                                ),
                                const SizedBox(width: 16),

                                // Check OUT Status Column
                                Expanded(
                                  child: Column(
                                    crossAxisAlignment: CrossAxisAlignment.start,
                                    children: [
                                      const Text(
                                        'CHECK OUT',
                                        style: TextStyle(
                                          fontSize: 12,
                                          color: Colors.grey,
                                          fontWeight: FontWeight.bold,
                                        ),
                                      ),
                                      const SizedBox(height: 6),
                                      Text(
                                        _formatDisplayTime(_todayAttendance?.outTime),
                                        style: const TextStyle(
                                          fontSize: 15,
                                          fontWeight: FontWeight.w600,
                                        ),
                                      ),
                                      const SizedBox(height: 8),
                                      if (_todayAttendance?.outStatus != null)
                                        StatusBadge(status: _todayAttendance!.outStatus!)
                                      else
                                        const Text(
                                          '—',
                                          style: TextStyle(color: Colors.grey),
                                        ),
                                    ],
                                  ),
                                ),
                              ],
                            ),
                          ],
                        ),
                      ),
                    ),
                    const SizedBox(height: 28),

                    // IN / OUT Quick Action Buttons
                    Row(
                      children: [
                        Expanded(
                          child: ElevatedButton.icon(
                            icon: const Icon(Icons.login),
                            label: const Text('MARK IN'),
                            style: ElevatedButton.styleFrom(
                              backgroundColor: Colors.green.shade700,
                              foregroundColor: Colors.white,
                              padding: const EdgeInsets.symmetric(vertical: 16),
                              shape: RoundedRectangleBorder(
                                borderRadius: BorderRadius.circular(12),
                              ),
                            ),
                            onPressed: isMarkInEnabled ? () => _navigateToScanner('IN') : null,
                          ),
                        ),
                        const SizedBox(width: 16),
                        Expanded(
                          child: ElevatedButton.icon(
                            icon: const Icon(Icons.logout),
                            label: const Text('MARK OUT'),
                            style: ElevatedButton.styleFrom(
                              backgroundColor: Colors.red.shade700,
                              foregroundColor: Colors.white,
                              padding: const EdgeInsets.symmetric(vertical: 16),
                              shape: RoundedRectangleBorder(
                                borderRadius: BorderRadius.circular(12),
                              ),
                            ),
                            onPressed: isMarkOutEnabled ? () => _navigateToScanner('OUT') : null,
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 16),

                    // Attendance History Button
                    OutlinedButton.icon(
                      icon: const Icon(Icons.history),
                      label: const Text('Attendance History'),
                      style: OutlinedButton.styleFrom(
                        padding: const EdgeInsets.symmetric(vertical: 14),
                        shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(12),
                        ),
                      ),
                      onPressed: () {
                        Navigator.pushNamed(context, AppConstants.routeAttendanceHistory);
                      },
                    ),
                    const SizedBox(height: 24),

                    // Sign Out Button
                    OutlinedButton.icon(
                      icon: const Icon(Icons.power_settings_new, color: Colors.red),
                      label: const Text('Sign Out', style: TextStyle(color: Colors.red)),
                      style: OutlinedButton.styleFrom(
                        side: BorderSide(color: Colors.red.shade300),
                        padding: const EdgeInsets.symmetric(vertical: 12),
                        shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(12),
                        ),
                      ),
                      onPressed: _handleLogout,
                    ),
                  ],
                ),
              ),
      ),
    );
  }
}
