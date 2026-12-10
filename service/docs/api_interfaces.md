# 接口清单

更新时间：2026-11-10

本文按当前代码实现整理所有对外接口，覆盖 Web 控制台与 deskbot 设备服务。重点列 HTTP / WebSocket 路由、鉴权、主要参数与返回用途；ESP32 pb 字段细节见 [esp32_pb_protocol.md](./esp32_pb_protocol.md)。固件工具链见 [../../hardware/README.md](../../hardware/README.md)。

## 服务与端口

| 服务 | 默认地址 | 实现位置 | 说明 |
|------|----------|----------|------|
| Web 控制台 | `http://<host>:9000` | `deskbot_server.web` | FastAPI 页面、用户登录、设备/记忆/模型管理、调试页、代理到设备服务 |
| deskbot 设备服务 | `ws://<host>:9000` / `http://<host>:9000` | `deskbot_server.controller` / `deskbot_server.ws` | ESP32 主链路、调试订阅、设备下发、轻量 HTTP API |

## 鉴权约定

### Web 控制台 `:9000`

| 范围 | 鉴权 |
|------|------|
| `/`、`/login`、`/register`、`/health`、`/static/*` | 公开 |
| 已声明的其它页面 | 静态资源公开加载；浏览器取数据失败后跳转登录或展示权限提示 |
| `/api/pages<页面路径>` | JSON 页面上下文，分别校验普通用户/开发者；未认证 401，权限不足 403 |
| `/api/*` | 需要会话登录态；未登录返回 `401 {"ok": false, "error": "unauthorized"}` |
| `/proxy/deskbot/*` | 需要登录态，并按当前用户绑定设备过滤/补全 `device_id` |

### deskbot 设备服务 `:9000`

| 范围 | 鉴权 |
|------|------|
| `GET /health` | 公开 |
| `/api/*` | 有效用户的 Web 会话或 `debug_token`；未认证、用户已删除或停用返回 `401`；指定设备须属于当前用户，否则返回 `403` |
| `/asr_chat` | 仅需 `device_id`（无 API Key / PIN）；含语音与 `camera_frame` |
| `/device_pipeline` 生产者 | 仅需 `device_id` |
| `/device_pipeline` 订阅者、`/camera_view` | Web 控制台签发的 `debug_token` + 设备归属 |

常见错误：设备缺 `device_id` 为 WS close `1008 device_id_required`；未登录访问 Web API 为 `401`；操作未绑定设备为 `403 forbidden_device`。

## Web 控制台页面与表单 `:9000`

### 公开与账号

| 方法 | 路径 | 用途 | 主要输入 |
|------|------|------|----------|
| GET | `/` | 站点首页；已登录时跳转 `/home` | - |
| GET | `/login` | 登录页 | `next` query |
| POST | `/login` | 登录提交 | form: `email`, `password`, `next` |
| GET | `/register` | 注册页 | - |
| POST | `/register` | 注册提交并登录 | form: `email`, `password`, `confirm_password` |
| POST | `/logout` | 退出登录 | - |
| GET | `/health` | Web 控制台健康检查 | 固定返回 JSON `{"status":"ok"}` |

### 2C 用户页面

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/home` | 2C 首页 |
| GET | `/expr` | 设备与连接 → 表情设计与安装 |
| GET | `/my/memories` | 我的记忆 |
| GET | `/my/reminders` | 我的提醒 |
| GET | `/my/people` | 我的人物/人脸 |
| GET | `/my/devices` | 我的设备 |
| GET | `/advanced` | 账户设置 |

### 表情包接口

登录用户可下载指引和示例，并在选择设备之前检查文件。三个 POST 接口均以 `Content-Type: application/zip` 传送原始 ZIP。设备预览与安装须传入校验返回的 `digest` 和当前绑定设备的 `device`。

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/api/face-library/guide`、`/api/face-library/example` | 下载 SKILL.md 或示例 ZIP |
| POST | `/api/face-library/check` | 校验完整资源库，返回网页预览所需的关键帧、素材清单和文件摘要 |
| POST | `/api/face-library/preview` | 传入资源类型 `kind` 和 ID `name`，临时播放并等待设备回执 |
| POST | `/api/face-library/install` | 完整替换所选设备的待安装资源，支持远程重启的设备可传 `restart=true` |
| GET | `/api/face-library/status` | 返回在线状态、已分配版本和设备上报的运行版本 |

