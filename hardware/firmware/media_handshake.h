#pragma once
#include <ArduinoJson.h>
#include <stdint.h>
#include <cstring>
#include "local_idle_policy.h"

namespace media_wire {
constexpr int kMediaProfile = 2;
enum class Conversation : uint8_t { offline, connecting, ready, disabled, error };
struct State {
  Conversation conversation = Conversation::offline;
  uint32_t claim_code = 0;
  uint32_t mic = 0;
  uint32_t camera_ms = 0;
  bool raw = false;
  IdleMode idle_mode = IdleMode::off;
  bool absent = false;
};
inline bool decode_state(JsonObjectConst doc, State& out) {
  if (strcmp(doc["type"] | "", "state") || !doc["mic"].is<uint32_t>() ||
      !doc["camera_ms"].is<uint32_t>() || !doc["barge_pcm"].is<bool>()) return false;
  const char* name = doc["conversation"] | "";
  State next;
  if (!strcmp(name, "ready")) next.conversation = Conversation::ready;
  else if (!strcmp(name, "connecting")) next.conversation = Conversation::connecting;
  else if (!strcmp(name, "disabled")) next.conversation = Conversation::disabled;
  else if (!strcmp(name, "error")) next.conversation = Conversation::error;
  else return false;
  const char* idle = doc["idle_mode"] | "";
  if (!strcmp(idle, "full")) next.idle_mode = IdleMode::full;
  else if (!strcmp(idle, "face")) next.idle_mode = IdleMode::face;
  else if (strcmp(idle, "off")) return false;
  if (!doc["absent"].is<bool>()) return false;
  next.absent = doc["absent"];
  next.mic = doc["mic"];
  next.camera_ms = doc["camera_ms"];
  next.raw = doc["barge_pcm"];
  if ((next.conversation == Conversation::ready) != (next.mic != 0) ||
      (next.raw && !next.mic) ||
      (next.absent && (!next.camera_ms || next.idle_mode == IdleMode::off)) ||
      (next.camera_ms && (next.camera_ms < 250 || next.camera_ms > 4000))) return false;
  if (!doc["claim_code"].isNull()) {
    if (!doc["claim_code"].is<uint32_t>()) return false;
    next.claim_code = doc["claim_code"];
    if (next.claim_code < 10000000 || next.claim_code > 99999999 ||
        next.conversation != Conversation::disabled || next.camera_ms || next.idle_mode != IdleMode::off) return false;
  }
  out = next;
  return true;
}
}  // namespace media_wire
