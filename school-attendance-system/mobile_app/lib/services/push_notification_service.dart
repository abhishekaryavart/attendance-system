import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter_local_notifications/flutter_local_notifications.dart';
import 'package:workmanager/workmanager.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:http/http.dart' as http;
import '../utils/constants.dart';

// ─────────────────────────────────────────────────────────────────────────────
// Background task callback — runs even when app is closed.
// Must be a top-level function (not inside a class).
// ─────────────────────────────────────────────────────────────────────────────

@pragma('vm:entry-point')
void callbackDispatcher() {
  Workmanager().executeTask((taskName, inputData) async {
    if (taskName == PushNotificationService.bgTaskName) {
      await _checkAndShowNewNotifications();
    }
    return Future.value(true);
  });
}

/// Fetches new notifications from backend and shows OS notifications for new ones.
Future<void> _checkAndShowNewNotifications() async {
  try {
    final prefs = await SharedPreferences.getInstance();
    final token = prefs.getString('auth_token');
    if (token == null || token.isEmpty) return;

    final baseUrl = prefs.getString('api_base_url') ?? AppConstants.apiBaseUrl;

    // Fetch unread count first (lightweight)
    final countResp = await http.get(
      Uri.parse('$baseUrl/api/notifications/unread-count'),
      headers: {'Authorization': 'Bearer $token'},
    ).timeout(const Duration(seconds: 10));

    if (countResp.statusCode != 200) return;

    final countData = jsonDecode(countResp.body);
    final int unreadCount = countData['unread_count'] ?? 0;
    final int lastKnownCount = prefs.getInt('last_known_unread_count') ?? 0;

    if (unreadCount <= lastKnownCount) return; // Nothing new

    // New notifications exist — fetch them
    final notifResp = await http.get(
      Uri.parse('$baseUrl/api/notifications'),
      headers: {'Authorization': 'Bearer $token'},
    ).timeout(const Duration(seconds: 10));

    if (notifResp.statusCode != 200) return;

    final notifData = jsonDecode(notifResp.body);
    final List notifications = notifData['data'] ?? [];

    // Find notifications not yet shown
    final Set<String> shownIds =
        prefs.getStringList('shown_notification_ids')?.toSet() ?? {};

    final FlutterLocalNotificationsPlugin localNotifications =
        FlutterLocalNotificationsPlugin();

    // Init with minimal settings for background context
    await localNotifications.initialize(
      const InitializationSettings(
        android: AndroidInitializationSettings('@mipmap/ic_launcher'),
        iOS: DarwinInitializationSettings(),
      ),
    );

    int newShown = 0;
    for (final n in notifications) {
      final String id = n['id'] ?? '';
      final bool isRead = n['is_read'] == true || n['isRead'] == true;

      if (id.isEmpty || shownIds.contains(id) || isRead) continue;

      // Show OS notification
      await localNotifications.show(
        id.hashCode.abs() % 100000,
        n['title'] ?? 'IndicPro Notification',
        n['message'] ?? '',
        NotificationDetails(
          android: AndroidNotificationDetails(
            'indicpro_notifications',
            'IndicPro Notifications',
            channelDescription: 'School attendance system notifications',
            importance: Importance.high,
            priority: Priority.high,
            icon: '@mipmap/ic_launcher',
            styleInformation: BigTextStyleInformation(n['message'] ?? ''),
          ),
          iOS: const DarwinNotificationDetails(
            presentAlert: true,
            presentBadge: true,
            presentSound: true,
          ),
        ),
      );

      shownIds.add(id);
      newShown++;
    }

    if (newShown > 0) {
      await prefs.setStringList('shown_notification_ids', shownIds.toList());
    }
    await prefs.setInt('last_known_unread_count', unreadCount);
  } catch (e) {
    // Silently fail — background tasks must not crash
    debugPrint('Background notification check error: $e');
  }
}

// ─────────────────────────────────────────────────────────────────────────────
// PushNotificationService
// ─────────────────────────────────────────────────────────────────────────────

class PushNotificationService {
  static const String bgTaskName = 'indicpro_notification_check';
  static const String bgTaskUniqueName = 'indicpro_bg_notif';

