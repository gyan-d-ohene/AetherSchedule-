/// TikTok-style discovery feed: full-screen vertical pager of business videos
/// with like / comment / share / follow and a Book action wired to the
/// attached service. Only businesses (organizations) can publish here.
library;

import 'package:cached_network_image/cached_network_image.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:share_plus/share_plus.dart';
import 'package:video_player/video_player.dart';

import '../../core/aether_api.dart';
import '../../core/config.dart';
import '../../core/models.dart';
import '../../state/auth_controller.dart';
import '../redeem/code_redeem.dart';
import 'widgets/comments_sheet.dart';
import 'widgets/follow_button.dart';

final feedTabProvider = StateProvider<String>((ref) => 'for_you');

class FeedScreen extends ConsumerStatefulWidget {
  const FeedScreen({super.key});

  @override
  ConsumerState<FeedScreen> createState() => _FeedScreenState();
}

class _FeedScreenState extends ConsumerState<FeedScreen> {
  final PageController _pageController = PageController();
  List<VideoPost> _posts = [];
  int? _nextOffset;
  bool _loading = false;
  String _loadedTab = 'for_you';
  final Set<String> _viewed = {};

  @override
  void initState() {
    super.initState();
    _load(reset: true);
  }

  Future<void> _load({bool reset = false}) async {
    if (_loading) return;
    setState(() => _loading = true);
    try {
      final api = ref.read(aetherApiProvider);
      final tab = ref.read(feedTabProvider);
      final page = await api.feed(
          tab: tab, offset: reset ? 0 : (_nextOffset ?? 0));
      setState(() {
        _loadedTab = page.tab;
        if (reset || tab != _loadedTab) {
          _posts = page.items;
        } else {
          final seen = _posts.map((p) => p.id).toSet();
          _posts.addAll(page.items.where((p) => !seen.contains(p.id)));
        }
        _nextOffset = page.nextOffset;
        _loading = false;
      });
    } catch (_) {
      if (mounted) setState(() => _loading = false);
    }
  }

  void _onPageChanged(int index) {
    // impression tracking + infinite pagination trigger
    if (index >= _posts.length - 2) _load();
    final post = index < _posts.length ? _posts[index] : null;
    if (post != null && _viewed.add(post.id)) {
      ref.read(aetherApiProvider).trackView(post.id, surface: _loadedTab);
    }
  }

  @override
  void dispose() {
    _pageController.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final tab = ref.watch(feedTabProvider);
    final user = ref.watch(currentUserProvider);

    return Scaffold(
      backgroundColor: Colors.black,
      body: Stack(children: [
        if (_posts.isEmpty)
          Center(
            child: _loading
                ? const CircularProgressIndicator()
                : _EmptyFeed(tab: tab, onRetry: () => _load(reset: true)),
          )
        else
          PageView.builder(
            controller: _pageController,
            scrollDirection: Axis.vertical,
            onPageChanged: _onPageChanged,
            itemCount: _posts.length,
            itemBuilder: (context, index) => _FeedPageItem(
              key: ValueKey(_posts[index].id),
              post: _posts[index],
              onRefreshBusiness: () => _load(reset: true),
            ),
          ),
        // top tabs
        SafeArea(
          child: Align(
            alignment: Alignment.topCenter,
            child: Row(mainAxisSize: MainAxisSize.min, children: [
              _TabPill(label: 'Following', selected: tab == 'following', onTap: () {
                ref.read(feedTabProvider.state).state = 'following';
                _posts = [];
                _nextOffset = null;
                _load(reset: true);
              }),
              const SizedBox(width: 20),
              _TabPill(label: 'For you', selected: tab == 'for_you', onTap: () {
                ref.read(feedTabProvider.state).state = 'for_you';
                _posts = [];
                _nextOffset = null;
                _load(reset: true);
              }),
            ]),
          ),
        ),
        // search + redeem entry points
        SafeArea(
          child: Align(
            alignment: Alignment.topRight,
            child: Padding(
              padding: const EdgeInsets.only(top: 6, right: 12),
              child: Row(mainAxisSize: MainAxisSize.min, children: [
                IconButton(
                  onPressed: () => context.push('/discover'),
                  icon: const Icon(Icons.search, size: 26),
                ),
                if (user != null)
                  IconButton(
                    tooltip: 'Have a code?',
                    onPressed: () => CodeRedeemSheet.show(context),
                    icon: const Icon(Icons.confirmation_number_outlined, size: 24),
                  ),
              ]),
            ),
          ),
        ),
      ]),
    );
  }
}

