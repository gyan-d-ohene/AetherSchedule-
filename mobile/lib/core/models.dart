/// Core domain models shared across features (hand-written from the backend
/// serializers — no codegen dependency).
library;

class Business {
  final String slug;
  final String name;
  final String tagline;
  final String category;
  final String categoryLabel;
  final String priceRange;
  final String logo;
  final String cover;
  final String city;
  final String country;
  final bool verified;
  final bool featured;
  final double ratingAvg;
  final int ratingCount;
  final int followerCount;
  final int postCount;
  final bool following;
  final String about;
  final String phone;
  final String website;
  final String addressLine;
  final List<Map<String, dynamic>> openingHours;
  final List<String> tags;
  final List<Service> services;

  const Business({
    required this.slug,
    required this.name,
    this.tagline = '',
    this.category = 'other',
    this.categoryLabel = '',
    this.priceRange = '',
    this.logo = '',
    this.cover = '',
    this.city = '',
    this.country = '',
    this.verified = false,
    this.featured = false,
    this.ratingAvg = 0,
    this.ratingCount = 0,
    this.followerCount = 0,
    this.postCount = 0,
    this.following = false,
    this.about = '',
    this.phone = '',
    this.website = '',
    this.addressLine = '',
    this.openingHours = const [],
    this.tags = const [],
    this.services = const [],
  });

  factory Business.fromJson(Map<String, dynamic> json) => Business(
        slug: json['slug'] ?? '',
        name: json['name'] ?? '',
        tagline: json['tagline'] ?? '',
        category: json['category'] ?? 'other',
        categoryLabel: json['category_label'] ?? '',
        priceRange: json['price_range'] ?? '',
        logo: json['logo'] ?? '',
        cover: json['cover'] ?? '',
        city: json['city'] ?? '',
        country: json['country'] ?? '',
        verified: json['verified'] == true,
        featured: json['featured'] == true,
        ratingAvg: _toDouble(json['rating_avg']),
        ratingCount: _toInt(json['rating_count']),
        followerCount: _toInt(json['follower_count']),
        postCount: _toInt(json['post_count']),
        following: json['following'] == true,
        about: json['about'] ?? '',
        phone: json['phone'] ?? '',
        website: json['website'] ?? '',
        addressLine: json['address_line'] ?? '',
        openingHours: _toMaps(json['opening_hours']),
        tags: (json['tags'] as List?)?.map((e) => e.toString()).toList() ?? const [],
        services: (json['services'] as List?)
                ?.map((e) => Service.fromJson(e as Map<String, dynamic>))
                .toList() ??
            const [],
      );

  static double _toDouble(dynamic v) =>
      v == null ? 0 : (v is num ? v.toDouble() : double.tryParse(v.toString()) ?? 0);
  static int _toInt(dynamic v) => v == null ? 0 : (v is num ? v.toInt() : int.tryParse(v.toString()) ?? 0);
  static List<Map<String, dynamic>> _toMaps(dynamic v) =>
      (v as List?)?.whereType<Map<String, dynamic>>().toList() ?? const [];
}

class Service {
  final String id;
  final String name;
  final int durationMinutes;
  final num priceCents;
  final String currency;
  final String description;
  final String color;

  const Service({
    required this.id,
    required this.name,
    this.durationMinutes = 30,
    this.priceCents = 0,
    this.currency = 'USD',
    this.description = '',
    this.color = '#4F46E5',
  });

  factory Service.fromJson(Map<String, dynamic> json) => Service(
        id: json['id']?.toString() ?? '',
        name: json['name'] ?? '',
        durationMinutes: (json['duration_minutes'] as num?)?.toInt() ?? 30,
        priceCents: json['price_cents'] ?? 0,
        currency: json['currency'] ?? 'USD',
        description: json['description'] ?? '',
        color: json['color'] ?? '#4F46E5',
      );

  String get priceLabel {
    if (priceCents <= 0) return '';
    final major = priceCents / 100;
    final text = major == major.roundToDouble()
        ? major.toStringAsFixed(0)
        : major.toStringAsFixed(2);
    return '$currency $text';
  }
}

class VideoPost {
  final String id;
  final String caption;
  final String video;
  final String thumbnail;
  final int durationSeconds;
  final int views;
  final int likes;
  final int comments;
  final int shares;
  final bool liked;
  final bool following;
  final bool bookable;
  final String? eventTypeId;
  final Business business;
  final String createdAt;

