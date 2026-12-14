#include "camera_tls_memory.h"

#include <atomic>
#include <esp_heap_caps.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
extern "C" {
#include <esp_mem.h>
#include <mbedtls/platform.h>
}

namespace {
std::atomic<TaskHandle_t> camera_task{nullptr};
// Only accessed from the camera task. Cumulative to avoid inspecting freed blocks.
size_t external_bytes = 0;

void* tls_calloc(size_t count, size_t size) {
  if (size && count > SIZE_MAX / size) return nullptr;
  const auto owner = camera_task.load(std::memory_order_acquire);
  if (!owner || xTaskGetCurrentTaskHandle() != owner) {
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
