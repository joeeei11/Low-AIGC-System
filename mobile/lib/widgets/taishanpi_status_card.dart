import 'dart:math' as math;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:model_viewer_plus/model_viewer_plus.dart';

import '../models/api_models.dart';
import '../theme/app_theme.dart';

/// Honest SoC overall thermal zone derived from the RK3576 thermal sensor.
/// Intentionally represents whole-SoC temperature (not fake per-component thermal imaging).
class SocThermalZone {
  final String label;
  final Color color;
  final double progress; // 0.0 .. 1.0 mapped across 30°C .. 85°C

  const SocThermalZone({
    required this.label,
    required this.color,
    required this.progress,
  });
}

SocThermalZone thermalZoneForTemp(double tempC, {required bool available}) {
  if (!available) {
    return const SocThermalZone(
      label: '遥测待机',
      color: Color(0xFF64748B),
      progress: 0.12,
    );
  }
  final norm = ((tempC - 30.0) / 55.0).clamp(0.08, 1.0);
  if (tempC < 50.0) {
    return SocThermalZone(
      label: '温控良好',
      color: AppTokens.onlineDot,
      progress: norm,
    );
  }
  if (tempC < 65.0) {
    return SocThermalZone(
      label: '负载平稳',
      color: const Color(0xFF38BDF8),
      progress: norm,
    );
  }
  if (tempC < 78.0) {
    return SocThermalZone(
      label: '高载升温',
      color: const Color(0xFFF59E0B),
      progress: norm,
    );
  }
  return SocThermalZone(
    label: '降频预警',
    color: const Color(0xFFEF4444),
    progress: norm,
  );
}

String _powerProfileShortLabel(String profile) {
  switch (profile) {
    case 'eco':
      return '节能 500M';
    case 'performance':
      return '性能 950M';
    case 'balanced':
    default:
      return '均衡 800M';
  }
}

enum _DeviceModelTab { rk3576, esp32 }

class TaishanPiStatusCard extends StatefulWidget {
  final SystemMetrics metrics;
  final List<double> thermalHistory;
  final bool displayConnected;
  final bool enable3DModel;
  final bool disableWebView;

  const TaishanPiStatusCard({
    super.key,
    required this.metrics,
    required this.thermalHistory,
    required this.displayConnected,
    required this.enable3DModel,
    this.disableWebView = false,
  });

  @override
  State<TaishanPiStatusCard> createState() => _TaishanPiStatusCardState();
}

class _TaishanPiStatusCardState extends State<TaishanPiStatusCard> {
  _DeviceModelTab _selectedModel = _DeviceModelTab.rk3576;