class _TabPill extends StatelessWidget {
  final String label;
  final bool selected;
  final VoidCallback onTap;

  const _TabPill({required this.label, required this.selected, required this.onTap});

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: onTap,
      child: AnimatedDefaultTextStyle(
        duration: const Duration(milliseconds: 180),
        style: TextStyle(
          color: selected ? Colors.white : Colors.white.withOpacity(.55),
          fontSize: 16,
          fontWeight: selected ? FontWeight.w800 : FontWeight.w500,
          shadows: const [Shadow(blurRadius: 12, color: Colors.black54)],
        ),
        child: Text(label),
      ),
    );
  }
}

class _EmptyFeed extends StatelessWidget {
  final String tab;
  final VoidCallback onRetry;

  const _EmptyFeed({required this.tab, required this.onRetry});

  @override
  Widget build(BuildContext context) {
    return Column(mainAxisSize: MainAxisSize.min, children: [
      const Icon(Icons.video_collection_outlined, size: 56, color: Color(0xFF6D5CFF)),
      const SizedBox(height: 14),
      Text(
        tab == 'following' ? 'Follow businesses to fill this feed' : 'No videos yet',
        style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 17),
      ),
      const SizedBox(height: 6),
      const Padding(
        padding: EdgeInsets.symmetric(horizontal: 40),
        child: Text(
          'Businesses you follow post here. Discover them in the Discover tab.',
          textAlign: TextAlign.center,
          style: TextStyle(color: Color(0xFF94A3B8)),
        ),
      ),
      const SizedBox(height: 18),
      FilledButton(
        style: FilledButton.styleFrom(minimumSize: const Size(160, 44)),
        onPressed: onRetry,
        child: const Text('Refresh'),
      ),
    ]);
  }
}

class _FeedPageItem extends ConsumerStatefulWidget {
  final VideoPost post;
  final VoidCallback onRefreshBusiness;

  const _FeedPageItem({super.key, required this.post, required this.onRefreshBusiness});

  @override
  ConsumerState<_FeedPageItem> createState() => _FeedPageItemState();
}

class _FeedPageItemState extends ConsumerState<_FeedPageItem> {
  VideoPlayerController? _player;
  bool _muted = true;
  bool _liked = false;
  int _likes = 0;
  bool _following = false;
  bool _playFailed = false;

  @override
  void initState() {
    super.initState();
    _liked = widget.post.liked;
    _likes = widget.post.likes;
    _following = widget.post.following;
    _initPlayer();
  }

  void _initPlayer() {
    final url = AetherConfig.mediaUrl(widget.post.video);
    if (url.isEmpty) return;
    final controller = VideoPlayerController.networkUrl(Uri.parse(url));
    _player = controller;
    controller.initialize().then((_) {
      if (!mounted) return;
      setState(() {});
      controller.setVolume(0); // start muted; tap unmutes
      controller.setLooping(true);
      controller.play();
    }).catchError((_) {
      if (mounted) setState(() => _playFailed = true);
    });
  }

  void _toggleMute() {
    final p = _player;
    if (p == null) return;
    setState(() => _muted = !_muted);
    p.setVolume(_muted ? 0 : 1);
  }

  void _toggleLike() async {
    final api = ref.read(aetherApiProvider);
    // optimistic flip with spring animation
    setState(() {
      _liked = !_liked;
      _likes += _liked ? 1 : -1;
    });
    HapticFeedback.lightImpact();
    try {
      final serverLiked = await api.toggleLike(widget.post.id);
      if (serverLiked != _liked && mounted) {
        setState(() {
          _liked = serverLiked;
          _likes += serverLiked ? 1 : -1;
        });
      }
    } catch (_) {
      // keep optimistic state; next refresh resyncs
    }
  }

  void _toggleFollow() async {
    final api = ref.read(aetherApiProvider);
    final next = !_following;
    setState(() => _following = next);
    try {
      final server = await api.toggleFollow(widget.post.business.slug);
      if (server != _following && mounted) setState(() => _following = server);
    } catch (_) {}
  }

