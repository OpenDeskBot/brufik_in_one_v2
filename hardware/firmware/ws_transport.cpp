#include "ws_transport.h"
#include "audio_frontend_esp_sr.h"
#include "device_identity.h"
#include "media_wire.h"
#include "device_bootstrap.h"
#include "server_tls.h"
#include "usb_bench.h"

#include "deskbot_config.h"
#include "face_assets.h"
#include "logger.h"
#include "mic.h"
#include "pb_runtime.h"
#include "speaker.h"
#include "utils/nvs_config_utils.h"
#include "utils/utils.h"

#include <Arduino.h>
#include <WiFi.h>
#include <atomic>
#include <esp_heap_caps.h>
#include <esp_random.h>
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
#include <freertos/task.h>
#include <string.h>

static WsProto s_server_target;
static String s_server_path;

namespace {

WebSocketsClient ws_client;
std::atomic<int> ws_state{static_cast<int>(WsState::kDisconnected)};
std::atomic<bool> s_app_ready{false};
std::atomic<bool> s_barge_pcm{false};
std::atomic<bool> s_half_duplex{false};
std::atomic<uint32_t> s_mic{0}, s_camera_ms{0}, s_claim_code{0}, s_claim_until{0};
std::atomic<media_wire::Conversation> s_conversation{media_wire::Conversation::offline};
std::atomic<bool> s_signed{false};
uint32_t s_connected_ms = 0;
static std::atomic<uint32_t> s_uplink_idx{0}, s_uplink_pts{0}, s_audio_sent{0};

static void reset_session_state() {
  pb_runtime_clear_presence();
  s_mic.store(0);
  s_claim_code.store(0);
  s_camera_ms.store(0);
  s_conversation.store(media_wire::Conversation::offline);
  s_barge_pcm.store(false);
  s_half_duplex.store(false);
  s_app_ready.store(false);
  s_audio_sent=0;
  s_uplink_idx=0; s_uplink_pts=0;
  s_signed=false;
}

static std::atomic<uint32_t> s_ws_session{0};

/** 入队前已编码为基础 JSON+media 或固定格式二进制帧；发送只 sendBIN。 */
struct WsTxItem {
  WsTxType type = WsTxType::kState;
  uint8_t* packed = nullptr;
  size_t packed_len = 0;
  uint32_t session = s_ws_session.load();
  uint32_t mic = 0;
};

static bool s_setup_ok = false;
static bool s_bootstrap_path_ready = false;
static QueueHandle_t s_tx_q = nullptr;
static QueueHandle_t s_control_q = nullptr;
static TaskHandle_t s_task = nullptr;
static std::atomic<bool> s_disconnect_requested{false};
static bool s_session_was_connected = false;
static unsigned long s_connect_attempt_ms = 0;
static unsigned long s_last_reconnect_ms = 0;
static uint8_t s_connect_fail_count = 0;
static constexpr unsigned long RECONNECT_MIN_MS = 500;
static constexpr unsigned long RECONNECT_MAX_MS = 60000;

static constexpr UBaseType_t kTxDepth = 8;
/* WebSockets 收发、ArduinoJson 解析都在 ws_transport 任务。 */
static constexpr uint32_t kTaskStack = 32 * 1024;
/* 与 mic(6) 同级：持续上行时 drain 不能被 mic encode 饿死。 */
static constexpr UBaseType_t kTaskPrio = 6;
static constexpr size_t kMaxRxFrame = 256 * 1024;
static constexpr size_t kMaxTxJson = 16 * 1024;
static constexpr size_t kMaxTxAudioBin = 4 * 1024;

static void ws_tx_free_item(WsTxItem* item) {
  if (!item) {
    return;
  }
  if (item->packed) {
    free(item->packed);
    item->packed = nullptr;
  }
  item->packed_len = 0;
}

static void clear_tx_queue(void) {
  WsTxItem item{};
  while (xQueueReceive(s_tx_q, &item, 0) == pdTRUE) ws_tx_free_item(&item);
  while (xQueueReceive(s_control_q, &item, 0) == pdTRUE) ws_tx_free_item(&item);
}

static bool enqueue_tx(WsTxItem* item) {
  if (!item || !item->packed || item->packed_len == 0) {
    ws_tx_free_item(item);
    return false;
  }
  if (item->session != s_ws_session.load()) { ws_tx_free_item(item); return false; }
  const QueueHandle_t queue = item->type == WsTxType::kState ? s_control_q : s_tx_q;
  if (xQueueSend(queue, item, 0) == pdTRUE) {
    return true;
  }
  log_warn("[WS_TRANSPORT] TX queue full type=%u len=%u", (unsigned)item->type, (unsigned)item->packed_len);
  ws_tx_free_item(item);
  return false;
}

static bool build_tx_item(WsTxType type, const char* json, const uint8_t* bin, size_t bin_len,
                          size_t max_bin, WsTxItem* out) {
  if (!json || !out) {
    return false;
  }
  const size_t n = strlen(json);
  if (n == 0 || n > kMaxTxJson) {
    return false;
  }
  if (bin_len > max_bin || (bin_len > 0 && bin == nullptr)) {
    if (bin_len > max_bin) {
      log_warn("[WS_TRANSPORT] TX bin too large type=%u len=%u max=%u", (unsigned)type,
               (unsigned)bin_len, (unsigned)max_bin);
    }
    return false;
  }
  *out = {};
  out->type = type;
  out->packed = new_packed_bin(json, bin, bin_len, &out->packed_len);
  return out->packed != nullptr;
}

static bool accept_control(uint8_t* payload, size_t length) {
  JsonDocument doc;
  if (length > 512 || deserializeJson(doc, payload, length)) return false;
  if (!s_signed) {
    s_signed = device_sign_hello(ws_client, doc.as<JsonObjectConst>(), "main");
    return s_signed;
  }
  if (device_reset_pending()) {
    return !strcmp(doc["type"] | "", "reset_done") && device_reset_acknowledged(doc["id"] | "");
  }
  media_wire::State state;
  if (!media_wire::decode_state(doc.as<JsonObjectConst>(), state)) return false;
  s_connect_fail_count = 0;
  s_last_reconnect_ms = 0;
  if (!s_app_ready.load()) device_server_connected();
  if (state.claim_code && state.claim_code != s_claim_code.load()) {
    s_claim_until.store(millis() + state.claim_ms);
    s_claim_code.store(state.claim_code);
    pb_runtime_abort_session();
  } else if (!state.claim_code) {
    s_claim_code.store(0);
  }
  pb_runtime_set_idle(state.claim_code ? IdleMode::off : IdleMode::full, state.absent);
  s_half_duplex.store(state.half_duplex);
  s_barge_pcm.store(state.raw && !state.half_duplex);
  s_mic.store(state.mic);
  s_camera_ms.store(state.camera_ms);
  s_conversation.store(state.conversation);
  s_app_ready.store(true);
  return true;
}

static void task_loop_ws_transport(void* /*arg*/) {
  for (;;) {
    if (s_disconnect_requested.exchange(false, std::memory_order_acq_rel)) {
      ws_client.disconnect();
    }
    ws_transport_ensure_connected();
    if (ws_transport_state() != WsState::kDisconnected) ws_client.loop();
    if (ws_transport_state() == WsState::kConnected && !s_app_ready.load() &&
        millis() - s_connected_ms >= 10000) ws_client.disconnect();
    // The server normally restores state first. Never leave a stale code
    // displayed or local idle disabled if the final state packet is delayed.
    if (s_claim_code.load() && !ws_transport_claim_seconds()) {
      s_claim_code.store(0);
      pb_runtime_set_idle(IdleMode::full, false);
    }
    const bool sent = ws_transport_drain_tx();
    /* 空闲让出 CPU，避免同核饿死 WiFi/其它任务；有 TX 或建连中则只 yield。 */
    if (sent || ws_transport_state() == WsState::kConnecting) {
      taskYIELD();
    } else {
      vTaskDelay(pdMS_TO_TICKS(2));
    }
  }
}

}  // namespace

