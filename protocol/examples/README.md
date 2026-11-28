# 协议样例说明

| 文件 | 用途 |
| --- | --- |
| `frames.jsonl` | 推理节点 ↔ 显示终端的合法帧样例，每行都应被正确解析 |
| `noisy-boot.txt` | 显示终端上电时的串口原始输入，混有 ROM 启动日志与各类非法帧 |

`noisy-boot.txt` 中只有 3 行应被接受，其余都必须按 `display-jsonl-v1.md` 第 0.1 节丢弃：

| 行内容（摘要） | 期望结果 | 原因 |
| --- | --- | --- |
| `ESP-ROM:...`、`Build:...`、`rst:...` | 丢弃 | 非 JSON（ROM 启动日志） |
| `{"v":1,"type":"ping",...}` | **接受** | 合法 `ping` |
| `I (890) main: ...` | 丢弃 | 非 JSON |
| `{"v":1,"type":"cmd","cmd_id":1,"action":"pause"}` | **接受** | 合法 `cmd` |
| `{"broken_json": true` | 丢弃 | 非法 JSON |
| `{"v":2,"type":"ping",...}` | 丢弃 | 协议版本不匹配 |
| `{"v":1,...,"action":"reboot"}` | 丢弃 | 未知 `action` |
| `{"v":1,"action":"pause"}` | 丢弃 | 缺少 `type` |
| `{"v":1,"type":"cmd","cmd_id":3,"action":"set_mode","mode":"deep"}` | **接受** | 合法 `cmd` |

超长行（超过 1024 字节）的用例由测试代码动态生成，不放在样例文件中。
