#pragma once

#include <ArduinoJson.h>
#include "media_wire.h"

namespace media_wire {
inline bool offers_profile(JsonObjectConst ready) {
  return ready["media_profile"].is<int>() && ready["media_profile"].as<int>() == kMediaProfile;
}

inline void device_hello(JsonDocument& hello, bool profile, uint32_t boot_id, const char* anim_version) {
  hello["type"] = "device_hello";
  hello["boot_id"] = boot_id;
  hello["anim_version"] = anim_version;
  JsonArray caps = hello["capabilities"].to<JsonArray>();
  if (profile) {
    hello["media_profile"] = kMediaProfile;
  } else {
    for (const char* name : {"pb_stream_v1", "pb_epoch_v1", "pb_playback_progress_v1",
                             "pb_compact_v1", "audio_bin_v1", "ack_bin_v1"}) caps.add(name);
  }
  for (const char* name : {"raw_preview_pcm_v1", "anim_id_v1", "phoneme_id_v1", "anim_frame_id_v1",
                           "pcm_lipsync_v1", "local_face_pack_v1", "face_pack_restart_v1",
                           "local_idle_v1", "rom_tools_v1", "image_rgb565_v1"}) caps.add(name);
}

}  // namespace media_wire
