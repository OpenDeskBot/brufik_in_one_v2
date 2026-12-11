# 本地联调工具

从仓库的 `service/` 目录运行。检查当前服务和 ROM 协议，可先使用以下命令：

```bash
curl http://127.0.0.1:9000/health
curl http://127.0.0.1:9000/api/device/bootstrap
.venv/bin/python -m pytest -q tests/test_device_bootstrap.py tests/test_media_wire.py tests/test_pb_wire_format.py
```

## 真机资源与播放验证

`tools/verify_device_resources.py` 会启动一个主服务实例，等待指定设备接入，再测试表情引用、小幅舵机运动、播放和取消，并生成 JSON 报告。请在测试环境运行，先留出服务端口，并将机器人的启动地址指向该实例。检查结束后实例会继续运行，按 Ctrl+C 退出。

```bash
PYTHONPATH=src .venv/bin/python tools/verify_device_resources.py --device-id brfk_84c7bb4cd6704345 --output /tmp/deskbot-resources.json
```

将示例设备 ID 替换成机器人显示的完整编号。调试画面订阅使用 `/camera_view`，流水线订阅使用 `/device_pipeline`，两者都需要有效的调试令牌和对应设备的访问权限。

## 旧版模拟客户端

`test_client.py` 和 `live_mic_client.py` 发送文本 JSON 音频与独立的 `flush`。`camera_test_client.py` 将 JSON 头和图像拆成两条消息。这些脚本针对旧协议。当前 ROM 将头和媒体合并到同一条二进制消息中，相机使用独立上行通道。编写兼容客户端时请按[设备协议](../docs/esp32_pb_protocol.md)实现握手、帧格式和播放回执。
