/// Environment + platform configuration for the Aether mobile app.
///
/// `AetherConfig` reads compile-time constants (`--dart-define`) with
/// sensible development defaults, so the same binary shape works for dev,
/// staging and production:
///
///   flutter run \
///     --dart-define=AETHER_BASE_URL=https://api.yourdomain.com \
///     --dart-define=AETHER_DEEP_LINK_HOST=link.yourdomain.com
library;

class AetherConfig {
  AetherConfig._();

  /// API origin (no trailing slash). Must serve /api/v1/mobile/*.
  static const String baseUrl = String.fromEnvironment(
    'AETHER_BASE_URL',
    defaultValue: 'http://10.0.2.2:8000', // Android emulator -> host machine
  );

  /// Deep-link scheme registered in AndroidManifest / Info.plist.
  static const String deepLinkScheme = 'aether';

  /// HTTPS host for universal links (must match /.well-known assets).
  static const String deepLinkHost = String.fromEnvironment(
    'AETHER_DEEP_LINK_HOST',
    defaultValue: 'link.aetherschedule.com',
  );

  /// App version shown on the settings screen.
  static const String appVersion = '5.0.0';

  /// Mobile API base.
  static const String apiBase = '$baseUrl/api/v1/mobile';

  /// Absolute URL for a media path returned by the backend
  /// (e.g. "mobile/videos/x.mp4" -> http://host/uploads/mobile/...).
  static String mediaUrl(String path) {
    if (path.isEmpty) return '';
    if (path.startsWith('http://') || path.startsWith('https://') || path.startsWith('/')) {
      return path.startsWith('/') ? '$baseUrl$path' : path;
    }
    return '$baseUrl/uploads/mobile/$path';
  }

  /// Deep link that opens the booking sheet for a code.
  static String bookDeepLink(String code) => '$deepLinkScheme://book/$code';

  /// Universal (https) link that opens the app on any device.
  static String universalLink(String code) => 'https://$deepLinkHost/b/$code';
}
