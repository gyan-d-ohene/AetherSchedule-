/// Aether — the platform's own AI, in the app.
///
/// Immersive chat screen for the local open-weight assistant:
///  * springy message transitions (slide + fade + scale),
///  * bouncing-dot typing indicator,
///  * suggested prompt chips,
///  * conversation history sheet (open / delete / clear all),
///  * memory sheet: see exactly what Aether remembers, forget one memory or
///    everything — deep memory lives in the platform DB, user-owned.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:url_launcher/url_launcher.dart';

import '../../core/ai_api.dart';
import '../../core/api_client.dart';
import '../../core/theme.dart';

class AiChatScreen extends ConsumerStatefulWidget {
  const AiChatScreen({super.key});

  @override
  ConsumerState<AiChatScreen> createState() => _AiChatScreenState();
}

class _Bubble {
  final String role; // user | assistant
  final String text;
  final bool pending;

  const _Bubble({required this.role, required this.text, this.pending = false});
}

class _AiChatScreenState extends ConsumerState<AiChatScreen>
    with SingleTickerProviderStateMixin {
  final TextEditingController _input = TextEditingController();
  final ScrollController _scroll = ScrollController();
  final List<_Bubble> _bubbles = [];
  String? _conversationId;
  bool _sending = false;
  AiStatus? _status;
  late final AnimationController _dots = AnimationController(
      vsync: this, duration: const Duration(milliseconds: 1100))
    ..repeat();

  static const _suggestions = [
    ('Find a beauty salon near me', Icons.storefront_outlined),
    ('Book a service this week', Icons.event_available_outlined),
    ('What do you remember about me?', Icons.psychology_outlined),
    ('What can you help me with?', Icons.auto_awesome_outlined),
  ];

  @override
  void initState() {
    super.initState();
    _loadStatus();
  }

  @override
  void dispose() {
    _dots.dispose();
    _input.dispose();
    _scroll.dispose();
    super.dispose();
  }

  Future<void> _loadStatus() async {
    try {
      final s = await ref.read(aetherAiApiProvider).status();
      if (mounted) setState(() => _status = s);
    } on ApiException {
      // status chip simply stays hidden
    }
  }

  void _scrollToBottom() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted || !_scroll.hasClients) return;
      _scroll.animateTo(
        _scroll.position.maxScrollExtent + 120,
        duration: const Duration(milliseconds: 350),
        curve: Curves.easeOutCubic,
      );
    });
  }

  Future<void> _send(String text) async {
    final message = text.trim();
    if (message.isEmpty || _sending) return;
    setState(() {
      _bubbles.add(_Bubble(role: 'user', text: message));
      _bubbles.add(const _Bubble(role: 'assistant', text: '', pending: true));
      _sending = true;
      _input.clear();
    });
    FocusScope.of(context).unfocus();
    _scrollToBottom();
    try {
      final turn = await ref
          .read(aetherAiApiProvider)
          .chat(message, conversationId: _conversationId);
      if (!mounted) return;
      setState(() {
        _conversationId = turn.conversationId;
        _bubbles[_bubbles.length - 1] =
            _Bubble(role: 'assistant', text: turn.reply);
        _sending = false;
      });
      _scrollToBottom();
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _bubbles[_bubbles.length - 1] = _Bubble(
            role: 'assistant',
            text: e.status == 503
                ? 'The local AI model is waking up. Please try again in a moment.'
                : 'Something went wrong: ${e.message}');
        _sending = false;
      });
      _scrollToBottom();
    }
  }

  Future<void> _openHistory() async {
    final api = ref.read(aetherAiApiProvider);
    showModalBottomSheet<void>(
      context: context,
      backgroundColor: AetherColors.surface,
      isScrollControlled: true,
      shape: const RoundedRectangleBorder(
          borderRadius: BorderRadius.vertical(top: Radius.circular(22))),
      builder: (_) => _HistorySheet(api: api, onOpen: _loadThread),
    );
  }

  Future<void> _loadThread(AiConversationItem item) async {
    Navigator.of(context).pop();
    final api = ref.read(aetherAiApiProvider);
    try {
      final messages = await api.thread(item.id);
      if (!mounted) return;
      setState(() {
        _conversationId = item.id;
        _bubbles
          ..clear()
          ..addAll(messages.map((m) => _Bubble(role: m.role, text: m.content)));
      });
      _scrollToBottom();
    } on ApiException catch (e) {
      _toast(e.message);
    }
  }

  Future<void> _deleteConversation() async {
    if (_conversationId == null) return;
    final api = ref.read(aetherAiApiProvider);
    try {
      await api.deleteConversation(_conversationId!);
      if (!mounted) return;
      setState(() {
        _conversationId = null;
        _bubbles.clear();
      });
      _toast('Conversation deleted');
    } on ApiException catch (e) {
      _toast(e.message);
    }
  }

  Future<void> _clearAllHistory() async {
    final api = ref.read(aetherAiApiProvider);
    final confirmed = await _confirm('Delete all AI chat history?',
        'Every conversation with Aether will be permanently removed.');
    if (!confirmed) return;
    try {
      final removed = await api.deleteAllHistory();
      if (!mounted) return;
      setState(() {
        _conversationId = null;
        _bubbles.clear();
      });
      _toast('$removed conversation(s) deleted');
    } on ApiException catch (e) {
      _toast(e.message);
    }
  }

  Future<void> _openMemories() async {
    final api = ref.read(aetherAiApiProvider);
    showModalBottomSheet<void>(
      context: context,
      backgroundColor: AetherColors.surface,
      isScrollControlled: true,
      shape: const RoundedRectangleBorder(
          borderRadius: BorderRadius.vertical(top: Radius.circular(22))),
      builder: (_) => _MemorySheet(api: api),
    );
  }

  Future<bool> _confirm(String title, String body) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: AetherColors.surfaceAlt,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(18)),
        title: Text(title,
            style: const TextStyle(color: AetherColors.textPrimary)),
        content: Text(body,
            style: const TextStyle(color: AetherColors.textSecondary)),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('Cancel')),
          FilledButton(
              style: FilledButton.styleFrom(backgroundColor: AetherColors.pink),
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('Delete')),
        ],
      ),
    );
    return ok ?? false;
  }

  void _toast(String message) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(message), behavior: SnackBarBehavior.floating));
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: AetherColors.bg,
      appBar: AppBar(
        backgroundColor: AetherColors.bg,
        surfaceTintColor: Colors.transparent,
        title: Row(children: [
          const _AiAvatar(radius: 16),
          const SizedBox(width: 10),
          Flexible(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                const Text('Aether',
                    style: TextStyle(
                        color: AetherColors.textPrimary,
                        fontWeight: FontWeight.w700,
                        fontSize: 16)),
                Text(
                  _status == null
                      ? 'your private AI'
                      : _status!.online
                          ? 'local model · ${_status!.model.split(':').first}'
                          : 'model offline',
                  style: const TextStyle(
                      color: AetherColors.textSecondary, fontSize: 11),
                  overflow: TextOverflow.ellipsis,
                ),
              ],
            ),
          ),
        ]),
        actions: [
          IconButton(
              tooltip: 'History',
              onPressed: _openHistory,
              icon: const Icon(Icons.history_rounded,
                  color: AetherColors.textSecondary)),
          IconButton(
              tooltip: 'Memory',
              onPressed: _openMemories,
              icon: const Icon(Icons.psychology_alt_outlined,
                  color: AetherColors.textSecondary)),
          PopupMenuButton<String>(
            icon: const Icon(Icons.more_vert_rounded,
                color: AetherColors.textSecondary),
            color: AetherColors.surfaceAlt,
            onSelected: (value) {
              if (value == 'new') {
                setState(() {
                  _conversationId = null;
                  _bubbles.clear();
                });
              } else if (value == 'delete') {
                _deleteConversation();
              } else if (value == 'clear') {
                _clearAllHistory();
              }
            },
            itemBuilder: (_) => const [
              PopupMenuItem(value: 'new', child: Text('New chat')),
              PopupMenuItem(
                  value: 'delete', child: Text('Delete this conversation')),
              PopupMenuItem(value: 'clear', child: Text('Delete all history')),
            ],
          ),
        ],
      ),
      body: SafeArea(
        child: Column(children: [
          _UsageBanner(status: _status),
          Expanded(
            child: _bubbles.isEmpty
                ? _EmptyState(onTap: _send)
                : ListView.builder(
                    controller: _scroll,
                    padding: const EdgeInsets.symmetric(
                        horizontal: 14, vertical: 12),
                    itemCount: _bubbles.length,
                    itemBuilder: (context, i) {
                      final b = _bubbles[i];
                      return _MessageBubble(
                          key: ValueKey('bubble-$i-${b.text.hashCode}'),
                          bubble: b,
                          dots: _dots);
                    },
                  ),
          ),
          _Composer(
            controller: _input,
            sending: _sending,
            onSend: () => _send(_input.text),
          ),
        ]),
      ),
    );
  }
}

