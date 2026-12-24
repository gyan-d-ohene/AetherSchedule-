/// The Aether API client (pure Dart — works in Flutter and server-side Dart).
library;

import 'dart:async';
import 'dart:convert';
import 'dart:math';

import 'package:http/http.dart' as http;

import 'errors.dart';
import 'models.dart';

const String sdkVersion = '5.0.0';
const String apiVersion = '2026-12-01';

class Aether {
  final String secretKey;
  final String baseUrl;
  final int maxRetries;
  final Duration timeout;
  final http.Client _http;

  /// True for sk_test_/pk_test_ credentials — the sandbox isolates mutations.
  final bool testMode;

  Aether({
    required this.secretKey,
    this.baseUrl = 'http://localhost:8000',
    this.maxRetries = 2,
    this.timeout = const Duration(seconds: 20),
    http.Client? client,
  })  : _http = client ?? http.Client(),
        testMode = secretKey.startsWith('sk_test_') || secretKey.startsWith('pk_test_') {
    if (secretKey.isEmpty) {
      throw ArgumentError('secretKey required (sk_live_… / sk_test_… / aoat_… / amcp_…)');
    }
  }

  String get _root => '${baseUrl.replaceAll(RegExp(r'/+$'), '')}/api/v1/dev';

  Map<String, String> get _headers => {
        'Authorization': 'Bearer $secretKey',
        'Aether-Version': apiVersion,
        'User-Agent': 'aether-sdk-dart/$sdkVersion',
        'Content-Type': 'application/json',
      };

  Future<dynamic> _request(String method, String path,
      {Map<String, dynamic>? body,
      Map<String, String>? query,
      String? idempotencyKey}) async {
    var url = '$_root${path.startsWith('/') ? path : '/$path'}';
    if (query != null && query.isNotEmpty) {
      url += Uri(queryParameters: query.map((k, v) => MapEntry(k, v.toString()))).toString();
    }
    final headers = {..._headers};
    if (idempotencyKey != null && method.toUpperCase() == 'POST') {
      headers['Idempotency-Key'] = idempotencyKey;
    }

    var attempt = 0;
    while (true) {
      http.Response res;
      try {
        res = await _http
            .send(http.Request(method.toUpperCase(), Uri.parse(url))
              ..headers.addAll(headers)
              ..bodyBytes = utf8.encode(jsonEncode(body ?? {})))
            .then((r) async => http.Response.fromStream(r))
            .timeout(timeout);
      } on TimeoutException {
        if (attempt < maxRetries) {
          attempt += 1;
          await Future.delayed(Duration(milliseconds: 400 * attempt));
          continue;
        }
        rethrow;
      }

      if (res.statusCode == 429 && attempt < maxRetries) {
        final retryAfter = double.tryParse(res.headers['retry-after'] ?? '1') ?? 1;
        await Future.delayed(Duration(milliseconds: (min(5000, retryAfter * 1000)).toInt()));
        attempt += 1;
        continue;
      }
      if (res.statusCode >= 500 && attempt < maxRetries) {
        await Future.delayed(Duration(milliseconds: 500 * (1 << attempt)));
        attempt += 1;
        continue;
      }

      if (res.statusCode >= 400) {
        Map<String, dynamic> err = {};
        try {
          err = ((jsonDecode(res.body) as Map)['error'] ?? {}) as Map<String, dynamic>;
        } catch (_) {}
        throw AetherError(
          res.statusCode,
          err['code'] ?? 'internal_error',
          err['message'] ?? res.body,
          err['details'],
        );
      }
      if (res.statusCode == 204 || res.body.isEmpty) return <String, dynamic>{};
      return jsonDecode(res.body);
    }
  }

  // ------------------------------------------------------------------ meta
  Future<Map<String, dynamic>> me() async =>
      Map<String, dynamic>.from(await _request('GET', '/me'));

  Future<Map<String, dynamic>> meta() async =>
      Map<String, dynamic>.from(await _request('GET', '/meta'));

