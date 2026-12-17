class DiscoveredNode {
  final String nodeId;
  final String nodeName;
  final String host;
  final int httpPort;
  final String engineState;
  final bool displayConnected;

  const DiscoveredNode({
    required this.nodeId,
    required this.nodeName,
    required this.host,
    required this.httpPort,
    required this.engineState,
    required this.displayConnected,
  });

  String get baseUrl => 'http://$host:$httpPort';
}

class HealthInfo {
  final bool ok;
  final String bootId;
  final String nodeId;
  final String nodeName;
  final String engineState;
  final bool displayConnected;
  final String displayTransport;
  final String nodeIp;
  final String defaultMode;
  final List<String> warnings;

  const HealthInfo({
    required this.ok,
    required this.bootId,
    required this.nodeId,
    required this.nodeName,
    required this.engineState,
    required this.displayConnected,
    required this.displayTransport,
    required this.nodeIp,
    required this.defaultMode,
    required this.warnings,
  });

  factory HealthInfo.fromJson(Map<String, dynamic> json) {
    return HealthInfo(
      ok: json['ok'] == true,
      bootId: (json['boot_id'] ?? '') as String,
      nodeId: (json['node_id'] ?? '') as String,
      nodeName: (json['node_name'] ?? '泰山派 3M-RK3576') as String,
      engineState: (json['engine_state'] ?? 'ready') as String,
      displayConnected: json['display_connected'] == true,
      displayTransport: (json['display_transport'] ?? 'usb_serial') as String,
      nodeIp: (json['node_ip'] ?? '') as String,
      defaultMode: (json['default_mode'] ?? 'standard') as String,
      warnings: (json['warnings'] as List<dynamic>? ?? const [])
          .map((e) => e.toString())
          .toList(),
    );
  }
}

class SystemMetrics {
  final bool available;
  final double socTempC;
  final double npuTempC;
  final double cpuTempC;
  final int npuFreqMhz;
  final bool npuBusy;
  final int cpuLoadPct;
  final int memUsedMb;
  final int memTotalMb;
  final int wifiRssiDbm;
  final int uptimeS;
  final bool stm32Detected;
  final String stm32Port;
  final String powerProfile;
  final String npuGovernor;
  final int npuMaxFreqMhz;

  const SystemMetrics({
    required this.available,
    required this.socTempC,
    required this.npuTempC,
    required this.cpuTempC,
    required this.npuFreqMhz,
    required this.npuBusy,
    required this.cpuLoadPct,
    required this.memUsedMb,
    required this.memTotalMb,
    required this.wifiRssiDbm,
    required this.uptimeS,
    required this.stm32Detected,
    required this.stm32Port,
    this.powerProfile = 'balanced',
    this.npuGovernor = '',
    this.npuMaxFreqMhz = 800,
  });

  static const SystemMetrics unavailable = SystemMetrics(
    available: false,
    socTempC: 0,
    npuTempC: 0,
    cpuTempC: 0,
    npuFreqMhz: 0,
    npuBusy: false,
    cpuLoadPct: 0,
    memUsedMb: 0,
    memTotalMb: 0,
    wifiRssiDbm: 0,
    uptimeS: 0,
    stm32Detected: false,
    stm32Port: '/dev/ttySTM32',
    powerProfile: 'balanced',
    npuGovernor: '',
    npuMaxFreqMhz: 800,
  );

  factory SystemMetrics.fromJson(Map<String, dynamic> json) {
    return SystemMetrics(
      available: json['available'] == true,
      socTempC: (json['soc_temp_c'] as num? ?? 0).toDouble(),
      npuTempC: (json['npu_temp_c'] as num? ?? 0).toDouble(),
      cpuTempC: (json['cpu_temp_c'] as num? ?? 0).toDouble(),
      npuFreqMhz: (json['npu_freq_mhz'] as num? ?? 0).toInt(),
      npuBusy: json['npu_busy'] == true,
      cpuLoadPct: (json['cpu_load_pct'] as num? ?? 0).toInt(),
      memUsedMb: (json['mem_used_mb'] as num? ?? 0).toInt(),
      memTotalMb: (json['mem_total_mb'] as num? ?? 0).toInt(),
      wifiRssiDbm: (json['wifi_rssi_dbm'] as num? ?? 0).toInt(),
      uptimeS: (json['uptime_s'] as num? ?? 0).toInt(),
      stm32Detected: json['stm32_detected'] == true,
      stm32Port: (json['stm32_port'] ?? '/dev/ttySTM32') as String,
      powerProfile: (json['power_profile'] ?? 'balanced') as String,
      npuGovernor: (json['npu_governor'] ?? '') as String,
      npuMaxFreqMhz: (json['npu_max_freq_mhz'] as num? ?? 800).toInt(),
    );
  }
}