  void _share() async {
    final api = ref.read(aetherApiProvider);
    try {
      final (_, text) = await api.share(widget.post.id);
      await SharePlus.instance.share(ShareParams(text: text));
    } catch (_) {}
  }

  void _book() {
    context.push('/book/${widget.post.business.slug}/${widget.post.eventTypeId}');
    ref.read(aetherApiProvider).trackView(widget.post.id, watchedSeconds: 1, surface: 'book_click');
  }

  void _openComments() {
    showCommentsSheet(context, widget.post.id);
  }

  @override
  void dispose() {
    _player?.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final biz = widget.post.business;
    return GestureDetector(
      onTap: () {
        final p = _player;
        if (p == null) return;
        p.value.isPlaying ? p.pause() : p.play();
      },
      child: Stack(fit: StackFit.expand, children: [
        // video or thumbnail fallback
        if (_player != null && _player!.value.isInitialized && !_playFailed)
          FittedBox(
            fit: BoxFit.cover,
            child: SizedBox(
              width: _player!.value.size.width,
              height: _player!.value.size.height,
              child: VideoPlayer(_player!),
            ),
          )
        else
          CachedNetworkImage(
            imageUrl: AetherConfig.mediaUrl(widget.post.thumbnail),
            fit: BoxFit.cover,
            placeholder: (_, __) => Container(color: const Color(0xFF131A2B)),
            errorWidget: (_, __, ___) => Container(color: const Color(0xFF131A2B)),
          ),

        // gradient scrims
        Container(
          decoration: BoxDecoration(
            gradient: LinearGradient(
              begin: Alignment.topCenter,
              end: Alignment.center,
              colors: [Colors.black.withOpacity(.45), Colors.transparent],
            ),
          ),
        ),
        Align(
          alignment: Alignment.bottomCenter,
          child: Container(
            height: 340,
            decoration: BoxDecoration(
              gradient: LinearGradient(
                begin: Alignment.bottomCenter,
                end: Alignment.topCenter,
                colors: [Colors.black.withOpacity(.72), Colors.transparent],
              ),
            ),
          ),
        ),

        // mute indicator
        Positioned(
          top: 96,
          right: 16,
          child: _player != null && _player!.value.isInitialized
              ? IconButton(
                  onPressed: _toggleMute,
                  icon: Icon(_muted ? Icons.volume_off : Icons.volume_up, color: Colors.white))
              : const SizedBox.shrink(),
        ),

        // right action rail
        Positioned(
          right: 12,
          bottom: 130,
          child: Column(children: [
            _ActionAvatar(logo: biz.logo, onTap: () => context.push('/business/${biz.slug}')),
            const SizedBox(height: 8),
            FollowPill(following: _following, onTap: _toggleFollow),
            const SizedBox(height: 18),
            _LikeHeart(liked: _liked, count: _likes, onTap: _toggleLike),
            const SizedBox(height: 18),
            _RailAction(icon: Icons.chat_bubble, label: '${widget.post.comments}', onTap: _openComments),
            const SizedBox(height: 18),
            _RailAction(icon: Icons.reply, label: '${widget.post.shares}', onTap: _share),
            if (widget.post.bookable) ...[
              const SizedBox(height: 20),
              _BookButton(onTap: _book),
            ],
          ]),
        ),

        // bottom info block
        Positioned(
          left: 16,
          right: 86,
          bottom: 34,
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            GestureDetector(
              onTap: () => context.push('/business/${biz.slug}'),
              child: Row(children: [
                Text('@${biz.slug}',
                    style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 15.5)),
                if (biz.verified) ...[
                  const SizedBox(width: 4),
                  const Icon(Icons.verified, size: 15, color: Color(0xFF25F4EE)),
                ],
              ]),
            ),
            const SizedBox(height: 6),
            Text(widget.post.caption,
                style: const TextStyle(fontSize: 14.5, height: 1.35, color: Colors.white),
                maxLines: 3,
                overflow: TextOverflow.ellipsis),
            const SizedBox(height: 6),
            Row(children: [
              const Icon(Icons.storefront_outlined, size: 13, color: Color(0xFF94A3B8)),
              const SizedBox(width: 4),
              Text('${biz.name} · ${biz.categoryLabel}',
                  style: const TextStyle(color: Color(0xFFCBD5E1), fontSize: 12.5)),
            ]),
            if (widget.post.bookable) ...[
              const SizedBox(height: 6),
              Text('Tap Book to see ${biz.name} — services open in the app.',
                  style: const TextStyle(color: Color(0xFF25F4EE), fontSize: 12.5)),
            ],
          ]),
        ),
      ]),
    );
  }
}

