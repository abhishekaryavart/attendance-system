import 'package:flutter/material.dart';

class StatusBadge extends StatelessWidget {
  final String status;

  const StatusBadge({
    super.key,
    required this.status,
  });

  Color _getStatusColor() {
    final s = status.toUpperCase();
    switch (s) {
      case 'ON_TIME':
      case 'ON_TIME_OUT':
        return Colors.green.shade700;
      case 'EARLY_IN':
      case 'EARLY_OUT':
        return Colors.blue.shade700;
      case 'LATE_IN':
      case 'LATE_OUT':
        return Colors.orange.shade800;
      case 'ABSENT':
        return Colors.red.shade700;
      case 'MISSING_OUT':
        return Colors.purple.shade700;
      default:
        return Colors.grey.shade700;
    }
  }

  Color _getBackgroundColor() {
    final s = status.toUpperCase();
    switch (s) {
      case 'ON_TIME':
      case 'ON_TIME_OUT':
        return Colors.green.shade50;
      case 'EARLY_IN':
      case 'EARLY_OUT':
        return Colors.blue.shade50;
      case 'LATE_IN':
      case 'LATE_OUT':
        return Colors.orange.shade50;
      case 'ABSENT':
        return Colors.red.shade50;
      case 'MISSING_OUT':
        return Colors.purple.shade50;
      default:
        return Colors.grey.shade100;
    }
  }

  @override
  Widget build(BuildContext context) {
    final fgColor = _getStatusColor();
    final bgColor = _getBackgroundColor();

    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
      decoration: BoxDecoration(
        color: bgColor,
        borderRadius: BorderRadius.circular(20),
        border: Border.all(color: fgColor.withAlpha(76), width: 1),
      ),
      child: Text(
        status.replaceAll('_', ' '),
        style: TextStyle(
          color: fgColor,
          fontSize: 12,
          fontWeight: FontWeight.bold,
        ),
      ),
    );
  }
}
