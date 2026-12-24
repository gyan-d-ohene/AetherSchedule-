/// Comments bottom sheet (public read, user-posted).
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:timeago/timeago.dart' as timeago;

import '../../../core/aether_api.dart';
import '../../../core/api_client.dart';
import '../../../core/models.dart';
import '../../../state/auth_controller.dart';

Future<void> showCommentsSheet(BuildContext context, String postId) {
  return showModalBottomSheet(
    context: context,
    isScrollControlled: true,
    builder: (_) => Padding(
      padding: EdgeInsets.only(bottom: MediaQuery.of(context).viewInsets.bottom),
      child: SizedBox(height: MediaQuery.of(context).size.height * .62, child: CommentsSheet(postId: postId)),
    ),
  );
}

class CommentsSheet extends ConsumerStatefulWidget {
  final String postId;

  const CommentsSheet({super.key, required this.postId});

  @override
  ConsumerState<CommentsSheet> createState() => _CommentsSheetState();
}

class _CommentsSheetState extends ConsumerState<CommentsSheet> {
  final _input = TextEditingController();
  List<PostComment> _comments = [];
  bool _loading = true;
  bool _sending = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final api = ref.read(aetherApiProvider);
      final items = await api.comments(widget.postId);
      if (mounted) setState(() => _comments = items);
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _send() async {
    final text = _input.text.trim();
    if (text.isEmpty) return;
    setState(() => _sending = true);
    try {
      final api = ref.read(aetherApiProvider);
      final comment = await api.addComment(widget.postId, text);
      setState(() {
        _comments.insert(0, comment);
        _input.clear();
      });
    } on ApiException catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text(e.message)));
      }
    } finally {
      if (mounted) setState(() => _sending = false);
    }
  }

  @override
  void dispose() {
    _input.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final authed = ref.watch(currentUserProvider) != null;
    return Column(children: [
      const SizedBox(height: 12),
      Container(width: 40, height: 4, decoration: BoxDecoration(
          color: Colors.white24, borderRadius: BorderRadius.circular(4))),
      const SizedBox(height: 12),
      Text('Comments', style: Theme.of(context).textTheme.titleMedium),
      Expanded(
        child: _loading
            ? const Center(child: CircularProgressIndicator())
            : _comments.isEmpty
                ? Center(child: Column(mainAxisSize: MainAxisSize.min, children: [
                    const Icon(Icons.chat_bubble_outline, size: 40, color: Colors.white24),
                    const SizedBox(height: 10),
                    Text(_error ?? 'Be the first to comment.',
                        style: const TextStyle(color: Color(0xFF94A3B8))),
                  ]))
                : ListView.builder(
                    padding: const EdgeInsets.symmetric(vertical: 8),
                    itemCount: _comments.length,
                    itemBuilder: (_, i) {
                      final c = _comments[i];
                      final when = DateTime.tryParse(c.createdAt);
                      return ListTile(
                        leading: CircleAvatar(
                          backgroundColor: const Color(0xFF4F46E5),
                          child: Text(c.author.isNotEmpty ? c.author[0].toUpperCase() : '?'),
                        ),
                        title: Text(c.author, style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 13.5)),
                        subtitle: Padding(
                          padding: const EdgeInsets.only(top: 3),
                          child: Text(c.text, style: const TextStyle(height: 1.35)),
                        ),
                        trailing: when != null
                            ? Text(timeago.format(when),
                                style: const TextStyle(color: Color(0xFF94A3B8), fontSize: 11))
                            : null,
                      );
                    },
                  ),
      ),
      if (authed)
        Padding(
          padding: const EdgeInsets.fromLTRB(14, 4, 14, 14),
          child: Row(children: [
            Expanded(
              child: TextField(
                controller: _input,
                decoration: const InputDecoration(hintText: 'Add a comment…'),
                onSubmitted: (_) => _send(),
              ),
            ),
            const SizedBox(width: 10),
            IconButton.filled(
              onPressed: _sending ? null : _send,
              icon: _sending
                  ? const SizedBox(width: 16, height: 16,
                      child: CircularProgressIndicator(strokeWidth: 2))
                  : const Icon(Icons.send_rounded),
            ),
          ]),
        )
      else
        Padding(
          padding: const EdgeInsets.fromLTRB(14, 4, 14, 14),
          child: Text('Sign in to join the conversation.',
              style: TextStyle(color: Colors.white.withOpacity(.6))),
        ),
    ]);
  }
}
