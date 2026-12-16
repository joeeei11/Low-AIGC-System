import 'dart:async';

import 'package:flutter/services.dart';
import 'package:flutter_local_notifications/flutter_local_notifications.dart';

/// Bridges Android Share-sheet plain text ingest and ongoing running-job progress notifications.
class NativeBridgeService {
  static const _shareMethod = MethodChannel('aigcwriter/share_intent');
  static const _shareEvents = EventChannel('aigcwriter/share_intent_events');
  static const int _progressNotificationId = 1001;

  final FlutterLocalNotificationsPlugin _notifications =
      FlutterLocalNotificationsPlugin();
  bool _notificationsReady = false;
  StreamSubscription<dynamic>? _shareSub;

  Future<void> initialize({
    required void Function(String sharedText) onSharedText,
  }) async {
    // 1. Setup local ongoing progress notification channel
    try {
      const androidInit = AndroidInitializationSettings('@mipmap/ic_launcher');
      await _notifications.initialize(
        const InitializationSettings(android: androidInit),
      );
      final androidPlugin = _notifications.resolvePlatformSpecificImplementation<
          AndroidFlutterLocalNotificationsPlugin>();
      await androidPlugin?.requestNotificationsPermission();
      _notificationsReady = true;
    } catch (_) {
      _notificationsReady = false;
    }

    // 2. Listen for Android Share-sheet text (cold start + warm start)
    try {
      final initial =
          await _shareMethod.invokeMethod<String>('getInitialSharedText');
      if (initial != null && initial.trim().isNotEmpty) {
        onSharedText(initial.trim());
      }
      _shareSub = _shareEvents.receiveBroadcastStream().listen((event) {
        if (event is String && event.trim().isNotEmpty) {
          onSharedText(event.trim());
        }
      });
    } catch (_) {
      // Non-Android / widget test environment
    }
  }

  /// Displays ongoing progress notification ONLY while a job is actively running.
  Future<void> updateRunningProgress({
    required int segDone,
    required int segTotal,
    required int progressPct,
    required double tokPerSecEst,
  }) async {
    if (!_notificationsReady) return;
    try {
      final details = AndroidNotificationDetails(
        'aigcwriter_running',
        '改写进度',
        channelDescription: '推理任务运行时的实时进度通知',
        importance: Importance.low,
        priority: Priority.low,
        ongoing: true,
        onlyAlertOnce: true,
        showProgress: true,
        maxProgress: 100,
        progress: progressPct.clamp(0, 100),
      );
      final speed = tokPerSecEst > 0 ? ' · ≈ ${tokPerSecEst.toStringAsFixed(1)} t/s' : '';
      await _notifications.show(
        _progressNotificationId,
        'AIGCwriter 推理中',
        '分片 $segDone / $segTotal · $progressPct%$speed',
        NotificationDetails(android: details),
      );
    } catch (_) {}
  }

  /// Auto-stops progress notification when job finishes, pauses, or cancels.
  Future<void> clearRunningProgress() async {
    if (!_notificationsReady) return;
    try {
      await _notifications.cancel(_progressNotificationId);
    } catch (_) {}
  }

  void dispose() {
    _shareSub?.cancel();
  }
}
