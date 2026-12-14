# Brufik in One — 一个住在你桌面的硅基朋友

小歪是一款可以自己组装的开源桌面机器人。ESP32-S3 采集声音和图像，屏幕和双轴舵机配合语音做表情与动作。服务端连接 Flecket 或 MOSS Live 实时对话服务，并管理设备、记忆、提醒和感知服务。

![Brufik 桌面机器人实物](hardware/mechanical/poster.jpg)

---

## 为什么值得一试

- 🗣️ **开口即聊，无唤醒词**：插电上电，直接对它说话。VAD 自动起停，不用按键、不用喊「你好小歪」。
- 😊 **表情 + 本地音量口型**：服务端下发表情 ID／关键帧，ROM 根据实际播放 PCM 的音量驱动开闭嘴，与声音同步。
- 🎙️ **播放时插话**：设备使用 ESP-SR 处理回声。在 Flecket 设置中开启播放时插话后，可以用新一轮讲话中断回答。
- 👀 **人物识别与跟随**：服务端通过独立的人脸和声纹引擎识别人物，设备可按设置转头跟随。
- 🛠️ **Flecket 设备工具**：可以登记人物、安排提醒、播放已上传的音乐或展示图片。

- 📦 **全栈开源**：STEP 结构件、PCB、自定义 bootloader、ESP32 固件、Python 后台、Web 控制台，一套仓库交付，可完整复刻。

---

## 它怎么「活」起来

ESP32 负责音频前处理、摄像、播放、表情和舵机控制。服务端维护设备状态、记忆和提醒，外部 Agent 生成语音回复。设备先请求配置的完整 HTTP/HTTPS 启动接口，取得资源、主 WebSocket 和相机上行地址；语音与播放使用主连接，摄像头使用独立连接。

```
你说话 → 设备采集 PDM 麦克风（16kHz）
              │  audio 帧上行（16kHz 单声道 Opus）
              ▼
        服务端实时桥接 → 外部对话 Agent → 音频与动作组帧
              │  pb_start / pb_chunk / pb_end + 16kHz Opus/PCM 下行
              ▼
        设备端回应：播音 + 嘴型 + 转头 + 屏显文字
```

> 详细协议见 [service/docs/esp32_pb_protocol.md](service/docs/esp32_pb_protocol.md)。

---

## 仓库结构

| 目录 | 角色 | 内容 |
|------|------|------|
| [`hardware/`](hardware/) | 实体机器人 | ESP32-S3 固件（FreeRTOS 多任务）、机械结构件（STEP/说明书）、PCB 设计文件（Gerber/BOM，V2.0 双板）、自定义 bootloader / 分区表、烧录脚本 |
| [`service/`](service/) | 大脑（后台） | deskbot-server 主服务（WS + Web 控制台）、Flecket / MOSS Live 实时会话桥接、人脸识别、记忆与定时任务、协议文档 |

---

## 🔧 自己动手做一台

硬件全部开源：两块 **PCB V2.0**（主控 Base + 屏幕 LCM）+ 3D 打印结构件 + 通用小零件，按下面清单采购即可。详细组装步骤见 [图文说明书](hardware/mechanical/小歪v2.0组装说明书PDF.pdf)，接线表与烧录见 [hardware/README_zh.md](hardware/README_zh.md)。

### 购买材料清单（每套）

