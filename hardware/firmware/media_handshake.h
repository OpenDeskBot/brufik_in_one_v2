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
  uint32_t claim_ms = 0;
  uint32_t mic = 0;
  uint32_t camera_ms = 0;
  bool raw = false;
  bool half_duplex = false;
  bool absent = false;
};
// Unsigned subtraction is safe across the 32-bit millis() rollover.
inline uint32_t claim_seconds(uint32_t now, uint32_t deadline) {
  const uint32_t left = deadline - now;
  return left > 60000 ? 0 : (left + 999) / 1000;
}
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
  if (!doc["absent"].is<bool>()) return false;
  next.absent = doc["absent"];
  next.mic = doc["mic"];
  next.camera_ms = doc["camera_ms"];
  next.raw = doc["barge_pcm"];
  // Servers predating duplex selection omit the field.
  const char* duplex = doc["duplex"] | "full";
  if (!doc["duplex"].isNull() && !doc["duplex"].is<const char*>()) return false;
  if (strcmp(duplex, "full") && strcmp(duplex, "half")) return false;
  next.half_duplex = !strcmp(duplex, "half");
  if ((next.conversation == Conversation::ready) != (next.mic != 0) ||
      (next.raw && !next.mic) ||
      (next.absent && !next.camera_ms) ||
      (next.camera_ms && (next.camera_ms < 250 || next.camera_ms > 4000))) return false;
  if (!doc["claim_code"].isNull()) {
    if (!doc["claim_code"].is<uint32_t>()) return false;
    next.claim_code = doc["claim_code"];
    if (!doc["claim_ms"].is<uint32_t>()) return false;
    next.claim_ms = doc["claim_ms"];
    if (next.claim_code < 100000 || next.claim_code > 999999 ||
        !next.claim_ms || next.claim_ms > 60000 ||
        next.conversation != Conversation::disabled || next.camera_ms) return false;
  }
  out = next;
  return true;
}
}  // namespace media_wire
