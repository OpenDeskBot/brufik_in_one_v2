#pragma once

#include <stddef.h>
#include <stdint.h>

#include <WebSocketsClient.h>

#include "utils/utils.h"

/* ========== 开机引导 UI ========== */

/** 配网引导页。countdown_sec >= 0 显示剩余秒；-1 表示已连入、倒计时暂停。 */
void boot_guide_provision_show(const char* ap_ssid, const char* portal_url, int countdown_sec);

void boot_guide_wifi_connecting(const char* ssid);
void boot_guide_wifi_on_connected(const char* ssid, const char* ip);
void boot_guide_wifi_result(bool ok, const char* ssid, const char* detail);

void boot_guide_server_result(bool ok, const char* detail);

/** 上电首屏：两道青色眼缝。 */
void boot_guide_show_eyes();

/** Setup owns the screen until the display task starts. */
void boot_guide_wait_ws_ready(unsigned timeout_ms, bool voice_started);
void boot_guide_camera_started(bool ok);
/** Runs only on the display task and yields to playback. */
void boot_guide_finish_video(unsigned timeout_ms);

/* ========== 当前云服务器（builtin + NVS）========== */

void deskbot_ws_format_builtin_url(char* buf, size_t buf_sz);

void deskbot_ws_format_active_url(char* buf, size_t buf_sz);

void boot_guide_confirm_reset(uint32_t code);
