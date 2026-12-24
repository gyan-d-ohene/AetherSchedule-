/// Business profile page: header, services, reviews, posts, contact + Book CTA.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../core/aether_api.dart';
import '../../core/api_client.dart';
import '../../core/models.dart';
import '../../state/auth_controller.dart';
import 'widgets/business_header.dart';

class BusinessDetailScreen extends ConsumerStatefulWidget {
  final String slug;

  const BusinessDetailScreen({super.key, required this.slug});

  @override
  ConsumerState<BusinessDetailScreen> createState() => _BusinessDetailScreenState();
}

class _BusinessDetailScreenState extends ConsumerState<BusinessDetailScreen>
    with SingleTickerProviderStateMixin {
  late final TabController _tabs = TabController(length: 3, vsync: this);
  Business? _biz;
  List<Review> _reviews = [];
  bool _loading = true;
  bool _following = false;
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
      final biz = await api.businessDetail(widget.slug);
      List<Review> reviews = [];
      try {
        reviews = await api.reviews(widget.slug);
      } on ApiException {
        reviews = [];
      }
      if (mounted) {
        setState(() {
          _biz = biz;
          _reviews = reviews;
          _following = biz.following;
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

  Future<void> _toggleFollow() async {
    final api = ref.read(aetherApiProvider);
    final next = !_following;
    setState(() => _following = next);
    try {
      final server = await api.toggleFollow(widget.slug);
      if (server != _following && mounted) setState(() => _following = server);
    } on ApiException catch (e) {
      if (e.status == 401 && mounted) setState(() => _following = !next);
    }
  }

  @override
  void dispose() {
    _tabs.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) {
      return const Scaffold(
          body: Center(child: CircularProgressIndicator(color: Color(0xFF6D5CFF))));
    }
    if (_error != null || _biz == null) {
      return Scaffold(
        appBar: AppBar(),
        body: Center(child: Text(_error ?? 'Business not found')),
      );
    }
    final biz = _biz!;
    final authed = ref.watch(currentUserProvider) != null;

    return Scaffold(
      body: NestedScrollView(
        headerSliverBuilder: (_, innerBoxScrolled) => [
          SliverAppBar(
            expandedHeight: 190,
            pinned: true,
            flexibleSpace: FlexibleSpaceBar(
              background: BusinessHeader(business: biz),
            ),
            actions: [
              IconButton(
                tooltip: _following ? 'Unfollow' : 'Follow',
                onPressed: authed ? _toggleFollow : () => context.push('/login'),
                icon: Icon(_following ? Icons.favorite : Icons.favorite_border,
                    color: _following ? const Color(0xFFFF2D6C) : Colors.white),
              ),
            ],
          ),
        ],
        body: Column(children: [
          // action row
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 12, 16, 0),
            child: Row(children: [
              Expanded(
                child: FilledButton.icon(
                  onPressed: biz.services.isEmpty
                      ? null
                      : () => context.push('/book/${biz.slug}/${biz.services.first.id}'),
                  icon: const Icon(Icons.event_available),
                  label: const Text('Book now'),
                ),
              ),
              const SizedBox(width: 10),
              OutlinedButton.icon(
                onPressed: () => _openChat(context),
                icon: const Icon(Icons.chat_bubble_outline, size: 18),
                label: const Text('Chat'),
              ),
            ]),
          ),
          TabBar(
            controller: _tabs,
            tabs: const [
              Tab(text: 'Services'),
              Tab(text: 'Reviews'),
              Tab(text: 'About'),
            ],
          ),
          Expanded(
            child: TabBarView(controller: _tabs, children: [
              _ServicesTab(biz: biz),
              _ReviewsTab(reviews: _reviews, onRate: authed ? _postReview : null),
              _AboutTab(biz: biz),
            ]),
          ),
        ]),
      ),
    );
  }

  Future<void> _openChat(BuildContext context) async {
    final authed = ref.read(currentUserProvider) != null;
    if (!authed) {
      context.push('/login');
      return;
    }
    try {
      final api = ref.read(aetherApiProvider);
      final conv = await api.openConversation(widget.slug);
      if (mounted) context.push('/chat/${conv.id}');
    } on ApiException catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
      }
    }
  }

  Future<void> _postReview(int rating, String text) async {
    final api = ref.read(aetherApiProvider);
    await api.postReview(widget.slug, rating, text);
    if (mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('Thanks for your review!')));
      _load();
    }
  }
}

