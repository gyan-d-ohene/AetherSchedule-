/// Discover: search businesses, category filters, story ring, featured grid.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:shimmer/shimmer.dart';

import '../../core/aether_api.dart';
import '../../core/api_client.dart';
import '../../core/models.dart';
import '../../state/auth_controller.dart';
import '../redeem/code_redeem.dart';
import '../stories/widgets/story_ring.dart';

class DiscoverScreen extends ConsumerStatefulWidget {
  const DiscoverScreen({super.key});

  @override
  ConsumerState<DiscoverScreen> createState() => _DiscoverScreenState();
}

class _DiscoverScreenState extends ConsumerState<DiscoverScreen> {
  final _searchCtrl = TextEditingController();
  String _category = '';
  SearchResults? _results;
  DiscoverHome? _home;
  bool _loading = true;
  bool _searching = false;
  Timer? _debounce;

  @override
  void initState() {
    super.initState();
    _bootstrap();
  }

  Future<void> _bootstrap() async {
    try {
      final api = ref.read(aetherApiProvider);
      final home = await api.discoverHome();
      if (mounted) setState(() => _home = home);
    } on ApiException {
      // network issue: featured sections stay empty, search still available
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  void _onSearchChanged(String value) {
    _debounce?.cancel();
    _debounce = Timer(const Duration(milliseconds: 380), () => _runSearch());
  }

  Future<void> _runSearch() async {
    final q = _searchCtrl.text.trim();
    setState(() => _searching = true);
    try {
      final api = ref.read(aetherApiProvider);
      final results = await api.search(q, category: _category);
      if (mounted) setState(() => _results = results);
    } on ApiException catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
      }
    } finally {
      if (mounted) setState(() => _searching = false);
    }
  }

  @override
  void dispose() {
    _searchCtrl.dispose();
    _debounce?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final authed = ref.watch(currentUserProvider) != null;
    final home = _home;
    final showSearchMode = _searchCtrl.text.trim().isNotEmpty || _category.isNotEmpty;

    return Scaffold(
      appBar: AppBar(
        title: const Text('Discover'),
        actions: [
          IconButton(
            tooltip: 'Have a code?',
            icon: const Icon(Icons.confirmation_number_outlined),
            onPressed: () => CodeRedeemOpener.open(context, ref),
          ),
        ],
      ),
      body: RefreshIndicator(
        onRefresh: _bootstrap,
        child: ListView(
          physics: const AlwaysScrollableScrollPhysics(),
          padding: const EdgeInsets.fromLTRB(16, 4, 16, 32),
          children: [
            TextField(
              controller: _searchCtrl,
              onChanged: _onSearchChanged,
              decoration: InputDecoration(
                hintText: 'Search businesses, services, cities…',
                prefixIcon: const Icon(Icons.search),
                suffixIcon: _searching
                    ? const Padding(padding: EdgeInsets.all(12),
                        child: SizedBox(width: 18, height: 18,
                            child: CircularProgressIndicator(strokeWidth: 2)))
                    : (_searchCtrl.text.isEmpty
                        ? const SizedBox.shrink()
                        : IconButton(
                            icon: const Icon(Icons.close),
                            onPressed: () {
                              _searchCtrl.clear();
                              setState(() => _results = null);
                            },
                          )),
              ),
            ),
            const SizedBox(height: 14),

            // category chips
            if (home != null)
              SizedBox(
                height: 40,
                child: ListView.separated(
                  scrollDirection: Axis.horizontal,
                  itemCount: home.categories.length,
                  separatorBuilder: (_, __) => const SizedBox(width: 8),
                  itemBuilder: (_, i) {
                    final c = home.categories[i];
                    final selected = _category == c.key;
                    return ChoiceChip(
                      label: Text(c.label),
                      selected: selected,
                      onSelected: (_) {
                        setState(() => _category = selected ? '' : c.key);
                        _runSearch();
                      },
                      selectedColor: const Color(0xFF6D5CFF),
                      backgroundColor: const Color(0xFF131A2B),
                      labelStyle: TextStyle(
                        color: selected ? Colors.white : const Color(0xFF94A3B8),
                        fontWeight: FontWeight.w600,
                      ),
                      side: const BorderSide(color: Color(0xFF243048)),
                    );
                  },
                ),
              ),
            const SizedBox(height: 8),

            if (showSearchMode) ...[
              _SearchResultsSection(results: _results, searching: _searching),
            ] else ...[
              // story ring
              if (home != null && home.ring.isNotEmpty && authed) ...[
                StoryRing(items: home.ring),
                const SizedBox(height: 22),
              ],

              if (home != null && home.featured.isNotEmpty) ...[
                const Text('Featured businesses',
                    style: TextStyle(fontSize: 17, fontWeight: FontWeight.w800)),
                const SizedBox(height: 12),
                _FeaturedGrid(businesses: home.featured),
                const SizedBox(height: 22),
                const Text('Trending on Aether',
                    style: TextStyle(fontSize: 17, fontWeight: FontWeight.w800)),
                const SizedBox(height: 12),
                SizedBox(
                  height: 110,
                  child: ListView.separated(
                    scrollDirection: Axis.horizontal,
                    itemCount: home.trending.length,
                    separatorBuilder: (_, __) => const SizedBox(width: 10),
                    itemBuilder: (_, i) => _TrendingCard(post: home.trending[i]),
                  ),
                ),
              ],

              if (_loading) ...[
                const SizedBox(height: 8),
                Shimmer.fromColors(
                  baseColor: const Color(0xFF131A2B),
                  highlightColor: const Color(0xFF1B2438),
                  child: Column(children: [
                    Container(height: 110, decoration: BoxDecoration(
                        color: Colors.white, borderRadius: BorderRadius.circular(16))),
                    const SizedBox(height: 12),
                    Container(height: 110, decoration: BoxDecoration(
                        color: Colors.white, borderRadius: BorderRadius.circular(16))),
                  ]),
                ),
              ],
            ],
          ],
        ),
      ),
    );
  }
}

