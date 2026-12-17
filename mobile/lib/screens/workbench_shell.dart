import 'package:flutter/material.dart';

import '../state/app_controller.dart';
import '../theme/app_theme.dart';
import '../widgets/cross_screen_flight.dart';
import '../widgets/floating_dock.dart';
import '../widgets/stm32_prompt_dialog.dart';
import 'device_tab.dart';
import 'queue_tab.dart';
import 'rewrite_tab.dart';

class WorkbenchShell extends StatefulWidget {
  final AppController controller;
  final bool disable3DWebView;

  const WorkbenchShell({
    super.key,
    required this.controller,
    this.disable3DWebView = false,
  });

  @override
  State<WorkbenchShell> createState() => _WorkbenchShellState();
}

class _WorkbenchShellState extends State<WorkbenchShell> {
  bool _stm32DialogOpen = false;

  @override
  void initState() {
    super.initState();
    _maybeShowStm32Modal();
  }

  @override
  void didUpdateWidget(covariant WorkbenchShell oldWidget) {
    super.didUpdateWidget(oldWidget);
    _maybeShowStm32Modal();
  }

  void _maybeShowStm32Modal() {
    final c = widget.controller;
    if (c.pendingStm32Modal && !_stm32DialogOpen) {
      _stm32DialogOpen = true;
      WidgetsBinding.instance.addPostFrameCallback((_) async {
        if (!mounted) return;
        await c.refreshHardwareStatus();
        if (!mounted) return;
        await showStm32PromptDialog(
          context,
          metrics: c.metrics,
          isDark: c.isDark,
          onConfirm: () {
            c.dismissStm32Modal();
            c.setTab(2); // Jump to Device tab to view live telemetry
          },
          onSkip: () {
            c.dismissStm32Modal();
          },
        );
        _stm32DialogOpen = false;
        if (c.pendingStm32Modal) {
          c.dismissStm32Modal();
        }
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final c = widget.controller;
    final p = Palette(c.isDark);

    if (c.toastMessage != null) {
      final msg = c.toastMessage!;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted) return;
        c.clearToast();
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(msg),
            behavior: SnackBarBehavior.floating,
            duration: const Duration(seconds: 2),
          ),
        );
      });
    }

    return Scaffold(
      backgroundColor: p.bg,
      body: Stack(
        children: [
          IndexedStack(
            index: c.currentTab,
            children: [
              RewriteTab(controller: c),
              QueueTab(controller: c),
              DeviceTab(
                controller: c,
                isActive: c.currentTab == 2,
                disable3DWebView: widget.disable3DWebView,
              ),
            ],
          ),
          Positioned(
            left: 0,
            right: 0,
            bottom: 0,
            child: FloatingObsidianDock(
              currentIndex: c.currentTab,
              hasActiveQueueBadge:
                  c.snapshot.activeJob != null || c.snapshot.queue.isNotEmpty,
              onSelect: c.setTab,
            ),
          ),
          Positioned.fill(
            child: CrossScreenFlightOverlay(
              event: c.activeFlight,
              isDark: c.isDark,
              onFinished: c.clearFlight,
            ),
          ),
        ],
      ),
    );
  }
}
