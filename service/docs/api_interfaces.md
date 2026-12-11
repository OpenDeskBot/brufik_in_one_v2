# 接口清单

更新时间：2026-12-11

本文按当前代码实现整理面向用户和设备的主要接口，覆盖 Web 控制台与 deskbot 设备服务。重点列 HTTP / WebSocket 路由、鉴权、主要参数与返回用途；ESP32 pb 字段细节见 [esp32_pb_protocol.md](./esp32_pb_protocol.md)。固件工具链见 [../../hardware/README.md](../../hardware/README.md)。

## 服务与端口

| 服务 | 默认地址 | 实现位置 | 说明 |
|------|----------|----------|------|
| Web 控制台 | `http://<host>:9000` | `deskbot_server.web` | FastAPI 页面、用户登录、设备/记忆/模型管理、设备与开发者调试页面 |
| deskbot 设备服务 | `ws://<host>:9000` / `http://<host>:9000` | `deskbot_server.controller` / `deskbot_server.ws` | ESP32 主链路、调试订阅、设备下发、轻量 HTTP API |

## 鉴权约定

### Web 控制台 `:9000`

| 范围 | 鉴权 |
|------|------|
| `/`、`/login`、`/register`、`/health`、`/static/*` | 公开 |
| 已声明的其它页面 | 静态资源公开加载；浏览器取数据失败后跳转登录或展示权限提示 |
| `/api/pages<页面路径>` | JSON 页面上下文，分别校验普通用户/开发者；未认证 401，权限不足 403 |
| 用户数据接口 | 需要已登录的用户会话；设备操作校验账号归属 |
| 开发者接口 | 页面上下文和操作另行校验开发者权限 |

### 启动发现和已发布 ROM

| 方法 | 路径 | 访问和用途 |
|---|---|---|
| GET | `/api/device/bootstrap` | 公开。省略设备 ID 返回通用配置。可传 `device_id` 或 `deviceId` 获取该设备的资源，两者同时出现时值须相同 |
| GET | `/api/device/face-pack/{version}` | 公开。按启动接口给出的 URL 下载表情包，保留设备专用 URL 上的 `target` |
| GET | `/static/rom/index.json` | 公开。返回有效发布包列表，数字版本按版本号倒序排列 |
| GET | `/static/rom/<版本>/manifest.json`、`/static/rom/<版本>/<镜像名>` | 首页安装清单与分区镜像 |
| GET | `/firmware/{filename}` | 公开下载指定已发布版本的应用镜像 |
| GET | `/api/flash/roms/release:{filename}/download` | 后台登录用户下载所选版本的应用镜像，后台安装清单为 `/static/rom/<版本>/catalog.json` |

常见错误：设备缺 `device_id` 为 WS close `1008 device_id_required`；未登录访问 Web API 为 `401`；操作未绑定设备为 `403 forbidden_device`。

## Web 控制台页面与表单 `:9000`

### 公开与账号

| 方法 | 路径 | 用途 | 主要输入 |
|------|------|------|----------|
| GET | `/` | 官网及公开 ROM 安装入口 | - |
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
| GET | `/expr` | 设备与连接 → 表情设计 |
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

