class ErpIdentity {
  final String userId;
  final String? schoolId;
  final String? schoolCode;
  final String identityType;
  final String role;
  final String userCode;
  final String fullName;
  final String sessionChannel;
  final String? deviceId;

  const ErpIdentity({
    required this.userId,
    required this.schoolId,
    this.schoolCode,
    required this.identityType,
    required this.role,
    required this.userCode,
    required this.fullName,
    this.sessionChannel = 'STANDARD',
    this.deviceId,
  });

  bool get isMobileSession => sessionChannel.toUpperCase() == 'MOBILE' && deviceId != null && deviceId!.isNotEmpty;

  factory ErpIdentity.fromJson(Map<String, dynamic> json) {
    return ErpIdentity(
      userId: json['user_id']?.toString() ?? '',
      schoolId: json['school_id']?.toString(),
      schoolCode: json['school_code']?.toString(),
      identityType: (json['identity_type']?.toString() ?? '').toUpperCase(),
      role: (json['role']?.toString() ?? '').toUpperCase(),
      userCode: json['user_code']?.toString() ?? '',
      fullName: json['full_name']?.toString() ?? '',
      sessionChannel: (json['session_channel']?.toString() ?? 'STANDARD').toUpperCase(),
      deviceId: json['device_id']?.toString(),
    );
  }

  Map<String, dynamic> toJson() => {
        'user_id': userId,
        'school_id': schoolId,
        'school_code': schoolCode,
        'identity_type': identityType,
        'role': role,
        'user_code': userCode,
        'full_name': fullName,
        'session_channel': sessionChannel,
        'device_id': deviceId,
      };
}

class ErpReadinessState {
  final bool reachable;
  final bool ready;
  final int appliedMigrations;
  final bool migration020Applied;
  final bool migration021Applied;
  final String? errorCode;
  final String? message;

  const ErpReadinessState({
    required this.reachable,
    required this.ready,
    required this.appliedMigrations,
    required this.migration020Applied,
    required this.migration021Applied,
    this.errorCode,
    this.message,
  });

  factory ErpReadinessState.unavailable([String? message]) {
    return ErpReadinessState(
      reachable: false,
      ready: false,
      appliedMigrations: 0,
      migration020Applied: false,
      migration021Applied: false,
      errorCode: 'ERP_BACKEND_UNAVAILABLE',
      message: message ?? 'ERP service unreachable.',
    );
  }

  factory ErpReadinessState.fromJson(Map<String, dynamic> json) {
    final applied = int.tryParse(json['applied_migrations']?.toString() ?? '') ?? 0;
    final status = json['status']?.toString().toLowerCase();
    final explicitReady = json['ready'] == true || status == 'ready';
    return ErpReadinessState(
      reachable: json['reachable'] != false,
      ready: explicitReady,
      appliedMigrations: applied,
      migration020Applied: explicitReady && applied >= 20,
      migration021Applied: explicitReady && applied >= 21,
      errorCode: json['error_code']?.toString(),
      message: json['message']?.toString(),
    );
  }

  Map<String, dynamic> toJson() => {
        'reachable': reachable,
        'ready': ready,
        'applied_migrations': appliedMigrations,
        'migration_020_applied': migration020Applied,
        'migration_021_applied': migration021Applied,
        'error_code': errorCode,
        'message': message,
      };
}

class ErpModuleAccess {
  final String moduleKey;
  final String subscriptionScope;
  final bool configuredEnabled;
  final bool subscriptionValid;
  final bool effectiveEnabled;
  final Map<String, dynamic> domainAvailability;
  final String? blockedReason;

  const ErpModuleAccess({
    required this.moduleKey,
    required this.subscriptionScope,
    required this.configuredEnabled,
    required this.subscriptionValid,
    required this.effectiveEnabled,
    this.domainAvailability = const {},
    this.blockedReason,
  });

  factory ErpModuleAccess.fromJson(Map<String, dynamic> json) {
    final dom = json['domain_availability'];
    return ErpModuleAccess(
      moduleKey: (json['module_key']?.toString() ?? '').toUpperCase(),
      subscriptionScope: (json['subscription_scope']?.toString() ?? 'ERP').toUpperCase(),
      configuredEnabled: json['configured_enabled'] == true,
      subscriptionValid: json['subscription_valid'] == true,
      effectiveEnabled: json['effective_enabled'] == true,
      domainAvailability: dom is Map<String, dynamic> ? dom : const {},
      blockedReason: json['blocked_reason']?.toString(),
    );
  }

  Map<String, dynamic> toJson() => {
        'module_key': moduleKey,
        'subscription_scope': subscriptionScope,
        'configured_enabled': configuredEnabled,
        'subscription_valid': subscriptionValid,
        'effective_enabled': effectiveEnabled,
        'domain_availability': domainAvailability,
        'blocked_reason': blockedReason,
      };
}

