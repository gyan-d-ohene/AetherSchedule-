/// Booking confirmation screen with animated success state.
library;

import 'package:flutter/material.dart';
import 'package:go_router/go_router.dart';

/// Payload handed from the slot picker to the confirmation screen.
class BookingIntent {
  final String bookingId;
  final String orgSlug;
  final String eventTypeName;
  final String start;
  final String status;

  const BookingIntent({
    required this.bookingId,
    required this.orgSlug,
    this.eventTypeName = '',
    required this.start,
    this.status = 'pending_approval',
  });
}

class BookingConfirmScreen extends StatefulWidget {
  final BookingIntent? result;

  const BookingConfirmScreen({super.key, required this.result});

  @override
  State<BookingConfirmScreen> createState() => _BookingConfirmScreenState();
}

class _BookingConfirmScreenState extends State<BookingConfirmScreen>
    with SingleTickerProviderStateMixin {
  late final AnimationController _ctrl =
      AnimationController(vsync: this, duration: const Duration(milliseconds: 700))
        ..forward();
  late final Animation<double> _pop = Tween(begin: 0.0, end: 1.0)
      .chain(CurveTween(curve: Curves.elasticOut))
      .animate(_ctrl);
  late final Animation<double> _fade =
      CurvedAnimation(parent: _ctrl, curve: const Interval(.25, 1, curve: Curves.easeOut));

  String _fmt(String iso) {
    final dt = DateTime.tryParse(iso)?.toLocal();
    if (dt == null) return iso;
    const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    final h = dt.hour % 12 == 0 ? 12 : dt.hour % 12;
    final m = dt.minute.toString().padLeft(2, '0');
    return '${months[dt.month - 1]} ${dt.day}, ${dt.year} at $h:$m ${dt.hour >= 12 ? 'PM' : 'AM'}';
  }

  @override
  Widget build(BuildContext context) {
    final r = widget.result;
    final pending = r?.status == 'pending_approval' || r?.status == 'pending_payment';
    return Scaffold(
      appBar: AppBar(title: const Text('Booking'), automaticallyImplyLeading: false),
      body: Center(
        child: Padding(
          padding: const EdgeInsets.all(28),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            ScaleTransition(
              scale: _pop,
              child: Container(
                width: 92,
                height: 92,
                decoration: BoxDecoration(
                  shape: BoxShape.circle,
                  gradient: LinearGradient(colors: [
                    const Color(0xFF34D399).withOpacity(.9),
                    const Color(0xFF059669).withOpacity(.9),
                  ]),
                  boxShadow: [BoxShadow(color: const Color(0xFF34D399).withOpacity(.4), blurRadius: 34)],
                ),
                child: const Icon(Icons.check_rounded, size: 48, color: Colors.white),
              ),
            ),
            const SizedBox(height: 22),
            FadeTransition(
              opacity: _fade,
              child: Column(children: [
                Text(pending ? 'Requested!' : 'Booked!',
                    style: const TextStyle(fontSize: 24, fontWeight: FontWeight.w900)),
                const SizedBox(height: 8),
                Text(
                  r == null
                      ? 'Your booking is recorded.'
                      : pending
                          ? 'The business will confirm ${r.eventTypeName.isNotEmpty ? '"${r.eventTypeName}" ' : ''}shortly.'
                          : 'You are confirmed for ${r.eventTypeName.isNotEmpty ? '"${r.eventTypeName}" ' : ''}at ${r.orgSlug}.',
                  textAlign: TextAlign.center,
                  style: const TextStyle(color: Color(0xFF94A3B8), height: 1.5),
                ),
                if (r != null && r.start.isNotEmpty) ...[
                  const SizedBox(height: 18),
                  Container(
                    padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 14),
                    decoration: BoxDecoration(
                      color: const Color(0xFF131A2B),
                      borderRadius: BorderRadius.circular(16),
                      border: Border.all(color: const Color(0xFF243048)),
                    ),
                    child: Row(mainAxisSize: MainAxisSize.min, children: [
                      const Icon(Icons.event, color: Color(0xFF6D5CFF)),
                      const SizedBox(width: 10),
                      Text(_fmt(r.start), style: const TextStyle(fontWeight: FontWeight.w700)),
                    ]),
                  ),
                ],
                const SizedBox(height: 28),
                SizedBox(
                  width: double.infinity,
                  child: FilledButton(
                    onPressed: () => context.go('/bookings'),
                    child: const Text('View my bookings'),
                  ),
                ),
                const SizedBox(height: 8),
                SizedBox(
                  width: double.infinity,
                  child: OutlinedButton(
                    onPressed: () => context.go('/feed'),
                    child: const Text('Back to feed'),
                  ),
                ),
              ]),
            ),
          ]),
        ),
      ),
    );
  }
}
