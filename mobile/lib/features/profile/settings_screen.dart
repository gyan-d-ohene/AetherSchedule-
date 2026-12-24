/// Settings: app info, clear session, about.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/config.dart';
import '../../state/auth_controller.dart';

class SettingsScreen extends ConsumerWidget {
  const SettingsScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Scaffold(
      appBar: AppBar(title: const Text('Settings')),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          const ListTile(
            shape: RoundedRectangleBorder(side: BorderSide(color: Color(0xFF243048))),
            tileColor: Color(0xFF131A2B),
            leading: Icon(Icons.phone_iphone, color: Color(0xFF6D5CFF)),
            title: Text('App version', style: TextStyle(fontWeight: FontWeight.w700)),
            subtitle: Text(AetherConfig.appVersion),
          ),
          const SizedBox(height: 10),
          ListTile(
            shape: RoundedRectangleBorder(side: const BorderSide(color: Color(0xFF243048))),
            tileColor: const Color(0xFF131A2B),
            leading: const Icon(Icons.link, color: Color(0xFF6D5CFF)),
            title: const Text('Connected server',
                style: TextStyle(fontWeight: FontWeight.w700)),
            subtitle: Text(AetherConfig.baseUrl),
          ),
          const SizedBox(height: 10),
          ListTile(
            shape: RoundedRectangleBorder(side: const BorderSide(color: Color(0xFF243048))),
            tileColor: const Color(0xFF131A2B),
            leading: const Icon(Icons.shield_outlined, color: Color(0xFF6D5CFF)),
            title: const Text('Security',
                style: TextStyle(fontWeight: FontWeight.w700)),
            subtitle: const Text(
                'Tokens are stored in the device secure enclave and rotate automatically.'),
          ),
        ],
      ),
    );
  }
}