### 管理后台页面

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/app/` | 工作台 |
| GET | `/app/devices` | 设备管理 |
| GET | `/app/scheduled-tasks` | 定时任务列表 |
| GET | `/app/face-profiles` | 人脸档案 |
| GET | `/app/memories` | 长期记忆 |
| GET | `/app/llm-models` | LLM 模型配置 |
| GET | `/app/settings` | 账号设置（资料、密码、LLM 模型配置） |
| POST | `/app/settings/profile` | 更新显示名 | form: `display_name` |
| POST | `/app/settings/password` | 修改密码 | form: `old_password`, `new_password`, `confirm_password` |

### 调试页面

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/debug/devices` | 在线设备、流水线、表情/舵机调试 |
| GET | `/debug/tts` | 豆包 TTS 调试 |
| GET | `/debug/llm` | LLM 试聊与 system prompt |
| GET | `/debug/simulation` | 模拟对话/显示调试 |

## Web 控制台 JSON API `:9000`

### 2C 账户设置

| 方法 | 路径 | 用途 | 主要输入 |
|------|------|------|----------|
| GET | `/api/advanced` | 汇总当前用户资料 | - |
| PATCH | `/api/advanced/profile` | 更新显示名 | JSON: `display_name` |
| POST | `/api/advanced/password` | 修改密码 | JSON: `old_password`, `new_password`, `confirm_password` |
| GET | `/api/emotion_expr_map` | 读取情绪到表情映射 | query: `device_id` 可选，默认当前设备 |
| POST | `/api/emotion_expr_map` | 保存情绪到表情映射 | JSON: `map` |

### 管理后台数据 API

| 方法 | 路径 | 用途 | 主要输入 |
|------|------|------|----------|
| GET | `/app/api/devices` | 当前用户绑定设备列表 | - |
| POST | `/app/api/devices` | 绑定设备并设为当前设备 | JSON/form: `device_id`, JSON: `display_name` 可选 |
| POST | `/app/api/devices/select` | 切换当前设备；空 `device_id` 清空选择 | JSON: `device_id` |
| DELETE | `/app/api/devices/{device_id}` | 解绑设备 | path: `device_id` |
| DELETE | `/app/api/devices/{device_id}/data` | 清除设备全部云端数据（保留绑定与设备级设置：provider/param/volume/quest_id） | path: `device_id` |
| GET | `/app/api/scheduled-tasks` | 查询设备定时任务 | query: `device_id` 可选，默认当前设备 |
| DELETE | `/app/api/scheduled-tasks/{task_id}` | 删除定时任务 | path: `task_id`, query: `device_id` 可选 |
| GET | `/app/api/face-profiles` | 查询人脸档案摘要 | query: `device_id` 可选 |
| PUT/PATCH | `/app/api/face-profiles/{person_id}` | 更新人脸名称 | JSON: `name`, query: `device_id` 可选 |
| DELETE | `/app/api/face-profiles/{person_id}` | 删除人脸档案 | path: `person_id`, query: `device_id` 可选 |
| GET | `/app/api/memory/documents/{kind}` | 列出人物或日期，携带 key 时读取文件原文 | kind 取 people 或 daily，key 取人物 ID 或 YYYYMMDD |
| GET | `/app/api/memories` | 查询长期记忆 | query: `device_id` 可选 |
| GET | `/app/api/memories/{entry_id}` | 查询单条记忆 | path: `entry_id` |
| GET | `/app/api/llm-models` | 查询设备 LLM 模型列表与当前生效配置 | query: `device_id` 可选 |
| POST | `/app/api/llm-models` | 新增设备 LLM 模型 | JSON: `name`, `model_name`, `protocol`, `base_url`, `api_key` |
| PUT | `/app/api/llm-models/{model_id}` | 更新设备 LLM 模型 | JSON: `name`, `model_name`, `protocol`, `base_url`, `api_key` 可选 |
| DELETE | `/app/api/llm-models/{model_id}` | 删除设备 LLM 模型 | path: `model_id` |
| POST | `/app/api/llm-models/select` | 选择/清空当前 LLM 模型 | JSON: `model_id`，可为 `null` |

这些接口均会校验当前用户是否拥有目标 `device_id`。未选设备返回 `400`，设备不属于当前用户返回 `403`。

### Agent 角色 API

