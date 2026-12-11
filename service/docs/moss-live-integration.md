# 通过当前服务端接入 MOSS Live

主服务桥接 MOSS Live 的 tagged-v1 实时会话；机器人通过 HTTP 启动发现和 PB v2 与主服务通信。

## 使用

在「机器人配置」选中设备，在「对话方式」选择「MOSS Live 实时语音」，填写密钥或设置服务端 `MOSS_API_KEY`，选择暖暖／沐沐音色，以及是否把摄像头画面发送给 MOSS。保存会中止旧对话并让机器人主连接重连。关闭自动回复时不建立云端语音会话；打开后恢复。也可在同一页面切换到 Flecket。

设备专属密钥优先于服务端环境变量。留空或掩码保留已有密钥；密钥仅保存在服务端数据库／环境，不返回网页、不进入 ROM bootstrap、PB 或日志。不从参考项目自动加载凭证。可选摄像头默认关闭；关闭时不向 MOSS 发送 JPEG（机器人原有局域网上行连接可以仍然存在）。

## 流程与职责

`DeviceWsService → MossLiveBridge → MossLiveClient → MOSS Live`。Client 负责鉴权、会话握手和 tagged-v1 格式，Service 负责媒体转换、播放关联、取消和生命周期。设备选择与连接参数分别保存在 `conversation_provider`、`conversation_param`。旧的 `local` 配置会迁移到 Flecket。

- 上行：ROM 的 16kHz 单声道 Opus 解码为 PCM，按 20ms 帧加 `0x00` 标签发送。仅转发处理后的音频；不把 raw-preview 再上传一遍，不按本地 VAD flush 结束 MOSS 会话。MOSS 模式不再调用本地 ASR／LLM／TTS。
- 下行：MOSS 48kHz PCM 经过保留跨块状态的 63-tap 抗混叠 FIR 降到 16kHz，再用每个回复独立且连续的 Opus 编码器送入现有 `PbSpeechStream`。中间块不补零，末尾最多补一个 20ms 帧；每个 PB 音频块最多 80ms。
- 画面：复用独立摄像头上行，勾选后以 `0x01` 标签转发，至多 1 FPS，只保留最新帧。服务端同时可使用摄像头画面进行人脸感知和见面问候。
- 嘴形：服务端不发送音素、口型或绘图数组。ROM 根据实际播放 PCM 的 RMS 音量驱动开闭嘴，各音色共用这一机制。
- 多次回复：一个 MOSS 会话可出现多个 run/turn，不要求每个回复都重新收到用户输入。每个 run/turn 映射为独立 PB req/epoch。

## 回执与打断

`response.audio.context` 的 run/turn/chunk 与后续 binary 一一关联。片段结束位置由累计 PCM 样本计算，设备同 req/epoch 的已播进度到达该位置后才回 `playback.chunk.completed`；单纯的缓冲信用不确认播放；合并回执中的 `played_ms` 可推进已播位置。收到 `response.audio.done` 后补 PB END，等真实 `pb_end` 才回 `playback.completed`。

`input.speech.started` 仅更新用户语音活动状态，不能据此停止播放。收到 `response.audio.stop` 或 `response.interrupted` 时，立即封锁旧回复的后续音频并取消生产者，按 req 取消对应 PB 流。已下发的流等 `pb_cancelled` 再报告 `playback.stopped`；尚未发到 ROM 的排队流可直接停止。当前固件的取消回执不含最后一刻的 `played_ms`，因此先按最后确认进度补齐完整片段回执，再报告当前未完成队首片段内的已播时长（不是整段累计值）。该时长仍是保守值，不按服务器入队时长推算。取消确认超过 3 秒会结束会话，不伪造成功。

MOSS 握手在独立任务中进行，设备接收循环持续消费音频；上游就绪前丢弃启动期间的音频，不积压后再补播。接收循环处理每条消息后显式让出执行机会，避免 WebSocket 已缓冲的突发消息把上传队列瞬间填满。

上游接收、音频上传、播放生产、设备回执、摄像头及后台转写独立运行，慢播放或后台页面不会阻塞打断事件。队列及音频字节均有上限，摄像头保留一帧；音频上行队列按 40 个 20ms PCM 帧限长（800ms）。短时网络拥堵时丢弃最旧 PCM、保留最新音频，Opus 解码仍消费每个包以保留解码状态；不因短时队列满而断开整段回复。持续写超时、下行拥堵、协议错误或上游断线会关闭该会话和 ROM 主连接，等待现有重连流程，不偷偷回退到另一套模型。换代检查阻止旧连接向新连接下发。

## 验证

在 `service/` 下运行 `.venv/bin/python -m pytest -q tests/test_moss_live.py` 验证桥接行为。对真实上游验证时，可用 `tools/verify_moss_live.py` 发送测试 WAV；该工具使用模拟播放时钟。
