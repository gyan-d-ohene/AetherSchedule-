/// Secure token storage + session model.
library;

import 'package:flutter_secure_storage/flutter_secure_storage.dart';

class SessionTokens {
  final String access;
  final String refresh;

  const SessionTokens({required this.access, required this.refresh});

  factory SessionTokens.fromJson(Map<String, dynamic> json) => SessionTokens(
        access: (json['access'] ?? '') as String,
        refresh: (json['refresh'] ?? '') as String,
      );
}

/// Wraps flutter_secure_storage; keys are stable and storage is
/// device-encrypted (Keychain / Keystore-backed).
class TokenStore {
  static const _accessKey = 'aether.access';
  static const _refreshKey = 'aether.refresh';
  static const _userKey = 'aether.user_json';

  static const _storage = FlutterSecureStorage(
    aOptions: AndroidOptions(encryptedSharedPreferences: true),
  );

  Future<void> save(SessionTokens tokens) async {
    await _storage.write(key: _accessKey, value: tokens.access);
    await _storage.write(key: _refreshKey, value: tokens.refresh);
  }

  Future<SessionTokens?> read() async {
    final access = await _storage.read(key: _accessKey);
    final refresh = await _storage.read(key: _refreshKey);
    if (access == null || refresh == null) return null;
    return SessionTokens(access: access, refresh: refresh);
  }

  Future<String?> accessToken() => _storage.read(key: _accessKey);

  Future<String?> refreshToken() => _storage.read(key: _refreshKey);

  Future<void> saveUserJson(String json) => _storage.write(key: _userKey, value: json);

  Future<String?> userJson() => _storage.read(key: _userKey);

  Future<void> clear() async {
    await _storage.delete(key: _accessKey);
    await _storage.delete(key: _refreshKey);
    await _storage.delete(key: _userKey);
  }
}
