# ROM 与服务端通信协议

本文描述当前 ROM 与主服务的实际通信契约，更新于 2026-12-13。启动发现为 **schema 2**，播放协议为 **PB v2**，紧凑媒体头版本为 **1**；这三个版本属于不同层。PB 是项目自定义的播放消息格式。

本文不定义主服务到 ASR、TTS 或外部 Agent 的协议；这些服务由主服务适配，ROM 不直接连接。

## 1. 云服务器配置与启动发现

在配网页、串口配置和编译期默认值中，可以填写 HTTP/HTTPS 服务器地址或完整的启动接口地址，例如：

```text
https://example.com/robot/bootstrap
http://192.168.1.10:9000
```

编译期默认项为 `DESKBOT_BOOTSTRAP_URL`。输入地址上限 511 个 ASCII 字符，主机为域名或 IPv4、长度小于 64。不接受 WS/WSS、用户凭证、查询参数、fragment、空白、反斜线或 `..`。路径为空或为 `/` 时使用 `/api/device/bootstrap`，其他路径（包括末尾的 `/`）原样使用。

ROM 在独立 bootstrap 任务中直接请求该地址，仅追加设备参数：

```http
GET /robot/bootstrap?device_id=brfk_aabbccddeeff
```

服务端内置启动接口是 `GET /api/device/bootstrap`，自定义公网路径由反向代理映射到它。设备参数只接受 `device_id`。省略设备 ID 时返回通用配置和默认表情包；ROM 自动附带 `device_id` 以获取分配给该设备的资源。返回 `code/message/data`：

```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "schema": 2,
    "device_id": "brfk_aabbccddeeff",
    "realtime": {
      "protocol": "deskbot.pb.v2.auth2",
      "url": "wss://voice.example.com:9443/media/audio?region=cn"
    },
    "camera": {
      "enabled": true,
      "url": "wss://camera.example.com:9444/media/jpeg"
    },
    "face_pack": {
      "format": "deskbot-face-v1",
      "version": "0123456789abcdef",
      "url": "https://cdn.example.com/faces/0123456789abcdef",
      "size": 62865,
      "sha256": "64 个小写十六进制字符"
    }
  }
}
```

地址解析规则：

- 主连接和相机各使用返回的独立 WS/WSS 地址，允许不同主机、端口、路径和查询参数。
- 资源使用返回的 HTTP/HTTPS 地址。ROM 不从主连接地址推算资源或相机地址。
- 也支持根相对地址，例如 `/robot/audio`。它基于**启动接口的 origin**：`https://example.com/custom/bootstrap` 下的 `/robot/audio` 解析成 `wss://example.com/robot/audio`，不会补 `/custom`。
- 相对地址不支持 `audio`、`../audio` 或 `//other-host/audio`。服务端下发地址不得包含 ROM 专用的 `device_id` 参数；服务端配置同时禁止预置 `version` 参数。
- 媒体 URL 保留既有查询参数，ROM 再追加 `device_id` 和 `version`；资源 URL 原样请求。
- HTTPS 启动接口禁止下发明文 WS/HTTP 目标；HTTP 启动接口可以升级到 WSS/HTTPS。HTTPS 和 WSS 的 TLS 使用 SDK CA 证书包，不使用跳过证书验证的连接。
- 不根据请求的 `Host`、`X-Forwarded-Host` 等头生成公开地址。

服务端在 `config.yaml` 配置对外地址：

```yaml
server:
  ws_path: /asr_chat
  device_bootstrap:
    realtime_url: wss://voice.example.com:9443/media/audio?region=cn
    camera_url: wss://camera.example.com:9444/media/jpeg
    camera_enabled: true
    face_pack_base_url: https://cdn.example.com/faces
```

`face_pack_base_url` 后由服务器追加 `/<version>`；资源基址不接受查询参数。以上配置用于**公布地址**，不会创建 CDN、代理转发或任意路径路由；这些目标必须已能访问对应服务。省略 `realtime_url` 时使用 `server.ws_path`；其余默认值是 `/camera_uplink`、启用相机、`/api/device/face-pack`。全部支持根相对配置。