| 类别 | 品名 | 规格 | 每套用量 | 说明 |
|------|------|------|----------|------|
| 硬件 | 屏幕 | 1.83英寸TFT液晶屏ST7789小屏240x284显示器LCD彩屏SPI圆角 | 1 | 12p插接 无触摸 |
| 硬件 | 摄像头 | ov3660异面120°广角40mm长 | 1 | — |
| 硬件 | 扬声器 | 2011腔体喇叭8欧1瓦 | 1 | 1.25插头 |
| 硬件 | 9g舵机 | 180°舵机 | 1 | JR2.54插口 |
| 硬件 | 3.7g舵机 | 长宽尺寸20.2*8.5mm | 1 | 1、工作电压必须满足5v；2、长宽20.2*8.5mm（允许±0.5mm公差，一般都是这种规格）；3、JR2.54插口 |
| 硬件 | FPC天线 | FPC天线 IPEX 1代接头 线长5cm 尺寸28*9mm | 1 | 尺寸越大信号越好，但是不得大于30*30mm |
| 硬件 | 屏幕PCB | 详见 PCB sheet | 1 | 即 **PCB V2.0 LCM** |
| 硬件 | 主控PCB | 详见 PCB sheet | 1 | 即 **PCB V2.0 Base** |
| 辅料 | M2*5自攻螺丝 | 十字盘头不锈钢平尾 | 14 | — |
| 辅料 | M2*8自攻螺丝 | 十字盘头不锈钢平尾 | 9 | — |
| 辅料 | M2*12自攻螺丝 | 十字盘头不锈钢平尾 | 2 | — |
| 辅料 | 连接线 | 1.25 6p 150mm 双头同向硅胶线 | 1 | 双头同向，见[示意图](hardware/mechanical/连接线_双向同头示意图.png) |

### PCB 与 3D 结构件

**主控 PCB（PCB V2.0 Base）**——ESP32-S3-WROOM-1U-N16R8 + 板载麦克风 / NS4168 功放 / TYPE-C： [Gerber](hardware/mechanical/小歪_Gerber_PCB_V2.0_Base_2026-09-02.zip) · [BOM](hardware/mechanical/BOM_V2.0_Base_PCB_V2.0_Base_2026-09-02.xlsx)

![PCB V2.0 Base 主控板](hardware/mechanical/PCB_PCB_V2.0_Base_2026-09-02.png)

**屏幕 PCB（PCB V2.0 LCM）**——屏幕转接板，FPC 与主控相连： [BOM](hardware/mechanical/BOM_V2.0_LCM_PCB_V2.0_LCM_2026-09-02.xlsx)

![PCB V2.0 LCM 屏幕板](hardware/mechanical/PCB_PCB_V2.0_LCM_2026-09-02.png)

- **3D 打印件（STEP）：** [`小歪机器人v2.0打印件stp.stp`](hardware/mechanical/小歪机器人v2.0打印件stp.stp)
- **摄像头卡子（OV3660 固定）：** [`小歪机器人v2.0 ov3660摄像头卡子.stp`](<hardware/mechanical/小歪机器人v2.0 ov3660摄像头卡子.stp>)

---

## 快速开始

### 启动服务端

从仓库根目录执行以下命令。Linux 和 macOS 支持后台启动，首次启动会准备 Python、项目依赖和已启用自动启动的感知服务。Windows Git Bash 可在 `service/` 目录运行无参数的 `./run.sh` 进入前台。

```bash
cd service
./run.sh start
./run.sh status
curl http://127.0.0.1:9000/health
```

健康接口返回 `{"status":"ok"}` 表示主服务已启动。默认监听 `0.0.0.0:9000`。配置好上游服务后，设备配网即可聊天，无需绑定。需要管理设备时，登录「我的设备」，输入设备 ID 并点击「下发验证码」，在 1 分钟内输入机身显示的 6 位数字并确认绑定。可在「机器人设置」选择 Flecket Realtime 或 MOSS Live，配置可访问的上游服务及密钥。语音检测、识别、对话生成和合成都由上游完成。服务端也支持 `./run.sh restart` 和 `./run.sh stop`。

### 安装 ROM 并配网

1. USB 数据线接到打开网页的电脑，用桌面 Chrome 或 Edge 通过 HTTPS 或 localhost 打开首页的固件区或后台 `/flash`。选择已发布的版本，默认选中最新版。
2. 「通过 USB 烧录」按清单安装所选版本的四段镜像。「下载 ROM」保存同版本的应用分区镜像。常规升级如需保留 Wi-Fi、服务器地址和设备密钥，请保持擦除选项关闭。自 0.0.7 起，设备 ID 为 `brfk_` 加 12 位小写 MAC 地址。从旧 ID 升级时需为新 ID 配置相应的设备认证和模型授权，旧数据保留在原 ID 下。
3. 上电后的配网窗口默认 15 秒。连接以设备 ID 命名的热点，在欢迎页点「开始配置」，会请求在新窗口打开 `http://192.168.4.1/`。也可以手动在浏览器打开该地址。
4. 保存 Wi-Fi 和 HTTP(S) 服务器地址。连接本机部署时填写机器人能访问的局域网 IP，例如 `http://192.168.1.10:9000/`。根地址自动追加 `/api/device/bootstrap`，填写其他路径则使用完整路径。浏览器可直接访问启动接口检查通用配置，ROM 会自动附带设备 ID 获取自己的配置。

