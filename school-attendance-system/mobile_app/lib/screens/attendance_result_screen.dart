import 'package:flutter/material.dart';
import '../utils/constants.dart';
import '../models/attendance.dart';
import '../widgets/app_button.dart';
import '../widgets/status_badge.dart';

class AttendanceResultScreen extends StatelessWidget {
  final String? message;
  final AttendanceRecord? record;

  const AttendanceResultScreen({
    super.key,
    this.message,
    this.record,
  });

  String _formatDisplayTime(String? isoTime) {
    if (isoTime == null || isoTime.isEmpty) return 'Recorded';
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
    final routeArgs = ModalRoute.of(context)?.settings.arguments;
    Map<String, dynamic> args = {};

    if (routeArgs is Map<String, dynamic>) {
      args = routeArgs;
    }

    final displayMessage = message ?? args['message']?.toString() ?? 'Attendance Recorded Successfully';
    final AttendanceRecord? attRecord = record ?? (args['record'] is AttendanceRecord ? args['record'] as AttendanceRecord : null);

    final isOut = attRecord?.outTime != null || displayMessage.toLowerCase().contains('out');
    final modeText = isOut ? 'OUT' : 'IN';
    final timeText = isOut ? _formatDisplayTime(attRecord?.outTime) : _formatDisplayTime(attRecord?.inTime);
    final statusText = isOut ? (attRecord?.outStatus ?? 'ON_TIME_OUT') : (attRecord?.inStatus ?? 'ON_TIME');
    final accentColor = isOut ? Colors.red.shade700 : Colors.green.shade700;

    return Scaffold(
      appBar: AppBar(
        title: const Text('Attendance Confirmation'),
        automaticallyImplyLeading: false,
        backgroundColor: accentColor,
      ),
      body: Center(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(24.0),
          child: Column(
            mainAxisAlignment: MainAxisAlignment.center,
            children: [
              Icon(
                Icons.check_circle_outline,
                size: 96,
                color: accentColor,
              ),
              const SizedBox(height: 20),
              Text(
                displayMessage,
                textAlign: TextAlign.center,
                style: const TextStyle(fontSize: 22, fontWeight: FontWeight.bold),
              ),
              const SizedBox(height: 12),
              StatusBadge(status: statusText),
              const SizedBox(height: 28),
              Card(
                elevation: 3,
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
                child: Padding(
                  padding: const EdgeInsets.all(20.0),
                  child: Column(
                    children: [
                      Row(
                        mainAxisAlignment: MainAxisAlignment.spaceBetween,
                        children: [
                          const Text('Attendance Mode', style: TextStyle(color: Colors.grey, fontWeight: FontWeight.bold)),
                          Text(modeText, style: TextStyle(color: accentColor, fontWeight: FontWeight.bold, fontSize: 16)),
                        ],
                      ),
                      const Divider(height: 20),
                      Row(
                        mainAxisAlignment: MainAxisAlignment.spaceBetween,
                        children: [
                          const Text('Time Recorded', style: TextStyle(color: Colors.grey, fontWeight: FontWeight.bold)),
                          Text(timeText, style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 16)),
                        ],
                      ),
                      if (attRecord?.attendanceDate != null) ...[
                        const Divider(height: 20),
                        Row(
                          mainAxisAlignment: MainAxisAlignment.spaceBetween,
                          children: [
                            const Text('Date', style: TextStyle(color: Colors.grey, fontWeight: FontWeight.bold)),
                            Text(attRecord!.attendanceDate, style: const TextStyle(fontWeight: FontWeight.w500)),
                          ],
                        ),
                      ],
                    ],
                  ),
                ),
              ),
              const SizedBox(height: 36),
              AppButton(
                text: 'Back to Dashboard',
                backgroundColor: accentColor,
                onPressed: () {
                  Navigator.pushReplacementNamed(context, AppConstants.routeDashboard);
                },
              ),
            ],
          ),
        ),
      ),
    );
  }
}
