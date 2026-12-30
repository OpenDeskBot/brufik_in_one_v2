#include "media_wire.h"
#include "mic.h"
#include "usb_bench.h"
#include "usb_trace_filter.h"

#include "audio_frontend_esp_sr.h"
#include "deskbot_config.h"
#include "logger.h"
#include "utils/utils.h"
#include "ws_transport.h"

#include <ESP_I2S.h>
#include <atomic>
#include <esp_heap_caps.h>
#include <math.h>
#include <opus.h>
#include <string.h>

#include "freertos/task.h"

namespace {

constexpr size_t kUplinkBatchFrames = media_wire::kMicBatchFrames;
constexpr size_t kRawPreviewFrameSamples = kMicFrameSamples / 2;
constexpr size_t kUplinkBatchMaxBin = kUplinkBatchFrames * kRawPreviewFrameSamples * 2;
constexpr int kOpusSr = SAMPLE_RATE;
constexpr int kOpusChannels = 1;
constexpr uint32_t kMicTaskStack = 28 * 1024; /* opus_encode alloca；complexity=0 仍建议 ≥32–40KB */
/* Arduino 3.x：legacy driver/i2s.h PDM 在 IDF5 上常读到 0 字节；改走 ESP_I2S。 */
I2SClass s_i2s(I2S_NUM_0);

TaskHandle_t s_task = nullptr;
std::atomic<uint32_t> s_trace_until_ms{0};
uint32_t s_trace_sequence = 0;
uint8_t s_trace_previous_log_level = LOG_LEVEL_WARN;

struct MicTracePacket {
  char magic[8];
  uint32_t sequence;
  uint32_t device_ms;
  uint32_t flags;
  int16_t raw[kMicFrameSamples];
  int16_t uplink[kMicFrameSamples];
  uint32_t checksum;
};
static_assert(sizeof(MicTracePacket) == 1304, "USB trace layout must stay fixed");
struct UsbMicTracePacket {
  char magic[8]; uint32_t sequence,device_ms,flags;
  int16_t raw[kMicFrameSamples/2], uplink[kMicFrameSamples/2];
  uint32_t checksum;
};
static_assert(sizeof(UsbMicTracePacket)==664,"8k diagnostic layout");
usb_trace::Decimator s_trace_raw_filter,s_trace_up_filter;

uint8_t s_batch_bin[kUplinkBatchMaxBin];
size_t s_batch_bin_len = 0;
uint8_t s_batch_count = 0;

OpusEncoder* s_opus_encoder = nullptr;

int16_t s_hpf_prev_in = 0;
float s_hpf_prev_out = 0.0f;

/* 1s 诊断：证明编码/入队是否在持续跑。 */
uint32_t s_stat_encode_ok = 0;
uint32_t s_stat_enq_ok = 0;
uint32_t s_stat_enq_fail = 0;
uint32_t s_stat_gate_ws = 0;
uint32_t s_stat_batch_drop = 0;
unsigned long s_stat_log_ms = 0;

static void task_loop_mic(void* arg);

}  // namespace

bool setup_mic() {
  s_i2s.setPinsPdmRx((int8_t)PDM_MIC_CLK, (int8_t)PDM_MIC_DATA);
  if (!s_i2s.begin(I2S_MODE_PDM_RX, SAMPLE_RATE, I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_MONO)) {
    log_error("[MIC] ESP_I2S PDM_RX begin failed CLK=%d DATA=%d", (int)PDM_MIC_CLK,
              (int)PDM_MIC_DATA);
    return false;
  }
  s_i2s.setTimeout(100);

  int oerr = OPUS_OK;
  s_opus_encoder = opus_encoder_create(kOpusSr, kOpusChannels, OPUS_APPLICATION_VOIP, &oerr);
  if (oerr != OPUS_OK || s_opus_encoder == nullptr) {
    log_error("[MIC] Opus encoder create failed err=%d", oerr);
    s_opus_encoder = nullptr;
    s_i2s.end();
    return false;
  }
  opus_encoder_ctl(s_opus_encoder, OPUS_SET_COMPLEXITY(0));
  opus_encoder_ctl(s_opus_encoder, OPUS_SET_BITRATE(24000));

  log_info("[MIC] setup ok ESP_I2S PDM CLK=%d DATA=%d %uHz opus_encoder ready", (int)PDM_MIC_CLK,
           (int)PDM_MIC_DATA, (unsigned)SAMPLE_RATE);
  return true;
}

bool mic_restart_pdm() {
  /* 相机重 init 会动 GDMA/时钟；PDM 必须重新 begin，否则 read 长期 short/卡住。 */
  s_i2s.end();
  delay(20);
  s_i2s.setPinsPdmRx((int8_t)PDM_MIC_CLK, (int8_t)PDM_MIC_DATA);
  if (!s_i2s.begin(I2S_MODE_PDM_RX, SAMPLE_RATE, I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_MONO)) {
    log_error("[MIC] PDM restart begin failed CLK=%d DATA=%d", (int)PDM_MIC_CLK, (int)PDM_MIC_DATA);
    return false;
  }
  s_i2s.setTimeout(100);
  log_warn("[MIC] PDM restarted after camera");
  return true;
}