  const VideoPost({
    required this.id,
    required this.caption,
    required this.video,
    required this.thumbnail,
    this.durationSeconds = 0,
    this.views = 0,
    this.likes = 0,
    this.comments = 0,
    this.shares = 0,
    this.liked = false,
    this.following = false,
    this.bookable = false,
    this.eventTypeId,
    required this.business,
    required this.createdAt,
  });

  factory VideoPost.fromJson(Map<String, dynamic> json) => VideoPost(
        id: json['id']?.toString() ?? '',
        caption: json['caption'] ?? '',
        video: json['video'] ?? '',
        thumbnail: json['thumbnail'] ?? '',
        durationSeconds: (json['duration_seconds'] as num?)?.toInt() ?? 0,
        views: (json['views'] as num?)?.toInt() ?? 0,
        likes: (json['likes'] as num?)?.toInt() ?? 0,
        comments: (json['comments'] as num?)?.toInt() ?? 0,
        shares: (json['shares'] as num?)?.toInt() ?? 0,
        liked: json['liked'] == true,
        following: json['following'] == true,
        bookable: json['bookable'] == true,
        eventTypeId: json['event_type_id']?.toString(),
        business: Business.fromJson((json['business'] ?? {}) as Map<String, dynamic>),
        createdAt: json['created_at'] ?? '',
      );
}

class Story {
  final String id;
  final String kind;
  final String media;
  final String caption;
  final String? eventTypeId;
  final int viewCount;
  final bool seen;
  final String expiresAt;

  const Story({
    required this.id,
    required this.kind,
    required this.media,
    this.caption = '',
    this.eventTypeId,
    this.viewCount = 0,
    this.seen = false,
    this.expiresAt = '',
  });

  factory Story.fromJson(Map<String, dynamic> json) => Story(
        id: json['id']?.toString() ?? '',
        kind: json['kind'] ?? 'image',
        media: json['media'] ?? '',
        caption: json['caption'] ?? '',
        eventTypeId: json['event_type_id']?.toString(),
        viewCount: (json['view_count'] as num?)?.toInt() ?? 0,
        seen: json['seen'] == true,
        expiresAt: json['expires_at'] ?? '',
      );
}

class StoryRingItem {
  final Business business;
  final int storyCount;
  final bool allSeen;
  final bool followed;

  const StoryRingItem({
    required this.business,
    required this.storyCount,
    this.allSeen = false,
    this.followed = false,
  });

  factory StoryRingItem.fromJson(Map<String, dynamic> json) => StoryRingItem(
        business: Business.fromJson((json['org'] ?? {}) as Map<String, dynamic>),
        storyCount: (json['story_count'] as num?)?.toInt() ?? 0,
        allSeen: json['all_seen'] == true,
        followed: json['followed'] == true,
      );
}

class Conversation {
  final String id;
  final Business org;
  final String customerName;
  final bool isCustomerSide;
  final int unread;
  final String lastMessagePreview;
  final String lastMessageAt;

  const Conversation({
    required this.id,
    required this.org,
    this.customerName = '',
    this.isCustomerSide = true,
    this.unread = 0,
    this.lastMessagePreview = '',
    this.lastMessageAt = '',
  });

  factory Conversation.fromJson(Map<String, dynamic> json) => Conversation(
        id: json['id']?.toString() ?? '',
        org: Business.fromJson((json['org'] ?? {}) as Map<String, dynamic>),
        customerName: (json['customer'] ?? const {})['name'] ?? '',
        isCustomerSide: json['is_customer_side'] == true,
        unread: (json['unread'] as num?)?.toInt() ?? 0,
        lastMessagePreview: json['last_message_preview'] ?? '',
        lastMessageAt: json['last_message_at'] ?? '',
      );
}

class ChatMessage {
  final int id;
  final String kind;
  final String text;
  final Map<String, dynamic> payload;
  final bool fromBusiness;
  final bool read;
  final String createdAt;

  const ChatMessage({
    required this.id,
    this.kind = 'text',
    this.text = '',
    this.payload = const {},
    this.fromBusiness = false,
    this.read = false,
    required this.createdAt,
  });

  factory ChatMessage.fromJson(Map<String, dynamic> json) => ChatMessage(
        id: (json['id'] as num?)?.toInt() ?? 0,
        kind: json['kind'] ?? 'text',
        text: json['text'] ?? '',
        payload: (json['payload'] ?? const {}) as Map<String, dynamic>,
        fromBusiness: json['from_business'] == true,
        read: json['read'] == true,
        createdAt: json['created_at'] ?? '',
      );
}

