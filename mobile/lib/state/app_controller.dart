import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:web_socket_channel/web_socket_channel.dart';

import '../models/api_models.dart';
import '../services/discovery_service.dart';
import '../services/native_bridge.dart';
import '../services/node_client.dart';
import '../widgets/cross_screen_flight.dart';

class AppController extends ChangeNotifier {
  static const _prefNodeId = 'last_node_id';
  static const _prefHost = 'last_host';
  static const _prefPort = 'last_port';
  static const _prefDark = 'dark_mode';

  final LanDiscoveryService discovery;
  final NativeBridgeService nativeBridge;
  final bool enablePlatformBridge;

  AppController({
    LanDiscoveryService? discovery,
    NativeBridgeService? nativeBridge,
    this.enablePlatformBridge = true,
  })  : discovery = discovery ?? LanDiscoveryService(),
        nativeBridge = nativeBridge ?? NativeBridgeService();

  // Theme & navigation
  bool isDark = false;
  int currentTab = 0; // 0: 改写, 1: 队列, 2: 设备
  bool inWorkbench = false;
  bool pendingStm32Modal = false;

  // Discovery & connection
  bool isScanning = false;
  bool isConnecting = false;
  bool isConnected = false;
  String? connectionError;
  List<DiscoveredNode> discoveredNodes = const [];
  DiscoveredNode? connectedNode;
  String? rememberedNodeId;

  // Live state from inference node
  NodeClient? _client;
  WebSocketChannel? _ws;
  StreamSubscription<dynamic>? _wsSub;
  Timer? _reconnectTimer;
  Timer? _metricsTimer;
  int _lastSeq = 0;

  HealthInfo? health;
  WorkbenchSnapshot snapshot = WorkbenchSnapshot.empty;
  SystemMetrics metrics = SystemMetrics.unavailable;
  final List<double> thermalHistory = List<double>.filled(28, 46.0, growable: true);

  // Rewrite screen local state
  String draftText = '';
  String selectedMode = 'standard';
  bool diffMode = false;
  bool sourceExpanded = false;
  List<QualityWarning> liveWarnings = const [];
  String? lastSubmittedSource;
  String? toastMessage;
  JobDetail? reviewDetail;
  int selectedSegIndex = 0;
  bool segmentActionBusy = false;

  // P1-2: Cross-screen document flight state
  FlightEvent? activeFlight;
  int _flightSeq = 0;
  String? _lastTrackedActiveJobId;
  String? _lastInboundFlightJobId;

  Future<void> init() async {
    final prefs = await SharedPreferences.getInstance();
    isDark = prefs.getBool(_prefDark) ?? false;
    rememberedNodeId = prefs.getString(_prefNodeId);
    final savedHost = prefs.getString(_prefHost);
    final savedPort = prefs.getInt(_prefPort) ?? LanDiscoveryService.defaultHttpPort;

    if (enablePlatformBridge) {
      await nativeBridge.initialize(onSharedText: _handleSharedText);
    }

    notifyListeners();

    // Try fast auto-reconnect to last known host first
    if (savedHost != null && savedHost.isNotEmpty) {
      final probed = await discovery.probeHost(savedHost, port: savedPort);
      if (probed != null) {
        discoveredNodes = [probed];
        notifyListeners();
        return;
      }
    }

    // Otherwise run LAN discovery (matches rememberedNodeId automatically if IP changed)
    await scanLan();
  }

  void _handleSharedText(String text) {
    draftText = text;
    sourceExpanded = true;
    currentTab = 0;
    notifyListeners();
  }

  Future<void> toggleTheme() async {
    isDark = !isDark;
    notifyListeners();
    final prefs = await SharedPreferences.getInstance();
    await prefs.setBool(_prefDark, isDark);
  }

  void setTab(int index) {
    if (currentTab == index) return;
    currentTab = index;
    _syncMetricsPolling();
    notifyListeners();
  }

  void setDraftText(String text) {
    draftText = text;
    notifyListeners();
  }

  void setSourceExpanded(bool expanded) {
    sourceExpanded = expanded;
    notifyListeners();
  }

  void setSelectedMode(String mode) {
    selectedMode = mode;
    notifyListeners();
  }

