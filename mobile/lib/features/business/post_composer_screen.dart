/// Post composer: pick a video from the gallery and publish it to the feed,
/// or attach a story (24h). Businesses only; the backend enforces membership.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:image_picker/image_picker.dart';

import '../../core/aether_api.dart';
import '../../core/api_client.dart';

class PostComposerScreen extends ConsumerStatefulWidget {
  final String orgSlug;

  const PostComposerScreen({super.key, required this.orgSlug});

  @override
  ConsumerState<PostComposerScreen> createState() => _PostComposerScreenState();
}

class _PostComposerScreenState extends ConsumerState<PostComposerScreen> {
  final _caption = TextEditingController();
  XFile? _video;
  XFile? _thumbnail;
  bool _busy = false;
  bool _asStory = false;
  // --- Ad Post (business-only) fields (Directive 4) ---
  bool _asAd = false;
  final _ctaLabel = TextEditingController();
  final _ctaUrl = TextEditingController();
  final _promoText = TextEditingController();
  int _priceCents = 0;

  Future<void> _pickVideo() async {
    final picker = ImagePicker();
    final file = await picker.pickVideo(source: ImageSource.gallery);
    if (file != null) setState(() => _video = file);
  }

  Future<void> _pickThumbnail() async {
    final picker = ImagePicker();
    final file = await picker.pickImage(source: ImageSource.gallery, maxWidth: 1080);
    if (file != null) setState(() => _thumbnail = file);
  }

  Future<void> _publish() async {
    if (_video == null) {
      ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('Pick a video first.')));
      return;
    }
    setState(() => _busy = true);
    try {
      final api = ref.read(aetherApiProvider);
      final videoBytes = await _video!.readAsBytes();
      final thumbBytes = _thumbnail != null ? await _thumbnail!.readAsBytes() : null;
      if (_asStory) {
        await api.publishStory(widget.orgSlug,
            XFileLike(videoBytes, _video!.name),
            kind: _video!.name.toLowerCase().endsWith('.mp4') ? 'video' : 'image');
      } else if (_asAd && _ctaUrl.text.trim().isNotEmpty) {
        await api.publishAd(widget.orgSlug,
            XFileLike(videoBytes, _video!.name),
            thumbBytes != null ? XFileLike(thumbBytes, _thumbnail!.name) : null,
            caption: _caption.text.trim(),
            ctaLabel: _ctaLabel.text.trim().isEmpty ? 'Learn more' : _ctaLabel.text.trim(),
            ctaUrl: _ctaUrl.text.trim(),
            promoPriceCents: _priceCents,
            promoText: _promoText.text.trim());
      } else {
        await api.publishVideo(widget.orgSlug,
            XFileLike(videoBytes, _video!.name),
            thumbBytes != null ? XFileLike(thumbBytes, _thumbnail!.name) : null,
            caption: _caption.text.trim());
      }
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text(_asStory ? 'Story published — live for 24h!' : 'Video published to your feed!')));
      Navigator.of(context).pop();
    } on ApiException catch (e) {
      if (mounted) {
        setState(() => _busy = false);
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
      }
    }
  }

  @override
  void dispose() {
    _ctaLabel.dispose();
    _ctaUrl.dispose();
    _promoText.dispose();
    _caption.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('New post')),
      body: SingleChildScrollView(
        padding: const EdgeInsets.all(16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          SwitchListTile(
            value: _asStory,
            onChanged: (v) => setState(() => _asStory = v),

          SwitchListTile(
            value: _asAd,
            onChanged: (v) => setState(() => _asAd = v),
            title: const Text('Post as Ad'),
            subtitle: const Text('Business accounts: add a clickable CTA + price'),
            activeColor: const Color(0xFF6D5CFF),
          ),
          if (_asAd && !_asStory) ...[
            TextField(
              controller: _ctaLabel,
              decoration: const InputDecoration(labelText: 'CTA label (e.g. Book now)'),
            ),
            const SizedBox(height: 8),
            TextField(
              controller: _ctaUrl,
              decoration: const InputDecoration(labelText: 'CTA URL (business accounts only)'),
            ),
            const SizedBox(height: 8),
            TextField(
              controller: _promoText,
              decoration: const InputDecoration(labelText: 'Promo text (optional)'),
            ),
            const SizedBox(height: 8),
            TextField(
              keyboardType: TextInputType.number,
              onChanged: (v) => _priceCents = int.tryParse(v.replaceAll(',', '')) ?? 0,
              decoration: const InputDecoration(labelText: 'Promo price (cents)'),
            ),
            const SizedBox(height: 8),
          ],
            contentPadding: EdgeInsets.zero,
            title: const Text('Publish as story (24h)',
                style: TextStyle(fontWeight: FontWeight.w800)),
            subtitle: const Text('Stories show in the ring at the top of Discover.',
                style: TextStyle(color: Color(0xFF94A3B8), fontSize: 12.5)),
          ),
          const SizedBox(height: 8),

          // video picker
          GestureDetector(
            onTap: _pickVideo,
            child: Container(
              height: 170,
              alignment: Alignment.center,
              decoration: BoxDecoration(
                color: const Color(0xFF131A2B),
                borderRadius: BorderRadius.circular(18),
                border: Border.all(
                    color: _video != null ? const Color(0xFF6D5CFF) : const Color(0xFF243048),
                    width: _video != null ? 2 : 1),
              ),
              child: Column(mainAxisSize: MainAxisSize.min, children: [
                Icon(_video == null ? Icons.videocam_outlined : Icons.check_circle,
                    size: 40, color: const Color(0xFF6D5CFF)),
                const SizedBox(height: 10),
                Text(_video == null ? 'Tap to choose a video' : _video!.name,
                    style: const TextStyle(fontWeight: FontWeight.w700)),
                if (_video == null)
                  const Padding(
                    padding: EdgeInsets.only(top: 6),
                    child: Text('mp4 · mov · webm — up to 120 MB',
                        style: TextStyle(color: Color(0xFF94A3B8), fontSize: 12)),
                  ),
              ]),
            ),
          ),
          if (!_asStory) ...[
            const SizedBox(height: 12),
            OutlinedButton.icon(
              onPressed: _pickThumbnail,
              icon: const Icon(Icons.image_outlined, size: 18),
              label: Text(_thumbnail == null
                  ? 'Add a cover image (recommended)'
                  : 'Cover: ${_thumbnail!.name}'),
            ),
          ],
          const SizedBox(height: 14),
          TextField(
            controller: _caption,
            maxLines: 4,
            maxLength: 2200,
            decoration: const InputDecoration(
                hintText: 'Caption — what is this video about?'),
          ),
          const SizedBox(height: 16),
          FilledButton.icon(
            onPressed: _busy ? null : _publish,
            icon: _busy
                ? const SizedBox(width: 18, height: 18,
                    child: CircularProgressIndicator(strokeWidth: 2))
                : const Icon(Icons.send_rounded),
            label: Text(_asStory ? 'Publish story' : 'Publish video'),
          ),
        ]),
      ),
    );
  }
}
