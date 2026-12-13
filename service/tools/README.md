# 本地联调工具

从仓库的 `service/` 目录运行。检查当前服务和 ROM 协议，可先使用以下命令：

```bash
curl http://127.0.0.1:9000/health
curl http://127.0.0.1:9000/api/device/bootstrap
.venv/bin/python -m pytest -q tests/test_device_link.py tests/test_device_bootstrap.py tests/test_media_wire.py tests/test_pb_wire_format.py
```

## 真机资源与播放验证

`tools/verify_device_resources.py` 会启动一个主服务实例，等待指定设备接入，再测试表情引用、小幅舵机运动、播放和取消，并生成 JSON 报告。请在测试环境运行，先留出服务端口，并将机器人的启动地址指向该实例。检查结束后实例会继续运行，按 Ctrl+C 退出。

```bash
PYTHONPATH=src .venv/bin/python tools/verify_device_resources.py --device-id brfk_84c7bb4cd6704345 --output /tmp/deskbot-resources.json
```

将示例设备 ID 替换成机器人显示的完整编号。调试画面订阅使用 `/camera_view`，流水线订阅使用 `/device_pipeline`，两者都需要有效的调试令牌和对应设备的访问权限。

## 签名握手与网络检查

真机需先按[设备协议](../docs/esp32_pb_protocol.md#3-设备登记与升级)通过 USB 登记公钥。自动化测试使用临时密钥和独立测试库。

- `tests/test_device_link.py` 覆盖签名、重放拒绝、吊销、模型断线恢复、麦克风与相机开关、设备控制。
- `tools/network_connectivity_test.py --device-id <设备ID>` 使用设备所属账号的 `DESKBOT_DEBUG_TOKEN`，检查实际连接并测量零位移 PB 命令至对应完成回执的时间，包含 HTTP 查询开销。
- `tools/verify_media_protocol.py` 用于连接真实开发板测试二进制播放、取消和重连。它会启动服务并临时暂停指定设备的自动回复，请在独立测试环境使用。
