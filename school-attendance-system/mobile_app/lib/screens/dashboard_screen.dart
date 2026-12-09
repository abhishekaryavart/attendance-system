import 'package:flutter/material.dart';
import '../utils/constants.dart';
import '../models/teacher.dart';
import '../models/attendance.dart';
import '../models/erp_models.dart';
import '../services/auth_service.dart';
import '../services/attendance_service.dart';
import '../widgets/status_badge.dart';
import '../widgets/app_footer.dart';
import '../services/notification_service.dart';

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
  ErpMobileNavigation _erpNav = const ErpMobileNavigation();
  bool _isLoading = true;
  String? _errorMessage;
  int _unreadCount = 0;
  final NotificationService _notificationService = NotificationService();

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
      final erpNav = await _authService.erpAuthService.buildNavigationState(teacher: teacher);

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
          _erpNav = erpNav;
          _errorMessage = attResult.errorMessage ?? 'Unable to load today\'s attendance.';
          _isLoading = false;
        });
        return;
      }

      setState(() {
        _teacher = teacher;
        _todayAttendance = attResult.attendance;
        _erpNav = erpNav;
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
    
    // Poll notifications
    _pollUnreadCount();
  }

  Future<void> _pollUnreadCount() async {
    final count = await _notificationService.getUnreadCount();
    if (mounted) {
      setState(() {
        _unreadCount = count;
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
            onPressed: () {
              _loadDashboardData();
              _pollUnreadCount();
            },
          ),
          Stack(
            children: [
              IconButton(
                icon: const Icon(Icons.notifications),
                onPressed: () {
                  Navigator.pushNamed(context, AppConstants.routeNotifications).then((_) {
                    if (mounted) _pollUnreadCount();
                  });
                },
              ),
              if (_unreadCount > 0)
                Positioned(
                  right: 6,
                  top: 6,
                  child: Container(
                    padding: const EdgeInsets.all(2),
                    decoration: BoxDecoration(
                      color: Colors.red,
                      borderRadius: BorderRadius.circular(10),
                    ),
                    constraints: const BoxConstraints(
                      minWidth: 16,
                      minHeight: 16,
                    ),
                    child: Text(
                      '${_unreadCount > 99 ? '99+' : _unreadCount}',
                      style: const TextStyle(
                        color: Colors.white,
                        fontSize: 10,
                        fontWeight: FontWeight.bold,
                      ),
                      textAlign: TextAlign.center,
                    ),
                  ),
                ),
            ],
          ),
        ],
      ),
      drawer: Drawer(
        child: Column(
          children: [
            Expanded(
              child: ListView(
                padding: EdgeInsets.zero,
                children: [
                  DrawerHeader(
                    decoration: BoxDecoration(color: theme.colorScheme.primary),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      mainAxisAlignment: MainAxisAlignment.end,
                      children: [
                        const Text(
                          'IndicPro',
                          style: TextStyle(
                            color: Colors.white,
                            fontSize: 24,
                            fontWeight: FontWeight.bold,
                          ),
                        ),
                        const SizedBox(height: 4),
                        const Text(
                          'School Teacher Attendance',
                          style: TextStyle(
                            color: Colors.white,
                            fontSize: 14,
                          ),
                        ),
                        const SizedBox(height: 16),
                        if (_teacher != null) ...[
                          Text(
                            _teacher!.name.isNotEmpty ? _teacher!.name : 'Teacher Name',
                            style: const TextStyle(color: Colors.white, fontSize: 16, fontWeight: FontWeight.w500),
                          ),
                          Text(
                            'ID: ${_teacher!.teacherCode.isNotEmpty ? _teacher!.teacherCode : "N/A"}',
                            style: const TextStyle(color: Colors.white70, fontSize: 13),
                          ),
                        ],
                      ],
                    ),
                  ),
                  ListTile(
                    leading: const Icon(Icons.home),
                    title: const Text('Home'),
                    selected: true,
                    selectedColor: theme.colorScheme.primary,
                    onTap: () {
                      Navigator.pop(context);
                    },
                  ),
                  ListTile(
                    leading: const Icon(Icons.history),
                    title: const Text('Attendance History'),
                    onTap: () {
                      Navigator.pop(context);
                      Navigator.pushNamed(context, AppConstants.routeAttendanceHistory);
                    },
                  ),
                  ListTile(
                    leading: const Icon(Icons.notifications),
                    title: _unreadCount > 0 
                      ? Row(
                          mainAxisAlignment: MainAxisAlignment.spaceBetween,
                          children: [
                            const Text('Notifications'),
                            Container(
                              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                              decoration: BoxDecoration(
                                color: Colors.red,
                                borderRadius: BorderRadius.circular(10),
                              ),
                              child: Text(
                                '$_unreadCount',
                                style: const TextStyle(color: Colors.white, fontSize: 12, fontWeight: FontWeight.bold),
                              ),
                            )
                          ],
                        )
                      : const Text('Notifications'),
                    onTap: () {
                      Navigator.pop(context);
                      Navigator.pushNamed(context, AppConstants.routeNotifications).then((_) {
                        if(mounted) _pollUnreadCount();
                      });
                    },
                  ),
                  ListTile(
                    leading: const Icon(Icons.analytics),
                    title: const Text('My Attendance Report'),
                    onTap: () {
                      Navigator.pop(context);
                      Navigator.pushNamed(context, AppConstants.routeAttendanceReport);
                    },
                  ),
                  if (_erpNav.showStudentAttendanceModule || _erpNav.showSchoolNoticesModule) ...[
                    const Divider(),
                    const Padding(
                      padding: EdgeInsets.symmetric(horizontal: 16, vertical: 4),
                      child: Text(
                        'School ERP Modules',
                        style: TextStyle(fontSize: 11, fontWeight: FontWeight.bold, color: Colors.grey),
                      ),
                    ),
                    if (_erpNav.showStudentAttendanceModule) ...[
                      ListTile(
                        leading: const Icon(Icons.verified_user_outlined),
                        title: const Text('Device Authorization'),
                        subtitle: Text(
                          _erpNav.mobileChannelActive
                              ? 'MOBILE Session Active'
                              : (_erpNav.migration021Applied ? 'Authorize phone for attendance' : 'Pending Migration 021'),
                          style: const TextStyle(fontSize: 11),
                        ),
                        onTap: () {
                          Navigator.pop(context);
                          Navigator.pushNamed(context, AppConstants.routeDeviceEnrollment).then((_) {
                            if (mounted) _loadDashboardData();
                          });
                        },
                      ),
                      ListTile(
                        leading: const Icon(Icons.fact_check_outlined),
                        title: const Text('Student Attendance'),
                        subtitle: Text(
                          _erpNav.studentAttendanceWriteUnlocked
                              ? 'Authorized Marking & Reports'
                              : 'View Roster & Reports',
                          style: const TextStyle(fontSize: 11),
                        ),
                        onTap: () {
                          Navigator.pop(context);
                          Navigator.pushNamed(context, AppConstants.routeStudentAttendance).then((_) {
                            if (mounted) _loadDashboardData();
                          });
                        },
                      ),
                    ],
                    if (_erpNav.showSchoolNoticesModule)
                      ListTile(
                        leading: const Icon(Icons.campaign_outlined),
                        title: const Text('School Notices'),
                        subtitle: const Text('Published announcements', style: TextStyle(fontSize: 11)),
                        onTap: () {
                          Navigator.pop(context);
                          Navigator.pushNamed(context, AppConstants.routeErpNotices);
                        },
                      ),
                  ],
                  ListTile(
                    leading: const Icon(Icons.lock_reset),
                    title: const Text('Change Password'),
                    onTap: () {
                      Navigator.pop(context);
                      _showChangePasswordDialog();
                    },
                  ),
                  const Divider(),
                  ListTile(
                    leading: const Icon(Icons.logout, color: Colors.red),
                    title: const Text('Sign Out', style: TextStyle(color: Colors.red)),
                    onTap: () async {
                      Navigator.pop(context);
                      final confirm = await showDialog<bool>(
                        context: context,
                        builder: (ctx) => AlertDialog(
                          title: const Text('Sign Out'),
                          content: const Text('Are you sure you want to sign out?'),
                          actions: [
                            TextButton(
                              onPressed: () => Navigator.pop(ctx, false),
                              child: const Text('Cancel'),
                            ),
                            TextButton(
                              onPressed: () => Navigator.pop(ctx, true),
                              child: const Text('Sign Out', style: TextStyle(color: Colors.red)),
                            ),
                          ],
                        ),
                      );
                      if (confirm == true) {
                        _handleLogout();
                      }
                    },
                  ),
                ],
              ),
            ),
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 16.0, horizontal: 20.0),
              child: Text(
                '© IndicPro.com | In Collaboration with NGAS | All Rights Reserved',
                style: TextStyle(fontSize: 10, color: Colors.grey.shade600),
                textAlign: TextAlign.center,
              ),
            ),
          ],
        ),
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
                                    'Code: ${_teacher?.teacherCode.isNotEmpty == true ? _teacher!.teacherCode : "N/A"}'
                                    '${_teacher?.schoolCode != null ? " • School: ${_teacher!.schoolCode}" : ""}',
                                    style: TextStyle(
                                      color: Colors.grey.shade700,
                                      fontSize: 13,
                                      fontWeight: FontWeight.w500,
                                    ),
                                  ),
                                  const SizedBox(height: 2),
                                  Text(
                                    '${_teacher?.designation.isNotEmpty == true ? _teacher!.designation : "Teacher"} • ${_teacher?.department.isNotEmpty == true ? _teacher!.department : "Department Not Specified"}'
                                    '${_teacher?.schoolName != null ? " • ${_teacher!.schoolName}" : ""}',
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
                    const SizedBox(height: 20),
                    Card(
                      elevation: 1,
                      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
                      child: Padding(
                        padding: const EdgeInsets.all(14),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Row(
                              mainAxisAlignment: MainAxisAlignment.spaceBetween,
                              children: [
                                const Text(
                                  'ERP Modules Status',
                                  style: TextStyle(fontSize: 14, fontWeight: FontWeight.bold),
                                ),
                                Chip(
                                  label: Text(
                                    _erpNav.erpConnected ? 'ERP Ready' : 'Attendance Mode',
                                    style: const TextStyle(fontSize: 11),
                                  ),
                                ),
                              ],
                            ),
                            const SizedBox(height: 4),
                            Text(
                              _erpNav.statusSummary,
                              style: TextStyle(fontSize: 12, color: Colors.grey.shade700),
                            ),
                            if (_erpNav.showStudentAttendanceModule || _erpNav.showSchoolNoticesModule) ...[
                              const SizedBox(height: 8),
                              Wrap(
                                spacing: 8,
                                runSpacing: 4,
                                children: [
                                  if (_erpNav.showStudentAttendanceModule) ...[
                                    ActionChip(
                                      avatar: Icon(
                                        _erpNav.studentAttendanceWriteUnlocked ? Icons.fact_check : Icons.lock_outline,
                                        size: 16,
                                      ),
                                      label: const Text('Student Attendance', style: TextStyle(fontSize: 11)),
                                      onPressed: () => Navigator.pushNamed(context, AppConstants.routeStudentAttendance).then((_) {
                                        if (mounted) _loadDashboardData();
                                      }),
                                    ),
                                    ActionChip(
                                      avatar: const Icon(Icons.verified_user_outlined, size: 16),
                                      label: const Text('Device Auth', style: TextStyle(fontSize: 11)),
                                      onPressed: () => Navigator.pushNamed(context, AppConstants.routeDeviceEnrollment).then((_) {
                                        if (mounted) _loadDashboardData();
                                      }),
                                    ),
                                  ],
                                  if (_erpNav.showSchoolNoticesModule)
                                    ActionChip(
                                      avatar: const Icon(Icons.campaign_outlined, size: 16),
                                      label: const Text('School Notices', style: TextStyle(fontSize: 11)),
                                      onPressed: () => Navigator.pushNamed(context, AppConstants.routeErpNotices),
                                    ),
                                ],
                              ),
                            ],
                          ],
                        ),
                      ),
                    ),
                  ],
                ),
              ),
      ),
      bottomNavigationBar: const AppFooter(),
    );
  }

  Future<void> _showChangePasswordDialog() async {
    final oldPassController = TextEditingController();
    final newPassController = TextEditingController();
    final confirmPassController = TextEditingController();
    final dialogFormKey = GlobalKey<FormState>();
    String? dialogError;
    bool isSubmitting = false;

    await showDialog(
      context: context,
      builder: (context) {
        return StatefulBuilder(
          builder: (context, setDialogState) {
            return AlertDialog(
              title: const Text('Change Password'),
              content: SingleChildScrollView(
                child: Form(
                  key: dialogFormKey,
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      if (dialogError != null) ...[
                        Text(
                          dialogError!,
                          style: const TextStyle(color: Colors.red, fontSize: 12),
                        ),
                        const SizedBox(height: 12),
                      ],
                      TextFormField(
                        controller: oldPassController,
                        obscureText: true,
                        decoration: const InputDecoration(
                          labelText: 'Current Password',
                          border: OutlineInputBorder(),
                        ),
                        validator: (val) => val == null || val.isEmpty ? 'Required' : null,
                      ),
                      const SizedBox(height: 12),
                      TextFormField(
                        controller: newPassController,
                        obscureText: true,
                        decoration: const InputDecoration(
                          labelText: 'New Password',
                          border: OutlineInputBorder(),
                        ),
                        validator: (val) {
                          if (val == null || val.length < 8) {
                            return 'Password must be at least 8 characters';
                          }
                          return null;
                        },
                      ),
                      const SizedBox(height: 12),
                      TextFormField(
                        controller: confirmPassController,
                        obscureText: true,
                        decoration: const InputDecoration(
                          labelText: 'Confirm New Password',
                          border: OutlineInputBorder(),
                        ),
                        validator: (val) {
                          if (val != newPassController.text) {
                            return 'Passwords do not match';
                          }
                          return null;
                        },
                      ),
                    ],
                  ),
                ),
              ),
              actions: [
                TextButton(
                  onPressed: () => Navigator.pop(context),
                  child: const Text('Cancel'),
                ),
                ElevatedButton(
                  onPressed: isSubmitting
                      ? null
                      : () async {
                          if (!dialogFormKey.currentState!.validate()) return;
                          setDialogState(() {
                            isSubmitting = true;
                            dialogError = null;
                          });

                          final result = await _authService.changePassword(
                            oldPassword: oldPassController.text,
                            newPassword: newPassController.text,
                          );

                          if (!context.mounted) return;

                          if (result.isSuccess) {
                            Navigator.of(context).pop();
                            ScaffoldMessenger.of(context).showSnackBar(
                              const SnackBar(content: Text('Password updated successfully!')),
                            );
                          } else {
                            setDialogState(() {
                              isSubmitting = false;
                              dialogError = result.errorMessage ?? 'Failed to change password.';
                            });
                          }
                        },
                  child: isSubmitting
                      ? const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2))
                      : const Text('Update Password'),
                ),
              ],
            );
          },
        );
      },
    );
  }
}
