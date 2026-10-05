import 'package:flutter/material.dart';
import '../models/attendance.dart';
import '../services/attendance_service.dart';
import '../services/auth_service.dart';
import '../utils/constants.dart';
import '../widgets/attendance_card.dart';
import '../widgets/app_footer.dart';

class AttendanceHistoryScreen extends StatefulWidget {
  final AttendanceService? attendanceService;
  final AuthService? authService;

  const AttendanceHistoryScreen({
    super.key,
    this.attendanceService,
    this.authService,
  });

  @override
  State<AttendanceHistoryScreen> createState() => _AttendanceHistoryScreenState();
}

class _AttendanceHistoryScreenState extends State<AttendanceHistoryScreen> {
  late final AttendanceService _attendanceService;
  late final AuthService _authService;

  List<AttendanceRecord> _history = [];
  bool _isLoading = true;
  String? _errorMessage;

  int _currentPage = 1;
  int _totalPages = 1;
  int _totalCount = 0;
  String? _selectedMonth; // null = 'All', '2026-09', etc.

  final List<Map<String, String?>> _monthOptions = [
    {'label': 'All Months', 'value': null},
    {'label': 'September 2026', 'value': '2026-09'},
    {'label': 'August 2026', 'value': '2026-08'},
    {'label': 'July 2026', 'value': '2026-07'},
    {'label': 'June 2026', 'value': '2026-06'},
  ];

  @override
  void initState() {
    super.initState();
    _authService = widget.authService ?? AuthService();
    _attendanceService = widget.attendanceService ?? AttendanceService(authService: _authService);
    _loadHistory();
  }

  Future<void> _loadHistory({int page = 1}) async {
    setState(() {
      _isLoading = true;
      _errorMessage = null;
      _currentPage = page;
    });

    try {
      final res = await _attendanceService.getAttendanceHistory(
        page: _currentPage,
        limit: 10,
        month: _selectedMonth,
      );

      if (!mounted) return;

      if (res.isUnauthorized) {
        await _authService.logout();
        if (!mounted) return;
        Navigator.pushNamedAndRemoveUntil(context, AppConstants.routeLogin, (route) => false);
        return;
      }

      if (!res.isSuccess) {
        setState(() {
          _errorMessage = res.errorMessage ?? 'Unable to load attendance history.';
          _isLoading = false;
        });
        return;
      }

      final pagination = res.pagination ?? {};
      final totalP = (pagination['total_pages'] is int) ? pagination['total_pages'] as int : 1;
      final totalC = (pagination['total'] is int) ? pagination['total'] as int : res.history.length;

      setState(() {
        _history = res.history;
        _totalPages = totalP > 0 ? totalP : 1;
        _totalCount = totalC;
        _errorMessage = null;
        _isLoading = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _errorMessage = 'Network connection error. Please try again.';
        _isLoading = false;
      });
    }
  }