class ErpEffectiveAccess {
  final String schoolId;
  final bool erpSubscriptionValid;
  final String? erpEffectiveStatus;
  final String? gracePolicy;
  final Map<String, ErpModuleAccess> modules;

  const ErpEffectiveAccess({
    required this.schoolId,
    required this.erpSubscriptionValid,
    this.erpEffectiveStatus,
    this.gracePolicy,
    this.modules = const {},
  });

  factory ErpEffectiveAccess.fromJson(Map<String, dynamic> json) {
    final subs = json['subscriptions'];
    final erpSub = (subs is Map && subs['ERP'] is Map) ? subs['ERP'] as Map : const {};
    final rawMods = json['modules'];
    final parsedMods = <String, ErpModuleAccess>{};
    if (rawMods is Map) {
      rawMods.forEach((k, v) {
        if (v is Map<String, dynamic>) {
          parsedMods[k.toString().toUpperCase()] = ErpModuleAccess.fromJson(v);
        }
      });
    }
    return ErpEffectiveAccess(
      schoolId: json['school_id']?.toString() ?? '',
      erpSubscriptionValid: erpSub['is_valid'] == true,
      erpEffectiveStatus: erpSub['effective_status']?.toString().toUpperCase(),
      gracePolicy: erpSub['grace_policy']?.toString().toUpperCase(),
      modules: parsedMods,
    );
  }

  bool isModuleEnabled(String key) {
    final mod = modules[key.toUpperCase()];
    if (mod == null) return false;
    if (mod.subscriptionScope == 'SHARED') {
      return mod.domainAvailability['ERP'] == true;
    }
    return mod.effectiveEnabled;
  }

  Map<String, dynamic> toJson() => {
        'school_id': schoolId,
        'subscriptions': {
          'ERP': {
            'is_valid': erpSubscriptionValid,
            'effective_status': erpEffectiveStatus,
            'grace_policy': gracePolicy,
          },
        },
        'modules': modules.map((k, v) => MapEntry(k, v.toJson())),
      };
}

class MobileDeviceState {
  final String? schoolId;
  final String? staffId;
  final String? deviceId;
  final String? deviceLabel;
  final String status; // UNREGISTERED, PENDING, APPROVED, REVOKED
  final bool hasClaimToken;
  final String? claimExpiresAt;
  final bool hasCredential;
  final bool migration021Ready;
  final String? statusMessage;

  const MobileDeviceState({
    this.schoolId,
    this.staffId,
    this.deviceId,
    this.deviceLabel,
    this.status = 'UNREGISTERED',
    this.hasClaimToken = false,
    this.claimExpiresAt,
    this.hasCredential = false,
    this.migration021Ready = false,
    this.statusMessage,
  });

  bool get isApprovedAndClaimed =>
      migration021Ready &&
      deviceId != null &&
      deviceId!.isNotEmpty &&
      status == 'APPROVED' &&
      hasCredential;

  bool get isPendingApproval =>
      deviceId != null && deviceId!.isNotEmpty && status == 'PENDING' && hasClaimToken;

  bool get isClaimExpired {
    if (claimExpiresAt == null || claimExpiresAt!.isEmpty) return false;
    final dt = DateTime.tryParse(claimExpiresAt!);
    if (dt == null) return false;
    return DateTime.now().toUtc().isAfter(dt.toUtc());
  }
}

class ErpMobileNavigation {
  final bool showStaffAttendance;
  final bool erpConnected;
  final bool erpUnavailableFallback;
  final bool attendanceOnlySchool;
  final bool showStudentAttendanceModule;
  final bool studentAttendanceWriteUnlocked;
  final bool showSchoolNoticesModule;
  final bool migration021Applied;
  final bool mobileChannelActive;
  final String statusSummary;

  const ErpMobileNavigation({
    this.showStaffAttendance = true,
    this.erpConnected = false,
    this.erpUnavailableFallback = false,
    this.attendanceOnlySchool = true,
    this.showStudentAttendanceModule = false,
    this.studentAttendanceWriteUnlocked = false,
    this.showSchoolNoticesModule = false,
    this.migration021Applied = false,
    this.mobileChannelActive = false,
    this.statusSummary = 'Attendance-only mode',
  });
}

class AttendanceClassOption {
  final String classId;
  final String classCode;
  final String className;
  final String? sectionId;
  final String? sectionName;
  final String? academicYearId;
  final String? academicYearCode;

  const AttendanceClassOption({
    required this.classId,
    required this.classCode,
    required this.className,
    this.sectionId,
    this.sectionName,
    this.academicYearId,
    this.academicYearCode,
  });

  String get displayLabel =>
      sectionName != null && sectionName!.isNotEmpty ? '$className — $sectionName' : className;

