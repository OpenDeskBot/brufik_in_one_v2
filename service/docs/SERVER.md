# deskbot-server

主服务仅桥接外部 Flecket / MOSS Live 会话，VAD、ASR、LLM、TTS 统一由上游负责。环境搭建见 [../README.md](../README.md)。

## 启动

在仓库的 `service/` 下运行。首次启动会按需准备依赖，并从示例创建缺失的 `.env`。

```bash
./run.sh start
./run.sh status
```

运行中可用 `./run.sh restart` 或 `./run.sh stop` 控制。外部会话使用对应上游的地址与密钥。

| 端口 | 服务 |
|------|------|
| **9000** | WebSocket + HTTP API + FastAPI Web 控制台（同一主服务进程，随 run.sh 一并启动） |

---

## Web 控制台（`:9000`）

邮箱注册 / 登录后可用：

| 路径 | 说明 |
|------|------|
| `/robot-settings` | 机器人配置：选择外部 Agent、设置密钥、音色和机器人行为 |
| `/home`、`/my/devices` | 工作台、绑定或切换设备 |
| `/my/reminders`、`/my/memories` | 提醒管理与试播、公共记忆和人物记忆 |
| `/my/people`、`/my/media` | 人物档案和设备媒体库 |
| `/expr`、`/flash` | 设计与安装表情包、选择和烧录已发布的 ROM |
| `/advanced` | 账户设置 |
| `/perception-services` | 人脸与声纹进程管理（开发者） |

调试订阅使用当前用户的会话或签名令牌，并检查设备归属。设备上行使用设备 ID。

---

## WebSocket（`:9000`）

| 路径 | 说明 |
|------|------|
| `/asr_chat?device_id=` | **生产设备**：语音、控制、回执与 PB 下行（校验设备签名） |
| `/camera_uplink?device_id=` | 独立 JPEG 上行，不抢占主连接；独立签名握手 |
| `/camera_view?device_id=&debug_token=` | 调试：JPEG 预览（控制台签发 debug_token + 设备归属） |
| `/device_pipeline?role=subscriber&device_id=&debug_token=` | 调试：流水线事件（订阅侧 debug_token；生产者使用设备签名） |

ROM 可配置 HTTP/HTTPS 服务器地址（默认路径 `/api/device/bootstrap`）或自定义启动接口；对外主连接、相机和资源地址在 `server.device_bootstrap` 中配置，返回给 ROM。见设备协议中的 schema 2 示例。

设备参数使用 `device_id`。协议：[../docs/esp32_pb_protocol.md](../docs/esp32_pb_protocol.md)。

默认 **`asr_chat_device_pb_only: true`**：语音播放采用 PB + Opus/PCM，控制和能力握手走同一主通道。

---

## HTTP API（`:9000`）

| 路径 | 说明 |
|------|------|
| `/health` | 健康检查（免 Key） |
| `/api/devices` | 在线设备列表 |

**ESP32 设备 WS 需登记公钥和签名认证**；启动发现和表情包下载公开。受保护的设备 HTTP 接口走有效用户的 Web 会话或 `debug_token`，未认证返回 `401`，访问他人设备返回 `403`。

---

## 外部实时会话与工具

所有设备仅支持 `flecket` 与 `moss-live`。新设备默认使用 Flecket。启动时不会改写已有会话配置。
本地模型组合已从启动、设备语音入口和模型设置页移除，不再作为失败回退。

Flecket 保存的 Agent 管理基础人设、工具定义和音色。连接时读取原工具列表，合并当前设备的工具；同名内置工具采用设备端定义，其他上游工具保留。上游人设后追加设备人设和固定机器人规则，人物资料按本轮身份和最新文件版本动态加入回复提示词，音色留空时沿用上游配置。

