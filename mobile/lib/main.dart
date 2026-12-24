import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'core/deep_link.dart';
import 'core/router.dart';
import 'core/theme.dart';
import 'features/redeem/code_redeem.dart';
import 'state/auth_controller.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(const ProviderScope(child: AetherApp()));
}

class AetherApp extends ConsumerStatefulWidget {
  const AetherApp({super.key});

  @override
  ConsumerState<AetherApp> createState() => _AetherAppState();
}

class _AetherAppState extends ConsumerState<AetherApp> {
  @override
  void initState() {
    super.initState();
    // Deep links: universal links + custom scheme arrive here; pasted-text
    // codes are redeemed in the app UI (see CodeRedeemSheet).
    ref.read(deepLinkStreamProvider); // start listening
  }

  @override
  Widget build(BuildContext context) {
    final router = ref.watch(appRouterProvider);

    // Hand deep-link targets straight into the booking flow.
    ref.listen(deepLinkStreamProvider, (previous, next) {
      next.whenData((target) {
        if (!mounted) return;
        handleDeepTarget(context, ref, target);
      });
    });

    // When auth flips to anonymous (expired refresh chain), the router
    // redirect lands on /login automatically.
    ref.listen(authControllerProvider, (_, __) {});

    return MaterialApp.router(
      title: 'Aether',
      debugShowCheckedModeBanner: false,
      theme: aetherTheme(),
      routerConfig: router,
    );
  }
}
