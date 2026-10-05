import 'package:flutter/material.dart';
import '../services/notification_service.dart';

class NotificationsScreen extends StatefulWidget {
  const NotificationsScreen({super.key});

  @override
  State<NotificationsScreen> createState() => _NotificationsScreenState();
}

class _NotificationsScreenState extends State<NotificationsScreen> {
  final NotificationService _service = NotificationService();
  List<NotificationModel> _notifications = [];
  bool _isLoading = true;

  @override
  void initState() {
    super.initState();
    _loadNotifications();
  }

  Future<void> _loadNotifications() async {
    setState(() => _isLoading = true);
    final list = await _service.getNotifications();
    if (mounted) {
      setState(() {
        _notifications = list;
        _isLoading = false;
      });
    }
  }

  void _markAsRead(NotificationModel notif, int index) async {
    if (notif.isRead) return;

    setState(() {
      _notifications[index] = NotificationModel(
        id: notif.id,
        title: notif.title,
        message: notif.message,
        priority: notif.priority,
        isRead: true,
        createdAt: notif.createdAt,
      );
    });

    await _service.markAsRead(notif.id);
  }

  Future<void> _markAllAsRead() async {
    setState(() => _isLoading = true);
    await _service.markAllAsRead();
    await _loadNotifications();
  }

  void _showNotificationContent(NotificationModel notif, int index) {
    _markAsRead(notif, index);
    
    showDialog(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(notif.title),
        content: SingleChildScrollView(
          child: Text(notif.message),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx),
            child: const Text('Close'),
          ),
        ],
      ),
    );
  }

  Widget _buildCard(NotificationModel notif, int index) {
    Color priorityColor = Colors.grey;
    if (notif.priority.toUpperCase() == 'IMPORTANT') {
      priorityColor = Colors.orange;
    } else if (notif.priority.toUpperCase() == 'URGENT') {
      priorityColor = Colors.red;
    }

    return Card(
      color: notif.isRead ? Colors.white : Colors.green.shade50,
      margin: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(12),
        side: notif.isRead 
            ? BorderSide.none 
            : BorderSide(color: Colors.green.shade200, width: 2),
      ),
      child: ListTile(
        contentPadding: const EdgeInsets.all(16),
        title: Row(
          children: [
            Expanded(
              child: Text(
                notif.title,
                style: TextStyle(
                  fontWeight: notif.isRead ? FontWeight.normal : FontWeight.bold,
                ),
              ),
            ),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
              decoration: BoxDecoration(
                color: priorityColor.withOpacity(0.1),
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: priorityColor),
              ),
              child: Text(
                notif.priority,
                style: TextStyle(
                  color: priorityColor,
                  fontSize: 12,
                  fontWeight: FontWeight.bold,
                ),
              ),
            ),
          ],
        ),
        subtitle: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const SizedBox(height: 8),
            Text(
              notif.message,
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
            ),
            const SizedBox(height: 8),
            Text(
              '${notif.createdAt.day}/${notif.createdAt.month}/${notif.createdAt.year}',
              style: const TextStyle(fontSize: 12, color: Colors.grey),
            ),
          ],
        ),
        onTap: () => _showNotificationContent(notif, index),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Notifications'),
        actions: [
          IconButton(
            icon: const Icon(Icons.done_all),
            tooltip: 'Mark all as read',
            onPressed: _markAllAsRead,
          ),
        ],
      ),
      body: _isLoading
          ? const Center(child: CircularProgressIndicator())
          : _notifications.isEmpty
              ? const Center(child: Text("You're all caught up."))
              : RefreshIndicator(
                  onRefresh: _loadNotifications,
                  child: ListView.builder(
                    padding: const EdgeInsets.symmetric(vertical: 16),
                    itemCount: _notifications.length,
                    itemBuilder: (context, index) {
                      return _buildCard(_notifications[index], index);
                    },
                  ),
                ),
    );
  }
}