| 工具 | 执行位置 | 行为 |
|---|---|---|
| `robot_perform` | 服务端编排、ROM 执行 | 预设动作与表情；支持说话前、同时、说话后，以及纯动作 |
| `recognize_face` | 服务端 | 查询自动识别的新鲜画面，可返回多人和注册用的 track_id |
| `recognize_voiceprint` | 服务端 | 查询本轮声音的识别结果，不沿用上一轮姓名 |
| `register_face` | 服务端 | 使用新鲜画面登记姓名；多人时必须指定 face_id |
| `register_voiceprint` | 服务端 | 使用本轮声音样本登记姓名；无本轮样本时拒绝注册 |
| `memory_search` | 服务端 | 按关键词或分类查询本人有效条目，每页最多五条 |
| `memory_save` | 服务端 | 按本人明确要求保存、修订或完成，修订时携带条目编号和人物版本 |
| `memory_forget` | 服务端 | 按本人明确要求删除条目并重置会话 |
| `schedule_task` | 服务端 | 管理一次性和周期性提醒。列表支持 limit/offset 和 total/has_more |
| `rom_volume` | ROM | get/set/adjust 实际扬声器音量，确认后同步设备设置 |
| `media_list` | 服务端 | 查询本设备上传的音乐与图片 |
| `play_music` | 服务端传输、ROM 播放 | 默认先简短回复再播放；speak=false 直接播放 |
| `show_image` | ROM | 默认先回复再展示；speak=false 直接展示，收到实际绘制回执才报告 displayed |
| `stop_media` | 服务端与 ROM | 停止音乐、取消图片；图片停止没有设备确认时返回 unconfirmed，不报告全部成功 |

Flecket 的工具回执分为受理和实际结果两步。`accepted` 表示已进入当前连接的后台队列，`scheduled` 表示已安排与语音配合的动作或媒体。两者都不能用来宣称已经执行成功。每个调用只回传一次 `function_call_output`。后台工作不会阻塞下一轮对话。

| 类型 | 执行方式 |
|---|---|
| 静默动作和媒体、停止媒体、音量写入、米家控制 | 校验后受理，后台等待设备结果。默认成功静默，失败或超时在空闲时告知。 |
| 单独注册人脸和声纹、米家同步 | 后台执行，结果仅报告登记状态或同步数量。联合登记时先对声纹指定 `wait_for_result=true`，再用返回的人员 ID 登记人脸。 |
| 米家单属性查询 | 独立查询可用 `action=props`、`key`、`background=true`，其他依赖结果的查询保留同步。 |
| 提醒、记忆、身份识别、音量读取、媒体目录 | 直接返回真实结果。音量和设备状态读取等待同类在先写入。 |

每个连接最多 12 个后台任务，同类控制按接收顺序执行。连续设置同一音量或米家属性时，只执行尚未开始的最后一次设置。相对音量调节按顺序累计。15 秒内未确认的操作按超时处理，不自动重发。第三方 SDK 已发出的请求可能仍会完成。连接关闭时丢弃待播结果和排队的请求。需要持续执行的提醒使用独立的持久化调度器。

日志中的 `[flecket tool]` 统计模型等待工具回传的时间，`[tool result]` 记录后台任务最终状态和耗时，通过 job 字段关联。慢工具在独立任务中执行，不阻塞音频和打断接收；call_id 去重，重连或新输入阻止旧轮续写。所有工具可用 `speak=false` 安静执行。未知工具返回错误，不执行任意代码。ROM 工具只在设备声明对应能力时注册。

不再注册 `get_current_time` 和旧 `memory` / `memory_add` / `memory_delete` / `memory_del`，也会移除上游保存的同名定义。所有设备的每轮回复、工具续答和提醒都会在系统提示词末尾追加当时的北京时间，如 `当前时间：2026-12-10T16:30:00+0800`。人设及记忆、米家、提醒、人脸、声纹、动作与表情、音量和媒体工具开关保存在设备的 `devices.conversation_param` JSON 的 `agent` 对象中。

`speak` 默认 true；只有用户明确要求安静执行时才设 false，同批本项目工具统一保持安静。它只控制口播，不改变工具成功／失败结果。成功的只读查询可通过 `output_modalities=[text]` 继续必要工具步骤，并将安静标记传到后续动作；例如先安静查找歌曲，再安静播放，不能在查完列表时提前结束。终结动作完成后不再续答。自动识别始终复用原有感知服务：查询工具读取最新观察，最多等待 1.2 秒；人脸最多采用 3 秒内画面，声纹仅采用当前对话轮次。注册结果只返回姓名与档案 ID，不向模型返回特征向量或原始音视频。感知引擎未启用、样本不足和多张脸未选定都返回错误。

一次性提醒（once）使用完整的 `run_at`（如 `2027-01-01 08:30:00`，默认北京时间，也支持带时区的 ISO 时间）、`delay_minutes` 或 `delay_seconds`，三选一。周期提醒（recurring）只接受五段 `cron`（分、时、日、月、周）。修改类型时同时传新类型和时间。只改内容会保留原时间，修改相对延迟从修改时重新计时。已结束或已错过的单次提醒需要重新指定时间才能恢复。播报中禁止编辑、暂停或删除。

