/// Animated follow/unfollow pill used in the feed rail and business pages.
library;

import 'package:flutter/material.dart';

class FollowPill extends StatelessWidget {
  final bool following;
  final VoidCallback onTap;
  final double size;

  const FollowPill({super.key, required this.following, required this.onTap, this.size = 30});

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: onTap,
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 220),
        curve: Curves.easeOutBack,
        width: size,
        height: size,
        decoration: BoxDecoration(
          color: following ? Colors.white12 : const Color(0xFFFF2D6C),
          shape: BoxShape.circle,
        ),
        child: Icon(
          following ? Icons.check_rounded : Icons.add_rounded,
          size: size * .7,
          color: Colors.white,
        ),
      ),
    );
  }
}
