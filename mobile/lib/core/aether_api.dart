/// Typed access to the mobile backend (apps.mobile).
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'api_client.dart';
import 'models.dart';

class AetherApi {
  final ApiClient client;

  AetherApi(this.client);

  // ------------------------------------------------------------------ auth
  Future<(AppUser, List<OrgRole>)> login(String email, String password) async {
    final data = await client.post('/auth/login', body: {
      'email': email,
      'password': password,
      'remember': true,
    });
    return _sessionPayload(data);
  }

  Future<(AppUser, List<OrgRole>)> register(
      String email, String password, String fullName) async {
    await client.post('/auth/register', body: {
      'email': email,
      'password': password,
      'full_name': fullName,
      'tos_accepted': true,
      'privacy_accepted': true,
    });
    // auto-login after registration
    return login(email, password);
  }

  Future<(AppUser, List<OrgRole>)> session() async {
    final data = await client.get('/auth/session');
    return _sessionPayload(data);
  }

  Future<void> logout() async {
    try {
      await client.post('/auth/logout', body: {});
    } on ApiException {
      // session already gone — clear locally regardless
    }
    await client.store.clear();
  }

  (AppUser, List<OrgRole>) _sessionPayload(dynamic data) {
    final user = AppUser.fromJson((data['user'] ?? {}) as Map<String, dynamic>);
    final orgs = ((data['mode'] ?? const {})['orgs'] as List?)
            ?.map((e) => OrgRole.fromJson(e as Map<String, dynamic>))
            .toList() ??
        const <OrgRole>[];
    return (user, orgs);
  }

  // -------------------------------------------------------------- discover
  Future<DiscoverHome> discoverHome() async {
    final data = await client.get('/discover/home');
    return DiscoverHome(
      categories: (data['categories'] as List?)
              ?.map((e) => CategoryOption.fromJson(e as Map<String, dynamic>))
              .toList() ??
          const [],
      featured: (data['featured_businesses'] as List?)
              ?.map((e) => Business.fromJson(e as Map<String, dynamic>))
              .toList() ??
          const [],
      trending: (data['trending_posts'] as List?)
              ?.map((e) => VideoPost.fromJson(e as Map<String, dynamic>))
              .toList() ??
          const [],
      ring: (data['story_ring'] as List?)
              ?.map((e) => StoryRingItem.fromJson(e as Map<String, dynamic>))
              .toList() ??
          const [],
    );
  }

  Future<SearchResults> search(String query,
      {String category = '', String city = ''}) async {
    final data = await client.get('/discover/search', query: {
      if (query.isNotEmpty) 'q': query,
      if (category.isNotEmpty) 'category': category,
      if (city.isNotEmpty) 'city': city,
    });
    return SearchResults(
      businesses: (data['businesses'] as List?)
              ?.map((e) => Business.fromJson(e as Map<String, dynamic>))
              .toList() ??
          const [],
      posts: (data['posts'] as List?)
              ?.map((e) => VideoPost.fromJson(e as Map<String, dynamic>))
              .toList() ??
          const [],
    );
  }

  // ----------------------------------------------------------------- feed
  Future<FeedPage> feed({required String tab, int offset = 0}) async {
    final data = await client.get('/feed/videos', query: {
      'tab': tab,
      'offset': offset,
      'page_size': 6,
    });
    return FeedPage(
      items: (data['items'] as List?)
              ?.map((e) => VideoPost.fromJson(e as Map<String, dynamic>))
              .toList() ??
          const [],
      nextOffset: (data['next_offset'] as num?)?.toInt(),
      tab: data['tab'] ?? tab,
    );
  }

  Future<bool> toggleLike(String postId) async {
    final data = await client.post('/posts/$postId/like', body: {});
    return data['liked'] == true;
  }

  Future<void> trackView(String postId, {int watchedSeconds = 0, String surface = 'for_you'}) async {
    try {
      await client.post('/posts/$postId/view',
          body: {'watched_seconds': watchedSeconds, 'surface': surface});
    } on ApiException {
      // impression tracking is best-effort
    }
  }

  Future<(String, String)> share(String postId) async {
    final data = await client.post('/posts/$postId/share', body: {});
    return (data['deep_link'] ?? '', data['share_text'] ?? '');
  }

  Future<List<PostComment>> comments(String postId, {int page = 1}) async {
    final data = await client.get('/posts/$postId/comments',
        query: {'page': page, 'page_size': 30});
    return (data['items'] as List?)
            ?.map((e) => PostComment.fromJson(e as Map<String, dynamic>))
            .toList() ??
        const [];
  }

  Future<PostComment> addComment(String postId, String text) async {
    final data = await client.post('/posts/$postId/comments', body: {'text': text});
    return PostComment.fromJson((data['comment'] ?? {}) as Map<String, dynamic>);
  }

