import 'package:aigcwriter_mobile/main.dart';
import 'package:aigcwriter_mobile/models/api_models.dart';
import 'package:aigcwriter_mobile/state/app_controller.dart';
import 'package:aigcwriter_mobile/utils/text_diff.dart';
import 'package:aigcwriter_mobile/widgets/cross_screen_flight.dart';
import 'package:aigcwriter_mobile/widgets/taishanpi_status_card.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  testWidgets('Onboarding Step 1 renders TaishanPi 3M 3D viewport',
      (WidgetTester tester) async {
    final controller = AppController(enablePlatformBridge: false);
    controller.discoveredNodes = const [
      DiscoveredNode(
        nodeId: 'nd_rk3576_test01',
        nodeName: '泰山派 3M-RK3576',
        host: '192.168.1.50',
        httpPort: 8000,
        engineState: 'ready',
        displayConnected: true,
      ),
    ];

    await tester.pumpWidget(
      AigcWriterMobileApp(controller: controller, disable3DWebView: true),
    );
    await tester.pump();

    expect(find.text('连接泰山派 3M'), findsOneWidget);
    expect(find.text('360° 自由视角'), findsOneWidget);
    expect(find.text('连接设备'), findsOneWidget);
    expect(find.text('手动输入 IP'), findsOneWidget);

    controller.dispose();
  });

  testWidgets('Workbench shows skippable STM32 modal and switches 3 tabs',
      (WidgetTester tester) async {
    final controller = AppController(enablePlatformBridge: false);
    controller.enterWorkbench(showStm32Prompt: true);

    await tester.pumpWidget(
      AigcWriterMobileApp(controller: controller, disable3DWebView: true),
    );
    await tester.pumpAndSettle();

    // Step 3 STM32 modal dialog (no image, skippable)
    expect(find.text('连接 STM32 遥测屏'), findsOneWidget);
    expect(find.text('STM32F407'), findsOneWidget);
    expect(find.text('跳过'), findsOneWidget);

    await tester.tap(find.text('跳过'));
    await tester.pumpAndSettle();
    expect(find.text('连接 STM32 遥测屏'), findsNothing);

    // Switch to Queue tab & Device tab via Floating Dock
    await tester.tap(find.byIcon(Icons.format_list_bulleted_rounded));
    await tester.pumpAndSettle();
    expect(find.text('队列'), findsOneWidget);

    await tester.tap(find.byIcon(Icons.memory_rounded));
    await tester.pumpAndSettle();
    expect(find.text('设备'), findsOneWidget);
    expect(find.text('泰山派 3M'), findsOneWidget);
    expect(find.text('ESP32-C3'), findsOneWidget);
    expect(find.textContaining('SoC 整体温度'), findsOneWidget);
    expect(find.text('360° 实物视角'), findsOneWidget);
    expect(find.text('默认改写模式'), findsOneWidget);

    // Switch 3D hero card to ESP32-C3 companion view
    await tester.tap(find.text('ESP32-C3'));
    await tester.pumpAndSettle();
    expect(find.text('ESP32-C3 桌面伴侣屏'), findsOneWidget);
    expect(find.text('240×320 IPS · 60 MHz'), findsOneWidget);

    controller.dispose();
  });

  test('thermalZoneForTemp maps honest SoC overall temperature thresholds', () {
    expect(thermalZoneForTemp(42.0, available: false).label, '遥测待机');
    expect(thermalZoneForTemp(44.5, available: true).label, '温控良好');
    expect(thermalZoneForTemp(58.0, available: true).label, '负载平稳');
    expect(thermalZoneForTemp(72.0, available: true).label, '高载升温');
    expect(thermalZoneForTemp(81.5, available: true).label, '降频预警');
  });

  test('computeWordDiff computes word-level ops and rewrite rate', () {
    final res = computeWordDiff(
      '端侧中文改写显著提升了速度。',
      '端侧中文改写可稳定跑出速度。',
    );
    expect(res.rewriteRatePct, greaterThan(0));
    expect(res.rewriteRatePct, lessThan(100));
    final delText = res.ops
        .where((o) => o.type == DiffOpType.delete)
        .map((o) => o.text)
        .join();
    final addText = res.ops
        .where((o) => o.type == DiffOpType.insert)
        .map((o) => o.text)
        .join();
    expect(delText, '显著提升了');
    expect(addText, '可稳定跑出');
  });

  testWidgets('CrossScreenFlightOverlay plays outbound and clears on finish',
      (WidgetTester tester) async {
    final controller = AppController(enablePlatformBridge: false);
    controller.enterWorkbench(showStm32Prompt: false);

    await tester.pumpWidget(
      AigcWriterMobileApp(controller: controller, disable3DWebView: true),
    );
    await tester.pump();

    controller.triggerFlight(
      direction: FlightDirection.outbound,
      title: '发送至桌面算力',
      subtitle: '标准降AI · 286 字',
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 250));
    expect(find.text('发送至桌面算力'), findsOneWidget);

    await tester.pumpAndSettle();
    expect(controller.activeFlight, isNull);

    controller.dispose();
  });
}