  void _onMonthChanged(String? newMonth) {
    if (_selectedMonth == newMonth) return;
    setState(() {
      _selectedMonth = newMonth;
    });
    _loadHistory(page: 1);
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Attendance History'),
        actions: [
          IconButton(
            icon: const Icon(Icons.refresh),
            tooltip: 'Refresh',
            onPressed: () => _loadHistory(page: _currentPage),
          ),
        ],
      ),
      body: Column(
        children: [
          // Filter Header Bar
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
            color: Colors.grey.shade100,
            child: Row(
              children: [
                const Icon(Icons.filter_list, size: 20, color: Colors.grey),
                const SizedBox(width: 8),
                const Text(
                  'Filter Month:',
                  style: TextStyle(fontWeight: FontWeight.bold, fontSize: 13),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: Container(
                    padding: const EdgeInsets.symmetric(horizontal: 12),
                    decoration: BoxDecoration(
                      color: Theme.of(context).colorScheme.surface,
                      borderRadius: BorderRadius.circular(8),
                      border: Border.all(color: Colors.grey.shade300),
                    ),
                    child: DropdownButtonHideUnderline(
                      child: DropdownButton<String?>(
                        value: _selectedMonth,
                        isExpanded: true,
                        icon: const Icon(Icons.arrow_drop_down),
                        items: _monthOptions.map((opt) {
                          return DropdownMenuItem<String?>(
                            value: opt['value'],
                            child: Text(
                              opt['label']!,
                              style: const TextStyle(fontSize: 13),
                            ),
                          );
                        }).toList(),
                        onChanged: _onMonthChanged,
                      ),
                    ),
                  ),
                ),
              ],
            ),
          ),

          // Main Content Body
          Expanded(
            child: RefreshIndicator(
              onRefresh: () => _loadHistory(page: 1),
              child: _isLoading
                  ? const Center(
                      child: Column(
                        mainAxisAlignment: MainAxisAlignment.center,
                        children: [
                          CircularProgressIndicator(),
                          SizedBox(height: 16),
                          Text('Loading attendance history...', style: TextStyle(color: Colors.grey)),
                        ],
                      ),
                    )
                  : _errorMessage != null
                      ? Center(
                          child: SingleChildScrollView(
                            physics: const AlwaysScrollableScrollPhysics(),
                            padding: const EdgeInsets.all(24.0),
                            child: Column(
                              mainAxisAlignment: MainAxisAlignment.center,
                              children: [
                                Icon(Icons.error_outline, size: 64, color: Colors.red.shade400),
                                const SizedBox(height: 16),
                                Text(
                                  _errorMessage!,
                                  textAlign: TextAlign.center,
                                  style: const TextStyle(fontSize: 15, color: Colors.black87),
                                ),
                                const SizedBox(height: 20),
                                ElevatedButton.icon(
                                  icon: const Icon(Icons.refresh),
                                  label: const Text('Try Again'),
                                  onPressed: () => _loadHistory(page: _currentPage),
                                ),
                              ],
                            ),
                          ),
                        )
                      : _history.isEmpty
                          ? Center(
                              child: SingleChildScrollView(
                                physics: const AlwaysScrollableScrollPhysics(),
                                padding: const EdgeInsets.all(24.0),
                                child: Column(
                                  mainAxisAlignment: MainAxisAlignment.center,
                                  children: [
                                    Icon(Icons.event_busy, size: 72, color: Colors.grey.shade400),
                                    const SizedBox(height: 16),
                                    const Text(
                                      'No attendance records found.',
                                      style: TextStyle(fontSize: 18, fontWeight: FontWeight.bold),
                                    ),
                                    const SizedBox(height: 8),
                                    Text(
                                      _selectedMonth != null
                                          ? 'No records found for the selected period.'
                                          : 'You have no attendance records logged yet.',
                                      textAlign: TextAlign.center,
                                      style: const TextStyle(color: Colors.grey, fontSize: 14),
                                    ),
                                  ],
                                ),
                              ),
                            )
                          : ListView.builder(
                              padding: const EdgeInsets.symmetric(vertical: 8),
                              itemCount: _history.length,
                              itemBuilder: (context, index) {
                                return AttendanceCard(record: _history[index]);
                              },
                            ),
            ),
          ),

          // Pagination Controls Footer
          if (!_isLoading && _errorMessage == null && _totalPages > 1)
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
              decoration: BoxDecoration(
                color: Theme.of(context).colorScheme.surface,
                border: Border(top: BorderSide(color: Colors.grey.shade300)),
              ),
              child: Row(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                children: [
                  IconButton(
                    icon: const Icon(Icons.chevron_left),
                    onPressed: _currentPage > 1 ? () => _loadHistory(page: _currentPage - 1) : null,
                  ),
                  Text(
                    'Page $_currentPage of $_totalPages ($_totalCount records)',
                    style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w500),
                  ),
                  IconButton(
                    icon: const Icon(Icons.chevron_right),
                    onPressed: _currentPage < _totalPages ? () => _loadHistory(page: _currentPage + 1) : null,
                  ),
                ],
              ),
            ),
        ],
      ),
      bottomNavigationBar: const AppFooter(),
    );
  }
}
