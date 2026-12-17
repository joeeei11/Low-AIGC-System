import 'dart:async';
import 'dart:convert';

import 'package:http/http.dart' as http;
import 'package:web_socket_channel/web_socket_channel.dart';

import '../models/api_models.dart';

class NodeClient {
  final String host;
  final int port;
  final http.Client _http = http.Client();

  NodeClient({required this.host, required this.port});

  String get baseUrl => 'http://$host:$port';
  Uri get wsUri => Uri.parse('ws://$host:$port/ws');

  Future<HealthInfo> getHealth() async {
    final res = await _http
        .get(Uri.parse('$baseUrl/api/health'))
        .timeout(const Duration(seconds: 3));
    if (res.statusCode != 200) {
      throw Exception('HTTP ${res.statusCode}');
    }
    return HealthInfo.fromJson(
      jsonDecode(utf8.decode(res.bodyBytes)) as Map<String, dynamic>,
    );
  }

  Future<WorkbenchSnapshot> getSnapshot() async {
    final res = await _http
        .get(Uri.parse('$baseUrl/api/snapshot'))
        .timeout(const Duration(seconds: 4));
    if (res.statusCode != 200) {
      throw Exception('HTTP ${res.statusCode}');
    }
    return WorkbenchSnapshot.fromJson(
      jsonDecode(utf8.decode(res.bodyBytes)) as Map<String, dynamic>,
    );
  }

  Future<SystemMetrics> getSystemMetrics() async {
    final res = await _http
        .get(Uri.parse('$baseUrl/api/system/metrics'))
        .timeout(const Duration(seconds: 3));
    if (res.statusCode != 200) {
      return SystemMetrics.unavailable;
    }
    return SystemMetrics.fromJson(
      jsonDecode(utf8.decode(res.bodyBytes)) as Map<String, dynamic>,
    );
  }

  Future<JobSummary> createJob({required String text, String? mode}) async {
    final body = <String, dynamic>{'text': text};
    if (mode != null) body['mode'] = mode;
    final res = await _http
        .post(
          Uri.parse('$baseUrl/api/jobs'),
          headers: {'Content-Type': 'application/json'},
          body: jsonEncode(body),
        )
        .timeout(const Duration(seconds: 8));
    if (res.statusCode != 201) {
      final err = _extractDetail(res.bodyBytes) ?? 'HTTP ${res.statusCode}';
      throw Exception(err);
    }
    return JobSummary.fromJson(
      jsonDecode(utf8.decode(res.bodyBytes)) as Map<String, dynamic>,
    );
  }

  Future<JobDetail> getJobDetail(String jobId) async {
    final res = await _http
        .get(Uri.parse('$baseUrl/api/jobs/$jobId'))
        .timeout(const Duration(seconds: 5));
    if (res.statusCode != 200) {
      throw Exception(_extractDetail(res.bodyBytes) ?? 'HTTP ${res.statusCode}');
    }
    return JobDetail.fromJson(
      jsonDecode(utf8.decode(res.bodyBytes)) as Map<String, dynamic>,
    );
  }

  Future<void> controlJob(String jobId, String action) async {
    final res = await _http
        .post(Uri.parse('$baseUrl/api/jobs/$jobId/$action'))
        .timeout(const Duration(seconds: 5));
    if (res.statusCode != 200) {
      throw Exception(_extractDetail(res.bodyBytes) ?? 'HTTP ${res.statusCode}');
    }
  }

  Future<Map<String, dynamic>> retrySegment(
    String jobId,
    int segIndex, {
    String? mode,
  }) async {
    final body = <String, dynamic>{};
    if (mode != null) body['mode'] = mode;
    final res = await _http
        .post(
          Uri.parse('$baseUrl/api/jobs/$jobId/segments/$segIndex/retry'),
          headers: {'Content-Type': 'application/json'},
          body: jsonEncode(body),
        )
        .timeout(const Duration(seconds: 45));
    if (res.statusCode != 200) {
      throw Exception(_extractDetail(res.bodyBytes) ?? 'HTTP ${res.statusCode}');
    }
    return jsonDecode(utf8.decode(res.bodyBytes)) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> revertSegment(String jobId, int segIndex) async {
    final res = await _http
        .post(Uri.parse('$baseUrl/api/jobs/$jobId/segments/$segIndex/revert'))
        .timeout(const Duration(seconds: 5));
    if (res.statusCode != 200) {
      throw Exception(_extractDetail(res.bodyBytes) ?? 'HTTP ${res.statusCode}');
    }
    return jsonDecode(utf8.decode(res.bodyBytes)) as Map<String, dynamic>;
  }

  Future<String> setDefaultMode(String mode) async {
    final res = await _http
        .put(
          Uri.parse('$baseUrl/api/mode'),
          headers: {'Content-Type': 'application/json'},
          body: jsonEncode({'mode': mode}),
        )
        .timeout(const Duration(seconds: 5));
    if (res.statusCode != 200) {
      throw Exception(_extractDetail(res.bodyBytes) ?? 'HTTP ${res.statusCode}');
    }
    final data = jsonDecode(utf8.decode(res.bodyBytes)) as Map<String, dynamic>;
    return (data['default_mode'] ?? mode) as String;
  }

  Future<String> setPowerProfile(String profile) async {
    final res = await _http
        .put(
          Uri.parse('$baseUrl/api/system/power'),
          headers: {'Content-Type': 'application/json'},
          body: jsonEncode({'profile': profile}),
        )
        .timeout(const Duration(seconds: 5));
    if (res.statusCode != 200) {
      throw Exception(_extractDetail(res.bodyBytes) ?? 'HTTP ${res.statusCode}');
    }
    final data = jsonDecode(utf8.decode(res.bodyBytes)) as Map<String, dynamic>;
    return (data['profile'] ?? profile) as String;
  }

  Future<int> clearHistoryTexts() async {
    final res = await _http
        .delete(Uri.parse('$baseUrl/api/history/texts'))
        .timeout(const Duration(seconds: 5));
    if (res.statusCode != 200) {
      throw Exception(_extractDetail(res.bodyBytes) ?? 'HTTP ${res.statusCode}');
    }
    final data = jsonDecode(utf8.decode(res.bodyBytes)) as Map<String, dynamic>;
    return (data['cleared_jobs'] as num? ?? 0).toInt();
  }

  WebSocketChannel connectWebSocket() {
    return WebSocketChannel.connect(wsUri);
  }

  String? _extractDetail(List<int> bodyBytes) {
    try {
      final data = jsonDecode(utf8.decode(bodyBytes));
      if (data is Map<String, dynamic> && data['detail'] != null) {
        return data['detail'].toString();
      }
    } catch (_) {}
    return null;
  }

  void close() {
    _http.close();
  }
}