  void setDiffMode(bool enabled) {
    diffMode = enabled;
    notifyListeners();
    if (enabled) {
      loadReviewDetail();
    }
  }

  void selectSegment(int index) {
    selectedSegIndex = index;
    notifyListeners();
  }

  Future<void> loadReviewDetail({String? jobId}) async {
    final targetId = jobId ??
        snapshot.activeJob?.jobId ??
        (snapshot.recentJobs.isNotEmpty ? snapshot.recentJobs.first.jobId : null);
    if (targetId == null) return;
    final detail = await fetchJobDetail(targetId);
    if (detail != null) {
      reviewDetail = detail;
      if (selectedSegIndex >= detail.segments.length) {
        selectedSegIndex = 0;
      }
      notifyListeners();
    }
  }

  Future<void> performSegmentAction(String action) async {
    final client = _client;
    final detail = reviewDetail;
    if (client == null || detail == null || segmentActionBusy) return;
    segmentActionBusy = true;
    notifyListeners();
    try {
      if (action == 'retry') {
        await client.retrySegment(detail.jobId, selectedSegIndex);
        toastMessage = '分片 ${selectedSegIndex + 1} 已局部重改';
      } else {
        await client.revertSegment(detail.jobId, selectedSegIndex);
        toastMessage = '分片 ${selectedSegIndex + 1} 已还原原文';
      }
      await loadReviewDetail(jobId: detail.jobId);
      await _refreshSnapshotSilently();
    } catch (e) {
      toastMessage = e.toString().replaceFirst('Exception: ', '');
    } finally {
      segmentActionBusy = false;
      notifyListeners();
    }
  }

  void clearToast() {
    toastMessage = null;
    notifyListeners();
  }

  void triggerFlight({
    required FlightDirection direction,
    required String title,
    required String subtitle,
  }) {
    _flightSeq++;
    activeFlight = FlightEvent(
      id: _flightSeq,
      direction: direction,
      title: title,
      subtitle: subtitle,
    );
    notifyListeners();
  }

  void clearFlight() {
    if (activeFlight == null) return;
    activeFlight = null;
    notifyListeners();
  }

  Future<void> scanLan({bool allowSubnetFallback = true}) async {
    if (isScanning) return;
    isScanning = true;
    connectionError = null;
    notifyListeners();

    try {
      var nodes = await discovery.discoverViaUdp();
      if (nodes.isEmpty && allowSubnetFallback) {
        nodes = await discovery.scanLocalSubnet();
      }
      // Prioritize remembered node_id if IP changed
      if (rememberedNodeId != null && nodes.length > 1) {
        nodes.sort((a, b) {
          if (a.nodeId == rememberedNodeId) return -1;
          if (b.nodeId == rememberedNodeId) return 1;
          return 0;
        });
      }
      discoveredNodes = nodes;
    } finally {
      isScanning = false;
      notifyListeners();
    }
  }

  Future<bool> connectToNode(DiscoveredNode node) async {
    isConnecting = true;
    connectionError = null;
    notifyListeners();

    try {
      _disconnectInternal();
      final client = NodeClient(host: node.host, port: node.httpPort);
      final h = await client.getHealth();
      final snap = await client.getSnapshot();
      final m = await client.getSystemMetrics();

      _client = client;
      health = h;
      snapshot = snap;
      metrics = m;
      selectedMode = snap.defaultMode;
      connectedNode = DiscoveredNode(
        nodeId: h.nodeId.isNotEmpty ? h.nodeId : node.nodeId,
        nodeName: h.nodeName,
        host: node.host,
        httpPort: node.httpPort,
        engineState: h.engineState,
        displayConnected: h.displayConnected,
      );
      isConnected = true;
      _recordThermal(m);

      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(_prefNodeId, connectedNode!.nodeId);
      await prefs.setString(_prefHost, node.host);
      await prefs.setInt(_prefPort, node.httpPort);
      rememberedNodeId = connectedNode!.nodeId;

      _openWebSocket();
      _syncNotification();
      return true;
    } catch (e) {
      connectionError = '无法连接 ${node.host}:${node.httpPort}';
      return false;
    } finally {
      isConnecting = false;
      notifyListeners();
    }
  }

