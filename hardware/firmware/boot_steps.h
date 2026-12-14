#pragma once

#include "media_handshake.h"

namespace boot_steps {
enum class Status : uint8_t { pending, working, ok, error, timeout, off, skipped };

inline const char* label(Status value) {
  switch (value) {
    case Status::working: return "...";
    case Status::ok: return "OK";
    case Status::error: return "ERROR";
    case Status::timeout: return "Timeout";
    case Status::off: return "OFF";
    case Status::skipped: return "SKIP";
    default: return "-";
  }
}

struct Steps {
  Status config = Status::pending;
  Status voice = Status::pending;
  Status video = Status::pending;
  bool operator==(const Steps& other) const {
    return config == other.config && voice == other.voice && video == other.video;
  }
};

inline Status voice_state(media_wire::Conversation conversation, bool expired) {
  using media_wire::Conversation;
  switch (conversation) {
    case Conversation::ready: return Status::ok;
    case Conversation::disabled: return Status::off;
    case Conversation::error: return Status::error;
    default: return expired ? Status::timeout : Status::working;
  }
}

inline Steps connections(int http_status, bool voice_started, bool received_state,
                         media_wire::Conversation conversation, bool expired) {
  const Status waiting = expired ? Status::timeout : Status::working;
  if (http_status != 200) {
    const bool timeout = http_status == 408 || http_status == 504 || http_status == -3;
    const Status result = !http_status ? waiting : timeout ? Status::timeout : Status::error;
    const Status next = result == Status::working ? Status::pending : Status::skipped;
    return {result, next, next};
  }
  const Status voice = !voice_started ? Status::error :
                       received_state ? voice_state(conversation, expired) : waiting;
  return {Status::ok, voice, !received_state && voice != Status::working
                                 ? Status::skipped : Status::pending};
}

inline Status video(bool enabled, Status startup, bool ready, bool expired) {
  if (!enabled) return Status::off;
  if (startup == Status::error) return Status::error;
  if (startup == Status::ok && ready) return Status::ok;
  return expired ? Status::timeout : Status::working;
}
} // namespace boot_steps