class QualityWarning {
  final String type;
  final List<String> missing;
  final List<String> added;

  const QualityWarning({
    required this.type,
    required this.missing,
    required this.added,
  });

  factory QualityWarning.fromJson(Map<String, dynamic> json) {
    return QualityWarning(
      type: (json['type'] ?? '') as String,
      missing: (json['missing'] as List<dynamic>? ?? const [])
          .map((e) => e.toString())
          .toList(),
      added: (json['added'] as List<dynamic>? ?? const [])
          .map((e) => e.toString())
          .toList(),
    );
  }

  String get summary {
    if (missing.isNotEmpty && added.isNotEmpty) {
      return '"${missing.first}" -> "${added.first}"';
    }
    if (missing.isNotEmpty) return '缺失: ${missing.join(", ")}';
    if (added.isNotEmpty) return '新增: ${added.join(", ")}';
    return type;
  }
}

class JobSummary {
  final String jobId;
  final String status;
  final String mode;
  final int controlVersion;
  final String sourcePreview;
  final int sourceChars;
  final int outputChars;
  final int segDone;
  final int segTotal;
  final int progressPct;
  final int generatedTokens;
  final double avgTokPerSec;
  final double durationS;
  final int warningsCount;
  final bool hasText;
  final int? queuePosition;
  final String? error;
  final int createdAt;
  final int? startedAt;
  final int? finishedAt;

  const JobSummary({
    required this.jobId,
    required this.status,
    required this.mode,
    required this.controlVersion,
    required this.sourcePreview,
    required this.sourceChars,
    required this.outputChars,
    required this.segDone,
    required this.segTotal,
    required this.progressPct,
    required this.generatedTokens,
    required this.avgTokPerSec,
    required this.durationS,
    required this.warningsCount,
    required this.hasText,
    required this.queuePosition,
    required this.error,
    required this.createdAt,
    required this.startedAt,
    required this.finishedAt,
  });

  factory JobSummary.fromJson(Map<String, dynamic> json) {
    return JobSummary(
      jobId: (json['job_id'] ?? '') as String,
      status: (json['status'] ?? 'queued') as String,
      mode: (json['mode'] ?? 'standard') as String,
      controlVersion: (json['control_version'] as num? ?? 0).toInt(),
      sourcePreview: (json['source_preview'] ?? '') as String,
      sourceChars: (json['source_chars'] as num? ?? 0).toInt(),
      outputChars: (json['output_chars'] as num? ?? 0).toInt(),
      segDone: (json['seg_done'] as num? ?? 0).toInt(),
      segTotal: (json['seg_total'] as num? ?? 0).toInt(),
      progressPct: (json['progress_pct'] as num? ?? 0).toInt(),
      generatedTokens: (json['generated_tokens'] as num? ?? 0).toInt(),
      avgTokPerSec: (json['avg_tok_per_sec'] as num? ?? 0).toDouble(),
      durationS: (json['duration_s'] as num? ?? 0).toDouble(),
      warningsCount: (json['warnings_count'] as num? ?? 0).toInt(),
      hasText: json['has_text'] == true,
      queuePosition: (json['queue_position'] as num?)?.toInt(),
      error: json['error'] as String?,
      createdAt: (json['created_at'] as num? ?? 0).toInt(),
      startedAt: (json['started_at'] as num?)?.toInt(),
      finishedAt: (json['finished_at'] as num?)?.toInt(),
    );
  }
}

class ActiveJobSnapshot extends JobSummary {
  final String budgetSource;
  final double tokPerSecEst;
  final String outputText;
  final String currentSegmentText;

  const ActiveJobSnapshot({
    required super.jobId,
    required super.status,
    required super.mode,
    required super.controlVersion,
    required super.sourcePreview,
    required super.sourceChars,
    required super.outputChars,
    required super.segDone,
    required super.segTotal,
    required super.progressPct,
    required super.generatedTokens,
    required super.avgTokPerSec,
    required super.durationS,
    required super.warningsCount,
    required super.hasText,
    required super.queuePosition,
    required super.error,
    required super.createdAt,
    required super.startedAt,
    required super.finishedAt,
    required this.budgetSource,
    required this.tokPerSecEst,
    required this.outputText,
    required this.currentSegmentText,
  });

