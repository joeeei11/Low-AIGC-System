import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../models/api_models.dart';
import '../state/app_controller.dart';
import '../theme/app_theme.dart';
import '../widgets/tick_progress_bar.dart';

class QueueTab extends StatefulWidget {
  final AppController controller;

  const QueueTab({super.key, required this.controller});

  @override
  State<QueueTab> createState() => _QueueTabState();
}

class _QueueTabState extends State<QueueTab> {
  int _filter = 0; // 0: 全部, 1: 排队, 2: 已完成

  AppController get c => widget.controller;

  Future<void> _openJobDetail(JobSummary job) async {
    final p = Palette(c.isDark);
    final detail = await c.fetchJobDetail(job.jobId);
    if (!mounted || detail == null) return;

    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      backgroundColor: p.card,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(28)),
      ),
      builder: (ctx) {
        final text = detail.outputText ?? '';
        return DraggableScrollableSheet(
          expand: false,
          initialChildSize: 0.65,
          maxChildSize: 0.9,
          builder: (_, scrollCtrl) {
            return Padding(
              padding: const EdgeInsets.fromLTRB(24, 20, 24, 24),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                    children: [
                      Text(
                        '${modeLabel(detail.mode)} · ${detail.avgTokPerSec.toStringAsFixed(1)} t/s',
                        style: TextStyle(
                          fontSize: 16,
                          fontWeight: FontWeight.w700,
                          color: p.ink,
                        ),
                      ),
                      if (text.isNotEmpty)
                        TextButton(
                          onPressed: () {
                            Clipboard.setData(ClipboardData(text: text));
                            Navigator.of(ctx).pop();
                            ScaffoldMessenger.of(context).showSnackBar(
                              const SnackBar(
                                content: Text('已复制'),
                                behavior: SnackBarBehavior.floating,
                                duration: Duration(seconds: 1),
                              ),
                            );
                          },
                          child: Text(
                            '复制',
                            style: TextStyle(
                              fontWeight: FontWeight.w700,
                              color: p.ink,
                            ),
                          ),
                        ),
                    ],
                  ),
                  const SizedBox(height: 12),
                  Expanded(
                    child: SingleChildScrollView(
                      controller: scrollCtrl,
                      child: SelectableText(
                        text.isEmpty ? '正文已清空' : text,
                        style: TextStyle(
                          fontSize: 15,
                          height: 1.7,
                          color: text.isEmpty ? p.subtle : p.ink,
                        ),
                      ),
                    ),
                  ),
                ],
              ),
            );
          },
        );
      },
    );
  }

  @override
  Widget build(BuildContext context) {
    final p = Palette(c.isDark);
    final active = c.snapshot.activeJob;
    final queue = c.snapshot.queue;
    final recent = c.snapshot.recentJobs;

    final items = <JobSummary>[
      if (_filter == 0 || _filter == 1) ...queue,
      if (_filter == 0 || _filter == 2) ...recent,
    ];

    return SafeArea(
      bottom: false,
      child: SingleChildScrollView(
        padding: const EdgeInsets.fromLTRB(20, 12, 20, 110),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              '队列',
              style: TextStyle(
                fontSize: 28,
                fontWeight: FontWeight.w800,
                color: p.ink,
              ),
            ),
            const SizedBox(height: 14),

            // Filter pills + Clear body CTA
            Row(
              children: [
                _FilterPill(
                  label: '全部',
                  selected: _filter == 0,
                  palette: p,
                  onTap: () => setState(() => _filter = 0),
                ),
                const SizedBox(width: 8),
                _FilterPill(
                  label: '排队 (${queue.length})',
                  selected: _filter == 1,
                  palette: p,
                  onTap: () => setState(() => _filter = 1),
                ),
                const SizedBox(width: 8),
                _FilterPill(
                  label: '已完成 (${recent.length})',
                  selected: _filter == 2,
                  palette: p,
                  onTap: () => setState(() => _filter = 2),
                ),
                const Spacer(),
                GestureDetector(
                  onTap: c.clearHistoryTexts,
                  child: Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 12,
                      vertical: 7,
                    ),
                    decoration: BoxDecoration(
                      color: AppTokens.dangerRed.withOpacity(0.08),
                      borderRadius: BorderRadius.circular(16),
                    ),
                    child: const Text(
                      '清空正文',
                      style: TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w600,
                        color: AppTokens.dangerRed,
                      ),
                    ),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 16),

            // Hero Active Job Card
            if (active != null) ...[
              Container(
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
                      children: [
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                active.sourcePreview.isEmpty
                                    ? active.jobId
                                    : active.sourcePreview,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: TextStyle(
                                  fontSize: 16,
                                  fontWeight: FontWeight.w700,
                                  color: p.ink,
                                ),
                              ),
                              const SizedBox(height: 4),
                              Text(
                                '${modeLabel(active.mode)} · ${active.sourceChars} 字',
                                style: TextStyle(fontSize: 12, color: p.subtle),
                              ),
                            ],
                          ),
                        ),
                        const SizedBox(width: 8),
                        Container(
                          padding: const EdgeInsets.symmetric(
                            horizontal: 10,
                            vertical: 5,
                          ),
                          decoration: BoxDecoration(
                            color: AppTokens.accentBlue.withOpacity(0.12),
                            borderRadius: BorderRadius.circular(12),
                          ),
                          child: Text(
                            active.status == 'paused' ? '已暂停' : '推理中',
                            style: const TextStyle(
                              fontSize: 11,
                              fontWeight: FontWeight.w700,
                              color: AppTokens.accentBlue,
                            ),
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 14),
                    TickProgressBar(
                      progressPct: active.progressPct,
                      isDark: c.isDark,
                      isRunning: active.status == 'running',
                    ),
                    const SizedBox(height: 14),
                    Row(
                      children: [
                        Expanded(
                          child: _MiniMetricBox(
                            value:
                                '≈ ${active.tokPerSecEst.toStringAsFixed(1)} t/s',
                            label: 'NPU 实时速率',
                            palette: p,
                          ),
                        ),
                        const SizedBox(width: 10),
                        Expanded(
                          child: _MiniMetricBox(
                            value: '分片 ${active.segDone} / ${active.segTotal}',
                            label: '${active.progressPct}%',
                            palette: p,
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 14),
                    SizedBox(
                      width: double.infinity,
                      height: 44,
                      child: ElevatedButton(
                        onPressed: () => c.setTab(0),
                        style: ElevatedButton.styleFrom(
                          elevation: 0,
                          backgroundColor: p.primaryBtnBg,
                          foregroundColor: p.primaryBtnFg,
                          shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(22),
                          ),
                        ),
                        child: const Text(
                          '查看实时输出',
                          style: TextStyle(
                            fontSize: 14,
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                      ),
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 20),
            ],

            Text(
              '排队与最近记录',
              style: TextStyle(
                fontSize: 15,
                fontWeight: FontWeight.w700,
                color: p.ink,
              ),
            ),
            const SizedBox(height: 12),

            if (items.isEmpty)
              Container(
                width: double.infinity,
                padding: const EdgeInsets.symmetric(vertical: 40),
                decoration: BoxDecoration(
                  color: p.card,
                  borderRadius: BorderRadius.circular(20),
                  border: Border.all(color: p.border),
                ),
                alignment: Alignment.center,
                child: Text(
                  '暂无记录',
                  style: TextStyle(fontSize: 13, color: p.subtle),
                ),
              )
            else
              ...items.map((job) => Padding(
                    padding: const EdgeInsets.only(bottom: 10),
                    child: _HistoryRow(
                      job: job,
                      palette: p,
                      onTap: () => _openJobDetail(job),
                    ),
                  )),
          ],
        ),
      ),
    );
  }
}

