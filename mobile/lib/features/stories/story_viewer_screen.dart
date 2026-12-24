/// Full-screen story viewer (Instagram-style) — progress bars, tap zones,
/// auto-advance, view tracking, book action.
library;

import 'package:cached_network_image/cached_network_image.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:video_player/video_player.dart';

import '../../core/aether_api.dart';
import '../../core/config.dart';
import '../../core/models.dart';

class StoryViewerScreen extends ConsumerStatefulWidget {
  final String slug;

  const StoryViewerScreen({super.key, required this.slug});

  @override
  ConsumerState<StoryViewerScreen> createState() => _StoryViewerScreenState();
}

class _StoryViewerScreenState extends ConsumerState<StoryViewerScreen> {
  Business? _business;
  List<Story> _stories = [];
  int _index = 0;
  VideoPlayerController? _video;
  bool _loading = true;
  bool _advanceQueued = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final api = ref.read(aetherApiProvider);
      final (biz, stories) = await api.orgStories(widget.slug);
      if (!mounted) return;
      setState(() {
        _business = biz;
        _stories = stories;
        _loading = false;
      });
      if (stories.isNotEmpty) _openStory(0);
    } catch (_) {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _openStory(int index) async {
    if (index >= _stories.length) {
      if (mounted) Navigator.of(context).pop();
      return;
    }
    setState(() => _index = index);
    final story = _stories[index];
    ref.read(aetherApiProvider).viewStory(story.id);

    _video?.dispose();
    _video = null;
    if (story.kind == 'video') {
      final ctrl =
          VideoPlayerController.networkUrl(Uri.parse(AetherConfig.mediaUrl(story.media)));
      _video = ctrl;
      await ctrl.initialize();
      if (!mounted) return;
      ctrl.play();
      setState(() {});
      // advance when video ends
      ctrl.addListener(() {
        if (ctrl.value.position >= ctrl.value.duration &&
            ctrl.value.duration > Duration.zero &&
            !_advanceQueued) {
          _advanceQueued = true;
          Future.delayed(const Duration(milliseconds: 120), () {
            _advanceQueued = false;
            if (mounted) _openStory(_index + 1);
          });
        }
      });
    }
    if (mounted) setState(() {});
  }

  void _next() => _openStory(_index + 1);
  void _prev() => _index > 0 ? _openStory(_index - 1) : null;

  @override
  void dispose() {
    _video?.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) {
      return const Scaffold(
          backgroundColor: Colors.black,
          body: Center(child: CircularProgressIndicator()));
    }
    if (_business == null || _stories.isEmpty) {
      return Scaffold(
        backgroundColor: Colors.black,
        appBar: AppBar(backgroundColor: Colors.transparent),
        body: const Center(
            child: Text('No active stories', style: TextStyle(color: Color(0xFF94A3B8)))),
      );
    }
    final story = _stories[_index];
    final biz = _business!;

    return Scaffold(
      backgroundColor: Colors.black,
      body: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTapUp: (details) {
          final wide = MediaQuery.of(context).size.width;
          if (details.localPosition.dx < wide / 3) {
            _prev();
          } else if (details.localPosition.dx > wide * 2 / 3) {
            _next();
          } else {
            final v = _video;
            if (v != null) v.value.isPlaying ? v.pause() : v.play();
          }
        },
        child: Stack(fit: StackFit.expand, children: [
          if (story.kind == 'video' && _video?.value.isInitialized == true)
            Center(
              child: AspectRatio(
                aspectRatio: _video!.value.aspectRatio,
                child: VideoPlayer(_video!),
              ),
            )
          else
            CachedNetworkImage(
              imageUrl: AetherConfig.mediaUrl(story.media),
              fit: BoxFit.cover,
              placeholder: (_, __) => Container(color: const Color(0xFF131A2B)),
              errorWidget: (_, __, ___) => Container(color: const Color(0xFF131A2B)),
            ),
          SafeArea(
            child: Column(children: [
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                child: Row(
                  children: [
                    for (var i = 0; i < _stories.length; i++)
                      Expanded(
                        child: Container(
                          height: 3,
                          margin: const EdgeInsets.symmetric(horizontal: 2),
                          decoration: BoxDecoration(
                            color: i < _index
                                ? Colors.white
                                : i == _index
                                    ? Colors.white70
                                    : Colors.white24,
                            borderRadius: BorderRadius.circular(3),
                          ),
                        ),
                      ),
                  ],
                ),
              ),
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 12),
                child: Row(children: [
                  CircleAvatar(
                      radius: 16,
                      backgroundColor: const Color(0xFF4F46E5),
                      child: Text(biz.name.isNotEmpty ? biz.name[0] : 'A',
                          style: const TextStyle(
                              color: Colors.white,
                              fontSize: 13,
                              fontWeight: FontWeight.w800))),
                  const SizedBox(width: 10),
                  Expanded(
                      child: Text(biz.name,
                          style: const TextStyle(fontWeight: FontWeight.w800))),
                  Text('${_index + 1}/${_stories.length}',
                      style: const TextStyle(color: Color(0xFF94A3B8), fontSize: 12)),
                  IconButton(
                    onPressed: () => Navigator.of(context).pop(),
                    icon: const Icon(Icons.close),
                  ),
                ]),
              ),
            ]),
          ),
          Align(
            alignment: Alignment.bottomCenter,
            child: SafeArea(
              child: Padding(
                padding: const EdgeInsets.all(18),
                child: Column(mainAxisSize: MainAxisSize.min, children: [
                  if (story.caption.isNotEmpty)
                    Container(
                      width: double.infinity,
                      margin: const EdgeInsets.only(bottom: 14),
                      padding: const EdgeInsets.all(14),
                      decoration: BoxDecoration(
                        color: Colors.black.withOpacity(.55),
                        borderRadius: BorderRadius.circular(14),
                      ),
                      child: Text(story.caption,
                          style: const TextStyle(fontSize: 14.5, height: 1.4)),
                    ),
                  if (story.eventTypeId != null)
                    SizedBox(
                      width: double.infinity,
                      child: FilledButton.icon(
                        onPressed: () =>
                            context.push('/book/${biz.slug}/${story.eventTypeId}'),
                        icon: const Icon(Icons.event_available),
                        label: const Text('Book this offer'),
                      ),
                    ),
                ]),
              ),
            ),
          ),
        ]),
      ),
    );
  }
}
