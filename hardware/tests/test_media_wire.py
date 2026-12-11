"""Cross-language envelope vectors and strict C++ bounds checks."""

import json
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

FW = Path(__file__).resolve().parents[1] / "firmware"


class MediaWireTest(unittest.TestCase):
    @unittest.skipUnless((FW.parent / ".pio/libdeps/seeed_xiao_esp32s3/ArduinoJson/src").is_dir(),
                         "host ArduinoJson unavailable")
    def test_device_hello_for_new_and_legacy_offers(self):
        code = r"""
#include "media_handshake.h"
#include <iostream>
int main() {
  for (const char* offer : {R"({"type":"ready","media_profile":1})", R"({"type":"ready"})",
                            R"({"type":"ready","media_profile":2})"}) {
    JsonDocument ready, hello;
    if (deserializeJson(ready, offer)) return 1;
    media_wire::device_hello(hello, media_wire::offers_profile(ready.as<JsonObjectConst>()), 8765, "face123");
    std::string json;
    serializeJson(hello, json);
    std::cout << json << std::endl;
  }
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "hello"
            includes = FW.parent / ".pio/libdeps/seeed_xiao_esp32s3/ArduinoJson/src"
            subprocess.run(["c++", "-std=c++17", "-I" + str(FW), "-I" + str(includes),
                            "-x", "c++", "-", "-o", str(binary)], input=code, text=True, check=True)
            modern, legacy, unknown = [
                json.loads(line) for line in subprocess.check_output([str(binary)], text=True).splitlines()
            ]
        core = {"pb_stream_v1", "pb_epoch_v1", "pb_playback_progress_v1",
                "pb_compact_v1", "audio_bin_v1", "ack_bin_v1"}
        assert modern["media_profile"] == 1 and "media_profile" not in legacy
        assert core.isdisjoint(modern["capabilities"])
        assert set(legacy["capabilities"]) == core.union(modern["capabilities"])
        assert legacy == unknown
        assert modern["boot_id"] == legacy["boot_id"] == 8765
        assert modern["anim_version"] == legacy["anim_version"] == "face123"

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