class _FilterPill extends StatelessWidget {
  final String label;
  final bool selected;
  final Palette palette;
  final VoidCallback onTap;

  const _FilterPill({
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
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 7),
        decoration: BoxDecoration(
          color: selected ? palette.primaryBtnBg : palette.card,
          borderRadius: BorderRadius.circular(16),
          border: selected ? null : Border.all(color: palette.border),
        ),
        child: Text(
          label,
          style: TextStyle(
            fontSize: 12,
            fontWeight: FontWeight.w600,
            color: selected ? palette.primaryBtnFg : palette.muted,
          ),
        ),
      ),
    );
  }
}

class _MiniMetricBox extends StatelessWidget {
  final String value;
  final String label;
  final Palette palette;

  const _MiniMetricBox({
    required this.value,
    required this.label,
    required this.palette,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: palette.surface,
        borderRadius: BorderRadius.circular(14),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            value,
            style: TextStyle(
              fontSize: 17,
              fontWeight: FontWeight.w700,
              color: palette.ink,
            ),
          ),
          const SizedBox(height: 3),
          Text(
            label,
            style: TextStyle(fontSize: 11, color: palette.subtle),
          ),
        ],
      ),
    );
  }
}

class _HistoryRow extends StatelessWidget {
  final JobSummary job;
  final Palette palette;
  final VoidCallback onTap;

  const _HistoryRow({
    required this.job,
    required this.palette,
    required this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    final isQueued = job.status == 'queued';
    final isDone = job.status == 'completed';
    final hasWarn = job.warningsCount > 0;

    IconData icon;
    Color iconBg;
    Color iconFg;
    if (isQueued) {
      icon = Icons.schedule_rounded;
      iconBg = const Color(0xFFFEF3C7);
      iconFg = const Color(0xFFB45309);
    } else if (isDone) {
      icon = Icons.check_rounded;
      iconBg = palette.ink;
      iconFg = palette.card;
    } else {
      icon = Icons.description_outlined;
      iconBg = palette.surface;
      iconFg = palette.ink;
    }

    final meta = isQueued
        ? '${modeLabel(job.mode)} · ${job.sourceChars} 字'
        : '${modeLabel(job.mode)} · ${job.avgTokPerSec.toStringAsFixed(1)} t/s · ${job.warningsCount} 提醒';

    return GestureDetector(
      onTap: onTap,
      child: Container(
        padding: const EdgeInsets.all(14),
        decoration: BoxDecoration(
          color: palette.card,
          borderRadius: BorderRadius.circular(20),
          border: Border.all(color: palette.border),
        ),
        child: Row(
          children: [
            Container(
              width: 38,
              height: 38,
              decoration: BoxDecoration(
                color: iconBg,
                borderRadius: BorderRadius.circular(12),
              ),
              child: Icon(icon, size: 19, color: iconFg),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    job.sourcePreview.isEmpty ? job.jobId : job.sourcePreview,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 14,
                      fontWeight: FontWeight.w700,
                      color: palette.ink,
                    ),
                  ),
                  const SizedBox(height: 3),
                  Text(
                    meta,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 12,
                      color: hasWarn ? AppTokens.warnText : palette.subtle,
                    ),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}
