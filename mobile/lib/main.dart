import 'package:flutter/material.dart';

import 'screens/onboarding_flow.dart';
import 'screens/workbench_shell.dart';
import 'state/app_controller.dart';
import 'theme/app_theme.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  final controller = AppController();
  controller.init();
  runApp(AigcWriterMobileApp(controller: controller));
}

class AigcWriterMobileApp extends StatelessWidget {
  final AppController controller;
  final bool disable3DWebView;

  const AigcWriterMobileApp({
    super.key,
    required this.controller,
    this.disable3DWebView = false,
  });

  @override
  Widget build(BuildContext context) {
    return AnimatedBuilder(
      animation: controller,
      builder: (context, _) {
        return MaterialApp(
          title: 'AIGCwriter',
          debugShowCheckedModeBanner: false,
          theme: AppTokens.lightTheme(),
          darkTheme: AppTokens.darkTheme(),
          themeMode: controller.isDark ? ThemeMode.dark : ThemeMode.light,
          home: controller.inWorkbench
              ? WorkbenchShell(
                  controller: controller,
                  disable3DWebView: disable3DWebView,
                )
              : OnboardingFlow(
                  controller: controller,
                  disable3DWebView: disable3DWebView,
                ),
        );
      },
    );
  }
}
