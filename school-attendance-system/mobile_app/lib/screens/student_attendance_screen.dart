import 'package:flutter/material.dart';
import '../models/erp_models.dart';
import '../services/auth_service.dart';
import '../services/erp_auth_service.dart';
import '../services/student_attendance_service.dart';
import '../utils/constants.dart';

class StudentAttendanceScreen extends StatefulWidget {
  final AuthService? authService;
  final StudentAttendanceService? attendanceService;

  const StudentAttendanceScreen({
    super.key,
    this.authService,
    this.attendanceService,
  });

  @override
  State<StudentAttendanceScreen> createState() => _StudentAttendanceScreenState();
}

class _StudentAttendanceScreenState extends State<StudentAttendanceScreen> {
  late final AuthService _authService;
  late final ErpAuthService _erpAuth;
  late final StudentAttendanceService _svc;

  int _tabIndex = 0;
  bool _loading = true;
  bool _submitting = false;
  bool _requiresReconcileReload = false;
  String? _statusMsg;
  bool _isError = false;

  ErpIdentity? _identity;
  ErpReadinessState _readiness = ErpReadinessState.unavailable();
  List<Map<String, dynamic>> _sessions = [];
  String? _selectedAyId;
  List<AttendanceClassOption> _classes = [];
  AttendanceClassOption? _selectedClass;
  String? _selectedDate;
  StudentAttendanceSheet? _sheet;
  final Map<String, String> _unsavedMarks = {};

  // Reports/History tab state
  String _reportType = 'history';
  List<Map<String, dynamic>> _historyItems = [];
  Map<String, dynamic>? _reportData;

  @override
  void initState() {
    super.initState();
    _authService = widget.authService ?? AuthService();
    _erpAuth = _authService.erpAuthService;
    _svc = widget.attendanceService ?? StudentAttendanceService(authService: _authService);
    _initScreen();
  }

  Future<void> _initScreen() async {
    setState(() {
      _loading = true;
      _statusMsg = null;
      _isError = false;
    });
    final readiness = await _erpAuth.refreshReadinessAndAccess();
    final ident = await _erpAuth.getStoredIdentity();
    final sesRes = await _svc.listAcademicSessions();
    final sessions = sesRes.ok && sesRes.data != null ? sesRes.data! : <Map<String, dynamic>>[];
    String? activeAy;
    for (final s in sessions) {
      if (s['status']?.toString().toUpperCase() == 'ACTIVE') {
        activeAy = s['id']?.toString();
        break;
      }
    }
    activeAy ??= sessions.isNotEmpty ? sessions.first['id']?.toString() : null;

    final clsRes = await _svc.getAuthorizedClasses(academicYearId: activeAy);
    final classes = clsRes.ok && clsRes.data != null ? clsRes.data! : <AttendanceClassOption>[];
    if (!mounted) return;
    setState(() {
      _readiness = readiness;
      _identity = ident;
      _sessions = sessions;
      _selectedAyId = activeAy;
      _classes = classes;
      _selectedClass = classes.isNotEmpty ? classes.first : null;
      _loading = false;
      if (!clsRes.ok) {
        _isError = true;
        _statusMsg = clsRes.errorMessage;
      }
    });
    if (_selectedClass != null) {
      await _loadRoster();
    }
  }

  Future<void> _loadRoster() async {
    final cls = _selectedClass;
    if (cls == null) return;
    setState(() {
      _loading = true;
      _statusMsg = null;
      _isError = false;
      _requiresReconcileReload = false;
    });
    final res = await _svc.getClassRoster(
      classId: cls.classId,
      sectionId: cls.sectionId,
      academicYearId: _selectedAyId,
      attendanceDate: _selectedDate,
    );
    if (!mounted) return;
    setState(() {
      _loading = false;
      if (res.ok && res.data != null) {
        _sheet = res.data;
        _selectedDate = res.data!.attendanceDate;
        _unsavedMarks.clear();
        for (final stu in res.data!.students) {
          if (stu.existingStatus != null) {
            _unsavedMarks[stu.studentId] = stu.existingStatus!;
          }
        }
      } else {
        _isError = true;
        _statusMsg = res.errorMessage;
      }
    });
  }

  bool get _canWriteMobile =>
      _readiness.ready && _readiness.migration021Applied && (_identity?.isMobileSession ?? false);

  Map<String, int> _computeCounts() {
    int p = 0, a = 0, l = 0, u = 0;
    final list = _sheet?.students ?? const [];
    for (final s in list) {
      final st = _unsavedMarks[s.studentId];
      if (st == 'PRESENT') {
        p++;
      } else if (st == 'ABSENT') {
        a++;
      } else if (st == 'LEAVE') {
        l++;
      } else {
        u++;
      }
    }
    return {'present': p, 'absent': a, 'leave': l, 'unmarked': u};
  }

