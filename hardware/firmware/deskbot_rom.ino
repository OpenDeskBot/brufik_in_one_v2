// Deskbot — XIAO ESP32S3 Sense：摄像头 + pb + 音频 + 显示屏 + 舵机
#include <WiFi.h>
#include <esp_system.h>
#include "usb_bench.h"
#include "camera.h"
#include "camera_ws_transport.h"
#include "camera_tls_memory.h"
#include "deskbot_config.h"
#include "wifi_provision.h"
#include "display.h"
#include "speaker.h"
#include "mic.h"
#include "local_idle_policy.h"
#include "pb_runtime.h"
#include "ws_transport.h"
#include "head.h"
#include "cmd.h"
#include "audio_frontend_esp_sr.h"
#include "logger.h"
#include "task_trace.h"
#include "utils/utils.h"
#include "utils/nvs_config_utils.h"
#include "boot_guide.h"
#include "device_bootstrap.h"
#include "device_identity.h"

/* loopTask 只做 cmd / wifi maintain / yield；Opus encode 在 mic、decode 在 pb_runtime。
 * 覆盖弱符号 getArduinoLoopTaskStackSize（platformio.ini 另有 -DARDUINO_LOOP_STACK_SIZE）。 */
size_t getArduinoLoopTaskStackSize() {
  return 8 * 1024;
}

static void on_wifi_link_down() {
  ws_transport_on_link_down("wifi lost");
  camera_ws_transport_on_link_down();
}

static void on_wifi_link_up() {
  ws_transport_on_link_up();
  camera_ws_transport_on_link_up();
}

