import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;

import '../models/api_models.dart';

class LanDiscoveryService {
  static const int discoveryPort = 8001;
  static const int defaultHttpPort = 8000;

  /// Step 1: UDP 8001 LAN broadcast probe.
  Future<List<DiscoveredNode>> discoverViaUdp({
    Duration timeout = const Duration(milliseconds: 1400),
  }) async {
    final found = <String, DiscoveredNode>{};
    RawDatagramSocket? socket;
    try {
      socket = await RawDatagramSocket.bind(InternetAddress.anyIPv4, 0);
      socket.broadcastEnabled = true;

      final probeBytes =
          utf8.encode(jsonEncode({'type': 'aigc_discover', 'version': 1}));

      final completer = Completer<void>();
      final sub = socket.listen((event) {
        if (event != RawSocketEvent.read) return;
        final dg = socket?.receive();
        if (dg == null) return;
        try {
          final decoded = jsonDecode(utf8.decode(dg.data));
          if (decoded is! Map<String, dynamic>) return;
          if (decoded['type'] != 'aigc_node') return;
          final host = dg.address.address;
          final nodeId = (decoded['node_id'] ?? host) as String;
          found[nodeId] = DiscoveredNode(
            nodeId: nodeId,
            nodeName: (decoded['node_name'] ?? '泰山派 3M-RK3576') as String,
            host: host,
            httpPort: (decoded['http_port'] as num? ?? defaultHttpPort).toInt(),
            engineState: (decoded['engine_state'] ?? 'ready') as String,
            displayConnected: decoded['display_connected'] == true,
          );
        } catch (_) {
          // Ignore malformed datagrams
        }
      });

      // Broadcast on 255.255.255.255 and subnet directed broadcasts
      socket.send(probeBytes, InternetAddress('255.255.255.255'), discoveryPort);
      for (final prefix in await _localSubnetPrefixes()) {
        try {
          socket.send(
            probeBytes,
            InternetAddress('$prefix.255'),
            discoveryPort,
          );
        } catch (_) {}
      }

      Timer(timeout, () {
        if (!completer.isCompleted) completer.complete();
      });
      await completer.future;
      await sub.cancel();
    } catch (_) {
      // UDP blocked or unavailable
    } finally {
      socket?.close();
    }
    return found.values.toList();
  }

  /// Direct /api/health probe for manual IP or remembered host.
  Future<DiscoveredNode?> probeHost(
    String host, {
    int port = defaultHttpPort,
    Duration timeout = const Duration(milliseconds: 1200),
  }) async {
    final cleanHost = host.trim();
    if (cleanHost.isEmpty) return null;
    try {
      final uri = Uri.parse('http://$cleanHost:$port/api/health');
      final res = await http.get(uri).timeout(timeout);
      if (res.statusCode != 200) return null;
      final data = jsonDecode(utf8.decode(res.bodyBytes));
      if (data is! Map<String, dynamic> || data['ok'] != true) return null;
      final health = HealthInfo.fromJson(data);
      return DiscoveredNode(
        nodeId: health.nodeId.isNotEmpty ? health.nodeId : cleanHost,
        nodeName: health.nodeName,
        host: cleanHost,
        httpPort: port,
        engineState: health.engineState,
        displayConnected: health.displayConnected,
      );
    } catch (_) {
      return null;
    }
  }

  /// Step 2 fallback: bounded-concurrency /24 subnet /api/health scan.
  Future<List<DiscoveredNode>> scanLocalSubnet({
    int port = defaultHttpPort,
  }) async {
    final prefixes = await _localSubnetPrefixes();
    if (prefixes.isEmpty) return const [];
    final prefix = prefixes.first;
    final found = <String, DiscoveredNode>{};
    const batchSize = 32;

    for (var start = 1; start <= 254; start += batchSize) {
      final end = (start + batchSize - 1).clamp(1, 254);
      final futures = <Future<DiscoveredNode?>>[];
      for (var i = start; i <= end; i++) {
        futures.add(
          probeHost(
            '$prefix.$i',
            port: port,
            timeout: const Duration(milliseconds: 350),
          ),
        );
      }
      final results = await Future.wait(futures);
      for (final node in results) {
        if (node != null) {
          found[node.nodeId] = node;
        }
      }
      if (found.isNotEmpty) break;
    }
    return found.values.toList();
  }

  Future<List<String>> _localSubnetPrefixes() async {
    final prefixes = <String>{};
    try {
      final ifaces = await NetworkInterface.list(
        type: InternetAddressType.IPv4,
        includeLoopback: false,
      );
      for (final iface in ifaces) {
        for (final addr in iface.addresses) {
          final parts = addr.address.split('.');
          if (parts.length == 4) {
            prefixes.add('${parts[0]}.${parts[1]}.${parts[2]}');
          }
        }
      }
    } catch (_) {}
    return prefixes.toList();
  }
}
