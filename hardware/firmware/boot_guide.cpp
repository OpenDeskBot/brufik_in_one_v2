#include "boot_guide.h"
#include "device_bootstrap.h"
#include "device_identity.h"
#include "server_endpoint.h"

#include "deskbot_config.h"
#include "display.h"
#include "display_text.h"
#include "logger.h"
#include "utils/deskbot_qrcode.h"
#include "utils/nvs_config_utils.h"
#include "utils/utils.h"
#include "ws_transport.h"

#include <Arduino.h>
#include <string.h>

namespace {

void draw_qr_modules(Adafruit_GFX* target, int16_t x0, int16_t y0, QRCode* qr, uint8_t scale,
                     uint16_t fg, uint16_t bg) {
  if (!target || !qr || scale == 0) {
    return;
  }
  const int16_t dim = (int16_t)qr->size * (int16_t)scale;
  target->fillRect(x0, y0, dim, dim, bg);
  for (uint8_t y = 0; y < qr->size; ++y) {
    for (uint8_t x = 0; x < qr->size; ++x) {
      if (!qrcode_getModule(qr, x, y)) {
        continue;
      }
      target->fillRect(x0 + (int16_t)x * (int16_t)scale, y0 + (int16_t)y * (int16_t)scale, scale,
                       scale, fg);
    }
  }
}

int16_t text_ascii_center_x(const char* text, uint8_t text_size) {
  if (!text) {
    return DESKBOT_DISPLAY_BOOT_SX;
  }
  const size_t len = strlen(text);
  return (DESKBOT_DRAW_W - (int16_t)(len * 6u * text_size)) / 2;
}

void draw_brufik_logo(Adafruit_GFX* target, int16_t* y) {
  constexpr uint8_t kLogoSize = 3;
  constexpr int16_t kLogoY = 9;
  constexpr int16_t kBodyGap = 4;
  *y = kLogoY;
  display_text_draw(target, text_ascii_center_x("brufik", kLogoSize), *y, "brufik", kLogoSize,
                    DESKBOT_DISPLAY_COLOR_YELLOW);
  *y += display_text_line_height(kLogoSize) + kBodyGap;
}

void boot_show_status(const char* status_line3, const char* status_line4) {
  char line1[48];
  char line2[40];
  snprintf(line1, sizeof(line1), "%s v%s", PRODUCT_NAME, VERSION);
  snprintf(line2, sizeof(line2), "device_id: %s", get_device_id());

  Adafruit_GFX* target = display_guide_target_begin(true);
  constexpr uint8_t kSize = DESKBOT_DISPLAY_BOOT_TEXT_SIZE;
  const int16_t x0 = DESKBOT_DISPLAY_BOOT_SX;
  const int16_t y0 = DESKBOT_DISPLAY_BOOT_SY0;
  const int16_t dy = display_text_line_height(kSize);
  int16_t row = 0;
  auto draw_row = [&](const char* text) {
    if (!text || text[0] == '\0') {
      return;
    }
    display_text_draw(target, x0, y0 + row * dy, text, kSize, DESKBOT_DISPLAY_COLOR_WHITE);
    row++;
  };
  draw_row(line1);
  draw_row(line2);
  draw_row(status_line3);
  draw_row(status_line4);
  display_guide_target_end();
}

void phase_draw_lines_n(const char* const* lines, size_t count) {
  Adafruit_GFX* target = display_guide_target_begin(true);
  constexpr uint8_t kBodySize = 1;
  constexpr int16_t kBodyGap = 4;
  const int16_t body_h = display_text_line_height(kBodySize);
  const int16_t x0 = DESKBOT_DISPLAY_BOOT_SX;
  int16_t y = 9;

  draw_brufik_logo(target, &y);
  for (size_t i = 0; i < count; ++i) {
    if (!lines[i] || lines[i][0] == '\0') {
      continue;
    }
    display_text_draw(target, x0, y, lines[i], kBodySize, DESKBOT_DISPLAY_COLOR_WHITE);
    y += body_h + kBodyGap;
  }
  display_guide_target_end();
}

void phase_draw_lines(const char* line1, const char* line2, const char* line3, const char* line4) {
  const char* lines[] = {line1, line2, line3, line4};
  phase_draw_lines_n(lines, 4);
}

int16_t s_phase_next_y = 0;
bool s_phase_active = false;

Adafruit_GFX* phase_target(bool clear_screen) {
  const bool restart = clear_screen || !s_phase_active;
  Adafruit_GFX* target = display_guide_target_begin(restart);
  if (restart) {
    s_phase_next_y = 9;
    draw_brufik_logo(target, &s_phase_next_y);
    s_phase_active = true;
  }
  return target;
}

void phase_append_line(Adafruit_GFX* target, const char* line,
                       uint16_t color = DESKBOT_DISPLAY_COLOR_WHITE) {
  if (!target || !line || line[0] == '\0') {
    return;
  }
  constexpr uint8_t kBodySize = 1;
  constexpr int16_t kBodyGap = 4;
  display_text_draw(target, DESKBOT_DISPLAY_BOOT_SX, s_phase_next_y, line, kBodySize, color);
  s_phase_next_y += display_text_line_height(kBodySize) + kBodyGap;
}

void phase_end() { s_phase_active = false; }

}  // namespace

