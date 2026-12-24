/// Aether visual identity — dark, cinematic (feed-first), indigo/violet accent.
library;

import 'package:flutter/material.dart';

class AetherColors {
  AetherColors._();

  static const Color bg = Color(0xFF0B0F1A); // deep navy base
  static const Color surface = Color(0xFF131A2B);
  static const Color surfaceAlt = Color(0xFF1B2438);
  static const Color border = Color(0xFF243048);
  static const Color accent = Color(0xFF6D5CFF); // indigo-violet
  static const Color accentDark = Color(0xFF4F46E5);
  static const Color pink = Color(0xFFFF2D6C); // like action
  static const Color teal = Color(0xFF25F4EE); // story/comment action
  static const Color textPrimary = Color(0xFFF8FAFC);
  static const Color textSecondary = Color(0xFF94A3B8);
  static const Color success = Color(0xFF34D399);
  static const Color warning = Color(0xFFFBBF24);
  static const Color danger = Color(0xFFF87171);
}

ThemeData aetherTheme() {
  final base = ThemeData(
    useMaterial3: true,
    brightness: Brightness.dark,
    colorScheme: const ColorScheme.dark(
      primary: AetherColors.accent,
      secondary: AetherColors.teal,
      surface: AetherColors.surface,
      error: AetherColors.danger,
    ),
    scaffoldBackgroundColor: AetherColors.bg,
    fontFamily: null,
  );

  return base.copyWith(
    scaffoldBackgroundColor: AetherColors.bg,
    textTheme: base.textTheme.apply(
      bodyColor: AetherColors.textPrimary,
      displayColor: AetherColors.textPrimary,
    ),
    appBarTheme: const AppBarTheme(
      backgroundColor: Colors.transparent,
      elevation: 0,
      scrolledUnderElevation: 0,
      centerTitle: false,
      titleTextStyle: TextStyle(
        color: AetherColors.textPrimary,
        fontSize: 18,
        fontWeight: FontWeight.w700,
      ),
      iconTheme: IconThemeData(color: AetherColors.textPrimary),
    ),
    cardTheme: CardTheme(
      color: AetherColors.surface,
      elevation: 0,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(18),
        side: const BorderSide(color: AetherColors.border),
      ),
      margin: EdgeInsets.zero,
    ),
    inputDecorationTheme: InputDecorationTheme(
      filled: true,
      fillColor: AetherColors.surface,
      hintStyle: const TextStyle(color: AetherColors.textSecondary),
      contentPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 14),
      border: OutlineInputBorder(
        borderRadius: BorderRadius.circular(14),
        borderSide: const BorderSide(color: AetherColors.border),
      ),
      enabledBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(14),
        borderSide: const BorderSide(color: AetherColors.border),
      ),
      focusedBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(14),
        borderSide: const BorderSide(color: AetherColors.accent, width: 1.6),
      ),
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(
        backgroundColor: AetherColors.accent,
        foregroundColor: Colors.white,
        minimumSize: const Size.fromHeight(52),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
        textStyle: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
      ),
    ),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: OutlinedButton.styleFrom(
        foregroundColor: AetherColors.textPrimary,
        minimumSize: const Size.fromHeight(52),
        side: const BorderSide(color: AetherColors.border),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
      ),
    ),
    navigationBarTheme: NavigationBarThemeData(
      backgroundColor: AetherColors.bg,
      indicatorColor: AetherColors.accent.withOpacity(.18),
      iconTheme: WidgetStateProperty.resolveWith((states) => IconThemeData(
            color: states.contains(WidgetState.selected)
                ? AetherColors.accent
                : AetherColors.textSecondary,
          )),
      labelTextStyle: WidgetStateProperty.resolveWith((states) => TextStyle(
            fontSize: 11,
            fontWeight: FontWeight.w600,
            color: states.contains(WidgetState.selected)
                ? AetherColors.textPrimary
                : AetherColors.textSecondary,
          )),
    ),
    bottomSheetTheme: const BottomSheetThemeData(
      backgroundColor: AetherColors.surface,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(24)),
      ),
    ),
    dividerTheme: const DividerThemeData(color: AetherColors.border, thickness: 1),
    snackBarTheme: SnackBarThemeData(
      backgroundColor: AetherColors.surfaceAlt,
      contentTextStyle: const TextStyle(color: AetherColors.textPrimary),
      behavior: SnackBarBehavior.floating,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
    ),
  );
}