**生效与失败处理：** ROM 每次启动获取发现结果，成功后本次运行使用该快照；当前没有运行中定时刷新或热切换连接。修改服务端地址后，设备下次启动获取新值，无需重新编译 ROM。启动接口不可达或配置不兼容时，ROM 每 10 秒重新尝试，禁止建立媒体连接，不回退猜测的固定路径。明确的错误配置也不会放行。资源下载或校验失败则保留旧包／内置包，并允许已验证的媒体连接工作。

**升级：** schema 1 的“服务器基址＋固件补路径”契约已移除。已保存在设备上的 HTTP/HTTPS 根地址会自动补上启动接口路径。旧 WS/WSS 地址需要改为 HTTP/HTTPS。新 ROM 和返回 schema 2 的服务端应配套升级；旧 ROM 不支持此地址契约。

## 2. 资源与本地表情

`face_pack` 的版本为 16 位小写十六进制，SHA-256 为 64 位，字节数为正且不超过 256KiB。下载后检查字节数、SHA-256、资源格式和引用，写入 FFat 双槽并校验后激活；同一启动接口、同版本缓存可复用。下载、存储或校验失败保留旧资源。版本化 HTTP 资源支持 ETag／304；已被服务端有限缓存淘汰的旧版本返回 404，不会返回冒充旧版本的新数据。

画布为 **284×240**。正常实时消息使用本地表情 ID／关键帧引用，资源不匹配时服务端可以省略音频或动作中的可选表情，独立表情命令则失败。

