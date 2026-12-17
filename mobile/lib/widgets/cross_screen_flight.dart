import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../theme/app_theme.dart';

enum FlightDirection { outbound, inbound }

class FlightEvent {
  final int id;
  final FlightDirection direction;
  final String title;
  final String subtitle;

  const FlightEvent({
    required this.id,
    required this.direction,
    required this.title,
    required this.subtitle,
  });
}

/// Tactile cross-screen document flight overlay:
/// - outbound: document card shrinks and arcs upward off the phone -> desktop ESP32 pet
/// - inbound: finished draft glides down from the top edge -> expands into Rewrite result
class CrossScreenFlightOverlay extends StatefulWidget {
  final FlightEvent? event;
  final bool isDark;
  final VoidCallback onFinished;

  const CrossScreenFlightOverlay({
    super.key,
    required this.event,
    required this.isDark,
    required this.onFinished,
  });

  @override
  State<CrossScreenFlightOverlay> createState() =>
      _CrossScreenFlightOverlayState();
}

class _CrossScreenFlightOverlayState extends State<CrossScreenFlightOverlay>
    with SingleTickerProviderStateMixin {
  late final AnimationController _ctrl;
  int _lastPlayedId = -1;

  @override
  void initState() {
    super.initState();
    _ctrl = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 780),
    )..addStatusListener((status) {
        if (status == AnimationStatus.completed) {
          widget.onFinished();
        }
      });
    _maybePlay();
  }

  @override
  void didUpdateWidget(covariant CrossScreenFlightOverlay oldWidget) {
    super.didUpdateWidget(oldWidget);
    _maybePlay();
  }

  void _maybePlay() {
    final ev = widget.event;
    if (ev == null || ev.id == _lastPlayedId) return;
    _lastPlayedId = ev.id;
    if (ev.direction == FlightDirection.outbound) {
      HapticFeedback.mediumImpact();
    } else {
      HapticFeedback.lightImpact();
    }
    _ctrl.forward(from: 0.0);
  }

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final ev = widget.event;
    if (ev == null || !_ctrl.isAnimating && _ctrl.value == 0.0) {
      return const SizedBox.shrink();
    }

    final isOutbound = ev.direction == FlightDirection.outbound;
    final p = Palette(widget.isDark);
    final accent = isOutbound ? AppTokens.accentBlue : AppTokens.onlineDot;

    return IgnorePointer(
      child: AnimatedBuilder(
        animation: _ctrl,
        builder: (context, _) {
          final t = _ctrl.value;
          final curved = isOutbound
              ? Curves.easeInCubic.transform(t)
              : Curves.easeOutCubic.transform(t);

          // Outbound: center -> fly up past top edge (-360px)
          // Inbound: top edge (-260px) -> glide smoothly into result zone (+20px)
          final dy = isOutbound
              ? -360.0 * curved
              : -260.0 * (1.0 - curved) + 20.0 * curved;

          final scale = isOutbound
              ? 1.0 - 0.42 * curved
              : 0.62 + 0.38 * curved;

          final opacity = t < 0.14
              ? (t / 0.14)
              : (t > 0.78 ? ((1.0 - t) / 0.22).clamp(0.0, 1.0) : 1.0);

          return Center(
            child: Transform.translate(
              offset: Offset(0, dy),
              child: Transform.scale(
                scale: scale,
                child: Opacity(
                  opacity: opacity,
                  child: Container(
                    width: 236,
                    padding: const EdgeInsets.symmetric(
                      horizontal: 18,
                      vertical: 14,
                    ),
                    decoration: BoxDecoration(
                      color: p.card,
                      borderRadius: BorderRadius.circular(22),
                      border: Border.all(color: accent, width: 1.6),
                      boxShadow: [
                        BoxShadow(
                          color: accent.withOpacity(0.28),
                          blurRadius: 28,
                          offset: const Offset(0, 10),
                        ),
                      ],
                    ),
                    child: Row(
                      children: [
                        Container(
                          width: 38,
                          height: 38,
                          decoration: BoxDecoration(
                            color: accent.withOpacity(0.14),
                            borderRadius: BorderRadius.circular(12),
                          ),
                          child: Icon(
                            isOutbound
                                ? Icons.north_rounded
                                : Icons.south_rounded,
                            size: 20,
                            color: accent,
                          ),
                        ),
                        const SizedBox(width: 12),
                        Expanded(
                          child: Column(
                            mainAxisSize: MainAxisSize.min,
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                ev.title,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: TextStyle(
                                  fontSize: 14,
                                  fontWeight: FontWeight.w700,
                                  color: p.ink,
                                ),
                              ),
                              const SizedBox(height: 2),
                              Text(
                                ev.subtitle,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: TextStyle(
                                  fontSize: 11,
                                  color: p.subtle,
                                ),
                              ),
                            ],
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            ),
          );
        },
      ),
    );
  }
}