  // --------------------------------------------------------------- stories
  Future<List<StoryRingItem>> storyRing() async {
    final data = await client.get('/stories');
    return (data['ring'] as List?)
            ?.map((e) => StoryRingItem.fromJson(e as Map<String, dynamic>))
            .toList() ??
        const [];
  }

  Future<(Business, List<Story>)> orgStories(String slug) async {
    final data = await client.get('/businesses/$slug/stories');
    return (
      Business.fromJson((data['org'] ?? {}) as Map<String, dynamic>),
      (data['stories'] as List?)
              ?.map((e) => Story.fromJson(e as Map<String, dynamic>))
              .toList() ??
          const []
    );
  }

  Future<void> viewStory(String storyId) async {
    try {
      await client.post('/stories/$storyId/view', body: {});
    } on ApiException {
      // best-effort
    }
  }

  // -------------------------------------------------------------- business
  Future<Business> businessDetail(String slug) async {
    final data = await client.get('/businesses/$slug');
    return Business.fromJson(data as Map<String, dynamic>);
  }

  Future<bool> toggleFollow(String slug) async {
    final data = await client.post('/businesses/$slug/follow', body: {});
    return data['following'] == true;
  }

  Future<List<Review>> reviews(String slug, {int page = 1}) async {
    final data = await client.get('/businesses/$slug/reviews',
        query: {'page': page, 'page_size': 20});
    return (data['items'] as List?)
            ?.map((e) => Review.fromJson(e as Map<String, dynamic>))
            .toList() ??
        const [];
  }

  Future<void> postReview(String slug, int rating, String text) async {
    await client.post('/businesses/$slug/review', body: {'rating': rating, 'text': text});
  }

  // ----------------------------------------------------------------- chat
  Future<List<Conversation>> conversations() async {
    final data = await client.get('/chat/conversations');
    return (data['items'] as List?)
            ?.map((e) => Conversation.fromJson(e as Map<String, dynamic>))
            .toList() ??
        const [];
  }

  Future<Conversation> openConversation(String orgSlug) async {
    final data = await client.post('/chat/conversations', body: {'org_slug': orgSlug});
    return Conversation.fromJson((data['conversation'] ?? {}) as Map<String, dynamic>);
  }

  Future<List<ChatMessage>> messages(String convId, {int page = 1}) async {
    final data = await client.get('/chat/conversations/$convId/messages',
        query: {'page': page, 'page_size': 40});
    return (data['items'] as List?)
            ?.map((e) => ChatMessage.fromJson(e as Map<String, dynamic>))
            .toList() ??
        const [];
  }

  Future<ChatMessage> sendMessage(String convId,
      {String kind = 'text', String text = '', Map<String, dynamic>? payload}) async {
    final data = await client.post('/chat/conversations/$convId/messages',
        body: {'kind': kind, 'text': text, if (payload != null) 'payload': payload});
    return ChatMessage.fromJson((data['message'] ?? {}) as Map<String, dynamic>);
  }

  Future<void> markRead(String convId) => client.post('/chat/conversations/$convId/read', body: {});

  // -------------------------------------------------------------- bookings
  Future<List<BookingItem>> myBookings({String scope = ''}) async {
    final data = await client.get('/bookings', query: {if (scope.isNotEmpty) 'status': scope});
    return (data['items'] as List?)
            ?.map((e) => BookingItem.fromJson(e as Map<String, dynamic>))
            .toList() ??
        const [];
  }

  Future<List<SlotDay>> slots(String eventTypeId, {int days = 10}) async {
    final data = await client.get('/event-types/$eventTypeId/slots', query: {'days': days});
    final slots = (data['slots'] as List?) ?? const [];
    // engine returns slots grouped or flat; group by start date
    final byDay = <String, List<String>>{};
    for (final s in slots) {
      final start = s is Map ? (s['start'] ?? s['start_at'] ?? '') : '';
      final day = start.toString().split('T').first;
      (byDay[day] ??= []).add(start.toString());
    }
    final daysList = byDay.entries
        .map((e) => SlotDay(date: e.key, times: e.value..sort()))
        .toList()
      ..sort((a, b) => a.date.compareTo(b.date));
    return daysList;
  }

  Future<BookingItem> createBooking(String eventTypeId, String start,
      {String timezone = 'UTC'}) async {
    final data = await client.post('/bookings/create',
        body: {'event_type_id': eventTypeId, 'start': start, 'timezone': timezone});
    final b = data is Map ? data['booking'] ?? data : null;
    if (b is Map && b['id'] != null) {
      return BookingItem.fromJson(Map<String, dynamic>.from(b));
    }
    // engine envelope differs; synthesize a minimal item for the success sheet
    return BookingItem(
      id: '',
      orgSlug: data is Map ? ((data['org'] ?? const {})['slug'] ?? '') : '',
      orgName: '',
      eventTypeName: '',
      start: start,
      status: data is Map ? (data['status'] ?? 'pending_approval') : 'pending_approval',
    );
  }

