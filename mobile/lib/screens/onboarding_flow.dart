import 'package:flutter/material.dart';

import '../models/api_models.dart';
import '../state/app_controller.dart';
import '../theme/app_theme.dart';
import '../widgets/model_3d_viewport.dart';

/// 2 full-screen 3D onboarding steps (Step 1: TaishanPi 3M -> Step 2: ESP32-C3 skippable).
/// Step 3 (STM32) is shown as a clean modal dialog upon entering the Workbench.
class OnboardingFlow extends StatefulWidget {
  final AppController controller;
  final bool disable3DWebView;

  const OnboardingFlow({
    super.key,
    required this.controller,
    this.disable3DWebView = false,
  });

  @override
  State<OnboardingFlow> createState() => _OnboardingFlowState();
}

class _OnboardingFlowState extends State<OnboardingFlow> {
  int _step = 0; // 0 = TaishanPi 3M, 1 = ESP32-C3

  AppController get c => widget.controller;

  Future<void> _connectNode(DiscoveredNode node) async {
    final ok = await c.connectToNode(node);
    if (ok && mounted) {
      setState(() => _step = 1);
    }
  }

  Future<void> _openManualIpSheet() async {
    final p = Palette(c.isDark);
    final hostCtrl = TextEditingController(
      text: c.discoveredNodes.isNotEmpty ? c.discoveredNodes.first.host : '',
    );
    final portCtrl = TextEditingController(text: '8000');

    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      backgroundColor: p.card,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(28)),
      ),
      builder: (ctx) {
        return Padding(
          padding: EdgeInsets.fromLTRB(
            24,
            24,
            24,
            MediaQuery.of(ctx).viewInsets.bottom + 24,
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                '手动输入 IP',
                style: TextStyle(
                  fontSize: 20,
                  fontWeight: FontWeight.w700,
                  color: p.ink,
                ),
              ),
              const SizedBox(height: 16),
              Row(
                children: [
                  Expanded(
                    flex: 3,
                    child: TextField(
                      controller: hostCtrl,
                      keyboardType: TextInputType.url,
                      style: TextStyle(color: p.ink),
                      decoration: InputDecoration(
                        hintText: '192.168.x.x',
                        hintStyle: TextStyle(color: p.subtle),
                        filled: true,
                        fillColor: p.surface,
                        border: OutlineInputBorder(
                          borderRadius: BorderRadius.circular(14),
                          borderSide: BorderSide.none,
                        ),
                      ),
                    ),
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    flex: 1,
                    child: TextField(
                      controller: portCtrl,
                      keyboardType: TextInputType.number,
                      style: TextStyle(color: p.ink),
                      decoration: InputDecoration(
                        hintText: '8000',
                        hintStyle: TextStyle(color: p.subtle),
                        filled: true,
                        fillColor: p.surface,
                        border: OutlineInputBorder(
                          borderRadius: BorderRadius.circular(14),
                          borderSide: BorderSide.none,
                        ),
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 18),
              SizedBox(
                width: double.infinity,
                height: 52,
                child: ElevatedButton(
                  onPressed: () async {
                    final host = hostCtrl.text.trim();
                    final port = int.tryParse(portCtrl.text.trim()) ?? 8000;
                    if (host.isEmpty) return;
                    Navigator.of(ctx).pop();
                    final ok = await c.connectManual(host, port: port);
                    if (ok && mounted) {
                      setState(() => _step = 1);
                    }
                  },
                  style: ElevatedButton.styleFrom(
                    elevation: 0,
                    backgroundColor: p.primaryBtnBg,
                    foregroundColor: p.primaryBtnFg,
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(26),
                    ),
                  ),
                  child: const Text(
                    '连接设备',
                    style: TextStyle(fontSize: 15, fontWeight: FontWeight.w600),
                  ),
                ),
              ),
            ],
          ),
        );
      },
    );
  }

  @override
  Widget build(BuildContext context) {
    final p = Palette(c.isDark);
    return Scaffold(
      backgroundColor: p.bg,
      body: SafeArea(
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 16),
          child: _step == 0 ? _buildStep1Rk3576(p) : _buildStep2Esp32(p),
        ),
      ),
    );
  }

  Widget _buildStepIndicator(Palette p, int activeIndex) {
    return Row(
      children: [
        for (var i = 0; i < 3; i++) ...[
          AnimatedContainer(
            duration: const Duration(milliseconds: 220),
            width: i == activeIndex ? 24 : 10,
            height: 3,
            decoration: BoxDecoration(
              color: i <= activeIndex ? p.ink : p.border,
              borderRadius: BorderRadius.circular(2),
            ),
          ),
          if (i < 2) const SizedBox(width: 4),
        ],
        const SizedBox(width: 10),
        Text(
          '0${activeIndex + 1} / 03',
          style: TextStyle(
            fontSize: 11,
            fontWeight: FontWeight.w500,
            color: p.subtle,
          ),
        ),
      ],
    );
  }

  Widget _buildStep1Rk3576(Palette p) {
    final node = c.discoveredNodes.isNotEmpty ? c.discoveredNodes.first : null;

    return Column(
      key: const ValueKey('onboarding-step-rk3576'),
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          children: [
            _buildStepIndicator(p, 0),
            GestureDetector(
              onTap: () => c.scanLan(),
              child: Text(
                c.isScanning ? '扫描中...' : '刷新',
                style: TextStyle(
                  fontSize: 13,
                  fontWeight: FontWeight.w500,
                  color: p.muted,
                ),
              ),
            ),
          ],
        ),
        const SizedBox(height: 12),
        Text(
          '连接泰山派 3M',
          style: TextStyle(
            fontSize: 28,
            fontWeight: FontWeight.w700,
            color: p.ink,
          ),
        ),
        const SizedBox(height: 20),
        Expanded(
          child: Model3DViewport(
            assetPath: 'assets/models/taishanpi3.glb',
            altLabel: '泰山派 3M · RK3576',
            isDark: c.isDark,
            disableWebView: widget.disable3DWebView,
          ),
        ),
        const SizedBox(height: 18),
        _DeviceStatusCard(
          palette: p,
          icon: Icons.memory_rounded,
          title: node?.nodeName ?? '泰山派 3M-RK3576',
          subtitle: node != null
              ? '${node.host}:${node.httpPort}'
              : (c.isScanning ? '扫描局域网...' : '未发现设备'),
          badgeText: node != null ? '● 在线' : '离线',
          isOnline: node != null,
        ),
        if (c.connectionError != null) ...[
          const SizedBox(height: 8),
          Text(
            c.connectionError!,
            style: const TextStyle(fontSize: 12, color: AppTokens.dangerRed),
          ),
        ],
        const SizedBox(height: 24),
        SizedBox(
          width: double.infinity,
          height: 54,
          child: ElevatedButton(
            onPressed: c.isConnecting
                ? null
                : () {
                    if (node != null) {
                      _connectNode(node);
                    } else {
                      _openManualIpSheet();
                    }
                  },
            style: ElevatedButton.styleFrom(
              elevation: 0,
              backgroundColor: p.primaryBtnBg,
              foregroundColor: p.primaryBtnFg,
              shape: RoundedRectangleBorder(
                borderRadius: BorderRadius.circular(27),
              ),
            ),
            child: Text(
              c.isConnecting ? '连接中...' : '连接设备',
              style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w600),
            ),
          ),
        ),
        const SizedBox(height: 10),
        Center(
          child: TextButton(
            onPressed: _openManualIpSheet,
            child: Text(
              '手动输入 IP',
              style: TextStyle(
                fontSize: 13,
                fontWeight: FontWeight.w500,
                color: p.muted,
              ),
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildStep2Esp32(Palette p) {
    final espReady =
        c.health?.displayConnected ?? c.snapshot.displayConnected;

    return Column(
      key: const ValueKey('onboarding-step-esp32'),
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          children: [
            _buildStepIndicator(p, 1),
            GestureDetector(
              onTap: () => c.enterWorkbench(showStm32Prompt: true),
              child: Text(
                '跳过',
                style: TextStyle(
                  fontSize: 14,
                  fontWeight: FontWeight.w500,
                  color: p.muted,
                ),
              ),
            ),
          ],
        ),
        const SizedBox(height: 12),
        Text(
          '连接 ESP32-C3',
          style: TextStyle(
            fontSize: 28,
            fontWeight: FontWeight.w700,
            color: p.ink,
          ),
        ),
        const SizedBox(height: 20),
        Expanded(
          child: Model3DViewport(
            assetPath: 'assets/models/esp32.glb',
            altLabel: 'ESP32-C3 显示终端',
            isDark: c.isDark,
            disableWebView: widget.disable3DWebView,
          ),
        ),
        const SizedBox(height: 18),
        _DeviceStatusCard(
          palette: p,
          icon: Icons.monitor_rounded,
          title: 'ESP32-C3 实体屏',
          subtitle: 'USB-HOST · /dev/ttyESP32',
          badgeText: espReady ? '● 已就绪' : '等待接入',
          isOnline: espReady,
        ),
        const SizedBox(height: 24),
        SizedBox(
          width: double.infinity,
          height: 54,
          child: ElevatedButton(
            onPressed: () async {
              await c.refreshHardwareStatus();
              c.enterWorkbench(showStm32Prompt: true);
            },
            style: ElevatedButton.styleFrom(
              elevation: 0,
              backgroundColor: p.primaryBtnBg,
              foregroundColor: p.primaryBtnFg,
              shape: RoundedRectangleBorder(
                borderRadius: BorderRadius.circular(27),
              ),
            ),
            child: const Text(
              '连接屏幕',
              style: TextStyle(fontSize: 15, fontWeight: FontWeight.w600),
            ),
          ),
        ),
        const SizedBox(height: 10),
        Center(
          child: TextButton(
            onPressed: () => c.enterWorkbench(showStm32Prompt: true),
            child: Text(
              '暂时跳过',
              style: TextStyle(
                fontSize: 13,
                fontWeight: FontWeight.w500,
                color: p.muted,
              ),
            ),
          ),
        ),
      ],
    );
  }
}

