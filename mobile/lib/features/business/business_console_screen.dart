/// Business console — analytics, appointments, booking codes, posts, stories.
/// Accessible only to org members (server enforces membership).
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:share_plus/share_plus.dart';

import '../../core/aether_api.dart';
import '../../core/api_client.dart';
import '../../core/models.dart';
import '../../state/auth_controller.dart';
import 'widgets/dashboard_cards.dart';

class BusinessConsoleScreen extends ConsumerStatefulWidget {
  final String orgSlug;

  const BusinessConsoleScreen({super.key, required this.orgSlug});

  @override
  ConsumerState<BusinessConsoleScreen> createState() => _BusinessConsoleScreenState();
}

class _BusinessConsoleScreenState extends ConsumerState<BusinessConsoleScreen>
    with SingleTickerProviderStateMixin {
  late final TabController _tabs = TabController(length: 4, vsync: this);
  BusinessDashboard? _dash;
  List<BookingItem> _appointments = [];
  List<BookingCode> _codes = [];
  bool _loading = true;
  String _appointmentScope = 'upcoming';

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() => _loading = true);
    try {
      final api = ref.read(aetherApiProvider);
      final dash = await api.dashboard(widget.orgSlug);
      final appointments = await api.orgAppointments(widget.orgSlug, scope: _appointmentScope);
      final codes = await api.myCodes(widget.orgSlug);
      if (mounted) {
        setState(() {
          _dash = dash;
          _appointments = appointments;
          _codes = codes;
        });
      }
    } on ApiException catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
      }
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _appointmentAction(BookingItem b, String action) async {
    try {
      final api = ref.read(aetherApiProvider);
      await api.appointmentAction(widget.orgSlug, b.id, action);
      _load();
    } on ApiException catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
      }
    }
  }

  Future<void> _newCode() async {
    try {
      final api = ref.read(aetherApiProvider);
      final code = await api.createCode(widget.orgSlug, label: 'App code');
      if (!mounted) return;
      setState(() => _codes.insert(0, code));
      // offer sharing right away
      await SharePlus.instance.share(ShareParams(
        text: 'Book us on Aether: ${code.deepLink} (code ${code.code})',
      ));
    } on ApiException catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
      }
    }
  }

  @override
  void dispose() {
    _tabs.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    // Two-sided gate (Directive 4): the Business side unlocks ONLY for
    // verified business accounts. Consumers see a verification call-to-action.
    final auth = ref.watch(authControllerProvider).value;
    if (auth != null && !auth.isBusiness) {
      return Scaffold(
        appBar: AppBar(title: const Text('Business')),
        body: Center(
          child: Padding(
            padding: const EdgeInsets.all(32),
            child: Column(mainAxisSize: MainAxisSize.min, children: [
              const Icon(Icons.verified_user_outlined, size: 56, color: Color(0xFF6D5CFF)),
              const SizedBox(height: 16),
              const Text('Business accounts only',
                  style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700)),
              const SizedBox(height: 8),
              const Text(
                  'Verify your business on the web, pick a plan, and the '
                  'Business tab — analytics, AI assistant, ad posts, marketplace '
                  'connectors — unlocks right here.',
                  textAlign: TextAlign.center,
                  style: TextStyle(fontSize: 13.5, height: 1.5)),
              const SizedBox(height: 20),
              FilledButton(
                onPressed: () => context.go('/profile'),
                child: const Text('Back to Me'),
              ),
            ]),
          ),
        ),
      );
    }
    return Scaffold(
      appBar: AppBar(
        title: Text(widget.orgSlug.replaceAll('-', ' ').toUpperCase()),
        actions: [
          IconButton(
            tooltip: 'Publish a video',
            onPressed: () => context.push('/console/${widget.orgSlug}/compose'),
            icon: const Icon(Icons.add_a_photo_outlined),
          ),
          IconButton(onPressed: _load, icon: const Icon(Icons.refresh)),
        ],
      ),
      body: _loading && _dash == null
          ? const Center(child: CircularProgressIndicator(color: Color(0xFF6D5CFF)))
          : Column(children: [
              TabBar(controller: _tabs, isScrollable: true, tabs: const [
                Tab(text: 'Analytics'),
                Tab(text: 'Appointments'),
                Tab(text: 'Codes'),
                Tab(text: 'Studio'),
              ]),
              Expanded(
                child: TabBarView(controller: _tabs, children: [
                  _AnalyticsTab(dash: _dash),
                  _AppointmentsTab(
                    appointments: _appointments,
                    onAction: _appointmentAction,
                    scope: _appointmentScope,
                    onScopeChanged: (s) {
                      setState(() => _appointmentScope = s);
                      _load();
                    },
                  ),
                  _CodesTab(codes: _codes, onNew: _newCode),
                  _StudioTab(orgSlug: widget.orgSlug),
                ]),
              ),
            ]),
    );
  }
}

