#include "device_identity.h"
#include "face_assets.h"
#include "boot_guide.h"
#include "utils/nvs_config_utils.h"
#include <FFat.h>
#include <atomic>
#include "logger.h"
#include "media_handshake.h"
#include "utils/utils.h"
#include <Preferences.h>
#include <bootloader_random.h>
#include <esp_random.h>
#include <mbedtls/ecdsa.h>
#include <mbedtls/sha256.h>

namespace {
uint8_t secret[32];
char public_hex[131]{};
String pending, last_server;
// WS callbacks run on a PSRAM stack. Only the internal-stack Arduino loop
// may commit these events to flash. The pending request stays immutable until reboot.
enum class IdentityEvent { none, connected, reset_ack };
std::atomic<IdentityEvent> event{IdentityEvent::none};
uint32_t boot_id;
int random_fill(void*, unsigned char* data, size_t size) {
  esp_fill_random(data, size);
  return 0;
}
void hex(const uint8_t* data, size_t size, char* result) {
  constexpr char digits[] = "0123456789abcdef";
  for (size_t i = 0; i < size; ++i) {
    result[i*2] = digits[data[i] >> 4];
    result[i*2+1] = digits[data[i] & 15];
  }
  result[2*size] = 0;
}
struct Curve {
  mbedtls_ecp_group group;
  mbedtls_ecp_point point;
  mbedtls_mpi d, r, s;
  Curve() {
    mbedtls_ecp_group_init(&group);
    mbedtls_ecp_point_init(&point);
    mbedtls_mpi_init(&d); mbedtls_mpi_init(&r); mbedtls_mpi_init(&s);
  }
  ~Curve() {
    mbedtls_mpi_free(&d); mbedtls_mpi_free(&r); mbedtls_mpi_free(&s);
    mbedtls_ecp_point_free(&point);
    mbedtls_ecp_group_free(&group);
  }
  bool load() { return mbedtls_ecp_group_load(&group, MBEDTLS_ECP_DP_SECP256R1) == 0; }
};

bool sign_message(const String& message, char (&encoded)[129]) {
  uint8_t digest[32], sig[64];
  Curve curve;
  if (!curve.load() || mbedtls_mpi_read_binary(&curve.d, secret, 32) ||
      mbedtls_sha256((const uint8_t*)message.c_str(), message.length(), digest, 0) ||
      mbedtls_ecdsa_sign(&curve.group, &curve.r, &curve.s, &curve.d, digest, sizeof(digest), random_fill, nullptr) ||
      mbedtls_mpi_write_binary(&curve.r, sig, 32) || mbedtls_mpi_write_binary(&curve.s, sig+32, 32)) return false;
  hex(sig, sizeof(sig), encoded);
  return true;
}

bool initialize_key() {
  Preferences prefs;
  if (!prefs.begin("deskbot_key", false)) return false;
  pending = prefs.getString("pending", "");
  last_server = prefs.getString("server", "");
  Curve curve;
  if (!curve.load()) return false;
  if (prefs.isKey("private")) {
    if (prefs.getBytes("private", secret, 32) != 32 ||
        mbedtls_mpi_read_binary(&curve.d, secret, 32) ||
        mbedtls_ecp_check_privkey(&curve.group, &curve.d) ||
        mbedtls_ecp_mul(&curve.group, &curve.point, &curve.d, &curve.group.G, random_fill, nullptr)) return false;
  } else {
    if (mbedtls_ecp_gen_keypair(&curve.group, &curve.d, &curve.point, random_fill, nullptr) ||
        mbedtls_mpi_write_binary(&curve.d, secret, 32) ||
        prefs.putBytes("private", secret, 32) != 32) return false;
  }
  uint8_t pub[65];
  size_t len = 0;
  if (mbedtls_ecp_point_write_binary(&curve.group, &curve.point, MBEDTLS_ECP_PF_UNCOMPRESSED,
                                     &len, pub, sizeof(pub)) || len != sizeof(pub)) return false;
  hex(pub, sizeof(pub), public_hex);
  return true;
}
}

