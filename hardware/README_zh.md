# Brufik

[English](README.md)

**本仓库中的硬件设计部分遵循 [CERN-OHL-S-2.0](mechanical/LICENSE)，软件部分遵循 [GPL-3.0](firmware/LICENSE)。**

**Brufik** 是一款开源桌面机器人：自研 **Deskbot v2 主控板**（ESP32-S3-WROOM-1U-N16R8）+ 屏 + 舵机 + 麦 + 喇叭。语音与画面走本 monorepo 后台 [`../service/`](../service/)。

![Brufik 桌面机器人 — 组装完成实物](mechanical/poster.jpg)

---

## 发布新版 ROM

在 Linux 或 macOS 的仓库根目录执行 `./hardware/release_rom.py`。首次发布为 `0.0.1`，之后取发布目录中最高版本的末位加一。将 `hardware/releases/deskbot-v2/<版本号>/` 整个目录（清单及四段烧录镜像）和 `hardware/firmware/utils/rom_version.h` 一起提交。普通编译和串口烧录沿用当前版本。服务端收到请求时扫描完整发布包。

普通模式下新设备通过签名验证即可使用已配置的服务，无需绑定。需要绑定时，在「我的设备」输入设备 ID，点击「下发验证码」，1 分钟内输入机身显示的 6 位验证码。严格模式请[通过 USB 登记设备公钥](../service/docs/esp32_pb_protocol.md#3-设备登记与升级)。普通升级保留 NVS。转赠时在开机配网页选择「恢复出厂设置」，无需原主人提前解绑。

macOS 已配好开发环境时，可以运行 `./hardware/scripts/test_local.command`。脚本要求只连接一块 ESP32-S3，复用协议匹配的本机 9000 端口服务（否则尝试重启），烧录并保留 NVS，按需补登记公钥。认证成功后继续观察 60 秒，检查运行时间、连接和音频发包。启动原因、链路状态及异常摘要记录在 `hardware/link-check.log`。设备应已配好 Wi-Fi，启动地址指向这台电脑。

已烧录 0.0.4 或更高版本时，可单独运行 `./hardware/scripts/test_local.command --monitor`。它只通过 USB 查询设备当前连接和音频发包情况，不烧录、不登记公钥、不重启服务。串口意外断开时，脚本会尝试重连同一块板，最多等待 15 秒，并把后续启动原因追加到日志。中断仍会判为测试失败。

## 工具链

| 项 | 说明 |
|------|------|
| 板型 | 自研 **Deskbot v2 主控板**（PCB V2.0 Base，ESP32-S3-WROOM-1U-N16R8） |
| Platform | [pioarduino](https://github.com/pioarduino/platform-espressif32) **55.03.39**（**不要**用官方 PlatformIO `espressif32` 的 Arduino 2.0.17 / IDF 4.4.7） |
| 框架 | Arduino-ESP32 **3.3.9** + ESP-IDF **5.5.4** |
| 宿主机 Python | **≥3.10**（推荐 `cd hardware && python3.11 -m venv .venv && .venv/bin/pip install platformio`） |
| 烧录 | [`./flash_rom.sh`](flash_rom.sh)（优先 `.venv/bin/pio`；串口含 `/dev/tty.usbmodem*`） |

音频走 Arduino **`ESP_I2S`**（PDM 收音 + STD 功放）。相机使用硬件 JPEG，初始化时先取预热帧，再开始上行。`device_id` 由 `esp_read_mac` 生成，格式为 `brfk_` 加 Wi-Fi STA MAC 地址的 12 位小写十六进制数。

---

## 一、开箱即用

1. 打开官网首页固件区，或登录后台进入 `/flash`。在桌面 Chrome 或 Edge 中通过 HTTPS 或 localhost 访问，USB 接到浏览器所在电脑。选择已发布版本，默认最新。「下载 ROM」保存应用镜像，「通过 USB 烧录」按清单写入四段镜像。升级时保持整片擦除选项关闭，可保留 NVS 中的 Wi-Fi 列表、服务器地址和设备密钥。只保存过旧版单组 Wi-Fi 凭据的设备需要重新配网。从旧版升级到 0.0.7 及以上版本后，请重新登记和绑定新 ID，并重新配置模型授权。旧数据保留在原 ID 下。
2. 开机后在配网窗口（默认 15 秒）连接以设备 ID 命名的热点。欢迎页的「开始配置」会请求在新窗口打开 `http://192.168.4.1/`，也可手动输入。
3. 保存 Wi-Fi 和机器人可访问的 HTTP(S) 服务器地址。空路径或根路径自动追加 `/api/device/bootstrap`，其他路径原样使用。固件默认接口为 `https://www.xiaowaibot.com/api/device/bootstrap`。ROM 自动附带设备 ID，从响应中取得语音、相机与资源地址。

---

## 二、本地开发者

**需要：** USB、PlatformIO（Python ≥3.10）、串口权限（Linux `dialout`）。

```bash
# 在 monorepo 的 hardware/ 目录
./flash_rom.sh all          # 编译 + 烧录 + 监视
./flash_rom.sh build
./flash_rom.sh upload [端口]
./flash_rom.sh log [端口]
```

| 命令 | 说明 |
|------|------|
| `./flash_rom.sh build` | 编译 |
| `./flash_rom.sh upload [端口]` | 烧录 |
| `./flash_rom.sh log [端口]` | 串口监视 |
| `./flash_rom.sh all [端口]` | 烧录 + 监视 |

后台见 [`../service/`](../service/)。固件 WebSocket：**`/asr_chat`**。摄像头 JPEG 使用启动接口下发的独立上行地址（默认 `/camera_uplink`）；STA 正常运行后**没有**常驻本机摄像头网页（仅配网 AP 门户）。服务端调试预览：`/camera_view`。

Arduino 3.x 的 WiFi write timeout 补丁优先改 `NetworkClient.cpp`（见 `scripts/`）。

---

## 三、自行组装

### 元器件与采购关键词

| 部件 | 说明 | 搜索关键词（淘宝/嘉立创等） |
|------|------|---------------------------|
| 主控 PCB | **PCB V2.0 Base** 自研主控板：ESP32-S3-WROOM-1U-N16R8 + **板载麦克风** + 功放（NS4168）+ TYPE-C；[BOM](mechanical/BOM_V2.0_Base_PCB_V2.0_Base_2026-09-02.xlsx)、[Gerber](mechanical/小歪_Gerber_PCB_V2.0_Base_2026-09-02.zip) 见仓库 | 嘉立创下单 |
| 屏幕 PCB | **PCB V2.0 LCM** 屏幕转接板，FPC 与主控相连；[BOM](mechanical/BOM_V2.0_LCM_PCB_V2.0_LCM_2026-09-02.xlsx) 见仓库 | 嘉立创下单 |
| 摄像头 | **OV3660**；**异面**（非同面）；广角 **120°**；**40 mm** 长。固件 esp_camera 上电自动识别传感器，OV2640 / OV3660 引脚通用 | `OV3660 摄像头模组`、`ov3660 异面 120度 40mm` |
| 屏幕 | 1.83 寸 SPI，**ST7789** 240×284，圆角，12p 插接、无触摸 | `微雪 1.83寸 LCD`、`Waveshare 1.83 LCD Rev2`、`ST7789 240x284` |
| 舵机 | 一大一小：**9g（俯仰）+ 3.7g（水平）**，均 **JR2.54 插口**；3.7g 工作电压需 **5V**，尺寸 20.2×8.5mm（±0.5mm） | `SG90` / `9g 舵机`；`3.7g 舵机 微型` |
| 喇叭 | **2011** 腔体喇叭，8Ω 1W，1.25 插头 | `喇叭 2011`、`8Ω 2011 扬声器` |
| FPC 天线 | IPEX 1 代接头，线长 5cm，尺寸 28×9mm（≤30×30mm） | `FPC天线 IPEX 1代 5cm` |
| 电源 | **5V ≥1A** 给舵机；主控板 TYPE-C 供电 | `5V 1A 电源`、`USB 5V` |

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
| 辅料 | 连接线 | 1.25 6p 150mm 双头同向硅胶线 | 1 | 双头同向，见[示意图](mechanical/连接线_双向同头示意图.png) |

### 组装说明与参考图

- **图文说明书：** [`mechanical/小歪v2.0组装说明书PDF.pdf`](mechanical/小歪v2.0组装说明书PDF.pdf)
- **3D 打印件（整机 STP）：** [`mechanical/小歪机器人v2.0打印件stp.stp`](mechanical/小歪机器人v2.0打印件stp.stp)
- **摄像头卡子（OV3660 固定用）：** [`mechanical/小歪机器人v2.0 ov3660摄像头卡子.stp`](<mechanical/小歪机器人v2.0 ov3660摄像头卡子.stp>)

**主控 PCB（PCB V2.0 Base）：**

![PCB V2.0 Base 主控板](mechanical/PCB_PCB_V2.0_Base_2026-09-02.png)

**屏幕 PCB（PCB V2.0 LCM）：**

![PCB V2.0 LCM 屏幕板](mechanical/PCB_PCB_V2.0_LCM_2026-09-02.png)

### 接线（PCB V2.0 主控板，丝印即 GPIO 号）

> v2.0 主控板丝印直接标 **GPIO 号**；旧 XIAO 图纸上的 IO8 / IO3 指 GPIO，不是丝印 D8 / D3。

| 外设 | 信号 | GPIO | 备注 |
|------|------|------|------|
| **LCD** | MOSI / SCK / CS / DC | **GPIO5 / 4 / 6 / 7** | SPI；RST/BL 硬接 3.3V |
| **舵机 左右 (X)** | PWM | **GPIO15** | 3.7g 小舵机；避开 USB 19/20 与 strapping 引脚 |
| **舵机 上下 (Y)** | PWM | **GPIO16** | 9g 大舵机 |
| **功放 NS4168** | DIN / BCLK / LRC | **GPIO40 / 41 / 42** | I2S → 2011 喇叭；SD=GPIO45 高电平使能 |
| **麦克风** | PDM CLK / DATA | **GPIO1 / GPIO2** | 主控板板载（聆麦 LMD2718T271） |
| **舵机电源** | 5V / GND | 独立 5V≥1A | 与逻辑共地 |

引脚宏见 [`firmware/deskbot_config.h`](firmware/deskbot_config.h)；摄像头 8-bit 并口 + SCCB 引脚见 [`firmware/camera.cpp`](firmware/camera.cpp)。

---

## 许可证

| 范围 | 协议 | 文件 |
|------|------|------|
| 硬件设计（[`mechanical/`](mechanical/)） | CERN-OHL-S-2.0 | [`mechanical/LICENSE`](mechanical/LICENSE) |
| 软件（[`firmware/`](firmware/) 等） | GNU GPL v3.0 | [`firmware/LICENSE`](firmware/LICENSE) |
