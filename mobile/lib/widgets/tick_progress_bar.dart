import 'package:flutter/material.dart';

import '../theme/app_theme.dart';

/// 39-tick vertical hairline progress bar matching Figma v2.
class TickProgressBar extends StatelessWidget {
  final int progressPct;
  final bool isDark;
  final bool isRunning;
  final int totalTicks;

  const TickProgressBar({
    super.key,
    required this.progressPct,
    required this.isDark,
    this.isRunning = false,
    this.totalTicks = 39,
  });

  @override
  Widget build(BuildContext context) {
    final pct = progressPct.clamp(0, 100);
    final filledCount = ((pct / 100.0) * totalTicks).round();
    final activeTail = isRunning ? 3 : 0;
    final doneColor = isDark ? AppTokens.darkInk : AppTokens.lightInk;
    final emptyColor = isDark
        ? const Color(0xFF2B303C)
        : const Color(0xFFE5E7EB);

    return SizedBox(
      height: 16,
      child: Row(
        mainAxisAlignment: MainAxisAlignment.spaceBetween,
        children: List.generate(totalTicks, (index) {
          Color color;
          if (index < (filledCount - activeTail).clamp(0, totalTicks)) {
            color = doneColor;
          } else if (index < filledCount && isRunning) {
            color = AppTokens.accentBlue;
          } else {
            color = emptyColor;
          }
          return Container(
            width: 3,
            height: 14,
            decoration: BoxDecoration(
              color: color,
              borderRadius: BorderRadius.circular(1.5),
            ),
          );
        }),
      ),
    );
  }
}