  factory ActiveJobSnapshot.fromJson(Map<String, dynamic> json) {
    final base = JobSummary.fromJson(json);
    return ActiveJobSnapshot(
      jobId: base.jobId,
      status: base.status,
      mode: base.mode,
      controlVersion: base.controlVersion,
      sourcePreview: base.sourcePreview,
      sourceChars: base.sourceChars,
      outputChars: base.outputChars,
      segDone: base.segDone,
      segTotal: base.segTotal,
      progressPct: base.progressPct,
      generatedTokens: base.generatedTokens,
      avgTokPerSec: base.avgTokPerSec,
      durationS: base.durationS,
      warningsCount: base.warningsCount,
      hasText: base.hasText,
      queuePosition: base.queuePosition,
      error: base.error,
      createdAt: base.createdAt,
      startedAt: base.startedAt,
      finishedAt: base.finishedAt,
      budgetSource: (json['budget_source'] ?? 'estimate') as String,
      tokPerSecEst: (json['tok_per_sec_est'] as num? ?? 0).toDouble(),
      outputText: (json['output_text'] ?? '') as String,
      currentSegmentText: (json['current_segment_text'] ?? '') as String,
    );
  }

  String get combinedText {
    if (outputText.isEmpty) return currentSegmentText;
    if (currentSegmentText.isEmpty) return outputText;
    return '$outputText\n\n$currentSegmentText';
  }

  ActiveJobSnapshot copyWith({
    String? status,
    int? controlVersion,
    int? segDone,
    int? segTotal,
    int? progressPct,
    int? generatedTokens,
    double? tokPerSecEst,
    String? outputText,
    String? currentSegmentText,
    int? warningsCount,
  }) {
    return ActiveJobSnapshot(
      jobId: jobId,
      status: status ?? this.status,
      mode: mode,
      controlVersion: controlVersion ?? this.controlVersion,
      sourcePreview: sourcePreview,
      sourceChars: sourceChars,
      outputChars: outputChars,
      segDone: segDone ?? this.segDone,
      segTotal: segTotal ?? this.segTotal,
      progressPct: progressPct ?? this.progressPct,
      generatedTokens: generatedTokens ?? this.generatedTokens,
      avgTokPerSec: avgTokPerSec,
      durationS: durationS,
      warningsCount: warningsCount ?? this.warningsCount,
      hasText: hasText,
      queuePosition: queuePosition,
      error: error,
      createdAt: createdAt,
      startedAt: startedAt,
      finishedAt: finishedAt,
      budgetSource: budgetSource,
      tokPerSecEst: tokPerSecEst ?? this.tokPerSecEst,
      outputText: outputText ?? this.outputText,
      currentSegmentText: currentSegmentText ?? this.currentSegmentText,
    );
  }
}

class SegmentDetail {
  final int segIndex;
  final String segStatus;
  final String? inputText;
  final String? outputText;
  final int outputChars;
  final int retryCount;
  final List<QualityWarning> warnings;

  const SegmentDetail({
    required this.segIndex,
    required this.segStatus,
    required this.inputText,
    required this.outputText,
    required this.outputChars,
    required this.retryCount,
    required this.warnings,
  });

  factory SegmentDetail.fromJson(Map<String, dynamic> json) {
    return SegmentDetail(
      segIndex: (json['seg_index'] as num? ?? 0).toInt(),
      segStatus: (json['seg_status'] ?? 'done') as String,
      inputText: json['input_text'] as String?,
      outputText: json['output_text'] as String?,
      outputChars: (json['output_chars'] as num? ?? 0).toInt(),
      retryCount: (json['retry_count'] as num? ?? 0).toInt(),
      warnings: (json['warnings'] as List<dynamic>? ?? const [])
          .whereType<Map<String, dynamic>>()
          .map(QualityWarning.fromJson)
          .toList(),
    );
  }
}

class JobDetail {
  final String jobId;
  final String status;
  final String mode;
  final String? sourceText;
  final String? outputText;
  final int sourceChars;
  final int outputChars;
  final int segDone;
  final int segTotal;
  final double avgTokPerSec;
  final double durationS;
  final int warningsCount;
  final bool hasText;
  final List<QualityWarning> warnings;
  final List<SegmentDetail> segments;

  const JobDetail({
    required this.jobId,
    required this.status,
    required this.mode,
    required this.sourceText,
    required this.outputText,
    required this.sourceChars,
    required this.outputChars,
    required this.segDone,
    required this.segTotal,
    required this.avgTokPerSec,
    required this.durationS,
    required this.warningsCount,
    required this.hasText,
    required this.warnings,
    required this.segments,
  });