在 `/my/reminders` 可新建、编辑、暂停、恢复、删除或立即试播。试播使用独立事件，不修改保存的计划与执行结果。管理接口为 `GET/POST /app/api/scheduled-tasks`、`PATCH/DELETE /app/api/scheduled-tasks/{id}` 和 `POST /app/api/scheduled-tasks/{id}/preview`（JSON 空对象）。

媒体在上传时预处理：图片等比缩放并居中填充至 284×240，保存 PNG 预览和 RGB565 原始像素；音频由 ffmpeg 转为 16kHz 单声道 PCM WAV。播放时音乐经 Opus 编码，通过有界 PB 流发送给设备解码播放；图片通过带二进制像素的 ROM 命令交显示任务绘制。默认等简短回答实际播完再启动媒体，安静模式直接执行。started/displayed 是开始状态，scheduled 只是排期；后台启动失败会记入媒体失败状态。

`robot_perform` 参数：`gesture`、`expression`（当前设备枚举，none 表示不使用）、`duration_ms`（200～3000）、`timing`（before_speech/with_speech/after_speech）、可选 `speak`。一轮最多一个表现计划；说话同时执行的轨迹和音频共用 PB/epoch，必要时补静音尾段维持设备时间轴，回传上游的已播放语音位置不包含补齐静音。纯动作受理后在后台等待 PB 回执。

提醒调度器默认每秒检查一次，可用 `scheduler.external_poll_interval_sec` 调整（1～60 秒）。仅启用一个实例，`DESKBOT_SCHEDULER_ENABLED=0` 可关闭。每批最多领取 10 台设备各一条提醒。离线、忙碌或中断时按 2、4、8、16、30 秒退避，之后每 30 秒重试。原计划与重试时间分开保存。默认超过 5 分钟未送达记为失效，发生过播报错误则保留失败结果。周期提醒跳到下一次。重启或领取超时会释放未完成任务，旧回执不能覆盖新一轮状态。

设备必须在线、启用定时提醒且有可用的外部语音服务。Flecket 优先复用空闲会话。MOSS Live 或关闭自动回复时使用独立的临时播报连接，不上传麦克风和摄像头数据。收到设备播完回执才标记成功。

开启「见面主动招呼」后，Flecket 和 MOSS Live 在会话空闲、有近期人脸画面且距最近对话超过 30 分钟时，可按设备提示词发起一句问候；同一次持续入镜只问候一次。

媒体页面 `/my/media`，API：`GET/POST /api/device-media`、`GET /api/device-media/{id}/file`、`DELETE /api/device-media/{id}`、`POST /api/device-media/control`。均校验当前用户的设备归属。资源按设备隔离，Agent 使用 id 访问，不能传任意本地路径或下载 URL。上传上限 5 MB，音乐保留前 3 分钟，最多 100 个资源；ffmpeg 仅启用受限本地媒体格式。

Flecket 支持通过 Agent 工具管理提醒。MOSS Live 可播报已设置的提醒，使用网页管理计划。旧本地 TTS、场景口播入口 `/api/device_tts`、`/api/scene_playbook/run` 返回 410；直接舵机、表情、PB 播放接口继续可用。

---

## 设备数据（按 `device_id` 隔离）

运行时数据在 `data/{device_id}/`（**不入 Git**），共享配置在 `data/global/`：

| 文件 / 目录 | 说明 |
|-------------|------|
| `data/global/llm_system.txt` | 全局 LLM 人设模板 |
| `tmp/` | LLM `read` / `write` 沙箱目录 |

全局 SQLite：`data/opendesk.db`（用户、设备绑定、`scheduled_tasks`等表）。

## 记忆管理

新库按当前模型建表，已有库须符合[数据库结构要求](device-ownership.md)。旧 `device_memory`、JSON 和文本资料保留原样，不导入，不参与召回。已登记的人脸和声纹仍可用于识别。首次连接为每个未关联的识别档案建立空人物，不按姓名猜测归属。在 `/my/memories` 可把声纹或人脸关联到选定人物。改关联不搬运条目。