// --------------------------------------------------------------------------------------
// avatar + empty state
// --------------------------------------------------------------------------------------

class _AiAvatar extends StatelessWidget {
  final double radius;
  const _AiAvatar({required this.radius});

  @override
  Widget build(BuildContext context) {
    return Container(
      width: radius * 2,
      height: radius * 2,
      decoration: BoxDecoration(
        shape: BoxShape.circle,
        gradient: const LinearGradient(
            colors: [AetherColors.accent, AetherColors.teal],
            begin: Alignment.topLeft,
            end: Alignment.bottomRight),
        boxShadow: [
          BoxShadow(
              color: AetherColors.accent.withOpacity(.45), blurRadius: 14),
        ],
      ),
      child: Icon(Icons.auto_awesome, size: radius, color: Colors.white),
    );
  }
}

class _EmptyState extends StatelessWidget {
  final ValueChanged<String> onTap;
  const _EmptyState({required this.onTap});

  @override
  Widget build(BuildContext context) {
    return Center(
      child: SingleChildScrollView(
        padding: const EdgeInsets.all(24),
        child: TweenAnimationBuilder<double>(
          tween: Tween(begin: 0, end: 1),
          duration: const Duration(milliseconds: 450),
          curve: Curves.easeOutCubic,
          builder: (context, t, child) => Opacity(
            opacity: t,
            child: Transform.translate(
                offset: Offset(0, 24 * (1 - t)), child: child),
          ),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            const _AiAvatar(radius: 34),
            const SizedBox(height: 16),
            const Text('Hey, I am Aether',
                style: TextStyle(
                    color: AetherColors.textPrimary,
                    fontSize: 22,
                    fontWeight: FontWeight.w800)),
            const SizedBox(height: 8),
            const Text(
              'Your private booking AI, running on the platform\'s own model.\n'
              'I remember what matters to you, I know every business here,\n'
              'and I can book appointments for you — just ask.',
              textAlign: TextAlign.center,
              style: TextStyle(
                  color: AetherColors.textSecondary, height: 1.5),
            ),
            const SizedBox(height: 22),
            ..._AiChatScreenState._suggestions.map((pair) => Padding(
                  padding: const EdgeInsets.only(bottom: 10),
                  child: _SuggestionChip(
                      label: pair.$1,
                      icon: pair.$2,
                      onTap: () => onTap(pair.$1)),
                )),
          ]),
        ),
      ),
    );
  }
}

