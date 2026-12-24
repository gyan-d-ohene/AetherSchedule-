/// Profile tab: identity, business console entry, notifications, settings.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../core/api_client.dart';
import '../../state/auth_controller.dart';
import 'widgets/notifications_screen.dart';

class ProfileScreen extends ConsumerStatefulWidget {
  const ProfileScreen({super.key});

  @override
  ConsumerState<ProfileScreen> createState() => _ProfileScreenState();
}

class _ProfileScreenState extends ConsumerState<ProfileScreen> {
  @override
  Widget build(BuildContext context) {
    final auth = ref.watch(authControllerProvider).valueOrNull;
    final user = auth?.user;
    final orgs = auth?.orgs ?? const [];

    return Scaffold(
      appBar: AppBar(title: const Text('Me')),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          // identity card
          Container(
            padding: const EdgeInsets.all(18),
            decoration: BoxDecoration(
              gradient: const LinearGradient(colors: [Color(0xFF1B2438), Color(0xFF131A2B)]),
              borderRadius: BorderRadius.circular(20),
              border: Border.all(color: const Color(0xFF243048)),
            ),
            child: Row(children: [
              CircleAvatar(
                radius: 30,
                backgroundColor: const Color(0xFF4F46E5),
                child: Text(
                  (user?.bestName.isNotEmpty ?? false) ? user!.bestName[0].toUpperCase() : 'A',
                  style: const TextStyle(fontSize: 24, fontWeight: FontWeight.w900),
                ),
              ),
              const SizedBox(width: 14),
              Expanded(
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text(user?.bestName ?? 'Guest',
                      style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w800)),
                  const SizedBox(height: 3),
                  Text(user?.email ?? '',
                      style: const TextStyle(color: Color(0xFF94A3B8), fontSize: 12.5)),
                ]),
              ),
            ]),
          ),
          const SizedBox(height: 16),

          // business console (org members)
          if (orgs.isNotEmpty) ...[
            const Text('Business tools',
                style: TextStyle(fontWeight: FontWeight.w800, fontSize: 15)),
            const SizedBox(height: 10),
            ...orgs.map((o) => Container(
                  margin: const EdgeInsets.only(bottom: 10),
                  child: ListTile(
                    onTap: () => context.push('/console/${o.slug}'),
                    shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(16),
                        side: const BorderSide(color: Color(0xFF243048))),
                    tileColor: const Color(0xFF131A2B),
                    leading: CircleAvatar(
                      backgroundColor: const Color(0xFF4F46E5),
                      child: o.logo.isNotEmpty
                          ? ClipOval(child: Image.network(o.logo, width: 40, height: 40,
                              fit: BoxFit.cover, errorBuilder: (_, __, ___) => Text(o.name[0].toUpperCase())))
                          : Text(o.name[0].toUpperCase()),
                    ),
                    title: Text(o.name, style: const TextStyle(fontWeight: FontWeight.w800)),
                    subtitle: Text('Business console — ${o.role}',
                        style: const TextStyle(color: Color(0xFF94A3B8), fontSize: 12)),
                    trailing: const Icon(Icons.chevron_right, color: Color(0xFF94A3B8)),
                  ),
                )),
            const SizedBox(height: 8),
          ],

          // general links
          _ListLink(
            icon: Icons.notifications_outlined,
            label: 'Notifications',
            onTap: () => Navigator.of(context).push(MaterialPageRoute(
                builder: (_) => const NotificationsScreen())),
          ),
          _ListLink(
            icon: Icons.settings_outlined,
            label: 'Settings',
            onTap: () => context.push('/settings'),
          ),
          _ListLink(
            icon: Icons.help_outline,
            label: 'Help & support',
            onTap: () => _showAbout(context),
          ),
          const SizedBox(height: 14),
          if (user != null)
            OutlinedButton.icon(
              style: OutlinedButton.styleFrom(
                foregroundColor: const Color(0xFFF87171),
                side: const BorderSide(color: Color(0xFFF87171)),
              ),
              onPressed: () async {
                final ok = await showDialog<bool>(
                  context: context,
                  builder: (ctx) => AlertDialog(
                    backgroundColor: const Color(0xFF131A2B),
                    title: const Text('Sign out?'),
                    content: const Text('You can sign back in any time.'),
                    actions: [
                      TextButton(onPressed: () => Navigator.pop(ctx, false),
                          child: const Text('Stay')),
                      FilledButton(onPressed: () => Navigator.pop(ctx, true),
                          child: const Text('Sign out')),
                    ],
                  ),
                );
                if (ok == true) {
                  await ref.read(authControllerProvider.notifier).logout();
                }
              },
              icon: const Icon(Icons.logout),
              label: const Text('Sign out'),
            )
          else
            FilledButton(onPressed: () => context.go('/login'),
                child: const Text('Sign in')),
        ],
      ),
    );
  }

  void _showAbout(BuildContext context) {
    showAboutDialog(
      context: context,
      applicationName: 'Aether',
      applicationVersion: '5.0.0',
      children: const [
        Text('Discover businesses, watch their stories, chat and book — all in one app.'),
      ],
    );
  }
}

class _ListLink extends StatelessWidget {
  final IconData icon;
  final String label;
  final VoidCallback onTap;

  const _ListLink({required this.icon, required this.label, required this.onTap});

  @override
  Widget build(BuildContext context) {
    return ListTile(
      onTap: onTap,
      shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(14),
          side: const BorderSide(color: Color(0xFF243048))),
      tileColor: const Color(0xFF131A2B),
      leading: Icon(icon, color: const Color(0xFF6D5CFF)),
      title: Text(label, style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 14)),
      trailing: const Icon(Icons.chevron_right, color: Color(0xFF94A3B8)),
    );
  }
}