class BookingItem {
  final String id;
  final String orgSlug;
  final String orgName;
  final String eventTypeName;
  final String start;
  final String end;
  final String status;

  const BookingItem({
    required this.id,
    required this.orgSlug,
    required this.orgName,
    required this.eventTypeName,
    required this.start,
    this.end = '',
    required this.status,
  });

  factory BookingItem.fromJson(Map<String, dynamic> json) => BookingItem(
        id: json['id']?.toString() ?? '',
        orgSlug: ((json['org'] ?? const {}) as Map)['slug'] ?? '',
        orgName: ((json['org'] ?? const {}) as Map)['name'] ?? '',
        eventTypeName: ((json['event_type'] ?? const {}) as Map)['name'] ?? '',
        start: json['start'] ?? '',
        end: json['end'] ?? '',
        status: json['status'] ?? '',
      );
}

class BookingCodeResolved {
  final String code;
  final String label;
  final Business business;
  final Service? eventType;
  final String deepLink;
  final String universalLink;
  final String webFallback;

  const BookingCodeResolved({
    required this.code,
    this.label = '',
    required this.business,
    this.eventType,
    required this.deepLink,
    required this.universalLink,
    required this.webFallback,
  });

  factory BookingCodeResolved.fromJson(Map<String, dynamic> json) =>
      BookingCodeResolved(
        code: json['code'] ?? '',
        label: json['label'] ?? '',
        business: Business.fromJson((json['business'] ?? {}) as Map<String, dynamic>),
        eventType: json['event_type'] == null
            ? null
            : Service.fromJson(json['event_type'] as Map<String, dynamic>),
        deepLink: json['deep_link'] ?? '',
        universalLink: json['universal_link'] ?? '',
        webFallback: json['web_fallback'] ?? '',
      );
}

class AppNotification {
  final String id;
  final String kind;
  final String title;
  final String body;
  final bool read;
  final String createdAt;

  const AppNotification({
    required this.id,
    this.kind = 'system',
    this.title = '',
    this.body = '',
    this.read = false,
    required this.createdAt,
  });

  factory AppNotification.fromJson(Map<String, dynamic> json) => AppNotification(
        id: json['id']?.toString() ?? '',
        kind: json['kind'] ?? 'system',
        title: json['title'] ?? '',
        body: json['body'] ?? '',
        read: json['read'] == true,
        createdAt: json['created_at'] ?? '',
      );
}

class AppUser {
  final String id;
  final String email;
  final String fullName;
  final String displayName;
  final String timezone;
  final String avatarUrl;
  final bool emailVerified;
  /// Two-sided identity (Directive 4): consumer | business. Business unlocks
  /// the Business tab, AI assistant, ad posts and external profile links.
  final String accountType;
  final bool businessVerified;

  const AppUser({
    required this.id,
    required this.email,
    this.fullName = '',
    this.displayName = '',
    this.timezone = 'UTC',
    this.avatarUrl = '',
    this.emailVerified = false,
    this.accountType = 'consumer',
    this.businessVerified = false,
  });

  bool get isBusinessAccount => accountType == 'business';

  String get bestName => displayName.isNotEmpty
      ? displayName
      : (fullName.isNotEmpty ? fullName : email.split('@').first);

  factory AppUser.fromJson(Map<String, dynamic> json) => AppUser(
        id: json['id']?.toString() ?? '',
        email: json['email'] ?? '',
        fullName: json['full_name'] ?? '',
        displayName: json['display_name'] ?? '',
        timezone: json['timezone'] ?? 'UTC',
        avatarUrl: json['avatar_url'] ?? '',
        emailVerified: json['email_verified'] == true,
        accountType: (json['account_type'] ?? 'consumer') as String,
        businessVerified: json['business_verified'] == true,
      );
}

class OrgRole {
  final String slug;
  final String name;
  final String role;
  final String logo;

  const OrgRole({required this.slug, required this.name, this.role = 'member', this.logo = ''});

  factory OrgRole.fromJson(Map<String, dynamic> json) => OrgRole(
        slug: json['slug'] ?? '',
        name: json['name'] ?? '',
        role: json['role'] ?? 'member',
        logo: json['logo'] ?? '',
      );
}