bool setup_ws_transport(void) {
  if (s_setup_ok) {
    log_info("[WS_TRANSPORT] setup already ok");
    return true;
  }

  s_tx_q = xQueueCreate(kTxDepth, sizeof(WsTxItem));
  s_control_q = xQueueCreate(16, sizeof(WsTxItem));
  if (!s_tx_q || !s_control_q) return false;
  ws_client.onEvent([](WStype_t type, uint8_t* payload, size_t length) {
    if (type == WStype_CONNECTED) {
      s_session_was_connected = true;
      reset_session_state();
      ws_state.store(static_cast<int>(WsState::kConnected), std::memory_order_release);
      s_connected_ms = millis();
      s_connect_attempt_ms = 0;
      log_info("[WS_TRANSPORT] connected");
      return;
    }
    if (type == WStype_DISCONNECTED) {
      reset_session_state();
      ws_state.store(static_cast<int>(WsState::kDisconnected), std::memory_order_release);
      s_app_ready.store(false, std::memory_order_release);
      s_connect_attempt_ms = 0;
      log_warn("[WS_TRANSPORT] disconnected");
      return;
    }
    if (type == WStype_TEXT) {
      if (!accept_control(payload, length)) s_disconnect_requested.store(true);
      return;
    }
    if (type == WStype_BIN) {
      if (!s_app_ready || s_claim_code.load() || !payload || !length) return;
      if (length > kMaxRxFrame) {
        log_warn("[WS_TRANSPORT] RX drop oversized len=%u", (unsigned)length);
        return;
      }
      static uint32_t s_last_rx_hand_ms = 0;
      const uint32_t now = millis();
      const uint32_t gap = (s_last_rx_hand_ms == 0) ? 0 : (now - s_last_rx_hand_ms);
      s_last_rx_hand_ms = now;
      log_debug("[PB_LAT] rx_to_pb len=%u gap_ms=%u", (unsigned)length, (unsigned)gap);
      if (!pb_runtime_enqueue_frame(payload, length)) {
        log_warn("[PB_LAT] rx_to_pb DROP (pb not ready or frame_q full) len=%u",
                 (unsigned)length);
      }
      return;
    }

  });
  s_setup_ok = true;
  log_info("[WS_TRANSPORT] setup ok TX depth=%u", (unsigned)kTxDepth);
  return true;
}