开发者在当前绑定设备下管理角色。每台设备可启动一个角色，禁用或删除当前角色后恢复设备默认会话配置。

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/api/agent-roles` | 角色列表与可选外部模型 |
| POST | `/api/agent-roles` | 创建角色，字段为 name、description、prompt、model |
| PUT | `/api/agent-roles/{id}` | 修改角色，字段同创建 |
| PATCH | `/api/agent-roles/{id}` | 使用布尔字段 enabled 启动或禁用角色 |
| DELETE | `/api/agent-roles/{id}` | 删除角色 |

### 机器人设置 API（机器人配置页；TTS 为设备级配置）

TTS provider / 音色 / 凭证已移至设备级（devices 表 `tts_provider` / `tts_param`），
`config.yaml` 不再承载 TTS 配置，`/app/api/tts/*` 全局端点（含 preview 配额）已移除。
豆包 API Key 由各设备自配（`tts_param.doubao.api_key`），服务器不持有公共凭证。

| 方法 | 路径 | 用途 | 主要输入 |
|------|------|------|----------|
| GET | `/api/robot-settings` | 能力状态（ASR/LLM/决策模型/TTS/人脸 + 服务快照 + env 覆盖） | session: `device_id` |
| POST | `/api/robot-settings/decision` | 切换设备级「动作/表情决策模型」provider（写 device 表 `decision_llm_provider`，默认 `unee`，立即生效） | JSON: `provider` |
| GET | `/api/robot-settings/llm/config-info` | LLM 配置对话框元信息：ark 当前值（api_key 掩码）、siliconflow 模型预设 + 服务端密钥状态、本地模型只读固定端点 | query: `provider` |
| POST | `/api/robot-settings/llm/config` | 保存设备级 LLM 配置到 `devices.llm_param[provider]`（不写 `.env` / `config.yaml`）：ark 存 `api_key`/`model_name`/`base_url`（掩码/空不覆盖），siliconflow **只存 `model_name`**——其密钥是服务端公共凭证（`.env` `SILICONFLOW_API_KEY`），payload 里的 `api_key` 会被字段白名单丢弃 | JSON: `provider`, `api_key`, `model_name`, `base_url` |
| POST | `/api/robot-settings/llm/test` | LLM 试聊（临时 config 不落盘；overrides 表单覆盖优先，本地模型免 Key；siliconflow 不要求当前设备，只需要模型） | JSON: `provider`, `text`, `overrides`? |
| POST | `/api/robot-settings/conversation` | 切换本地模型组合 / MOSS Live；保存设备参数后断开主连接，由 ROM 自动重连；需登录并选中本人设备。密钥不回传。 | JSON: `provider` (`local` / `moss-live`), `api_key`?, `voice`?, `prompt`?, `camera`? |
| POST | `/api/robot-settings/tts` | 切换 TTS provider（写 device 表 tts_provider，立即生效） | JSON: `provider` |
| GET | `/api/robot-settings/tts/config-info` | TTS 配置对话框元信息：音色列表 + 当前设备参数（api_key 掩码，设备 tts_param 优先回落 .env） | session: `device_id` |
| POST | `/api/robot-settings/tts/config` | 保存设备级 TTS 参数到 tts_param（JSON：`{"moss": {"demo_id"}, "doubao": {api_key, speaker, resource_id, model, ws_url, sample_rate}}`；空值/掩码按 payload > 设备 > .env 回填） | session: `device_id` |
| POST | `/api/robot-settings/tts/clear-device-override` | 重置设备 TTS：provider=moss-tts-nano + tts_param 清空 | session: `device_id` |
| GET | `/api/robot-settings/tts/test-info` | 测试对话框元信息（兼容；当前音色设备级） | session: `device_id` |
| POST | `/api/robot-settings/tts/test` | 合成试听（不落盘；overrides / voice_id 临时覆盖，设备参数优先） | JSON: `provider`, `text`, `voice_id`?, `overrides`? |

### Web 调试 API

| 方法 | 路径 | 用途 | 主要输入 |
|------|------|------|----------|
| GET | `/api/debug/ws_token` | 为已登录用户签发调试 WebSocket `debug_token` | - |
| GET | `/api/doubao_tts/speakers` | 豆包 TTS 说话人预设 | - |
| GET | `/api/doubao_tts/config` | 读取豆包 TTS 配置，密钥脱敏 | - |
| POST | `/api/doubao_tts/config` | 保存豆包 TTS 配置 | JSON: `api_key`, `speaker`, `resource_id`, `model`, `ws_url`, `sample_rate`, `audio_format` |
| POST | `/api/doubao_tts/synthesize` | 豆包 TTS 合成并返回 WAV base64 | JSON: `text`，可带临时 TTS 配置 |
| GET | `/api/llm/system_prompt` | 读取设备 LLM system prompt | query/body/session: `device_id` |
| POST | `/api/llm/system_prompt` | 保存设备 LLM system prompt | JSON: `system_prompt` 或 `content`, `device_id` 可选 |
| POST | `/api/llm/chat` | 调试 LLM 对话，不直接走设备 ASR | JSON: `text`, `history`, `system_prompt`, `temperature`, `device_id`, `device_context` |
| GET | `/api/servo_config` | 读取舵机配置 | query/session: `device_id` |
| POST | `/api/servo_config` | 保存舵机配置 | JSON: servo 文档 |
| GET | `/api/camera_face_config` | 读取相机人脸检测配置 | query/session: `device_id` |
| POST | `/api/camera_face_config` | 保存相机人脸检测配置 | JSON: camera face 文档 |
| GET | `/api/face_profiles` | 读取人脸档案原始文件 | query/session: `device_id` |
| POST | `/api/face_profiles/register` | 绑定当前检测到的人脸为档案 | JSON: `device_id`, `face_id`, `name` |
| GET | `/api/user_memory` | 读取设备长期记忆原始列表 | query/session: `device_id` |
| POST | `/api/user_memory` | 新增长期记忆 | JSON: `text`, `device_id` 可选 |
| DELETE | `/api/user_memory/{entry_id}` | 删除长期记忆 | path: `entry_id`, query/session: `device_id` |
| GET | `/api/face_mouth_by_phoneme` | 读取音素口型组表 | query/session: `device_id` |
| POST | `/api/face_mouth_by_phoneme` | 保存音素口型组表 | JSON: 组表数组或文档 |
| GET | `/api/face_expr_scenes` | 读取表情场景配置 | query/session: `device_id` |
| POST | `/api/face_expr_scenes` | 保存表情场景配置 | JSON: 场景数组 |
| GET | `/api/scene_playbooks` | 读取场景 playbook 配置 | query/session: `device_id` |
| POST | `/api/scene_playbooks` | 保存场景 playbook 配置 | JSON: playbook 数组 |
| GET | `/api/health` | 检查 deskbot-server 与 TTS 端口是否可连 | - |

### 代理 API

| 方法 | 路径 | 用途 |
|------|------|------|
| GET/POST/PUT/DELETE/OPTIONS | `/proxy/deskbot/{subpath}` | 登录用户访问 `:9000` HTTP API 的代理入口；会过滤 `/api/devices`，并对需要设备的路径校验/补全当前 `device_id` |

代理会将请求转发到 `deskbot_upstream_base()`。当前设备相关的代理路径包括 `/api/device_servo`、`/api/device_tts`、`/api/device_pb_scene`、`/api/device_pb_anim`、`/api/device_pb_expr_scene`、`/api/device_pb_scenes`、`/api/scene_playbook/run`。

## deskbot WebSocket `:9000`

### `/asr_chat`

生产设备主链路。默认 URL：

```text
ws://<host>:9000/asr_chat?device_id=<id>
```

`device_id` 别名：`device_id`、`deviceid`、`device`、`id`。连接成功后服务端发送：

```json
{"type": "ready", "device_id": "<id>"}
```

设备上行消息：

| 方向 | 消息 | binary | 用途 |
|------|------|--------|------|
| 设备 -> 服务端 | `{"type":"audio","codec":"opus|pcm16","next_bin_len":N}` | 下一帧为音频 | 输入语音；也兼容 `data` base64 或裸 binary |
| 设备 -> 服务端 | `{"type":"flush"}` | 无 | 结束当前语音段，触发 ASR/LLM/TTS |
| 设备 -> 服务端 | `{"type":"camera_frame","codec":"jpeg","next_bin_len":N,"seq":...}` | 下一帧为 JPEG | 上传画面用于人脸检测、预览、跟随 |
| 设备 -> 服务端 | `{"type":"pb_ack", ...}` | 无 | 播放回压与状态上报；会进入设备流水线订阅 |
| 设备 -> 服务端 | `{"type":"user_text","text":"..."}` | 无 | 调试：跳过 ASR，直接进入对话 |
| 设备 -> 服务端 | `{"type":"ping"}` | 无 | 保活；非 pb-only 模式回 `pong` |

服务端下行消息：

| 消息 | binary | 用途 |
|------|--------|------|
| `pb_start` / `pb_chunk` / `pb_end` | 可选，取决于 `audio.next_bin_len` | 多片 pb 下发，含 PCM、表情、舵机 |
| `pb_single` | 可选 | 单片 pb 下发 |
| `face_info` | 无 | 仅 `send_face_info_to_asr_chat=true` 且非 pb-only 时可能下发 |
| `ready` / `pong` / 错误类 JSON | 无 | 握手、保活、异常提示 |

默认 `asr_chat_device_pb_only: true`，设备端应只依赖 `pb_*` + PCM。pb wire 规则见 [esp32_pb_protocol.md](./esp32_pb_protocol.md)。

### `/camera_view`

调试 JPEG 预览订阅。URL：

```text
ws://<host>:9000/camera_view?device_id=<id>&debug_token=<token>
```

| 方向 | 消息 | 用途 |
|------|------|------|
| 服务端 -> 客户端 | `{"type":"ready","channel":"camera_view","device_filter":"...","expects":"binary JPEG frames preceded by camera_frame meta"}` | 订阅就绪 |
| 服务端 -> 客户端 | `{"type":"camera_frame", ...}` + 下一帧 JPEG binary | 最新相机帧与检测元数据 |
| 客户端 -> 服务端 | `{"type":"ping"}` | 服务端回 `{"type":"pong"}` |

### `/device_pipeline`

流水线事件通道，支持生产者与订阅者两种角色。

生产者 URL：

```text
ws://<host>:9000/device_pipeline?device_id=<id>
```

订阅者 URL：

```text
ws://<host>:9000/device_pipeline?role=subscriber&device_id=<id>&debug_token=<token>
```

订阅者 `role` 支持 `subscriber`、`sub`、`viewer`、`consumer`；`device_id` 可省略，省略时订阅全部设备。

| 角色 | 方向 | 消息 | 用途 |
|------|------|------|------|
| 全部 | 服务端 -> 客户端 | `{"type":"ready","channel":"device_pipeline",...}` | 通道就绪 |
| 订阅者 | 服务端 -> 客户端 | `{"type":"pipeline_snapshot","items":[...],"device_filter":...,"max_events":100}` | 连接时快照 |
| 订阅者 | 服务端 -> 客户端 | `{"type":"pipeline_event","event":{...}}` | 一轮 ASR/LLM/TTS 或自动下发事件 |
| 订阅者 | 服务端 -> 客户端 | `{"type":"pipeline_stage","event":{...}}` | 阶段事件，例如 `pb_ack`、`face_pos` |
| 生产者 | 客户端 -> 服务端 | 任意 JSON 事件，含 `asr_text`、`llm_text`、`tts_text`、耗时、状态等 | 归一化后写入流水线窗口 |
| 生产者 | 服务端 -> 客户端 | `{"type":"pipeline_ack","seq":N}` | 事件已接收 |
| 生产者 | 服务端 -> 客户端 | `{"type":"pipeline_rejected","reason":"invalid_payload"}` | 事件无效 |
| 全部 | 客户端 -> 服务端 | `{"type":"ping"}` | 服务端回 `pong` |

### `/camera`

旧独立相机通道已移除。连接会收到错误消息并以 close code `1008` 关闭，应改用 `/asr_chat` 的 `camera_frame`。

## deskbot HTTP API `:9000`

所有 `/api/*` 均支持 `OPTIONS` CORS 预检。除 `/health` 外，鉴权走有效用户的 Web 会话或 `debug_token`；未认证返回 `401`，访问他人设备返回 `403`。

| 方法 | 路径 | 用途 | 主要输入 |
|------|------|------|----------|
| GET | `/health` | 存活探针 | - |
| GET | `/api/devices` | 当前在线设备列表；登录用户按绑定设备过滤 | - |
| GET | `/api/asr_auto_reply` | 查询/设置 ASR 自动应答开关 | query: `enabled=1|0|true|false` 可选 |
| GET | `/api/camera_servo_auto_mode` | 查询/设置相机舵机自动模式 | query: `mode=follow|follow_frontal|gaze|off` 可选 |
| GET | `/api/debug_prefs` | 查询/批量设置调试偏好 | query: `asr_auto_reply`, `camera_servo_auto_mode` 可选 |
| GET | `/api/pipeline_recent` | 获取流水线事件滚动窗口；不指定设备时仅返回当前用户绑定设备的事件 | query: `device_id` 可选，`limit` 默认最多 100 |
| GET | `/api/device_servo` | 向设备 `/asr_chat` 下发舵机，可串接本地表情 | query: `device_id`, `dyaw`, `dpitch`, `ms`, `xm`, `ym`, `action`, `level`, `with_scene`/`append_scene` |
| GET | `/api/device_pb_scenes` | 列出内置/配置的 pb 场景名 | - |
| GET/POST | `/api/device_tts` | 跳过 LLM，直接 TTS 并下发到设备 | query 或 JSON: `device_id`, `text`, `scene` 可选 |
| GET/POST | `/api/scene_playbook/run` | 执行场景 playbook，并与 TTS/表情/舵机交错下发 | GET: `device_id`, `name`; POST JSON: `device_id`, `playbook` 或 `name` |
| GET | `/api/device_pb_scene` | 按场景名向设备顺序下发 `pb_start -> pb_chunk* -> pb_end` | query: `device_id`, `scene` |
| GET/POST | `/api/servo_config` | 读取/写入舵机配置文件 | query/JSON: `device_id` 可选；POST body 为 servo 文档 |
| GET/POST | `/api/face_mouth_by_phoneme` | 读取/写入音素口型组表 | query/JSON: `device_id` 可选；POST body 为组表 |
| GET/POST | `/api/device_pb_anim` | 下发仅含 `anim` 的单片 `pb_single` | GET: `device_id`, `anim_b64`, `chunk_ms`, `action`, `level`; POST JSON: `device_id`, `anim`, `chunk_ms`, `action`, `level` |
| GET/POST | `/api/face_expr_scenes` | 读取/写入设计表情场景 | query/JSON: `device_id` 可选；POST body 为场景数组 |
| GET | `/api/device_pb_expr_scene` | 按设计表情场景名向设备下发 pb 链 | query: `device_id`, `scene` 或 `name` |

`/api/device_servo` 的 `action` 作用于整条任务：`append` 排队，`replace` 按优先级替换，`default` 沿用队列默认规则。角度必须为有限数值。无表情时仍返回 `type=pb_single`；指定有效 `with_scene` / `append_scene` 时，返回 `type=pb_start`，动作与表情共用 `req=scene_req`，序号从 0 连续递增，表情在动作之后播放，最后一个表情块以 `pb_end` 结束。`scene_frames` 为本地表情引用块数，未传输渲染图元；未知可选表情降级为单片舵机任务。

未知 `/api/*` 返回 `404 {"error":"not found","path":"..."}`。不支持的方法返回 `405`。

## 源码索引

| 范围 | 文件 |
|------|------|
| FastAPI 主服务与路由组装 | `service/src/deskbot_server/controller/app.py` |
| Web 控制台账号路由 | `service/src/deskbot_server/web/blueprints/auth_bp.py` |
| Web 管理后台路由 | `service/src/deskbot_server/web/blueprints/app_bp.py` |
| 2C 页面/API 路由 | `service/src/deskbot_server/web/blueprints/app2c_bp.py` |
| Web 调试路由 | `service/src/deskbot_server/web/blueprints/debug_bp.py` |
| Web 到 deskbot 代理 | `service/src/deskbot_server/web/blueprints/proxy_bp.py` |
| `/asr_chat` 会话处理 | `service/src/deskbot_server/service/device_ws_service.py` |
| `/device_pipeline` 协议 | `service/src/deskbot_server/ws/device_pipeline.py` |
| `/camera_view` 预览 | `service/src/deskbot_server/controller/web_controller.py` |
| TTS 适配（豆包 doubao） | `service/src/deskbot_server/client/tts/` |
| 人脸检测 / 跟随 | `service/src/deskbot_server/vision/`、`service/src/deskbot_server/service/camera_face_service.py` |


## SOP 接入约定（2026-11-10）

页面 HTML/JS/CSS 与用户数据分开：例如 `GET /home` 返回静态入口，`GET /api/pages/home` 返回受保护的 JSON 上下文。`GET /dev/users` 的资源同样公开，`GET /api/pages/dev/users` 必须有开发者权限，用户记录不包含密码哈希。

登录、注册、退出保留原表单地址。浏览器发送 `Accept: application/json` 时，成功返回 `{"ok":true,"redirect":"/home"}` 等跳转数据；普通表单仍可使用 302。每个 HTTP 响应都有 `X-Request-ID`；未预期的 5xx 不再返回内部异常明文。

静态 URL 与页面路径沿用旧接口；没有无限定范围的 HTML 回退。其它协议细节见 [架构](ARCHITECTURE.md) 与 [验收记录](SOP_COMPLIANCE.md)。