class _SuggestionChip extends StatelessWidget {
  final String label;
  final IconData icon;
  final VoidCallback onTap;
  const _SuggestionChip(
      {required this.label, required this.icon, required this.onTap});

  @override
  Widget build(BuildContext context) {
    return Material(
      color: AetherColors.surface,
      borderRadius: BorderRadius.circular(14),
      child: InkWell(
        borderRadius: BorderRadius.circular(14),
        onTap: onTap,
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 11),
          decoration: BoxDecoration(
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: AetherColors.border)),
          child: Row(mainAxisSize: MainAxisSize.min, children: [
            Icon(icon, size: 16, color: AetherColors.teal),
            const SizedBox(width: 8),
            Text(label, style: const TextStyle(color: AetherColors.textPrimary)),
          ]),
        ),
      ),
    );
  }
}

// --------------------------------------------------------------------------------------
// bubbles + typing dots
// --------------------------------------------------------------------------------------

class _MessageBubble extends StatelessWidget {
  final _Bubble bubble;
  final AnimationController dots;
  const _MessageBubble({super.key, required this.bubble, required this.dots});

  @override
  Widget build(BuildContext context) {
    final isUser = bubble.role == 'user';
    return TweenAnimationBuilder<double>(
      tween: Tween(begin: 0, end: 1),
      duration: const Duration(milliseconds: 320),
      curve: Curves.easeOutCubic,
      builder: (context, t, child) => Opacity(
        opacity: t < 0 ? 0 : (t > 1 ? 1 : t),
        child: Transform.translate(
          offset: Offset(isUser ? 24 * (1 - t) : -24 * (1 - t), 0),
          child: Transform.scale(
            scale: .92 + .08 * t,
            alignment:
                isUser ? Alignment.centerRight : Alignment.centerLeft,
            child: child,
          ),
        ),
      ),
      child: Align(
        alignment: isUser ? Alignment.centerRight : Alignment.centerLeft,
        child: Container(
          margin: const EdgeInsets.symmetric(vertical: 5),
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 11),
          constraints: BoxConstraints(
              maxWidth: MediaQuery.of(context).size.width * .78),
          decoration: BoxDecoration(
            color: isUser ? AetherColors.accentDark : AetherColors.surface,
            borderRadius: BorderRadius.only(
              topLeft: const Radius.circular(18),
              topRight: const Radius.circular(18),
              bottomLeft: Radius.circular(isUser ? 18 : 4),
              bottomRight: Radius.circular(isUser ? 4 : 18),
            ),
            border: isUser ? null : Border.all(color: AetherColors.border),
          ),
          child: bubble.pending
              ? _TypingDots(controller: dots)
              : SelectableText(bubble.text,
                  style: const TextStyle(
                      color: AetherColors.textPrimary, height: 1.4)),
        ),
      ),
    );
  }
}