bool task_setup_ws_transport(void) {
  if (!s_setup_ok) {
    log_error("[WS_TRANSPORT] task_setup skipped (setup not ok)");
    return false;
  }
  if (s_task) {
    return true;
  }
  BaseType_t rc = utils_task_create_pinned(task_loop_ws_transport, "ws_transport", kTaskStack, nullptr,
                                           kTaskPrio, &s_task, APP_CPU_NUM);
  if (rc != pdPASS) {
    log_error("[WS_TRANSPORT] task create failed rc=%d (internal free=%u)", (int)rc,
              (unsigned)heap_caps_get_free_size(MALLOC_CAP_INTERNAL));
    s_task = nullptr;
    return false;
  }
  log_info("[WS_TRANSPORT] task OK stack=%u prio=%u", (unsigned)kTaskStack, (unsigned)kTaskPrio);
  return true;
}

WsState ws_transport_state(void) {
  return static_cast<WsState>(ws_state.load(std::memory_order_acquire));
}

bool ws_transport_ok(void) {
  return ws_transport_state() == WsState::kConnected;
}

bool ws_transport_barge_pcm() { return s_barge_pcm.load(); }
uint32_t ws_transport_claim_seconds() {
  return s_claim_code.load() ? media_wire::claim_seconds(millis(), s_claim_until.load()) : 0;
}
uint32_t ws_transport_claim_code() { return ws_transport_claim_seconds() ? s_claim_code.load() : 0; }
bool ws_transport_mic_blocked() {
  return s_half_duplex.load() &&
         (speaker_is_speaking() || audio_frontend_playback_or_tail_active());
}
uint32_t ws_transport_mic() {
  const uint32_t mic = s_mic.load();
  return mic && !ws_transport_mic_blocked() ? mic : 0;
}
uint32_t ws_transport_camera_ms() { return s_camera_ms.load(); }
media_wire::Conversation ws_conversation() { return s_conversation.load(); }

bool ws_transport_ready(void) {
  return s_app_ready.load(std::memory_order_acquire);
}

