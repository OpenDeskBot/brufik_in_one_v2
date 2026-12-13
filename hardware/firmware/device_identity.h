#pragma once
#include <Arduino.h>
#include <ArduinoJson.h>
#include <WebSocketsClient.h>

bool device_identity_init();
void device_identity_print();
bool device_identity_rotate();
bool device_sign_hello(WebSocketsClient& client, JsonObjectConst offer, const char* channel);

bool device_request_reset();
bool device_resume_reset();
bool device_reset_pending();
bool device_reset_acknowledged(const char* id);
void device_server_connected();
// Call only from setup()/loop() on the internal stack.
void device_identity_poll();
void device_usb_maintenance(const String& command);
