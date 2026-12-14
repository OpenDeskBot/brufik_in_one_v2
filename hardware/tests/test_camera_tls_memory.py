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
            (root / "freertos/task.h").write_text("""
TaskHandle_t xTaskGetCurrentTaskHandle();
void vTaskDelay(unsigned);
#define pdMS_TO_TICKS(ms) (ms)
""")
            (root / "mbedtls/ssl.h").write_text("struct mbedtls_ssl_context {};")
            (root / "esp_heap_caps.h").write_text("""
constexpr unsigned MALLOC_CAP_SPIRAM=1, MALLOC_CAP_8BIT=2;
constexpr unsigned MALLOC_CAP_INTERNAL=4, MALLOC_CAP_DMA=8;
size_t heap_caps_get_largest_free_block(unsigned);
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
static size_t dma=4096, requested;
static unsigned waits;
static int result;
void vTaskDelay(unsigned n) { assert(n==10); ++waits; }
size_t heap_caps_get_largest_free_block(unsigned caps) {
  assert(caps==(MALLOC_CAP_INTERNAL|MALLOC_CAP_DMA|MALLOC_CAP_8BIT));
  return dma;
}
static const unsigned char* last_data;
extern "C" int __real_mbedtls_ssl_write(mbedtls_ssl_context*,const unsigned char* data,size_t len) {
  requested=len;
  last_data=data;
  return result ? result : int(len);
}
int main() {
  assert(camera_tls_memory_init());
  unsigned char jpeg[14231]={};
  assert(__wrap_mbedtls_ssl_write(nullptr,jpeg,4096)==4096);
  assert(!alloc_fn(1,16800));
  current=&camera;
  camera_tls_register_task();
  dma=1200;
  result=-0x6880; // WANT_WRITE
  assert(__wrap_mbedtls_ssl_write(nullptr,jpeg,4096)==result && requested==768 && waits==3);
  dma=4096;
  result=300;
  size_t sent=0;
  while(sent<sizeof(jpeg)) {
    size_t left=sizeof(jpeg)-sent;
    int n=__wrap_mbedtls_ssl_write(nullptr,jpeg+sent,left>4096?4096:left);
    assert(last_data==jpeg+sent && requested==(left>768?768:left));
    assert(n>0 && n<=768);
    sent+=n;
    result=0;
  }
  assert(sent==sizeof(jpeg) && waits==3);
  auto stats=camera_tls_take_stats();
  assert(stats.min_dma_block==1200 && stats.max_write==768 && stats.waits==3);
  dma=500;
  current=&voice;
  assert(__wrap_mbedtls_ssl_write(nullptr,jpeg,4096)==4096 && waits==3);
  assert(camera_tls_take_stats().max_write==0);
  current=&camera;
  result=-1;
  assert(__wrap_mbedtls_ssl_write(nullptr,jpeg,64)==-1 && waits==3);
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
