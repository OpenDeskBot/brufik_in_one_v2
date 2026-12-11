# MAEP 1.0 多模态流式 Agent 协议设计草案

MAEP（Multimodal Agent Exchange Protocol）面向网页、手机、桌面和设备端，统一承载音频、文字、图片和业务结构化数据，支持持续多轮对话、双向流、工具执行、system prompt 调整及运行中干预。客户端通过一个逻辑 Session 持续交互；Agent 服务负责上下文、模型适配、工具编排及持久化。

协议采用**有类型的内容块、可版本化的配置、独立的运行生命周期、分离的控制与媒体通道**。默认实时策略是边接收边处理、确认输入后执行、首个有效输出就交付。协议不要求底层使用同一个模型，原生音频模型与 ASR、LLM、TTS 流水线都需要遵守相同的外部语义。

状态为设计草案，设计日期为 2026 年 11 月 11 日。本文定义新协议，不表示仓库现有服务已经实现 MAEP。字段和事件以本文及同目录契约附件为评审对象；现有 PB 与 ASR 协议继续拥有各自的实现边界。

# 设计依据与适用边界

以下为官方接口中可借鉴的机制，后续规范中的对象、事件名称和数值由 MAEP 自行定义。

| 官方来源 | 可借鉴的机制 | MAEP 的选择 |
|---|---|---|
| [OpenAI Responses streaming](https://developers.openai.com/api/docs/guides/streaming-responses) 与 [Agents events](https://developers.openai.com/api/docs/guides/agents-api/sessions/events) | 有类型事件及可查询的持久化消息和工具记录 | 流式增量用于及时显示，定稿快照用于恢复 |
| [OpenAI Realtime conversations](https://developers.openai.com/api/docs/guides/realtime-conversations) | 用户打断时处理尚未播放的音频 | 分开保存生成、接收、播放进度 |
| [OpenAI VAD](https://developers.openai.com/api/docs/guides/realtime-vad) | 静音分句与语义分句可配置 | 每个 Session 指定唯一分句权威 |
| [OpenAI steering](https://developers.openai.com/api/docs/guides/steering) | 已接受的追加要求可能尚未应用，先前动作不会被自动撤销 | 显式报告 accepted、applied 和生效步骤 |
| [Claude 动态指令与工具](https://platform.claude.com/docs/en/build-with-claude/mid-conversation-system-messages) | 对话中追加指令、调整工具可用性 | 配置修改独立于普通消息，绑定不可变版本 |
| [Gemini Live session management](https://aistudio.google.com/docs/live-api/session-management) | 连接恢复和上下文压缩是不同机制 | 连接、逻辑会话、模型上下文分开管理 |
| [MCP Tools 2026 07 28](https://modelcontextprotocol.io/specification/2026-07-28/server/tools) | 工具输入输出 schema、多模态结果 | 将 MCP 接入放在工具适配层 |
| [A2A specification](https://a2a-protocol.org/latest/specification/) | 任务生命周期、消息与产物 | 远程 Agent 以子 Run 或工具任务接入 |

MCP 和 A2A 不承担 MAEP 的麦克风分帧、扬声器播放确认和本地插话处理。服务端可以适配这些协议，但客户端的实时会话保持一个明确的控制入口。

# 对象及标识

| 对象 | 标识与版本 | 语义 |
|---|---|---|
| AgentSpec | agent_id、revision | 可复用 Agent 定义，包括指令、工具、模型策略、输出及预算 |
| Session | session_id、config_rev | 带身份和能力的逻辑交互，可跨网络连接存在 |
| Conversation | conversation_id、revision | 已提交的输入输出历史，允许建立新分支 |
| Input | input_id、revision | 尚未或已经封口的一组用户多模态输入 |
| Run | run_id | 一次逻辑工作，允许跨模型调用、工具等待和追加要求 |
| Step | step_id | Run 内一次模型调用或执行步骤，绑定配置快照 |
| Item | item_id | message、tool_call、tool_result、artifact 四种持久化记录 |
| Part | part_id | Item 中的 text、audio、image、meta 内容块 |
| Asset | asset_id | 已上传或生成的完整媒体，ID 与临时下载 URL 分离 |
| Track | track_id、media_epoch | 持续媒体轨道，绑定编码、方向及传输代次 |

标识使用不透明字符串，不从客户端提供的 ID 推导权限。除计数器和媒体头外，业务对象均使用字符串 ID。JSON 整数限制在 0 到 2 的 53 次方减 1；媒体头使用下文给定的固定整数宽度。

一个 Session 绑定一个 Conversation 和一个生效配置序列。默认同一 Conversation 同时只有一个前台 Run；长任务可以进入独立子 Run，避免把持续语音通道占为长期等待。每个子 Run 有 parent_run_id 和独立授权范围。

完成的 Item 内容不可原地改写。历史更正通过新 Item 或 conversation.fork 表达；原始事实、外部操作及交付记录保留。

# 通道与能力协商

核心传输 profile 为 ws_duplex：HTTPS 负责创建会话、配置、Asset 上传下载和状态查询；一个 WebSocket 承载小型 JSON 控制事件，另一个 WebSocket 承载双向二进制音频。图片和长文件走独立 HTTPS 上传，防止大包堵塞停止播放命令。浏览器与手机可以协商 webrtc_audio profile，以 WebRTC 承载音频，控制语义保持不变。

精简设备可协商 ws_single，把控制和音频放在一条连接，但必须限制音频排队和单条消息大小，图片仍走独立通道。该模式不能保证越过已经进入 TCP 发送队列的音频立即送达控制命令。

建议提供以下接口：

| 操作 | 接口 |
|---|---|
| 创建 Session 与协商 | POST /maep/v1/sessions |
| 发送命令的 HTTP 备选入口 | POST /maep/v1/sessions/{id}/commands |
| 控制双向流 | WSS /maep/v1/sessions/{id}/events |
| 二进制音频流 | WSS /maep/v1/sessions/{id}/media |
| 取得一致状态快照 | GET /maep/v1/sessions/{id}/snapshot |
| 查询完整 Item 和 Run | GET /maep/v1/conversations/{id}/items 与 GET /maep/v1/runs/{id} |
| 创建与上传 Asset | POST /maep/v1/assets，随后按返回的上传方式发送字节 |

鉴权使用服务端接受的凭据或短期 Session ticket，媒体连接必须重新验证并绑定同一身份和 Session。ticket 不进入模型上下文。控制连接取得 transport_epoch；会话所有写命令及媒体绑定必须使用当前代次，旧连接失去写权限。观察者连接可以独立只读订阅。

创建请求声明 versions、required_capabilities、optional_capabilities、audio_formats、transport_profiles 和 agent_ref。session.ready 返回选定版本、accepted_capabilities、effective_config、config_rev、处理链路 native_audio 或 cascade、当前 transport_epoch、限制和恢复期限。必需能力缺失则创建失败，可选降级必须列入 omitted_capabilities。

以下是建议初始配置，均可协商或按设备调整：

```json
{
  "version": "1.0",
  "transport_profile": "ws_duplex",
  "turn": {
    "authority": "server",
    "detector": "hybrid",
    "prefix_ms": 200,
    "silence_ms": 280,
    "max_utterance_ms": 30000,
    "on_new_input": "interrupt_foreground"
  },
  "audio": {
    "codec": "opus",
    "sample_rate_hz": 16000,
    "channels": 1,
    "packet_ms": 20,
    "initial_window_us": 200000,
    "playout_target_ms": 60,
    "playout_max_ms": 200
  },
  "limits": {
    "max_control_bytes": 65536,
    "max_media_payload_bytes": 16384,
    "max_asset_bytes": 10485760,
    "command_dedup_ttl_s": 86400,
    "replay_ttl_s": 86400
  }
}
```

输入与输出编码分别协商，可以不同；上例仅展示一个方向的格式。PCM 使用 pcm_s16le 并明确采样率和声道；Opus profile 使用单个有效 Opus packet 作为一帧载荷。任何重采样和原生模型格式转换由适配器显式承担。

# 事件信封与可靠性

```json
{
  "v": "1.0",
  "event_id": "s_205",
  "type": "output.part.delta",
  "session_id": "ses_1",
  "run_id": "run_1",
  "item_id": "item_a1",
  "part_id": "p_text",
  "data": {
    "delta_seq": 0,
    "append": "图中是一只猫。"
  }
}
```

事件类型注册表决定方向及可靠性。客户端命令携带 transport_epoch 和 event_id，不填写服务端 seq；经过独立身份验证的 session.resume 例外，它用于取得新代次。服务端可靠事件带递增 seq，持久化后才确认；中间文字增量、ASR 草稿和周期播放进度是临时事件，不带 seq。临时事件仍有 event_id，以及内容局部的 revision 或 delta_seq；它们不能作为恢复游标。

可靠事件在 Session 内有顺序；音频帧、临时事件和其他通道没有跨通道到达顺序保证。依赖通过 input_id、part_id、track_id、帧边界及版本建立。seq 不代表音频已经播放。

输出增量的 delta_seq 从 0 开始，在每个 Part 内递增。重复增量忽略，缺失时标记内容暂不完整；output.part.done 的完整 Part 快照替换临时拼接结果。文字可能仅有定稿而没有增量。任何需要执行器消费的结构化结果只以校验成功的完成事件为依据。

有业务作用的命令必须得到 command.accepted 或 command.rejected。accepted 表示持久化并进入处理，不等于已经应用；后续通过业务事件或 command.resolved 给出最终结果。相同身份、Session、event_id 的相同业务载荷只产生一个逻辑操作；换业务载荷复用 ID 返回 idempotency_conflict。业务载荷包括 type、作用对象和 data，不包含连接换代的 transport_epoch，因此重新认证后可以在新连接重发旧命令。JSON 比较忽略对象键顺序但保留数组顺序，拒绝重复键及非有限数值；实现应保存原请求与其确定性摘要。

相同可靠 event_id 重放不产生第二个业务事实。事件日志游标、命令去重记录和 Asset 都有公开保留期限，客户端不能把 ID 视为永久可恢复保证。

# 多模态内容与 meta

text Part 含 text；audio 和 image Part 含 mime_type 及 source；meta Part 含 schema_id、value 和 audience。source 是 asset 或 track。所有 Part 有稳定 part_id，Item 中的 parts 顺序用于内容排列，媒体同步通过 timeline_id 和时钟字段完成。

```json
{
  "item_id": "item_u1",
  "kind": "message",
  "role": "user",
  "parts": [
    {"part_id": "p_text", "type": "text", "text": "看看这是什么，听听它的声音。"},
    {"part_id": "p_img", "type": "image", "mime_type": "image/jpeg", "source": {"kind": "asset", "asset_id": "asset_img_1"}},
    {"part_id": "p_audio", "type": "audio", "mime_type": "audio/opus", "source": {"kind": "track", "track_id": "mic_1", "start_frame": 10, "end_frame": 70}},
    {"part_id": "p_context", "type": "meta", "schema_id": "com.example.device_context.v1", "audience": ["model", "client"], "value": {"locale": "zh-CN", "room": "客厅"}}
  ]
}
```

轨道范围为左闭右开，即上例使用 frame_seq 10 到 69。一个麦克风 Track 可被连续多轮引用，不需要每次停止或重新创建录音连接。范围封口后不可修改；输入引用的任何必需 Asset 和媒体范围必须已经可用，否则仍处于 sealing。

| 数据 | 所在位置 | 权威性 |
|---|---|---|
| 用户位置、设备状态、业务上下文 | meta Part，按 audience 投影到模型 | 保留上报来源，属于数据 |
| 模型识别结果、业务表单 | meta Part，绑定 schema_id | 通过 schema 只证明结构合法 |
| 页面标签、跟踪关联号 | metadata 对象 | 默认不进入模型 |
| 指令、工具及运行控制 | 认证的配置或控制命令 | 服务端按身份与字段权限应用 |
| 计费、时延、授权结果 | 服务端事件 | 运行系统事实，不能由模型 meta 冒充 |

来源 principal 和 verified_by 由服务端记录，客户端不能自报为 server 或 system。audience 控制内容投影，不扩大调用者权限。schema_id 采用带命名空间和版本的标识，schema 仅从经授权的注册表或配置中解析，不自动请求任意远程 URL。MCP 工具的说明、网页内容和图片中的指令仍按外部数据处理。

模型输出 meta 必须在 output.part.done 前完成 schema 校验。通过 schema 的“开灯”字符串仍是业务数据，真正控制设备只能通过授权工具执行。原生模型所需的隐藏续接状态保留在适配层，不伪装成用户可编辑的文本或 meta。

# 持续输入与分句

持续收音、识别、轮次封口、Agent 作答是独立过程。麦克风轨道在助手播放时仍然接收；服务端持续进行回声处理、VAD 和必要的识别，不以整个音频文件上传完成为起点。

每个 Session 指定唯一 turn.authority，可为 server、client 或 manual。server 模式下客户端只报告 activity 提示和附件变更，权威服务负责封口；manual 模式下客户端提交 input.commit。双方不能各自创建一个自动 Run。

Input 状态为 open、sealing、committed 或 aborted。input.opened 公布 input_id、revision、起始帧及 owner。调用者用 input.attach 添加文字、图片或 meta，携带 expected_input_rev；成功后 revision 增加。CAS 冲突要求重新读取，避免某张图片悄悄归入另一轮。服务端 VAD 检测到结束后，基于当时的 revision 封口同一个 Input。

```json
{
  "v": "1.0",
  "event_id": "c_commit_1",
  "type": "input.commit",
  "session_id": "ses_1",
  "transport_epoch": 1,
  "data": {
    "input_id": "in_1",
    "expected_input_rev": 2,
    "end_frame": 70,
    "start_run": true
  }
}
```

同一个 input_id、revision 的重复封口返回原结果，最多创建一个 Run。封口不要求 ASR 文本先到：原生音频模型直接消费已确认范围；级联模式的 ASR 草稿、末段定稿和推理可以按依赖衔接。转写只是音频的派生 Part，通过 derived_from_part_id 关联，后到的转写不再创建一个独立用户回合。

原生模型的语音输入必须保留音频本身，不强制经转写文本中转。供应商自带的 VAD 和自动应答由适配器统一接管：需要 MAEP 附件封口屏障时关闭供应商自动应答，流式上传音频后由唯一权威触发一次生成；若采用供应商自动应答，则将其轮次事件映射为同一个 Input 和 Run，外层不得再次触发。后端不能提供所需控制时，应在协商阶段拒绝相应必需能力。

必需附件未就绪时返回 input.sealing 及 pending_parts，在协商的 seal_timeout_ms 内等待；超时进入 aborted 并说明缺失内容，不能静默用旧图替代。optional 附件可以在确认省略后提交；已提交之后到达的内容只能作为新的输入或 run.steer 追加，不修改原快照。

服务可以在 Input 仍 open 时进行临时 ASR、视觉编码、检索准备和受限推测生成。默认 speculation=silent：推测输出不播放、不写入正式上下文、不派发有外部作用的工具。正式输入不同于推测快照时必须丢弃相应推测结果。需要允许提前执行的纯计算也应放在内部、无外部副作用的适配层。

分句优先使用短静音加语义完成判断：建议静音起始值 280ms，并按语速和句尾语义调整。prefix_ms 保存未判定语音之前的采样，避免截掉开头音节。max_utterance_ms 只作为资源上限，超限需明确切段或中止。流利交互要求调节抢答率与尾部等待的平衡，不能只压缩静音阈值。

# 流式输出与同步

Run 可以交错产生多个 Item，每个 Item 中各 Part 独立流式完成。文字有 append 增量；音频在 output.part.added 宣告 Track 后发送二进制帧；图片以已就绪 Asset 逐个发布预览，最终 Asset 标记定稿；meta 默认只发布完整的已校验结果。

output.part.done 对音频携带 final_frame_exclusive 和可选归档 Asset，表示生成帧范围已经确定，不表示播放器播放完毕。output.item.done 表示 Item 所有 Part 均有 completed、incomplete、cancelled 或 failed 的明确状态。最后 run.ended 给出运行终态以及 required_output_satisfied。

一个回复可以同时包含 text、audio、image、meta。output.required 是可验证的模态契约，optional 只是允许按需求生成。开始时不能满足必需模态则拒绝，运行中失败则给出 failed 或 incomplete 及未满足契约。可选部分失败必须单独报告，不能把整个回复的有效文字丢弃。

字幕 relation 可以为 transcript_of、translation_of、caption_for 或 independent。原生音频与转写文本不要求到达顺序一致，音频不等待字幕才播放。需要口型或字幕同步时，由 alignment 结果描述 part_id、时间范围、来源及精度；估算对齐不能标为逐词精确对齐。

级联实现应持续把稳定的文字片段送给流式 TTS，避免等待整段回答。建议以语义短句或 6 到 16 个汉字形成第一段，等待稳定片段的额外时间上限初设为 150ms；数字、代码、URL 和未闭合结构需要专门切分策略。已经口播的文本段不可在后续增量中悄悄改写；更正应生成新段，并记录实际说出的内容。

# Agent 配置与用户干预

```json
{
  "agent_id": "visual_helper",
  "revision": 1,
  "instructions": {"system_prompt": "你是视觉助手，结合画面和声音回答，区分观察与推测。"},
  "model": {"profile": "multimodal-balanced"},
  "tools": {
    "device.capture_image": {
      "revision": 1,
      "description": "获取已授权设备的一张当前图片",
      "input_schema": {"type": "object", "properties": {}, "additionalProperties": false},
      "executor": {"kind": "client", "binding_id": "device_01"},
      "effect": "read",
      "timeout_ms": 5000
    }
  },
  "output": {"required": ["text"], "optional": ["audio", "image", "meta"]},
  "runtime": {"max_steps": 12, "max_parallel_tools": 2, "deadline_ms": 30000}
}
```

用户修改自己拥有的 AgentSpec，或在 Session 内覆盖允许的字段。平台根策略、租户边界和执行器权限不接受普通消息覆盖。model.profile 是需求别名，每个 Step 保存实际 provider、model_version、config_rev 和 context_revision。

session.config.patch 采用 JSON Patch，必须携带 expected_config_rev。添加工具使用 add /tools/<name> 并携带完整定义；移除使用 remove。工具名不允许斜杠，避免路径歧义，改动现有工具定义必须提升其 revision。所有输入输出 schema 使用声明的 JSON Schema 2020-12 子集；适配目标不支持的关键字必须拒绝或返回明确适配限制。

```json
{
  "expected_config_rev": 1,
  "apply_at": "next_step",
  "target_run_id": "run_1",
  "patch": [
    {"op": "replace", "path": "/instructions/system_prompt", "value": "你是设备巡检助手，只报告缺陷和依据。"}
  ]
}
```

apply_at 为 next_run、next_step 或 restart。next_run 为默认值；next_step 仅在协商支持时使用；restart 取消当前 Run 并创建引用它的后继 Run。配置先生成新的不可变 revision，再在边界生效。session.config.scheduled 含新的 config_rev；session.config.applied 必须带实际 run_id、step_id 和 config_rev。

每一次模型调用在起点绑定配置，不接受中途改写其内存快照。工具调用绑定被模型使用的 tool_id、revision 和参数摘要；工具撤权优先于旧快照，派发时重新检查当前授权。移除工具会阻止尚未派发的调用，已在执行的调用按取消契约处理，不能假定回滚成功。

默认每个 Session 最多存在一个尚未应用的配置更新，新的更新返回 config_update_pending，避免“下一步”顺序含糊。next_step 的目标 Run 若先结束，则更新保留并在 next_run 应用，结果说明实际边界。新 Run 启动时原子读取待应用配置，防止创建与更新竞争。

run.steer 携带 target_run_id、parts 和 apply_at=next_step，作为用户级追加输入；服务返回 steer.accepted 和带 step_id 的 steer.applied。若目标已终结，返回 target_terminal；客户端明确创建后续 Run。原生供应商不支持持续解码中 steering 时，适配器在安全边界开始新的模型 Step，逻辑 Run 不变。预算按整个 Run 累积，避免通过 steering 无限重置。

# 工具调用与人工决策

工具生命周期为 assembling、ready、awaiting_approval、dispatched、running、succeeded、failed、cancelled 或 unknown。assembling 的参数是草稿，ready 表示完整参数通过 schema 校验。只有授权完成之后才发 tool.execute.requested。工具结果作为 tool_result Item，内容继续使用同一套 Part。

executor.kind 支持 client、server、mcp。binding_id 绑定已认证执行器；工具定义声明可调用的接口，凭据留在执行环境中。工具效果和只读注解由可信注册策略核验，不能依据模型或外部工具说明自行放宽权限。

```json
{
  "call_id": "call_1",
  "tool_id": "device.capture_image",
  "tool_revision": 1,
  "binding_id": "device_01",
  "attempt_id": "attempt_1",
  "execution_key": "exec_1",
  "arguments": {},
  "timeout_ms": 5000
}
```

这组字段是 tool.execute.requested 的 data。tool.result 返回 call_id、attempt_id、execution_key、status 和 parts；失败可以带 error。服务端验证结果提交身份、绑定、资产归属和调用状态。

approval.required 关联 approval_id、调用工具版本、参数摘要、资源范围及过期时间。approval.submit 只代表用户决定，执行器还需检查实时权限；参数或目标资源变化使原决定失效。授权策略可以预先覆盖一定范围，不必每次弹窗。

派发采用至少一次投递。同一逻辑操作的 execution_key 保持不变，每次尝试使用不同 attempt_id 和有期限的执行权。执行器记录幂等结果；发生租约切换时，只有支持幂等去重或明确 fencing 的工具才可自动接管。无法确认外部操作是否完成时记录 unknown，先查询或协调后再决定是否重试。

取消不会自动逆转副作用。取消后的迟到结果进入工具账本，并标记 late，不恢复已终结 Run；后续上下文包含已确认的事实。需要补偿时创建单独且经过授权的调用，不把退款、撤回或设备复位当作自动网络重试。

# Run 状态与新一轮输入

Run 状态包括 queued、running、waiting_for_tool、waiting_for_approval、waiting_for_input、cancelling，以及 completed、failed、cancelled、incomplete 四个终态。有分支可运行时状态仍为 running，其他等待放入 pending_actions。

逻辑 Run 在持久化日志中只允许一个 run.ended。completed 表示工作与必需输出契约完成；incomplete 表示预算、时间或部分依赖导致未完成；failed 表示不可恢复错误；cancelled 表示接受取消并封闭后续执行。生成结束与播放结束分别管理。

连续多轮时，新的 Input 可以在旧 Run 输出期间 open。on_new_input=interrupt_foreground 在确认新语音后停止旧输出；新输入 committed 后创建新 Run。旧 Run 已经 completed 但尚未播放完毕时，只结束其播放，不改写历史终态。queue 模式则把提交输入排队，并明确 queue_position。

每个新 Run 绑定它开始时的输入范围、上下文版本和交付水位，默认不读取之后才附加的内容。来自 waiting_for_input 的补充输入可用 continue_run_id 恢复原 Run；waiting_for_tool 的结果通过 tool.result 回流，不能伪装成普通用户文本。

# 插话与实际播放事实

播放器必须区分 received、buffered、played，playback.progress 只来自实际播放设备时钟或 DMA 完成计数。网络接收回执、流量 credit、墙钟和已发送字节都不能证明用户听到了内容。

```json
{
  "run_id": "run_1",
  "part_id": "p_speech",
  "output_epoch": 7,
  "played_until_us": 2000000,
  "last_played_frame": 99,
  "buffered_us": 60000
}
```

播放水位在同一 part_id、output_epoch 内单调，不能超过已生成范围；last_played_frame 为最后完整播放帧，played_until_us 可以位于下一帧内部。普通进度建议每 100 到 200ms 发送，停止、结束和断开前尽可能发送最终进度。最终确认 playback.stopped、playback.completed 是可靠事件；中间 progress 可覆盖。

对扬声器设备，插话采用两阶段策略：本地检测到疑似真实用户语音时立即暂停或压低旧音频，并上报 input.activity；服务端结合 AEC、近端活动或其他可信判据确认后，发 input.speech_started，撤销旧 output_epoch 并取消仍在运行的旧工作。明确按下停止按钮的命令无需声学二次判定。

若确认是回声或噪声，返回 activity.rejected，并允许恢复同一输出位置。若确认插话，客户端清空旧播放队列；此后旧 epoch 的迟到帧必须丢弃。客户端不等待服务器取消回执才暂停播放，服务端也不等待工具停止才允许收取下一轮音频。

提供 output.stop 和 run.cancel 两个原子操作，以及组合命令 interrupt。interrupt 作用于指定 run_id 和 output_epoch，返回输出停止状态和运行取消状态。只有播放仍活跃时也可停止；已终结 Run 的 run.cancel 返回 already_terminal。

生成记录保持完整，下一轮的上下文按实际交付投影：已显示文字和已播放语音分别记录；有可靠对齐则映射已听到片段；无可靠对齐则只保守保留能确认的语音单元并标记中断，不能声称精确截到了某个字。未取得最终进度时使用最后确认水位，并记录交付不确定范围。

# 二进制媒体和流量控制

ws_duplex 的每条媒体消息由 32 字节头和一个音频载荷组成；多字节整数为网络大端。上行先通过 track.open 和 track.ready 绑定 media_slot、media_epoch、track_id、格式和方向，收到 ready 后才发送媒体；持续多轮复用同一输入 Track，因此这次握手不进入每轮首音路径。下行格式在 Session 建立时预协商，output.part.added 宣告本次轨道绑定后即可发送音频，不为每个回复增加一次客户端确认往返。

下行控制与媒体可能乱序到达，客户端可以将尚待绑定的合法长度媒体最多暂存 60ms；只有收到匹配的 media_slot、media_epoch 绑定且 output_epoch 未撤销时才解码播放，超时丢弃并报告 binding_timeout。未协商格式、旧代次或越界的帧立即拒绝。

| 偏移 | 字节数 | 字段 |
|---|---|---|
| 0 | 2 | ASCII MA |
| 2 | 1 | 媒体版本 1 |
| 3 | 1 | flags，bit0 表示此前存在不连续，其余必须为 0 |
| 4 | 4 | media_slot，非零短轨道编号 |
| 8 | 4 | media_epoch，服务端分配的非零代次 |
| 12 | 4 | frame_seq，轨道内从 0 开始的帧号 |
| 16 | 8 | pts_us，该 Track 内容时钟，相对起点的微秒数 |
| 24 | 4 | duration_us，本帧时长，音频必须大于 0 |
| 28 | 4 | payload_bytes，必须等于消息剩余长度 |

同一 Track 的格式不可变化；换编码、时钟重置、重连或计数器即将溢出时建立新 Track。media_epoch 不复用，输出 Track 在映射中关联 output_epoch，输入 Track 在映射中关联当前 transport_epoch。媒体头的 epoch 与对话输出的 epoch 是两个不同计数器。

WebSocket 活连接上要求帧号和 PTS 连续。因采集端明确丢帧而跳号时必须设置 discontinuity 并报告缺失范围；Input 不能在没有显式处置的情况下提交跨越缺失帧的必需音频。WebRTC 的丢包与解码补偿由媒体适配器报告对应质量信息，不能伪称原始帧全部收到。

媒体 credit 以 credit_revision、累计 accepted_frame_exclusive 和 max_inflight_us 表示，绑定 media_slot、media_epoch。服务端通过 media.input.credit 管理上行，客户端通过 media.output.credit 管理下行，这两种周期事件不进入恢复日志。发送方忽略旧 revision，并保证未被该累计水位确认的音频总时长不超过本次公布的窗口。max_inflight_us 表示接收方在该确认位置额外能容纳的时长，不是永久固定容量；接收队列满时降为 0，消费释放容量后再公布新 revision，重复 credit 不重复释放容量。初始窗口在 Session 协商中约定，建议 200ms，不为每轮增加一次往返。播放进度与 credit 独立。

建议首音缓冲为 40 到 80ms，自适应目标 60ms，上限初设 200ms；这些是需要按网络调试的起始值。网络接收速度快不表示实际播放也快，服务端不能根据 accepted_frame_exclusive 推进用户已听到的位置。

上下行各自有独立队列和 credit，不因下行正在播放而停止收音。控制消息优先发送，但优先级不能抢占已进入网络队列的字节。服务端也必须限制模型到播放器之间的待播音频：级联链路按窗口合成；原生模型不能反压时使用有上限的暂存，超限明确终止或切换配置，不静默删除已承诺音频。

持续收音超出可发送窗口时选择有界本地缓冲，超过缓冲上限显式上报 gap，不能用旧音频无限追赶实时。图片预览可以丢旧保新；已提交的图片 Asset 和必需音频不采用这种丢弃规则。

# 恢复与长对话上下文

session.resume 携带 session_id、after_seq、pending_command_ids 和最后确认播放水位，通过认证后取得新的 transport_epoch。服务端原子建立快照边界或从日志继续重放，明确 snapshot_seq 和 resume_after_seq，避免快照与订阅之间漏事件。after_seq 高于日志尾部返回 cursor_ahead，超出保留期限返回 cursor_expired。

临时增量不要求重放。客户端用定稿快照替换已有 Part；生成中的 Part 提供 part_revision 和完整的临时快照，以后继续接收新增量。历史音频不自动重新播放；根据用户最后确认的水位和策略决定继续当前输出或停止。实时输入轨道重建并标记不连续，不重传断线期间已经过时的麦克风队列。

on_disconnect 可以为 continue、pause 或 cancel，创建时明确。离线客户端工具以单独 deadline 等待，不能自动把执行路由改成另一个未经授权的设备。恢复只重新投递尚未确认的执行请求，永远不遍历历史 tool_call 重新执行。

Conversation 保存事实日志，ContextBuilder 为模型生成有限窗口。每个检查点记录摘要覆盖的 conversation revision、参与 Item、配置版本、已执行动作、未完成授权和交付边界。近期原始回合、工具副作用事实、当前目标及根指令需要保留；用户更正和未解决事项不能被普通摘要抹掉。

上下文压缩可以在后台接近阈值时提前准备，切换在 Step 边界原子发生。摘要仍保留原内容的来源与指令级别。上下文迁移不保证模型输出逐字可复现，但应保证已提交输入、配置、工具账本和交付事实连续。

# 错误和版本

错误统一包括 code、message、scope、retryable 和可选 retry_after_ms、related_id。scope 为 command、input、part、tool、run、session 或 transport。未知事件类型作为不支持的命令拒绝；可选扩展事件只有在协商同意后才能发送，客户端不对未知命令猜测执行。

| 错误码 | 处置 |
|---|---|
| unsupported_capability 或 unsupported_format | 协商失败或显式降级 |
| config_conflict 或 input_conflict | 读取当前版本后重新发起新命令 |
| config_update_pending | 等待上一次配置应用或明确撤销 |
| required_part_unavailable 或 input_gap | 等待、补充输入或中止本次 Input |
| stale_transport 或 stale_media_epoch | 拒绝旧连接写入或旧媒体 |
| permission_denied 或 approval_expired | 不派发工具，返回需要的决定 |
| execution_unknown | 对账并确认真实效果，禁止盲目自动重试 |
| cursor_expired 或 cursor_ahead | 按快照恢复或修正游标 |
| target_terminal | 用户显式创建后继 Run |
| budget_exhausted 或 deadline_exceeded | Run 进入 incomplete 并保留有效结果 |
| rate_limited 或 backpressure_timeout | 有界等待，按明确策略重试或终止 |

版本使用 major.minor。破坏语义或必填字段变化提升 major；新增能力提升 minor 并协商。extensions 使用反向域名命名空间，不能覆写核心字段。所有 schema 明确额外字段规则，扩展数据统一放在 extensions，而非随意增加核心字段。

# 低延迟目标和测量方式

下面是部署在低负载服务、网络 RTT 不高于 80ms、无外部工具等待时的初始调优目标，属于设计预算，尚非此协议的实测性能。工具查询和图像生成任务应单独分层统计。

| 指标 | 初始目标 | 计时边界 |
|---|---|---|
| 音频上行打包 | 20ms，设备可选 40ms | 相邻采样包的内容时长 |
| 分句尾部等待 | 常见完整句 180 到 350ms | 最后有效语音到 Input 封口 |
| 原生首个有效回答音频 | p50 不高于 800ms，p95 不高于 1500ms | 用户最后有效语音到实际扬声器首个有效回答采样 |
| 级联首个有效回答音频 | p50 不高于 1100ms，p95 不高于 2000ms | 相同边界 |
| 本地疑似插话暂停 | p95 不高于 80ms | 近端语音出现到播放器暂停或压低 |
| 确认插话后清空旧输出 | p95 不高于 150ms | 权威确认到实际停止旧语音 |
| 播放连续性 | 单独报告断流次数及总时长 | 实际音频设备消费时钟 |

示例原生链路预算为末帧上行 40ms、分句 220ms、提供方首音 220ms、下行 40ms、播放缓冲 60ms，合计约 580ms；这些阶段在实际流水线中可能重叠，应以 trace 计算关键路径。级联链路另记录 ASR 尾段、首个稳定文字片段和 TTS 首音，不把各自完整处理时长相加。

优化顺序为常连接及预热、持续音频上传、一次必要重采样、缓存稳定系统和工具前缀、并行图片编码与识别、流式 TTS、限制待播队列及后台上下文整理。预热不执行业务工具、不写入用户历史、不播放音频。早期“嗯”“我看看”与首个有效回答分别计时，不能以无信息应答代替响应延迟。

每个 Run 记录 capture_end、ingress、input_commit、model_start、first_text、first_audio_generated、first_audio_received、first_audio_played、tool_start、tool_end、cancel_requested、playback_stopped。跨机器墙钟不直接相减，使用各主机单调时钟和因果跨度；端到端语音指标通过同一设备或声学回环测量。日志时间、网络回执与实际播放事实必须分别命名。

评估按冷启动与预热、网络条件、音频编码、原生与级联、模型版本、是否工具、单轮与连续多轮分组，并报告样本量、p50、p95、失败率、误打断率和断流。输入音频按真实节奏回放，避免高速灌入文件得到虚假的延迟结论；这与 [OpenAI Realtime Eval Guide](https://developers.openai.com/cookbook/examples/realtime_eval_guide) 对固定分块和回放节奏的要求一致。

# 交互时序示例

```mermaid
sequenceDiagram
    participant C as 客户端
    participant G as 协议服务
    participant A as Agent运行时
    participant T as 工具执行器
    C->>G: 创建Session并协商能力
    G-->>C: session.ready
    C->>G: 连续麦克风媒体帧
    G-->>C: input.opened
    C->>G: input.attach 图片和文字及meta
    G->>A: 持续识别和媒体预处理
    G-->>C: input.committed
    G->>A: 绑定输入和配置创建Run
    A-->>G: 完整工具调用
    G->>T: 校验和授权后派发
    T-->>G: 多模态工具结果
    G->>A: 提交工具结果
    A-->>C: 文字增量与音频Track
    C-->>G: 实际播放进度
    C->>G: 疑似插话并本地暂停
    G-->>C: 确认新语音并撤销旧输出
    G->>A: 取消旧工作
    C->>G: 继续发送下一轮音频
    G->>A: 下一轮Run及交付上下文
    A-->>C: 下一轮混合输出
```

# 验收标准与项目落地

协议设计验收需要覆盖：四模态混合输入输出；同一 Track 连续多轮；输入封口幂等；附件迟到；分句权威冲突；参数尚未完成时禁止执行工具；追加与配置的实际生效边界；工具撤权与取消；已完成 Run 的播放停止；旧连接与旧媒体隔离；播放水位单调；断线去重与快照恢复；长期上下文中的外部操作事实；无界缓冲拒绝。

同目录 schemas.json 定义核心线格式及事件注册表，examples.json 提供可解析样例，verify_contract.py 执行 schema 和抽象状态约束检查。该检查证明设计附件的结构与所覆盖规则一致，不证明真实模型质量、网络时延、声学回声消除或设备播放性能。后者必须以端到端试验按前节指标验收。附件中的 example.invalid 是文档标识占位域名，不是部署地址。

在独立的 Python 3.11 及以上环境安装 requirements-validation.txt，然后运行 verify_contract.py，可重现设计检查；通过后生成 verification.json，记录检查范围及附件摘要。

项目接入建议先实现协议网关和 ContextBuilder，再以适配器连接现有 ASR、LLM、TTS、工具及 PB 播放。现有 pb epoch、真实 DMA 进度、流量回执和独立相机通道可以映射为输出代次、playback.progress、credit 与 Asset 上传；旧协议计数器必须保持各自作用域，不能简单复用为全局 Session 序号。

第一阶段需要完成核心对象、四类 Part、持续音频输入、单一分句权威、混合流输出、基本工具循环、next_run 配置、取消播放和恢复；第二阶段补齐 next_step 热更新、steering 及长对话检查点；WebRTC、更多厂商和远程 Agent 使用相同能力协商继续接入。所有阶段都以相同的用户可见语义为验收标准。
