import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:share_plus/share_plus.dart';

import '../models/api_models.dart';
import '../state/app_controller.dart';
import '../theme/app_theme.dart';
import '../widgets/tick_progress_bar.dart';

class RewriteTab extends StatefulWidget {
  final AppController controller;

  const RewriteTab({super.key, required this.controller});

  @override
  State<RewriteTab> createState() => _RewriteTabState();
}

class _RewriteTabState extends State<RewriteTab> {
  late final TextEditingController _textCtrl;

  AppController get c => widget.controller;

  @override
  void initState() {
    super.initState();
    _textCtrl = TextEditingController(text: c.draftText);
  }

  @override
  void didUpdateWidget(covariant RewriteTab oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (_textCtrl.text != c.draftText) {
      _textCtrl.text = c.draftText;
    }
  }

  @override
  void dispose() {
    _textCtrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final p = Palette(c.isDark);
    final active = c.snapshot.activeJob;
    final outputText = active?.combinedText ?? '';
    final isRunning = active?.status == 'running';
    final isPaused = active?.status == 'paused';
    final speed = active != null && active.tokPerSecEst > 0
        ? '${active.tokPerSecEst.toStringAsFixed(1)} t/s'
        : '${c.snapshot.stats.avgTokPerSec.toStringAsFixed(1)} t/s';

    return SafeArea(
      bottom: false,
      child: SingleChildScrollView(
        padding: const EdgeInsets.fromLTRB(20, 12, 20, 110),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            // Top bar
            Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                Text(
                  'AIGCwriter',
                  style: TextStyle(
                    fontSize: 24,
                    fontWeight: FontWeight.w800,
                    color: p.ink,
                    letterSpacing: -0.5,
                  ),
                ),
                Row(
                  children: [
                    Container(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 12,
                        vertical: 7,
                      ),
                      decoration: BoxDecoration(
                        color: p.card,
                        borderRadius: BorderRadius.circular(18),
                        border: Border.all(color: p.border),
                      ),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Container(
                            width: 7,
                            height: 7,
                            decoration: BoxDecoration(
                              color: c.isConnected
                                  ? AppTokens.onlineDot
                                  : AppTokens.dangerRed,
                              shape: BoxShape.circle,
                            ),
                          ),
                          const SizedBox(width: 6),
                          Text(
                            'RK3576 · $speed',
                            style: TextStyle(
                              fontSize: 12,
                              fontWeight: FontWeight.w600,
                              color: p.ink,
                            ),
                          ),
                        ],
                      ),
                    ),
                    const SizedBox(width: 8),
                    GestureDetector(
                      onTap: c.toggleTheme,
                      child: Container(
                        width: 34,
                        height: 34,
                        decoration: BoxDecoration(
                          color: p.card,
                          shape: BoxShape.circle,
                          border: Border.all(color: p.border),
                        ),
                        child: Icon(
                          c.isDark
                              ? Icons.light_mode_outlined
                              : Icons.dark_mode_outlined,
                          size: 16,
                          color: p.ink,
                        ),
                      ),
                    ),
                  ],
                ),
              ],
            ),
            const SizedBox(height: 16),

            // Collapsible Source Capsule / Editor
            _buildSourceCapsule(p),
            const SizedBox(height: 12),

            // Monochrome 3-mode selector
            _buildModeSelector(p),
            const SizedBox(height: 14),

            // Streaming Result Card
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(18),
              decoration: BoxDecoration(
                color: p.card,
                borderRadius: BorderRadius.circular(24),
                border: Border.all(color: p.border),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                    children: [
                      Text(
                        '流式改写结果',
                        style: TextStyle(
                          fontSize: 15,
                          fontWeight: FontWeight.w700,
                          color: p.ink,
                        ),
                      ),
                      Container(
                        padding: const EdgeInsets.all(3),
                        decoration: BoxDecoration(
                          color: p.surface,
                          borderRadius: BorderRadius.circular(14),
                        ),
                        child: Row(
                          children: [
                            _DiffChip(
                              label: '纯净',
                              selected: !c.diffMode,
                              palette: p,
                              onTap: () => c.setDiffMode(false),
                            ),
                            _DiffChip(
                              label: '对比',
                              selected: c.diffMode,
                              palette: p,
                              onTap: () => c.setDiffMode(true),
                            ),
                          ],
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 8),
                  Text(
                    active != null
                        ? '${active.segDone} / ${active.segTotal} · ${active.progressPct}%'
                        : '待命',
                    style: TextStyle(
                      fontSize: 12,
                      fontWeight: FontWeight.w500,
                      color: p.subtle,
                    ),
                  ),
                  const SizedBox(height: 10),
                  TickProgressBar(
                    progressPct: active?.progressPct ?? 0,
                    isDark: c.isDark,
                    isRunning: isRunning,
                  ),
                  const SizedBox(height: 18),

                  // Result text or side-by-side / inline Diff view
                  ConstrainedBox(
                    constraints: const BoxConstraints(minHeight: 190),
                    child: outputText.isEmpty
                        ? Center(
                            child: Padding(
                              padding: const EdgeInsets.symmetric(vertical: 56),
                              child: Text(
                                '输入原文并开始改写',
                                style: TextStyle(
                                  fontSize: 14,
                                  color: p.subtle,
                                ),
                              ),
                            ),
                          )
                        : (c.diffMode && (c.lastSubmittedSource ?? '').isNotEmpty)
                            ? _buildDiffText(
                                c.lastSubmittedSource!,
                                outputText,
                                p,
                              )
                            : SelectableText(
                                isRunning ? '$outputText |' : outputText,
                                style: TextStyle(
                                  fontSize: 15,
                                  height: 1.72,
                                  color: p.ink,
                                ),
                              ),
                  ),

                  // Warning strip (when warnings exist)
                  if (c.liveWarnings.isNotEmpty) ...[
                    const SizedBox(height: 14),
                    Container(
                      width: double.infinity,
                      padding: const EdgeInsets.symmetric(
                        horizontal: 14,
                        vertical: 12,
                      ),
                      decoration: BoxDecoration(
                        color: c.isDark
                            ? AppTokens.warnText.withOpacity(0.18)
                            : AppTokens.warnBg,
                        borderRadius: BorderRadius.circular(14),
                        border: Border.all(
                          color: c.isDark
                              ? AppTokens.warnText.withOpacity(0.45)
                              : AppTokens.warnBorder,
                        ),
                      ),
                      child: Row(
                        children: [
                          Icon(
                            Icons.warning_amber_rounded,
                            size: 20,
                            color: c.isDark
                                ? const Color(0xFFFBBF24)
                                : AppTokens.warnText,
                          ),
                          const SizedBox(width: 10),
                          Expanded(
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Text(
                                  '格式提醒 (${c.liveWarnings.length})',
                                  style: TextStyle(
                                    fontSize: 12,
                                    fontWeight: FontWeight.w700,
                                    color: c.isDark
                                        ? const Color(0xFFFDE68A)
                                        : AppTokens.warnText,
                                  ),
                                ),
                                const SizedBox(height: 2),
                                Text(
                                  c.liveWarnings.first.summary,
                                  style: TextStyle(
                                    fontSize: 12,
                                    color: c.isDark
                                        ? const Color(0xFFFCD34D)
                                        : AppTokens.warnText,
                                  ),
                                ),
                              ],
                            ),
                          ),
                        ],
                      ),
                    ),
                  ],

                  const SizedBox(height: 18),

                  // Bottom action row: Pause/Resume, Cancel, Share, Copy
                  Row(
                    children: [
                      _CircleActionBtn(
                        icon: isPaused
                            ? Icons.play_arrow_rounded
                            : Icons.pause_rounded,
                        bg: p.surface,
                        fg: p.ink,
                        onTap: active == null
                            ? null
                            : () => c.controlActiveJob(
                                  isPaused ? 'resume' : 'pause',
                                ),
                      ),
                      const SizedBox(width: 8),
                      _CircleActionBtn(
                        icon: Icons.close_rounded,
                        bg: AppTokens.dangerRed.withOpacity(0.1),
                        fg: AppTokens.dangerRed,
                        borderColor: AppTokens.dangerRed.withOpacity(0.25),
                        onTap: active == null
                            ? null
                            : () => c.controlActiveJob('cancel'),
                      ),
                      const SizedBox(width: 10),
                      SizedBox(
                        height: 44,
                        child: TextButton(
                          onPressed: outputText.isEmpty
                              ? null
                              : () => Share.share(outputText),
                          style: TextButton.styleFrom(
                            backgroundColor: p.surface,
                            foregroundColor: p.ink,
                            padding: const EdgeInsets.symmetric(horizontal: 18),
                            shape: RoundedRectangleBorder(
                              borderRadius: BorderRadius.circular(22),
                            ),
                          ),
                          child: const Text(
                            '分享',
                            style: TextStyle(
                              fontSize: 14,
                              fontWeight: FontWeight.w600,
                            ),
                          ),
                        ),
                      ),
                      const SizedBox(width: 10),
                      Expanded(
                        child: SizedBox(
                          height: 44,
                          child: ElevatedButton(
                            onPressed: outputText.isEmpty
                                ? null
                                : () {
                                    Clipboard.setData(
                                      ClipboardData(text: outputText),
                                    );
                                    ScaffoldMessenger.of(context).showSnackBar(
                                      const SnackBar(
                                        content: Text('已复制'),
                                        behavior: SnackBarBehavior.floating,
                                        duration: Duration(seconds: 1),
                                      ),
                                    );
                                  },
                            style: ElevatedButton.styleFrom(
                              elevation: 0,
                              backgroundColor: p.primaryBtnBg,
                              foregroundColor: p.primaryBtnFg,
                              shape: RoundedRectangleBorder(
                                borderRadius: BorderRadius.circular(22),
                              ),
                            ),
                            child: const Text(
                              '复制',
                              style: TextStyle(
                                fontSize: 14,
                                fontWeight: FontWeight.w600,
                              ),
                            ),
                          ),
                        ),
                      ),
                    ],
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildSourceCapsule(Palette p) {
    final len = c.draftText.trim().length;
    final preview = c.draftText.trim().isEmpty
        ? '粘贴或分享待改写原文'
        : '原文 $len 字 · ${c.draftText.trim().replaceAll('\n', ' ')}';

    if (!c.sourceExpanded) {
      return GestureDetector(
        onTap: () => c.setSourceExpanded(true),
        child: Container(
          height: 46,
          padding: const EdgeInsets.symmetric(horizontal: 16),
          decoration: BoxDecoration(
            color: p.card,
            borderRadius: BorderRadius.circular(23),
            border: Border.all(color: p.border),
          ),
          child: Row(
            children: [
              Expanded(
                child: Text(
                  preview,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(fontSize: 13, color: p.muted),
                ),
              ),
              const SizedBox(width: 8),
              Text(
                '展开 v',
                style: TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.w600,
                  color: p.ink,
                ),
              ),
            ],
          ),
        ),
      );
    }

    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: p.card,
        borderRadius: BorderRadius.circular(22),
        border: Border.all(color: p.ink, width: 1.2),
      ),
      child: Column(
        children: [
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              Text(
                '原文 ($len 字)',
                style: TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.w600,
                  color: p.subtle,
                ),
              ),
              GestureDetector(
                onTap: () => c.setSourceExpanded(false),
                child: Text(
                  '收起 ^',
                  style: TextStyle(
                    fontSize: 12,
                    fontWeight: FontWeight.w600,
                    color: p.ink,
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 8),
          TextField(
            controller: _textCtrl,
            onChanged: c.setDraftText,
            maxLines: 5,
            minLines: 3,
            style: TextStyle(fontSize: 14, height: 1.5, color: p.ink),
            decoration: InputDecoration(
              hintText: '输入或粘贴中文正文...',
              hintStyle: TextStyle(color: p.subtle),
              border: InputBorder.none,
              isDense: true,
            ),
          ),
          const SizedBox(height: 10),
          Row(
            mainAxisAlignment: MainAxisAlignment.end,
            children: [
              if (c.draftText.isNotEmpty)
                TextButton(
                  onPressed: () {
                    _textCtrl.clear();
                    c.setDraftText('');
                  },
                  child: Text('清空', style: TextStyle(color: p.muted)),
                ),
              const SizedBox(width: 6),
              SizedBox(
                height: 38,
                child: ElevatedButton(
                  onPressed: c.draftText.trim().isEmpty ? null : c.submitRewrite,
                  style: ElevatedButton.styleFrom(
                    elevation: 0,
                    backgroundColor: p.primaryBtnBg,
                    foregroundColor: p.primaryBtnFg,
                    padding: const EdgeInsets.symmetric(horizontal: 20),
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(19),
                    ),
                  ),
                  child: const Text(
                    '开始改写',
                    style: TextStyle(fontSize: 13, fontWeight: FontWeight.w600),
                  ),
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildModeSelector(Palette p) {
    const modes = ['conservative', 'standard', 'deep'];
    return Container(
      padding: const EdgeInsets.all(4),
      decoration: BoxDecoration(
        color: p.surface,
        borderRadius: BorderRadius.circular(22),
      ),
      child: Row(
        children: modes.map((m) {
          final selected = c.selectedMode == m;
          return Expanded(
            child: GestureDetector(
              onTap: () => c.setSelectedMode(m),
              child: AnimatedContainer(
                duration: const Duration(milliseconds: 160),
                height: 36,
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  color: selected ? p.primaryBtnBg : Colors.transparent,
                  borderRadius: BorderRadius.circular(18),
                ),
                child: Text(
                  modeLabel(m),
                  style: TextStyle(
                    fontSize: 13,
                    fontWeight: selected ? FontWeight.w600 : FontWeight.w500,
                    color: selected ? p.primaryBtnFg : p.muted,
                  ),
                ),
              ),
            ),
          );
        }).toList(),
      ),
    );
  }

  Widget _buildDiffText(String source, String output, Palette p) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Container(
          width: double.infinity,
          padding: const EdgeInsets.all(12),
          decoration: BoxDecoration(
            color: p.surface,
            borderRadius: BorderRadius.circular(12),
          ),
          child: Text(
            source,
            style: TextStyle(
              fontSize: 13,
              height: 1.6,
              color: p.subtle,
              decoration: TextDecoration.lineThrough,
            ),
          ),
        ),
        const SizedBox(height: 12),
        SelectableText(
          output,
          style: TextStyle(
            fontSize: 15,
            height: 1.72,
            color: p.ink,
          ),
        ),
      ],
    );
  }
}

class _DiffChip extends StatelessWidget {
  final String label;
  final bool selected;
  final Palette palette;
  final VoidCallback onTap;

  const _DiffChip({
    required this.label,
    required this.selected,
    required this.palette,
    required this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: onTap,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 5),
        decoration: BoxDecoration(
          color: selected ? palette.primaryBtnBg : Colors.transparent,
          borderRadius: BorderRadius.circular(11),
        ),
        child: Text(
          label,
          style: TextStyle(
            fontSize: 11,
            fontWeight: FontWeight.w600,
            color: selected ? palette.primaryBtnFg : palette.muted,
          ),
        ),
      ),
    );
  }
}

class _CircleActionBtn extends StatelessWidget {
  final IconData icon;
  final Color bg;
  final Color fg;
  final Color? borderColor;
  final VoidCallback? onTap;

  const _CircleActionBtn({
    required this.icon,
    required this.bg,
    required this.fg,
    this.borderColor,
    this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: onTap,
      child: Opacity(
        opacity: onTap == null ? 0.4 : 1.0,
        child: Container(
          width: 44,
          height: 44,
          decoration: BoxDecoration(
            color: bg,
            shape: BoxShape.circle,
            border: borderColor != null ? Border.all(color: borderColor!) : null,
          ),
          child: Icon(icon, size: 20, color: fg),
        ),
      ),
    );
  }
}