class _AnalyticsTab extends StatelessWidget {
  final BusinessDashboard? dash;

  const _AnalyticsTab({required this.dash});

  @override
  Widget build(BuildContext context) {
    final d = dash;
    if (d == null) {
      return const Center(child: Text('Analytics unavailable.',
          style: TextStyle(color: Color(0xFF94A3B8))));
    }
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        Row(children: [
          Expanded(child: StatCard(
              icon: Icons.visibility, label: 'Views (30d)', value: '${d.views30d}')),
          const SizedBox(width: 10),
          Expanded(child: StatCard(
              icon: Icons.favorite, label: 'Likes (30d)', value: '${d.likes30d}')),
        ]),
        const SizedBox(height: 10),
        Row(children: [
          Expanded(child: StatCard(
              icon: Icons.event_available, label: 'Bookings (30d)', value: '${d.bookings30d}')),
          const SizedBox(width: 10),
          Expanded(child: StatCard(
              icon: Icons.people_alt_outlined, label: 'Followers', value: '${d.followers}')),
        ]),
        const SizedBox(height: 10),
        Row(children: [
          Expanded(child: StatCard(
              icon: Icons.chat_bubble, label: 'Comments (30d)', value: '${d.comments30d}')),
          const SizedBox(width: 10),
          Expanded(child: StatCard(
              icon: Icons.reply, label: 'Shares (30d)', value: '${d.shares30d}')),
        ]),
        const SizedBox(height: 10),
        Row(children: [
          Expanded(child: StatCard(
              icon: Icons.touch_app, label: 'Book taps (30d)', value: '${d.bookingClicks30d}')),
          const SizedBox(width: 10),
          Expanded(child: StatCard(
              icon: Icons.video_collection_outlined, label: 'Posts', value: '${d.postsTotal}')),
        ]),
        const SizedBox(height: 20),
        const Text('Top posts',
            style: TextStyle(fontWeight: FontWeight.w800, fontSize: 15)),
        const SizedBox(height: 10),
        if (d.topPosts.isEmpty)
          const Text('Publish your first video to see analytics.',
              style: TextStyle(color: Color(0xFF94A3B8)))
        else
          ...d.topPosts.map((p) => Container(
                margin: const EdgeInsets.only(bottom: 8),
                padding: const EdgeInsets.all(12),
                decoration: BoxDecoration(
                  color: const Color(0xFF131A2B),
                  borderRadius: BorderRadius.circular(14),
                  border: Border.all(color: const Color(0xFF243048)),
                ),
                child: Row(children: [
                  Expanded(
                    child: Text((p['caption'] ?? '').toString(),
                        maxLines: 1, overflow: TextOverflow.ellipsis,
                        style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 13)),
                  ),
                  Text('${p['views']} views',
                      style: const TextStyle(color: Color(0xFF94A3B8), fontSize: 12)),
                ]),
              )),
        if (d.bookingsByStatus.isNotEmpty) ...[
          const SizedBox(height: 18),
          const Text('Bookings by status',
              style: TextStyle(fontWeight: FontWeight.w800, fontSize: 15)),
          const SizedBox(height: 10),
          Wrap(
            spacing: 8, runSpacing: 8,
            children: d.bookingsByStatus.entries
                .map((e) => Chip(label: Text('${e.key}: ${e.value}',
                    style: const TextStyle(fontSize: 12))))
                .toList(),
          ),
        ],
      ],
    );
  }
}