  @override
  Widget build(BuildContext context) {
    final m = widget.metrics;
    final isRk = _selectedModel == _DeviceModelTab.rk3576;
    final rkZone = thermalZoneForTemp(m.socTempC, available: m.available);
    final ringColor = isRk
        ? rkZone.color
        : (widget.displayConnected
            ? AppTokens.onlineDot
            : const Color(0xFF64748B));
    final ringProgress =
        isRk ? rkZone.progress : (widget.displayConnected ? 1.0 : 0.16);
    final ringAvailable = isRk ? m.available : widget.displayConnected;

    final useWebView = widget.enable3DModel &&
        !widget.disableWebView &&
        !kIsWeb &&
        (defaultTargetPlatform == TargetPlatform.android ||
            defaultTargetPlatform == TargetPlatform.iOS);

    final modelAsset =
        isRk ? 'assets/models/taishanpi3.glb' : 'assets/models/esp32.glb';
    final modelAlt = isRk ? '泰山派 3M · RK3576 3D 实物模型' : 'ESP32-C3 桌面屏 3D 实物模型';

    return Container(
      width: double.infinity,
      padding: const EdgeInsets.fromLTRB(20, 18, 20, 20),
      decoration: BoxDecoration(
        color: AppTokens.lightInk,
        borderRadius: BorderRadius.circular(26),
        border: Border.all(
          color: Colors.white.withOpacity(0.08),
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          // Top header row: 3D Device Switcher + Live status pill
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              Container(
                padding: const EdgeInsets.all(3),
                decoration: BoxDecoration(
                  color: Colors.white.withOpacity(0.07),
                  borderRadius: BorderRadius.circular(14),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    _ModelSwitchChip(
                      label: '泰山派 3M',
                      selected: isRk,
                      onTap: () =>
                          setState(() => _selectedModel = _DeviceModelTab.rk3576),
                    ),
                    _ModelSwitchChip(
                      label: 'ESP32-C3',
                      selected: !isRk,
                      onTap: () =>
                          setState(() => _selectedModel = _DeviceModelTab.esp32),
                    ),
                  ],
                ),
              ),
              Container(
                padding: const EdgeInsets.symmetric(
                  horizontal: 10,
                  vertical: 4,
                ),
                decoration: BoxDecoration(
                  color: ringColor.withOpacity(0.16),
                  borderRadius: BorderRadius.circular(12),
                ),
                child: Text(
                  isRk
                      ? (m.available ? '● ${m.npuFreqMhz} MHz' : '● 遥测待机')
                      : (widget.displayConnected ? '● USB 已联机' : '● 等待接入'),
                  style: TextStyle(
                    fontSize: 11,
                    fontWeight: FontWeight.w700,
                    color: ringColor,
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),

          // Persistent 3D Stage + Honest Status Ring
          SizedBox(
            height: 214,
            width: double.infinity,
            child: Stack(
              alignment: Alignment.center,
              children: [
                // Subtle ambient glow
                Container(
                  width: 186,
                  height: 186,
                  decoration: BoxDecoration(
                    shape: BoxShape.circle,
                    gradient: RadialGradient(
                      colors: [
                        ringColor.withOpacity(ringAvailable ? 0.14 : 0.06),
                        Colors.transparent,
                      ],
                      stops: const [0.25, 1.0],
                    ),
                  ),
                ),
                // Honest SoC thermal / ESP32 link status arc ring
                SizedBox(
                  width: 198,
                  height: 198,
                  child: CustomPaint(
                    painter: _SocThermalRingPainter(
                      progress: ringProgress,
                      accentColor: ringColor,
                      available: ringAvailable,
                    ),
                  ),
                ),
                // Embedded 3D GLB viewport (ValueKey forces clean WebView reload on switch)
                SizedBox(
                  width: 176,
                  height: 176,
                  child: ClipOval(
                    child: useWebView
                        ? ModelViewer(
                            key: ValueKey('device-3d-$modelAsset'),
                            src: modelAsset,
                            alt: modelAlt,
                            backgroundColor: Colors.transparent,
                            cameraControls: true,
                            autoRotate: true,
                            autoRotateDelay: 1500,
                            rotationPerSecond: '12deg',
                            disableZoom: false,
                            shadowIntensity: 0.5,
                            exposure: 1.08,
                            cameraOrbit: isRk
                                ? '36deg 60deg 118%'
                                : '32deg 64deg 116%',
                          )
                        : _Fallback3DBoardBadge(
                            zoneColor: ringColor,
                            chipTitle: isRk ? 'RK3576' : 'ESP32-C3',
                          ),
                  ),
                ),
                // Bottom-left HUD pill: 360° interactive hint
                Positioned(
                  left: 0,
                  bottom: 0,
                  child: Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 9,
                      vertical: 4,
                    ),
                    decoration: BoxDecoration(
                      color: Colors.white.withOpacity(0.06),
                      borderRadius: BorderRadius.circular(10),
                      border: Border.all(
                        color: Colors.white.withOpacity(0.08),
                      ),
                    ),
                    child: const Text(
                      '360° 实物视角',
                      style: TextStyle(
                        fontSize: 10,
                        fontWeight: FontWeight.w500,
                        color: Color(0xFF9AA0AA),
                      ),
                    ),
                  ),
                ),
                // Bottom-right HUD pill: Status label
                Positioned(
                  right: 0,
                  bottom: 0,
                  child: Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 9,
                      vertical: 4,
                    ),
                    decoration: BoxDecoration(
                      color: ringColor.withOpacity(0.14),
                      borderRadius: BorderRadius.circular(10),
                      border: Border.all(
                        color: ringColor.withOpacity(0.32),
                      ),
                    ),
                    child: Text(
                      isRk
                          ? 'SoC · ${rkZone.label}'
                          : (widget.displayConnected
                              ? '桌面屏 · 已联机'
                              : '桌面屏 · 未连接'),
                      style: TextStyle(
                        fontSize: 10,
                        fontWeight: FontWeight.w700,
                        color: ringColor,
                      ),
                    ),
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(height: 14),

          if (isRk) ...[
            // Primary SoC Temperature Readout + Secondary Sensor Breakdown
            Row(
              crossAxisAlignment: CrossAxisAlignment.end,
              children: [
                Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      'SoC 整体温度 · ${_powerProfileShortLabel(m.powerProfile)}',
                      style: const TextStyle(
                        fontSize: 11,
                        fontWeight: FontWeight.w500,
                        color: Color(0xFF868B90),
                      ),
                    ),
                    const SizedBox(height: 2),
                    Text(
                      m.available
                          ? '${m.socTempC.toStringAsFixed(1)}°C'
                          : '--.-°C',
                      style: const TextStyle(
                        fontSize: 38,
                        fontWeight: FontWeight.w800,
                        color: Colors.white,
                        letterSpacing: -1,
                        height: 1.05,
                      ),
                    ),
                  ],
                ),
                const Spacer(),
                Column(
                  crossAxisAlignment: CrossAxisAlignment.end,
                  children: [
                    Text(
                      m.available
                          ? 'NPU ${m.npuTempC.toStringAsFixed(1)}°C  ·  CPU ${m.cpuTempC.toStringAsFixed(1)}°C'
                          : '非 Linux 节点环境',
                      style: const TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w500,
                        color: Color(0xFFCBD5E1),
                      ),
                    ),
                    const SizedBox(height: 4),
                    Text(
                      m.available
                          ? 'Wi-Fi ${m.wifiRssiDbm} dBm  ·  热区 30–85°C'
                          : '连接 RK3576 后启用实时遥测',
                      style: const TextStyle(
                        fontSize: 11,
                        color: Color(0xFF868B90),
                      ),
                    ),
                  ],
                ),
              ],
            ),
            const SizedBox(height: 16),

            // 28-bar vertical hairline thermal spectrum
            SizedBox(
              height: 46,
              child: Row(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                crossAxisAlignment: CrossAxisAlignment.end,
                children: List.generate(widget.thermalHistory.length, (i) {
                  final temp = widget.thermalHistory[i];
                  final norm = ((temp - 30.0) / 45.0).clamp(0.18, 1.0);
                  Color barColor;
                  if (i >= widget.thermalHistory.length - 6) {
                    barColor = rkZone.color;
                  } else if (i >= 14) {
                    barColor = const Color(0xFF38BDF8);
                  } else if (i >= 7) {
                    barColor = const Color(0xFF6366F1);
                  } else {
                    barColor = Colors.white.withOpacity(0.22);
                  }
                  return Container(
                    width: 3,
                    height: 46 * norm,
                    decoration: BoxDecoration(
                      color: barColor,
                      borderRadius: BorderRadius.circular(1.5),
                    ),
                  );
                }),
              ),
            ),
          ] else ...[
            // ESP32-C3 Companion Readout
            Row(
              crossAxisAlignment: CrossAxisAlignment.end,
              children: [
                Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const Text(
                      'ESP32-C3 桌面伴侣屏',
                      style: TextStyle(
                        fontSize: 11,
                        fontWeight: FontWeight.w500,
                        color: Color(0xFF868B90),
                      ),
                    ),
                    const SizedBox(height: 4),
                    Text(
                      widget.displayConnected ? '8 态桌宠在线' : '等待 USB 接入',
                      style: const TextStyle(
                        fontSize: 26,
                        fontWeight: FontWeight.w800,
                        color: Colors.white,
                        letterSpacing: -0.5,
                        height: 1.1,
                      ),
                    ),
                  ],
                ),
                const Spacer(),
                const Column(
                  crossAxisAlignment: CrossAxisAlignment.end,
                  children: [
                    Text(
                      '240×320 IPS · 60 MHz',
                      style: TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w500,
                        color: Color(0xFFCBD5E1),
                      ),
                    ),
                    SizedBox(height: 4),
                    Text(
                      'USB-HOST · /dev/ttyESP32',
                      style: TextStyle(
                        fontSize: 11,
                        color: Color(0xFF868B90),
                      ),
                    ),
                  ],
                ),
              ],
            ),
          ],
        ],
      ),
    );
  }
}

