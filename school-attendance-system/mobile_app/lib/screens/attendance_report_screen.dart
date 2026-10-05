import 'package:flutter/material.dart';
import 'package:intl/intl.dart';
import 'package:fl_chart/fl_chart.dart';
import 'package:pdf/pdf.dart';
import 'package:pdf/widgets.dart' as pw;
import 'package:printing/printing.dart';

import '../models/attendance.dart';
import '../services/attendance_service.dart';
import '../services/auth_service.dart';
import '../utils/constants.dart';
import '../widgets/attendance_card.dart';
import '../widgets/app_footer.dart';

class AttendanceReportScreen extends StatefulWidget {
  final AttendanceService? attendanceService;
  final AuthService? authService;

  const AttendanceReportScreen({
    super.key,
    this.attendanceService,
    this.authService,
  });

  @override
  State<AttendanceReportScreen> createState() => _AttendanceReportScreenState();
}

class _AttendanceReportScreenState extends State<AttendanceReportScreen> {
  late final AttendanceService _attendanceService;
  late final AuthService _authService;

  bool _isLoading = false;
  String? _errorMessage;

  DateTime? _fromDate;
  DateTime? _toDate;
  String _selectedStatus = 'ALL';

  List<AttendanceRecord> _records = [];
  int _totalDays = 0;
  int _present = 0;
  int _late = 0;
  int _early = 0;
  int _absent = 0;
  int _sp = 0;
  int _missingOut = 0;

  @override
  void initState() {
    super.initState();
    _authService = widget.authService ?? AuthService();
    _attendanceService = widget.attendanceService ?? AttendanceService(authService: _authService);
    
    final now = DateTime.now();
    _fromDate = DateTime(now.year, now.month, 1);
    _toDate = DateTime(now.year, now.month, DateUtils.getDaysInMonth(now.year, now.month));
    
    _fetchReport();
  }

  Future<void> _fetchReport() async {
    setState(() {
      _isLoading = true;
      _errorMessage = null;
    });

    final fromStr = _fromDate != null ? DateFormat('yyyy-MM-dd').format(_fromDate!) : null;
    final toStr = _toDate != null ? DateFormat('yyyy-MM-dd').format(_toDate!) : null;

    try {
      final res = await _attendanceService.getAttendanceHistory(
        page: 1,
        limit: 1000, 
        startDate: fromStr,
        endDate: toStr,
        statusFilter: _selectedStatus,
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
          _errorMessage = res.errorMessage ?? 'Unable to load report.';
          _isLoading = false;
        });
        return;
      }

      _calculateSummary(res.history);

      setState(() {
        _records = res.history;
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

  void _calculateSummary(List<AttendanceRecord> records) {
    _totalDays = records.length;
    _present = 0;
    _late = 0;
    _early = 0;
    _absent = 0;
    _sp = 0;
    _missingOut = 0;

    for (var r in records) {
      if (r.inTime != null) _present++;
      if (r.inStatus == 'ABSENT') _absent++;
      if (r.inStatus == 'SP') _sp++;
      if (r.inStatus == 'LATE_IN' || r.outStatus == 'LATE_OUT') _late++;
      if (r.inStatus == 'EARLY_IN' || r.outStatus == 'EARLY_OUT') _early++;
      if (r.outStatus == 'MISSING_OUT') _missingOut++;
    }
  }

  Future<void> _selectDate(BuildContext context, bool isFrom) async {
    final initialDate = isFrom ? (_fromDate ?? DateTime.now()) : (_toDate ?? DateTime.now());
    final picked = await showDatePicker(
      context: context,
      initialDate: initialDate,
      firstDate: DateTime(2020),
      lastDate: DateTime(2030),
    );
    if (picked != null) {
      setState(() {
        if (isFrom) {
          _fromDate = picked;
        } else {
          _toDate = picked;
        }
      });
    }
  }

  void _resetFilter() {
    final now = DateTime.now();
    setState(() {
      _fromDate = DateTime(now.year, now.month, 1);
      _toDate = DateTime(now.year, now.month, DateUtils.getDaysInMonth(now.year, now.month));
      _selectedStatus = 'ALL';
    });
    _fetchReport();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('My Attendance Report'),
        actions: [
          IconButton(
            icon: const Icon(Icons.picture_as_pdf),
            tooltip: 'Export PDF',
            onPressed: () => _isLoading ? null : _generatePdf(),
          )
        ],
      ),
      body: Column(
        children: [
          _buildFilterSection(),
          Expanded(
            child: _isLoading
                ? const Center(child: CircularProgressIndicator())
                : _errorMessage != null
                    ? _buildError()
                    : _records.isEmpty
                        ? const Center(child: Text('No attendance records found for the selected filters.'))
                        : _buildReportContent(),
          ),
        ],
      ),
      bottomNavigationBar: const AppFooter(),
    );
  }