class _TypingDots extends StatelessWidget {
  final AnimationController controller;
  const _TypingDots({required this.controller});

  @override
  Widget build(BuildContext context) {
    return AnimatedBuilder(
      animation: controller,
      builder: (context, _) => Row(mainAxisSize: MainAxisSize.min, children: [
        for (var i = 0; i < 3; i++)
          Container(
            width: 8,
            height: 8,
            margin: const EdgeInsets.symmetric(horizontal: 3),
            decoration: BoxDecoration(
              color: AetherColors.teal
                  .withOpacity(.4 + .6 * _wave(i)),
              shape: BoxShape.circle,
            ),
          ),
      ]),
    );
  }

  double _wave(int index) {
    final t = (controller.value * 2 - index * .35) % 1;
    return t < 0 ? 0 : (t <= .5 ? t * 2 : 2 - t * 2);
  }
}

// --------------------------------------------------------------------------------------
// composer
// --------------------------------------------------------------------------------------

class _Composer extends StatelessWidget {
  final TextEditingController controller;
  final bool sending;
  final VoidCallback onSend;
  const _Composer(
      {required this.controller, required this.sending, required this.onSend});

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.fromLTRB(12, 8, 12, 12),
      decoration: const BoxDecoration(
        color: AetherColors.surface,
        border: Border(top: BorderSide(color: AetherColors.border)),
      ),
      child: Row(children: [
        Expanded(
          child: TextField(
            controller: controller,
            minLines: 1,
            maxLines: 4,
            textInputAction: TextInputAction.send,
            onSubmitted: (_) => onSend(),
            style: const TextStyle(color: AetherColors.textPrimary),
            cursorColor: AetherColors.accent,
            decoration: InputDecoration(
              hintText: 'Ask Aether anything…',
              hintStyle: const TextStyle(color: AetherColors.textSecondary),
              filled: true,
              fillColor: AetherColors.surfaceAlt,
              contentPadding:
                  const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
              border: OutlineInputBorder(
                borderRadius: BorderRadius.circular(24),
                borderSide: BorderSide.none,
              ),
            ),
          ),
        ),
        const SizedBox(width: 8),
        AnimatedScale(
          scale: sending ? .85 : 1,
          duration: const Duration(milliseconds: 150),
          child: GestureDetector(
            onTap: sending ? null : onSend,
            child: Container(
              width: 44,
              height: 44,
              decoration: BoxDecoration(
                shape: BoxShape.circle,
                gradient: const LinearGradient(colors: [
                  AetherColors.accent,
                  AetherColors.accentDark,
                ]),
                boxShadow: [
                  BoxShadow(
                      color: AetherColors.accent.withOpacity(.4),
                      blurRadius: 12),
                ],
              ),
              child: sending
                  ? const Padding(
                      padding: EdgeInsets.all(12),
                      child: CircularProgressIndicator(
                          strokeWidth: 2, color: Colors.white),
                    )
                  : const Icon(Icons.arrow_upward_rounded,
                      color: Colors.white),
            ),
          ),
        ),
      ]),
    );
  }
}

