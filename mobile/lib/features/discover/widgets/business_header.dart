/// Business profile header: cover, logo, name, rating, follower stats.
library;

import 'package:flutter/material.dart';

import '../../../core/models.dart';

class BusinessHeader extends StatelessWidget {
  final Business business;

  const BusinessHeader({super.key, required this.business});

  @override
  Widget build(BuildContext context) {
    final b = business;
    return Stack(fit: StackFit.expand, children: [
      if (b.cover.isNotEmpty)
        Image.network(b.cover, fit: BoxFit.cover,
            errorBuilder: (_, __, ___) => _GradientBackdrop(b))
      else
        _GradientBackdrop(b),
      Container(
        decoration: BoxDecoration(
          gradient: LinearGradient(
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
            colors: [Colors.black26, Colors.black.withOpacity(.75)],
          ),
        ),
      ),
      Positioned(
        left: 16,
        right: 16,
        bottom: 16,
        child: Row(crossAxisAlignment: CrossAxisAlignment.end, children: [
          Hero(
            tag: 'biz-logo-${b.slug}',
            child: Container(
              width: 62,
              height: 62,
              decoration: BoxDecoration(
                borderRadius: BorderRadius.circular(18),
                border: Border.all(color: Colors.white70, width: 2),
                gradient: const LinearGradient(colors: [Color(0xFF6D5CFF), Color(0xFF4F46E5)]),
              ),
              child: b.logo.isNotEmpty
                  ? ClipRRect(
                      borderRadius: BorderRadius.circular(16),
                      child: Image.network(b.logo, fit: BoxFit.cover,
                          errorBuilder: (_, __, ___) => const Icon(Icons.storefront, color: Colors.white)))
                  : const Icon(Icons.storefront, color: Colors.white),
            ),
          ),
          const SizedBox(width: 12),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start,
                mainAxisSize: MainAxisSize.min, children: [
              Row(children: [
                Flexible(child: Text(b.name,
                    style: const TextStyle(fontSize: 19, fontWeight: FontWeight.w900),
                    maxLines: 1, overflow: TextOverflow.ellipsis)),
                if (b.verified) ...[
                  const SizedBox(width: 5),
                  const Icon(Icons.verified, size: 17, color: Color(0xFF25F4EE)),
                ],
              ]),
              const SizedBox(height: 3),
              Text(
                [b.categoryLabel, b.city].where((s) => s.isNotEmpty).join(' · '),
                style: const TextStyle(color: Color(0xFFCBD5E1), fontSize: 13),
              ),
              const SizedBox(height: 6),
              Row(children: [
                const Icon(Icons.star_rounded, size: 16, color: Color(0xFFFBBF24)),
                const SizedBox(width: 3),
                Text(b.ratingAvg.toStringAsFixed(1),
                    style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 13.5)),
                Text('  (${b.ratingCount})',
                    style: const TextStyle(color: Color(0xFF94A3B8), fontSize: 12.5)),
                const SizedBox(width: 12),
                const Icon(Icons.favorite, size: 13, color: Color(0xFFFF2D6C)),
                const SizedBox(width: 3),
                Text('${b.followerCount}',
                    style: const TextStyle(color: Color(0xFF94A3B8), fontSize: 12.5)),
                const SizedBox(width: 12),
                Text('${b.postCount} posts',
                    style: const TextStyle(color: Color(0xFF94A3B8), fontSize: 12.5)),
              ]),
            ]),
          ),
        ]),
      ),
    ]);
  }
}

class _GradientBackdrop extends StatelessWidget {
  final Business b;

  const _GradientBackdrop(this.b);

  @override
  Widget build(BuildContext context) => Container(
        decoration: const BoxDecoration(
          gradient: LinearGradient(
            begin: Alignment.topLeft,
            end: Alignment.bottomRight,
            colors: [Color(0xFF312E81), Color(0xFF6D5CFF)],
          ),
        ),
        child: Center(
          child: Text(b.name.isNotEmpty ? b.name[0].toUpperCase() : 'A',
              style: TextStyle(
                fontSize: 64,
                fontWeight: FontWeight.w900,
                color: Colors.white.withOpacity(.35),
              )),
        ),
      );
}
