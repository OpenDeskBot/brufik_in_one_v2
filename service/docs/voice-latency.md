# 排查说完后等待回复的时间

先在同一轮对话中区分三个时间点。Flecket 客户端的日志前缀为 `[flecket latency]`，同一 `turn` 的 `elapsed_ms` 共用计时起点。

| 日志阶段 | 对应事件 | 如何解读 |
|---|---|---|
| `response_create` | 服务端为本轮准备好上下文并请求回答 | 检查感知等待与上下文准备耗时 |
| `upstream_first_audio` | 收到上游首段回答音频 | 与上一阶段的差值含上游处理及网络传输 |
| `rom_first_audio` | 收到设备播放反馈；若之前没有进度，播放完成时可补报 | 与上一阶段的差值含转码、传输、缓冲和回执延迟 |

本机由 `run.sh start` 启动时，可在 `service/` 执行：

```bash
rg -F -e '[flecket latency]' -e '[flecket tool]' .run/server.log
```

对使用 systemd 的实例，日志在 `journalctl -u deskbot-server.service`。区分普通回答和调用工具的轮次：同一轮可能多次请求上游，单次工具本地执行耗时只覆盖其中一段。判断扬声器首声时，把服务端日志与同一播放请求的 ROM 回执对齐。测量从用户停口到实际发声的总时间需要同步声学记录，设备回执只能作近似值。

2026-11-19 的历史样本共 25 个完成轮次。从服务端判断讲话结束到 ROM 报告开始播放，无工具的 18 轮中位数为 1599 ms，使用记忆工具的 7 轮为 2705 ms。这两个数用于对照当时的系统，并非当前版本的性能指标。

日志阶段与播放回执的实现分别见 [Flecket 客户端](../src/deskbot_server/client/flecket_live.py)和[实时会话桥接](../src/deskbot_server/service/moss_live_service.py)。
