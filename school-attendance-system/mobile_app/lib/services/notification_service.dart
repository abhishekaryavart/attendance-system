import 'dart:convert';
import 'package:http/http.dart' as http;
import 'auth_service.dart';
import '../utils/constants.dart';

class NotificationModel {
  final String id;
  final String title;
  final String message;
  final String priority;
  final bool isRead;
  final DateTime createdAt;

  NotificationModel({
    required this.id,
    required this.title,
    required this.message,
    required this.priority,
    required this.isRead,
    required this.createdAt,
  });

  factory NotificationModel.fromJson(Map<String, dynamic> json) {
    return NotificationModel(
      id: json['id'] ?? '',
      title: json['title'] ?? '',
      message: json['message'] ?? '',
      priority: json['priority'] ?? 'Normal',
      isRead: json['is_read'] == true || json['isRead'] == true,
      createdAt: json['created_at'] != null 
          ? DateTime.parse(json['created_at']) 
          : DateTime.now(),
    );
  }
}

class NotificationService {
  final AuthService _authService;

  NotificationService({AuthService? authService}) 
      : _authService = authService ?? AuthService();

  Future<List<NotificationModel>> getNotifications() async {
    final token = await _authService.getToken();
    if (token == null) return [];

    try {
      final response = await http.get(
        Uri.parse('${AppConstants.apiBaseUrl}${AppConstants.apiEndpointNotifications}'),
        headers: {
          'Content-Type': 'application/json',
          'Authorization': 'Bearer $token',
        },
      ).timeout(const Duration(seconds: 15));

      if (response.statusCode == 200) {
        final data = jsonDecode(response.body);
        if (data != null && data['data'] != null) {
          final List list = data['data'];
          return list.map((m) => NotificationModel.fromJson(m)).toList();
        }
      }
    } catch (e) {
      print('Fetch notifications error: $e');
    }
    return [];
  }

  Future<int> getUnreadCount() async {
    final token = await _authService.getToken();
    if (token == null) return 0;

    try {
      final response = await http.get(
        Uri.parse('${AppConstants.apiBaseUrl}/notifications/unread-count'),
        headers: {
          'Content-Type': 'application/json',
          'Authorization': 'Bearer $token',
        },
      ).timeout(const Duration(seconds: 15));

      if (response.statusCode == 200) {
        final data = jsonDecode(response.body);
        return data['unread_count'] ?? 0;
      }
    } catch (e) {
      print('Unread count error: $e');
    }
    return 0;
  }

  Future<bool> markAsRead(String id) async {
    final token = await _authService.getToken();
    if (token == null) return false;

    try {
      final response = await http.post(
        Uri.parse('${AppConstants.apiBaseUrl}/notifications/$id/read'),
        headers: {
          'Content-Type': 'application/json',
          'Authorization': 'Bearer $token',
        },
      ).timeout(const Duration(seconds: 10));

      return response.statusCode == 200;
    } catch (e) {
      print('Mark read error: $e');
      return false;
    }
  }

  Future<bool> markAllAsRead() async {
    final token = await _authService.getToken();
    if (token == null) return false;

    try {
      final response = await http.post(
        Uri.parse('${AppConstants.apiBaseUrl}/notifications/mark-all-read'),
        headers: {
          'Content-Type': 'application/json',
          'Authorization': 'Bearer $token',
        },
      ).timeout(const Duration(seconds: 10));

      return response.statusCode == 200;
    } catch (e) {
      print('Mark all read error: $e');
      return false;
    }
  }
}