// --------------------------------------------------------------------------------------
// history + memory sheets
// --------------------------------------------------------------------------------------

class _HistorySheet extends StatelessWidget {
  final AetherAiApi api;
  final ValueChanged<AiConversationItem> onOpen;
  const _HistorySheet({required this.api, required this.onOpen});

  @override
  Widget build(BuildContext context) {
    return SafeArea(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          Row(children: [
            const Expanded(
              child: Text('Chat history',
                  style: TextStyle(
                      color: AetherColors.textPrimary,
                      fontWeight: FontWeight.w700,
                      fontSize: 16)),
            ),
            IconButton(
              tooltip: 'Delete all history',
              onPressed: () async {
                final removed = await api.deleteAllHistory();
                final messenger = ScaffoldMessenger.of(context);
                if (context.mounted) Navigator.of(context).pop();
                messenger.showSnackBar(SnackBar(
                    content: Text('$removed conversation(s) deleted'),
                    behavior: SnackBarBehavior.floating));
              },
              icon: const Icon(Icons.delete_sweep_outlined,
                  color: AetherColors.pink),
            ),
          ]),
          Flexible(
            child: FutureBuilder<List<AiConversationItem>>(
              future: api.conversations(),
              builder: (context, snap) {
                if (!snap.hasData) {
                  return const Padding(
                      padding: EdgeInsets.all(28),
                      child:
                          CircularProgressIndicator(strokeWidth: 2));
                }
                final items = snap.data!;
                if (items.isEmpty) {
                  return const Padding(
                      padding: EdgeInsets.all(24),
                      child: Text('No conversations yet.',
                          style: TextStyle(
                              color: AetherColors.textSecondary)));
                }
                return ListView.builder(
                  shrinkWrap: true,
                  itemCount: items.length,
                  itemBuilder: (context, i) => ListTile(
                    shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(12)),
                    leading: const Icon(Icons.chat_bubble_outline,
                        color: AetherColors.teal, size: 20),
                    title: Text(items[i].title,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                            color: AetherColors.textPrimary)),
                    subtitle: Text('${items[i].messageCount} messages',
                        style: const TextStyle(
                            color: AetherColors.textSecondary,
                            fontSize: 12)),
                    onTap: () => onOpen(items[i]),
                  ),
                );
              },
            ),
          ),
        ]),
      ),
    );
  }
}

class _MemorySheet extends StatefulWidget {
  final AetherAiApi api;
  const _MemorySheet({required this.api});

  @override
  State<_MemorySheet> createState() => _MemorySheetState();
}