void ws_transport_ensure_connected(void) {
  if (!device_bootstrap_stream_enabled()) return;
  if (!s_bootstrap_path_ready) {
    if (!parse_ws_proto(device_bootstrap_stream_url(),s_server_target)) return;
    s_server_path=build_device_ws_path(s_server_target);
    s_bootstrap_path_ready=true;
  }
  if (WiFi.status() != WL_CONNECTED) {
    ws_state.store(static_cast<int>(WsState::kDisconnected), std::memory_order_release);
    s_connect_attempt_ms = 0;
    return;
  }
  const WsState st = ws_transport_state();
  if (st == WsState::kConnected) {
    return;
  }
  if (s_server_target.host[0] == '\0' || s_server_path.length() == 0) {
    s_connect_attempt_ms = 0;
    return;
  }
  /* connecting：只泵 loop，避免每轮 disconnect+begin 打断连接。 */
  if (st == WsState::kConnecting) {
    if (s_connect_attempt_ms != 0 &&
        (millis() - s_connect_attempt_ms) < (unsigned long)DESKBOT_WS_CONNECT_TIMEOUT_MS) {
      return;
    }
    /* 超时：回到 disconnected，下一轮重新 begin。 */
    ws_state.store(static_cast<int>(WsState::kDisconnected), std::memory_order_release);
    s_connect_attempt_ms = 0;
  }

  /* 指数退避：500ms → 1s → 2s → 4s → 8s → 16s → 32s → 60s */
  unsigned long interval = RECONNECT_MIN_MS << s_connect_fail_count;
  if (interval > RECONNECT_MAX_MS) {
    interval = RECONNECT_MAX_MS;
  }
  const unsigned long now = millis();
  if (s_last_reconnect_ms != 0 && (now - s_last_reconnect_ms) < interval) {
    return; /* 还在退避窗口内，等下一轮 */
  }
  s_last_reconnect_ms = now;
  if (s_connect_fail_count < 8) {
    s_connect_fail_count++;
  }

  ws_client.disconnect();
  ws_transport_new_session();
  log_warn("[WS_TRANSPORT] connect %s://%s:%u%s (retry #%u, backoff %lus)",
           s_server_target.is_wss ? "wss" : "ws",
           s_server_target.host, (unsigned)s_server_target.port, s_server_path.c_str(),
           (unsigned)s_connect_fail_count, (unsigned)(interval / 1000));
  // Only the transport scheduler owns retry timing.
  ws_client.setReconnectInterval(0);
  if (s_server_target.is_wss) {
    server_begin_wss(ws_client,s_server_target,s_server_path.c_str());
  } else {
    ws_client.begin(s_server_target.host, s_server_target.port, s_server_path.c_str());
  }
  ws_client.enableHeartbeat(20000, 8000, 2);
  ws_state.store(static_cast<int>(WsState::kConnecting), std::memory_order_release);
  s_connect_attempt_ms = millis();
}

bool ws_transport_send(const uint8_t* data, size_t len) {
  if (ws_transport_state() != WsState::kConnected) {
    return false;
  }
  if (!data || len == 0) {
    return false;
  }
  if (ws_client.sendBIN(data, len)) {
    return true;
  }
  ws_state.store(static_cast<int>(WsState::kDisconnected), std::memory_order_release);
  log_warn("[WS_TRANSPORT] sendBIN fail → disconnected len=%u", (unsigned)len);
  return false;
}

void ws_transport_on_link_down(const char* why) {
  log_warn("[WS_TRANSPORT] wifi down (%s)", why ? why : "?");
  s_disconnect_requested.store(true, std::memory_order_release);
  ws_state.store(static_cast<int>(WsState::kDisconnected), std::memory_order_release);
  s_app_ready.store(false, std::memory_order_release);
  s_connect_attempt_ms = 0;
  reset_session_state();
}

void ws_transport_on_link_up(void) {
  log_info("[WS_TRANSPORT] wifi up");
  ws_state.store(static_cast<int>(WsState::kDisconnected), std::memory_order_release);
  s_connect_attempt_ms = 0;
}