class _ServicesTab extends StatelessWidget {
  final Business biz;

  const _ServicesTab({required this.biz});

  @override
  Widget build(BuildContext context) {
    if (biz.services.isEmpty) {
      return const Center(
          child: Text('No bookable services listed yet.',
              style: TextStyle(color: Color(0xFF94A3B8))));
    }
    return ListView.separated(
      padding: const EdgeInsets.all(16),
      itemCount: biz.services.length,
      separatorBuilder: (_, __) => const SizedBox(height: 10),
      itemBuilder: (_, i) {
        final s = biz.services[i];
        return Container(
          padding: const EdgeInsets.all(14),
          decoration: BoxDecoration(
            color: const Color(0xFF131A2B),
            borderRadius: BorderRadius.circular(16),
            border: Border.all(color: const Color(0xFF243048)),
          ),
          child: Row(children: [
            Container(
              width: 6,
              height: 44,
              decoration: BoxDecoration(
                color: _colorFromHex(s.color),
                borderRadius: BorderRadius.circular(4),
              ),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(s.name, style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 14.5)),
                const SizedBox(height: 3),
                Text('${s.durationMinutes} min',
                    style: const TextStyle(color: Color(0xFF94A3B8), fontSize: 12.5)),
                if (s.priceLabel.isNotEmpty)
                  Text(s.priceLabel,
                      style: const TextStyle(color: Color(0xFF25F4EE), fontSize: 12.5,
                          fontWeight: FontWeight.w700)),
              ]),
            ),
            FilledButton(
              style: FilledButton.styleFrom(
                minimumSize: const Size(0, 40),
                padding: const EdgeInsets.symmetric(horizontal: 16),
              ),
              onPressed: () => context.push('/book/${biz.slug}/${s.id}'),
              child: const Text('Book'),
            ),
          ]),
        );
      },
    );
  }

  Color _colorFromHex(String hex) {
    try {
      return Color(int.parse(hex.replaceAll('#', '0xFF')));
    } catch (_) {
      return const Color(0xFF4F46E5);
    }
  }
}

class _ReviewsTab extends StatefulWidget {
  final List<Review> reviews;
  final Future<void> Function(int rating, String text)? onRate;

  const _ReviewsTab({required this.reviews, this.onRate});

  @override
  State<_ReviewsTab> createState() => _ReviewsTabState();
}

class _ReviewsTabState extends State<_ReviewsTab> {
  int _rating = 5;
  final _text = TextEditingController();

