# Contributing

## 本地环境

1. 在 `service/` 执行 `./run.sh start`，启动脚本会创建缺失的环境文件并准备依赖。
2. 浏览器打开 `http://127.0.0.1:9000/` 注册或登录。真实语音联调需要可用的 Flecket 或 MOSS Live 上游，密钥可按设备设置，或通过服务端 `.env` 配置。
3. 设备发现、握手、媒体帧与真机联调见[本地调试工具](tools/README.md)。

## 提交前检查

```bash
source .venv/bin/activate
ruff check src
pytest tests/ -q
```

开发依赖：`pip install -e ".[dev]"`。

## 文档

改协议、配置、控制台功能或 LLM 工具时，请同步更新：

- [README.md](README.md)
- [docs/SERVER.md](docs/SERVER.md)
- [docs/esp32_pb_protocol.md](docs/esp32_pb_protocol.md)（若改设备协议）
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)（若改模块结构）
- 固件工具链变更时同步 [`../hardware/README.md`](../hardware/README.md)

勿提交 `.env`、模型权重、`data/{device_id}/` 运行时数据。

贡献采用 [GPL-3.0](LICENSE)。