### 设备与设置页面

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/robot-settings` | 实时服务、Agent、人脸跟随和设备行为 |
| GET | `/flash` | 浏览器选择预编译 ROM，通过本机 USB 安装 |
| GET | `/my/media`、`/my/miot` | 设备媒体库、米家授权 |
| GET | `/perception-services` | 开发者管理人脸与声纹服务 |

### 调试页面

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/debug/devices` | 在线设备、流水线、表情/舵机调试 |
| GET | `/debug/tts` | 豆包 TTS 调试 |
| GET | `/debug/llm` | LLM 试聊与 system prompt |
| GET | `/debug/simulation` | 跳转到设备调试页 |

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
| DELETE | `/app/api/devices/{device_id}/data` | 清除设备全部云端数据（保留绑定与设备级设置：provider/param/volume） | path: `device_id` |
| GET | `/app/api/scheduled-tasks` | 查询设备定时任务 | query: `device_id` 可选，默认当前设备 |
| DELETE | `/app/api/scheduled-tasks/{task_id}` | 删除定时任务 | path: `task_id`, query: `device_id` 可选 |
| GET | `/app/api/face-profiles` | 查询人脸档案摘要 | query: `device_id` 可选 |
| PUT/PATCH | `/app/api/face-profiles/{profile_id}` | 更新人脸名称 | JSON: `name`, query: `device_id` 可选 |
| DELETE | `/app/api/face-profiles/{profile_id}` | 删除人脸档案 | path: `person_id`, query: `device_id` 可选 |
| GET | `/app/api/memory/documents/{kind}` | 列出人物或日期，携带 key 时读取文件原文 | kind 取 people 或 daily，key 取人物 ID 或 YYYYMMDD |
| GET | `/app/api/memories` | 查询长期记忆 | query: `device_id` 可选 |
| GET | `/app/api/memories/{entry_id}` | 查询单条记忆 | path: `entry_id` |

这些接口均会校验当前用户是否拥有目标 `device_id`。未选设备返回 `400`，设备不属于当前用户返回 `403`。