bool device_identity_init() {
  // Only before Wi-Fi, camera, ADC or I2S setup. At signing time Wi-Fi supplies entropy.
  bootloader_random_enable();
  boot_id = esp_random();
  const bool ok = initialize_key();
  bootloader_random_disable();
  return ok;
}

void device_identity_print() {
  if (public_hex[0]) Serial.printf("DESKBOT_KEY %s %s\n", get_device_id(), public_hex);
}

void device_server_connected() {
  event.store(IdentityEvent::connected);
}

bool device_reset_acknowledged(const char* id) {
  if (!device_reset_pending() || pending.substring(1, 33) != id) return false;
  event.store(IdentityEvent::reset_ack);
  return true;
}

void device_identity_poll() {
  const auto action = event.exchange(IdentityEvent::none);
  if (action == IdentityEvent::none) return;
  Preferences prefs;
  if (action == IdentityEvent::reset_ack) {
    if (prefs.begin("deskbot_key", false) && prefs.remove("pending")) {
      prefs.end();
      ESP.restart();
    } else {
      // The original request stays in NVS and will be retried on reconnect.
      log_error("[IDENTITY] could not commit reset receipt");
    }
    return;
  }
  char url[server_endpoint::kUrlCapacity]{};
  deskbot_ws_format_active_url(url, sizeof(url));
  if (!*url || last_server == url) return;
  if (prefs.begin("deskbot_key", false) && prefs.putString("server", url) == strlen(url)) {
    last_server = url;
  } else {
    log_error("[IDENTITY] could not persist server address");
  }
}

bool device_reset_pending() { return pending.length() != 0; }

// One NVS write records the request before erasing anything. Phase L resumes local
// cleanup after power loss. Phase S retries the same signed request after provisioning.
bool device_request_reset() {
  if (!public_hex[0] || device_reset_pending()) return false;
  char url[server_endpoint::kUrlCapacity]{};
  deskbot_ws_format_active_url(url, sizeof(url));
  String target = last_server.length() ? last_server : String(url);
  if (!target.length()) return false;
  uint8_t bytes[16];
  char id[33];
  esp_fill_random(bytes, sizeof(bytes));
  hex(bytes, sizeof(bytes), id);
  String record = String("L") + id + target;
  Preferences prefs;
  return prefs.begin("deskbot_key", false) && prefs.putString("pending", record) == record.length();
}

bool device_resume_reset() {
  if (!device_reset_pending()) return true;
  const bool usb = pending == "USB";
  if (!usb && (pending.length() <= 33 || (pending[0] != 'L' && pending[0] != 'S'))) return false;
  String target = pending.substring(33);
  if (usb || pending[0] == 'L') {
    Preferences prefs;
    if (!prefs.begin("deskbot_wifi", false) || !prefs.clear()) return false;
    prefs.end();
    nvs_device_factory_reset();
    if (!prefs.begin("face_packs", false) || !prefs.clear()) return false;
    prefs.end();
    for (auto path : {"/face0.bin", "/face1.bin", "/face.tmp"}) {
      if (FFat.exists(path) && !FFat.remove(path)) return false;
    }
    nvs_ws_factory_reset();
    if (usb) {
      if (!prefs.begin("deskbot_key", false)) return false;
      if (prefs.isKey("server") && !prefs.remove("server")) return false;
      if (!prefs.remove("pending")) return false;
      last_server = "";
      pending = "";
      Serial.println("DESKBOT_RESET_DONE");
      return true;
    }
    char builtin[server_endpoint::kUrlCapacity]{};
    deskbot_ws_format_active_url(builtin, sizeof(builtin));
    if (target != builtin) {
      char id[8]{};
      if (!nvs_ws_add_custom(target.c_str(), id, sizeof(id)) || !nvs_ws_set_active_id(id)) return false;
    }
    pending.setCharAt(0, 'S');
    if (!prefs.begin("deskbot_key", false) || prefs.putString("pending", pending) != pending.length()) return false;
  }
  char url[server_endpoint::kUrlCapacity]{};
  deskbot_ws_format_active_url(url, sizeof(url));
  return target == url;
}

