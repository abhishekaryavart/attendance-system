import 'dart:async';

class QrService {
  /// Foundation service for QR token validation and pre-processing
  bool isValidTokenFormat(String? token) {
    if (token == null) return false;
    final clean = token.trim();
    return clean.isNotEmpty && clean.length <= 500;
  }
}
