/// Animated splash — brand reveal while the session bootstraps.
library;

import 'package:flutter/material.dart';

class SplashScreen extends StatefulWidget {
  const SplashScreen({super.key});

  @override
  State<SplashScreen> createState() => _SplashScreenState();
}

class _SplashScreenState extends State<SplashScreen> with SingleTickerProviderStateMixin {
  late final AnimationController _ctrl =
      AnimationController(vsync: this, duration: const Duration(milliseconds: 900))
        ..forward();
  late final Animation<double> _fade =
      CurvedAnimation(parent: _ctrl, curve: Curves.easeOut);
  late final Animation<double> _scale = Tween(begin: .8, end: 1.0)
      .animate(CurvedAnimation(parent: _ctrl, curve: Curves.easeOutBack));

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFF0B0F1A),
      body: Center(
        child: FadeTransition(
          opacity: _fade,
          child: ScaleTransition(
            scale: _scale,
            child: Column(mainAxisSize: MainAxisSize.min, children: [
              Container(
                width: 84,
                height: 84,
                decoration: BoxDecoration(
                  borderRadius: BorderRadius.circular(22),
                  gradient: const LinearGradient(
                      colors: [Color(0xFF6D5CFF), Color(0xFF4F46E5)]),
                  boxShadow: [
                    BoxShadow(color: const Color(0xFF6D5CFF).withOpacity(.5), blurRadius: 40),
                  ],
                ),
                child: const Icon(Icons.auto_awesome, size: 40, color: Colors.white),
              ),
              const SizedBox(height: 18),
              const Text('Aether',
                  style: TextStyle(fontSize: 30, fontWeight: FontWeight.w900, letterSpacing: 1.5)),
              const SizedBox(height: 6),
              const Text('Discover. Chat. Book.',
                  style: TextStyle(color: Color(0xFF94A3B8), fontSize: 14)),
            ]),
          ),
        ),
      ),
    );
  }
}
