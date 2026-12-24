# aether_sdk (Dart)

Official AetherSchedule SDK for Dart and Flutter. Same credential model as the
Python/TypeScript SDKs (`sk_live_*` / `sk_test_*` secret keys, `aoat_*` OAuth
tokens, `amcp_*` connectors).

```dart
import 'package:aether_sdk/aether_sdk.dart';

final aether = Aether(secretKey: 'sk_live_ab12cd34.deadbeef', baseUrl: 'https://api.example.com');

final me = await aether.me();
final slots = await aether.slots(eventTypeId, days: 7);
final booking = await aether.createBooking(
  eventTypeId,
  slots['slots'][0]['start'],
  attendeeEmail: 'ada@example.com',
  attendeeName: 'Ada',
);
await aether.cancelBooking(booking.id, reason: 'client cancel');
```

Test-mode keys isolate all mutations in the sandbox. Mutating calls send
idempotency keys automatically; retries handle 429 (Retry-After) and 5xx with
exponential backoff.