/// Redeem entry used from Discover (post-auth; anonymous -> login).
class CodeRedeemOpener {
  static void open(BuildContext context, WidgetRef ref) {
    final authed = ref.read(currentUserProvider) != null;
    if (!authed) {
      context.push('/login');
      return;
    }
    showModalBottomSheet(
        context: context, builder: (_) => const CodeRedeemSheet());
  }
}

class _SearchResultsSection extends StatelessWidget {
  final SearchResults? results;
  final bool searching;

  const _SearchResultsSection({required this.results, required this.searching});

  @override
  Widget build(BuildContext context) {
    if (searching && results == null) {
      return const Center(child: Padding(padding: EdgeInsets.all(24),
          child: CircularProgressIndicator()));
    }
    final r = results;
    if (r == null) return const SizedBox.shrink();
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Text('Businesses (${r.businesses.length})',
          style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w700)),
      const SizedBox(height: 10),
      if (r.businesses.isEmpty)
        const Text('No businesses matched.',
            style: TextStyle(color: Color(0xFF94A3B8)))
      else
        ...r.businesses.map((b) => Padding(
              padding: const EdgeInsets.only(bottom: 10),
              child: BusinessListTile(business: b),
            )),
      if (r.posts.isNotEmpty) ...[
        const SizedBox(height: 16),
        Text('Videos', style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w700)),
        const SizedBox(height: 10),
        SizedBox(
          height: 200,
          child: ListView.separated(
            scrollDirection: Axis.horizontal,
            itemCount: r.posts.length,
            separatorBuilder: (_, __) => const SizedBox(width: 10),
            itemBuilder: (_, i) => _TrendingCard(post: r.posts[i], wide: true),
          ),
        ),
      ],
    ]);
  }
}

class _FeaturedGrid extends StatelessWidget {
  final List<Business> businesses;

  const _FeaturedGrid({required this.businesses});

  @override
  Widget build(BuildContext context) {
    return Column(
      children: businesses
          .map((b) => Padding(
                padding: const EdgeInsets.only(bottom: 10),
                child: BusinessListTile(business: b),
              ))
          .toList(),
    );
  }
}

class _TrendingCard extends StatelessWidget {
  final VideoPost post;
  final bool wide;