  factory AttendanceClassOption.fromJson(Map<String, dynamic> json) {
    return AttendanceClassOption(
      classId: json['class_id']?.toString() ?? json['id']?.toString() ?? '',
      classCode: json['class_code']?.toString() ?? '',
      className: json['class_name']?.toString() ?? json['name']?.toString() ?? 'Class',
      sectionId: json['section_id']?.toString(),
      sectionName: json['section_name']?.toString(),
      academicYearId: json['academic_year_id']?.toString(),
      academicYearCode: json['academic_year_code']?.toString(),
    );
  }
}

class StudentRosterEntry {
  final String studentId;
  final String studentCode;
  final String admissionNo;
  final String fullName;
  final String? rollNo;
  final String? photoFileId;
  final String? photoDownloadUrl;
  final String? attendanceId;
  final String? existingStatus; // PRESENT, ABSENT, LEAVE, or null if unmarked
  final String? existingRemarks;

  const StudentRosterEntry({
    required this.studentId,
    required this.studentCode,
    required this.admissionNo,
    required this.fullName,
    this.rollNo,
    this.photoFileId,
    this.photoDownloadUrl,
    this.existingStatus,
    this.attendanceId,
    this.existingRemarks,
  });

  bool get isMarked => existingStatus != null && existingStatus!.isNotEmpty;

  factory StudentRosterEntry.fromJson(Map<String, dynamic> json) {
    final rawStatus = (json['status'] ?? json['attendance_status'])?.toString().toUpperCase();
    return StudentRosterEntry(
      studentId: json['student_id']?.toString() ?? json['id']?.toString() ?? '',
      studentCode: json['student_code']?.toString() ?? '',
      admissionNo: json['admission_no']?.toString() ?? '',
      fullName: json['full_name']?.toString() ?? json['student_name']?.toString() ?? '',
      rollNo: json['roll_no']?.toString(),
      photoFileId: json['photo_file_id']?.toString(),
      photoDownloadUrl: json['photo_download_url']?.toString(),
      attendanceId: json['attendance_id']?.toString(),
      existingStatus: (rawStatus == 'PRESENT' || rawStatus == 'ABSENT' || rawStatus == 'LEAVE')
          ? rawStatus
          : null,
      existingRemarks: json['remarks']?.toString(),
    );
  }
}

class StudentAttendanceSheet {
  final String academicYearId;
  final String academicYearCode;
  final String classId;
  final String? sectionId;
  final String attendanceDate;
  final String schoolLocalToday;
  final List<StudentRosterEntry> students;

  const StudentAttendanceSheet({
    required this.academicYearId,
    required this.academicYearCode,
    required this.classId,
    this.sectionId,
    required this.attendanceDate,
    required this.schoolLocalToday,
    required this.students,
  });

  bool get isCurrentLocalDate => attendanceDate == schoolLocalToday;

  factory StudentAttendanceSheet.fromJson(Map<String, dynamic> json) {
    final rawList = (json['students'] as List?) ?? const [];
    return StudentAttendanceSheet(
      academicYearId: json['academic_year_id']?.toString() ?? '',
      academicYearCode: json['academic_year_code']?.toString() ?? '',
      classId: json['class_id']?.toString() ?? '',
      sectionId: json['section_id']?.toString(),
      attendanceDate: json['attendance_date']?.toString() ?? '',
      schoolLocalToday: json['school_local_today']?.toString() ?? '',
      students: rawList
          .whereType<Map<String, dynamic>>()
          .map(StudentRosterEntry.fromJson)
          .toList(),
    );
  }
}

class ErpNotice {
  final String id;
  final String title;
  final String body;
  final String category;
  final String audienceScope;
  final String state;
  final String? className;
  final String? sectionName;
  final String? publishedAt;
  final String? createdByName;

  const ErpNotice({
    required this.id,
    required this.title,
    required this.body,
    required this.category,
    required this.audienceScope,
    required this.state,
    this.className,
    this.sectionName,
    this.publishedAt,
    this.createdByName,
  });

  factory ErpNotice.fromJson(Map<String, dynamic> json) {
    return ErpNotice(
      id: json['id']?.toString() ?? '',
      title: json['title']?.toString().trim().isNotEmpty == true
          ? json['title'].toString().trim()
          : 'School Notice',
      body: json['body']?.toString() ?? '',
      category: (json['category']?.toString() ?? 'GENERAL').toUpperCase(),
      audienceScope:
          (json['audience_scope'] ?? json['recipient_scope'] ?? 'SCHOOL_WIDE').toString().toUpperCase(),
      state: (json['state'] ?? json['status'] ?? 'PUBLISHED').toString().toUpperCase(),
      className: json['class_name']?.toString(),
      sectionName: json['section_name']?.toString(),
      publishedAt: json['published_at']?.toString() ?? json['created_at']?.toString(),
      createdByName: json['created_by_name']?.toString(),
    );
  }
}