class _ModelSwitchChip extends StatelessWidget {
  final String label;
  final bool selected;
  final VoidCallback onTap;

  const _ModelSwitchChip({
    required this.label,
    required this.selected,
    required this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: onTap,
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 180),
        padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 5),
        decoration: BoxDecoration(
          color: selected ? Colors.white : Colors.transparent,
          borderRadius: BorderRadius.circular(11),
        ),
        child: Text(
          label,
          style: TextStyle(
            fontSize: 11,
            fontWeight: selected ? FontWeight.w700 : FontWeight.w500,
            color: selected ? AppTokens.lightInk : const Color(0xFF9AA0AA),
          ),
        ),
      ),
    );
  }
}

class _Fallback3DBoardBadge extends StatelessWidget {
  final Color zoneColor;
  final String chipTitle;

  const _Fallback3DBoardBadge({
    required this.zoneColor,
    required this.chipTitle,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      decoration: BoxDecoration(
        color: Colors.white.withOpacity(0.03),
        shape: BoxShape.circle,
        border: Border.all(
          color: Colors.white.withOpacity(0.06),
        ),
      ),
      child: Column(
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          Icon(
            Icons.developer_board_rounded,
            size: 36,
            color: zoneColor.withOpacity(0.9),
          ),
          const SizedBox(height: 8),
          const Text(
            '3D MODEL',
            style: TextStyle(
              fontSize: 10,
              fontWeight: FontWeight.w700,
              letterSpacing: 1.4,
              color: Color(0xFF868B90),
            ),
          ),
          const SizedBox(height: 2),
          Text(
            chipTitle,
            style: const TextStyle(
              fontSize: 13,
              fontWeight: FontWeight.w700,
              color: Colors.white,
            ),
          ),
        ],
      ),
    );
  }
}

