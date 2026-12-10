"""Run the boot Wi-Fi wait against a radio that becomes available on a later attempt."""

import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(not shutil.which("c++"), reason="native compiler unavailable")
def test_boot_resumes_after_repeated_wifi_failures(tmp_path):
    firmware = Path(__file__).resolve().parents[1] / "firmware"
    shutil.copy(firmware / "wifi_provision.cpp", tmp_path)
    (tmp_path / "utils").mkdir()
    (tmp_path / "utils/utils.h").write_text('const char* get_device_id();\n')
    (tmp_path / "utils/nvs_config_utils.h").write_text(
        'unsigned nvs_get_ap_offer_timeout_ms();\nvoid nvs_wifi_clear();\n'
    )
    (tmp_path / "wifi_provision_internal.h").write_text("""
#include <string>
using String = std::string;
inline void delay(unsigned long) {}
struct WebServer { explicit WebServer(int) {} };
inline struct { void restart() {} } ESP;
inline struct { void println(const char*) {} } Serial;
bool wifi_link_up();
""")
    main = tmp_path / "check.cpp"
    main.write_text("""
#include "wifi_provision.h"
#include <cassert>

int available_on_attempt, attempts, portals, offers;
const char* get_device_id() { return "test"; }
unsigned nvs_get_ap_offer_timeout_ms() { return 20000; }
void nvs_wifi_clear() {}
bool wifi_link_up() { return attempts == available_on_attempt; }

bool wifi_provision_ap_offer(unsigned) { ++offers; return false; }
bool wifi_provision_connect_sta() { return ++attempts == available_on_attempt; }
void wifi_provision_config_portal() { ++portals; assert(portals == attempts); }

int main() {
  for (available_on_attempt = 1; available_on_attempt <= 5; ++available_on_attempt) {
    attempts = portals = offers = 0;
    wifi_provision_wait_for_connection();
    assert(attempts == available_on_attempt);
    assert(offers == 1 && portals == attempts - 1);
  }
}
""")
    check = tmp_path / "check"
    subprocess.run(["c++", "-std=c++17", "-I", str(firmware), str(main),
                    str(tmp_path / "wifi_provision.cpp"), "-o", str(check)], check=True)
    subprocess.run([str(check)], check=True, timeout=5)