  factory JobDetail.fromJson(Map<String, dynamic> json) {
    final segs = json['segments'] as List<dynamic>? ?? const [];
    final parsedSegs = <SegmentDetail>[];
    final allWarnings = <QualityWarning>[];
    for (final seg in segs) {
      if (seg is Map<String, dynamic>) {
        final s = SegmentDetail.fromJson(seg);
        parsedSegs.add(s);
        allWarnings.addAll(s.warnings);
      }
    }
    return JobDetail(
      jobId: (json['job_id'] ?? '') as String,
      status: (json['status'] ?? '') as String,
      mode: (json['mode'] ?? 'standard') as String,
      sourceText: json['source_text'] as String?,
      outputText: json['output_text'] as String?,
      sourceChars: (json['source_chars'] as num? ?? 0).toInt(),
      outputChars: (json['output_chars'] as num? ?? 0).toInt(),
      segDone: (json['seg_done'] as num? ?? 0).toInt(),
      segTotal: (json['seg_total'] as num? ?? 0).toInt(),
      avgTokPerSec: (json['avg_tok_per_sec'] as num? ?? 0).toDouble(),
      durationS: (json['duration_s'] as num? ?? 0).toDouble(),
      warningsCount: (json['warnings_count'] as num? ?? 0).toInt(),
      hasText: json['has_text'] == true,
      warnings: allWarnings,
      segments: parsedSegs,
    );
  }
}

class StatsInfo {
  final int totalJobs;
  final int totalChars;
  final int totalGeneratedTokens;
  final double avgTokPerSec;
  final double lastDurationS;

  const StatsInfo({
    required this.totalJobs,
    required this.totalChars,
    required this.totalGeneratedTokens,
    required this.avgTokPerSec,
    required this.lastDurationS,
  });

  static const StatsInfo empty = StatsInfo(
    totalJobs: 0,
    totalChars: 0,
    totalGeneratedTokens: 0,
    avgTokPerSec: 0,
    lastDurationS: 0,
  );

  factory StatsInfo.fromJson(Map<String, dynamic> json) {
    return StatsInfo(
      totalJobs: (json['total_jobs'] as num? ?? 0).toInt(),
      totalChars: (json['total_chars'] as num? ?? 0).toInt(),
      totalGeneratedTokens:
          (json['total_generated_tokens'] as num? ?? 0).toInt(),
      avgTokPerSec: (json['avg_tok_per_sec'] as num? ?? 0).toDouble(),
      lastDurationS: (json['last_duration_s'] as num? ?? 0).toDouble(),
    );
  }
}

class WorkbenchSnapshot {
  final String bootId;
  final int seq;
  final String engineState;
  final bool displayConnected;
  final String displayTransport;
  final String nodeIp;
  final String defaultMode;
  final ActiveJobSnapshot? activeJob;
  final List<JobSummary> queue;
  final List<JobSummary> recentJobs;
  final StatsInfo stats;

  const WorkbenchSnapshot({
    required this.bootId,
    required this.seq,
    required this.engineState,
    required this.displayConnected,
    required this.displayTransport,
    required this.nodeIp,
    required this.defaultMode,
    required this.activeJob,
    required this.queue,
    required this.recentJobs,
    required this.stats,
  });

  static const WorkbenchSnapshot empty = WorkbenchSnapshot(
    bootId: '',
    seq: 0,
    engineState: 'loading',
    displayConnected: false,
    displayTransport: 'usb_serial',
    nodeIp: '',
    defaultMode: 'standard',
    activeJob: null,
    queue: [],
    recentJobs: [],
    stats: StatsInfo.empty,
  );

  factory WorkbenchSnapshot.fromJson(
    Map<String, dynamic> json, {
    String? bootIdOverride,
    int? seqOverride,
  }) {
    final activeRaw = json['active_job'];
    return WorkbenchSnapshot(
      bootId: bootIdOverride ?? (json['boot_id'] ?? '') as String,
      seq: seqOverride ?? (json['seq'] as num? ?? 0).toInt(),
      engineState: (json['engine_state'] ?? 'ready') as String,
      displayConnected: json['display_connected'] == true,
      displayTransport: (json['display_transport'] ?? 'usb_serial') as String,
      nodeIp: (json['node_ip'] ?? '') as String,
      defaultMode: (json['default_mode'] ?? 'standard') as String,
      activeJob: activeRaw is Map<String, dynamic>
          ? ActiveJobSnapshot.fromJson(activeRaw)
          : null,
      queue: (json['queue'] as List<dynamic>? ?? const [])
          .whereType<Map<String, dynamic>>()
          .map(JobSummary.fromJson)
          .toList(),
      recentJobs: (json['recent_jobs'] as List<dynamic>? ?? const [])
          .whereType<Map<String, dynamic>>()
          .map(JobSummary.fromJson)
          .toList(),
      stats: json['stats'] is Map<String, dynamic>
          ? StatsInfo.fromJson(json['stats'] as Map<String, dynamic>)
          : StatsInfo.empty,
    );
  }
}

String modeLabel(String mode) {
  switch (mode) {
    case 'conservative':
      return '保守润色';
    case 'deep':
      return '深度改写';
    case 'standard':
    default:
      return '标准降AI';
  }
}
