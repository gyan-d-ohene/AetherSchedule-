/// Deep-link ingestion: custom scheme (aether://book/CODE) + universal links
/// (https://host/b/CODE) + pasted text codes ("paste anywhere" redemption).
library;

import 'dart:async';

import 'package:app_links/app_links.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'config.dart';

/// A resolved in-app destination handed over by a link.
class DeepTarget {
  final String code; // booking code (may be empty for business targets)
  final String? orgSlug; // direct business target
  final String raw;

  const DeepTarget({this.code = '', this.orgSlug, required this.raw});
}

class DeepLinkService {
  final Ref ref;
  StreamSubscription? _sub;
  final _controller = StreamController<DeepTarget>.broadcast();

  DeepLinkService(this.ref);

  Stream<DeepTarget> get stream => _controller.stream;

  /// Regex mirrors backend CODE_RE: 8 chars, no 0/O/1/I/L lookalikes.
  static final _codeRegex = RegExp(r'(?:aether://book/|/b/)?\b([A-HJ-NP-Z2-9]{8})\b');

  void start() {
    final links = AppLinks();
    _sub = links.allUriLinkStream.listen(_handleUri, onError: (_) {});
  }

  void stop() {
    _sub?.cancel();
    _controller.close();
  }

  void _handleUri(Uri uri) {
    final target = parseUri(uri);
    if (target != null) _controller.add(target);
  }

  /// Parse a URI into a DeepTarget (or null if it is not ours).
  DeepTarget? parseUri(Uri uri) {
    // custom scheme: aether://book/<code> | aether://business/<slug>
    if (uri.scheme == AetherConfig.deepLinkScheme && uri.host.isNotEmpty) {
      if (uri.host == 'book') {
        return DeepTarget(code: uri.pathSegments.firstOrNull ?? '', raw: uri.toString());
      }
      if (uri.host == 'business') {
        return DeepTarget(orgSlug: uri.pathSegments.firstOrNull, raw: uri.toString());
      }
      return null;
    }
    // universal links: https://<host>/b/<code> or https://<host>/book/<slug>
    if ((uri.scheme == 'https') && uri.host == AetherConfig.deepLinkHost) {
      final segs = uri.pathSegments;
      if (segs.length >= 2 && segs.first == 'b') {
        return DeepTarget(code: segs[1], raw: uri.toString());
      }
      if (segs.length >= 2 && segs.first == 'book') {
        return DeepTarget(orgSlug: segs[1], raw: uri.toString());
      }
    }
    // any https URL containing /b/<code> (shared web links)
    if (uri.scheme == 'https' && segsHasCode(uri)) {
      return DeepTarget(code: extractCode(uri.toString()) ?? '', raw: uri.toString());
    }
    return null;
  }

  bool segsHasCode(Uri uri) => extractCode(uri.toString()) != null;

  /// Extract a booking code out of arbitrary shared text (SMS, DM, bio).
  static String? extractCode(String text) {
    final m = _codeRegex.firstMatch(text.toUpperCase());
    return m?.group(1);
  }
}

extension _FirstOrNull<T> on List<T> {
  T? get firstOrNull => isEmpty ? null : first;
}

final deepLinkStreamProvider = StreamProvider<DeepTarget>((ref) {
  final service = DeepLinkService(ref);
  service.start();
  ref.onDispose(service.stop);
  return service.stream;
});
