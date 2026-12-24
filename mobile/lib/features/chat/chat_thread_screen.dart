/// Chat thread: text messages + booking cards, with read receipts.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../core/aether_api.dart';
import '../../core/api_client.dart';
import '../../core/models.dart';

class ChatThreadScreen extends ConsumerStatefulWidget {
  final String conversationId;

  const ChatThreadScreen({super.key, required this.conversationId});

  @override
  ConsumerState<ChatThreadScreen> createState() => _ChatThreadScreenState();
}

class _ChatThreadScreenState extends ConsumerState<ChatThreadScreen> {
  List<ChatMessage> _messages = [];
  Conversation? _conversation;
  final _input = TextEditingController();
  final _scroll = ScrollController();
  bool _loading = true;
  bool _sending = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final api = ref.read(aetherApiProvider);
      final convos = await api.conversations();
      final conv = convos.where((c) => c.id == widget.conversationId).firstOrNull;
      final msgs = await api.messages(widget.conversationId);
      if (mounted) {
        setState(() {
          _conversation = conv;
          _messages = msgs;
          _loading = false;
        });
      }
      await api.markRead(widget.conversationId);
      _scrollToBottom();
    } on ApiException catch (e) {
      if (mounted) {
        setState(() => _loading = false);
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
      }
    }
  }

  void _scrollToBottom() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_scroll.hasClients) {
        _scroll.jumpTo(_scroll.position.maxScrollExtent);
      }
    });
  }

  Future<void> _send([String kind = 'text', Map<String, dynamic>? payload]) async {
    final text = _input.text.trim();
    if (kind == 'text' && text.isEmpty) return;
    setState(() => _sending = true);
    try {
      final api = ref.read(aetherApiProvider);
      final msg = await api.sendMessage(widget.conversationId,
          kind: kind, text: kind == 'text' ? text : '', payload: payload);
      setState(() {
        _messages.add(msg);
        _input.clear();
      });
      _scrollToBottom();
    } on ApiException catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
      }
    } finally {
      if (mounted) setState(() => _sending = false);
    }
  }

  /// Attach the user's latest booking with this business as a card.
  Future<void> _attachBooking() async {
    final slug = _conversation?.org.slug;
    if (slug == null) return;
    try {
      final api = ref.read(aetherApiProvider);
      final bookings = await api.myBookings(scope: 'upcoming');
      final match = bookings.where((b) => b.orgSlug == slug).firstOrNull;
      if (match == null) {
        if (mounted) {
          ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
              content: Text('No upcoming booking with this business yet.')));
        }
        return;
      }
      await _send('booking_card', {
        'booking_id': match.id,
        'event_type': match.eventTypeName,
        'start': match.start,
        'org_slug': match.orgSlug,
      });
    } on ApiException catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
      }
    }
  }

  @override
  void dispose() {
    _input.dispose();
    _scroll.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final title = _conversation == null
        ? 'Chat'
        : (_conversation!.isCustomerSide
            ? _conversation!.org.name
            : _conversation!.customerName);
    final orgSlug = _conversation?.org.slug;

    return Scaffold(
      appBar: AppBar(
        title: Row(children: [
          if (_conversation != null && _conversation!.isCustomerSide)
            GestureDetector(
              onTap: () => orgSlug != null ? context.push('/business/$orgSlug') : null,
              child: Row(children: [
                Text(title),
                const SizedBox(width: 6),
                if (_conversation!.org.verified)
                  const Icon(Icons.verified, size: 15, color: Color(0xFF25F4EE)),
              ]),
            )
          else
            Text(title),
        ]),
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator(color: Color(0xFF6D5CFF)))
          : Column(children: [
              Expanded(
                child: ListView.builder(
                  controller: _scroll,
                  padding: const EdgeInsets.all(14),
                  itemCount: _messages.length,
                  itemBuilder: (_, i) {
                    final m = _messages[i];
                    final mine = !m.fromBusiness;
                    return Align(
                      alignment: mine ? Alignment.centerRight : Alignment.centerLeft,
                      child: Container(
                        constraints: BoxConstraints(
                            maxWidth: MediaQuery.of(context).size.width * .76),
                        margin: const EdgeInsets.symmetric(vertical: 5),
                        padding: const EdgeInsets.all(12),
                        decoration: BoxDecoration(
                          color: mine ? const Color(0xFF6D5CFF) : const Color(0xFF1B2438),
                          borderRadius: BorderRadius.only(
                            topLeft: const Radius.circular(16),
                            topRight: const Radius.circular(16),
                            bottomLeft: Radius.circular(mine ? 16 : 4),
                            bottomRight: Radius.circular(mine ? 4 : 16),
                          ),
                        ),
                        child: m.kind == 'booking_card'
                            ? _BookingCardInline(m: m)
                            : Text(m.text, style: const TextStyle(height: 1.4)),
                      ),
                    );
                  },
                ),
              ),
              SafeArea(
                child: Padding(
                  padding: const EdgeInsets.fromLTRB(12, 4, 12, 10),
                  child: Row(children: [
                    IconButton(
                      tooltip: 'Attach booking',
                      onPressed: _attachBooking,
                      icon: const Icon(Icons.confirmation_number_outlined,
                          color: Color(0xFF25F4EE)),
                    ),
                    Expanded(
                      child: TextField(
                        controller: _input,
                        textInputAction: TextInputAction.send,
                        onSubmitted: (_) => _send(),
                        decoration: const InputDecoration(hintText: 'Message…'),
                      ),
                    ),
                    const SizedBox(width: 8),
                    IconButton.filled(
                      onPressed: _sending ? null : () => _send(),
                      icon: _sending
                          ? const SizedBox(width: 16, height: 16,
                              child: CircularProgressIndicator(strokeWidth: 2))
                          : const Icon(Icons.send_rounded),
                    ),
                  ]),
                ),
              ),
            ]),
    );
  }
}

class _BookingCardInline extends StatelessWidget {
  final ChatMessage m;

  const _BookingCardInline({required this.m});

  @override
  Widget build(BuildContext context) {
    final payload = m.payload;
    final eventType = payload['event_type'] ?? 'Booking';
    final start = payload['start'] ?? '';
    final slug = payload['org_slug'];
    final dt = DateTime.tryParse(start)?.toLocal();
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Row(children: [
        Icon(m.fromBusiness ? Icons.event_busy : Icons.event_available, size: 16),
        const SizedBox(width: 6),
        const Text('Booking', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 12.5)),
      ]),
      const SizedBox(height: 6),
      Text('$eventType', style: const TextStyle(fontWeight: FontWeight.w700)),
      if (dt != null)
        Text('${dt.day}/${dt.month}/${dt.year} · ${dt.hour}:${dt.minute.toString().padLeft(2, '0')}',
            style: const TextStyle(fontSize: 12.5)),
      if (slug != null && !m.fromBusiness)
        TextButton(
          style: TextButton.styleFrom(
              padding: EdgeInsets.zero, minimumSize: const Size(0, 32)),
          onPressed: () => context.push('/business/$slug'),
          child: const Text('View business'),
        ),
    ]);
  }
}
