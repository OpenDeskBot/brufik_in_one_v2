"""Exercise the firmware TLS allocator with fragmented internal RAM and a second task."""
import subprocess
import tempfile
import unittest
from pathlib import Path

FW = Path(__file__).resolve().parents[1] / "firmware"


class CameraTlsMemoryTest(unittest.TestCase):
    def test_only_camera_uses_psram_and_falls_back_safely(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "freertos").mkdir()
            (root / "mbedtls").mkdir()
            (root / "freertos/FreeRTOS.h").write_text("using TaskHandle_t = void*;")
            (root / "freertos/task.h").write_text("TaskHandle_t xTaskGetCurrentTaskHandle();")
            (root / "esp_heap_caps.h").write_text("""
constexpr unsigned MALLOC_CAP_SPIRAM=1, MALLOC_CAP_8BIT=2;
void* heap_caps_calloc(size_t,size_t,unsigned);
void heap_caps_free(void*);
""")
            (root / "esp_mem.h").write_text("void* esp_mbedtls_mem_calloc(size_t,size_t);")
            (root / "mbedtls/platform.h").write_text(
                "int mbedtls_platform_set_calloc_free(void*(*)(size_t,size_t),void(*)(void*));"
            )
            code = r"""
#include "camera_tls_memory.cpp"
#include <cassert>
#include <cstdlib>
static int voice, camera;
static TaskHandle_t current=&voice;
TaskHandle_t xTaskGetCurrentTaskHandle() { return current; }
static size_t internal_limit=7000;
static bool spiram=true;
static void *(*alloc_fn)(size_t,size_t);
static void (*free_fn)(void*);
extern "C" int mbedtls_platform_set_calloc_free(void*(*a)(size_t,size_t),void(*f)(void*)) {
  alloc_fn=a; free_fn=f; return 0;
}
extern "C" void* esp_mbedtls_mem_calloc(size_t n,size_t s) {
  return n*s<=internal_limit ? calloc(n,s) : nullptr;
}
void* heap_caps_calloc(size_t n,size_t s,unsigned caps) {
  assert(caps==(MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT));
  return spiram ? calloc(n,s) : nullptr;
}
void heap_caps_free(void* p) { free(p); }
int main() {
  assert(camera_tls_memory_init());
  assert(!alloc_fn(1,16800));
  current=&camera;
  camera_tls_register_task();
  for(int i=0; i<100; ++i) {
    auto* rx=(unsigned char*)alloc_fn(1,16800);
    auto* tx=(unsigned char*)alloc_fn(2,8400);
    assert(rx && tx && !rx[16799] && !tx[16799]);
    free_fn(rx); free_fn(tx);
  }
  free_fn(alloc_fn(1,128));
  assert(camera_tls_external_bytes()==3360000);
  assert(!alloc_fn(SIZE_MAX,2));
  current=&voice;
  assert(!alloc_fn(1,16800));
  current=&camera;
  spiram=false;
  assert(!alloc_fn(1,16800));
  auto* p=alloc_fn(1,4096);
  assert(p); free_fn(p);
  internal_limit=0;
  spiram=true;
  p=alloc_fn(1,128);
  assert(p); free_fn(p);
}
"""
            binary = root / "camera_tls_test"
            subprocess.run(["c++", "-std=c++17", "-I" + str(root), "-I" + str(FW),
                            "-x", "c++", "-", "-o", str(binary)], input=code, text=True, check=True)
            subprocess.run([str(binary)], check=True)