void ws_transport_new_session(void) {
  s_ws_session++;
  clear_tx_queue();
  s_app_ready.store(false, std::memory_order_release);
  reset_session_state();
  // The first connection has no previous playback to retire. A queued abort
  // here would be consumed just as the renderer starts the local boot face.
  if (s_session_was_connected) {
    pb_runtime_abort_session();
    s_session_was_connected = false;
  }
  log_info("[WS_TRANSPORT] new session=%u", (unsigned)s_ws_session.load());
}

bool ws_transport_enqueue_state(const char* json) {
  if (usb_bench_active()) { usb_bench_emit(json); return true; }
  WsTxItem item{};
  if (!build_tx_item(WsTxType::kState, json, nullptr, 0, 0, &item)) {
    return false;
  }
  return enqueue_tx(&item);
}

bool ws_transport_enqueue_mic(const uint8_t* bin, size_t len, uint32_t mic, bool raw) {
  WsTxItem item;
  if (!mic || mic != ws_transport_mic() || !ws_transport_ok() || !bin || !len || len > kMaxTxAudioBin ||
      (raw && (!s_barge_pcm.load() || len != media_wire::kMicBatchFrames * 320u))) return false;
  item.type=WsTxType::kAudio;
  item.mic=mic;
  item.packed_len=media_wire::kAudioHeader+len;
  item.packed=(uint8_t*)malloc(item.packed_len);
  if (!item.packed) return false;
  media_wire::Audio a;
  a.epoch=mic; a.idx=s_uplink_idx.fetch_add(1);
  a.frames=media_wire::kMicBatchFrames;
  a.duration=a.frames*20; a.pts=s_uplink_pts.fetch_add(a.duration); a.bytes=len;
  media_wire::audio_encode(item.packed,raw ? 4 : 2,a);
  memcpy(item.packed+media_wire::kAudioHeader,bin,len);
  return enqueue_tx(&item);
}

bool ws_transport_drain_tx(void) {
  if (!ws_transport_ok()) {
    clear_tx_queue();
    return false;
  }

  WsTxItem item{};
  const bool control = xQueueReceive(s_control_q, &item, 0) == pdTRUE;
  if (control || xQueueReceive(s_tx_q, &item, 0) == pdTRUE) {
    if (item.session != s_ws_session.load() || (!control && item.mic != ws_transport_mic())) { ws_tx_free_item(&item); return true; }
    const uint32_t t0 = millis();
    const size_t plen = item.packed_len;
    const bool ok = ws_transport_send(item.packed, plen);
    const uint32_t send_ms = millis() - t0;
    if (!ok) {
      log_warn("[WS_TRANSPORT] sendBIN fail type=%u len=%u send_ms=%u", (unsigned)item.type,
               (unsigned)plen, (unsigned)send_ms);
      if (xQueueSendToFront(control ? s_control_q : s_tx_q, &item, 0) != pdTRUE) {
        ws_tx_free_item(&item);
      }
      return false;
    }
    if (!control) ++s_audio_sent;
    ws_tx_free_item(&item);
    return true;
  }
  return false;
}

void ws_transport_print_status() {
  Serial.printf("DESKBOT_LINK version=%s uptime=%lu session=%lu ready=%u mic=%u sent=%lu\n",
                VERSION, (unsigned long)millis(), (unsigned long)s_ws_session.load(),
                (unsigned)ws_transport_ready(), (unsigned)(s_mic.load() != 0),
                (unsigned long)s_audio_sent.load());
}

bool ws_transport_enqueue_ack(const JsonDocument& ack) {
  const uint32_t session=s_ws_session.load();
  const int code=media_wire::ack_code(ack["ack_type"] | "");
  const uint32_t epoch=ack["epoch"] | 0u;
  if (epoch && code>=0 && !usb_bench_active()) {
    WsTxItem item; item.session=session; item.packed_len=media_wire::kAckHeader;
    item.packed=(uint8_t*)malloc(item.packed_len);
    if (!item.packed) return false;
    media_wire::ack_encode(item.packed,epoch,ack["idx"] | 0u,ack["played_ms"] | 0u,
        ack["buffered_ms"] | 0u,ack["device_ms"] | 0u,ack["space"] | 0,
        code,!ack["played_ms"].isNull(),ack["queue_wait_ms"] | 0u);
    return enqueue_tx(&item);
  }
  String json; serializeJson(ack,json);
  return ws_transport_enqueue_state(json.c_str());
}