class _AppointmentsTab extends StatelessWidget {
  final List<BookingItem> appointments;
  final Future<void> Function(BookingItem, String) onAction;
  final String scope;
  final ValueChanged<String> onScopeChanged;

  const _AppointmentsTab({
    required this.appointments,
    required this.onAction,
    required this.scope,
    required this.onScopeChanged,
  });

  @override
  Widget build(BuildContext context) {
    return Column(children: [
      Padding(
        padding: const EdgeInsets.fromLTRB(16, 12, 16, 4),
        child: Row(children: [
          for (final s in const ['upcoming', 'today', 'past'])
            Padding(
              padding: const EdgeInsets.only(right: 8),
              child: ChoiceChip(
                label: Text(s),
                selected: scope == s,
                onSelected: (_) => onScopeChanged(s),
                selectedColor: const Color(0xFF6D5CFF),
                backgroundColor: const Color(0xFF131A2B),
                labelStyle: TextStyle(
                    color: scope == s ? Colors.white : const Color(0xFF94A3B8)),
              ),
            ),
        ]),
      ),
      Expanded(
        child: appointments.isEmpty
            ? const Center(child: Text('Nothing here.',
                style: TextStyle(color: Color(0xFF94A3B8))))
            : ListView.builder(
                padding: const EdgeInsets.all(16),
                itemCount: appointments.length,
                itemBuilder: (_, i) {
                  final b = appointments[i];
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
                        Expanded(child: Text(
                            b.eventTypeName.isNotEmpty ? b.eventTypeName : 'Booking',
                            style: const TextStyle(fontWeight: FontWeight.w800))),
                        Text(b.status.replaceAll('_', ' '),
                            style: const TextStyle(color: Color(0xFF94A3B8), fontSize: 12)),
                      ]),
                      const SizedBox(height: 4),
                      Text('${b.start} · ${b.orgSlug}',
                          style: const TextStyle(color: Color(0xFF94A3B8), fontSize: 12.5)),
                      if (b.status == 'pending_approval') ...[
                        const SizedBox(height: 12),
                        Row(children: [
                          Expanded(
                            child: FilledButton.icon(
                              style: FilledButton.styleFrom(
                                  minimumSize: const Size(0, 40),
                                  backgroundColor: const Color(0xFF34D399),
                                  foregroundColor: const Color(0xFF052E16)),
                              onPressed: () => onAction(b, 'confirm'),
                              icon: const Icon(Icons.check, size: 18),
                              label: const Text('Confirm'),
                            ),
                          ),
                          const SizedBox(width: 10),
                          Expanded(
                            child: OutlinedButton.icon(
                              style: OutlinedButton.styleFrom(
                                  minimumSize: const Size(0, 40),
                                  side: const BorderSide(color: Color(0xFFF87171)),
                                  foregroundColor: const Color(0xFFF87171)),
                              onPressed: () => onAction(b, 'cancel'),
                              icon: const Icon(Icons.close, size: 18),
                              label: const Text('Cancel'),
                            ),
                          ),
                        ]),
                      ],
                    ]),
                  );
                },
              ),
      ),
    ]);
  }
}

class _CodesTab extends StatelessWidget {
  final List<BookingCode> codes;
  final VoidCallback onNew;

