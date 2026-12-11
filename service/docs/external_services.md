# 人脸与声纹感知服务

服务端通过两个独立 HTTP 进程获取人脸和声纹特征。设备语音接入 Flecket 或 MOSS Live，上游负责语音分轮、识别、生成和合成。

| 后台服务名 | 进程目录 | 默认地址 | 就绪条件 |
|---|---|---|---|
| `insightface-engine` | [insightface-engine](../externals/insightface-engine/) | `http://127.0.0.1:9103` | `GET /health` 报告模型与人脸特征引擎就绪 |
| `wespeaker-resnet34` | [vpr-engine](../externals/vpr-engine/) | `http://127.0.0.1:9104` | `GET /health` 报告声纹模型就绪 |

## 进程管理

开发者打开 `/perception-services`，可安装、启动、停止、重启进程或设置自动启动。后台通过 `GET /api/perception-services` 读取状态，通过 `POST /api/perception-services/{name}/{operation}` 操作清单内的服务。`auto-start` 请求体使用布尔值，例如 `{"enabled":true}`。自动启动选择保存在 `service/data/services/state.json`。

从 `service/` 运行 `./run.sh start` 时，环境准备脚本会为启用自动启动的感知引擎按需安装依赖。进入应用生命周期后，主服务启动监管任务并应用自动启动配置。引擎各自使用独立环境，主服务通过 `config.yaml` 的 `camera_face.external_url` 和 `voiceprint.external_url` 访问引擎。

## 人脸接口

`POST /detect` 的请求体是 JPEG 原始字节，响应为 `{"faces":[...]}`，未检测到脸时列表为空。`POST /embedding` 接受含 `jpeg_base64` 和 `landmarks` 的 JSON，返回 `embedding` 与 `descriptor_kind`。引擎可返回几何描述符或空结果，调用方应按返回类型处理。

引擎目录下的 `deskbot_server/` 是随进程分发的代码副本。修改检测或特征格式时，同步核对引擎响应与[主服务客户端](../src/deskbot_server/client/face/fr_http_client.py)。

## 声纹接口

`POST /voiceprint` 接受 JSON 字段 `audio_base64`。WAV 从文件头读取采样率，原始单声道 PCM16 使用 `sample_rate`（缺省 16000）。成功响应包含 `embedding`、`dim` 和 `elapsed_ms`。引擎还提供 `POST /compare` 比较两段音频。主服务采样并查询声纹的请求格式见[声纹客户端](../src/deskbot_server/client/voice/vpr_http_client.py)。

## 检查

在 `service/` 下执行测试，无需启动真实模型：

```bash
.venv/bin/python -m pytest -q tests/test_perception_services.py tests/test_vpr_http_client.py
```