class _ActionAvatar extends StatelessWidget {
  final String logo;
  final VoidCallback onTap;

  const _ActionAvatar({required this.logo, required this.onTap});

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: onTap,
      child: Container(
        width: 46,
        height: 46,
        decoration: BoxDecoration(
          shape: BoxShape.circle,
          border: Border.all(color: Colors.white70, width: 1.6),
        ),
        child: ClipOval(
          child: logo.isNotEmpty
              ? CachedNetworkImage(
                  imageUrl: logo,
                  fit: BoxFit.cover,
                  errorWidget: (_, __, ___) => const _AvatarFallback(),
                )
              : const _AvatarFallback(),
        ),
      ),
    );
  }
}

class _AvatarFallback extends StatelessWidget {
  const _AvatarFallback();

  @override
  Widget build(BuildContext context) => Container(
        color: const Color(0xFF4F46E5),
        child: const Icon(Icons.storefront, color: Colors.white, size: 22),
      );
}

class _LikeHeart extends StatefulWidget {
  final bool liked;
  final int count;
  final VoidCallback onTap;

  const _LikeHeart({required this.liked, required this.count, required this.onTap});

  @override
  State<_LikeHeart> createState() => _LikeHeartState();
}

class _LikeHeartState extends State<_LikeHeart> with SingleTickerProviderStateMixin {
  late final AnimationController _ctrl = AnimationController(
      vsync: this, duration: const Duration(milliseconds: 350), value: 1);
  late final Animation<double> _scale = Tween(begin: 1.0, end: 1.45)
      .chain(CurveTween(curve: Curves.elasticOut))
      .animate(_ctrl);

  @override
  Widget build(BuildContext context) {
    return Column(children: [
      GestureDetector(
        onTap: () {
          widget.onTap();
          _ctrl.forward(from: 0.55);
        },
        child: ScaleTransition(
          scale: _scale,
          child: Icon(
            widget.liked ? Icons.favorite : Icons.favorite_border,
            color: widget.liked ? const Color(0xFFFF2D6C) : Colors.white,
            size: 34,
          ),
        ),
      ),
      const SizedBox(height: 4),
      Text('${_formatCount(widget.count)}',
          style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600)),
    ]);
  }
}

class _RailAction extends StatelessWidget {
  final IconData icon;
  final String label;
  final VoidCallback onTap;

  const _RailAction({required this.icon, required this.label, required this.onTap});

  @override
  Widget build(BuildContext context) {
    return Column(children: [
      IconButton(onPressed: onTap, icon: Icon(icon, size: 30, color: Colors.white)),
      Text(label, style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600)),
    ]);
  }
}

class _BookButton extends StatelessWidget {
  final VoidCallback onTap;

  const _BookButton({required this.onTap});

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: onTap,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 11),
        decoration: BoxDecoration(
          gradient: const LinearGradient(colors: [Color(0xFF6D5CFF), Color(0xFF4F46E5)]),
          borderRadius: BorderRadius.circular(24),
          boxShadow: [
            BoxShadow(color: const Color(0xFF6D5CFF).withOpacity(.45), blurRadius: 18),
          ],
        ),
        child: const Row(children: [
          Icon(Icons.event_available, size: 18, color: Colors.white),
          SizedBox(width: 6),
          Text('Book',
              style: TextStyle(color: Colors.white, fontWeight: FontWeight.w800, fontSize: 15)),
        ]),
      ),
    );
  }
}

String _formatCount(int n) {
  if (n >= 1000000) return '${(n / 1000000).toStringAsFixed(1)}M';
  if (n >= 1000) return '${(n / 1000).toStringAsFixed(1)}K';
  return '$n';
}
