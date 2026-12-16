# mobile — Android 局域网移动工作台（Flutter）

运行于 Android 手机端的离线局域网移动工作台，复用 `protocol/workbench-api-v1.md` 协议直接与 RK3576 推理节点通信，零云端中转。

## 核心能力

- **3 步硬件引导流（含真实 3D 模型 360° 自由视角）**：
  1. `01 · 连接泰山派 3M`：内置标准化 `assets/models/taishanpi3.glb`，支持 360° 触摸旋转缩放；采用 **UDP 8001 广播发现 → 同网段 `/api/health` 探测 → 手动输入 IP** 三级连接，并记住 `node_id` 以便 IP 变更时自动重连。
  2. `02 · 连接 ESP32-C3`：内置 `assets/models/esp32.glb` 360° 自由视角与实机联机状态，支持一键跳过。
  3. `03 · STM32 遥测提示`：进入工作台后以纯极简弹窗提示 `/dev/ttySTM32` 检测状态（无图片/无 3D 模型），可跳过或直达设备仪表舱。
- **3-Tab 悬浮黑胶囊工作台（Light + Obsidian Dark 双主题）**：
  - `改写`：折叠原文胶囊、3 模式切换、纯净/对比 Diff 切换、39 刻度流式进度条、格式提醒条、暂停/取消/分享/复制。
  - `队列`：活跃任务 Hero 卡、速率/分片 Bento、排队与历史记录详情查看及一键清空正文。
  - `设备`：Obsidian 纯黑热稳态卡 + 28 柱温度谱 + 2×2 精密 Bento + 全局默认模式同步；**仅停留在设备页时以 2 秒周期轮询 `/api/system/metrics`**。
- **Android 原生能力**：
  - 支持系统分享菜单（`ACTION_SEND` `text/plain`）一键将外部应用文本导入改写框；
  - 仅在有 `running` 任务时展示常驻进度通知，任务结束/暂停/取消后自动清除；
  - `network_security_config.xml` 放行局域网明文 HTTP / WebSocket。

## 构建与测试

```powershell
cd mobile
flutter pub get
flutter analyze
flutter test

# 编译 Debug APK（安装到 Android 手机）
flutter build apk --debug
```