class _SocThermalRingPainter extends CustomPainter {
  final double progress;
  final Color accentColor;
  final bool available;

  const _SocThermalRingPainter({
    required this.progress,
    required this.accentColor,
    required this.available,
  });

  @override
  void paint(Canvas canvas, Size size) {
    final center = Offset(size.width / 2, size.height / 2);
    final radius = (size.shortestSide / 2) - 6;

    // 270-degree open arc starting from bottom-left (135 deg) clockwise
    const startAngle = 135.0 * math.pi / 180.0;
    const totalSweep = 270.0 * math.pi / 180.0;
    final rect = Rect.fromCircle(center: center, radius: radius);

    // Subtle outer hairline guide ring
    final guidePaint = Paint()
      ..color = Colors.white.withOpacity(0.06)
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.0;
    canvas.drawArc(
      Rect.fromCircle(center: center, radius: radius + 4),
      startAngle,
      totalSweep,
      false,
      guidePaint,
    );

    // Base track arc
    final trackPaint = Paint()
      ..color = Colors.white.withOpacity(0.11)
      ..style = PaintingStyle.stroke
      ..strokeWidth = 3.5
      ..strokeCap = StrokeCap.round;
    canvas.drawArc(rect, startAngle, totalSweep, false, trackPaint);

    // Active SoC temperature progress arc
    final activeSweep = totalSweep * progress.clamp(0.05, 1.0);
    final activePaint = Paint()
      ..color = available ? accentColor : accentColor.withOpacity(0.45)
      ..style = PaintingStyle.stroke
      ..strokeWidth = 4.0
      ..strokeCap = StrokeCap.round;
    canvas.drawArc(rect, startAngle, activeSweep, false, activePaint);

    // Terminal indicator dot on the arc tip
    final tipAngle = startAngle + activeSweep;
    final tip = Offset(
      center.dx + radius * math.cos(tipAngle),
      center.dy + radius * math.sin(tipAngle),
    );
    final dotGlowPaint = Paint()
      ..color = accentColor.withOpacity(available ? 0.35 : 0.15)
      ..style = PaintingStyle.fill;
    canvas.drawCircle(tip, 6.0, dotGlowPaint);

    final dotCorePaint = Paint()
      ..color = available ? Colors.white : const Color(0xFF94A3B8)
      ..style = PaintingStyle.fill;
    canvas.drawCircle(tip, 2.5, dotCorePaint);
  }

  @override
  bool shouldRepaint(covariant _SocThermalRingPainter oldDelegate) {
    return oldDelegate.progress != progress ||
        oldDelegate.accentColor != accentColor ||
        oldDelegate.available != available;
  }
}