  const _TrendingCard({required this.post, this.wide = false});

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: () => context.push('/business/${post.business.slug}'),
      child: Container(
        width: wide ? 150 : 110,
        decoration: BoxDecoration(
          borderRadius: BorderRadius.circular(16),
          border: Border.all(color: const Color(0xFF243048)),
        ),
        child: ClipRRect(
          borderRadius: BorderRadius.circular(15),
          child: Stack(fit: StackFit.expand, children: [
            Image.network(
              post.thumbnail,
              fit: BoxFit.cover,
              errorBuilder: (_, __, ___) => Container(color: const Color(0xFF131A2B)),
            ),
            Align(
              alignment: Alignment.bottomLeft,
              child: Container(
                padding: const EdgeInsets.all(8),
                decoration: const BoxDecoration(
                  gradient: LinearGradient(
                    begin: Alignment.bottomCenter,
                    end: Alignment.topCenter,
                    colors: [Colors.black87, Colors.transparent],
                  ),
                ),
                child: Column(crossAxisAlignment: CrossAxisAlignment.start,
                    mainAxisSize: MainAxisSize.min, children: [
                  Text('@${post.business.slug}',
                      maxLines: 1, overflow: TextOverflow.ellipsis,
                      style: const TextStyle(fontSize: 11, fontWeight: FontWeight.w700)),
                  Text('${post.views} views',
                      style: const TextStyle(fontSize: 10, color: Color(0xFFCBD5E1))),
                ]),
              ),
            ),
          ]),
        ),
      ),
    );
  }
}

/// Shared business row tile.
class BusinessListTile extends StatelessWidget {
  final Business business;

  const BusinessListTile({super.key, required this.business});

  @override
  Widget build(BuildContext context) {
    final b = business;
    return GestureDetector(
      onTap: () => context.push('/business/${b.slug}'),
      child: Container(
        padding: const EdgeInsets.all(12),
        decoration: BoxDecoration(
          color: const Color(0xFF131A2B),
          borderRadius: BorderRadius.circular(16),
          border: Border.all(color: const Color(0xFF243048)),
        ),
        child: Row(children: [
          Hero(
            tag: 'biz-logo-${b.slug}',
            child: Container(
              width: 54,
              height: 54,
              decoration: BoxDecoration(
                borderRadius: BorderRadius.circular(14),
                gradient: const LinearGradient(colors: [Color(0xFF6D5CFF), Color(0xFF4F46E5)]),
              ),
              child: b.logo.isNotEmpty
                  ? ClipRRect(
                      borderRadius: BorderRadius.circular(14),
                      child: Image.network(b.logo, fit: BoxFit.cover,
                          errorBuilder: (_, __, ___) => _Letter(b)),
                    )
                  : _Letter(b),
            ),
          ),
          const SizedBox(width: 12),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Row(children: [
                Flexible(child: Text(b.name,
                    style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 14.5),
                    maxLines: 1, overflow: TextOverflow.ellipsis)),
                if (b.verified) ...[
                  const SizedBox(width: 4),
                  const Icon(Icons.verified, size: 14, color: Color(0xFF25F4EE)),
                ],
              ]),
              const SizedBox(height: 3),
              Text(
                [b.categoryLabel, b.city, b.priceRange].where((s) => s.isNotEmpty).join(' · '),
                style: const TextStyle(color: Color(0xFF94A3B8), fontSize: 12),
                maxLines: 1, overflow: TextOverflow.ellipsis,
              ),
              const SizedBox(height: 4),
              Row(children: [
                const Icon(Icons.star_rounded, size: 14, color: Color(0xFFFBBF24)),
                const SizedBox(width: 3),
                Text(b.ratingAvg.toStringAsFixed(1),
                    style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700)),
                const SizedBox(width: 6),
                Text('(${b.ratingCount})',
                    style: const TextStyle(fontSize: 11.5, color: Color(0xFF94A3B8))),
                const SizedBox(width: 12),
                const Icon(Icons.favorite, size: 12, color: Color(0xFFFF2D6C)),
                const SizedBox(width: 3),
                Text('${b.followerCount}',
                    style: const TextStyle(fontSize: 11.5, color: Color(0xFF94A3B8))),
              ]),
            ]),
          ),
          const Icon(Icons.chevron_right, color: Color(0xFF94A3B8)),
        ]),
      ),
    );
  }
}

class _Letter extends StatelessWidget {
  final Business b;

  const _Letter(this.b);

  @override
  Widget build(BuildContext context) => Center(
        child: Text(b.name.isNotEmpty ? b.name[0].toUpperCase() : 'A',
            style: const TextStyle(fontSize: 22, fontWeight: FontWeight.w800, color: Colors.white)),
      );
}