  Future<bool> connectManual(String host, {int port = 8000}) async {
    final probed = await discovery.probeHost(host, port: port);
    if (probed == null) {
      connectionError = '未检测到推理节点 ($host:$port)';
      notifyListeners();
      return false;
    }
    discoveredNodes = [
      probed,
      ...discoveredNodes.where((n) => n.nodeId != probed.nodeId),
    ];
    return connectToNode(probed);
  }

  Future<void> refreshHardwareStatus() async {
    final client = _client;
    if (client == null) return;
    try {
      health = await client.getHealth();
      metrics = await client.getSystemMetrics();
      _recordThermal(metrics);
      notifyListeners();
    } catch (_) {}
  }

  void enterWorkbench({bool showStm32Prompt = true}) {
    inWorkbench = true;
    pendingStm32Modal = showStm32Prompt;
    _syncMetricsPolling();
    notifyListeners();
  }

  void dismissStm32Modal() {
    pendingStm32Modal = false;
    notifyListeners();
  }

  void returnToOnboarding() {
    inWorkbench = false;
    _stopMetricsPolling();
    notifyListeners();
  }

  // --- Workbench actions ---

  Future<void> submitRewrite() async {
    final client = _client;
    final text = draftText.trim();
    if (client == null || text.isEmpty) return;
    try {
      lastSubmittedSource = text;
      liveWarnings = const [];
      sourceExpanded = false;
      triggerFlight(
        direction: FlightDirection.outbound,
        title: '发送至桌面算力',
        subtitle: '${modeLabel(selectedMode)} · ${text.length} 字',
      );
      await client.createJob(text: text, mode: selectedMode);
      notifyListeners();
    } catch (e) {
      toastMessage = e.toString().replaceFirst('Exception: ', '');
      notifyListeners();
    }
  }

  Future<void> controlActiveJob(String action) async {
    final client = _client;
    final job = snapshot.activeJob;
    if (client == null || job == null) return;
    try {
      await client.controlJob(job.jobId, action);
    } catch (e) {
      toastMessage = e.toString().replaceFirst('Exception: ', '');
      notifyListeners();
    }
  }

  Future<void> updateDefaultMode(String mode) async {
    final client = _client;
    if (client == null) return;
    try {
      final updated = await client.setDefaultMode(mode);
      selectedMode = updated;
      notifyListeners();
    } catch (e) {
      toastMessage = e.toString().replaceFirst('Exception: ', '');
      notifyListeners();
    }
  }

  Future<void> updatePowerProfile(String profile) async {
    final client = _client;
    if (client == null) return;
    try {
      await client.setPowerProfile(profile);
      await _pollMetricsOnce();
      notifyListeners();
    } catch (e) {
      toastMessage = e.toString().replaceFirst('Exception: ', '');
      notifyListeners();
    }
  }

  Future<void> clearHistoryTexts() async {
    final client = _client;
    if (client == null) return;
    try {
      final cleared = await client.clearHistoryTexts();
      toastMessage = '已清空 $cleared 条正文';
      snapshot = await client.getSnapshot();
      notifyListeners();
    } catch (e) {
      toastMessage = e.toString().replaceFirst('Exception: ', '');
      notifyListeners();
    }
  }

  Future<JobDetail?> fetchJobDetail(String jobId) async {
    final client = _client;
    if (client == null) return null;
    try {
      return await client.getJobDetail(jobId);
    } catch (_) {
      return null;
    }
  }

  // --- WebSocket & metrics polling ---

  void _openWebSocket() {
    _wsSub?.cancel();
    _ws?.sink.close();
    final client = _client;
    if (client == null) return;

    try {
      final ws = client.connectWebSocket();
      _ws = ws;
      _wsSub = ws.stream.listen(
        _onWsMessage,
        onDone: _scheduleReconnect,
        onError: (_) => _scheduleReconnect(),
      );
    } catch (_) {
      _scheduleReconnect();
    }
  }