  static final FlutterLocalNotificationsPlugin _localNotifications =
      FlutterLocalNotificationsPlugin();

  /// Call once from main() before runApp().
  static Future<void> initialize() async {
    // 1. Init flutter_local_notifications
    const initSettings = InitializationSettings(
      android: AndroidInitializationSettings('@mipmap/ic_launcher'),
      iOS: DarwinInitializationSettings(
        requestAlertPermission: true,
        requestBadgePermission: true,
        requestSoundPermission: true,
      ),
    );

    await _localNotifications.initialize(
      initSettings,
      onDidReceiveNotificationResponse: _onNotificationTap,
    );

    // 2. Create Android notification channel
    const AndroidNotificationChannel channel = AndroidNotificationChannel(
      'indicpro_notifications',
      'IndicPro Notifications',
      description: 'School attendance system notifications',
      importance: Importance.high,
    );

    await _localNotifications
        .resolvePlatformSpecificImplementation<
            AndroidFlutterLocalNotificationsPlugin>()
        ?.createNotificationChannel(channel);

    // 3. Request iOS permissions
    await _localNotifications
        .resolvePlatformSpecificImplementation<
            IOSFlutterLocalNotificationsPlugin>()
        ?.requestPermissions(alert: true, badge: true, sound: true);

    // 4. Request Android 13+ notification permission
    await _localNotifications
        .resolvePlatformSpecificImplementation<
            AndroidFlutterLocalNotificationsPlugin>()
        ?.requestNotificationsPermission();

    // 5. Init Workmanager for background tasks
    await Workmanager().initialize(
      callbackDispatcher,
      isInDebugMode: false,
    );
  }

  /// Saves the auth token so background task can use it.
  static Future<void> saveTokenForBackground(String token) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString('auth_token', token);
    await prefs.setString('api_base_url', AppConstants.apiBaseUrl);
  }

  /// Clears saved token on logout.
  static Future<void> clearTokenForBackground() async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.remove('auth_token');
    await prefs.remove('last_known_unread_count');
    // Keep shown_notification_ids so we don't re-show old ones if user logs in again
  }

  /// Starts the periodic background polling task.
  /// Call after successful login.
  static Future<void> startBackgroundPolling() async {
    // Cancel any existing task first
    await Workmanager().cancelByUniqueName(bgTaskUniqueName);

    // Register periodic task — minimum interval is 15 minutes on Android
    await Workmanager().registerPeriodicTask(
      bgTaskUniqueName,
      bgTaskName,
      frequency: const Duration(minutes: 15),
      initialDelay: const Duration(minutes: 1),
      constraints: Constraints(
        networkType: NetworkType.connected,
      ),
      existingWorkPolicy: ExistingPeriodicWorkPolicy.update // In workmanager v0.5 it was replace, but in 0.10+ update or keep is common for periodic. Wait, replace is also valid for periodic.
    );
  }

  /// Stops background polling.
  /// Call on logout.
  static Future<void> stopBackgroundPolling() async {
    await Workmanager().cancelByUniqueName(bgTaskUniqueName);
  }

  /// Shows an immediate local notification (for use when app is in foreground).
  static Future<void> showLocalNotification({
    required String id,
    required String title,
    required String body,
  }) async {
    await _localNotifications.show(
      id.hashCode.abs() % 100000,
      title,
      body,
      NotificationDetails(
        android: AndroidNotificationDetails(
          'indicpro_notifications',
          'IndicPro Notifications',
          channelDescription: 'School attendance system notifications',
          importance: Importance.high,
          priority: Priority.high,
          icon: '@mipmap/ic_launcher',
          styleInformation: BigTextStyleInformation(body),
        ),
        iOS: const DarwinNotificationDetails(
          presentAlert: true,
          presentBadge: true,
          presentSound: true,
        ),
      ),
    );
  }

  static void _onNotificationTap(NotificationResponse response) {
    // App opens to notifications screen when user taps the notification
    // Navigation is handled by the app's navigator key
    debugPrint('Notification tapped: ${response.payload}');
  }
}
