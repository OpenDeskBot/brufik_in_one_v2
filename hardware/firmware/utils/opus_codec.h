#pragma once

#include <stddef.h>
#include <stdint.h>
#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

/**
 * 下行 Opus 解码（loopTask）。上行 encode 见 mic.cpp。
 */
void opus_codec_decode_reset(void);

/** 一帧 PCM 样点数（20 ms @ sample_rate）。 */
size_t opus_codec_frame_samples(int sample_rate);
/** 解码缓冲容量：frames 帧。单帧传 frames=1。 */
size_t opus_codec_decode_out_cap(int sample_rate, uint16_t frames);

/** Opus batch：重复 [u16be len][opus bytes]。返回总样点数，失败 0。 */
size_t opus_codec_decode_batch(const uint8_t* payload, size_t len, int sample_rate,
                               uint16_t frames, int16_t* out_pcm, size_t out_cap_samples);

#ifdef __cplusplus
}
#endif
