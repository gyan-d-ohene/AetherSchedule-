/// Bookings tab: upcoming / history with cancel + rebook.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../core/aether_api.dart';
import '../../core/api_client.dart';
import '../../core/models.dart';
import '../../state/auth_controller.dart';
import '../redeem/code_redeem.dart';

class BookingsTab extends ConsumerStatefulWidget {
  const BookingsTab({super.key});

  @override
  ConsumerState<BookingsTab> createState() => _BookingsTabState();
}

class _BookingsTabState extends ConsumerState<BookingsTab> {
  List<BookingItem> _upcoming = [];
  List<BookingItem> _past = [];
  bool _loading = true;
  String? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final api = ref.read(aetherApiProvider);
      final upcoming = await api.myBookings(scope: 'upcoming');
      final all = await api.myBookings();
      final upcomingIds = upcoming.map((b) => b.id).toSet();
      final past = all.where((b) => !upcomingIds.contains(b.id)).toList();
      if (mounted) {
        setState(() {
          _upcoming = upcoming;
          _past = past;
          _loading = false;
        });
      }
    } on ApiException catch (e) {
      if (mounted) {
        setState(() {
          _error = e.message;
          _loading = false;
        });
      }
    }
  }

  Future<void> _cancel(BookingItem b) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: const Color(0xFF131A2B),
        title: const Text('Cancel booking?'),
        content: Text('Your slot at ${b.orgName} on ${_fmt(b.start)} will be released.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Keep')),
          FilledButton(
            style: FilledButton.styleFrom(backgroundColor: const Color(0xFFF87171)),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Cancel booking'),
          ),
        ],
      ),
    );
    if (ok != true) return;
    try {
      final api = ref.read(aetherApiProvider);
      await api.cancelBooking(b.id);
      if (mounted) {
        ScaffoldMessenger.of(context)
            .showSnackBar(const SnackBar(content: Text('Booking cancelled.')));
        _load();
      }
    } on ApiException catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) {
      return const Scaffold(
          body: Center(child: CircularProgressIndicator(color: Color(0xFF6D5CFF))));
    }
    return Scaffold(
      appBar: AppBar(
        title: const Text('My bookings'),
        actions: [
          IconButton(
            tooltip: 'Have a code?',
            icon: const Icon(Icons.confirmation_number_outlined),
            onPressed: () => CodeRedeemSheet.show(context),
          ),
        ],
      ),
      body: _error != null
          ? Center(child: Text(_error!))
          : RefreshIndicator(
              onRefresh: _load,
              child: ListView(
                padding: const EdgeInsets.all(16),
                children: [
                  Text('Upcoming', style: Theme.of(context).textTheme.titleMedium),
                  const SizedBox(height: 10),
                  if (_upcoming.isEmpty)
                    _EmptyBookings()
                  else
                    ..._upcoming.map((b) => _BookingCard(
                          booking: b,
                          onCancel: () => _cancel(b),
                        )),
                  if (_past.isNotEmpty) ...[
                    const SizedBox(height: 22),
                    Text('History', style: Theme.of(context).textTheme.titleMedium),
                    const SizedBox(height: 10),
                    ..._past.take(20).map((b) => _BookingCard(booking: b, past: true)),
                  ],
                ],
              ),
            ),
    );
  }
}

class _EmptyBookings extends StatelessWidget {
  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(24),
      decoration: BoxDecoration(
        color: const Color(0xFF131A2B),
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: const Color(0xFF243048)),
      ),
      child: Column(children: [
        const Icon(Icons.event_note_outlined, size: 44, color: Color(0xFF6D5CFF)),
        const SizedBox(height: 12),
        const Text('No bookings yet', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 16)),
        const SizedBox(height: 6),
        const Text('Search a business or paste a booking code to schedule your first visit.',
            textAlign: TextAlign.center, style: TextStyle(color: Color(0xFF94A3B8), fontSize: 13)),
        const SizedBox(height: 14),
        FilledButton(
          style: FilledButton.styleFrom(minimumSize: const Size(0, 44)),
          onPressed: () => context.go('/discover'),
          child: const Text('Discover businesses'),
        ),
      ]),
    );
  }
}

class _BookingCard extends StatelessWidget {
  final BookingItem booking;
  final bool past;
  final VoidCallback? onCancel;

  const _BookingCard({required this.booking, this.past = false, this.onCancel});

  Color _statusColor(String status) {
    switch (status) {
      case 'confirmed':
        return const Color(0xFF34D399);
      case 'cancelled':
        return const Color(0xFFF87171);
      case 'completed':
        return const Color(0xFF25F4EE);
      case 'pending_approval':
      case 'pending_payment':
        return const Color(0xFFFBBF24);
      default:
        return const Color(0xFF94A3B8);
    }
  }

  String _fmt(String iso) {
    final dt = DateTime.tryParse(iso)?.toLocal();
    if (dt == null) return iso;
    const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    final h = dt.hour % 12 == 0 ? 12 : dt.hour % 12;
    final m = dt.minute.toString().padLeft(2, '0');
    return '${months[dt.month - 1]} ${dt.day} · $h:$m ${dt.hour >= 12 ? 'PM' : 'AM'}';
  }

  @override
  Widget build(BuildContext context) {
    final b = booking;
    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: const Color(0xFF131A2B),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: const Color(0xFF243048)),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          Expanded(
            child: GestureDetector(
              onTap: () => context.push('/business/${b.orgSlug}'),
              child: Text(b.orgName.isNotEmpty ? b.orgName : b.orgSlug,
                  style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 14.5)),
            ),
          ),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
            decoration: BoxDecoration(
              color: _statusColor(b.status).withOpacity(.15),
              borderRadius: BorderRadius.circular(20),
            ),
            child: Text(b.status.replaceAll('_', ' '),
                style: TextStyle(color: _statusColor(b.status), fontSize: 11.5,
                    fontWeight: FontWeight.w700)),
          ),
        ]),
        const SizedBox(height: 4),
        if (b.eventTypeName.isNotEmpty)
          Text(b.eventTypeName, style: const TextStyle(color: Color(0xFF94A3B8), fontSize: 12.5)),
        const SizedBox(height: 8),
        Row(children: [
          const Icon(Icons.schedule, size: 15, color: Color(0xFF6D5CFF)),
          const SizedBox(width: 6),
          Text(_fmt(b.start), style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 13)),
        ]),
        if (!past && onCancel != null) ...[
          const SizedBox(height: 12),
          Row(children: [
            Expanded(
              child: OutlinedButton(
                style: OutlinedButton.styleFrom(
                    minimumSize: const Size(0, 40),
                    side: const BorderSide(color: Color(0xFFF87171)),
                    foregroundColor: const Color(0xFFF87171)),
                onPressed: onCancel,
                child: const Text('Cancel'),
              ),
            ),
            const SizedBox(width: 10),
            Expanded(
              child: OutlinedButton(
                style: OutlinedButton.styleFrom(minimumSize: const Size(0, 40)),
                onPressed: () => context.push('/business/${b.orgSlug}'),
                child: const Text('Rebook'),
              ),
            ),
          ]),
        ],
      ]),
    );
  }
}

String _fmtDate(String iso) {
  final dt = DateTime.tryParse(iso)?.toLocal();
  if (dt == null) return iso;
  return '${dt.day}/${dt.month}/${dt.year}';
}