class _MemorySheetState extends State<_MemorySheet> {
  List<AiMemoryItem>? _items;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final items = await widget.api.memories();
      if (mounted) setState(() => _items = items);
    } on ApiException catch (e) {
      if (mounted) {
        setState(() => _items = []);
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
            content: Text(e.message), behavior: SnackBarBehavior.floating));
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final items = _items;
    return SafeArea(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          Row(children: [
            const Expanded(
              child: Text('What Aether remembers',
                  style: TextStyle(
                      color: AetherColors.textPrimary,
                      fontWeight: FontWeight.w700,
                      fontSize: 16)),
            ),
            IconButton(
              tooltip: 'Forget everything',
              onPressed: () async {
                await widget.api.forgetAllMemories();
                final messenger = ScaffoldMessenger.of(context);
                if (context.mounted) Navigator.of(context).pop();
                messenger.showSnackBar(const SnackBar(
                    content: Text('All memories forgotten'),
                    behavior: SnackBarBehavior.floating));
              },
              icon: const Icon(Icons.auto_delete_outlined,
                  color: AetherColors.pink),
            ),
          ]),
          const Text(
            'Aether keeps durable facts in your platform account — fully visible '
            'and erasable by you, never shared, never sent to any external AI.',
            style:
                TextStyle(color: AetherColors.textSecondary, fontSize: 12.5),
          ),
          const SizedBox(height: 8),
          Flexible(
            child: items == null
                ? const Padding(
                    padding: EdgeInsets.all(28),
                    child: CircularProgressIndicator(strokeWidth: 2))
                : items.isEmpty
                    ? const Padding(
                        padding: EdgeInsets.all(24),
                        child: Text('Nothing remembered yet.',
                            style: TextStyle(
                                color: AetherColors.textSecondary)))
                    : ListView.builder(
                        shrinkWrap: true,
                        itemCount: items.length,
                        itemBuilder: (context, i) => ListTile(
                          key: ValueKey(items[i].id),
                          shape: RoundedRectangleBorder(
                              borderRadius: BorderRadius.circular(12)),
                          leading: Icon(_iconFor(items[i].kind),
                              color: AetherColors.teal, size: 20),
                          title: Text(items[i].content,
                              style: const TextStyle(
                                  color: AetherColors.textPrimary)),
                          trailing: IconButton(
                            icon: const Icon(Icons.close_rounded,
                                size: 18,
                                color: AetherColors.textSecondary),
                            onPressed: () async {
                              await widget.api.forgetMemory(items[i].id);
                              if (mounted) _load();
                            },
                          ),
                        ),
                      ),
          ),
        ]),
      ),
    );
  }

  IconData _iconFor(String kind) {
    switch (kind) {
      case 'preference':
        return Icons.tune_rounded;
      case 'goal':
        return Icons.flag_outlined;
      case 'entity':
        return Icons.person_outline;
      case 'correction':
        return Icons.build_circle_outlined;
      default:
        return Icons.lightbulb_outline;
    }
  }
}

// --------------------------------------------------------------------------------------
// AI usage transparency banner (Directive 6): 75% yellow · 90% orange ·
// 100% hard block with one-click top-up. Never silently fail.
// --------------------------------------------------------------------------------------

class _UsageBanner extends StatefulWidget {
  final AiStatus? status;
  const _UsageBanner({this.status});

  @override
  State<_UsageBanner> createState() => _UsageBannerState();
}

class _UsageBannerState extends State<_UsageBanner> {
  AiUsage? _usage;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final api = ProviderScope.containerOf(context).read(aetherAiApiProvider);
      final usage = await api.ai.usage();
      if (mounted) setState(() => _usage = usage);
    } catch (_) {
      // usage endpoint unavailable — banner stays hidden (non-blocking)
    }
  }

  Future<void> _buyCredits() async {
    try {
      final api = ProviderScope.containerOf(context).read(aetherAiApiProvider);
      final url = await api.ai.topup(requests1k: 1);
      if (url.isNotEmpty && mounted) {
        await launchUrl(Uri.parse(url), mode: LaunchMode.externalApplication);
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
            SnackBar(content: Text('Top-up failed: $e')));
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final u = _usage;
    if (u == null || u.warningLevel == 'none' || !u.aiEnabled && u.usedTokens == 0) {
      return const SizedBox.shrink();
    }
    final Color color = switch (u.warningLevel) {
      'yellow' => const Color(0xFFF59E0B),
      'orange' => const Color(0xFFF97316),
      _ => const Color(0xFFEF4444),
    };
    final String text = switch (u.warningLevel) {
      'yellow' =>
        'You\'ve used ${(u.usedPct * 100).round()}% of your monthly AI allowance.',
      'orange' =>
        'Only ${u.remainingTokens} tokens remaining. Upgrade or top up?',
      _ => u.tokensMonth == 0 && u.tier == 'free'
          ? 'AI is a business feature — upgrade your plan to unlock the assistant.'
          : 'Monthly AI allowance used. Top up credits to continue.',
    };
    return Container(
      margin: const EdgeInsets.fromLTRB(14, 10, 14, 0),
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
      decoration: BoxDecoration(
          color: color.withOpacity(0.12),
          border: Border.all(color: color, width: 1),
          borderRadius: BorderRadius.circular(12)),
      child: Row(children: [
        Expanded(
            child: Text(text,
                style: TextStyle(color: color, fontSize: 12.5, height: 1.3))),
        TextButton(
          onPressed: u.warningLevel == 'yellow' ? null : _buyCredits,
          child: Text(u.warningLevel == 'blocked' ? 'Top up' : 'Upgrade',
              style: TextStyle(color: color, fontWeight: FontWeight.w700)),
        ),
      ]),
    );
  }
}