  const _CodesTab({required this.codes, required this.onNew});

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        Container(
          padding: const EdgeInsets.all(16),
          decoration: BoxDecoration(
            gradient: const LinearGradient(colors: [Color(0xFF312E81), Color(0xFF6D5CFF)]),
            borderRadius: BorderRadius.circular(18),
          ),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            const Text('Booking codes',
                style: TextStyle(fontWeight: FontWeight.w900, fontSize: 16, color: Colors.white)),
            const SizedBox(height: 6),
            const Text(
              'Every code opens your booking page inside the app — share the deep link, print the QR, '
              'or put the 8-character code in your bio. Customers can paste it anywhere in the app.',
              style: TextStyle(color: Colors.white70, fontSize: 12.5, height: 1.45),
            ),
            const SizedBox(height: 12),
            FilledButton.icon(
              style: FilledButton.styleFrom(
                  backgroundColor: Colors.white,
                  foregroundColor: const Color(0xFF312E81),
                  minimumSize: const Size(0, 44)),
              onPressed: onNew,
              icon: const Icon(Icons.add_circle_outline),
              label: const Text('Create new code'),
            ),
          ]),
        ),
        const SizedBox(height: 14),
        ...codes.map((c) => Container(
              margin: const EdgeInsets.only(bottom: 10),
              padding: const EdgeInsets.all(14),
              decoration: BoxDecoration(
                color: const Color(0xFF131A2B),
                borderRadius: BorderRadius.circular(16),
                border: Border.all(color: const Color(0xFF243048)),
              ),
              child: Row(children: [
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
                  decoration: BoxDecoration(
                    color: const Color(0xFF0B0F1A),
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(color: const Color(0xFF6D5CFF)),
                  ),
                  child: Text(c.code,
                      style: const TextStyle(
                          fontWeight: FontWeight.w900,
                          letterSpacing: 2,
                          fontSize: 14,
                          color: Color(0xFF93C5FD))),
                ),
                const SizedBox(width: 12),
                Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text(c.eventTypeName ?? c.label,
                      style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 13.5)),
                  Text('${c.scans} scans',
                      style: const TextStyle(color: Color(0xFF94A3B8), fontSize: 12)),
                ])),
                IconButton(
                  tooltip: 'Share',
                  onPressed: () => SharePlus.instance.share(ShareParams(
                      text: 'Book us on Aether: ${c.deepLink} (code ${c.code})')),
                  icon: const Icon(Icons.share, size: 20),
                ),
              ]),
            )),
      ],
    );
  }
}

class _StudioTab extends StatelessWidget {
  final String orgSlug;

  const _StudioTab({required this.orgSlug});

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        _StudioCard(
          icon: Icons.videocam,
          title: 'Post a video',
          subtitle: 'Vertical videos appear in the For You feed of every customer.',
          onTap: () => context.push('/console/$orgSlug/compose'),
        ),
        _StudioCard(
          icon: Icons.add_photo_alternate_outlined,
          title: 'Post a story',
          subtitle: '24-hour stories with a Book action on top.',
          onTap: () => context.push('/console/$orgSlug/compose?mode=story'),
        ),
        _StudioCard(
          icon: Icons.storefront_outlined,
          title: 'Profile & services',
          subtitle: 'Visible on the web back-office; changes sync to the app instantly.',
          onTap: () {
            ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
                content: Text('Manage profile details in the web back-office.')));
          },
        ),
      ],
    );
  }
}

class _StudioCard extends StatelessWidget {
  final IconData icon;
  final String title;
  final String subtitle;
  final VoidCallback onTap;

  const _StudioCard({
    required this.icon,
    required this.title,
    required this.subtitle,
    required this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      margin: const EdgeInsets.only(bottom: 12),
      child: ListTile(
        onTap: onTap,
        shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(16),
            side: const BorderSide(color: Color(0xFF243048))),
        tileColor: const Color(0xFF131A2B),
        leading: Container(
          width: 44,
          height: 44,
          decoration: BoxDecoration(
            color: const Color(0xFF6D5CFF).withOpacity(.15),
            borderRadius: BorderRadius.circular(12),
          ),
          child: Icon(icon, color: const Color(0xFF6D5CFF)),
        ),
        title: Text(title, style: const TextStyle(fontWeight: FontWeight.w800)),
        subtitle: Text(subtitle,
            style: const TextStyle(color: Color(0xFF94A3B8), fontSize: 12, height: 1.35)),
        trailing: const Icon(Icons.chevron_right, color: Color(0xFF94A3B8)),
      ),
    );
  }
}
