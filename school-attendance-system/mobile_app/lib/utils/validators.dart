class Validators {
  static String? validateTeacherCode(String? value) {
    if (value == null || value.trim().isEmpty) {
      return 'Teacher code is required';
    }
    if (value.trim().length < 3) {
      return 'Teacher code must be at least 3 characters';
    }
    return null;
  }

  static String? validatePassword(String? value) {
    if (value == null || value.trim().isEmpty) {
      return 'Password is required';
    }
    if (value.trim().length < 6) {
      return 'Password must be at least 6 characters';
    }
    return null;
  }

  static String? validateMobile(String? value) {
    if (value == null || value.trim().isEmpty) {
      return 'Mobile number is required';
    }
    final clean = value.trim();
    if (!RegExp(r'^\d{10}$').hasMatch(clean)) {
      return 'Mobile number must be a 10-digit number';
    }
    return null;
  }
}
