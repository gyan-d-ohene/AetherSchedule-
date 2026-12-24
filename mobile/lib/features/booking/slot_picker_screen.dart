/// Slot picker: day strip + time grid for a service, then confirm.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/aether_api.dart';
import '../../core/api_client.dart';
import '../../core/models.dart';
import 'booking_confirm_screen.dart';

class SlotPickerScreen extends ConsumerStatefulWidget {
  final String orgSlug;
  final String eventTypeId;

  const SlotPickerScreen({super.key, required this.orgSlug, required this.eventTypeId});

  @override
  ConsumerState<SlotPickerScreen> createState() => _SlotPickerScreenState();
}

class _SlotPickerScreenState extends ConsumerState<SlotPickerScreen> {
  List<SlotDay> _days = [];
  int _selectedDay = 0;
  String? _selectedTime;
  bool _loading = true;
  bool _booking = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _loadSlots();
  }

  Future<void> _loadSlots() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final api = ref.read(aetherApiProvider);
      final days = await api.slots(widget.eventTypeId, days: 10);
      if (mounted) {
        setState(() {
          _days = days;
          _selectedDay = 0;
          _selectedTime = null;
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

  Future<void> _confirm() async {
    if (_selectedTime == null) return;
    setState(() => _booking = true);
    try {
      final api = ref.read(aetherApiProvider);
      final booking = await api.createBooking(widget.eventTypeId, _selectedTime!);
      if (!mounted) return;
      Navigator.of(context).pushReplacement(MaterialPageRoute(
        builder: (_) => BookingConfirmScreen(result: BookingIntent(
          bookingId: booking.id,
          orgSlug: booking.orgSlug.isNotEmpty ? booking.orgSlug : widget.orgSlug,
          eventTypeName: booking.eventTypeName,
          start: booking.start,
          status: booking.status,
        )),
      ));
    } on ApiException catch (e) {
      if (mounted) {
        setState(() {
          _booking = false;
          _error = e.message;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Pick a time'), actions: [
        IconButton(onPressed: _loadSlots, icon: const Icon(Icons.refresh)),
      ]),
      body: _loading
          ? const Center(child: CircularProgressIndicator(color: Color(0xFF6D5CFF)))
          : _error != null
              ? Center(child: Padding(padding: const EdgeInsets.all(28),
                  child: Column(mainAxisSize: MainAxisSize.min, children: [
                    const Icon(Icons.wifi_off, size: 44, color: Color(0xFF94A3B8)),
                    const SizedBox(height: 12),
                    Text(_error!, textAlign: TextAlign.center,
                        style: const TextStyle(color: Color(0xFF94A3B8))),
                    const SizedBox(height: 16),
                    OutlinedButton(onPressed: _loadSlots, child: const Text('Retry')),
                  ])))
              : _days.isEmpty
                  ? const Center(child: Text('No availability in the next 10 days.',
                      style: TextStyle(color: Color(0xFF94A3B8))))
                  : Column(children: [
                      // day strip
                      SizedBox(
                        height: 86,
                        child: ListView.builder(
                          scrollDirection: Axis.horizontal,
                          padding: const EdgeInsets.symmetric(horizontal: 16),
                          itemCount: _days.length,
                          itemBuilder: (_, i) {
                            final day = _days[i];
                            final selected = i == _selectedDay;
                            final dt = DateTime.tryParse(day.date);
                            return GestureDetector(
                              onTap: () => setState(() {
                                _selectedDay = i;
                                _selectedTime = null;
                              }),
                              child: AnimatedContainer(
                                duration: const Duration(milliseconds: 180),
                                margin: const EdgeInsets.only(right: 10, top: 14, bottom: 14),
                                width: 62,
                                decoration: BoxDecoration(
                                  color: selected ? const Color(0xFF6D5CFF) : const Color(0xFF131A2B),
                                  borderRadius: BorderRadius.circular(14),
                                  border: Border.all(color: const Color(0xFF243048)),
                                ),
                                child: Column(mainAxisAlignment: MainAxisAlignment.center, children: [
                                  Text(dt != null ? _weekday(dt.weekday) : '—',
                                      style: TextStyle(
                                          fontSize: 11,
                                          color: selected ? Colors.white70 : const Color(0xFF94A3B8))),
                                  const SizedBox(height: 2),
                                  Text(dt != null ? '${dt.day}' : '',
                                      style: TextStyle(
                                          fontSize: 18, fontWeight: FontWeight.w900,
                                          color: selected ? Colors.white : const Color(0xFFF8FAFC))),
                                ]),
                              ),
                            );
                          },
                        ),
                      ),
                      // time grid
                      Expanded(
                        child: GridView.builder(
                          padding: const EdgeInsets.all(16),
                          gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
                              crossAxisCount: 3, mainAxisSpacing: 10, crossAxisSpacing: 10,
                              childAspectRatio: 2.6),
                          itemCount: _days[_selectedDay].times.length,
                          itemBuilder: (_, i) {
                            final t = _days[_selectedDay].times[i];
                            final selected = t == _selectedTime;
                            return GestureDetector(
                              onTap: () => setState(() => _selectedTime = t),
                              child: AnimatedContainer(
                                duration: const Duration(milliseconds: 150),
                                alignment: Alignment.center,
                                decoration: BoxDecoration(
                                  color: selected ? const Color(0xFF6D5CFF) : const Color(0xFF131A2B),
                                  borderRadius: BorderRadius.circular(12),
                                  border: Border.all(
                                      color: selected ? const Color(0xFF6D5CFF) : const Color(0xFF243048)),
                                ),
                                child: Text(_formatTime(t),
                                    style: TextStyle(
                                        fontWeight: FontWeight.w700,
                                        color: selected ? Colors.white : const Color(0xFFF8FAFC))),
                              ),
                            );
                          },
                        ),
                      ),
                      if (_error != null)
                        Padding(
                          padding: const EdgeInsets.only(bottom: 8),
                          child: Text(_error!, style: const TextStyle(color: Color(0xFFF87171))),
                        ),
                      SafeArea(
                        child: Padding(
                          padding: const EdgeInsets.fromLTRB(16, 4, 16, 12),
                          child: FilledButton(
                            onPressed: (_selectedTime == null || _booking) ? null : _confirm,
                            child: _booking
                                ? const SizedBox(height: 20, width: 20,
                                    child: CircularProgressIndicator(strokeWidth: 2))
                                : Text(_selectedTime == null
                                    ? 'Select a time'
                                    : 'Confirm ${_formatTime(_selectedTime!)}'),
                          ),
                        ),
                      ),
                    ]),
    );
  }

  String _weekday(int w) =>
      const ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'][w - 1];

  String _formatTime(String iso) {
    final dt = DateTime.tryParse(iso)?.toLocal();
    if (dt == null) return iso;
    final h = dt.hour % 12 == 0 ? 12 : dt.hour % 12;
    final m = dt.minute.toString().padLeft(2, '0');
    return '$h:$m ${dt.hour >= 12 ? 'PM' : 'AM'}';
  }
}
