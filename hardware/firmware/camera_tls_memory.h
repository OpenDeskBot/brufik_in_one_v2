#pragma once

#include <stddef.h>
#include <stdint.h>

// Install the process-wide mbedTLS hooks once, before starting networking.
// Only the camera WebSocket task may move its TLS buffers to external RAM.
bool camera_tls_memory_init();
void camera_tls_register_task();
size_t camera_tls_external_bytes();

// Camera task only. Samples are taken immediately before encrypting payloads.
struct CameraTlsStats {
  size_t max_write = 0;
  size_t min_dma_block = SIZE_MAX;
  unsigned waits = 0;
};
CameraTlsStats camera_tls_take_stats();
