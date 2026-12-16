import 'package:flutter/material.dart';

import '../theme/app_theme.dart';

/// Floating Obsidian black pill dock (改写 / 队列 / 设备) matching Figma v2.
class FloatingObsidianDock extends StatelessWidget {
  final int currentIndex;
  final bool hasActiveQueueBadge;
  final ValueChanged<int> onSelect;

  const FloatingObsidianDock({
    super.key,
    required this.currentIndex,
    required this.hasActiveQueueBadge,
    required this.onSelect,
  });

  @override
  Widget build(BuildContext context) {
    return SafeArea(
      top: false,
      child: Padding(
        padding: const EdgeInsets.only(bottom: 14),
        child: Center(
          child: Container(
            height: 62,
            padding: const EdgeInsets.symmetric(horizontal: 10),
            decoration: BoxDecoration(
              color: AppTokens.lightInk,
              borderRadius: BorderRadius.circular(31),
              border: Border.all(
                color: Colors.white.withOpacity(0.08),
                width: 1,
              ),
              boxShadow: [
                BoxShadow(
                  color: Colors.black.withOpacity(0.22),
                  blurRadius: 24,
                  offset: const Offset(0, 10),
                ),
              ],
            ),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                _DockItem(
                  icon: Icons.edit_outlined,
                  selected: currentIndex == 0,
                  showDot: false,
                  onTap: () => onSelect(0),
                ),
                const SizedBox(width: 18),
                _DockItem(
                  icon: Icons.format_list_bulleted_rounded,
                  selected: currentIndex == 1,
                  showDot: hasActiveQueueBadge && currentIndex != 1,
                  onTap: () => onSelect(1),
                ),
                const SizedBox(width: 18),
                _DockItem(
                  icon: Icons.memory_rounded,
                  selected: currentIndex == 2,
                  showDot: false,
                  onTap: () => onSelect(2),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _DockItem extends StatelessWidget {
  final IconData icon;
  final bool selected;
  final bool showDot;
  final VoidCallback onTap;

  const _DockItem({
    required this.icon,
    required this.selected,
    required this.showDot,
    required this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: onTap,
      behavior: HitTestBehavior.opaque,
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 180),
        width: 46,
        height: 46,
        decoration: BoxDecoration(
          color: selected ? Colors.white : Colors.transparent,
          shape: BoxShape.circle,
        ),
        child: Stack(
          alignment: Alignment.center,
          children: [
            Icon(
              icon,
              size: 22,
              color: selected
                  ? AppTokens.lightInk
                  : Colors.white.withOpacity(0.65),
            ),
            if (showDot)
              Positioned(
                top: 10,
                right: 10,
                child: Container(
                  width: 7,
                  height: 7,
                  decoration: const BoxDecoration(
                    color: AppTokens.accentBlue,
                    shape: BoxShape.circle,
                  ),
                ),
              ),
          ],
        ),
      ),
    );
  }
}
