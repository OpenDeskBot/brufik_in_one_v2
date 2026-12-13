#pragma once

#include <Arduino.h>
#include <stdint.h>
#include "deskbot_config.h"

/** Explicit USB diagnostic, at most 60s; raw and actual uplink PCM pairs. */
void mic_trace_start(uint32_t duration_ms);
void mic_trace_stop();

#define PDM_MIC_CLK DESKBOT_PDM_MIC_CLK
#define PDM_MIC_DATA DESKBOT_PDM_MIC_DATA

static constexpr size_t kMicFrameSamples = 320; /* 20ms @ 16kHz */

struct MicFrame {
  int16_t pcm[kMicFrameSamples];
};

bool setup_mic();
/** 相机 GDMA 重 init 后必须再调：否则 I2S0 PDM 常读空/挂死，表现为不收音。 */
bool mic_restart_pdm();
void task_setup_mic();


void enhance_voice(int16_t* data, size_t length);
void enhance_voice_reset(void);

