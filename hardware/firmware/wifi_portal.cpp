#include "wifi_provision_internal.h"

#include <DNSServer.h>

#include "boot_guide.h"
#include "device_identity.h"
#include "reset_confirmation.h"
#include <esp_random.h>
#include "device_bootstrap.h"
#include "utils/html.h"
#include "utils/nvs_config_utils.h"
#include "utils/utils.h"

namespace {

DNSServer s_portal_dns;
ResetConfirmation reset_confirmation;

void redirect_to_portal() {
  g_wifi_server.sendHeader("Cache-Control", "no-store");
  g_wifi_server.sendHeader("Location", "http://" + WiFi.softAPIP().toString() + "/welcome", true);
  g_wifi_server.send(302, "text/plain", "");
}

// The regular command dispatcher is unavailable before playback queues exist.
// Accept only bounded USB maintenance and the boot escape here.
void poll_boot_continue() {
  static char s_command[96];
  static size_t s_length = 0;
  static bool s_overflow = false;
  for (size_t budget = 0; budget < 64 && Serial.available(); ++budget) {
    const char ch = static_cast<char>(Serial.read());
    if (ch == '\r') continue;
    if (ch == '\n') {
      s_command[s_length] = '\0';
      if (!s_overflow && strncmp(s_command, "usb_", 4) == 0) {
        device_usb_maintenance(String(s_command));
      } else if (!s_overflow && strcmp(s_command, "continue_boot") == 0) {
        g_wifi_portal_exit_continue = true;
        g_wifi_done_config = true;
        Serial.println("[wifi] continue boot requested over USB");
      }
      s_length = 0;
      s_overflow = false;
    } else if (s_length + 1 < sizeof(s_command)) {
      s_command[s_length++] = ch;
    } else {
      s_overflow = true;
    }
  }
}

void send_json(int code, const String& body) {
  g_wifi_server.send(code, "application/json", body);
}

void send_ok() {
  send_json(200, "{\"success\":true}");
}

void send_ok_body(const String& extra_fields) {
  send_json(200, String("{\"success\":true,") + extra_fields + "}");
}

void send_err(int code, const char* msg) {
  send_json(code,
            String("{\"success\":false,\"message\":\"") + json_escape(String(msg)) + "\"}");
}

/** 读取并校验 url 表单参数（去空格 + 长度 + 完整 HTTP(S) 启动接口）；校验失败时已发出错误响应。 */
bool read_valid_ws_url(String& out) {
  constexpr size_t kMaxUrlLen = sizeof(NvsWsServerEntry::url) - 1;
  out = g_wifi_server.arg("url");
  out.trim();
  if (out.length() == 0) {
    send_err(400, "URL 不能为空");
    return false;
  }
  /* NVS 存得下但读回时会被判为非法，表现为静默回退内置服务器，故这里先拦下。 */
  if (out.length() > kMaxUrlLen) {
    send_err(400,
             (String("URL 过长（上限 ") + String((unsigned)kMaxUrlLen) + " 字符）").c_str());
    return false;
  }
  server_endpoint::Url parsed;
  if (!server_endpoint::bootstrap(out.c_str(), parsed)) {
    send_err(400, "请输入有效的 HTTP/HTTPS 服务器地址，不支持查询参数或片段");
    return false;
  }
  return true;
}

bool start_config_ap(wifi_mode_t mode) {
  wifi_build_ap_ssid();
  WiFi.persistent(false);
  WiFi.disconnect(true, true);
  delay(200);
  WiFi.mode(mode);
  delay(100);
  const IPAddress ip(192, 168, 4, 1);
  if (!WiFi.softAPConfig(ip, ip, IPAddress(255, 255, 255, 0), IPAddress(192, 168, 4, 2), ip)) {
    Serial.println("[wifi] AP DHCP DNS setup failed; manual portal address available");
  }
  return WiFi.softAP(g_wifi_ap_ssid);
}

constexpr int kMaxScanOut = 32;
int list_networks(bool rescan, String (&uniq_ssid)[kMaxScanOut], int (&uniq_rssi)[kMaxScanOut]) {
  int uniq_count = 0;

  int n = WiFi.scanComplete();
  if (n == WIFI_SCAN_RUNNING) {
    const unsigned long start = millis();
    while (n == WIFI_SCAN_RUNNING && millis() - start < 6000) {
      delay(20);
      n = WiFi.scanComplete();
    }
  } else if (rescan || n == WIFI_SCAN_FAILED) {
    n = WiFi.scanNetworks(false, false, false, 160);
  }
  if (n < 0) return -1;
  for (int i = 0; i < n; ++i) {
    const String s = WiFi.SSID(i);
    if (s.length() == 0) {
      continue;
    }
    const int r = WiFi.RSSI(i);
    int found = -1;
    for (int j = 0; j < uniq_count; ++j) {
      if (uniq_ssid[j] == s) {
        found = j;
        break;
      }
    }
    if (found >= 0) {
      if (r > uniq_rssi[found]) {
        uniq_rssi[found] = r;
      }
    } else if (uniq_count < kMaxScanOut) {
      uniq_ssid[uniq_count] = s;
      uniq_rssi[uniq_count] = r;
      uniq_count++;
    }
  }

  for (int i = 0; i < uniq_count; ++i) {
    for (int j = i + 1; j < uniq_count; ++j) {
      if (uniq_rssi[j] > uniq_rssi[i]) {
        const int tmp_r = uniq_rssi[i];
        uniq_rssi[i] = uniq_rssi[j];
        uniq_rssi[j] = tmp_r;
        String tmp_s = uniq_ssid[i];
        uniq_ssid[i] = uniq_ssid[j];
        uniq_ssid[j] = tmp_s;
      }
    }
  }

  return uniq_count;
}

void show_welcome() {
  g_wifi_server.sendHeader("Cache-Control", "no-store");
  g_wifi_server.send_P(200, "text/html; charset=utf-8", R"HTML(<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>小歪管理后台</title>
<style>
body{margin:0;min-height:100vh;display:grid;place-items:center;background:#faf9f5;color:#242321;font:16px system-ui,sans-serif}
main{text-align:center;padding:1rem}h1{font-size:1.5rem;margin:0 0 1.5rem}
a{display:inline-block;text-decoration:none;font:inherit;font-weight:600;padding:.7rem 1.6rem;border:1px solid #242321;border-radius:.5rem;background:#ffb970;color:#242321}
</style></head><body><main>
<h1>欢迎来到小歪管理后台！</h1>
<a href="http://192.168.4.1/" target="_blank" rel="noopener noreferrer">开始配置</a>
</main></body></html>)HTML");
}

void show_settings() {
  g_wifi_server.sendHeader("Cache-Control", "no-store");
  g_wifi_server.send_P(200, "text/html; charset=utf-8", index_html);
}

}  // namespace

void wifi_portal_stop(bool power_off) {
  WiFi.scanDelete();
  s_portal_dns.stop();
  g_wifi_server.close();
  // Do not softAPdisconnect(true) while a phone may still be associated: it races
  // wifi stop and yields "netstack cb reg failed with 12308", then STA never associates.
  // WIFI_OFF tears down AP+STA cleanly; STA reconnect will re-init afterwards.
  WiFi.mode(WIFI_OFF);
  delay(power_off ? 200 : 500);
}

static void register_portal_routes_once() {
  static bool s_registered = false;
  if (s_registered) return;
  s_registered = true;
  // OS probes can request "/" on their own host. Send those to the welcome page.
  g_wifi_server.addMiddleware([](WebServer& server, Middleware::Callback next) {
    const String host = server.hostHeader();
    const String ip = WiFi.softAPIP().toString();
    if (host.isEmpty() || host == ip || host == ip + ":80") return next();
    redirect_to_portal();
    return true;
  });
  g_wifi_server.on("/welcome", HTTP_GET, show_welcome);
  g_wifi_server.on("/", HTTP_GET, show_settings);
  g_wifi_server.on("/settings", HTTP_GET, show_settings);

  g_wifi_server.on("/status", HTTP_GET, []() {
    String json = "{";
    json += "\"ok\":true,";
    json += "\"ap_ssid\":\"" + json_escape(String(g_wifi_ap_ssid)) + "\",";
    json += "\"ap_ip\":\"" + WiFi.softAPIP().toString() + "\",";
    json += "\"device_id\":\"" + json_escape(String(get_device_id())) + "\",";
    json += "\"station_count\":" + String(WiFi.softAPgetStationNum());
    json += "}";
    send_json(200, json);
  });

  g_wifi_server.on("/scan-wifi", HTTP_GET, []() {
    String uniq_ssid[kMaxScanOut];
    int uniq_rssi[kMaxScanOut];
    const int uniq_count = list_networks(true, uniq_ssid, uniq_rssi);
    if (uniq_count < 0) { send_err(503, "扫描未完成，请重试"); return; }
    String json = "[";
    for (int i = 0; i < uniq_count; ++i) {
      if (i > 0) {
        json += ",";
      }
      json += "{\"ssid\":\"" + json_escape(uniq_ssid[i]) + "\",\"rssi\":" + String(uniq_rssi[i]) +
              "}";
    }
    json += "]";
    send_json(200, json);
  });

  g_wifi_server.on("/save-wifi", HTTP_POST, []() {
    String new_ssid = g_wifi_server.arg("ssid");
    String new_password = g_wifi_server.arg("password");
    const bool clear_password = g_wifi_server.arg("clear_password") == "1";
    if (clear_password) {
      new_password = "";
    }
    if (new_ssid.length() == 0) {
      send_err(400, "SSID cannot be empty");
      return;
    }
    if (!nvs_wifi_upsert(new_ssid.c_str(), new_password.c_str(), !clear_password)) {
      send_err(500, "Failed to save credentials");
      return;
    }
    g_wifi_ssid = new_ssid;
    // 保留原密码时也同步有效凭证；密码不会返回到网页。
    NvsWifiCredential saved[NVS_MAX_SAVED_WIFI];
    if (nvs_wifi_list(saved, NVS_MAX_SAVED_WIFI) > 0) {
      g_wifi_password = saved[0].password;
    }
    Serial.printf("[wifi] credentials saved ssid=%s\r\n", new_ssid.c_str());
    send_ok_body("\"message\":\"WiFi configuration saved\"");
  });

  g_wifi_server.on("/device-config", HTTP_GET, []() {
    NvsWifiCredential saved[NVS_MAX_SAVED_WIFI];
    const int saved_count = nvs_wifi_list(saved, NVS_MAX_SAVED_WIFI);
    String json = "{";
    json += "\"ok\":true,";
    json += "\"device_id\":\"" + json_escape(String(get_device_id())) + "\",";
    json += "\"version\":\"" VERSION "\",";
    json += "\"ap_offer_sec\":" + String(nvs_get_ap_offer_timeout_sec()) + ",";
    json += "\"ap_offer_min\":" + String(nvs_get_ap_offer_timeout_min_sec()) + ",";
    json += "\"ap_offer_max\":" + String(nvs_get_ap_offer_timeout_max_sec()) + ",";
    json += "\"saved_wifi\":[";
    for (int i = 0; i < saved_count; ++i) {
      if (i > 0) {
        json += ",";
      }
      json += "\"" + json_escape(saved[i].ssid) + "\"";
    }
    json += "],";

    char builtin_url[server_endpoint::kUrlCapacity];
    deskbot_ws_format_builtin_url(builtin_url, sizeof(builtin_url));
    json += "\"ws_active\":\"" + json_escape(String(nvs_ws_get_active_id())) + "\",";
    json += "\"ws_builtin_url\":\"" + json_escape(String(builtin_url)) + "\",";
    json += "\"ws_servers\":[";
    NvsWsServerEntry ws_entries[NVS_MAX_CUSTOM_WS];
    const int ws_count = nvs_ws_list_custom(ws_entries, NVS_MAX_CUSTOM_WS);
    for (int i = 0; i < ws_count; ++i) {
      if (i > 0) {
        json += ",";
      }
      json += "{\"id\":\"" + json_escape(String(ws_entries[i].id)) + "\",";
      json += "\"url\":\"" + json_escape(String(ws_entries[i].url)) + "\"}";
    }
    json += "]}";
    send_json(200, json);
  });

  g_wifi_server.on("/device-config/ap-offer-sec", HTTP_POST, []() {
    if (!nvs_set_ap_offer_timeout_sec((unsigned)g_wifi_server.arg("sec").toInt())) {
      send_err(400, "启动时间须在 5–60 秒之间");
      return;
    }
    send_ok_body("\"ap_offer_sec\":" + String(nvs_get_ap_offer_timeout_sec()));
  });

  g_wifi_server.on("/device-config/delete-wifi", HTTP_POST, []() {
    if (!nvs_wifi_delete(g_wifi_server.arg("ssid").c_str())) {
      send_err(404, "未找到该 Wi‑Fi");
      return;
    }
    send_ok();
  });

  g_wifi_server.on("/device-config/update-wifi-password", HTTP_POST, []() {
    if (!nvs_wifi_update_password(g_wifi_server.arg("ssid").c_str(),
                                  g_wifi_server.arg("password").c_str(),
                                  g_wifi_server.arg("clear_password") == "1")) {
      send_err(400, "更新失败：网络不存在或密码保存失败");
      return;
    }
    send_ok();
  });

  g_wifi_server.on("/device-config/move-wifi", HTTP_POST, []() {
    const String direction = g_wifi_server.arg("direction");
    if (direction != "up" && direction != "down") {
      send_err(400, "移动方向须为 up 或 down");
      return;
    }
    if (!nvs_wifi_move(g_wifi_server.arg("ssid").c_str(), direction == "up" ? -1 : 1)) {
      send_err(400, "移动失败：网络不存在、已到列表边界或保存失败");
      return;
    }
    send_ok();
  });

  g_wifi_server.on("/device-config/ws-servers", HTTP_POST, []() {
    if (device_reset_pending()) return send_err(409, "请先联网完成重置");
    String url;
    if (!read_valid_ws_url(url)) {
      return;
    }
    char new_id[8];
    if (!nvs_ws_add_custom(url.c_str(), new_id, sizeof(new_id))) {
      send_err(400, "添加失败或已达上限");
      return;
    }
    send_ok_body("\"id\":\"" + json_escape(String(new_id)) + "\"");
  });

  g_wifi_server.on("/device-config/ws-servers/update", HTTP_POST, []() {
    if (device_reset_pending()) return send_err(409, "请先联网完成重置");
    String id = g_wifi_server.arg("id");
    id.trim();
    if (id.length() == 0 || id == "builtin") {
      send_err(400, "内置服务器不可修改");
      return;
    }
    String url;
    if (!read_valid_ws_url(url)) {
      return;
    }
    if (!nvs_ws_update_custom(id.c_str(), url.c_str())) {
      send_err(404, "未找到该服务器");
      return;
    }
    send_ok();
  });

  g_wifi_server.on("/device-config/ws-servers/select", HTTP_POST, []() {
    if (device_reset_pending()) return send_err(409, "请先联网完成重置");
    if (!nvs_ws_set_active_id(g_wifi_server.arg("id").c_str())) {
      send_err(400, "无效的服务器");
      return;
    }
    send_ok();
  });

  g_wifi_server.on("/device-config/ws-servers/delete", HTTP_POST, []() {
    if (device_reset_pending()) return send_err(409, "请先联网完成重置");
    if (!nvs_ws_delete_custom(g_wifi_server.arg("id").c_str())) {
      send_err(404, "未找到该服务器");
      return;
    }
    send_ok();
  });

  g_wifi_server.on("/device-config/reset-confirm", HTTP_POST, []() {
    if (device_reset_pending()) return send_err(409, "请先联网完成上次重置");
    boot_guide_confirm_reset(reset_confirmation.begin(millis(), esp_random()));
    send_ok();
  });
  g_wifi_server.on("/device-config/factory-reset", HTTP_POST, []() {
    if (!reset_confirmation.consume(millis(), g_wifi_server.arg("code").c_str())) {
      return send_err(403, "请重新核对屏幕上的确认码");
    }
    if (!device_request_reset()) return send_err(503, "无法保存重置请求，请检查服务器设置");
    send_ok_body("\"message\":\"factory reset\"");
    delay(500);
    ESP.restart();
  });

  g_wifi_server.on("/device-config/continue-boot", HTTP_POST, []() {
    g_wifi_portal_exit_continue = true;
    g_wifi_done_config = true;
    send_ok();
    /* 主循环一收到 g_wifi_done_config 就关热点，响应常被掐在发送途中，浏览器只看到
       failed to fetch；这里延迟返回，让 lwIP 先把响应发出去（页面同时把断连当正常处理）。 */
    delay(300);
  });

  g_wifi_server.onNotFound(redirect_to_portal);
}

static void start_portal_services() {
  g_wifi_done_config = false;
  g_wifi_portal_exit_continue = false;
  WiFi.scanNetworks(true, false, false, 160);
  register_portal_routes_once();
  g_wifi_server.begin();
  s_portal_dns.setTTL(0);
  if (!s_portal_dns.start(53, "*", WiFi.softAPIP())) {
    Serial.println("[wifi] portal DNS unavailable; use the local address");
  }
  Serial.printf("[wifi] config portal http://%s SSID=%s\r\n", WiFi.softAPIP().toString().c_str(),
                g_wifi_ap_ssid);
}

bool wifi_provision_ap_offer(unsigned timeout_ms) {
  if (!start_config_ap(WIFI_AP_STA)) {
    Serial.println("[wifi] AP offer: softAP failed");
    return false;
  }

  char portal_url[32];
  snprintf(portal_url, sizeof(portal_url), "http://%s/", WiFi.softAPIP().toString().c_str());
  Serial.printf("[wifi] AP offer ssid=%s (open) ip=%s timeout=%u ms\r\n", g_wifi_ap_ssid, portal_url,
                timeout_ms);

  unsigned long remaining_ms = timeout_ms;
  unsigned long last_tick_ms = millis();
  int last_display_key = -2;
  start_portal_services();

  while (true) {
    poll_boot_continue();
    if (g_wifi_done_config) {
      wifi_portal_stop(false);
      g_wifi_portal_exit_continue = false;
      return true;
    }
    const unsigned long now = millis();
    const unsigned long elapsed = now - last_tick_ms;
    last_tick_ms = now;

    const bool paused = WiFi.softAPgetStationNum() > 0;
    if (!paused && remaining_ms > 0) {
      remaining_ms = (elapsed >= remaining_ms) ? 0 : (remaining_ms - elapsed);
    }

    g_wifi_server.handleClient();
    if (g_wifi_done_config) {
      wifi_portal_stop(false);
      g_wifi_portal_exit_continue = false;
      return true;
    }

    if (remaining_ms == 0 && !paused) {
      Serial.println("[wifi] AP offer: timeout, no station");
      wifi_portal_stop(true);
      return false;
    }

    const int display_key = paused ? -1 : (int)((remaining_ms + 999UL) / 1000UL);
    if (reset_confirmation.active(millis())) last_display_key = -2;
    else if (display_key != last_display_key) {
      last_display_key = display_key;
      boot_guide_provision_show(g_wifi_ap_ssid, portal_url, display_key);
      if (!paused) {
        Serial.printf("[wifi] AP offer: countdown %d s\r\n", display_key);
      }
    }
    delay(100);
  }
}

void wifi_provision_config_portal() {
  Serial.println("[wifi] enter config mode");
  if (!start_config_ap(WIFI_AP_STA)) {
    Serial.println("[wifi] config AP failed");
    return;
  }
  start_portal_services();

  const unsigned long portal_start_ms = millis();
  constexpr unsigned long kUnattendedRetryMs = 30000;
  char url[32];
  snprintf(url, sizeof(url), "http://%s/", WiFi.softAPIP().toString().c_str());
  int last_seconds = -2;
  while (!g_wifi_done_config) {
    poll_boot_continue();
    g_wifi_server.handleClient();
    const unsigned long elapsed = millis() - portal_start_ms;
    const bool has_client = WiFi.softAPgetStationNum() > 0;
    if (elapsed >= kWifiConfigPortalTimeoutMs || (!has_client && elapsed >= kUnattendedRetryMs)) {
      Serial.println("[wifi] config portal timeout, retry connect");
      break;
    }
    const int seconds = has_client ? -1 : (int)((kUnattendedRetryMs - elapsed + 999) / 1000);
    if (reset_confirmation.active(millis())) last_seconds = -2;
    else if (seconds != last_seconds) {
      boot_guide_provision_show(g_wifi_ap_ssid, url, seconds);
      last_seconds = seconds;
    }
    delay(10);
  }

  wifi_portal_stop(false);
  if (g_wifi_portal_exit_continue) {
    Serial.println("[wifi] continue boot, closing portal...");
    g_wifi_portal_exit_continue = false;
  } else if (g_wifi_done_config) {
    Serial.println("[wifi] config saved, reconnecting...");
  }
}
