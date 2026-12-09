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
  final String? schoolId;
  final String? schoolCode;
  final String? schoolName;
  final String? schoolStatus;
  final bool mustChangePassword;

  Teacher({
    required this.id,
    required this.teacherCode,
    required this.name,
    required this.mobile,
    this.email,
    required this.department,
    required this.designation,
    required this.status,
    this.role = 'TEACHER',
    this.schoolId,
    this.schoolCode,
    this.schoolName,
    this.schoolStatus,
    this.mustChangePassword = false,
  });

  factory Teacher.fromJson(Map<String, dynamic> json) {
    return Teacher(
      id: json['id']?.toString() ?? '',
      teacherCode: json['teacher_code']?.toString() ?? json['username']?.toString() ?? '',
      name: json['name']?.toString() ?? json['full_name']?.toString() ?? '',
      mobile: json['mobile']?.toString() ?? '',
      email: json['email']?.toString(),
      department: json['department']?.toString() ?? '',
      designation: json['designation']?.toString() ?? '',
      status: json['status']?.toString() ?? 'active',
      role: (json['role']?.toString() ?? 'TEACHER').toUpperCase(),
      schoolId: json['school_id']?.toString(),
      schoolCode: json['school_code']?.toString(),
      schoolName: json['school_name']?.toString() ??
          (json['school'] is Map ? json['school']['name']?.toString() : null),
      schoolStatus: (json['school_status']?.toString() ??
              (json['school'] is Map ? json['school']['status']?.toString() : null) ??
              'ACTIVE')
          .toUpperCase(),
      mustChangePassword: json['must_change_password'] == true,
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
      'school_id': schoolId,
      'school_code': schoolCode,
      'school_name': schoolName,
      'school_status': schoolStatus,
      'must_change_password': mustChangePassword,
    };
  }

  bool get isRoleTeacher => role.toUpperCase() == 'TEACHER';
  bool get isRoleTeacherAdmin => role.toUpperCase() == 'TEACHER_ADMIN';
  bool get isMobileErpSupportedRole => isRoleTeacher || isRoleTeacherAdmin;
  bool get isAccountActive => status.toLowerCase() == 'active';
  bool get isSchoolActive => schoolStatus?.toUpperCase() == 'ACTIVE';
}
