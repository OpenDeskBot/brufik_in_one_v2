#pragma once

#include <Arduino.h>
#include <stdint.h>
#include "deskbot_config.h"
#include "pb_model.h"
#include "audio_lipsync.h"

#define MAX98357_LRC DESKBOT_ROM_MAX98357_LRC
#define MAX98357_BCLK DESKBOT_ROM_MAX98357_BCLK
#define MAX98357_DIN DESKBOT_ROM_MAX98357_DIN
#define MAX98357_SD DESKBOT_ROM_MAX98357_SD
#define MAX98357_GAIN DESKBOT_ROM_MAX98357_GAIN

#ifndef SPEAKER_QUEUE_DEPTH
#define SPEAKER_QUEUE_DEPTH DESKBOT_PB_EXECUTOR_QUEUE_DEPTH
#endif

void setup_speaker();
void task_setup_speaker();

bool speaker_is_speaking();
void speaker_set_volume(int vol_0_100);
int speaker_get_volume(void);

/** HTTP 拉 WAV 并入队播放。 */
bool speaker_play_url(const char* url);

/** 提交 PB 结束标记，由播放任务排空已入队音频。 */
bool speaker_end_pb_audio();

/** 入队一块 pb_audio（opus/s16le）；成功则所有权交 speaker_task。 */
bool speaker_submit_pb_audio_owned(pb_audio* audio);

/**
 * 打断：置 need_cancel，再队尾入队 type=cancel。
 * poll_cancel 丢弃 cancel 之前的旧任务并清 DMA；正在写的一小块 PCM 仍会写完。
 */
void speaker_abort();

/** 当前任务是否已执行完毕（kEndOfTask 已出队）。 */
bool speaker_task_done();
/** 入队 kEndOfTask 标记；task_loop 处理后 speaker_task_done() 为 true。 */
void speaker_signal_task_done();
/** 直接设置完成标志（cancel 场景，不走队列）。 */
void speaker_set_task_done_flag();

/** xQueue 缓冲深度（供 pb 回压 / ack）。 */
unsigned speaker_input_queue_depth();

/** Continuous PB telemetry: completed I2S DMA content clock (not an acoustic measurement). */
uint32_t speaker_buffered_ms();
void speaker_note_credit_progress(uint32_t epoch, uint32_t played);
int32_t speaker_timeline_ms(uint32_t epoch);
bool speaker_cancel_pending();

/** Actual completed DMA period; UNKNOWN uses RMS opening, no TTS labels. */
audio_lipsync::Frame speaker_mouth_frame();
String speaker_status_json();
