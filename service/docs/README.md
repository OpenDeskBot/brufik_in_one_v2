# 文档目录

安装和启停从[服务端 README](../README.md)开始。组装、配网和固件发布见[硬件说明](../../hardware/README_zh.md)。

| 场景 | 文档 |
|---|---|
| 核对引脚、供电、Flash 分区和外设参数 | [硬件规格](../../docs/hardware-spec.md) |
| 接入设备，排查启动配置、相机或音频传输 | [ROM 与服务端协议](esp32_pb_protocol.md) |
| 查询页面路径、HTTP 方法和登录要求 | [接口清单](api_interfaces.md) |
| 配置实时对话、人物记忆、提醒与设备工具 | [服务端使用说明](SERVER.md) |
| 管理人脸和声纹进程，核对请求格式 | [感知服务](external_services.md) |
| 核对 Flecket 回复中的识别信息、问候和提醒 | [动态系统事件](system-events.md) |
| 调试 MOSS Live 的音频、回执和打断 | [MOSS Live 接入](moss-live-integration.md) |
| 定位上游响应或机器人首声延迟 | [语音延迟排查](voice-latency.md) |
| 维护应用生命周期、控制台和存储 | [服务端架构](ARCHITECTURE.md) |
| 迁移数据库，排查设备绑定与数据归属 | [设备数据归属](device-ownership.md) |
| 验证设备帧格式、媒体和播放行为 | [本地联调工具](../tools/README.md) |

## 协议设计草案

[MAEP v1](proposals/maep-v1/protocol.md) 是独立的设计提案，附带 schema、样例与契约测试。当前机器人使用上表中的 PB v2 协议，与上游的会话分别使用 Flecket 和 MOSS Live 的接口。