  @override
  void dispose() {
    _text.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        if (widget.onRate != null) ...[
          Container(
            padding: const EdgeInsets.all(14),
            decoration: BoxDecoration(
              color: const Color(0xFF131A2B),
              borderRadius: BorderRadius.circular(16),
              border: Border.all(color: const Color(0xFF243048)),
            ),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              const Text('Rate this business',
                  style: TextStyle(fontWeight: FontWeight.w800, fontSize: 14)),
              const SizedBox(height: 8),
              Row(
                children: List.generate(5, (i) {
                  return IconButton(
                    onPressed: () => setState(() => _rating = i + 1),
                    icon: Icon(
                      i < _rating ? Icons.star_rounded : Icons.star_border_rounded,
                      color: const Color(0xFFFBBF24), size: 28,
                    ),
                  );
                }),
              ),
              TextField(
                controller: _text,
                maxLines: 2,
                decoration: const InputDecoration(hintText: 'Share your experience…'),
              ),
              const SizedBox(height: 10),
              Align(
                alignment: Alignment.centerRight,
                child: FilledButton(
                  style: FilledButton.styleFrom(minimumSize: const Size(0, 42)),
                  onPressed: () async {
                    await widget.onRate!(_rating, _text.text.trim());
                    _text.clear();
                  },
                  child: const Text('Submit'),
                ),
              ),
            ]),
          ),
          const SizedBox(height: 16),
        ],
        if (widget.reviews.isEmpty)
          const Text('No reviews yet.', style: TextStyle(color: Color(0xFF94A3B8)))
        else
          ...widget.reviews.map((r) => Container(
                margin: const EdgeInsets.only(bottom: 10),
                padding: const EdgeInsets.all(14),
                decoration: BoxDecoration(
                  color: const Color(0xFF131A2B),
                  borderRadius: BorderRadius.circular(16),
                  border: Border.all(color: const Color(0xFF243048)),
                ),
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Row(children: [
                    Text(r.author, style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 13.5)),
                    const SizedBox(width: 8),
                    ...List.generate(5, (i) => Icon(
                          i < r.rating ? Icons.star_rounded : Icons.star_border_rounded,
                          size: 15, color: const Color(0xFFFBBF24),
                        )),
                  ]),
                  if (r.text.isNotEmpty) ...[
                    const SizedBox(height: 6),
                    Text(r.text, style: const TextStyle(height: 1.4)),
                  ],
                  if (r.reply.isNotEmpty) ...[
                    const SizedBox(height: 8),
                    Container(
                      padding: const EdgeInsets.all(10),
                      decoration: BoxDecoration(
                        color: const Color(0xFF1B2438),
                        borderRadius: BorderRadius.circular(10),
                      ),
                      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                        const Text('Reply from the business',
                            style: TextStyle(fontSize: 11.5, fontWeight: FontWeight.w700,
                                color: Color(0xFF25F4EE))),
                        const SizedBox(height: 3),
                        Text(r.reply, style: const TextStyle(fontSize: 13)),
                      ]),
                    ),
                  ],
                ]),
              )),
      ],
    );
  }
}

class _AboutTab extends StatelessWidget {
  final Business biz;

  const _AboutTab({required this.biz});

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        if (biz.about.isNotEmpty) ...[
          const Text('About', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 15)),
          const SizedBox(height: 6),
          Text(biz.about, style: const TextStyle(height: 1.5, color: Color(0xFFCBD5E1))),
          const SizedBox(height: 16),
        ],
        if (biz.addressLine.isNotEmpty || biz.city.isNotEmpty) ...[
          const Text('Location', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 15)),
          const SizedBox(height: 6),
          Text([biz.addressLine, biz.city, biz.country].where((s) => s.isNotEmpty).join(', '),
              style: const TextStyle(color: Color(0xFFCBD5E1))),
          const SizedBox(height: 16),
        ],
        if (biz.openingHours.isNotEmpty) ...[
          const Text('Opening hours', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 15)),
          const SizedBox(height: 6),
          Container(
            decoration: BoxDecoration(
              color: const Color(0xFF131A2B),
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: const Color(0xFF243048)),
            ),
            child: Column(children: [
              for (final h in biz.openingHours.take(14))
                Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
                  child: Row(children: [
                    Text((h['day'] ?? '').toString(),
                        style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 13)),
                    const Spacer(),
                    Text('${h['open'] ?? ''} — ${h['close'] ?? ''}',
                        style: const TextStyle(color: Color(0xFF94A3B8), fontSize: 13)),
                  ]),
                ),
            ]),
          ),
          const SizedBox(height: 16),
        ],
        if (biz.tags.isNotEmpty) ...[
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: biz.tags.map((t) => Chip(
                  label: Text(t, style: const TextStyle(fontSize: 12)),
                  backgroundColor: const Color(0xFF1B2438),
                  side: const BorderSide(color: Color(0xFF243048)),
                )).toList(),
          ),
          const SizedBox(height: 16),
        ],
        if (biz.phone.isNotEmpty)
          ListTile(
            contentPadding: EdgeInsets.zero,
            leading: const Icon(Icons.phone_outlined, color: Color(0xFF6D5CFF)),
            title: Text(biz.phone),
          ),
        if (biz.website.isNotEmpty)
          ListTile(
            contentPadding: EdgeInsets.zero,
            leading: const Icon(Icons.link_outlined, color: Color(0xFF6D5CFF)),
            title: Text(biz.website, style: const TextStyle(decoration: TextDecoration.underline)),
          ),
      ],
    );
  }
}
