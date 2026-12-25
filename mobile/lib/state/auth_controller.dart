/// Session state: logged-out / logged-in(+mode) with async bootstrap.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/aether_api.dart';
import '../core/models.dart';
import '../core/token_store.dart';

enum AuthStatus { loading, anonymous, authenticated }

class AuthState {
  final AuthStatus status;
  final AppUser? user;
  final List<OrgRole> orgs;

  const AuthState({
    required this.status,
    this.user,
    this.orgs = const [],
  });

  /// Verified business account (Directive 4) — org membership alone is not
  /// enough; the account must have completed web-based verification.
  bool get isBusiness => (user?.isBusinessAccount ?? false) && orgs.isNotEmpty;

  const AuthState.anonymous() : this(status: AuthStatus.anonymous);
}

class AuthController extends AsyncNotifier<AuthState> {
  @override
  Future<AuthState> build() async {
    final api = ref.watch(aetherApiProvider);
    final tokens = await api.client.store.read();
    if (tokens == null) return const AuthState.anonymous();
    try {
      final (user, orgs) = await api.session();
      return AuthState(status: AuthStatus.authenticated, user: user, orgs: orgs);
    } catch (_) {
      // invalid/expired refresh chain — start clean
      await api.client.store.clear();
      return const AuthState.anonymous();
    }
  }

  Future<void> login(String email, String password) async {
    state = const AsyncLoading();
    state = await AsyncValue.guard(() async {
      final api = ref.read(aetherApiProvider);
      final (user, orgs) = await api.login(email, password);
      return AuthState(status: AuthStatus.authenticated, user: user, orgs: orgs);
    });
    if (state.hasError) rethrow;
  }

  Future<void> register(String email, String password, String fullName) async {
    state = const AsyncLoading();
    state = await AsyncValue.guard(() async {
      final api = ref.read(aetherApiProvider);
      final (user, orgs) = await api.register(email, password, fullName);
      return AuthState(status: AuthStatus.authenticated, user: user, orgs: orgs);
    });
    if (state.hasError) rethrow;
  }

  Future<void> logout() async {
    final api = ref.read(aetherApiProvider);
    await api.logout();
    state = const AsyncData(AuthState.anonymous());
  }
}

final authControllerProvider =
    AsyncNotifierProvider<AuthController, AuthState>(AuthController.new);

/// Convenience sync read (null when anonymous/loading).
final currentUserProvider = Provider<AppUser?>(
    (ref) => ref.watch(authControllerProvider).valueOrNull?.user);

final isBusinessAccountProvider =
    Provider<bool>((ref) => ref.watch(authControllerProvider).valueOrNull?.isBusiness ?? false);