class _DeviceStatusCard extends StatelessWidget {
  final Palette palette;
  final IconData icon;
  final String title;
  final String subtitle;
  final String badgeText;
  final bool isOnline;

  const _DeviceStatusCard({
    required this.palette,
    required this.icon,
    required this.title,
    required this.subtitle,
    required this.badgeText,
    required this.isOnline,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      height: 72,
      padding: const EdgeInsets.symmetric(horizontal: 16),
      decoration: BoxDecoration(
        color: palette.card,
        borderRadius: BorderRadius.circular(20),
        border: Border.all(
          color: isOnline ? palette.ink : palette.border,
          width: isOnline ? 1.5 : 1,
        ),
      ),
      child: Row(
        children: [
          Container(
            width: 38,
            height: 38,
            decoration: BoxDecoration(
              color: palette.ink,
              shape: BoxShape.circle,
            ),
            child: Icon(icon, size: 18, color: palette.card),
          ),
          const SizedBox(width: 12),
          Expanded(
            child: Column(
              mainAxisAlignment: MainAxisAlignment.center,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  title,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    fontSize: 15,
                    fontWeight: FontWeight.w700,
                    color: palette.ink,
                  ),
                ),
                const SizedBox(height: 2),
                Text(
                  subtitle,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(fontSize: 12, color: palette.subtle),
                ),
              ],
            ),
          ),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
            decoration: BoxDecoration(
              color: isOnline ? AppTokens.onlineBg : palette.surface,
              borderRadius: BorderRadius.circular(11),
            ),
            child: Text(
              badgeText,
              style: TextStyle(
                fontSize: 10,
                fontWeight: FontWeight.w700,
                color: isOnline ? AppTokens.onlineText : palette.subtle,
              ),
            ),
          ),
        ],
      ),
    );
  }
}
