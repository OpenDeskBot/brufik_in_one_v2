#include "camera_tls_memory.h"

#include <atomic>
#include <esp_heap_caps.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
extern "C" {
#include <esp_mem.h>
#include <mbedtls/platform.h>
#include <mbedtls/ssl.h>
}

namespace {
std::atomic<TaskHandle_t> camera_task{nullptr};
// Only accessed from the camera task. Cumulative to avoid inspecting freed blocks.
size_t external_bytes = 0;
CameraTlsStats stats;

bool on_camera_task() {
  const auto owner = camera_task.load(std::memory_order_acquire);
  return owner && xTaskGetCurrentTaskHandle() == owner;
}

void* tls_calloc(size_t count, size_t size) {
  if (size && count > SIZE_MAX / size) return nullptr;
  if (!on_camera_task()) {
    return esp_mbedtls_mem_calloc(count, size);
  }
  // The prebuilt S3 SDK routes both 16 KiB TLS records to internal SRAM.
  // Leave small crypto objects in internal RAM when possible.
  const size_t bytes = count * size;
  constexpr uint32_t external = MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT;
  if (bytes < 1024) {
    if (void* ptr = esp_mbedtls_mem_calloc(count, size)) return ptr;
  }
  if (void* ptr = heap_caps_calloc(count, size, external)) {
    external_bytes += bytes;
    return ptr;
  }
  return bytes >= 1024 ? esp_mbedtls_mem_calloc(count, size) : nullptr;
}
}  // namespace

bool camera_tls_memory_init() {
  // Both allocators use ESP-IDF capability heaps and share the same free.
  return mbedtls_platform_set_calloc_free(tls_calloc, heap_caps_free) == 0;
}

void camera_tls_register_task() {
  camera_task.store(xTaskGetCurrentTaskHandle(), std::memory_order_release);
}

size_t camera_tls_external_bytes() {
  return external_bytes;
}

CameraTlsStats camera_tls_take_stats() {
  const auto snapshot = stats;
  stats = {};
  return snapshot;
}

extern "C" int __real_mbedtls_ssl_write(mbedtls_ssl_context*, const unsigned char*, size_t);

// Arduino send_ssl_data advances by the returned byte count. Keep the limit
// constant across WANT_WRITE retries and the JPEG in one WebSocket message.
extern "C" int __wrap_mbedtls_ssl_write(mbedtls_ssl_context* ssl, const unsigned char* data,
                                        size_t len) {
  if (len && on_camera_task()) {
    // Unaligned PSRAM can require two DMA bounce buffers plus descriptors.
    // Keep each below the S3 driver's 1600-byte cap, even with TLS overhead.
    constexpr size_t limit = 768;
    constexpr uint32_t caps = MALLOC_CAP_INTERNAL | MALLOC_CAP_DMA | MALLOC_CAP_8BIT;
    if (len > limit) len = limit;
    if (len > stats.max_write) stats.max_write = len;
    if (len >= 128) {
      // Give TCP/Wi-Fi a bounded chance to free queued packets under pressure.
      for (unsigned attempt = 0; ; ++attempt) {
        const size_t block = heap_caps_get_largest_free_block(caps);
        if (block < stats.min_dma_block) stats.min_dma_block = block;
        if (block >= 2 * (len + 128) || attempt == 3) break;
        ++stats.waits;
        vTaskDelay(pdMS_TO_TICKS(10));
      }
    }
  }
  return __real_mbedtls_ssl_write(ssl, data, len);
}
