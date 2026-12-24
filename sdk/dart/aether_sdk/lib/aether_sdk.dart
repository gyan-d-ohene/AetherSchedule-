/// Official AetherSchedule SDK for Dart & Flutter.
///
/// ```dart
/// final aether = Aether(secretKey: 'sk_live_ab12cd34.deadbeef', baseUrl: 'https://api.example.com');
/// final me = await aether.me();
/// final slots = await aether.slots(eventTypeId, days: 7);
/// final booking = await aether.createBooking(eventTypeId, startIso,
///     attendeeName: 'Ada', attendeeEmail: 'ada@example.com');
/// ```
///
/// Mutating calls accept `idempotencyKey` (auto-generated when omitted).
/// `sk_test_` keys isolate mutations in the sandbox automatically.
library;

export 'src/aether.dart';
export 'src/errors.dart';
export 'src/models.dart';