  Future<void> cancelBooking(String bookingId, {String reason = 'Cancelled in app'}) =>
      client.post('/bookings/$bookingId/cancel', body: {'reason': reason});

  // ------------------------------------------------------------ deep links
  Future<BookingCodeResolved?> resolveCode(String text) async {
    try {
      final data = await client.post('/link/resolve', body: {'text': text});
      return BookingCodeResolved.fromJson(data as Map<String, dynamic>);
    } on ApiException catch (e) {
      if (e.status == 404) return null;
      rethrow;
    }
  }

  // -------------------------------------------------------- notifications
  Future<List<AppNotification>> notifications({int page = 1}) async {
    final data = await client.get('/notifications', query: {'page': page});
    return (data['items'] as List?)
            ?.map((e) => AppNotification.fromJson(e as Map<String, dynamic>))
            .toList() ??
        const [];
  }

  Future<void> readAllNotifications() => client.post('/notifications/read-all', body: {});

  Future<void> registerDevice(String token, {String platform = 'android'}) =>
      client.post('/devices', body: {'token': token, 'platform': platform, 'app_version': '5.0.0'});

  // ----------------------------------------------------- business console
  Future<BusinessDashboard> dashboard(String slug) async {
    final data = await client.get('/business/$slug/dashboard');
    return BusinessDashboard.fromJson(data as Map<String, dynamic>);
  }

  Future<List<BookingItem>> orgAppointments(String slug, {String scope = 'upcoming'}) async {
    final data = await client.get('/business/$slug/appointments', query: {'scope': scope});
    return (data['items'] as List?)
            ?.map((e) => BookingItem.fromJson(e as Map<String, dynamic>))
            .toList() ??
        const [];
  }

  Future<void> appointmentAction(String slug, String bookingId, String action) =>
      client.post('/business/$slug/appointments/$bookingId/action', body: {'action': action});

  Future<List<BookingCode>> myCodes(String slug) async {
    final data = await client.get('/business/$slug/codes');
    return (data['items'] as List?)
            ?.map((e) => BookingCode.fromJson(e as Map<String, dynamic>))
            .toList() ??
        const [];
  }

  Future<BookingCode> createCode(String slug, {String? eventTypeId, String label = ''}) async {
    final data = await client.post('/business/$slug/codes',
        body: {if (eventTypeId != null) 'event_type_id': eventTypeId, 'label': label});
    return BookingCode.fromJson((data['code'] ?? {}) as Map<String, dynamic>);
  }

  Future<dynamic> publishVideo(String slug, XFileLike video, XFileLike? thumbnail,
      {String caption = '', String? eventTypeId, int durationSeconds = 0}) async {
    return client.upload('/business/$slug/posts', {
      'video': MultipartFile.fromBytes(video.bytes, filename: video.name),
      if (thumbnail != null)
        'thumbnail': MultipartFile.fromBytes(thumbnail.bytes, filename: thumbnail.name),
    }, fields: {
      'caption': caption,
      if (eventTypeId != null) 'event_type_id': eventTypeId,
      'duration_seconds': durationSeconds,
    });
  }

  /// Ad Post (BUSINESS-ONLY, Directive 4): clickable CTA + pricing metadata.
  Future<dynamic> publishAd(String slug, XFileLike video, XFileLike? thumbnail,
      {String caption = '', String ctaLabel = 'Learn more',
      String ctaUrl = '', int promoPriceCents = 0,
      String promoCurrency = 'USD', String promoText = '',
      int durationSeconds = 0}) async {
    return client.upload('/business/$slug/ads', {
      'video': MultipartFile.fromBytes(video.bytes, filename: video.name),
      if (thumbnail != null)
        'thumbnail': MultipartFile.fromBytes(thumbnail.bytes, filename: thumbnail.name),
    }, fields: {
      'caption': caption,
      'cta_label': ctaLabel,
      'cta_url': ctaUrl,
      'promo_price_cents': promoPriceCents,
      'promo_currency': promoCurrency,
      'promo_text': promoText,
      'duration_seconds': durationSeconds,
    });
  }

  Future<dynamic> publishStory(String slug, XFileLike media, {String kind = 'image'}) async {
    return client.upload('/business/$slug/story', {
      'media': MultipartFile.fromBytes(media.bytes, filename: media.name),
    }, fields: {'kind': kind});
  }

  Future<void> updateBusinessProfile(String slug, Map<String, dynamic> body) =>
      client.patch('/business/$slug/profile', body: body);
}

