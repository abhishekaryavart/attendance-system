class Teacher {
  final String id;
  final String teacherCode;
  final String name;
  final String mobile;
  final String? email;
  final String department;
  final String designation;
  final String status;
  final String role;

  Teacher({
    required this.id,
    required this.teacherCode,
    required this.name,
    required this.mobile,
    this.email,
    required this.department,
    required this.designation,
    required this.status,
    this.role = 'teacher',
  });

  factory Teacher.fromJson(Map<String, dynamic> json) {
    return Teacher(
      id: json['id']?.toString() ?? '',
      teacherCode: json['teacher_code']?.toString() ?? '',
      name: json['name']?.toString() ?? '',
      mobile: json['mobile']?.toString() ?? '',
      email: json['email']?.toString(),
      department: json['department']?.toString() ?? '',
      designation: json['designation']?.toString() ?? '',
      status: json['status']?.toString() ?? 'active',
      role: json['role']?.toString() ?? 'teacher',
    );
  }

  Map<String, dynamic> toJson() {
    return {
      'id': id,
      'teacher_code': teacherCode,
      'name': name,
      'mobile': mobile,
      'email': email,
      'department': department,
      'designation': designation,
      'status': status,
      'role': role,
    };
  }
}
