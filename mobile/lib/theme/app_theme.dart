import 'package:flutter/material.dart';

/// Swiss Monochrome Light + Obsidian Dark tokens matching Figma v2.
class AppTokens {
  // Light palette
  static const Color lightBg = Color(0xFFF7F7F9);
  static const Color lightCard = Color(0xFFFFFFFF);
  static const Color lightSurface = Color(0xFFF3F4F6);
  static const Color lightBorder = Color(0xFFE9EBED);
  static const Color lightInk = Color(0xFF111318);
  static const Color lightMuted = Color(0xFF696E73);
  static const Color lightSubtle = Color(0xFF868B90);

  // Dark palette (Obsidian Dark)
  static const Color darkBg = Color(0xFF0B0C0F);
  static const Color darkCard = Color(0xFF15171D);
  static const Color darkSurface = Color(0xFF1E212A);
  static const Color darkBorder = Color(0xFF272B36);
  static const Color darkInk = Color(0xFFF7F8FA);
  static const Color darkMuted = Color(0xFF9AA0AA);
  static const Color darkSubtle = Color(0xFF6E7480);

  // Semantic accents (restrained)
  static const Color onlineBg = Color(0xFFDCFCE7);
  static const Color onlineText = Color(0xFF15803D);
  static const Color onlineDot = Color(0xFF22C55E);
  static const Color warnBg = Color(0xFFFFF7ED);
  static const Color warnBorder = Color(0xFFFED7AA);
  static const Color warnText = Color(0xFF9A3412);
  static const Color accentBlue = Color(0xFF4F46E5);
  static const Color dangerRed = Color(0xFFDC2626);

  static ThemeData lightTheme() {
    return ThemeData(
      useMaterial3: true,
      brightness: Brightness.light,
      scaffoldBackgroundColor: lightBg,
      colorScheme: const ColorScheme.light(
        primary: lightInk,
        onPrimary: Colors.white,
        surface: lightCard,
        onSurface: lightInk,
        outline: lightBorder,
      ),
      fontFamily: 'Inter',
    );
  }

  static ThemeData darkTheme() {
    return ThemeData(
      useMaterial3: true,
      brightness: Brightness.dark,
      scaffoldBackgroundColor: darkBg,
      colorScheme: const ColorScheme.dark(
        primary: darkInk,
        onPrimary: darkBg,
        surface: darkCard,
        onSurface: darkInk,
        outline: darkBorder,
      ),
      fontFamily: 'Inter',
    );
  }
}

class Palette {
  final bool isDark;
  const Palette(this.isDark);

  Color get bg => isDark ? AppTokens.darkBg : AppTokens.lightBg;
  Color get card => isDark ? AppTokens.darkCard : AppTokens.lightCard;
  Color get surface => isDark ? AppTokens.darkSurface : AppTokens.lightSurface;
  Color get border => isDark ? AppTokens.darkBorder : AppTokens.lightBorder;
  Color get ink => isDark ? AppTokens.darkInk : AppTokens.lightInk;
  Color get muted => isDark ? AppTokens.darkMuted : AppTokens.lightMuted;
  Color get subtle => isDark ? AppTokens.darkSubtle : AppTokens.lightSubtle;
  Color get primaryBtnBg => isDark ? Colors.white : AppTokens.lightInk;
  Color get primaryBtnFg => isDark ? AppTokens.lightInk : Colors.white;
}