void boot_guide_provision_show(const char* ap_ssid, const char* portal_url, int countdown_sec) {
  if (!ap_ssid || ap_ssid[0] == '\0') {
    return;
  }
  if (!portal_url || portal_url[0] == '\0') {
    portal_url = "http://192.168.4.1/";
  }

  QRCode qrcode;
  uint8_t qrcode_data[qrcode_getBufferSize(3)];
  if (qrcode_initText(&qrcode, qrcode_data, 3, ECC_LOW, portal_url) != 0) {
    boot_show_status("二维码生成失败", portal_url);
    return;
  }

  Adafruit_GFX* target = display_guide_target_begin(true);
  constexpr uint8_t kBodySize = 1;
  constexpr int16_t kBodyGap = 4;
  constexpr uint8_t kQrScale = 4;
  const int16_t body_h = display_text_line_height(kBodySize);
  const int16_t x0 = DESKBOT_DISPLAY_BOOT_SX;
  int16_t y = 0;

  draw_brufik_logo(target, &y);

  char line_buf[96];
  if (countdown_sec >= 0) {
    snprintf(line_buf, sizeof(line_buf), "启动前，你有%d秒时间进入配置页面", countdown_sec);
  } else {
    snprintf(line_buf, sizeof(line_buf), "手机已连接，可开始配置");
  }
  display_text_draw(target, x0, y, line_buf, kBodySize, DESKBOT_DISPLAY_COLOR_WHITE);
  y += body_h + kBodyGap;

  snprintf(line_buf, sizeof(line_buf), "(1)连接 WiFi：%s", ap_ssid);
  display_text_draw(target, x0, y, line_buf, kBodySize, DESKBOT_DISPLAY_COLOR_YELLOW);
  y += body_h + kBodyGap;

  display_text_draw(target, x0, y, "(2)打开手机的网络登录提示", kBodySize, DESKBOT_DISPLAY_COLOR_WHITE);
  y += body_h + kBodyGap;
  snprintf(line_buf, sizeof(line_buf), "未弹出可扫码或访问 %s", portal_url);
  display_text_draw(target, x0, y, line_buf, kBodySize, DESKBOT_DISPLAY_COLOR_WHITE);
  y += body_h + kBodyGap;

  const int16_t qr_px = (int16_t)qrcode.size * (int16_t)kQrScale;
  const int16_t qr_x = (DESKBOT_DRAW_W - qr_px) / 2;
  draw_qr_modules(target, qr_x, y, &qrcode, kQrScale, DESKBOT_DISPLAY_COLOR_WHITE,
                  DESKBOT_DISPLAY_COLOR_BLACK);

  display_guide_target_end();
}

void boot_guide_wifi_connecting(const char* ssid) {
  Adafruit_GFX* target = phase_target(true);
  phase_append_line(target, "连接 WiFi...");
  if (ssid && ssid[0] != '\0') {
    char line[40];
    snprintf(line, sizeof(line), "SSID:%.22s", ssid);
    phase_append_line(target, line);
  }
  display_guide_target_end();
}

void boot_guide_wifi_on_connected(const char* ssid, const char* ip) {
  if (!s_phase_active) {
    boot_guide_wifi_result(true, ssid, ip);
    return;
  }

  Adafruit_GFX* target = phase_target(false);
  phase_append_line(target, "WiFi 已连接");
  if (ip && ip[0] != '\0') {
    char line[40];
    snprintf(line, sizeof(line), "IP:%s", ip);
    phase_append_line(target, line);
  }
  char id_line[48];
  snprintf(id_line, sizeof(id_line), "DeviceID:%s", get_device_id());
  phase_append_line(target, id_line);
  char ver_line[28];
  snprintf(ver_line, sizeof(ver_line), "Version:%s", VERSION);
  phase_append_line(target, ver_line, DESKBOT_DISPLAY_COLOR_YELLOW);
  display_guide_target_end();
}

void boot_guide_wifi_result(bool ok, const char* ssid, const char* detail) {
  if (ok) {
    phase_end();
    boot_guide_wifi_connecting(ssid);
    boot_guide_wifi_on_connected(ssid, detail);
    return;
  }

  phase_end();
  char line2[40];
  char line3[40];
  snprintf(line2, sizeof(line2), "WiFi 连接失败");
  if (detail && detail[0] != '\0') {
    snprintf(line3, sizeof(line3), "%s", detail);
  } else {
    line3[0] = '\0';
  }
  phase_draw_lines(line2, line3, nullptr, nullptr);
}