void setup() {
  Serial.setTxBufferSize(2048); // Bounded diagnostic snapshots without blocking playback.
  Serial.begin(115200);
  // USB debug logging must never pace playback when no host drains the CDC
  // buffer. HWCDC otherwise retries 20 * 100ms per write under backpressure.
  Serial.setTxTimeoutMs(0);
  // 首先向双轴写入配置中位；机械归中与亮屏、USB 枚举并行。
  if (!camera_tls_memory_init()) log_error("[BOOT] TLS allocator setup failed");
  const bool identity_ready = device_identity_init();
  setup_head();
  setup_display();
  boot_guide_show_eyes();
  Serial.flush();
  /* USB CDC 在 ESP32-S3 上 !Serial 永远为 false，用固定 delay 等待监视器连接。
   * 3s 足够 Linux/macOS 完成 USB CDC 枚举并让 flash_rom.sh 启动监视器。
   * 独立运行（无 USB）时同样只多等 3s，不影响正常功能。 */
  delay(3000);
  Serial.printf("DESKBOT_BOOT version=%s reset_reason=%d\n", VERSION, (int)esp_reset_reason());
  if (!identity_ready) log_error("[BOOT] device key unavailable");
  log_set_level(LOG_LEVEL_WARN);
  if (!setup_usb_bench()) { log_error("[USB] allocation failed"); return; }
  log_info("Initializing Deskbot...");
  log_info("[BOOT] device_id=%s", get_device_id());

  /* ---- 阶段 A：先验证相机（RGB565），再释放 GDMA，避免 I2S/WiFi 期间卡死 ----
   * 本机 JPEG 硬件编码不可用；setup_camera 内用 RGB565 + frame2jpg。
   * ESP32-S3：相机 GDMA 在 WiFi STA 连接时若仍在跑，会整机挂死。 */
  static bool s_camera_ok = false;
  const bool camera_probed = !usb_bench_active() && setup_camera();
  if (camera_probed) {
    camera_deinit();
    log_warn("[CAMERA] suspended for i2s/wifi (will reinit after STA)");
  } else {
    log_warn("[BOOT] Camera absent or failed — continuing without camera");
  }

  setup_FFat();
  if (!device_resume_reset()) {
    boot_guide_server_result(false, "Reset failed. Restart");
    return;
  }
  setup_mic();
  setup_speaker();
  /* ESP-SR AFE（AEC/NS/AGC/VAD）：失败不致命，mic 自动退回原始帧。 */
  audio_frontend_setup();

  if (usb_bench_active()) {
    // Explicit audio bench mode: no camera/Wi-Fi/server boot dependency.
    task_setup_speaker();
    if (!setup_pb_runtime()) return;
    task_setup_display();
    task_setup_head();
    task_setup_mic();
    if (!task_setup_pb_runtime()) return;
    log_set_level(LOG_LEVEL_NONE);
    task_setup_usb_bench();
    return;
  }

  log_info("[BOOT] device_id=%s version=%s", get_device_id(), VERSION);

  wifi_provision_wait_for_connection();
  wifi_provision_set_link_handlers(on_wifi_link_down, on_wifi_link_up);
  if (!setup_device_bootstrap() || !task_setup_device_bootstrap()) {
    log_error("[BOOT] HTTP bootstrap task unavailable");
    return;
  }

  /* ---- 阶段 B：云服务器连接（屏幕引导）----
   * 先建 pb 帧队列，避免 WS ready 后下行帧因 pb 未 setup 被丢。
   * pb 任务必须在 display/head 队列就绪后再启动，否则 attention SLEEP 会对空 queue 断言。 */
  task_setup_speaker();
  /* mic 任务延后到相机重 init 之后再起，避免 GDMA 把 I2S0 PDM 冲掉。 */
  if (!setup_pb_runtime()) {
    log_error("[BOOT] pb_runtime setup failed");
  }
  pb_runtime_set_idle(IdleMode::full, false);  // 本机自主待机，配对界面除外
  if (!setup_ws_transport()) {
    log_error("[BOOT] ws_transport setup failed");
    boot_guide_server_result(false, "初始化失败");
    delay(1200);
  } else if (!task_setup_ws_transport()) {
    log_error("[BOOT] ws_transport task_setup failed");
    boot_guide_server_result(false, "任务启动失败");
    delay(1200);
  } else {
    (void)boot_guide_wait_ws_ready(DESKBOT_WS_CONNECT_TIMEOUT_MS);
  }

  /* WiFi 后重新初始化相机。 */
  if (camera_probed) {
    s_camera_ok = setup_camera();
    if (!s_camera_ok) {
      log_warn("[BOOT] Camera reinit after WiFi failed");
    }
  }
  /* 无论相机成败：只要走过相机路径，PDM 都重挂一次更稳。 */
  if (!mic_restart_pdm()) {
    log_error("[BOOT] mic PDM restart failed");
  }
  task_setup_mic();

  /* ---- 阶段 C：执行器就绪后再启动 pb 泵 / camera 上行 ---- */
  task_setup_display();
  task_setup_head();
  if (!task_setup_pb_runtime()) {
    log_error("[BOOT] pb_runtime task_setup failed");
  }

  if (s_camera_ok) {
    if (setup_camera_ws_transport() && task_setup_camera_ws_transport()) {
      task_setup_camera();
    } else {
      log_error("[BOOT] camera websocket startup failed");
    }
  } else {
    log_warn("[BOOT] Skipping camera uplink (no camera)");
  }

  log_info("[BOOT] firmware=%s %s %s", VERSION, __DATE__, __TIME__);
  char ws_url[server_endpoint::kUrlCapacity];
  deskbot_ws_format_active_url(ws_url, sizeof(ws_url));
  log_info("[BOOT] device_id=%s ws=%s version=%s", get_device_id(), ws_url, VERSION);
  log_info("PSRAM size=%u free=%u", (unsigned)ESP.getPsramSize(), (unsigned)ESP.getFreePsram());

  log_info("%s is Ready. http://%s", PRODUCT_NAME, WiFi.localIP().toString().c_str());
  log_warn("[BOOT] ready device=%s ws=%s wifi_ip=%s",
           get_device_id(), ws_url, WiFi.localIP().toString().c_str());
  log_set_level(LOG_LEVEL_WARN);
}

void loop() {
  if (usb_bench_active()) { delay(1); return; }
  device_identity_poll();
  handle_cmd();
  wifi_provision_maintain();
  log_task_tick();
  // Audio, WS, rendering and motion have their own tasks. yield() keeps this
  // low-priority polling loop runnable and burns the remaining core budget.
  // One millisecond bounds command/portal polling without starving Idle1.
  delay(1);
}