bool device_identity_rotate() {
  if (device_reset_pending()) return false;
  Preferences prefs;
  if (!prefs.begin("deskbot_key", false) || !prefs.remove("private")) return false;
  prefs.end();
  ESP.restart();
  return true;
}

bool device_sign_hello(WebSocketsClient& client, JsonObjectConst offer, const char* channel) {
  const char* nonce = offer["nonce"] | "";
  if (!public_hex[0] || strcmp(offer["type"] | "", "challenge") ||
      (offer["profile"] | 0) != media_wire::kMediaProfile || strlen(nonce) != 64 ||
      strspn(nonce, "0123456789abcdef") != 64) return false;
  if (device_reset_pending() && strcmp(channel, "main")) return false;
  const String reset = pending.substring(1, 33);
  const String anim = face_assets_version();
  String message = String("deskbot/2|") + channel + "|" + get_device_id() + "|" + nonce + "|" +
                   String(boot_id) + "|" + anim + "|" + reset;
  char encoded[129];
  if (!sign_message(message, encoded)) return false;
  JsonDocument hello;
  hello["type"] = "hello";
  hello["public_key"] = public_hex;
  if (reset.length()) hello["reset_id"] = reset;
  hello["signature"] = encoded;
  hello["boot_id"] = boot_id;
  hello["anim_version"] = anim;
  String json;
  serializeJson(hello, json);
  return !hello.overflowed() && client.sendTXT(json);
}

// Only the internal-stack serial handlers reach this code, including during Wi-Fi setup.
// USB proofs cannot be replayed as WS handshakes or signed cloud transfer requests.
void device_usb_maintenance(const String& command) {
  static String s_reset_nonce;
  static uint32_t s_issued_at;
  if (!public_hex[0]) return;
  if (command == "usb_info") {
    Serial.printf("DESKBOT_USB %s %s %s %d\n", get_device_id(), public_hex, VERSION, device_reset_pending());
    return;
  }
  if (device_reset_pending()) {
    Serial.println("DESKBOT_USB_ERROR pending");
    return;
  }
  if (command.startsWith("usb_reset ")) {
    if (!s_reset_nonce.length() || command.substring(10) != s_reset_nonce || millis()-s_issued_at > 30000u) {
      Serial.println("DESKBOT_USB_ERROR expired");
      return;
    }
    s_reset_nonce = "";
    Preferences prefs;
    if (!prefs.begin("deskbot_key", false) || prefs.putString("pending", "USB") != 3) {
      Serial.println("DESKBOT_USB_ERROR storage");
      return;
    }
    prefs.end();
    Serial.printf("DESKBOT_RESET_QUEUED %s\n", get_device_id());
    Serial.flush();
    delay(150);
    ESP.restart();
    return;
  }
  if (!command.startsWith("usb_proof ")) return;
  const int split = command.indexOf(' ', 10);
  if (split <= 10) return;
  const String op = command.substring(10, split);
  const String nonce = command.substring(split + 1);
  if ((op != "enroll" && op != "unbind" && op != "reset") ||
      nonce.length() != 64 || strspn(nonce.c_str(), "0123456789abcdef") != 64) return;
  const String message = String("deskbot/usb/1|") + op + "|" + get_device_id() + "|" + nonce;
  char signature[129];
  if (!sign_message(message, signature)) {
    Serial.println("DESKBOT_USB_ERROR sign");
    return;
  }
  s_reset_nonce = op == "reset" ? nonce : String("");
  s_issued_at = millis();
  Serial.printf("DESKBOT_PROOF %s %s %s\n", get_device_id(), nonce.c_str(), signature);
}
