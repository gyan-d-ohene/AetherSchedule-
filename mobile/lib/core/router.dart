/// App routing (go_router) with auth-aware redirects.
///
/// The router is a Riverpod provider whose refreshListenable mirrors the auth
/// controller, so login/logout re-evaluates redirects instantly.
library;

import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../features/ai/ai_chat_screen.dart';
import '../features/auth/login_screen.dart';
import '../features/auth/register_screen.dart';
import '../features/business/business_console_screen.dart';
import '../features/business/post_composer_screen.dart';
import '../features/booking/booking_confirm_screen.dart';
import '../features/booking/bookings_screen.dart';
import '../features/booking/slot_picker_screen.dart';
import '../features/chat/chat_thread_screen.dart';
import '../features/chat/conversations_screen.dart';
import '../features/discover/business_detail_screen.dart';
import '../features/discover/discover_screen.dart';
import '../features/feed/feed_screen.dart';
import '../features/onboarding/splash_screen.dart';
import '../features/profile/profile_screen.dart';
import '../features/profile/settings_screen.dart';
import '../features/shell/home_shell.dart';
import '../state/auth_controller.dart';

class _AuthListenable extends ChangeNotifier {
  _AuthListenable(Ref ref) {
    ref.listen(authControllerProvider, (_, __) => notifyListeners());
  }
}

final appRouterProvider = Provider<GoRouter>((ref) {
  final listenable = _AuthListenable(ref);

  return GoRouter(
    initialLocation: '/feed',
    refreshListenable: listenable,
    redirect: (context, state) {
      final auth = ref.read(authControllerProvider).valueOrNull;
      final status = auth?.status ?? AuthStatus.loading;
      final loggingIn = state.matchedLocation == '/login' || state.matchedLocation == '/register';
      if (status == AuthStatus.loading) return '/splash';
      if (status == AuthStatus.anonymous) {
        return loggingIn ? null : '/login';
      }
      if (loggingIn) return '/feed';
      return null;
    },
    routes: [
      GoRoute(path: '/splash', builder: (_, __) => const SplashScreen()),
      GoRoute(path: '/login', builder: (_, __) => const LoginScreen()),
      GoRoute(path: '/register', builder: (_, __) => const RegisterScreen()),
      ShellRoute(
        builder: (context, state, child) => HomeShell(child: child),
        routes: [
          GoRoute(
            path: '/feed',
            pageBuilder: (_, state) => const NoTransitionPage(child: FeedScreen()),
          ),
          GoRoute(
            path: '/discover',
            pageBuilder: (_, state) => const NoTransitionPage(child: DiscoverScreen()),
          ),
          GoRoute(
            path: '/bookings',
            pageBuilder: (_, state) => const NoTransitionPage(child: BookingsTab()),
          ),
          GoRoute(
            path: '/inbox',
            pageBuilder: (_, state) => const NoTransitionPage(child: ConversationsScreen()),
          ),
          GoRoute(
            path: '/profile',
            pageBuilder: (_, state) => const NoTransitionPage(child: ProfileScreen()),
          ),
        ],
      ),
      GoRoute(
        path: '/business/:slug',
        builder: (_, state) => BusinessDetailScreen(slug: state.pathParameters['slug']!),
      ),
      GoRoute(
        path: '/book/:slug/:eventTypeId',
        builder: (_, state) => SlotPickerScreen(
          orgSlug: state.pathParameters['slug']!,
          eventTypeId: state.pathParameters['eventTypeId']!,
        ),
      ),
      GoRoute(
        path: '/confirm',
        builder: (_, state) {
          final intent = state.extra;
          return BookingConfirmScreen(
            result: intent is BookingIntent ? intent : null,
          );
        },
      ),
      GoRoute(
        path: '/chat/:conversationId',
        builder: (_, state) =>
            ChatThreadScreen(conversationId: state.pathParameters['conversationId']!),
      ),
      GoRoute(path: '/settings', builder: (_, __) => const SettingsScreen()),
      // Aether — the platform's own AI assistant (local open-weight model)
      GoRoute(
        path: '/ai',
        pageBuilder: (_, state) {
          // smooth slide-up transition into the immersive chat
          return CustomTransitionPage(
            key: state.pageKey,
            child: const AiChatScreen(),
            transitionsBuilder: (_, animation, __, child) {
              final curved = CurvedAnimation(
                  parent: animation, curve: Curves.easeOutCubic);
              return FadeTransition(
                opacity: curved,
                child: SlideTransition(
                  position: Tween<Offset>(
                          begin: const Offset(0, .08), end: Offset.zero)
                      .animate(curved),
                  child: child,
                ),
              );
            },
            transitionDuration: const Duration(milliseconds: 320),
          );
        },
      ),
      GoRoute(
        path: '/console/:slug',
        builder: (_, state) => BusinessConsoleScreen(orgSlug: state.pathParameters['slug']!),
      ),
      GoRoute(
        path: '/console/:slug/compose',
        builder: (_, state) => PostComposerScreen(orgSlug: state.pathParameters['slug']!),
      ),
    ],
  );
});
