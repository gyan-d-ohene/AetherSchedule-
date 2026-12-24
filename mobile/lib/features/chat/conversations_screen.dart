/// Inbox: conversation list (customer + business sides).
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../core/aether_api.dart';
import '../../core/api_client.dart';
import '../../core/models.dart';
import '../../state/auth_controller.dart';

class ConversationsScreen extends ConsumerStatefulWidget {
  const ConversationsScreen({super.key});

  @override
  ConsumerState<ConversationsScreen> createState() => _ConversationsScreenState();
}

class _ConversationsScreenState extends ConsumerState<ConversationsScreen> {
  List<Conversation> _convos = [];
  bool _loading = true;
  String? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() => _loading = true);
    try {
      final api = ref.read(aetherApiProvider);
      final items = await api.conversations();
      if (mounted) setState(() => _convos = items);
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Inbox')),
      floatingActionButton: FloatingActionButton.extended(
        heroTag: 'aether-ai',
        backgroundColor: const Color(0xFF6D5CFF),
        foregroundColor: Colors.white,
        icon: const Icon(Icons.auto_awesome),
        label: const Text('Aether AI'),
        onPressed: () => context.push('/ai'),
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator(color: Color(0xFF6D5CFF)))
          : _error != null
              ? Center(child: Text(_error!))
              : RefreshIndicator(
                  onRefresh: _load,
                  child: _convos.isEmpty
                      ? ListView(children: const [
                          SizedBox(height: 140),
                          Icon(Icons.chat_bubble_outline, size: 52, color: Color(0xFF6D5CFF)),
                          SizedBox(height: 14),
                          Center(child: Text('No conversations yet',
                              style: TextStyle(fontWeight: FontWeight.w800, fontSize: 16))),
                          SizedBox(height: 6),
                          Center(child: Text(
                              'Open a business profile and tap Chat to start talking.',
                              style: TextStyle(color: Color(0xFF94A3B8), fontSize: 13))),
                        ])
                      : ListView.separated(
                          padding: const EdgeInsets.symmetric(vertical: 6),
                          itemCount: _convos.length,
                          separatorBuilder: (_, __) => const Divider(height: 1, indent: 74),
                          itemBuilder: (_, i) {
                            final c = _convos[i];
                            return ListTile(
                              onTap: () => context.push('/chat/${c.id}'),
                              leading: CircleAvatar(
                                radius: 24,
                                backgroundColor: const Color(0xFF4F46E5),
                                child: c.org.logo.isNotEmpty
                                    ? ClipOval(
                                        child: Image.network(c.org.logo, width: 48, height: 48,
                                            fit: BoxFit.cover,
                                            errorBuilder: (_, __, ___) => Text(c.org.name.isNotEmpty
                                                ? c.org.name[0].toUpperCase()
                                                : 'A')))
                                    : Text(c.org.name.isNotEmpty
                                        ? c.org.name[0].toUpperCase()
                                        : 'A'),
                              ),
                              title: Text(c.isCustomerSide ? c.org.name : c.customerName,
                                  style: const TextStyle(fontWeight: FontWeight.w800)),
                              subtitle: Text(
                                c.lastMessagePreview.isNotEmpty
                                    ? c.lastMessagePreview
                                    : 'Say hello 👋'.replaceAll('👋', '—'),
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(color: Color(0xFF94A3B8)),
                              ),
                              trailing: c.unread > 0
                                  ? Container(
                                      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                                      decoration: BoxDecoration(
                                        color: const Color(0xFF6D5CFF),
                                        borderRadius: BorderRadius.circular(14),
                                      ),
                                      child: Text('${c.unread}',
                                          style: const TextStyle(
                                              fontSize: 11.5, fontWeight: FontWeight.w800)),
                                    )
                                  : null,
                            );
                          },
                        ),
                ),
    );
  }
}
