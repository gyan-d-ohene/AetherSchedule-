/// Code redemption + deep-target handling (the "paste anywhere" flow).
///
/// Every business code shared as text, QR or link lands here:
///   1. anonymous users are sent to login, target preserved;
///   2. logged-in users jump straight to the business booking page.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../core/aether_api.dart';
import '../../core/api_client.dart';
import '../../core/deep_link.dart';
import '../../core/models.dart';
import '../../state/auth_controller.dart';

/// Resolve + handle a deep target (from links OR pasted text).
Future<void> handleDeepTarget(
    BuildContext context, WidgetRef ref, DeepTarget target) async {
  final api = ref.read(aetherApiProvider);
  final auth = ref.read(authControllerProvider).valueOrNull;
  if (auth?.status != AuthStatus.authenticated) {
    // remember where we were going, then ask for login
    context.push('/login');
    if (context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text('Sign in to open ${target.code.isNotEmpty ? 'booking code ${target.code}' : 'this link'}'),
      ));
    }
    return;
  }
  if (target.orgSlug != null && target.orgSlug!.isNotEmpty) {
    context.push('/business/${target.orgSlug}');
    return;
  }
  if (target.code.isEmpty) return;
  try {
    final resolved = await api.resolveCode(target.code);
    if (resolved == null) {
      if (context.mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
            content: Text('That code is invalid or no longer active.')));
      }
      return;
    }
    if (context.mounted) openResolvedBooking(context, resolved);
  } on ApiException catch (e) {
    if (context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
    }
  }
}

/// Push the booking page for a resolved code (direct service or chooser).
void openResolvedBooking(BuildContext context, BookingCodeResolved resolved) {
  final service = resolved.eventType ??
      (resolved.business.services.isNotEmpty ? resolved.business.services.first : null);
  if (service != null) {
    context.push('/book/${resolved.business.slug}/${service.id}');
  } else {
    context.push('/business/${resolved.business.slug}');
  }
}

/// Bottom-sheet "Have a code?" — paste any text containing a code.
class CodeRedeemSheet extends ConsumerStatefulWidget {
  const CodeRedeemSheet({super.key});

  static Future<void> show(BuildContext context) =>
      showModalBottomSheet(context: context, builder: (_) => const CodeRedeemSheet());

  @override
  ConsumerState<CodeRedeemSheet> createState() => _CodeRedeemSheetState();
}

class _CodeRedeemSheetState extends ConsumerState<CodeRedeemSheet> {
  final _controller = TextEditingController();
  bool _busy = false;
  BookingCodeResolved? _resolved;
  String? _error;

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  Future<void> _resolve() async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final api = ref.read(aetherApiProvider);
      final resolved = await api.resolveCode(_controller.text);
      if (!mounted) return;
      if (resolved == null) {
        setState(() {
          _busy = false;
          _error = 'No valid code found in that text.';
        });
        return;
      }
      setState(() {
        _busy = false;
        _resolved = resolved;
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = e.message;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    return SafeArea(
      child: Padding(
        padding: const EdgeInsets.all(20),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(children: [
              const Icon(Icons.confirmation_number_outlined, color: Color(0xFF6D5CFF)),
              const SizedBox(width: 10),
              Text('Have a code?',
                  style: Theme.of(context).textTheme.titleLarge),
            ]),
            const SizedBox(height: 8),
            Text(
              'Paste anything a business shared with you — a code, an aether:// link or a web link. '
              'We will find the booking code inside.',
              style: Theme.of(context).textTheme.bodySmall,
            ),
            const SizedBox(height: 16),
            TextField(
              controller: _controller,
              maxLines: 3,
              autofocus: true,
              decoration: const InputDecoration(
                hintText: 'e.g. "Book us here: aether://book/TEDAF6HP"',
              ),
            ),
            if (_error != null) ...[
              const SizedBox(height: 10),
              Text(_error!, style: const TextStyle(color: Color(0xFFF87171))),
            ],
            const SizedBox(height: 16),
            if (_resolved == null)
              FilledButton(
                onPressed: _busy ? null : _resolve,
                child: _busy
                    ? const SizedBox(height: 20, width: 20,
                        child: CircularProgressIndicator(strokeWidth: 2))
                    : const Text('Find my booking'),
              )
            else ...[
              _ResolvedCard(resolved: _resolved!),
              const SizedBox(height: 8),
              FilledButton(
                onPressed: () {
                  Navigator.of(context).pop();
                  openResolvedBooking(context, _resolved!);
                },
                child: Text('Book at ${_resolved!.business.name}'),
              ),
            ],
          ],
        ),
      ),
    );
  }
}

class _ResolvedCard extends StatelessWidget {
  final BookingCodeResolved resolved;

  const _ResolvedCard({required this.resolved});

  @override
  Widget build(BuildContext context) {
    final biz = resolved.business;
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: const Color(0xFF1B2438),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: const Color(0xFF243048)),
      ),
      child: Row(children: [
        ClipRRect(
          borderRadius: BorderRadius.circular(12),
          child: biz.logo.isNotEmpty
              ? Image.network(biz.logo, width: 52, height: 52, fit: BoxFit.cover,
                  errorBuilder: (_, __, ___) => _fallback(biz))
              : _fallback(biz),
        ),
        const SizedBox(width: 12),
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Row(children: [
              Flexible(child: Text(biz.name, style: const TextStyle(fontWeight: FontWeight.w700))),
              if (biz.verified) ...[
                const SizedBox(width: 4),
                const Icon(Icons.verified, size: 15, color: Color(0xFF25F4EE)),
              ],
            ]),
            const SizedBox(height: 3),
            Text(
              resolved.eventType?.name ?? biz.tagline,
              style: const TextStyle(color: Color(0xFF94A3B8), fontSize: 12.5),
            ),
            if (resolved.eventType?.priceLabel.isNotEmpty ?? false)
              Text(resolved.eventType!.priceLabel,
                  style: const TextStyle(color: Color(0xFF94A3B8), fontSize: 12)),
          ]),
        ),
      ]),
    );
  }

  Widget _fallback(Business biz) => Container(
        width: 52,
        height: 52,
        color: const Color(0xFF4F46E5),
        alignment: Alignment.center,
        child: Text(biz.name.isNotEmpty ? biz.name[0].toUpperCase() : 'A',
            style: const TextStyle(fontSize: 22, fontWeight: FontWeight.w800, color: Colors.white)),
      );
}
