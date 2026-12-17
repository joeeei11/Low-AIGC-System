import 'package:flutter/material.dart';

import '../models/api_models.dart';
import '../state/app_controller.dart';
import '../theme/app_theme.dart';

class DeviceTab extends StatelessWidget {
  final AppController controller;

  const DeviceTab({super.key, required this.controller});

  @override
  Widget build(BuildContext context) {
    final c = controller;
    final p = Palette(c.isDark);
    final m = c.metrics;
    final stats = c.snapshot.stats;

    final memUsedG = (m.memUsedMb / 1024.0).toStringAsFixed(1);
    final memTotalG = (m.memTotalMb / 1024.0).toStringAsFixed(1);
    final memPct = m.memTotalMb > 0
        ? ((m.memUsedMb * 100) / m.memTotalMb).round()
        : 0;

    return SafeArea(
      bottom: false,
      child: SingleChildScrollView(
        padding: const EdgeInsets.fromLTRB(20, 12, 20, 110),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            // Header
            Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                Text(
                  '设备',
                  style: TextStyle(
                    fontSize: 28,
                    fontWeight: FontWeight.w800,
                    color: p.ink,
                  ),
                ),
                Row(
                  children: [
                    _RoundHeaderBtn(
                      icon: Icons.radar_rounded,
                      palette: p,
                      onTap: c.returnToOnboarding,
                    ),
                    const SizedBox(width: 8),
                    _RoundHeaderBtn(
                      icon: c.isDark
                          ? Icons.light_mode_outlined
                          : Icons.dark_mode_outlined,
                      palette: p,
                      onTap: c.toggleTheme,
                    ),
                  ],
                ),
              ],
            ),
            const SizedBox(height: 16),

            // Pure-black Obsidian Hero Telemetry Card
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(20),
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
                  Row(
                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                    children: [
                      const Text(
                        '泰山派 3M',
                        style: TextStyle(
                          fontSize: 13,
                          fontWeight: FontWeight.w600,
                          color: Color(0xFF9AA0AA),
                        ),
                      ),
                      Container(
                        padding: const EdgeInsets.symmetric(
                          horizontal: 10,
                          vertical: 4,
                        ),
                        decoration: BoxDecoration(
                          color: AppTokens.onlineDot.withOpacity(0.16),
                          borderRadius: BorderRadius.circular(12),
                        ),
                        child: Text(
                          m.available
                              ? '● ${m.npuFreqMhz} MHz'
                              : '● 遥测待机',
                          style: const TextStyle(
                            fontSize: 11,
                            fontWeight: FontWeight.w700,
                            color: AppTokens.onlineDot,
                          ),
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 10),
                  Text(
                    m.available
                        ? '${m.socTempC.toStringAsFixed(1)}°C'
                        : '--.-°C',
                    style: const TextStyle(
                      fontSize: 42,
                      fontWeight: FontWeight.w800,
                      color: Colors.white,
                      letterSpacing: -1,
                    ),
                  ),
                  const SizedBox(height: 4),
                  Text(
                    m.available
                        ? 'NPU ${m.npuTempC.toStringAsFixed(1)}°C  ·  CPU ${m.cpuTempC.toStringAsFixed(1)}°C  ·  Wi-Fi ${m.wifiRssiDbm} dBm'
                        : '非 Linux 节点环境',
                    style: const TextStyle(
                      fontSize: 12,
                      color: Color(0xFF868B90),
                    ),
                  ),
                  const SizedBox(height: 18),
                  // 28-bar vertical hairline thermal spectrum
                  SizedBox(
                    height: 54,
                    child: Row(
                      mainAxisAlignment: MainAxisAlignment.spaceBetween,
                      crossAxisAlignment: CrossAxisAlignment.end,
                      children: List.generate(c.thermalHistory.length, (i) {
                        final temp = c.thermalHistory[i];
                        final norm = ((temp - 30.0) / 45.0).clamp(0.18, 1.0);
                        Color barColor;
                        if (i >= 22) {
                          barColor = AppTokens.onlineDot;
                        } else if (i >= 14) {
                          barColor = const Color(0xFF38BDF8);
                        } else if (i >= 7) {
                          barColor = const Color(0xFF6366F1);
                        } else {
                          barColor = Colors.white.withOpacity(0.24);
                        }
                        return Container(
                          width: 3,
                          height: 54 * norm,
                          decoration: BoxDecoration(
                            color: barColor,
                            borderRadius: BorderRadius.circular(1.5),
                          ),
                        );
                      }),
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(height: 14),

            // 2x2 Precision Bento Grid
            Row(
              children: [
                Expanded(
                  child: _BentoCard(
                    icon: Icons.memory_rounded,
                    iconColor: p.ink,
                    value: m.available ? '$memUsedG / $memTotalG G' : '--',
                    label: m.available ? '内存占用 · $memPct%' : '内存占用',
                    palette: p,
                  ),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: _BentoCard(
                    icon: Icons.show_chart_rounded,
                    iconColor: p.ink,
                    value: m.available ? '${m.cpuLoadPct}%' : '--',
                    label: 'CPU 负载',
                    palette: p,
                  ),
                ),
              ],
            ),
            const SizedBox(height: 12),
            Row(
              children: [
                Expanded(
                  child: _BentoCard(
                    icon: Icons.monitor_rounded,
                    iconColor: c.snapshot.displayConnected
                        ? AppTokens.onlineText
                        : p.subtle,
                    value: c.snapshot.displayConnected ? '已联机' : '未连接',
                    valueColor: c.snapshot.displayConnected
                        ? AppTokens.onlineText
                        : p.ink,
                    label: 'ESP32-C3 桌面屏',
                    palette: p,
                  ),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: _BentoCard(
                    icon: Icons.bar_chart_rounded,
                    iconColor: AppTokens.accentBlue,
                    value: '${stats.totalJobs} 篇',
                    label:
                        '${(stats.totalChars / 1000).toStringAsFixed(1)}k 字 · ${stats.avgTokPerSec.toStringAsFixed(1)} t/s',
                    palette: p,
                  ),
                ),
              ],
            ),
            const SizedBox(height: 14),

            // Power Profile Card (Eco / Balanced / Performance)
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(
                color: p.card,
                borderRadius: BorderRadius.circular(22),
                border: Border.all(color: p.border),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                    children: [
                      Text(
                        '算力功耗档位',
                        style: TextStyle(
                          fontSize: 14,
                          fontWeight: FontWeight.w700,
                          color: p.ink,
                        ),
                      ),
                      Text(
                        '上限 ${m.npuMaxFreqMhz} MHz',
                        style: TextStyle(fontSize: 12, color: p.subtle),
                      ),
                    ],
                  ),
                  const SizedBox(height: 12),
                  Container(
                    padding: const EdgeInsets.all(4),
                    decoration: BoxDecoration(
                      color: p.surface,
                      borderRadius: BorderRadius.circular(20),
                    ),
                    child: Row(
                      children: [
                        ('eco', '节能 500M'),
                        ('balanced', '均衡 800M'),
                        ('performance', '性能 950M'),
                      ].map((entry) {
                        final selected = m.powerProfile == entry.$1;
                        return Expanded(
                          child: GestureDetector(
                            onTap: () => c.updatePowerProfile(entry.$1),
                            child: Container(
                              height: 36,
                              alignment: Alignment.center,
                              decoration: BoxDecoration(
                                color: selected
                                    ? p.primaryBtnBg
                                    : Colors.transparent,
                                borderRadius: BorderRadius.circular(16),
                              ),
                              child: Text(
                                entry.$2,
                                style: TextStyle(
                                  fontSize: 12,
                                  fontWeight: selected
                                      ? FontWeight.w600
                                      : FontWeight.w500,
                                  color: selected ? p.primaryBtnFg : p.muted,
                                ),
                              ),
                            ),
                          ),
                        );
                      }).toList(),
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(height: 12),

            // Global Default Rewrite Mode Card
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(
                color: p.card,
                borderRadius: BorderRadius.circular(22),
                border: Border.all(color: p.border),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    '默认改写模式',
                    style: TextStyle(
                      fontSize: 14,
                      fontWeight: FontWeight.w700,
                      color: p.ink,
                    ),
                  ),
                  const SizedBox(height: 12),
                  Container(
                    padding: const EdgeInsets.all(4),
                    decoration: BoxDecoration(
                      color: p.surface,
                      borderRadius: BorderRadius.circular(20),
                    ),
                    child: Row(
                      children: ['conservative', 'standard', 'deep'].map((m) {
                        final selected = c.snapshot.defaultMode == m;
                        return Expanded(
                          child: GestureDetector(
                            onTap: () => c.updateDefaultMode(m),
                            child: Container(
                              height: 36,
                              alignment: Alignment.center,
                              decoration: BoxDecoration(
                                color: selected
                                    ? p.primaryBtnBg
                                    : Colors.transparent,
                                borderRadius: BorderRadius.circular(16),
                              ),
                              child: Text(
                                modeLabel(m),
                                style: TextStyle(
                                  fontSize: 12,
                                  fontWeight: selected
                                      ? FontWeight.w600
                                      : FontWeight.w500,
                                  color: selected ? p.primaryBtnFg : p.muted,
                                ),
                              ),
                            ),
                          ),
                        );
                      }).toList(),
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(height: 12),

            // Node ID + IP footer strip
            Container(
              width: double.infinity,
              padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 14),
              decoration: BoxDecoration(
                color: p.card,
                borderRadius: BorderRadius.circular(18),
                border: Border.all(color: p.border),
              ),
              alignment: Alignment.center,
              child: Text(
                '${c.connectedNode?.nodeId ?? '--'} · ${c.connectedNode?.host ?? c.snapshot.nodeIp}',
                style: TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.w500,
                  color: p.subtle,
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _RoundHeaderBtn extends StatelessWidget {
  final IconData icon;
  final Palette palette;
  final VoidCallback onTap;

  const _RoundHeaderBtn({
    required this.icon,
    required this.palette,
    required this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: onTap,
      child: Container(
        width: 38,
        height: 38,
        decoration: BoxDecoration(
          color: palette.card,
          shape: BoxShape.circle,
          border: Border.all(color: palette.border),
        ),
        child: Icon(icon, size: 18, color: palette.ink),
      ),
    );
  }
}

class _BentoCard extends StatelessWidget {
  final IconData icon;
  final Color iconColor;
  final String value;
  final Color? valueColor;
  final String label;
  final Palette palette;

  const _BentoCard({
    required this.icon,
    required this.iconColor,
    required this.value,
    this.valueColor,
    required this.label,
    required this.palette,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: palette.card,
        borderRadius: BorderRadius.circular(22),
        border: Border.all(color: palette.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Container(
            width: 32,
            height: 32,
            decoration: BoxDecoration(
              color: palette.surface,
              shape: BoxShape.circle,
            ),
            child: Icon(icon, size: 16, color: iconColor),
          ),
          const SizedBox(height: 14),
          Text(
            value,
            style: TextStyle(
              fontSize: 20,
              fontWeight: FontWeight.w800,
              color: valueColor ?? palette.ink,
            ),
          ),
          const SizedBox(height: 3),
          Text(
            label,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: TextStyle(fontSize: 12, color: palette.subtle),
          ),
        ],
      ),
    );
  }
}