  Widget _buildFilterSection() {
    return Container(
      color: Colors.grey.shade100,
      padding: const EdgeInsets.all(12),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: InkWell(
                  onTap: () => _selectDate(context, true),
                  child: InputDecorator(
                    decoration: const InputDecoration(labelText: 'From Date', border: OutlineInputBorder(), isDense: true),
                    child: Text(_fromDate != null ? DateFormat('dd MMM yyyy').format(_fromDate!) : 'Select Date'),
                  ),
                ),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: InkWell(
                  onTap: () => _selectDate(context, false),
                  child: InputDecorator(
                    decoration: const InputDecoration(labelText: 'To Date', border: OutlineInputBorder(), isDense: true),
                    child: Text(_toDate != null ? DateFormat('dd MMM yyyy').format(_toDate!) : 'Select Date'),
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 8),
          Row(
            children: [
              Expanded(
                child: DropdownButtonFormField<String>(
                  decoration: const InputDecoration(labelText: 'Status', border: OutlineInputBorder(), isDense: true),
                  value: _selectedStatus,
                  items: const [
                    DropdownMenuItem(value: 'ALL', child: Text('All')),
                    DropdownMenuItem(value: 'PRESENT', child: Text('Present / On Time')),
                    DropdownMenuItem(value: 'LATE', child: Text('Late')),
                    DropdownMenuItem(value: 'EARLY', child: Text('Early')),
                    DropdownMenuItem(value: 'ABSENT', child: Text('Absent')),
                    DropdownMenuItem(value: 'SP', child: Text('Special Attendance (SP)')),
                    DropdownMenuItem(value: 'MISSING_OUT', child: Text('Missing OUT')),
                  ],
                  onChanged: (val) {
                    if (val != null) setState(() => _selectedStatus = val);
                  },
                ),
              ),
            ],
          ),
          const SizedBox(height: 8),
          Row(
            mainAxisAlignment: MainAxisAlignment.end,
            children: [
              TextButton(onPressed: _resetFilter, child: const Text('Reset')),
              const SizedBox(width: 8),
              ElevatedButton(onPressed: _fetchReport, child: const Text('Apply Filter')),
            ],
          )
        ],
      ),
    );
  }

  Widget _buildError() {
    return Center(
      child: Column(
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          Icon(Icons.error_outline, size: 64, color: Colors.red.shade400),
          const SizedBox(height: 16),
          Text(_errorMessage!, textAlign: TextAlign.center, style: const TextStyle(fontSize: 15)),
          const SizedBox(height: 20),
          ElevatedButton(onPressed: _fetchReport, child: const Text('Try Again')),
        ],
      ),
    );
  }

  Widget _buildReportContent() {
    return SingleChildScrollView(
      child: Padding(
        padding: const EdgeInsets.all(12.0),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            _buildSummaryCards(),
            const SizedBox(height: 20),
            const Text('Attendance Overview', style: TextStyle(fontSize: 18, fontWeight: FontWeight.bold)),
            const SizedBox(height: 12),
            _buildCharts(),
            const SizedBox(height: 20),
            const Text('Attendance Records', style: TextStyle(fontSize: 18, fontWeight: FontWeight.bold)),
            const SizedBox(height: 8),
            ListView.builder(
              shrinkWrap: true,
              physics: const NeverScrollableScrollPhysics(),
              itemCount: _records.length,
              itemBuilder: (ctx, idx) => AttendanceCard(record: _records[idx]),
            )
          ],
        ),
      ),
    );
  }

  Widget _buildSummaryCards() {
    return Wrap(
      spacing: 8,
      runSpacing: 8,
      children: [
        _kpiWidget('Total Days', '$_totalDays', Colors.blue),
        _kpiWidget('Present', '$_present', Colors.green),
        _kpiWidget('Late', '$_late', Colors.orange),
        _kpiWidget('Early', '$_early', Colors.teal),
        _kpiWidget('Absent', '$_absent', Colors.red),
        _kpiWidget('SP', '$_sp', Colors.amber.shade800),
        _kpiWidget('Missing OUT', '$_missingOut', Colors.deepOrange),
      ],
    );
  }

  Widget _kpiWidget(String title, String val, Color c) {
    return Container(
      width: (MediaQuery.of(context).size.width - 32) / 3,
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(color: c.withOpacity(0.1), borderRadius: BorderRadius.circular(8), border: Border.all(color: c.withOpacity(0.3))),
      child: Column(
        children: [
          Text(val, style: TextStyle(fontSize: 20, fontWeight: FontWeight.bold, color: c)),
          const SizedBox(height: 4),
          Text(title, style: TextStyle(fontSize: 11, color: c.withOpacity(0.8)), textAlign: TextAlign.center),
        ],
      ),
    );
  }

  Widget _buildCharts() {
    if (_totalDays == 0) return const SizedBox.shrink();

    // Pie Chart
    final List<PieChartSectionData> pieData = [];
    if (_present > 0) pieData.add(PieChartSectionData(value: _present.toDouble(), color: Colors.green, title: 'Present'));
    if (_absent > 0) pieData.add(PieChartSectionData(value: _absent.toDouble(), color: Colors.red, title: 'Absent'));
    if (_sp > 0) pieData.add(PieChartSectionData(value: _sp.toDouble(), color: Colors.amber, title: 'SP'));
    if (_missingOut > 0) pieData.add(PieChartSectionData(value: _missingOut.toDouble(), color: Colors.orange, title: 'MissOut'));

    // Prepare Date-wise Trend (Bar Chart)
    final reversed = List<AttendanceRecord>.from(_records.reversed); // chronological
    List<BarChartGroupData> barGroups = [];
    for (int i = 0; i < reversed.length; i++) {
        final r = reversed[i];
        double val = 0;
        Color c = Colors.grey;
        if (r.inStatus == 'ABSENT') { val = 1; c = Colors.red; }
        else if (r.inStatus == 'SP') { val = 1; c = Colors.amber; }
        else if (r.inTime != null) { val = 1; c = Colors.green; }
        
        barGroups.add(BarChartGroupData(x: i, barRods: [BarChartRodData(toY: val, color: c, width: 12)]));
    }

    return Column(
      children: [
        if (pieData.isNotEmpty)
          SizedBox(
            height: 200,
            child: PieChart(PieChartData(sections: pieData, centerSpaceRadius: 40)),
          ),
        const SizedBox(height: 20),
        if (barGroups.isNotEmpty)
          SizedBox(
            height: 200,
            child: BarChart(
              BarChartData(
                barGroups: barGroups,
                titlesData: FlTitlesData(
                  bottomTitles: AxisTitles(sideTitles: SideTitles(showTitles: false)),
                  leftTitles: AxisTitles(sideTitles: SideTitles(showTitles: false)),
                  topTitles: AxisTitles(sideTitles: SideTitles(showTitles: false)),
                  rightTitles: AxisTitles(sideTitles: SideTitles(showTitles: false)),
                ),
                borderData: FlBorderData(show: false),
                gridData: FlGridData(show: false),
              )
            ),
          )
      ],
    );
  }

  Future<void> _generatePdf() async {
    // Show a loading indicator if needed, but since it's an async operation,
    // setting state here ensures the UI reflects that PDF is being prepared.
    setState(() {
      _isLoading = true;
    });

    try {
      final pdf = pw.Document();
      final teacherInfo = await _authService.getStoredTeacher();
      final schoolProfile = await _authService.getMySchoolProfile();
      
      final schoolName = schoolProfile?['school_name']?.toString().toUpperCase() ?? teacherInfo?.schoolName?.toUpperCase() ?? 'SCHOOL ATTENDANCE REPORT';
      final schoolCode = schoolProfile?['school_code']?.toString() ?? teacherInfo?.schoolCode ?? '';
      final address = schoolProfile?['address']?.toString() ?? '';
      final city = schoolProfile?['city']?.toString() ?? '';
      final pin = schoolProfile?['pincode']?.toString() ?? '';
      final fullAddress = [address, city, pin].where((e) => e.isNotEmpty).join(', ');
      final email = schoolProfile?['official_email']?.toString() ?? '';
      final mobile = schoolProfile?['official_phone']?.toString() ?? '';

      pdf.addPage(
        pw.MultiPage(
          pageFormat: PdfPageFormat.a4,
          margin: const pw.EdgeInsets.all(32),
          header: (pw.Context context) {
            return pw.Column(
              crossAxisAlignment: pw.CrossAxisAlignment.start,
              children: [
                pw.Text(schoolName, style: pw.TextStyle(fontSize: 18, fontWeight: pw.FontWeight.bold, color: PdfColors.blue800)),
                if (fullAddress.isNotEmpty)
                  pw.Text(fullAddress, style: const pw.TextStyle(fontSize: 10, color: PdfColors.grey700)),
                if (email.isNotEmpty || mobile.isNotEmpty)
                  pw.Text([
                    if (email.isNotEmpty) 'Email: $email',
                    if (mobile.isNotEmpty) 'Mobile: $mobile'
                  ].join(' | '), style: const pw.TextStyle(fontSize: 10, color: PdfColors.grey700)),
                pw.Divider(color: PdfColors.blue300),
                pw.SizedBox(height: 10),
              ]
            );
          },
          footer: (pw.Context context) {
            return pw.Column(
              children: [
                pw.Divider(color: PdfColors.blue300),
                pw.Row(
                  mainAxisAlignment: pw.MainAxisAlignment.spaceBetween,
                  children: [
                    pw.Text('© IndicPro.com | In Collaboration with ${schoolCode.isNotEmpty ? schoolCode : schoolName} | All Rights Reserved', style: const pw.TextStyle(fontSize: 10, color: PdfColors.grey700)),
                    pw.Text('Page ${context.pageNumber} of ${context.pagesCount}', style: const pw.TextStyle(fontSize: 10, color: PdfColors.grey700)),
                  ]
                )
              ]
            );
          },
          build: (pw.Context context) {
            return [
              pw.Text('TEACHER ATTENDANCE REPORT', style: pw.TextStyle(fontSize: 16, fontWeight: pw.FontWeight.bold)),
              pw.SizedBox(height: 10),
              pw.Row(
                mainAxisAlignment: pw.MainAxisAlignment.spaceBetween,
                children: [
                  pw.Column(
                    crossAxisAlignment: pw.CrossAxisAlignment.start,
                    children: [
                      pw.Text('Teacher Name: ${teacherInfo?.name ?? 'N/A'}'),
                      pw.Text('Employee ID: ${teacherInfo?.teacherCode ?? 'N/A'}'),
                  ]
                ),
                pw.Column(
                  crossAxisAlignment: pw.CrossAxisAlignment.end,
                  children: [
                    pw.Text('From: ${_fromDate != null ? DateFormat('dd MMM yyyy').format(_fromDate!) : 'N/A'}'),
                    pw.Text('To: ${_toDate != null ? DateFormat('dd MMM yyyy').format(_toDate!) : 'N/A'}'),
                    pw.Text('Status Filter: $_selectedStatus'),
                    pw.Text('Generated: ${DateFormat('dd MMM yyyy HH:mm').format(DateTime.now())}'),
                  ]
                )
              ]
            ),
            pw.SizedBox(height: 20),
            pw.Text('SUMMARY', style: pw.TextStyle(fontSize: 14, fontWeight: pw.FontWeight.bold, color: PdfColors.blue800)),
            pw.SizedBox(height: 8),
            pw.Row(
              mainAxisAlignment: pw.MainAxisAlignment.spaceBetween,
              children: [
                pw.Text('Total Days: $_totalDays'),
                pw.Text('Present: $_present'),
                pw.Text('Absent: $_absent'),
                pw.Text('SP: $_sp'),
              ]
            ),
            pw.Row(
              mainAxisAlignment: pw.MainAxisAlignment.spaceBetween,
              children: [
                pw.Text('Late: $_late'),
                pw.Text('Early: $_early'),
                pw.Text('Missing OUT: $_missingOut'),
                pw.SizedBox(width: 50),
              ]
            ),
            pw.SizedBox(height: 20),
            pw.Text('ATTENDANCE RECORD', style: pw.TextStyle(fontSize: 14, fontWeight: pw.FontWeight.bold, color: PdfColors.blue800)),
            pw.SizedBox(height: 8),
            pw.TableHelper.fromTextArray(
              headers: ['S.No.', 'Date', 'IN Time', 'IN Status', 'OUT Time', 'OUT Status', 'Reason'],
              data: _records.asMap().entries.map((e) {
                final idx = e.key + 1;
                final r = e.value;
                return [
                  idx.toString(),
                  r.attendanceDate,
                  _fmtTime(r.inTime),
                  r.inStatus ?? '',
                  _fmtTime(r.outTime),
                  r.outStatus ?? '',
                  r.reason ?? ''
                ];
              }).toList(),
              headerStyle: pw.TextStyle(fontWeight: pw.FontWeight.bold, color: PdfColors.white),
              headerDecoration: const pw.BoxDecoration(color: PdfColors.blue800),
              cellStyle: const pw.TextStyle(fontSize: 9),
              cellAlignment: pw.Alignment.centerLeft,
            ),
          ];
        },
      )
    );

    await Printing.layoutPdf(
        onLayout: (PdfPageFormat format) async => pdf.save(),
        name: 'Attendance_Report_${DateFormat('yyyyMMdd').format(DateTime.now())}.pdf'
      );
    } finally {
      if (mounted) {
        setState(() {
          _isLoading = false;
        });
      }
    }
  }

  String _fmtTime(String? iso) {
    if (iso == null || iso.isEmpty) return '—';
    try {
      final t = DateTime.parse(iso).toLocal();
      return DateFormat('HH:mm').format(t);
    } catch (_) {
      return iso;
    }
  }
}
