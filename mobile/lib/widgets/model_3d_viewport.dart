import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:model_viewer_plus/model_viewer_plus.dart';

import '../theme/app_theme.dart';

class Model3DViewport extends StatelessWidget {
  final String assetPath;
  final String altLabel;
  final bool isDark;
  final bool disableWebView;

  const Model3DViewport({
    super.key,
    required this.assetPath,
    required this.altLabel,
    required this.isDark,
    this.disableWebView = false,
  });

  @override
  Widget build(BuildContext context) {
    final p = Palette(isDark);
    final useWebView = !disableWebView &&
        !kIsWeb &&
        (defaultTargetPlatform == TargetPlatform.android ||
            defaultTargetPlatform == TargetPlatform.iOS);

    return Container(
      width: double.infinity,
      decoration: BoxDecoration(
        color: p.card,
        borderRadius: BorderRadius.circular(28),
        border: Border.all(color: p.border, width: 1),
      ),
      clipBehavior: Clip.antiAlias,
      child: Stack(
        children: [
          Positioned.fill(
            bottom: 48,
            child: useWebView
                ? ModelViewer(
                    key: ValueKey(assetPath),
                    src: assetPath,
                    alt: altLabel,
                    backgroundColor: Colors.transparent,
                    cameraControls: true,
                    autoRotate: true,
                    autoRotateDelay: 1200,
                    rotationPerSecond: '14deg',
                    disableZoom: false,
                    shadowIntensity: 0.6,
                    exposure: 1.05,
                    cameraOrbit: '38deg 62deg 115%',
                  )
                : Center(
                    child: Container(
                      width: 240,
                      height: 200,
                      decoration: BoxDecoration(
                        color: p.surface,
                        borderRadius: BorderRadius.circular(18),
                        border: Border.all(color: p.border),
                      ),
                      child: Column(
                        mainAxisAlignment: MainAxisAlignment.center,
                        children: [
                          Text(
                            '3D MODEL',
                            style: TextStyle(
                              fontSize: 11,
                              fontWeight: FontWeight.w700,
                              letterSpacing: 1.5,
                              color: p.subtle,
                            ),
                          ),
                          const SizedBox(height: 6),
                          Text(
                            altLabel,
                            style: TextStyle(
                              fontSize: 15,
                              fontWeight: FontWeight.w600,
                              color: p.ink,
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
          ),
          Positioned(
            left: 0,
            right: 0,
            bottom: 16,
            child: Center(
              child: Container(
                padding:
                    const EdgeInsets.symmetric(horizontal: 14, vertical: 6),
                decoration: BoxDecoration(
                  color: p.surface,
                  borderRadius: BorderRadius.circular(14),
                  border: Border.all(color: p.border),
                ),
                child: Text(
                  '360° 自由视角',
                  style: TextStyle(
                    fontSize: 11,
                    fontWeight: FontWeight.w500,
                    color: p.muted,
                  ),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}