固件维护者可用 `./hardware/release_rom.py` 编译下一版本。发布目录、版本规则和串口开发命令见 [固件说明](hardware/README_zh.md)。

## 设备通信与功能

服务端向 ROM 返回主 WebSocket、相机上行地址和表情资源。Flecket 支持定时提醒、记忆、动作与表情等工具。开启见面问候后，系统可在会话空闲、距最近对话超过 30 分钟且看到人脸时，按设备提示词主动问候。

### 设备 WebSocket 协议

主连接承载双向音频与控制，相机按需独立上行。普通模式允许新设备通过签名校验后直接使用，不自动加入认证名单。严格模式需[登记设备公钥](service/docs/esp32_pb_protocol.md#3-设备登记与升级)。握手完成后由服务端统一下发会话状态。

- **上行**使用固定二进制音频和流式回执，独立相机通道直接发送 JPEG。
- **下行**：`pb_start` / `pb_chunk` / `pb_end` / `pb_single` + 16kHz Opus/PCM；`pb_cancel` 支持抢占打断

### 记忆与提醒

服务端按设备保存公共记忆和人物记忆。确认本轮说话人后，Flecket 可查询、修订和遗忘其个人记忆。一次性及周期性提醒通过 `schedule_task` 管理。工具、设备能力要求和触发条件见 [服务说明](service/docs/SERVER.md)。

### 固件要点（`hardware/firmware/`）

- 主控 **ESP32-S3**（当前固件适配自研 Deskbot v2 板，由 Seeed XIAO ESP32S3 Sense 方案移植）
- 外设：ST7789P 240×284 SPI 屏 · 双轴舵机（X 左右 GPIO15 / Y 上下 GPIO16）· PDM 麦克风 · NS4168 I2S 功放 · OV2640/OV3660 120° 广角摄像头（esp_camera 自动识别）
- **ESP-SR AFE**（AEC 回声消除 / NS 降噪 / AGC / VAD）→ 全双工音频，可打断
- 自定义 bootloader 钩子，避免上电/烧录时舵机误触发抽动
- 工具链：pioarduino 55.03.39 · Arduino-ESP32 3.3.9 + ESP-IDF 5.5.4 · Python ≥3.10

### 数据与隔离

SQLite 保存用户、设备归属、记忆和提醒。记忆模块不保存逐句转写，升级时保留旧资料原样，不导入。网页管理使用登录会话，调试订阅使用签发的 `debug_token`。

---

## 文档索引

| 文档 | 内容 |
|------|------|
| [service/README.md](service/README.md) | 后台部署、使用手册、与 ESP32 交互概要 |
| [service/docs/esp32_pb_protocol.md](service/docs/esp32_pb_protocol.md) | ESP32 通信、鉴权、pb 协议 |
| [service/docs/SERVER.md](service/docs/SERVER.md) | 主服务 API、配置、LLM 工具 |
| [service/docs/api_interfaces.md](service/docs/api_interfaces.md) | Web 控制台与设备服务接口清单 |
| [service/docs/ARCHITECTURE.md](service/docs/ARCHITECTURE.md) | 后台代码分层与模块 |
| [service/tools/README.md](service/tools/README.md) | 协议验证与联调脚本 |
| [hardware/README_zh.md](hardware/README_zh.md) | 固件烧录、元器件采购清单、组装与接线说明 |

## 许可证

- **硬件设计**（[`hardware/mechanical/`](hardware/mechanical/)）：CERN-OHL-S-2.0
- **固件**（[`hardware/firmware/`](hardware/firmware/)）：GPL-3.0
- **后台**（[`service/`](service/)）：GPL-3.0

各子目录内有对应 `LICENSE` 文件。