  void _onWsMessage(dynamic raw) {
    if (raw is! String) return;
    try {
      final msg = jsonDecode(raw) as Map<String, dynamic>;
      final event = msg['event'] as String? ?? '';
      final seq = (msg['seq'] as num? ?? 0).toInt();

      if (event == 'snapshot') {
        final data = msg['data'] as Map<String, dynamic>? ?? const {};
        snapshot = WorkbenchSnapshot.fromJson(
          data,
          bootIdOverride: msg['boot_id'] as String?,
          seqOverride: seq,
        );
        _lastSeq = seq;
        isConnected = true;
        _syncNotification();
        notifyListeners();
        return;
      }

      if (seq <= _lastSeq) return;
      if (_lastSeq > 0 && seq > _lastSeq + 1) {
        // Sequence gap -> reconnect for authoritative snapshot
        _openWebSocket();
        return;
      }
      _lastSeq = seq;

      switch (event) {
        case 'token_delta':
          final active = snapshot.activeJob;
          if (active != null && active.jobId == msg['job_id']) {
            final delta = (msg['delta'] ?? '') as String;
            final speed =
                (msg['tok_per_sec_est'] as num? ?? active.tokPerSecEst)
                    .toDouble();
            snapshot = WorkbenchSnapshot(
              bootId: snapshot.bootId,
              seq: seq,
              engineState: snapshot.engineState,
              displayConnected: snapshot.displayConnected,
              displayTransport: snapshot.displayTransport,
              nodeIp: snapshot.nodeIp,
              defaultMode: snapshot.defaultMode,
              activeJob: active.copyWith(
                currentSegmentText: active.currentSegmentText + delta,
                tokPerSecEst: speed,
              ),
              queue: snapshot.queue,
              recentJobs: snapshot.recentJobs,
              stats: snapshot.stats,
            );
            notifyListeners();
          }
          break;
        case 'segment_done':
          final active = snapshot.activeJob;
          final wsRaw = msg['warnings'] as List<dynamic>? ?? const [];
          final parsedWarnings = wsRaw
              .whereType<Map<String, dynamic>>()
              .map(QualityWarning.fromJson)
              .toList();
          if (parsedWarnings.isNotEmpty) {
            liveWarnings = [...liveWarnings, ...parsedWarnings];
          }
          if (active != null && active.jobId == msg['job_id']) {
            snapshot = WorkbenchSnapshot(
              bootId: snapshot.bootId,
              seq: seq,
              engineState: snapshot.engineState,
              displayConnected: snapshot.displayConnected,
              displayTransport: snapshot.displayTransport,
              nodeIp: snapshot.nodeIp,
              defaultMode: snapshot.defaultMode,
              activeJob: active.copyWith(
                segDone: (msg['seg_done'] as num? ?? active.segDone).toInt(),
                segTotal: (msg['seg_total'] as num? ?? active.segTotal).toInt(),
                progressPct:
                    (msg['progress_pct'] as num? ?? active.progressPct).toInt(),
                outputText: (msg['output_text'] ?? active.outputText) as String,
                currentSegmentText: '',
              ),
              queue: snapshot.queue,
              recentJobs: snapshot.recentJobs,
              stats: snapshot.stats,
            );
            _syncNotification();
            notifyListeners();
          }
          break;
        case 'mode_changed':
          final mode = (msg['default_mode'] ?? snapshot.defaultMode) as String;
          snapshot = WorkbenchSnapshot(
            bootId: snapshot.bootId,
            seq: seq,
            engineState: snapshot.engineState,
            displayConnected: snapshot.displayConnected,
            displayTransport: snapshot.displayTransport,
            nodeIp: snapshot.nodeIp,
            defaultMode: mode,
            activeJob: snapshot.activeJob,
            queue: snapshot.queue,
            recentJobs: snapshot.recentJobs,
            stats: snapshot.stats,
          );
          notifyListeners();
          break;
        case 'stats_updated':
          final st = msg['stats'] as Map<String, dynamic>?;
          if (st != null) {
            snapshot = WorkbenchSnapshot(
              bootId: snapshot.bootId,
              seq: seq,
              engineState: snapshot.engineState,
              displayConnected: snapshot.displayConnected,
              displayTransport: snapshot.displayTransport,
              nodeIp: snapshot.nodeIp,
              defaultMode: snapshot.defaultMode,
              activeJob: snapshot.activeJob,
              queue: snapshot.queue,
              recentJobs: snapshot.recentJobs,
              stats: StatsInfo.fromJson(st),
            );
            notifyListeners();
          }
          break;
        case 'device_status':
          snapshot = WorkbenchSnapshot(
            bootId: snapshot.bootId,
            seq: seq,
            engineState:
                (msg['engine_state'] ?? snapshot.engineState) as String,
            displayConnected:
                msg['display_connected'] == true,
            displayTransport:
                (msg['display_transport'] ?? snapshot.displayTransport)
                    as String,
            nodeIp: (msg['node_ip'] ?? snapshot.nodeIp) as String,
            defaultMode: snapshot.defaultMode,
            activeJob: snapshot.activeJob,
            queue: snapshot.queue,
            recentJobs: snapshot.recentJobs,
            stats: snapshot.stats,
          );
          notifyListeners();
          break;
        case 'job_updated':
          // Refresh authoritative snapshot for clean queue/history sync
          _refreshSnapshotSilently();
          break;
      }
    } catch (_) {}
  }

