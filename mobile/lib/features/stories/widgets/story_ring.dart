/// Story ring (avatar circles with unseen-gradient) for Discover.
library;

import 'package:cached_network_image/cached_network_image.dart';
import 'package:flutter/material.dart';

import '../../../core/models.dart';
import '../story_viewer_screen.dart';

class StoryRing extends StatelessWidget {
  final List<StoryRingItem> items;

  const StoryRing({super.key, required this.items});

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      height: 92,
      child: ListView.separated(
        scrollDirection: Axis.horizontal,
        itemCount: items.length,
        separatorBuilder: (_, __) => const SizedBox(width: 12),
        itemBuilder: (_, i) {
          final item = items[i];
          return _RingItem(item: item);
        },
      ),
    );
  }
}

class _RingItem extends StatelessWidget {
  final StoryRingItem item;

  const _RingItem({required this.item});

  @override
  Widget build(BuildContext context) {
    final b = item.business;
    return GestureDetector(
      onTap: () {
        Navigator.of(context).push(PageRouteBuilder(
          transitionDuration: const Duration(milliseconds: 260),
          pageBuilder: (_, __, ___) => StoryViewerScreen(slug: b.slug),
          transitionsBuilder: (_, animation, __, child) =>
              FadeTransition(opacity: animation, child: child),
        ));
      },
      child: SizedBox(
        width: 66,
        child: Column(children: [
          Container(
            width: 64,
            height: 64,
            padding: const EdgeInsets.all(2.5),
            decoration: BoxDecoration(
              shape: BoxShape.circle,
              gradient: item.allSeen
                  ? const LinearGradient(colors: [Color(0xFF243048), Color(0xFF243048)])
                  : const LinearGradient(
                      colors: [Color(0xFFFF2D6C), Color(0xFFFFB86B), Color(0xFF25F4EE)]),
            ),
            child: Container(
              padding: const EdgeInsets.all(2),
              decoration: const BoxDecoration(shape: BoxShape.circle, color: Color(0xFF0B0F1A)),
              child: ClipOval(
                child: b.logo.isNotEmpty
                    ? CachedNetworkImage(imageUrl: b.logo, fit: BoxFit.cover,
                        errorWidget: (_, __, ___) => const _Fallback())
                    : const _Fallback(),
              ),
            ),
          ),
          const SizedBox(height: 5),
          Text(b.name,
              maxLines: 1, overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 10.5, fontWeight: FontWeight.w600)),
        ]),
      ),
    );
  }
}

class _Fallback extends StatelessWidget {
  const _Fallback();

  @override
  Widget build(BuildContext context) => Container(
        color: const Color(0xFF4F46E5),
        child: const Icon(Icons.storefront, color: Colors.white, size: 20),
      );
}
