"""Cross-language envelope vectors and strict C++ bounds checks."""

import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

FW = Path(__file__).resolve().parents[1] / "firmware"


class MediaWireTest(unittest.TestCase):
    @unittest.skipUnless((FW.parent / ".pio/libdeps/seeed_xiao_esp32s3/ArduinoJson/src").is_dir(),
                         "host ArduinoJson unavailable")
    def test_state_requires_an_unambiguous_mic_gate(self):
        code = r"""
#include "media_handshake.h"
#include "reset_confirmation.h"
#include <cassert>
int main() {
  ResetConfirmation confirm;
  assert(!confirm.consume(0, "10000000"));
  assert(confirm.begin(1, 0)==10000000);
  assert(!confirm.consume(60001, "10000000"));
  assert(confirm.begin(0xfffffff0, 1234)==10001234);
  assert(!confirm.consume(1, "10001234X"));
  assert(confirm.consume(2, "10001234"));
  assert(!confirm.consume(3, "10001234"));
  confirm.begin(100, 0);
  for(int i=0;i<5;++i) assert(!confirm.consume(101, ""));
  assert(!confirm.consume(102, "10000000"));
  JsonDocument doc;
  media_wire::State state;
  auto decode = [&]() { return media_wire::decode_state(doc.as<JsonObjectConst>(), state); };
  doc["type"]="ready";
  assert(!decode());
  doc["type"]="state";
  doc["conversation"]="disabled"; doc["mic"]=0; doc["camera_ms"]=0; doc["barge_pcm"]=false;
  assert(!decode());
  doc["absent"]=false;
  assert(decode() && !state.mic && !state.camera_ms);
  doc["idle_mode"]="off";  // Server settings cannot switch off local idle.
  assert(decode());
  doc["claim_code"]=123456;
  assert(!decode());
  doc["claim_ms"]=60000;
  assert(decode() && state.claim_code==123456 && state.claim_ms==60000);
  assert(media_wire::claim_seconds(5,60005)==60);
  assert(media_wire::claim_seconds(60004,60005)==1);
  assert(media_wire::claim_seconds(60005,60005)==0);
  assert(media_wire::claim_seconds(60006,60005)==0);
  assert(media_wire::claim_seconds(UINT32_MAX-499,500)==1);
  doc["claim_ms"]=60001;
  assert(!decode());
  doc["claim_ms"]=0;
  assert(!decode());
  doc["claim_ms"]=59999;
  doc["claim_code"]=88888888;
  assert(!decode());
  doc["claim_code"]=123;
  assert(!decode());
  doc["claim_code"]=123456; doc["camera_ms"]=500;
  assert(!decode());
  doc["camera_ms"]=0; doc.remove("claim_code"); doc.remove("claim_ms");
  doc["idle_mode"]="face";
  assert(decode());
  doc["absent"]=true;
  assert(!decode());
  doc["absent"]=false;
  doc["mic"]=2;
  assert(!decode());
  doc["conversation"]="ready"; doc["barge_pcm"]=true; doc["camera_ms"]=500;
  assert(decode() && state.mic==2 && state.raw && state.camera_ms==500 && !state.half_duplex);
  doc["duplex"]="half";
  assert(decode() && state.half_duplex && state.mic==2);
  doc["duplex"]="invalid";
  assert(!decode() && state.half_duplex);
  doc["duplex"]=true;
  assert(!decode());
  doc["duplex"]="full";
  assert(decode() && !state.half_duplex);
  doc["duplex"]="half";
  assert(decode() && state.half_duplex);
  doc.remove("duplex");
  assert(decode() && !state.half_duplex);
  doc["absent"]=true; doc["idle_mode"]="full";
  assert(decode() && state.absent);
  doc["absent"]=false;
  doc["camera_ms"]=1;
  assert(!decode());
  doc["mic"]=0; doc["camera_ms"]=0;
  assert(!decode());
  doc["conversation"]="error";
  assert(!decode());
  doc["barge_pcm"]=false;
  assert(decode() && !state.mic && !state.raw);
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "hello"
            includes = FW.parent / ".pio/libdeps/seeed_xiao_esp32s3/ArduinoJson/src"
            subprocess.run(["c++", "-std=c++17", "-I" + str(FW), "-I" + str(includes),
                            "-x", "c++", "-", "-o", str(binary)], input=code, text=True, check=True)
            subprocess.run([str(binary)], check=True)

    def test_cpp_matches_python_vectors_and_rejects_bad_headers(self):
        audio = (
            struct.pack("!2sBBIIIHHI", b"DB", 1, 1, 0x12345678, 3, 240, 80, 4, 3)
            + b"abc"
        )
        ack = struct.pack(
            "!2sBBIIIIIHBBI", b"DB", 1, 3, 0x12345678, 3, 240, 80, 4567, 12, 5, 1, 17
        )
        code = r"""
#include "media_wire.h"
#include <cassert>
#include <cstring>
using namespace media_wire;
int main() {
  uint8_t wire[]={AUDIO};
  uint8_t expected_ack[]={ACK};
  StreamCredits credits;
  credits.add(100);
  assert(!credits.due(199) && credits.due(200));
  credits.clear();
  credits.add(0xffffffffu);
  assert(!credits.due(0) && credits.due(99));
  credits.add(1);
  assert(credits.due(1));
  credits.clear();
  assert(!credits.due(300));
  Audio a;
  assert(audio_decode(wire,sizeof(wire),a));
  assert(a.epoch==0x12345678 && a.idx==3 && a.pts==240 && a.duration==80 && a.frames==4 && a.bytes==3);
  uint8_t encoded[24]; audio_encode(encoded,1,a);
  assert(std::memcmp(encoded,wire,24)==0);
  for (size_t i=0;i<sizeof(wire);++i) assert(!audio_decode(wire,i,a));
  wire[2]=2; assert(!audio_decode(wire,sizeof(wire),a)); wire[2]=1;
  wire[3]=2; assert(!audio_decode(wire,sizeof(wire),a)); wire[3]=1;
  write32(wire+4,0); assert(!audio_decode(wire,sizeof(wire),a)); write32(wire+4,1);
  write32(wire+8,0); assert(!audio_decode(wire,sizeof(wire),a)); write32(wire+8,1);
  write32(wire+20,kMaxMedia+1); assert(!audio_decode(wire,sizeof(wire),a));
  uint8_t ack[32]; ack_encode(ack,0x12345678,3,240,80,4567,12,5,true,17);
  assert(std::memcmp(ack,expected_ack,32)==0);
  assert(ack_code("pb_progress")==5 && ack_code("pb_credit")==2 && ack_code("bad")==-1);
}
""".replace("AUDIO", ",".join(map(str, audio))).replace("ACK", ",".join(map(str, ack)))
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "wire.cpp"
            binary = Path(tmp) / "wire"
            source.write_text(code)
            subprocess.run(
                [
                    "c++",
                    "-std=c++17",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-I" + str(FW),
                    str(source),
                    "-o",
                    str(binary),
                ],
                check=True,
            )
            subprocess.run([str(binary)], check=True)