void task_setup_mic() {
  if (s_task) {
    return;
  }
  /* 40KB：opus_encode 栈；须在 display 之前创建，并靠缩小 loopTask 腾出内部 RAM。 */
  BaseType_t rc =
      utils_task_create_pinned(task_loop_mic, "mic", kMicTaskStack, nullptr, 6, &s_task, APP_CPU_NUM);
  if (rc != pdPASS) {
    log_error("[MIC] task create failed rc=%d (internal free=%u psram free=%u)", (int)rc,
              (unsigned)heap_caps_get_free_size(MALLOC_CAP_INTERNAL),
              (unsigned)heap_caps_get_free_size(MALLOC_CAP_SPIRAM));
    s_task = nullptr;
  } else {
    log_info("[MIC] task OK stack=%u batch=%u", (unsigned)kMicTaskStack,
             (unsigned)kUplinkBatchFrames);
  }
}

namespace {

size_t opus_encode_frame(const int16_t* pcm, uint8_t* out_buf, size_t out_cap) {
  if (!pcm || !out_buf || out_cap == 0 || !s_opus_encoder) {
    return 0;
  }
  const opus_int32 n =
      opus_encode(s_opus_encoder, pcm, (int)kMicFrameSamples, out_buf, (opus_int32)out_cap);
  if (n < 0) {
    log_warn("[MIC] opus_encode failed: %s", opus_strerror(n));
    return 0;
  }
  return (size_t)n;
}

// Pick one source for the whole 40ms packet. Never send both microphone signals.
void send_to_ws(const int16_t* pcm, const int16_t* raw_pcm, uint32_t mic) {
  static bool raw = false;
  if (!s_batch_count) {
    const bool next = ws_transport_barge_pcm() && audio_frontend_playback_or_tail_active();
    if (raw && !next) opus_encoder_ctl(s_opus_encoder, OPUS_RESET_STATE);
    raw = next;
  }
  if (raw) {
    for (size_t i=0; i<kRawPreviewFrameSamples; ++i) {
      int16_t sample = ((int32_t)raw_pcm[2*i] + raw_pcm[2*i+1]) / 2;
      memcpy(s_batch_bin+s_batch_bin_len, &sample, sizeof(sample));
      s_batch_bin_len += sizeof(sample);
    }
  } else {
    const size_t n = opus_encode_frame(pcm, s_batch_bin+s_batch_bin_len+2, 256);
    if (!n) return;
    media_wire::write16(s_batch_bin+s_batch_bin_len, n);
    s_batch_bin_len += n+2;
    ++s_stat_encode_ok;
  }
  if (++s_batch_count == kUplinkBatchFrames) {
    if (ws_transport_enqueue_mic(s_batch_bin, s_batch_bin_len, mic, raw)) ++s_stat_enq_ok;
    else { ++s_stat_enq_fail; ++s_stat_batch_drop; }
    s_batch_count = 0;
    s_batch_bin_len = 0;
  }
}

void task_loop_mic(void* /*arg*/) {
  MicFrame frame;
  MicTracePacket trace{};
  uint32_t active_mic = 0;
  for (;;) {
    const bool blocked_at_start = ws_transport_mic_blocked();
    size_t bytes_read =
        s_i2s.readBytes(reinterpret_cast<char*>(frame.pcm), kMicFrameSamples * sizeof(int16_t));
    const bool short_rd = bytes_read < kMicFrameSamples * sizeof(int16_t);

    const uint32_t now = millis();
    // Discard the whole frame if it straddles the end of playback.
    const bool blocked = blocked_at_start || ws_transport_mic_blocked();
    const uint32_t mic = blocked ? 0 : ws_transport_mic();
    if (mic != active_mic) {
      s_batch_count = 0;
      s_batch_bin_len = 0;
      enhance_voice_reset();
      if (mic && s_opus_encoder) opus_encoder_ctl(s_opus_encoder, OPUS_RESET_STATE);
      active_mic = mic;
    }
    if (s_stat_log_ms == 0) {
      s_stat_log_ms = now;
    } else if ((now - s_stat_log_ms) >= 1000UL) {
      s_stat_encode_ok = 0;
      s_stat_enq_ok = 0;
      s_stat_enq_fail = 0;
      s_stat_batch_drop = 0;
      s_stat_gate_ws = 0;
      s_stat_log_ms = now;
    }

    if (short_rd) {
      static uint32_t s_last_i2s_err_ms = 0;
      if (s_last_i2s_err_ms == 0 || (uint32_t)(now - s_last_i2s_err_ms) >= 2000u) {
        s_last_i2s_err_ms = now;
        log_warn("[MIC] i2s_read short bytes=%u need=%u", (unsigned)bytes_read,
                 (unsigned)(kMicFrameSamples * sizeof(int16_t)));
      }
      continue;
    }

    // Keep draining PDM and the AFE queues at their normal cadence. In half
    // duplex only silence enters the frontend, never buffered speaker echo.
    if (blocked) memset(frame.pcm, 0, sizeof(frame.pcm));
    int16_t afe_frame[kMicFrameSamples];
    const uint32_t trace_until = s_trace_until_ms.load(std::memory_order_acquire);
    const bool tracing = trace_until && static_cast<int32_t>(trace_until - millis()) > 0;
    if (!blocked) memcpy(trace.raw, frame.pcm, sizeof(trace.raw));
    if (!tracing && trace_until && s_trace_until_ms.exchange(0)) log_set_level(s_trace_previous_log_level);
    int16_t* up_pcm = frame.pcm;
    bool afe_processed = false;
    if (audio_frontend_ready()) {
      if (audio_frontend_submit_mic(frame.pcm, kMicFrameSamples) &&
          audio_frontend_take_output_frame(afe_frame, pdMS_TO_TICKS(20))) {
        up_pcm = afe_frame;
        afe_processed = true;
      }
    }

    if (blocked || ws_transport_mic_blocked()) continue;

    /* 5x+HPF 仅 raw 兜底路径保留（v1 时代为 LMD2718T 低电平设的增益）。
     * AFE 输出已含 afe_linear_gain(5x)，若再套 enhance_voice 就是 25x，
     * 会把 AEC 残留在内的一切抬高 14dB——回声漏音更容易被服务器切句。 */
    if (!afe_processed) {
      if (audio_frontend_playback_or_tail_active()) {
        // Raw fallback has no echo cancellation. Do not amplify the speaker
        // and send it back as a new user; continue feeding AFE for recovery.
        memset(up_pcm, 0, kMicFrameSamples * sizeof(int16_t));
      } else {
        enhance_voice(up_pcm, kMicFrameSamples);
      }
    }
    if (tracing) {
      memcpy(trace.magic, "DBAUD001", sizeof(trace.magic));
      trace.sequence = s_trace_sequence++;
      trace.device_ms = now;  // End of raw microphone capture, before waiting on AFE.
      trace.flags = (afe_processed ? 1U : 0U) |
          (audio_frontend_playback_or_tail_active() ? 2U : 0U);
      memcpy(trace.uplink, up_pcm, sizeof(trace.uplink));
      trace.checksum = 0;
      const auto* bytes = reinterpret_cast<const uint8_t*>(&trace);
      for (size_t i = 0; i < sizeof(trace) - sizeof(trace.checksum); ++i) trace.checksum += bytes[i];
      // Debug capture must not pace audio. A partial USB packet is discarded
      // by the host's magic/checksum parser; sequence gaps become silence.
      if (usb_bench_active()) {
        UsbMicTracePacket compact;
        memcpy(compact.magic,"DBAUD002",8);
        compact.sequence=trace.sequence; compact.device_ms=trace.device_ms; compact.flags=trace.flags;
        s_trace_raw_filter.process(trace.raw,kMicFrameSamples,compact.raw);
        s_trace_up_filter.process(trace.uplink,kMicFrameSamples,compact.uplink);
        const auto* data=reinterpret_cast<const uint8_t*>(&compact);
        compact.checksum=0;
        for(size_t i=0;i<sizeof(compact)-4;++i) compact.checksum+=data[i];
        (void)usb_bench_write(data,sizeof(compact));
      } else (void)Serial.write(bytes, sizeof(trace));
    }
    if (mic) send_to_ws(up_pcm, trace.raw, mic);
    else ++s_stat_gate_ws;
  }
}

}  // namespace