- 独立动画：`pb_single` 携带 `anim_id`，不能同时带音频、舵机或 `anim[]`。
- 同步表情：`anim:[{"anim_id":"happy","frame":0,"ms":200}]`，`frame` 为从 0 开始的关键帧索引，`ms` 为插值时长。
- 当前口型使用实际输出 PCM 的 RMS 音量，在 ROM 本地控制开闭嘴；普通口播不传音素，也不做 MFCC／元音分类。
- ROM 默认在本机执行待机表情和动作，配对期间暂停。布尔值 `absent` 仅表示相机近期检测无人脸，关闭相机时为 `false`。已发布的 0.0.4 解码器要求 `idle_mode` 字段，主连接固定填 `full`（配对时为 `off`），新 ROM 忽略该字段。远程指令抢占待机，待机不产生 PB 回执。详见[待机动作](../../hardware/FACE_ASSETS.md#待机动作)。

口型不接收 `phoneme_id` 轨道。素材制作及格式见 [FACE_ASSETS.md](../../hardware/FACE_ASSETS.md)。

## 3. 设备登记与升级

**服务端与 ROM 必须同步升级。** 新版 ROM 只连接启动接口标记为 `deskbot.pb.v2.auth2` 的服务。旧版 ROM 无法通过新版签名握手。部署前先用测试设备验证登记和重连，保留可配套回滚的旧服务和固件。

ROM 0.0.7 起，设备 ID 为 `brfk_` 加 Wi-Fi STA MAC 的 12 位小写十六进制数，无分隔符。首次启动在 NVS 保存 P-256 私钥。整片擦除或擦除 NVS 后，同一块板子的 ID 不变，密钥会重新生成。

先更新服务端，再将旧设备升级至 0.0.7 或更高版本。升级后热点名、USB 和网络连接都使用新 ID。旧 ID 的绑定、资料及 Flecket 授权保留原处。即使保留了私钥，新 ID 也需按下述策略接入并单独配置模型授权。

- 开源自用默认 `server.device_auth: auto`。新设备首次在可信局域网通过主连接签名验证后，允许直接交互，仅留存公钥指纹，不自动登记认证设备或绑定账号。相机和流水线无法创建新身份。已有设备记录、已吊销或已预配置的 ID 不接受自动补录。
- 公网或商用部署应在首次开放前设置 `DESKBOT_DEVICE_AUTH=strict`，启用 HTTPS/WSS 并通过可信渠道预登记公钥。普通模式无法判断第一个提交者是否为原厂设备。
- 绑定是可选操作。登录「我的设备」，填写设备 ID 并点击「下发验证码」。仅接受在线、未绑定且在 `hello` 中声明 `claim_digits=6` 的设备（ROM 0.0.11 起）。发码接口 `POST /app/api/devices/claim-code` 仅返回有效秒数，不向网页返回验证码。
- 设备主连接的 `state` 携带整数 `claim_code`（100000～999999）和 `claim_ms`（剩余 1～60000 毫秒）。显示期间暂停上游、麦克风和摄像头。发起账号通过 `POST /app/api/devices` 提交同一设备 ID 和验证码。绑定成功、60 秒到期、连续输错 5 次或连接断开后验证码失效，设备退出验证码页，联网后恢复原交互配置。重连不自动发码。
- 单台设备每分钟最多下发一次，每 10 分钟最多三次。单个账号每分钟最多请求五次。限制在当前服务进程内生效。

严格模式及旧设备首次补登记时，关闭占用串口的监视器，在仓库根目录运行以下命令。串口只输出设备 ID 和公钥。

```bash
hardware/.venv/bin/python hardware/scripts/enroll_device.py --port /dev/cu.usbmodem101
```

- 默认连接本机 `http://127.0.0.1:9000`，优先读环境变量 `DESKBOT_FLECKET_PROVISIONING_TOKEN`，本机也可读 `service/.env`。使用 `--server https://服务域名` 时必须显式设置环境变量。工具不跟随重定向。
- 工具以 115200 波特率发送 `usb_info`，读取 `DESKBOT_USB <device_id> <public_key> <version> <reset_pending>`。设备须运行 0.0.7 或更高版本，编号为 `brfk_` 加 12 位小写十六进制 MAC 地址。
- 受信任的登记程序用 Bearer 凭证请求 `PUT /api/internal/devices/{device_id}/key`，JSON 仅传 `public_key`，内容为 `04` 加 X、Y 两个各 64 位小写十六进制坐标。首次登记不绑定账号，不覆盖设备资料，不配置模型密钥。相同公钥重复登记不打断连接。
- 使用 `--revoke DEVICE_ID` 调用对应的 DELETE 接口。吊销或替换公钥会关闭当前进程中的设备连接。物理串口命令 `device_key_rotate` 会删除本机密钥并重启，之后要重新登记。普通升级请保留 NVS，擦除后需要重新登记公钥。
- 生产使用 HTTPS/WSS。签名用于证明设备持有私钥，传输加密和服务端身份验证由 TLS 提供。私钥存放在 NVS，量产时应单独评估 Flash 加密和物理访问保护。多进程部署还需跨进程广播吊销事件。

### 离线解绑与转赠

原主人可在「我的设备」选择「解绑并转赠」，机器人离线也可操作。此操作清除云端私人数据，离线设备上的 Wi-Fi 仍须在本机清除。

接收人也可直接在开机配网页选择「恢复出厂设置」，输入机身屏幕上的 8 位确认码（60 秒有效，最多试 5 次）。设备先保存随机请求编号和原启动地址，重启后清除 Wi-Fi、本地表情缓存和其他服务器地址，再等待配网。断电后继续处理。原服务不可达时保持等待，不能切换目标发送重置。

配网后主连接的 `hello` 携带 32 位小写十六进制 `reset_id`，参与签名。服务端验证后停止旧连接，清除私人数据、解除归属，事务提交后回复 `{"type":"reset_done","id":"…"}`。同一设备和编号重复请求只重发回执。ROM 收到匹配回执才删除请求、重启并恢复正常交互。普通配网和重启不会发起解绑。

## 4. 建连与会话状态

主连接 `/asr_chat`、相机 `/camera_uplink` 和流水线设备生产者 `/device_pipeline` 分别使用通道名 `main`、`camera`、`pipeline`。设备 URL 附带 `device_id`。浏览器预览和流水线订阅沿用用户凭证与归属检查。

1. 服务端每次建连先发 TEXT `{"type":"challenge","profile":2,"nonce":"…"}`。nonce 是 32 个随机字节的小写十六进制。
2. 设备在 8 秒内以 TEXT 返回 `{"type":"hello","boot_id":11,"anim_version":"abc","public_key":"04…","signature":"…"}`。签名原文为 UTF-8 的 `deskbot/2|通道名|设备ID|nonce|十进制boot_id|anim_version|reset_id`，无换行。普通握手省略 JSON 中的 `reset_id`，签名原文末尾保留最后一个竖线。签名采用 ECDSA P-256 与 SHA-256。r、s 各自补齐 32 字节大端整数后拼成 128 位小写十六进制。boot_id 为每次开机生成的 uint32。
3. 不满足登记策略、公钥不匹配、签名无效或超时关闭连接，关闭码 1008。只有校验通过的主连接可以替换同 ID 的旧主连接。相机收到独立的 TEXT `ready` 后才发送 JPEG。主连接直接收到 TEXT `state`，后续仅在字段变化时推送。

```json
{"type":"state","conversation":"ready","mic":1,"duplex":"full","barge_pcm":false,"camera_ms":500,"idle_mode":"full","absent":false}
```

- `conversation` 取 `connecting`、`ready`、`disabled` 或 `error`。仅 ready 时 `mic` 为非零的上行会话编号，每次进入 ready 递增。其他状态停止上行音频，后台仍可下发播放和设备命令。
- `duplex` 取 `full`（默认，全双工）或 `half`（半双工）。在机器人设置中切换后，服务端按设备保存并推送新状态，保持当前 `mic` 编号。旧服务端省略此字段时 ROM 默认全双工。旧 ROM 忽略此字段，需升级才能使用半双工。
- 上游故障仅重建模型会话。重试基准 1、2、4、8、16、30 秒，附加 ±10% 抖动，稳定 30 秒后重置。切换配置可立即重试。Flecket 和 MOSS Live 默认分别预缓冲 160 和 240 毫秒音频。
- `camera_ms` 为零时停止采集与相机连接。预览、抓拍、跟随或视觉输入通常请求 500 毫秒，仅主动招呼时可用 1000 毫秒。拥塞时 ROM 降帧并只保留最新帧。相机连接每条 BIN 直接传一张 JPEG，服务端校验同一开机编号和当前需求。

## 5. 帧封装

首包、带动作或表情的 PB、工具命令、工具结果和无 epoch 的回执均在单条 BIN 中传输，依次为 4 字节大端 JSON 长度、UTF-8 JSON 和可选媒体。JSON 上限 64 KiB，ROM 主连接入站消息上限 256 KiB。ROM 发送控制与回执优先于音频。上行音频和流式回执固定使用下面定义的二进制头。

## 6. PB 播放下行

| type | 含义 |
|---|---|
| `pb_start` | 连续链首包，idx=0 |
| `pb_chunk` | 续包 |
| `pb_end` | 末包，可只表示结束、不携带媒体 |
| `pb_single` | 独立一包播放／动画／动作 |
| `pb_cancel` | 取消指定请求／epoch |

连续流：`pb_start(0) → pb_chunk(1…) → pb_end(N)`；单包使用 `pb_single`。首包示例：

```json
{"type":"pb_start","pb_ver":2,"req":"talk-1","epoch":42,"stream":true,"idx":0,"pts_ms":0,"chunk_ms":200,"level":1,"sr":16000,"fmt":"s16le","ch":1,"audio":{"next_bin_len":6400},"anim_version":"0123456789abcdef","anim":[{"anim_id":"happy","frame":0,"ms":200}],"servo":[{"xm":1,"ym":2,"x":5,"y":0,"ms":200}]}
```

音频与可选动画、动作的媒体仍在**同一条消息**内，不拆成异步消息。音频为单声道 16kHz，支持 Opus 或 s16le。`audio.next_bin_len` 声明音频尾部字节数，Opus 使用 `audio.frames`，单帧和多帧均逐帧附加 u16be 长度前缀；发送方应确保尾部精确等长，PCM 字节数为 `chunk_ms × sr / 1000 × 2`。

`req` 长度为 1～36 字符；`epoch` 标识本连接内的轮次，连续流必须非零。`idx` 逐块递增；`pts_ms` 是轮内内容时间轴，不能直接和服务端／设备的墙钟比较。`chunk_ms` 为本块时长。带音频的首包声明 `sr/fmt/ch`，后续包可继承。更换媒体格式应开启新链。

`volume` 为可选的 0～100 音量；`level` 为 0～3。`replace/append/default` 是**服务端序列调度策略**，由服务端排队、发出取消实现；ROM 当前没有实现独立的 action 优先级调度，不能靠在任意 JSON 包里加 action 来抢占。

舵机字段 `xm/ym`：0 绝对、1 相对、2 保持；`x/y` 为角度，`ms` 为动作时长。动画最多 64 个时间片、舵机最多 32 段；动画内容与音频可以独立存在，纯音频不要求附带 anim。

## 7. 紧凑音频格式（24 字节）

所有整数为无符号大端。一个完整 WS message＝头＋媒体，无额外 JSON 长度前缀。

| 偏移 | 字节 | 字段 |
|---|---:|---|
| 0 | 2 | ASCII `DB` |
| 2 | 1 | 版本 1 |
| 3 | 1 | 类型：1 下行纯音频续包，2 上行 Opus，4 原始麦克风 PCM（服务端丢弃） |
| 4 | 4 | 上行为当前 mic 编号，下行为非零播放 epoch |
| 8 | 4 | idx；下行共用 PB 序号，上行连接内递增且允许跳号 |
| 12 | 4 | pts_ms |
| 16 | 2 | 时长 ms，非零 |
| 18 | 2 | 上行固定 2，下行为 Opus 帧数或 PCM 的 0 |
| 20 | 4 | 媒体总字节数 |

下行只能用于已经登记首包的纯音频 `pb_chunk`，编码由首包继承，需匹配 epoch、连续 idx 和非倒退时间戳，媒体尾部必须精确等长。带表情、舵机、音量等额外控制的包仍走基础格式。`pb_end/pb_single/pb_cancel` 不使用此头。

每个上行包固定 2 帧，共 40ms，单声道 16kHz Opus，每帧前加 u16be 字节长度。服务端始终下发 `barge_pcm=false`，并丢弃类型 4 的原声包。

- 全双工在播放和尾音期间继续上行 AEC 处理后的音频，AEC 输出不可用时用静音兜底。
- 半双工由 ROM 在本地暂停麦克风上行，清空未完成的音频包。播放时持续排空 PDM 缓冲，向音频前端送静音。收到 `pb_end` 后，须等扬声器队列和 I2S DMA 排空，或取消播放并清空输出，再经过 500 毫秒尾音保护，才恢复收音。播放回执和控制消息不受影响。

Flecket 的 `allow_barge_in` 独立控制插话。开启时转发解码后的音频，关闭时在播放及保护期内向 Flecket 发送静音。两种设置均保持同一条 Opus 音频流。

上行 idx 在同一主连接内递增，允许跳号。过期 mic 编号、重复序号、尺寸错误或旧 JSON 音频直接丢弃。

## 8. 执行回执、流控与取消

无 epoch 的回执使用基础封装，例如 `{"type":"pb_ack","ack_type":"pb_end","req":"action-1","idx":0}`。有 epoch 的回执只接受 32 字节二进制格式。代码 0 保留。

| 代码 | ack_type | 含义 |
|---|---|---|
| 1 | `pb_end` | 所有执行器完成 |
| 2 | `pb_credit` | 已累计接收至 idx，可附带独立的播放进度 |
| 3 | `pb_audio_end` | 音频完成，动作仍可能继续 |
| 4 | `pb_started` | 首个对应 DMA 周期完成 |
| 5 | `pb_progress` | 实际 DMA 输出位置 |
| 6 | `pb_cancelled` | 取消生效 |
| 7 | `pb_error` | 执行失败 |

服务端连续流首块立即发出，随后控制在最多 4 块、累计约 1000ms 的在途窗口中；累计 credit 释放窗口。结束包可绕过普通窗口容量限制。ROM 根据音频缓存／执行队列发送 credit，不以动作尾段阻塞音频接收。

流式播放通常每两个可放行的音频块发一次累计 credit。只有一块时，ROM 在等待下一块满 100 ms 后也会尝试发送，避免大分块或低频生产者卡住窗口。播放已开始时，credit 可附带当前轮次的 `played_ms`。若 credit 已报告近期播放位置，扬声器可略过重复的常规 progress。尾包直接等待终态；开始、取消、错误及最终进度独立发送。

`pb_progress` 在紧凑模式约每 200ms 报告，结束／取消强制报告最终进度；服务端不能用 credit 或下发字节推算“播完”。音频与全部执行器同刻结束时，紧凑模式可省略重复的 `pb_audio_end`。这些进度不是麦克风到扬声器的声学端到端测量。

取消包为 `{"type":"pb_cancel","req":"talk-1","epoch":42}`。ROM 优先处理取消，丢弃旧链积压，保留取消标记之后的新链；等待各执行器跨过取消边界后确认。旧 epoch 与已取消轮次的后续媒体不能复活。重连丢弃旧 TX 队列、旧 PB 状态，不重放旧语音。

32 字节回执布局如下。

| 偏移 | 字节 | 字段 |
|---|---:|---|
| 0～3 | 4 | `DB`、版本1、类型3 |
| 4 | 4 | epoch |
| 8 | 4 | 累计 idx |
| 12 | 4 | played_ms，仅 flags.bit0 有效时解释 |
| 16 | 4 | buffered_ms，无信息为0 |
| 20 | 4 | device_ms |
| 24 | 2 | 最小执行器可用 space |
| 26 | 1 | 回执代码：按上表从1到7 |
| 27 | 1 | flags，bit0 表示有效进度，其余位必须为0 |
| 28 | 4 | queue_wait_ms，普通播放进度按 bit0 解释；累计 credit 忽略此字段 |

服务端连接内最多保留 64 个 epoch→req 映射；未知 epoch、超前 idx、未知代码／版本／flags、非32字节消息丢弃。计数器为32位毫秒值，会回绕，不跨设备比较。

## 9. ROM 工具命令

使用主连接基础封装，与 PB 共用串行发送队列：

```json
{"type":"rom_command","id":"0123456789abcdef0123456789abcdef","op":"volume","arguments":{"action":"adjust","value":10},"next_bin_len":0}
```

| op | 参数／媒体 | 成功回执 |
|---|---|---|
| `volume` | action=get/set/adjust；set 0～100、adjust −100～100 | status=completed，返回实际 volume |
| `image` | width=284、height=240、duration_ms=1000～30000；尾部精确136320字节 RGB565 小端像素 | 绘制后 status=displayed |
| `stop_image` | 无媒体 | status=completed |
| `reload_face_pack` | version 为 16 位小写十六进制 | status=completed，版本不同时安排重启，安装结果看下次 hello |

回执 `{"type":"rom_result","id":"同请求","ok":true,"status":"completed","volume":60}`；失败 `ok=false` 并带 error。请求 ID 为32位十六进制，服务端只接受正在等待的 ID，最多8个并行等待；ROM 缓存近期8个请求，重复同 ID／同内容不重复执行相对音量调整。图片由显示任务执行；displayed 只证明已显示，不证明展示时长已经结束。该通道不改变 PB 的 epoch 或音频元数据。
