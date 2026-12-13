#pragma once
#include <atomic>
#include <cstdint>

enum class IdleMode : uint8_t { off, face, full };

// The WS task only updates these inputs. The PB task owns the playback timers.
struct IdleSettings {
  std::atomic<IdleMode> mode{IdleMode::off};
  std::atomic<uint32_t> empty_since{0};
  void observe_empty(uint32_t now, bool empty) {
    if (!empty) empty_since.store(0);
    else if (!empty_since.load()) empty_since.store(now ? now : UINT32_MAX);
  }
};


// Monotonic, wrap-safe inactivity policy; the PB owner performs all dispatch.
struct LocalIdlePolicy {
  uint32_t last_command=0,last_idle=0,last_speech=0;
  bool open_response=false;
  bool detector_ready=false,user_speaking=false,heard_speech=false;
  uint32_t last_motion=0;
  bool moved=false, napping=false;
  IdleMode selected=IdleMode::off;
  bool interrupted(const IdleSettings& settings) const {
    return stop_for_attention() || selected!=settings.mode.load() ||
        (napping && !settings.empty_since.load());
  }
  bool allow_motion(uint32_t now) const {
    return selected==IdleMode::full && !napping && (!moved || now-last_motion>=60000u);
  }
  bool nap_due(uint32_t now, uint32_t empty_since) const {
    constexpr uint32_t quiet=180000u;
    return empty_since && now-empty_since>=quiet && now-last_command>=quiet &&
        (!heard_speech || now-last_speech>=quiet);
  }
  void command(uint32_t now){last_command=now;}
  void observe_speech(uint32_t now,bool ready,bool speaking) {
    detector_ready=ready;
    user_speaking=ready && speaking;
    if(user_speaking){last_speech=now;heard_speech=true;}
  }
  // Without usable VAD, don't start movements that cannot yield to speech.
  bool stop_for_attention() const {return !detector_ready || user_speaking;}
  bool due(uint32_t now,uint32_t after,uint32_t repeat,bool busy) const {
    return !stop_for_attention() && !open_response && !busy &&
        now-last_command>=after && now-last_idle>=repeat &&
        (!heard_speech || now-last_speech>=after);
  }
};
