/// Notifications screen (persisted server-side notifications).
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/aether_api.dart';
import '../../../core/api_client.dart';
import '../../../core/models.dart';

class NotificationsScreen extends ConsumerStatefulWidget {
  const NotificationsScreen({super.key});

  @override
  ConsumerState<NotificationsScreen> createState() => _NotificationsScreenState();
}

class _NotificationsScreenState extends ConsumerState<NotificationsScreen> {
  List<AppNotification> _items = [];
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() => _loading = true);
    try {
      final api = ref.read(aetherApiProvider);
      final items = await api.notifications();
      if (mounted) setState(() => _items = items);
      await api.readAllNotifications();
    } on ApiException {
      // leave the list as-is
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  IconData _icon(String kind) {
    switch (kind) {
      case 'booking':
        return Icons.event_available;
      case 'message':
        return Icons.chat_bubble;
      case 'follow':
        return Icons.favorite_border;
      case 'post':
        return Icons.video_library;
      case 'story':
        return Icons.circle;
      case 'review':
        return Icons.star_border;
      default:
        return Icons.notifications;
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Notifications')),
      body: _loading
          ? const Center(child: CircularProgressIndicator(color: Color(0xFF6D5CFF)))
          : _items.isEmpty
              ? const Center(child: Text('You are all caught up.',
                  style: TextStyle(color: Color(0xFF94A3B8))))
              : ListView.separated(
                  padding: const EdgeInsets.symmetric(vertical: 6),
                  itemCount: _items.length,
                  separatorBuilder: (_, __) => const Divider(height: 1, indent: 66),
                  itemBuilder: (_, i) {
                    final n = _items[i];
                    return ListTile(
                      leading: CircleAvatar(
                        backgroundColor: const Color(0xFF1B2438),
                        child: Icon(_icon(n.kind),
                            size: 20, color: const Color(0xFF6D5CFF)),
                      ),
                      title: Text(n.title,
                          style: TextStyle(
                              fontWeight: n.read ? FontWeight.w500 : FontWeight.w800,
                              fontSize: 13.5)),
                      subtitle: n.body.isNotEmpty
                          ? Text(n.body,
                              maxLines: 2,
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(
                                  color: Color(0xFF94A3B8), fontSize: 12.5))
                          : null,
                    );
                  },
                ),
    );
  }
}
