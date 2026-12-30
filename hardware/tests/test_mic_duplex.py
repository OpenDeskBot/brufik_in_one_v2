"""Run the ROM microphone loop with deterministic playback and PDM timing."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

FW = Path(__file__).resolve().parents[1] / "firmware"


def section(filename, begin, end):
    source = (FW / filename).read_text()
    start = source.index(begin)
    return source[start:source.index(end, start)]


@unittest.skipUnless(shutil.which("c++"), "native C++ compiler unavailable")
class DuplexTest(unittest.TestCase):
    def test_partial_packets_playback_tail_and_resume(self):
        tail = section("audio_frontend_esp_sr.cpp", "bool vad_playback_or_tail_active()", "void reset_vad_stabilizer()")
        gate = section("ws_transport.cpp", "bool ws_transport_mic_blocked()", "uint32_t ws_transport_camera_ms()")
        loop = section("mic.cpp", "void send_to_ws(", "}  // namespace")
        code = r"""
#include "media_wire.h"
#include "usb_trace_filter.h"
#include <atomic>
#include <cassert>
#include <vector>
constexpr size_t kMicFrameSamples=320, kRawPreviewFrameSamples=160, kUplinkBatchFrames=media_wire::kMicBatchFrames, kUplinkBatchMaxBin=640;
struct MicFrame { int16_t pcm[320]; };
""" + section("mic.cpp", "struct MicTracePacket", "OpusEncoder* s_opus_encoder") + r"""
std::atomic<bool> s_half_duplex{true}, s_speaker_active{false};
std::atomic<uint32_t> s_mic{7}, s_vad_playback_tail_until_ms{0}, s_trace_until_ms{0};
constexpr uint32_t kVadPlaybackTailMs=500;
uint32_t now_ms=0;
bool playing=false;
uint32_t millis(){return now_ms;}
bool speaker_is_speaking(){return playing;}
""" + tail + r"""
bool audio_frontend_playback_or_tail_active(){return vad_playback_or_tail_active();}
""" + gate + r"""
unsigned s_trace_sequence=0, s_stat_encode_ok=0, s_stat_enq_ok=0, s_stat_enq_fail=0;
unsigned s_stat_batch_drop=0, s_stat_gate_ws=0, s_stat_log_ms=0, resets=0;
#define log_warn(...) ((void)0)
#define log_set_level(...) ((void)0)
#define pdMS_TO_TICKS(x) (x)
#define opus_encoder_ctl(...) (++resets)
bool s_opus_encoder=true;
void enhance_voice_reset(){}
void enhance_voice(int16_t*, size_t){}
bool usb_bench_active(){return false;}
void usb_bench_write(const uint8_t*,size_t){}
struct {void write(const uint8_t*,size_t){}} Serial;
bool ws_transport_barge_pcm(){return false;}
std::vector<int> sent;
bool ws_transport_enqueue_mic(const uint8_t* data,size_t n,uint32_t mic,bool raw){
  assert(mic==7 && !raw && n==6 && !ws_transport_mic_blocked());
  sent.push_back(data[2]); sent.push_back(data[5]); return true;
}
size_t opus_encode_frame(const int16_t* pcm,uint8_t* out,size_t){*out=pcm[0];return 1;}
int frame=0, sample=0;
bool audio_frontend_ready(){return true;}
bool audio_frontend_submit_mic(const int16_t* pcm,size_t){
  sample=pcm[0];
  if(frame>=2 && frame<=5) assert(sample==0);
  return true;
}
bool audio_frontend_take_output_frame(int16_t* pcm,int){pcm[0]=sample;return true;}
struct Done{};
struct {
  size_t readBytes(char* dst,size_t count){
    switch (++frame) {
      case 1: break; // half a packet pending
      case 2: playing=true; break; // playback begins during read
      case 3: break; // DMA draining
      case 4: playing=false; s_vad_playback_tail_until_ms=millis()+500; break;
      case 5: now_ms+=500; break; // last frame straddles the deadline
      case 6: case 7: break; // only these two may form the first packet
      case 8: s_half_duplex=false; playing=true; break;
      case 9: break; // full duplex sends even while playing
      default: throw Done{};
    }
    memset(dst,0,count);
    reinterpret_cast<int16_t*>(dst)[0]=frame;
    return count;
  }
} s_i2s;
""" + loop + r"""
int main(){
  now_ms=0x80000010u;
  assert(ws_transport_mic()==7);
  now_ms=UINT32_MAX-200; // tail deadline rolls over
  s_vad_playback_tail_until_ms=now_ms-1000; // previous playback already ended
  try {task_loop_mic(nullptr);} catch(Done&){}
  assert(resets==2);
  assert((sent==std::vector<int>{6,7,8,9}));
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "duplex"
            subprocess.run(["c++", "-std=c++17", "-I" + str(FW), "-x", "c++", "-", "-o", str(binary)],
                           input=code, text=True, check=True)
            subprocess.run([str(binary)], check=True, timeout=5)