设备主人可以管理人物记忆与公共记忆，查看已完成或到期项目，编辑有效期、重要性、内容，标记完成或删除。公开给同一设备所有人的信息才适合放入公共记忆。只有本轮声纹确认后才读取私人资料，单独看到人脸不会把该人的个人记忆当作说话人的背景。仅在开启见面问候和记忆关怀、间隔超过 30 分钟且只识别到一人时，允许根据该人此前的项目或最近关注跟进。每项至多一次，每设备每天至多两次。

| 信息 | 默认有效期 | 到期处理 |
| --- | --- | --- |
| 基本信息、偏好、爱好、经历 | 长期 | 可手动指定期限 |
| 情绪、健康、最近关注 | 1 天、7 天、14 天 | 立即停止召回，按小时清理 |
| 任务、项目 | 30 天、90 天 | 停止召回，保留供主人复核 |

任务记忆不触发提醒，需要提醒时使用 `schedule_task`。遗忘删除新系统中的指定记忆并使旧会话失效，不撤销身份登记，不清理旧资料、备份或上游服务历史。

默认开启自动整理，默认关闭健康与情绪记忆。用户转写仅在进程内短暂保留，最多 20 条、10 分钟。跳过过短、疑似凭证、问题和转述，按说话人积累 5 条、空闲约 35 秒或断开时在后台整理。明确记忆请求会提前触发。默认使用本地规则。可选设置 `DESKBOT_MEMORY_EXTRACTOR=system` 并配置系统文本模型 `llm`，此时会把候选发言和本人的部分已有条目交给所配模型，在启用前请确认数据使用范围。模型失败或等待超过 10 秒后回退到规则。

实时回复使用进程内快照，最多注入 300 字，不等待记忆提取。Flecket 本轮声纹等待上限 80 毫秒，迟到时可在后台补充归属。MOSS Live 通过 `session.update` 更新背景，已经生成的内容可能不受影响。请使用单进程服务。验证可运行以下命令。

```bash
PYTHONPATH=src python -m pytest -q tests/test_file_memory.py
PYTHONPATH=src python tools/benchmark_memory.py
python tools/run_file_memory_browser.py
```

浏览器测试需要 Node、Playwright 和 Chrome，使用临时数据与本地端口。可选联调脚本 `tools/verify_file_memory_agent.py` 需要已配置的 Flecket、ASR、声纹服务和六段 16 kHz 单声道合成语音，使用独立测试设备，模拟 ROM 回执。

---

## 配置

- **`.env`**：`FLECKET_API_KEY` / `MOSS_API_KEY`，以及 Web 会话配置。
- **`config.yaml`**：`conversation.flecket` 配置默认地址和 Agent 清单；设备保存的地址优先。音频和 PB 设置用于媒体传输。
- **设备配置**：`conversation_provider` / `conversation_param` 保存外部服务选择和连接参数，API 不回显密钥。
- 主服务启动不再下载 Silero VAD 模型，也不依赖进程内 ONNX Runtime。

架构概要：[架构说明](ARCHITECTURE.md)。

---

## 联调

在 `service/` 下运行启动发现与设备帧格式回归：

```bash
.venv/bin/python -m pytest -q tests/test_device_bootstrap.py tests/test_media_wire.py tests/test_pb_wire_format.py
```

真机测试、脚本适用范围见[联调工具](../tools/README.md)。

## 感知服务管理

`/perception-services` 与 `/api/perception-services` 为开发者入口，仅允许人脸 `insightface-engine` 和声纹 `wespeaker-resnet34`。`POST /api/perception-services/{name}/{operation}` 支持 install/start/stop/restart/auto-start；后者参数为布尔型 enabled。原 `/api/services` 和本地语音编排继续停用。

两个独立进程由应用启动时的限定管理器拉起并监控，自动启动选择保存在 `data/services/state.json`，应用退出时先关闭实时会话再停止感知进程。使用 run.sh 启动会按需准备设置为自动启动的引擎；也可在感知服务页面手动安装。健康检查要求 model_ready，且人脸 embedding_ready 为真；进程启动或端口可访问不代表模型就绪。

Realtime 摄像头分支同时启动限频人脸分析，保留即时网页预览；Flecket/MOSS 上传 PCM 同时交给有界声纹采样器。识别快照供人物注册使用；Flecket 每轮通过有时效的系统事件获得识别结果，也可用识别工具查询，注册工具负责登记新人物。识别姓名不写入永久人设，不替换上游 VAD、ASR、LLM 或 TTS。