/// Minimal file abstraction so features can pass picked files without
/// depending on image_picker types here.
class XFileLike {
  final List<int> bytes;
  final String name;

  const XFileLike(this.bytes, this.name);
}

class DiscoverHome {
  final List<CategoryOption> categories;
  final List<Business> featured;
  final List<VideoPost> trending;
  final List<StoryRingItem> ring;

  const DiscoverHome({
    required this.categories,
    required this.featured,
    required this.trending,
    required this.ring,
  });
}

class CategoryOption {
  final String key;
  final String label;

  const CategoryOption({required this.key, required this.label});

  factory CategoryOption.fromJson(Map<String, dynamic> json) =>
      CategoryOption(key: json['key'] ?? '', label: json['label'] ?? '');
}

class SearchResults {
  final List<Business> businesses;
  final List<VideoPost> posts;

  const SearchResults({required this.businesses, required this.posts});
}

class FeedPage {
  final List<VideoPost> items;
  final int? nextOffset;
  final String tab;

  const FeedPage({required this.items, this.nextOffset, required this.tab});
}

class PostComment {
  final int id;
  final String text;
  final String author;
  final String createdAt;

  const PostComment({required this.id, this.text = '', this.author = '', this.createdAt = ''});

  factory PostComment.fromJson(Map<String, dynamic> json) => PostComment(
        id: (json['id'] as num?)?.toInt() ?? 0,
        text: json['text'] ?? '',
        author: json['author'] ?? '',
        createdAt: json['created_at'] ?? '',
      );
}

class Review {
  final String id;
  final int rating;
  final String text;
  final String reply;
  final String author;
  final String createdAt;

  const Review({
    required this.id,
    required this.rating,
    this.text = '',
    this.reply = '',
    this.author = '',
    this.createdAt = '',
  });

  factory Review.fromJson(Map<String, dynamic> json) => Review(
        id: json['id']?.toString() ?? '',
        rating: (json['rating'] as num?)?.toInt() ?? 0,
        text: json['text'] ?? '',
        reply: json['reply'] ?? '',
        author: json['author'] ?? '',
        createdAt: json['created_at'] ?? '',
      );
}

class SlotDay {
  final String date;
  final List<String> times;

  const SlotDay({required this.date, required this.times});
}

class BookingDashboard {}
class BusinessDashboard {
  final int followers;
  final int postsTotal;
  final int views30d;
  final int likes30d;
  final int comments30d;
  final int shares30d;
  final int bookings30d;
  final int bookingClicks30d;
  final List<Map<String, dynamic>> topPosts;
  final Map<String, int> bookingsByStatus;

  const BusinessDashboard({
    required this.followers,
    required this.postsTotal,
    required this.views30d,
    required this.likes30d,
    required this.comments30d,
    required this.shares30d,
    required this.bookings30d,
    required this.bookingClicks30d,
    required this.topPosts,
    required this.bookingsByStatus,
  });

  factory BusinessDashboard.fromJson(Map<String, dynamic> json) => BusinessDashboard(
        followers: (json['followers'] as num?)?.toInt() ?? 0,
        postsTotal: (json['posts_total'] as num?)?.toInt() ?? 0,
        views30d: (json['views_30d'] as num?)?.toInt() ?? 0,
        likes30d: (json['likes_30d'] as num?)?.toInt() ?? 0,
        comments30d: (json['comments_30d'] as num?)?.toInt() ?? 0,
        shares30d: (json['shares_30d'] as num?)?.toInt() ?? 0,
        bookings30d: (json['bookings_30d'] as num?)?.toInt() ?? 0,
        bookingClicks30d: (json['booking_clicks_30d'] as num?)?.toInt() ?? 0,
        topPosts: ((json['top_posts'] as List?) ?? const [])
            .whereType<Map<String, dynamic>>()
            .toList(),
        bookingsByStatus: ((json['bookings_by_status'] ?? const {}) as Map)
            .map((k, v) => MapEntry(k.toString(), (v as num).toInt())),
      );
}

class BookingCode {
  final String code;
  final String label;
  final String? eventTypeName;
  final String deepLink;
  final int scans;

  const BookingCode({
    required this.code,
    this.label = '',
    this.eventTypeName,
    required this.deepLink,
    this.scans = 0,
  });

  factory BookingCode.fromJson(Map<String, dynamic> json) => BookingCode(
        code: json['code'] ?? '',
        label: json['label'] ?? '',
        eventTypeName: json['event_type'],
        deepLink: json['deep_link'] ?? '',
        scans: (json['scans'] as num?)?.toInt() ?? 0,
      );
}

final aetherApiProvider = Provider<AetherApi>((ref) => AetherApi(ref.watch(apiClientProvider)));