### 机器人设置、媒体与感知 API

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/robot-settings` | 获取当前设备的对话配置、Agent 偏好与行为设置 |
| POST | `/api/robot-settings/conversation` | 保存 Flecket / MOSS Live 连接与音色配置，触发设备重连 |
| PATCH | `/api/robot-settings/agent` | 更新人设、工具开关、见面问候开关及提示词 |
| PUT | `/api/robot-settings/provider-key` | 保存所选上游服务的密钥 |
| GET | `/api/robot-settings/flecket-models` | 获取 Flecket 模型目录 |
| POST | `/api/robot-settings/behavior` | 设置自动回复或跟随模式 |
| GET | `/api/robot-settings/speaker` | 查询在线状态、音量与控制能力 |
| GET / POST | `/api/device-media` | 列出或上传当前设备的媒体，每份最多 5 MB，每台最多 100 份 |
| GET | `/api/device-media/{asset_id}/file` | 获取设备媒体文件 |
| DELETE | `/api/device-media/{asset_id}` | 删除指定资源 |
| POST | `/api/device-media/control` | 向设备下发媒体操作 |
| GET | `/api/perception-services` | 查询两个感知进程（开发者权限） |
| POST | `/api/perception-services/{name}/{operation}` | 安装、启动、停止、重启或设置自动启动（开发者权限） |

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
| GET | `/api/face_mouth_by_phoneme` | 开发者读取口型编辑素材 | query/session: `device_id` |
| POST | `/api/face_mouth_by_phoneme` | 开发者保存口型编辑素材 | JSON: `mouth_by_phoneme_groups` 数组 |
| GET | `/api/face_expr_scenes` | 读取表情场景配置 | query/session: `device_id` |
| POST | `/api/face_expr_scenes` | 保存表情场景配置 | JSON: 场景数组 |
| GET | `/api/scene_playbooks` | 读取场景 playbook 配置 | query/session: `device_id` |
| POST | `/api/scene_playbooks` | 保存场景 playbook 配置 | JSON: playbook 数组 |
| GET | `/api/health` | 检查 deskbot-server 与 TTS 端口是否可连 | - |

## 设备 WebSocket

### 主连接和相机上行

启动发现分别给出主通道（默认 `/asr_chat`）和相机通道（默认 `/camera_uplink`）。两条连接均需设备 ID。主通道先收服务端 TEXT `ready`，ROM 发送 `device_hello`。主通道承载语音、播放和工具回执，设备通过独立的相机连接上行 JPEG。

基础数据帧在一条 binary message 中依次写入 4 字节大端 JSON 长度、JSON 和可选媒体；协商后可使用紧凑音频和回执格式。上游 Agent 负责分轮。握手示例及 PB 格式见[设备协议](esp32_pb_protocol.md)。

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

订阅者 `role` 支持 `subscriber`、`sub`、`viewer`、`consumer`。订阅必须指定一个本人拥有的设备；缺少设备 ID 时以 1008 关闭。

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

## 设备 HTTP API

下表的控制操作需要有效用户身份及相应设备权限。`/health` 和上文列出的启动发现、公开下载接口支持匿名读取。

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
| GET/POST | `/api/device_tts` | 已停用，返回 410 | query 或 JSON: `device_id`, `text`, `scene` 可选 |
| GET/POST | `/api/scene_playbook/run` | 已停用，返回 410 | GET: `device_id`, `name`; POST JSON: `device_id`, `playbook` 或 `name` |
| GET | `/api/device_pb_scene` | 按场景名向设备顺序下发 `pb_start -> pb_chunk* -> pb_end` | query: `device_id`, `scene` |
| GET/POST | `/api/servo_config` | 读取/写入舵机配置文件 | query/JSON: `device_id` 可选；POST body 为 servo 文档 |
| GET/POST | `/api/device_pb_anim` | 下发仅含 `anim` 的单片 `pb_single` | GET: `device_id`, `anim_b64`, `chunk_ms`, `action`, `level`; POST JSON: `device_id`, `anim`, `chunk_ms`, `action`, `level` |
| GET/POST | `/api/face_expr_scenes` | 读取/写入设计表情场景 | query/JSON: `device_id` 可选；POST body 为场景数组 |
| GET | `/api/device_pb_expr_scene` | 按设计表情场景名向设备下发 pb 链 | query: `device_id`, `scene` 或 `name` |

`/api/device_servo` 的 `action` 作用于整条任务：`append` 排队，`replace` 按优先级替换，`default` 沿用队列默认规则。角度必须为有限数值。无表情时仍返回 `type=pb_single`；指定有效 `with_scene` / `append_scene` 时，返回 `type=pb_start`，动作与表情共用 `req=scene_req`，序号从 0 连续递增，表情在动作之后播放，最后一个表情块以 `pb_end` 结束。`scene_frames` 为本地表情引用块数，未传输渲染图元；未知可选表情降级为单片舵机任务。

未注册的接口返回 HTTP 404。不支持的方法返回 `405`。

## 源码索引

| 范围 | 文件 |
|------|------|
| FastAPI 主服务与路由组装 | `service/src/deskbot_server/controller/app.py` |
| Web 控制台账号路由 | `service/src/deskbot_server/web/blueprints/auth_bp.py` |
| Web 管理后台路由 | `service/src/deskbot_server/web/blueprints/app_bp.py` |
| 2C 页面/API 路由 | `service/src/deskbot_server/web/blueprints/app2c_bp.py` |
| Web 调试路由 | `service/src/deskbot_server/web/blueprints/debug_bp.py` |
| `/asr_chat` 会话处理 | `service/src/deskbot_server/service/device_ws_service.py` |
| `/device_pipeline` 协议 | `service/src/deskbot_server/ws/device_pipeline.py` |
| `/camera_view` 预览 | `service/src/deskbot_server/controller/web_controller.py` |
| TTS 适配（豆包 doubao） | `service/src/deskbot_server/client/tts/` |
| 人脸检测 / 跟随 | `service/src/deskbot_server/vision/`、`service/src/deskbot_server/service/camera_face_service.py` |


## 页面加载与表单

页面 HTML/JS/CSS 与用户数据分开：例如 `GET /home` 返回静态入口，`GET /api/pages/home` 返回受保护的 JSON 上下文。`GET /dev/users` 的资源同样公开，`GET /api/pages/dev/users` 必须有开发者权限，用户记录不包含密码哈希。

登录、注册、退出保留原表单地址。浏览器发送 `Accept: application/json` 时，成功返回 `{"ok":true,"redirect":"/home"}` 等跳转数据；普通表单仍可使用 302。每个 HTTP 响应都有 `X-Request-ID`；未预期的 5xx 不再返回内部异常明文。

静态 URL 与页面路径沿用旧接口；没有无限定范围的 HTML 回退。页面装配和权限校验见[架构说明](ARCHITECTURE.md)。