  void _markAllPresent() {
    if (_sheet == null) return;
    setState(() {
      for (final s in _sheet!.students) {
        _unsavedMarks[s.studentId] = 'PRESENT';
      }
    });
  }

  void _resetUnsaved() {
    if (_sheet == null) return;
    setState(() {
      _unsavedMarks.clear();
      for (final s in _sheet!.students) {
        if (s.existingStatus != null) {
          _unsavedMarks[s.studentId] = s.existingStatus!;
        }
      }
    });
  }

  Future<void> _reviewAndSubmit() async {
    if (_submitting || _requiresReconcileReload || _sheet == null || _selectedClass == null) return;
    final counts = _computeCounts();
    final records = _unsavedMarks.entries
        .map((e) => {'student_id': e.key, 'status': e.value})
        .toList();
    if (records.isEmpty) {
      setState(() {
        _isError = true;
        _statusMsg = 'Mark at least one student (unmarked students are not treated as absent).';
      });
      return;
    }

    final confirm = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Review Student Attendance'),
        content: Text(
          'Date: ${_sheet!.attendanceDate}\n'
          'Class: ${_selectedClass!.displayLabel}\n\n'
          'Present: ${counts['present']} | Absent: ${counts['absent']} | Leave: ${counts['leave']}\n'
          'Unmarked (Excluded): ${counts['unmarked']}',
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          ElevatedButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Submit')),
        ],
      ),
    );
    if (confirm != true || !mounted) return;

    setState(() {
      _submitting = true;
      _statusMsg = null;
      _isError = false;
    });

    final hadExisting = _sheet!.students.any((s) => s.isMarked);
    final res = await _svc.submitBulkAttendance(
      classId: _selectedClass!.classId,
      sectionId: _selectedClass!.sectionId,
      academicYearId: _sheet!.academicYearId,
      attendanceDate: _sheet!.attendanceDate,
      allowSameDayUpdate: hadExisting && _sheet!.isCurrentLocalDate,
      records: records,
    );

    if (!mounted) return;
    if (res.ok) {
      setState(() {
        _submitting = false;
        _isError = false;
        _statusMsg = 'Attendance saved atomically (${records.length} student records processed).';
      });
      await _loadRoster();
    } else {
      final ident = await _erpAuth.getStoredIdentity();
      if (!mounted) return;
      setState(() {
        _submitting = false;
        _identity = ident;
        _isError = true;
        _requiresReconcileReload = res.requiresReconcileReload;
        _statusMsg = res.errorMessage ?? 'Attendance submission failed.';
      });
    }
  }

  Future<void> _showAdminCorrectionDialog(StudentRosterEntry stu) async {
    if (_identity?.role != 'TEACHER_ADMIN' || stu.attendanceId == null) return;
    String nextStatus = stu.existingStatus ?? 'PRESENT';
    final reasonCtrl = TextEditingController();
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setDlg) => AlertDialog(
          title: Text('Correct Attendance — ${stu.fullName}'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              DropdownButton<String>(
                value: nextStatus,
                isExpanded: true,
                items: [
                  DropdownMenuItem(value: 'PRESENT', child: const Text('PRESENT')),
                  DropdownMenuItem(value: 'ABSENT', child: const Text('ABSENT')),
                  DropdownMenuItem(value: 'LEAVE', child: const Text('LEAVE')),
                ],
                onChanged: (v) {
                  if (v != null) setDlg(() => nextStatus = v);
                },
              ),
              const SizedBox(height: 8),
              TextField(
                controller: reasonCtrl,
                decoration: const InputDecoration(labelText: 'Mandatory Reason *', border: OutlineInputBorder()),
              ),
            ],
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
            ElevatedButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Apply Correction')),
          ],
        ),
      ),
    );
    final reason = reasonCtrl.text.trim();
    reasonCtrl.dispose();
    if (confirmed != true || reason.isEmpty || !mounted) return;

    final res = await _svc.correctAttendance(
      attendanceId: stu.attendanceId,
      studentId: stu.studentId,
      attendanceDate: _sheet?.attendanceDate,
      status: nextStatus,
      reason: reason,
    );
    if (!mounted) return;
    setState(() {
      _isError = !res.ok;
      _statusMsg = res.ok ? 'Attendance correction saved with audit history.' : res.errorMessage;
    });
    if (res.ok) await _loadRoster();
  }

  Future<void> _loadHistoryOrReport() async {
    setState(() {
      _loading = true;
      _statusMsg = null;
    });
    final filters = <String, String>{
      if (_selectedAyId != null) 'academic_year_id': _selectedAyId!,
      if (_selectedClass != null) 'class_id': _selectedClass!.classId,
      if (_selectedClass?.sectionId != null) 'section_id': _selectedClass!.sectionId!,
      if (_selectedDate != null) 'start_date': _selectedDate!,
      if (_selectedDate != null) 'end_date': _selectedDate!,
      'limit': '50',
      'offset': '0',
    };
    if (_reportType == 'history') {
      final res = await _svc.getHistory(filters: filters);
      if (!mounted) return;
      setState(() {
        _loading = false;
        _historyItems = res.ok && res.data != null ? res.data! : [];
        _reportData = null;
        if (!res.ok) {
          _isError = true;
          _statusMsg = res.errorMessage;
        }
      });
    } else {
      final res = await _svc.getReport(reportName: _reportType, filters: filters);
      if (!mounted) return;
      setState(() {
        _loading = false;
        _reportData = res.ok ? res.data : null;
        _historyItems = ((res.data?['items'] ?? res.data?['records']) as List?)
                ?.whereType<Map<String, dynamic>>()
                .toList() ??
            [];
        if (!res.ok) {
          _isError = true;
          _statusMsg = res.errorMessage;
        }
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final counts = _computeCounts();
    return Scaffold(
      appBar: AppBar(
        title: const Text('Student Attendance'),
        actions: [
          IconButton(
            icon: const Icon(Icons.verified_user_outlined),
            tooltip: 'Device Authorization',
            onPressed: () => Navigator.pushNamed(context, AppConstants.routeDeviceEnrollment),
          ),
        ],
      ),
      body: Column(
        children: [
          Row(
            children: [
              Expanded(
                child: TextButton(
                  onPressed: () => setState(() => _tabIndex = 0),
                  child: Text('Mark Attendance',
                      style: TextStyle(fontWeight: _tabIndex == 0 ? FontWeight.bold : FontWeight.normal)),
                ),
              ),
              Expanded(
                child: TextButton(
                  onPressed: () {
                    setState(() => _tabIndex = 1);
                    _loadHistoryOrReport();
                  },
                  child: Text('History & Reports',
                      style: TextStyle(fontWeight: _tabIndex == 1 ? FontWeight.bold : FontWeight.normal)),
                ),
              ),
            ],
          ),
          if (!_canWriteMobile && _tabIndex == 0)
            Container(
              width: double.infinity,
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
              color: Colors.amber.shade50,
              child: Row(
                children: [
                  Expanded(
                    child: Text(
                      !_readiness.migration021Applied
                          ? 'Migration 021 staged — Read-only roster view.'
                          : 'MOBILE device authorization required before submitting attendance.',
                      style: TextStyle(color: Colors.amber.shade900, fontSize: 12),
                    ),
                  ),
                  TextButton(
                    onPressed: () => Navigator.pushNamed(context, AppConstants.routeDeviceEnrollment),
                    child: const Text('Authorize'),
                  ),
                ],
              ),
            ),
          if (_statusMsg != null)
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(10),
              color: _isError ? Colors.red.shade50 : Colors.green.shade50,
              child: Row(
                children: [
                  Expanded(
                    child: Text(
                      _statusMsg!,
                      style: TextStyle(color: _isError ? Colors.red.shade900 : Colors.green.shade900, fontSize: 12),
                    ),
                  ),
                  if (_requiresReconcileReload)
                    TextButton(onPressed: _loadRoster, child: const Text('Reload')),
                ],
              ),
            ),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
            child: Wrap(
              spacing: 8,
              runSpacing: 6,
              children: [
                if (_sessions.isNotEmpty)
                  DropdownButton<String>(
                    value: _selectedAyId,
                    items: _sessions
                        .map((s) => DropdownMenuItem(
                              value: s['id']?.toString(),
                              child: Text(s['year_code']?.toString() ?? s['name']?.toString() ?? 'Session'),
                            ))
                        .toList(),
                    onChanged: (v) async {
                      setState(() => _selectedAyId = v);
                      await _initScreen();
                    },
                  ),
                if (_classes.isNotEmpty)
                  DropdownButton<AttendanceClassOption>(
                    value: _selectedClass,
                    items: _classes
                        .map((c) => DropdownMenuItem(value: c, child: Text(c.displayLabel)))
                        .toList(),
                    onChanged: (c) async {
                      setState(() => _selectedClass = c);
                      await _loadRoster();
                    },
                  ),
                Chip(label: Text('Date: ${_sheet?.attendanceDate ?? _selectedDate ?? "Today"}')),
              ],
            ),
          ),
          Expanded(
            child: _loading
                ? const Center(child: CircularProgressIndicator())
                : _tabIndex == 0
                    ? _buildMarkingTab(counts)
                    : _buildHistoryTab(),
          ),
        ],
      ),
    );
  }

  Widget _buildMarkingTab(Map<String, int> counts) {
    final students = _sheet?.students ?? const [];
    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
          child: Wrap(
            spacing: 6,
            children: [
              Chip(label: Text('P: ${counts['present']}')),
              Chip(label: Text('A: ${counts['absent']}')),
              Chip(label: Text('L: ${counts['leave']}')),
              Chip(label: Text('Unmarked: ${counts['unmarked']}')),
            ],
          ),
        ),
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
          child: Row(
            children: [
              TextButton(onPressed: _canWriteMobile ? _markAllPresent : null, child: const Text('Mark All Present')),
              TextButton(onPressed: _canWriteMobile ? _resetUnsaved : null, child: const Text('Reset')),
              const Spacer(),
              ElevatedButton(
                onPressed: _canWriteMobile && !_submitting && !_requiresReconcileReload && students.isNotEmpty
                    ? _reviewAndSubmit
                    : null,
                child: Text(_submitting ? 'Saving...' : 'Submit'),
              ),
            ],
          ),
        ),
        Expanded(
          child: students.isEmpty
              ? const Center(child: Text('No enrolled students found for selected class.'))
              : ListView.builder(
                  itemCount: students.length,
                  itemBuilder: (ctx, i) {
                    final s = students[i];
                    final cur = _unsavedMarks[s.studentId];
                    final canHistoricalCorrect = _canWriteMobile &&
                        _identity?.role == 'TEACHER_ADMIN' &&
                        s.attendanceId != null &&
                        !(_sheet?.isCurrentLocalDate ?? true);
                    return ListTile(
                      leading: CircleAvatar(
                        child: Text(s.rollNo?.isNotEmpty == true ? s.rollNo! : '${i + 1}'),
                      ),
                      title: Text(s.fullName),
                      subtitle: Text('Adm: ${s.admissionNo} · ${cur ?? "UNMARKED"}'),
                      trailing: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          for (final st in const [('PRESENT', 'P'), ('ABSENT', 'A'), ('LEAVE', 'L')])
                            Padding(
                              padding: const EdgeInsets.only(left: 2),
                              child: ChoiceChip(
                                label: Text(st.$2),
                                selected: cur == st.$1,
                                onSelected: _canWriteMobile
                                    ? (sel) => setState(() {
                                          if (sel) {
                                            _unsavedMarks[s.studentId] = st.$1;
                                          } else {
                                            _unsavedMarks.remove(s.studentId);
                                          }
                                        })
                                    : null,
                              ),
                            ),
                          if (canHistoricalCorrect)
                            IconButton(
                              icon: const Icon(Icons.edit_note),
                              onPressed: () => _showAdminCorrectionDialog(s),
                            ),
                        ],
                      ),
                    );
                  },
                ),
        ),
      ],
    );
  }

  Widget _buildHistoryTab() {
    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.all(8),
          child: Row(
            children: [
              DropdownButton<String>(
                value: _reportType,
                items: [
                  DropdownMenuItem(value: 'history', child: const Text('History Register')),
                  DropdownMenuItem(value: 'daily', child: const Text('Daily Report')),
                  DropdownMenuItem(value: 'monthly', child: const Text('Monthly Report')),
                  DropdownMenuItem(value: 'class_summary', child: const Text('Class Summary')),
                  DropdownMenuItem(value: 'student_percentage', child: const Text('Student Percentage')),
                ],
                onChanged: (v) {
                  if (v != null) {
                    setState(() => _reportType = v);
                    _loadHistoryOrReport();
                  }
                },
              ),
              const Spacer(),
              IconButton(icon: const Icon(Icons.refresh), onPressed: _loadHistoryOrReport),
            ],
          ),
        ),
        if (_reportData?['summary'] is Map)
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 12),
            child: Text('Summary: ${_reportData!['summary']}', style: const TextStyle(fontSize: 12)),
          ),
        Expanded(
          child: _historyItems.isEmpty
              ? const Center(child: Text('No student attendance records found.'))
              : ListView.builder(
                  itemCount: _historyItems.length,
                  itemBuilder: (ctx, i) {
                    final row = _historyItems[i];
                    return ListTile(
                      title: Text(row['student_name']?.toString() ?? row['class_name']?.toString() ?? 'Record ${i + 1}'),
                      subtitle: Text('${row['attendance_date'] ?? ''} · ${row['status'] ?? row['attendance_percentage'] ?? ''}'),
                    );
                  },
                ),
        ),
      ],
    );
  }
}
