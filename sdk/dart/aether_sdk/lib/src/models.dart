/// Typed results for the common developer API payloads.
library;

class Org {
  final String id;
  final String name;
  final String slug;

  Org({required this.id, required this.name, required this.slug});

  factory Org.fromJson(Map<String, dynamic> j) =>
      Org(id: j['id']?.toString() ?? '', name: j['name'] ?? '', slug: j['slug'] ?? '');
}

class EventType {
  final String id;
  final String name;
  final int durationMinutes;
  final String? description;
  final String? slug;

  EventType({required this.id, required this.name, required this.durationMinutes,
      this.description, this.slug});

  factory EventType.fromJson(Map<String, dynamic> j) => EventType(
        id: j['id']?.toString() ?? '',
        name: j['name'] ?? '',
        durationMinutes: (j['duration_minutes'] as num?)?.toInt() ?? 30,
        description: j['description'],
        slug: j['slug'],
      );
}

class Booking {
  final String id;
  final String status;
  final String start;
  final String? end;
  final Map<String, dynamic> raw;

  Booking({required this.id, required this.status, required this.start,
      this.end, required this.raw});

  factory Booking.fromJson(Map<String, dynamic> j) => Booking(
        id: j['id']?.toString() ?? '',
        status: j['status'] ?? '',
        start: j['start'] ?? j['starts_at'] ?? '',
        end: j['end'] ?? j['ends_at'],
        raw: j,
      );
}

class UsageSnapshot {
  final int calls;
  final int errors;
  final Map<String, dynamic> raw;

  UsageSnapshot({required this.calls, required this.errors, required this.raw});

  factory UsageSnapshot.fromJson(Map<String, dynamic> j) => UsageSnapshot(
        calls: (j['calls'] as num?)?.toInt() ?? 0,
        errors: (j['errors'] as num?)?.toInt() ?? 0,
        raw: j,
      );
}
