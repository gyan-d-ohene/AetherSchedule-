/// API client: dio instance wired with token injection + transparent refresh.
///
/// Contract with the backend (apps.mobile.api):
///  * 401 -> try one refresh via /auth/refresh, replay the original request;
///  * errors surface as [ApiException] with the platform error envelope
///    {"error": {"code", "message", "details"}}.
library;

import 'dart:async';
import 'dart:convert';

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'config.dart';
import 'token_store.dart';

class ApiException implements Exception {
  final int status;
  final String code;
  final String message;
  final dynamic details;

  ApiException(this.status, this.code, this.message, [this.details]);

  @override
  String toString() => message;
}

class ApiClient {
  final Dio dio;
  final TokenStore store;

  ApiClient({Dio? dio, TokenStore? store})
      : dio = dio ?? Dio(),
        store = store ?? TokenStore() {
    this.dio.options
      ..baseUrl = AetherConfig.apiBase
      ..connectTimeout = const Duration(seconds: 12)
      ..receiveTimeout = const Duration(seconds: 30)
      ..sendTimeout = const Duration(seconds: 60)
      ..headers['Accept'] = 'application/json'
      ..headers['X-Client'] = 'aether-app/${AetherConfig.appVersion}';
    this.dio.interceptors.add(_AuthInterceptor(this));
  }

  Future<dynamic> get(String path, {Map<String, dynamic>? query}) async {
    final res = await dio.get(path, queryParameters: query);
    return res.data;
  }

  Future<dynamic> post(String path, {Object? body, Object? formData}) async {
    final res = await dio.post(path,
        data: formData ?? jsonEncode(body ?? {}),
        options: formData != null
            ? Options(contentType: 'multipart/form-data')
            : null);
    return res.data;
  }

  Future<dynamic> patch(String path, {Object? body}) async {
    final res = await dio.patch(path, data: jsonEncode(body ?? {}));
    return res.data;
  }

  Future<dynamic> delete(String path) async {
    final res = await dio.delete(path);
    return res.data;
  }

  /// Multipart upload (video/story posts).
  Future<dynamic> upload(String path, Map<String, MultipartFile> files,
      {Map<String, dynamic> fields = const {}}) async {
    final form = FormData();
    files.forEach((k, v) => form.files.add(MapEntry(k, v)));
    fields.forEach((k, v) => form.fields.add(MapEntry(k, v.toString())));
    final res = await dio.post(path, data: form);
    return res.data;
  }
}

class _AuthInterceptor extends Interceptor {
  final ApiClient client;

  _AuthInterceptor(this.client);

  @override
  void onRequest(RequestOptions options, RequestInterceptorHandler handler) async {
    final token = await client.store.accessToken();
    if (token != null && token.isNotEmpty) {
      options.headers['Authorization'] = 'Bearer $token';
    }
    handler.next(options);
  }

  @override
  void onError(DioException err, ErrorInterceptorHandler handler) async {
    final status = err.response?.statusCode;
    final isRefreshCall = err.request.path.contains('/auth/refresh');

    if (status == 401 && !isRefreshCall) {
      final refreshed = await _tryRefresh();
      if (refreshed) {
        try {
          final opts = err.request;
          final token = await client.store.accessToken();
          opts.headers['Authorization'] = 'Bearer $token';
          final replay = await client.dio.fetch(opts);
          handler.resolve(replay);
          return;
        } on DioException {
          // fall through to the original error
        }
      } else {
        await client.store.clear();
      }
    }
    handler.next(err);
  }

  Future<bool> _tryRefresh() async {
    try {
      final refresh = await client.store.refreshToken();
      if (refresh == null || refresh.isEmpty) return false;
      final res = await client.dio.post('/auth/refresh',
          data: jsonEncode({'refresh': refresh}),
          options: Options(extra: {'skipAuth': true}));
      final tokens = SessionTokens.fromJson(res.data as Map<String, dynamic>);
      await client.store.save(tokens);
      return true;
    } on DioException {
      return false;
    }
  }
}

final apiClientProvider = Provider<ApiClient>((ref) => ApiClient());
