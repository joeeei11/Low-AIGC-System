import 'package:flutter/material.dart';

import '../models/api_models.dart';
import '../theme/app_theme.dart';

/// Step 3 modal dialog: STM32 telemetry screen prompt (NO image, NO 3D model, skippable).
Future<void> showStm32PromptDialog(
  BuildContext context, {
  required SystemMetrics metrics,
  required bool isDark,
  required VoidCallback onConfirm,
  required VoidCallback onSkip,
}) {
  final p = Palette(isDark);
  final detected = metrics.stm32Detected;

  return showDialog<void>(
    context: context,
    barrierDismissible: true,
    barrierColor: AppTokens.lightInk.withOpacity(0.45),
    builder: (ctx) {
      return Dialog(
        backgroundColor: p.card,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(28),
          side: BorderSide(color: p.border),
        ),
        insetPadding: const EdgeInsets.symmetric(horizontal: 28),
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                children: [
                  Text(
                    '03 / 03',
                    style: TextStyle(
                      fontSize: 11,
                      fontWeight: FontWeight.w500,
                      color: p.subtle,
                    ),
                  ),
                  Container(
                    padding:
                        const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                    decoration: BoxDecoration(
                      color: detected ? AppTokens.onlineBg : p.surface,
                      borderRadius: BorderRadius.circular(11),
                    ),
                    child: Text(
                      detected ? '● 已检测' : '未接入',
                      style: TextStyle(
                        fontSize: 10,
                        fontWeight: FontWeight.w700,
                        color: detected ? AppTokens.onlineText : p.subtle,
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 12),
              Text(
                '连接 STM32 遥测屏',
                style: TextStyle(
                  fontSize: 20,
                  fontWeight: FontWeight.w700,
                  color: p.ink,
                ),
              ),
              const SizedBox(height: 18),
              Container(
                height: 48,
                padding: const EdgeInsets.symmetric(horizontal: 16),
                decoration: BoxDecoration(
                  color: p.bg,
                  borderRadius: BorderRadius.circular(14),
                  border: Border.all(color: p.border),
                ),
                child: Row(
                  mainAxisAlignment: MainAxisAlignment.spaceBetween,
                  children: [
                    Text(
                      'STM32F407',
                      style: TextStyle(
                        fontSize: 14,
                        fontWeight: FontWeight.w600,
                        color: p.ink,
                      ),
                    ),
                    Text(
                      metrics.stm32Port,
                      style: TextStyle(
                        fontSize: 12,
                        color: p.subtle,
                      ),
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 20),
              Row(
                children: [
                  Expanded(
                    child: SizedBox(
                      height: 48,
                      child: TextButton(
                        onPressed: () {
                          Navigator.of(ctx).pop();
                          onSkip();
                        },
                        style: TextButton.styleFrom(
                          backgroundColor: p.surface,
                          foregroundColor: p.ink,
                          shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(24),
                          ),
                        ),
                        child: const Text(
                          '跳过',
                          style: TextStyle(
                            fontSize: 14,
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                      ),
                    ),
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    child: SizedBox(
                      height: 48,
                      child: ElevatedButton(
                        onPressed: () {
                          Navigator.of(ctx).pop();
                          onConfirm();
                        },
                        style: ElevatedButton.styleFrom(
                          elevation: 0,
                          backgroundColor: p.primaryBtnBg,
                          foregroundColor: p.primaryBtnFg,
                          shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(24),
                          ),
                        ),
                        child: const Text(
                          '连接',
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
      );
    },
  );
}