  Future<Map<String, dynamic>> status() async =>
      Map<String, dynamic>.from(await _request('GET', '/status'));

  // ------------------------------------------------------------ event types
  Future<List<EventType>> listEventTypes({int pageSize = 50, String? cursor}) async {
    final data = await _request('GET', '/event-types', query: {
      'page_size': pageSize,
      if (cursor != null) 'cursor': cursor,
    });
    final items = (data['items'] as List?) ?? const [];
    return items
        .map((e) => EventType.fromJson(Map<String, dynamic>.from(e)))
        .toList();
  }

  Future<EventType> createEventType(String name, {int durationMinutes = 30}) async {
    final data = await _request('POST', '/event-types',
        body: {'name': name, 'duration_minutes': durationMinutes},
        idempotencyKey: _autoIdem());
    return EventType.fromJson(Map<String, dynamic>.from(data['event_type'] ?? data));
  }

  // ----------------------------------------------------------------- slots
  Future<Map<String, dynamic>> slots(String eventTypeId,
      {int? days, String? from, String? to, int? durationMinutes}) async {
    final data = await _request('GET', '/slots', query: {
      'event_type_id': eventTypeId,
      if (days != null) 'days': days,
      if (from != null) 'from': from,
      if (to != null) 'to': to,
      if (durationMinutes != null) 'duration_minutes': durationMinutes,
    });
    return Map<String, dynamic>.from(data);
  }

  // --------------------------------------------------------------- bookings
  Future<Booking> createBooking(String eventTypeId, String start,
      {required String attendeeEmail,
      String attendeeName = '',
      String? timezone,
      Map<String, dynamic>? answers}) async {
    final data = await _request('POST', '/bookings/create',
        body: {
          'event_type_id': eventTypeId,
          'start': start,
          'attendee': {
            'email': attendeeEmail,
            'name': attendeeName,
            if (timezone != null) 'timezone': timezone,
          },
          if (answers != null) 'answers': answers,
          'source': 'dart_sdk',
        },
        idempotencyKey: _autoIdem());
    return Booking.fromJson(Map<String, dynamic>.from(data['booking'] ?? data));
  }

  Future<Booking> getBooking(String bookingId) async {
    final data = await _request('GET', '/bookings/$bookingId');
    return Booking.fromJson(Map<String, dynamic>.from(data['booking'] ?? data));
  }

  Future<Booking> rescheduleBooking(String bookingId, String newStart) async {
    final data = await _request('POST', '/bookings/$bookingId/reschedule',
        body: {'start': newStart}, idempotencyKey: _autoIdem());
    return Booking.fromJson(Map<String, dynamic>.from(data['booking'] ?? data));
  }

  Future<void> cancelBooking(String bookingId, {String reason = ''}) async {
    await _request('POST', '/bookings/$bookingId/cancel',
        body: {'reason': reason}, idempotencyKey: _autoIdem());
  }

  // ------------------------------------------------------------------ usage
  Future<UsageSnapshot> usage() async {
    final data = await _request('GET', '/usage');
    return UsageSnapshot.fromJson(Map<String, dynamic>.from(data['month'] ?? data));
  }

  // ------------------------------------------------------ scheduling links
  Future<Map<String, dynamic>> createSchedulingLink(String eventTypeId,
      {int maxUses = 0, String? expiresAt}) async {
    final data = await _request('POST', '/scheduling-links',
        body: {
          'event_type_id': eventTypeId,
          'max_uses': maxUses,
          if (expiresAt != null) 'expires_at': expiresAt,
        },
        idempotencyKey: _autoIdem());
    return Map<String, dynamic>.from(data);
  }

  String _autoIdem() {
    final rand = Random.secure();
    final bytes = List<int>.generate(12, (_) => rand.nextInt(256));
    return 'sdk-dart-${bytes.map((b) => b.toRadixString(16).padLeft(2, '0')).join()}';
  }

  void close() => _http.close();
}