static void show_endpoint(const char* title, const char* url, const char* detail = nullptr) {
  Adafruit_GFX* target = phase_target(true);
  phase_append_line(target, title);
  if (detail) phase_append_line(target, detail, DESKBOT_DISPLAY_COLOR_YELLOW);
  server_endpoint::Url parsed;
  if (url && server_endpoint::parse(url, parsed)) {
    const std::string origin = parsed.scheme + "://" + parsed.authority;
    const std::string path = parsed.path.substr(0, parsed.path.find('?'));
    constexpr size_t columns = (DESKBOT_DRAW_W - DESKBOT_DISPLAY_BOOT_SX) / 6;
    for (const auto* part : {&origin, &path}) {
      for (size_t i = 0; i < part->size(); i += columns) {
        if (s_phase_next_y + display_text_line_height(1) > DESKBOT_DRAW_H) break;
        phase_append_line(target, part->substr(i, columns).c_str());
      }
    }
  }
  display_guide_target_end();
  phase_end();
}

void boot_guide_server_result(bool ok, const char* detail) {
  phase_draw_lines(ok ? "云服务器已连接" : "云服务器连接失败", detail, nullptr, nullptr);
}

void boot_guide_show_eyes() {
  Adafruit_GFX* target = display_guide_target_begin(true);
  // 与内置 wake 首帧的双眼位置、半径和颜色一致。
  target->fillEllipse(104, 97, 11, 2, 0x07FF);
  target->fillEllipse(180, 97, 11, 2, 0x07FF);
  display_guide_target_end();
}

bool boot_guide_wait_ws_ready(unsigned timeout_ms) {
  char ws_url[server_endpoint::kUrlCapacity];
  deskbot_ws_format_active_url(ws_url, sizeof(ws_url));

  if (!deskbot_ws_is_active_configured()) {
    boot_guide_server_result(false, "请填写 HTTP(S) 启动接口");
    delay(1200);
    return false;
  }

  show_endpoint("读取启动配置", ws_url);
  bool showing_stream = false;
  const unsigned long started_ms = millis();
  while (millis() - started_ms < timeout_ms) {
    device_identity_poll();
    if (!showing_stream && device_bootstrap_stream_enabled()) {
      show_endpoint("连接语音服务", device_bootstrap_stream_url());
      showing_stream = true;
    }
    const auto state = ws_conversation();
    if (ws_transport_ready() && state != media_wire::Conversation::connecting) {
      const char* label = state == media_wire::Conversation::ready ? "语音服务已连接" :
                          state == media_wire::Conversation::disabled ? "自动回复已关闭" : "语音服务重试中";
      show_endpoint(label, device_bootstrap_stream_url());
      delay(800);
      return true;
    }
    delay(100);
  }

  if (device_bootstrap_stream_enabled()) {
    show_endpoint(ws_transport_ready() ? "语音服务准备中" : "设备连接超时", device_bootstrap_stream_url());
  } else {
    const int status = device_bootstrap_discovery_status();
    char detail[32]{};
    if (status > 0 && status != 200) snprintf(detail, sizeof(detail), "HTTP %d", status);
    else if (status == -2) snprintf(detail, sizeof(detail), "启动配置无效");
    else if (status == -1) snprintf(detail, sizeof(detail), "网络请求失败");
    show_endpoint(detail[0] ? "读取启动配置失败" : "正在准备语音连接", ws_url, detail);
  }
  delay(1200);
  return false;
}

void deskbot_ws_format_builtin_url(char* buf, size_t buf_sz) {
  if (!buf || !buf_sz) return;
  snprintf(buf, buf_sz, "%s", DESKBOT_BOOTSTRAP_URL);
}

bool deskbot_ws_is_active_configured() {
  char url[server_endpoint::kUrlCapacity];
  deskbot_ws_format_active_url(url, sizeof(url));
  server_endpoint::Url target;
  return server_endpoint::bootstrap(url, target);
}

void deskbot_ws_format_active_url(char* buf, size_t buf_sz) {
  if (buf == nullptr || buf_sz == 0) {
    return;
  }
  char raw[server_endpoint::kUrlCapacity];
  const char* active = nvs_ws_get_active_id();
  if (strcmp(active, "builtin") == 0) {
    deskbot_ws_format_builtin_url(raw, sizeof(raw));
  } else if (!nvs_ws_get_custom_url(active, raw, sizeof(raw))) {
    buf[0] = '\0';
    return;
  }
  server_endpoint::Url target;
  if (!server_endpoint::bootstrap(raw, target)) {
    buf[0] = '\0';
    return;
  }
  snprintf(buf, buf_sz, "%s://%s%s", target.scheme.c_str(), target.authority.c_str(), target.path.c_str());
}

void boot_guide_confirm_reset(uint32_t code) {
  char line[20];
  snprintf(line, sizeof(line), "%08lu", (unsigned long)code);
  phase_draw_lines("Factory reset", "Erase personal data", line, "Valid for 60s");
}
