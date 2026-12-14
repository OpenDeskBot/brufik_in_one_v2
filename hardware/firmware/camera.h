#pragma once

#include <stddef.h>
#include <stdint.h>

/** 初始化摄像头（OV3660 模组，esp_camera 上电自动识别）。失败返回 false，此时勿调用 task_setup_camera。 */
bool setup_camera();

/** 释放相机驱动（幂等）；用于启动诊断后的二次 init。 */
void camera_deinit();

/** 创建 camera_task：按自适应间隔抓帧并提交给独立 camera WS。 */
bool task_setup_camera();

/**
 * 条件满足时抓一帧 JPEG，直接交给相机连接。
 * @return true 时 *packed 由调用方 free。
 */
bool camera_try_capture_jpeg(uint8_t** packed, size_t* packed_len);