  Future<void> _refreshSnapshotSilently() async {
    final client = _client;
    if (client == null) return;
    try {
      final prevActiveId = snapshot.activeJob?.jobId ?? _lastTrackedActiveJobId;
      snapshot = await client.getSnapshot();
      if (snapshot.activeJob != null) {
        _lastTrackedActiveJobId = snapshot.activeJob!.jobId;
      } else if (prevActiveId != null &&
          prevActiveId != _lastInboundFlightJobId &&
          snapshot.recentJobs.isNotEmpty) {
        final done = snapshot.recentJobs.first;
        if (done.jobId == prevActiveId && done.status == 'completed') {
          _lastInboundFlightJobId = done.jobId;
          triggerFlight(
            direction: FlightDirection.inbound,
            title: '改写文稿已送回',
            subtitle:
                '${done.avgTokPerSec.toStringAsFixed(1)} t/s · ${done.outputChars} 字',
          );
        }
      }
      _syncNotification();
      notifyListeners();
    } catch (_) {}
  }

  void _scheduleReconnect() {
    isConnected = false;
    notifyListeners();
    _reconnectTimer?.cancel();
    _reconnectTimer = Timer(const Duration(seconds: 2), () {
      if (_client != null) {
        _openWebSocket();
      }
    });
  }

  void _syncMetricsPolling() {
    // Poll /api/system/metrics ONLY while on the 设备 (Device) tab
    if (inWorkbench && currentTab == 2 && _client != null) {
      if (_metricsTimer != null) return;
      _pollMetricsOnce();
      _metricsTimer = Timer.periodic(
        const Duration(seconds: 2),
        (_) => _pollMetricsOnce(),
      );
    } else {
      _stopMetricsPolling();
    }
  }

  void _stopMetricsPolling() {
    _metricsTimer?.cancel();
    _metricsTimer = null;
  }

  Future<void> _pollMetricsOnce() async {
    final client = _client;
    if (client == null) return;
    try {
      final m = await client.getSystemMetrics();
      metrics = m;
      _recordThermal(m);
      notifyListeners();
    } catch (_) {}
  }

  void _recordThermal(SystemMetrics m) {
    if (!m.available || m.socTempC <= 0) return;
    thermalHistory.add(m.socTempC);
    if (thermalHistory.length > 28) {
      thermalHistory.removeAt(0);
    }
  }

  void _syncNotification() {
    if (!enablePlatformBridge) return;
    final active = snapshot.activeJob;
    if (active != null && active.status == 'running') {
      nativeBridge.updateRunningProgress(
        segDone: active.segDone,
        segTotal: active.segTotal,
        progressPct: active.progressPct,
        tokPerSecEst: active.tokPerSecEst,
      );
    } else {
      nativeBridge.clearRunningProgress();
    }
  }

  void _disconnectInternal() {
    _reconnectTimer?.cancel();
    _stopMetricsPolling();
    _wsSub?.cancel();
    _ws?.sink.close();
    _client?.close();
    _ws = null;
    _client = null;
    _lastSeq = 0;
  }

  @override
  void dispose() {
    _disconnectInternal();
    nativeBridge.dispose();
    super.dispose();
  }
}