void mic_trace_stop() {
  if (s_trace_until_ms.exchange(0)) log_set_level(s_trace_previous_log_level);
}

void mic_trace_start(uint32_t duration_ms) {
  if (s_trace_until_ms.load(std::memory_order_acquire)) return;
  duration_ms = constrain(duration_ms, 1000U, 60000U);
  s_trace_previous_log_level = global_log_level;
  log_set_level(LOG_LEVEL_NONE);
  if (!usb_bench_active()) Serial.setTxBufferSize(4096);
  s_trace_sequence = 0;
  s_trace_until_ms.store(millis() + duration_ms, std::memory_order_release);
}

void enhance_voice_reset(void) {
  s_hpf_prev_in = 0;
  s_hpf_prev_out = 0.0f;
}

void enhance_voice(int16_t* data, size_t length) {
  constexpr float kAlpha = 0.969f;
  constexpr int kGain = 5;
  if (data == nullptr || length == 0) {
    return;
  }
  for (size_t i = 0; i < length; ++i) {
    const int16_t x = data[i];
    const float y =
        kAlpha * (s_hpf_prev_out + static_cast<float>(x) - static_cast<float>(s_hpf_prev_in));
    s_hpf_prev_in = x;
    s_hpf_prev_out = y;
    data[i] = static_cast<int16_t>(
        constrain(static_cast<int>(lroundf(y * static_cast<float>(kGain))), -32768, 32767));
  }
}
