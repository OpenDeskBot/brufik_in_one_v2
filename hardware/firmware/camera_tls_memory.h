#pragma once

#include <stddef.h>
#include <stdint.h>

// Install the process-wide mbedTLS hooks once, before starting networking.
// Only the camera WebSocket task may move its TLS buffers to external RAM.
bool camera_tls_memory_init();
void camera_tls_register_task();
size_t camera_tls_external_bytes();
