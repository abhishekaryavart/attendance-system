class AttendanceRecord {
  final String? id;
  final String attendanceDate;
  final String? inTime;
  final String? outTime;
  final String? inStatus;
  final String? outStatus;
  final String? reason;

  AttendanceRecord({
    this.id,
    required this.attendanceDate,
    this.inTime,
    this.outTime,
    this.inStatus,
    this.outStatus,
    this.reason,
  });

  factory AttendanceRecord.fromJson(Map<String, dynamic> json) {
    return AttendanceRecord(
      id: json['id']?.toString(),
      attendanceDate: json['attendance_date']?.toString() ?? '',
      inTime: json['in_time']?.toString(),
      outTime: json['out_time']?.toString(),
      inStatus: json['in_status']?.toString(),
      outStatus: json['out_status']?.toString(),
      reason: json['reason']?.toString(),
    );
  }

  Map<String, dynamic> toJson() {
    return {
      'id': id,
      'attendance_date': attendanceDate,
      'in_time': inTime,
      'out_time': outTime,
      'in_status': inStatus,
      'out_status': outStatus,
      'reason': reason,
    };
  }

  bool get isCheckedIn => inTime != null;
  bool get isCheckedOut => outTime != null;
}
